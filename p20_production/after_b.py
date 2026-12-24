"""Drill B on the simulated clock: the 4 other seeds, and one extra run made after seeing B.

What it is: the live drill's own code with the waiting skipped. The seeds
were fixed before B and change the customers and the numbers dialled, not
the attack. The extra gives every guessed account its own address. It was
thought of after B's result was known, so it never joins the headline.
Why it exists in a voice agent: one run can be lucky. In B, 8 of the 11
addresses were locked only because each tried two accounts.

    ./vl -m p20_production.after_b seeds
    ./vl -m p20_production.after_b extra --addresses 19
"""
from __future__ import annotations

import argparse
import json

import yaml

from p20_production import DATA_DIR, OUTPUT_DIR
from p20_production.fraud import drill as drills
from p20_production.fraud.guard import Limits
from p20_production.fraud.weekend import simulate


def script_b(addresses: int | None = None) -> drills.Drill:
    raw = yaml.safe_load((DATA_DIR / "drill_b.yaml").read_text())
    if addresses:
        raw["addresses"] = addresses
    return drills.Drill("b", raw["seed"], drills.slow_targets(raw), raw["watch_s"])


def line(label: str, r: dict) -> str:
    seconds = "never" if r["seconds_to_block"] is None else f"{r['seconds_to_block']:.1f} s"
    return f"{label:<26}{r['dollars']:>9.2f}{r['fraud_calls']:>8}{r['accounts_taken']:>10}{seconds:>13}  {', '.join(r['stopped_by']) or 'nothing':<20}{len(r['false_blocks'])} of 22 {r['false_blocks'] or ''}"


def main() -> None:
    parser = argparse.ArgumentParser(prog="p20_production.after_b", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("seeds", "extra"))
    parser.add_argument("--addresses", type=int, default=19, help="extra: how many addresses the attacker has")
    args = parser.parse_args()
    script, limits = script_b(args.addresses if args.what == "extra" else None), Limits.load()
    rows = [(f"seed {script.seed + n}", script.seed + n) for n in (range(1, 5) if args.what == "seeds" else [0])]
    print("SIMULATED CLOCK, all four defences, drill B's file. Invented rates." + (f"\nRUN AFTER SEEING B: only the number of addresses is changed, to {args.addresses}. Not part of the result." if args.what == "extra" else "\nSeeds fixed before B. They change the customers and the numbers dialled, not the attack."))
    print(f"\n{'run':<26}{'dollars':>9}{'calls':>8}{'accounts':>10}{'to block':>13}  {'blocked by':<20}wrongly blocked")
    with open(OUTPUT_DIR / f"after_b_{args.what}.jsonl", "w") as file:
        for label, seed in rows:
            r = simulate(script, limits, seed)
            print(line(label, r), flush=True)
            file.write(json.dumps({"what": args.what, "simulated": True, "addresses": args.addresses if args.what == "extra" else 11, "seed": seed} | r) + "\n")


if __name__ == "__main__":
    main()
