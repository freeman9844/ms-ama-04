import json
import re
from collections import Counter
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


def _default_deployment_capacity():
    main = (ROOT / "infra" / "main.bicep").read_text(encoding="utf-8")
    for sku in ("chatModelSku", "decisionModelSku"):
        assert re.search(rf"^param {sku} string = 'GlobalStandard'", main, re.M)
    deployments = main.split("var modelDeployments = ", 1)[1].split("\n\n", 1)[0]
    # 기본 SKU의 삼항식 참 분기 또는 고정 용량만 읽는다. Decision은 모델명이 아닌 배포 별칭을 쓴다.
    rows = re.findall(
        r"^\s*\{ name: '([^']+)', (?:deploymentName: '([^']+)', )?format: [^{}]+?"
        r"capacity: (?:chatModelSku == 'GlobalStandard' \? )?(\d+)(?: : \d+)? \}",
        deployments, re.M,
    )
    return {alias or name: int(capacity) for name, alias, capacity in rows}


def _bicep_literal_vars(text):
    return dict(re.findall(r"^var (\w+) = '([\w.-]+)'", text, re.M))


def _env_models(module, variables=None):
    # 선언이 없을 때만 폴백을 허용한다. 식은 오프라인에서 배포명을 확정할 수 없다. 리터럴만 담은 var는 풀어서 본다.
    variables = variables or {}
    models = {}
    module = re.sub(r"^[ \t]*//.*$|/\*[\s\S]*?\*/", "", module, flags=re.M)
    for entry in re.finditer(r"\bname\s*:\s*'(\w+_MODEL|DECISION_DEPLOYMENT)'", module):
        name = entry[1]
        literal = re.match(r"\s*,?\s*value\s*:\s*(?:'([\w.-]+)'|(\w+))\s*\}", module[entry.end():])
        value = literal and (literal[1] or variables.get(literal[2]))
        assert value, f"{name} must have a literal deployment name"
        models[name] = value
    return models


@pytest.mark.parametrize("module", [
    """
    envVars: [
      { name: 'CHAT_MODEL', value: 'gpt-6-luna' }
      { name: 'TRANSLATE_MODEL', value: translateModel }
    ]
    """,
    "envVars: [{ name: 'CHAT_MODEL', value: 'gpt-6-luna' }, { name: 'TRANSLATE_MODEL', value: settings.translate }]",
])
def test_console_translate_variable_cannot_fall_back_to_chat(module):
    with pytest.raises(AssertionError, match="TRANSLATE_MODEL"):
        _env_models(module)


def test_commented_translation_override_keeps_chat_fallback():
    module = """envVars: [
      { name: 'CHAT_MODEL', value: 'gpt-6-luna' }
      /* Inactive override:
      { name: 'TRANSLATE_MODEL', value: translateModel }
      */
    ]"""
    assert _env_models(module) == {"CHAT_MODEL": "gpt-6-luna"}


def test_active_model_configuration():
    from evals.backend import Models
    from journey.activities import Deps
    from journey.metering import DECISION_MODEL
    from opsmetrics.prices import load_prices

    resources = (ROOT / "infra" / "resources.bicep").read_text(encoding="utf-8")

    def module(name):
        return resources.split(f"module {name} ", 1)[1].split("\n}", 1)[0]

    # Functions와 Service Bus 워커는 공용 runtimeSettings 변수로 모델 설정을 받습니다.
    runtime = resources.split("var runtimeSettings = ", 1)[1].split("\n}", 1)[0] + module("functions")
    function_settings = dict(re.findall(r"^\s*(\w+_MODEL|DECISION_DEPLOYMENT):\s*'?([^'\s]+)", runtime, re.M))
    bicep_vars = _bicep_literal_vars(resources)
    function_settings = {k: bicep_vars.get(v, v) for k, v in function_settings.items()}
    assert {"DATA_ASSEMBLY_MODEL", "GRIEVANCE_MODEL"}.isdisjoint(function_settings)
    roles = {
        "underwriting-analyst": "ANALYST_MODEL", "underwriting-reviewer": "REVIEWER_MODEL",
        "txn-classifier": "CLASSIFIER_MODEL", "early-warning-investigator": "EW_MODEL",
        "collections-agent": "COLLECTIONS_MODEL", "consent-notice-agent": "NOTICE_MODEL",
        "console-translator": "TRANSLATE_MODEL", "officer-assistant": "CHAT_MODEL",
    }
    assert roles.keys() == {a.name for a in AGENTS} - UNUSED_AGENTS
    defaults = {key: getattr(Deps, key.lower()) for key in roles.values() if key != "CHAT_MODEL"}
    assert function_settings == {**defaults, "DECISION_DEPLOYMENT": DECISION_MODEL}

    models = Models()
    console = _env_models(module("caConsole"))
    assert console["CHAT_MODEL"] == models.chat
    assert console.get("TRANSLATE_MODEL", console["CHAT_MODEL"]) == function_settings["TRANSLATE_MODEL"]
    eval_job = _env_models(module("evalJob"), bicep_vars)
    assert eval_job == {
        "EVAL_FULL_MODEL": models.full, "EVAL_MINI_MODEL": models.mini, "REVIEWER_MODEL": models.reviewer,
        "EVAL_JUDGE_MODEL": models.judge, "DECISION_DEPLOYMENT": models.decision,
    }
    capacity = _default_deployment_capacity()
    prices = load_prices()
    configured = {**function_settings, "CHAT_MODEL": console["CHAT_MODEL"]}
    active = set(configured.values()) | set(eval_job.values())
    assert active <= capacity.keys()
    assert active <= prices.keys()
    # 2026-12-17 gpt-6-luna 단가가 확인돼 활성 모델은 모두 비용 집계 대상이다.
    assert all(prices[m]["input_per_1m"] is not None and prices[m]["output_per_1m"] is not None for m in active)

    # 한 연결을 공유하는 즉시·사전 번역은 한 번만 센다. 평가와 별도 Decision API는 합산하지 않는다.
    total = Counter()
    for agent in AGENTS:
        if agent.name in roles:
            total[configured[roles[agent.name]]] += agent.tpm
    for deployment, tpm in total.items():
        assert tpm <= capacity[deployment] * 1_000, deployment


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
