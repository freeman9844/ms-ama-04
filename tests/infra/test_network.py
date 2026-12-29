import pytest

STORAGE_SUFFIX = "core.windows.net"
EXPECTED_ZONES = {
    "privatelink.services.ai.azure.com",
    "privatelink.openai.azure.com",
    "privatelink.cognitiveservices.azure.com",
    "privatelink.search.windows.net",
    f"privatelink.blob.{STORAGE_SUFFIX}",
    "privatelink.documents.azure.com",
    "privatelink.vaultcore.azure.net",
    "privatelink.servicebus.windows.net",
    "privatelink.azurecr.io",
    "privatelink.azconfig.io",
}
# 태그를 받지 않는 확장 리소스 유형
UNTAGGED = {"Microsoft.Authorization/roleAssignments", "Microsoft.Insights/diagnosticSettings"}
# 송신 방화벽 서브넷(ADR-016). Azure가 이름과 크기(/26)를 정하고 NSG를 붙일 수 없다.
FIREWALL_SUBNETS = {"AzureFirewallSubnet": "192.168.8.0/26", "AzureFirewallManagementSubnet": "192.168.8.64/26"}
# 송신을 방화벽으로 보내는 서브넷. PE·APIM·App Gateway 경로는 바꾸지 않는다.
ROUTED = {"snet-apps-int", "snet-agents"}


def _subnets(exp):
    vnet = exp.one("Microsoft.Network/virtualNetworks")
    return {s["name"]: s["properties"] for s in vnet["properties"]["subnets"]}


def test_vnet_uses_class_c_private_range(closed):
    vnet = closed.one("Microsoft.Network/virtualNetworks")
    assert vnet["properties"]["addressSpace"]["addressPrefixes"] == ["192.168.0.0/16"]


def test_subnets_and_delegations(closed):
    subnets = _subnets(closed)
    # 옛 Functions 서브넷(snet-functions, 192.168.2.0/26)은 2026-12-20에 뺐습니다.
    assert set(subnets) == {"snet-agents", "snet-pe", "snet-apps-int", "snet-appgw", "snet-apim", *FIREWALL_SUBNETS}
    for name in ("snet-agents", "snet-apps-int"):
        services = [d["properties"]["serviceName"] for d in subnets[name]["delegations"]]
        assert services == ["Microsoft.App/environments"], name
    assert subnets["snet-pe"]["delegations"] == []
    # App Gateway 네트워크 격리 기능이 켜진 구독은 게이트웨이 서브넷 위임이 필수입니다. NSG는 테넌트 정책이 붙이는 기본 거부 NSG 대신 nsg-appgw를 직접 둡니다.
    appgw_services = [d["properties"]["serviceName"] for d in subnets["snet-appgw"]["delegations"]]
    assert appgw_services == ["Microsoft.Network/applicationGateways"]
    assert "nsg-appgw" in subnets["snet-appgw"]["networkSecurityGroup"]["id"]
    assert "nsg-apim" in subnets["snet-apim"]["networkSecurityGroup"]["id"]
    assert subnets["snet-agents"]["addressPrefix"] == "192.168.0.0/24"
    assert subnets["snet-apps-int"]["addressPrefix"] == "192.168.4.0/24"
    assert subnets["snet-appgw"]["addressPrefix"] == "192.168.7.0/24"


def test_every_subnet_has_owned_nsg(closed):
    # 정책이 붙이는 NSG에 맡기면 프로비저닝마다 연결이 풀려 "NSG 없는 서브넷" 경고가 뜹니다. 모두 직접 소유합니다.
    subnets = _subnets(closed)
    expected = {"snet-agents": "nsg-agents", "snet-pe": "nsg-pe",
                "snet-apps-int": "nsg-apps-int", "snet-appgw": "nsg-appgw", "snet-apim": "nsg-apim"}
    for subnet, nsg in expected.items():
        assert subnets[subnet]["networkSecurityGroup"]["id"].endswith(f"/networkSecurityGroups/{nsg}"), subnet
    assert set(subnets) - set(expected) == set(FIREWALL_SUBNETS)
    # 내부 서브넷 NSG는 Azure 기본 규칙(VNet·LB 인바운드 허용, 인터넷 인바운드 거부)만 씁니다.
    for name in ("nsg-agents", "nsg-pe", "nsg-apps-int"):
        assert closed.one("Microsoft.Network/networkSecurityGroups", name)["properties"]["securityRules"] == [], name


def test_firewall_subnets(closed):
    subnets = _subnets(closed)
    for name, prefix in FIREWALL_SUBNETS.items():
        assert subnets[name]["addressPrefix"] == prefix
        assert "networkSecurityGroup" not in subnets[name], name
        assert subnets[name]["delegations"] == [], name


def test_route_table_default_route(closed):
    rt = closed.one("Microsoft.Network/routeTables", "rt-egress")
    assert rt["properties"]["disableBgpRoutePropagation"] is True
    routes = [r["properties"] for r in rt["properties"]["routes"]]
    assert routes == [{"addressPrefix": "0.0.0.0/0", "nextHopType": "VirtualAppliance",
                       "nextHopIpAddress": "192.168.8.4"},
                      # ACA 예약 대역(100.100.x)은 방화벽을 지나도 갈 곳이 없다. 방화벽 전처럼 버려 Deny 경보 소음을 막는다.
                      {"addressPrefix": "100.64.0.0/10", "nextHopType": "None"}]


def test_standby_attaches_no_route(closed):
    # 기본(standby)은 방화벽만 만들고 경로는 붙이지 않는다. 방화벽 생성 전에 송신이 끊기지 않게 하려는 것이다.
    assert [n for n, p in _subnets(closed).items() if "routeTable" in p] == []


@pytest.mark.parametrize("fixture", ["opened", "variant"])  # audit, enforced
def test_route_table_only_on_two_subnets(fixture, request):
    subnets = _subnets(request.getfixturevalue(fixture))
    routed = {n for n, p in subnets.items() if "routeTable" in p}
    assert routed == ROUTED
    for name in ROUTED:
        assert subnets[name]["routeTable"]["id"].endswith("/routeTables/rt-egress"), name


def test_appgw_nsg_allows_web_and_platform(closed):
    nsg = closed.one("Microsoft.Network/networkSecurityGroups", "nsg-appgw")
    rules = {r["name"]: r["properties"] for r in nsg["properties"]["securityRules"]}
    assert set(rules) == {"allow-gateway-manager", "allow-azure-lb", "allow-internet-web"}
    gm = rules["allow-gateway-manager"]
    assert (gm["sourceAddressPrefix"], gm["destinationPortRange"], gm["priority"]) == ("GatewayManager", "65200-65535", 100)
    lb = rules["allow-azure-lb"]
    assert (lb["sourceAddressPrefix"], lb["destinationPortRange"], lb["protocol"]) == ("AzureLoadBalancer", "*", "*")
    web = rules["allow-internet-web"]
    assert web["sourceAddressPrefix"] == "Internet"
    assert web["destinationPortRanges"] == ["80", "443"]
    assert all(r["direction"] == "Inbound" and r["access"] == "Allow" for r in rules.values())


def test_all_private_dns_zones_exist_and_are_linked(closed):
    # internal Container Apps 환경의 기본 도메인 zone(T6)은 privatelink.* 가 아니므로 제외합니다.
    zones = {z["name"] for z in closed.of_type("Microsoft.Network/privateDnsZones")
             if z["name"].startswith("privatelink.")}
    assert zones == EXPECTED_ZONES
    links = closed.of_type("Microsoft.Network/privateDnsZones/virtualNetworkLinks")
    assert {link["name"].split("/")[0] for link in links} >= EXPECTED_ZONES
    assert all(link["properties"]["registrationEnabled"] is False for link in links)


def test_every_top_level_resource_has_control_tag(closed):
    checked = 0
    for resource in closed.all:
        if resource["type"].count("/") != 1 or resource["type"] in UNTAGGED:
            continue
        assert (resource.get("tags") or {}).get("Control") == "Yes", resource["name"]
        checked += 1
    assert checked > 0


def test_azd_params_map_closed_sentinel_to_empty_ip(expand_azd):
    params = expand_azd({"AZURE_ENV_NAME": "amatest", "OPERATOR_IP": "closed"}).root_parameters()
    assert params["operatorIp"] == ""
    assert params["serviceBusEnabled"] is True
    assert params["chatModelSku"] == "GlobalStandard"
    assert params["opsAlertEmail"] == ""


def test_azd_params_pass_ops_alert_email(expand_azd):
    params = expand_azd({"AZURE_ENV_NAME": "amatest", "OPS_ALERT_EMAIL": "ops@example.com"}).root_parameters()
    assert params["opsAlertEmail"] == "ops@example.com"


def test_azd_params_pass_operator_ip_and_flags(expand_azd):
    params = expand_azd({
        "AZURE_ENV_NAME": "amatest", "OPERATOR_IP": "20.30.40.50",
        "SERVICEBUS_ENABLED": "false", "DEPLOY_CAPHOST": "false", "ACR_PUBLIC": "true",
    }).root_parameters()
    assert params["operatorIp"] == "20.30.40.50"
    assert params["serviceBusEnabled"] is False
    assert params["deployCapabilityHost"] is False
    assert params["acrPublic"] is True


def test_azd_params_egress_mode(expand_azd):
    assert expand_azd({"AZURE_ENV_NAME": "amatest"}).root_parameters()["egressMode"] == "standby"
    assert expand_azd({"AZURE_ENV_NAME": "amatest", "EGRESS_MODE": "audit"}).root_parameters()["egressMode"] == "audit"


def test_off_mode_keeps_subnets_without_route_table(expand_azd):
    exp = expand_azd({"AZURE_ENV_NAME": "amatest", "EGRESS_MODE": "off"})
    assert set(FIREWALL_SUBNETS) <= set(_subnets(exp))
    assert exp.of_type("Microsoft.Network/routeTables") == []
