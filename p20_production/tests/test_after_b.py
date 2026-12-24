"""The runs made on the simulated clock around drill B."""
import json

from p20_production import OUTPUT_DIR
from p20_production.after_b import script_b
from p20_production.fraud import drill as drills


def test_the_seeds_run_the_official_script():
    assert script_b() == drills.Drill.load("b")


def test_the_extra_changes_only_the_addresses():
    ours, official = script_b(19), drills.Drill.load("b")
    assert len({t.source for t in ours.targets}) == 19 and len({t.source for t in official.targets}) == 11
    strip = lambda d: [(t.account, t.guess_gap_s, t.guesses, t.found_on, t.start_s, t.calls) for t in d.targets]
    assert strip(ours) == strip(official) and ours.passwords == official.passwords


def test_the_extra_is_labelled_in_what_it_leaves_behind():
    assert "RUN AFTER SEEING B" in (OUTPUT_DIR / "run_b_extra_after_seeing_b.txt").read_text()
    assert all(json.loads(line)["what"] == "extra" for line in (OUTPUT_DIR / "after_b_extra.jsonl").read_text().splitlines())
