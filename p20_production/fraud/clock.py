"""An event loop whose clock jumps to the next event, so a weekend takes a minute.

What it is: a normal asyncio loop with real sockets. When nothing is ready,
it moves its own clock forward instead of waiting.
Why it exists in a voice agent: nobody can wait from Friday to Monday for a
test. The registrar, the guard, the attacker and the SIP messages are the
same code as in the live drill. Only the waiting is skipped.
"""
from __future__ import annotations

import asyncio
import selectors
from typing import Coroutine


class _Jumping(selectors.DefaultSelector):
    """Loopback messages arrive at once, so "nothing ready now" means "nothing until the next timer"."""
    skipped_s = 0.0

    def select(self, timeout=None):
        ready = super().select(0)
        if ready or timeout == 0:
            return ready
        if timeout is None:
            return super().select(None)
        self.skipped_s += timeout
        return []


class SimulatedLoop(asyncio.SelectorEventLoop):
    def __init__(self):
        self._jumping = _Jumping()
        super().__init__(self._jumping)

    def time(self) -> float:
        return self._jumping.skipped_s


def run_simulated(work: Coroutine):
    with asyncio.Runner(loop_factory=SimulatedLoop) as runner:
        return runner.run(work)
