"""The hour of calls, judged from the saved run. The target was set in the plan before the first one."""
import json

import pytest

from p20_production import OUTPUT_DIR
from p20_production.load.phases import growth

FINAL = OUTPUT_DIR / "load_soak_fourth.jsonl"
MOST_GROWTH = 0.05                      # section e of the plan: after minute 10


@pytest.fixture(scope="module")
def hour() -> dict:
    return json.loads(FINAL.read_text().splitlines()[-1])


@pytest.mark.xfail(strict=True, reason="missed: the fitted line rose 14.2% from minute 10 on, and the target is under 5%. Tasks stayed level and 5 were left. "
                   "Memory swings between about 650 and 1350 MB, and neither end rose, but that was seen after the run and does not change the target")
def test_memory_stays_level_for_an_hour(hour):
    assert growth(hour["samples"])["growth"] < MOST_GROWTH


def test_no_task_is_left_when_everybody_has_left():
    text = (OUTPUT_DIR / "run_load_soak_fourth.txt").read_text()
    assert "\nagent_tasks 5.0\n" in text and "\nagent_active_calls 0.0\n" in text


def test_the_first_two_hours_failed_and_are_kept():
    for name in ("load_soak_mock", "load_soak_after_fix"):
        assert growth(json.loads((OUTPUT_DIR / f"{name}.jsonl").read_text().splitlines()[-1])["samples"])["growth"] > 1
