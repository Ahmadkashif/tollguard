"""Checks on the running stack. Skipped when it is down: start it with ./vl -m p20_production up"""
import json
import subprocess

import pytest

from p20_production import OUTPUT_DIR
from p20_production.stack.control import compose, running

FIVE = ("redis", "registrar", "prometheus", "grafana", "jaeger")
OUTSIDE = ("1.1.1.1:443", "1.1.1.1:80", "8.8.8.8:53")


def _up() -> bool:
    try:
        return set(FIVE) <= set(running())
    except (SystemExit, FileNotFoundError):
        return False


pytestmark = [pytest.mark.docker, pytest.mark.skipif(not _up(), reason="the stack is down")]


def _id(service: str) -> str:
    return compose("ps", "-q", service).strip()


def _try(service: str, address: str) -> str:
    """The test program runs from our own image inside the other container's network, because Jaeger's has no shell."""
    host, port = address.split(":")
    code = f"import socket\ntry:\n socket.create_connection(('{host}',{port}),3); print('REACHED')\nexcept OSError as e: print('no way out:', e)"
    done = subprocess.run(["docker", "run", "--rm", "--name", f"p20-tollguard-outside-{service}", "--label", "com.docker.compose.project=p20-tollguard", "--network", f"container:{_id(service)}",
                           "--cap-drop", "ALL", "--read-only", "p20-tollguard/drill:1", "python", "-c", code], capture_output=True, text=True, timeout=60)
    return done.stdout.strip() or done.stderr.strip()


def test_no_container_reaches_the_outside():
    every = FIVE + (("front",) if "front" in running() else ())             # the agent and the callers live in its network
    rows = [(service, address, _try(service, address)) for service in every for address in OUTSIDE]
    (OUTPUT_DIR / "run_no_way_out.txt").write_text("".join(f"{s:<12}{a:<16}{r}\n" for s, a, r in rows))
    assert all(r.startswith("no way out") for _, _, r in rows), rows


def test_every_published_port_is_on_this_machine_only():
    for service in FIVE:
        ports = json.loads(subprocess.run(["docker", "inspect", "-f", "{{json .NetworkSettings.Ports}}", _id(service)], capture_output=True, text=True).stdout)
        assert all(b["HostIp"] == "127.0.0.1" for bound in ports.values() for b in bound or []), (service, ports)
