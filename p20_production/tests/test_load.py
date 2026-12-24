"""The arithmetic of the load test, on numbers made up by hand."""
import pytest

from p20_production.load.failover import ANSWERS_AFTER, BREAK_AT, Plug
from p20_production.load.phases import capacity, growth
from p20_production.load.phones import _waits, silences


def step(calls, p95, ends=None, limit=""):
    return {"calls": calls, "p95_ms": p95, "ends": ends or {"connected": calls}, "limit": limit}


def test_capacity_is_the_last_step_that_kept_its_promise():
    assert capacity([step(1, 900), step(2, 1000), step(3, 1351)])[0] == 2
    assert capacity([step(1, 900), step(2, 1350)]) == (2, "no step failed")
    assert capacity([step(1, 900), step(2, 950, {"connected": 1, "dropped": 1})])[0] == 1


def test_a_late_generator_is_not_blamed_on_the_agent():
    fits, why = capacity([step(1, 900), step(50, 5000, limit="generator")])
    assert fits == 1 and "generator fell behind" in why


def test_growth_skips_the_warm_up():
    warm = [{"at": t, "rss_mb": 500 + t} for t in range(0, 600, 60)]
    flat = [{"at": t, "rss_mb": 1100.0} for t in range(600, 3600, 60)]
    assert abs(growth(warm + flat)["growth"]) < 1e-6
    rising = [{"at": t, "rss_mb": 1000 + (t - 600) / 30} for t in range(600, 3601, 60)]
    assert abs(growth(warm + rising)["growth"] - 0.1) < 0.001


def test_a_slow_second_sentence_shows_in_the_silence_and_not_in_the_wait():
    said, heard = [("name", 10.0), ("callback", 30.0)], [11.0, 11.02, 19.0, 19.02, 30.9]
    assert _waits(said, heard) == [{"step": "name", "ms": 1000}, {"step": "callback", "ms": 900}]
    assert silences(said, heard) == [{"step": "name", "ms": 7980}, {"step": "callback", "ms": 900}]


def test_an_answer_over_the_agents_own_voice_is_not_a_wait():
    assert _waits([("keys", 10.0)], [9.98, 10.01]) == []


def test_the_plug_ends_the_call_after_three_more_answers():
    class Leg:
        up = True

        def hang_up(self):
            self.up = False
    leg, plug = Leg(), Plug(lambda: None)
    plug.pulled_at = 1.0
    for _ in range(ANSWERS_AFTER):
        plug(leg, "answered", None)
    assert leg.up
    plug(leg, "answered", None)
    assert not leg.up and plug.done and BREAK_AT == "check_story"


def test_the_report_joins_runs_of_one_size():
    from p20_production.load.report import joined
    row = lambda ms, end="connected": {"outcome": end, "waits_ms": [{"step": "name", "ms": ms}]}
    saved = lambda calls, rows, late: {"calls": calls, "rows": rows, "generator_late_ms": late, "seconds": 100}
    one, two = joined([saved(1, [row(900)], 5), saved(2, [row(1000), row(1100)], 6), saved(1, [row(910)], 50)])
    assert (one["placed"], one["answers"], one["generator_late_ms"], one["limit"]) == (2, 2, 50, "generator")
    assert (two["calls"], two["placed"], two["worst_ms"]) == (2, 2, 1100)


def test_a_soak_ends_when_the_agent_is_dead(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from p20_production.load import phases
    placed, kept = [], []

    async def place(call):
        placed.append(call)
        if len(placed) == 2:
            raise AttributeError("a bug in our own caller")
        return {"outcome": "connected" if len(placed) <= 3 else "failed", "waits_ms": []}

    async def no_metrics(self):
        await asyncio.sleep(60)
    monkeypatch.setattr(phases, "REDIAL_S", 0.001)
    monkeypatch.setattr(phases.Sampler, "run", no_metrics)
    phones = SimpleNamespace(carrier=SimpleNamespace(latest_tick_s=0.0), place=place)
    result = asyncio.run(asyncio.wait_for(phases.run_step(phones, [{"id": "d01"}], phases.Step(2, 1, 0.0, "soak"), "", until=phases.time.monotonic() + 60, keep=lambda kind, item: kept.append(item)), 10))
    assert kept == result.rows and "caller program" in result.rows[1]["why"]
    assert result.agent_gone() and 3 + phases.GONE_AFTER <= len(placed) <= 3 + phases.GONE_AFTER + 2


@pytest.mark.parametrize("repaired", (True, False))
def test_hanging_up_after_the_agent_did(repaired):
    """The second case is a bug in P18's pretend phone company, on record. It turns red on the day P18 is repaired."""
    import asyncio
    from types import SimpleNamespace
    from websockets.exceptions import ConnectionClosedOK
    from p18_phoneagent.carrier import Carrier, Leg
    from p20_production.load.phones import SafeLeg

    class Closed:
        async def send(self, text):
            raise ConnectionClosedOK(None, None)

        async def close(self):
            pass

    async def work():
        leg = (SafeLeg if repaired else Leg)(Carrier(), "CA1", "x")
        leg.socket, leg.messages = Closed(), SimpleNamespace(stop=lambda: "stop")
        await leg._close_stream()
    if repaired:
        asyncio.run(work())
    else:
        with pytest.raises(AttributeError):
            asyncio.run(work())
