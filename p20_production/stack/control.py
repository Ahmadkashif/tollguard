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

COMPOSE = PACKAGE_DIR.parent / "docker" / "compose.yaml"
WATCHERS = ("prometheus", "grafana", "jaeger")
PORTS = {"GRAFANA_PORT": 3020, "PROMETHEUS_PORT": 9020, "JAEGER_PORT": 16020}
NEED_MB = 4000          # this stack's peak, about 1 GB without the agent, plus 3 GB left for the others


def compose(*args: str, env: dict | None = None, quiet: bool = True, check: bool = True) -> str:
    done = subprocess.run(["docker", "compose", "-f", str(COMPOSE), *args], env=os.environ | (env or {}), text=True, capture_output=quiet)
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
