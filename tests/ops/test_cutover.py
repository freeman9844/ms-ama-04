"""컷오버 운영 흐름(판정 R17·R18): 창 확인 → Durable 종료 → 함수 앱 중지 → VNet 안 job-wake 이전."""
import json
from pathlib import Path

from ops.azcli import OpsError
from ops.cutover import cutover

ENV = {
    "AZURE_SUBSCRIPTION_ID": "sub-1",
    "AZURE_RESOURCE_GROUP": "rg-amalend",
    "FUNCTION_APP_NAME": "func-x",
    "OPERATOR_IP": "20.30.40.50",
    "WAKE_JOB_NAME": "job-wake",
    "LOG_ANALYTICS_CUSTOMER_ID": "law-1",
}
TEMPLATE = {"containers": [{"name": "wake", "image": "acr.io/runtime:t", "args": ["wake"],
                            "env": [{"name": "COSMOS_DATABASE", "value": "lending"}]}]}
RESULT = {"officer": 1, "restarted": 2, "unrestartable": 0, "consents": 3, "conflicts": 0}


class FakeHttp:
    def __init__(self, pages, events):
        self.pages, self.events, self.calls = list(pages), events, []

    def __call__(self, method, url, headers):
        self.calls.append((method, url, dict(headers)))
        self.events.append(("http", method))
        if method == "GET":
            body, token = self.pages.pop(0)
            return 200, ({"x-ms-continuation-token": token} if token else {}), json.dumps(body).encode()
        return 202, {}, b""


def _runner(fake_runner, env=ENV, logs=None, status="Succeeded"):
    rows = json.dumps([{"Log_s": f"2026-12-20T03:00:00Z stdout F CUTOVER_RESULT {json.dumps(RESULT)}"}])
    return (fake_runner(env)
            .on("az", "functionapp", "keys", "list", results=["sys-key\n"])
            .on("az", "containerapp", "job", "show", results=[json.dumps(TEMPLATE)])
            .on("az", "containerapp", "job", "execution", "show", results=[f"{status}\n"])
            .on("az", "rest", results=['{"name": "job-wake-c1"}'])
            .on("az", "monitor", "log-analytics", "query", results=[rows if x is None else x for x in logs or [None]]))


def _spy(runner, events, bodies):
    def call(args, *, stream=False):
        events.append(tuple(args[:4]))
        if args[:2] == ["az", "rest"]:
            bodies.append(json.loads(Path(args[args.index("--body") + 1][1:]).read_text(encoding="utf-8")))
        return runner(args, stream=stream)

    return call


def _run(fake_runner, *, dry_run=False, env=ENV, pages=None, **runner_kw):
    events, bodies = [], []
    runner = _runner(fake_runner, env, **runner_kw)
    http = FakeHttp(pages or [([{"instanceId": "app-mid"}], "page-2"), ([{"instanceId": "consent-c 1"}], None)],
                    events)
    sleeps = []
    try:
        counts = cutover(_spy(runner, events, bodies), dry_run=dry_run, http=http, sleep=sleeps.append)
    except OpsError as err:
        counts = err
    return counts, runner, http, events, bodies


def test_cutover_terminates_then_stops_functions_then_migrates_in_vnet(fake_runner):
    counts, runner, http, events, bodies = _run(fake_runner, logs=["[]", None])
    assert not isinstance(counts, Exception), counts
    assert counts == {**RESULT, "durable": 2, "terminated": 2}
    gets = [c for c in http.calls if c[0] == "GET"]
    assert "runtimeStatus=Running,Pending" in gets[0][1] and "code=sys-key" in gets[0][1]
    assert gets[1][2]["x-ms-continuation-token"] == "page-2"
    posts = [c[1] for c in http.calls if c[0] == "POST"]
    assert posts[0].startswith("https://func-x.azurewebsites.net/runtime/webhooks/durabletask/instances/app-mid"
                               "/terminate?")
    assert "/instances/consent-c%201/terminate?" in posts[1]
    # 판정 R18: 종료 → 함수 앱 중지 → 이전(Durable이 이전된 문서를 덮어쓰지 못하게).
    last_terminate = max(i for i, e in enumerate(events) if e == ("http", "POST"))
    stop = events.index(("az", "functionapp", "stop", "-g"))
    migrate = events.index(("az", "rest", "--method", "post"))
    assert last_terminate < stop < migrate
    stop_cmd = runner.commands("az", "functionapp", "stop")[0]
    assert stop_cmd[stop_cmd.index("-n") + 1] == "func-x"
    # 판정 R17: 이전은 job-wake 1회 실행(runtime 이미지, args만 바꿈)으로 VNet 안에서 돈다.
    (container,) = bodies[0]["containers"]
    assert container["args"] == ["cutover"]
    assert container["image"] == "acr.io/runtime:t" and container["env"] == TEMPLATE["containers"][0]["env"]
    url = runner.commands("az", "rest")[0]
    assert "/jobs/job-wake/start?" in url[url.index("--url") + 1]


def test_cutover_dry_run_does_not_terminate_or_stop(fake_runner):
    counts, runner, http, events, bodies = _run(fake_runner, dry_run=True,
                                                pages=[([{"instanceId": "a"}, {"instanceId": "b"}], None)])
    assert counts == {**RESULT, "durable": 2, "terminated": 0}
    assert [c for c in http.calls if c[0] != "GET"] == []
    assert runner.commands("az", "functionapp", "stop") == []
    assert bodies[0]["containers"][0]["args"] == ["cutover", "--dry-run"]


def test_cutover_needs_open_window(fake_runner):
    counts, runner, http, _, _ = _run(fake_runner, env={**ENV, "OPERATOR_IP": "closed"})
    assert isinstance(counts, OpsError) and "window open" in str(counts)
    assert http.calls == []
    assert runner.commands("az", "functionapp", "stop") == [] and runner.commands("az", "rest") == []


def test_cutover_needs_wake_job_before_terminating(fake_runner):
    env = {k: v for k, v in ENV.items() if k != "WAKE_JOB_NAME"}
    counts, runner, http, _, _ = _run(fake_runner, env=env)
    assert isinstance(counts, OpsError) and "WAKE_JOB_NAME" in str(counts)
    assert http.calls == [] and runner.commands("az", "functionapp", "stop") == []


def test_cutover_reports_failed_migration_job(fake_runner):
    counts, runner, _, _, _ = _run(fake_runner, status="Failed")
    assert isinstance(counts, OpsError)
    assert "job-wake-c1" in str(counts) and "ContainerAppConsoleLogs_CL" in str(counts)
    assert runner.commands("az", "monitor") == []


def test_cutover_never_opens_cosmos_from_operator_pc():
    import ops.cutover as module

    assert not hasattr(module, "cosmos_store")
    assert "CosmosStore" not in Path(module.__file__).read_text(encoding="utf-8")
