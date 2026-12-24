"""Messages, the digest, and the registrar over real loopback sockets."""
import asyncio
import random

import pytest

from p20_production.fraud import sip
from p20_production.fraud.guard import Guard, Limits
from p20_production.fraud.phone import Phone
from p20_production.fraud.registrar import Registrar, accounts_from


def test_the_digest_matches_the_example_in_rfc_2617():
    stored = sip.secret("Mufasa", "testrealm@host.com", "Circle Of Life")
    assert sip.answer(stored, "GET", "/dir/index.html", "dcd98b7102dd2f0e8b11d0f600bfb0c093", "0a4f113b") == "6629fae49393a05397450978507c4ef1"


def test_a_message_survives_writing_and_reading():
    sent = sip.Message("INVITE", "+0 800-0001", headers={"Call-ID": "x", "CSeq": "1 INVITE"})
    got = sip.read(sent.bytes())
    assert (got.method, got.to, got.headers["Call-ID"]) == ("INVITE", "+0 800-0001", "x")
    assert sip.read(got.reply(403).bytes()).status == 403


@pytest.mark.parametrize("junk", [b"", b"hello", b"GET / HTTP/1.1\r\n\r\n", b"INVITE sip:1@test SIP/2.0\r\nno colon\r\n\r\n", b"A" * 9000])
def test_junk_is_refused(junk):
    with pytest.raises(ValueError):
        sip.read(junk)


async def _with_registrar(work):
    events = []
    registrar = Registrar(accounts_from({"1001": "right"}), Guard(Limits.load()), on_event=events.append)
    port = await registrar.start()
    try:
        return await work(registrar, port), events
    finally:
        await registrar.stop()


def _phone(password="right", source="127.0.1.1"):
    return Phone("1001", password, source, random.Random(1))


def test_login_call_and_hang_up():
    async def work(registrar, port):
        phone = await _phone().open(port)
        result = await phone.log_in(), await phone.call("555-0142", 0.05)
        phone.close()
        return result
    (login, call), events = asyncio.run(_with_registrar(work))
    assert login == 200 and call == (200, False)
    assert [e["kind"] for e in events] == ["login", "call", "call ended"]


def test_a_wrong_password_cannot_call_and_a_right_one_is_refused_after_the_lock():
    async def work(registrar, port):
        thief = await _phone("wrong", "127.0.0.11").open(port)
        statuses = [(await thief.call("+08000001", 0.05))[0] for _ in range(5)]
        right = await thief.log_in("right")
        thief.close()
        return statuses, right
    (statuses, right), events = asyncio.run(_with_registrar(work))
    assert statuses == [403] * 5 and right == 403
    assert not [e for e in events if e["kind"] == "call"]


def test_an_answer_cannot_be_used_twice():
    async def work(registrar, port):
        phone = await _phone().open(port)
        challenge = await phone._ask("REGISTER", "")
        nonce = sip.fields(challenge.headers["WWW-Authenticate"])["nonce"]
        proof = sip.answer(sip.secret("1001", "tollguard-test", "right"), "REGISTER", "sip:@test", nonce, "c")
        login = {"Authorization": f'Digest username="1001", nonce="{nonce}", response="{proof}", cnonce="c"'}
        result = (await phone._ask("REGISTER", "", extra=login)).status, (await phone._ask("REGISTER", "", extra=login)).status
        phone.close()
        return result
    assert asyncio.run(_with_registrar(work))[0] == (200, 403)


def test_a_repeated_invite_is_one_call():
    async def work(registrar, port):
        phone = await _phone().open(port)
        send, twice = phone.transport.sendto, lambda data, to: (send(data, to), send(data, to))
        phone.transport = type("T", (), {"sendto": staticmethod(twice), "close": phone.transport.close})()
        await phone.call("555-0142", 0.05)
        phone.close()
    _, events = asyncio.run(_with_registrar(work))
    assert [e["kind"] for e in events] == ["call", "call ended"]


def test_a_blocked_account_can_still_call_the_nurse():
    async def work(registrar, port):
        phone = await _phone().open(port)
        await phone.log_in()
        registrar.guard.block("1001", registrar.now())
        result = (await phone.call("+08000001", 0.05))[0], await phone.call("555-0100", 0.6)
        phone.close()
        return result
    (premium, nurse), events = asyncio.run(_with_registrar(work))
    assert premium == 403 and nurse == (200, False)         # 0.6 s: the spend check ran twice and left it alone
    assert events[-1]["kind"] == "call ended" and events[-1]["dollars"] > 0


def test_a_phone_lives_on_this_machine_and_talks_only_to_the_test_registrar():
    with pytest.raises(ValueError):
        Phone("1", "", "192.0.2.1", random.Random(1))

    async def other_server():
        class Other(asyncio.DatagramProtocol):
            def connection_made(self, t): self.t = t
            def datagram_received(self, d, a): self.t.sendto(sip.read(d).reply(200, Server="Something Else").bytes(), a)
        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(Other, local_addr=("127.0.0.1", 0))
        try:
            await _phone().open(transport.get_extra_info("sockname")[1])
        finally:
            transport.close()
    with pytest.raises(RuntimeError, match="not the test registrar"):
        asyncio.run(other_server())


def test_a_registrar_that_crashed_still_hangs_up_the_call_from_before(tmp_path):
    from p20_production.fraud.guard import FileStore

    async def work():
        store, events, accounts = FileStore(tmp_path / "guard.json"), [], accounts_from({"1001": "right"})
        first = Registrar(accounts, Guard(Limits.load(), store))
        port = await first.start()
        phone = await _phone().open(port)
        call = asyncio.create_task(phone.call("+08000001", 5.0))
        await asyncio.sleep(0.3)
        await first.stop(); await asyncio.sleep(0.05)   # its own memory is gone. Only the file is left
        second = Registrar(accounts, Guard(Limits.load(), store), on_event=events.append)
        await second.start(port)
        second.guard.block("1001", second.now())
        result = await asyncio.wait_for(call, 2.0)
        phone.close()
        await second.stop()
        return result, events
    result, events = asyncio.run(work())
    assert result == (200, True) and [e["kind"] for e in events] == ["call ended"] and events[0]["by"] == "block"
