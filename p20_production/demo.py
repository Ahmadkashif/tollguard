"""The demo: a thief on the dashboard, then a sick caller who still reaches the nurse.

What it is: starts the containers, runs the fraud drill while its events are
printed, then rings the agent once and plays both phones.
Why it exists in a voice agent: the two halves belong together. A provider
that stops fraud but drops the clinic's calls has only moved the damage.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time

from p20_production import OUTPUT_DIR, PACKAGE_DIR
from p20_production.stack import control

EVENTS = "demo_drill.jsonl"
DASHBOARD = "http://127.0.0.1:3020"
ATTACKERS = "127.0.0."


def _follow(stop: threading.Event) -> None:
    """Prints the thief's lines as the registrar writes them."""
    path, begin, read = OUTPUT_DIR / EVENTS, None, 0
    while not stop.is_set():
        lines = path.read_text().splitlines() if path.exists() else []
        for line in lines[read:]:
            try:
                event = json.loads(line)
            except ValueError:
                break                                       # half a line: it is still being written
            read += 1
            begin = begin or event["at"]
            if event["kind"] in ("locked", "blocked") or str(event.get("source", "")).startswith(ATTACKERS) and event["kind"] in ("login", "call"):
                print(f"{event['at'] - begin:7.1f} s  {event['kind']:<9}{event.get('what') or event.get('account', '')}", flush=True)
        time.sleep(0.5)


def the_drill(name: str) -> None:
    from p20_production.__main__ import print_score
    from p20_production.fraud import drill as drills
    from p20_production.fraud.guard import Limits
    from p20_production.fraud.score import score
    import os
    script, load, stop = drills.Drill.load(name), round(os.getloadavg()[0], 1), threading.Event()
    (OUTPUT_DIR / EVENTS).unlink(missing_ok=True)
    print(f"\nDrill {name} runs for {script.length_s / 60:.0f} minutes. Watch the money at {DASHBOARD}\n")
    thread = threading.Thread(target=_follow, args=(stop,), daemon=True)
    thread.start()
    try:
        events = control.drill(name, None, "all", "gateway", EVENTS, script.length_s)
    finally:
        stop.set()
        thread.join()
    limits = Limits.load()
    print_score({"drill": name, "seed": script.seed, "layers": limits.layers, "load": load} | score(events), limits)


def the_call(sound: bool, mock: bool) -> None:
    print("\nNow the clinic's phone line. Getting the models ready...", flush=True)
    control.agent_up(mock)
    control.load("one_call", quiet=False)
    for who in ("caller", "nurse"):
        path = OUTPUT_DIR / f"demo_{who}.wav"
        if sound and path.exists() and shutil.which("aplay"):
            print(f"playing the {who}'s phone")
            subprocess.run(["aplay", "-q", str(path)], check=False)
        elif path.exists():
            print(f"the {who}'s phone: {path.relative_to(PACKAGE_DIR.parent)}")


def run(drill: bool = True, call: bool = True, name: str = "a", sound: bool = True, mock: bool = False) -> None:
    control.up()
    if drill:
        the_drill(name)
    if call:
        the_call(sound, mock)
    print(f"\nThe containers stay up: {DASHBOARD}. Stop them with ./vl -m p20_production down")
