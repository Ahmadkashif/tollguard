"""One call inside the service: P18's `Call` with the caller, the nurse and the carrier taken out.

What it is: a subclass. P18's class held everybody in one object, which is
right for a test and impossible for a service. Here the two people are on the
other side of the network, and the agent only knows what it hears.
Why it exists in a voice agent: P18 knew the exact moment its scripted caller
stopped. A real agent has only its own ears, so its own timings are estimates.
The load generator, outside, measures the true ones.
"""
from __future__ import annotations

import asyncio
import copy
import time
from typing import Callable

from p16_agent.ears import TurnEars
from p18_phoneagent.answers import ReadyVoice
from p18_phoneagent.intake import NOBODY_CAME
from p18_phoneagent.session import CALL_LIMIT_S, NURSE_NUMBER, Call, Config
from p20_production.agent.control_line import ANSWER_WAIT_S, HANG_UP, RemoteCarrier
from p20_production.agent.transfer import TidyTransfer

LAST_SOUND_S = 0.3                      # after the last word, before hanging up


class _Unseen:
    """Stands where P18 kept its scripted caller. The service can't see one."""

    stopped_at = None

    def __init__(self, tell: Callable[[str, object], None]):
        self.on_event = tell


class _OwnLeg:
    """The caller's phone, as far as the agent can know it."""

    def __init__(self, sid: str, talking: Callable[[], bool]):
        self.sid, self._talking = sid, talking

    @property
    def talking(self) -> bool:
        return self._talking()


class OneCallsModels:
    """The heavy parts are shared. What belongs to one caller is not: P18's hearing remembers the last question."""

    def __init__(self, shared, voice=None):
        self.ready, self.searcher, self.model = shared.ready, shared.searcher, shared.model
        self.stt = copy.copy(shared.stt)
        self.stt.waiting_text = None
        self.voice = ReadyVoice(voice or shared.kokoro, shared.ready)


class ServiceCall(Call):
    def __init__(self, call_id: str, caller_id: str | None, sid: str, models: OneCallsModels, carrier: RemoteCarrier, media_url: str, config: Config, show=lambda kind, data: None):
        super().__init__({"id": call_id, "caller_id": caller_id}, models, config, show)
        self.carrier, self.sid, self.media_url, self.caller = carrier, sid, media_url, _Unseen(self._feed)
        self.leg = _OwnLeg(sid, lambda: bool(self.agent and self.agent.turn_open))
        self.last_answer_at: float | None = None
        self.feed: asyncio.Queue = asyncio.Queue()
        self.outcome = "hung up"

    def _feed(self, kind: str, data) -> None:
        """What the scripted caller may know: the words, once they were said out loud."""
        if kind == "turn":
            self.last_answer_at = data.t_speech_end
        if self.carrier.show_events and kind in ("ready", "speaking", "answered"):
            step = data if kind == "speaking" else data.step if kind == "answered" else ""
            self.feed.put_nowait((kind, step or "", data.said if kind == "answered" else ""))

    async def _send_feed(self) -> None:
        while True:
            await self.carrier.show(self.sid, *await self.feed.get())

    def _connect(self, step: str, said: bool) -> None:
        self.transfer = self.transfer or TidyTransfer(self.carrier, self.media_url, self.desk, self.models.voice, NURSE_NUMBER)
        super()._connect(step, said)

    # [S9] The nurse's number is on the allow list, so this works even while the account is blocked.
    async def _hand_over(self) -> None:
        outcome = await self.transfer.run(self.sid, self.id, self.intake.summary(), self.last_answer_at or time.monotonic())
        self.show("transfer", self.transfer)
        if outcome == "connected":
            self.outcome = "connected"
            self.over.set()
            return
        import datetime as dt
        self.intake.nurse_did_not_answer(self.book.free(dt.datetime.fromisoformat("2026-12-23T21:12")))
        self.agent.muted = False
        await self.agent.put_in(NOBODY_CAME)

    # ---- one call, from the first message to the last ------------------------------------------------

    async def serve(self, line) -> None:
        """The caller's stream. Returns when the call is over, whoever ended it."""
        talking = asyncio.create_task(self._talk(line), name="talk")
        self._start(self._send_feed(), "feed")
        over = asyncio.create_task(self.over.wait(), name="over")
        try:
            await asyncio.wait({talking, over}, timeout=CALL_LIMIT_S, return_when=asyncio.FIRST_COMPLETED)
            if self.ringing and talking.done():             # the caller's stream closes a moment before the transfer says "connected"
                await asyncio.wait({over}, timeout=ANSWER_WAIT_S)
            if self.outcome != "connected" and not line.closed.is_set():
                self.outcome = "failed" if self.error else "booked" if self.bookings else "time limit"
                await asyncio.sleep(LAST_SOUND_S)
                await self.carrier.update_call(self.sid, HANG_UP)
            if talking.done() and talking.exception():
                self.error = talking.exception()
        finally:
            line.hang_up()
            for task in (talking, over, *self.jobs):
                task.cancel()
            await asyncio.gather(talking, over, *self.jobs, return_exceptions=True)
        if self.error:
            raise self.error
