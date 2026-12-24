"""Which code is being hardened: P18 at one commit, and the four builds it needs.

What it is: a hash of every source file of the five packages, made from git
and checked against the files on disk before a run. The pattern is P19's.
Why it exists in a voice agent: a load test belongs to one version. If the
agent changes next door, the old numbers must not pass as the new ones.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from p20_production import PACKAGE_DIR

PIN_FILE = PACKAGE_DIR / "pin.json"
PROJECTS_DIR = PACKAGE_DIR.parent.parent
PACKAGES = {"p18_phoneagent": ("p18-warmpass", "5fea6b7"), "p16_agent": ("p16-lockline", "cac4366"), "p10_clinicbrain": ("p10-nightdesk", "b177127"),
            "p03_endpointer": ("p03-cutcue", "b747541"), "p01_phoneline": ("p01-toneline", "16e53a2")}
SOURCES = (".py", ".json", ".jsonl", ".yaml", ".md", ".html")
LEFT_OUT = {"outputs", "tests", "__pycache__"}


def _counts(name: str) -> bool:
    return Path(name).suffix in SOURCES and not LEFT_OUT & set(Path(name).parts)


def _one(hashes: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def on_disk(package: str) -> str:
    import importlib.util
    home = Path(importlib.util.find_spec(package).submodule_search_locations[0])
    return _one({p.relative_to(home).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in home.rglob("*") if p.is_file() and _counts(p.relative_to(home).as_posix())})


def committed(package: str) -> str:
    repo, commit = PACKAGES[package]
    git = ["git", "-C", str(PROJECTS_DIR / repo)]
    names = [n for n in subprocess.run([*git, "ls-tree", "-r", "--name-only", commit, "--", package], capture_output=True, text=True, check=True).stdout.splitlines()]
    names = [n for n in names if _counts(n.split("/", 1)[1])]
    return _one({n.split("/", 1)[1]: hashlib.sha256(subprocess.run([*git, "show", f"{commit}:{n}"], capture_output=True, check=True).stdout).hexdigest() for n in names})


def make() -> dict:
    return {package: {"repo": repo, "commit": commit, "sha256": committed(package)} for package, (repo, commit) in PACKAGES.items()}


def check() -> str:
    """Returns the short name kept in every result, or stops the run."""
    pin = json.loads(PIN_FILE.read_text())
    moved = [package for package, entry in pin.items() if on_disk(package) != entry["sha256"]]
    if moved:
        raise SystemExit(f"not the pinned version: {', '.join(moved)}. Nothing was run")
    return f"p18@{pin['p18_phoneagent']['commit']}-{_one(pin)[:8]}"
