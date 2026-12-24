"""One recorded call through the containers, up to the nurse.

What it is: a development caller rings the agent, the talk is printed as it
happens, and both phones are recorded.
Why it exists in a voice agent: a stack can be green on every dashboard and
still sound broken. This is the call you listen to.
"""
from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path

from p18_phoneagent.callers import load_calls
from p18_phoneagent.carrier import record
from p20_production import HOST, OUTPUT_DIR, SHARED_CORES
from p20_production.load.phones import CONTROL_PORT, Phones


class Ear:
    """Keeps the caller's phone, so that it can be saved after the call."""

    def __init__(self, show: bool = True, then=lambda leg, kind, data: None):
        self.show, self.then, self.leg, self.begin = show, then, None, time.monotonic()

    def __call__(self, leg, kind: str, data) -> None:
        self.leg = leg
        if self.show and kind in ("speaking", "answered"):
            print(f"{time.monotonic() - self.begin:7.1f} s  " + (f"agent   ({data})" if kind == "speaking" else f"caller  {data.said}"), flush=True)
        self.then(leg, kind, data)


def save(leg, path: Path) -> None:
    """Left ear the person, right ear what they heard."""
    record(path, leg.stereo())


async def ring(args) -> dict:
    call = next(c for c in load_calls("dev") if c["id"] == args.call)
    async with Phones(f"http://{HOST}:{args.media_port}/voice", args.control_port) as phones:
        ear = Ear()
        row = await phones.place(call, watch=ear)
        if ear.leg:
            save(ear.leg, OUTPUT_DIR / f"{args.save}_caller.wav")
        if phones.nurse_leg:
            save(phones.nurse_leg, OUTPUT_DIR / f"{args.save}_nurse.wav")
    return row


def main() -> None:
    parser = argparse.ArgumentParser(prog="p20_production.load.one_call", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--call", default="d04", help="a development call. This one cuts in to correct a detail")
    parser.add_argument("--save", default="demo")
    parser.add_argument("--media-port", type=int, default=8000)
    parser.add_argument("--control-port", type=int, default=CONTROL_PORT)
    args = parser.parse_args()
    row = asyncio.run(ring(args))
    waits = sorted(w["ms"] for w in row["waits_ms"])
    print(f"\nthe call ended: {row['outcome']}, after {row['seconds']} s. " + (f"Waits for an answer: median {waits[len(waits) // 2]} ms, worst {waits[-1]} ms, on {SHARED_CORES}" if waits else ""))


if __name__ == "__main__":
    main()
