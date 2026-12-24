"""Start, stop and drill the containers. Only this project's own ones.

What it is: a thin layer over `docker compose`, with the project name fixed in
the compose file, a memory check, and a port check before the first start.
Why it exists in a voice agent: a drill you can't repeat with one command
doesn't get repeated.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time

from p20_production import HOST, OUTPUT_DIR, PACKAGE_DIR

DOCKER = PACKAGE_DIR.parent / "docker"
COMPOSE = DOCKER / "compose.yaml"
AGENT = DOCKER / "compose.agent.yaml"
WATCHERS = ("prometheus", "grafana", "jaeger")
PORTS = {"GRAFANA_PORT": 3020, "PROMETHEUS_PORT": 9020, "JAEGER_PORT": 16020}
NEED_MB = 4000          # this stack's peak, about 1 GB without the agent, plus 3 GB left for the others
AGENT_MB = 2500         # the agent's own limit in compose.agent.yaml
LOAD_MB = 700           # the callers' limit


def compose(*args: str, env: dict | None = None, quiet: bool = True, check: bool = True) -> str:
    done = subprocess.run(["docker", "compose", "-f", str(COMPOSE), "-f", str(AGENT), *args], env=os.environ | (env or {}), text=True, capture_output=quiet)
    if check and done.returncode:
        raise SystemExit(f"docker compose {args[0]} failed:\n{(done.stderr or '')[-1500:]}")
    return done.stdout or ""


def free_mb() -> int:
    with open("/proc/meminfo") as file:
        return next(int(line.split()[1]) // 1024 for line in file if line.startswith("MemAvailable"))


def running() -> list[str]:
    return compose("ps", "--services", "--status", "running").split()


def check_room() -> None:
    if free_mb() < NEED_MB:
        raise SystemExit(f"{free_mb()} MB of memory is available and this needs {NEED_MB}. Nothing was started")
    for name, port in PORTS.items():
        port = int(os.environ.get(name, port))
        with socket.socket() as probe:
            if probe.connect_ex((HOST, port)) == 0:
                raise SystemExit(f"port {port} is taken. Choose another with {name}=<port>")


def up(env: dict | None = None) -> None:
    if not running():
        check_room()
    compose("up", "-d", "--wait", "redis", "registrar", *WATCHERS, env=env)


def agent_up(mock: bool = False, admit: int | None = None, two: bool = False, env: dict | None = None) -> None:
    """The agent beside the other containers. The memory check comes first, because its models are the largest thing here."""
    if two and not mock:
        raise SystemExit("two workers run with mocks only: two real ones need too much memory")
    settings = {"AGENT_MOCK": "1" if mock else "", "AGENT_ADMIT": str(admit or ""), "AGENT_SHOW_EVENTS": "1"} | (env or {})
    need = AGENT_MB + LOAD_MB + (3000 if running() else NEED_MB)
    if "agent" not in running() and free_mb() < need:
        raise SystemExit(f"{free_mb()} MB of memory is available and the agent needs {need}. Nothing was started")
    up()
    compose("up", "-d", "--wait", "front")
    compose("--profile", "two", "up", "-d", "--wait", "--force-recreate", "--no-deps", "agent", *(["agent-b"] if two else []), env=settings)      # always today's code


def load(program: str, *args: str, quiet: bool = True) -> str:
    """The callers, next to the agent. Returns what they printed, or prints it as it comes."""
    return compose("run", "--rm", "--no-deps", "-T", "load", f"p20_production.load.{program}", *args, quiet=quiet)


def down() -> None:
    compose("--profile", "*", "down")          # removes this project's containers and networks. The images stay


def usage(when: str) -> str:
    """One line per container, with the load of the whole machine."""
    ids = compose("ps", "-q").split()
    table = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.CPUPerc}} {{.MemUsage}}", *ids], capture_output=True, text=True).stdout
    return f"{when}, load {os.getloadavg()[0]:.1f}, {free_mb()} MB available\n" + "".join(f"  {line}\n" for line in sorted(table.splitlines()))


def drill(name: str, seed: int | None, defence: str, block_by: str, events: str, length_s: float) -> list[dict]:
    """One drill in containers, from an empty memory. Returns what the registrar wrote down."""
    path = OUTPUT_DIR / events
    path.unlink(missing_ok=True)
    env = {"DRILL": name, "DRILL_SEED": "" if seed is None else str(seed), "DEFENCE": defence, "BLOCK_BY": block_by, "EVENTS": events}
    compose("stop", "registrar", env=env)
    compose("exec", "-T", "redis", "redis-cli", "flushall")
    compose("up", "-d", "--wait", "redis", "registrar", *WATCHERS, env=env)
    time.sleep(12)                              # Grafana sees two rounds of the empty registrar first
    seen = [usage("start")]
    middle = threading.Timer(length_s / 2, lambda: seen.append(usage("middle")))
    middle.start()
    try:
        compose("run", "--rm", "-T", "--no-deps", "drill", env=env)
    finally:
        middle.cancel()
    seen.append(usage("end"))
    path.with_suffix(".stats.txt").write_text("".join(seen))
    return [json.loads(line) for line in path.read_text().splitlines()]
