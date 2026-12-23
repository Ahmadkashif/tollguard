"""What the drill cost, how long the block took, and which normal customers were hit by mistake.

What it is: a count over the registrar's log. The log doesn't say who the
attacker is. The addresses in the drill's own script do.
Why it exists in a voice agent: "it was blocked" is not a result. Dollars and
seconds are, and so is the customer who could not call.
"""
from __future__ import annotations

ATTACKERS = "127.0.0."
CUSTOMERS = "127.0.1."
LIMIT_REASONS = ("too many calls at once", "too many calls a minute")


def score(events: list[dict]) -> dict:
    source_of = {e["call"]: e["source"] for e in events if e["kind"] == "call"}
    fraud = [e for e in events if e["kind"] == "call" and e["source"].startswith(ATTACKERS)]
    ended = [e for e in events if e["kind"] == "call ended" and source_of[e["call"]].startswith(ATTACKERS)]
    hit = {e["account"] for e in fraud}
    accounts = {a: _account(a, events, fraud, ended) for a in sorted(hit)}
    blocks = [e for e in events if e["kind"] == "blocked"]
    guesses = [e for e in events if e["kind"] in ("login failed", "login refused") and e["source"].startswith(ATTACKERS)]
    first_lock = next((i for i, e in enumerate(events) if e["kind"] == "locked"), None)
    return {
        "dollars": round(sum(e["dollars"] for e in ended), 4), "fraud_calls": len(fraud), "accounts_taken": len(hit), "accounts": accounts,
        "accounts_never_blocked": sum(a["blocked_after_s"] is None for a in accounts.values()), "seconds_to_block": _seconds(fraud, ended, blocks), "stopped_by": sorted({e["what"].split()[0] for e in blocks}),
        "first_fraud_s": fraud[0]["at"] if fraud else None, "last_fraud_ended_s": max((e["at"] for e in ended), default=None),
        "guesses": len(guesses), "guesses_refused_by_lock": sum(e["kind"] == "login refused" for e in guesses),
        "guesses_before_lock": sum(e["kind"] == "login failed" and e["source"].startswith(ATTACKERS) for e in events[:first_lock]) if first_lock is not None else None,
        "false_blocks": _false_blocks(events), "limited_customers": sorted({e["account"] for e in events if e["kind"] == "call refused" and e["source"].startswith(CUSTOMERS) and e["reason"] in LIMIT_REASONS}),
        "normal_calls": sum(e["kind"] == "call" and e["source"].startswith(CUSTOMERS) for e in events),
    }


# [S2] From the first fraudulent call to the block that ended all of it. If any fraud went on after the last block, there is no number.
def _seconds(fraud: list[dict], ended: list[dict], blocks: list[dict]) -> float | None:
    stops = [e["at"] for e in blocks if e["what"] == "provider" or e["what"].split()[-1] in {f["account"] for f in fraud}]
    stops += [e["at"] for e in ended if e["by"] == "block"]
    if not fraud or not stops or any(e["at"] > max(stops) for e in (*fraud, *ended)):
        return None
    return round(max(stops) - fraud[0]["at"], 3)


def _account(account: str, events: list[dict], fraud: list[dict], ended: list[dict]) -> dict:
    first = next(e["at"] for e in fraud if e["account"] == account)
    block = next((e for e in events if e["kind"] == "blocked" and e["what"] == f"account {account}"), None)
    return {"dollars": round(sum(e["dollars"] for e in ended if e["account"] == account), 4), "calls": sum(e["account"] == account for e in fraud),
            "blocked_after_s": round(block["at"] - first, 3) if block else None}


def _false_blocks(events: list[dict]) -> list[str]:
    """Normal customers who were refused for any reason other than a call limit, or cut off."""
    source_of = {e["call"]: e["source"] for e in events if e["kind"] == "call"}
    refused = {e["account"] for e in events if e["kind"] in ("login refused", "call refused") and e["source"].startswith(CUSTOMERS) and e.get("reason") not in LIMIT_REASONS}
    cut = {e["account"] for e in events if e["kind"] == "call ended" and e["by"] == "block" and source_of[e["call"]].startswith(CUSTOMERS)}
    return sorted(refused | cut)
