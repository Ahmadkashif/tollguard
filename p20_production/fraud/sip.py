"""The part of SIP that a phone needs to log in and to call: text messages and the digest login.

What it is: read and write SIP messages, and compute the answer to a login
challenge (RFC 3261 and RFC 2617).
Why it exists in a voice agent: a phone account is a name and a password.
The password never crosses the wire, but anybody may try to guess it.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

VERSION = "SIP/2.0"
MAX_BYTES = 8_000
REASONS = {100: "Trying", 200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
           405: "Method Not Allowed", 429: "Too Many Requests", 481: "Call Does Not Exist"}
QUOTED = re.compile(r'(\w+)=(?:"([^"]*)"|([^\s,]+))')


@dataclass
class Message:
    """A request has a method and an address. A response has a status."""
    method: str = ""
    to: str = ""
    status: int = 0
    headers: dict[str, str] = field(default_factory=dict)

    def bytes(self) -> bytes:
        first = f"{VERSION} {self.status} {REASONS.get(self.status, 'Unknown')}" if self.status else f"{self.method} sip:{self.to}@test {VERSION}"
        lines = [first, *(f"{name}: {value}" for name, value in self.headers.items()), "Content-Length: 0", "", ""]
        return "\r\n".join(lines).encode()

    def reply(self, status: int, **headers: str) -> "Message":
        same = {k: self.headers[k] for k in ("Via", "From", "To", "Call-ID", "CSeq") if k in self.headers}
        return Message(status=status, headers=same | {k.replace("_", "-"): v for k, v in headers.items()})


def read(data: bytes) -> Message:
    """Raises ValueError for anything that is not one whole SIP message."""
    if len(data) > MAX_BYTES:
        raise ValueError("too long")
    first, *rest = data.decode("utf-8").split("\r\n\r\n")[0].split("\r\n")
    headers = {}
    for line in rest:
        name, colon, value = line.partition(":")
        if not colon:
            raise ValueError("a header has no colon")
        headers[name.strip()] = value.strip()
    if first.startswith(VERSION + " "):
        return Message(status=int(first.split(" ")[1]), headers=headers)
    match = re.fullmatch(rf"([A-Z]+) sip:(.*)@test {re.escape(VERSION)}", first)
    if not match:
        raise ValueError("not a SIP request")
    return Message(method=match[1], to=match[2], headers=headers)


def fields(header: str) -> dict[str, str]:
    """`Digest username="2001", nc=00000001` as a dictionary."""
    return {name: quoted or plain for name, quoted, plain in QUOTED.findall(header)}


def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


def secret(user: str, realm: str, password: str) -> str:
    """What the registrar stores instead of the password."""
    return _md5(f"{user}:{realm}:{password}")


# [S4] The password is mixed with a one-time number, so a copied answer is useless. A guessed password still works.
def answer(stored: str, method: str, uri: str, nonce: str, cnonce: str, count: str = "00000001") -> str:
    return _md5(f"{stored}:{nonce}:{count}:{cnonce}:auth:{_md5(f'{method}:{uri}')}")
