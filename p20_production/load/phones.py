"""P18's fake phone company as a separate program, with a door for the agent and many callers at once.

What it is: one `Carrier` with many legs, a control server on 127.0.0.1, and
`place`, which rings the service like a carrier would: webhook, TwiML, stream.
Why it exists in a voice agent: the truth about waiting is on the caller's
side. Here the last word and the first sound are taken from what the phone
sent and played, not from what the agent believes.
"""
from __future__ import annotations

import asyncio
import json
import time
import traceback
import urllib.request
from types import SimpleNamespace

import websockets
from websockets.asyncio.server import serve

from p18_phoneagent.callers import Caller, Nurse
from p18_phoneagent.carrier import SILENT_FRAME, Carrier, Leg
from p20_production import HOST

CONTROL_PORT = 8200
RING_LIMIT_S = 5.0
STILL_TALKING_S = 0.1


class SafeLeg(Leg):
    async def _close_stream(self) -> None:
        """P18's leg fails here when the agent has closed the stream a moment earlier. This one takes the socket first."""
        socket, self.socket = self.socket, None
        if socket:
            try:
                await socket.send(self.messages.stop())
            except websockets.ConnectionClosed:
                pass
            await socket.close()
        await super()._close_stream()


class ManyLegs(Carrier):
    """P18 numbers its legs by counting them. Here legs also leave, so the count must not go back."""

    def __init__(self):
        super().__init__()
        self.made = 0

    def new_leg(self, number: str) -> Leg:
        self.made += 1
        leg = SafeLeg(self, f"CA{self.made:032d}", number)
        leg.said, leg.heard = [SILENT_FRAME] * self.ticks, [SILENT_FRAME] * self.ticks
        self.legs[leg.sid] = leg
        return leg

    async def _tick(self) -> None:
        """One clock moves every phone. An error at one of them must not stop the clock for all."""
        try:
            await super()._tick()
        except Exception:
            traceback.print_exc()

    def forget(self, leg: Leg) -> None:
        """This phone, and everybody in the same room."""
        for sid in [s for s, other in self.legs.items() if other is leg or (leg.conference and other.conference == leg.conference)]:
            del self.legs[sid]


class Phones:
    """Use as a context. `place` returns one row per call."""

    def __init__(self, webhook: str, control_port: int = CONTROL_PORT):
        self.webhook, self.port, self.carrier = webhook, control_port, ManyLegs()
        self.on_event: dict[str, callable] = {}
        self.server, self.jobs, self.nurse_leg = None, set(), None

    async def __aenter__(self) -> "Phones":
        self.carrier.outgoing = self._nurse_rings
        await self.carrier.__aenter__()
        self.server = await serve(self._door, HOST, self.port, ping_interval=None)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_) -> None:
        self.server.close()
        await self.carrier.__aexit__()

    # ---- the agent's door ------------------------------------------------------------------------------

    async def _door(self, socket) -> None:
        try:
            async for text in socket:
                message = json.loads(text)
                if message["do"] == "event":
                    self._event(message)
                elif message["do"] == "create":
                    await self._create(socket, message)
                else:
                    await self.carrier.update_call(message["sid"], message["twiml"])
                    await socket.send(json.dumps({"n": message["n"]}))
        except websockets.ConnectionClosed:
            pass

    async def _create(self, socket, message: dict) -> None:
        def status(text: str) -> None:
            job = asyncio.create_task(socket.send(json.dumps({"sid": sid, "status": text})))
            self.jobs.add(job)
            job.add_done_callback(self.jobs.discard)
        sid = await self.carrier.create_call(message["to"], message["twiml"], status)
        await socket.send(json.dumps({"n": message["n"], "sid": sid}))

    def _event(self, message: dict) -> None:
        if tell := self.on_event.get(message["sid"]):
            kind, step = message["kind"], message["step"]
            tell(kind, step if kind == "speaking" else SimpleNamespace(step=step, said=message["said"]))

    async def _nurse_rings(self, leg) -> bool:
        """The nurse presses 1 after the brief went quiet: this nurse has only their ears."""
        nurse, self.nurse_leg = Nurse(), leg
        answered = await nurse.ring(leg)
        if answered:
            job = asyncio.create_task(self._press_when_quiet(leg, nurse))
            self.jobs.add(job)
            job.add_done_callback(self.jobs.discard)
        return answered

    async def _press_when_quiet(self, leg, nurse, quiet_s: float = 1.2) -> None:
        while not leg.heard_at or leg.buffer or time.monotonic() - leg.heard_at[-1] < quiet_s:
            if leg.conference:
                return
            await asyncio.sleep(0.05)
        await nurse.after_the_brief()

    # ---- one call -----------------------------------------------------------------------------------------

    def _ask(self, sid: str, caller_id: str | None) -> tuple[str, bool, str]:
        body = json.dumps({"CallSid": sid, "From": caller_id}).encode()
        request = urllib.request.Request(self.webhook, body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=RING_LIMIT_S) as answer:
            return answer.read().decode(), answer.headers.get("X-Busy") == "1", answer.headers.get("X-Worker", "")

    # [S16] From the first ring to the last sound, seen from the caller's phone.
    async def place(self, call: dict, limit_s: float = 345.0, watch=lambda leg, kind, data: None) -> dict:
        leg = self.carrier.new_leg(call["caller_id"] or "anonymous")
        caller, begin = Caller(call, leg), time.monotonic()
        said_at: list[tuple[str, float]] = []

        def tell(kind: str, data) -> None:
            if kind == "answered" and caller.stopped_at:
                said_at.append((data.step, caller.stopped_at))
            caller.on_event(kind, data)
            watch(leg, kind, data)
        self.on_event[leg.sid] = tell
        row = {"call": call["id"], "sid": leg.sid, "outcome": "failed", "began": time.time()}
        talking = None
        try:
            twiml, busy, row["worker"] = await asyncio.get_running_loop().run_in_executor(None, self._ask, leg.sid, call["caller_id"])
            await leg.follow(twiml)
            talking = asyncio.create_task(caller.run(leg), name="caller")
            await self._until_over(leg, begin + limit_s)
            row["outcome"] = "busy" if busy else "connected" if leg.conference else "ended" if not leg.up else "time limit" if time.monotonic() - begin >= limit_s else "dropped"
        except (OSError, websockets.WebSocketException) as error:
            row["why"] = type(error).__name__
        finally:
            if talking:
                talking.cancel()
                await asyncio.gather(talking, return_exceptions=True)
            await leg._close_stream()
            self.on_event.pop(leg.sid, None)
            self.carrier.forget(leg)
        return row | {"seconds": round(time.monotonic() - begin, 1), "waits_ms": _waits(said_at, leg.heard_at), "silence_ms": silences(said_at, leg.heard_at), "greeting_ms": round((leg.heard_at[0] - begin) * 1000) if leg.heard_at else None}

    async def _until_over(self, leg, end: float) -> None:
        while leg.up and not leg.conference and time.monotonic() < end:
            if leg.reader is None or leg.reader.done():     # the stream was closed by the other side
                await asyncio.sleep(0.5)                    # unless a TwiML change is on its way
                if not leg.conference and leg.up and (leg.reader is None or leg.reader.done()):
                    return
            await asyncio.sleep(0.1)


def silences(said_at: list[tuple[str, float]], heard_at: list[float]) -> list[dict]:
    """The longest quiet stretch in each answer, from the caller's last word on. A slow second sentence shows up here and not in the wait."""
    out = []
    for i, (step, stopped) in enumerate(said_at):
        end = said_at[i + 1][1] if i + 1 < len(said_at) else float("inf")
        heard = [stopped] + [t for t in heard_at if stopped < t < end]
        if len(heard) > 1:
            out.append({"step": step, "ms": round(max(b - a for a, b in zip(heard, heard[1:])) * 1000)})
    return out


def _waits(said_at: list[tuple[str, float]], heard_at: list[float]) -> list[dict]:
    """The caller's last word to the first sound after it. `said_at` holds the stop that each answer replied to."""
    import bisect
    out = []
    for step, stopped in said_at:
        i = bisect.bisect_right(heard_at, stopped)
        if i and stopped - heard_at[i - 1] < STILL_TALKING_S:
            continue                                        # the agent was already making sound, so nobody waited
        if i < len(heard_at):
            out.append({"step": step, "ms": round((heard_at[i] - stopped) * 1000)})
    return out

