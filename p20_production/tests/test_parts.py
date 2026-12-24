"""The breaker, the backup, the meter and the pin, one at a time."""
import asyncio
import json

import pytest

from p20_production.agent.backup_voice import BackupVoice
from p20_production.agent.mocks import DELAYS
from p20_production.agent.providers import TIMEOUT_S, Breaker, FaultyVoice, SafeVoice
from p20_production.watch.meter import Meter, recount


class Quick:
    async def speak(self, text):
        return text.encode()


def test_the_breaker_opens_waits_and_tries_once():
    now = [0.0]
    b = Breaker(3, 30, lambda: now[0])
    for _ in range(3):
        assert b.may_ask()
        b.failed()
    assert b.state == "open" and not b.may_ask()
    now[0] = 30
    assert b.may_ask() and not b.may_ask()                  # one try, not everybody at once
    b.failed()
    assert b.state == "open"
    now[0] = 60
    assert b.may_ask()
    b.worked()
    assert b.state == "closed"


def test_a_slow_voice_costs_one_timeout_and_then_nothing():
    async def work():
        main, told = FaultyVoice(Quick()), []
        voice = SafeVoice(main, Quick(), 0.1, Breaker(2, 30), lambda result, s: told.append((result, s)))
        main.fault = "hang"
        for _ in range(3):
            assert await voice.speak("hello") == b"hello"
        return told
    told = asyncio.run(work())
    assert [r for r, _ in told] == ["timeout", "skipped", "skipped"] and told[1][1] < 0.05


def test_quick_errors_need_a_few_in_a_row():
    async def work():
        main, told = FaultyVoice(Quick()), []
        voice = SafeVoice(main, Quick(), 5, Breaker(2, 30), lambda result, s: told.append(result))
        main.fault = "error"
        for _ in range(3):
            assert await voice.speak("hello") == b"hello"
        return told
    assert asyncio.run(work()) == ["error", "error", "skipped"]


def test_the_time_limit_is_above_every_healthy_sentence_measured():
    assert TIMEOUT_S * 1000 > max(json.loads(DELAYS.read_text())["voice_ms"])


def test_a_caller_who_cuts_in_is_not_a_failure():
    async def work():
        main = FaultyVoice(Quick())
        main.fault = "hang"
        voice = SafeVoice(main, Quick(), 5)
        task = asyncio.create_task(voice.speak("hello"))
        await asyncio.sleep(0.02)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return voice.breaker.failures, voice.breaker.trying
    assert asyncio.run(work()) == (0, False)


def test_the_backup_voice_speaks_and_keeps_its_place_after_a_cancel():
    async def work():
        voice = BackupVoice()
        await voice.start()
        task = asyncio.create_task(voice.speak("this one is not wanted any more, please stop"))
        await asyncio.sleep(0)
        task.cancel()
        short, again = await voice.speak("Yes."), await voice.speak("Yes.")
        await voice.stop()
        return short, again
    short, again = asyncio.run(work())
    assert abs(len(short) - len(again)) < 1600 and 0.2 < len(short) / 32000 < 1.5


def test_the_meter_agrees_with_a_second_count():
    meter, said = Meter(), ["Hello there.", "What is the matter tonight?", "Is that right?"]
    for line in said:
        meter.turn(line)
    meter.brief("Earache, two days.")
    assert sum(meter.dollars(2.0, 0.5).values()) == pytest.approx(recount(said, "Earache, two days.", 2.0, 0.5))


def test_the_pinned_builds_are_on_disk():
    from p20_production.pins import check
    assert check().startswith("p18@5fea6b7-")


def test_a_saved_trace_keeps_the_stages_of_each_turn():
    from p20_production.watch.keep import short, stages
    span = lambda name, sid, begin, end, parent="", **seen: {"traceId": "t", "spanId": sid, "parentSpanId": parent, "name": name, "startTimeUnixNano": str(int(begin * 1e6)), "endTimeUnixNano": str(int(end * 1e6)),
                                                              "attributes": [{"key": k.replace("_", ".", 1), "value": v} for k, v in seen.items()]}
    call = short([span("stt", "3", 1010, 1210, "2"), span("turn", "2", 1000, 3000, "1", turn_number={"intValue": "4"}, turn_was_interrupted={"boolValue": True}, turn_first_sound_seconds={"doubleValue": 0.9}),
                  span("conversation", "1", 0, 9000, conversation_outcome={"stringValue": "transfer"})])
    assert (call["outcome"], call["turns"]) == ("transfer", [{"n": 4, "step": None, "interrupted": True, "ms": 2000, "first_sound_ms": 900, "stages": {"stt": [10, 200]}}])
    assert "stt" in stages([call]) and "tts" not in stages([call])
