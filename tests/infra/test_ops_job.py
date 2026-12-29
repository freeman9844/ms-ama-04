import json
import re
from pathlib import Path

import pytest

from tests.infra.test_console import INFRA, _compile, _resources

JOB = "Microsoft.App/jobs"
CA = "Microsoft.App/containerApps"
COSMOS_READER = "00000000-0000-0000-0000-000000000001"
METRICS_PUBLISHER = "3913510d-42f4-4e42-8a64-420c390055eb"
ALERTS_JSON = Path(__file__).resolve().parents[2] / "src" / "shared" / "ops_alerts.json"
CAP_ALERT = "alert-law-daily-cap"
WORKER_403 = "alert-worker-data-403"


def _ops(exp) -> dict:
    return exp.one(JOB, "job-ops")


def test_ops_job_runs_opsjob_with_ops_identity(variant):
    job = _ops(variant)
    props = job["properties"]
    assert props["configuration"]["triggerType"] == "Manual"
    assert props["configuration"]["replicaTimeout"] == 5400
    assert list(job["identity"]["userAssignedIdentities"])[0].endswith("/id-ops-amatest")
    container = props["template"]["containers"][0]
    assert container["name"] == "ops" and container["image"] == "acramatest.azurecr.io/eval:v1"
    assert container["command"] == ["/opt/venv/bin/python", "-m", "opsjob"]
    env = {e["name"]: e["value"] for e in container["env"]}
    assert env["COSMOS_DATABASE"] and env["COSMOS_ENDPOINT"].startswith("https://")
    assert "QUEUE_ENDPOINT" not in env
    assert env["SERVICEBUS_ENABLED"] == "false" and env["SERVICEBUS_FQDN"] == ""  # variant: pause


def test_eval_job_unchanged_by_shared_module(variant):
    container = variant.one(JOB, "job-eval")["properties"]["template"]["containers"][0]
    assert container["name"] == "eval" and not container.get("command")
    assert variant.one(JOB, "job-eval")["properties"]["configuration"]["replicaTimeout"] == 7200


def test_ops_identity_is_least_privilege():
    grants: dict[str, set[str]] = {}
    for module in _resources(_compile(INFRA / "resources.bicep")):
        text = json.dumps(module.get("properties", {}).get("parameters", {}))
        found = re.findall(r"opsPrincipalId\.value.{0,80}?(?:role'\)\.(\w+)|roleDefinitionGuid', '([0-9a-f-]+)')", text)
        if found:
            grants[module["name"]] = {a or b for a, b in found}
    # 신청 제출(Service Bus·큐 보내기)·Cosmos 읽기·이미지 pull·텔레메트리 게시뿐이다. 모델·Key Vault·쓰기 권한 없음.
    assert grants == {"servicebus": {"sbSender"}, "cosmos": {COSMOS_READER}, "acr": {"acrPull"},
                      "monitoring": {"metricsPublisher"}}


def test_policy_exports_otel(variant):
    container = variant.one(CA, "ca-policy")["properties"]["template"]["containers"][0]
    env = {e["name"]: e.get("value") for e in container["env"]}
    assert env["OTEL_SERVICE_NAME"] == "policy"
    assert "APPLICATIONINSIGHTS_CONNECTION_STRING" in env
    assert env["OTEL_PYTHON_FASTAPI_EXCLUDED_URLS"] == "healthz"
    # send/receive 스팬 제외는 env가 아니라 코드(shared.otel.instrument_fastapi)에서 한다.
    assert "OTEL_PYTHON_FASTAPI_EXCLUDE_SPANS" not in env
    # 연결 문자열은 배포 시점 값이라 PSRule 펼치기에서는 빈 문자열이다. 컴파일 결과로 배선을 확인한다.
    [policy] = [m for m in _resources(_compile(INFRA / "resources.bicep")) if m.get("name") == "ca-policy"]
    wired = {e["name"]: e["value"] for e in policy["properties"]["parameters"]["envVars"]["value"]}
    assert "'monitoring')" in wired["APPLICATIONINSIGHTS_CONNECTION_STRING"]
    assert wired["APPLICATIONINSIGHTS_CONNECTION_STRING"].endswith(".outputs.appiConnectionString.value]")


@pytest.mark.parametrize(("kind", "name", "service", "fastapi"), [
    (CA, "ca-console", "console", True), (CA, "ca-mockapi", "mockapi", True),
    (JOB, "job-eval", "eval", False), (JOB, "job-ops", "ops", False),
])
def test_apps_and_jobs_export_otel(variant, kind, name, service, fastapi):
    env = {e["name"]: e.get("value") for e in variant.one(kind, name)["properties"]["template"]["containers"][0]["env"]}
    assert env["OTEL_SERVICE_NAME"] == service and "APPLICATIONINSIGHTS_CONNECTION_STRING" in env
    assert (env.get("OTEL_PYTHON_FASTAPI_EXCLUDED_URLS") == "healthz") is fastapi


def _shared_rules(exp) -> list[dict]:
    return [r for r in exp.of_type("Microsoft.Insights/scheduledQueryRules") if r["name"] not in (CAP_ALERT, WORKER_403, "alert-egress-denied")]


def test_worker_data_403_alert(variant):
    # 권한 매트릭스에서 빠진 칸은 워커가 처음 그 데이터에 닿을 때만 403으로 드러난다.
    [rule] = [r for r in variant.of_type("Microsoft.Insights/scheduledQueryRules") if r["name"] == WORKER_403]
    p = rule["properties"]
    q = p["criteria"]["allOf"][0]["query"]
    for table in ("CDBDataPlaneRequests", "AZKVAuditLogs", "StorageBlobLogs", "MICROSOFT.COGNITIVESERVICES"):
        assert table in q
    assert "union isfuzzy=true" in q and "403" in q
    # agent-assess(Blob Reader)의 원천 삭제 403은 job-wake가 다시 지우는 의도한 경로다.
    assert "DeleteBlob" in q
    assert (p["windowSize"], p["evaluationFrequency"], p["severity"], p["enabled"]) == ("PT15M", "PT15M", 2, True)
    assert p["actions"] == _shared_rules(variant)[0]["properties"]["actions"]


def test_worker_403_alert_gets_worker_principals():
    [insights] = [m for m in _resources(_compile(INFRA / "resources.bicep")) if m.get("name") == "ops-insights"]
    params = insights["properties"]["parameters"]
    ids = json.dumps(params["workerPrincipalIds"])
    for out in ("wkJourneyPrincipalId", "wkAssemblePrincipalId", "wkAssessPrincipalId",
                "wkConsentPrincipalId", "wkMonitoringPrincipalId", "wakePrincipalId"):
        assert out in ids
    assert "wkAssessPrincipalId" in json.dumps(params["assessPrincipalId"])


def test_daily_cap_reached_alerts_operator(variant):
    # 상한에 닿으면 다른 경보 쿼리도 빈 결과라 조용해진다. _LogOperation은 상한 뒤에도 기록된다.
    [rule] = [r for r in variant.of_type("Microsoft.Insights/scheduledQueryRules") if r["name"] == CAP_ALERT]
    props = rule["properties"]
    assert props["criteria"]["allOf"][0]["query"] == \
        '_LogOperation | where Category =~ "Ingestion" | where Detail contains "OverQuota"'
    assert props["scopes"][0].endswith("/log-amatest")
    assert (props["windowSize"], props["evaluationFrequency"], props["enabled"]) == ("PT15M", "PT15M", True)
    assert props["actions"] == _shared_rules(variant)[0]["properties"]["actions"]


def test_alerts_and_workbook(variant):
    rules = _shared_rules(variant)
    queries = {r["name"]: r["properties"]["criteria"]["allOf"][0]["query"] for r in rules}
    assert any("journey.step" in q for q in queries.values())
    assert any("policy.circuit" in q for q in queries.values())
    assert 'ResultCode == "429"' in queries["alert-gateway-throttle"]
    assert queries["alert-runtime-exceptions"].startswith("AppExceptions") and "func-" not in queries["alert-runtime-exceptions"]
    windows = sorted(r["properties"]["windowSize"] for r in rules)
    assert windows == ["PT15M", "PT15M", "PT1H", "PT1H", "PT1H"]
    wb = variant.one("Microsoft.Insights/workbooks")
    data = json.loads(wb["properties"]["serializedData"])
    assert "journey.step" in json.dumps(data) and wb["properties"]["category"] == "workbook"


def test_alert_rules_come_from_shared_json(variant):
    spec = json.loads(ALERTS_JSON.read_text(encoding="utf-8"))
    rules = {r["name"]: r["properties"] for r in _shared_rules(variant)}
    assert set(rules) == {a["name"] for a in spec} and len(spec) == 5
    for a in spec:
        p = rules[a["name"]]
        assert (p["windowSize"], p["evaluationFrequency"], p["description"]) == (a["window"], a["frequency"], a["description"])
        assert p["criteria"]["allOf"][0]["query"] == a["query"]
    assert "loadJsonContent('../../src/shared/ops_alerts.json')" in (INFRA / "modules" / "ops-insights.bicep").read_text(encoding="utf-8")


def test_foundry_project_traces_to_app_insights(variant):
    conn = variant.one("Microsoft.CognitiveServices/accounts/projects/connections", "appi-")
    props = conn["properties"]
    assert (props["category"], props["authType"]) == ("AppInsights", "ProjectManagedIdentity")
    assert set(props["metadata"]) >= {"ApplicationInsightsConnectionString", "ResourceId", "ApiType"}
    assert METRICS_PUBLISHER in {
        r["properties"]["roleDefinitionId"].rsplit("/", 1)[-1] for r in variant.role_assignments_on("appi-")
    }


@pytest.mark.parametrize("output", ["OPS_JOB_NAME", "APPLICATIONINSIGHTS_RESOURCE_ID"])
def test_ops_outputs_exposed_to_azd(output):
    assert output in _compile(INFRA / "main.bicep")["outputs"]


def test_trace_connection_waits_for_capability_host():
    # caphost 프로비저닝 중 프로젝트 연결 PUT은 409가 난다.
    [insights] = [m for m in _resources(_compile(INFRA / "resources.bicep")) if m.get("name") == "ops-insights"]
    assert any("'foundry-caphost'" in d for d in insights.get("dependsOn", []))
