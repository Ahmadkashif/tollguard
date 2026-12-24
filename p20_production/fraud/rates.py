"""Phone numbers and what they cost, from a table of invented rates.

What it is: one function that turns what was dialled into one clean form or
refuses it, and a lookup by longest prefix.
Why it exists in a voice agent: every rule about money starts with "which
number is this really?". A rule that reads the number as typed can be fooled
by a space.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from functools import lru_cache

import yaml

from p20_production import DATA_DIR

SEPARATORS = re.compile(r"[ .()-]")
ORDINARY = re.compile(r"55501[0-9]{2}")                 # 555-01xx: kept free for fiction
FICTIONAL_ABROAD = re.compile(r"\+0[0-9]{6,12}")        # no country code starts with 0, so nobody owns these


@dataclass(frozen=True)
class Rate:
    prefix: str
    name: str
    kind: str                           # local or abroad
    dollars_per_minute: float


@lru_cache(maxsize=1)
def table() -> tuple[Rate, ...]:
    with open(DATA_DIR / "rates.csv", newline="") as file:
        return tuple(Rate(r["prefix"], r["name"], r["class"], float(r["dollars_per_minute"])) for r in csv.DictReader(file))


@lru_cache(maxsize=1)
def always_allowed() -> frozenset[str]:
    numbers = yaml.safe_load((DATA_DIR / "always_allowed.yaml").read_text()).values()
    return frozenset(SEPARATORS.sub("", str(n)) for n in numbers)


# [S9] Clean first, then compare whole numbers. A prefix or "contains" test here would be a hole in the block.
def normalise(dialled: str) -> str | None:
    """The one clean form, or None for anything that is not exactly a number this build knows."""
    number = SEPARATORS.sub("", dialled)
    known = number in always_allowed() or ORDINARY.fullmatch(number) or FICTIONAL_ABROAD.fullmatch(number)
    return number if known else None


def rate_for(number: str) -> Rate | None:
    fits = [r for r in table() if number.startswith(r.prefix)]
    return max(fits, key=lambda r: len(r.prefix), default=None)


def rate_named(name: str) -> Rate:
    return next(r for r in table() if r.name == name)
