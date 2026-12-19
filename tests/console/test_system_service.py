import threading
from datetime import UTC, datetime, timedelta

from console.system_rules import ALERT_TARGET, Level
from console.system_service import Links, SystemHealth, _agent_tiles, load_alerts
from tests.console.conftest import FakeSource, wait_until


NONE = Links(None, None, None)


def test_quiet_hour_is_no_data_not_ok():
    res = [{"id": "/x/ca-console", "name": "ca-console", "type": "Microsoft.App/containerApps", "availability": "Unknown"}]
    s = SystemHealth(FakeSource(resources=res, logs={"requests": [{"role": "console", "total": 3, "failed": 0}]}), Links(None, None, None))
    assert s.summary(1).data["badge"] is Level.GRAY

def test_alert_met_raises_node_to_bad():
    src = FakeSource(logs={"alert-runtime-exceptions": [{"failed": 3}],
                           "dependencies": [{"role": "wk-journey", "target": "cosmos-x.documents.azure.com", "total": 100, "failed": 0}]})
    s = SystemHealth(src, Links(None, None, None))
    assert s.flow(1).data["nodes"]["orchestrator"]["level"] is Level.BAD
    assert s.summary(1).data["alerts_met"] == 1 and s.summary(1).data["badge"] is Level.BAD


def _runtime_resources(availability="Available"):
    def res(kind, name):
        return {"id": f"/x/{name}", "name": name, "type": kind, "availability": availability}
    return [res("Microsoft.App/containerApps", "ca-console"), res("Microsoft.App/containerApps", "wk-journey"),
            res("Microsoft.App/containerApps", "wk-agent-assess"), res("Microsoft.App/jobs", "job-wake"),
            res("Microsoft.ServiceBus/namespaces", "sb-x"), res("Microsoft.CognitiveServices/accounts", "ais-x"),
            res("Microsoft.ApiManagement/service", "apim-x")]


def test_badge_is_ok_without_functions_app():
    # Functions 앱(microsoft.web/sites func-*)이 없어도 Orchestrator(워커·job-wake)가 핵심 노드로 초록이 된다.
    dep = [{"role": "wk-journey", "target": "sb-x.servicebus.windows.net", "total": 50, "failed": 0},
           {"role": "job-wake", "target": "cosmos-x.documents.azure.com", "total": 60, "failed": 0}]
    src = FakeSource(resources=_runtime_resources(),
                     logs={"requests": [{"role": "console", "total": 100, "failed": 0}], "dependencies": dep})
    s = SystemHealth(src, NONE)
    node = s.flow(1).data["nodes"]["orchestrator"]
    assert (node["level"], node["health"], node["total"]) == (Level.OK, "Available", 110)
    assert s.summary(1).data["badge"] is Level.OK


def test_orchestrator_level_follows_worker_dependencies():
    # 리소스 상태를 모르면(Unknown) 워커가 부른 의존성 건수·실패율로 판정한다. 콘솔 호출은 세지 않는다.
    dep = [{"role": "wk-agent-assess", "target": "ais-x.services.ai.azure.com", "total": 100, "failed": 3},
           {"role": "console", "target": "cosmos-x.documents.azure.com", "total": 900, "failed": 0}]
    nodes = SystemHealth(FakeSource(resources=_runtime_resources("Unknown"), logs={"dependencies": dep}),
                         NONE).flow(1).data["nodes"]
    assert (nodes["orchestrator"]["level"], nodes["orchestrator"]["total"]) == (Level.WARN, 100)
    assert SystemHealth(FakeSource(resources=_runtime_resources("Unknown")), NONE).flow(1).data["nodes"]["orchestrator"]["level"] is Level.GRAY

def test_slow_section_fails_alone():
    src = FakeSource(gates={"gateway": threading.Event()})
    s = SystemHealth(src, Links(None, None, None), timeout=0.1)
    try:
        assert s.agents(1).ok is False
        assert s.flow(1).ok is True
        assert s.summary(1).data["partial"] is True
    finally:
        src.release()

def test_cache_reuses_within_ttl_and_not_failures():
    now = [datetime(2026, 12, 3, tzinfo=UTC)]
    src = FakeSource(fail={"gateway"})
    s = SystemHealth(src, Links(None, None, None), clock=lambda: now[0])
    s.flow(1); s.flow(1)
    assert src.calls.count("requests") == 1
    before = src.calls.count("gateway")
    s.agents(1); s.agents(1)
    assert src.calls.count("gateway") == before + 2
    now[0] += timedelta(seconds=61); s.flow(1)
    assert src.calls.count("requests") == 2
    now[0] += timedelta(seconds=30); s.flow(1)
    assert src.calls.count("requests") == 2
    now[0] += timedelta(seconds=31); s.flow(1)
    assert src.calls.count("requests") == 3

def test_servicebus_missing_is_paused_gray():
    node = SystemHealth(FakeSource(), Links(None, None, None)).flow(1).data["nodes"]["servicebus"]
    assert (node["level"], node["note"]) == (Level.GRAY, "paused")

def test_unknown_names_do_not_break_tables():
    src = FakeSource(logs={"gateway": [{"subscription": "gw-probe", "api": "openai", "total": 50, "failed": 0, "throttled": 0, "blocked": 0, "backend_failed": 0, "p95_ms": 1},
                                       {"subscription": "", "api": "openai", "total": 5, "failed": 0, "throttled": 0, "blocked": 0, "backend_failed": 0, "p95_ms": 1}]},
                     resources=[{"id": "/x/foo", "name": "foo", "type": "Microsoft.Web/staticSites", "availability": "Available"}])
    s = SystemHealth(src, Links(None, None, None))
    names = [r["name"] for r in s.agents(1).data["rows"]]
    assert "gateway-probe" not in names and "" not in names
    assert [o["name"] for o in s.flow(1).data["others"]] == ["foo"]

def test_alert_queries_match_shared_json():
    assert {a["name"] for a in load_alerts()} == set(ALERT_TARGET)

def test_logs_link_encodes_query():
    link = Links("/subscriptions/s/resourceGroups/r/providers/microsoft.insights/components/appi-x", None, None).logs("AppRequests | take 1")
    assert link.startswith("https://portal.azure.com/#blade/Microsoft_Azure_Monitoring_Logs/LogsBlade/resourceId/%2Fsubscriptions")
    assert Links(None, None, None).logs("x") is None


def test_failed_alert_query_is_gray_not_unmet():
    s = SystemHealth(FakeSource(fail={"alert-gateway-throttle", "exceptions"}), NONE)
    data = s.alerts(1).data
    assert {a["name"]: a["met"] for a in data["alerts"]}["alert-gateway-throttle"] is None
    assert data["exceptions"] is None
    assert "alerts" in s.flow(1).data["failed_parts"]
    assert s.summary(1).data["partial"] is True


def test_exceptions_follow_selected_window_and_cache_per_window():
    src = FakeSource()
    s = SystemHealth(src, NONE)
    s.alerts(1); s.alerts(24); s.alerts(24)
    assert src.spans["exceptions"] == [timedelta(hours=1), timedelta(hours=24)]


def test_flow_carries_apim_wide_429_ratio_without_agents_queries():
    gateway = [{"subscription": "gw-analyst", "api": "openai", "total": 60, "failed": 0, "throttled": 6, "blocked": 0, "backend_failed": 0, "p95_ms": 5},
               {"subscription": "gw-probe", "api": "openai", "total": 40, "failed": 0, "throttled": 4, "blocked": 0, "backend_failed": 0, "p95_ms": 5}]
    src = FakeSource(logs={"gateway": gateway})
    data = SystemHealth(src, NONE).flow(1).data
    assert data["throttle_pct"] == 10.0
    assert not {"tokens", "chat", "translate", "pretranslate"} & set(src.calls)
    assert SystemHealth(FakeSource(fail={"gateway"}), NONE).flow(1).data["throttle_pct"] is None


def _gw(sub, total, throttled=0):
    return {"subscription": sub, "api": "agents", "total": total, "failed": 0, "throttled": throttled,
            "blocked": 0, "backend_failed": 0, "p95_ms": 5}


def test_flow_and_agents_share_one_gateway_query_per_window():
    src = FakeSource(logs={"gateway": [_gw("gw-analyst", 100)]})
    s = SystemHealth(src, NONE)
    s.flow(1); s.agents(1)
    assert src.calls.count("gateway") == 1
    s.agents(24)
    assert src.calls.count("gateway") == 2                 # 기간이 다르면 따로 조회한다


def test_newer_gateway_snapshot_invalidates_older_section():
    now = [datetime(2026, 12, 4, tzinfo=UTC)]
    src = FakeSource(logs={"gateway": [_gw("gw-analyst", 100)]})
    s = SystemHealth(src, NONE, clock=lambda: now[0])
    s.flow(1)
    now[0] += timedelta(seconds=30); s.agents(1)          # 같은 스냅숏을 읽는다
    assert src.calls.count("gateway") == 1
    src.rows["gateway"] = [_gw("gw-analyst", 100, throttled=40)]
    now[0] += timedelta(seconds=31); s.flow(1)            # 흐름도 TTL 만료 → 새 스냅숏
    assert src.calls.count("gateway") == 2
    now[0] += timedelta(seconds=1)                         # 에이전트 섹션은 TTL 안이지만 스냅숏이 바뀌었다
    row = next(r for r in s.agents(1).data["rows"] if r["name"] == "underwriting-analyst")
    assert row["throttled"] == 40 and src.calls.count("gateway") == 2


def test_slow_section_does_not_clobber_a_fresher_gateway_snapshot_stored_meanwhile():
    # flow는 gateway 조회 자체는 빨리 끝내지만 느린 requests 때문에 _gateway_keep을 늦게 부른다.
    # 그 사이 agents가 스냅숏 없이 시작해 바뀐 데이터로 먼저 저장을 마친다.
    # flow가 뒤늦게 자신의 (더 오래된) rows로 _gateway_keep을 불러도 agents가 만든 신선한 스냅숏을 덮으면 안 된다.
    src = FakeSource(logs={"gateway": [_gw("gw-analyst", 100)]}, gates={"requests": threading.Event()})
    s = SystemHealth(src, NONE, timeout=5)

    flow_section = {}

    def run_flow():
        flow_section["section"] = s.flow(1)

    t = threading.Thread(target=run_flow)
    t.start()
    try:
        # flow의 gateway 조회는 끝났지만(진행 중 목록에서 빠짐) requests 때문에 아직 저장 전이다
        assert src.entered["requests"].wait(5)
        wait_until(lambda: src.calls.count("gateway") == 1 and not any(k[0] == "gateway" for k in s._inflight))
        src.rows["gateway"] = [_gw("gw-analyst", 100, throttled=40)]
        gateway_calls_before = src.calls.count("gateway")
        agents_section = s.agents(1)  # 스냅숏이 아직 없으므로 직접 조회해 throttled=40을 먼저 저장한다
        assert src.calls.count("gateway") == gateway_calls_before + 1
        row = next(r for r in agents_section.data["rows"] if r["name"] == "underwriting-analyst")
        assert row["throttled"] == 40
        version_after_agents = s._gateway_version(1)
    finally:
        src.release()

    t.join()  # flow가 깨어나 자신의 오래된(throttled=0) rows로 _gateway_keep을 부른다
    assert s._gateway_version(1) == version_after_agents  # 버전이 늘지 않았다 = 새로 덮어쓰지 않았다
    assert flow_section["section"].data["throttle_pct"] != 0.0  # flow도 agents가 저장한 신선한 값을 그대로 받는다

    tokens_calls_before = src.calls.count("tokens")
    s.agents(1)  # 버전이 그대로이므로 TTL 안에서 다시 계산하지 않는다
    assert src.calls.count("tokens") == tokens_calls_before


def test_summary_counts_from_failed_sections_are_unknown_not_zero():
    data = SystemHealth(FakeSource(fail={"gateway", "resources", "alert-gateway-throttle"}), NONE).summary(1).data
    assert data["quality_warn"] is None and data["alerts_met"] is None
    assert data["available"] is None and data["resources"] is None
    ok = SystemHealth(FakeSource(), NONE).summary(1).data
    assert ok["quality_warn"] == 0 and ok["alerts_met"] == 0 and ok["resources"] == 0


def test_flow_tiles_match_agent_rows_and_lanes():
    gateway = [_gw("gw-analyst", 100, throttled=10), _gw("gw-officer-chat", 5), _gw("gw-probe", 500), _gw("", 50),
               {**_gw("gw-txn-classifier", 40), "api": "decision"}]
    s = SystemHealth(FakeSource(logs={"gateway": gateway}), NONE)
    flow, rows = s.flow(1).data, {r["name"]: r for r in s.agents(1).data["rows"]}
    tiles = {t["name"]: t for t in flow["agents"]}
    assert [t["name"] for t in flow["agents"]][:3] == ["txn-classifier", "underwriting-analyst", "underwriting-reviewer"]
    for name, t in tiles.items():
        assert (t["level"], t["total"], t["throttled"]) == (rows[name]["level"], rows[name]["total"], rows[name]["throttled"])
    assert tiles["underwriting-analyst"]["bucket"] == "warn"
    assert tiles["txn-classifier"]["total"] == 0           # decision API는 타일에 들어가지 않는다
    assert tiles["officer-assistant"]["bucket"] == "low"
    assert tiles["data-assembly"]["bucket"] == "unused"
    assert flow["agent_counts"] == {"ok": 0, "warn": 1, "bad": 0, "low": 7, "unused": 2}


def test_unused_lane_with_traffic_is_judged_normally():
    tiles = {t["name"]: t for t in SystemHealth(FakeSource(logs={"gateway": [_gw("gw-grievance", 30)]}), NONE).flow(1).data["agents"]}
    assert (tiles["grievance-reply-agent"]["bucket"], tiles["grievance-reply-agent"]["level"]) == ("ok", Level.OK)


def test_gateway_failure_greys_tiles_and_unknown_counts():
    flow = SystemHealth(FakeSource(fail={"gateway"}), NONE).flow(1).data
    assert {t["bucket"] for t in flow["agents"]} == {"failed"}
    assert {t["level"] for t in flow["agents"]} == {Level.GRAY}
    assert flow["agent_counts"] is None


def test_gateway_failure_forces_quality_warn_off_even_with_cached_quality():
    # 게이트웨이 조회가 실패하면 타일이 모두 회색 "실패"다. 지난 품질 주의(캐시된 "agents" 섹션)가
    # 타일의 quality_warn으로 새어 나오면 안 된다. 그룹 머리 품질 합계도 0(모두 정상)이 아니라
    # None(품질 —)이어야 한다 — 캐시된 주의가 있는데 "모두 괜찮다"로 보이면 안 된다.
    tiles, counts, warn = _agent_tiles(None, {"underwriting-analyst": Level.WARN})
    assert counts is None
    assert not any(t["quality_warn"] for t in tiles)
    assert warn is None
    analyst = next(t for t in tiles if t["name"] == "underwriting-analyst")
    assert analyst["bucket"] == "failed" and analyst["quality_warn"] is False


def test_flow_gateway_failure_shows_quality_unknown_not_fine_with_cached_warn():
    # agents() 캐시에 품질 주의가 남아 있어도, 뒤이은 gateway 조회 실패는 그룹 머리 품질 합계를
    # 0(모두 정상)이 아니라 None("품질 —")으로 둬야 한다.
    from console.system_quality import QualityInputs
    gateway = [_gw("gw-analyst", 100)]
    apps = [{"has_run": True, "has_assessment": i < 40, "flags": []} for i in range(50)]   # 80% < 95% → WARN
    src = FakeSource(logs={"gateway": gateway}, quality=QualityInputs(apps=apps))
    s = SystemHealth(src, NONE)
    s.agents(1)
    assert s._cache[("agents", 1)].data["rows"][0]["quality_level"] is Level.WARN or any(
        r["quality_level"] is Level.WARN for r in s._cache[("agents", 1)].data["rows"])
    src.fail.add("gateway")
    s._gateway_snapshots.clear()  # 공유 gateway 스냅숏을 비워 다음 흐름도 조회가 실제로 다시 묻게 한다
    flow = s.flow(1).data
    assert flow["quality_warn"] is None
    assert not any(t["quality_warn"] for t in flow["agents"])


def test_quality_marks_come_from_agents_cache_only():
    from console.system_quality import QualityInputs
    gateway = [_gw("gw-analyst", 100)]
    apps = [{"has_run": True, "has_assessment": i < 40, "flags": []} for i in range(50)]   # 80% < 95%
    src = FakeSource(logs={"gateway": gateway}, quality=QualityInputs(apps=apps))
    s = SystemHealth(src, NONE)
    first = s.flow(1).data
    assert first["quality_warn"] is None and not any(t["quality_warn"] for t in first["agents"])
    assert ("agents", 1) not in s._cache and "tokens" not in src.calls
    s.agents(1)
    s._cache.pop(("flow", 1))
    again = {t["name"]: t for t in s.flow(1).data["agents"]}
    assert again["underwriting-analyst"]["quality_warn"] is True
    assert s.flow(1).data["quality_warn"] == 1


def test_quality_marks_stop_once_agents_cache_passes_ttl():
    # Minor A: agents 캐시는 "TTL 안에서만" 품질 표식의 근거로 쓴다. TTL이 지난 캐시는 모름(None)으로 본다.
    from console.system_quality import QualityInputs
    now = [datetime(2026, 12, 3, tzinfo=UTC)]
    gateway = [_gw("gw-analyst", 100)]
    apps = [{"has_run": True, "has_assessment": i < 40, "flags": []} for i in range(50)]   # 80% < 95% → WARN
    src = FakeSource(logs={"gateway": gateway}, quality=QualityInputs(apps=apps))
    s = SystemHealth(src, NONE, clock=lambda: now[0])
    s.flow(1)
    s.agents(1)
    s._cache.pop(("flow", 1))
    fresh = {t["name"]: t for t in s.flow(1).data["agents"]}
    assert fresh["underwriting-analyst"]["quality_warn"] is True       # TTL 안: 캐시를 그대로 쓴다

    now[0] += timedelta(seconds=61)                                    # agents 캐시 TTL(60s) 만료
    s._cache.pop(("flow", 1))
    stale = {t["name"]: t for t in s.flow(1).data["agents"]}
    assert stale["underwriting-analyst"]["quality_warn"] is False      # TTL 밖: 모름으로 취급, "경고 없음"처럼 보이면 안 된다
    assert s.flow(1).data["quality_warn"] is None



def test_unused_lane_never_gets_quality_mark_and_none_quality_is_not_unknown():
    tiles, _, warn = _agent_tiles([], {"grievance-reply-agent": Level.WARN, "underwriting-analyst": Level.GRAY})
    assert warn == 0 and not any(t["quality_warn"] for t in tiles)
    tiles, _, warn = _agent_tiles([], {})                  # 품질 None(원천 없음)만 있어도 "모름"이 아니다
    assert warn == 0


def test_failed_sub_query_greys_only_its_parts():
    res = [{"id": "/x/ca-console", "name": "ca-console", "type": "Microsoft.App/containerApps", "availability": "Available"},
           {"id": "/x/kv-a", "name": "kv-a", "type": "Microsoft.KeyVault/vaults", "availability": "Available"}]
    s = SystemHealth(FakeSource(resources=res, fail={"requests"}), NONE)
    flow = s.flow(1)
    assert flow.ok and flow.data["failed_parts"] == ["requests"]
    assert flow.data["nodes"]["console"]["level"] is Level.GRAY
    assert flow.data["nodes"]["keyvault"]["level"] is Level.OK


def test_quality_failure_greys_only_quality_columns():
    gateway = [{"subscription": "gw-analyst", "api": "agents", "total": 100, "failed": 0, "throttled": 0, "blocked": 0, "backend_failed": 0, "p95_ms": 5},
               {"subscription": "gw-officer-chat", "api": "agents", "total": 30, "failed": 0, "throttled": 0, "blocked": 0, "backend_failed": 0, "p95_ms": 5}]
    chat = [{"result": "ok", "n": 20}]
    s = SystemHealth(FakeSource(logs={"gateway": gateway, "chat": chat}, fail={"cosmos", "tokens"}), NONE)
    data = s.agents(1).data
    rows = {r["name"]: r for r in data["rows"]}
    assert data["quality_failed"] is True
    assert rows["underwriting-analyst"]["level"] is Level.OK and rows["underwriting-analyst"]["quality"] is None
    assert rows["underwriting-analyst"]["quality_level"] is Level.GRAY and rows["underwriting-analyst"]["tokens"] is None
    assert rows["officer-assistant"]["quality"].total == 20 and rows["officer-assistant"]["quality_level"] is Level.OK


def test_decision_row_comes_from_decision_api():
    gateway = [{"subscription": "gw-txn-classifier", "api": "decision", "total": 40, "failed": 4, "throttled": 0, "blocked": 0, "backend_failed": 4, "p95_ms": 9},
               {"subscription": "gw-txn-classifier", "api": "agents", "total": 25, "failed": 0, "throttled": 0, "blocked": 0, "backend_failed": 0, "p95_ms": 3}]
    rows = {r["name"]: r for r in SystemHealth(FakeSource(logs={"gateway": gateway}), NONE).agents(1).data["rows"]}
    assert (rows["txn-classifier (Decision-1.1)"]["total"], rows["txn-classifier (Decision-1.1)"]["level"]) == (40, Level.WARN)
    assert (rows["txn-classifier"]["total"], rows["txn-classifier"]["level"]) == (25, Level.OK)


def test_tokens_are_keyed_by_gateway_subscription():
    gateway = [{"subscription": "gw-analyst", "api": "agents", "total": 100, "failed": 0, "throttled": 0, "blocked": 0, "backend_failed": 0, "p95_ms": 5}]
    tokens = [{"agent": "gw-analyst", "tokens": 25000}, {"agent": "", "tokens": 999}]
    rows = {r["name"]: r for r in SystemHealth(FakeSource(logs={"gateway": gateway, "tokens": tokens}), NONE).agents(60).data["rows"]}
    assert rows["underwriting-analyst"]["tokens"] == 25000
    assert rows["underwriting-analyst"]["tpm_pct"] == 25000 / (60 * 60) * 100 / 250000
    assert rows["early-warning-investigator"]["tokens"] == 0


def test_tokens_query_counts_total_tokens_only():
    from console.system_service import QUERIES
    assert 'Name == "Total Tokens"' in QUERIES["tokens"]
    assert "_MS.MetricNamespace" not in QUERIES["tokens"]  # AppMetrics에는 네임스페이스가 남지 않는다


def test_requests_query_excludes_4xx_but_keeps_429():
    from console.system_service import QUERIES
    q = QUERIES["requests"]
    assert "Success == false" in q and '"^4[0-9][0-9]$"' in q and 'ResultCode != "429"' in q


def test_dependencies_query_applies_same_4xx_rule_as_requests():
    from console.system_service import QUERIES
    rule = 'Success == false and not(ResultCode matches regex "^4[0-9][0-9]$" and ResultCode != "429")'
    assert rule in QUERIES["requests"] and rule in QUERIES["dependencies"]


def test_dependencies_query_counts_retried_429_apart_from_final_failures():
    # 같은 작업·이름의 다음 호출이 런타임 최대 백오프(30초) 안에 있으면 재시도로 회복된 429다.
    from console.system_service import QUERIES
    q = QUERIES["dependencies"]
    assert "next(OperationId) == OperationId and next(Name) == Name" in q and "<= 35s" in q
    assert "and not(retried))" in q and "retried = countif(retried)" in q


def test_dependency_edge_reports_retried_429_without_counting_them_as_failed():
    dep = [{"role": "wk-agent-assess", "target": "ais-x.services.ai.azure.com", "total": 4517, "failed": 20,
            "retried": 77, "p95_ms": 9000}]
    flow = SystemHealth(FakeSource(logs={"dependencies": dep}), NONE).flow(1).data
    edge = next(e for e in flow["edges"] if (e["src"], e["dst"]) == ("orchestrator", "foundry"))
    assert (edge["total"], edge["failed"], edge["retried"]) == (4517, 20, 77)
    assert flow["nodes"]["foundry"]["failed"] == 20


def test_dependency_edge_stays_ok_when_failures_are_filtered_client_errors():
    # 400만 있던 Cosmos 의존성은 KQL이 failed=0으로 돌려주므로 화살표가 OK다.
    dep = [{"role": "console", "target": "cosmos-x.documents.azure.com", "total": 500, "failed": 0, "p95_ms": 5}]
    flow = SystemHealth(FakeSource(logs={"dependencies": dep}), NONE).flow(1).data
    edge = next(e for e in flow["edges"] if (e["src"], e["dst"]) == ("console", "cosmos"))
    assert edge["level"] is Level.OK


def test_compute_exception_becomes_failed_section_not_error(caplog):
    from console.system_quality import QualityInputs
    bad = QualityInputs(apps=[{"classification": {"metrics": 5}}])
    now = [datetime(2026, 12, 3, tzinfo=UTC)]
    src = FakeSource(quality=bad)
    s = SystemHealth(src, NONE, clock=lambda: now[0])
    with caplog.at_level("WARNING", logger="console.system"):
        section = s.agents(1)
    assert section.ok is False and section.error == "AttributeError"
    assert "AttributeError" in caplog.text and "object has no attribute" not in caplog.text
    before = src.calls.count("tokens")
    s.agents(1)
    assert src.calls.count("tokens") == before + 1
    assert s.summary(1).data["partial"] is True

def test_deployed_resource_names_match_exactly_one_node():
    from console.system_rules import NODES
    deployed = {
        "microsoft.network/applicationgateways": "agw-amalend",
        "microsoft.cognitiveservices/accounts": "ais-abc123def4567",
        "microsoft.keyvault/vaults": "kvabc123def4567",
        "microsoft.app/jobs": "job-wake",
    }
    storage = {"stdatabc123def4567": "blob", "stagtabc123def4567": None}
    for rtype, name in deployed.items():
        assert sum(1 for n in NODES if rtype in n.resource_types and name.startswith(n.name_prefixes)) == 1, name
    for name, key in storage.items():
        hits = [n.key for n in NODES if "microsoft.storage/storageaccounts" in n.resource_types and name.startswith(n.name_prefixes)]
        assert hits == ([key] if key else []), name


def test_in_flight_query_is_reused_while_slow():
    src = FakeSource(gates={"gateway": threading.Event()})
    s = SystemHealth(src, NONE, timeout=0.05)
    try:
        assert s.agents(1).ok is False
        assert s.agents(1).ok is False
        assert src.calls.count("gateway") == 1
        src.release()
        wait_until(lambda: not any(k[0] == "gateway" for k in s._inflight))
        src.gates["gateway"] = threading.Event()  # 첫 조회가 끝난 뒤의 새 조회도 느리다
        assert s.agents(1).ok is False
        assert src.calls.count("gateway") == 2
    finally:
        src.release()
