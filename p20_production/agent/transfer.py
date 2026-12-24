"""P18's warm transfer, with one repair for a service that runs for days.

What it is: the same three waits (picked up, briefed, pressed 1), but they are
also cleaned up when the call ends in the middle of them.
Why it exists in a voice agent: callers hang up while the nurse's phone rings.
P18 cleaned up only when the waiting ended by itself, so every such caller
left three waiting tasks behind. P18 stays as it is, and the repair is here.
"""
from __future__ import annotations

import asyncio

from p18_phoneagent.handoff import ACCEPT_WAIT_S, BRIEF_LIMIT_S, RING_LIMIT_S, WarmTransfer


async def first_of(events: tuple[asyncio.Event, ...], limit_s: float) -> None:
    waits = [asyncio.create_task(e.wait()) for e in events]
    try:
        await asyncio.wait(waits, timeout=limit_s, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for wait in waits:
            wait.cancel()


class TidyTransfer(WarmTransfer):
    # [S18] The same rules as P18's. Only the cleaning up is new.
    async def _nurse_took_it(self) -> bool:
        for step, limit_s in ((self.picked_up, RING_LIMIT_S), (self.briefed, BRIEF_LIMIT_S), (self.accepted, ACCEPT_WAIT_S)):
            await first_of((step, self.accepted, self.no_answer), limit_s)
            if self.accepted.is_set():
                return True
            if self.no_answer.is_set() or not step.is_set():
                return False
        return False
