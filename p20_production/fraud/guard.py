"""The defences: lockout, call limits, and a spend alarm that blocks instead of paging someone.

What it is: rules with no network and no clock of their own. The registrar
asks before it lets a phone log in or call, and asks again four times a
second which live calls must end.
Why it exists in a voice agent: the bill grows while a call is still going.
A rule that only counts finished calls is late by one call, and a rule that
only sends a message is late by one weekend.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

import yaml

from p20_production import DATA_DIR
from p20_production.fraud.rates import always_allowed, normalise, rate_for

DAY_S = 86_400
MINUTE_S = 60
LAYERS = ("lockout", "limits", "alarm", "provider")


@dataclass(frozen=True)
class Limits:
    lock_after: int
    lock_window_s: float
    lock_s: float
    calls_a_minute: int
    at_once: int
    spend_limit: float
    provider_limit: float
    layers: tuple[str, ...] = LAYERS
    count_live_calls: bool = True       # False is a fault you can switch on
    premium_off: bool = False           # the cheapest defence: nobody may call abroad

    @classmethod
    def load(cls, **changes) -> "Limits":
        values = yaml.safe_load((DATA_DIR / "thresholds.yaml").read_text())
        return replace(cls(**values), **{k: v for k, v in changes.items() if v is not None})


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    number: str = ""
    always: bool = False                # the nurse or an emergency


class Store(Protocol):
    def load(self) -> dict | None: ...
    def save(self, state: dict) -> None: ...


class MemoryStore:
    """Forgets everything when the process ends."""

    def load(self) -> dict | None:
        return None

    def save(self, state: dict) -> None:
        pass


class FileStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> dict | None:
        return json.loads(self.path.read_text()) if self.path.exists() else None

    def save(self, state: dict) -> None:
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps(state))
        part.replace(self.path)


class RedisStore:
    KEY = "tollguard:guard"

    def __init__(self, url: str):
        import redis
        self.redis = redis.Redis.from_url(url, socket_timeout=1.0)

    def load(self) -> dict | None:
        text = self.redis.get(self.KEY)
        return json.loads(text) if text else None

    def save(self, state: dict) -> None:
        self.redis.set(self.KEY, json.dumps(state))


def _empty() -> dict:
    return {"failures": {}, "locks": {}, "known": {}, "starts": {}, "spent": [], "live": {}, "blocked": {}, "provider_blocked_at": None}


class Guard:
    """Times are seconds since 1970, given by the caller, so a test or a simulation can bring its own clock."""

    def __init__(self, limits: Limits, store: Store | None = None):
        self.limits, self.store = limits, store or MemoryStore()
        self.state = _empty() | (self.store.load() or {})       # a restart must not forget the spend

    def save(self) -> None:
        self.store.save(self.state)

    def _on(self, layer: str) -> bool:
        return layer in self.limits.layers

    # ---- logging in ---------------------------------------------------------------------------------

    # [S5] Two locks: one on the account, one on the address. A phone that logged in from here before may still log in,
    # or anybody could lock a customer out by guessing badly on purpose.
    def locked(self, account: str, source: str, now: float) -> bool:
        if not self._on("lockout") or source in self.state["known"].get(account, []):
            return False
        return any(self.state["locks"].get(key, 0) > now for key in (f"account {account}", f"address {source}"))

    def login_failed(self, account: str, source: str, now: float) -> list[str]:
        """Returns what was locked by this failure."""
        new = []
        for key in (f"account {account}", f"address {source}"):
            times = [t for t in self.state["failures"].get(key, []) if t > now - self.limits.lock_window_s] + [now]
            self.state["failures"][key] = times
            if self._on("lockout") and len(times) >= self.limits.lock_after and self.state["locks"].get(key, 0) <= now:
                self.state["locks"][key] = now + self.limits.lock_s
                new.append(key)
        self.save()
        return new

    def login_worked(self, account: str, source: str) -> None:
        known = self.state["known"].setdefault(account, [])
        if source not in known:
            known.append(source)
        self.state["failures"].pop(f"account {account}", None)
        self.save()

    # ---- calling ------------------------------------------------------------------------------------

    def may_call(self, account: str, dialled: str, now: float) -> Decision:
        number = normalise(dialled)
        if number is None:
            return Decision(False, "not a number we know")
        if number in always_allowed():
            return Decision(True, "always allowed", number, always=True)
        rate = rate_for(number)
        if rate is None:
            return Decision(False, "no rate for it")
        return Decision(not (reason := self._refusal(account, rate.kind, now)), reason or "ok", number)

    def _refusal(self, account: str, kind: str, now: float) -> str:
        if account in self.state["blocked"]:
            return "account blocked"
        if kind == "abroad" and self.limits.premium_off:
            return "calls abroad are off"
        if kind == "abroad" and self.state["provider_blocked_at"]:
            return "calls abroad blocked for everybody"
        if self._on("limits"):
            live = sum(c["account"] == account and not c["always"] for c in self.state["live"].values())
            recent = sum(t > now - MINUTE_S for t in self.state["starts"].get(account, []))
            if live >= self.limits.at_once:
                return "too many calls at once"
            if recent >= self.limits.calls_a_minute:
                return "too many calls a minute"
        return ""

    def call_started(self, call_id: str, account: str, decision: Decision, now: float) -> None:
        rate = rate_for(decision.number)
        self.state["live"][call_id] = {"account": account, "since": now, "always": decision.always, "abroad": bool(rate and rate.kind == "abroad"),
                                       "per_minute": rate.dollars_per_minute if rate else 0.0}
        if not decision.always:
            self.state["starts"][account] = [t for t in self.state["starts"].get(account, []) if t > now - MINUTE_S] + [now]
        self.save()

    def call_ended(self, call_id: str, now: float) -> float:
        """Returns what the call cost."""
        call = self.state["live"].pop(call_id, None)
        if call is None:
            return 0.0
        dollars = _cost(call, now)
        self.state["spent"] = [s for s in self.state["spent"] if s[0] > now - DAY_S] + [[now, call["account"], call["abroad"], call["always"], dollars]]
        self.save()
        return dollars

    # ---- money --------------------------------------------------------------------------------------

    # [S7] Finished calls plus what the live ones have cost so far.
    def spend(self, now: float, account: str | None = None, abroad: bool = False, live: bool = True, always: bool = True) -> float:
        done = sum(d for t, a, far, free, d in self.state["spent"] if t > now - DAY_S and account in (None, a) and (far or not abroad) and (always or not free))
        going = [c for c in self.state["live"].values() if account in (None, c["account"]) and (c["abroad"] or not abroad) and (always or not c["always"])]
        return done + (sum(_cost(c, now) for c in going) if live else 0.0)

    # [S8] The alarm blocks. It does not wait for a person.
    def alarms(self, now: float) -> list[tuple[str, float]]:
        """New blocks at this moment: ("account 2002", dollars) or ("provider", dollars)."""
        new, counting = [], self.limits.count_live_calls
        if self._on("alarm"):
            active = {c["account"] for c in self.state["live"].values()} | {s[1] for s in self.state["spent"]}
            for account in sorted(active - self.state["blocked"].keys()):
                dollars = self.spend(now, account, live=counting, always=False)
                if dollars >= self.limits.spend_limit:
                    self.block(account, now)
                    new.append((f"account {account}", dollars))
        if self._on("provider") and not self.state["provider_blocked_at"]:
            dollars = self.spend(now, abroad=True, live=counting, always=False)
            if dollars >= self.limits.provider_limit:
                self.state["provider_blocked_at"] = now
                new.append(("provider", dollars))
        if new:
            self.save()
        return new

    def block(self, account: str, now: float) -> None:
        """Holds until a person lifts it: a block that ends by itself at midnight pays the attacker again."""
        self.state["blocked"].setdefault(account, now)

    def lift(self, account: str) -> None:
        self.state["blocked"].pop(account, None)
        self.state["spent"] = [s for s in self.state["spent"] if s[1] != account]
        self.save()

    def must_end(self) -> list[str]:
        """Live calls that a block covers. Never the nurse, never an emergency."""
        everybody = bool(self.state["provider_blocked_at"])
        return [i for i, c in self.state["live"].items() if not c["always"] and (c["account"] in self.state["blocked"] or (everybody and c["abroad"]))]


def _cost(call: dict, now: float) -> float:
    return max(0.0, now - call["since"]) / MINUTE_S * call["per_minute"]
