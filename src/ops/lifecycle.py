"""비용 수명 주기: Service Bus pause/resume과 전체 teardown(스펙 §6.2)."""
from __future__ import annotations

import json
import math
import time
from typing import Callable

from ops import sre_agent
from ops.azcli import OpsError, Runner, is_not_found, subscription_runner
from ops.azdenv import get_env, provision, set_env
from ops.jobs import TERMINAL, log_hint, result_line, start_job, wait_status
from ops.window import ensure_caphost_skip

CAPHOST_API_VERSION = "2025-04-01-preview"
OUTBOX_PENDING = "OUTBOX_PENDING"  # runtime.worker.OUTBOX_PENDING_PREFIX와 같다(ops는 journey를 import하지 않는다).
# infra/resources.bicep names.wakeJob·wk*. 컷오버 전(워커·job-wake 없음)인지 가리는 데 쓴다.
WAKE_JOB = "job-wake"
WORKER_PREFIX = "wk-"
RULES_CONTAINER = "rulesets"  # infra/resources.bicep의 규칙 Blob 컨테이너 이름.


def _ignore_not_found(action: Callable[[], object]) -> None:
    try:
        action()
    except OpsError as err:
        if not is_not_found(err):
            raise


def _names(az: Runner, args: list[str]) -> list[str]:
    return json.loads(az([*args, "--query", "[].name", "-o", "json"]) or "[]")


def _scan(az: Runner, group: str, namespace: str) -> tuple[list[str], list[str]]:
    """(남은 것, DLQ) 목록. 남은 것은 활성·예약 메시지가 있는 큐·구독("이름 활성 n, 예약 m"),
    DLQ는 배달 못 한 메시지가 있는 큐·구독("이름 DLQ n")이다."""
    base = ["-g", group, "--namespace-name", namespace]
    entities = [(queue, ["az", "servicebus", "queue", "show", *base, "-n", queue])
                for queue in _names(az, ["az", "servicebus", "queue", "list", *base])]
    for topic in _names(az, ["az", "servicebus", "topic", "list", *base]):
        for sub in _names(az, ["az", "servicebus", "topic", "subscription", "list", *base, "--topic-name", topic]):
            entities.append((f"{topic}/{sub}", ["az", "servicebus", "topic", "subscription", "show", *base,
                                                "--topic-name", topic, "-n", sub]))
    left, dead = [], []
    for name, show in entities:
        counts = json.loads(az([*show, "--query", "countDetails", "-o", "json"]) or "{}")
        active, scheduled = counts.get("activeMessageCount", 0), counts.get("scheduledMessageCount", 0)
        # countDetails에는 예약 시각이 없다. 생산자가 거는 예약은 수 분짜리 재시도뿐이라 모두 1시간 안에 올 것으로 본다.
        if active or scheduled:
            left.append(f"{name} 활성 {active}, 예약 {scheduled}")
        if counts.get("deadLetterMessageCount", 0):
            dead.append(f"{name} DLQ {counts['deadLetterMessageCount']}")
    return left, dead


def _remaining(az: Runner, group: str, namespace: str, *, discard_dlq: bool) -> list[str]:
    """활성·예약 메시지가 남은 큐·구독. DLQ에 메시지가 있으면 discard_dlq가 아닌 한 OpsError로 거부한다.

    네임스페이스를 지우면 DLQ도 함께 사라진다. 콘솔 결정(grievance-decisions 등)이 DLQ에 있을 수 있어 묻지 않고
    버리지 않는다. 배달 못 한 원격 명령을 되살리는 정리는 이 판정의 범위 밖이다.
    """
    left, dead = _scan(az, group, namespace)
    if dead and not discard_dlq:
        raise OpsError(f"pause 거부: 배달 못 한 메시지(DLQ) {', '.join(dead)}. 네임스페이스를 지우면 함께 사라집니다. "
                       "DLQ를 확인·처리한 뒤 다시 실행하거나, 버려도 되면 `python -m ops pause --discard-dlq`로 "
                       "실행하세요.")
    return left


def _set_bus(runner: Runner, **flags: bool) -> None:
    for name, value in flags.items():
        set_env(runner, f"SERVICEBUS_{name.upper()}", "true" if value else "false")


def _outbox_pending(az: Runner, env: dict[str, str], *, sleep: Callable[[float], None], poll_s: float,
                    poll_limit: int, log_wait: float, log_limit: int) -> tuple[int, str]:
    """job-wake를 `outbox-pending`으로 한 번 실행해 VNet 안에서 신청 outbox 수를 센다(판정 R17).

    Succeeded·Failed 모두 로그의 `OUTBOX_PENDING n` 줄로 판정한다. 0건이면 exit 0(Succeeded)이지만, 자리표시
    이미지처럼 아무것도 출력하지 않고 Succeeded로 끝나는 실행도 있어 상태만 믿으면 거짓 "0건"이 된다.
    Failed는 exit 3(남음)과 진짜 오류(역할 없음 exit 2, Cosmos 권한 등)가 섞인다. 줄이 없거나, Succeeded인데
    n이 0이 아니거나, Failed인데 n이 0 이하면 확인 실패로 OpsError를 낸다(pause를 막는다).
    """
    group, job = env["AZURE_RESOURCE_GROUP"], env["WAKE_JOB_NAME"]
    execution = start_job(az, env, group, job, args=["outbox-pending"])
    status = wait_status(az, env, group, job, execution, sleep=sleep, poll_wait=poll_s, poll_limit=poll_limit,
                         label="outbox 확인 job")
    try:
        pending = int(result_line(az, env["LOG_ANALYTICS_CUSTOMER_ID"], execution, OUTBOX_PENDING, sleep=sleep,
                                  wait=log_wait, limit=log_limit))
    except (OpsError, ValueError) as err:
        raise OpsError(f"outbox 확인 job {execution}이 {status}인데 {OUTBOX_PENDING} 결과가 없습니다"
                       f"(이미지·역할·권한·설정 오류, 결과 알 수 없음): {err}\n{log_hint(env, execution)}") from err
    if (status == "Succeeded") != (pending == 0) or pending < 0:
        raise OpsError(f"outbox 확인 job {execution}이 {status}인데 {OUTBOX_PENDING} {pending}입니다.\n"
                       f"{log_hint(env, execution)}")
    return pending, execution


def _drain_left(az: Runner, env: dict[str, str], group: str, namespace: str, deadline: float, *,
                clock: Callable[[], float], sleep: Callable[[float], None], job_poll_s: float, job_poll_limit: int,
                log_wait: float, log_limit: int, discard_dlq: bool) -> list[str]:
    """남은 것 목록. 큐·구독 0 → outbox 0 → 큐·구독 0을 연달아 확인해야 빈 목록이다.

    outbox job이 도는 동안 job-wake가 outbox를 큐로 보내거나, 개별 큐 확인 사이에 워커가 메시지를 다른 큐로
    넘길 수 있어 outbox 뒤에 큐를 다시 본다. outbox는 큐를 다시 채우므로 큐가 빌 때만 확인한다.
    """
    left = _remaining(az, group, namespace, discard_dlq=discard_dlq)
    if left:
        return left
    poll_limit = max(1, min(job_poll_limit, math.ceil(max(0.0, deadline - clock()) / job_poll_s)))
    pending, execution = _outbox_pending(az, env, sleep=sleep, poll_s=job_poll_s, poll_limit=poll_limit,
                                         log_wait=log_wait, log_limit=log_limit)
    if pending:
        return [f"outbox {pending}건(실행 {execution})"]
    return _remaining(az, group, namespace, discard_dlq=discard_dlq)


def _wait_wake_runs(az: Runner, group: str, job: str, deadline: float, *, clock: Callable[[], float],
                    sleep: Callable[[float], None], poll_s: float) -> None:
    """펜스 프로비저닝 전에 시작한 job-wake 실행(버스가 켜진 옛 템플릿)이 끝날 때까지 기다린다.

    프로비저닝이 끝난 뒤 처음 본 비종료 실행만 기다린다. 그 뒤에 시작하는 실행은 새 템플릿(버스 꺼짐)이다.
    시각을 비교하지 않고 실행 이름으로 가리므로 시계 차이에 흔들리지 않는다.
    """
    def running() -> set[str]:
        rows = json.loads(az(["az", "containerapp", "job", "execution", "list", "-g", group, "-n", job,
                              "--query", "[].{name:name,status:properties.status}", "-o", "json"]) or "[]")
        return {r["name"] for r in rows if r.get("status") not in TERMINAL}

    waiting = running()
    while waiting:
        if clock() >= deadline:
            raise OpsError(f"pause 거부: 펜스 전 job-wake 실행 {', '.join(sorted(waiting))}이 끝나지 않았습니다.")
        sleep(poll_s)
        waiting &= running()


def _fenced_left(az: Runner, group: str, namespace: str, job: str, *, timeout_s: float, poll_s: float,
                 clock: Callable[[], float], sleep: Callable[[float], None], discard_dlq: bool) -> None:
    """job-wake 펜스(판정 R22) 뒤 큐·구독이 다시 빌 때까지 기다린다. 비지 않으면 OpsError.

    펜스 뒤 job-wake는 버스 없이 돌아 철회·동의 타이머를 신청 outbox(Cosmos)에만 남긴다. 그래서 outbox는 다시
    보지 않는다. 남은 outbox는 resume 뒤 첫 job-wake가 보낸다.
    """
    deadline = clock() + timeout_s
    _wait_wake_runs(az, group, job, deadline, clock=clock, sleep=sleep, poll_s=poll_s)
    while True:
        left = _remaining(az, group, namespace, discard_dlq=discard_dlq)
        if not left:
            return
        if clock() >= deadline:
            raise OpsError(f"pause 거부: 펜스 뒤 남은 메시지 {', '.join(left)} ({timeout_s:g}초 대기).")
        sleep(poll_s)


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
    _set_bus(runner, enabled=False, draining=False, fenced=False)
    provision(runner)  # SERVICEBUS_FQDN·KEDA 규칙 제거, 콘솔은 계속 503


def _restore(runner: Runner, err: BaseException) -> OpsError:
    """삭제 전 실패: DRAINING·FENCED를 false로 되돌려 프로비저닝하고 올릴 OpsError를 돌려준다.

    되돌리기마저 실패하거나 끊기면 환경 플래그가 남았다고 알리고 바로잡는 방법을 적는다.
    """
    try:
        _set_bus(runner, draining=False, fenced=False)
        provision(runner)
    except BaseException as restore_err:  # noqa: BLE001 - Ctrl+C도 플래그가 남았다고 알려야 한다
        return OpsError(f"pause 거부: {_reason(err)}. 플래그 되돌리기도 실패했습니다"
                        f"({type(restore_err).__name__}: {restore_err}). azd 환경에 SERVICEBUS_DRAINING·"
                        "SERVICEBUS_FENCED=true가 남았을 수 있습니다. `python -m ops resume`을 실행하거나 두 값을 "
                        "false로 바꾼 뒤 `azd provision`을 실행하세요.")
    return OpsError(f"pause 거부: {_reason(err)}. SERVICEBUS_DRAINING·SERVICEBUS_FENCED=false로 되돌렸습니다.")


def _reason(err: BaseException) -> str:
    if isinstance(err, KeyboardInterrupt):
        return "중단됨(Ctrl+C)"
    if isinstance(err, OpsError) and str(err).startswith("pause 거부: "):
        return str(err).removeprefix("pause 거부: ").rstrip(".")
    return f"남은 메시지 확인 실패({type(err).__name__}: {err})"


def pause(runner: Runner, *, discard_dlq: bool = False, drain_timeout_s: float = 900, fence_timeout_s: float = 600,
          poll_s: float = 15, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
          job_poll_s: float = 5, job_poll_limit: int = 120, log_wait: float = 20, log_limit: int = 15) -> bool:
    """Service Bus Premium(월 약 $677)을 비운 뒤 삭제합니다. 삭제했으면 True, 이미 없으면 False(판정 R16, R22).

    0) 큐·구독의 DLQ를 먼저 본다. 하나라도 있으면 discard_dlq가 아닌 한 플래그를 바꾸기 전에 거부한다.
       이후 모든 큐 확인도 같은 DLQ 검사를 한다.
    1) SERVICEBUS_DRAINING=true로 프로비저닝해 콘솔·opsjob·smoke 쓰기만 503으로 막고(워커·job-wake는 버스 유지),
    2) 큐·구독의 활성·예약 메시지 0 → 신청 outbox 0(job-wake `outbox-pending`, VNet 안) → 큐·구독 0을 연달아
       확인할 때까지 기다린 뒤,
    3) SERVICEBUS_FENCED=true로 프로비저닝해 job-wake도 버스 없이 돌게 한다(판정 R22). 이제 철회·동의 타이머는
       신청 outbox에만 남는다. 펜스 전에 시작한 job-wake 실행이 끝나기를 기다리고 큐·구독 0을 다시 확인한다
       (fence_timeout_s).
    4) Private Endpoint와 네임스페이스를 지우고 SERVICEBUS_ENABLED·DRAINING·FENCED=false로 프로비저닝합니다.
    삭제 전에 시간이 다 되거나 확인이 실패하거나 Ctrl+C로 끊기면 DRAINING·FENCED=false로 되돌려 프로비저닝하고
    OpsError로 거부합니다. 확인 실패는 기다리지 않고 바로 거부합니다. 삭제 단계의 실패는 플래그를 그대로 두고
    (펜스 유지) 다시 실행하면 처음부터 다시 비우고 지운다고 알립니다.

    컷오버 전(azd 환경에 WAKE_JOB_NAME이 없고 그룹에 job-wake·워커 앱도 없음)에는 Durable만 돌고 outbox가 없으므로
    드레인 없이 큐·구독이 비었는지만 한 번 보고 지웁니다. 옛 토픽 consent 때문에 T13 프로비저닝이 409로 실패해
    WAKE_JOB_NAME을 못 남긴 경우가 여기 해당합니다. 런타임 리소스가 하나라도 있으면 여전히 거부합니다.
    """
    env = get_env(runner)
    group, namespace = env["AZURE_RESOURCE_GROUP"], env["SERVICEBUS_NAME"]
    az = subscription_runner(runner, env)
    ensure_caphost_skip(runner, env)
    if namespace not in _names(az, ["az", "servicebus", "namespace", "list", "-g", group]):
        _set_bus(runner, enabled=False, draining=False, fenced=False)
        provision(runner)
        return False
    if not env.get("WAKE_JOB_NAME"):
        runtime = _runtime_resources(az, group)
        if runtime:
            raise OpsError(f"azd 환경에 WAKE_JOB_NAME이 없는데 Service Bus 런타임({', '.join(runtime)})이 있습니다. "
                           "outbox 비우기 확인에 job-wake가 필요합니다. 인프라 갱신(azd provision) 후 다시 실행하세요.")
        left = _remaining(az, group, namespace, discard_dlq=discard_dlq)
        if left:
            raise OpsError(f"pause 거부: 남은 메시지 {', '.join(left)} (컷오버 전). 처리된 뒤 다시 실행하세요.")
        _delete(runner, az, group, namespace)
        return True
    for key in ("WAKE_JOB_NAME", "LOG_ANALYTICS_CUSTOMER_ID"):
        if not env.get(key):
            raise OpsError(f"azd 환경에 {key}가 없습니다. outbox 비우기 확인에 job-wake와 로그가 필요합니다. "
                           "인프라 갱신(azd provision) 후 다시 실행하세요.")
    _remaining(az, group, namespace, discard_dlq=discard_dlq)  # DLQ가 있으면 플래그를 바꾸기 전에 거부한다.
    try:
        # 삭제 단계 실패 뒤 다시 실행하면 FENCED=true가 남아 있다. 드레인 동안은 job-wake가 outbox를 보내야 하므로 푼다.
        _set_bus(runner, draining=True, fenced=False)
        provision(runner)  # 콘솔 쓰기 503. 워커·job-wake는 남은 메시지와 outbox를 계속 보낸다.
        deadline = clock() + drain_timeout_s
        while True:
            left = _drain_left(az, env, group, namespace, deadline, clock=clock, sleep=sleep, job_poll_s=job_poll_s,
                               job_poll_limit=job_poll_limit, log_wait=log_wait, log_limit=log_limit,
                               discard_dlq=discard_dlq)
            if not left:
                break
            if clock() >= deadline:
                raise OpsError(f"pause 거부: 남은 메시지 {', '.join(left)} ({drain_timeout_s:g}초 대기)")
            sleep(poll_s)
        _set_bus(runner, fenced=True)
        provision(runner)  # job-wake 버스 끔(R22). 워커는 남은 메시지를 계속 처리한다.
        _fenced_left(az, group, namespace, env["WAKE_JOB_NAME"], timeout_s=fence_timeout_s, poll_s=poll_s,
                     clock=clock, sleep=sleep, discard_dlq=discard_dlq)
    except BaseException as err:  # noqa: BLE001 - Ctrl+C에도 플래그를 되돌린다
        raise _restore(runner, err) from err
    _delete(runner, az, group, namespace)
    return True


def _delete(runner: Runner, az: Runner, group: str, namespace: str) -> None:
    """삭제 단계. 펜스를 풀지 않는다(풀면 job-wake가 지워지는 네임스페이스로 보낸다)."""
    try:
        _delete_namespace(runner, az, group, namespace)
    except BaseException as err:  # noqa: BLE001 - Ctrl+C도 남은 상태를 알려야 한다
        detail = "중단됨(Ctrl+C)" if isinstance(err, KeyboardInterrupt) else f"{type(err).__name__}: {err}"
        raise OpsError(f"pause 삭제 단계 실패({detail}). azd 환경의 SERVICEBUS_DRAINING·SERVICEBUS_FENCED가 "
                       "아직 true일 수 있습니다. "
                       "`python -m ops pause`를 다시 실행하면 처음부터 다시 비우고 삭제하며, 되살리려면 `python -m ops resume`을 "
                       "실행하세요.") from err


def resume(runner: Runner) -> None:
    """네임스페이스를 다시 만들고 모든 버스 플래그를 푼다. 펜스 동안 outbox에 남은 철회·타이머는 첫 job-wake가 보낸다."""
    ensure_caphost_skip(runner, get_env(runner))
    _set_bus(runner, enabled=True, draining=False, fenced=False)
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


def _drop_rules_policy(az: Runner, env: dict[str, str]) -> None:
    """규칙 컨테이너의 unlocked 보존 정책을 지운다. 정책이 있으면 블롭이 삭제되지 않아 RG 삭제가 막힌다.

    관리 평면 명령이라 --auth-mode를 받지 않고 -g로 계정을 찾는다.
    locked 정책은 지울 수 없어 오류가 그대로 올라온다(runbook: 보존 기간이 끝난 뒤에야 삭제 가능).
    """
    account = env.get("RULES_STORE_NAME")
    if not account:
        return
    base = ["--account-name", account, "--container-name", RULES_CONTAINER,
            "-g", env["AZURE_RESOURCE_GROUP"]]
    try:
        etag = json.loads(az(["az", "storage", "container", "immutability-policy", "show", *base]) or "{}").get("etag")
        if etag:
            az(["az", "storage", "container", "immutability-policy", "delete", *base, "--if-match", etag])
    except OpsError as err:
        if not is_not_found(err):
            raise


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
    _drop_rules_policy(az, env)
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
    set_env(runner, "RULES_STORE_ENABLED", "false")  # 규칙 저장소도 함께 사라졌으므로 다음 배포는 꺼진 채로 시작합니다.
    set_env(runner, "COSMOS_GRANTS_HASH", "")  # 새 Cosmos 계정에는 역할 할당을 다시 써야 합니다.
