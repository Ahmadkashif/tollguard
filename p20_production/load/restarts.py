"""Stop one of two workers in the middle of calls: politely, or with no warning.

What it is: a program for this machine. It starts callers in their container,
waits until calls are going on, then sends one worker SIGTERM (drain) or
SIGKILL (crash), and lets new callers ring. Speech and voice are mocks.
Why it exists in a voice agent: every new version is a restart. If a restart
cuts people off, you either stop shipping or stop caring.

    ./vl -m p20_production.load.restarts drain --rounds 1
    ./vl -m p20_production.load.restarts crash
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time

from p20_production import OUTPUT_DIR, SHARED_CORES
from p20_production.agent.front import RING_BACK
from p20_production.stack import control

BEFORE, AFTER = 4, 2                    # callers before and after the stop
STOP_AT_S = 15.0
WORKERS = {"a": "agent", "b": "agent-b"}


def _callers(rounds_file: str, stop_at_s: float) -> subprocess.Popen:
    """Four callers at once, and two more a few seconds after the stop."""
    return subprocess.Popen(["docker", "compose", "-f", str(control.COMPOSE), "-f", str(control.AGENT), "run", "--rm", "--no-deps", "-T", "load", "p20_production.load.waves",
                             "--before", str(BEFORE), "--after", str(AFTER), "--second-at-s", str(stop_at_s + 3), "--save", rounds_file], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


def _state(service: str) -> tuple[bool, int]:
    found = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}} {{.State.ExitCode}}", control.compose("ps", "-aq", service).strip()], capture_output=True, text=True).stdout.split()
    return found[0] == "true", int(found[1])


# [S20] SIGTERM to a worker that is in the middle of calls. Nobody may be cut off, and nobody new may be turned away.
def one_round(how: str, victim: str, n: int, stop_at_s: float = STOP_AT_S) -> dict:
    service, begin = WORKERS[victim], time.monotonic()
    control.compose("exec", "-T", "redis", "redis-cli", "del", RING_BACK)
    callers = _callers(f"{how}_calls", stop_at_s)
    while time.monotonic() - begin < stop_at_s:
        time.sleep(0.2)
    control.compose("kill", "-s", "SIGTERM" if how == "drain" else "SIGKILL", service)
    stopped = time.monotonic()
    while _state(service)[0]:
        time.sleep(0.5)
    left_after, code = time.monotonic() - stopped, _state(service)[1]
    rows = json.loads(callers.communicate(timeout=170)[0].strip().splitlines()[-1])
    ring_back = [json.loads(x) for x in control.compose("exec", "-T", "redis", "redis-cli", "lrange", RING_BACK, "0", "-1").splitlines() if x.startswith("{")]
    control.compose("up", "-d", "--wait", "--no-deps", service)
    return {"drill": how, "round": n, "worker": victim, "mock": True, "stop_at_s": stop_at_s, "left_after_s": round(left_after, 1), "exit_code": code, "rows": rows,
            "ring_back": [{"call": r["call"], "worker": r["worker"], "known": sorted(k for k, v in r["summary"].items() if isinstance(v, dict) and v["value"])} for r in ring_back]}


def line(r: dict) -> str:
    first, second = ([x for x in r["rows"] if x["wave"] == w] for w in (1, 2))
    ends = lambda rows: ", ".join(f"{x['worker']}: {x['outcome']}" for x in rows)
    return f"round {r['round']:>2}  worker {r['worker']} gone after {r['left_after_s']} s, exit code {r['exit_code']}\n   before the stop  {ends(first)}\n   after it         {ends(second)}\n   to ring back     {len(r['ring_back'])}{''.join(chr(10) + '     knows: ' + (', '.join(b['known']) or 'nothing yet') for b in r['ring_back'])}"


def main() -> None:
    parser = argparse.ArgumentParser(prog="p20_production.load.restarts", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("how", choices=("drain", "crash"))
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--first", type=int, default=0)
    parser.add_argument("--stop-at", type=float, default=STOP_AT_S, help="seconds from the start of the callers to the stop. At 15 they still hear the greeting")
    parser.add_argument("--save", default="", help="name of the file in outputs/. Without it: drain or crash")
    args = parser.parse_args()
    print(f"{args.how.upper()}, MOCKED speech and voice, two workers, {BEFORE} calls when it happens and {AFTER} new ones after it")
    for n in range(args.first, args.first + args.rounds):
        r = one_round(args.how, "ab"[n % 2], n, args.stop_at)
        with open(OUTPUT_DIR / f"{args.save or args.how}.jsonl", "a") as file:
            file.write(json.dumps(r) + "\n")
        print(line(r), flush=True)
    print(f"on {SHARED_CORES}")


if __name__ == "__main__":
    main()
