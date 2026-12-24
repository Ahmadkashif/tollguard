"""The command line. Every knob is a flag.

    ./vl -m p20_production demo                      the drill on the dashboard, then one call to the nurse with sound
    ./vl -m p20_production drill --name a            the fraud drill, live, on this machine only
    ./vl -m p20_production drill --name a --defence none|lockout|limits|alarm|provider|all
    ./vl -m p20_production up | down                 the containers. Pages: Grafana 3020, Prometheus 9020, Jaeger 16020
    ./vl -m p20_production agent                     P18's agent as a container beside them
    ./vl -m p20_production load --phase baseline     scripted callers for that agent
    ./vl -m p20_production stack-drill --name a --block-by gateway|grafana   the drill in containers
    ./vl -m p20_production weekend                   the same code on a simulated clock, Friday to Monday
    ./vl -m p20_production finish-b --sealed <file>  make drill_b.yaml from the sealed values
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

from p20_production import OUTPUT_DIR, SHARED_CORES
from p20_production.fraud.guard import LAYERS, FileStore, Guard, Limits


def _limits(args) -> Limits:
    layers = {"all": LAYERS, "none": ()}.get(args.defence, tuple(args.defence.split(",")))
    if set(layers) - set(LAYERS):
        raise SystemExit(f"--defence takes none, all, or any of {', '.join(LAYERS)}, joined by commas")
    return Limits.load(layers=layers, lock_after=args.lock_after, lock_window_s=args.lock_window_s, calls_a_minute=args.calls_a_minute, at_once=args.at_once,
                       spend_limit=args.spend_limit, provider_limit=args.provider_limit, count_live_calls=not args.finished_only, premium_off=args.premium_off)


def _show(event: dict, begin: float) -> None:
    who = event.get("account") or event.get("what", "")
    rest = {k: v for k, v in event.items() if k not in ("at", "kind", "account", "what", "call")}
    print(f"{event['at'] - begin:8.2f} s  {event['kind']:<14}{who:<14}" + "  ".join(f"{k}={v}" for k, v in rest.items()), flush=True)


def drill(args) -> int:
    from p20_production.fraud import drill as drills
    from p20_production.fraud.score import score
    script, limits, begin = drills.Drill.load(args.name), _limits(args), time.time()
    seed, load = script.seed if args.seed is None else args.seed, os.getloadavg()[0]
    store = FileStore(Path(args.state)) if args.state else None
    seen = (lambda e: None) if args.quiet else (lambda e: _show(e, begin) if e.get("source", "127.0.0.").startswith("127.0.0.") else None)
    events = asyncio.run(drills.run(script, Guard(limits, store), seed, time.time, seen))
    result = {"drill": args.name, "seed": seed, "layers": limits.layers, "finished_only": args.finished_only, "load": round(load, 1)} | score(events)
    print_score(result, limits)
    if args.save:
        with open(OUTPUT_DIR / args.save, "a") as file:
            file.write(json.dumps(result | {"events": events}) + "\n")
    return 0


def print_score(r: dict, limits: Limits) -> None:
    print(f"\nDrill {r['drill']}, seed {r['seed']}, defences: {', '.join(r['layers']) or 'none'}. Invented rates. Load {r['load']} on {SHARED_CORES}")
    seconds = "never blocked" if r["seconds_to_block"] is None else f"{r['seconds_to_block']:.2f} s"
    print(f"  dollars before the block      {r['dollars']:10.2f}   in {r['fraud_calls']} calls from {r['accounts_taken']} stolen accounts, {r['accounts_never_blocked']} never blocked by their own limit")
    print(f"  first fraudulent call to block {seconds:>14}")
    if r["accounts_taken"] == 1 and "account" in r["stopped_by"]:
        print(f"  over the {limits.spend_limit:.0f} dollar limit by    {r['dollars'] - limits.spend_limit:10.4f}")
    print(f"  guesses {r['guesses']}, refused by a lock {r['guesses_refused_by_lock']}, before the first lock {r['guesses_before_lock']}")
    print(f"  normal customers blocked by mistake: {len(r['false_blocks'])} of 22 {r['false_blocks'] or ''}. Slowed by a call limit: {len(r['limited_customers'])}")


def weekend(args) -> int:
    from p20_production.fraud.weekend import ARMS, WEEKEND_S, arm
    begin = time.perf_counter()
    print("SIMULATED WEEKEND, Friday 18:00 to Monday 08:00. Same code as the live drill, but the clock jumps.\nInvented rates and an invented calling pattern: the dollars say how the layers compare, not what fraud costs.\n")
    print(f"{'defence':<20}{'dollars':>12}{'fraud calls':>13}{'first call to block':>21}{'wrongly blocked':>17}")
    for name in ARMS if args.arm is None else [args.arm]:
        r = arm(name, WEEKEND_S if args.hours is None else args.hours * 3600)
        seconds = "never" if r["seconds_to_block"] is None else f"{r['seconds_to_block']:.1f} s"
        print(f"{name:<20}{r['dollars']:>12,.2f}{r['fraud_calls']:>13,}{seconds:>21}{len(r['false_blocks']):>10} of 22", flush=True)
    print(f"\nmade in {time.perf_counter() - begin:.0f} s", file=sys.stderr)
    return 0


def up(args) -> int:
    from p20_production.stack import control
    control.up()
    print("up: " + ", ".join(control.running()) + "\nGrafana http://127.0.0.1:3020  Prometheus http://127.0.0.1:9020  Jaeger http://127.0.0.1:16020")
    return 0


def agent(args) -> int:
    from p20_production.stack import control
    control.agent_up(args.mock, args.admit, args.two, {"AGENT_CHAOS": "1"} if args.chaos else None)
    print("the agent is up beside: " + ", ".join(control.running()))
    return 0


def load(args) -> int:
    from p20_production.stack import control
    print(control.load("run", args.phase, *(["--mock"] if args.mock else []), *(["--save", args.save] if args.save else []), *(["--steps", args.steps] if args.steps else [])), end="")
    return 0


def down(args) -> int:
    from p20_production.stack import control
    control.down()
    print("down. The images are still here")
    return 0


def stack_drill(args) -> int:
    from p20_production.fraud import drill as drills
    from p20_production.fraud.score import score
    from p20_production.stack import control
    from p20_production.stack.service import layers_from
    seed, load = drills.Drill.load(args.name).seed if args.seed is None else args.seed, os.getloadavg()[0]
    if control.free_mb() < control.NEED_MB:
        raise SystemExit(f"only {control.free_mb()} MB of memory is available. Nothing was started")
    file = args.save or f"stack_{args.name}_{args.block_by}.jsonl"
    events = control.drill(args.name, args.seed, args.defence, args.block_by, file, drills.Drill.load(args.name).length_s)
    limits = Limits.load(layers=layers_from(args.defence, args.block_by))
    print(f"In containers. The block comes from the {args.block_by}. Load after {os.getloadavg()[0]:.1f}")
    print_score({"drill": args.name, "seed": seed, "layers": limits.layers, "load": round(load, 1)} | score(events), limits)
    return 0


def demo(args) -> int:
    from p20_production import demo as show
    show.run(drill=not args.skip_drill, call=not args.skip_call, name=args.name, sound=not args.no_sound, mock=args.mock)
    return 0


def finish_b(args) -> int:
    from p20_production.fraud.draw import write
    print(f"wrote {write(Path(args.sealed)).name}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="p20_production", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = {"demo": demo, "drill": drill, "weekend": weekend, "finish-b": finish_b, "up": up, "agent": agent, "load": load, "down": down, "stack-drill": stack_drill}
    parser.add_argument("command", choices=commands)
    parser.add_argument("--name", default="a", help="drill: a, or b once it is unsealed")
    parser.add_argument("--defence", default="all", help=f"none, all, or any of {', '.join(LAYERS)}, joined by commas")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--lock-after", type=int)
    parser.add_argument("--lock-window-s", type=float)
    parser.add_argument("--calls-a-minute", type=int)
    parser.add_argument("--at-once", type=int)
    parser.add_argument("--spend-limit", type=float)
    parser.add_argument("--provider-limit", type=float)
    parser.add_argument("--finished-only", action="store_true", help="the fault: count only finished calls")
    parser.add_argument("--premium-off", action="store_true", help="nobody may call abroad")
    parser.add_argument("--block-by", choices=("gateway", "grafana"), default="gateway", help="stack-drill: who sets the block")
    parser.add_argument("--state", help="drill: keep the guard's memory in this file")
    parser.add_argument("--arm", help="weekend: one row only, such as none or all. All six take about 6 minutes")
    parser.add_argument("--hours", type=float, help="weekend: a shorter one")
    parser.add_argument("--sealed", help="finish-b: the sealed values")
    parser.add_argument("--save", help="add the result as a line to this file in outputs/")
    parser.add_argument("--mock", action="store_true", help="agent, load: speech and voice are mocks with measured delays")
    parser.add_argument("--two", action="store_true", help="agent: two workers behind the front, with --mock")
    parser.add_argument("--chaos", action="store_true", help="agent: let the failover drill break the voice")
    parser.add_argument("--admit", type=int, help="agent: calls at the same time before callers hear the busy sentence")
    parser.add_argument("--phase", default="baseline", help="load: baseline, ramp, stress, spike, recovery or soak")
    parser.add_argument("--steps", help="load: your own steps, such as 1,20,40")
    parser.add_argument("--skip-drill", action="store_true", help="demo: only the call")
    parser.add_argument("--skip-call", action="store_true", help="demo: only the fraud drill")
    parser.add_argument("--no-sound", action="store_true", help="demo: don't play the recording")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    return commands[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
