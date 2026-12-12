import json
from datetime import UTC, datetime

import pytest

from journey.orchestration import (
    ASSESS_ATTEMPTS,
    ASSESS_BACKOFF_S,
    FLAG_ASSESSMENT_UNAVAILABLE,
    FLAG_DATA_INCOMPLETE,
    FLAG_MONITORING_UNAVAILABLE,
    FLAG_POLICY_UNAVAILABLE,
)
from shared.contracts import USD_V1

USD = USD_V1.model_dump()
START = {
    **USD,
    "application_id": "app-1",
    "applicant_id": "seller-dailylook-01",
    "requested_amount_cents": 500_000,
    "requested_tenor_months": 6,
}
CONSENT = {
    "consent_id": "c-1",
    "token": "secret-token",
    "scopes": ["account", "tax", "pg"],
    "expires_at": "2027-01-30T15:00:00+00:00",
}
COMPLETE = {"status": "complete", "missing_sources": [], "flags": [], "conversation_id": "conv_1"}
UNDERWRITING = {
    "features": {"application_id": "app-1", "dscr": 3.8},
    "monthly": [{"month": "2026-10", "revenue": 1}],
    "signals": {},
    "flags": ["high_cost_lender_detected"],
}
ELIGIBLE = {**USD, "application_id": "app-1", "decision": "eligible", "max_amount_cents": 800_000, "rate_band": "A"}
INELIGIBLE = {**USD, "application_id": "app-1", "decision": "ineligible", "max_amount_cents": 0, "rate_band": None}
APPROVE = {**USD, "decision": "approve", "officer_id": "officer-1", "amount_cents": 800_000}
DECLINE = {**USD, "decision": "decline", "officer_id": "officer-1", "reason": "정책 부적격"}
ASSESSMENT = {"schema_version": "2", "application_id": "app-1", "recommendation": "approve", "review": {"passed": True, "rounds": 1}}
ASSESSED = {"assessment": ASSESSMENT, "flags": [], "record": {"rounds": [{"round": 1}]}}


def acts(**overrides):
    base = {
        "request_consent": lambda _: CONSENT,
        "assemble_data": lambda _: COMPLETE,
        "underwrite": lambda _: UNDERWRITING,
        "evaluate_policy": lambda _: ELIGIBLE,
        "assess_credit": lambda _: ASSESSED,
        "register_monitoring": lambda p: {"loan_id": p["application_id"]},
        "end_consent_purpose": lambda p: {"consent_id": p["consent_id"], "delete_at": None},
    }
    return base | overrides


def boom(_):
    raise RuntimeError("down")


def statuses(ctx):
    return [s["status"] for s in ctx.saved[-1]["timeline"]]


def test_happy_path_reaches_approved(run_journey):
    result, ctx = run_journey(START, acts(), [("event", APPROVE)])
    assert result == {"application_id": "app-1", "status": "approved"}
    assert statuses(ctx) == [
        "received", "consent_granted", "data_assembled", "underwritten", "assessed", "awaiting_officer", "approved"
    ]
    doc = ctx.saved[-1]
    assert (doc["id"], doc["application_id"], doc["as_of"]) == ("app-1", "app-1", "2026-11-02")
    assert doc["officer_decision"]["amount_cents"] == 800_000
    assert doc["policy"] == ELIGIBLE and doc["flags"] == ["high_cost_lender_detected"]
    assert doc["consent"] == {k: CONSENT[k] for k in ("consent_id", "scopes", "expires_at")}
    assert all("secret-token" not in json.dumps(s, ensure_ascii=False) for s in ctx.saved)
    assert ctx.called("assemble_data")[0].input["token"] == "secret-token"
    uw = ctx.called("underwrite")[0].input
    assert (uw["as_of"], uw["consent_id"], uw["requested_amount_cents"]) == ("2026-11-02", "c-1", 500_000)
    assert ctx.called("evaluate_policy")[0].retry == "RETRY"
    assert ctx.timers[0].cancelled and ctx.custom_status == "approved"


def test_each_stage_is_saved_as_snapshot(run_journey):
    _, ctx = run_journey(START, acts(), [("event", APPROVE)])
    # 마지막 저장은 같은 상태에서 모니터링 등록 결과를 남긴다.
    assert [s["status"] for s in ctx.saved] == [*statuses(ctx), "approved"]
    assert ctx.saved[0]["consent"] is None  # 이후 변경이 이전 저장본에 섞이지 않는다
    assert all(c.input["container"] == "applications" for c in ctx.called("save_document"))


def test_event_payload_as_json_string_is_parsed(run_journey):
    result, _ = run_journey(START, acts(), [("event", json.dumps(APPROVE))])
    assert result["status"] == "approved"


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        (APPROVE, "approved"),
        (DECLINE, "declined"),
    ],
)
def test_final_status_follows_officer_decision(run_journey, payload, status):
    result, _ = run_journey(START, acts(), [("event", payload)])
    assert result["status"] == status


def test_retired_conditional_decision_is_rejected_and_wait_continues(run_journey):
    conditional = {**APPROVE, "decision": "conditional", "conditions": ["월별 매출 보고"]}
    result, ctx = run_journey(START, acts(), [("event", conditional), ("event", APPROVE)])
    assert result["status"] == "approved"
    assert [a["error"] for a in ctx.saved[-1]["decision_attempts"]] == ["conditional_retired"]


def test_invalid_decision_is_recorded_and_wait_continues(run_journey):
    over = {**APPROVE, "amount_cents": 900_000}
    result, ctx = run_journey(START, acts(), [("event", over), ("event", APPROVE)])
    assert result["status"] == "approved"
    doc = ctx.saved[-1]
    assert [a["error"] for a in doc["decision_attempts"]] == ["amount_exceeds_policy"]
    assert doc["decision_attempts"][0]["payload"]["amount_cents"] == 900_000
    assert "awaiting_officer" in statuses(ctx) and statuses(ctx).count("approved") == 1
    assert len(ctx.timers) == 2 and ctx.timers[0].input == ctx.timers[1].input
    assert ctx.timers[0].cancelled


def test_ineligible_requires_override_to_approve(run_journey):
    result, ctx = run_journey(
        START, acts(evaluate_policy=lambda _: INELIGIBLE), [("event", APPROVE), ("event", DECLINE)]
    )
    assert result["status"] == "declined"
    assert [a["error"] for a in ctx.saved[-1]["decision_attempts"]] == ["override_required"]


def test_officer_override_approves_ineligible_and_registers_monitoring(run_journey):
    override = {**APPROVE, "amount_cents": 500_000, "policy_override": True, "reason": "주거래처 계약서로 매출 소명"}
    result, ctx = run_journey(START, acts(evaluate_policy=lambda _: INELIGIBLE), [("event", override)])
    doc = ctx.saved[-1]
    assert result["status"] == "approved"
    assert doc["officer_decision"]["policy_override"] is True
    assert doc["officer_decision"]["amount_cents"] == 500_000
    assert ctx.called("register_monitoring")


V2_START = {**START, "journey_version": 2}
OVER_REQUEST = {**APPROVE, "amount_cents": 600_000, "policy_override": True, "reason": "주거래처 계약서로 매출 소명"}


def test_v3_override_above_requested_amount_is_rejected(run_journey):
    result, ctx = run_journey({**START, "journey_version": 3}, acts(evaluate_policy=lambda _: INELIGIBLE),
                              [("event", OVER_REQUEST), ("event", DECLINE)])
    assert result["status"] == "declined"
    assert [a["error"] for a in ctx.saved[-1]["decision_attempts"]] == ["amount_exceeds_request"]


def test_pre_v3_instance_keeps_old_override_rule_on_replay(run_journey):
    # 배포 전 인스턴스는 기록 재생이 깨지지 않게 신청 금액 상한 없이 예전 규칙을 따른다.
    result, ctx = run_journey(V2_START, acts(evaluate_policy=lambda _: INELIGIBLE), [("event", OVER_REQUEST)])
    assert result["status"] == "approved" and ctx.saved[-1]["officer_decision"]["amount_cents"] == 600_000

def test_policy_unavailable_fails_closed(run_journey):
    result, ctx = run_journey(START, acts(evaluate_policy=boom), [("event", APPROVE), ("event", DECLINE)])
    doc = ctx.saved[-1]
    assert result["status"] == "declined"
    assert doc["policy"] is None and FLAG_POLICY_UNAVAILABLE in doc["flags"]
    assert [a["error"] for a in doc["decision_attempts"]] == ["override_required"]
    assert not ctx.called("assess_credit") and FLAG_ASSESSMENT_UNAVAILABLE in doc["flags"]


def test_assessment_runs_after_policy_without_retry(run_journey):
    _, ctx = run_journey(START, acts(), [("event", APPROVE)])
    (call,) = ctx.called("assess_credit")
    assert call.retry is None
    assert call.input == {
        "application_id": "app-1", "consent_id": "c-1", "underwriting": UNDERWRITING, "policy": ELIGIBLE, **USD
    }
    names = [c.name for c in ctx.calls if c.name != "save_document"]
    assert names.index("evaluate_policy") < names.index("assess_credit")
    doc = ctx.saved[-1]
    assert doc["assessment"] == ASSESSMENT and doc["assessment_run"] == ASSESSED["record"]


def test_assessment_flags_are_recorded(run_journey):
    not_passed = {**ASSESSED, "flags": ["review_not_passed"]}
    _, ctx = run_journey(START, acts(assess_credit=lambda _: not_passed), [("event", APPROVE)])
    assert "review_not_passed" in ctx.saved[-1]["flags"] and "assessed" in statuses(ctx)


UNAVAILABLE = {"assessment": None, "flags": [FLAG_ASSESSMENT_UNAVAILABLE],
               "record": {"rounds": [{"round": 1, "analyst_error": "AgentError: HTTP 400 tools not supported"}]}}


def sequence(*results):
    """호출마다 다음 결과를 낸다(예외 함수면 호출)."""
    it = iter(results)

    def act(payload):
        r = next(it)
        return r(payload) if callable(r) else r

    return act


@pytest.mark.parametrize("assess", [boom, lambda _: UNAVAILABLE])
def test_assessment_failure_retries_once_then_fails_without_officer(run_journey, assess):
    result, ctx = run_journey(START, acts(assess_credit=assess), [("event", APPROVE)])
    doc = ctx.saved[-1]
    assert result["status"] == "failed"
    assert len(ctx.called("assess_credit")) == 2
    assert "assessed" not in statuses(ctx) and "awaiting_officer" not in statuses(ctx)
    assert not ctx.timers and doc["officer_decision"] is None
    assert doc["assessment"] is None and doc["flags"].count(FLAG_ASSESSMENT_UNAVAILABLE) == 1
    assert doc["error"]["stage"] == "assess_credit"


def test_assessment_failure_message_hides_agent_error(run_journey):
    _, ctx = run_journey(START, acts(assess_credit=lambda _: UNAVAILABLE), [])
    assert ctx.saved[-1]["error"]["message"] == f"No reviewed assessment after {ASSESS_ATTEMPTS} attempts."


def test_assessment_retry_recovers_and_reaches_officer(run_journey):
    result, ctx = run_journey(START, acts(assess_credit=sequence(UNAVAILABLE, ASSESSED)), [("event", APPROVE)])
    doc = ctx.saved[-1]
    assert result["status"] == "approved"
    assert len(ctx.called("assess_credit")) == 2 and "assessed" in statuses(ctx)
    assert doc["assessment"] == ASSESSMENT and FLAG_ASSESSMENT_UNAVAILABLE not in doc["flags"]
    assert [s["outcome"] for s in doc["steps"] if s["step"] == "assess"] == ["failed", "ok"]


def test_assessment_attempts_accumulate_across_retries(run_journey):
    first = {**UNAVAILABLE, "attempt": {"outcome": "review_not_passed", "rounds": [{"round": 1}]}}
    second = {**ASSESSED, "attempt": {"outcome": "passed", "rounds": [{"round": 1}]}}
    calls = iter([first, second])
    _, ctx = run_journey(START, acts(assess_credit=lambda _: next(calls)), [("event", APPROVE)])
    assert ctx.saved[-1]["assessment_attempts"] == [
        {"attempt": 1, "outcome": "review_not_passed", "rounds": [{"round": 1}]},
        {"attempt": 2, "outcome": "passed", "rounds": [{"round": 1}]},
    ]


def test_activity_exception_is_an_attempt(run_journey):
    _, ctx = run_journey(START, acts(assess_credit=boom), [])
    assert [a["outcome"] for a in ctx.saved[-1]["assessment_attempts"]] == ["activity_failed"] * ASSESS_ATTEMPTS


def test_attempt_numbers_continue_after_exception_and_missing_summary(run_journey):
    _, ctx = run_journey(START, acts(assess_credit=sequence(boom, ASSESSED)), [("event", APPROVE)])
    assert ctx.saved[-1]["assessment_attempts"] == [
        {"attempt": 1, "outcome": "activity_failed", "rounds": []},
        {"attempt": 2, "outcome": "unknown", "rounds": []},
    ]


V2 = {**START, "journey_version": 2}


def failed_with(outcome):
    return {**UNAVAILABLE, "attempt": {"outcome": outcome, "rounds": []}}


def waits(ctx):
    # 백오프 타이머만 센다. 심사역 대기 타이머는 sla_hours 단위라 훨씬 길다.
    return [s for s in ((t.input - t.created_at).total_seconds() for t in ctx.timers) if s <= ASSESS_BACKOFF_S * 2]


def test_v2_transient_failure_waits_then_recovers(run_journey):
    result, ctx = run_journey(V2, acts(assess_credit=sequence(failed_with("analyst_unavailable"), ASSESSED)),
                              [("event", APPROVE)])
    assert result["status"] == "approved"
    assert len(ctx.called("assess_credit")) == 2
    assert waits(ctx) == [60.0]


def test_v2_two_transient_failures_extend_to_third_attempt(run_journey):
    seq = sequence(failed_with("reviewer_unavailable"), boom, ASSESSED)
    result, ctx = run_journey(V2, acts(assess_credit=seq), [("event", APPROVE)])
    assert result["status"] == "approved" and len(ctx.called("assess_credit")) == 3
    assert waits(ctx) == [60.0, 120.0]
    assert [a["outcome"] for a in ctx.saved[-1]["assessment_attempts"]] == [
        "reviewer_unavailable", "activity_failed", "unknown"]


def test_v2_transient_then_content_failure_uses_extended_limit_without_wait(run_journey):
    seq = sequence(failed_with("analyst_unavailable"), failed_with("review_not_passed"), ASSESSED)
    result, ctx = run_journey(V2, acts(assess_credit=seq), [("event", APPROVE)])
    assert result["status"] == "approved" and len(ctx.called("assess_credit")) == 3
    assert waits(ctx) == [60.0]


def test_v2_content_failures_stop_at_two_without_wait(run_journey):
    result, ctx = run_journey(V2, acts(assess_credit=lambda _: failed_with("review_not_passed")), [])
    assert result["status"] == "failed" and len(ctx.called("assess_credit")) == 2 and not ctx.timers
    assert ctx.saved[-1]["error"]["message"] == "No reviewed assessment after 2 attempts."


def test_v2_permanent_call_failures_stop_at_two_without_wait(run_journey):
    permanent = {**UNAVAILABLE, "attempt": {"outcome": "analyst_unavailable", "rounds": [], "permanent": True}}
    result, ctx = run_journey(V2, acts(assess_credit=lambda _: permanent), [])
    assert result["status"] == "failed" and len(ctx.called("assess_credit")) == 2 and not ctx.timers
    assert [a.get("permanent") for a in ctx.saved[-1]["assessment_attempts"]] == [True, True]


def test_v2_permanent_then_transient_failure_still_waits(run_journey):
    permanent = {**UNAVAILABLE, "attempt": {"outcome": "reviewer_unavailable", "rounds": [], "permanent": True}}
    seq = sequence(permanent, failed_with("analyst_unavailable"), ASSESSED)
    result, ctx = run_journey(V2, acts(assess_credit=seq), [("event", APPROVE)])
    assert result["status"] == "approved" and len(ctx.called("assess_credit")) == 3
    assert waits(ctx) == [60.0]


def test_v2_three_transient_failures_fail_after_three_without_trailing_wait(run_journey):
    result, ctx = run_journey(V2, acts(assess_credit=boom), [])
    assert result["status"] == "failed" and len(ctx.called("assess_credit")) == 3
    assert waits(ctx) == [60.0, 120.0]
    assert ctx.saved[-1]["error"]["message"] == "No reviewed assessment after 3 attempts."


def test_v1_input_keeps_two_immediate_attempts_on_transient_failure(run_journey):
    result, ctx = run_journey(START, acts(assess_credit=boom), [])
    assert result["status"] == "failed" and len(ctx.called("assess_credit")) == 2 and not ctx.timers
    assert ctx.saved[-1]["error"]["message"] == f"No reviewed assessment after {ASSESS_ATTEMPTS} attempts."


def test_incomplete_data_skips_underwriting_and_waits_for_officer(run_journey):
    incomplete = {**COMPLETE, "status": "incomplete", "missing_sources": ["transactions"], "flags": []}
    result, ctx = run_journey(
        START, acts(assemble_data=lambda _: incomplete), [("event", APPROVE), ("event", DECLINE)]
    )
    assert result["status"] == "declined"
    assert statuses(ctx)[:4] == ["received", "consent_granted", "data_incomplete", "awaiting_officer"]
    assert not ctx.called("underwrite") and not ctx.called("evaluate_policy") and not ctx.called("assess_credit")
    assert ctx.saved[-1]["flags"] == [FLAG_DATA_INCOMPLETE]


@pytest.mark.parametrize(
    ("override", "stage"),
    [
        ({"request_consent": boom}, "request_consent"),
        ({"assemble_data": boom}, "assemble_data"),
        ({"underwrite": boom}, "underwrite"),
    ],
)
def test_stage_failure_marks_application_failed(run_journey, override, stage):
    result, ctx = run_journey(START, acts(**override))
    assert result["status"] == "failed"
    assert ctx.saved[-1]["error"] == {"stage": stage, "message": "down"}
    assert not ctx.events


def test_escalation_reuses_pending_event_task(run_journey):
    result, ctx = run_journey(START, acts(), [("timer",), ("event", APPROVE)])
    assert result["status"] == "approved"
    assert statuses(ctx)[-3:] == ["awaiting_officer", "escalated", "approved"]
    # 타이머가 이겨도 대기 중인 이벤트 태스크를 버리지 않는다
    assert [e.name for e in ctx.events] == ["officer_decision", "consent_withdrawn"]
    assert ctx.timers[0].input == datetime(2026, 11, 2, 15, 0, tzinfo=UTC)
    # 미결 종료는 심사역 대기 시작부터 1주일(168시간)
    assert ctx.timers[1].input == datetime(2026, 11, 8, 15, 0, tzinfo=UTC)
    sla = ctx.saved[-1]["sla"]
    assert sla["escalated"] is True and sla["deadline"] == "2026-11-08T15:00:00+00:00"
    assert sla["close_hours"] == 168


def test_second_timeout_closes_without_decision(run_journey):
    result, ctx = run_journey({**START, "sla_hours": 0.5, "close_hours": 2}, acts(), [("timer",), ("timer",)])
    assert result["status"] == "closed_no_decision"
    assert statuses(ctx)[-2:] == ["escalated", "closed_no_decision"]
    assert ctx.timers[0].input == datetime(2026, 11, 1, 15, 30, tzinfo=UTC)
    assert ctx.timers[1].input == datetime(2026, 11, 1, 17, 0, tzinfo=UTC)


def test_input_as_json_string_is_accepted(run_journey):
    result, _ = run_journey(json.dumps(START), acts(), [("event", DECLINE)])
    assert result["status"] == "declined"


def test_approval_registers_monitoring(run_journey):
    _, ctx = run_journey(START, acts(), [("event", {**APPROVE, "amount_cents": 700_000})])
    call = ctx.called("register_monitoring")[0]
    assert call.retry == "RETRY"
    assert call.input == {
        "application_id": "app-1",
        "applicant_id": "seller-dailylook-01",
        "consent_id": "c-1",
        "decision": "approve",
        **USD,
        "amount_cents": 700_000,
        "tenor_months": 6,
        "decided_at": ctx.saved[-1]["officer_decision"]["at"],
        "underwriting": {"features": UNDERWRITING["features"], "monthly": UNDERWRITING["monthly"]},
    }
    assert ctx.saved[-1]["monitoring"]["loan_id"] == "app-1"


def test_monitoring_failure_keeps_approval(run_journey):
    result, ctx = run_journey(START, acts(register_monitoring=boom), [("event", APPROVE)])
    assert result["status"] == "approved"
    assert FLAG_MONITORING_UNAVAILABLE in ctx.saved[-1]["flags"] and ctx.saved[-1]["monitoring"] is None


def test_decline_does_not_register_monitoring(run_journey):
    result, ctx = run_journey(START, acts(), [("event", DECLINE)])
    assert result["status"] == "declined" and ctx.called("register_monitoring") == []


WITHDRAW = {"consent_id": "c-1", "requested_by": "borrower:seller-dailylook-01"}


def test_withdrawal_while_awaiting_officer_ends_journey(run_journey):
    result, ctx = run_journey(START, acts(), [("withdraw", WITHDRAW)])
    assert result == {"application_id": "app-1", "status": "withdrawn"}
    assert statuses(ctx)[-2:] == ["awaiting_officer", "withdrawn"]
    doc = ctx.saved[-1]
    assert doc["withdrawal"] == {**WITHDRAW, "at": doc["updated_at"]}
    assert doc["officer_decision"] is None and not ctx.called("register_monitoring")
    assert ctx.timers[-1].cancelled and ctx.custom_status == "withdrawn"


def test_withdrawal_after_escalation_ends_journey(run_journey):
    result, ctx = run_journey(START, acts(), [("timer",), ("withdraw", json.dumps(WITHDRAW))])
    assert result["status"] == "withdrawn"
    assert statuses(ctx)[-3:] == ["awaiting_officer", "escalated", "withdrawn"]


def test_withdrawal_of_another_consent_is_ignored(run_journey):
    other = {"consent_id": "c-9", "requested_by": "borrower:x"}
    result, ctx = run_journey(START, acts(), [("withdraw", other), ("withdraw", "garbage"), ("event", APPROVE)])
    assert result["status"] == "approved"
    assert [e.name for e in ctx.events].count("consent_withdrawn") == 3
    assert [e.name for e in ctx.events].count("officer_decision") == 1
    assert ctx.saved[-1]["withdrawal"] is None and "withdrawn" not in statuses(ctx)


def purpose_ends(ctx):
    return [c.input for c in ctx.called("end_consent_purpose")]


def test_decline_ends_underwriting_consent_purpose(run_journey):
    result, ctx = run_journey(START, acts(), [("event", DECLINE)])
    assert result["status"] == "declined"
    assert purpose_ends(ctx) == [{"consent_id": "c-1", "purpose": "declined", "application_id": "app-1",
                                  "requested_at": ctx.current_utc_datetime.isoformat()}]
    (call,) = ctx.called("end_consent_purpose")
    assert call.retry == "RETRY"
    # 최종 상태를 저장한 뒤에 보낸다.
    assert ctx.calls.index(call) > max(i for i, c in enumerate(ctx.calls) if c.name == "save_document")


def test_closed_without_decision_ends_purpose(run_journey):
    result, ctx = run_journey(START, acts(), [("timer",), ("timer",)])
    assert result["status"] == "closed_no_decision"
    assert purpose_ends(ctx) == [{"consent_id": "c-1", "purpose": "closed_no_decision", "application_id": "app-1",
                                  "requested_at": ctx.current_utc_datetime.isoformat()}]


def test_failure_after_consent_ends_purpose(run_journey):
    result, ctx = run_journey(START, acts(underwrite=boom))
    assert result["status"] == "failed"
    assert purpose_ends(ctx) == [{"consent_id": "c-1", "purpose": "failed", "application_id": "app-1",
                                  "requested_at": ctx.current_utc_datetime.isoformat()}]


def test_failure_before_consent_sends_nothing(run_journey):
    result, ctx = run_journey(START, acts(request_consent=boom))
    assert result["status"] == "failed" and purpose_ends(ctx) == []


@pytest.mark.parametrize("outcomes", [[("event", APPROVE)], [("withdraw", WITHDRAW)]])
def test_approve_and_withdraw_do_not_end_purpose(run_journey, outcomes):
    result, ctx = run_journey(START, acts(), outcomes)
    assert result["status"] in ("approved", "withdrawn") and purpose_ends(ctx) == []


def test_purpose_end_failure_keeps_final_status(run_journey, caplog):
    result, ctx = run_journey(START, acts(end_consent_purpose=boom), [("event", DECLINE)])
    assert result["status"] == "declined" and ctx.saved[-1]["status"] == "declined"
    assert len(ctx.called("end_consent_purpose")) == 1
    assert "c-1" not in caplog.text
