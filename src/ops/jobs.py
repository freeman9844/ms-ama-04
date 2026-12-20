"""Container Apps Job 공통: 시작(컨테이너 환경 변수 덮어쓰기)·종료 대기·콘솔 로그 조각(EVALCHUNK) 회수."""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable

from evals.transport import TAG, TransportError, reassemble
from ops.azcli import OpsError, Runner, rest_post

START_API = "2024-03-01"
TERMINAL = {"Succeeded", "Failed", "Stopped", "Degraded"}
_EXECUTION = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


def _execution(name: str) -> str:
    """KQL 문자열에 넣을 실행 이름. Container Apps 실행 이름 형식(소문자·숫자·하이픈)만 받는다."""
    if not _EXECUTION.fullmatch(name):
        raise OpsError(f"잘못된 실행 이름: {name!r}")
    return name


def log_hint(env: dict[str, str], execution: str) -> str:
    query = (f"ContainerAppConsoleLogs_CL | where ContainerGroupName_s startswith '{execution}' "
             "| project TimeGenerated, Log_s | order by TimeGenerated asc")
    workspace = env.get("LOG_ANALYTICS_CUSTOMER_ID", "<workspace-id>")
    return f'로그 조회: az monitor log-analytics query -w {workspace} --analytics-query "{query}" -o table'


def start_job(az: Runner, env: dict[str, str], group: str, job: str,
              overrides: dict[str, str] | None = None, *, args: list[str] | None = None) -> str:
    """Job을 한 번 시작하고 실행 이름을 돌려준다. overrides는 환경 변수, args는 컨테이너 args 덮어쓰기."""
    if not overrides and args is None:
        return az(["az", "containerapp", "job", "start", "-g", group, "-n", job,
                   "--query", "name", "-o", "tsv"]).strip()
    # start 템플릿 덮어쓰기는 컨테이너 정의를 통째로 바꾼다(`az containerapp job start --args`도 --image 없이는
    # 무시되고, 주면 env·리소스가 빠진다). 기존 정의를 복사하고 지정한 값만 바꿔 ARM으로 시작한다.
    template = json.loads(az(["az", "containerapp", "job", "show", "-g", group, "-n", job,
                              "--query", "properties.template", "-o", "json"]))
    containers = template["containers"]
    if overrides:
        containers[0]["env"] = ([e for e in containers[0].get("env", []) if e.get("name") not in overrides]
                                + [{"name": k, "value": v} for k, v in overrides.items()])
    if args is not None:
        containers[0]["args"] = list(args)
    body = {"containers": containers}
    if template.get("initContainers"):
        body["initContainers"] = template["initContainers"]
    url = (f"https://management.azure.com/subscriptions/{env['AZURE_SUBSCRIPTION_ID']}/resourceGroups/{group}"
           f"/providers/Microsoft.App/jobs/{job}/start?api-version={START_API}")
    return rest_post(az, url, body)["name"]


def wait_status(az: Runner, env: dict[str, str], group: str, job: str, execution: str, *,
                sleep: Callable[[float], None], poll_wait: float, poll_limit: int, label: str) -> str:
    """실행이 끝날 때까지 기다려 최종 상태(Succeeded·Failed·…)를 돌려준다. 시간 초과는 OpsError."""
    for _ in range(poll_limit):
        status = az(["az", "containerapp", "job", "execution", "show", "-g", group, "-n", job,
                     "--job-execution-name", execution, "--query", "properties.status", "-o", "tsv"]).strip()
        if status in TERMINAL:
            return status
        sleep(poll_wait)
    raise OpsError(f"{label} 대기 시간 초과: {execution}\n{log_hint(env, execution)}")


def wait_job(az: Runner, env: dict[str, str], group: str, job: str, execution: str, *,
             sleep: Callable[[float], None], poll_wait: float, poll_limit: int, label: str) -> None:
    status = wait_status(az, env, group, job, execution, sleep=sleep, poll_wait=poll_wait, poll_limit=poll_limit,
                         label=label)
    if status != "Succeeded":
        raise OpsError(f"{label} 실패: {execution} 상태 {status}\n{log_hint(env, execution)}")


def _query(execution: str) -> str:
    return (f"ContainerAppConsoleLogs_CL | where ContainerGroupName_s startswith '{_execution(execution)}' "
            f"| where Log_s has '{TAG}' | project Log_s")


def _run_id(lines: list[str], execution: str) -> str:
    # Job에 실행 이름이 주입되지 않으면 local-<시각>을 쓴다. 로그는 이미 실행 이름으로 걸렀으므로 그 하나를 고른다.
    ids = {line[line.find(TAG):].split(" ")[1] for line in lines if TAG + " " in line}
    if execution in ids or len(ids) != 1:
        return execution
    return ids.pop()


def collect_files(az: Runner, workspace: str, execution: str, required: Iterable[str],
                  run_id: str | None = None) -> dict[str, bytes]:
    rows = json.loads(az(["az", "monitor", "log-analytics", "query", "-w", workspace,
                          "--analytics-query", _query(execution), "-o", "json"]) or "[]")
    lines = [row.get("Log_s", "") for row in rows]
    files = reassemble(lines, run_id or _run_id(lines, execution))
    missing = [name for name in required if name not in files]
    if missing:
        raise TransportError(f"파일 누락: {', '.join(missing)}")
    return files


def collect_with_retry(az: Runner, workspace: str, execution: str, required: Iterable[str], *,
                       sleep: Callable[[float], None], wait: float, limit: int,
                       run_id: str | None = None) -> dict[str, bytes]:
    """Log Analytics 수집은 수 분 늦을 수 있어 조각이 모두 모일 때까지 다시 조회한다. 마지막 오류는 그대로 올린다."""
    for attempt in range(1, limit + 1):
        try:
            return collect_files(az, workspace, execution, required, run_id)
        except (TransportError, OpsError):
            if attempt == limit:
                raise
            sleep(wait)
    raise OpsError("limit은 1 이상이어야 합니다")

def result_line(az: Runner, workspace: str, execution: str, prefix: str, *,
                sleep: Callable[[float], None], wait: float, limit: int) -> str:
    """실행 콘솔 로그에서 `<prefix> <값>` 마지막 줄의 값을 읽는다. Log Analytics 수집이 늦어 limit번까지 다시 조회한다."""
    query = (f"ContainerAppConsoleLogs_CL | where ContainerGroupName_s startswith '{_execution(execution)}' "
             f"| where Log_s has '{prefix}' | order by TimeGenerated asc | project Log_s")
    marker = f"{prefix} "
    for attempt in range(1, limit + 1):
        rows = json.loads(az(["az", "monitor", "log-analytics", "query", "-w", workspace,
                              "--analytics-query", query, "-o", "json"]) or "[]")
        found = [row.get("Log_s", "") for row in rows if marker in row.get("Log_s", "")]
        if found:
            line = found[-1]
            return line[line.index(marker) + len(marker):].strip()
        if attempt < limit:
            sleep(wait)
    raise OpsError(f"{execution} 로그에서 {prefix} 줄을 찾지 못했습니다(Log Analytics {workspace}).")
