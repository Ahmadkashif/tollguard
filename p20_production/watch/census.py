"""Every minute, a count of what the event loop is still holding.

What it is: the live tasks by the function they began in, the stacks
that many of them share, and which lines of code hold more memory at minute 10 than at
minute 2. It stops the worker before the memory limit does.
Why it exists in a voice agent: a leak shows after an hour, and by then the
process is dead. A census taken while it grows can still name the lines.
"""
from __future__ import annotations

import asyncio
import gc
import json
import os
import signal
import time
import tracemalloc
from collections import Counter
from pathlib import Path

EVERY_S = 60.0
FIRST_MIN, LAST_MIN = 2, 10
COLLECT_MIN = 14                        # the callers of a 10-minute run have left. Now: is the rest stuck, or only not collected yet?
STOP_AT_MB = 1500
FRAMES, LINES = 3, 10


def rss_mb() -> float:
    return int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6


def began_in(task: asyncio.Task) -> str:
    return getattr(task.get_coro(), "__qualname__", type(task.get_coro()).__name__)


def waits_in(task: asyncio.Task) -> list[str]:
    """The innermost frames. `get_stack` shows only the outermost one of a waiting task, so the awaits are followed too."""
    frames, step = [], task.get_coro()
    while step is not None:
        if frame := getattr(step, "cr_frame", None):
            frames.append(f"{Path(frame.f_code.co_filename).name}:{frame.f_lineno} {frame.f_code.co_name}")
        step = getattr(step, "cr_await", None)
    return frames[-FRAMES:]


def census() -> dict:
    tasks = asyncio.all_tasks()
    groups = Counter(began_in(t) for t in tasks)
    largest = groups.most_common(1)[0][0]
    stacks = Counter(began_in(t) + ": " + " < ".join(reversed(waits_in(t))) for t in tasks)
    return {"rss_mb": round(rss_mb()), "tasks": len(tasks), "groups": dict(groups.most_common(15)), "largest": largest, "stacks": dict(stacks.most_common(12)), "full_collections": gc.get_stats()[2]["collections"]}


# [S18] Two counts and a difference. The lines that grew are the ones to read.
async def watch(path: Path, stop=lambda: os.kill(os.getpid(), signal.SIGKILL), every_s: float = EVERY_S, memory: bool = False) -> None:
    """`memory` also compares the memory line by line. That makes the agent several times slower."""
    def note(row: dict) -> None:
        with open(path, "a") as file:
            file.write(json.dumps(row) + "\n")
    if memory:
        tracemalloc.start(1)
    first, begin, minute = None, time.monotonic(), 0
    while True:
        await asyncio.sleep(every_s)
        minute += 1
        note({"minute": minute, "at_s": round(time.monotonic() - begin)} | census())
        if memory and minute == FIRST_MIN:
            first = tracemalloc.take_snapshot()
        full = rss_mb() > STOP_AT_MB
        if first and (minute == LAST_MIN or full):
            grown = tracemalloc.take_snapshot().compare_to(first, "lineno")[:LINES]
            note({"minute": minute, "grown": [{"line": "/".join(str(g.traceback[0].filename).split("/")[-2:]) + f":{g.traceback[0].lineno}", "mb": round(g.size_diff / 1e6, 1), "blocks": g.count_diff} for g in grown]})
            tracemalloc.stop()
            first = None
        if minute == COLLECT_MIN or full:
            note({"minute": minute, "collected": gc.collect()} | census())
        if full:
            note({"minute": minute, "stopped": f"over {STOP_AT_MB} MB"})
            stop()
            return
