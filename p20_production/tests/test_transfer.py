"""A caller who hangs up while the nurse's phone rings must leave nothing behind."""
import asyncio
from types import SimpleNamespace

import pytest

from p18_phoneagent.handoff import WarmTransfer
from p20_production.agent.transfer import TidyTransfer

SAID = dict(symptom="ankle swollen", duration="4 hours", breathing="no", chest_pain="no", bleeding="no", name="Lena Bostwick", birth_date="May 13 1950", callback="yes")
SUMMARY = {name: {"value": value, "status": "confirmed"} for name, value in SAID.items()}


async def _nothing(*args):
    return b"\0" * 320


async def cut_off_while_ringing(kind) -> int:
    transfer = kind(SimpleNamespace(create_call=_nothing, update_call=_nothing), "ws://x", SimpleNamespace(show=lambda **k: None), SimpleNamespace(speak=_nothing), "+15550100")
    job = asyncio.create_task(transfer.run("CA1", "one", SUMMARY, 0.0))
    await asyncio.sleep(0.05)
    assert not job.done()
    job.cancel()
    await asyncio.gather(job, return_exceptions=True)
    await asyncio.sleep(0.01)
    left = asyncio.all_tasks() - {asyncio.current_task()}
    for task in left:
        task.cancel()
    return len(left)


@pytest.mark.parametrize("kind, left", [(TidyTransfer, 0), (WarmTransfer, 3)])
def test_a_call_that_ends_while_the_nurses_phone_rings(kind, left):
    """The second line is P18's bug, on record. It turns red on the day P18 is repaired."""
    assert asyncio.run(cut_off_while_ringing(kind)) == left


def test_a_nurse_who_presses_1_still_gets_the_call():
    async def work():
        transfer = TidyTransfer(SimpleNamespace(create_call=_nothing, update_call=_nothing), "ws://x", SimpleNamespace(show=lambda **k: None), SimpleNamespace(speak=_nothing), "+15550100")
        job = asyncio.create_task(transfer.run("CA1", "one", SUMMARY, 0.0))
        for step in (transfer.picked_up, transfer.briefed, transfer.accepted):
            await asyncio.sleep(0.01)
            step.set()
        return await asyncio.wait_for(job, 2)
    assert asyncio.run(work()) == "connected"
