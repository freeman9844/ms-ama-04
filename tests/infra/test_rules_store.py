"""규칙 저장소 IaC: WORM Blob 계정(strul*), 비공개 App Configuration(appcs-*), id-rules, job-rules."""
import json
import re

import pytest

from tests.infra.test_console import INFRA, _compile, _resources

ST = "Microsoft.Storage/storageAccounts"
APPCS = "Microsoft.AppConfiguration/configurationStores"
JOB = "Microsoft.App/jobs"
CA = "Microsoft.App/containerApps"
BLOB = "privatelink.blob.core.windows.net"
AZCONFIG = "privatelink.azconfig.io"
ROLE_BLOB_READER = "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1"
ROLE_BLOB_CONTRIBUTOR = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
ROLE_APPCONFIG_READER = "516239f1-63e1-4d78-a4de-a74fb236a071"
ROLE_APPCONFIG_OWNER = "5ae67dd6-50cb-40e7-96ff-dc2bfa4b606b"
RULES_ENV = {"RULES_APPCONFIG_ENDPOINT", "RULES_BLOB_CONTAINER_URL"}


def _env(exp, type_: str, name: str) -> dict[str, str]:
    container = exp.one(type_, name)["properties"]["template"]["containers"][0]
    return {e["name"]: e.get("value") for e in container.get("env", [])}


def _module(name: str) -> dict:
    [m] = [m for m in _resources(_compile(INFRA / "resources.bicep")) if m.get("name") == name]
    return m


def test_rules_container_has_unlocked_worm(closed):
    containers = [c["name"] for c in closed.of_type(f"{ST}/blobServices/containers") if c["name"].startswith("strul")]
    assert [c.split("/")[-1] for c in containers] == ["rulesets"]
    [pol] = [p for p in closed.of_type(f"{ST}/blobServices/containers/immutabilityPolicies")
             if p["name"].startswith("strul")]
    assert pol["name"].endswith("/rulesets/default")
    assert pol["properties"]["immutabilityPeriodSinceCreationInDays"] == 1825
    assert pol["properties"]["allowProtectedAppendWrites"] is False
    # 잠금(lock)은 템플릿이 하지 않습니다. 잠그면 teardown이 정책을 지울 수 없습니다.
    assert "state" not in pol["properties"]


def _rules_policies(exp) -> list[dict]:
    return [p for p in exp.of_type(f"{ST}/blobServices/containers/immutabilityPolicies") if p["name"].startswith("strul")]


def test_locked_worm_policy_is_left_alone(variant, expand_azd):
    # 잠긴 정책은 ARM PUT으로 바꿀 수 없으므로, 잠근 뒤(RULES_WORM_LOCKED=true)에는 정책을 배포하지 않고 컨테이너만 둡니다.
    assert variant.root_parameters()["rulesWormLocked"] is True
    assert _rules_policies(variant) == []
    containers = [c["name"] for c in variant.of_type(f"{ST}/blobServices/containers") if c["name"].startswith("strul")]
    assert [c.split("/")[-1] for c in containers] == ["rulesets"]
    locked = expand_azd({"AZURE_ENV_NAME": "amatest", "OPERATOR_IP": "closed", "RULES_WORM_LOCKED": "true"})
    assert locked.root_parameters()["rulesWormLocked"] is True
    assert _rules_policies(locked) == []


def test_rules_storage_is_private_keyless(closed):
    props = closed.one(ST, "strul")["properties"]
    assert props["allowSharedKeyAccess"] is False and props["publicNetworkAccess"] == "Disabled"
    assert closed.private_endpoints("strul") == {"blob": {BLOB}}


def test_appconfig_is_private_entra_only(closed):
    store = closed.one(APPCS, "appcs-")
    assert store["sku"]["name"] == "developer"
    assert store["properties"]["disableLocalAuth"] is True
    assert store["properties"]["publicNetworkAccess"] == "Disabled"
    # Developer 등급은 soft delete가 없어 purge 보호를 설정하지 않습니다.
    assert "enablePurgeProtection" not in store["properties"]
    assert "softDeleteRetentionInDays" not in store["properties"]
    assert closed.private_endpoints("appcs-") == {"configurationStores": {AZCONFIG}}
    zones = {z["name"] for z in closed.of_type("Microsoft.Network/privateDnsZones")}
    assert AZCONFIG in zones


def test_rules_roles_are_least_privilege(closed):
    # 읽기(Blob Reader + App Configuration Data Reader): 정책(id-apps)·콘솔·평가. 쓰기(Contributor·Owner): id-rules만.
    pattern = r"outputs\.(\w+)PrincipalId\.value.{0,80}?role'\)\.(\w+)"
    storage = re.findall(pattern, json.dumps(_module("storage-rules")["properties"]["parameters"]))
    assert sorted(storage) == [("apps", "blobReader"), ("console", "blobReader"), ("eval", "blobReader"),
                               ("rules", "blobContributor")]
    params = _module("appconfig")["properties"]["parameters"]
    who = r"outputs\.(\w+)PrincipalId\.value"
    assert re.findall(who, json.dumps(params["readerPrincipalIds"])) == ["apps", "console", "eval"]
    assert re.findall(who, json.dumps(params["ownerPrincipalIds"])) == ["rules"]
    assert closed.roles_on("strul") == {ROLE_BLOB_READER, ROLE_BLOB_CONTRIBUTOR}
    assert closed.roles_on("appcs-") == {ROLE_APPCONFIG_READER, ROLE_APPCONFIG_OWNER}


def test_rules_identity_grants(closed):
    grants: dict[str, set[str]] = {}
    for module in _resources(_compile(INFRA / "resources.bicep")):
        text = json.dumps(module.get("properties", {}).get("parameters", {}))
        found = re.findall(r"rulesPrincipalId\.value.{0,80}?(?:role'\)\.(\w+)|roleDefinitionGuid', '([0-9a-f-]+)')", text)
        if found:
            grants[module["name"]] = {a or b for a, b in found}
    # App Configuration Owner는 appconfig 모듈 안에서 줍니다(위 테스트).
    assert grants == {"storage-rules": {"blobContributor"}, "acr": {"acrPull"}, "monitoring": {"metricsPublisher"},
                      # 정책 해설 색인(tests/infra/test_manual_search.py)
                      "search": {"searchIndexContributor", "searchServiceContributor"},
                      "foundry-account": {"openAiUser"}}
    names = {r["name"] for r in closed.of_type("Microsoft.ManagedIdentity/userAssignedIdentities")}
    assert "id-rules-amatest" in names


def test_rules_env_only_when_enabled(closed, variant):
    # 둘 중 하나만 있으면 store_from_env가 시작을 거부하므로, 둘 다 있거나 둘 다 없어야 합니다.
    consumers = [(CA, "ca-policy"), (CA, "ca-console"), (JOB, "job-eval")]
    for type_, name in consumers:
        assert RULES_ENV.isdisjoint(_env(closed, type_, name)), name
    account = variant.one(ST, "strul")["name"]
    store = variant.one(APPCS, "appcs-")["name"]
    for type_, name in consumers:
        env = _env(variant, type_, name)
        assert env["RULES_BLOB_CONTAINER_URL"] == f"https://{account}.blob.core.windows.net/rulesets", name
        assert env["RULES_APPCONFIG_ENDPOINT"] == f"https://{store}.azconfig.io", name


def test_rules_job_runs_status_by_default(closed, variant):
    job = closed.one(JOB, "job-rules")
    assert job["properties"]["configuration"]["triggerType"] == "Manual"
    assert list(job["identity"]["userAssignedIdentities"])[0].endswith("/id-rules-amatest")
    env = _env(closed, JOB, "job-rules")
    assert env["OPS_TASK"] == "rules-status"
    assert RULES_ENV <= env.keys() and "AZURE_CLIENT_ID" in env
    assert env["RULES_SOURCE_IMAGE"] == ""
    # 규칙 저장소를 꺼도 job-rules는 있으며, 게시 경로는 같은 eval 이미지의 opsjob입니다.
    container = variant.one(JOB, "job-rules")["properties"]["template"]["containers"][0]
    assert container["image"] == "acramatest.azurecr.io/eval:v1"
    assert container["command"] == ["/opt/venv/bin/python", "-m", "opsjob"]
    assert _env(variant, JOB, "job-rules")["RULES_SOURCE_IMAGE"] == "acramatest.azurecr.io/eval:v1"


def _smoke_config(exp) -> dict:
    return json.loads(_env(exp, JOB, "job-smoke")["SMOKE_CONFIG"])


def test_smoke_checks_rules_source_and_private_hosts(closed, variant):
    assert _smoke_config(closed)["rules_source"] == "bundled"
    assert _smoke_config(variant)["rules_source"] == "azure"
    hosts = _smoke_config(closed)["private_hosts"]
    account = closed.one(ST, "strul")["name"]
    store = closed.one(APPCS, "appcs-")["name"]
    assert f"{account}.blob.core.windows.net" in hosts and f"{store}.azconfig.io" in hosts


@pytest.mark.parametrize("output", ["RULES_STORE_NAME", "APPCONFIG_NAME", "APPCONFIG_ENDPOINT", "RULES_JOB_NAME"])
def test_rules_outputs_exposed_to_azd(output):
    assert output in _compile(INFRA / "main.bicep")["outputs"]
