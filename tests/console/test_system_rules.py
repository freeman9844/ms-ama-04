import json
import re
from pathlib import Path

import pytest

from console.system_rules import (
    AGENT_LANES,
    AGENTS,
    ALERT_TARGET,
    EDGES,
    NODES,
    UNUSED_AGENTS,
    Edge,
    Level,
    agent_bucket,
    agent_system_level,
    badge,
    edge_level,
    node_level,
    quality_level,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("health,total,failed,want", [
    ("Unavailable", 100, 0, Level.BAD), ("Degraded", 0, 0, Level.WARN), ("Available", 100, 2, Level.WARN),
    ("Available", 100, 1, Level.OK), ("Available", 0, 0, Level.OK), ("Available", 19, 10, Level.OK),
    ("Unknown", 0, 0, Level.GRAY), (None, 0, 0, Level.GRAY), (None, 19, 0, Level.GRAY), (None, 20, 0, Level.OK),
])
def test_node_level(health, total, failed, want):
    assert node_level(health, total, failed) is want


@pytest.mark.parametrize("total,failed,want", [(0, 0, Level.GRAY), (19, 19, Level.GRAY), (100, 1, Level.OK),
                                               (100, 2, Level.WARN), (100, 5, Level.WARN), (100, 6, Level.BAD)])
def test_edge_level(total, failed, want):
    assert edge_level(total, failed) is want


def test_agent_system_level():
    assert agent_system_level(100, 0, 6) is Level.WARN
    assert agent_system_level(100, 2, 0) is Level.WARN
    assert agent_system_level(100, 1, 5) is Level.OK
    assert agent_system_level(19, 0, 19) is Level.GRAY


def test_agent_lanes_cover_every_agent_once():
    names = [n for _, lane in AGENT_LANES for n in lane]
    assert sorted(names) == sorted(a.name for a in AGENTS)
    assert [k for k, _ in AGENT_LANES] == ["review", "post", "console", "unused"]
    assert UNUSED_AGENTS == {"data-assembly", "grievance-reply-agent"}


def test_agent_bucket():
    assert agent_bucket("underwriting-analyst", Level.OK, 100) == "ok"
    assert agent_bucket("underwriting-analyst", Level.WARN, 100) == "warn"
    assert agent_bucket("officer-assistant", Level.GRAY, 0) == "low"
    assert agent_bucket("collections-agent", Level.GRAY, 7) == "low"
    assert agent_bucket("data-assembly", Level.GRAY, 0) == "unused"
    assert agent_bucket("data-assembly", Level.GRAY, 5) == "low"
    assert agent_bucket("grievance-reply-agent", Level.WARN, 40) == "warn"


def test_console_calls_foundry_directly():
    assert Edge("console", "foundry", "dep", "console|services.ai.azure.com") in EDGES


def test_quality_level_uses_per_agent_target():
    assert quality_level("underwriting-analyst", 94, 100) is Level.WARN
    assert quality_level("underwriting-analyst", 95, 100) is Level.OK
    assert quality_level("underwriting-reviewer", 82, 100) is Level.OK
    assert quality_level("underwriting-reviewer", 79, 100) is Level.WARN
    assert quality_level("collections-agent", 0, 9) is Level.GRAY


def test_badge_priority():
    assert badge([Level.OK, Level.BAD, Level.WARN], [Level.GRAY]) is Level.BAD
    assert badge([Level.OK, Level.WARN], [Level.GRAY]) is Level.WARN
    assert badge([Level.OK], [Level.OK, Level.GRAY]) is Level.GRAY
    assert badge([Level.OK, Level.GRAY], [Level.OK]) is Level.OK


def test_agents_match_gateway_connections_and_bicep():
    from agents.gateway import CONNECTIONS
    text = (ROOT / "infra" / "resources.bicep").read_text(encoding="utf-8")
    tpm = {n: int(v) for n, v in re.findall(r"\{ name: '(gw-[a-z-]+)', tpm: (\d+) \}", text)}
    assert [(a.name, a.subscription) for a in AGENTS] == [(k, v) for k, v in CONNECTIONS.items() if k != "gateway-probe"]
    assert all(a.tpm == tpm[a.subscription] for a in AGENTS)


def test_alert_target_covers_shared_alerts_with_known_nodes():
    alerts = json.loads((ROOT / "src" / "shared" / "ops_alerts.json").read_text(encoding="utf-8"))
    assert set(ALERT_TARGET) == {a["name"] for a in alerts}
    assert set(ALERT_TARGET.values()) <= {n.key for n in NODES}


def test_graph_is_consistent():
    keys = [n.key for n in NODES]
    assert len(keys) == len(set(keys)) == 14
    assert {n.key for n in NODES if n.core} == {"console", "orchestrator", "apim", "foundry"}
    assert {n.key for n in NODES if n.pausable} == {"servicebus"}
    assert all(e.src in keys and e.dst in keys for e in EDGES)
    assert {e.source for e in EDGES} <= {"dep", "requests", "gateway", "appgw", "none"}
