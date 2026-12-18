"""비용 수명 주기: Service Bus pause/resume과 전체 teardown(스펙 §6.2)."""
from __future__ import annotations

import json
import math
import time
from typing import Callable

from ops import sre_agent
from ops.azcli import OpsError, Runner, is_not_found, subscription_runner
from ops.azdenv import get_env, provision, set_env
from ops.jobs import log_hint, result_line, start_job, wait_status
from ops.window import ensure_caphost_skip

CAPHOST_API_VERSION = "2025-04-01-preview"
OUTBOX_PENDING = "OUTBOX_PENDING"  # runtime.worker.OUTBOX_PENDING_PREFIX와 같다(ops는 journey를 import하지 않는다).
# infra/resources.bicep names.wakeJob·wk*. 컷오버 전(워커·job-wake 없음)인지 가리는 데 쓴다.
WAKE_JOB = "job-wake"
WORKER_PREFIX = "wk-"


def _ignore_not_found(action: Callable[[], object]) -> None:
    try:
        action()
    except OpsError as err:
        if not is_not_found(err):
            raise


def _names(az: Runner, args: list[str]) -> list[str]:
    return json.loads(az([*args, "--query", "[].name", "-o", "json"]) or "[]")


def _remaining(az: Runner, group: str, namespace: str) -> list[str]:
    """활성 메시지나 예약 메시지가 남은 큐·구독("이름 활성 n, 예약 m")."""
    base = ["-g", group, "--namespace-name", namespace]
    entities = [(queue, ["az", "servicebus", "queue", "show", *base, "-n", queue])
                for queue in _names(az, ["az", "servicebus", "queue", "list", *base])]
    for topic in _names(az, ["az", "servicebus", "topic", "list", *base]):
        for sub in _names(az, ["az", "servicebus", "topic", "subscription", "list", *base, "--topic-name", topic]):
            entities.append((f"{topic}/{sub}", ["az", "servicebus", "topic", "subscription", "show", *base,
                                                "--topic-name", topic, "-n", sub]))
    left = []
    for name, show in entities:
        counts = json.loads(az([*show, "--query", "countDetails", "-o", "json"]) or "{}")
        active, scheduled = counts.get("activeMessageCount", 0), counts.get("scheduledMessageCount", 0)
        # countDetails에는 예약 시각이 없다. 생산자가 거는 예약은 수 분짜리 재시도뿐이라 모두 1시간 안에 올 것으로 본다.
        if active or scheduled:
            left.append(f"{name} 활성 {active}, 예약 {scheduled}")
    return left


def _set_bus(runner: Runner, **flags: bool) -> None:
    for name, value in flags.items():
        set_env(runner, f"SERVICEBUS_{name.upper()}", "true" if value else "false")


def _outbox_pending(az: Runner, env: dict[str, str], *, sleep: Callable[[float], None], poll_s: float,
                    poll_limit: int, log_wait: float, log_limit: int) -> tuple[int, str]:
    """job-wake를 `outbox-pending`으로 한 번 실행해 VNet 안에서 신청 outbox 수를 센다(판정 R17).

    0건이면 exit 0(Succeeded)이다. Failed는 exit 3(남음)과 진짜 오류(역할 없음 exit 2, Cosmos 권한 등)가 섞이므로
    로그의 `OUTBOX_PENDING n` 줄로 가린다. 줄이 없거나 n이 0이면 확인 실패로 OpsError를 낸다.
    """
    group, job = env["AZURE_RESOURCE_GROUP"], env["WAKE_JOB_NAME"]
    execution = start_job(az, env, group, job, args=["outbox-pending"])
    status = wait_status(az, env, group, job, execution, sleep=sleep, poll_wait=poll_s, poll_limit=poll_limit,
                         label="outbox 확인 job")
    if status == "Succeeded":
        return 0, execution
    try:
        pending = int(result_line(az, env["LOG_ANALYTICS_CUSTOMER_ID"], execution, OUTBOX_PENDING, sleep=sleep,
                                  wait=log_wait, limit=log_limit))
    except (OpsError, ValueError) as err:
        raise OpsError(f"outbox 확인 job {execution}이 {status}인데 {OUTBOX_PENDING} 결과가 없습니다"
                       f"(역할·권한·설정 오류): {err}\n{log_hint(env, execution)}") from err
    if pending <= 0:
        raise OpsError(f"outbox 확인 job {execution}이 {status}인데 {OUTBOX_PENDING} {pending}입니다.\n"
                       f"{log_hint(env, execution)}")
    return pending, execution


def _drain_left(az: Runner, env: dict[str, str], group: str, namespace: str, deadline: float, *,
                clock: Callable[[], float], sleep: Callable[[float], None], job_poll_s: float, job_poll_limit: int,
                log_wait: float, log_limit: int) -> list[str]:
    """남은 것 목록. 큐·구독 0 → outbox 0 → 큐·구독 0을 연달아 확인해야 빈 목록이다.

    outbox job이 도는 동안 job-wake가 outbox를 큐로 보내거나, 개별 큐 확인 사이에 워커가 메시지를 다른 큐로
    넘길 수 있어 outbox 뒤에 큐를 다시 본다. outbox는 큐를 다시 채우므로 큐가 빌 때만 확인한다.
    """
    left = _remaining(az, group, namespace)
    if left:
        return left
    poll_limit = max(1, min(job_poll_limit, math.ceil(max(0.0, deadline - clock()) / job_poll_s)))
    pending, execution = _outbox_pending(az, env, sleep=sleep, poll_s=job_poll_s, poll_limit=poll_limit,
                                         log_wait=log_wait, log_limit=log_limit)
    if pending:
        return [f"outbox {pending}건(실행 {execution})"]
    return _remaining(az, group, namespace)


def _runtime_resources(az: Runner, group: str) -> list[str]:
    """이 그룹에 있는 job-wake·워커 앱 이름. 비어 있으면 Service Bus 런타임이 아직 없는 컷오버 전이다."""
    jobs = [n for n in _names(az, ["az", "containerapp", "job", "list", "-g", group]) if n == WAKE_JOB]
    apps = [n for n in _names(az, ["az", "containerapp", "list", "-g", group]) if n.startswith(WORKER_PREFIX)]
    return jobs + apps


def _delete_namespace(runner: Runner, az: Runner, group: str, namespace: str) -> None:
    _ignore_not_found(lambda: az(["az", "network", "private-endpoint", "delete", "-g", group,
                                  "-n", f"pe-{namespace}-namespace"]))
    az(["az", "servicebus", "namespace", "delete", "-g", group, "-n", namespace], stream=True)
    # DLQ 경보는 네임스페이스 범위라 증분 배포가 지우지 않는다. 다음 resume 프로비저닝이 다시 만든다.
    _ignore_not_found(lambda: az(["az", "monitor", "metrics", "alert", "delete", "-g", group, "-n", "alert-sb-deadletter"]))
    _set_bus(runner, enabled=False, draining=False)
    provision(runner)  # SERVICEBUS_FQDN·KEDA 규칙 제거, 콘솔은 계속 503


def pause(runner: Runner, *, drain_timeout_s: float = 900, poll_s: float = 15,
          sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
          job_poll_s: float = 5, job_poll_limit: int = 120, log_wait: float = 20, log_limit: int = 15) -> bool:
    """Service Bus Premium(월 약 $677)을 비운 뒤 삭제합니다. 삭제했으면 True, 이미 없으면 False(판정 R16).

    1) SERVICEBUS_DRAINING=true로 프로비저닝해 콘솔·opsjob·smoke 쓰기만 503으로 막고(워커·job-wake는 버스 유지),
    2) 큐·구독의 활성·예약 메시지 0 → 신청 outbox 0(job-wake `outbox-pending`, VNet 안) → 큐·구독 0을 연달아
       확인할 때까지 기다린 뒤, 3) Private Endpoint와 네임스페이스를 지우고
    4) SERVICEBUS_ENABLED=false, DRAINING=false로 프로비저닝합니다.
    drain_timeout_s(실제 시간, clock 기준) 안에 비지 않거나 확인이 실패하면 DRAINING=false로 되돌려
    프로비저닝하고 OpsError로 거부합니다. 확인 실패는 기다리지 않고 바로 거부합니다.

    컷오버 전(azd 환경에 WAKE_JOB_NAME이 없고 그룹에 job-wake·워커 앱도 없음)에는 Durable만 돌고 outbox가 없으므로
    드레인 없이 큐·구독이 비었는지만 한 번 보고 지웁니다. 옛 토픽 consent 때문에 T13 프로비저닝이 409로 실패해
    WAKE_JOB_NAME을 못 남긴 경우가 여기 해당합니다. 런타임 리소스가 하나라도 있으면 여전히 거부합니다.
    """
    env = get_env(runner)
    group, namespace = env["AZURE_RESOURCE_GROUP"], env["SERVICEBUS_NAME"]
    az = subscription_runner(runner, env)
    ensure_caphost_skip(runner, env)
    if namespace not in _names(az, ["az", "servicebus", "namespace", "list", "-g", group]):
        _set_bus(runner, enabled=False, draining=False)
        provision(runner)
        return False
    if not env.get("WAKE_JOB_NAME"):
        runtime = _runtime_resources(az, group)
        if runtime:
            raise OpsError(f"azd 환경에 WAKE_JOB_NAME이 없는데 Service Bus 런타임({', '.join(runtime)})이 있습니다. "
                           "outbox 비우기 확인에 job-wake가 필요합니다. 인프라 갱신(azd provision) 후 다시 실행하세요.")
        left = _remaining(az, group, namespace)
        if left:
            raise OpsError(f"pause 거부: 남은 메시지 {', '.join(left)} (컷오버 전). 처리된 뒤 다시 실행하세요.")
        _delete_namespace(runner, az, group, namespace)
        return True
    for key in ("WAKE_JOB_NAME", "LOG_ANALYTICS_CUSTOMER_ID"):
        if not env.get(key):
            raise OpsError(f"azd 환경에 {key}가 없습니다. outbox 비우기 확인에 job-wake와 로그가 필요합니다. "
                           "인프라 갱신(azd provision) 후 다시 실행하세요.")
    _set_bus(runner, draining=True)
    provision(runner)  # 콘솔 쓰기 503. 워커·job-wake는 남은 메시지와 outbox를 계속 보낸다.
    try:
        deadline = clock() + drain_timeout_s
        while True:
            left = _drain_left(az, env, group, namespace, deadline, clock=clock, sleep=sleep, job_poll_s=job_poll_s,
                               job_poll_limit=job_poll_limit, log_wait=log_wait, log_limit=log_limit)
            if not left:
                break
            if clock() >= deadline:
                raise OpsError(f"pause 거부: 남은 메시지 {', '.join(left)} ({drain_timeout_s:g}초 대기). "
                               "SERVICEBUS_DRAINING=false로 되돌렸습니다.")
            sleep(poll_s)
    except Exception as err:
        _set_bus(runner, draining=False)
        provision(runner)
        if isinstance(err, OpsError) and str(err).startswith("pause 거부"):
            raise
        raise OpsError(f"pause 거부: 남은 메시지 확인 실패({type(err).__name__}: {err}). "
                       "SERVICEBUS_DRAINING=false로 되돌렸습니다.") from err
    _delete_namespace(runner, az, group, namespace)
    return True


def resume(runner: Runner) -> None:
    ensure_caphost_skip(runner, get_env(runner))
    _set_bus(runner, enabled=True, draining=False)
    provision(runner)


def _delete_and_wait(runner: Runner, url: str, sleep: Callable[[float], None], poll_wait: float,
                     poll_limit: int) -> None:
    try:
        runner(["az", "rest", "--method", "delete", "--url", url])
    except OpsError as err:
        if is_not_found(err):
            return
        raise
    for _ in range(poll_limit):
        try:
            runner(["az", "rest", "--method", "get", "--url", url])
        except OpsError as err:
            if is_not_found(err):
                return
            raise
        sleep(poll_wait)
    raise OpsError(f"삭제 대기 시간 초과: {url}")


def _remove_sre(runner: Runner, az: Runner, env: dict[str, str], sleep: Callable[[float], None]) -> None:
    """SRE Agent(rg-<env>-sre)는 본 그룹 밖에 있어 함께 지워지지 않고 상시 과금되므로 먼저 지웁니다."""
    name = env.get("AZURE_ENV_NAME", "").strip()
    if not name:
        return
    group = f"rg-{name}-sre"
    if az(["az", "group", "exists", "-n", group]).strip().lower() == "true":
        sre_agent.down(runner, group, sleep=sleep)


def teardown(runner: Runner, confirm: str, *, sleep: Callable[[float], None] = time.sleep,
             group_retries: int = 4, retry_wait: float = 300, poll_wait: float = 15,
             poll_limit: int = 120) -> None:
    """SRE Agent → capability host → Foundry 계정 삭제·purge → 리소스 그룹 삭제(재시도) → Key Vault purge.

    capability host를 먼저 지우지 않으면 에이전트 서브넷이 약 20분 점유되어 RG 삭제가 실패합니다.
    """
    env = get_env(runner)
    group, location = env["AZURE_RESOURCE_GROUP"], env["AZURE_LOCATION"]
    if confirm != group:
        raise OpsError(f"--confirm 값이 리소스 그룹 이름({group})과 다릅니다")
    az = subscription_runner(runner, env)
    _remove_sre(runner, az, env, sleep)
    subscription = env["AZURE_SUBSCRIPTION_ID"].strip()
    account = env.get("AI_ACCOUNT_NAME")
    if account:
        base = (f"https://management.azure.com/subscriptions/{subscription}/resourceGroups/{group}"
                f"/providers/Microsoft.CognitiveServices/accounts/{account}")
        project, caphost = env.get("AI_PROJECT_NAME"), env.get("FOUNDRY_PROJECT_CAPHOST")
        if project and caphost:
            _delete_and_wait(az, f"{base}/projects/{project}/capabilityHosts/{caphost}"
                                 f"?api-version={CAPHOST_API_VERSION}", sleep, poll_wait, poll_limit)
        _delete_and_wait(az, f"{base}/capabilityHosts/{account}@aml_aiagentservice"
                             f"?api-version={CAPHOST_API_VERSION}", sleep, poll_wait, poll_limit)
        _ignore_not_found(lambda: az(["az", "cognitiveservices", "account", "delete", "-g", group,
                                      "-n", account]))
        _ignore_not_found(lambda: az(["az", "cognitiveservices", "account", "purge", "-g", group,
                                      "-n", account, "-l", location]))
    for attempt in range(1, group_retries + 1):
        try:
            az(["az", "group", "delete", "-n", group, "--yes"])
            break
        except OpsError as err:
            if is_not_found(err):
                break
            if attempt == group_retries:
                raise
            sleep(retry_wait)
    keyvault = env.get("KEYVAULT_NAME")
    if keyvault:
        _ignore_not_found(lambda: az(["az", "keyvault", "purge", "-n", keyvault, "-l", location]))
    set_env(runner, "DEPLOY_CAPHOST", "true")  # 다음 새 배포에서는 caphost를 다시 만듭니다.
