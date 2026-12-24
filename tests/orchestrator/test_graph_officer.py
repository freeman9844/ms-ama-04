"""신청 여정 전이 함수(심사역 대기·SLA·철회·모니터링 등록·목적 종료)."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from journey.activities import Deps, end_consent_purpose, send_purpose_end
from journey.consent import sweep_raw_repairs
from journey.models import PURPOSE_END_GRACE_DAYS, UsdConsentCommand
from journey.graph import (
    FLAG_ASSESSMENT_UNAVAILABLE,
    FLAG_MONITORING_UNAVAILABLE,
    FLAG_POLICY_UNAVAILABLE,
    Event,
    Step,
    transition,
)
from shared.consent_inbox import INBOX_CONTAINER
from tests.orchestrator.graph_driver import (
    ASSESSED,
    COMPLETE,
    CONSENT,
    ELIGIBLE,
    NOW,
    START,
    UNDERWRITING,
    USD,
    acts,
    boom,
    drive,
    purpose_ends,
    resume,
    statuses,
)
from tests.runtime.fakes import FakeBus

INELIGIBLE = {**USD, "application_id": "app-1", "decision": "ineligible", "max_amount_cents": 0, "rate_band": None}
APPROVE = {**USD, "decision": "approve", "officer_id": "officer-1", "amount_cents": 800_000}
DECLINE = {**USD, "decision": "decline", "officer_id": "officer-1", "reason": "정책 부적격"}
OVER_REQUEST = {**APPROVE, "amount_cents": 600_000, "policy_override": True, "reason": "주거래처 계약서로 매출 소명"}
WITHDRAW = {"consent_id": "c-1", "requested_by": "borrower:seller-dailylook-01"}
OTHER = {"consent_id": "c-9", "requested_by": "borrower:x"}
LATER = NOW + timedelta(hours=1)


def awaiting(payload=START, activities=None):
    doc, _ = drive(payload, activities or acts())
    assert doc["status"] == "awaiting_officer" and doc["run"]["phase"] == "officer"
    return doc


def before_assessed():
    """평가 결과를 기다리는 문서와 그 평가 명령."""
    _, trace = drive(START, acts())
    doc = next(d for d in trace.saved if d["run"]["phase"] == "assess")
    (cmd,) = trace.called("assess_credit")
    return doc, cmd.cmd


def assessed(doc, at=LATER):
    doc = deepcopy(doc)
    doc["run"]["running"] = {"token": "assess_credit:1", "started_at": NOW.isoformat()}
    return transition(doc, Event("step_done", token="assess_credit:1", payload=ASSESSED), at)


def errors(doc):
    return [a["error"] for a in doc["decision_attempts"]]


def wakes(trace):
    """문서에 걸렸던 깨우기 시각(바뀐 순서대로)."""
    seen = []
    for d in trace.saved:
        wake = d["run"]["wake_at"]
        if wake and (not seen or seen[-1] != wake):
            seen.append(wake)
    return seen


# ---- 브리프 테스트 ----

def test_awaiting_sets_sla_and_wake():
    doc = awaiting()
    deadline = (NOW + timedelta(hours=24)).isoformat()
    assert doc["sla"] == {"hours": 24, "close_hours": 168, "deadline": deadline, "escalated": False}
    assert (doc["run"]["wake_kind"], doc["run"]["wake_at"]) == ("sla", deadline)


def test_sla_timer_escalates_then_close_timer_closes():
    doc = awaiting()
    wake = doc["run"]["wake_at"]
    step = transition(doc, Event("timer", token=wake), datetime.fromisoformat(wake))
    close_at = (NOW + timedelta(hours=168)).isoformat()
    esc = step.doc
    assert esc["status"] == "escalated" and step.commands == []
    assert esc["sla"]["escalated"] is True and esc["sla"]["deadline"] == close_at
    assert (esc["run"]["wake_at"], esc["run"]["wake_kind"]) == (close_at, "close")
    # 지난 SLA 타이머가 다시 와도 바뀌지 않는다.
    again = transition(esc, Event("timer", token=wake), datetime.fromisoformat(close_at))
    assert again.doc == esc and again.commands == []

    closed = transition(esc, Event("timer", token=close_at), datetime.fromisoformat(close_at))
    assert closed.doc["status"] == "closed_no_decision"
    (cmd,) = closed.commands
    assert (cmd.mode, cmd.step) == ("inline", "end_consent_purpose")
    assert cmd.payload == {"consent_id": "c-1", "purpose": "closed_no_decision", "application_id": "app-1",
                           "requested_at": close_at}
    assert closed.doc["run"]["wake_at"] is None and closed.doc["run"]["phase"] == "end_purpose"


def test_timer_before_wake_at_is_ignored():
    doc = awaiting()
    wake = doc["run"]["wake_at"]
    early = transition(doc, Event("timer", token=wake), datetime.fromisoformat(wake) - timedelta(seconds=1))
    assert early.doc == doc and early.commands == []


def test_valid_decision_approves_and_registers_monitoring():
    doc = awaiting()
    step = transition(doc, Event("officer_decision", payload=APPROVE), LATER)
    new = step.doc
    assert new["status"] == "approved" and statuses(new)[-1] == "approved"
    decision = new["officer_decision"]
    assert (decision["decision"], decision["amount_cents"], decision["at"]) == ("approve", 800_000, LATER.isoformat())
    (cmd,) = step.commands
    assert (cmd.mode, cmd.step, cmd.token) == ("inline", "register_monitoring", "register_monitoring:1")
    assert new["run"]["phase"] == "monitoring" and new["run"]["wake_at"] is None
    new["run"]["running"] = {"token": cmd.token, "started_at": LATER.isoformat()}
    done = transition(new, Event("step_done", token=cmd.token, payload={"loan_id": "app-1"}), LATER)
    assert done.commands == [] and done.doc["run"]["phase"] == "done"
    assert done.doc["monitoring"] == {"loan_id": "app-1", "registered_at": LATER.isoformat()}
    assert done.doc["status"] == "approved"


def test_decline_ends_purpose_declined():
    doc = awaiting()
    step = transition(doc, Event("officer_decision", payload=DECLINE), LATER)
    assert step.doc["status"] == "declined"
    (cmd,) = step.commands
    assert (cmd.step, cmd.payload["purpose"]) == ("end_consent_purpose", "declined")
    assert step.doc["run"]["end_purpose"] == "declined"
    done = transition(step.doc, Event("step_done", token=cmd.token, payload={"consent_id": "c-1"}), LATER)
    assert done.doc["run"]["phase"] == "done" and done.doc["status"] == "declined" and done.commands == []


def test_invalid_decision_is_recorded_and_keeps_waiting():
    doc = awaiting()
    over = {**APPROVE, "amount_cents": 900_000}
    step = transition(doc, Event("officer_decision", payload=over), LATER)
    assert step.commands == []
    assert step.doc["decision_attempts"] == [{"at": LATER.isoformat(), "error": "amount_exceeds_policy",
                                              "payload": over}]
    assert {**step.doc, "decision_attempts": []} == doc
    garbage = transition(doc, Event("officer_decision", payload="x" * 300), LATER)
    assert garbage.doc["decision_attempts"][-1]["payload"] == {"raw": "x" * 200}


def test_decision_before_awaiting_is_recorded_and_ignored():
    doc, _ = before_assessed()
    assert doc["run"]["phase"] == "assess"
    step = transition(doc, Event("officer_decision", payload=APPROVE), LATER)
    assert step.commands == []
    assert step.doc["decision_attempts"][-1] == {"at": LATER.isoformat(), "error": "not_awaiting",
                                                 "payload": APPROVE}
    assert {**step.doc, "decision_attempts": []} == doc
    # 이후 평가가 끝나면 평소대로 심사역 대기로 간다.
    assert assessed(step.doc).doc["status"] == "awaiting_officer"


def test_withdrawal_of_application_consent_ends_withdrawn():
    doc = awaiting()
    step = transition(doc, Event("withdrawn", payload=WITHDRAW), LATER)
    new = step.doc
    assert new["status"] == "withdrawn" and step.commands == []
    assert new["withdrawal"] == {**WITHDRAW, "at": LATER.isoformat(), "reason": "consent_revoked"}
    assert new["run"]["phase"] == "done" and new["run"]["wake_at"] is None


def test_decision_after_consent_ended_withdraws_instead():
    doc = awaiting()
    step = transition(doc, Event("officer_decision", payload=APPROVE, consent_ended="consent_revoked"), LATER)
    new = step.doc
    assert new["status"] == "withdrawn" and new["officer_decision"] is None and step.commands == []
    assert errors(new)[-1] == "consent_ended"
    assert new["withdrawal"] == {"consent_id": "c-1", "requested_by": "system", "at": LATER.isoformat(),
                                 "reason": "consent_revoked"}


def test_expiry_withdrawal_records_reason():
    doc = awaiting()
    payload = {"consent_id": "c-1", "requested_by": "system", "reason": "consent_expired"}
    assert transition(doc, Event("withdrawn", payload=payload), LATER).doc["withdrawal"]["reason"] == "consent_expired"


def test_unknown_withdrawal_reason_defaults_to_revoked():
    doc = awaiting()
    step = transition(doc, Event("withdrawn", payload={**WITHDRAW, "reason": "bogus"}), LATER)
    assert step.doc["withdrawal"]["reason"] == "consent_revoked"


def test_expiry_held_before_officer_keeps_reason():
    doc, _ = before_assessed()
    held = transition(doc, Event("withdrawn", payload={**WITHDRAW, "reason": "consent_expired"}), NOW)
    new = assessed(held.doc).doc
    assert new["status"] == "withdrawn" and new["withdrawal"]["reason"] == "consent_expired"


def test_withdrawal_of_other_consent_keeps_waiting():
    doc = awaiting()
    for payload in (OTHER, "garbage", None):
        step = transition(doc, Event("withdrawn", payload=payload), LATER)
        assert step.doc == doc and step.commands == []


def test_withdrawal_before_awaiting_ends_withdrawn_on_officer_entry():
    doc, _ = before_assessed()
    held = transition(doc, Event("withdrawn", payload=json.dumps(WITHDRAW)), NOW)
    assert held.commands == [] and held.doc["status"] == doc["status"]
    assert held.doc["run"]["pending_withdrawal"] == {**WITHDRAW, "at": NOW.isoformat(), "reason": "consent_revoked"}
    step = assessed(held.doc)
    new = step.doc
    assert statuses(new)[-3:] == ["assessed", "awaiting_officer", "withdrawn"]
    assert new["withdrawal"] == {**WITHDRAW, "at": LATER.isoformat(), "reason": "consent_revoked"}
    assert step.commands == [] and new["run"]["phase"] == "done" and new["run"]["pending_withdrawal"] is None
    assert new["officer_decision"] is None


def test_withdrawal_of_other_consent_before_awaiting_is_ignored():
    # 동의가 정해지기 전(동의 단계)에 온 철회는 보관했다가, 심사역 대기 진입 때 다른 동의면 버린다.
    first = transition(None, Event("start", payload=START), NOW)
    held = transition(first.doc, Event("withdrawn", payload=OTHER), NOW)
    assert held.doc["run"]["pending_withdrawal"]["consent_id"] == "c-9"
    doc, _ = resume(Step(held.doc, first.commands), acts())
    assert doc["status"] == "awaiting_officer" and doc["run"]["pending_withdrawal"] is None
    assert doc["withdrawal"] is None
    # 동의를 아는 단계에서 다른 동의 철회는 보관하지 않는다.
    at_assess, _ = before_assessed()
    ignored = transition(at_assess, Event("withdrawn", payload=OTHER), NOW)
    assert ignored.doc == at_assess and ignored.commands == []


def test_withdrawal_held_before_failure_is_not_applied():
    first = transition(None, Event("start", payload=START), NOW)
    held = transition(first.doc, Event("withdrawn", payload=WITHDRAW), NOW)
    doc, trace = resume(Step(held.doc, first.commands), acts(underwrite=boom))
    assert doc["status"] == "failed" and doc["withdrawal"] is None
    assert purpose_ends(trace)[0]["purpose"] == "failed"


def test_stale_timer_after_decision_is_ignored():
    doc = awaiting()
    wake = doc["run"]["wake_at"]
    decided = transition(doc, Event("officer_decision", payload=DECLINE), LATER).doc
    at = datetime.fromisoformat(wake)
    for current in (decided, transition(decided, Event("step_done", token="end_consent_purpose:1"), LATER).doc):
        step = transition(current, Event("timer", token=wake), at)
        assert step.doc == current and step.commands == []
    approved = transition(doc, Event("officer_decision", payload=APPROVE), LATER).doc
    step = transition(approved, Event("timer", token=wake), at)
    assert step.doc == approved and step.commands == []


def test_monitoring_failure_keeps_approval_and_flags():
    approved = transition(awaiting(), Event("officer_decision", payload=APPROVE), LATER).doc
    step = transition(approved, Event("step_failed", token="register_monitoring:1", payload="RuntimeError: down"),
                      LATER)
    new = step.doc
    assert new["status"] == "approved" and FLAG_MONITORING_UNAVAILABLE in new["flags"]
    assert new["run"]["phase"] == "done" and new["monitoring"] is None and step.commands == []
    bad = transition(approved, Event("step_done", token="register_monitoring:1", payload={}), LATER).doc
    assert FLAG_MONITORING_UNAVAILABLE in bad["flags"] and bad["monitoring"] is None


def test_amount_above_request_is_rejected():
    doc = awaiting(activities=acts(evaluate_policy=lambda _: INELIGIBLE))
    step = transition(doc, Event("officer_decision", payload=OVER_REQUEST), LATER)
    assert errors(step.doc) == ["amount_exceeds_request"] and step.doc["status"] == "awaiting_officer"
    ok = transition(step.doc, Event("officer_decision", payload={**OVER_REQUEST, "amount_cents": 500_000}), LATER)
    assert ok.doc["status"] == "approved" and ok.doc["officer_decision"]["policy_override"] is True


def test_approval_without_underwriting_flags_monitoring_without_command():
    incomplete = {**COMPLETE, "status": "incomplete", "missing_sources": ["transactions"]}
    doc = awaiting(activities=acts(assemble_data=lambda _: incomplete))
    override = {**OVER_REQUEST, "amount_cents": 500_000}
    step = transition(doc, Event("officer_decision", payload=override), LATER)
    assert step.doc["status"] == "approved" and step.commands == []
    assert FLAG_MONITORING_UNAVAILABLE in step.doc["flags"] and step.doc["run"]["phase"] == "done"


# ---- test_journey.py에서 옮긴 테스트(심사역 대기 이후) ----

def test_happy_path_reaches_approved():
    doc, trace = drive(START, acts(), [("event", APPROVE)])
    assert doc["status"] == "approved"
    assert statuses(doc) == [
        "received", "consent_granted", "data_assembled", "underwritten", "assessed", "awaiting_officer", "approved"
    ]
    assert (doc["id"], doc["application_id"], doc["as_of"]) == ("app-1", "app-1", "2026-11-02")
    assert doc["officer_decision"]["amount_cents"] == 800_000
    assert doc["policy"] == ELIGIBLE and doc["flags"] == ["high_cost_lender_detected"]
    assert doc["consent"] == {k: CONSENT[k] for k in ("consent_id", "scopes", "expires_at")}
    assert all("secret-token" not in json.dumps(s, ensure_ascii=False) for s in trace.saved)
    assert trace.called("assemble_data")[0].payload["token"] == "secret-token"
    uw = trace.called("underwrite")[0].payload
    assert (uw["as_of"], uw["consent_id"], uw["requested_amount_cents"]) == ("2026-11-02", "c-1", 500_000)
    assert trace.called("evaluate_policy")[0].mode == "inline"
    assert doc["run"]["phase"] == "done" and doc["run"]["wake_at"] is None


def test_each_stage_is_saved_as_snapshot():
    doc, trace = drive(START, acts(), [("event", APPROVE)])
    seen = [s["status"] for s in trace.saved]
    # 한 전이에서 상태가 둘 바뀌면(assessed→awaiting_officer) 저장은 한 번이지만 timeline에는 모두 남는다.
    assert all(d["timeline"] == doc["timeline"][:len(d["timeline"])] for d in trace.saved)
    assert set(seen) == set(statuses(doc)) - {"assessed"}
    # 마지막 저장은 같은 상태에서 모니터링 등록 결과를 남긴다.
    assert seen[-2:] == ["approved", "approved"]
    assert trace.saved[-2]["monitoring"] is None and trace.saved[-1]["monitoring"] is not None
    assert trace.saved[0]["consent"] is None  # 이후 변경이 이전 저장본에 섞이지 않는다


def test_event_payload_as_json_string_is_parsed():
    doc, _ = drive(START, acts(), [("event", json.dumps(APPROVE))])
    assert doc["status"] == "approved"


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        (APPROVE, "approved"),
        (DECLINE, "declined"),
    ],
)
def test_final_status_follows_officer_decision(payload, status):
    doc, _ = drive(START, acts(), [("event", payload)])
    assert doc["status"] == status


def test_retired_conditional_decision_is_rejected_and_wait_continues():
    conditional = {**APPROVE, "decision": "conditional", "conditions": ["월별 매출 보고"]}
    doc, _ = drive(START, acts(), [("event", conditional), ("event", APPROVE)])
    assert doc["status"] == "approved"
    assert errors(doc) == ["conditional_retired"]


def test_invalid_decision_is_recorded_and_wait_continues():
    over = {**APPROVE, "amount_cents": 900_000}
    doc, trace = drive(START, acts(), [("event", over), ("event", APPROVE)])
    assert doc["status"] == "approved"
    assert errors(doc) == ["amount_exceeds_policy"]
    assert doc["decision_attempts"][0]["payload"]["amount_cents"] == 900_000
    assert "awaiting_officer" in statuses(doc) and statuses(doc).count("approved") == 1
    # 잘못된 결정은 마감을 다시 잡지 않는다.
    assert wakes(trace) == [(NOW + timedelta(hours=24)).isoformat()]


def test_ineligible_requires_override_to_approve():
    doc, _ = drive(START, acts(evaluate_policy=lambda _: INELIGIBLE), [("event", APPROVE), ("event", DECLINE)])
    assert doc["status"] == "declined"
    assert errors(doc) == ["override_required"]


def test_officer_override_approves_ineligible_and_registers_monitoring():
    override = {**APPROVE, "amount_cents": 500_000, "policy_override": True, "reason": "주거래처 계약서로 매출 소명"}
    doc, trace = drive(START, acts(evaluate_policy=lambda _: INELIGIBLE), [("event", override)])
    assert doc["status"] == "approved"
    assert doc["officer_decision"]["policy_override"] is True
    assert doc["officer_decision"]["amount_cents"] == 500_000
    assert trace.called("register_monitoring")


def test_v3_override_above_requested_amount_is_rejected():
    doc, _ = drive({**START, "journey_version": 3}, acts(evaluate_policy=lambda _: INELIGIBLE),
                   [("event", OVER_REQUEST), ("event", DECLINE)])
    assert doc["status"] == "declined"
    assert errors(doc) == ["amount_exceeds_request"]


def test_policy_unavailable_fails_closed():
    doc, trace = drive(START, acts(evaluate_policy=boom), [("event", APPROVE), ("event", DECLINE)])
    assert doc["status"] == "declined"
    assert doc["policy"] is None and FLAG_POLICY_UNAVAILABLE in doc["flags"]
    assert errors(doc) == ["override_required"]
    assert not trace.called("assess_credit") and FLAG_ASSESSMENT_UNAVAILABLE in doc["flags"]


def test_escalation_reuses_pending_event_task():
    # 마감이 지나 상향된 뒤에도 심사역 결정을 받는다.
    doc, trace = drive(START, acts(), [("timer",), ("event", APPROVE)])
    assert doc["status"] == "approved"
    assert statuses(doc)[-3:] == ["awaiting_officer", "escalated", "approved"]
    # 미결 종료는 심사역 대기 시작부터 1주일(168시간)
    assert wakes(trace) == ["2026-11-02T15:00:00+00:00", "2026-11-08T15:00:00+00:00"]
    sla = doc["sla"]
    assert sla["escalated"] is True and sla["deadline"] == "2026-11-08T15:00:00+00:00"
    assert sla["close_hours"] == 168


def test_second_timeout_closes_without_decision():
    doc, trace = drive({**START, "sla_hours": 0.5, "close_hours": 2}, acts(), [("timer",), ("timer",)])
    assert doc["status"] == "closed_no_decision"
    assert statuses(doc)[-2:] == ["escalated", "closed_no_decision"]
    assert wakes(trace) == ["2026-11-01T15:30:00+00:00", "2026-11-01T17:00:00+00:00"]


def test_approval_registers_monitoring():
    doc, trace = drive(START, acts(), [("event", {**APPROVE, "amount_cents": 700_000})])
    call = trace.called("register_monitoring")[0]
    assert call.mode == "inline"
    assert call.payload == {
        "application_id": "app-1",
        "applicant_id": "seller-dailylook-01",
        "consent_id": "c-1",
        "decision": "approve",
        **USD,
        "amount_cents": 700_000,
        "tenor_months": 6,
        "decided_at": doc["officer_decision"]["at"],
        "underwriting": {"features": UNDERWRITING["features"], "monthly": UNDERWRITING["monthly"]},
    }
    assert doc["monitoring"]["loan_id"] == "app-1"


def test_monitoring_failure_keeps_approval():
    doc, _ = drive(START, acts(register_monitoring=boom), [("event", APPROVE)])
    assert doc["status"] == "approved"
    assert FLAG_MONITORING_UNAVAILABLE in doc["flags"] and doc["monitoring"] is None


def test_decline_does_not_register_monitoring():
    doc, trace = drive(START, acts(), [("event", DECLINE)])
    assert doc["status"] == "declined" and trace.called("register_monitoring") == []


def test_withdrawal_while_awaiting_officer_ends_journey():
    doc, trace = drive(START, acts(), [("withdraw", WITHDRAW)])
    assert (doc["application_id"], doc["status"]) == ("app-1", "withdrawn")
    assert statuses(doc)[-2:] == ["awaiting_officer", "withdrawn"]
    assert doc["withdrawal"] == {**WITHDRAW, "at": doc["updated_at"], "reason": "consent_revoked"}
    assert doc["officer_decision"] is None and not trace.called("register_monitoring")
    assert doc["run"]["wake_at"] is None and doc["run"]["phase"] == "done"


def test_withdrawal_after_escalation_ends_journey():
    doc, _ = drive(START, acts(), [("timer",), ("withdraw", json.dumps(WITHDRAW))])
    assert doc["status"] == "withdrawn"
    assert statuses(doc)[-3:] == ["awaiting_officer", "escalated", "withdrawn"]


def test_withdrawal_of_another_consent_is_ignored():
    doc, _ = drive(START, acts(), [("withdraw", OTHER), ("withdraw", "garbage"), ("event", APPROVE)])
    assert doc["status"] == "approved"
    assert doc["withdrawal"] is None and "withdrawn" not in statuses(doc)


def test_decline_ends_underwriting_consent_purpose():
    doc, trace = drive(START, acts(), [("event", DECLINE)])
    assert doc["status"] == "declined"
    assert purpose_ends(trace) == [{"consent_id": "c-1", "purpose": "declined", "application_id": "app-1",
                                    "requested_at": trace.clock.isoformat()}]
    (call,) = trace.called("end_consent_purpose")
    assert call.mode == "inline"
    # 최종 상태를 저장한 뒤에 보낸다(드라이버는 문서를 저장하고 명령을 실행한다).
    first = next(d for d in trace.saved if d["status"] == "declined")
    assert first["run"]["token"] == call.token == "end_consent_purpose:1"


def test_closed_without_decision_ends_purpose():
    doc, trace = drive(START, acts(), [("timer",), ("timer",)])
    assert doc["status"] == "closed_no_decision"
    assert purpose_ends(trace) == [{"consent_id": "c-1", "purpose": "closed_no_decision", "application_id": "app-1",
                                    "requested_at": trace.clock.isoformat()}]


@pytest.mark.parametrize("outcomes", [[("event", APPROVE)], [("withdraw", WITHDRAW)]])
def test_approve_and_withdraw_do_not_end_purpose(outcomes):
    doc, trace = drive(START, acts(), outcomes)
    assert doc["status"] in ("approved", "withdrawn") and purpose_ends(trace) == []


def test_purpose_end_failure_keeps_final_status():
    doc, trace = drive(START, acts(end_consent_purpose=boom), [("event", DECLINE)])
    assert doc["status"] == "declined" and trace.saved[-1]["status"] == "declined"
    assert len(trace.called("end_consent_purpose")) == 1
    assert doc["run"]["phase"] == "done"


# ---- test_journey_steps.py에서 옮긴 테스트 ----

def test_meta_and_tags_are_passed_only_when_present():
    doc, plain = drive(START, acts(), [("event", APPROVE)])
    assert all("_tags" not in c.payload for c in plain.calls)
    assert (doc["submitted_at"], doc["source"], doc["run_id"], doc["segment"]) == (None, None, None, None)

    start = {**START, "source": "load", "run_id": "load-1", "submitted_at": "2026-11-01T14:59:00+00:00"}
    doc, tagged = drive(start, acts(), [("event", APPROVE)])
    for name in ("request_consent", "assemble_data", "underwrite", "evaluate_policy", "assess_credit"):
        assert tagged.called(name)[0].payload["_tags"] == {"source": "load", "run_id": "load-1"}
    assert "_tags" not in tagged.called("register_monitoring")[0].payload
    assert (doc["source"], doc["run_id"], doc["submitted_at"]) == ("load", "load-1", "2026-11-01T14:59:00+00:00")


# 목적 종료 활동(여정의 인라인 명령 end_consent_purpose가 실행하는 함수)

class _Store:
    def __init__(self, *docs):
        self.docs = {d["id"]: dict(deepcopy(d), _etag="1") for d in docs}
        self.inbox = []

    def read(self, container, item_id, partition_key):
        assert container == "consents"
        return deepcopy(self.docs.get(item_id))

    def replace(self, container, document, etag):
        current = self.read(container, document["id"], document["id"])
        if not current or current["_etag"] != etag:
            return False
        self.docs[document["id"]] = dict(deepcopy(document), _etag=str(int(etag) + 1))
        return True

    def pending_raw_repairs(self):
        return [cid for cid, doc in self.docs.items() if doc.get("purpose_end_pending")]

    def create_if_absent(self, container, document):
        assert container == INBOX_CONTAINER
        self.inbox.append(deepcopy(document))


def inbox(deps):
    """inbox에 남은 동의 명령."""
    return [d["command"] for d in deps.store.inbox]


P_NOW = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


def purpose_deps(status="granted", bus=None):
    store = _Store({**USD, "id": "c-1", "consent_id": "c-1", "status": status})
    return Deps(store=store, raw=None, mock=None, policy=None, events=None, pseudonym_key=b"k" * 32,
                clock=lambda: P_NOW, bus=bus)


def test_end_consent_purpose_queues_command_after_grace():
    bus = FakeBus()
    deps = purpose_deps(bus=bus)
    result = end_consent_purpose(deps, {"consent_id": "c-1", "purpose": "declined", "application_id": "app-1"})
    delete_at = P_NOW + timedelta(days=PURPOSE_END_GRACE_DAYS)
    assert result == {"consent_id": "c-1", "delete_at": delete_at.isoformat()}
    (message,) = inbox(deps)
    ((doc,), (envelope,)) = deps.store.inbox, bus.sent
    assert (envelope.queue, envelope.message_id, envelope.session_id) == ("consent", f"consent-cmd:{doc['id']}", "c-1")
    assert envelope.body == message and doc["processed_at"] is None
    command = UsdConsentCommand.model_validate(message)
    assert (command.action, command.purpose, command.requested_by) == ("purpose_end", "declined", "system:journey")
    assert command.delete_at == P_NOW + timedelta(days=30)
    # 철회 이벤트 경로와 섞이지 않게 신청 ID는 싣지 않는다. 빈 필드도 싣지 않는다.
    assert "application_id" not in message and None not in message.values()


@pytest.mark.parametrize("status", ["expired", "revoked", "purpose_ended"])
def test_send_purpose_end_skips_ended_consent(status):
    bus = FakeBus()
    deps = purpose_deps(status, bus)
    assert send_purpose_end(deps, "c-1", "declined", "system:journey") is None
    assert bus.sent == [] and inbox(deps) == []


def test_send_purpose_end_skips_missing_consent_and_uses_inbox_without_bus():
    bus = FakeBus()
    missing = purpose_deps(bus=bus)
    assert send_purpose_end(missing, "c-9", "failed", "system:journey") is None
    assert bus.sent == [] and inbox(missing) == []
    # 버스가 꺼져 있어도(pause) 명령은 inbox에 남아 job-wake가 처리한다.
    paused = purpose_deps()
    assert send_purpose_end(paused, "c-1", "failed", "system:journey") is not None
    assert [c["action"] for c in inbox(paused)] == ["purpose_end"]
    assert not paused.store.docs["c-1"].get("purpose_end_pending")


@pytest.mark.parametrize("purpose", ["declined", "closed_no_decision", "failed"])
def test_purpose_end_activity_retry_after_checkpoint_failure_keeps_deadline(purpose, monkeypatch):
    deps = purpose_deps(bus=FakeBus())
    payload = {"consent_id": "c-1", "purpose": purpose, "application_id": "app-1", "requested_at": P_NOW.isoformat()}
    with monkeypatch.context() as m:
        m.setattr(deps.store, "replace", lambda *_: False)
        with pytest.raises(RuntimeError):
            end_consent_purpose(deps, payload)
    assert not inbox(deps) and not deps.store.docs["c-1"].get("purpose_end_pending")
    result = end_consent_purpose(replace(deps, clock=lambda: P_NOW + timedelta(days=1)), payload)
    (message,) = inbox(deps)
    assert result["delete_at"] == message["delete_at"] == (P_NOW + timedelta(days=30)).isoformat()
    UsdConsentCommand.model_validate(message)


@pytest.mark.parametrize("purpose", ["declined", "closed_no_decision", "failed"])
def test_purpose_end_retry_keeps_deadline(purpose, monkeypatch):
    deps = purpose_deps(bus=FakeBus())
    payload = {"consent_id": "c-1", "purpose": purpose, "application_id": "app-1"}
    with monkeypatch.context() as m:
        m.setattr(deps.store, "create_if_absent", lambda c, doc: boom(doc))
        with pytest.raises(RuntimeError):
            end_consent_purpose(deps, payload)
    pending = deps.store.docs["c-1"].get("purpose_end_pending")
    assert pending == {"purpose": purpose, "requested_by": "system:journey",
                       "delete_at": (P_NOW + timedelta(days=30)).isoformat()}
    later = replace(deps, clock=lambda: P_NOW + timedelta(days=1))
    sweep_raw_repairs(later)
    assert not deps.store.docs["c-1"].get("purpose_end_pending")
    sweep_raw_repairs(later)
    (message,) = inbox(deps)
    assert len(deps.bus.sent) == 1
    assert message == {**USD, "consent_id": "c-1", "action": "purpose_end", **pending}


@pytest.mark.parametrize("prior", ["purpose_end_pending", "purpose_end"])
def test_purpose_end_repeat_uses_earlier_deadline(prior):
    deps = purpose_deps(bus=FakeBus())
    earlier = (P_NOW + timedelta(days=2)).isoformat()
    record = {"purpose": "declined", "delete_at": earlier}
    record.update({"requested_by": "system:journey"} if prior == "purpose_end_pending" else {"at": P_NOW.isoformat()})
    deps.store.docs["c-1"][prior] = record
    assert send_purpose_end(deps, "c-1", "declined", "system:journey") == earlier
    assert inbox(deps)[0]["delete_at"] == earlier
    assert not deps.store.docs["c-1"].get("purpose_end_pending")


def test_purpose_end_invalid_request_cannot_dispatch_existing_pending():
    deps = purpose_deps(bus=FakeBus())
    pending = {"purpose": "failed", "requested_by": "system:journey", "delete_at": P_NOW.isoformat()}
    deps.store.docs["c-1"]["purpose_end_pending"] = pending
    with pytest.raises(ValidationError):
        send_purpose_end(deps, "c-1", "invalid", "system:journey")
    assert not inbox(deps) and deps.store.docs["c-1"]["purpose_end_pending"] == pending


def test_purpose_end_cleanup_preserves_concurrent_request(monkeypatch):
    deps = purpose_deps(bus=FakeBus())
    newer = {"purpose": "failed", "requested_by": "system:journey",
             "delete_at": (P_NOW + timedelta(days=1)).isoformat()}
    write = deps.store.replace

    def race(container, doc, etag):
        if not doc.get("purpose_end_pending"):
            assert write(container, dict(doc, purpose_end_pending=newer), etag)
        return write(container, doc, etag)

    monkeypatch.setattr(deps.store, "replace", race)
    send_purpose_end(deps, "c-1", "declined", "system:journey")
    assert len(inbox(deps)) == 1
    assert deps.store.docs["c-1"].get("purpose_end_pending") == newer


def test_purpose_end_checkpoint_conflict_rechecks_revocation(monkeypatch):
    deps = purpose_deps(bus=FakeBus())
    write = deps.store.replace

    def revoke(container, doc, etag):
        current = deps.store.read(container, "c-1", "c-1")
        assert write(container, dict(current, status="revoked"), etag)
        return write(container, doc, etag)

    monkeypatch.setattr(deps.store, "replace", revoke)
    assert send_purpose_end(deps, "c-1", "declined", "system:journey") is None
    assert deps.store.docs["c-1"]["status"] == "revoked" and not inbox(deps)
