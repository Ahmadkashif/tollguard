"""The voice behind a time limit, a circuit breaker, and a backup.

What it is: `SafeVoice.speak` asks the main voice. Too slow or broken, and the
backup says the same words. After one timeout, or a few quick failures in a
row, the breaker opens, and nobody waits for the main voice until a test sentence works again.
Why it exists in a voice agent: a web page can show a spinner. On the phone,
three seconds of nothing sounds like a dead line, and people hang up.
"""
from __future__ import annotations

import asyncio
import time
from typing import Callable

TIMEOUT_S = 8.0                         # a healthy sentence took 1.8 to 5.1 s on this CPU, and up to 6.9 s under heavy load
OPEN_AFTER = 3                          # quick failures in a row. One timeout is enough, because it cost the caller 8 s
OPEN_S = 30.0                           # then one sentence tries the main voice again
FAULTS = ("ok", "hang", "error")


# [S21] closed: use it. open: don't ask. half open: one try decides.
class Breaker:
    def __init__(self, open_after: int = OPEN_AFTER, open_s: float = OPEN_S, now: Callable[[], float] = time.monotonic):
        self.open_after, self.open_s, self.now = open_after, open_s, now
        self.failures, self.opened_at, self.trying = 0, None, False

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half open" if self.now() - self.opened_at >= self.open_s else "open"

    def may_ask(self) -> bool:
        if self.state == "closed":
            return True
        if self.state == "open" or self.trying:
            return False
        self.trying = True
        return True

    def worked(self) -> None:
        self.failures, self.opened_at, self.trying = 0, None, False

    def failed(self, slow: bool = False) -> None:
        self.failures, self.trying = self.open_after if slow else self.failures + 1, False
        if self.failures >= self.open_after or self.opened_at is not None:
            self.opened_at = self.now()

    def gave_up(self) -> None:
        """The caller cut in, so the try says nothing about the voice."""
        self.trying = False


class FaultyVoice:
    """The main voice with a switch for the drill: hang forever, or fail at once."""

    def __init__(self, voice):
        self.voice, self.fault = voice, "ok"

    async def speak(self, text: str) -> bytes:
        if self.fault == "hang":
            await asyncio.Event().wait()
        if self.fault == "error":
            raise ConnectionError("the voice is gone")
        return await self.voice.speak(text)


class SafeVoice:
    """`told(result, seconds)` hears about every sentence: "main", "timeout", "error" or "skipped"."""

    def __init__(self, main, backup, timeout_s: float = TIMEOUT_S, breaker: Breaker | None = None, told: Callable[[str, float], None] = lambda result, s: None):
        self.main, self.backup, self.timeout_s, self.breaker, self.told = main, backup, timeout_s, breaker or Breaker(), told

    # [S19] The same words, another voice, and the call goes on.
    async def speak(self, text: str) -> bytes:
        begin, result = time.monotonic(), "skipped"
        if self.breaker.may_ask():
            try:
                pcm = await asyncio.wait_for(self.main.speak(text), self.timeout_s)
                self.breaker.worked()
                self.told("main", time.monotonic() - begin)
                return pcm
            except asyncio.CancelledError:
                self.breaker.gave_up()
                raise
            except Exception as error:
                result = "timeout" if isinstance(error, TimeoutError) else "error"
                self.breaker.failed(slow=result == "timeout")
        pcm = await self.backup.speak(text)
        self.told(result, time.monotonic() - begin)
        return pcm
