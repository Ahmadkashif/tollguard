"""Whole calls through the service with mocks: P18's carrier outside, the worker inside, all on 127.0.0.1."""
import asyncio
import json
import re
import urllib.error
import urllib.request

import pytest
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from p18_phoneagent.callers import load_calls, prepare
from p20_production import HOST
from p20_production.agent.mocks import ANSWERS, MockModels
from p20_production.agent.worker import BUSY, Worker, WorkerSettings
from p20_production.agent.web import make_server
from p20_production.load.phones import Phones

QUICK_TALK = 0.01                       # seconds per letter: the calls run in real time, so the words are short
FAST = {"stt_ms": [5], "voice_ms": [5]}
CALLS = [c for c in load_calls("dev") if not c.get("cuts_in") and not c.get("danger")]


class Backup:
    def __init__(self):
        self.said = []

    async def speak(self, text: str) -> bytes:
        from p20_production.agent.mocks import tone
        self.said.append(text)
        return tone(text[:10])


class Stack:
    """A worker and the phones, for one test."""

    def __init__(self, **changes):
        self.changes, self.seen, self.backup = changes, InMemorySpanExporter(), Backup()

    async def __aenter__(self):
        async with asyncio.timeout(5):
            self.phones = await Phones("", 0).__aenter__()
            settings = WorkerSettings(mock=True, show_events=True, chaos=True, carrier=f"ws://{HOST}:{self.phones.port}", **self.changes)
            self.worker = Worker(settings, MockModels((BUSY,), FAST, QUICK_TALK), self.backup, SimpleSpanProcessor(self.seen))
            self.servers = [make_server(self.worker.media_app, HOST, 0), make_server(self.worker.web_app, HOST, 0)]
            self.tasks = [asyncio.create_task(s.serve()) for s in self.servers]
            while not all(s.started for s in self.servers):
                await asyncio.sleep(0.01)
            media, self.web = (s.servers[0].sockets[0].getsockname()[1] for s in self.servers)
            object.__setattr__(settings, "media_port", media)
            self.phones.webhook = f"http://{HOST}:{media}/voice"
        return self

    async def __aexit__(self, *_):
        await self.phones.__aexit__()
        for server in self.servers:
            server.should_exit = True
        await asyncio.gather(*self.tasks)

    async def get(self, path: str, post: bool = False) -> tuple[int, str]:
        def ask():
            try:
                with urllib.request.urlopen(urllib.request.Request(f"http://{HOST}:{self.web}{path}", b"" if post else None), timeout=3) as answer:
                    return answer.status, answer.read().decode()
            except urllib.error.HTTPError as error:
                return error.code, error.read().decode()
        return await asyncio.get_running_loop().run_in_executor(None, ask)


async def _evening() -> dict:
    """Two calls, a third that finds no place, and a stop while both are going on."""
    async with Stack(admit=2) as s:
        two = [asyncio.create_task(s.phones.place(c)) for c in CALLS[:2]]
        await asyncio.sleep(1.0)
        full, third = await s.get("/ready"), await s.phones.place(CALLS[2])
        leaving = asyncio.create_task(s.worker.drain())
        await asyncio.sleep(0.1)
        draining, late = await s.get("/ready"), await s.phones.place(CALLS[2])
        rows = [await t for t in two]
        clean = await asyncio.wait_for(leaving, 6)
        await asyncio.sleep(0.3)
        return {"full": full, "third": third, "draining": draining, "late": late, "rows": rows, "clean": clean, "health": (await s.get("/health"))[0], "metrics": (await s.get("/metrics"))[1],
                "spans": s.seen.get_finished_spans(), "legs": len(s.phones.carrier.legs), "places": s.worker.places}


async def _broken_voice(fault: str) -> dict:
    async with Stack(voice_timeout_s=0.3) as s:
        assert (await s.get(f"/chaos/voice/{fault}", post=True))[0] == 200
        row = await s.phones.place(CALLS[0])
        return {"row": row, "said": s.backup.said, "state": s.worker.voice.breaker.state}


@pytest.fixture(scope="module")
def seen() -> dict:
    """All whole calls of this file at once, because a call takes as long as a call takes."""
    prepare(CALLS[:3])

    async def work():
        evening, hang, error = await asyncio.gather(_evening(), _broken_voice("hang"), _broken_voice("error"))
        await asyncio.sleep(0.3)
        return evening | {"hang": hang, "error": error, "left": [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]}
    return asyncio.run(work())


def test_whole_calls_reach_the_nurse_and_leave_nothing_behind(seen):
    assert [r["outcome"] for r in seen["rows"]] == ["connected"] * 2 and all(len(r["waits_ms"]) >= 4 for r in seen["rows"])
    assert seen["places"] == {} and seen["legs"] == 0
    assert seen["left"] == []


def test_a_nurse_who_presses_1_during_the_brief_leaves_nothing_behind():
    """The one-hour soak found this. The brief went on playing to a closed line, forever."""
    prepare(CALLS[:1])

    async def work():
        async with Stack() as s:
            async def early(leg, nurse):
                while not leg.heard_at:
                    await asyncio.sleep(0.02)
                await leg.press("1")
            s.phones._press_when_quiet = early
            row = await s.phones.place(CALLS[0])
            await asyncio.sleep(1.5)
            return row["outcome"], [t for t in asyncio.all_tasks() - {asyncio.current_task()} if "nurse" in repr(t.get_coro()) or "asgi" in repr(t.get_coro())]
    assert asyncio.run(work()) == ("connected", [])


def test_the_metrics_and_the_trace_tell_the_same_story(seen):
    assert 'agent_calls_total{outcome="connected"} 2.0' in seen["metrics"] and 'agent_calls_total{outcome="busy"} 2.0' in seen["metrics"]
    names = [s.name for s in seen["spans"]]
    assert names.count("conversation") == 2 and names.count("warm_transfer") == 2 and {"stt", "playback", "turn_detection"} <= set(names)
    roots = {s.context.trace_id for s in seen["spans"] if s.name == "conversation"}
    assert {s.context.trace_id for s in seen["spans"]} == roots
    turns = sum(n == "turn" for n in names)
    assert f'agent_stage_seconds_count{{stage="end of turn"}} {float(turns)}' in seen["metrics"]


def test_no_person_in_traces_or_metrics(seen):
    text, words = (seen["metrics"] + "".join(s.to_json() for s in seen["spans"])).lower(), ["nora", "quill", "555-0123", "1983", *ANSWERS.values()]
    for call in CALLS[:2]:
        truth = call["truth"]
        words += [*truth["name"].split(), truth["callback"], truth["birth_date"], call["caller_id"], truth["opening"]]
    inside = lambda w: re.search(rf"(?<![0-9a-f.]){w}(?![0-9a-f])" if w.isdigit() else re.escape(w), text)    # a random trace id can hold any four digits
    found = {w: text[max(0, hit.start() - 60):][:120] for w in words if w and len(w) > 3 and (hit := inside(w.lower()))}
    assert not found


def test_one_call_too_many_hears_a_sentence_and_is_let_go(seen):
    assert seen["full"][0] == 503 and json.loads(seen["full"][1])["why"] == ["full"]
    assert seen["third"]["outcome"] == "busy" and seen["third"]["greeting_ms"] is not None


def test_draining_refuses_new_calls_and_finishes_the_old_ones(seen):
    assert seen["draining"][0] == 503 and "draining" in json.loads(seen["draining"][1])["why"]
    assert seen["late"]["outcome"] == "busy" and seen["clean"] and seen["health"] == 200


@pytest.mark.parametrize("fault", ["hang", "error"])
def test_the_backup_voice_takes_over_and_the_call_goes_on(seen, fault):
    assert seen[fault]["row"]["outcome"] == "connected" and seen[fault]["said"]


def test_chaos_is_closed_unless_asked_for():
    async def work():
        async with Stack() as s:
            object.__setattr__(s.worker.settings, "chaos", False)
            return (await s.get("/chaos/voice/hang", post=True))[0], s.worker.main.fault
    assert asyncio.run(work()) == (404, "ok")


def test_a_stream_nobody_announced_is_closed():
    async def work():
        async with Stack() as s:
            leg = s.phones.carrier.new_leg("anonymous")
            from p18_phoneagent.handoff import stream_twiml
            await leg.follow(stream_twiml(f"ws://{HOST}:{s.worker.settings.media_port}/media", role="caller", call="made-up"))
            await asyncio.sleep(0.5)
            return s.worker.places, leg.reader.done()
    assert asyncio.run(work()) == ({}, True)
