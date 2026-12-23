"""The drill on the simulated clock: each layer alone, the score, and the sealed drill's rule."""
import pytest

from p20_production.fraud import drill as drills
from p20_production.fraud.draw import finish
from p20_production.fraud.guard import LAYERS, Limits
from p20_production.fraud.weekend import simulate


def result(layers, **changes) -> dict:
    script = drills.Drill.load("a")
    return simulate(script, Limits.load(layers=layers, **changes), script.seed)


def test_nothing_stops_it_without_a_defence():
    r = result(())
    assert r["seconds_to_block"] is None and r["dollars"] > 50 and r["guesses_refused_by_lock"] == 0


def test_the_lock_stops_the_burst_and_not_the_weak_password():
    r = result(("lockout",))
    assert r["guesses_before_lock"] == 5 and r["guesses_refused_by_lock"] == 55 and r["accounts_taken"] == 1


def test_all_layers_stop_within_one_check_of_the_limit():
    limits, r = Limits.load(), result(LAYERS)
    most_a_check_costs = limits.at_once * 3.0 / 60 * 0.25
    assert limits.spend_limit <= r["dollars"] <= limits.spend_limit + most_a_check_costs + 1e-6
    assert r["false_blocks"] == [] and r["stopped_by"] == ["account"]


def test_finished_calls_only_costs_more():
    assert result(("alarm",), count_live_calls=False)["dollars"] > 2 * result(("alarm",))["dollars"]


def test_no_calls_abroad_costs_nothing():
    assert result(("lockout",), premium_off=True)["dollars"] == 0


def test_the_same_seed_gives_the_same_drill():
    assert result(LAYERS) == result(LAYERS)


def test_there_are_22_customers_and_no_number_that_exists():
    made = drills.customers(20, 240)
    assert len(made) == 22 and sum(c.mistakes > 0 for c in made) == 3
    assert all(n.startswith(("555-01", "+0")) for c in made for _, _, n in c.calls)


SEALED = {"accounts": 5, "guess_gap_s": 60, "at_once": 1, "premium": "A", "seed": 1, "master": 2}     # the lowest end of every range, not the sealed draw


def test_drill_b_is_finished_by_the_written_rule():
    made = finish(SEALED)
    assert made == finish(SEALED) and 3 <= made["found_on"] <= made["guesses"]
    assert len(drills.slow_targets(made)) == 5
    with pytest.raises(ValueError):
        finish(SEALED | {"accounts": 21})


def _log(*rows):
    names = ("at", "kind", "account", "source", "call", "by", "what")
    return [{k: v for k, v in zip(names, row) if v is not None} | {"dollars": 1.0, "reason": "ok"} for row in rows]


def test_seconds_to_block_is_empty_if_fraud_went_on_afterwards():
    from p20_production.fraud.score import score
    thief = "127.0.0.11"
    blocked = [(10, "call", "1", thief, "a"), (40, "blocked", None, None, None, None, "account 1"), (40, "call ended", "1", thief, "a", "block")]
    assert score(_log(*blocked))["seconds_to_block"] == 30
    assert score(_log(*blocked, (50, "call", "2", thief, "b"), (60, "call ended", "2", thief, "b", "phone")))["seconds_to_block"] is None


def test_the_provider_limit_counts_as_a_block_even_with_no_call_running():
    from p20_production.fraud.score import score
    log = _log((10, "call", "1", "127.0.0.11", "a"), (40, "call ended", "1", "127.0.0.11", "a", "phone"), (40.2, "blocked", None, None, None, None, "provider"))
    r = score(log)
    assert r["seconds_to_block"] == 30.2 and r["accounts_never_blocked"] == 1
