"""송신 방화벽(ADR-016): Azure Firewall Basic, 허용 목록, catch-all, 진단, 경보."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

FW = "Microsoft.Network/azureFirewalls"
POLICY = "Microsoft.Network/firewallPolicies"
RCG = "Microsoft.Network/firewallPolicies/ruleCollectionGroups"
PIP = "Microsoft.Network/publicIPAddresses"
DIAG = "Microsoft.Insights/diagnosticSettings"
SQR = "Microsoft.Insights/scheduledQueryRules"
METRIC = "Microsoft.Insights/metricAlerts"

APPS, AGENTS = "192.168.4.0/24", "192.168.0.0/24"
HTTPS = [{"protocolType": "Https", "port": 443}]
# 공용 Blob은 PE로 가므로 막는다. 예외는 인프라 노드 에이전트가 쓰는 Microsoft 소유 계정(정확한 이름)뿐이다.
PLATFORM_BLOBS = {"maupdateaccount3.blob.core.windows.net", "gsm2451554233xt.blob.core.windows.net",
                  "gsm352849613xt.blob.core.windows.net",
                  # 2026-12-31 노드 교체 때 새 노드가 부른 플랫폼 계정. 관찰한 이름 그대로만 연다.
                  "umsawbmnfl5f5fmcghvn.blob.core.windows.net", "umsaml2mmglzwl4c0zk5.blob.core.windows.net",
                  "umsap1szlsbtpnmdglvb.blob.core.windows.net", "umsa5cdsdzhbw0301dqx.blob.core.windows.net",
                  "umsatnsqctcnlmtrf1jn.blob.core.windows.net", "umsaqttgkxpfsmkd5h4b.blob.core.windows.net"}
# 같은 노드 교체 때의 관리 디스크 Blob 엔드포인트. 와일드카드는 다른 테넌트의 디스크 업로드까지 연다.
PLATFORM_DISKS = {"md-hdd-wf0t5zdz1sqs.z38.blob.storage.azure.net", "md-hdd-cvb4nzw31hd2.z42.blob.storage.azure.net",
                  "md-hdd-gxwvttgb2bt4.z19.blob.storage.azure.net"}
# (컬렉션, 규칙) -> (원본, FQDN). 설계 문서 허용 목록 표와 같아야 한다. law-ingest는 워크스페이스 ID가 들어가 따로 본다.
ALLOW = {
    ("platform", "entra-identity"): ({APPS, AGENTS}, {"login.microsoftonline.com", "*.login.microsoftonline.com",
                                                      "*.login.microsoft.com", "*.identity.azure.net"}),
    # ACA 문서상 모든 시나리오 필수다. Agent Service 위임 서브넷도 MCR을 부른다(2027-01-02 alert-egress-denied).
    ("platform", "aca-platform"): ({APPS, AGENTS}, {"mcr.microsoft.com", "*.data.mcr.microsoft.com",
                                                    "packages.aks.azure.com", "acs-mirror.azureedge.net"}),
    # 2026-12-29 audit review: 인프라 노드의 플랫폼 진단·제어부 호출. 와일드카드 대신 관찰한 이름만 연다.
    ("platform", "aca-monitoring"): ({APPS}, {"koreacentral-shared.prod.warm.ingest.monitor.core.windows.net",
                                              "qos.prod.warm.ingest.monitor.core.windows.net",
                                              "gcs.prod.monitoring.core.windows.net", "dc.services.visualstudio.com",
                                              "koreacentral.ext.azurecontainerapps.dev",
                                              "shavamanifestazurecdnprod1.azureedge.net",
                                              "global.endpoint.security.microsoft.com",
                                              *PLATFORM_BLOBS, *PLATFORM_DISKS}),
    ("app", "app-insights"): ({APPS, AGENTS}, {"koreacentral-0.in.applicationinsights.azure.com",
                                               "koreacentral.livediagnostics.monitor.azure.com",
                                               "settings.sdk.monitor.azure.com"}),
    ("app", "arm"): ({APPS}, {"management.azure.com"}),
    ("app", "log-query"): ({APPS}, {"api.loganalytics.io"}),
    ("app", "sandbox-dataplane"): ({APPS}, {"management.koreacentral.azuredevcompute.io"}),
}
# 문서상 필수라 허용하는 와일드카드. 그 밖의 넓은 접미사 와일드카드는 PE로 가야 할 데이터 서비스까지 연다.
WILDCARD_EXCEPTIONS = {"*.identity.azure.net", "*.login.microsoftonline.com", "*.login.microsoft.com"}
BROAD_SUFFIXES = (".windows.net", ".azure.com", ".azure.net")


def _rcg(exp, name: str) -> dict:
    return exp.one(RCG, name)


def _rules(rcg: dict) -> dict[tuple[str, str], tuple[dict, dict]]:
    return {(c["name"], r["name"]): (c, r) for c in rcg["properties"]["ruleCollections"] for r in c["rules"]}


def _forbidden(fqdn: str) -> bool:
    if fqdn in WILDCARD_EXCEPTIONS:
        return False
    return fqdn == "*" or (fqdn.startswith("*") and fqdn.endswith(BROAD_SUFFIXES))


def test_firewall_basic_with_management_ip(closed):
    fw = closed.one(FW, "azfw-")
    props = fw["properties"]
    assert fw["name"] == "azfw-amatest"
    assert props["sku"] == {"name": "AZFW_VNet", "tier": "Basic"}
    assert props["ipConfigurations"][0]["properties"]["subnet"]["id"].endswith("/subnets/AzureFirewallSubnet")
    assert props["managementIpConfiguration"]["properties"]["subnet"]["id"].endswith(
        "/subnets/AzureFirewallManagementSubnet")
    assert props["firewallPolicy"]["id"].endswith("/firewallPolicies/afwp-amatest")
    policy = closed.one(POLICY, "afwp-")["properties"]
    assert policy["sku"] == {"tier": "Basic"} and policy["threatIntelMode"] == "Alert"
    pips = [p for p in closed.of_type(PIP) if p["name"].startswith("pip-azfw")]
    assert {p["name"] for p in pips} == {"pip-azfw-amatest", "pip-azfw-mgmt-amatest"}
    for pip in pips:
        assert pip["sku"]["name"] == "Standard" and pip["properties"]["publicIPAllocationMethod"] == "Static"


def test_allowlist_exact(variant):
    rcg = _rcg(variant, "rcg-allow")
    assert rcg["properties"]["priority"] == 200
    rules = _rules(rcg)
    assert set(rules) == set(ALLOW) | {("platform", "law-ingest")}
    for key, (collection, rule) in rules.items():
        assert collection["action"] == {"type": "Allow"}, key
        assert rule["ruleType"] == "ApplicationRule" and rule["protocols"] == HTTPS, key
        if key in ALLOW:
            sources, fqdns = ALLOW[key]
            assert (set(rule["sourceAddresses"]), set(rule["targetFqdns"])) == (sources, fqdns), key
    law = rules[("platform", "law-ingest")][1]
    assert law["sourceAddresses"] == [APPS]
    # 우리 워크스페이스 이름만 연다(와일드카드 없음).
    assert len(law["targetFqdns"]) == 2 and not any("*" in f for f in law["targetFqdns"])
    assert sorted(f.split(".", 1)[1] for f in law["targetFqdns"]) == ["ods.opinsights.azure.com",
                                                                     "oms.opinsights.azure.com"]


def test_allowlist_has_no_forbidden_wildcards(variant):
    fqdns = [f for _, rule in _rules(_rcg(variant, "rcg-allow")).values() for f in rule["targetFqdns"]]
    assert fqdns and [f for f in fqdns if _forbidden(f)] == []
    assert _forbidden("*") and _forbidden("*.blob.core.windows.net") and _forbidden("*.vault.azure.net")
    assert {f for f in fqdns if f.endswith(".blob.core.windows.net")} == PLATFORM_BLOBS
    assert _forbidden("*.blob.storage.azure.net")
    assert {f for f in fqdns if f.endswith(".blob.storage.azure.net")} == PLATFORM_DISKS


@pytest.mark.parametrize(("fixture", "action"), [("closed", "Allow"), ("opened", "Allow"), ("variant", "Deny")])
def test_catchall_action_follows_mode(fixture, action, request):
    # 증분 배포는 지우지 않으므로 그룹을 조건부로 빼지 않고 같은 리소스의 action만 바꾼다(Audit 허용 잔존 방지).
    rcg = _rcg(request.getfixturevalue(fixture), "rcg-catchall")
    assert rcg["properties"]["priority"] == 65000
    collections = {c["name"]: c for c in rcg["properties"]["ruleCollections"]}
    assert set(collections) == {"catchall-web", "catchall-net"}
    for collection in collections.values():
        assert collection["action"] == {"type": action}
        for rule in collection["rules"]:
            assert set(rule["sourceAddresses"]) == {APPS, AGENTS}
    [web] = collections["catchall-web"]["rules"]
    assert web["name"] == "any-web" and web["targetFqdns"] == ["*"]
    assert web["protocols"] == [{"protocolType": "Http", "port": 80}, {"protocolType": "Https", "port": 443}]


def _covers(ports: list[str], port: int) -> bool:
    for p in ports:
        if p == "*":
            return True
        low, _, high = p.partition("-")
        if int(low) <= port <= int(high or low):
            return True
    return False


def test_catchall_network_excludes_web_ports(closed):
    # 네트워크 규칙은 애플리케이션 규칙보다 먼저 처리된다. TCP 80·443을 여기서 열면 FQDN 판정과 로그가 사라진다.
    rules = {r["name"]: r for r in next(c for c in _rcg(closed, "rcg-catchall")["properties"]["ruleCollections"]
                                        if c["name"] == "catchall-net")["rules"]}
    assert set(rules) == {"any-non-web-tcp", "any-udp-icmp"}
    tcp = rules["any-non-web-tcp"]
    assert tcp["ipProtocols"] == ["TCP"] and tcp["destinationPorts"] == ["1-79", "81-442", "444-65535"]
    assert rules["any-udp-icmp"]["ipProtocols"] == ["UDP", "ICMP"]
    assert rules["any-udp-icmp"]["destinationPorts"] == ["*"]
    for rule in rules.values():
        assert rule["ruleType"] == "NetworkRule" and rule["destinationAddresses"] == ["*"]
        if "TCP" in rule["ipProtocols"]:
            assert not _covers(rule["destinationPorts"], 80) and not _covers(rule["destinationPorts"], 443)


def _compiled_module() -> list[dict]:
    bicep = shutil.which("bicep") or str(Path.home() / ".azure" / "bin" / "bicep.exe")
    module = Path(__file__).resolve().parents[2] / "infra" / "modules" / "egress-firewall.bicep"
    proc = subprocess.run([bicep, "build", str(module), "--stdout"], capture_output=True, text=True,
                          encoding="utf-8", check=True)
    resources = json.loads(proc.stdout)["resources"]
    return list(resources.values()) if isinstance(resources, dict) else resources


def test_policy_writes_are_serialized():
    # 같은 정책의 규칙 컬렉션 그룹 PUT이 겹치거나, 규칙 갱신 중에 방화벽을 갱신하면 충돌한다.
    # PSRule 펼치기에는 dependsOn이 남지 않으므로 컴파일된 ARM 템플릿을 확인한다.
    resources = _compiled_module()
    [catchall] = [r for r in resources if r["type"] == RCG and "rcg-catchall" in r["name"]]
    [fw] = [r for r in resources if r["type"] == FW]
    assert any(d == "rcgAllow" or "'rcg-allow'" in d for d in catchall.get("dependsOn", []))
    assert any(d == "rcgCatchall" or "'rcg-catchall'" in d for d in fw.get("dependsOn", []))


def test_firewall_diagnostics_dedicated(closed):
    [diag] = [d for d in closed.of_type(DIAG) if "azfw-" in d.get("scope", "") + "/" + d["name"]]
    props = diag["properties"]
    assert props["workspaceId"].endswith("/workspaces/log-amatest")
    assert props["logAnalyticsDestinationType"] == "Dedicated"
    assert {log["category"] for log in props["logs"] if log["enabled"]} == {
        "AZFWApplicationRule", "AZFWNetworkRule", "AZFWThreatIntel"}


@pytest.mark.parametrize(("fixture", "severity"), [("closed", 3), ("opened", 3), ("variant", 2)])
def test_denied_alert_severity(fixture, severity, request):
    # Audit의 예상된 발화가 SRE Agent 자동 조사(Sev0~2)를 깨우지 않게 한다.
    alert = request.getfixturevalue(fixture).one(SQR, "alert-egress-denied")
    props = alert["properties"]
    assert props["severity"] == severity
    assert (props["windowSize"], props["evaluationFrequency"], props["enabled"]) == ("PT15M", "PT15M", True)
    query = props["criteria"]["allOf"][0]["query"]
    for token in ("AZFWApplicationRule", "AZFWNetworkRule", "rcg-catchall", "Deny", "Fqdn", "SourceIp",
                  "RuleCollectionGroup"):
        assert token in query, token
    assert props["scopes"][0].endswith("/workspaces/log-amatest")
    assert props["actions"]["actionGroups"] == []  # 경보 이메일이 없으면 포털 경보만


def test_firewall_health_alert(closed):
    alert = closed.one(METRIC, "alert-egress-firewall-health")
    props = alert["properties"]
    assert alert["location"] == "global" and props["severity"] == 1
    assert props["scopes"][0].endswith("/azureFirewalls/azfw-amatest")
    [criterion] = props["criteria"]["allOf"]
    assert (criterion["metricName"], criterion["operator"], criterion["threshold"]) == ("FirewallHealth",
                                                                                        "LessThan", 90)
    assert props["actions"] == []


def test_egress_alerts_route_to_action_group(expand_azd):
    exp = expand_azd({"AZURE_ENV_NAME": "amatest", "OPS_ALERT_EMAIL": "ops@example.com"})
    [group] = exp.one(SQR, "alert-egress-denied")["properties"]["actions"]["actionGroups"]
    [action] = exp.one(METRIC, "alert-egress-firewall-health")["properties"]["actions"]
    assert group.endswith("/actionGroups/ag-ops") and action["actionGroupId"].endswith("/actionGroups/ag-ops")


def test_off_mode_has_no_firewall(expand_azd):
    exp = expand_azd({"AZURE_ENV_NAME": "amatest", "EGRESS_MODE": "off"})
    assert exp.of_type(FW) == [] and exp.of_type(POLICY) == [] and exp.of_type(RCG) == []
    assert [p for p in exp.of_type(PIP) if p["name"].startswith("pip-azfw")] == []
    assert [a for a in exp.of_type(SQR) + exp.of_type(METRIC) if a["name"].startswith("alert-egress")] == []
