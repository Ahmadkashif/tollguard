"""Fills the deck from the saved outputs, so that no figure is typed by hand.

What it is: reads the event logs and result rows in outputs/, and writes one
JSON block into the deck. What has not been measured yet is left empty.
Why it exists in a voice agent: slides outlive the runs they describe. If
the numbers come from the files, a new run can't leave an old claim behind.

    ./vl -m p20_production.deck_data
"""
from __future__ import annotations

import json
import re

from p20_production import OUTPUT_DIR, PACKAGE_DIR
from p20_production.fraud.score import ATTACKERS, score

DECK = PACKAGE_DIR.parents[2] / "study-track" / "tours" / "p20.html"
BLOCK = re.compile(r'(<script type="application/json" id="p20-data">).*?(</script>)', re.S)
RUNS = range(1, 6)


def rows(name: str) -> list[dict]:
    path = OUTPUT_DIR / name
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def result(name: str) -> dict:
    s = score(rows(name))
    return {"dollars": round(s["dollars"], 2), "seconds": round(s["seconds_to_block"], 1), "calls": s["fraud_calls"], "accounts": s["accounts_taken"], "false": len(s["false_blocks"]), "by": s["stopped_by"]}


# [S3] The replay is the real log: who did what, and when. Money is spread evenly over each call, as the guard counts it.
def replay(name: str) -> dict:
    events = rows(name)
    begin, source, calls = events[0]["at"], {}, {}
    marks = []
    for e in events:
        t = round(e["at"] - begin, 2)
        if e["kind"] == "call":
            source[e["call"]] = e["source"]
            calls[e["call"]] = {"from": t, "account": e["account"], "fraud": e["source"].startswith(ATTACKERS)}
        elif e["kind"] == "call ended":
            calls[e["call"]] |= {"to": t, "dollars": round(e["dollars"], 4), "by": e["by"]}
        elif e["kind"] in ("locked", "blocked"):
            marks.append({"t": t, "kind": e["kind"], "what": e["what"]})
        elif e["kind"].startswith("login") and e["source"].startswith(ATTACKERS):
            marks.append({"t": t, "kind": e["kind"], "what": e["account"]})
    paid = [c for c in calls.values() if c.get("dollars")]
    return {"length": round(events[-1]["at"] - begin, 1), "marks": marks, "calls": paid}


WEEKEND = re.compile(r"^(none|lockout|limits|alarm|all|calls abroad off)\s+([\d,.]+)\s+([\d,]+)\s+(?:never|[\d.]+ s)\s+(\d+) of 22$", re.M)


def weekend() -> list[dict]:
    text = (OUTPUT_DIR / "run_weekend.txt").read_text()
    return [{"name": n, "dollars": float(d.replace(",", "")), "calls": int(c.replace(",", "")), "blocked": int(b)} for n, d, c, b in WEEKEND.findall(text)]


def load_steps(*names: str) -> list[dict]:
    import numpy as np
    from p20_production.load.report import joined, quiet
    saved = [r for name in names for r in rows(name)]
    still = quiet(saved)
    return [{k: s[k] for k in ("calls", "placed", "ends", "p50_ms", "p95_ms", "worst_ms", "generator_late_ms")} | {"quiet_p95_ms": round(float(np.percentile(still[s["calls"]], 95)))} for s in joined(saved)] if saved else []


def one_trace() -> dict:
    """The newest real call in which the caller cut in."""
    call = [c for c in rows("traces_ramp.jsonl") if any(t["interrupted"] for t in c["turns"])][-1]
    return {"turns": call["turns"], "outcome": call["outcome"]}


def stage_table() -> dict:
    turns = [t for c in rows("traces_ramp.jsonl") for t in c["turns"]]
    return {"turns": len(turns)} | {k: sorted(t["stages"][k][1] for t in turns if k in t["stages"])[len(turns) // 2] for k in ("turn_detection", "stt", "tts", "playback")}


def soak(name: str) -> dict | None:
    """Memory and tasks, one point for every two minutes: the least tasks and the middle memory."""
    if not (saved := rows(name)):
        return None
    seen = [s for s in saved[-1]["samples"] if "rss_mb" in s]
    parts: dict[int, list[dict]] = {}
    for s in seen:
        parts.setdefault(int((s["at"] - seen[0]["at"]) // 120) * 2, []).append(s)
    return {"calls": saved[-1]["placed"] if "placed" in saved[-1] else len(saved[-1]["rows"]), "ends": saved[-1]["ends"],
            "points": [[m, round(sorted(s["rss_mb"] for s in part)[len(part) // 2]), round(min(s["tasks"] for s in part))] for m, part in parts.items() if m < 60]}


def soak_from_prometheus(name: str) -> dict:
    """The third hour stopped after 17 minutes and saved no rows. Prometheus kept the agent's side."""
    saved = json.loads((OUTPUT_DIR / name).read_text())
    parts: dict[int, list[tuple]] = {}
    for (at, mb), (_, tasks), (_, active) in zip(saved["rss_mb"][0]["points"], saved["tasks"][0]["points"], saved["active"][0]["points"]):
        if active >= 10:                                    # the callers were still there
            parts.setdefault((at - saved["tasks"][0]["points"][0][0]) // 120 * 2, []).append((mb, tasks))
    return {"points": [[m, round(sorted(p[0] for p in part)[len(part) // 2]), round(min(p[1] for p in part))] for m, part in parts.items()]}


ADMIT = 5                               # section r of the plan


def cost() -> dict:
    from p20_production.cost import SERVER_DOLLARS, per_minute
    return {"each": {k: round(v, 5) for k, v in per_minute().items()}, "server": SERVER_DOLLARS, "calls_per_server": ADMIT}


def gather() -> dict:
    return {"a": {arm: [result(f"official_a_{arm}_{n}.jsonl") for n in RUNS] for arm in ("gateway", "grafana")},
            "b": {arm: result(f"official_b_{arm}.jsonl") for arm in ("gateway", "no_provider_limit", "grafana")},
            "replay_a": replay("official_a_gateway_1.jsonl"), "replay_b": replay("official_b_gateway.jsonl"),
            "extra": {k: rows("after_b_extra.jsonl")[0][k] for k in ("dollars", "accounts_taken", "fraud_calls", "seconds_to_block")},
            "weekend": weekend(), "cost": cost(),
            "ramp": load_steps("load_ramp.jsonl"), "stress": load_steps("load_recovery_mock.jsonl", "load_stress_mock.jsonl"), "soak": soak("load_soak_mock.jsonl"), "soak_fixed": soak("load_soak_after_fix.jsonl"), "soak_third": soak_from_prometheus("soak_third_stopped.json"), "soak_fourth": soak("load_soak_fourth.jsonl"), "trace": one_trace(), "stages": stage_table(),
            "failover": [{k: r[k] for k in ("round", "fault", "mock", "stayed", "worst_silence_ms", "usual_silence_ms", "silence_ms")} for r in rows("failover.jsonl")],
            "drain": rows("drain.jsonl"), "drain_after_fix": rows("drain_after_fix.jsonl"), "drain_third": rows("drain_third.jsonl"), "crash": rows("crash.jsonl"), "crash_late": rows("crash_late.jsonl")}


def main() -> None:
    data = json.dumps(gather(), separators=(",", ":")).replace("</", "<\\/")
    page, found = BLOCK.subn(lambda m: m[1] + data + m[2], DECK.read_text())
    assert found == 1, "the deck has no data block"
    DECK.write_text(page)
    print(f"{len(data):,} letters of data written into {DECK.name}")


if __name__ == "__main__":
    main()
