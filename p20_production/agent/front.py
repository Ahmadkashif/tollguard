"""The front: one number for the carrier, two workers behind it, and a list of callers to ring back.

What it is: a small web service that takes the carrier's webhook and passes
it to a worker that says it is ready. The sound never comes through here: the
TwiML sends the stream straight to the worker. The front owns the network
that workers and phones share, so a dead worker takes nothing else with it.
Why it exists in a voice agent: a new version means stopping a worker, and
sooner or later one crashes. The next caller must notice neither, and the
one whose call was cut off should get a call back, not silence.
"""
from __future__ import annotations

import asyncio
import json
import os
import signal
import time
import urllib.error
import urllib.request

from fastapi import FastAPI, Response

from p20_production import HOST
from p20_production.agent.checkpoint import Checkpoints
from p20_production.agent.web import make_server

ASK_S = 1.0                             # a worker that needs longer than this to say "ready" isn't
VOICE_S = 4.0                           # the call itself may wait longer: carriers wait several seconds for an answer
LOOK_EVERY_S = 1.0
GONE_AFTER = 3                          # looks in a row where nobody was at the door: the process is gone
STUCK_AFTER = 20                        # looks in a row without an answer: the process is there, but slow or stuck
REFUSED, SILENT = 0, -1
FRONT_PORT = 8000
RING_BACK = "tollguard:ring_back"


def _http(url: str, body: dict | None = None, timeout_s: float = ASK_S) -> tuple[int, str, dict]:
    request = urllib.request.Request(url, json.dumps(body).encode() if body else None, {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as answer:
            return answer.status, answer.read().decode(), dict(answer.headers)
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(), {}
    except OSError as error:
        slow = isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)
        return SILENT if slow else REFUSED, "", {}


class Front:
    """`workers` maps a name to its media port and its web port, all on 127.0.0.1."""

    def __init__(self, workers: dict[str, tuple[int, int]], checkpoints: Checkpoints):
        self.workers, self.checkpoints = workers, checkpoints
        self.refused, self.missed = {name: 0 for name in workers}, {name: 0 for name in workers}
        self.seen: set[str] = set()                         # a worker that never answered has not crashed
        self.turn, self.sent = 0, {name: 0 for name in workers}
        self.app = self._app()

    async def _ask(self, *args) -> tuple[int, str, dict]:
        return await asyncio.get_running_loop().run_in_executor(None, _http, *args)

    # [S20] Ask who is ready, take turns, and try the next one if the first dies in between.
    async def webhook(self, body: dict) -> Response:
        names = list(self.workers)
        self.turn += 1
        order = names[self.turn % len(names):] + names[:self.turn % len(names)]
        said = {n: (await self._ask(f"http://{HOST}:{self.workers[n][1]}/ready"))[0] for n in order}
        # Ready first. Then silence, which may only be slow. A clear no comes last: it still says the busy sentence.
        for name in sorted(order, key=lambda n: 0 if said[n] == 200 else 1 if said[n] in (SILENT, REFUSED) else 2):
            status, twiml, headers = await self._ask(f"http://{HOST}:{self.workers[name][0]}/voice", body, VOICE_S)
            if status == 200:
                self.sent[name] += 1
                return Response(twiml, media_type="application/xml", headers={"X-Busy": headers.get("x-busy", headers.get("X-Busy", "0")), "X-Worker": name})
        return Response("<Response><Hangup/></Response>", media_type="application/xml", headers={"X-Busy": "1"})

    # [S20] A worker that stopped answering leaves its open calls in Redis. They go on the ring-back list once.
    async def look(self) -> list[str]:
        for name, (_, web) in self.workers.items():
            said = (await self._ask(f"http://{HOST}:{web}/health"))[0]
            self.missed[name] = 0 if said == 200 else self.missed[name] + 1
            self.refused[name] = self.refused[name] + 1 if said == REFUSED else 0
            if said == 200:
                self.seen.add(name)
        gone = {n for n in self.seen if self.refused[n] >= GONE_AFTER or self.missed[n] >= STUCK_AFTER}
        if not gone or not self.checkpoints.redis:
            return []
        dropped = await self.checkpoints.dropped(set(self.workers) - gone)
        for sid, entry in dropped.items():
            await self.checkpoints.keep(sid, entry["worker"], "dropped", entry["summary"])
            await self.checkpoints.redis.rpush(RING_BACK, json.dumps({"call": sid, "at": time.time()} | entry))
        return list(dropped)

    async def watch(self) -> None:
        while True:
            try:
                for sid in await self.look():
                    print(f"front: {sid} was cut off. On the ring-back list", flush=True)
            except Exception as error:                      # Redis is away. The phone line stays open
                print(f"front: could not look, {type(error).__name__}", flush=True)
            await asyncio.sleep(LOOK_EVERY_S)

    def _app(self) -> FastAPI:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        app.post("/voice")(self.webhook)

        @app.get("/health")
        async def health() -> dict:
            return {"alive": True, "sent": self.sent}
        return app


def workers_from(text: str) -> dict[str, tuple[int, int]]:
    """a=8100:8002,b=8101:8012"""
    return {name: tuple(int(p) for p in ports.split(":")) for name, ports in (part.split("=") for part in text.split(","))}


async def serve() -> None:
    front = Front(workers_from(os.environ.get("FRONT_WORKERS", "a=8100:8002,b=8101:8012")), Checkpoints(os.environ.get("FRONT_REDIS")))
    server, stop = make_server(front.app, HOST, FRONT_PORT), asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    jobs = [asyncio.create_task(server.serve()), asyncio.create_task(front.watch())]
    print("front ready", flush=True)
    await stop.wait()
    server.should_exit = True
    jobs[1].cancel()
    await asyncio.gather(*jobs, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(serve())
