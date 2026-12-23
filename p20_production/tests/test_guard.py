"""The defences at their edges, with a clock made of plain numbers."""
import pytest

from p20_production.fraud.guard import FileStore, Guard, Limits
from p20_production.fraud.rates import always_allowed, normalise, rate_for

NOW = 1_800_000_000.0
PREMIUM, NURSE = "+08000001", "555-0100"


def guard(**changes) -> Guard:
    return Guard(Limits.load(**changes))


def start(g: Guard, call: str, number: str, now: float, account: str = "2002") -> None:
    decision = g.may_call(account, number, now)
    assert decision.allowed, decision.reason
    g.call_started(call, account, decision, now)


def test_the_fifth_failure_locks_and_the_fourth_does_not():
    g = guard()
    for i in range(4):
        assert g.login_failed("2001", "127.0.0.11", NOW + i) == []
    assert not g.locked("2001", "127.0.0.99", NOW + 4)
    assert g.login_failed("2001", "127.0.0.11", NOW + 4) == ["account 2001", "address 127.0.0.11"]
    assert g.locked("2001", "127.0.0.99", NOW + 5) and g.locked("9999", "127.0.0.11", NOW + 5)
    assert not g.locked("2001", "127.0.0.99", NOW + 4 + g.limits.lock_s)


def test_slow_guesses_stay_under_the_window():
    g = guard()
    assert all(g.login_failed("2001", "127.0.0.11", NOW + i * 76) == [] for i in range(40))


def test_an_attacker_cannot_lock_the_customer_out():
    g = guard()
    g.login_worked("2001", "127.0.1.5")
    for i in range(9):
        g.login_failed("2001", "127.0.0.11", NOW + i)
    assert g.locked("2001", "127.0.0.11", NOW + 9) and not g.locked("2001", "127.0.1.5", NOW + 9)


def test_spend_counts_the_call_that_is_still_going():
    g = guard()
    start(g, "a", PREMIUM, NOW)
    assert g.spend(NOW + 30, "2002") == pytest.approx(1.5)
    assert g.spend(NOW + 30, "2002", live=False) == 0
    assert g.call_ended("a", NOW + 60) == pytest.approx(3.0)
    assert g.spend(NOW + 61, "2002") == pytest.approx(3.0)
    assert g.spend(NOW + 61 + 86_400, "2002") == 0


def test_the_alarm_blocks_at_the_limit_and_names_the_calls_to_end():
    g = guard()
    start(g, "a", PREMIUM, NOW)
    assert g.alarms(NOW + 199.9) == [] and g.must_end() == []
    assert g.alarms(NOW + 200)[0][0] == "account 2002"
    assert g.must_end() == ["a"] and g.may_call("2002", PREMIUM, NOW + 201).reason == "account blocked"
    assert g.alarms(NOW + 201) == []                        # one alarm, not one every tick


def test_counting_only_finished_calls_is_late():
    g = guard(count_live_calls=False, layers=("alarm",))
    start(g, "a", PREMIUM, NOW)
    assert g.alarms(NOW + 3600) == []
    g.call_ended("a", NOW + 3600)
    assert g.alarms(NOW + 3600)[0][1] == pytest.approx(180)


def test_call_limits():
    g = guard()
    for i in range(3):
        start(g, str(i), PREMIUM, NOW + i)
    assert g.may_call("2002", PREMIUM, NOW + 3).reason == "too many calls at once"
    for i in range(3):
        g.call_ended(str(i), NOW + 4)
    for i in range(3, 6):
        start(g, str(i), PREMIUM, NOW + 5)
        g.call_ended(str(i), NOW + 5)
    assert g.may_call("2002", PREMIUM, NOW + 6).reason == "too many calls a minute"
    assert g.may_call("2002", PREMIUM, NOW + 66).allowed


def test_the_provider_limit_stops_calls_abroad_and_not_local_ones():
    g = guard()
    for i in range(3):
        start(g, str(i), PREMIUM, NOW, account=str(3000 + i))
    assert g.alarms(NOW + 166) == []
    assert [w for w, _ in g.alarms(NOW + 167)] == ["provider"]
    assert len(g.must_end()) == 3
    assert not g.may_call("1001", "+01000001", NOW + 168).allowed and g.may_call("1001", "555-0142", NOW + 168).allowed


def test_a_block_never_stops_the_nurse_and_still_meters_the_call():
    g = guard()
    g.block("2002", NOW)
    start(g, "n", NURSE, NOW)
    g.state["provider_blocked_at"] = NOW
    assert g.must_end() == [] and g.may_call("2002", "911", NOW).allowed
    assert g.call_ended("n", NOW + 60) == pytest.approx(0.01)
    assert g.spend(NOW + 61, "2002") == pytest.approx(0.01) and g.spend(NOW + 61, "2002", always=False) == 0


@pytest.mark.parametrize("dialled", [
    "555-0100#+08000001", "555-0100;x=1", "555-0100,08000001", "555-01001", "5550100 0", "+05550100", "+0 555 0100", "0555-0100", "1555-0100",
    "+0911", "911 1", "9110", "91 11", "sip:5550100", "+08000001", "+0 8 000 001", "(+08) 000-001", "५५५0100", "555\u20110100", "5550100\n", "", "+", " "])
def test_a_blocked_account_reaches_nothing_with_a_disguised_number(dialled):
    g = guard()
    g.block("2002", NOW)
    decision = g.may_call("2002", dialled, NOW)
    assert not decision.allowed and not decision.always


def test_only_separators_are_forgiven():
    assert {normalise(n) for n in ("555-0100", "555 0100", "(555) 0100", "555.0100")} == {"5550100"}
    assert always_allowed() == {"5550100", "911"}
    assert normalise("+15550100") is None and normalise("+4420000000") is None       # numbers somebody could own


def test_the_longest_prefix_sets_the_rate():
    assert rate_for("+08000001").name == "premium B" and rate_for("+05000001") is None
    assert guard().may_call("1001", "+05000001", NOW).reason == "no rate for it"


def test_a_restart_remembers_the_spend(tmp_path):
    store = FileStore(tmp_path / "guard.json")
    before = Guard(Limits.load(), store)
    start(before, "a", PREMIUM, NOW)
    before.call_ended("a", NOW + 180)
    start(before, "b", PREMIUM, NOW + 180)
    after = Guard(Limits.load(), store)
    assert after.spend(NOW + 180, "2002") == pytest.approx(9.0)
    assert after.alarms(NOW + 200)[0][0] == "account 2002" and after.must_end() == ["b"]


def test_a_block_holds_until_somebody_lifts_it():
    g = guard()
    g.block("2002", NOW)
    assert not g.may_call("2002", PREMIUM, NOW + 10 * 86_400).allowed
    g.lift("2002")
    assert g.may_call("2002", PREMIUM, NOW + 10 * 86_400).allowed
