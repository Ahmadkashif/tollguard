"""The agent's line to the phone company: ring a number, move a call, hang up.

What it is: P18's `create_call` and `update_call` over a WebSocket, because the
carrier now lives in another container. The same line can carry the agent's
events to the scripted caller. That part is for tests and is off by default.
Why it exists in a voice agent: P18's agent and carrier shared one process. A
service has to reach its carrier over the network, and that can fail.
Twilio's own door is HTTPS. This one is mine, and it only opens to 127.0.0.1.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
from typing import Callable

import websockets

ANSWER_WAIT_S = 5.0
HANG_UP = "<Response><Hangup/></Response>"


class RemoteCarrier:
    """One per call. `api` is where the carrier listens."""

    def __init__(self, api: str, show_events: bool = False):
        if not api.startswith("ws://127.0.0.1:"):
            raise ValueError("the test carrier is on 127.0.0.1 only")
        self.api, self.show_events, self.numbers = api, show_events, itertools.count(1)
        self.waiting: dict[int, asyncio.Future] = {}
        self.on_status: dict[str, Callable[[str], None]] = {}
        self.early: dict[str, list[str]] = {}               # a status that came before the answer to create_call
        self.socket, self.reader = None, None

    async def __aenter__(self) -> "RemoteCarrier":
        self.socket = await websockets.connect(self.api, ping_interval=None)
        self.reader = asyncio.create_task(self._read(), name="control")
        return self

    async def __aexit__(self, *_) -> None:
        self.reader.cancel()
        await asyncio.gather(self.reader, return_exceptions=True)
        await self.socket.close()

    async def _read(self) -> None:
        async for text in self.socket:
            message = json.loads(text)
            if "status" in message:
                if message["sid"] in self.on_status:
                    self.on_status[message["sid"]](message["status"])
                else:
                    self.early.setdefault(message["sid"], []).append(message["status"])
            elif message["n"] in self.waiting:
                self.waiting.pop(message["n"]).set_result(message)

    async def _ask(self, **message) -> dict:
        n = next(self.numbers)
        self.waiting[n] = asyncio.get_running_loop().create_future()
        await self.socket.send(json.dumps(message | {"n": n}))
        return await asyncio.wait_for(self.waiting[n], ANSWER_WAIT_S)

    async def create_call(self, to: str, twiml: str, status: Callable[[str], None] = lambda s: None) -> str:
        sid = (await self._ask(do="create", to=to, twiml=twiml))["sid"]
        self.on_status[sid] = status
        for early in self.early.pop(sid, []):
            status(early)
        return sid

    async def update_call(self, sid: str, twiml: str) -> None:
        await self._ask(do="update", sid=sid, twiml=twiml)

    async def show(self, call_sid: str, kind: str, step: str, said: str) -> None:
        if self.show_events:
            with contextlib.suppress(websockets.ConnectionClosed):      # a test's listener that left is no reason to end a call
                await self.socket.send(json.dumps({"n": 0, "do": "event", "sid": call_sid, "kind": kind, "step": step, "said": said}))
