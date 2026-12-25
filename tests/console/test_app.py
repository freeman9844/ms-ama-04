import base64
import json
import re
import secrets
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from console.app import ConsoleDeps, create_app
from console.auth import AUDITOR, CREDIT_MANAGER, CREDIT_OFFICER
from journey.models import KST
from tests.console.conftest import USD

OID = "http://schemas.microsoft.com/identity/claims/objectidentifier"


def principal(*roles, oid="oid-officer", name="박심사"):
    claims = [{"typ": OID, "val": oid}, {"typ": "name", "val": name}] + [{"typ": "roles", "val": r} for r in roles]
    body = {"auth_typ": "aad", "name_typ": "name", "role_typ": "roles", "claims": claims}
    return {"X-MS-CLIENT-PRINCIPAL": base64.b64encode(json.dumps(body).encode()).decode()}


OFFICER = principal(CREDIT_OFFICER)
MANAGER = principal(CREDIT_MANAGER, oid="oid-manager")
AUDITOR_H = principal(AUDITOR, oid="oid-auditor")
NO_ROLE = principal("Reader", oid="oid-reader")


class FakeStore:
    def __init__(self, docs):
        self.docs = {d["id"]: d for d in docs}

    def list_recent(self, limit):
        return list(self.docs.values())[:limit]

    def list_status_rows(self):
        return list(self.docs.values())

    def for_applicant(self, applicant_id):
        from shared.portfolio import in_portfolio
        return [d for d in self.docs.values() if d["applicant_id"] == applicant_id and in_portfolio(d)]

    def get(self, application_id):
        return self.docs.get(application_id)


class FakeQueue:
    def __init__(self):
        self.sent = []

    def send(self, queue, message):
        self.sent.append((queue, message))


@pytest.fixture
def env(make_usd_doc, usd_raw, key):
    docs = [make_usd_doc(), make_usd_doc(id="app-2", application_id="app-2", status="approved")]
    queue = FakeQueue()
    deps = ConsoleDeps(store=FakeStore(docs), raw=usd_raw, queue=queue, pseudonym_key=key,
                       usd_origination_enabled=True, new_application_id=lambda: "app-20261101-abc123")
    return TestClient(create_app(deps), follow_redirects=False, cookies={"ama_locale_v2": "ko"}), queue


def csrf(client, headers, path="/applications/app-1"):
    page = client.get(path, headers=headers).text
    return re.search(r'name="csrf" value="([0-9a-f]{64})"', page).group(1)


def decide(client, headers, token, path="/applications/app-1/decision", **fields):
    # 실제 폼처럼 화면이 렌더링한 state를 보낸다(없으면 서버가 409로 거절한다).
    page = client.get(path.removesuffix("/decision"), headers=headers).text
    shown = re.search(r'name="state" value="([^"]*)"', page)
    form = {"csrf": token, "decision": "approve", "amount_usd": "5000", "conditions": "", "reason": "",
            "state": shown[1] if shown else ""} | fields
    return client.post(path, data=form, headers=headers)


def test_healthz_needs_no_login(env):
    client, _ = env
    assert client.get("/healthz").json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/legacy", "/legacy/loans", "/legacy/borrower", "/legacy/grievances", "/legacy/ops"])
def test_legacy_routes_are_gone(path):
    from consolepreview.fixtures import build_deps

    client = TestClient(create_app(build_deps()), follow_redirects=False)
    assert client.get(path.removeprefix("/legacy") or "/").status_code == 200
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("path", ["/applications/krw-1", "/loans/krw-1", "/apply/krw-1", "/grievances/krw-1/grv-krw"])
def test_krw_records_are_not_served_on_detail_pages(path):
    from consolepreview.fixtures import build_deps
    from tests.console.test_privacy import FakePrivacy

    deps = build_deps()
    krw = {"id": "krw-1", "application_id": "krw-1", "applicant_id": "seller-bakery-20", "status": "approved",
           "source": "customer", "requested_amount_krw": 5_000_000, "received_at": "2026-11-03T09:00:00+09:00"}
    deps.store.docs["krw-1"] = krw
    deps.monitoring.loans["krw-1"] = dict(krw, amount_krw=5_000_000)
    deps.privacy = FakePrivacy([], [], [dict(id="grv-krw", grievance_id="grv-krw", application_id="krw-1",
                                             applicant_id="seller-bakery-20", status="pending_officer",
                                             record=dict(krw, policy={"max_amount_krw": 5_000_000}))])
    client = TestClient(create_app(deps), follow_redirects=False)
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("path", ["/", "/applications/rows", "/applications/app-1", "/applications/new"])
def test_pages_require_principal_and_console_role(env, path):
    client, _ = env
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"X-MS-CLIENT-PRINCIPAL": "garbage"}).status_code == 401
    assert client.get(path, headers=NO_ROLE).status_code == 403


def test_list_shows_recent_applications_with_polling(env):
    client, _ = env
    page = client.get("/", headers=AUDITOR_H)
    assert page.status_code == 200
    assert "app-1" in page.text and "app-2" in page.text
    assert 'hx-get="/applications/rows"' in page.text
    assert "새 신청" not in page.text
    assert "새 신청" in client.get("/", headers=OFFICER).text
    rows = client.get("/applications/rows", headers=AUDITOR_H)
    assert "app-1" in rows.text and "<html" not in rows.text


def test_home_lists_latest_20_but_counts_every_application(env, make_usd_doc):
    client, _ = env
    store = client.app.state.deps.store
    for i in range(3, 33):
        store.docs[f"app-{i}"] = make_usd_doc(id=f"app-{i}", application_id=f"app-{i}", status="approved")
    page = client.get("/", headers=AUDITOR_H).text
    assert page.count('<a href="/applications/app-') == 20
    assert "32건" in page and "승인 31 · 거절 0" in page
    assert client.get("/applications/rows", headers=AUDITOR_H).text.count('<a href="/applications/app-') == 20
    assert "모든 채널 포함" in page and "최근 5000건 기준" not in page


def test_home_counts_say_latest_n_when_status_rows_hit_the_cap(env, make_usd_doc, monkeypatch):
    client, _ = env
    monkeypatch.setattr("console.application_routes.STATUS_LIMIT", 2)
    client.app.state.deps.store.docs["app-2"] = make_usd_doc(id="app-2", application_id="app-2")
    page = client.get("/", headers=AUDITOR_H).text
    assert "최근 2건 기준" in page and "모든 채널 포함" not in page


def test_officer_sees_restored_names_and_decision_form(env):
    client, _ = env
    page = client.get("/applications/app-1", headers=OFFICER).text
    assert "빈스카페(대표 김대표)는 계절성이 있다" in page
    assert "김대표 개인이체" in page
    assert "[[PERSON_" not in page
    assert 'action="/applications/app-1/decision"' in page
    assert "M:dscr" in page and "1.8" in page


def test_auditor_sees_pseudonyms_and_no_decision_form(env):
    client, _ = env
    page = client.get("/applications/app-1", headers=AUDITOR_H).text
    assert "김대표" not in page and "빈스카페" not in page
    assert "[[PERSON_" in page
    assert "/decision" not in page and 'name="csrf"' not in page
    assert 'data-default-tab="tab-summary"' in page


def test_decision_tab_opens_for_officer_and_on_error_rerender(env):
    client, _ = env
    assert 'data-default-tab="tab-decision"' in client.get("/applications/app-1", headers=OFFICER).text
    assert 'data-default-tab="tab-summary"' in client.get("/applications/app-2", headers=OFFICER).text
    resp = decide(client, OFFICER, csrf(client, OFFICER), amount_usd="7000")
    assert resp.status_code == 422 and 'data-default-tab="tab-decision"' in resp.text
    assert "data-tab-reset" in resp.text
    assert "data-tab-reset" not in client.get("/applications/app-1", headers=OFFICER).text


def test_model_text_is_html_escaped(env, make_usd_doc):
    client, _ = env
    doc = make_usd_doc()
    doc["assessment"]["summary"] = '<script>alert(1)</script><img src=x onerror=alert(2)>'
    client.app.state.deps.store.docs["app-1"] = doc
    page = client.get("/applications/app-1", headers=OFFICER).text
    assert "<script>alert(1)" not in page and "<img src=x" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page


def test_unknown_application_shows_pending_page(env):
    client, _ = env
    page = client.get("/applications/app-20261101-abc123", headers=OFFICER)
    assert page.status_code == 404
    assert 'http-equiv="refresh"' in page.text


def test_officer_decision_is_sent_with_principal_as_officer(env):
    client, queue = env
    resp = decide(client, OFFICER, csrf(client, OFFICER), officer_id="spoofed", amount_usd="5,000")
    assert resp.status_code == 202
    assert queue.sent == [(
        "officer-decisions",
        {"application_id": "app-1", "decision": {**USD, "decision": "approve", "officer_id": "oid-officer",
                                                  "amount_cents": 500_000, "conditions": [], "reason": "",
                                                  "policy_override": False}},
    )]


def test_conditional_decision_is_retired_and_decline_drops_amount(env):
    client, queue = env
    token = csrf(client, MANAGER)
    resp = decide(client, MANAGER, token, decision="conditional", conditions="월별 매출 보고")
    assert resp.status_code == 422 and "조건부 승인은 더 이상 쓰지 않습니다" in resp.text
    assert queue.sent == []
    assert decide(client, MANAGER, token, decision="decline", reason="상환 여력 부족").status_code == 202
    assert queue.sent[-1][1]["decision"]["officer_id"] == "oid-manager"
    assert queue.sent[-1][1]["decision"]["amount_cents"] is None


def test_auditor_cannot_decide_or_submit(env):
    client, queue = env
    token = csrf(client, OFFICER)
    assert decide(client, AUDITOR_H, token).status_code == 403
    assert client.get("/applications/new", headers=AUDITOR_H).status_code == 403
    assert queue.sent == []


@pytest.mark.parametrize("token", ["", "0" * 64, None])
def test_decision_requires_csrf_token_of_same_user(env, token):
    client, queue = env
    if token is None:
        token = csrf(client, MANAGER)
    assert decide(client, OFFICER, token).status_code == 403
    assert queue.sent == []


def test_decision_over_policy_limit_is_rejected_before_queue(env):
    client, queue = env
    resp = decide(client, OFFICER, csrf(client, OFFICER), amount_usd="7000")
    assert resp.status_code == 422
    assert "amount_exceeds_policy" in resp.text or "한도" in resp.text
    assert queue.sent == []


@pytest.mark.parametrize("fields", [{"decision": "conditional"}, {"decision": "decline"}, {"amount_usd": "abc"},
                                    {"decision": "maybe"}])
def test_invalid_decisions_are_rejected(env, fields):
    client, queue = env
    assert decide(client, OFFICER, csrf(client, OFFICER), **fields).status_code == 422
    assert queue.sent == []


def test_decision_form_defaults_amount_to_requested(env):
    client, _ = env
    page = client.get("/applications/app-1", headers=OFFICER).text
    assert 'name="amount_usd" inputmode="decimal" value="8000"' in page
    assert "data-policy-blocked" not in page
    assert 'value="conditional"' not in page and 'name="conditions"' not in page


@pytest.fixture
def blocked(env, make_usd_doc):
    client, queue = env
    doc = make_usd_doc()
    doc["policy"] = {**doc["policy"], "decision": "ineligible", "max_amount_cents": 0}
    client.app.state.deps.store.docs["app-1"] = doc
    return client, queue


def test_policy_blocked_form_carries_confirm_hook(blocked):
    client, _ = blocked
    page = client.get("/applications/app-1", headers=OFFICER).text
    assert "data-policy-blocked" in page and 'name="policy_override"' in page
    assert '<script src="/static/decision.js" defer></script>' in page
    assert client.get("/static/decision.js").status_code == 200


def test_policy_blocked_approval_needs_override_confirmation(blocked):
    client, queue = blocked
    token = csrf(client, OFFICER)
    resp = decide(client, OFFICER, token, amount_usd="5000", reason="매출 소명")
    assert resp.status_code == 422 and "override_required" in resp.text
    assert queue.sent == []
    resp = decide(client, OFFICER, token, amount_usd="5000", reason="매출 소명", policy_override="1")
    assert resp.status_code == 202 and "정책 예외 승인" in resp.text
    assert queue.sent[-1][1]["decision"]["policy_override"] is True


def test_override_decision_is_labelled_on_detail(env, make_usd_doc):
    client, _ = env
    doc = make_usd_doc(status="approved")
    doc["officer_decision"] = {"decision": "approve", "officer_id": "oid-officer", **USD, "amount_cents": 500_000,
                               "conditions": [], "reason": "매출 소명", "policy_override": True, "at": "x"}
    client.app.state.deps.store.docs["app-1"] = doc
    assert "정책 예외 승인" in client.get("/applications/app-1", headers=OFFICER).text


def test_past_conditional_decision_still_renders(env, make_usd_doc):
    client, _ = env
    doc = make_usd_doc(status="conditionally_approved")
    doc["officer_decision"] = {"decision": "conditional", "officer_id": "oid-officer", **USD, "amount_cents": 500_000,
                               "conditions": ["월별 매출 보고"], "reason": "", "policy_override": False, "at": "x"}
    client.app.state.deps.store.docs["app-1"] = doc
    page = client.get("/applications/app-1", headers=OFFICER).text
    assert "조건부 승인" in page and "월별 매출 보고" in page


def test_decision_only_while_awaiting_officer(env):
    client, queue = env
    token = csrf(client, OFFICER)
    assert decide(client, OFFICER, token, path="/applications/app-2/decision").status_code == 409
    assert decide(client, OFFICER, token, path="/applications/nope/decision").status_code == 404
    assert queue.sent == []


def test_post_handlers_read_the_store_off_the_event_loop(env):
    import asyncio

    client, queue = env
    store = client.app.state.deps.store

    class OffLoopStore:
        def get(self, application_id):
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return store.get(application_id)
            raise AssertionError("blocking store read on the event loop")

    token = csrf(client, OFFICER)
    client.app.state.deps.store = OffLoopStore()
    assert decide(client, OFFICER, token).status_code == 202 and len(queue.sent) == 1


def test_form_must_be_urlencoded_and_small(env):
    client, queue = env
    token = csrf(client, OFFICER)
    resp = client.post("/applications/app-1/decision", content=json.dumps({"csrf": token}), headers=OFFICER
                       | {"content-type": "application/json"})
    assert resp.status_code == 415
    big = decide(client, OFFICER, token, reason="가" * 20_000)
    assert big.status_code == 413
    assert queue.sent == []


def test_new_application_is_enqueued_and_redirects(env):
    client, queue = env
    form_page = client.get("/applications/new", headers=OFFICER).text
    assert "seller-dailylook-01" in form_page and "seller-candle-05" not in form_page
    token = csrf(client, OFFICER, "/applications/new")
    resp = client.post("/applications", headers=OFFICER, data={
        "csrf": token, "applicant_id": "seller-dailylook-01", "requested_amount_usd": "10,000",
        "requested_tenor_months": "6"})
    assert resp.status_code == 303
    assert resp.headers["location"] == "/applications/app-20261101-abc123"
    (queue_name, sent), = queue.sent
    submitted_at = sent.pop("submitted_at")
    assert datetime.fromisoformat(submitted_at).tzinfo is not None
    assert (queue_name, sent) == ("applications-start", {
        "application_id": "app-20261101-abc123", "applicant_id": "seller-dailylook-01",
        "currency": "USD", "product_version": "usd-v1", "language": "en",
        "requested_amount_cents": 1_000_000, "requested_tenor_months": 6, "sla_hours": 24.0, "close_hours": 168.0,
        "source": "console"})


@pytest.mark.parametrize("fields", [{"requested_amount_usd": "0"}, {"requested_amount_usd": "10000001"},
                                    {"requested_tenor_months": "3"}, {"requested_tenor_months": "5"},
                                    {"requested_tenor_months": "13"}, {"applicant_id": ""}, {"requested_amount_usd": "lots"},
                                    {"requested_amount_usd": "99.99"}, {"applicant_id": "seller-unknown"}])
def test_new_application_validation(env, fields):
    client, queue = env
    token = csrf(client, OFFICER, "/applications/new")
    form = {"csrf": token, "applicant_id": "seller-dailylook-01",     "requested_amount_usd": "10000",
            "requested_tenor_months": "6"} | fields
    assert client.post("/applications", headers=OFFICER, data=form).status_code == 422
    assert client.post("/applications", headers=OFFICER, data=form | {"csrf": ""}).status_code == 403
    assert queue.sent == []


def test_security_headers_on_every_response(env):
    client, _ = env
    for resp in (client.get("/healthz"), client.get("/", headers=OFFICER), client.get("/")):
        csp = resp.headers["content-security-policy"]
        assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
        assert "script-src 'self' https://unpkg.com" in csp
        assert "form-action" not in csp
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["referrer-policy"] == "no-referrer"
    assert client.get("/applications/app-1", headers=OFFICER).headers["cache-control"] == "no-store"


def test_htmx_is_pinned_with_sri(env):
    client, _ = env
    page = client.get("/", headers=OFFICER).text
    assert 'src="https://unpkg.com/htmx.org@2.0.11/dist/htmx.min.js"' in page
    assert 'integrity="sha384-2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg"' in page
    assert 'href="/.auth/logout"' in page
    assert client.get("/static/console.css").status_code == 200


# ── 데모 모드(Easy Auth 끔): 운영자 IP만 허용하고 고정 데모 주체로 동작 ──

@pytest.fixture
def demo_env(make_usd_doc, usd_raw, key):
    from console.auth import Principal
    queue = FakeQueue()
    demo = Principal(user_id="demo-officer", name="데모 심사역", roles=frozenset({CREDIT_OFFICER}))
    deps = ConsoleDeps(store=FakeStore([make_usd_doc()]), raw=usd_raw, queue=queue, pseudonym_key=key,
                       usd_origination_enabled=True, new_application_id=lambda: "app-20261101-demo01", demo_principal=demo)
    return TestClient(create_app(deps), follow_redirects=False, cookies={"ama_locale_v2": "ko"}), queue


def test_demo_mode_acts_as_fixed_principal_without_easy_auth_header(demo_env):
    client, queue = demo_env
    page = client.get("/")
    assert page.status_code == 200
    assert "데모 모드" not in page.text and "demo-banner" not in page.text
    assert "/.auth/logout" not in page.text
    assert "빈스카페(대표 김대표)는 계절성이 있다" in client.get("/applications/app-1").text
    token = csrf(client, {}, "/applications/new")
    resp = client.post("/applications", data={"csrf": token, "applicant_id": "seller-dailylook-01",
                                              "requested_amount_usd": "5,000", "requested_tenor_months": "6"})
    assert resp.status_code == 303
    assert queue.sent[0][1]["application_id"] == "app-20261101-demo01"


def test_demo_mode_ignores_forged_principal_header(demo_env):
    client, _ = demo_env
    page = client.get("/", headers=principal(CREDIT_MANAGER, oid="oid-forged", name="위조")).text
    assert "데모 심사역" in page and "위조" not in page


def test_easy_auth_mode_has_no_demo_banner(env):
    client, _ = env
    page = client.get("/", headers=OFFICER).text
    assert "데모 모드" not in page and "/.auth/logout" in page


# ── 데모 로그인 화면(CONSOLE_DEMO_LOGIN): 장면용 로그인. 인증이 아니며 주체는 그대로 데모 주체 ──

DEMO_PW = secrets.token_urlsafe(16)  # 코드에 비밀번호 문자열을 남기지 않습니다(비밀 탐지 오탐 방지).


@pytest.fixture
def login_env(make_usd_doc, usd_raw, key):
    from console.auth import Principal
    now = {"t": datetime(2026, 11, 26, 9, 0, tzinfo=KST)}
    demo = Principal(user_id="demo-operator", name="데모 사용자", roles=frozenset({CREDIT_OFFICER}))
    deps = ConsoleDeps(store=FakeStore([make_usd_doc()]), raw=usd_raw, queue=FakeQueue(), pseudonym_key=key,
                       demo_principal=demo, demo_login=True, demo_password=DEMO_PW, clock=lambda: now["t"])
    client = TestClient(create_app(deps), follow_redirects=False, base_url="https://testserver",
                        cookies={"ama_locale_v2": "ko"})
    return client, now


def login_token(client):
    page = client.get("/login").text
    return re.search(r'name="login_csrf" value="([0-9a-f]{64})"', page).group(1)


def login(client, headers=None, **fields):
    form = {"username": "demo.officer", "password": DEMO_PW, "next": "/", "login_csrf": login_token(client)}
    return client.post("/login", data=form | fields, headers=headers)


def no_session_cookie(resp):
    return "ama_demo_session" not in resp.headers.get("set-cookie", "")


def test_demo_login_redirects_pages_to_login_with_next(login_env):
    client, _ = login_env
    resp = client.get("/applications/app-1?since=abc")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login?next=/applications/app-1%3Fsince%3Dabc"


def test_demo_login_page_prefills_demo_account(login_env):
    client, _ = login_env
    page = client.get("/login?next=/loans")
    assert page.status_code == 200
    assert 'value="demo.officer"' in page.text and 'name="password"' in page.text
    assert 'name="next" value="/loans"' in page.text and "sidebar" not in page.text


def test_demo_login_sets_cookie_and_returns_to_next(login_env):
    client, _ = login_env
    resp = login(client, next="/loans")
    assert resp.status_code == 303 and resp.headers["location"] == "/loans"
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith("ama_demo_session=")
    for attr in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=28800"):
        assert attr.lower() in cookie.lower()
    page = client.get("/")
    assert page.status_code == 200 and 'action="/logout"' in page.text and "/.auth/logout" not in page.text


def test_demo_login_page_sets_strict_login_csrf_cookie(login_env):
    client, _ = login_env
    cookie = client.get("/login").headers["set-cookie"]
    assert cookie.startswith("ama_login_csrf=")
    for attr in ("HttpOnly", "Secure", "SameSite=strict", "Path=/login"):
        assert attr.lower() in cookie.lower()


@pytest.mark.parametrize("tamper", ["missing", "bad_token", "no_cookie"])
def test_demo_login_rejects_cross_site_post(login_env, tamper):
    # 로그인 CSRF: 다른 사이트가 보낸 로그인 POST는 로그인 화면이 심은 쿠키와 폼 토큰이 짝을 이루지 않는다.
    client, _ = login_env
    form = {"username": "demo.officer", "password": "x", "next": "/", "login_csrf": login_token(client)}
    if tamper == "missing":
        form.pop("login_csrf")
    elif tamper == "bad_token":
        form["login_csrf"] = "0" * 64
    else:
        client.cookies.delete("ama_login_csrf")
    resp = client.post("/login", data=form)
    assert resp.status_code == 403 and "로그인 화면이 만료되었습니다" in resp.text
    assert no_session_cookie(resp)


@pytest.mark.parametrize("fields", [{"username": "someone"}, {"password": ""}])
def test_demo_login_rejects_wrong_input(login_env, fields):
    client, _ = login_env
    resp = login(client, **fields)
    assert resp.status_code == 422 and "아이디 또는 비밀번호가 올바르지 않습니다." in resp.text
    assert no_session_cookie(resp)


def test_demo_login_ignores_external_next(login_env):
    client, _ = login_env
    assert login(client, next="//evil.example").headers["location"] == "/"


def test_demo_login_expires_after_eight_hours(login_env):
    client, now = login_env
    login(client)
    now["t"] += timedelta(hours=8)
    assert client.get("/").status_code == 303


def test_demo_login_rejects_tampered_cookie(login_env):
    client, _ = login_env
    login(client)
    issued, sig = client.cookies["ama_demo_session"].split(".")
    client.cookies.delete("ama_demo_session")
    client.cookies.set("ama_demo_session", f"{int(issued) + 1}.{sig}")
    assert client.get("/").status_code == 303


def test_demo_login_htmx_gets_hx_redirect(login_env):
    client, _ = login_env
    resp = client.get("/applications/rows", headers={"HX-Request": "true"})
    assert resp.status_code == 401 and resp.headers["hx-redirect"] == "/login"


def test_demo_login_post_without_session_is_401(login_env):
    client, _ = login_env
    assert client.post("/applications", data={"csrf": "x"}).status_code == 401


def test_demo_logout_clears_cookie(login_env):
    client, _ = login_env
    login(client)
    resp = client.post("/logout", data={"csrf": csrf(client, {})})
    assert resp.status_code == 303 and resp.headers["location"] == "/login"
    assert client.get("/").status_code == 303


def test_demo_logout_needs_post_with_csrf(login_env):
    # 다른 사이트의 링크·이미지로 강제 로그아웃시키지 못하게 GET은 받지 않고, POST도 CSRF 토큰이 있어야 한다.
    client, _ = login_env
    login(client)
    assert client.get("/logout").status_code == 405
    assert client.post("/logout", data={"csrf": "0" * 64}).status_code == 403
    assert client.get("/").status_code == 200


def test_demo_login_guards_customer_and_leaves_health_open(login_env):
    client, _ = login_env
    assert client.get("/healthz").status_code == 200
    assert client.get("/apply").headers["location"].startswith("/login?next=")
    login(client)
    assert client.get("/apply").headers["location"] == "/borrower"  # customer()를 통과해 사업자 선택으로


def test_demo_login_without_password_is_closed(make_usd_doc, usd_raw, key):
    # 데모 로그인이 켜졌는데 비밀번호가 없으면 어떤 비밀번호로도 들어오지 못합니다(fail-closed).
    from console.auth import Principal
    demo = Principal(user_id="demo-operator", name="데모 사용자", roles=frozenset({CREDIT_OFFICER}))
    deps = ConsoleDeps(store=FakeStore([make_usd_doc()]), raw=usd_raw, queue=FakeQueue(), pseudonym_key=key,
                       demo_principal=demo, demo_login=True)
    client = TestClient(create_app(deps), follow_redirects=False, base_url="https://testserver",
                        cookies={"ama_locale_v2": "ko"})
    page = client.get("/login")
    assert page.status_code == 503 and "데모 비밀번호가 설정되지 않아" in page.text
    assert 'value="demo"' not in page.text and no_session_cookie(page)
    resp = client.post("/login", data={"username": "demo.officer", "password": "x", "next": "/"})
    assert resp.status_code == 503 and no_session_cookie(resp)
    for path in ("/", "/apply", "/borrower", "/applications/app-1"):
        assert client.get(path).status_code == 503
    assert client.post("/apply", data={}).status_code == 503
    assert client.get("/healthz").status_code == 200


def test_demo_login_page_in_english(login_env):
    client, _ = login_env
    client.cookies.set("ama_locale_v2", "en")
    page = client.get("/login").text
    assert "Sign in" in page and "아이디" not in page


def test_demo_password_required_when_configured(make_usd_doc, usd_raw, key):
    # WAF IP 규칙을 끈 테스트 기간: 설정된 비밀번호와 같아야 들어오고, 화면에 미리 채우지 않습니다.
    from console.auth import Principal
    demo = Principal(user_id="demo-operator", name="데모 사용자", roles=frozenset({CREDIT_OFFICER}))
    pw = secrets.token_urlsafe(16)  # 코드에 비밀번호 문자열을 남기지 않습니다(비밀 탐지 오탐 방지).
    deps = ConsoleDeps(store=FakeStore([make_usd_doc()]), raw=usd_raw, queue=FakeQueue(), pseudonym_key=key,
                       demo_principal=demo, demo_login=True, demo_password=pw)
    client = TestClient(create_app(deps), follow_redirects=False, base_url="https://testserver",
                        cookies={"ama_locale_v2": "ko"})
    page = client.get("/login").text
    assert 'value="demo"' not in page and "데모 비밀번호는 운영자에게 받으세요." in page
    for wrong in ("x", "demo", pw[:-1], pw + "x", ""):
        resp = login(client, password=wrong)
        assert resp.status_code == 422 and no_session_cookie(resp)
    assert client.get("/").status_code == 303
    for path in ("/apply", "/borrower"):  # 고객 화면도 비밀번호 없이 열리면 안 됩니다.
        assert client.get(path).headers["location"].startswith("/login?next=")
    assert client.post("/apply", data={}).status_code == 401
    resp = login(client, password=pw)
    assert resp.status_code == 303 and resp.headers["set-cookie"].startswith("ama_demo_session=")
    assert client.get("/").status_code == 200
    assert client.get("/apply").headers["location"] == "/borrower"


def test_login_routes_absent_when_demo_login_off(env, demo_env):
    for client, headers in ((env[0], OFFICER), (demo_env[0], {})):
        assert client.get("/login").status_code == 404
        assert client.post("/logout").status_code == 404
        assert 'action="/logout"' not in client.get("/", headers=headers).text


def test_demo_login_limits_failed_attempts_per_client(login_env):
    # 데모 비밀번호 대입 방지: 같은 클라이언트(App Gateway가 넘긴 X-Forwarded-For 첫 주소)의 실패가 10분에 10번이면 막는다.
    client, now = login_env
    attacker = {"X-Forwarded-For": "203.0.113.7:51000, 10.0.0.4"}
    for _ in range(10):
        assert login(client, headers=attacker, password="").status_code == 422
    blocked = login(client, headers=attacker)
    assert blocked.status_code == 429 and "로그인 시도가 너무 많습니다" in blocked.text
    assert no_session_cookie(blocked)
    assert login(client, headers={"X-Forwarded-For": "198.51.100.2"}).status_code == 303
    now["t"] += timedelta(minutes=10)
    assert login(client, headers=attacker).status_code == 303


def test_demo_session_ends_when_demo_password_changes(make_usd_doc, usd_raw, key):
    from console.auth import Principal
    demo = Principal(user_id="demo-operator", name="데모 사용자", roles=frozenset({CREDIT_OFFICER}))

    def console(password):
        deps = ConsoleDeps(store=FakeStore([make_usd_doc()]), raw=usd_raw, queue=FakeQueue(), pseudonym_key=key,
                           demo_principal=demo, demo_login=True, demo_password=password)
        return TestClient(create_app(deps), follow_redirects=False, base_url="https://testserver",
                          cookies={"ama_locale_v2": "ko"})

    old, new = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    first = console(old)
    assert login(first, password=old).status_code == 303
    session = first.cookies["ama_demo_session"]
    for password, status in ((old, 200), (new, 303)):
        other = console(password)
        other.cookies.set("ama_demo_session", session)
        assert other.get("/").status_code == status


def test_decision_sent_page_forwards_to_detail_until_the_decision_lands(env, make_usd_doc):
    client, _ = env
    resp = decide(client, OFFICER, csrf(client, OFFICER))
    m = re.search(r'http-equiv="refresh" content="1;url=(/applications/app-1\?since=[0-9a-f]{12})"', resp.text)
    assert m, resp.text
    waiting = client.get(m.group(1), headers=OFFICER).text
    assert re.search(r'content="10;url=/applications/app-1\?since=[0-9a-f]{12}&amp;n=1"', waiting)
    assert "반영을 기다리는 중" in waiting and "10초마다" in waiting
    assert 'http-equiv="refresh"' in client.get(m.group(1) + "&n=11", headers=OFFICER).text
    assert 'http-equiv="refresh"' not in client.get(m.group(1) + "&n=12", headers=OFFICER).text
    client.app.state.deps.store.docs["app-1"] = make_usd_doc(status="approved")
    landed = client.get(m.group(1), headers=OFFICER).text
    assert 'http-equiv="refresh"' not in landed and "반영을 기다리는 중" not in landed


def test_decision_form_is_locked_while_the_sent_decision_is_pending(env):
    client, _ = env
    fresh = client.get("/applications/app-1", headers=OFFICER).text
    assert '<button type="submit">결정 보내기</button>' in fresh and "data-decision-form" in fresh
    assert '<script src="/static/decision.js" defer></script>' in fresh
    resp = decide(client, OFFICER, csrf(client, OFFICER))
    url = re.search(r'content="1;url=(/applications/app-1\?since=[0-9a-f]{12})"', resp.text).group(1)
    waiting = client.get(url, headers=OFFICER).text
    assert '<button type="submit" disabled>결정 반영 대기 중</button>' in waiting
    assert '<textarea name="reason" rows="3" disabled>' in waiting and 'value="decline" disabled>' in waiting


def test_second_decision_on_the_same_document_is_rejected(env, make_usd_doc):
    client, queue = env
    assert decide(client, OFFICER, csrf(client, OFFICER)).status_code == 202
    second = decide(client, MANAGER, csrf(client, MANAGER), decision="decline", reason="상환 여력 부족")
    assert second.status_code == 409 and second.headers["content-type"].startswith("text/html")
    assert "이미 다른 결정이 접수되었습니다" in second.text
    assert '<button type="submit" disabled>결정 반영 대기 중</button>' in second.text
    assert '<button type="submit" disabled>결정 반영 대기 중</button>' in client.get(
        "/applications/app-1", headers=MANAGER).text
    assert len(queue.sent) == 1
    # 오케스트레이터가 첫 결정을 거부해 문서가 바뀌면 다시 결정할 수 있다.
    doc = make_usd_doc()
    doc["decision_attempts"] = [{"at": "2026-11-01T09:00:00+09:00", "error": "amount_exceeds_policy"}]
    client.app.state.deps.store.docs["app-1"] = doc
    assert decide(client, MANAGER, csrf(client, MANAGER), decision="decline", reason="x").status_code == 202
    assert len(queue.sent) == 2


def test_decision_pending_is_app_local(env):
    first, first_queue = env
    second_queue = FakeQueue()
    second = TestClient(create_app(replace(first.app.state.deps, queue=second_queue)))

    assert decide(first, OFFICER, csrf(first, OFFICER)).status_code == 202
    assert len(first_queue.sent) == 1 and second_queue.sent == []
    assert decide(first, MANAGER, csrf(first, MANAGER), decision="decline", reason="상환 여력 부족").status_code == 409
    assert decide(second, MANAGER, csrf(second, MANAGER), decision="decline", reason="상환 여력 부족").status_code == 202
    assert len(first_queue.sent) == len(second_queue.sent) == 1
    assert first_queue.sent[0][1]["decision"]["decision"] == "approve"
    assert second_queue.sent[0][1]["decision"]["decision"] == "decline"


def test_decision_from_a_stale_page_is_rejected(env, make_usd_doc):
    client, queue = env
    page = client.get("/applications/app-1", headers=OFFICER).text
    state = re.search(r'name="state" value="([0-9a-f]{12})"', page).group(1)
    token = csrf(client, OFFICER)
    doc = make_usd_doc()
    doc["decision_attempts"] = [{"at": "2026-11-01T09:00:00+09:00", "error": "amount_exceeds_policy"}]
    client.app.state.deps.store.docs["app-1"] = doc
    resp = decide(client, OFFICER, token, state=state, reason="재검토")
    assert resp.status_code == 409 and "신청 상태가 바뀌었습니다" in resp.text and "재검토" in resp.text
    assert queue.sent == []
    fresh = re.search(r'name="state" value="([0-9a-f]{12})"', resp.text).group(1)
    assert fresh != state and decide(client, OFFICER, token, state=fresh).status_code == 202


def test_decision_without_state_is_rejected(env):
    client, queue = env
    token = csrf(client, OFFICER)
    form = {"csrf": token, "decision": "approve", "amount_usd": "5000", "conditions": "", "reason": ""}
    resp = client.post("/applications/app-1/decision", data=form, headers=OFFICER)
    assert resp.status_code == 409 and "신청 상태가 바뀌었습니다" in resp.text
    assert queue.sent == []


def test_application_detail_pages_refresh_every_ten_seconds(env, make_usd_doc):
    client, _ = env
    client.app.state.deps.store.docs["app-1"] = make_usd_doc(status="received")
    assert '<meta http-equiv="refresh" content="10">' in client.get("/applications/app-1", headers=OFFICER).text
    pending = client.get("/applications/app-9", headers=OFFICER).text
    assert '<meta http-equiv="refresh" content="10;url=/applications/app-9?n=1">' in pending and "10초마다" in pending
    assert 'hx-trigger="every 3s"' in client.get("/", headers=OFFICER).text


def test_unknown_application_stops_refreshing_after_watch_limit(env):
    client, _ = env
    assert 'content="10;url=/applications/app-9?n=12"' in client.get("/applications/app-9?n=11", headers=OFFICER).text
    stopped = client.get("/applications/app-9?n=12", headers=OFFICER)
    assert stopped.status_code == 404 and 'http-equiv="refresh"' not in stopped.text
    assert "자동 새로 고침을 멈췄습니다" in stopped.text and "10초마다" not in stopped.text


def test_list_shows_business_name_to_deciders_and_id_to_auditors(env):
    client, _ = env
    rows = client.get("/applications/rows", headers=OFFICER).text
    assert "Seongsu Daily Look" in rows and "seller-dailylook-01" in rows
    assert "Seongsu Daily Look" not in client.get("/applications/rows", headers=AUDITOR_H).text
    assert "Seongsu Daily Look" in client.get("/applications/app-1", headers=OFFICER).text


def test_detail_shows_gateway_block_badge(env, make_usd_doc):
    client, _ = env
    assert "AI 게이트웨이" not in client.get("/applications/app-1", headers=OFFICER).text
    doc = make_usd_doc()
    doc["steps"] = [*(doc.get("steps") or []), {
        "step": "assemble", "outcome": "degraded", "started_at": "2026-11-05T01:00:00+00:00",
        "ended_at": "2026-11-05T01:00:05+00:00", "duration_ms": 5000, "agent": True,
        "usage": [{"model": "gpt-5.4-mini", "input_tokens": 0, "output_tokens": 0, "calls": 1,
                   "gateway": "content_blocked"}],
    }]
    client.app.state.deps.store.docs["app-1"] = doc
    page = client.get("/applications/app-1", headers=OFFICER).text
    assert "<dt>AI 게이트웨이</dt>" in page and "콘텐츠 차단 · 데이터 수집" in page


def test_summary_tab_shows_officer_decision_once_decided(env, make_usd_doc):
    client, _ = env
    assert "summary-officer" not in client.get("/applications/app-1", headers=OFFICER).text
    doc = make_usd_doc(status="approved")
    doc["officer_decision"] = {"decision": "approve", **USD, "amount_cents": 500_000, "officer_id": "o1", "conditions": [],
                               "reason": "", "policy_override": False, "at": "2026-11-09T05:00:00+00:00"}
    client.app.state.deps.store.docs["app-1"] = doc
    page = client.get("/applications/app-1", headers=OFFICER).text
    card = page[page.index('id="tab-summary"'):page.index('id="tab-cashflow"')]
    assert 'class="card summary-officer"' in card and "심사역 결정" in card and ">승인<" in card
    assert "신청 금액" in card and "승인 금액" in card and "<strong>$5000</strong>" in card


def test_detail_shows_kst_times_and_decision_label(env, make_usd_doc):
    client, _ = env
    doc = make_usd_doc(status="approved", received_at="2026-10-31T00:00:00+00:00")
    doc["sla"] = {**doc["sla"], "deadline": "2026-11-01T00:00:00Z"}
    doc["officer_decision"] = {"decision": "approve", **USD, "amount_cents": 500_000, "officer_id": "o1", "conditions": [],
                               "reason": "", "policy_override": False, "at": "2026-11-09T05:00:00+00:00"}
    client.app.state.deps.store.docs["app-1"] = doc
    page = client.get("/applications/app-1", headers=OFFICER).text
    assert "<dd>2026-10-31 09:00 KST</dd>" in page and "<dd>2026-11-01 09:00</dd>" in page
    assert "마감 2026-11-01 09:00" in page and "T00:00:00" not in page
    tab = page[page.index('id="tab-decision"'):]
    assert "승인 · $5000" in tab and "approve ·" not in tab


def test_escalated_detail_shows_undecided_close_time(env, make_usd_doc):
    client, _ = env
    doc = make_usd_doc(status="escalated")
    doc["sla"] = {"hours": 24, "close_hours": 168, "deadline": "2026-11-08T00:00:00Z", "escalated": True}
    client.app.state.deps.store.docs["app-1"] = doc
    page = client.get("/applications/app-1", headers=OFFICER).text
    assert "<dt>미결 종료 예정</dt><dd>2026-11-08 09:00 (SLA 초과)</dd>" in page


def test_detail_labels_expiry_withdrawal_as_consent_expired(env, make_usd_doc):
    client, _ = env
    doc = make_usd_doc(status="withdrawn")
    doc["withdrawal"] = {"consent_id": "c-1", "requested_by": "system", "at": "2026-11-08T00:00:00Z",
                         "reason": "consent_expired"}
    client.app.state.deps.store.docs["app-1"] = doc
    page = client.get("/applications/app-1", headers=OFFICER).text
    assert "<dt>동의 만료</dt><dd>c-1 · system · 2026-11-08 09:00</dd>" in page


@pytest.mark.parametrize("withdrawal, label", [
    ({"reason": "consent_expired"}, "만료 종료"),
    ({"reason": "consent_purpose_ended"}, "목적 종료"),
    ({"reason": "consent_missing"}, "무동의 종료"),
    ({"reason": "consent_revoked"}, "철회 종료"),
    ({"reason": "unknown_reason"}, "철회 종료"),
    (None, "철회 종료"),
])
def test_withdrawn_status_label_follows_withdrawal_reason(env, make_usd_doc, withdrawal, label):
    client, _ = env
    doc = make_usd_doc(status="withdrawn")
    doc["timeline"].append({"status": "withdrawn", "at": "2026-11-08T00:00:00Z"})
    if withdrawal:
        doc["withdrawal"] = {"consent_id": "c-1", "requested_by": "system", "at": "2026-11-08T00:00:00Z", **withdrawal}
    client.app.state.deps.store.docs["app-1"] = doc
    span = f'<span class="status s-withdrawn">{label}</span>'
    detail = client.get("/applications/app-1", headers=OFFICER).text
    assert f"app-1 {span}" in detail and f"<li>{span} 2026-11-08 09:00</li>" in detail
    assert f"<td>{span}</td>" in client.get("/applications/rows", headers=OFFICER).text


@pytest.mark.parametrize("configured", [True, False])
def test_main_exports_otel_only_when_monitor_is_on(monkeypatch, configured):
    import importlib
    import logging
    import sys

    import console.adapters
    import console.app
    import shared.otel

    seen = {}
    monkeypatch.setattr(shared.otel, "configure_monitor", lambda name, **kw: seen.update(name=name, **kw) or configured)
    monkeypatch.setattr(shared.otel, "instrument_fastapi", lambda app, **kw: seen.setdefault("app", app))
    monkeypatch.setattr(console.adapters, "build_deps", lambda: "deps")
    monkeypatch.setattr(console.app, "create_app", lambda deps: ("app", deps))
    chat = logging.getLogger("console.chat")
    handlers = list(chat.handlers)
    sys.modules.pop("console.main", None)
    try:
        module = importlib.import_module("console.main")
    finally:
        sys.modules.pop("console.main", None)
        chat.handlers[:] = handlers
    assert seen["name"] == "console" and seen["fastapi_auto"] is False
    assert module.app == ("app", "deps")
    assert (seen.get("app") is module.app) is configured