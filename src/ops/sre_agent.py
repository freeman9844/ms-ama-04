"""Azure SRE Agent 수명 주기: 별도 리소스 그룹(rg-<env>-sre)에 만들고(up), 점검하고(check), 지웁니다(down).

에이전트는 생성부터 삭제까지 상시 비용(시간당 4 AAU = $0.40)이 나가고 중지해도 멈추지 않습니다.
그래서 IaC(infra/sre-agent)로 필요할 때 만들고 리소스 그룹째 지우는 방식을 씁니다.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from ops.azcli import OpsError, Runner, is_not_found, rest_patch, rest_put, subscription_runner
from ops.azdenv import get_env

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path("infra") / "sre-agent" / "main.bicep"
AUTOMATIONS = Path("infra") / "sre-agent" / "automations.json"
AGENT_API = "2025-05-01-preview"
DATA_PLANE = "https://azuresre.dev"
EXTENDED_KINDS = (  # (automations.json 키, 데이터 평면 경로, 본문 type). 필터가 하위 에이전트를 참조하므로 순서가 중요합니다.
    ("subagents", "agents", "ExtendedAgent"),
    ("incidentFilters", "incidentFilters", "IncidentFilter"),
    ("scheduledTasks", "scheduledtasks", "ScheduledTask"),
)
TARGET_ROLES = {
    "acdd72a7-3385-48ef-bd42-f606fba81ae7": "Reader",
    "73c42c96-874c-492b-b04d-ab87d138a893": "Log Analytics Reader",
}


@dataclass(frozen=True)
class Names:
    environment: str
    subscription: str
    location: str
    target_group: str
    group: str
    agent: str

    @property
    def agent_url(self) -> str:
        return (f"https://management.azure.com/subscriptions/{self.subscription}/resourceGroups/{self.group}"
                f"/providers/Microsoft.App/agents/{self.agent}")

    @property
    def identity(self) -> str:
        return f"id-{self.agent}"

    @property
    def target_scope(self) -> str:
        return f"/subscriptions/{self.subscription}/resourceGroups/{self.target_group}"


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def names(env: dict[str, str]) -> Names:
    environment = env.get("AZURE_ENV_NAME", "").strip()
    if not environment:
        raise OpsError("azd 환경에 AZURE_ENV_NAME이 없습니다.")
    return Names(environment=environment, subscription=env.get("AZURE_SUBSCRIPTION_ID", "").strip(),
                 location=env.get("AZURE_LOCATION", "koreacentral"),
                 target_group=env.get("AZURE_RESOURCE_GROUP") or f"rg-{environment}",
                 group=f"rg-{environment}-sre", agent=f"sre-{environment}")


def load_automations(root: Path, target_group: str) -> dict:
    text = (root / AUTOMATIONS).read_text(encoding="utf-8")
    # JSON 문자열 안의 자리표시자만 바꾸므로 이스케이프가 필요한 문자는 들어가지 않습니다(리소스 그룹 이름).
    return json.loads(text.replace("{targetResourceGroup}", target_group))


def _api(url: str) -> str:
    return f"{url}?api-version={AGENT_API}"


def _extended_url(endpoint: str, kind: str, name: str) -> str:
    return f"{endpoint.rstrip('/')}/api/v2/extendedAgent/{kind}/{quote(name, safe='')}"


def _operator_id(runner: Runner, env: dict[str, str]) -> str:
    operator = env.get("AZURE_PRINCIPAL_ID", "").strip()
    if not operator:
        operator = runner(["az", "ad", "signed-in-user", "show", "--query", "id", "-o", "tsv"]).strip()
    if not operator:
        raise OpsError("운영자 Entra 객체 ID를 확인하지 못했습니다(az login 상태를 확인하세요).")
    return operator


def _wait_succeeded(az: Runner, n: Names, *, sleep: Callable[[float], None], wait: float,
                    timeout: float = 1200) -> None:
    """인시던트 플랫폼 PATCH 뒤 데이터 평면에 반영될 때까지(provisioningState=Succeeded) 기다립니다.

    실측: PATCH 뒤 수 분간 InProgress이고, 그동안 필터 PUT은
    IncidentPlatformConfigurationPending(플랫폼 'None')으로 거부됩니다.
    """
    waited = 0.0
    while True:
        state = (_get(az, _api(n.agent_url)).get("properties") or {}).get("provisioningState")
        if state == "Succeeded":
            return
        if state in ("Failed", "Canceled") or waited >= timeout:
            raise OpsError(f"{n.agent} provisioningState={state}: 자동화를 적용할 수 없습니다.")
        sleep(wait)
        waited += wait


def apply_automations(az: Runner, n: Names, endpoint: str, spec: dict, *,
                      sleep: Callable[[float], None], attempts: int, retry_wait: float) -> list[str]:
    """인시던트 플랫폼(ARM PATCH) → 하위 에이전트·인시던트 필터·예약 작업(데이터 평면 PUT). 적용한 항목을 돌려줍니다."""
    applied = []
    platform = spec.get("incidentPlatform")
    if platform:
        current = (_get(az, _api(n.agent_url)).get("properties") or {}).get("incidentManagementConfiguration") or {}
        # 같은 설정을 다시 PATCH하면 에이전트가 다시 InProgress로 바뀌므로 다를 때만 보냅니다.
        if any(current.get(key) != value for key, value in platform.items()):
            rest_patch(az, _api(n.agent_url), {"properties": {"incidentManagementConfiguration": platform}})
        applied.append(f"incidentPlatform/{platform['type']}")
    _wait_succeeded(az, n, sleep=sleep, wait=retry_wait)
    items = [(kind, kind_type, item) for key, kind, kind_type in EXTENDED_KINDS for item in spec.get(key, [])]
    for kind, kind_type, item in items:
        body = {"name": item["name"], "type": kind_type, "tags": [], "properties": item["properties"]}
        url = _extended_url(endpoint, kind, item["name"])
        # 인시던트 플랫폼을 바꾼 직후에는 초기화가 끝나지 않아 필터 PUT이 실패할 수 있어 재시도합니다.
        for attempt in range(1, attempts + 1):
            try:
                rest_put(az, url, body, resource=DATA_PLANE)
                break
            except OpsError:
                if attempt == attempts:
                    raise
                sleep(retry_wait)
        applied.append(f"{kind}/{item['name']}")
    return applied


def up(runner: Runner, *, root: Path = ROOT, sleep: Callable[[float], None] = time.sleep,
       attempts: int = 4, retry_wait: float = 30) -> dict[str, object]:
    env = get_env(runner)
    n = names(env)
    az = subscription_runner(runner, env)
    appi = env.get("APPLICATIONINSIGHTS_RESOURCE_ID", "").rstrip("/").rsplit("/", 1)[-1] or f"appi-{n.environment}"
    raw = az(["az", "deployment", "sub", "create", "-n", f"sre-agent-{n.environment}", "-l", n.location,
              "-f", str(root / TEMPLATE),
              "-p", f"environmentName={n.environment}", f"location={n.location}",
              f"targetResourceGroupName={n.target_group}", f"appInsightsName={appi}",
              f"operatorPrincipalId={_operator_id(runner, env)}",
              "--query", "properties.outputs", "-o", "json"])
    # az CLI는 출력 키를 camelCase로 바꿉니다(SRE_AGENT_X → srE_AGENT_X). 대문자로 되돌립니다.
    outputs = {key.upper(): value.get("value") for key, value in (json.loads(raw or "{}") or {}).items()}
    endpoint = outputs.get("SRE_AGENT_ENDPOINT")
    if not endpoint:
        raise OpsError("배포 출력에 SRE_AGENT_ENDPOINT가 없습니다.")
    outputs["applied"] = apply_automations(az, n, str(endpoint), load_automations(root, n.target_group),
                                           sleep=sleep, attempts=attempts, retry_wait=retry_wait)
    return outputs


def _get(az: Runner, url: str, resource: str | None = None) -> dict:
    args = ["az", "rest", "--method", "get", "--url", url]
    if resource:
        args += ["--resource", resource]
    return json.loads(az(args) or "{}")


def _principals(agent: dict) -> list[str]:
    identity = agent.get("identity") or {}
    ids = [identity.get("principalId")]
    ids += [v.get("principalId") for v in (identity.get("userAssignedIdentities") or {}).values()]
    return [i for i in ids if i]


def _role_ids(az: Runner, scope: str, principal: str) -> list[dict]:
    return json.loads(az(["az", "role", "assignment", "list", "--scope", scope, "--assignee", principal,
                          "--query", "[].{id:id, role:roleDefinitionId}", "-o", "json"]) or "[]")


def check(runner: Runner, *, root: Path = ROOT) -> list[Check]:
    """에이전트 상태·인시던트 플랫폼·커넥터·대상 그룹 역할·데이터 평면 자동화를 확인합니다."""
    env = get_env(runner)
    n = names(env)
    az = subscription_runner(runner, env)
    try:
        agent = _get(az, _api(n.agent_url))
    except OpsError as err:
        if is_not_found(err):
            return [Check("agent", False, f"{n.group}/{n.agent} 없음(`python -m ops sre up`으로 만드세요)")]
        raise
    props = agent.get("properties") or {}
    state = props.get("provisioningState")
    results = [Check("agent", state == "Succeeded",
                     f"{n.agent} provisioningState={state}, runningState={props.get('runningState', '-')}")]
    platform = (props.get("incidentManagementConfiguration") or {}).get("type")
    results.append(Check("incident platform", platform == "AzMonitor", f"type={platform}"))

    connectors = _get(az, _api(f"{n.agent_url}/connectors")).get("value", [])
    by_type = {(c.get("properties") or {}).get("dataConnectorType"): c for c in connectors}
    for kind in ("AppInsights", "LogAnalytics"):
        connector = by_type.get(kind)
        conn_state = ((connector or {}).get("properties") or {}).get("provisioningState")
        results.append(Check(f"connector {kind}", bool(connector) and conn_state in (None, "Succeeded"),
                             f"{(connector or {}).get('name', '없음')} provisioningState={conn_state}"))

    for principal in _principals(agent):
        roles = {a["role"].rsplit("/", 1)[-1] for a in _role_ids(az, n.target_scope, principal)}
        missing = [name for role, name in TARGET_ROLES.items() if role not in roles]
        results.append(Check(f"roles {principal[:8]}", not missing,
                             f"{n.target_group}: " + ("Reader·Log Analytics Reader" if not missing
                                                     else "누락 " + ", ".join(missing))))

    endpoint = props.get("agentEndpoint")
    spec = load_automations(root, n.target_group)
    wanted = [(kind, item["name"]) for key, kind, _ in EXTENDED_KINDS for item in spec.get(key, [])]
    for kind, name in wanted:
        try:
            item = _get(az, _extended_url(endpoint, kind, name), DATA_PLANE) if endpoint else {}
            item_props = item.get("properties") or {}
            # 필터는 isEnabled, 예약 작업은 status(Active 등)로 상태를 돌려줍니다.
            enabled, status = item_props.get("isEnabled"), item_props.get("status")
            results.append(Check(f"{kind}/{name}", bool(item) and enabled is not False and status in (None, "Active"),
                                 f"isEnabled={enabled}, status={status}"))
        except OpsError as err:
            results.append(Check(f"{kind}/{name}", False, str(err).splitlines()[0]))
    return results


def down(runner: Runner, confirm: str, *, sleep: Callable[[float], None] = time.sleep,
         group_retries: int = 3, retry_wait: float = 60) -> list[str]:
    """대상 그룹 역할 할당 제거 → rg-<env>-sre 삭제. 지운 역할 할당 ID를 돌려줍니다.

    역할 할당은 대상 그룹(본 환경)에 있어 SRE 리소스 그룹을 지워도 남으므로(주체 없는 할당) 먼저 지웁니다.
    사용자 할당 ID는 에이전트보다 먼저 역할을 받으므로, 에이전트가 없어도(up 중간 실패 등) ID에서 주체를 찾습니다.
    """
    env = get_env(runner)
    n = names(env)
    if confirm != n.group:
        raise OpsError(f"--confirm 값이 SRE 리소스 그룹 이름({n.group})과 다릅니다")
    az = subscription_runner(runner, env)
    removed: list[str] = []
    try:
        agent = _get(az, _api(n.agent_url))
    except OpsError as err:
        if not is_not_found(err):
            raise
        agent = {}
    principals = _principals(agent)
    try:
        uami = az(["az", "identity", "show", "-g", n.group, "-n", n.identity,
                   "--query", "principalId", "-o", "tsv"]).strip()
    except OpsError as err:
        if not is_not_found(err):
            raise
        uami = ""
    if uami and uami not in principals:
        principals.append(uami)
    for principal in principals:
        ids = [a["id"] for a in _role_ids(az, n.target_scope, principal)]
        if ids:
            az(["az", "role", "assignment", "delete", "--ids", *ids])
            removed += ids
    for attempt in range(1, group_retries + 1):
        try:
            az(["az", "group", "delete", "-n", n.group, "--yes"])
            break
        except OpsError as err:
            if is_not_found(err):
                break
            if attempt == group_retries:
                raise
            sleep(retry_wait)
    return removed
