"""Makes sure that the agent hears every hang-up.

What it is: a thin layer under P18's media server. A send to a phone that has
just hung up is dropped, instead of raising an error.
Why it exists in a voice agent: when such a send fails, starlette marks the
socket as unusable. The reader's next read then raises a different error from
the one P18 waits for, so nobody closes the line, and the task that is playing
sound waits forever with the whole call in memory. On a busy machine this
happened to about one call in four. With the send dropped, the reader goes on
until the real "disconnect" message arrives, and P18 ends the call as it should.
"""
from __future__ import annotations


class HearTheHangUp:
    def __init__(self, app, told=lambda what: None):
        self.app, self.told = app, told                     # `told` gets the kind of error, for a counter

    # [S18] The hang-up has one messenger: the reader. The writer must not get in its way.
    async def __call__(self, scope, receive, send) -> None:
        async def send_or_drop(message) -> None:
            try:
                await send(message)
            except OSError as error:                        # the phone is gone. The reader is about to be told
                self.told(f"dropped send, {type(error).__name__}")
        if scope["type"] != "websocket":
            return await self.app(scope, receive, send)
        try:
            await self.app(scope, receive, send_or_drop)
        except Exception as error:
            self.told(f"stream ended by {type(error).__name__}")
            raise
