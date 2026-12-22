import json
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import console
from console.adapters import CosmosApplications
from console.adapters import CosmosMonitoring, CosmosOps, CosmosPrivacy
from console.app import create_app, state_tag
from console.auth import AUDITOR, Principal
from console.monitoring import load_monitoring_raw, loan_view, signal_metrics
from consolepreview import fixtures
from journey.driver import parse_decision, parse_start, start_payload
from journey.validation import validate_officer_decision
from shared.contracts import USD_V1
from opsmetrics.insights import decision_funnel
from opsjob.azure import CosmosRuns


USD = USD_V1.model_dump()
SELLER = "seller-bakery-20"
DOC = dict(USD, id="usd-first", application_id="usd-first", applicant_id=SELLER,
           requested_amount_cents=500001, requested_tenor_months=6, updated_at="2026-01-01",
           source="customer", status="awaiting_officer",
           policy=dict(USD, decision="eligible", max_amount_cents=600000))


class QueryContainer:
    """Execute the production WHERE/order/limit against mixed local documents."""

    def __init__(self, docs):
        self.docs = docs

    def query_items(self, query, parameters=(), **kwargs):
        db = sqlite3.connect(":memory:")
        for name, fn in (("IS_DEFINED", lambda v: v is not None), ("IS_STRING", lambda v: isinstance(v, str)),
                         ("IS_NUMBER", lambda v: isinstance(v, int)), ("STARTSWITH", lambda x, p: x.startswith(p))):
            db.create_function(name, fn.__code__.co_argcount, fn)
        db.execute("create table records (doc text)")
        db.executemany("insert into records values (?)", [(json.dumps(d),) for d in self.docs])
        tail = query.split(" FROM c", 1)[1]
        tail = re.sub(r"c\.(\w+)", r"json_extract(doc, '$.\1')", tail)
        limit = " LIMIT @limit" if "TOP @limit" in query else ""
        try:
            return [json.loads(v) for v, in db.execute("SELECT doc FROM records" + tail + limit,
                    {p["name"][1:]: p["value"] for p in parameters})]
        finally:
            db.close()


def test_old_records_do_not_crowd_usd_home_before_limit():
    old = [dict(id=f"old-{n}", applicant_id=SELLER, requested_amount_krw=4000000,
                   status="approved", updated_at="2026-11-24") for n in range(100)]
    deps = fixtures.build_deps()
    deps.store = CosmosApplications(QueryContainer([*old, DOC]))
    client = TestClient(create_app(deps))
    home = client.get("/").text
    assert "usd-first" in home and "old-0" not in home and "$5000" in home
    assert "Daejeon Bakery" in home
    assert [x["status"] for x in deps.store.list_status_rows()] == ["awaiting_officer"]


def token(html):
    return re.search(r'name="csrf" value="([^"]+)"', html)[1]


def state(html):
    return re.search(r'name="state" value="([^"]+)"', html)[1]


def detail_panels(html):
    tabs = re.findall(r'role="tab" aria-controls="(tab-[a-z]+)"', html)
    assert len(tabs) == 8
    parts = re.split(r'<section id="(tab-[a-z]+)"[^>]*role="tabpanel"[^>]*>', html)
    assert tabs == parts[1::2] == ["tab-" + name for name in
        ("summary", "cashflow", "marketplace", "policy", "opinion", "evidence", "consent", "decision")]
    return dict(zip(tabs, parts[2::2], strict=True))


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_auditor_masks_case_display_alias_in_officer_text(lang, make_usd_doc, fake_raw, raw_profile):
    deps = fixtures.build_deps()
    source, alias = "해운대뷰티랩", "Haeundae Beauty Lab"
    decision = {"decision": "approve", "reason": f"Checked {source} and {alias}.",
                "conditions": [f"Contact {alias.upper()}."]}
    doc = make_usd_doc("approved", officer_decision=decision, applicant_id="seller-bakery-20")
    deps.store.docs[doc["id"]] = doc
    deps.raw = fake_raw({("consent-c-1", "profile.json"): dict(raw_profile, **USD_V1.model_dump(),
                                                               applicant_id=doc["applicant_id"], business_name=source),
                         ("consent-c-1", "transactions.json"): []})
    client = TestClient(create_app(deps))
    url = f"/applications/{doc['id']}?lang={lang}"
    officer = detail_panels(client.get(url).text)["tab-decision"]
    assert decision["reason"] in officer and decision["conditions"][0] in officer
    deps.demo_principal = Principal("auditor", "Auditor", frozenset({AUDITOR}))
    html = client.get(url).text
    assert source not in html and alias.casefold() not in html.casefold()
    panel = detail_panels(html)["tab-decision"]
    assert "Checked [[BIZNAME_" in panel and "Contact [[BIZNAME_" in panel


def test_archived_transaction_changes_current_evidence_not_published_review(make_usd_doc, usd_raw):
    deps = fixtures.build_deps()
    raw = usd_raw
    doc = make_usd_doc()
    doc["assessment"]["claims"] = [{"text": "Reviewed transfer.", "txn_ids": ["tx-archived"], "metric_ids": []}]
    doc["assessment"]["officer_checks"] = []
    deps.store.docs[doc["id"]] = doc
    deps.raw = raw
    raw.blobs[("consent-c-1", "transactions.json")][0]["txn_id"] = "tx-archived"
    client = TestClient(create_app(deps))
    url = f"/applications/{doc['id']}?lang=en"
    before = detail_panels(client.get(url).text)
    assert ">1/1<" in before["tab-opinion"] and "All evidence verified" in before["tab-opinion"]
    assert "tx-archived" in before["tab-evidence"]
    raw.blobs.clear()
    after = detail_panels(client.get(url).text)
    assert ">0/1<" in after["tab-opinion"] and "All evidence verified" not in after["tab-opinion"]
    assert "Reviewed transfer." in after["tab-opinion"] and ">Passed<" in after["tab-opinion"]
    assert "Source data for the cited transactions is unavailable." in after["tab-evidence"]


@pytest.mark.parametrize("record", [{}, {"penalties": None}, {"penalties": []}])
def test_usd_penalties_unknown_is_not_explicit_empty(record):
    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc["underwriting"]["marketplace"] = {"available": True, "mkt_days_since_suspension": 15, **record}
    doc["underwriting"]["features"]["mkt_days_since_suspension"] = 15
    panels = detail_panels(TestClient(create_app(deps)).get(f"/applications/{doc['id']}?lang=en").text)
    if record.get("penalties") == []:
        assert "No penalties." in panels["tab-marketplace"]
    else:
        assert "No penalties." not in panels["tab-marketplace"]
        assert "Penalty history is unavailable." in panels["tab-marketplace"]
    assert "15" in panels["tab-cashflow"] and "mkt_days_since_suspension" in panels["tab-cashflow"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_shared_detail_navigation_and_native_values(lang, fake_raw, raw_profile):
    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc.update(requested_amount_cents=499975, status="awaiting_officer", officer_decision=None,
               consent={"consent_id": "c-1"}, sla={"deadline": "2026-11-03T09:00:00Z"},
               timeline=[{"status": "received", "at": "2026-11-03T08:00:00Z"}])
    doc["underwriting"].update(signals={"new_installment_cents": 11151}, marketplace={"available": True,
        "platforms": [{"platform": "coupang", "pending_settlement_cents": 87650, "rating": 4.7}]})
    doc["assessment"].update(claims=[{"text": "Stable receipts.", "txn_ids": ["tx-1"],
        "metric_ids": ["S:2026-10:revenue_cents", "P:max_amount_cents"]}], officer_checks=[
        {"text": "Check delayed deposits.", "metric_ids": ["P:max_amount_cents"], "supported": True}],
        counterfactuals=[{"metric_id": "M:avg_monthly_inflow_cents", "current": 35000.0,
                          "target": 40000.0, "explanation": "More deposits would improve coverage."}])
    deps.raw = fake_raw({("consent-c-1", "profile.json"): dict(raw_profile, **USD, representative_name="Yun Boksun"),
        ("consent-c-1", "transactions.json"): [dict(USD, txn_id="tx-1", booked_on="2026-10-02",
            amount_cents=33151, balance_after_cents=44444, description="Yun Boksun transfer",
            txn_type_code="TRANSFER_IN")]})
    deps.chat = object()  # The GET renders the assistant; it must not invoke it.
    client = TestClient(create_app(deps))
    path = f"/applications/{doc['id']}?lang={lang}"
    html = client.get(path).text
    panes = detail_panels(html)
    assert "2026-11-03 17:00" in html and "SLA" in html and 'data-default-tab="tab-decision"' in html
    assert ("Timeline" if lang == "en" else "타임라인") in html
    assert "$5000" in panes["tab-summary"] and "$6000" in panes["tab-summary"] and "summary-officer" not in html
    assert "class=\"chart columns\"" in panes["tab-cashflow"]
    for value in ("$16527", "$8000", "$185", "$112", "$297"):
        assert value in panes["tab-cashflow"]
    assert "$877" in panes["tab-marketplace"] and "Coupang" in panes["tab-marketplace"]
    assert "usd-v1" in panes["tab-policy"] and "$6000" in panes["tab-policy"]
    for value in ("Stable receipts.", "Check delayed deposits.", "More deposits would improve coverage.",
                  "$16527", "$6000", "$350", "$400", "+$50", 'href="#tab-evidence"'):
        assert value in panes["tab-opinion"]
    opinion_text = re.sub("<[^>]+>", "", panes["tab-opinion"])
    for cited_id in ("S:2026-10:revenue_cents", "P:max_amount_cents", "M:avg_monthly_inflow_cents"):
        assert cited_id in opinion_text  # On touch screens tooltips alone cannot identify the source.
    assert "Yun Boksun transfer" in panes["tab-evidence"] and "$332" in panes["tab-evidence"]
    assert "restored" in panes["tab-consent"]
    assert 'value="4999.75"' in panes["tab-decision"] and "data-officer-chat" in panes["tab-decision"]
    assert "₩" not in html
    doc.update(status="approved", officer_decision=dict(USD, decision="approve", amount_cents=440050,
               reason="Checked Yun Boksun deposits.", conditions=["Contact Yun Boksun."]))
    decided = detail_panels(client.get(path).text)
    assert "$4401" in decided["tab-summary"] and "Checked Yun Boksun deposits." in decided["tab-decision"]
    deps.demo_principal = Principal("audit", "Auditor", frozenset({AUDITOR}))
    masked = client.get(path).text
    assert "Yun Boksun" not in masked and "Daejeon Bakery" not in masked and "data-decision-form" not in masked
    assert "$332" in detail_panels(masked)["tab-evidence"] and "[[PERSON_" in masked
    deps.raw.blobs.clear()
    deleted = client.get(path).text
    assert "Yun Boksun" not in deleted
    evidence = detail_panels(deleted)["tab-evidence"]
    assert "$332" not in evidence and ("unavailable" if lang == "en" else "자료가 없습니다") in evidence
    doc.update(status="awaiting_officer", officer_decision=None)
    assert "data-decision-form" not in detail_panels(client.get(path).text)["tab-decision"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_last_review_attempt_shows_outcomes_without_rejected_material(lang):
    app_id = "preview-usd-bakery"
    deps = fixtures.build_deps()
    doc = deps.store.docs[app_id]
    doc["assessment_run"] = {"rounds": [
        {"round": 1, "grounding_issues": ["PRIVATE-GROUND", "PRIVATE-GROUND-2"],
         "analyst": {"tool_calls": [{"name": "PRIVATE-TOOL", "arguments": {"q": "PRIVATE-ARG"}}]}},
        {"round": 2, "grounding_issues": [], "reviewer": {}, "review_issues": ["PRIVATE-REVIEW"]},
        {"round": 3, "grounding_issues": [], "reviewer": {}, "review_issues": [],
         "contract_issues": ["PRIVATE-CONTRACT"]}]}
    doc["assessment"].update(summary="PRIVATE-DRAFT", review={"passed": False})
    doc.update(status="failed", error={"stage": "assess_credit", "message": "PRIVATE-ERROR"})
    client = TestClient(create_app(deps))
    path = f"/applications/{app_id}?lang={lang}"
    html = client.get(path).text
    assert "PRIVATE-" not in html
    opinion = detail_panels(html)["tab-opinion"]
    assert ("No opinion" if lang == "en" else "의견 없음") in opinion
    rows = re.findall(r"<tr><td>([123])</td>(.*?)</tr>", opinion, re.S)
    assert [n for n, _ in rows] == ["1", "2", "3"]
    labels = ("Evidence fix requested", "Review issues", "Validation failed") if lang == "en" else (
        "근거 보완 요청", "검토 지적", "형식 검증 실패")
    assert all(label in row for label, (_, row) in zip(labels, rows, strict=True))
    assert ("Problems: 2" if lang == "en" else "문제 2건") in rows[0][1]
    assert ("Issues: 1" if lang == "en" else "지적 1건") in rows[1][1]
    doc["assessment"].update(summary="Reviewed summary.", review={"passed": True, "rounds": 3})
    doc["assessment_run"]["rounds"][-1].pop("contract_issues")
    doc.update(status="awaiting_officer", error=None)
    html = client.get(path).text
    assert "PRIVATE-" not in html
    opinion = detail_panels(html)["tab-opinion"]
    assert "Reviewed summary." in opinion
    assert re.search(r'<tr><td>3</td>.*?badge-green[^>]*>(Passed|통과)<', opinion, re.S)


def test_retry_without_a_returned_record_does_not_show_previous_attempt():
    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc.update(status="failed", assessment=None, assessment_run={"error": "The opinion did not pass.",
        "rounds": [{"round": 1, "grounding_issues": ["PRIVATE-REJECTION"]}]},
        steps=[{"step": "assess", "outcome": "failed", "detail": "The"}])
    client = TestClient(create_app(deps))
    path = f"/applications/{doc['id']}?lang=en"
    assert "Evidence fix requested" in detail_panels(client.get(path).text)["tab-opinion"]
    # A thrown retry records the exception type in steps without replacing assessment_run.
    doc["steps"].append({"step": "assess", "outcome": "failed", "detail": "RuntimeError"})
    html = client.get(path).text
    assert "No opinion" in detail_panels(html)["tab-opinion"]
    assert "Evidence fix requested" not in html and "PRIVATE-REJECTION" not in html


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_monthly_expense_readouts_use_average_not_sum_and_handle_missing_installment(lang):
    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc["underwriting"]["monthly"] = [dict(month=m, revenue_cents=10000, operating_out_cents=cost,
        debt_service_cents=0, owner_draw_cents=0) for m, cost in (("2026-09", 12050), ("2026-10", 12249))]
    html = TestClient(create_app(deps)).get(f"/applications/{doc['id']}?lang={lang}").text
    cash = detail_panels(html)["tab-cashflow"]
    donut = re.search(r'<svg class="chart donut".*?</svg>', cash, re.S)[0]
    assert re.search(r"<title>[^<]+\$121 \(100(?:\.0)?%\)</title>", donut) and ">$121</text>" in donut
    assert "$21" in cash and "0/0" not in cash and "₩" not in cash
    assert ("Insufficient data" if lang == "en" else "데이터 부족") in cash
    assert ("could not be verified" if lang == "en" else "산출 근거를 확인할 수 없습니다") in html


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_verified_limit_from_policy_tab_and_exact_amount_on_error(lang):
    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc.update(status="escalated", officer_decision=None, requested_amount_cents=500051,
               sla={"deadline": "2026-11-02T00:00:00Z", "escalated": True})
    doc["underwriting"]["features"].update(application_id=doc["id"], dscr=1.8, cash_buffer_days=45,
        revenue_volatility=0.2, tax_bank_match_ratio=.95, months_of_history=12, business_age_months=30,
        industry="retail", region="Seoul", avg_monthly_inflow_cents=274169, requested_amount_cents=500051,
        requested_tenor_months=6)
    doc["policy"].update(max_amount_cents=410000, rate_band="B", reason_codes=[])
    doc["assessment"]["recommendation"] = "decline"
    client = TestClient(create_app(deps))
    path = f"/applications/{doc['id']}"
    html = client.get(path + f"?lang={lang}").text
    panes = detail_panels(html)
    assert 'href="#tab-summary"' in panes["tab-policy"] and "$4100" in panes["tab-policy"]
    for value in ("$4100", "$4113", "$10000", "$100", "$5001"):
        assert value in panes["tab-summary"]
    assert ("request exceeds" if lang == "en" else "신청액이 정책 한도를 초과") in panes["tab-opinion"]
    assert "SLA" in html and "2026-11-02 09:00" in html and 'value="5000.51"' in panes["tab-decision"]
    resp = client.post(path + "/decision", data=dict(csrf=token(html), state=state(html), decision="approve",
                                                     amount_usd="4150.37", reason="Reviewed"))
    assert resp.status_code == 422 and not deps.queue.sent
    assert 'data-default-tab="tab-decision" data-tab-reset' in resp.text
    assert 'value="4150.37"' in detail_panels(resp.text)["tab-decision"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_in_progress_usd_without_evidence_refreshes_and_keeps_monthly_empty_state(lang):
    deps = fixtures.build_deps()
    deps.store.docs[DOC["id"]] = dict(DOC, policy=None, status="received")
    html = TestClient(create_app(deps)).get(f"/applications/usd-first?lang={lang}").text
    panes = detail_panels(html)
    assert 'http-equiv="refresh"' in html and 'data-default-tab="tab-summary"' in html
    assert ("No monthly data" if lang == "en" else "월별 자료가 없습니다") in panes["tab-cashflow"]
    assert "data-decision-form" not in panes["tab-decision"] and "data-officer-chat" not in panes["tab-decision"]


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_unreadable_raw_data_does_not_block_or_disclose_detail(lang, fake_raw):
    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc["consent"] = {"consent_id": "unreadable"}
    deps.raw = fake_raw({("consent-unreadable", "profile.json"): {"private": "PRIVATE-SOURCE"},
                         ("consent-unreadable", "transactions.json"): []})
    client = TestClient(create_app(deps), raise_server_exceptions=False)
    resp = client.get(f"/applications/{doc['id']}?lang={lang}")
    assert resp.status_code == 200 and "PRIVATE-SOURCE" not in resp.text
    assert "pii restored" not in detail_panels(resp.text)["tab-consent"]


def test_sparse_settlement_alone_still_shows_known_rows_without_inventing_rates():
    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc["underwriting"] = {"pg_ledger": {"available": True, "platforms": [{"share": .9}],
        "monthly_take_rate": [{"month": "2026-08"}, {"month": "2026-09", "rate": 0}],
        "unmatched": [{"settled_on": "2026-10-01", "platform": "coupang", "net_cents": 0}]},
        "marketplace": {"available": True, "platforms": [{"platform": "coupang", "rating": 4.76}]}}
    resp = TestClient(create_app(deps), raise_server_exceptions=False).get(f"/applications/{doc['id']}")
    assert resp.status_code == 200
    panels = detail_panels(resp.text)
    assert "2026-10-01 Coupang" in panels["tab-cashflow"] and "$0" in panels["tab-cashflow"]
    assert "26-09 0%" in panels["tab-cashflow"] and "26-08 0%" not in panels["tab-cashflow"]
    assert "4.76" in panels["tab-marketplace"]


def test_rounded_display_preserves_editable_principal():
    deps = fixtures.build_deps()
    deps.store.docs[DOC["id"]] = dict(DOC, requested_amount_cents=499975)
    html = TestClient(create_app(deps)).get("/applications/usd-first").text
    assert re.search(r"<dt>Requested amount</dt>\s*<dd>\$5000 / 6 months</dd>", html)
    assert 'name="amount_usd" inputmode="decimal" value="4999.75"' in html


@pytest.mark.parametrize("setting, expected", [(None, 503), ("false", 503), ("yes", 503), ("true", 303)])
def test_usd_origination_gate(monkeypatch, setting, expected):
    from console import adapters

    messages = []
    monkeypatch.setattr(adapters, "_cosmos_database", lambda *a: SimpleNamespace(get_container_client=lambda _: None))
    monkeypatch.setattr(adapters, "BlobRawStore", lambda *a: None)
    monkeypatch.setattr(adapters, "ServiceBusSender", lambda *a: SimpleNamespace(
        send=lambda envelope: messages.append((envelope.queue, envelope.body))))
    env = dict.fromkeys(adapters.REQUIRED_ENV, "offline")
    env.update(PSEUDONYM_KEY="k" * 32, CONSOLE_AUTH_MODE="demo", SERVICEBUS_ENABLED="true",
               SERVICEBUS_FQDN="sb-x.servicebus.windows.net")
    if setting is not None:
        env["USD_ORIGINATION_ENABLED"] = setting
    client = TestClient(create_app(adapters.build_deps(env)), follow_redirects=False)
    for endpoint, page in [("/apply", f"/apply?applicant_id={SELLER}"), ("/applications", "/applications/new")]:
        form = dict(csrf=token(client.get(page).text), applicant_id=SELLER, requested_tenor_months="6",
                    consent_account="on", consent_tax="on", consent_pg="on")
        before = len(messages)
        for fields in [{"requested_amount_krw": "5000000"},
                       {"requested_amount_usd": "5000", "requested_amount_krw": "5000000"}]:
            assert client.post(endpoint, data=form | fields).status_code == 422
        assert len(messages) == before
        assert client.post(endpoint, data=form | {"requested_amount_usd": "5000"}).status_code == expected
    assert len(messages) == (2 if expected == 303 else 0)
    for name, message in messages:
        assert name == "journey" and message["requested_amount_cents"] == 500000
        assert "requested_amount_krw" not in message and all(message[k] == v for k, v in USD.items())


@pytest.mark.parametrize(("page", "endpoint", "source"), [
    ("/applications/new", "/applications", "console"), (f"/apply?applicant_id={SELLER}", "/apply", "customer")])
def test_usd_form_to_real_start_consumer(page, endpoint, source):
    deps = fixtures.build_deps()
    client = TestClient(create_app(deps), follow_redirects=False)
    html = client.get(page).text
    assert 'name="requested_amount_usd"' in html and 'value="5000"' in html
    assert "New USD applications are not open yet." in html
    form = dict(csrf=token(html), applicant_id=SELLER, requested_amount_usd="5,000.01", requested_tenor_months="6",
                consent_account="on", consent_tax="on", consent_pg="on")
    assert client.post(endpoint, data=form).status_code == 503 and not deps.queue.sent
    deps.usd_origination_enabled = True
    assert client.post(endpoint, data={**form, "requested_amount_usd": "5000.001"}).status_code == 422
    assert client.post(endpoint, data=form).status_code == 303
    queue, msg = deps.queue.sent[-1]
    payload = start_payload(parse_start(json.dumps(msg)))
    assert queue == "applications-start" and payload["requested_amount_cents"] == 500001
    assert payload["source"] == source and all(payload[k] == v for k, v in USD.items())
    assert "requested_amount_krw" not in payload


@pytest.mark.parametrize("enabled", [False, True])
def test_usd_officer_detail_to_real_decision_consumer(enabled):
    deps = fixtures.build_deps()
    deps.usd_origination_enabled = enabled
    deps.store.docs[DOC["id"]] = DOC
    client = TestClient(create_app(deps))
    html = client.get("/applications/usd-first").text
    assert "$5000" in html and "$6000" in html and 'name="amount_usd"' in html
    assert "Daejeon Bakery" in html and "₩" not in html
    result = client.post("/applications/usd-first/decision", data=dict(csrf=token(html), state=state(html),
                                                                       decision="approve",
                                                                       amount_usd="5000.01", reason="Reviewed"))
    assert result.status_code == 202
    queue, msg = deps.queue.sent[-1]
    message = parse_decision(json.dumps(msg))
    assert queue == "officer-decisions" and message
    decision, error = validate_officer_decision(message.decision, DOC["policy"])
    assert not error and decision.amount_cents == 500001


def test_application_writes_when_paused_return_503_and_release_the_decision():
    from console.adapters import ConsoleBusSender
    from tests.console.test_adapters import FakeInbox

    deps = fixtures.build_deps()
    deps.usd_origination_enabled = True
    deps.store.docs[DOC["id"]] = DOC
    recording, inbox = deps.queue, FakeInbox()
    deps.queue = ConsoleBusSender(None, inbox)
    client = TestClient(create_app(deps))
    paused = {"detail": "The system is paused. Please try again later."}
    form = dict(csrf=token(client.get("/applications/new").text), applicant_id=SELLER, requested_amount_usd="5000",
                requested_tenor_months="6", consent_account="on", consent_tax="on", consent_pg="on")
    resp = client.post("/applications", data=form)
    assert resp.status_code == 503 and resp.json() == paused
    html = client.get("/applications/usd-first").text
    decision = dict(csrf=token(html), state=state(html), decision="approve", amount_usd="5000.01", reason="Reviewed")
    resp = client.post("/applications/usd-first/decision", data=decision)
    assert resp.status_code == 503 and resp.json() == paused
    assert client.get("/applications/usd-first").status_code == 200 and inbox.docs == []
    # 503에서 결정 예약을 풀었으므로 resume 뒤 같은 결정을 다시 낼 수 있다.
    deps.queue = recording
    assert client.post("/applications/usd-first/decision", data=decision).status_code == 202
    assert [q for q, _ in recording.sent] == ["officer-decisions"]



def test_same_seller_loan_grievance_consent_and_run_scopes():
    legacy = dict(id="legacy", applicant_id=SELLER, requested_amount_krw=5000000, amount_krw=4000000,
                  updated_at="2026-11-01", received_at="2026-11-01", run_id="shared")
    usd = dict(DOC, amount_cents=500001, received_at="2026-01-01", run_id="shared",
               officer_decision=dict(USD, decision="approve", amount_cents=500001),
               assessment=dict(USD, schema_version="2", review={"passed": True}, recommendation="approve"))
    container = QueryContainer([legacy, usd])
    malformed = {"id": "not-an-established-contract", "applicant_id": SELLER, "submitted_at": "2099", "granted_at": "2099"}
    def records(key):
        return QueryContainer([dict(row, application_id=row["id"], **{key: row["id"]}) for row in (legacy, usd)] + [malformed])
    monitoring, ops = CosmosMonitoring(container, None), CosmosOps(container)
    privacy = CosmosPrivacy(records("consent_id"), None, records("grievance_id"))
    for rows in (monitoring.list_loans(1), privacy.list_grievances(1), privacy.consents_for_applicant(SELLER),
                 privacy.grievances_for_applicant(SELLER)):
        assert [row["id"] for row in rows] == ["usd-first"]
    assert len(ops.by_run("shared")) == len(ops.recent(1)) == 1
    rows = ops.by_run("shared")
    assert rows[0]["approved_amount_cents"] == rows[0]["requested_amount_cents"] == 500001
    assert decision_funnel(rows)["agreement"]["rate"] == 1
    job = CosmosRuns.__new__(CosmosRuns)
    job._container = container
    assert [d["id"] for d in job.by_run("shared")] == ["usd-first"]


def test_usd_loan_repayment_and_chart_are_native():
    deps = fixtures.build_deps()
    loan = dict(USD, id="usd-loan", application_id="usd-loan", applicant_id=SELLER, industry="Food",
                amount_cents=500001, tenor_months=6, decision="approve",
                baseline={"avg_weekly_revenue_cents": 484000, "cash_buffer_days": 12},
                monitoring={"status": "completed", "processed_week": 1, "weeks": [
                    {"week": 1, "row": {"week": 1, "revenue_cents": 404123, "buffer_days": 7}}]},
                repayment={"installment_cents": 83333, "schedule": [
                    {"no": 1, "amount_cents": 83333, "paid_cents": 1, "balance_cents": 83332,
                     "due_on": "2026-11-24", "status": "partial"}]})
    deps.monitoring.loans["usd-loan"] = loan
    html = TestClient(create_app(deps)).get("/loans/usd-loan").text
    assert all(s in html for s in ["Daejeon Bakery", "$5000", "$4041", "$0", "$833"])
    assert "₩" not in html


def _track_week(n, full, bank, explained, basis=()):
    return {"week": n, "row": {"week": n, "revenue_cents": 404123, "buffer_days": 7}, "triggers": full,
            "bank_only_triggers": bank, "explained": explained, "basis": list(basis)}


def test_usd_loan_shows_basis_card():
    deps = fixtures.build_deps()
    breach = {"code": "S003", "metric": "recon_ratio", "approved": 0.99, "floor": 0.95,
              "value": 0.81, "status": "breach"}
    loan = dict(USD, id="usd-track", application_id="usd-track", applicant_id=SELLER, industry="Food",
                amount_cents=500001, tenor_months=6, decision="approve",
                baseline={"avg_weekly_revenue_cents": 484000, "cash_buffer_days": 12},
                approval_basis=[{"code": "S003", "metric": "recon_ratio", "approved": 0.99, "floor": 0.95}],
                monitoring={"status": "completed", "replay_id": "rp", "processed_week": 4, "weeks": [
                    _track_week(1, [], [], []), _track_week(2, [], [], []),
                    _track_week(3, ["basis_breach"], [], [], [breach]),
                    _track_week(4, [], ["inflow_drop"], [{"trigger": "inflow_drop"}])]})
    alert = {"id": "ew-3", "alert_id": "ew-3", "loan_id": "usd-track", "replay_id": "rp", "week": 3,
             "severity": "high", "recommended_action": "check", "status": "open", "summary": "s",
             "primary_cause": "settlement_assigned", "models": {}}
    deps.monitoring = fixtures.MemoryMonitoring([loan], [alert])
    page = TestClient(create_app(deps)).get("/loans/usd-track?lang=en").text
    for text in ("Approval basis", "Broken (week 3)", "Approved 0.99", "Floor 0.95", "Week 3 0.81",
                 "Reconciliation ratio", "Settlement assignment", "Approval basis broken",
                 "Fast, accurate settlements", "Explained"):
        assert text in page
    assert "settlement_on_time_rate" not in page and "recon_ratio" not in page
    assert "Monitoring comparison" not in page


def test_usd_loan_s004_basis_has_no_approved_value_and_never_renders_none():
    deps = fixtures.build_deps()
    ok = {"code": "S004", "metric": "orders_vs_prior_year", "approved": None, "floor": 0.75, "value": 0.9,
          "status": "ok"}
    loan = dict(USD, id="usd-s004", application_id="usd-s004", applicant_id=SELLER, industry="Food",
                amount_cents=500001, tenor_months=6, decision="approve",
                baseline={"avg_weekly_revenue_cents": 484000, "cash_buffer_days": 12},
                approval_basis=[{"code": "S004", "metric": "orders_vs_prior_year", "approved": None, "floor": 0.75}],
                monitoring={"status": "completed", "replay_id": "rp", "processed_week": 2, "weeks": [
                    _track_week(1, [], [], [], [dict(ok, value=0.95)]), _track_week(2, [], [], [], [ok])]})
    deps.monitoring = fixtures.MemoryMonitoring([loan], [])
    page = TestClient(create_app(deps)).get("/loans/usd-s004?lang=en").text
    for text in ("vs. same period last year", "Orders vs last year", "Floor 0.75", "Week 2 0.9", "Holding"):
        assert text in page
    assert "None" not in page and "Approved" not in page


def _usd_page(weeks, loan_id, alerts=(), lang="en", query="", watching=False):
    """watching=True면 결정 반영을 기다리는 화면(?since=<지금 지문>)을 연다."""
    deps = fixtures.build_deps()
    loan = dict(USD, id=loan_id, application_id=loan_id, applicant_id=SELLER, industry="Food",
                amount_cents=500001, tenor_months=6, decision="approve",
                baseline={"avg_weekly_revenue_cents": 484000, "cash_buffer_days": 12},
                monitoring={"status": "completed", "replay_id": "rp", "processed_week": len(weeks), "weeks": weeks})
    deps.monitoring = fixtures.MemoryMonitoring([loan], list(alerts))
    if watching:
        query += "&since=" + state_tag(deps.monitoring.get_loan(loan_id), deps.monitoring.list_alerts(loan_id, "rp"))
    return TestClient(create_app(deps)).get(f"/loans/{loan_id}?lang={lang}{query}").text


def _watch(stage, kind="call", **fields):
    return {"stage": stage, "kind": kind, "incident_id": None, "base_stage": None, "quiet_weeks": 0,
            "stage_up": False, "signals": [], "market": True, "agent": None, "why_now": None, "outlook": None,
            "adjust_reason": None, "alert_id": None, "alert_action": None, **fields}


def _signal(code, source, strength, *metric_ids):
    return {"code": code, "source": source, "strength": strength, "metric_ids": list(metric_ids)}


def _watch_week(n, watch, **row):
    return {"week": n, "row": {"week": n, "revenue_cents": 404123, "buffer_days": 7, **row}, "triggers": [],
            "watch": watch}


def _journal(page):
    match = re.search(r'<section id="watch-journal".*?</section>', page, re.S)
    assert match, "journal card missing"
    return match.group(0)


def _scene_weeks():
    return [
        _watch_week(1, _watch("normal", "normal"), mkt_cancel_rate=0.031),
        _watch_week(2, _watch("watch", incident_id="in-rp-w02", base_stage="watch",
                              signals=[_signal("cancel_rise", "market", "weak", "W:2:mkt_cancel_rate")]),
                    mkt_cancel_rate=0.046),
        _watch_week(3, _watch("medium", incident_id="in-rp-w02", base_stage="medium", stage_up=True, agent="agent",
                              signals=[_signal("settlement_hold", "settlement", "strong", "W:3:held_cents"),
                                       _signal("account_warning", "market", "strong", "W:3:mkt_penalties")],
                              why_now="취소율 상승 뒤 정산 보류가 겹쳤습니다.", outlook="2주 안에 입금 감소",
                              alert_id="ew-3", alert_action="created"),
                    held_cents=380000, mkt_penalties=1),
        _watch_week(4, _watch("medium", "hold", incident_id="in-rp-w02", base_stage="medium",
                              signals=[_signal("settlement_hold", "settlement", "strong", "W:4:held_cents")]),
                    held_cents=380000),
        _watch_week(5, _watch("high", incident_id="in-rp-w02", base_stage="high", stage_up=True, agent="agent",
                              signals=[_signal("projected_shortfall", "bank", "strong",
                                               "F:5:projected_min_balance_cents")],
                              why_now="보류가 이어져 입금이 줄었습니다.", outlook="7/14 상환일 잔고 부족",
                              alert_id="ew-5", alert_action="updated"),
                    projected_min_balance_cents=-48000),
    ]


def test_journal_newest_first_with_source_chips():
    page = _usd_page(_scene_weeks(), "usd-journal")
    card = _journal(page)
    assert "Agent watch journal" in card
    assert re.findall(r'id="journal-w(\d+)"', card) == ["5", "4", "3", "2", "1"]
    assert "Open incident: High · since week 2" in card
    for text in ("Market · Cancel rate up", "Cancel rate 4.6%", "Settlement · Settlement hold",
                 "Held $3800", "Market · Seller warning/suspension", "Account warnings 1", "Bank · Projected shortfall",
                 "Projected min balance -$480", "Why now", "Outlook", "7/14 상환일 잔고 부족",
                 "No change · stage kept", "Cause updated"):
        assert text in card, text
    week1 = card[card.index('id="journal-w1"'):]
    assert week1.count("Normal") >= 4  # stage badge and three source chips
    assert 'href="#ew-5"' in card and 'href="#ew-3"' in card


def test_journal_chips_hide_metric_ids():
    card = _journal(_usd_page(_scene_weeks(), "usd-chipids"))
    visible = re.sub(r"<[^>]+>", " ", card)
    assert "W:" not in visible and "F:" not in visible
    assert 'title="W:3:held_cents"' in card and 'title="F:5:projected_min_balance_cents"' in card


def test_journal_unknown_metric_falls_back_to_id():
    weeks = [_watch_week(2, _watch("watch", incident_id="in-rp-w02", base_stage="watch",
                                   signals=[_signal("cancel_rise", "market", "weak", "W:2:mystery_metric")]),
                         mystery_metric=7)]
    assert "W:2:mystery_metric = 7" in _journal(_usd_page(weeks, "usd-mystery"))


def test_journal_chip_units():
    weeks = [_watch_week(2, _watch("watch", incident_id="in-rp-w02", base_stage="watch",
                                   signals=[_signal("rating_drop", "market", "weak", "W:2:mkt_rating",
                                                    "W:2:mkt_grade", "W:2:orders_vs_expected")]),
                         mkt_rating=4.25, mkt_grade="B", orders_vs_expected=0.7)]
    card = _journal(_usd_page(weeks, "usd-units"))
    for text in ("Rating 4.25", "Market grade B", "Settlement orders vs expected 70.0%"):
        assert text in card, text


def test_journal_rating_chip_non_numeric():
    weeks = [_watch_week(2, _watch("watch", incident_id="in-rp-w02", base_stage="watch",
                                   signals=[_signal("rating_drop", "market", "weak", "W:2:mkt_rating")]),
                         mkt_rating="4.5")]
    assert "Rating 4.5" in _journal(_usd_page(weeks, "usd-rating-str"))


def test_signal_metrics_by_week():
    assert signal_metrics(_scene_weeks()) == {1: set(), 2: {"mkt_cancel_rate"},
                                              3: {"held_cents", "mkt_penalties"}, 4: {"held_cents"},
                                              5: {"projected_min_balance_cents"}}


_PG_ROW = {"order_gross_cents": 600000, "expected_orders_cents": 584400, "returns_cents": 12000, "held_cents": 0,
           "deductions_cents": 9000, "settle_net_cents": 579000}


def _ledger_scene():
    weeks = _scene_weeks()
    for w in weeks:
        w["row"] = {**_PG_ROW, **_market_row(w["week"]), **w["row"]}
    return weeks


def _table_cells(html):
    """표마다 tbody 행의 `<td …>` 속성 목록."""
    return [[re.findall(r"<td([^>]*)>", tr) for tr in re.findall(r"<tr>(.*?)</tr>", table.split("<tbody>")[1], re.S)]
            for table in re.findall(r"<table>.*?</table>", html, re.S)]


def test_watch_chart_inside_journal_card():
    card = _journal(_usd_page(_scene_weeks(), "usd-chart"))
    assert 'class="chart watch-chart"' in card
    assert card.index('class="chart watch-chart"') < card.index('id="journal-w')
    assert 'aria-label="Weekly signals and cash headroom"' in card
    for n in range(1, 6):
        assert f'href="#journal-w{n}"' in card
    assert 'href="#journal-w6"' not in card
    assert card.count('class="slot-empty"') == 21
    assert 'class="stage-high"' in card and "🔔 High" in card
    for text in ("Settlement orders (3 wks)", "Settlement orders (1 wk)", "Bank revenue (3 wks)",
                 "Projected min balance", "Week 5 projected min balance -$480", "Week 3 · Medium"):
        assert text in card, text
    assert "Week 5 projected min balance -$480 (28-day forecast, not the actual balance)</title>" in card
    assert "Projected min balance (28-day forecast, not the actual balance)</li>" in card


def test_watch_chart_score_chip_tooltip_and_legend():
    weeks = _scene_weeks()
    weeks[1]["row"].update(mkt_score=93, mkt_worst_score=83, mkt_worst_platform="coupang",
                           mkt_platform_scores={"coupang": {"score": 83, "share": 0.85},
                                                "naver_smart_store": {"score": 100, "share": 0.15}},
                           mkt_score_parts=[
        {"platform": "coupang", "metric": "cancel", "points": 9.0, "value": 0.046, "baseline": 0.02}])
    weeks[1]["watch"]["signals"] = [_signal("market_score_drop", "market", "weak", "W:2:mkt_score", "W:2:mkt_worst_score")]
    weeks[2]["row"].update(mkt_score=99, mkt_worst_score=99, mkt_worst_platform="coupang")
    card = _journal(_usd_page(weeks, "usd-score"))
    assert "Week 2 market score 93 · Coupang 83 (share 85%)" in card
    assert "Coupang cancel rate −9.0" in card
    assert "Market score (100 = at loan)" in card
    # 범례를 누르면 계산 설명 팝오버가 뜬다(JS 없이 HTML popover). 숫자는 채점 상수에서 온다.
    assert 'popovertarget="market-score-help"' in card and 'id="market-score-help" class="legend-pop" popover' in card
    for text in ("What is the market score?", "Cancel rate: −6 per 1%p increase (max −40)",
                 "Rating: −5 per 0.1 drop (max −25)", "kept for 4 weeks including that week",
                 "pre-loan share 20% or more) is 85 or below", "at 60 or below, a strong signal (red)"):
        assert text in card, text
    assert "market-chip tone-warn" in card
    assert 'class="market-chip tone-ok grade-signal"' in card  # week 3: account warning only
    css = (Path(console.__file__).parent / "static" / "console.css").read_text(encoding="utf-8")
    assert ".market-chip.grade-signal rect" in css
    ko = _journal(_usd_page(weeks, "usd-score", lang="ko"))
    assert "쿠팡 83(비중 85%)" in ko and "쿠팡 취소율 −9.0" in ko
    assert "마켓 점수란?" in ko and "취소율: 1%p 오를 때마다 −6(최대 −40)" in ko and "60 이하면 강한 신호(적색)" in ko
    assert "metric|" not in ko


def test_watch_chart_slot_without_journal_line():
    weeks = [{"week": 1, "row": {"week": 1, "revenue_cents": 404123}, "triggers": []},
             _watch_week(2, _watch("normal", "normal"))]
    card = _journal(_usd_page(weeks, "usd-nostage"))
    assert 'class="stage-none"' in card and 'href="#journal-w1"' in card


def test_ledger_folded_with_signal_cells():
    page = _usd_page(_ledger_scene(), "usd-fold")
    match = re.search(r'(<details id="ledger-all"[^>]*>)(.*?)</details>', page, re.S)
    assert match and " open" not in match.group(1)
    ledger = match.group(2)
    for text in ("Full ledger", "Weekly flow and detectors", "Weekly settlement (PG ledger)", "Weekly market snapshot"):
        assert text in ledger, text
    assert page.index('id="watch-journal"') < page.index('id="ledger-all"')
    flow, pg, market = _table_cells(ledger)
    warn = ' class="cell-warn"'
    assert flow[4][6] == warn  # 5주차 전망 최저 잔고
    assert pg[2][3] == warn and pg[3][3] == warn  # 3·4주차 보류
    assert market[1][3] == warn and market[2][6] == warn  # 2주차 취소율, 3주차 경고(점수 열 다음)
    assert page.count("cell-warn") == 5
    assert all(warn not in cell for table in (flow, pg, market) for cell in table[0])
    assert 'aria-label="Weekly revenue and cash buffer"' not in page


def test_ledger_open_flag_survives_refresh():
    closed = _usd_page(_ledger_scene(), "usd-ledger")
    assert re.search(r'<details id="ledger-all" class="card"><summary><a href="/loans/usd-ledger\?lang=en&amp;ledger=open#ledger-all">',
                     closed)
    opened = _usd_page(_ledger_scene(), "usd-ledger", query="&ledger=open")
    assert re.search(r'<details id="ledger-all" class="card" open><summary><a href="/loans/usd-ledger\?lang=en#ledger-all">',
                     opened)
    waiting = _usd_page(_ledger_scene(), "usd-ledger", query="&ledger=open", watching=True)
    refresh = re.search(r'http-equiv="refresh" content="\d+;url=([^"]+)"', waiting).group(1)
    assert "since=" in refresh and "ledger=open" in refresh


def test_watch_chart_one_tab_stop_per_week():
    card = _journal(_usd_page(_ledger_scene(), "usd-tabs"))
    chart = card[card.index("<svg"):card.index("</svg>")]
    links = re.findall(r"<a [^>]*>", chart)
    assert len(links) > 5
    assert [a for a in links if 'tabindex="-1"' not in a] == [f'<a id="chart-w{n}" href="#journal-w{n}">' for n in range(1, 6)]


def test_journal_folds_quiet_weeks_and_links_back_to_chart():
    quiet = [_watch_week(n, _watch("normal", "normal"), mkt_cancel_rate=0.03) for n in range(6, 10)]
    missing = [_watch_week(n, _watch("normal", "normal", market=False)) for n in (10, 11)]
    after = [_watch_week(12, _watch("watch", incident_id="in-rp-w12", base_stage="watch",
                                    signals=[_signal("cancel_rise", "market", "weak", "W:12:mkt_cancel_rate")]),
                         mkt_cancel_rate=0.05),
             _watch_week(13, _watch("normal", "normal"), mkt_cancel_rate=0.03)]
    card = _journal(_usd_page(_scene_weeks() + quiet + missing + after, "usd-quiet"))
    # 최신 주가 먼저. 13주(조용한 1주)는 접지 않고, 원천 상태가 다른 10–11주와 6–9주는 따로 접는다.
    assert re.findall(r'<li id="journal-w(\d+)"', card) == ["13", "12", "11", "9", "5", "4", "3", "2", "1"]
    assert "Weeks 10–11" in card and "Weeks 6–9" in card and "No signals for 4 weeks in a row" in card
    folded = card[card.index('id="journal-w9"'):card.index('id="journal-w5"')]
    assert [w for w in re.findall(r'id="journal-w(\d+)" class="journal-anchor"', folded)] == ["6", "7", "8"]
    assert folded.count('class="chip"') == 3 and "Market · Normal" in folded
    assert "Market · No data" in card[card.index('id="journal-w11"'):card.index('id="journal-w9"')]
    # 그래프 칸은 각 주 일지(접힌 주는 안쪽 앵커)로, 일지 주차 글자는 그래프 칸으로 간다.
    for n in range(1, 14):
        assert f'<a id="chart-w{n}" href="#journal-w{n}">' in card
    assert 'href="#chart-w6"' in folded and 'href="#chart-w12"' in card
    css = (Path(console.__file__).parent / "static" / "console.css").read_text(encoding="utf-8")
    assert ".journal li:has(> .journal-anchor:target)" in css and ".watch-chart a:target .slot-hit" in css
    ko = _journal(_usd_page(_scene_weeks() + quiet + missing + after, "usd-quiet", lang="ko"))
    assert "6–9주차" in ko and "4주 연속 신호 없음" in ko


def test_legacy_usd_layout_unchanged():
    weeks = [_track_week(1, [], [], []), _track_week(2, [], ["inflow_drop"], [{"trigger": "inflow_drop"}]),
             _track_week(3, ["basis_breach"], [], [])]
    page = _usd_page(weeks, "usd-legacy-layout")
    for text in ("watch-chart", "ledger-all", "<details", "cell-warn"):
        assert text not in page, text
    assert "Weekly flow and detectors" in page and 'aria-label="Weekly revenue and cash buffer"' in page


def test_journal_market_missing_shows_no_data_chip():
    weeks = [_watch_week(1, _watch("normal", "normal", market=False)),
             _watch_week(2, _watch("normal", "normal", market=True), mkt_cancel_rate=0.031),
             _watch_week(3, _watch("normal", "normal", market=True))]  # 마켓 흐름은 있으나 이 주 스냅샷 행이 없다
    card = _journal(_usd_page(weeks, "usd-nomarket"))
    week1 = card[card.index('id="journal-w1"'):]
    assert "Market · No data" in week1 and "Bank · Normal" in week1 and "Settlement · Normal" in week1
    assert "No data" not in card[card.index('id="journal-w2"'):card.index('id="journal-w1"')]
    week3 = card[card.index('id="journal-w3"'):card.index('id="journal-w2"')]
    assert "Market · No data" in week3 and "Market · Normal" not in week3


def test_journal_labels_for_every_kind():
    kinds = {"explained": "Normal · bank inflow dip explained by the payout schedule",
             "suppressed": "Normal · resolved signal continues",
             "quiet": "No signals for 1 week(s)", "resolved_quiet": "Resolved · no signals for 2 weeks in a row",
             "resolved_agent": "Resolved · agent decision"}
    weeks = [_watch_week(n, _watch("resolved" if kind.startswith("resolved") else "normal", kind, quiet_weeks=1))
             for n, kind in enumerate(kinds, 1)]
    card = _journal(_usd_page(weeks, "usd-kinds"))
    for text in kinds.values():
        assert text in card, text


def test_journal_shows_how_long_each_signal_persists():
    breach = _signal("basis_breach", "settlement", "strong", "W:2:recon_ratio")
    dip = _signal("orders_dip", "settlement", "weak", "W:4:order_gross_cents")
    weeks = [_watch_week(1, _watch("normal", "normal")),
             _watch_week(2, _watch("medium", incident_id="in-rp-w02", base_stage="medium", signals=[breach])),
             *(_watch_week(n, _watch("medium", "hold", incident_id="in-rp-w02", base_stage="medium",
                                     signals=[breach, dip] if n == 4 else [breach])) for n in (3, 4, 5))]
    card = _journal(_usd_page(weeks, "usd-streak"))
    lines = {n: card[card.index(f'id="journal-w{n}"'):] for n in (5, 4, 3, 2)}
    assert "Approval basis broken · 4 weeks in a row" in lines[5][:lines[5].index('id="journal-w4"')]
    assert "Approval basis broken · 3 weeks in a row" in lines[4][:lines[4].index('id="journal-w3"')]
    assert "Orders dipped</span>" in lines[4][:lines[4].index('id="journal-w3"')]
    assert "weeks in a row" not in lines[2][:lines[2].index('id="journal-w1"')]
    assert "Open incident: Medium · since week 2" in card
    head = card[:card.index("<ul")]
    assert "Approval basis broken · 4 weeks in a row" in head
    ko = _journal(_usd_page(weeks, "usd-streak", lang="ko"))
    assert "4주 연속" in ko[:ko.index("<ul")]


def test_journal_signal_streak_restarts_after_a_gap():
    breach = _signal("basis_breach", "settlement", "strong", "W:1:recon_ratio")
    weeks = [_watch_week(1, _watch("medium", incident_id="in-rp-w01", signals=[breach])),
             _watch_week(2, _watch("medium", "quiet", incident_id="in-rp-w01", quiet_weeks=1)),
             _watch_week(3, _watch("medium", "hold", incident_id="in-rp-w01", signals=[breach]))]
    card = _journal(_usd_page(weeks, "usd-streak-gap"))
    assert "weeks in a row" not in card


def test_fallback_line_label():
    weeks = [_watch_week(1, _watch("medium", agent="fallback", incident_id="in-rp-w01", alert_id="ew-1",
                                   alert_action="created"))]
    page = _usd_page(weeks, "usd-fallback")
    assert "Agent unavailable · rule stage" in _journal(page)
    assert "에이전트 미응답 · 규칙 단계" in _journal(_usd_page(weeks, "usd-fallback", lang="ko"))


def test_old_replay_hides_journal_and_comparison():
    weeks = [_track_week(1, [], [], []), _track_week(2, [], ["inflow_drop"], [{"trigger": "inflow_drop"}]),
             _track_week(3, ["basis_breach"], [], [])]
    loan = dict(USD, id="usd-oldtrack", application_id="usd-oldtrack", applicant_id=SELLER, industry="Food",
                amount_cents=500001, tenor_months=6, decision="approve",
                baseline={"avg_weekly_revenue_cents": 484000, "cash_buffer_days": 12},
                monitoring={"status": "completed", "replay_id": "rp", "processed_week": 3, "weeks": weeks})
    assert loan_view(loan, [], None, b"k", restore=False)["journal"] is None
    for lang in ("ko", "en"):
        page = _usd_page(weeks, "usd-oldtrack", lang=lang)
        for text in ("감시 비교", "Monitoring comparison", "에이전트 감시 일지", "Agent watch journal"):
            assert text not in page


def test_usd_loan_page_has_no_comparison_copy():
    for lang in ("ko", "en"):
        page = _usd_page(_scene_weeks(), "usd-nocompare", lang=lang)
        for text in ("은행만", "Bank only", "bank-only", "감시 비교", "Monitoring comparison", "먼저 감지",
                     "detected 1 week(s) earlier"):
            assert text not in page, text


def test_alert_card_shows_why_now_outlook_and_source():
    new = {"id": "ew-3", "alert_id": "ew-3", "loan_id": "usd-alert", "replay_id": "rp", "week": 3,
           "severity": "high", "recommended_action": "check", "status": "open", "summary": "s",
           "primary_cause": "settlement_hold", "models": {}, "incident_id": "in-rp-w02",
           "why_now": "정산 보류가 2주째 이어졌습니다.", "outlook": "7/14 상환일 잔고 부족",
           "adjust_reason": "마켓 근거로 한 단계 낮춤",
           "signals": [{"kind": "settlement_hold", "text": "보류", "metric_ids": ["W:3:held_cents"],
                        "source": "settlement"}]}
    old = dict(new, id="ew-2", alert_id="ew-2", week=2, signals=[{"kind": "inflow_drop", "text": "감소",
                                                                  "metric_ids": ["W:2:revenue_cents"]}])
    for key in ("incident_id", "why_now", "outlook", "adjust_reason"):
        del old[key]
    weeks = [_watch_week(2, _watch("normal", "normal")), _watch_week(3, _watch("normal", "normal"),
                                                                     held_cents=380000)]
    page = _usd_page(weeks, "usd-alert", [old, new])
    cards = {m.group(1): m.group(0) for m in re.finditer(r'<section id="(ew-\d)".*?</section>', page, re.S)}
    assert "Why now" not in cards["ew-2"] and "Outlook" not in cards["ew-2"] and "Adjustment reason" not in cards["ew-2"]
    assert '<span class="chip">Settlement</span>' not in cards["ew-2"]
    for text in ("Why now", "Outlook", "Adjustment reason", "7/14 상환일 잔고 부족"):
        assert text in cards["ew-3"]
    source_chip = cards["ew-3"].index('<span class="chip">Settlement</span>')
    assert source_chip < cards["ew-3"].index("W:3:held_cents")


def _market_row(n, **fields):
    return {"mkt_gross_cents": 1200000 + n, "mkt_cancel_rate": 0.02, "mkt_rating": 4.6, "mkt_grade": "A",
            "mkt_penalties": 0, "mkt_pending_cents": 90000, **fields}


def test_market_snapshot_table_rows():
    weeks = [_watch_week(n, _watch("normal", "normal"), **_market_row(n)) for n in range(1, 13)]
    weeks.append(_watch_week(13, _watch("watch"), **_market_row(13, mkt_cancel_rate=0.046, mkt_rating=4.25,
                                                                mkt_grade="B", mkt_penalties=2)))
    page = _usd_page(weeks, "usd-market")
    card = re.search(r'<section id="market-snapshot".*?</section>', page, re.S).group(0)
    assert "Weekly market snapshot" in card
    rows = re.findall(r"<tr>(.*?)</tr>", card.split("<tbody>")[1], re.S)
    assert len(rows) == 13
    assert all(f"<td>{cell}</td>" in rows[-1] for cell in ("13", "4.6%", "4.25", "B", "2", "$900"))
    assert "2.0%" in rows[0] and "No marketplace data" not in page


def test_market_snapshot_note_without_market_data():
    page = _usd_page([_watch_week(n, _watch("normal", "normal")) for n in (1, 2)], "usd-nomkt")
    assert "No marketplace data" in page and 'id="market-snapshot"' not in page
    assert "마켓 자료 없음" in _usd_page([_watch_week(1, _watch("normal", "normal"))], "usd-nomkt", lang="ko")


def test_journal_market_score_signal_chips():
    weeks = [_watch_week(2, _watch("watch", incident_id="in-rp-w02", base_stage="watch",
                                   signals=[_signal("market_score_drop", "market", "weak",
                                                    "W:2:mkt_score", "W:2:mkt_worst_score")]),
                         mkt_score=93, mkt_worst_score=83),
             _watch_week(3, _watch("medium", incident_id="in-rp-w02", base_stage="watch",
                                   signals=[_signal("market_score_crash", "market", "strong",
                                                    "W:3:mkt_score", "W:3:mkt_worst_score")]),
                         mkt_score=58, mkt_worst_score=41)]
    card = _journal(_usd_page(weeks, "usd-score-chip"))
    for text in ("Market · Market score drop", "Market score 93", "Lowest major market score 83",
                 "Market · Market score crash", "Market score 58", "Lowest major market score 41"):
        assert text in card, text
    assert "market_score_" not in card


def test_market_snapshot_score_column():
    weeks = [_watch_week(n, _watch("normal", "normal"), **_market_row(n)) for n in range(1, 3)]
    weeks.append(_watch_week(3, _watch("watch", signals=[_signal("market_score_drop", "market", "weak",
                                                                 "W:3:mkt_score", "W:3:mkt_worst_score")]),
                             **_market_row(3, mkt_score=82, mkt_worst_score=82)))
    page = _usd_page(weeks, "usd-score-col")
    card = re.search(r'<section id="market-snapshot".*?</section>', page, re.S).group(0)
    assert "<th>Score</th>" in card
    rows = re.findall(r"<tr>(.*?)</tr>", card.split("<tbody>")[1], re.S)
    assert '<td class="cell-warn">82</td>' in rows[-1] and "<td>-</td>" in rows[0]


def test_old_usd_replay_hides_track_cards():
    deps = fixtures.build_deps()
    loan = dict(USD, id="usd-old", application_id="usd-old", applicant_id=SELLER, industry="Food",
                amount_cents=500001, tenor_months=6, decision="approve",
                baseline={"avg_weekly_revenue_cents": 484000, "cash_buffer_days": 12},
                monitoring={"status": "completed", "processed_week": 1, "weeks": [
                    {"week": 1, "row": {"week": 1, "revenue_cents": 404123, "buffer_days": 7},
                     "triggers": ["inflow_drop"], "new_triggers": ["inflow_drop"]}]})
    deps.monitoring.loans["usd-old"] = loan
    page = TestClient(create_app(deps)).get("/loans/usd-old?lang=en").text
    assert all(s not in page for s in ("Monitoring comparison", "Approval basis", "Explained"))
    assert page.count('class="chip') >= 1


def test_usd_forecast_shows_recorded_due_day_cashflows_not_krw_assumptions():
    deps = fixtures.build_deps()
    loan = dict(USD, id="risk", application_id="risk", applicant_id=SELLER, amount_cents=500000,
                tenor_months=6, decision="approve", baseline={"avg_weekly_revenue_cents": 28200,
                "cash_buffer_days": 12}, monitoring={"processed_week": 1, "weeks": [{"week": 1,
                "row": {"week": 1, "expected_revenue_cents": 28200, "revenue_cents": 14500,
                        "revenue_vs_expected": None, "projected_min_balance_cents": -7200,
                        "projected_min_date": "2026-11-11", "shortfall_date": "2026-11-11"},
                "projection": {"start_balance_cents": 31100, "path": [
                    {"date": "2026-11-10", "balance_cents": 13000, "before_payment_cents": 13000, "installment_cents": 0},
                    {"date": "2026-11-11", "balance_cents": -7200, "before_payment_cents": 0, "installment_cents": 7200},
                    {"date": "2026-11-12", "balance_cents": 7000, "before_payment_cents": 10000, "installment_cents": 3000}]}}]})
    deps.monitoring.loans["risk"] = loan
    client = TestClient(create_app(deps))
    html = client.get("/loans/risk?lang=en").text
    forecast = html.split("4-week balance forecast", 1)[1].split("</section>", 1)[0]
    assert all(s in forecast for s in ("$311", "-$72", "11-10 $130", "11-12 $70"))
    assert re.search(r"2026-11-11</td>\s*<td>\$0</td>\s*<td>\$72</td>", forecast)
    assert re.search(r"2026-11-12</td>\s*<td>\$100</td>\s*<td>\$30</td>", forecast)
    assert all(s not in forecast for s in ("Last 4 weeks attainment", "28-day total", "₩", ">0%</"))
    assert "Actual vs expected inflow by week" in html and "$145" in html and "$282" in html
    assert "Cash buffer (days, right axis)" not in html and "<td>None</td>" not in html
    week = loan["monitoring"]["weeks"][0]
    del week["row"]["shortfall_date"]
    del week["projection"]["path"][1]["before_payment_cents"]
    sparse = client.get("/loans/risk?lang=en").text.split("4-week balance forecast", 1)[1].split("</section>", 1)[0]
    assert re.search(r"2026-11-11</td>\s*<td>-</td>\s*<td>\$72</td>", sparse)
    assert not re.search(r'Expected shortfall date</div>\s*<div class="kpi-value">None', sparse)


def test_usd_forecast_keeps_undated_payment_off_the_timeline():
    deps = fixtures.build_deps()
    path = [{"date": "2026-11-10", "balance_cents": 13000},
            {"balance_cents": -7200, "before_payment_cents": 0, "installment_cents": 7200}]
    deps.monitoring.loans["risk"] = dict(
        USD, id="risk", application_id="risk", applicant_id=SELLER, amount_cents=500000, tenor_months=6,
        decision="approve", baseline={"avg_weekly_revenue_cents": 28200, "cash_buffer_days": 12},
        monitoring={"processed_week": 1, "weeks": [{"week": 1, "row": {"week": 1}, "projection": {"path": path}}]})
    response = TestClient(create_app(deps)).get("/loans/risk?lang=en")
    assert response.status_code == 200
    forecast = response.text.split("4-week balance forecast", 1)[1].split("</section>", 1)[0]
    assert re.findall(r"<circle[^>]*><title>(.*?)</title></circle>", forecast) == ["11-10 $130"]
    assert "<td>—</td><td>$0</td><td>$72</td>" in forecast


def test_borrower_portfolios_find_applications_before_consent_exists():
    legacy = dict(id="old-case", application_id="old-case", applicant_id=SELLER, requested_amount_krw=5000000,
                  status="approved", source="customer", officer_decision={"amount_krw": 4500000})
    deps = fixtures.build_deps()
    deps.store = CosmosApplications(QueryContainer([DOC, legacy]))
    client = TestClient(create_app(deps))
    path = f"/borrower/{SELLER}"
    usd = client.get(path + "?lang=ko").text
    assert "$5000" in usd and "usd-first" in usd and "old-case" not in usd


def test_offline_preview_presents_named_seller_and_original_human_and_agent_records():
    client = TestClient(create_app(fixtures.build_deps()))
    home = client.get("/").text
    assert "Daejeon Bakery" in home
    detail = client.get("/applications/preview-usd-bakery").text
    assert "$5000" in detail and "Verified settlement receipts." in detail
    assert "Settlement receipts support the requested amount." in detail
    assert "$5000" in client.get("/apply/preview-usd-bakery").text


def test_grievance_submission_cannot_target_other_portfolio_for_same_seller():
    deps = fixtures.build_deps()
    deps.store.docs[DOC["id"]] = dict(DOC, status="approved", officer_decision={"amount_cents": 500001})
    deps.store.docs["old"] = dict(id="old", application_id="old", applicant_id=SELLER, requested_amount_krw=5000000,
                                  status="approved", officer_decision={"amount_krw": 5000000})
    client = TestClient(create_app(deps))
    path = f"/borrower/{SELLER}/grievances"
    form = {"csrf": token(client.get(path).text), "application_id": DOC["id"], "text": "Please review."}
    assert client.post(path, data=form).status_code == 202
    assert deps.queue.sent[-1][1]["currency"] == "USD"
    assert client.post(path, data={**form, "application_id": "old"}).status_code == 404


def test_usd_review_renders_stored_policy_seller_and_settlement_evidence():
    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc["policy"]["reason_codes"] = [{"code": "R107", "message": "Sales depend on one channel.",
                                     "field": "pg_top_platform_share", "observed": 0.95, "threshold": 0.85}]
    doc["underwriting"]["marketplace"] = {"available": True, "platforms": [
        {"platform": "naver_smart_store", "rating": 4.8, "review_count": 12, "pending_settlement_cents": 12345}]}
    doc["underwriting"]["pg_ledger"] = {"available": True, "pg_reconciliation_ratio": .9, "unmatched": [
        {"settled_on": "2026-11-03", "platform": "coupang", "net_cents": 45678}]}
    page = TestClient(create_app(deps)).get("/applications/preview-usd-bakery").text
    for value in ["R107", "Sales depend on one channel.", "Naver Smart Store", "$123", "Coupang",
                  "$457", "90.0%"]:
        assert value in page


def test_auditor_visibility_and_csrf_do_not_change_with_currency():
    deps = fixtures.build_deps()
    deps.store.docs[DOC["id"]] = DOC
    deps.demo_principal = Principal("audit", "Auditor", frozenset({AUDITOR}))
    client = TestClient(create_app(deps))
    for path in ("/", "/applications/usd-first"):
        html = client.get(path).text
        assert "seller-bakery-20" in html and "Daejeon Bakery" not in html and 'name="amount_usd"' not in html
    assert client.get("/applications/new").status_code == 403
    assert client.post("/applications/usd-first/decision", data={"amount_usd": "5000"}).status_code == 403
    assert not deps.queue.sent


def test_usd_monitoring_reads_native_blobs_and_masks_referenced_transactions(fake_raw, raw_profile, key):
    loan = dict(USD, id="loan", amount_cents=500000, underwriting_consent_id="uw",
                monitoring={"consent_id": "mon"})
    txn = dict(USD, txn_id="tx-1", booked_on="2026-11-01", amount_cents=46701, balance_after_cents=57802,
               description="Yun Boksun transfer", txn_type_code="TRANSFER_IN")
    store = fake_raw({("consent-uw", "profile.json"): dict(raw_profile, **USD, representative_name="Yun Boksun"),
                      ("consent-mon", "flow.json"): [txn]})
    raw = load_monitoring_raw(store, loan)
    alert = {"alert_id": "alert", "signals": [{"kind": "inflow_drop", "text": "Check receipts.", "txn_ids": ["tx-1"]}]}
    for restore in (False, True):
        shown = loan_view(loan, [alert], raw, key, restore=restore)["transactions"][0]
        assert shown["amount_cents"] == 46701 and "amount_krw" not in shown
        assert ("Yun Boksun" in shown["description"]) is restore


def test_officer_portfolio_headings_show_usd():
    client = TestClient(create_app(fixtures.build_deps()))
    for path in ("/loans", "/ops", "/grievances"):
        assert "USD" in re.search(r"<h1>(.*?)</h1>", client.get(path).text)[1]


def test_policy_reason_displays_whole_cents_without_rounding_other_values():
    from policy.engine import RuleCheck

    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc["policy"]["reason_codes"] = [
        RuleCheck("R900", "Limit below product minimum", "engine", "max_amount_cents", "lt",
                  0.0, 10000.0, "hit").reason().model_dump(),
        RuleCheck("R107", "Check ratio", "refer", "pg_top_platform_share", "gt",
                  .95, .85, "hit").reason().model_dump(),
    ]
    page = TestClient(create_app(deps)).get("/applications/" + doc["id"]).text
    policy = detail_panels(page)["tab-policy"]
    reasons = re.findall(r"<tr><td>(R\d+)</td><td>.*?</td><td>(.*?)</td><td>(.*?)</td></tr>", policy)
    assert reasons == [("R900", "$0", "$100"), ("R107", "0.95", "0.85")]


def page_for(deps, lang):
    return TestClient(create_app(deps)).get("/applications/preview-usd-bakery", params={"lang": lang}).text


def reasons(policy):
    return re.findall(r"<tr><td>(R\d+)</td><td>.*?</td><td>(.*?)</td><td>(.*?)</td></tr>", policy)


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_v2_decision_shows_alt_data_compare_and_unit_values(lang):
    from policy.engine import RuleCheck

    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc["policy"] |= {"rules_version": "usd-v2", "decision": "refer",
        "cash_only": {**USD_V1.model_dump(), "decision": "eligible", "max_amount_cents": 500000, "reason_codes": []},
        "reason_codes": [
            RuleCheck("R113", "m", "refer", "pg_offset_rate_trend_pp", "gt", 5.94, 3.0, "hit").reason().model_dump(),
            RuleCheck("R111", "m", "refer", "mkt_cancel_rate_90d", "gt", .13, .08, "hit").reason().model_dump(),
            RuleCheck("R112", "m", "refer", "pg_advance_suspected_count", "gt", 3, 0, "hit").reason().model_dump()]}
    policy = detail_panels(page_for(deps, lang))["tab-policy"]
    assert {"ko": "은행·세무 기록만 볼 때", "en": "Bank and tax records only"}[lang] in policy
    assert {"ko": "정산·마켓 데이터 반영", "en": "With settlement and marketplace data"}[lang] in policy
    count = {"ko": ("3건", "0건"), "en": ("3", "0")}[lang]
    assert reasons(policy) == [("R113", "5.9%p", "3.0%p"), ("R111", "13.0%", "8.0%"), ("R112", *count)]


def test_reason_text_formats_ratio_and_day_features():
    from console.views import reason_text

    assert reason_text("pg_reconciliation_ratio", 0.857) == "85.7%"
    assert reason_text("mkt_return_rate_90d", 0.18) == "18.0%"
    assert reason_text("tax_bank_match_ratio", 0.4) == "40.0%"
    assert reason_text("mkt_days_since_suspension", 30) == "30 days"
    with console.i18n.use("ko"):
        assert reason_text("mkt_days_since_suspension", 30) == "30일"
    assert reason_text("mkt_rating", 3.9) is None


def test_usd_page_shows_r108_as_percent():
    from policy.engine import RuleCheck

    usd = fixtures.build_deps()
    usd.store.docs["preview-usd-bakery"]["policy"]["reason_codes"] = [
        RuleCheck("R108", "m", "refer", "pg_reconciliation_ratio", "lt", .857, .9, "hit").reason().model_dump()]
    shown = detail_panels(TestClient(create_app(usd)).get("/applications/preview-usd-bakery").text)["tab-policy"]
    assert reasons(shown) == [("R108", "85.7%", "90.0%")]


def test_v1_decision_keeps_cash_flow_label_and_trace():
    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]  # rules_version usd-v1, 새 pg 키·applied_substitutions 없음
    doc["policy"].setdefault("cash_only", {**USD_V1.model_dump(), "decision": "eligible",
                                           "max_amount_cents": doc["policy"]["max_amount_cents"], "reason_codes": []})
    policy = detail_panels(page_for(deps, "ko"))["tab-policy"]
    assert "현금흐름만 볼 때" in policy and "셀러 데이터 반영" in policy
    assert "은행·세무 기록만 볼 때" not in policy and "정산·마켓 데이터 반영" not in policy
    assert "판정이 달라진 이유" not in policy


def _v2_bakery(**overrides):
    from policy.engine import evaluate
    from policy.rules import rules_for_version
    from tests.policy.conftest import usd_features

    f = usd_features(**overrides)
    deps = fixtures.build_deps()
    doc = deps.store.docs["preview-usd-bakery"]
    doc["requested_amount_cents"] = f.requested_amount_cents
    doc["underwriting"]["features"] = f.model_dump(mode="json")
    doc["policy"] = evaluate(f, rules_for_version("usd-v2")).model_dump(mode="json")
    return deps


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_v2_change_explains_substituted_reason_with_conditions(lang):
    deps = _v2_bakery(cash_buffer_days=6.0, pg_reconciliation_ratio=1.0, pg_cash_conversion_days=6.0,
                      pg_top_platform_share=0.6, mkt_tenure_months=30)
    policy = detail_panels(page_for(deps, lang))["tab-policy"]
    ko = lang == "ko"
    assert ("판정이 달라진 이유" if ko else "Why the decision changed") in policy
    assert ("약점을 보완해 판정이 나아졌습니다(심사역 회부 → 적격)" if ko
            else "offset weaknesses in the bank and tax records, so the decision improved (Refer to officer → Eligible)") in policy
    assert ("S003 조건을 충족해 이 사유를 지웠습니다." if ko else "S003 conditions are met, so this reason no longer applies.") in policy
    assert ("현금 완충일수 6.0일 · 기준 10.0일 미만" if ko else "Cash buffer days 6.0 days · Threshold below 10.0 days") in policy
    sub = policy.split("<h4>")[-1]
    assert "Fast, fully reconciled settlements offset a thin cash buffer" in sub and "Insufficient cash buffer" in sub
    assert ("정산금이 빠짐없이 계좌로 들어오고" if ko else "settlements reach the bank account in full") in sub
    assert ("✓ 정산금 계좌 입금 비율 100.0% (기준 98.0% 이상)" if ko
            else "✓ Settlement deposit ratio 100.0% (Threshold 98.0% or more)") in sub
    assert ("✓ 현금화 일수 6.0일 (기준 10.0일 이하)" if ko else "✓ Days to cash 6.0 days (Threshold 10.0 days or less)") in sub


def test_v2_change_names_new_marketplace_risk():
    deps = _v2_bakery(mkt_cancel_rate_90d=0.13)
    policy = detail_panels(page_for(deps, "en"))["tab-policy"]
    assert "revealed risks that the bank and tax records did not show, so the decision tightened (Eligible → Refer to officer)" in policy
    assert "<strong>R111</strong> Order cancellations spiked in the last 90 days" in policy
    assert "A new risk found in settlement and marketplace data" in policy
    assert "Marketplace cancel rate 13.0% · Threshold above 8.0%" in policy


def test_policy_tab_renders_without_rules_when_store_is_unavailable(monkeypatch):
    from policy.store import RuleStore, RulesUnavailable

    deps = _v2_bakery(cash_buffer_days=6.0, pg_reconciliation_ratio=1.0, pg_cash_conversion_days=6.0,
                      pg_top_platform_share=0.6, mkt_tenure_months=30)

    def down(self, version):
        raise RulesUnavailable("down")

    monkeypatch.setattr(RuleStore, "for_version", down)
    policy = detail_panels(page_for(deps, "en"))["tab-policy"]
    assert "Why the decision changed" not in policy
    assert "usd-v2" in policy


def test_v2_change_explains_settlement_limit():
    deps = _v2_bakery(avg_monthly_inflow_cents=200_000, requested_amount_cents=800_000,
                      mkt_pending_settlement_cents=1_000_000)
    policy = detail_panels(page_for(deps, "en"))["tab-policy"]
    assert "The decision is unchanged (Eligible), and settlement and marketplace data raised the limit ($3000 → $8000)" in policy
    assert "average monthly deposits $2000 × 1.5 = $3000, but 80% of net expected settlements $10000 is $8000" in policy


def test_v2_change_skips_settlement_note_when_request_sets_the_limit():
    deps = _v2_bakery(months_of_history=4, mkt_tenure_months=40, mkt_rating=4.8, mkt_review_count=500,
                      mkt_return_rate_90d=0.02, avg_monthly_inflow_cents=400_000, requested_amount_cents=200_000,
                      mkt_pending_settlement_cents=2_000_000)
    policy = detail_panels(page_for(deps, "en"))["tab-policy"]
    assert "S001 conditions are met, so the case goes to officer review instead of being declined." in policy
    assert "expected settlements set the limit" not in policy
    assert "A decline reason was substituted with seller data, so the limit is capped at $5000." in policy



def test_servicing_decisions_keep_the_original_officer_reason():
    deps = fixtures.build_deps()
    amount = "amount_cents"
    src = dict(status="approved", officer_id="officer", decided_at="2026-10-01", reason="승인")
    baseline = {"avg_weekly_revenue_cents": 484000, "cash_buffer_days": 12}
    week = {"week": 1, "revenue_cents": 404123, "buffer_days": 7}
    loan = dict(USD, id="loan", application_id="loan", applicant_id=SELLER, baseline=baseline,
                monitoring={"status": "completed", "replay_id": "rp", "weeks": [{"week": 1, "row": week}]},
                repayment={"plan_change": dict(src, option="move", officer_id="plan-officer")}, **{amount: 500000})
    case = dict(id="rc-1", case_id="rc-1", kind="repayment_case", replay_id="rp", loan_id="loan", week=1,
                installment={"no": 1, "due_on": "2026-09-30", amount: 10000}, missed_count=1,
                proposal=dict(src, decision_reason="승인", officer_id="collection-officer"),
                restructure=dict(src, officer_id="restructure-officer"))
    deps.monitoring = fixtures.MemoryMonitoring([loan], [case])
    page = TestClient(create_app(deps)).get("/loans/loan").text
    for actor in ("plan-officer", "collection-officer", "restructure-officer"):
        assert f"{actor} · 2026-10-01 00:00 · 승인</p>" in page


def test_usd_consent_management_available_during_monitoring_outage(monkeypatch):
    deps = fixtures.build_deps()
    def unavailable(_):
        raise OSError("monitoring unavailable")
    monkeypatch.setattr(deps.monitoring, "get_loan", unavailable)
    consent = dict(USD, consent_id="consent-bakery", applicant_id=SELLER, application_id="preview-usd-bakery",
                   purpose="Working capital", status="granted", scopes=["account"], expires_at="2027-01-01")
    deps.privacy = CosmosPrivacy(QueryContainer([dict(consent, id="consent-bakery")]), None, QueryContainer([]))
    response = TestClient(create_app(deps), raise_server_exceptions=False).get(f"/borrower/{SELLER}/consents")
    assert response.status_code == 200 and f"/borrower/{SELLER}/consents/consent-bakery/revoke" in response.text


def test_usd_only_seller_is_listed_and_accepted_by_apply():
    client = TestClient(create_app(fixtures.build_deps()))
    assert "Mapo Snack Box" in client.get("/borrower").text
    assert client.get("/apply?applicant_id=seller-snackbox-22", follow_redirects=False).status_code == 200


def test_pickers_list_only_scene_sellers_but_hidden_sellers_still_apply():
    client = TestClient(create_app(fixtures.build_deps()))
    picker = client.get("/borrower").text
    listed = re.findall(r'href="/apply\?applicant_id=([^"]+)"', picker)
    assert len(listed) == 16 and "seller-gearstore-06" in listed and "seller-popup-29" in listed
    assert "seller-petcare-16" in listed
    assert "Daejeon Bakery" not in picker and "Haeundae Beauty Lab" not in picker
    new = client.get("/applications/new").text
    assert re.findall(r'<option value="(seller-[^"]+)"', new) == listed
    assert client.get("/apply?applicant_id=seller-bakery-20", follow_redirects=False).status_code == 200


def test_usd_only_sellers_are_in_usd_picker_with_name_initial():
    client = TestClient(create_app(fixtures.build_deps()))
    usd = client.get("/borrower").text
    assert re.search(r'avatar av-\d" aria-hidden="true">M</span> <span class="seller-card-label">Mapo Snack Box', usd)
