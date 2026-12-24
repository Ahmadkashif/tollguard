"""Puts saved load steps together: one table, and how many calls fit.

What it is: reads the rows of a phase from outputs/, joins runs of the same
size, and applies the rule from the plan.
Why it exists in a voice agent: a load test is run in pieces, on a machine
that is shared. The verdict must come from the saved rows, not from memory.

    ./vl -m p20_production.load.report load_ramp
"""
from __future__ import annotations

import argparse
import json

import numpy as np

from p20_production import OUTPUT_DIR, SHARED_CORES
from p20_production.load.phases import Result, Step, capacity, table


def joined(lines: list[dict]) -> list[dict]:
    """Runs with the same number of calls become one step. The generator's latest tick is the worst of them."""
    steps: dict[int, Result] = {}
    for saved in lines:
        r = steps.setdefault(saved["calls"], Result(Step(saved["calls"], name=f"{saved['calls']} at once")))
        r.rows += saved["rows"]
        r.late_s, r.seconds = max(r.late_s, saved["generator_late_ms"] / 1000), r.seconds + saved["seconds"]
    return [steps[n].summary() for n in sorted(steps)]


def quiet(lines: list[dict]) -> dict[int, list[int]]:
    """The longest quiet stretch of every answer, by the number of calls."""
    found: dict[int, list[int]] = {}
    for saved in sorted(lines, key=lambda x: x["calls"]):
        found.setdefault(saved["calls"], []).extend(s["ms"] for r in saved["rows"] for s in r["silence_ms"])
    return found


def main() -> None:
    parser = argparse.ArgumentParser(prog="p20_production.load.report", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", nargs="+", help="files in outputs/, without .jsonl. Several are put into one table")
    args = parser.parse_args()
    lines = [json.loads(x) for name in args.name for x in (OUTPUT_DIR / f"{name}.jsonl").read_text().splitlines()]
    if len({x["mock"] for x in lines}) > 1:
        raise SystemExit("real and mocked calls never share a table")
    summaries, loads = joined(lines), [x["load"] for x in lines]
    print(f"{' and '.join(args.name)}, {'MOCKED speech and voice' if lines[0]['mock'] else 'real models'}, {lines[0]['pin']}, load {min(loads)} to {max(loads)} before the runs\n{table(summaries)}")
    print("\nlongest quiet stretch inside an answer, seen from the caller's phone")
    for n, ms in quiet(lines).items():
        if ms:
            print(f"{n:>4} at once  p50 {np.percentile(ms, 50):5.0f} ms  p95 {np.percentile(ms, 95):5.0f} ms  worst {max(ms)} ms")
    fits, why = capacity(summaries)
    print(f"\nfits: {fits} calls. {why}\nmeasured on {SHARED_CORES}")


if __name__ == "__main__":
    main()
