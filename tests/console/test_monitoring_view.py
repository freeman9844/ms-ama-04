"""경보 원인 칩(주원인·부원인)과 주간 정산(PG 원장) 표(P8). tests/console/test_monitoring.py와 같은 principal·
FakeMonitoring 패턴을 쓰되, 원장 필드·primary_cause가 있는 재생/경보와 옛(원장 없음) 재생/경보를 따로 둔다.
"""

import base64
import json
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from console import i18n
from console.app import ConsoleDeps, create_app
from console.auth import CREDIT_OFFICER
from console.monitoring import loan_view
from journey.models import KST
from shared.contracts import USD_V1

OID = "http://schemas.microsoft.com/identity/claims/objectidentifier"
NOW = datetime(2026, 11, 2, 9, 0, tzinfo=KST)
KEY = b"console-test-pseudonym-key-0123456789"

BASELINE = {"avg_weekly_revenue_cents": 90_000, "cash_buffer_days": 30.0}
USD = USD_V1.model_dump()


def principal(*roles, oid):
    claims = [{"typ": OID, "val": oid}, {"typ": "name", "val": oid}] + [{"typ": "roles", "val": r} for r in roles]
    body = {"auth_typ": "aad", "name_typ": "name", "role_typ": "roles", "claims": claims}
    return {"X-MS-CLIENT-PRINCIPAL": base64.b64encode(json.dumps(body).encode()).decode()}


OFFICER = principal(CREDIT_OFFICER, oid="oid-officer")


def _row(week: int, **ledger) -> dict:
    start = date(2026, 9, 1) + timedelta(weeks=week - 1)
    row = {
        "week": week, "start": start.isoformat(), "end": (start + timedelta(days=6)).isoformat(),
        "end_balance_cents": 140_000, "revenue_cents": 50_000, "expected_revenue_cents": 90_000,
        "revenue_vs_expected": 0.556,
    }
    row.update(ledger)
    return row


LEDGER_ROWS = [
    _row(1, order_gross_cents=500_000, returns_cents=20_000, held_cents=0, deductions_cents=40_000,
         settle_net_cents=440_000, return_rate=0.04, deduction_rate=0.08, orders_vs_expected=1.0),
    _row(2, order_gross_cents=480_000, returns_cents=25_000, held_cents=0, deductions_cents=42_000,
         settle_net_cents=413_000, return_rate=0.05, deduction_rate=0.09, orders_vs_expected=0.95),
    _row(3, order_gross_cents=450_000, returns_cents=30_000, held_cents=150_000, deductions_cents=45_000,
         settle_net_cents=225_000, return_rate=0.07, deduction_rate=0.10, orders_vs_expected=0.85),
]


def _weeks(rows: list[dict]) -> list[dict]:
    return [{"week": r["week"], "row": r, "triggers": [], "new_triggers": [], "classification": None,
             "investigation": None, "alert_id": None} for r in rows]


def make_loan_with_ledger() -> dict:
    monitoring = {
        "replay_id": "rp-l1", "consent_id": "m-l1", "flow_start": "2026-09-01", "started_at": NOW.isoformat(),
        "mode": "inline", "status": "replaying", "processed_week": 3, "seen_triggers": ["settlement_hold"],
        "overrides": {}, "weeks": _weeks(LEDGER_ROWS), "alert_ids": ["ew-rp-l1-w03"], "case_ids": [], "error": None,
        "pg": "ok", "ledger_baseline": None, "holds": [],
        "escalation": {"stage1": {"alert_id": "ew-rp-l1-w03", "on": "2026-09-22", "status": "sent", "reason": None},
                       "stage2": {"alert_id": "ew-rp-l1-w03", "on": "2026-09-22", "status": "skipped",
                                  "reason": "no_options"}},
    }
    return {
        "id": "app-ledger", "loan_id": "app-ledger", "application_id": "app-ledger",
        "applicant_id": "seller-dailylook-01", "industry": "카페", "underwriting_consent_id": "c-1",
        "decision": "approve", "amount_cents": 2_000_000, "tenor_months": 12, **USD,
        "approved_at": "2026-10-31T09:00:00+09:00", "baseline": BASELINE, "monitoring": monitoring,
        "repayment": None, "updated_at": NOW.isoformat(),
    }


def make_alert_with_cause() -> dict:
    return {
        "id": "ew-rp-l1-w03", "schema_version": "1", "alert_id": "ew-rp-l1-w03", "loan_id": "app-ledger", "week": 3,
        "as_of": "2026-09-21", "severity": "high", "summary": "3주차 정산 보류가 길어지고 고금리 상환이 겹쳤다",
        "signals": [{"kind": "settlement_hold", "text": "3주차 보류액이 기준의 30%를 넘는다",
                     "metric_ids": ["W:3:held"], "txn_ids": []}],
        "recommended_action": "hardship_review", "triggers": ["settlement_hold", "new_debt"],
        "models": {"investigator": "gpt-5.4"}, "replay_id": "rp-l1", "status": "open",
        "created_at": NOW.isoformat(), "event_error": None, "collections": None, "restructure": None,
        "primary_cause": "settlement_hold", "secondary_causes": ["high_cost_borrowing"],
        "check_action": "정산 보류 해제 예정일과 다른 계좌 가용자금을 확인하세요.",
    }


def make_legacy_loan() -> dict:
    """원장 필드·ledger_baseline이 없는 옛 재생 문서(2026-11-11 이전)."""
    row = {
        "week": 1, "start": "2026-08-01", "end": "2026-08-07", "end_balance_cents": 100_000, "revenue_cents": 40_000,
        "expected_revenue_cents": 90_000, "revenue_vs_expected": 0.444,
    }
    monitoring = {
        "replay_id": "rp-legacy", "consent_id": "m-legacy", "flow_start": "2026-08-01", "started_at": NOW.isoformat(),
        "mode": "inline", "status": "completed", "processed_week": 1, "seen_triggers": ["inflow_drop"],
        "overrides": {}, "weeks": [{"week": 1, "row": row, "triggers": ["inflow_drop"],
                                     "new_triggers": ["inflow_drop"], "classification": None,
                                     "investigation": {"decision": "alert", "reason": "r", "record": {}},
                                     "alert_id": "ew-rp-legacy-w01"}],
        "alert_ids": ["ew-rp-legacy-w01"], "case_ids": [], "error": None,
        # 옛 재생 문서에는 pg·ledger_baseline 키가 아예 없었다.
    }
    return {
        "id": "app-legacy", "loan_id": "app-legacy", "application_id": "app-legacy",
        "applicant_id": "seller-dailylook-01", "industry": "카페", "underwriting_consent_id": "c-1",
        "decision": "approve", "amount_cents": 1_000_000, "tenor_months": 12, **USD,
        "approved_at": "2026-09-30T09:00:00+09:00", "baseline": BASELINE, "monitoring": monitoring,
        "repayment": None, "updated_at": NOW.isoformat(),
    }


def make_legacy_alert() -> dict:
    """primary_cause·secondary_causes 필드가 아예 없는 옛 경보 문서."""
    return {
        "id": "ew-rp-legacy-w01", "schema_version": "1", "alert_id": "ew-rp-legacy-w01", "loan_id": "app-legacy",
        "week": 1, "as_of": "2026-08-07", "severity": "medium", "summary": "1주차 매출이 기준보다 크게 줄었다",
        "signals": [{"kind": "inflow_drop", "text": "1주차 매출 급감", "metric_ids": ["W:1:revenue"], "txn_ids": []}],
        "recommended_action": "monitor", "triggers": ["inflow_drop"], "models": {"investigator": "gpt-5.4"},
        "replay_id": "rp-legacy", "status": "open", "created_at": NOW.isoformat(), "event_error": None,
        "collections": None, "restructure": None,
    }


@pytest.fixture
def loan_with_ledger():
    return make_loan_with_ledger()


@pytest.fixture
def alert_with_cause():
    return make_alert_with_cause()


@pytest.fixture
def legacy_loan():
    return make_legacy_loan()


@pytest.fixture
def legacy_alert():
    return make_legacy_alert()


CONTACTS = {"id": "contacts-rp-l1", "loan_id": "app-ledger", "contacts": [
    {"ref": "rp-l1-s1", "on": "2026-09-22", "at": "2026-09-22T10:00:00+09:00", "script_id": "balance_warning",
     "status": "sent", "reason": None, "by": "early_warning",
     "text": "다음 상환일 2026-10-01 전에 잔고가 부족할 수 있어 미리 알려 드립니다."},
]}


class FakeMonitoring:
    def __init__(self, loans, alerts):
        self.loans = {d["id"]: d for d in loans}
        self.alerts = alerts

    def get_contacts(self, loan_id, replay_id):
        return CONTACTS if (loan_id, replay_id) == ("app-ledger", "rp-l1") else None

    def list_loans(self, limit):
        return list(self.loans.values())[:limit]

    def get_loan(self, loan_id):
        return self.loans.get(loan_id)

    def list_alerts(self, loan_id, replay_id):
        return [a for a in self.alerts if a["loan_id"] == loan_id and a["replay_id"] == replay_id]


class FakeRaw:
    def get_json(self, container, name):
        return None


class FakeQueue:
    def send(self, queue, message):
        pass


@pytest.fixture
def client(loan_with_ledger, alert_with_cause, legacy_loan, legacy_alert):
    store = FakeMonitoring([loan_with_ledger, legacy_loan], [alert_with_cause, legacy_alert])
    deps = ConsoleDeps(store=None, raw=FakeRaw(), queue=FakeQueue(), pseudonym_key=KEY, clock=lambda: NOW,
                       monitoring=store)
    return TestClient(create_app(deps), follow_redirects=False, cookies={"ama_locale_v2": "ko"})


def test_alert_cause_chip(loan_with_ledger, alert_with_cause):
    with i18n.use("ko"):
        v = loan_view(loan_with_ledger, [alert_with_cause], None, KEY, restore=False)
    assert v["alerts"][0]["cause_label"] == "정산 보류" and v["alerts"][0]["secondary_labels"] == ["고금리 차입"]
    assert v["ledger_rows"][2]["held_cents"] > 0 and v["ledger_note"] is None


def test_legacy_alert_and_replay_render(client, legacy_loan, legacy_alert):
    html = client.get(f"/loans/{legacy_loan['id']}", headers=OFFICER).text
    assert "주원인: —" in html and "정산 원장 없음" in html


def test_ledger_table_renders(client, loan_with_ledger):
    html = client.get(f"/loans/{loan_with_ledger['id']}", headers=OFFICER).text
    assert "주간 정산(PG 원장)" in html and "보류" in html


def test_alert_card_shows_reason_and_check_action(client, loan_with_ledger):
    html = client.get(f"/loans/{loan_with_ledger['id']}", headers=OFFICER).text
    card = html[html.index('id="ew-rp-l1-w03"'):]
    assert "사유" in card and "확인할 조치" in card
    assert "정산 보류 해제 예정일과 다른 계좌 가용자금을 확인하세요." in card
    # 이 경보로 나간 단계 자동 안내(1단계 발송, 2단계는 고를 옵션이 없어 건너뜀)
    assert "이 경보로 자동 발송된 안내" in card and "잔고 부족 예상 알림" in card
    assert "다음 상환일 2026-10-01 전에 잔고가 부족할 수 있어" in card
    assert "건너뜀" in card and "고를 옵션 없음" in card and "이 경보로 나간 차주 연락 없음" not in card


def test_auto_contacts_in_view(loan_with_ledger, alert_with_cause):
    v = loan_view(loan_with_ledger, [alert_with_cause], None, KEY, restore=False, contacts=CONTACTS)
    stages = v["alerts"][0]["auto_contacts"]
    assert [(c["stage"], c["status"]) for c in stages] == [(1, "sent"), (2, "skipped")]
    assert stages[0]["script_id"] == "balance_warning" and stages[0]["text"].startswith("다음 상환일")
    assert stages[1]["text"] is None


def test_auto_contacts_include_stage_three_and_auto_flag(loan_with_ledger, alert_with_cause):
    mon = loan_with_ledger["monitoring"]
    aid = alert_with_cause["id"]
    mon["escalation"] = {
        "stage1": {"alert_id": aid, "on": "2026-09-20", "status": "sent", "reason": None},
        "stage2": {"alert_id": aid, "on": "2026-09-27", "status": "sent", "reason": None, "auto": True, "change_id": "ac-x-s2"},
        "stage3": {"alert_id": aid, "on": "2026-10-04", "status": "skipped", "reason": "already_moved", "auto": True, "change_id": None},
    }
    v = loan_view(loan_with_ledger, [alert_with_cause], None, KEY, restore=False, contacts=CONTACTS)
    stages = v["alerts"][0]["auto_contacts"]
    assert [(c["stage"], c["status"], c["auto"]) for c in stages] == [(1, "sent", False), (2, "sent", True), (3, "skipped", True)]
    assert (stages[1]["script_id"], stages[2]["script_id"]) == ("auto_move_notice", "auto_split_notice")
    assert (stages[1]["change_id"], stages[2]["change_id"]) == ("ac-x-s2", None)
    assert v["auto_adjust"] == "none"


def test_loan_page_shows_auto_applied_history_and_consent(loan_with_ledger, alert_with_cause):
    aid = alert_with_cause["id"]
    loan_with_ledger["auto_adjust"] = {"consented": True, "terms_version": "aa-v1",
                                       "consented_at": "2026-09-01T00:00:00+00:00", "withdrawn_at": None}
    loan_with_ledger["monitoring"]["escalation"] = {
        "stage1": None,
        "stage2": {"alert_id": aid, "on": "2026-09-27", "status": "sent", "reason": None, "auto": True, "change_id": "ac-x-s2"},
        "stage3": {"alert_id": aid, "on": "2026-10-04", "status": "skipped", "reason": "already_moved", "auto": True, "change_id": None},
    }
    loan_with_ledger["repayment"] = {"installment_cents": 100, "schedule": [
        {"no": 2, "due_on": "2026-10-05", "status": "scheduled", "txn_id": None, "case_id": None}]}
    loan_with_ledger["repayment"]["plan_history"] = [{
        "change_id": "ac-x-s2", "option": "move", "applied_from": "2026-09-28",
        "before": [{"key": "i2", "due_on": "2026-10-01", "amount_cents": 100}],
        "after": [{"key": "i2", "due_on": "2026-10-05", "amount_cents": 100}],
        "officer_id": None, "decided_at": "2026-09-27T01:00:00+00:00", "decided_by": "auto", "consent_terms_version": "aa-v1"}]
    deps = ConsoleDeps(store=None, raw=FakeRaw(), queue=FakeQueue(), pseudonym_key=KEY, clock=lambda: NOW,
                       monitoring=FakeMonitoring([loan_with_ledger], [alert_with_cause]))
    client = TestClient(create_app(deps), follow_redirects=False, cookies={"ama_locale_v2": "ko"})
    html = client.get(f"/loans/{loan_with_ledger['id']}", headers=OFFICER).text
    # "Automatic schedule adjustment"는 고객 콘솔(Task 5)이 이미 "상환 일정 자동 조정"으로 옮겼다(카탈로그 중복 금지).
    for s in ("사전 동의에 따라 자동 적용(aa-v1)", "이미 미룬 회차", "상환일 자동 이동 안내", "<dt>상환 일정 자동 조정</dt><dd>켜짐</dd>"):
        assert s in html, s
    history = html[html.index("상환 일정 변경 이력"):]
    history = history[:history.index("</table>")]
    assert "사전 동의에 따라 자동 적용(aa-v1)" in history and "None" not in history
    assert "사전 동의에 따라 자동 적용(aa-v1)" in html[html.index('id="ew-rp-l1-w03"'):]


def test_loan_page_labels_stage_three_skipped_by_withdrawal(loan_with_ledger, alert_with_cause):
    aid = alert_with_cause["id"]
    loan_with_ledger["monitoring"]["escalation"] = {
        "stage1": None, "stage2": None,
        "stage3": {"alert_id": aid, "on": "2026-10-04", "status": "skipped", "reason": "auto_adjust_withdrawn",
                   "auto": True, "change_id": None},
    }
    deps = ConsoleDeps(store=None, raw=FakeRaw(), queue=FakeQueue(), pseudonym_key=KEY, clock=lambda: NOW,
                       monitoring=FakeMonitoring([loan_with_ledger], [alert_with_cause]))
    client = TestClient(create_app(deps), follow_redirects=False, cookies={"ama_locale_v2": "ko"})
    html = client.get(f"/loans/{loan_with_ledger['id']}", headers=OFFICER).text
    assert "자동 조정 철회" in html and "auto_adjust_withdrawn" not in html


def test_loan_page_shows_auto_adjust_absent_for_old_loan(client, legacy_loan):
    html = client.get(f"/loans/{legacy_loan['id']}", headers=OFFICER).text
    assert "<dt>상환 일정 자동 조정</dt><dd>동의 없음</dd>" in html


def test_old_alert_without_check_action_renders(client, legacy_loan):
    html = client.get(f"/loans/{legacy_loan['id']}", headers=OFFICER).text
    card = html[html.index('id="ew-rp-legacy-w01"'):]
    assert "1주차 매출이 기준보다 크게 줄었다" in card and "확인할 조치" not in card
    assert "이 경보로 자동 발송된 안내" not in card and "이 경보로 나간 차주 연락 없음" in card
