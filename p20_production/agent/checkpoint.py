"""What is known so far, kept outside the worker after every turn.

What it is: one Redis key per call with P18's summary, and one hour to live.
Why it exists in a voice agent: if a worker dies, the call dies with it. The
nurse can still call back, if somebody else remembers who was on the line.
"""
from __future__ import annotations

import json

KEEP_S = 3600
KEY = "tollguard:call:"


class Checkpoints:
    """Without a Redis address it keeps nothing. A slow Redis must not slow a call, so errors are counted and passed over."""

    def __init__(self, url: str | None):
        self.redis, self.errors = None, 0
        if url:
            import redis.asyncio as redis
            self.redis = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)

    async def _try(self, work):
        try:
            return await work
        except Exception:
            self.errors += 1
            return None

    # [S20] After every turn. The stage says how the call ended, or that nobody ended it.
    async def keep(self, call_id: str, worker: str, stage: str, summary: dict) -> None:
        if self.redis:
            await self._try(self.redis.set(KEY + call_id, json.dumps({"worker": worker, "stage": stage, "summary": summary}), ex=KEEP_S))

    async def dropped(self, alive: set[str]) -> dict[str, dict]:
        """Calls that were still open on a worker that is gone."""
        found = {}
        async for key in self.redis.scan_iter(KEY + "*"):
            entry = json.loads(await self.redis.get(key) or "{}")
            if entry.get("stage") == "open" and entry["worker"] not in alive:
                found[key.decode().removeprefix(KEY)] = entry
        return found

    async def ready(self) -> bool:
        return self.redis is None or bool(await self._try(self.redis.ping()))
