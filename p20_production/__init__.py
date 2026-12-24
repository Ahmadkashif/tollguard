"""Tollguard (P20): P18's phone agent in production, and the fraud drill that attacks its phone accounts.

What it is: constants shared by every module: addresses, paths, seeds.
Why it exists in a voice agent: a phone agent has a phone account, and a
stolen phone account can run up a bill all weekend while nobody watches.
"""
from pathlib import Path

HOST = "127.0.0.1"                      # nothing in this build is published anywhere else
SEED = 20
PACKAGE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = PACKAGE_DIR / "outputs"
DATA_DIR = PACKAGE_DIR / "data"
SHARED_CORES = "8 logical CPUs that share physical cores with other work"
