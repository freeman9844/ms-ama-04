"""송신 통제 운영 명령(ADR-016): `python -m ops egress probe|review`와 smoke의 방화벽 점검.

probe: job-ops(snet-apps-int)에서 egress-probe를 돌려 허용·비허용 목적지 도달 여부를 받고, 같은 시간대의 Azure Firewall
로그(AZFWApplicationRule·AZFWNetworkRule)와 대조해 판정한다. 탐침 결과만으로는 '막혔다'와 '다른 이유로 실패했다'를
구분할 수 없으므로, 방화벽이 그 흐름을 어떤 규칙 그룹·동작으로 처리했는지까지 맞아야 통과다.
review: Audit 관찰 기간에 catch-all(rcg-catchall)에 걸렸거나 거부된 흐름을 서브넷·목적지별로 모은다. 허용 목록 보강의 근거다.
결과는 ops/reports/egress-probe-<UTC>/probe.json, egress-review-<UTC>/review.json.
"""
from __future__ import annotations

import ipaddress
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from ops.azcli import OpsError, Runner, subscription_runner
from ops.azdenv import get_env
from ops.jobs import log_hint, result_line, start_job, wait_status

REPORTS = Path(__file__).resolve().parents[2] / "ops" / "reports"
RESULT_PREFIX = "EGRESSRESULT"  # opsjob.egress.RESULT_PREFIX와 같다(ops는 opsjob을 import하지 않는다).
FIREWALL_IP = "192.168.8.4"  # AzureFirewallSubnet(192.168.8.0/26)의 첫 사용 가능 IP. rt-egress 다음 홉.
SUBNETS = {"snet-apps-int": "192.168.4.0/24", "snet-agents": "192.168.0.0/24"}
ROUTED = {"audit", "enforced"}
ALLOW_GROUP = "rcg-allow"
CATCHALL_GROUP = "rcg-catchall"
NO_ROW = "방화벽 로그 없음"
_ROLLBACK = ("급하면 `azd env set EGRESS_MODE standby` 후 `azd provision`으로 경로를 먼저 되돌리세요"
             "(방화벽은 남고 UDR만 빠집니다).")


@dataclass(frozen=True)
class EgressResult:
    out_dir: Path
    result: dict


def active_mode(env: Mapping[str, str]) -> str:
    return env.get("EGRESS_MODE") or "standby"


def check_egress_firewall(runner: Runner, env: Mapping[str, str]) -> str | None:
    """UDR이 방화벽으로 보내는 모드(audit·enforced)면 방화벽이 정상이고 사설 IP가 다음 홉과 같은지 본다.

    경로만 있고 방화벽이 없거나 다른 IP면 스포크 송신이 모두 끊긴다(Entra 토큰부터 실패). 그 밖의 모드는 None.
    """
    mode = active_mode(env)
    if mode not in ROUTED:
        return None
    name = env.get("FIREWALL_NAME", "")
    if not name:
        raise OpsError(f"EGRESS_MODE={mode}인데 azd 환경에 FIREWALL_NAME이 없습니다. `azd provision`으로 방화벽을 "
                       f"만드세요. {_ROLLBACK}")
    az = subscription_runner(runner, dict(env))
    try:
        raw = az(["az", "resource", "show", "-g", env["AZURE_RESOURCE_GROUP"], "-n", name,
                  "--resource-type", "Microsoft.Network/azureFirewalls",
                  "--query", "{state: properties.provisioningState, "
                             "ip: properties.ipConfigurations[0].properties.privateIPAddress}", "-o", "json"])
    except OpsError as err:
        raise OpsError(f"방화벽 {name}을 읽지 못했습니다: {err}\n{_ROLLBACK}") from err
    info = json.loads(raw or "{}") or {}
    state, ip = info.get("state"), info.get("ip")
    if state != "Succeeded":
        raise OpsError(f"방화벽 {name} 상태가 {state}입니다(Succeeded 아님). {_ROLLBACK}")
    if ip != FIREWALL_IP:
        raise OpsError(f"방화벽 {name}의 사설 IP {ip}가 UDR 다음 홉 {FIREWALL_IP}과 다릅니다. {_ROLLBACK}")
    return f"{name} {ip} ({mode})"


def _utc(value: str) -> str:
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError) as err:
        raise OpsError(f"ISO 8601 시각이 아닙니다: {value!r}") from err
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def firewall_query(start: str, end: str, subnet: str = SUBNETS["snet-apps-int"]) -> str:
    """탐침 Job 서브넷(subnet)에서 start~end에 나온 방화벽 로그 행. 입력은 KQL에 넣기 전에 형식을 검증한다.

    ACA 레플리카는 자기 IP를 링크 로컬(169.254.x)로 보고 방화벽은 노드 IP를 기록하므로 레플리카 IP로는 맞출 수 없다.
    """
    try:
        cidr = str(ipaddress.ip_network(subnet))
    except ValueError as err:
        raise OpsError(f"CIDR 대역이 아닙니다: {subnet!r}") from err
    return ("union isfuzzy=true AZFWApplicationRule, AZFWNetworkRule "
            f"| where ipv4_is_in_range(SourceIp, '{cidr}') "
            f"| where TimeGenerated between ((datetime({_utc(start)}) - 1m) .. (datetime({_utc(end)}) + 5m)) "
            "| project TimeGenerated, Fqdn, DestinationIp, DestinationPort, Protocol, Action, RuleCollectionGroup, Rule "
            "| order by TimeGenerated asc")


def _port(value: object) -> int | None:
    try:
        return int(value)  # az 결과는 숫자를 문자열로 줄 때가 있다.
    except (TypeError, ValueError):
        return None


def match_row(probe: Mapping, rows: list[dict]) -> dict | None:
    """탐침 하나에 해당하는 첫 방화벽 행. HTTP(S)는 FQDN·포트, TCP DNS는 목적지 IP·포트로 맞춘다."""
    target = str(probe.get("target", ""))
    if probe.get("kind") == "tcp-dns":
        host, _, port = target.rpartition(":")
        key = "DestinationIp"
    else:
        url = urlsplit(target)
        host = url.hostname or ""
        port = url.port or (443 if probe.get("kind") == "https" else 80)
        key = "Fqdn"
    for row in rows:
        if str(row.get(key) or "").lower() == host.lower() and _port(row.get("DestinationPort")) == _port(port):
            return row
    return None


def _expected(name: str, mode: str) -> tuple[bool, str, str]:
    if name.startswith("allow-"):
        return True, "Allow", ALLOW_GROUP
    audit = mode == "audit"
    return audit, "Allow" if audit else "Deny", CATCHALL_GROUP


def verdict(mode: str, probes: list[dict], rows: list[dict]) -> dict:
    """탐침의 도달 여부와 방화벽 행(동작·규칙 그룹)이 모드의 기대와 모두 맞아야 통과다."""
    checks = []
    for probe in probes:
        name = str(probe.get("name", ""))
        reached = bool(probe.get("reached"))
        want_reached, want_action, want_group = _expected(name, mode)
        row = match_row(probe, rows)
        check = {"name": name, "reached": reached, "fw_action": row.get("Action") if row else None,
                 "fw_group": row.get("RuleCollectionGroup") if row else None,
                 "expected": {"reached": want_reached, "fw_action": want_action, "fw_group": want_group}}
        if row is None:
            reasons = [NO_ROW]
        else:
            reasons = [f"{label} {got}(기대 {want})" for label, got, want in (
                ("도달", reached, want_reached),
                ("방화벽 동작", check["fw_action"], want_action),
                ("규칙 그룹", check["fw_group"], want_group)) if got != want]
        check["ok"] = not reasons
        check["reason"] = "; ".join(reasons)
        checks.append(check)
    return {"mode": mode, "passed": bool(checks) and all(c["ok"] for c in checks), "checks": checks}


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _save(out_root: Path, kind: str, filename: str, body: dict) -> EgressResult:
    out_dir = out_root / f"{kind}-{_stamp()}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / filename).write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    return EgressResult(out_dir, body)


def _query(az: Runner, workspace: str, query: str) -> list[dict]:
    return json.loads(az(["az", "monitor", "log-analytics", "query", "-w", workspace,
                          "--analytics-query", query, "-o", "json"]) or "[]")


def run_probe(runner: Runner, *, sleep: Callable[[float], None] = time.sleep, poll_wait: float = 15,
              poll_limit: int = 40, log_wait: float = 30, log_limit: int = 20, fw_wait: float = 30,
              fw_limit: int = 10, out_root: Path = REPORTS,
              progress: Callable[[str], None] | None = None) -> EgressResult:
    env = get_env(runner)
    mode = active_mode(env)
    if mode not in ROUTED:
        raise OpsError(f"EGRESS_MODE가 {mode}입니다. 송신 탐침은 경로가 방화벽을 지나는 audit·enforced에서만 의미가 "
                       "있습니다(`azd env set EGRESS_MODE audit` 후 `azd provision`).")
    job = env.get("OPS_JOB_NAME")
    if not job:
        raise OpsError("azd 환경에 OPS_JOB_NAME이 없습니다. 인프라를 갱신(azd provision)한 뒤 다시 실행하세요.")
    workspace = env.get("LOG_ANALYTICS_CUSTOMER_ID")
    if not workspace:
        raise OpsError("azd 환경에 LOG_ANALYTICS_CUSTOMER_ID가 없어 방화벽 로그를 조회할 수 없습니다.")
    group = env["AZURE_RESOURCE_GROUP"]
    firewall = check_egress_firewall(runner, env)
    az = subscription_runner(runner, env)
    execution = start_job(az, env, group, job, {"OPS_TASK": "egress-probe"})
    if progress:
        progress(f"{job} 시작: {execution}. 끝날 때까지 기다립니다.")
    status = wait_status(az, env, group, job, execution, sleep=sleep, poll_wait=poll_wait, poll_limit=poll_limit,
                         label="송신 탐침 Job")
    try:
        result = json.loads(result_line(az, workspace, execution, RESULT_PREFIX, sleep=sleep, wait=log_wait,
                                        limit=log_limit))
    except (OpsError, ValueError) as err:
        raise OpsError(f"송신 탐침 Job {execution}이 {status}인데 {RESULT_PREFIX} 결과를 읽지 못했습니다: {err}\n"
                       f"{log_hint(env, execution)}") from err
    if not isinstance(result, dict):
        raise OpsError(f"송신 탐침 Job {execution} 결과가 객체가 아닙니다.\n{log_hint(env, execution)}")
    probes = list(result.get("probes") or [])
    query = firewall_query(result.get("started", ""), result.get("finished", ""))
    if progress:
        progress("방화벽 로그(AZFW*)가 모일 때까지 기다립니다(수집 지연 수 분).")
    rows: list[dict] = []
    # 방화벽 로그 수집은 몇 분 늦다. 모든 탐침의 행이 보이거나 fw_limit에 닿을 때까지 다시 조회한다.
    for attempt in range(1, fw_limit + 1):
        rows = _query(az, workspace, query)
        if probes and all(match_row(p, rows) for p in probes):
            break
        if attempt < fw_limit:
            sleep(fw_wait)
    body = {"mode": mode, "firewall": firewall,
            "job": {"name": job, "execution": execution, "status": status, "source_ip": result.get("source_ip"),
                    "started": result.get("started"), "finished": result.get("finished")},
            "probes": probes, "rows": rows, "verdict": verdict(mode, probes, rows)}
    return _save(out_root, "egress-probe", "probe.json", body)


def _subnet(ip: str) -> str:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return "other"
    return next((name for name, prefix in SUBNETS.items() if addr in ipaddress.ip_network(prefix)), "other")


def review(runner: Runner, *, hours: int = 24, out_root: Path = REPORTS) -> EgressResult:
    """최근 hours시간 동안 catch-all에 걸렸거나 거부된 흐름을 서브넷·목적지·포트·동작별로 모은다."""
    if not 1 <= hours <= 720:
        raise OpsError(f"--hours는 1~720이어야 합니다: {hours}")
    env = get_env(runner)
    workspace = env.get("LOG_ANALYTICS_CUSTOMER_ID")
    if not workspace:
        raise OpsError("azd 환경에 LOG_ANALYTICS_CUSTOMER_ID가 없어 방화벽 로그를 조회할 수 없습니다.")
    query = ("union isfuzzy=true AZFWApplicationRule, AZFWNetworkRule "
             f"| where TimeGenerated > ago({int(hours)}h) "
             f"| where RuleCollectionGroup == '{CATCHALL_GROUP}' or Action == 'Deny' "
             "| extend Destination = iff(isempty(Fqdn), DestinationIp, Fqdn) "
             "| summarize count_ = count(), first_seen = min(TimeGenerated), last_seen = max(TimeGenerated) "
             "by SourceIp, Destination, DestinationPort, Action")
    raw = _query(subscription_runner(runner, env), workspace, query)
    grouped: dict[tuple, dict] = {}
    for row in raw:
        key = (_subnet(str(row.get("SourceIp", ""))), str(row.get("Destination") or ""),
               _port(row.get("DestinationPort")), str(row.get("Action") or ""))
        count = _port(row.get("count_")) or 0
        item = grouped.get(key)
        if item is None:
            grouped[key] = {"subnet": key[0], "destination": key[1], "port": key[2], "action": key[3],
                            "count": count, "first": row.get("first_seen"), "last": row.get("last_seen")}
        else:
            item["count"] += count
            item["first"] = min(item["first"] or row.get("first_seen"), row.get("first_seen") or item["first"])
            item["last"] = max(item["last"] or row.get("last_seen"), row.get("last_seen") or item["last"])
    rows = sorted(grouped.values(), key=lambda r: (-r["count"], r["subnet"], r["destination"], r["port"] or 0))
    body = {"hours": hours, "total": sum(r["count"] for r in rows), "rows": rows}
    return _save(out_root, "egress-review", "review.json", body)
