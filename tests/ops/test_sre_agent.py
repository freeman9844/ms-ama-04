import json

import pytest

from ops import sre_agent
from ops.azcli import OpsError

ENV = {
    "AZURE_ENV_NAME": "amalend",
    "AZURE_SUBSCRIPTION_ID": "sub-1",
    "AZURE_RESOURCE_GROUP": "rg-amalend",
    "AZURE_LOCATION": "koreacentral",
    "AZURE_PRINCIPAL_ID": "op-1",
    "APPLICATIONINSIGHTS_RESOURCE_ID": "/subscriptions/sub-1/resourceGroups/rg-amalend/providers/"
                                       "Microsoft.Insights/components/appi-amalend",
}
NOT_FOUND = OpsError("(ResourceNotFound) The resource was not found")
ENDPOINT = "https://sre-amalend.koreacentral.azuresre.ai"
OUTPUTS = json.dumps({"srE_AGENT_ENDPOINT": {"value": ENDPOINT}, "srE_AGENT_NAME": {"value": "sre-amalend"}})
AGENT = json.dumps({
    "identity": {"principalId": "smi-1", "userAssignedIdentities": {"/x/id-sre-amalend": {"principalId": "uami-1"}}},
    "properties": {"provisioningState": "Succeeded", "agentEndpoint": ENDPOINT,
                   "incidentManagementConfiguration": {"type": "AzMonitor"}},
})


def _value(call, flag):
    return call[call.index(flag) + 1]


def _agent(state, platform=None):
    return json.dumps({"properties": {"provisioningState": state, "agentEndpoint": ENDPOINT,
                                      "incidentManagementConfiguration": platform}})


def test_up_deploys_then_applies_platform_filter_and_task(fake_runner):
    put_failure = OpsError("platform initializing")
    runner = (fake_runner(ENV)
              .on("az", "deployment", "sub", "create", results=[OUTPUTS])
              .on("az", "rest", "--method", "get", results=[
                  _agent("Succeeded", {"type": "None"}), _agent("InProgress"), _agent("Succeeded")])
              .on("az", "rest", "--method", "put", results=["{}", put_failure, "{}"]))
    sleeps = []
    result = sre_agent.up(runner, sleep=sleeps.append)

    deploy = runner.commands("az", "deployment", "sub", "create")[0]
    assert {"targetResourceGroupName=rg-amalend", "appInsightsName=appi-amalend",
            "operatorPrincipalId=op-1"} <= set(deploy)
    assert _value(deploy, "--subscription") == "sub-1"
    patch_at = runner.index("az", "rest", "--method", "patch")
    assert "/resourceGroups/rg-amalend-sre/providers/Microsoft.App/agents/sre-amalend?" in _value(
        runner.calls[patch_at], "--url")
    # PATCH 뒤 Succeeded가 될 때까지 기다린 다음에야 데이터 평면 PUT을 보냅니다.
    assert runner.index("az", "rest", "--method", "put") > runner.index("az", "rest", "--method", "get",
                                                                        start=patch_at + 2)
    puts = runner.commands("az", "rest", "--method", "put")
    # 첫 필터 PUT이 실패하면 기다렸다 다시 넣습니다. 데이터 평면 호출은 azuresre.dev 토큰을 씁니다.
    assert [_value(p, "--url").rsplit("/api/v2/extendedAgent/", 1)[1] for p in puts] == [
        "agents/alert-investigator", "incidentFilters/amalend-ops-alerts", "incidentFilters/amalend-ops-alerts",
        "scheduledtasks/daily-health-check"]
    assert all(_value(p, "--resource") == "https://azuresre.dev" for p in puts)
    assert sleeps == [30, 30]
    assert result["applied"][0] == "incidentPlatform/AzMonitor"
    assert result["SRE_AGENT_NAME"] == "sre-amalend"


def test_up_skips_platform_patch_when_already_configured(fake_runner):
    runner = (fake_runner(ENV)
              .on("az", "deployment", "sub", "create", results=[OUTPUTS])
              .on("az", "rest", "--method", "get", results=[
                  _agent("Succeeded", {"type": "AzMonitor", "connectionName": "azmonitor", "apiConnectionName": None})]))
    sre_agent.up(runner, sleep=lambda _: None)
    assert runner.commands("az", "rest", "--method", "patch") == []
    assert len(runner.commands("az", "rest", "--method", "put")) == 3


def test_up_stops_when_agent_provisioning_fails(fake_runner):
    runner = (fake_runner(ENV)
              .on("az", "deployment", "sub", "create", results=[OUTPUTS])
              .on("az", "rest", "--method", "get", results=[_agent("Failed")]))
    with pytest.raises(OpsError, match="provisioningState=Failed"):
        sre_agent.up(runner, sleep=lambda _: None)
    assert runner.commands("az", "rest", "--method", "put") == []


def test_automations_fill_target_group():
    spec = sre_agent.load_automations(sre_agent.ROOT, "rg-other")
    task = spec["scheduledTasks"][0]["properties"]
    assert "rg-other" in task["agentPrompt"] and "{targetResourceGroup}" not in json.dumps(spec)


def test_daily_prompt_covers_every_log_alert():
    prompt = sre_agent.load_automations(sre_agent.ROOT, "rg-x")["scheduledTasks"][0]["properties"]["agentPrompt"]
    alerts = json.loads((sre_agent.ROOT / "src" / "shared" / "ops_alerts.json").read_text(encoding="utf-8"))
    assert [a["name"] for a in alerts if a["name"] not in prompt] == []


def test_down_requires_sre_group_confirmation(fake_runner):
    runner = fake_runner(ENV)
    with pytest.raises(OpsError, match="rg-amalend-sre"):
        sre_agent.down(runner, "rg-amalend")
    assert runner.commands("az", "group", "delete") == []


def test_down_removes_target_role_assignments_before_group(fake_runner):
    runner = (fake_runner(ENV)
              .on("az", "rest", "--method", "get", results=[AGENT])
              .on("az", "role", "assignment", "list", results=['[{"id": "ra-1", "role": "r"}]']))
    removed = sre_agent.down(runner, "rg-amalend-sre")

    lists = runner.commands("az", "role", "assignment", "list")
    assert [_value(c, "--assignee") for c in lists] == ["smi-1", "uami-1"]
    assert all(_value(c, "--scope") == "/subscriptions/sub-1/resourceGroups/rg-amalend" for c in lists)
    assert removed == ["ra-1", "ra-1"]
    assert runner.index("az", "role", "assignment", "delete") < runner.index("az", "group", "delete")
    assert _value(runner.commands("az", "group", "delete")[0], "-n") == "rg-amalend-sre"


def test_down_is_idempotent_when_already_deleted(fake_runner):
    runner = (fake_runner(ENV)
              .on("az", "rest", "--method", "get", results=[NOT_FOUND])
              .on("az", "identity", "show", results=[NOT_FOUND])
              .on("az", "group", "delete", results=[NOT_FOUND]))
    assert sre_agent.down(runner, "rg-amalend-sre") == []
    assert runner.commands("az", "role", "assignment", "delete") == []


def test_down_removes_identity_roles_when_agent_was_never_created(fake_runner):
    # up이 에이전트 생성 전에 실패해도 사용자 할당 ID의 본 그룹 역할은 이미 부여돼 있습니다.
    runner = (fake_runner(ENV)
              .on("az", "rest", "--method", "get", results=[NOT_FOUND])
              .on("az", "identity", "show", results=["uami-1\n"])
              .on("az", "role", "assignment", "list", results=['[{"id": "ra-u", "role": "r"}]']))
    assert sre_agent.down(runner, "rg-amalend-sre") == ["ra-u"]

    show = runner.commands("az", "identity", "show")[0]
    assert (_value(show, "-g"), _value(show, "-n")) == ("rg-amalend-sre", "id-sre-amalend")
    assert [_value(c, "--assignee") for c in runner.commands("az", "role", "assignment", "list")] == ["uami-1"]
    assert runner.index("az", "role", "assignment", "delete") < runner.index("az", "group", "delete")


def test_check_flags_missing_roles_and_connectors(fake_runner):
    reader_only = json.dumps([{"id": "ra", "role": "/x/roleDefinitions/acdd72a7-3385-48ef-bd42-f606fba81ae7"}])
    connectors = json.dumps({"value": [{"name": "appinsights-appi-amalend", "properties": {
        "dataConnectorType": "AppInsights", "provisioningState": "Succeeded"}}]})
    runner = (fake_runner(ENV)
              .on("az", "rest", "--method", "get", results=[AGENT, connectors, '{"properties": {"isEnabled": true}}'])
              .on("az", "role", "assignment", "list", results=[reader_only]))
    checks = {c.name: c for c in sre_agent.check(runner)}

    assert checks["agent"].ok and checks["incident platform"].ok
    assert checks["connector AppInsights"].ok and not checks["connector LogAnalytics"].ok
    assert not checks["roles smi-1"].ok and "Log Analytics Reader" in checks["roles smi-1"].detail
    assert checks["incidentFilters/amalend-ops-alerts"].ok


def test_check_reports_missing_agent(fake_runner):
    runner = fake_runner(ENV).on("az", "rest", "--method", "get", results=[NOT_FOUND])
    [only] = sre_agent.check(runner)
    assert not only.ok and "sre up" in only.detail
