"""Break the voice while the agent is speaking, and time the silence in the caller's ear.

What it is: one call a round, next to the worker. In the middle of the first
read-back the main voice breaks. The caller stays for three more answers.
Then the voice is repaired and the next round waits until the breaker lets
one sentence try it again.
Why it exists in a voice agent: "we have a fallback" is a line in a diagram
until somebody pulls the plug and listens.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
import urllib.request

from p20_production import HOST, OUTPUT_DIR, SHARED_CORES
from p20_production.agent.providers import OPEN_S
from p20_production.load.one_call import Ear, save
from p20_production.load.phases import read_metrics
from p20_production.load.phones import CONTROL_PORT, Phones
from p20_production.load.run import quiet_callers

BREAK_AT = "check_story"                # the first sentence that is made live in every call
ANSWERS_AFTER = 3
TARGET_S = 2.0                          # section e of the plan
INTO_THE_SENTENCE_S = 0.5


def set_voice(web_port: int, fault: str) -> None:
    urllib.request.urlopen(urllib.request.Request(f"http://{HOST}:{web_port}/chaos/voice/{fault}", method="POST"), timeout=3).read()


class Plug:
    """Watches one call. Pulls the plug while the agent can be heard, and ends the call three answers later."""

    def __init__(self, pull, answers_after: int = ANSWERS_AFTER):
        self.answers_after, self.pull, self.pulled_at, self.answers, self.done, self.job = answers_after, pull, None, 0, False, None

    def __call__(self, leg, kind: str, data) -> None:
        if kind == "speaking" and data == BREAK_AT and self.job is None:
            self.job = asyncio.create_task(self._pull())
        elif kind == "answered" and self.pulled_at:
            self.answers += 1
            if self.answers > self.answers_after and leg.up:
                self.done = True
                leg.hang_up()

    async def _pull(self) -> None:
        await asyncio.sleep(INTO_THE_SENTENCE_S)
        await asyncio.get_running_loop().run_in_executor(None, self.pull)
        self.pulled_at = time.monotonic()


# [S19] The number that matters is the longest silence, not the time the breaker took.
async def one_round(phones: Phones, call: dict, fault: str, web_port: int, sound: str = "", answers_after: int = ANSWERS_AFTER) -> dict:
    voices = lambda: {k: v for k, v in read_metrics(f"http://{HOST}:{web_port}/metrics").items() if k.startswith("agent_voice_sentences_total")}
    before, plug = voices(), Plug(lambda: set_voice(web_port, fault), answers_after)
    ear = Ear(show=False, then=plug)
    row = await phones.place(call, watch=ear)
    if sound and ear.leg:
        save(ear.leg, OUTPUT_DIR / sound)
    set_voice(web_port, "ok")
    after = voices()
    steps = [s["step"] for s in row["silence_ms"]]
    since = steps.index(BREAK_AT) if BREAK_AT in steps else len(steps)
    return row | {"fault": fault, "stayed": plug.done or row["outcome"] == "connected", "worst_silence_ms": max((s["ms"] for s in row["silence_ms"][since:]), default=None),
                  "usual_silence_ms": max((s["ms"] for s in row["silence_ms"][:since]), default=None), "voices": {k.split('"')[1]: v - before.get(k, 0) for k, v in after.items() if v > before.get(k, 0)}}


async def drill(args) -> None:
    from p20_production.pins import check
    calls, about = quiet_callers(), {"pin": check(), "load": round(os.getloadavg()[0], 1), "mock": args.mock}
    async with Phones(f"http://{HOST}:{args.media_port}/voice", args.control_port) as phones:
        for n in range(args.first, args.first + args.rounds):
            row = await one_round(phones, calls[n % len(calls)], args.fault, args.web_port, f"{args.save}_{args.fault}_{n}.wav" if args.record else "", args.answers) | {"round": n} | about
            with open(OUTPUT_DIR / f"{args.save}.jsonl", "a") as file:
                file.write(json.dumps(row) + "\n")
            print(f"round {n:>2}  {args.fault:<6} longest silence before {row['usual_silence_ms']} ms, after {row['worst_silence_ms']} ms  call {'kept' if row['stayed'] else 'LOST: ' + row['outcome']}  sentences by {row['voices']}", flush=True)
            if n + 1 < args.first + args.rounds:
                await asyncio.sleep(OPEN_S)
    print(f"{'MOCKED speech and voice' if args.mock else 'real models'}, load {about['load']}, measured on {SHARED_CORES}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="p20_production.load.failover", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fault", choices=("hang", "error"), default="hang")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--first", type=int, default=0, help="number of the first round, which also picks the caller")
    parser.add_argument("--mock", action="store_true", help="only a label here: the worker decides")
    parser.add_argument("--media-port", type=int, default=8100)
    parser.add_argument("--web-port", type=int, default=8002)
    parser.add_argument("--control-port", type=int, default=CONTROL_PORT)
    parser.add_argument("--record", action="store_true", help="keep the caller's phone as a wav, to hear the change of voice")
    parser.add_argument("--answers", type=int, default=ANSWERS_AFTER, help="how many more answers the caller stays for. 99: until the nurse")
    parser.add_argument("--save", default="failover")
    asyncio.run(drill(parser.parse_args()))


if __name__ == "__main__":
    main()
