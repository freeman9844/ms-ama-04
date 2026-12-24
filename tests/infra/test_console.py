"""심사역 콘솔(P4b) IaC: 내부 환경 Container App(App Gateway WAF 뒤), Easy Auth, Graph 앱 등록, 최소 권한."""
import json
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest

INFRA = Path(__file__).resolve().parents[2] / "infra"
CA = "Microsoft.App/containerApps"
COSMOS_READER = "00000000-0000-0000-0000-000000000001"
BICEP = shutil.which("bicep") or str(Path.home() / ".azure" / "bin" / "bicep.exe")


def _deployment(exp, name: str) -> dict:
    [d] = [r for r in exp.raw if r["type"] == "Microsoft.Resources/deployments" and r["name"] == name]
    return {k: v["value"] for k, v in d["properties"]["parameters"].items()}


def _compile(path: Path) -> dict:
    proc = subprocess.run([BICEP, "build", str(path), "--stdout"], capture_output=True, text=True,
                          encoding="utf-8", check=True)
    return json.loads(proc.stdout)


def _resources(template: dict) -> list[dict]:
    res = template["resources"]
    return list(res.values()) if isinstance(res, dict) else res


WORKER_IDENTITIES = ["wkJourney", "wkAssemble", "wkAssess", "wkConsent", "wkMonitoring", "wake"]
_WORKER_MAP = re.compile(r"map\(createArray\((.*?)\), lambda\('p', createObject\(.*?"
                         r"lambdaVariables\('p'\), 'roleId', variables\('role'\)\.(\w+)")


def _fold_workers(text: str) -> str:
    """역할별 워커 ID 6개에 같은 권한을 주는 map(...)을 `workers` 주체 하나로 접습니다."""
    def fold(m: re.Match) -> str:
        assert re.findall(r"outputs\.(\w+)PrincipalId\.value", m[1]) == WORKER_IDENTITIES
        return f"outputs.workersPrincipalId.value, 'roleId', variables('role').{m[2]}"
    return _WORKER_MAP.sub(fold, text)


def test_console_runs_in_internal_environment_with_own_identity(closed):
    app = closed.one(CA, "ca-console")
    assert app["properties"]["environmentId"].endswith("/managedEnvironments/cae-int-amatest")
    assert list(app["identity"]["userAssignedIdentities"]) == [
        next(i["id"] for i in closed.of_type("Microsoft.ManagedIdentity/userAssignedIdentities")
             if i["name"] == "id-console-amatest")]
    ingress = app["properties"]["configuration"]["ingress"]
    assert ingress["external"] is True and ingress["targetPort"] == 8000
    assert ingress["allowInsecure"] is False
    env = {e["name"] for e in app["properties"]["template"]["containers"][0]["env"]}
    assert env == {"AZURE_CLIENT_ID", "COSMOS_ENDPOINT", "COSMOS_DATABASE", "DATA_BLOB_ENDPOINT",
                   "SERVICEBUS_FQDN", "SERVICEBUS_ENABLED", "KEYVAULT_URI",  # 가명 키는 Key Vault에서만 읽습니다.
                   "AI_PROJECT_ENDPOINT", "AI_GATEWAY", "AI_GATEWAY_URL", "CHAT_MODEL", "USD_ORIGINATION_ENABLED",
                   "APPLICATIONINSIGHTS_CONNECTION_STRING", "OTEL_SERVICE_NAME", "OTEL_PYTHON_FASTAPI_EXCLUDED_URLS",
                   "MONITOR_WORKSPACE_ID", "MONITOR_SCOPE", "MONITOR_APPI_ID", "MONITOR_WORKBOOK_ID",
                   "MONITOR_APIM_ID",
                   # 규정 해설 검색(ADR-015)
                   "MANUAL_SEARCH_ENDPOINT", "MANUAL_INDEX", "MANUAL_MANIFEST_CONTAINER_URL", "EMBEDDING_DEPLOYMENT",
                   "EMBEDDING_ENDPOINT"}
    values = {e["name"]: e.get("value") for e in app["properties"]["template"]["containers"][0]["env"]}
    assert values["USD_ORIGINATION_ENABLED"] == "false"
    assert values["CHAT_MODEL"] == "gpt-6-luna" and values["AI_GATEWAY"] == "apim"
    assert re.fullmatch(r"https://ais-[0-9a-z]+\.services\.ai\.azure\.com/api/projects/[0-9a-z-]+",
                        values["AI_PROJECT_ENDPOINT"])
    assert values["SERVICEBUS_ENABLED"] == "true"
    assert re.fullmatch(r"sb-[0-9a-z]{13}\.servicebus\.windows\.net", values["SERVICEBUS_FQDN"])


def test_console_has_no_ingress_ip_rules_behind_gateway(closed, opened):
    # 콘솔은 내부 환경이라 VNet 밖에서 닿지 않습니다. 운영자 IP 제한은 App Gateway WAF 사용자 지정 규칙이 맡습니다.
    for exp in (closed, opened):
        ingress = exp.one(CA, "ca-console")["properties"]["configuration"]["ingress"]
        assert ingress.get("ipSecurityRestrictions") in (None, [])


def test_vnet_only_apps_have_no_ip_rules_or_auth(closed):
    for name in ("ca-policy", "ca-mockapi"):
        ingress = closed.one(CA, name)["properties"]["configuration"]["ingress"]
        assert ingress.get("ipSecurityRestrictions") in (None, []), name
    assert not [r for r in closed.of_type(f"{CA}/authConfigs") if not r["name"].startswith("ca-console")]


def test_console_image_param(closed, variant):
    assert _deployment(closed, "ca-console")["image"] == ""
    assert _deployment(variant, "ca-console")["image"] == "acramatest.azurecr.io/console:v1"


def test_console_auth_registration_wiring(closed):
    params = _deployment(closed, "console-auth")
    # 로그인 콜백은 App Gateway 공개 이름으로 돌아옵니다(내부 환경 도메인은 브라우저에서 안 풀림).
    assert re.fullmatch(r"https://amatest-[0-9a-z]{13}\.koreacentral\.cloudapp\.azure\.com/\.auth/login/aad/callback",
                        params["redirectUri"])
    assert params["operatorPrincipalId"] == "11111111-1111-1111-1111-111111111111"


def test_console_easy_auth_requires_entra_login(console_app):
    [auth] = console_app.of_type(f"{CA}/authConfigs")
    props = auth["properties"]
    assert props["platform"]["enabled"] is True
    assert props["globalValidation"] == {"unauthenticatedClientAction": "RedirectToLoginPage",
                                         "redirectToProvider": "azureactivedirectory"}
    aad = props["identityProviders"]["azureActiveDirectory"]
    assert aad["registration"]["clientId"] == "22222222-2222-2222-2222-222222222222"
    assert aad["registration"]["openIdIssuer"].startswith("https://login.microsoftonline.com/")
    assert aad["registration"]["openIdIssuer"].endswith("/v2.0")
    assert "clientSecretSettingName" not in aad["registration"]  # ID 토큰만(비밀 없음)
    assert aad["validation"]["allowedAudiences"] == ["22222222-2222-2222-2222-222222222222"]
    # App Gateway가 원래 호스트를 X-Original-Host로 넘기므로 Easy Auth가 리디렉션 URL을 게이트웨이 이름으로 만듭니다.
    assert props["httpSettings"]["forwardProxy"] == {"convention": "Custom",
                                                     "customHostHeaderName": "X-Original-Host",
                                                     "customProtoHeaderName": "X-Forwarded-Proto"}


def test_console_app_registration_defines_roles_and_requires_assignment():
    template = _compile(INFRA / "modules" / "console-auth.bicep")
    by_type = {r["type"]: r for r in _resources(template)}
    app = by_type["Microsoft.Graph/applications@v1.0"]
    assert app["properties"]["signInAudience"] == "AzureADMyOrg"
    [roles] = [c for c in app["properties"]["copy"] if c["name"] == "appRoles"]
    assert roles["input"]["allowedMemberTypes"] == ["User"]
    assert {r["value"] for r in template["variables"]["roles"]} == {"CreditOfficer", "CreditManager", "Auditor"}
    web = app["properties"]["web"]
    assert web["implicitGrantSettings"] == {"enableIdTokenIssuance": True, "enableAccessTokenIssuance": False}
    assert web["redirectUris"] == ["[parameters('redirectUri')]"]
    sp = by_type["Microsoft.Graph/servicePrincipals@v1.0"]
    assert sp["properties"]["appRoleAssignmentRequired"] is True
    assert "Microsoft.Graph/appRoleAssignedTo@v1.0" in by_type


# 콘솔 ID는 읽기 + 결정·명령 보내기 + 심사역 채팅 에이전트 호출만 합니다. Cosmos 쓰기는 consent_commands(inbox) 하나뿐입니다.
EXPECTED_CONSOLE_GRANTS = {
    "foundry-account": {"foundryUser", "openAiUser"},
    "keyvault": {"kvValueReader"},
    "storage-data": {"blobReader"},
    "servicebus": {"sbSender"},
    "acr": {"acrPull"},
    "cosmos": {COSMOS_READER, "00000000-0000-0000-0000-000000000002"},  # 쓰기는 container:consent_commands 범위
    "monitoring": {"metricsPublisher"},  # OTel 내보내기(App Insights 로컬 인증 끔)
    "console-rg-roles": {"monitoringReader"},  # 시스템 상태 화면: 로그 쿼리·Resource Health 읽기
    "storage-rules": {"blobReader"},  # 규칙 원문 읽기. App Configuration Data Reader는 appconfig 모듈이 줍니다(test_rules_store).
    "search": {"searchIndexReader"},  # 규정 해설 검색 읽기 전용(ADR-015)
}


def test_console_identity_grants_are_least_privilege(closed):
    grants: dict[str, set[str]] = {}
    for module in _resources(_compile(INFRA / "resources.bicep")):
        text = json.dumps(module.get("properties", {}).get("parameters", {}))
        found = re.findall(r"consolePrincipalId\.value.{0,80}?(?:role'\)\.(\w+)|roleDefinitionGuid', '([0-9a-f-]+)')",
                           text)
        if found:
            grants[module["name"]] = {a or b for a, b in found}
    assert grants == EXPECTED_CONSOLE_GRANTS
    # 계정 범위가 아니라 lending DB 범위의 읽기 전용입니다(smoke는 계정 범위).
    assert any(a["properties"]["roleDefinitionId"].endswith(COSMOS_READER)
               and a["properties"]["scope"].endswith("/dbs/lending")
               for a in closed.of_type("Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments"))


MONITORING_READER = "43d0d8ad-25c7-4714-9337-8ba259a9fe05"


def test_console_reads_monitoring_at_resource_group_scope(closed):
    ras = [r for r in closed.of_type("Microsoft.Authorization/roleAssignments")
           if r["properties"]["roleDefinitionId"].endswith(MONITORING_READER)]
    assert len(ras) == 1
    # 펼친 템플릿에서 역할 부여의 범위는 최상위 scope 키에 있습니다(properties 아님).
    assert re.fullmatch(r"/subscriptions/[^/]+/resourceGroups/[^/]+", ras[0]["scope"])
    env = {e["name"]: e.get("value") for e in closed.one(CA, "ca-console")["properties"]["template"]["containers"][0]["env"]}
    assert re.fullmatch(r"/subscriptions/[^/]+/resourceGroups/[^/]+", env["MONITOR_SCOPE"])


@pytest.mark.parametrize("output", ["CONSOLE_URL", "CONSOLE_CLIENT_ID", "CONSOLE_APP_NAME"])
def test_console_outputs_exposed_to_azd(output):
    assert output in _compile(INFRA / "main.bicep")["outputs"]


def test_console_url_is_gateway_name():
    url = _compile(INFRA / "resources.bicep")["outputs"]["CONSOLE_URL"]["value"]
    assert "appGwFqdn" in url


def test_console_easy_auth_can_be_switched_off_for_demo(console_app_noauth, expand_azd):
    # 증분 배포는 리소스를 지우지 않으므로 authConfigs를 남기고 platform만 끕니다.
    [auth] = console_app_noauth.of_type(f"{CA}/authConfigs")
    assert auth["properties"]["platform"]["enabled"] is False
    demo = expand_azd({"CONSOLE_AUTH_ENABLED": "false", "OPERATOR_IP": "closed",
                       "CONSOLE_DEMO_PASSWORD": secrets.token_hex(8)})
    assert _deployment(demo, "ca-console")["authEnabled"] is False
    env = {e["name"]: e.get("value") for e in demo.one(CA, "ca-console")["properties"]["template"]["containers"][0]["env"]}
    assert env["CONSOLE_AUTH_MODE"] == "demo"
    assert env["CONSOLE_DEMO_LOGIN"] == "true"
    default = expand_azd({"OPERATOR_IP": "closed"})
    assert _deployment(default, "ca-console")["authEnabled"] is True
    default_env = {e["name"] for e in default.one(CA, "ca-console")["properties"]["template"]["containers"][0]["env"]}
    assert "CONSOLE_DEMO_LOGIN" not in default_env


def test_console_demo_role_reaches_the_container(expand_azd):
    # README의 CONSOLE_DEMO_ROLE(예: Auditor 데모)이 실제 컨테이너까지 가야 합니다. 안 가면 앱은 CreditOfficer로 동작합니다.
    demo = expand_azd({"CONSOLE_AUTH_ENABLED": "false", "CONSOLE_DEMO_ROLE": "Auditor", "OPERATOR_IP": "closed",
                       "USD_ORIGINATION_ENABLED": "true", "CONSOLE_DEMO_PASSWORD": secrets.token_hex(8)})
    env = {e["name"]: e.get("value") for e in demo.one(CA, "ca-console")["properties"]["template"]["containers"][0]["env"]}
    assert env["CONSOLE_AUTH_MODE"] == "demo" and env["CONSOLE_DEMO_ROLE"] == "Auditor"
    assert env["USD_ORIGINATION_ENABLED"] == "true"


def test_console_demo_password_is_container_secret(expand_azd):
    # WAF IP 규칙을 끈 테스트 기간에는 데모 비밀번호가 콘솔 진입을 막습니다. 값은 비밀로만 전달합니다.
    pw = secrets.token_hex(8)
    demo = expand_azd({"CONSOLE_AUTH_ENABLED": "false", "OPERATOR_IP": "closed", "CONSOLE_DEMO_PASSWORD": pw})
    props = demo.one(CA, "ca-console")["properties"]
    assert [s["name"] for s in props["configuration"]["secrets"]] == ["console-demo-password"]
    env = {e["name"]: e for e in props["template"]["containers"][0]["env"]}
    assert env["CONSOLE_DEMO_PASSWORD"] == {"name": "CONSOLE_DEMO_PASSWORD", "secretRef": "console-demo-password"}
    other = expand_azd({"CONSOLE_DEMO_PASSWORD": pw, "OPERATOR_IP": "closed"}).one(CA, "ca-console")["properties"]
    assert "CONSOLE_DEMO_PASSWORD" not in {e["name"] for e in other["template"]["containers"][0]["env"]}


def test_demo_mode_without_password_is_rejected_at_deploy(expand_azd_raw):
    # 데모 로그인(Easy Auth 끔)을 비밀번호 없이 배포하면 아무나 들어오므로 배포 자체를 막습니다.
    proc = expand_azd_raw({"CONSOLE_AUTH_ENABLED": "false", "OPERATOR_IP": "closed", "CONSOLE_DEMO_PASSWORD": ""})
    assert proc.returncode != 0 and "CONSOLE_DEMO_PASSWORD" in proc.stdout + proc.stderr
