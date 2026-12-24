"""The census must name a leak, and stop the worker before the memory limit does."""
import asyncio
import json

from p20_production.watch import census


def test_the_census_names_what_is_stuck_and_what_grew(tmp_path, monkeypatch):
    path, stopped, held = tmp_path / "census.jsonl", [], []

    async def stuck():
        held.append(bytearray(200_000))
        await asyncio.Event().wait()

    async def work():
        watching = asyncio.create_task(census.watch(path, lambda: stopped.append(True), 0.05, memory=True))
        await asyncio.sleep(0.13)
        kept = [asyncio.create_task(stuck()) for _ in range(20)]
        await asyncio.sleep(0.3)
        monkeypatch.setattr(census, "STOP_AT_MB", 1)
        await asyncio.wait_for(watching, 5)
        for task in kept:
            task.cancel()
    asyncio.run(work())
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert any("collected" in r for r in rows)
    last, grown = [r for r in rows if "groups" in r][-1], next(r for r in rows if "grown" in r)["grown"]
    assert last["groups"][last["largest"]] == 20 and "stuck" in last["largest"] and any("test_census.py" in s for s in last["stacks"])
    assert "test_census.py" in grown[0]["line"] and grown[0]["mb"] > 3
    assert stopped == [True] and "stopped" in rows[-1]
