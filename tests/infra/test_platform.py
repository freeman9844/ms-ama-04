import json
import re

from tests.infra.test_console import INFRA, WORKER_IDENTITIES, _compile, _resources

KV = "Microsoft.KeyVault/vaults"
ROLE_KV_VALUE_READER = "4633458b-17de-408a-b874-0445c86b69e6"
ROLE_KV_VALUE_ADMIN = "b86a8fe4-44ce-4948-aee5-eccb2c155cd7"
ROLE_KV_READER = "21090545-7ca7-4776-b22c-e363652d74d2"
ROLE_METRICS_PUBLISHER = "3913510d-42f4-4e42-8a64-420c390055eb"
OPERATOR = "11111111-1111-1111-1111-111111111111"


def test_key_vault_is_rbac_only_with_private_endpoint(closed):
    props = closed.one(KV, "kv")["properties"]
    assert props["enableRbacAuthorization"] is True
    assert props["networkAcls"]["bypass"] == "AzureServices"
    assert props["publicNetworkAccess"] == "Disabled"
    assert closed.private_endpoints("kv") == {"vault": {"privatelink.vaultcore.azure.net"}}


def test_key_vault_roles_for_identities_and_operator(closed):
    # 비밀 값 읽기(Secrets User)는 볼트 범위가 아니라 비밀 범위에만 있습니다(아래 최소 권한 테스트).
    assert closed.roles_on("kv") == {ROLE_KV_VALUE_ADMIN, ROLE_KV_READER}
    operator = [r for r in closed.role_assignments_on("kv") if r["properties"]["principalId"] == OPERATOR]
    assert [r["properties"]["principalType"] for r in operator] == ["User"]


def test_key_vault_value_access_is_least_privilege(closed, opened):
    # 볼트 범위에는 비밀 값 읽기가 없고, smoke만 목록(메타데이터)을 받습니다.
    # 가명 키는 매트릭스의 pseudonymKey 워커 역할·콘솔이, TLS 인증서는 App Gateway가 그 비밀 범위로만 읽습니다.
    # apps(mockapi·policy)는 없습니다.
    [kv] = [m for m in _resources(_compile(INFRA / "resources.bicep")) if m.get("name") == "keyvault"]
    pattern = r"outputs\.(\w+)PrincipalId\.value.{0,80}?role'\)\.(\w+)"
    vault = re.findall(pattern, json.dumps(kv["properties"]["parameters"]["roleAssignments"]))
    assert sorted(vault) == [("smoke", "kvReader")]
    secret = json.dumps(kv["properties"]["parameters"]["secretRoleAssignments"])
    assert "variables('workerDataGrants')" in secret and ".value.pseudonymKey" in secret
    assert [(who, r) for who, r in re.findall(pattern, secret) if who not in WORKER_IDENTITIES] == [
        ("console", "kvValueReader"), ("appgw", "kvValueReader")]
    # 펼치기는 관리 ID principalId를 모두 같은 자리표시 값으로 채워 두 할당이 하나로 합쳐지므로 범위·역할만 봅니다.
    scoped = [r for r in closed.of_type("Microsoft.Authorization/roleAssignments")
              if r.get("scope", "").endswith("/secrets/pseudonym-key")]
    assert scoped and {r["properties"]["roleDefinitionId"].rsplit("/", 1)[-1] for r in scoped} == {ROLE_KV_VALUE_READER}
    # 인증서 비밀 ID가 비어 있는 첫 provision에는 인증서 비밀 범위 할당이 없고, ID가 있으면 그 비밀에만 줍니다.
    def cert_scoped(exp):
        return [r for r in exp.of_type("Microsoft.Authorization/roleAssignments")
                if r.get("scope", "").endswith("/secrets/appgw-console")]
    assert cert_scoped(closed) == []
    assert {r["properties"]["roleDefinitionId"].rsplit("/", 1)[-1] for r in cert_scoped(opened)} == {ROLE_KV_VALUE_READER}


def test_no_operator_roles_without_operator_principal(variant):
    assert variant.roles_on("kv") == {ROLE_KV_READER}


def test_app_insights_is_workspace_based_and_entra_only(closed):
    appi = closed.one("Microsoft.Insights/components", "appi-")
    assert appi["properties"]["DisableLocalAuth"] is True
    assert appi["properties"]["WorkspaceResourceId"].endswith("/workspaces/log-amatest")
    assert closed.roles_on("appi-") == {ROLE_METRICS_PUBLISHER}


def test_log_analytics_has_daily_cap(closed):
    law = closed.one("Microsoft.OperationalInsights/workspaces", "log-")
    assert law["properties"]["workspaceCapping"] == {"dailyQuotaGb": 2}


def test_workload_user_assigned_identities(closed):
    names = {r["name"] for r in closed.of_type("Microsoft.ManagedIdentity/userAssignedIdentities")}
    assert names == {"id-wk-journey-amatest", "id-wk-assemble-amatest", "id-wk-assess-amatest",
                     "id-wk-consent-amatest", "id-wk-monitoring-amatest", "id-wake-amatest",
                     "id-apps-amatest", "id-smoke-amatest", "id-console-amatest", "id-eval-amatest",
                     "id-ops-amatest", "id-rules-amatest", "id-appgw-amatest", "id-mockapi-amatest", "id-keda-amatest"}
