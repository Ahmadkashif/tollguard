"""The drill as a container: it plays the script against the registrar next to it, and against nothing else.

What it is: `drill.play` with the port of the test registrar. The container
shares the registrar's 127.0.0.1 and has no network of its own.
Why it exists in a voice agent: the attack comes from another process, as it
would in real life, so the registrar can't cheat by knowing who it is.
"""
from __future__ import annotations

import asyncio
import os

from p20_production.fraud import drill as drills
from p20_production.stack.service import SIP_PORT


def main() -> None:
    script = drills.Drill.load(os.environ.get("DRILL") or "a")
    seed = int(os.environ.get("DRILL_SEED") or script.seed)
    asyncio.run(drills.play(script, SIP_PORT, seed, drills.customers(seed, script.length_s)))


if __name__ == "__main__":
    main()
