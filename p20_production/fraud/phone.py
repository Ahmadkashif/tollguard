"""One simulated phone: it logs in, calls, hangs up, and notices when the gateway ends a call.

What it is: a SIP client that can only talk to this machine.
Why it exists in a voice agent: normal customers and the attacker use the
same messages. The gateway has to tell them apart by what they do.
"""
from __future__ import annotations

import asyncio
import random

from p20_production import HOST
from p20_production.fraud import sip
from p20_production.fraud.registrar import PROOF, REALM

WAIT_S = 1.0
TRIES = 3


class Phone(asyncio.DatagramProtocol):
    """`source` is a loopback address such as 127.0.0.2, so every attacker has its own."""

    def __init__(self, account: str, password: str, source: str, rng: random.Random):
        if not source.startswith("127."):
            raise ValueError("a test phone lives on this machine")
        self.account, self.password, self.source, self.rng = account, password, source, rng
        self.waiting: dict[tuple[str, str], asyncio.Future] = {}
        self.ended: dict[str, asyncio.Event] = {}
        self.count = 0

    async def open(self, port: int) -> "Phone":
        self.port = port
        self.transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(lambda: self, local_addr=(self.source, 0))
        reply = await self._ask("OPTIONS", "")
        if reply.headers.get("Server") != PROOF:
            self.close()
            raise RuntimeError("this is not the test registrar, so the drill stops")
        return self

    def close(self) -> None:
        self.transport.close()

    def datagram_received(self, data: bytes, address) -> None:
        message = sip.read(data)
        if message.method == "BYE":
            if event := self.ended.get(message.headers["Call-ID"]):
                event.set()
            self.transport.sendto(message.reply(200).bytes(), address)
            return
        future = self.waiting.get((message.headers["Call-ID"], message.headers["CSeq"]))
        if future and not future.done():
            future.set_result(message)

    async def _ask(self, method: str, to: str, call_id: str = "", extra: dict | None = None) -> sip.Message:
        """Send, wait, and send the same message again if nothing comes back."""
        self.count += 1
        call_id, turn = call_id or self._word(), f"{self.count} {method}"
        headers = {"Via": f"{sip.VERSION}/UDP {self.source}", "From": self.account, "To": to, "Call-ID": call_id, "CSeq": turn, **(extra or {})}
        data = sip.Message(method, to, headers=headers).bytes()
        future = self.waiting[(call_id, turn)] = asyncio.get_running_loop().create_future()
        try:
            for _ in range(TRIES):
                self.transport.sendto(data, (HOST, self.port))
                done, _ = await asyncio.wait({future}, timeout=WAIT_S)
                if done:
                    return future.result()
            raise TimeoutError(f"no answer to {method}")
        finally:
            del self.waiting[(call_id, turn)]

    def _word(self) -> str:
        return f"{self.rng.getrandbits(48):012x}"

    async def _with_login(self, method: str, to: str, password: str, call_id: str = "") -> int:
        challenge = await self._ask(method, to, call_id)
        if challenge.status != 401:
            return challenge.status
        given, cnonce = sip.fields(challenge.headers["WWW-Authenticate"]), self._word()
        proof = sip.answer(sip.secret(self.account, REALM, password), method, f"sip:{to}@test", given["nonce"], cnonce)
        login = f'Digest username="{self.account}", realm="{REALM}", nonce="{given["nonce"]}", uri="sip:{to}@test", response="{proof}", cnonce="{cnonce}", nc=00000001, qop=auth'
        return (await self._ask(method, to, call_id, {"Authorization": login})).status

    async def log_in(self, password: str | None = None) -> int:
        return await self._with_login("REGISTER", "", self.password if password is None else password)

    async def call(self, number: str, length_s: float) -> tuple[int, bool]:
        """Returns the status, and whether the gateway ended the call before we did."""
        call_id = self._word()
        self.ended[call_id] = over = asyncio.Event()
        try:
            status = await self._with_login("INVITE", number, self.password, call_id)
            if status != 200:
                return status, False
            try:
                await asyncio.wait_for(over.wait(), length_s)
            except asyncio.TimeoutError:
                await self._ask("BYE", number, call_id)
            return status, over.is_set()
        finally:
            del self.ended[call_id]
