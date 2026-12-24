import json
from pathlib import Path

import pytest

from ops.azcli import OpsError
from ops.lifecycle import pause, resume, teardown

ENV = {
    "AZURE_SUBSCRIPTION_ID": "sub-azd",
    "AZURE_RESOURCE_GROUP": "rg-amalend",
    "AZURE_LOCATION": "koreacentral",
    "AI_ACCOUNT_NAME": "ais-x",
    "AI_PROJECT_NAME": "proj-lending",
    "FOUNDRY_PROJECT_CAPHOST": "caphost-lending",
    "KEYVAULT_NAME": "kvx",
    "SERVICEBUS_NAME": "sb-x",
    "WAKE_JOB_NAME": "job-wake",
    "LOG_ANALYTICS_CUSTOMER_ID": "law-1",
    "DEPLOY_CAPHOST": "false",
}
NOT_FOUND = OpsError("(ResourceNotFound) The resource was not found")


IDLE = json.dumps({"activeMessageCount": 0, "scheduledMessageCount": 0, "deadLetterMessageCount": 0})
BUSY = json.dumps({"activeMessageCount": 2, "scheduledMessageCount": 0})
SCHEDULED = json.dumps({"activeMessageCount": 0, "scheduledMessageCount": 1})
DEAD = json.dumps({"activeMessageCount": 0, "scheduledMessageCount": 0, "deadLetterMessageCount": 3})
WAKE_TEMPLATE = {"containers": [{"name": "wake", "image": "acr.io/runtime:t", "args": ["wake"],
                                 "env": [{"name": "COSMOS_DATABASE", "value": "lending"}]}]}
BUS_FLAGS = ("SERVICEBUS_ENABLED", "SERVICEBUS_DRAINING", "SERVICEBUS_FENCED")


PENDING_LOG = json.dumps([{"Log_s": "OUTBOX_PENDING 1"}])
ZERO_LOG = json.dumps([{"Log_s": "OUTBOX_PENDING 0"}])


class Clock:
    """time.monotonic 대역. sleep과 지정한 az 호출만큼 시간이 흐른다."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def _bus(fake_runner, queue_counts, subscription_counts=(IDLE,), outbox=("Succeeded",), logs=(ZERO_LOG,),
         env=ENV):
    """queue_counts: 큐 두 개(journey, agent-assess)를 확인할 때마다 차례로 돌려줄 countDetails.
    확인 한 번은 DLQ 사전 확인, 드레인(큐 → outbox → 큐), 펜스 뒤 확인 순서로 일어난다.
    outbox: 비우기 확인 job 실행 상태(판정 R17, 0건이면 exit 0 → Succeeded, 남으면 exit 3 → Failed).
    logs: 실행 뒤 읽는 Log Analytics 결과(`OUTBOX_PENDING n` 줄). Succeeded도 이 줄이 있어야 0건으로 본다."""
    return (fake_runner(env)
            .on("az", "servicebus", "namespace", "list", results=['["sb-x"]'])
            .on("az", "servicebus", "queue", "list", results=['["journey", "agent-assess"]'])
            .on("az", "servicebus", "topic", "subscription", "list", results=['["console"]'])
            .on("az", "servicebus", "topic", "subscription", "show", results=list(subscription_counts))
            .on("az", "servicebus", "topic", "list", results=['["translations"]'])
            .on("az", "servicebus", "queue", "show", results=list(queue_counts))
            .on("az", "containerapp", "job", "show", results=[json.dumps(WAKE_TEMPLATE)])
            .on("az", "containerapp", "job", "execution", "show", results=list(outbox))
            .on("az", "monitor", "log-analytics", "query", results=list(logs))
            .on("az", "rest", results=['{"name": "job-wake-o1"}']))


def _steps(runner):
    """Service Bus 플래그 설정과 프로비저닝 순서."""
    return [("set", c[3], c[4]) if c[:3] == ["azd", "env", "set"] else ("provision",) for c in runner.calls
            if (c[:3] == ["azd", "env", "set"] and c[3] in BUS_FLAGS) or c[:2] == ["azd", "provision"]]


def _job_args(runner):
    bodies = []

    def call(args, *, stream=False):
        if args[:2] == ["az", "rest"]:
            bodies.append(json.loads(Path(args[args.index("--body") + 1][1:]).read_text(encoding="utf-8")))
        return runner(args, stream=stream)

    return call, bodies


START = [("set", "SERVICEBUS_DRAINING", "true"), ("set", "SERVICEBUS_FENCED", "false"), ("provision",)]
DRAINED = [*START,
           ("set", "SERVICEBUS_FENCED", "true"), ("provision",),
           ("set", "SERVICEBUS_ENABLED", "false"), ("set", "SERVICEBUS_DRAINING", "false"),
           ("set", "SERVICEBUS_FENCED", "false"), ("provision",)]
RESTORED = [*START,
            ("set", "SERVICEBUS_DRAINING", "false"), ("set", "SERVICEBUS_FENCED", "false"), ("provision",)]
FENCE_RESTORED = [*START, ("set", "SERVICEBUS_FENCED", "true"),
                  ("provision",), ("set", "SERVICEBUS_DRAINING", "false"), ("set", "SERVICEBUS_FENCED", "false"),
                  ("provision",)]
OFF = [("set", "SERVICEBUS_ENABLED", "false"), ("set", "SERVICEBUS_DRAINING", "false"),
       ("set", "SERVICEBUS_FENCED", "false"), ("provision",)]


def _provisions(runner):
    return [i for i, c in enumerate(runner.calls) if c[:2] == ["azd", "provision"]]


def _shows(runner):
    return [i for i, c in enumerate(runner.calls) if c[:4] == ["az", "servicebus", "queue", "show"]]


def test_pause_drains_then_deletes_endpoint_and_namespace_then_disables(fake_runner):
    # 판정 R16: DRAINING=true로 콘솔 쓰기만 막고(워커·job-wake는 버스 유지) 비운 뒤 지우고, 마지막에 끈다.
    runner = _bus(fake_runner, [IDLE])
    call, bodies = _job_args(runner)
    assert pause(call, sleep=lambda s: None) is True
    assert _steps(runner) == DRAINED
    provisions = _provisions(runner)
    pe = runner.index("az", "network", "private-endpoint", "delete")
    assert runner.calls[pe][runner.calls[pe].index("-n") + 1] == "pe-sb-x-namespace"
    assert provisions[1] < pe < runner.index("az", "servicebus", "namespace", "delete") < provisions[2]
    # DLQ 경보(Bicep servicebus 모듈)는 증분 배포로 지워지지 않으므로 네임스페이스와 함께 지운다.
    alert = runner.index("az", "monitor", "metrics", "alert", "delete")
    assert runner.index("az", "servicebus", "namespace", "delete") < alert < provisions[2]
    assert runner.calls[alert][runner.calls[alert].index("-n") + 1] == "alert-sb-deadletter"
    # 판정 R17: outbox 확인은 운영자 PC가 아니라 job-wake 1회 실행(outbox-pending)으로 VNet 안에서 한다.
    assert bodies[0]["containers"][0]["args"] == ["outbox-pending"]
    url = runner.commands("az", "rest")[0]
    assert "/jobs/job-wake/start?" in url[url.index("--url") + 1]


def test_pause_fences_wake_before_final_check(fake_runner):
    # 판정 R22: 드레인이 끝나면 job-wake 버스를 끄는 펜스를 먼저 프로비저닝하고, 그 뒤 큐를 다시 본 다음 지운다.
    runner = _bus(fake_runner, [IDLE])
    assert pause(runner, sleep=lambda s: None) is True
    fence = runner.index("azd", "env", "set", "SERVICEBUS_FENCED", "true")
    fence_provision = runner.index("azd", "provision", start=fence)
    outbox_job = runner.index("az", "rest")
    runs = runner.index("az", "containerapp", "job", "execution", "list")
    delete = runner.index("az", "servicebus", "namespace", "delete")
    assert outbox_job < fence < fence_provision < runs < _shows(runner)[-1] < delete
    # DLQ 사전 확인(2) + 드레인 큐 → outbox → 큐(4) + 펜스 뒤 확인(2)
    assert len(_shows(runner)) == 8
    assert _shows(runner)[-2] > fence_provision
    listing = runner.calls[runs]
    assert listing[listing.index("-n") + 1] == "job-wake"


def test_pause_waits_for_wake_runs_started_before_fence(fake_runner):
    # 펜스 프로비저닝 전에 시작한 job-wake 실행은 버스가 켜진 옛 템플릿이라 끝날 때까지 기다린다.
    # 펜스 뒤에 시작한 실행(b)은 버스가 꺼져 있어 기다리지 않는다.
    runs = [[{"name": "job-wake-a", "status": "Running"}, {"name": "job-wake-o1", "status": "Succeeded"}],
            [{"name": "job-wake-a", "status": "Running"}, {"name": "job-wake-b", "status": "Running"}],
            [{"name": "job-wake-a", "status": "Succeeded"}, {"name": "job-wake-b", "status": "Running"}]]
    runner = _bus(fake_runner, [IDLE]).on("az", "containerapp", "job", "execution", "list",
                                          results=[json.dumps(r) for r in runs])
    sleeps = []
    assert pause(runner, sleep=sleeps.append, poll_s=15) is True
    assert sleeps == [15, 15]
    assert len(runner.commands("az", "containerapp", "job", "execution", "list")) == 3
    assert runner.index("az", "containerapp", "job", "execution", "list", start=_provisions(runner)[1]) \
        < _shows(runner)[-2]
    assert _steps(runner) == DRAINED


def test_pause_refuses_and_unfences_when_queues_refill_after_fence(fake_runner):
    # 펜스 뒤 큐가 비지 않으면(펜스 전 실행이 막 보낸 메시지 등) 지우지 않고 두 플래그를 되돌린다.
    runner = _bus(fake_runner, [IDLE] * 6 + [BUSY])
    clock = Clock()
    with pytest.raises(OpsError, match="pause 거부: 펜스 뒤 남은 메시지 journey 활성 2.*SERVICEBUS_FENCED=false"):
        pause(runner, fence_timeout_s=30, poll_s=15, sleep=clock.sleep, clock=clock)
    assert clock.sleeps == [15, 15]
    assert runner.commands("az", "servicebus", "namespace", "delete") == []
    assert _steps(runner) == FENCE_RESTORED
    assert runner.env["SERVICEBUS_FENCED"] == "false" and runner.env["SERVICEBUS_DRAINING"] == "false"


def test_pause_waits_for_drain_then_deletes(fake_runner):
    # 큐·구독이 비어야 outbox 확인 job을 띄우고, outbox도 비면(exit 0) 지운다.
    runner = _bus(fake_runner, [IDLE, IDLE, BUSY, IDLE, SCHEDULED, IDLE, IDLE, IDLE, IDLE, IDLE, IDLE, IDLE],
                  outbox=["Running", "Failed", "Succeeded"], logs=[PENDING_LOG, ZERO_LOG])
    sleeps = []
    assert pause(runner, sleep=sleeps.append, poll_s=15, job_poll_s=1) is True
    assert sleeps == [15, 15, 1, 15]
    assert len(runner.commands("az", "rest")) == 2
    query = runner.commands("az", "monitor", "log-analytics", "query")[0]
    assert query[query.index("-w") + 1] == "law-1" and "job-wake-o1" in query[query.index("--analytics-query") + 1]
    # 첫 확인은 플래그를 바꾸기 전의 DLQ 사전 확인이고, 드레인 확인은 DRAINING 프로비저닝 뒤다.
    shows = _shows(runner)
    assert shows[0] < runner.index("azd", "provision") < shows[2] < runner.index("az", "servicebus", "namespace",
                                                                                 "delete")
    assert _steps(runner) == DRAINED
    show = runner.commands("az", "servicebus", "queue", "show")[0]
    assert show[show.index("--query") + 1] == "countDetails"
    sub = runner.commands("az", "servicebus", "topic", "subscription", "show")[0]
    assert sub[sub.index("--topic-name") + 1] == "translations" and sub[sub.index("-n") + 1] == "console"


def test_pause_rechecks_queues_after_outbox_before_deleting(fake_runner):
    # 큐 0 확인 뒤 outbox job이 도는 사이 job-wake가 outbox를 큐로 보내거나(검토 Important 1b),
    # 개별 확인 사이에 워커가 다른 큐로 넘기면(1a) outbox는 0이어도 큐가 다시 찬다. 큐 0 → outbox 0 → 큐 0일 때만 지운다.
    runner = _bus(fake_runner, [IDLE, IDLE, IDLE, IDLE, IDLE, BUSY, IDLE])
    sleeps = []
    assert pause(runner, sleep=sleeps.append, poll_s=15) is True
    assert sleeps == [15]
    assert len(runner.commands("az", "rest")) == 2
    shows = _shows(runner)
    assert len(shows) == 12  # 사전 확인 2 + 드레인 8 + 펜스 뒤 2
    assert shows[-1] < runner.index("az", "servicebus", "namespace", "delete")


def test_pause_refuses_when_queues_refill_after_outbox_until_timeout(fake_runner):
    runner = _bus(fake_runner, [IDLE, IDLE, IDLE, IDLE, BUSY])
    clock = Clock()
    with pytest.raises(OpsError, match="pause 거부: 남은 메시지 journey 활성 2"):
        pause(runner, drain_timeout_s=30, poll_s=15, sleep=clock.sleep, clock=clock)
    assert runner.commands("az", "servicebus", "namespace", "delete") == []
    assert _steps(runner) == RESTORED


def test_pause_deadline_is_wall_clock_not_iterations(fake_runner):
    # 검토 Important 2: 확인 한 번에 az 호출이 여러 번이라 반복 횟수(900//15+1=61회)로 세면 실제 대기가 몇 배가 된다.
    clock = Clock()
    runner = _bus(fake_runner, [BUSY])

    def slow(args, *, stream=False):
        if args[:3] == ["az", "servicebus", "queue"] or args[:4] == ["az", "servicebus", "topic", "subscription"]:
            clock.now += 50
        return runner(args, stream=stream)

    with pytest.raises(OpsError, match="pause 거부: 남은 메시지.*900초"):
        pause(slow, drain_timeout_s=900, poll_s=15, sleep=clock.sleep, clock=clock)
    # 확인 한 번 = 큐·구독 az 5회(250초). DLQ 사전 확인(0~250초) 뒤 마감은 1150초다.
    # 250·515·780·1045초에 확인하고 1295초에 거부한다(옛 방식은 61회).
    assert len(runner.commands("az", "servicebus", "queue", "show")) == 10
    assert clock.now == 1295
    assert _steps(runner) == RESTORED


def test_pause_bounds_outbox_job_wait_by_deadline(fake_runner):
    clock = Clock()
    runner = _bus(fake_runner, [IDLE], outbox=["Running"])
    with pytest.raises(OpsError, match="pause 거부: 남은 메시지 확인 실패.*대기 시간 초과"):
        pause(runner, drain_timeout_s=60, poll_s=15, sleep=clock.sleep, clock=clock, job_poll_s=5)
    assert clock.now <= 60
    assert _steps(runner) == RESTORED


def test_pause_refuses_at_once_when_outbox_job_fails_without_result(fake_runner):
    # 이미지에 역할이 없거나(usage, exit 2) Cosmos 권한 오류면 Failed인데 OUTBOX_PENDING 줄이 없다. 다시 돌리지 않는다.
    clock = Clock()
    runner = _bus(fake_runner, [IDLE], outbox=["Failed"], logs=["[]"])
    with pytest.raises(OpsError, match="pause 거부: 남은 메시지 확인 실패.*OUTBOX_PENDING.*job-wake-o1"):
        pause(runner, sleep=clock.sleep, clock=clock)
    assert len(runner.commands("az", "rest")) == 1
    assert runner.commands("az", "servicebus", "namespace", "delete") == []
    assert _steps(runner) == RESTORED
    assert clock.now < 900


@pytest.mark.parametrize("logs", [["[]"], [PENDING_LOG]], ids=["no-line", "nonzero"])
def test_pause_refuses_when_outbox_job_succeeds_without_zero_line(fake_runner, logs):
    # T13: 자리표시 이미지는 아무것도 출력하지 않고 Succeeded로 끝난다. 상태만 믿으면 거짓 "0건"이 되므로
    # Succeeded도 `OUTBOX_PENDING 0` 줄을 요구하고, 없거나 맞지 않으면 결과를 모르는 것으로 보고 막는다.
    runner = _bus(fake_runner, [IDLE], outbox=["Succeeded"], logs=logs)
    with pytest.raises(OpsError, match="pause 거부: 남은 메시지 확인 실패.*Succeeded인데 OUTBOX_PENDING"):
        pause(runner, sleep=lambda s: None, log_limit=2)
    assert len(runner.commands("az", "rest")) == 1
    assert runner.commands("az", "servicebus", "namespace", "delete") == []
    assert _steps(runner) == RESTORED


def test_pause_timeout_restores_draining_false(fake_runner):
    runner = _bus(fake_runner, [BUSY])
    clock = Clock()
    with pytest.raises(OpsError, match="pause 거부: 남은 메시지"):
        pause(runner, drain_timeout_s=30, poll_s=15, sleep=clock.sleep, clock=clock)
    assert clock.sleeps == [15, 15]
    assert runner.commands("az", "servicebus", "namespace", "delete") == []
    assert runner.commands("az", "network", "private-endpoint", "delete") == []
    assert _steps(runner) == RESTORED
    assert runner.env["SERVICEBUS_DRAINING"] == "false" and "SERVICEBUS_ENABLED" not in runner.env
    assert runner.env["SERVICEBUS_FENCED"] == "false"
    assert _provisions(runner)[1] > _shows(runner)[-1]


def test_pause_refuses_when_outbox_pending(fake_runner):
    runner = _bus(fake_runner, [IDLE], outbox=["Failed"], logs=[json.dumps([{"Log_s": "OUTBOX_PENDING 2"}])])
    clock = Clock()
    with pytest.raises(OpsError, match="pause 거부: 남은 메시지 outbox 2건.*job-wake-o1"):
        pause(runner, drain_timeout_s=15, poll_s=15, sleep=clock.sleep, clock=clock)
    assert runner.commands("az", "servicebus", "namespace", "delete") == []
    assert _steps(runner) == RESTORED


def test_pause_restores_when_drain_check_fails(fake_runner):
    runner = _bus(fake_runner, [IDLE]).on("az", "containerapp", "job", "show", results=[OpsError("forbidden")])
    runner._responses.insert(0, runner._responses.pop())
    with pytest.raises(OpsError, match="pause 거부: 남은 메시지 확인 실패"):
        pause(runner, sleep=lambda s: None)
    assert runner.commands("az", "servicebus", "namespace", "delete") == []
    assert _steps(runner) == RESTORED


@pytest.mark.parametrize(("where", "steps"), [
    (("az", "rest"), RESTORED),
    (("az", "containerapp", "job", "execution", "list"), FENCE_RESTORED),
], ids=["draining", "fenced"])
def test_pause_ctrl_c_restores_flags(fake_runner, where, steps):
    # Ctrl+C(KeyboardInterrupt)도 삭제 전이면 DRAINING·FENCED를 false로 되돌리고 분명한 오류로 끝난다.
    runner = _bus(fake_runner, [IDLE]).on(*where, results=[KeyboardInterrupt()])
    runner._responses.insert(0, runner._responses.pop())
    with pytest.raises(OpsError, match=r"pause 거부: 중단됨\(Ctrl\+C\).*SERVICEBUS_FENCED=false로 되돌렸습니다"):
        pause(runner, sleep=lambda s: None)
    assert runner.commands("az", "servicebus", "namespace", "delete") == []
    assert _steps(runner) == steps


def test_pause_names_flags_when_restore_fails(fake_runner):
    runner = _bus(fake_runner, [IDLE]).on("az", "containerapp", "job", "execution", "list",
                                          results=[KeyboardInterrupt()])
    runner._responses.insert(0, runner._responses.pop())
    provisions = []

    def call(args, *, stream=False):
        if args[:2] == ["azd", "provision"]:
            provisions.append(args)
            if len(provisions) == 3:
                raise KeyboardInterrupt
        return runner(args, stream=stream)

    with pytest.raises(OpsError, match="되돌리기도 실패.*SERVICEBUS_FENCED.*python -m ops resume.*azd provision"):
        pause(call, sleep=lambda s: None)
    assert runner.commands("az", "servicebus", "namespace", "delete") == []


def test_pause_delete_failure_keeps_fence(fake_runner):
    # 삭제 단계에서는 펜스를 풀지 않는다. 풀면 job-wake가 지워지는 네임스페이스로 보낼 수 있다.
    runner = _bus(fake_runner, [IDLE]).on("az", "servicebus", "namespace", "delete", results=[OpsError("boom")])
    runner._responses.insert(0, runner._responses.pop())
    with pytest.raises(OpsError, match="삭제 단계 실패.*SERVICEBUS_FENCED.*python -m ops pause"):
        pause(runner, sleep=lambda s: None)
    assert _steps(runner) == DRAINED[:5]
    assert runner.env["SERVICEBUS_FENCED"] == "true"


def test_pause_rerun_after_delete_failure_unfences_while_draining(fake_runner):
    # 삭제 단계 실패로 FENCED=true가 남은 채 다시 실행하면, 드레인 동안 job-wake가 outbox를 보내도록 펜스를 먼저 푼다.
    runner = _bus(fake_runner, [IDLE], env={**ENV, "SERVICEBUS_DRAINING": "true", "SERVICEBUS_FENCED": "true"})
    assert pause(runner, sleep=lambda s: None) is True
    assert _steps(runner) == DRAINED
    assert runner.index("azd", "env", "set", "SERVICEBUS_FENCED", "false") < runner.index("az", "rest")


def test_pause_refuses_dead_letters_before_changing_flags(fake_runner):
    # 네임스페이스를 지우면 DLQ(콘솔 결정 포함)도 사라지므로 묻지 않고 버리지 않는다.
    runner = _bus(fake_runner, [IDLE], subscription_counts=[DEAD])
    with pytest.raises(OpsError, match=r"pause 거부: 배달 못 한 메시지\(DLQ\) translations/console DLQ 3.*--discard-dlq"):
        pause(runner, sleep=lambda s: None)
    assert _steps(runner) == []
    assert runner.commands("az", "servicebus", "namespace", "delete") == []


def test_pause_refuses_dead_letters_found_while_draining(fake_runner):
    runner = _bus(fake_runner, [IDLE, IDLE, DEAD])
    with pytest.raises(OpsError, match=r"pause 거부: 배달 못 한 메시지\(DLQ\) journey DLQ 3.*SERVICEBUS_DRAINING"):
        pause(runner, sleep=lambda s: None)
    assert _steps(runner) == RESTORED
    assert runner.commands("az", "servicebus", "namespace", "delete") == []


def test_pause_discard_dlq_deletes_anyway(fake_runner):
    runner = _bus(fake_runner, [DEAD], subscription_counts=[DEAD])
    assert pause(runner, discard_dlq=True, sleep=lambda s: None) is True
    assert _steps(runner) == DRAINED


@pytest.mark.parametrize("key", ["WAKE_JOB_NAME", "LOG_ANALYTICS_CUSTOMER_ID"])
def test_pause_needs_wake_job_before_draining(fake_runner, key):
    env = {k: v for k, v in ENV.items() if k != key}
    # job-wake가 이미 있으면(출력만 못 남긴 프로비저닝) 컷오버 전으로 보지 않는다.
    runner = _bus(fake_runner, [IDLE], env=env).on("az", "containerapp", "job", "list", results=['["job-wake"]'])
    with pytest.raises(OpsError, match=key):
        pause(runner, sleep=lambda s: None)
    assert _steps(runner) == []
    assert runner.commands("az", "servicebus", "namespace", "delete") == []


def _pre_cutover(fake_runner, queue_counts=(IDLE,), jobs='["job-ops", "job-eval"]',
                 apps='["ca-console", "ca-policy"]'):
    env = {k: v for k, v in ENV.items() if k != "WAKE_JOB_NAME"}
    return (_bus(fake_runner, list(queue_counts), env=env)
            .on("az", "containerapp", "job", "list", results=[jobs])
            .on("az", "containerapp", "list", results=[apps]))


def test_pause_before_cutover_deletes_without_wake_job(fake_runner):
    # 컷오버 전(Durable만 돎, 워커·job-wake 없음)에는 outbox가 없으니 드레인 없이 지운다.
    runner = _pre_cutover(fake_runner)
    assert pause(runner, sleep=lambda s: None) is True
    assert _steps(runner) == OFF
    assert runner.commands("az", "rest") == [] and runner.commands("az", "containerapp", "job", "start") == []
    assert (runner.index("az", "servicebus", "queue", "show") < runner.index("az", "servicebus", "namespace", "delete")
            < runner.index("az", "monitor", "metrics", "alert", "delete") < runner.index("azd", "provision"))
    jobs = runner.commands("az", "containerapp", "job", "list")[0]
    assert jobs[jobs.index("-g") + 1] == "rg-amalend" and jobs[jobs.index("--subscription") + 1] == "sub-azd"


def test_pause_before_cutover_refuses_when_messages_left(fake_runner):
    runner = _pre_cutover(fake_runner, queue_counts=[BUSY])
    with pytest.raises(OpsError, match="pause 거부: 남은 메시지 journey 활성 2"):
        pause(runner, sleep=lambda s: None)
    assert runner.commands("az", "servicebus", "namespace", "delete") == [] and _steps(runner) == []


def test_pause_before_cutover_refuses_dead_letters(fake_runner):
    runner = _pre_cutover(fake_runner, queue_counts=[DEAD])
    with pytest.raises(OpsError, match="DLQ.*--discard-dlq"):
        pause(runner, sleep=lambda s: None)
    assert runner.commands("az", "servicebus", "namespace", "delete") == [] and _steps(runner) == []


@pytest.mark.parametrize("jobs, apps", [('["job-wake"]', "[]"), ("[]", '["ca-console", "wk-journey"]')],
                         ids=["wake-job", "worker"])
def test_pause_without_wake_env_refuses_when_runtime_exists(fake_runner, jobs, apps):
    runner = _pre_cutover(fake_runner, jobs=jobs, apps=apps)
    with pytest.raises(OpsError, match="WAKE_JOB_NAME"):
        pause(runner, sleep=lambda s: None)
    assert runner.commands("az", "servicebus", "namespace", "delete") == [] and _steps(runner) == []


def test_pause_is_idempotent_when_already_deleted(fake_runner):
    # 삭제 단계가 중간에 끊긴 뒤 다시 실행해도 여기서 플래그를 모두 내려 마무리한다.
    runner = fake_runner({**ENV, "SERVICEBUS_FENCED": "true"}).on("az", "servicebus", "namespace", "list",
                                                                  results=["[]"])
    assert pause(runner) is False
    assert runner.commands("az", "servicebus", "namespace", "delete") == []
    assert runner.commands("az", "rest") == []
    assert _steps(runner) == OFF


def test_resume_enables_service_bus_and_provisions(fake_runner):
    runner = fake_runner({**ENV, "SERVICEBUS_ENABLED": "false", "SERVICEBUS_DRAINING": "true",
                          "SERVICEBUS_FENCED": "true"})
    resume(runner)
    assert _steps(runner) == [("set", "SERVICEBUS_ENABLED", "true"), ("set", "SERVICEBUS_DRAINING", "false"),
                              ("set", "SERVICEBUS_FENCED", "false"), ("provision",)]


def test_teardown_requires_matching_confirmation(fake_runner):
    runner = fake_runner(ENV)
    with pytest.raises(OpsError, match="rg-amalend"):
        teardown(runner, "rg-other")
    assert runner.commands("az", "group", "delete") == []


def test_teardown_order_and_group_retry(fake_runner):
    # Review Focus #4: caphost → 계정 → purge 후 RG 삭제. 서브넷 점유로 실패하면 기다렸다 재시도합니다.
    in_use = OpsError("InUseSubnetCannotBeDeleted: Subnet snet-agents is in use")
    runner = (fake_runner(ENV)
              .on("az", "account", "show", results=["sub-1\n"])
              .on("az", "rest", "--method", "get", results=[NOT_FOUND])
              .on("az", "group", "delete", results=[in_use, in_use, ""]))
    sleeps = []
    teardown(runner, "rg-amalend", sleep=sleeps.append)

    project_caphost = runner.index("az", "rest", "--method", "delete")
    account_caphost = runner.index("az", "rest", "--method", "delete", start=project_caphost + 1)
    assert "/projects/proj-lending/capabilityHosts/caphost-lending" in runner.calls[project_caphost][-1]
    assert "/capabilityHosts/ais-x@aml_aiagentservice" in runner.calls[account_caphost][-1]
    order = [
        account_caphost,
        runner.index("az", "cognitiveservices", "account", "delete"),
        runner.index("az", "cognitiveservices", "account", "purge"),
        runner.index("az", "group", "delete"),
        runner.index("az", "keyvault", "purge"),
    ]
    assert order == sorted(order)
    assert len(runner.commands("az", "group", "delete")) == 3
    assert sleeps.count(300) == 2
    assert runner.env["DEPLOY_CAPHOST"] == "true"


def test_teardown_drops_unlocked_rules_policy_before_group_and_resets_flag(fake_runner):
    runner = (fake_runner({**ENV, "RULES_STORE_NAME": "strulx", "RULES_STORE_ENABLED": "true"})
              .on("az", "rest", "--method", "get", results=[NOT_FOUND])
              .on("az", "storage", "container", "immutability-policy", "show", results=['{"etag": "\\"0x8D\\""}']))
    teardown(runner, "rg-amalend", sleep=lambda s: None)

    show = runner.index("az", "storage", "container", "immutability-policy", "show")
    delete = runner.index("az", "storage", "container", "immutability-policy", "delete")
    assert show < delete < runner.index("az", "group", "delete")
    call = runner.calls[delete]
    assert call[call.index("--account-name") + 1] == "strulx"
    assert call[call.index("--container-name") + 1] == "rulesets"
    assert call[call.index("-g") + 1] == "rg-amalend"
    assert call[call.index("--if-match") + 1] == '"0x8D"'
    # immutability-policy는 관리 평면 명령이라 --auth-mode를 받지 않는다(실제 CLI는 exit 2).
    for cmd in (runner.calls[show], call):
        assert "--auth-mode" not in cmd
    assert runner.calls[show][runner.calls[show].index("-g") + 1] == "rg-amalend"
    assert runner.env["RULES_STORE_ENABLED"] == "false"


@pytest.mark.parametrize("shown", ["", "{}", '{"etag": null}', '{"etag": ""}'])
def test_teardown_skips_delete_when_policy_show_has_no_etag(fake_runner, shown):
    runner = (fake_runner({**ENV, "RULES_STORE_NAME": "strulx"})
              .on("az", "rest", "--method", "get", results=[NOT_FOUND])
              .on("az", "storage", "container", "immutability-policy", "show", results=[shown]))
    teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert len(runner.commands("az", "storage", "container", "immutability-policy", "show")) == 1
    assert runner.commands("az", "storage", "container", "immutability-policy", "delete") == []
    assert len(runner.commands("az", "group", "delete")) == 1


def test_teardown_tolerates_missing_rules_policy(fake_runner):
    runner = (fake_runner({**ENV, "RULES_STORE_NAME": "strulx"})
              .on("az", "rest", "--method", "get", results=[NOT_FOUND])
              .on("az", "storage", "container", "immutability-policy", "show", results=[NOT_FOUND]))
    teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert runner.commands("az", "storage", "container", "immutability-policy", "delete") == []
    assert len(runner.commands("az", "group", "delete")) == 1


def test_teardown_without_rules_store_still_resets_flag(fake_runner):
    runner = fake_runner(ENV).on("az", "rest", "--method", "get", results=[NOT_FOUND])
    teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert runner.commands("az", "storage") == []
    assert runner.env["RULES_STORE_ENABLED"] == "false"


def test_teardown_clears_cosmos_grants_hash(fake_runner):
    # 새 Cosmos 계정에 할당을 다시 써야 하므로 직전 provision의 해시를 지운다.
    runner = fake_runner({**ENV, "COSMOS_GRANTS_HASH": "abc123"}).on("az", "rest", "--method", "get",
                                                                     results=[NOT_FOUND])
    teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert runner.env["COSMOS_GRANTS_HASH"] == ""


def test_teardown_removes_sre_group_before_main_resources(fake_runner):
    runner = (fake_runner({**ENV, "AZURE_ENV_NAME": "amalend"})
              .on("az", "group", "exists", results=["true\n"])
              .on("az", "rest", "--method", "get", results=[NOT_FOUND]))
    teardown(runner, "rg-amalend", sleep=lambda s: None)

    groups = [c[c.index("-n") + 1] for c in runner.commands("az", "group", "delete")]
    assert groups == ["rg-amalend-sre", "rg-amalend"]
    assert runner.index("az", "group", "delete") < runner.index("az", "cognitiveservices", "account", "delete")


def test_teardown_skips_sre_when_group_absent(fake_runner):
    runner = (fake_runner({**ENV, "AZURE_ENV_NAME": "amalend"})
              .on("az", "group", "exists", results=["false\n"])
              .on("az", "rest", "--method", "get", results=[NOT_FOUND]))
    teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert [c[c.index("-n") + 1] for c in runner.commands("az", "group", "delete")] == ["rg-amalend"]


def test_teardown_tolerates_already_deleted_resources(fake_runner):
    runner = (fake_runner(ENV)
              .on("az", "account", "show", results=["sub-1\n"])
              .on("az", "rest", results=[NOT_FOUND])
              .on("az", "cognitiveservices", results=[NOT_FOUND])
              .on("az", "group", "delete", results=[OpsError("(ResourceGroupNotFound) missing")])
              .on("az", "keyvault", "purge", results=[NOT_FOUND]))
    teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert len(runner.commands("az", "group", "delete")) == 1
    assert runner.env["DEPLOY_CAPHOST"] == "true"


def test_teardown_does_not_treat_wrong_subscription_as_deleted(fake_runner):
    # SubscriptionNotFound는 "이미 삭제됨"이 아니라 구독을 잘못 본 것입니다. 성공으로 끝내지 않습니다.
    wrong = OpsError("(SubscriptionNotFound) The subscription 'sub-azd' could not be found.")
    runner = fake_runner(ENV).on("az", "rest", "--method", "delete", results=[wrong])
    with pytest.raises(OpsError, match="SubscriptionNotFound"):
        teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert runner.commands("az", "group", "delete") == []
    assert runner.env["DEPLOY_CAPHOST"] == "false"


def test_is_not_found_markers():
    from ops.azcli import is_not_found

    assert is_not_found(OpsError('Not Found({"error":{"code":"NotFound","message":"missing"}})'))
    assert is_not_found(OpsError("(ResourceGroupNotFound) Resource group 'rg' could not be found."))
    assert not is_not_found(OpsError("(AuthorizationNotFound) No authorization for scope"))
    assert not is_not_found(OpsError("(SubscriptionNotFound) The subscription 'x' could not be found."))


def test_teardown_gives_up_after_retries(fake_runner):
    in_use = OpsError("InUseSubnetCannotBeDeleted")
    runner = (fake_runner(ENV)
              .on("az", "account", "show", results=["sub-1\n"])
              .on("az", "rest", "--method", "get", results=[NOT_FOUND])
              .on("az", "group", "delete", results=[in_use]))
    with pytest.raises(OpsError, match="InUseSubnet"):
        teardown(runner, "rg-amalend", sleep=lambda s: None, group_retries=2)
    assert len(runner.commands("az", "group", "delete")) == 2


def _assert_scoped_to(runner, subscription):
    az_calls = [c for c in runner.calls if c[:1] == ["az"]]
    assert az_calls
    for call in az_calls:
        if call[1] == "rest":
            assert f"/subscriptions/{subscription}/" in call[call.index("--url") + 1]
        else:
            assert call[call.index("--subscription") + 1] == subscription, call


def test_teardown_targets_azd_subscription_not_cli_default(fake_runner):
    # az CLI가 다른 구독을 보고 있으면 not-found를 "이미 삭제됨"으로 오인해 성공으로 끝나거나,
    # 같은 이름의 다른 RG를 지울 수 있습니다. 모든 az 호출을 azd 환경의 구독으로 고정합니다.
    runner = (fake_runner(ENV)
              .on("az", "account", "show", results=["sub-cli\n"])
              .on("az", "rest", "--method", "get", results=[NOT_FOUND]))
    teardown(runner, "rg-amalend", sleep=lambda s: None)
    _assert_scoped_to(runner, "sub-azd")


def test_pause_targets_azd_subscription(fake_runner):
    runner = _bus(fake_runner, [IDLE])
    pause(runner, sleep=lambda s: None)
    _assert_scoped_to(runner, "sub-azd")


def test_teardown_refuses_without_azd_subscription(fake_runner):
    env = {k: v for k, v in ENV.items() if k != "AZURE_SUBSCRIPTION_ID"}
    runner = fake_runner(env)
    with pytest.raises(OpsError, match="AZURE_SUBSCRIPTION_ID"):
        teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert [c for c in runner.calls if c[:1] == ["az"]] == []
