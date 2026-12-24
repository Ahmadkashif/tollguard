"""The agent as a service: a webhook for the carrier, media streams, health, metrics, and a clean stop.

What it is: P18's media server with many calls behind it. The webhook hands
out places, and one call too many hears a polite sentence. The phone side
listens on 127.0.0.1. Only metrics and health are on the inside network.
Why it exists in a voice agent: "it works on my laptop" is one call. A service
has to say no, say how it feels, and leave without hanging up on anybody.
"""
from __future__ import annotations

import asyncio
import os
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from p18_phoneagent.handoff import stream_twiml
from p18_phoneagent.server import Desk, build_app
from p18_phoneagent.session import Config
from p18_phoneagent.tools import CallbackBook
from p20_production import HOST
from p20_production.agent.checkpoint import Checkpoints
from p20_production.agent.control_line import HANG_UP, RemoteCarrier
from p20_production.agent.hangup import HearTheHangUp
from p20_production.agent.providers import FAULTS, TIMEOUT_S, FaultyVoice, SafeVoice
from p20_production.agent.session import OneCallsModels, ServiceCall
from p20_production.agent.web import make_server
from p20_production.watch.meter import Meter
from p20_production.watch.metrics import AgentNumbers
from p20_production.watch.spans import CallTrace, provider

BUSY = "All our lines are busy. If this is an emergency, hang up and call 911. Otherwise, please call back in a few minutes."
PLACE_HELD_S = 10.0                     # between the webhook and the first message of the stream
DRAIN_S = 340.0                         # P18's longest call is 330 s
LATE_EVERY_S = 0.05
NURSE_GONE_S = 1.0                      # after the line to the nurse closed, the brief gets this long to end by itself


@dataclass(frozen=True)
class WorkerSettings:
    name: str = "a"
    media_port: int = 8100
    web_port: int = 8002
    carrier: str = "ws://127.0.0.1:8200"
    admit: int = 5                      # 12 kept the first-sound rule, but from 8 on, callers heard up to 7 s of quiet inside an answer
    mock: bool = False
    threads: int = 4
    voice_timeout_s: float = TIMEOUT_S
    mock_s_per_letter: float = 0.06     # mocks only: how long their words take. Shorter words make shorter calls
    drain_s: float = DRAIN_S
    redis: str | None = None
    traces: str | None = None
    show_events: bool = False           # tests only: tells the scripted caller which words were said
    chaos: bool = False                 # drills only: lets /chaos break the voice
    census: str | None = None           # a file in outputs/ for a count of tasks and memory every minute
    census_memory: bool = False         # also compare memory line by line. Slow
    book: str = ":memory:"
    answers: bool = False               # P10's search, for questions about the practice

    @classmethod
    def from_env(cls) -> "WorkerSettings":
        """AGENT_ADMIT=5 and so on. An empty value means the default."""
        kinds = {"int": int, "float": float, "bool": lambda v: v == "1"}
        found = {name: os.environ.get(f"AGENT_{name.upper()}") for name in cls.__dataclass_fields__}
        return cls(**{name: kinds.get(cls.__dataclass_fields__[name].type, str)(value) for name, value in found.items() if value})


@dataclass
class Open:
    """One caller's place, from the webhook to the end."""
    sid: str
    caller_id: str | None
    held_until: float
    busy: bool = False
    call: ServiceCall | None = None
    began: float = 0.0
    meter: Meter = field(default_factory=Meter)


class Worker:
    def __init__(self, settings: WorkerSettings, models, backup, processor=None):
        self.settings, self.models, self.backup, self.numbers = settings, models, backup, AgentNumbers()
        self.main = FaultyVoice(models.kokoro)
        self.voice = SafeVoice(self.main, backup, settings.voice_timeout_s, told=self._voice_told)
        self.checkpoints, self.book = Checkpoints(settings.redis), CallbackBook(settings.book)
        self.spans = provider(settings.traces, settings.name, processor)
        self.tracer = self.spans.get_tracer("tollguard")
        self.places: dict[str, Open] = {}
        self.draining, self.empty, self.desk = False, asyncio.Event(), Desk()
        self.media_app, self.web_app = build_app(self.on_stream, self.desk), self._web()
        self.media_app.post("/voice")(self.webhook)
        self.media_app.add_middleware(HearTheHangUp, told=lambda what: self.numbers.streams.labels(what).inc())

    def _voice_told(self, result: str, seconds: float) -> None:
        self.numbers.voice.labels(result).inc()
        self.numbers.breaker.set(self.voice.breaker.state != "closed")

    # ---- places ----------------------------------------------------------------------------------------

    def active(self) -> int:
        now = time.monotonic()
        for sid in [s for s, p in self.places.items() if not p.began and p.held_until < now]:
            del self.places[sid]                            # the stream never came
        return sum(not p.busy for p in self.places.values())

    # [S16] Say no early. One caller too many who is let in makes all the others wait too.
    async def webhook(self, body: dict) -> Response:
        sid, caller_id = body["CallSid"], body.get("From")
        busy = self.draining or self.active() >= self.settings.admit
        self.places[sid] = Open(sid, caller_id, time.monotonic() + PLACE_HELD_S, busy)
        url = f"ws://{HOST}:{self.settings.media_port}/media"
        return Response(stream_twiml(url, role="busy" if busy else "caller", call=sid), media_type="application/xml", headers={"X-Busy": str(int(busy))})

    # ---- one stream --------------------------------------------------------------------------------------

    async def on_stream(self, line, start: dict) -> None:
        about = start["customParameters"]
        place = self.places.get(about.get("call"))
        if place is None:
            line.hang_up()                                  # nobody was promised a place: not our call
        elif about["role"] == "nurse":
            await self._nurse(line, place)
        elif not place.began:
            place.began = time.monotonic()
            try:
                await (self._say_busy(line, place) if place.busy else self._serve(line, place))
            finally:
                self.places.pop(place.sid, None)
                self._count()

    # [S18] A nurse who presses 1 early leaves the brief half said. P18's code then waits forever, and keeps the whole call in memory.
    async def _nurse(self, line, place: Open) -> None:
        briefing, gone = asyncio.create_task(place.call.transfer.nurse_line(line), name="nurse"), asyncio.create_task(line.closed.wait())
        try:
            await asyncio.wait({briefing, gone}, return_when=asyncio.FIRST_COMPLETED)
            await asyncio.wait({briefing}, timeout=NURSE_GONE_S)
        finally:
            for task in (briefing, gone):
                task.cancel()
            await asyncio.gather(briefing, gone, return_exceptions=True)

    async def _say_busy(self, line, place: Open) -> None:
        reading = asyncio.create_task(_ignore(line))
        await line.play(self.models.ready[BUSY])
        try:
            await asyncio.wait({asyncio.create_task(line.drain()), asyncio.create_task(line.closed.wait())}, timeout=20, return_when=asyncio.FIRST_COMPLETED)
            async with RemoteCarrier(self.settings.carrier) as carrier:
                await carrier.update_call(place.sid, HANG_UP)
        finally:
            line.hang_up()
            await reading
            self.numbers.calls.labels("busy").inc()

    async def _serve(self, line, place: Open) -> None:
        trace, settings = CallTrace(self.tracer, place.sid), self.settings
        self._count()
        outcome = "failed"
        try:
            async with RemoteCarrier(settings.carrier, settings.show_events) as carrier:
                place.call = call = ServiceCall(place.sid, place.caller_id, place.sid, OneCallsModels(self.models, self.voice), carrier,
                                                f"ws://{HOST}:{settings.media_port}/media", Config(threads=settings.threads), lambda kind, data: self._told(place, trace, kind, data))
                call.book, call.desk = self.book, self.desk
                await self._keep(place, "open")
                await call.serve(line)
                outcome = call.outcome
        except Exception as error:                          # this call is lost. The others must not notice
            print(f"worker {settings.name}: a call failed, {type(error).__name__}", flush=True)
        finally:
            trace.end(outcome)
            self._bill(place, outcome)
            await self._keep(place, outcome)

    def _told(self, place: Open, trace: CallTrace, kind: str, data) -> None:
        if kind == "turn":
            self.numbers.turn(data)
            trace.turn(data)
            place.meter.turn(data.said)
            place.call._start(self._keep(place, "open"), "checkpoint")
        elif kind == "transfer":
            trace.transfer(data.clock)
            place.meter.brief(" ".join(data.words))

    async def _keep(self, place: Open, stage: str) -> None:
        if place.call:
            await self.checkpoints.keep(place.sid, self.settings.name, stage, place.call.intake.summary())

    def _bill(self, place: Open, outcome: str) -> None:
        clock = place.call.transfer.clock if place.call and place.call.transfer else None
        nurse_s = clock.connected - clock.picked_up if clock and clock.connected and clock.picked_up else 0.0
        minutes = (time.monotonic() - place.began) / 60
        self.numbers.calls.labels(outcome).inc()
        self.numbers.minutes.inc(minutes)
        for part, dollars in place.meter.dollars(minutes, nurse_s / 60).items():
            self.numbers.dollars.labels(part).inc(dollars)

    def _count(self) -> None:
        active = self.active()
        self.numbers.active.set(active)
        if self.draining and not self.places:
            self.empty.set()

    # ---- health, metrics, faults ---------------------------------------------------------------------------

    def _web(self) -> FastAPI:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

        @app.get("/health")
        async def health() -> dict:
            return {"alive": True}

        # [S13] Alive means: don't restart me. Ready means: send me a call. They are different questions.
        @app.get("/ready")
        async def ready(response: Response) -> dict:
            reasons = [why for why, bad in (("draining", self.draining), ("full", self.active() >= self.settings.admit), ("no memory", not await self.checkpoints.ready())) if bad]
            response.status_code = 503 if reasons else 200
            return {"ready": not reasons, "why": reasons, "active": self.active()}

        @app.get("/metrics")
        async def metrics() -> Response:
            self.numbers.active.set(self.active())
            self.numbers.count_tasks()
            return Response(generate_latest(self.numbers.registry), media_type=CONTENT_TYPE_LATEST)

        @app.post("/chaos/voice/{fault}")
        async def chaos(fault: str, response: Response) -> dict:
            if not self.settings.chaos or fault not in FAULTS:
                response.status_code = 404
                return {}
            self.main.fault = fault
            return {"voice": fault}

        return app

    async def watch_loop(self) -> None:
        worst, since = 0.0, time.monotonic()
        while True:
            before = time.monotonic()
            await asyncio.sleep(LATE_EVERY_S)
            now = time.monotonic()
            worst = max(worst, now - before - LATE_EVERY_S)
            if now - since > 5:
                self.numbers.loop_late.set(worst)
                worst, since = 0.0, now

    # [S20] SIGTERM: no new calls, finish the old ones, then leave.
    async def drain(self) -> bool:
        self.draining = True
        if self.active() == 0:
            return True
        try:
            await asyncio.wait_for(self.empty.wait(), self.settings.drain_s)
            return True
        except TimeoutError:
            return False


async def _ignore(line) -> None:
    async for _ in line.frames():
        pass


def load_models(settings: WorkerSettings):
    if settings.mock:
        from p20_production.agent.mocks import MockModels
        return MockModels((BUSY,), s_per_letter=settings.mock_s_per_letter)
    from p18_phoneagent.session import Models
    models = Models(Config(threads=settings.threads), answers=settings.answers)
    models.ready[BUSY] = models.kokoro._line_audio(BUSY, None)     # in memory: the shared data is read-only in the container
    return models


async def serve(settings: WorkerSettings) -> bool:
    from p20_production.agent.backup_voice import BackupVoice
    backup = BackupVoice()
    await backup.start()
    worker, stop = Worker(settings, load_models(settings), backup), asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    # The web port is for the inside network of the containers. Compose publishes neither port.
    servers = [make_server(worker.media_app, HOST, settings.media_port), make_server(worker.web_app, "0.0.0.0" if os.environ.get("IN_CONTAINER") else HOST, settings.web_port)]
    running = [asyncio.create_task(s.serve()) for s in servers]
    late = asyncio.create_task(worker.watch_loop())
    if settings.census:
        from p20_production import OUTPUT_DIR
        from p20_production.watch import census
        worker.census = asyncio.create_task(census.watch(OUTPUT_DIR / Path(settings.census).name, memory=settings.census_memory))
    print(f"worker {settings.name} ready", flush=True)
    await stop.wait()
    print(f"worker {settings.name}: SIGTERM with {worker.active()} calls", flush=True)
    clean = await worker.drain()
    print(f"worker {settings.name}: {'every call finished' if clean else f'{worker.active()} calls cut off at the limit'}", flush=True)
    for server in servers:
        server.should_exit = True
    late.cancel()
    await asyncio.gather(*running, late, return_exceptions=True)
    await backup.stop()
    worker.spans.shutdown()
    return clean


def main() -> None:
    from p20_production import pins
    print(pins.check(), flush=True)
    raise SystemExit(0 if asyncio.run(serve(WorkerSettings.from_env())) else 3)


if __name__ == "__main__":
    main()
