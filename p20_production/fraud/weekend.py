"""Friday 18:00 to Monday 08:00 on the simulated clock, with the live drill's own code.

What it is: drill A's stolen account calling all weekend, once with each
layer of defence. SIP messages, registrar and guard are the real ones. Only
the waiting is skipped.
Why it exists in a voice agent: the live drill lasts minutes. The question a
provider asks is what Monday's bill would be. The answer here depends on
invented rates and an invented pattern, and says so.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import replace

from p20_production.fraud import drill as drills
from p20_production.fraud.clock import run_simulated
from p20_production.fraud.guard import LAYERS, Guard, Limits
from p20_production.fraud.score import score

FRIDAY = dt.datetime(2026, 12, 18, 18, 0, tzinfo=dt.timezone.utc).timestamp()
WEEKEND_S = 62 * 3600
ARMS = {"none": (), "lockout": ("lockout",), "limits": ("limits",), "alarm": ("alarm",), "all": LAYERS, "calls abroad off": ("lockout", "limits")}


async def _run(script: drills.Drill, limits: Limits, seed: int) -> list[dict]:
    import asyncio
    loop = asyncio.get_running_loop()
    return await drills.run(script, Guard(limits), seed, lambda: FRIDAY + loop.time())


def simulate(script: drills.Drill, limits: Limits, seed: int) -> dict:
    return score(run_simulated(_run(script, limits, seed)))


def arm(name: str, length_s: float = WEEKEND_S) -> dict:
    script = replace(drills.Drill.load("a"), watch_s=length_s)
    return simulate(script, Limits.load(layers=ARMS[name], premium_off=name == "calls abroad off"), script.seed)
