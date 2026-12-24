"""Two waves of callers through the front, for the restart drills.

What it is: a few calls at once, and a few more a little later. The last line
it prints is one JSON list with how each call ended and on which worker.
Why it exists in a voice agent: a restart has two kinds of victims, those who
are talking and those who ring a second later.
"""
from __future__ import annotations

import argparse
import asyncio
import json

from p20_production import HOST, OUTPUT_DIR
from p20_production.agent.front import FRONT_PORT
from p20_production.load.phones import CONTROL_PORT, Phones
from p20_production.load.run import quiet_callers


async def waves(args) -> list[dict]:
    calls = quiet_callers()

    async def one(i: int, wave: int, wait_s: float) -> dict:
        await asyncio.sleep(wait_s)
        return await phones.place(calls[i % len(calls)]) | {"wave": wave}
    async with Phones(f"http://{HOST}:{FRONT_PORT}/voice", CONTROL_PORT) as phones:
        return await asyncio.gather(*(one(i, 1, 0.3 * i) for i in range(args.before)), *(one(args.before + i, 2, args.second_at_s + i) for i in range(args.after)))


def main() -> None:
    parser = argparse.ArgumentParser(prog="p20_production.load.waves", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--before", type=int, default=4)
    parser.add_argument("--after", type=int, default=2)
    parser.add_argument("--second-at-s", type=float, default=18.0)
    parser.add_argument("--save", default="waves")
    args = parser.parse_args()
    rows = asyncio.run(waves(args))
    with open(OUTPUT_DIR / f"{args.save}.jsonl", "a") as file:
        file.write(json.dumps(rows) + "\n")
    print(json.dumps([{k: r.get(k) for k in ("call", "wave", "worker", "outcome", "seconds", "why")} for r in rows]))


if __name__ == "__main__":
    main()
