"""Saves the traces before Jaeger forgets them, and says where the time in a turn goes.

What it is: reads the calls of the last hours from Jaeger, keeps one line per
call in outputs/, and prints the median and p95 of every stage.
Why it exists in a voice agent: "it is slow" has five possible causes. The
stage with the longest bar is the one to work on, and the rest can wait.

    ./vl -m p20_production.watch.keep ramp --newest 17
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.parse
import urllib.request

import numpy as np

from p20_production import HOST, OUTPUT_DIR, SHARED_CORES

STAGES = ("turn_detection", "stt", "tts", "playback")
SERVICE = "tollguard-agent"


def fetch(port: int, limit: int, hours: float) -> list[list[dict]]:
    """Spans by call. Jaeger answers in the OpenTelemetry format, and the spans of one call can come in several pieces."""
    now, form = time.time(), lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    asked = urllib.parse.urlencode({"query.service_name": SERVICE, "query.start_time_min": form(now - hours * 3600), "query.start_time_max": form(now + 60), "query.search_depth": limit})
    with urllib.request.urlopen(f"http://{HOST}:{port}/api/v3/traces?{asked}", timeout=20) as answer:
        found = json.load(answer)["result"]["resourceSpans"]
    calls: dict[str, list[dict]] = {}
    for span in (s for r in found for scope in r["scopeSpans"] for s in scope["spans"]):
        calls.setdefault(span["traceId"], []).append(span)
    return list(calls.values())


def tags(span: dict) -> dict:
    """Whole numbers arrive as text."""
    return {t["key"]: int(v) if kind == "intValue" else v for t in span.get("attributes", []) for kind, v in t["value"].items()}


def short(spans: list[dict]) -> dict:
    """One call: its turns, each with its stages as [start, length] in ms from the caller's last word."""
    begins, lasts = (lambda s: int(s["startTimeUnixNano"]) / 1e6), (lambda s: (int(s["endTimeUnixNano"]) - int(s["startTimeUnixNano"])) / 1e6)
    root, turns = next((s for s in spans if s["name"] == "conversation"), None), []
    for span in sorted((s for s in spans if s["name"] == "turn"), key=begins):
        seen = tags(span)
        turns.append({"n": seen.get("turn.number"), "step": seen.get("turn.step"), "interrupted": bool(seen.get("turn.was_interrupted")), "ms": round(lasts(span)),
                      "first_sound_ms": round(seen["turn.first_sound_seconds"] * 1000) if "turn.first_sound_seconds" in seen else None,
                      "stages": {s["name"]: [round(begins(s) - begins(span)), round(lasts(s))] for s in spans if s.get("parentSpanId") == span["spanId"]}})
    return {"trace": spans[0]["traceId"], "began": min(map(begins, spans)) / 1000, "outcome": tags(root).get("conversation.outcome") if root else None, "turns": turns}


def stages(calls: list[dict]) -> str:
    lines = [f"{'stage':<18}{'turns':>7}{'p50 ms':>9}{'p95 ms':>9}{'worst':>8}"]
    turns = [t for c in calls for t in c["turns"]]
    for name in (*STAGES, "first sound"):
        ms = [t["first_sound_ms"] for t in turns if t["first_sound_ms"] is not None] if name == "first sound" else [t["stages"][name][1] for t in turns if name in t["stages"]]
        if ms:
            lines.append(f"{name:<18}{len(ms):>7}{np.percentile(ms, 50):>9.0f}{np.percentile(ms, 95):>9.0f}{max(ms):>8}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(prog="p20_production.watch.keep", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="writes outputs/traces_<name>.jsonl")
    parser.add_argument("--newest", type=int, default=100, help="this many calls")
    parser.add_argument("--hours", type=float, default=3.0)
    parser.add_argument("--port", type=int, default=int(os.environ.get("JAEGER_PORT", 16020)))
    args = parser.parse_args()
    calls = sorted((short(t) for t in fetch(args.port, 1500, args.hours)), key=lambda c: c["began"])[-args.newest:]
    (OUTPUT_DIR / f"traces_{args.name}.jsonl").write_text("".join(json.dumps(c) + "\n" for c in calls))
    print(f"{len(calls)} calls, {sum(t['interrupted'] for c in calls for t in c['turns'])} interrupted turns, by the agent's own clock\n{stages(calls)}\nmeasured on {SHARED_CORES}")


if __name__ == "__main__":
    main()
