"""One small web server setup for the worker and the front.

What it is: uvicorn without its own signal handling, because here a SIGTERM
means "finish the calls first" and not "stop now".
Why it exists in a voice agent: the default handler closes the sockets, and
every open socket is a person in the middle of a sentence.
"""
from __future__ import annotations

import contextlib

import uvicorn
from fastapi import FastAPI


def make_server(app: FastAPI, host: str, port: int) -> uvicorn.Server:
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning", ws="websockets-sansio", lifespan="off", ws_ping_interval=None, timeout_graceful_shutdown=2))
    server.install_signal_handlers = lambda: None
    server.capture_signals = contextlib.nullcontext
    return server
