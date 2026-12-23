"""The registrar as a container: SIP on its own 127.0.0.1, metrics and health on the inside network.

What it is: the same `Registrar` and `Guard` as in the live drill, with Redis
as their memory, a page of numbers for Prometheus, and a door for Grafana's
alert.
Why it exists in a voice agent: a service needs to say whether it is ready,
what it is doing, and what it remembers after a restart.
"""
from __future__ import annotations

import asyncio
import json
import os
import time

import uvicorn
from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, generate_latest
from prometheus_client.core import GaugeMetricFamily

from p20_production import OUTPUT_DIR
from p20_production.fraud import drill as drills
from p20_production.fraud.guard import LAYERS, Guard, Limits, RedisStore
from p20_production.fraud.registrar import Registrar, accounts_from

SIP_PORT, HTTP_PORT = 5060, 8001


class Numbers:
    """Counters move with the registrar's events. Spend is worked out at the moment Prometheus asks."""

    def __init__(self, guard: Guard):
        self.guard, self.registry = guard, CollectorRegistry()
        self.logins = Counter("tollguard_logins", "Logins by result", ["result"], registry=self.registry)
        self.locks = Counter("tollguard_locks", "Locks set", ["kind"], registry=self.registry)
        self.calls = Counter("tollguard_calls", "Calls by result", ["result"], registry=self.registry)
        self.blocks = Counter("tollguard_blocks", "Blocks set", ["kind"], registry=self.registry)
        self.registry.register(self)

    def count(self, event: dict) -> None:
        kind = event["kind"]
        if kind.startswith("login"):
            self.logins.labels({"login": "worked", "login failed": "wrong password", "login refused": "refused by a lock"}[kind]).inc()
        elif kind == "locked":
            self.locks.labels(event["what"].split()[0]).inc()
        elif kind == "blocked":
            self.blocks.labels(event["what"].split()[0]).inc()
        elif kind in ("call", "call refused"):
            self.calls.labels("placed" if kind == "call" else event["reason"]).inc()

    # [S7] Live calls are in this number, so the line on the dashboard climbs while a call is still going.
    def collect(self):
        now, state = time.time(), self.guard.state
        spend = GaugeMetricFamily("tollguard_spend_dollars", "Dollars in 24 hours, live calls included, invented rates", labels=["account"])
        live = GaugeMetricFamily("tollguard_live_calls", "Calls in progress", labels=["account"])
        blocked = GaugeMetricFamily("tollguard_blocked", "1 while blocked", labels=["what"])
        for account in sorted({c["account"] for c in state["live"].values()} | {s[1] for s in state["spent"]}):
            spend.add_metric([account], self.guard.spend(now, account, always=False))
            live.add_metric([account], sum(c["account"] == account for c in state["live"].values()))
        for account in state["blocked"]:
            blocked.add_metric([account], 1)
        blocked.add_metric(["calls abroad"], int(bool(state["provider_blocked_at"])))
        yield from (spend, live, blocked)
        yield GaugeMetricFamily("tollguard_abroad_dollars", "Dollars in 24 hours on calls abroad, everybody", value=self.guard.spend(now, abroad=True, always=False))
        yield GaugeMetricFamily("tollguard_spend_limit_dollars", "The limit for one account", value=self.guard.limits.spend_limit)
        yield GaugeMetricFamily("tollguard_abroad_limit_dollars", "The limit for everybody", value=self.guard.limits.provider_limit)


def build(registrar: Registrar, numbers: Numbers, obey_grafana: bool) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health() -> dict:
        return {"alive": True}

    @app.get("/ready")
    def ready(response: Response) -> dict:
        try:
            registrar.guard.store.redis.ping()
            return {"ready": True}
        except Exception as error:                      # any reason not to reach the memory means not ready
            response.status_code = 503
            return {"ready": False, "why": type(error).__name__}

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(numbers.registry), media_type=CONTENT_TYPE_LATEST)

    # [S8] The slower arm. Grafana saw the number late, then told us.
    @app.post("/alert")
    async def alert(request: Request) -> dict:
        firing = [a["labels"].get("account") for a in (await request.json()).get("alerts", []) if a.get("status") == "firing"]
        for account in firing if obey_grafana else []:
            if account in registrar.accounts and account not in registrar.guard.state["blocked"]:
                now = registrar.now()
                registrar.guard.block(account, now)
                registrar.guard.save()
                registrar._tell("blocked", what=f"account {account}", dollars=round(registrar.guard.spend(now, account, always=False), 6))
        registrar.end_blocked()
        return {"obeyed": obey_grafana, "accounts": firing}

    return app


def layers_from(text: str, block_by: str) -> tuple[str, ...]:
    layers = {"all": LAYERS, "none": ()}.get(text, tuple(text.split(",")))
    return tuple(name for name in layers if block_by != "grafana" or name not in ("alarm", "provider"))


async def serve() -> None:
    script, block_by = drills.Drill.load(os.environ.get("DRILL") or "a"), os.environ.get("BLOCK_BY", "gateway")
    seed = int(os.environ.get("DRILL_SEED") or script.seed)
    guard = Guard(Limits.load(layers=layers_from(os.environ.get("DEFENCE", "all"), block_by)), RedisStore(os.environ["REDIS_URL"]))
    numbers, name = Numbers(guard), os.environ.get("EVENTS")
    log = open(OUTPUT_DIR / name, "a", buffering=1) if name else None

    def keep(event: dict) -> None:
        numbers.count(event)
        if log:
            log.write(json.dumps(event) + "\n")

    normal = drills.customers(seed, script.length_s)
    registrar = Registrar(accounts_from(drills.all_accounts(script, normal)), guard, time.time, keep)
    await registrar.start(SIP_PORT)
    # This address is inside the container. The compose file publishes no port for it.
    server = uvicorn.Server(uvicorn.Config(build(registrar, numbers, block_by == "grafana"), host="0.0.0.0", port=HTTP_PORT, log_level="warning"))
    try:
        await server.serve()                            # ends on SIGTERM
    finally:
        await registrar.stop()


if __name__ == "__main__":
    asyncio.run(serve())
