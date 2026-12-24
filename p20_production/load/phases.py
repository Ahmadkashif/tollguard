"""Load in phases: baseline, ramp, stress, spike, recovery and soak, with one row per call.

What it is: calls started on a timetable against a running service, a sampler
for memory, CPU and open tasks, and the generator's own lateness beside every
result.
Why it exists in a voice agent: "how many calls fit?" has no answer without a
limit on waiting. Here a step counts as good while the slow end stays under
1.5 times the baseline, and while the generator itself keeps up.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import time
import traceback
import urllib.request
from dataclasses import dataclass, field

import numpy as np

from p20_production import SEED
from p20_production.load.phones import Phones

LATE_LIMIT_S = 0.04                     # two 20 ms ticks: beyond this the generator is the problem
GOOD_FACTOR = 1.5                       # the spec's limit against the baseline
SAMPLE_EVERY_S = 5.0
READY_STEPS = ("transfer", "emergency", "booked")


@dataclass
class Step:
    calls: int                          # at the same time
    each: int = 1                       # one after the other, on every line
    spread_s: float = 0.0               # over how long the lines begin
    name: str = ""


REDIAL_S = 5.0                          # a soak waits this long after a failed call
OUR_BUG = "caller program"
GONE_AFTER = 20                         # failed calls in a row: the agent is dead and the run is over


@dataclass
class Result:
    step: Step
    rows: list[dict] = field(default_factory=list)
    samples: list[dict] = field(default_factory=list)
    late_s: float = 0.0
    seconds: float = 0.0

    def waits(self) -> list[int]:
        return [w["ms"] for r in self.rows if r["outcome"] != "busy" for w in r["waits_ms"]]

    def agent_gone(self) -> bool:
        last = self.rows[-GONE_AFTER:]
        return len(last) == GONE_AFTER and all(r["outcome"] == "failed" and not r.get("why", "").startswith(OUR_BUG) for r in last)

    def summary(self) -> dict:
        waits, ends = self.waits(), {}
        for row in self.rows:
            ends[row["outcome"]] = ends.get(row["outcome"], 0) + 1
        at = lambda q: round(float(np.percentile(waits, q))) if waits else None
        return {"step": self.step.name, "calls": self.step.calls, "placed": len(self.rows), "ends": ends, "answers": len(waits), "p50_ms": at(50), "p95_ms": at(95), "p99_ms": at(99),
                "worst_ms": max(waits, default=None), "generator_late_ms": round(self.late_s * 1000), "limit": "generator" if self.late_s > LATE_LIMIT_S else "", "seconds": round(self.seconds)}


def read_metrics(url: str) -> dict[str, float]:
    """Only the plain numbers. A histogram keeps its sum and count."""
    text = urllib.request.urlopen(url, timeout=3).read().decode()
    return {m[1]: float(m[2]) for m in re.finditer(r"^([a-z_]+(?:\{[^}]*\})?) ([0-9.e+-]+)$", text, re.M) if "_bucket" not in m[1]}


MANY = 30                               # tasks of one kind that are worth a note. 20 calls have about 20 of each


class Sampler:
    """Memory and CPU of the worker, from its own process numbers."""

    def __init__(self, metrics_url: str, every_s: float = SAMPLE_EVERY_S, keep=lambda kind, item: None):
        self.url, self.every_s, self.samples, self.keep = metrics_url, every_s, [], keep

    async def run(self) -> None:
        while True:
            try:
                seen = await asyncio.get_running_loop().run_in_executor(None, read_metrics, self.url)
                self.samples.append({"at": round(time.time(), 1), "rss_mb": round(seen.get("process_resident_memory_bytes", 0) / 1e6, 1), "cpu_s": seen.get("process_cpu_seconds_total", 0),
                                     "active": seen.get("agent_active_calls", 0), "tasks": seen.get("agent_tasks", 0), "sockets": seen.get("process_open_fds", 0), "late_ms": round(seen.get("agent_loop_late_seconds", 0) * 1000),
                                     "kinds": {k.split('"')[1]: int(n) for k, n in seen.items() if k.startswith("agent_tasks_by_kind") and n >= MANY}})
            except Exception:                               # refused, too slow, or cut off in the middle
                self.samples.append({"at": round(time.time(), 1), "gone": True})
            self.keep("sample", self.samples[-1])
            await asyncio.sleep(self.every_s)


async def run_step(phones: Phones, calls: list[dict], step: Step, metrics_url: str, until: float | None = None, first: int = SEED, keep=lambda kind, item: None) -> Result:
    """Every line places its calls one after the other. With `until`, lines go on ringing until that time.
    `keep` gets every row and sample at once, so that a crash loses nothing."""
    result, sampler = Result(step), Sampler(metrics_url, keep=keep)
    phones.carrier.latest_tick_s, begin = 0.0, time.monotonic()
    watching = asyncio.create_task(sampler.run())

    async def line(i: int) -> None:
        await asyncio.sleep(step.spread_s * i / max(1, step.calls))
        for k in range(step.each) if until is None else iter(int, 1):
            if until and (time.monotonic() > until or result.agent_gone()):
                return
            call = calls[(i + k * step.calls + first) % len(calls)]
            try:
                result.rows.append(await phones.place(call))
            except Exception as error:                      # a bug in one caller must not end the hour. It is counted
                result.rows.append({"call": call["id"], "outcome": "failed", "began": time.time(), "why": f"{OUR_BUG}: {error!r}", "waits_ms": []})
                traceback.print_exc()
            keep("row", result.rows[-1])
            if until and result.rows[-1]["outcome"] == "failed":
                await asyncio.sleep(REDIAL_S)               # a dead agent must not be rung thousands of times a minute

    await asyncio.gather(*(line(i) for i in range(step.calls)))
    watching.cancel()
    result.samples, result.late_s, result.seconds = sampler.samples, phones.carrier.latest_tick_s, time.monotonic() - begin
    return result


# [S16] The capacity is the last step where every caller was served in time, and it was not the generator that failed.
def capacity(summaries: list[dict]) -> tuple[int | None, str]:
    base, fits = summaries[0]["p95_ms"], None
    for s in summaries:
        bad = "nobody was measured" if not s["p95_ms"] else f"p95 over {GOOD_FACTOR} times the baseline" if s["p95_ms"] > GOOD_FACTOR * base else "calls were lost" if set(s["ends"]) - {"connected", "ended"} else ""
        if s["limit"]:
            return fits, f"at {s['calls']} calls the generator fell behind, so the agent's own limit is not known"
        if bad:
            return fits, f"at {s['calls']} calls: {bad}"
        fits = s["calls"]
    return fits, "no step failed"


# [S18] Memory: a straight line through the samples after the warm-up, as a share of where it starts.
def growth(samples: list[dict], skip_s: float = 600.0) -> dict:
    seen = [s for s in samples if s.get("rss_mb")]
    kept = [s for s in seen if s["at"] - seen[0]["at"] >= skip_s]
    if len(kept) < 3:
        return {"growth": math.nan, "from_mb": None, "to_mb": None}
    x, y = np.array([s["at"] for s in kept]) - kept[0]["at"], np.array([s["rss_mb"] for s in kept])
    slope, start = np.polyfit(x, y, 1)
    return {"growth": round(float(slope * x[-1] / start), 4), "from_mb": round(float(start), 1), "to_mb": round(float(start + slope * x[-1]), 1), "peak_mb": max(s["rss_mb"] for s in seen)}


def table(summaries: list[dict]) -> str:
    out = [f"{'step':<14}{'calls':>6}{'placed':>8}{'answers':>9}{'p50 ms':>8}{'p95 ms':>8}{'worst':>8}{'generator late':>16}  ends"]
    for s in summaries:
        out.append(f"{s['step']:<14}{s['calls']:>6}{s['placed']:>8}{s['answers']:>9}{s['p50_ms'] or 0:>8}{s['p95_ms'] or 0:>8}{s['worst_ms'] or 0:>8}{s['generator_late_ms']:>13} ms  {json.dumps(s['ends'])[1:-1]} {s['limit'] and '<- ' + s['limit']}")
    return "\n".join(out)
