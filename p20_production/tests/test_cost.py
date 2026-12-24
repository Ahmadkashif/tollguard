"""The cost model's sums, by hand."""
import pytest

from p20_production.cost import SERVER_DOLLARS, even_at, month, servers

EACH = {"inbound": 0.01, "stt": 0.005, "tts": 0.015, "model_in": 0.001}


def test_a_month_by_hand():
    r = month(10_000, 2, EACH)
    assert r["services"] == pytest.approx(310) and r["servers"] == 2           # 1.67 calls at once, with spare
    assert r["own"] == pytest.approx(110 + 2 * SERVER_DOLLARS)


def test_more_minutes_need_more_servers_and_there_are_always_two():
    assert servers(10, 5) == 2 and servers(100_000, 2) == 9                    # 16.7 calls at once


def test_the_break_even_point_really_is_one():
    even = even_at(5, EACH)
    assert month(even, 5, EACH)["own"] < month(even, 5, EACH)["services"]
    assert month(even - 500, 5, EACH)["own"] >= month(even - 500, 5, EACH)["services"]
