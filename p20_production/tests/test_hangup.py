"""The one-hour soak's main leak: a hang-up that reaches the writer before the reader."""
import asyncio
import base64
import json

import pytest

from p18_phoneagent import wire
from p18_phoneagent.server import Desk, build_app
from p20_production.agent.hangup import HearTheHangUp

FRAMES_STILL_UNREAD = 5


async def hang_up_while_the_agent_talks(repaired: bool) -> str:
    """The phone is gone, some of its sound is still unread, and the agent is in the middle of a sentence."""
    gone = asyncio.Event()

    async def on_stream(line, start) -> None:
        brief = asyncio.create_task(line.play(b"\0" * 320 * 500))
        await line.closed.wait()                            # the worker's rule: when the line closes, the brief ends
        brief.cancel()

    app = build_app(on_stream, Desk())
    app = HearTheHangUp(app) if repaired else app
    start = {"event": "start", "sequenceNumber": "1", "streamSid": "MZ1", "start": {"streamSid": "MZ1", "callSid": "CA1", "accountSid": "AC1", "tracks": ["inbound"], "customParameters": {},
             "mediaFormat": wire.MEDIA_FORMAT}}
    sound = {"event": "media", "sequenceNumber": "2", "streamSid": "MZ1", "media": {"track": "inbound", "chunk": "1", "timestamp": "20", "payload": base64.b64encode(b"\xff" * 160).decode()}}
    text = lambda message: {"type": "websocket.receive", "text": json.dumps(message)}
    inbox = [{"type": "websocket.connect"}, text({"event": "connected", "protocol": "Call", "version": "1.0.0"}), text(start), *[text(sound)] * FRAMES_STILL_UNREAD, {"type": "websocket.disconnect", "code": 1006}]

    async def receive():
        if len(inbox) <= FRAMES_STILL_UNREAD:               # the first frame is read before the hang-up, the others after it
            await gone.wait()
        await asyncio.sleep(0)
        return inbox.pop(0)

    async def send(message):
        if message["type"] == "websocket.send":
            gone.set()
            raise OSError("the phone is gone")              # what uvicorn raises

    scope = {"type": "websocket", "path": "/media", "raw_path": b"/media", "root_path": "", "scheme": "ws", "query_string": b"", "headers": [], "subprotocols": [], "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 2)}
    call = asyncio.create_task(app(scope, receive, send))
    done, _ = await asyncio.wait({call}, timeout=1.0)
    if not done:
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        return "stuck"
    call.result()
    return "over"


@pytest.mark.parametrize("repaired, end", [(True, "over"), (False, "stuck")])
def test_a_hang_up_that_the_writer_meets_first(repaired, end):
    """The second line is P18's bug, on record. It turns red on the day P18 is repaired."""
    assert asyncio.run(hang_up_while_the_agent_talks(repaired)) == end
