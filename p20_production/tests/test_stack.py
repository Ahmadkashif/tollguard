"""The registrar's web side, and rules the compose file must keep. No containers are started here."""
import asyncio

import pytest
import yaml
from fastapi.testclient import TestClient

from p20_production.fraud.guard import Guard, Limits
from p20_production.fraud.registrar import Registrar, accounts_from
from p20_production.stack.control import AGENT, COMPOSE
from p20_production.stack.service import Numbers, build, layers_from

STACK = yaml.safe_load(COMPOSE.read_text())
AGENTS = yaml.safe_load(AGENT.read_text())


def web(obey: bool):
    events = []
    registrar = Registrar(accounts_from({"2002": "x"}), Guard(Limits.load()), on_event=events.append)
    return registrar, events, TestClient(build(registrar, Numbers(registrar.guard), obey))


ALERT = {"alerts": [{"status": "firing", "labels": {"account": "2002"}}, {"status": "firing", "labels": {"account": "nobody"}}, {"status": "resolved", "labels": {}}]}


def test_the_alert_blocks_only_when_told_to_obey_and_only_known_accounts():
    for obey in (False, True):
        registrar, events, client = web(obey)
        assert client.post("/alert", json=ALERT).status_code == 200
        assert list(registrar.guard.state["blocked"]) == (["2002"] if obey else [])
        client.post("/alert", json=ALERT)
        assert len(events) == int(obey)


def test_not_ready_without_its_memory_but_alive():
    _, _, client = web(False)                           # a store with no Redis behind it
    assert client.get("/ready").status_code == 503 and client.get("/health").status_code == 200


def test_metrics_count_a_live_call():
    registrar, _, client = web(False)
    decision = registrar.guard.may_call("2002", "+08000001", registrar.now())
    registrar.guard.call_started("a", "2002", decision, registrar.now() - 60)
    line = next(x for x in client.get("/metrics").text.splitlines() if x.startswith("tollguard_spend_dollars{"))
    assert float(line.split()[-1]) == pytest.approx(3.0, abs=0.05)


def test_the_grafana_arm_takes_the_gateways_own_alarms_away():
    assert layers_from("all", "grafana") == ("lockout", "limits") and len(layers_from("all", "gateway")) == 4


def test_ports_images_and_networks():
    for name, service in (STACK["services"] | AGENTS["services"]).items():
        assert all(p.startswith("127.0.0.1:") for p in service.get("ports", [])), name
        assert "@sha256:" in service["image"] or service["image"].startswith("p20-tollguard/"), name
        assert service["read_only"] and service["cap_drop"] == ["ALL"] and "mem_limit" in service, name
    assert STACK["networks"]["inside"]["internal"] is True and STACK["name"] == "p20-tollguard"


def test_the_agent_sees_only_packages_and_data():
    for name, service in AGENTS["services"].items():
        for mount in service["volumes"]:
            source, target, mode = mount.split(":")
            if source == "book":
                continue                                    # in memory, and only the bookings
            assert mode == "ro" or target == "/work/p20/p20_production/outputs", (name, mount)
            assert target.endswith(("/data", "/outputs", "_production", "_phoneagent", "_agent", "_clinicbrain", "_endpointer", "_phoneline")), (name, mount)
        assert "ports" not in service and service.get("networks", ["inside"]) == ["inside"], name
        assert service.get("network_mode", "service:front") == "service:front", name


def test_the_alert_uses_the_same_limit_as_the_gateway():
    rule = yaml.safe_load((COMPOSE.parent / "grafana/provisioning/alerting/spend.yaml").read_text())["groups"][0]["rules"][0]
    assert rule["data"][1]["model"]["conditions"][0]["evaluator"]["params"] == [Limits.load().spend_limit]


def test_the_dashboards_ask_for_numbers_that_exist():
    from p20_production.watch.metrics import AgentNumbers
    import json
    import re
    from prometheus_client import generate_latest
    guard = Guard(Limits.load())
    guard.call_started("a", "2002", guard.may_call("2002", "+08000001", 0.0), 0.0)
    text = generate_latest(AgentNumbers().registry).decode() + generate_latest(Numbers(guard).registry).decode()
    ours = set(re.findall(r"^# TYPE (\S+)", text, re.M))
    ours |= {n + end for n in ours for end in ("_bucket", "_sum", "_count")}
    for name in ("calls", "fraud"):
        for panel in json.loads((COMPOSE.parent / f"grafana/dashboards/{name}.json").read_text())["panels"]:
            for target in panel["targets"]:
                asked = set(re.findall(r"\b(?:agent|tollguard|process)_[a-z_]+", target["expr"]))
                asked -= {"process_resident_memory_bytes"}      # prometheus_client's own, seen in the live worker
                assert asked <= ours, (panel["title"], asked - ours)
