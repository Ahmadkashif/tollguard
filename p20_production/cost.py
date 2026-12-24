"""What a month of calls would cost: bought speech services, or the same speech on rented servers. An ESTIMATE.

What it is: P18's dated list prices and the usage of its 30 saved test calls,
times the minutes in a month. The second column takes speech to text and the
voice off the bill and adds servers. How many calls one server holds comes
from this project's own ramp.
Why it exists in a voice agent: "self-hosting is cheaper" is true at some
size and false below it. The size depends on calls per server, so measure it.

    ./vl -m p20_production.cost --calls-per-server 2
"""
from __future__ import annotations

import argparse
import json
import math

from p18_phoneagent.cost import PRICES, usage_of, lines
from p20_production.load.delays import SOURCE

SERVER_DOLLARS = 144.0                  # a month: Linode "Dedicated 16GB", 8 CPUs, us list price
SERVER_READ = "api.linode.com/v4/linode/types, read on 23 Dec 2026"
MONTHS = (1_000, 10_000, 100_000)       # minutes
DAYS = 30
BUSY_HOUR_SHARE = 0.15                  # assumed: this part of a day's minutes falls into its busiest hour
SPARE = 2.0                             # assumed: servers for twice the busiest hour's average, because calls bunch up
MIN_SERVERS = 2                         # one can be stopped or crash
BOUGHT = ("stt", "tts")


def per_minute() -> dict[str, float]:
    """Dollars for one minute with the agent, by price line. Nurse minutes are left out: they cost the same either way."""
    use = usage_of([json.loads(x) for x in SOURCE.read_text().splitlines()], 0.0)
    names = {price.name: key for key, price in PRICES.items()}
    each = {names[price.name]: dollars / use.agent_minutes for price, _, dollars in lines(use) if names[price.name] not in ("outbound", "conference")}
    return each | {"stream": PRICES["stream"].dollars}      # P18's line adds the nurse's quarter minute here


def servers(minutes: float, calls_per_server: int, spare: float = SPARE) -> int:
    at_once = minutes / DAYS * BUSY_HOUR_SHARE / 60 * spare
    return max(MIN_SERVERS, math.ceil(at_once / calls_per_server))


# [S22] Services cost nothing when nobody calls. Servers cost the same all night.
def month(minutes: float, calls_per_server: int, each: dict[str, float], spare: float = SPARE) -> dict[str, float]:
    count = servers(minutes, calls_per_server, spare)
    rest = sum(v for k, v in each.items() if k not in BOUGHT)
    bought = sum(each[k] for k in BOUGHT)
    return {"minutes": minutes, "services": minutes * (rest + bought), "own": minutes * rest + count * SERVER_DOLLARS, "servers": count}


def even_at(calls_per_server: int, each: dict[str, float], spare: float = SPARE) -> float | None:
    """The first size, in steps of 500 minutes, from which own servers stay cheaper up to a million minutes."""
    dearer = [m for m in range(500, 1_000_001, 500) if (r := month(m, calls_per_server, each, spare))["own"] >= r["services"]]
    last = max(dearer, default=0)
    return None if last >= 1_000_000 else last + 500


def main() -> None:
    parser = argparse.ArgumentParser(prog="p20_production.cost", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--calls-per-server", type=int, required=True, help="from the ramp: the last step that kept its promise")
    parser.add_argument("--spare", type=float, default=SPARE)
    args = parser.parse_args()
    each = per_minute()
    print(f"ESTIMATE. List prices from P18's table and {SERVER_READ}.\nUsage: P18's 30 saved test calls. Nobody was paid and no account was opened.\n")
    for key, dollars in each.items():
        print(f"  {PRICES[key].name:<40}{dollars:>9.4f} dollars a minute")
    print(f"  {'together':<40}{sum(each.values()):>9.4f}\n\nOwn servers: {args.calls_per_server} calls on each, measured on this shared CPU only. {SERVER_DOLLARS:.0f} dollars a month each, never fewer than {MIN_SERVERS}.")
    print(f"\n{'minutes a month':>16}{'services only':>16}{'own speech':>14}{'servers':>10}")
    for minutes in MONTHS:
        r = month(minutes, args.calls_per_server, each, args.spare)
        print(f"{minutes:>16,}{r['services']:>16,.0f}{r['own']:>14,.0f}{r['servers']:>10}")
    even = even_at(args.calls_per_server, each, args.spare)
    print("\nown speech never stays cheaper below a million minutes" if even is None else f"\nown speech stays cheaper from about {even:,.0f} minutes a month")
    print("Left out: the people who keep servers running at night, and any difference in how good the speech is.")


if __name__ == "__main__":
    main()
