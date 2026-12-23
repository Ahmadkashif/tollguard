"""The test registrar and gateway: where phones log in, and where calls would leave for the phone company.

What it is: a UDP server on 127.0.0.1 that speaks the part of SIP in
`sip.py`. It carries no sound and is connected to nobody. Every event goes
to a log, with the time.
Why it exists in a voice agent: this is the place that can say no before the
call is placed. A dashboard can only say that it happened.
"""
from __future__ import annotations

import asyncio
import secrets
import time
from collections import OrderedDict
from typing import Callable

from p20_production import HOST
from p20_production.fraud import sip
from p20_production.fraud.guard import Guard
from p20_production.fraud.rates import normalise, rate_for

REALM = "tollguard-test"
PROOF = "a test registrar that carries no calls"       # the drill refuses to talk to anything that does not say this
TICK_S = 0.25                           # how often the spend is checked
NONCE_LIVES_S = 60
KEPT_REPLIES = 2_000                    # a repeated message gets the same reply and does nothing twice

Address = tuple[str, int]


class Registrar(asyncio.DatagramProtocol):
    def __init__(self, accounts: dict[str, str], guard: Guard, now: Callable[[], float] = time.time, on_event: Callable[[dict], None] = lambda e: None):
        """`accounts` maps an account to its stored secret, never to its password."""
        self.accounts, self.guard, self.now, self.on_event = accounts, guard, now, on_event
        self.nonces: dict[str, float] = {}
        self.replies: OrderedDict[tuple, bytes] = OrderedDict()
        self.phones: dict[str, tuple[Address, sip.Message]] = {}      # call id -> who to tell when the call is ended here
        self.transport: asyncio.DatagramTransport | None = None
        self.ticker: asyncio.Task | None = None

    async def start(self, port: int = 0) -> int:
        loop = asyncio.get_running_loop()
        await loop.create_datagram_endpoint(lambda: self, local_addr=(HOST, port))
        self.ticker = asyncio.create_task(self._watch(), name="spend-watch")
        return self.transport.get_extra_info("sockname")[1]

    async def stop(self) -> None:
        self.ticker.cancel()
        await asyncio.gather(self.ticker, return_exceptions=True)
        self.transport.close()

    def _tell(self, kind: str, **data) -> None:
        self.on_event({"at": self.now(), "kind": kind, **data})

    # ---- messages in, messages out ------------------------------------------------------------------

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, address: Address) -> None:
        try:
            message = sip.read(data)
        except (ValueError, UnicodeDecodeError):
            return                                      # not SIP: say nothing
        if message.status:
            return                                      # the phone's OK to our BYE
        key = (address, message.headers.get("Call-ID"), message.headers.get("CSeq"))
        if key not in self.replies:
            self.replies[key] = self._answer(message, address).bytes()
            if len(self.replies) > KEPT_REPLIES:
                self.replies.popitem(last=False)
        self.transport.sendto(self.replies[key], address)

    def _answer(self, message: sip.Message, address: Address) -> sip.Message:
        if message.method == "OPTIONS":
            return message.reply(200, Server=PROOF)
        if message.method == "BYE":
            return message.reply(200 if self._end(message.headers.get("Call-ID", ""), "phone") else 481)
        if message.method not in ("REGISTER", "INVITE"):
            return message.reply(405)
        account, refusal = self._login(message, address[0])
        if refusal:
            return refusal
        return message.reply(200) if message.method == "REGISTER" else self._call(message, account, address)

    # ---- login --------------------------------------------------------------------------------------

    # [S5] The lock is checked before the password. A locked guesser never learns that a guess was right.
    def _login(self, message: sip.Message, source: str) -> tuple[str, sip.Message | None]:
        now, given = self.now(), sip.fields(message.headers.get("Authorization", ""))
        account = given.get("username", "")
        if not given:
            nonce = secrets.token_hex(8)
            self.nonces = {n: t for n, t in self.nonces.items() if t > now - NONCE_LIVES_S} | {nonce: now}
            return "", message.reply(401, WWW_Authenticate=f'Digest realm="{REALM}", nonce="{nonce}", qop="auth"')
        if self.guard.locked(account, source, now):
            self._tell("login refused", account=account, source=source)
            return account, message.reply(403)
        fresh = self.nonces.pop(given.get("nonce", ""), 0) > now - NONCE_LIVES_S
        expected = sip.answer(self.accounts.get(account, ""), message.method, f"sip:{message.to}@test", given.get("nonce", ""), given.get("cnonce", ""))
        if fresh and account in self.accounts and secrets.compare_digest(expected, given.get("response", "")):
            if message.method == "REGISTER":
                self.guard.login_worked(account, source)
                self._tell("login", account=account, source=source)
            return account, None
        self._tell("login failed", account=account, source=source)
        for what in self.guard.login_failed(account, source, now):
            self._tell("locked", what=what)
        return account, message.reply(403)

    # ---- calls --------------------------------------------------------------------------------------

    def _call(self, message: sip.Message, account: str, address: Address) -> sip.Message:
        now, call_id = self.now(), message.headers["Call-ID"]
        decision = self.guard.may_call(account, message.to, now)
        about = {"account": account, "source": address[0], "call": call_id, "reason": decision.reason}
        if not decision.allowed:
            self._tell("call refused", **about)
            return message.reply(429 if decision.reason.startswith("too many") else 403)
        self.guard.call_started(call_id, account, decision, now)
        self.phones[call_id] = (address, message)
        rate = rate_for(decision.number)
        self._tell("call", **about, always=decision.always, rate=rate.name if rate else "free")
        return message.reply(200)

    def _end(self, call_id: str, by: str) -> bool:
        if call_id not in self.guard.state["live"]:
            return False
        account = self.guard.state["live"][call_id]["account"]
        dollars = self.guard.call_ended(call_id, self.now())
        address, _ = self.phones.pop(call_id, (("unknown", 0), None))
        self._tell("call ended", account=account, source=address[0], call=call_id, by=by, dollars=round(dollars, 6))
        return True

    # [S8] Four times a second: is anybody over the limit? Then block, and end the calls that are still running.
    def check_spend(self) -> None:
        for what, dollars in self.guard.alarms(self.now()):
            self._tell("blocked", what=what, dollars=round(dollars, 6))
        self.end_blocked()

    def end_blocked(self) -> None:
        for call_id in self.guard.must_end():
            address, message = self.phones.get(call_id, (None, None))
            self._end(call_id, "block")
            if address:
                self.transport.sendto(sip.Message("BYE", message.headers["From"], headers={"Call-ID": call_id, "CSeq": "1 BYE"}).bytes(), address)

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(TICK_S)
            self.check_spend()


def accounts_from(passwords: dict[str, str]) -> dict[str, str]:
    return {account: sip.secret(account, REALM, password) for account, password in passwords.items()}


assert normalise("+0 800 0000") == "+08000000"
