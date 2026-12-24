"""시스템 상태(/system) 판정 규칙과 정적 표. 순수 모듈이다(I/O·Azure 의존 없음).

임계값은 이 파일의 상수 한 곳에만 둔다. 비율 비교는 경보 KQL처럼 초과(>) 기준이다.
"""
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

MIN_SYSTEM_SAMPLE = 20
MIN_QUALITY_SAMPLE = 10
FAIL_WARN_PCT = 1.0
FAIL_BAD_PCT = 5.0
THROTTLE_WARN_PCT = 5.0
DEFAULT_QUALITY_TARGET_PCT = 95.0
QUALITY_TARGET_PCT: dict[str, float] = {"underwriting-reviewer": 80.0}


class Level(StrEnum):
    OK = "ok"
    WARN = "warn"
    BAD = "bad"
    GRAY = "gray"


_SEVERITY = {Level.GRAY: 0, Level.OK: 1, Level.WARN: 2, Level.BAD: 3}


def quality_target(agent: str) -> float:
    return QUALITY_TARGET_PCT.get(agent, DEFAULT_QUALITY_TARGET_PCT)


@dataclass(frozen=True)
class Node:
    key: str
    label: str
    resource_types: tuple[str, ...]
    name_prefixes: tuple[str, ...]
    roles: tuple[str, ...]  # AppRoleName 접두사
    core: bool = False
    pausable: bool = False
    # 요청을 받지 않는 노드(Service Bus 워커)는 들어오는 화살표 대신 나가는 의존성 호출로 판정한다.
    outgoing: bool = False


# Orchestrator 런타임(Container Apps 워커 wk-*와 job-wake)의 AppRoleName 접두사. 워커는 AppRequests를 내지 않는다.
RUNTIME_ROLES: tuple[str, ...] = ("wk-", "job-wake")
_RT = ",".join(RUNTIME_ROLES)


NODES: tuple[Node, ...] = (
    Node("appgw", "Application Gateway", ("microsoft.network/applicationgateways",), ("agw",), ()),
    Node("console", "Underwriter console", ("microsoft.app/containerapps",), ("ca-console",), ("console",), core=True),
    Node("orchestrator", "Orchestrator", ("microsoft.app/containerapps", "microsoft.app/jobs"), RUNTIME_ROLES, (),
         core=True, outgoing=True),
    Node("cosmos", "Cosmos DB", ("microsoft.documentdb/databaseaccounts",), ("cosmos",), ()),
    Node("policy", "Policy engine", ("microsoft.app/containerapps",), ("ca-policy",), ("policy",)),
    Node("mockapi", "Mock API", ("microsoft.app/containerapps",), ("ca-mockapi",), ("mockapi",)),
    Node("foundry", "Foundry", ("microsoft.cognitiveservices/accounts",), ("ais",), (), core=True),
    Node("apim", "AI gateway (APIM)", ("microsoft.apimanagement/service",), ("apim-",), ("apim-",), core=True),
    Node("models", "Model deployments", ("microsoft.cognitiveservices/accounts/deployments",), (), ()),
    Node("blob", "Blob Storage", ("microsoft.storage/storageaccounts",), ("stdat",), ()),
    Node("keyvault", "Key Vault", ("microsoft.keyvault/vaults",), ("kv",), ()),
    Node("search", "AI Search", ("microsoft.search/searchservices",), ("srch", "search"), ()),
    Node("servicebus", "Service Bus", ("microsoft.servicebus/namespaces",), ("sb",), (), pausable=True),
)


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    source: str  # "dep" | "requests" | "gateway" | "appgw" | "none"
    # dep: "<호출 역할 접두사[,접두사...]>|<Target 부분 문자열>", requests: 역할 접두사, gateway: agents|decision|backend
    match: str
    dashed: bool = False


EDGES: tuple[Edge, ...] = (
    Edge("appgw", "console", "appgw", ""),
    Edge("console", "cosmos", "dep", "console|documents.azure.com"),
    Edge("console", "servicebus", "dep", "console|servicebus.windows.net"),
    Edge("servicebus", "orchestrator", "dep", f"{_RT}|servicebus.windows.net"),
    Edge("console", "foundry", "dep", "console|services.ai.azure.com"),
    Edge("orchestrator", "foundry", "dep", f"{_RT}|services.ai.azure.com"),
    Edge("foundry", "apim", "gateway", "agents"),
    Edge("orchestrator", "apim", "gateway", "decision", dashed=True),
    Edge("apim", "models", "gateway", "backend"),
    Edge("foundry", "search", "none", "", dashed=True),
    Edge("orchestrator", "policy", "dep", f"{_RT}|ca-policy"),
    Edge("orchestrator", "mockapi", "dep", f"{_RT}|ca-mockapi"),
    Edge("orchestrator", "cosmos", "dep", f"{_RT}|documents.azure.com"),
    Edge("orchestrator", "blob", "dep", f"{_RT}|blob.core.windows.net"),
    Edge("orchestrator", "keyvault", "dep", f"{_RT}|vault.azure.net"),
)


@dataclass(frozen=True)
class Agent:
    name: str
    subscription: str
    tpm: int


# agents.gateway.CONNECTIONS에서 gateway-probe를 뺀 순서. TPM은 infra/resources.bicep의 gateways 값이다.
AGENTS: tuple[Agent, ...] = (
    Agent("underwriting-analyst", "gw-analyst", 250000),
    Agent("early-warning-investigator", "gw-early-warning", 150000),
    Agent("underwriting-reviewer", "gw-reviewer", 50000),
    Agent("data-assembly", "gw-data-assembly", 40000),
    Agent("txn-classifier", "gw-txn-classifier", 20000),
    Agent("collections-agent", "gw-collections", 10000),
    Agent("consent-notice-agent", "gw-consent-notice", 5000),
    Agent("grievance-reply-agent", "gw-grievance", 5000),
    Agent("officer-assistant", "gw-officer-chat", 200000),
    Agent("console-translator", "gw-translator", 50000),
)

AGENT_LANES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("review", ("txn-classifier", "underwriting-analyst", "underwriting-reviewer")),
    ("post", ("early-warning-investigator", "collections-agent", "consent-notice-agent")),
    ("console", ("officer-assistant", "console-translator")),
    ("unused", ("data-assembly", "grievance-reply-agent")),
)
UNUSED_AGENTS: frozenset[str] = frozenset(AGENT_LANES[-1][1])

DECISION_ROW = "txn-classifier (Decision-1.1)"

ALERT_TARGET: dict[str, str] = {
    "alert-runtime-exceptions": "orchestrator",
    "alert-agent-step-failure": "orchestrator",
    "alert-policy-circuit-open": "policy",
    "alert-rules-integrity": "policy",
    "alert-gateway-throttle": "apim",
}


def _fail_over(total: int, failed: int, pct: float) -> bool:
    return failed * 100 > pct * total


def node_level(health: str | None, total: int, failed: int) -> Level:
    if health == "Unavailable":
        return Level.BAD
    enough = total >= MIN_SYSTEM_SAMPLE
    if health == "Degraded" or (enough and _fail_over(total, failed, FAIL_WARN_PCT)):
        return Level.WARN
    if health == "Available" or enough:
        return Level.OK
    return Level.GRAY


def edge_level(total: int, failed: int) -> Level:
    if total < MIN_SYSTEM_SAMPLE:
        return Level.GRAY
    if _fail_over(total, failed, FAIL_BAD_PCT):
        return Level.BAD
    if _fail_over(total, failed, FAIL_WARN_PCT):
        return Level.WARN
    return Level.OK


def agent_system_level(total: int, failed: int, throttled: int) -> Level:
    if total < MIN_SYSTEM_SAMPLE:
        return Level.GRAY
    if _fail_over(total, failed, FAIL_WARN_PCT) or _fail_over(total, throttled, THROTTLE_WARN_PCT):
        return Level.WARN
    return Level.OK


def agent_bucket(agent: str, level: Level, total: int) -> str:
    """GRAY는 초록이 아니다. 미사용 에이전트의 0건만 'unused'이고, 나머지 GRAY는 'low'다."""
    if level is not Level.GRAY:
        return level.value
    return "unused" if agent in UNUSED_AGENTS and total == 0 else "low"


def quality_level(agent: str, adopted: int, total: int) -> Level:
    if total < MIN_QUALITY_SAMPLE:
        return Level.GRAY
    return Level.WARN if adopted * 100 < quality_target(agent) * total else Level.OK


def worst(levels: Iterable[Level]) -> Level:
    return max(levels, key=_SEVERITY.__getitem__, default=Level.GRAY)


def badge(system: Iterable[Level], core: Iterable[Level]) -> Level:
    """BAD·WARN은 시스템 전체에서, GRAY는 핵심 노드에서만 올린다. 핵심이 비면 회색이다."""
    system_worst = worst(system)
    if system_worst in (Level.BAD, Level.WARN):
        return system_worst
    core = list(core)
    return Level.GRAY if not core or Level.GRAY in core else Level.OK
