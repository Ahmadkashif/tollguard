"""Finish drill B's file from the sealed values, by the rule written down before anybody saw them.

What it is: `sealed.yaml` in, `drill_b.yaml` out. No choice is left to me.
Why it exists in a voice agent: a test you wrote for your own defence is easy
to pass by accident. Here the numbers come from someone who didn't write the
defence.
"""
from __future__ import annotations

import random
from pathlib import Path

import yaml

from p20_production import DATA_DIR

SEALED = ("accounts", "guess_gap_s", "at_once", "premium", "seed", "master")


def finish(sealed: dict) -> dict:
    schema = yaml.safe_load((DATA_DIR / "drill_b_schema.yaml").read_text())
    for name, allowed in schema["sealed"].items():
        inside = sealed[name] in allowed if name == "premium" else allowed[0] <= sealed[name] <= allowed[1]
        if not inside:
            raise ValueError(f"{name} is outside its range")
    rng = random.Random(sealed["master"])
    return {k: sealed[k] for k in SEALED} | {k: rng.randint(*ends) for k, ends in schema["drawn"].items()} | schema["fixed"]


def write(sealed_file: Path) -> Path:
    out = DATA_DIR / "drill_b.yaml"
    out.write_text(yaml.safe_dump(finish(yaml.safe_load(sealed_file.read_text())), sort_keys=False))
    return out
