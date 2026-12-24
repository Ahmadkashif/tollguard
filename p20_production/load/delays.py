"""How long the real speech-to-text and voice took, saved for the mocks.

What it is: speech-to-text times come from P18's 30 saved test calls. P18
timed the voice only once in those, so the voice is timed here, on sentences
those calls really needed.
Why it exists in a voice agent: a mock that always waits 200 ms hides the
slow tail, and the slow tail is what callers complain about.
"""
from __future__ import annotations

import json
import os
import re
import time

from p20_production import DATA_DIR, PACKAGE_DIR, SHARED_CORES

SOURCE = PACKAGE_DIR.parent.parent / "p18-warmpass" / "p18_phoneagent" / "outputs" / "calls_test.jsonl"


def sentences(rows: list[dict], count: int) -> list[str]:
    """Whole sentences from the read-backs, evenly picked, none twice."""
    seen = {s.strip(): None for r in rows for t in r["turns"] for s in re.split(r"(?<=[.?!])\s+", t["said"]) if re.search(r"\d|I have|is that right", s, re.I)}
    seen = list(seen)
    return seen[::max(1, len(seen) // count)][:count]


def measure(count: int = 30, threads: int = 4) -> dict:
    from p16_agent.voice import Kokoro
    rows, voice, voice_ms = [json.loads(line) for line in SOURCE.read_text().splitlines()], Kokoro(threads=threads), []
    voice._line_audio("This one is not counted.", None)
    load = os.getloadavg()[0]
    for text in sentences(rows, count):
        begin = time.perf_counter()
        voice._line_audio(text, None)
        voice_ms.append(round((time.perf_counter() - begin) * 1000))
    stt = [t["stt_ms"] for r in rows for t in r["turns"] if t["stt_ms"] > 0]
    return {"stt_from": "P18 outputs/calls_test.jsonl at 5fea6b7, 30 calls", "voice_from": f"{len(voice_ms)} sentences through Kokoro with {threads} threads, load {load:.1f}, {SHARED_CORES}", "stt_ms": stt, "voice_ms": voice_ms}


def main(count: int, threads: int) -> None:
    import numpy as np
    made = measure(count, threads)
    (DATA_DIR / "delays.json").write_text(json.dumps(made) + "\n")
    for name in ("stt_ms", "voice_ms"):
        print(f"{name:<9} n {len(made[name]):>4}  p10 {np.percentile(made[name], 10):>6.0f}  p50 {np.percentile(made[name], 50):>6.0f}  p90 {np.percentile(made[name], 90):>6.0f}  worst {max(made[name]):>6}")
    print(made["voice_from"])
