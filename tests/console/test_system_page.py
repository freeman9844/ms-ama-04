import base64
import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from console.app import ConsoleDeps, create_app
from console.auth import AUDITOR
from console.system_quality import QualityInputs
from console.system_service import Links, SystemHealth
from tests.console.conftest import FakeSource

OID = "http://schemas.microsoft.com/identity/claims/objectidentifier"
NONE = Links(None, None, None)
APIM_ID = "/subscriptions/s/resourceGroups/rg/providers/Microsoft.ApiManagement/service/apim-x"
RESOURCES = [
    {"id": APIM_ID, "name": "apim-x", "type": "Microsoft.ApiManagement/service", "availability": "Available"},
    {"id": "/x/stray", "name": "stray-thing", "type": "Microsoft.Foo/bars", "availability": "Degraded"},
]


def principal(*roles):
    claims = [{"typ": OID, "val": "oid-a"}, {"typ": "name", "val": "감사"}] + [{"typ": "roles", "val": r} for r in roles]
    body = {"auth_typ": "aad", "name_typ": "name", "role_typ": "roles", "claims": claims}
    return {"X-MS-CLIENT-PRINCIPAL": base64.b64encode(json.dumps(body).encode()).decode()}


def _client(key, system) -> TestClient:
    deps = ConsoleDeps(store=None, raw=None, queue=None, pseudonym_key=key, system=system)
    return TestClient(create_app(deps), follow_redirects=False, cookies={"ama_locale_v2": "ko"})


def _health(**kw) -> SystemHealth:
    return SystemHealth(FakeSource(**kw), Links("/x/appi", "/x/wb", None))


def test_system_requires_login_and_config(key):
    assert _client(key, None).get("/system").status_code == 401
    r = _client(key, None).get("/system", headers=principal(AUDITOR))
    assert r.status_code == 404 and "system health not configured" in r.text


def test_nav_has_system_link(key):
    r = _client(key, SystemHealth(FakeSource(), Links(None, None, None))).get("/system", headers=principal(AUDITOR))
    assert '<a href="/system">시스템 상태</a>' in r.text and 'hx-get="/system/flow?hours=1"' in r.text


def test_page_frame_has_four_sections_and_period_links(key):
    body = _client(key, _health()).get("/system?hours=24", headers=principal(AUDITOR)).text
    for part in ("summary", "flow", "agents"):
        assert f'hx-get="/system/{part}?hours=24"' in body
    assert 'hx-get="/system/alerts?hours=24"' in body and 'id="agents"' in body
    assert body.count('hx-trigger="load, every 60s, refresh from:body"') == 4
    assert 'href="/system?hours=1"' in body and 'href="/system?hours=24"' in body and 'href="/system?hours=168"' in body


def test_last_7_days_period(key):
    source = FakeSource()
    c = _client(key, SystemHealth(source, Links(None, None, None)))
    body = c.get("/system?hours=168", headers=principal(AUDITOR)).text
    assert 'hx-get="/system/flow?hours=168"' in body and "최근 7일" in body
    assert c.get("/system/alerts?hours=168", headers=principal(AUDITOR)).status_code == 200
    assert source.spans["exceptions"] == [timedelta(hours=168)]


def test_bad_hours_is_422(key):
    c = _client(key, SystemHealth(FakeSource(), Links(None, None, None)))
    assert c.get("/system/flow?hours=7", headers=principal(AUDITOR)).status_code == 422
    assert c.get("/system/alerts?hours=7", headers=principal(AUDITOR)).status_code == 422
    assert c.get("/system?hours=7", headers=principal(AUDITOR)).status_code == 422


def test_partial_requires_config(key):
    r = _client(key, None).get("/system/flow", headers=principal(AUDITOR))
    assert r.status_code == 404


def test_failed_section_is_gray_not_green(key):
    c = _client(key, SystemHealth(FakeSource(fail={"gateway"}), Links(None, None, None)))
    body = c.get("/system/agents?hours=1", headers=principal(AUDITOR)).text
    assert "조회 실패" in body and "lv-ok" not in body


def test_failed_section_keeps_app_insights_link(key):
    body = _client(key, _health(fail={"gateway"})).get("/system/agents?hours=1", headers=principal(AUDITOR)).text
    assert "조회 실패" in body and "portal.azure.com" in body


def test_summary_shows_no_data_badge_on_quiet_hour(key):
    body = _client(key, SystemHealth(FakeSource(), Links(None, None, None))).get("/system/summary", headers=principal(AUDITOR)).text
    assert "데이터 부족" in body and "lv-gray" in body


def test_summary_reports_partial_failure(key):
    body = _client(key, _health(fail={"requests"})).get("/system/summary", headers=principal(AUDITOR)).text
    assert "일부 조회 실패" in body


def test_flow_draws_nodes_edges_and_links(key):
    gateway = [{"subscription": "gw-analyst", "api": "openai", "total": 100, "failed": 0, "throttled": 10,
                "blocked": 0, "backend_failed": 0, "p95_ms": 900}]
    body = _client(key, _health(resources=RESOURCES, logs={"gateway": gateway})).get(
        "/system/flow?hours=1", headers=principal(AUDITOR)).text
    assert "<svg" in body and 'class="edge lv-' in body and "dashed" in body
    assert '<a href="#agents">' in body
    assert "portal.azure.com/#@/resource" in body and "429 10.0%" in body
    assert ">100건</tspan>" in body and ">0.0%</tspan>" in body and "<title>100건 · 실패 0.0%</title>" in body
    assert "stray-thing" in body


def test_flow_edge_shows_429_recovered_by_retry(key):
    dep = [{"role": "wk-agent-assess", "target": "ais-x.services.ai.azure.com", "total": 4517, "failed": 20,
            "retried": 77, "p95_ms": 9000}]
    body = _client(key, _health(logs={"dependencies": dep})).get("/system/flow?hours=1", headers=principal(AUDITOR)).text
    assert ">0.4% · 재시도 77</tspan>" in body
    assert "<title>4,517건 · 실패 0.4% · 재시도로 회복된 429 77건</title>" in body


def test_flow_shows_unhealthy_state_instead_of_rates(key):
    down = [{**RESOURCES[0], "availability": "Unavailable"}]
    gateway = [{"subscription": "gw-analyst", "api": "openai", "total": 100, "failed": 0, "throttled": 10,
                "blocked": 0, "backend_failed": 0, "p95_ms": 900}]
    body = _client(key, _health(resources=down, logs={"gateway": gateway})).get(
        "/system/flow?hours=1", headers=principal(AUDITOR)).text
    assert "사용 불가" in body and "429 10.0%" not in body


def test_agents_table_shows_quality_header_and_insufficient_sample(key):
    body = _client(key, _health()).get("/system/agents", headers=principal(AUDITOR)).text
    assert "품질(최근 24시간)" in body and "표본 부족" in body and "underwriting-analyst" in body
    assert "txn-classifier (Decision-1.1)" in body


@pytest.mark.parametrize("locale, notice, details", [
    ("ko", "표본 부족", ("실행 성공률 100.0%", "고유 적요 해결률 75.0%", "고유 적요 미해결률 25.0%",
                       "폴백 복구율 —", "luna 대체 처리 0.0%")),
    ("en", "Insufficient sample", ("Execution success 100.0%", "Unique descriptions resolved 75.0%",
                                   "Unique descriptions unresolved 25.0%", "Fallback recovery —", "luna fallback 0.0%")),
])
def test_classifier_details_with_insufficient_sample(key, locale, notice, details):
    metrics = {"unique_descriptions": 4, "unresolved": 1, "cache_hits": 0, "fallback_items": 0, "fallback_resolved": 0}
    client = _client(key, _health(quality=QualityInputs(apps=[{"classification": {"metrics": metrics}}] * 9)))
    client.cookies.set("ama_locale_v2", locale)
    body = client.get("/system/agents", headers=principal(AUDITOR)).text
    row = body.split('id="agent-txn-classifier"')[1].split("</tr>")[0]
    assert notice in row
    for detail in details:
        assert detail in row


def test_classifier_quality_warns_on_unresolved_applications(key):
    metrics = {"unique_descriptions": 1, "unresolved": 1, "cache_hits": 0, "fallback_items": 1, "fallback_resolved": 0}
    apps = [{"classification": {"metrics": metrics}, "has_run": True, "has_assessment": True}] * 10
    body = _client(key, _health(quality=QualityInputs(apps=apps))).get("/system/agents", headers=principal(AUDITOR)).text
    row = body.split('id="agent-txn-classifier"')[1].split("</tr>")[0]
    assert "lv-warn" in row and "0.0%" in row and "표본 부족" not in row
    assert "폴백 복구율 0.0%" in row and "luna 대체 처리 100.0%" in row
    assert "정답 일치율" in body
    assert "평가 없음 0" in body


def test_alerts_section_lists_conditions(key):
    body = _client(key, _health(logs={"alert-gateway-throttle": [{"x": 1}],
                                       "exceptions": [{"role": "console", "type": "CosmosHttpResponseError", "count": 2}]})
                   ).get("/system/alerts?hours=24", headers=principal(AUDITOR)).text
    rows = {name: row for row in body.split("<tr>") for name in ("alert-gateway-throttle", "alert-policy-circuit-open") if name in row}
    met, unmet = rows["alert-gateway-throttle"], rows["alert-policy-circuit-open"]
    assert "lv-bad" in met and "■" in met and "미충족" not in met and "충족" in met
    assert "lv-ok" in unmet and "미충족" in unmet and "■" not in unmet
    assert "CosmosHttpResponseError" in body


def test_exceptions_query_uses_selected_window(key):
    source = FakeSource()
    c = _client(key, SystemHealth(source, NONE))
    c.get("/system/alerts?hours=24", headers=principal(AUDITOR))
    assert source.spans["exceptions"] == [timedelta(hours=24)]


def test_flow_does_not_depend_on_agents_section(key):
    class NoAgents(SystemHealth):
        def agents(self, hours):
            raise AssertionError("flow must not compute the agents section")

    gateway = [{"subscription": "gw-probe", "api": "openai", "total": 100, "failed": 0, "throttled": 10,
                "blocked": 0, "backend_failed": 0, "p95_ms": 900}]
    r = _client(key, NoAgents(FakeSource(logs={"gateway": gateway}), NONE)).get("/system/flow", headers=principal(AUDITOR))
    assert r.status_code == 200 and "429 10.0%" in r.text


def test_failed_queries_are_gray_and_counts_are_unknown(key):
    body = _client(key, _health(fail={"gateway"})).get("/system/summary", headers=principal(AUDITOR)).text
    assert "품질 주의 —개" in body and "품질 주의 0개" not in body
    gray_notice = 'lv-gray"><span class="sym" aria-hidden="true">◌</span> 일부 조회 실패'
    assert gray_notice in body
    flow = _client(key, _health(fail={"requests"})).get("/system/flow", headers=principal(AUDITOR)).text
    assert gray_notice in flow


def test_compute_exception_renders_gray_failure_not_500(key):
    bad = QualityInputs(apps=[{"classification": {"metrics": 5}}])
    c = _client(key, _health(quality=bad))
    r = c.get("/system/agents?hours=1", headers=principal(AUDITOR))
    assert r.status_code == 200 and "조회 실패" in r.text and "lv-ok" not in r.text
    s = c.get("/system/summary?hours=1", headers=principal(AUDITOR))
    assert s.status_code == 200 and "일부 조회 실패" in s.text


def test_sections_carry_localized_failure_text_for_htmx_errors(key):
    body = _client(key, _health()).get("/system", headers=principal(AUDITOR)).text
    assert body.count('data-failed-text="조회 실패"') == 4


def test_system_js_handles_failed_partial_refresh():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[2] / "src" / "console" / "static" / "system.js").read_text(encoding="utf-8")
    assert "htmx:responseError" in js and "htmx:sendError" in js and "failedText" in js
    assert "innerHTML" not in js and "eval(" not in js


def test_help_explains_signal_windows(key):
    body = _client(key, _health()).get("/system", headers=principal(AUDITOR)).text
    assert "<details" in body and "시스템 신호는 부하·장애 시험을 포함하고, 품질 신호는 제외합니다." in body


def test_flow_draws_agent_group_tiles_and_links(key):
    gateway = [{"subscription": "gw-early-warning", "api": "agents", "total": 100, "failed": 0, "throttled": 10,
                "blocked": 0, "backend_failed": 0, "p95_ms": 900}]
    body = _client(key, _health(logs={"gateway": gateway})).get("/system/flow?hours=1", headers=principal(AUDITOR)).text
    assert 'class="node group' in body and "신청 심사" in body and "미사용(USD 경로)" in body
    assert 'href="#agent-early-warning-investigator"' in body and "<title>early-warning-investigator" in body
    assert "주의 1" in body and "미사용 2" in body and "품질 —" in body
    assert "100건 · 0.0% · 429 10" in body


def test_flow_gateway_failure_shows_gray_tiles_not_green(key):
    body = _client(key, _health(fail={"gateway"})).get("/system/flow?hours=1", headers=principal(AUDITOR)).text
    tiles = body.split('class="tile ')[1:]
    assert len(tiles) == 10 and all(t.startswith("lv-gray") for t in tiles) and "조회 실패" in body


def test_agents_rows_have_anchors(key):
    body = _client(key, _health()).get("/system/agents", headers=principal(AUDITOR)).text
    assert 'id="agent-underwriting-analyst"' in body and 'id="agent-txn-classifier (' not in body


@pytest.mark.parametrize("part", ["summary", "flow", "agents", "alerts"])
def test_partials_have_no_inline_style(key, part):
    body = _client(key, SystemHealth(FakeSource(resources=RESOURCES, quality=QualityInputs()), Links("/x/appi", "/x/wb", APIM_ID))
                   ).get(f"/system/{part}", headers=principal(AUDITOR)).text
    assert "style=" not in body
    assert "style=" not in _client(key, _health()).get("/system", headers=principal(AUDITOR)).text
