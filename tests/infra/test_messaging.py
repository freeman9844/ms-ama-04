SB = "Microsoft.ServiceBus/namespaces"
DIAG = "Microsoft.Insights/diagnosticSettings"
ROLE_SB_SENDER = "69a216fc-b8fb-44d8-bc22-1f3c2cd27a39"
ROLE_SB_OWNER = "090c5cfd-751d-490a-894a-3ce6f1109419"


def _sb_diagnostics(expanded) -> list[dict]:
    return [d for d in expanded.of_type(DIAG) if "/sb-" in d.get("scope", "") + "/" + d["name"]]


def test_service_bus_logs_and_metrics_go_to_workspace(closed):
    [diag] = _sb_diagnostics(closed)
    props = diag["properties"]
    assert props["workspaceId"].endswith("/workspaces/log-amatest")
    assert props["logAnalyticsDestinationType"] == "Dedicated"
    assert props["logs"] == [{"categoryGroup": "allLogs", "enabled": True}]
    assert props["metrics"] == [{"category": "AllMetrics", "enabled": True}]


def test_paused_environment_has_no_service_bus_diagnostics(variant):
    assert _sb_diagnostics(variant) == []


def test_service_bus_is_premium_keyless_and_private(closed):
    sb = closed.one(SB, "sb-")
    assert sb["sku"] == {"name": "Premium", "tier": "Premium", "capacity": 1}
    assert sb["properties"]["disableLocalAuth"] is True
    rules = closed.one(f"{SB}/networkRuleSets")
    assert rules["properties"]["publicNetworkAccess"] == "Disabled"
    assert rules["properties"]["defaultAction"] == "Deny"
    assert closed.private_endpoints("sb-") == {"namespace": {"privatelink.servicebus.windows.net"}}
    [pe] = [p for p in closed.of_type("Microsoft.Network/privateEndpoints") if p["name"].startswith("pe-sb-")]
    assert pe["name"] == f"pe-{sb['name']}-namespace"


def test_service_bus_topics(closed):
    topics = {t["name"].split("/")[-1] for t in closed.of_type(f"{SB}/topics")}
    # 큐 consent와 이름이 겹치지 않도록 동의 이벤트 토픽은 consent.events다(큐·토픽은 한 이름 공간).
    assert topics == {"consent.events", "flow.updated", "alert.raised", "repayment.updated", "grievance"}
    queues = {q["name"].split("/")[-1] for q in closed.of_type(f"{SB}/queues")}
    assert not topics & queues


def test_service_bus_roles(closed):
    # 네임스페이스 범위: 생산자(콘솔·apps·smoke·ops) Sender와 KEDA Owner뿐. 워커 Receiver는 엔터티 범위다(test_workers).
    assert closed.roles_on("sb-") == {ROLE_SB_SENDER, ROLE_SB_OWNER}
    # Data Owner는 KEDA 스케일 규칙 전용 ID(id-keda) 하나뿐이다(큐 런타임 지표 조회에 Manage 권한 필요).
    owners = [a for a in closed.role_assignments_on("sb-") if a["properties"]["roleDefinitionId"].endswith(ROLE_SB_OWNER)]
    assert len(owners) == 1


def test_paused_environment_has_no_service_bus(variant):
    assert variant.of_type(SB) == []
    assert variant.private_endpoints("sb-") == {}


def test_monitoring_subscriptions_are_session_ordered_and_filtered(closed):
    subs = {"/".join(s["name"].split("/")[-2:]): s for s in closed.of_type(f"{SB}/topics/subscriptions")}
    assert set(subs) == {"flow.updated/early-warning", "repayment.updated/collections"}
    for sub in subs.values():
        props = sub["properties"]
        assert props["requiresSession"] is True and props["lockDuration"] == "PT5M"
        assert props["maxDeliveryCount"] == 5 and props["deadLetteringOnMessageExpiration"] is True
    all_rules = closed.of_type(f"{SB}/topics/subscriptions/rules")
    # 구독마다 $Default(자동 생성된 1=1 제거용)와 subject-label(실제 필터) 두 규칙을 둔다.
    by_name = {"/".join(r["name"].split("/")[-3:]): r["properties"] for r in all_rules}
    assert set(by_name) == {
        f"{sub}/{rule}"
        for sub in ("flow.updated/early-warning", "repayment.updated/collections")
        for rule in ("$Default", "subject-label")
    }
    assert len(all_rules) == 4
    # 스모크 메시지(subject 없음)는 구독에 들어가지 않는다: 실제로 남는 규칙은 subject-label 상관 필터뿐이다.
    assert by_name["flow.updated/early-warning/subject-label"] == {
        "filterType": "CorrelationFilter",
        "correlationFilter": {"label": "flow.updated"},
    }
    assert by_name["repayment.updated/collections/subject-label"] == {
        "filterType": "CorrelationFilter",
        "correlationFilter": {"label": "repayment.updated"},
    }
