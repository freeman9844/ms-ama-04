"""Durable → Service Bus 컷오버 운영 흐름(스펙 5.9, 판정 R17·R18).

순서: 배포 창 확인 → Running·Pending Durable 인스턴스 종료 → 함수 앱 중지(Durable이 이전된 문서를 덮어쓰지 않게)
→ VNet 안 이전 스크립트. 이전(`runtime.cutover.migrate`)은 Cosmos가 Private Endpoint 뒤에 있으므로 운영자 PC가 아니라
job-wake를 `cutover [--dry-run]` args로 한 번 실행해 돌리고, 실행 로그의 `CUTOVER_RESULT <JSON>` 줄로 건수를 읽는다.
Durable HTTP API는 배포 창(`python -m ops window open`)이 열려 있어야 닿는다. --dry-run은 종료·중지 없이 이전 건수만 센다.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Callable
from urllib.parse import quote

from ops.azcli import OpsError, Runner, subscription_runner
from ops.azdenv import get_env
from ops.jobs import log_hint, result_line, start_job, wait_job
from ops.window import CLOSED

DURABLE_STATUSES = "Running,Pending"
DURABLE_PAGE = 100
TERMINATE_REASON = "cutover"
CUTOVER_RESULT = "CUTOVER_RESULT"  # runtime.worker.CUTOVER_RESULT_PREFIX
Http = Callable[[str, str, dict[str, str]], tuple[int, dict[str, str], bytes]]


def _require(env: dict[str, str], *keys: str) -> None:
    for key in keys:
        if not env.get(key):
            raise OpsError(f"azd 환경에 {key}가 없습니다. 인프라 갱신(azd provision) 후 다시 실행하세요.")

def urllib_http(method: str, url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(url, method=method, headers=headers, data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()), err.read()


def _durable_key(az: Runner, env: dict[str, str]) -> str:
    key = az(["az", "functionapp", "keys", "list", "-g", env["AZURE_RESOURCE_GROUP"], "-n",
              env["FUNCTION_APP_NAME"], "--query", "systemKeys.durabletask_extension", "-o", "tsv"]).strip()
    if not key:
        raise OpsError("Durable 시스템 키(durabletask_extension)를 찾지 못했습니다.")
    return key


def _durable_base(env: dict[str, str]) -> str:
    return f"https://{env['FUNCTION_APP_NAME']}.azurewebsites.net/runtime/webhooks/durabletask/instances"


def running_instances(env: dict[str, str], key: str, http: Http) -> list[str]:
    """Running·Pending Durable 인스턴스 ID. 페이지는 x-ms-continuation-token 헤더로 잇는다."""
    url = f"{_durable_base(env)}?runtimeStatus={DURABLE_STATUSES}&top={DURABLE_PAGE}&code={quote(key)}"
    ids: list[str] = []
    token = None
    while True:
        status, headers, body = http("GET", url, {"x-ms-continuation-token": token} if token else {})
        if status != 200:
            raise OpsError(f"Durable 인스턴스 조회 실패: HTTP {status} {body[:200]!r}")
        ids += [item["instanceId"] for item in json.loads(body or b"[]")]
        token = {k.lower(): v for k, v in headers.items()}.get("x-ms-continuation-token")
        if not token:
            return ids


def terminate(env: dict[str, str], key: str, instance_id: str, http: Http) -> bool:
    """인스턴스를 종료한다. 이미 끝났거나 없으면(404·410) False."""
    url = (f"{_durable_base(env)}/{quote(instance_id, safe='')}/terminate"
           f"?reason={TERMINATE_REASON}&code={quote(key)}")
    status, _, body = http("POST", url, {})
    if status in (404, 410):
        return False
    if status not in (200, 202):
        raise OpsError(f"Durable 종료 실패({instance_id}): HTTP {status} {body[:200]!r}")
    return True


def migrate_in_vnet(az: Runner, env: dict[str, str], *, dry_run: bool, sleep: Callable[[float], None],
                    poll_wait: float = 10, poll_limit: int = 90, log_wait: float = 30,
                    log_limit: int = 20) -> dict[str, int]:
    """job-wake를 `cutover [--dry-run]`으로 한 번 실행하고 로그의 CUTOVER_RESULT 줄에서 건수를 읽는다(판정 R17)."""
    group, job = env["AZURE_RESOURCE_GROUP"], env["WAKE_JOB_NAME"]
    execution = start_job(az, env, group, job, args=["cutover", *(["--dry-run"] if dry_run else [])])
    wait_job(az, env, group, job, execution, sleep=sleep, poll_wait=poll_wait, poll_limit=poll_limit,
             label="컷오버 이전 job")
    try:
        line = result_line(az, env["LOG_ANALYTICS_CUSTOMER_ID"], execution, CUTOVER_RESULT, sleep=sleep,
                           wait=log_wait, limit=log_limit)
        return {k: int(v) for k, v in json.loads(line).items()}
    except (OpsError, ValueError, AttributeError) as err:
        raise OpsError(f"컷오버 이전 결과를 읽지 못했습니다: {err}\n{log_hint(env, execution)}") from err


def cutover(runner: Runner, *, dry_run: bool = False, http: Http | None = None,
            sleep: Callable[[float], None] = time.sleep, **job_kw: float) -> dict[str, int]:
    """창 확인 → Durable 종료 → 함수 앱 중지 → VNet 안 이전(판정 R18). dry_run이면 종료·중지 없이 이전 건수만 센다.

    반환: 이전 건수(officer·restarted·unrestartable·consents·conflicts) + durable(Running·Pending 인스턴스 수)·
    terminated(종료 요청한 수).
    """
    env = get_env(runner)
    if env.get("OPERATOR_IP", CLOSED) in ("", CLOSED):
        raise OpsError("배포 창이 닫혀 있습니다. Durable API에 닿도록 `python -m ops window open`을 먼저 실행하세요.")
    # 되돌릴 수 없는 종료·중지 전에 이전 단계에 필요한 값부터 확인한다.
    _require(env, "AZURE_RESOURCE_GROUP", "FUNCTION_APP_NAME", "WAKE_JOB_NAME", "LOG_ANALYTICS_CUSTOMER_ID")
    az = subscription_runner(runner, env)
    http = http or urllib_http
    key = _durable_key(az, env)
    instances = running_instances(env, key, http)
    terminated = 0
    if not dry_run:
        terminated = sum(terminate(env, key, i, http) for i in instances)
        az(["az", "functionapp", "stop", "-g", env["AZURE_RESOURCE_GROUP"], "-n", env["FUNCTION_APP_NAME"]])
    counts = migrate_in_vnet(az, env, dry_run=dry_run, sleep=sleep, **job_kw)
    return {**counts, "durable": len(instances), "terminated": terminated}