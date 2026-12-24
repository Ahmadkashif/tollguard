"""The load program: runs next to the worker, writes rows and a table.

What it is: the phases as a small command line, for the load container or for
a plain process on this machine.
Why it exists in a voice agent: the same command has to give the baseline
today and the comparison in half a year.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time

from p18_phoneagent.callers import load_calls
from p20_production import HOST, OUTPUT_DIR, SEED, SHARED_CORES
from p20_production.load.phases import Result, Step, capacity, growth, run_step, table
from p20_production.load.phones import CONTROL_PORT, Phones

PHASES = {
    "baseline": [Step(1, 3, name="baseline")],
    "ramp": [Step(1, 2, name="1 call"), Step(2, 1, name="2 calls"), Step(3, 1, name="3 calls"), Step(5, 1, name="5 calls")],
    "stress": [Step(n, 1, 10.0, f"{n} calls") for n in (1, 10, 25, 50, 75, 100, 150, 200)],
    "spike": [Step(10, 1, 5.0, "before"), Step(100, 1, 0.5, "spike"), Step(10, 1, 5.0, "after")],
    "recovery": [Step(1, 1, name="1 call")],
}


def quiet_callers() -> list[dict]:
    """P18's dev calls without the scripted emergencies and interruptions, so every call has the same shape."""
    return [c for c in load_calls("dev") if not any(c.get(k) for k in ("cuts_in", "danger", "asks"))]


def save(name: str, results: list[Result], about: dict) -> None:
    with open(OUTPUT_DIR / f"{name}.jsonl", "a") as file:
        for r in results:
            file.write(json.dumps(about | r.summary() | {"rows": r.rows, "samples": r.samples}) + "\n")


def live(name: str):
    """Writes each row and sample the moment it exists."""
    path = OUTPUT_DIR / f"{name}.jsonl"
    path.unlink(missing_ok=True)

    def keep(kind: str, item: dict) -> None:
        with open(path, "a") as file:
            file.write(json.dumps({"kind": kind} | item) + "\n")
    return keep


async def phase(name: str, args) -> None:
    from p20_production.pins import check
    calls, about = quiet_callers(), {"phase": name, "pin": check(), "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "load": round(os.getloadavg()[0], 1), "mock": args.mock}
    metrics, results = f"http://{HOST}:{args.web_port}/metrics", []
    steps = [Step(args.calls, 1, 10.0, name)] if name == "soak" else PHASES[name] if args.steps is None else [Step(n, 1, args.spread_s, f"{n} calls") for n in args.steps]
    async with Phones(f"http://{HOST}:{args.media_port}/voice", args.control_port) as phones:
        for step in steps:
            until = time.monotonic() + args.minutes * 60 if name == "soak" else None
            results.append(await run_step(phones, calls, step, metrics, until, args.first, live(f"{args.save}_live") if args.save and name == "soak" else lambda kind, item: None))
            print(table([results[-1].summary()]).splitlines()[-1], flush=True)
            await asyncio.sleep(2)
    save(args.save or f"load_{name}{'_mock' if args.mock else ''}", results, about)
    summaries = [r.summary() for r in results]
    print(f"\n{name}, {'MOCKED speech and voice' if args.mock else 'real models'}, {about['pin']}, load {about['load']} at the start\n{table(summaries)}")
    if name in ("ramp", "stress"):
        fits, why = capacity(summaries)
        print(f"\nfits: {fits} calls. {why}")
    if name == "soak":
        print(f"\nmemory after the first 10 minutes: {growth(results[0].samples)}")
    print(f"measured on {SHARED_CORES}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="p20_production.load.run", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=[*PHASES, "soak"])
    parser.add_argument("--calls", type=int, default=20, help="soak: calls at the same time")
    parser.add_argument("--steps", type=lambda text: [int(n) for n in text.split(",")], help="your own steps, such as 1,20,40")
    parser.add_argument("--spread-s", type=float, default=10.0)
    parser.add_argument("--minutes", type=float, default=60.0)
    parser.add_argument("--mock", action="store_true", help="only a label here: the worker decides")
    parser.add_argument("--media-port", type=int, default=8100)
    parser.add_argument("--web-port", type=int, default=8002)
    parser.add_argument("--control-port", type=int, default=CONTROL_PORT)
    parser.add_argument("--first", type=int, default=SEED, help="which caller begins, so that repeated runs are not the same call")
    parser.add_argument("--save")
    args = parser.parse_args()
    asyncio.run(phase(args.phase, args))


if __name__ == "__main__":
    main()
