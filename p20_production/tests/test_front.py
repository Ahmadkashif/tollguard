"""The front with two stand-in workers: who gets the call, and what happens when one is gone."""
import asyncio
import json

from fastapi import FastAPI, Response

from p20_production import HOST
from p20_production.agent.front import REFUSED, RING_BACK, SILENT, STUCK_AFTER, Front, _http, workers_from
from p20_production.agent.web import make_server


class Stand:
    """The two doors of a worker, on one port."""

    def __init__(self, name: str):
        self.name, self.ready, self.busy = name, True, False
        app = FastAPI()
        app.get("/health")(lambda: {})
        app.get("/ready")(lambda: Response(status_code=200 if self.ready else 503))
        app.post("/voice")(lambda: Response(f"<{self.name}/>", headers={"X-Busy": str(int(self.busy))}))
        self.server = make_server(app, HOST, 0)

    async def start(self) -> int:
        self.task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.01)
        return self.server.servers[0].sockets[0].getsockname()[1]

    async def stop(self) -> None:
        self.server.should_exit = True
        await self.task


class Memory:
    """Enough of Redis for the ring-back list."""

    def __init__(self):
        self.lists = {}

    async def rpush(self, key, value):
        self.lists.setdefault(key, []).append(json.loads(value))


class Kept:
    """Checkpoints: one open call on each worker, one that ended well."""

    def __init__(self):
        self.redis = Memory()
        self.calls = {"1": ("a", "open"), "2": ("b", "open"), "3": ("a", "connected")}

    async def dropped(self, alive):
        return {sid: {"worker": w, "stage": s, "summary": {"about": sid}} for sid, (w, s) in self.calls.items() if s == "open" and w not in alive}

    async def keep(self, sid, worker, stage, summary):
        self.calls[sid] = (worker, stage)


async def _two():
    stands = {name: Stand(name) for name in "ab"}
    ports = {name: await s.start() for name, s in stands.items()}
    return stands, Front({name: (port, port) for name, port in ports.items()}, Kept())


async def _who(front) -> str:
    answer = await front.webhook({"CallSid": "x"})
    return answer.body.decode()[1], answer.headers["X-Busy"]


def test_calls_take_turns_and_avoid_a_worker_that_is_not_ready():
    async def work():
        stands, front = await _two()
        turns = {(await _who(front))[0] for _ in range(2)}
        stands["a"].ready = False
        only_b = {(await _who(front))[0] for _ in range(4)}
        stands["b"].ready, stands["a"].busy, stands["b"].busy = False, True, True
        nobody = await _who(front)
        for s in stands.values():
            await s.stop()
        gone = await front.webhook({"CallSid": "x"})
        return turns, only_b, nobody, gone.body.decode()
    turns, only_b, nobody, gone = asyncio.run(work())
    assert turns == {"a", "b"} and only_b == {"b"}
    assert nobody[1] == "1" and "Hangup" in gone            # still a sentence for the caller while any worker lives


def test_a_slow_worker_is_tried_before_one_that_said_no():
    async def work():
        stands, front = await _two()
        ask = front._ask

        async def slow_b(url, *rest):
            return (SILENT, "", {}) if url.endswith(f"{front.workers['b'][1]}/ready") else await ask(url, *rest)
        front._ask, stands["a"].ready, stands["a"].busy = slow_b, False, True
        got = [await _who(front) for _ in range(4)]
        for s in stands.values():
            await s.stop()
        return got
    assert asyncio.run(work()) == [("b", "0")] * 4


def test_a_crashed_worker_leaves_its_open_calls_on_the_ring_back_list_once():
    async def work():
        stands, front = await _two()
        assert await front.look() == []
        await stands["a"].stop()
        found = [await front.look() for _ in range(5)]
        await stands["b"].stop()
        return found, front.checkpoints.redis.lists[RING_BACK]
    found, ring_back = asyncio.run(work())
    assert found == [[], [], ["1"], [], []]                 # after three looks, and not twice
    assert [(r["call"], r["worker"], r["summary"]) for r in ring_back] == [("1", "a", {"about": "1"})]


def test_a_slow_worker_is_not_a_dead_one():
    """The drain drill found this: on a crowded core, callers who were being served landed on the ring-back list."""
    async def work():
        front, said = Front({"a": (1, 1)}, Kept()), [200] + [SILENT] * (STUCK_AFTER - 1) + [200] + [SILENT] * STUCK_AFTER

        async def ask(*_):
            return said.pop(0), "", {}
        front._ask = ask
        return [await front.look() for _ in range(2 * STUCK_AFTER + 1)]
    looks = asyncio.run(work())
    assert looks[:-1] == [[]] * (2 * STUCK_AFTER) and looks[-1] == ["1", "2"]


def test_silence_and_refusal_are_told_apart():
    async def work():
        async def hold(reader, writer):
            await asyncio.sleep(1)
            writer.close()
        server = await asyncio.start_server(hold, HOST, 0)
        port = server.sockets[0].getsockname()[1]
        silent = (await asyncio.to_thread(_http, f"http://{HOST}:{port}/", None, 0.1))[0]
        server.close()
        return silent, (await asyncio.to_thread(_http, f"http://{HOST}:{port}/", None, 0.5))[0]
    assert asyncio.run(work()) == (SILENT, REFUSED)


def test_a_worker_that_never_started_has_not_crashed():
    front = Front({"a": (1, 1)}, Kept())

    async def work():
        return [await front.look() for _ in range(5)]
    assert asyncio.run(work()) == [[]] * 5


def test_the_workers_list():
    assert workers_from("a=8100:8002,b=8101:8012") == {"a": (8100, 8002), "b": (8101, 8012)}
