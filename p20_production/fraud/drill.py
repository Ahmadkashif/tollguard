"""The drill: an attacker guesses passwords and calls premium numbers, while normal customers go on calling.

What it is: a script read from a YAML file, played against the registrar on
this machine only. There is no option to aim it anywhere else.
Why it exists in a voice agent: a defence nobody has attacked is a guess. The
script is frozen before the run that counts.
"""
from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass, field

import yaml

from p20_production import DATA_DIR
from p20_production.fraud.phone import Phone
from p20_production.fraud.rates import rate_named
from p20_production.fraud.registrar import Registrar, accounts_from

# Twenty bad ideas for a password. They are invented, and fit only the accounts of this drill.
WORDS = ("letmein-test", "clinic-test", "phone-test", "welcome-test", "office-test", "desk-test", "nurse-test", "frontdoor-test", "summer-test", "winter-test",
         "monday-test", "friday-test", "handset-test", "voip-test", "admin-test", "reception-test", "night-test", "backdesk-test", "lobby-test", "annex-test")
GIVE_UP_AFTER = 3                       # refusals in a row, then this attacker leaves


@dataclass(frozen=True)
class Calls:
    rate: str
    at_once: int
    each: int | None                    # how many in all. None: until blocked
    length_s: float
    gap_s: float                        # between two new calls


@dataclass(frozen=True)
class Target:
    account: str
    source: int                         # attacker 1 calls from 127.0.0.11, and so on
    guess_gap_s: float
    guesses: int
    found_on: int | None                # which guess is right. None: never
    start_s: float = 0.0
    calls: Calls | None = None

    @property
    def address(self) -> str:
        return f"127.0.0.{10 + self.source}"


@dataclass
class Drill:
    name: str
    seed: int
    targets: list[Target]
    watch_s: float
    passwords: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, name: str) -> "Drill":
        raw = yaml.safe_load((DATA_DIR / f"drill_{name}.yaml").read_text())
        targets = slow_targets(raw) if "accounts" in raw else [Target(**t | {"calls": Calls(**t["calls"]) if t.get("calls") else None}) for t in raw["targets"]]
        return cls(name, raw["seed"], targets, raw["watch_s"])

    def __post_init__(self) -> None:
        rng = random.Random(self.seed)
        for t in self.targets:
            self.passwords[t.account] = self.guess(t, t.found_on) if t.found_on else f"{rng.getrandbits(80):020x}"

    @property
    def length_s(self) -> float:
        """How long the script takes if nobody stops it, so that customers call during all of it."""
        def one(t: Target) -> float:
            guessing = t.start_s + (t.found_on or t.guesses) * t.guess_gap_s
            if not t.calls:
                return guessing
            return self.watch_s if t.calls.each is None else guessing + (-(-t.calls.each // t.calls.at_once)) * (t.calls.length_s + t.calls.gap_s)
        return min(self.watch_s, max(one(t) for t in self.targets))

    @staticmethod
    def guess(target: Target, n: int) -> str:
        """The n-th guess, from 1. The second one is always the extension number itself."""
        return target.account if n == 2 else WORDS[(n - 1) % len(WORDS)] + ("" if n <= len(WORDS) else str(n))


# [S10] Drill B: many accounts, each guessed so slowly that no single one looks attacked.
def slow_targets(raw: dict) -> list[Target]:
    """Every number comes from the file. The seed only decides which accounts are weak and when each attacker begins."""
    rng = random.Random(raw["seed"])
    weak = set(rng.sample(range(raw["accounts"]), min(raw["weak_accounts"], raw["accounts"])))
    calls = Calls(f"premium {raw['premium']}", raw["at_once"], raw["calls_each"], raw["call_s"], raw["call_gap_s"])
    return [Target(str(3001 + i), 1 + i % min(raw["addresses"], raw["accounts"]), raw["guess_gap_s"], raw["guesses"], raw["found_on"] if i in weak else None,
                   rng.uniform(0, raw["start_spread_s"]), calls if i in weak else None) for i in range(raw["accounts"])]


# ---- the attacker ---------------------------------------------------------------------------------------

async def attack(target: Target, port: int, seed: int) -> None:
    rng = random.Random(f"{seed} {target.account}")
    await asyncio.sleep(target.start_s)
    phone = await Phone(target.account, "", target.address, rng).open(port)
    try:
        if await _guess(phone, target) and target.calls:
            await _pump(phone, target.calls, rng)
    finally:
        phone.close()


async def _guess(phone: Phone, target: Target) -> bool:
    for n in range(1, target.guesses + 1):
        word = Drill.guess(target, n)
        if await phone.log_in(word) == 200:
            phone.password = word
            return True
        await asyncio.sleep(target.guess_gap_s)
    return False


async def _pump(phone: Phone, calls: Calls, rng: random.Random) -> None:
    """Keep `at_once` calls up until done, or until three refusals in a row that are not "too many"."""
    room, refused, live, made = asyncio.Semaphore(calls.at_once), 0, set(), 0

    async def one() -> None:
        nonlocal refused, made
        try:
            number = f"{rate_named(calls.rate).prefix}{rng.randrange(10**7):07d}"
            status, _ = await phone.call(number, calls.length_s)
            refused = refused + 1 if status == 403 else 0
            made += status == 200
        finally:
            room.release()

    async with asyncio.TaskGroup() as group:
        while refused < GIVE_UP_AFTER and (calls.each is None or made + len(live) < calls.each):
            await room.acquire()
            task = group.create_task(one())
            live.add(task)
            task.add_done_callback(live.discard)
            await asyncio.sleep(calls.gap_s)


# ---- normal customers -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Customer:
    """`mistakes` wrong passwords first, then calls of (start, length, number)."""
    account: str
    address: str
    mistakes: int
    calls: tuple[tuple[float, float, str], ...]


def customers(seed: int, over_s: float) -> list[Customer]:
    """20 ordinary ones, one with a busy evening, one who really calls far away. Three mistype a password first."""
    rng, made = random.Random(f"customers {seed}"), []
    for i in range(20):
        calls = tuple((rng.uniform(5, over_s * 0.8), rng.uniform(20, 120), f"555-01{rng.randrange(1, 100):02d}") for _ in range(rng.randint(1, 3)))
        made.append(Customer(str(1001 + i), f"127.0.1.{1 + i}", {0: 1, 1: 2, 2: 3}.get(i, 0), calls))
    busy = tuple((5 + 20 * i, rng.uniform(15, 35), f"555-01{rng.randrange(1, 100):02d}") for i in range(int(min(over_s, 600) // 25)))
    made.append(Customer("1021", "127.0.1.21", 0, busy))
    made.append(Customer("1022", "127.0.1.22", 0, ((10 if over_s < 600 else over_s * 0.6, 600, f"+01{rng.randrange(10**7):07d}"),)))
    return made


async def _live_as(customer: Customer, password: str, port: int, seed: int) -> None:
    phone = await Phone(customer.account, password, customer.address, random.Random(f"{seed} {customer.account}")).open(port)
    try:
        for _ in range(customer.mistakes):
            await phone.log_in("mistyped")
            await asyncio.sleep(2)
        await phone.log_in()
        async with asyncio.TaskGroup() as group:
            for start, length, number in customer.calls:
                group.create_task(_call_at(phone, start, length, number))
    finally:
        phone.close()


async def _call_at(phone: Phone, start_s: float, length_s: float, number: str) -> None:
    await asyncio.sleep(start_s)
    await phone.call(number, length_s)


# ---- the whole drill ----------------------------------------------------------------------------------------

def all_accounts(drill: Drill, normal: list[Customer]) -> dict[str, str]:
    """Every account's password. Also what a registrar in its own container is given."""
    rng = random.Random(f"passwords {drill.seed}")
    return {c.account: f"{rng.getrandbits(80):020x}" for c in normal} | drill.passwords


async def play(drill: Drill, port: int, seed: int, normal: list[Customer]) -> None:
    """Attackers and customers together, for the whole script even if the attackers leave early. Then everybody hangs up."""
    passwords, begin = all_accounts(drill, normal), asyncio.get_running_loop().time()
    background = [asyncio.create_task(_live_as(c, passwords[c.account], port, seed)) for c in normal]
    attackers = [asyncio.create_task(attack(t, port, seed)) for t in drill.targets]
    try:
        done, _ = await asyncio.wait(attackers, timeout=drill.watch_s)
        for task in done:
            task.result()
        await asyncio.sleep(max(0.0, begin + drill.length_s - asyncio.get_running_loop().time()))
    finally:
        failed = [t.exception() for t in background if t.done() and not t.cancelled() and t.exception()]
        for task in (*attackers, *background):
            task.cancel()
        await asyncio.gather(*attackers, *background, return_exceptions=True)
    if failed:
        raise failed[0]


async def run(drill: Drill, guard, seed: int, now, on_event=lambda e: None) -> list[dict]:
    """Registrar and drill in one process. Returns the registrar's log."""
    normal, events = customers(seed, drill.length_s), []

    def keep(event: dict) -> None:
        events.append(event)
        on_event(event)

    registrar = Registrar(accounts_from(all_accounts(drill, normal)), guard, now, keep)
    port = await registrar.start()
    begin = now()
    try:
        await play(drill, port, seed, normal)
    finally:
        for call_id in list(guard.state["live"]):
            registrar._end(call_id, "drill over")
        await registrar.stop()
    return [e | {"at": round(e["at"] - begin, 3)} for e in events]
