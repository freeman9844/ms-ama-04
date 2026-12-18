"""신청 여정 전이 함수(접수~평가). 시각은 직접 넣고, 활동은 테스트 안의 작은 드라이버가 스텁으로 실행한다."""

import json
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from journey.graph import INLINE_STEPS, REMOTE_STEPS, Command, Event, transition
from journey.metering import METER_KEY
from journey.models import UsdStartRequest
from journey.orchestration import (
    ASSESS_ATTEMPTS,
    ASSESS_BACKOFF_S,
    ASSESS_MAX_ATTEMPTS,
    FLAG_ASSESSMENT_UNAVAILABLE,
    FLAG_DATA_INCOMPLETE,
    FLAG_POLICY_UNAVAILABLE,
)
from shared.contracts import USD_V1

# test_journey.py와 같은 상수(importlib 모드라 테스트 모듈끼리 import할 수 없다).
NOW = datetime(2026, 11, 1, 15, 0, tzinfo=UTC)  # KST 2026-11-02 00:00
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
ASSESSMENT = {"schema_version": "2", "application_id": "app-1", "recommendation": "approve",
              "review": {"passed": True, "rounds": 1}}
ASSESSED = {"assessment": ASSESSMENT, "flags": [], "record": {"rounds": [{"round": 1}]}}
UNAVAILABLE = {"assessment": None, "flags": [FLAG_ASSESSMENT_UNAVAILABLE],
               "record": {"rounds": [{"round": 1, "analyst_error": "AgentError: HTTP 400 tools not supported"}]}}


def acts(**overrides):
    base = {
        "request_consent": lambda _: CONSENT,
        "assemble_data": lambda _: COMPLETE,
        "underwrite": lambda _: UNDERWRITING,
        "evaluate_policy": lambda _: ELIGIBLE,
        "assess_credit": lambda _: ASSESSED,
        "end_consent_purpose": lambda p: {"consent_id": p["consent_id"], "delete_at": None},
    }
    return base | overrides


def boom(_):
    raise RuntimeError("down")


def sequence(*results):
    """호출마다 다음 결과를 낸다(예외 함수면 호출)."""
    it = iter(results)

    def act(payload):
        r = next(it)
        return r(payload) if callable(r) else r

    return act


def failed_with(outcome):
    return {**UNAVAILABLE, "attempt": {"outcome": outcome, "rounds": []}}


@dataclass
class Trace:
    calls: list[Command] = field(default_factory=list)
    saved: list[dict] = field(default_factory=list)
    clock: datetime = NOW

    def called(self, name):
        return [c for c in self.calls if c.step == name]

    def waits(self):
        return [(c.envelope.not_before - c.at).total_seconds()
                for c in self.calls if c.envelope is not None and c.envelope.not_before is not None]


def drive(payload, activities, *, start=NOW):
    """드라이버 흉내: 실행 중 표시를 채우고, 명령을 스텁으로 실행해 결과 이벤트를 되먹인다.

    예약 전송(not_before)은 그 시각에 도착한 것으로 보고 시계를 옮긴다. 명령이 없으면(심사역 대기·종료) 멈춘다.
    """
    trace = Trace(clock=start)
    step = transition(None, Event("start", payload=payload), trace.clock)
    doc = step.doc
    trace.saved.append(deepcopy(doc))
    pending = list(step.commands)
    while pending:
        cmd = pending.pop(0)
        sent_at = trace.clock
        if cmd.envelope is not None and cmd.envelope.not_before is not None:
            trace.clock = cmd.envelope.not_before
        trace.calls.append(_Called(cmd, sent_at))
        doc["run"]["running"] = {"token": cmd.token, "started_at": trace.clock.isoformat()}
        try:
            event = Event("step_done", token=cmd.token, payload=activities[cmd.step](deepcopy(cmd.payload)))
        except Exception as e:  # noqa: BLE001
            event = Event("step_failed", token=cmd.token, payload=f"{type(e).__name__}: {e}")
        step = transition(doc, event, trace.clock)
        doc = step.doc
        trace.saved.append(deepcopy(doc))
        pending.extend(step.commands)
    return doc, trace


class _Called:
    """명령과 보낸 시각."""

    def __init__(self, cmd: Command, at: datetime):
        self.cmd, self.at = cmd, at

    def __getattr__(self, name: str) -> Any:
        return getattr(self.cmd, name)


def statuses(doc):
    return [s["status"] for s in doc["timeline"]]


def at_consent_done():
    doc = transition(None, Event("start", payload=START), NOW).doc
    doc["run"]["running"] = {"token": "request_consent:1", "started_at": NOW.isoformat()}
    return doc


# ---- 브리프 테스트 ----

def test_start_creates_received_doc_and_inline_consent():
    step = transition(None, Event("start", payload=START), NOW)
    doc = step.doc
    assert doc["status"] == "received" and statuses(doc) == ["received"]
    assert (doc["id"], doc["as_of"], doc["received_at"]) == ("app-1", "2026-11-02", NOW.isoformat())
    (cmd,) = step.commands
    assert (cmd.mode, cmd.step, cmd.token, cmd.envelope) == ("inline", "request_consent", "request_consent:1", None)
    assert cmd.payload == {**USD, "application_id": "app-1", "applicant_id": "seller-dailylook-01"}
    run = doc["run"]
    assert run["phase"] == "consent" and run["token"] == "request_consent:1"
    assert (run["attempt"], run["transient"], run["wake_at"], run["wake_kind"]) == (1, 0, None, None)
    assert (run["running"], run["result"], run["outbox"], run["end_purpose"]) == (None, None, [], None)


def test_consent_done_sends_assemble_to_agent_queue():
    doc = at_consent_done()
    later = NOW + timedelta(seconds=3)
    step = transition(doc, Event("step_done", token="request_consent:1", payload=CONSENT), later)
    new = step.doc
    assert new["status"] == "consent_granted"
    assert new["consent"] == {k: CONSENT[k] for k in ("consent_id", "scopes", "expires_at")}
    assert "secret-token" not in json.dumps(new["consent"])
    (cmd,) = step.commands
    assert cmd.mode == "send" and cmd.step == "assemble_data" and cmd.token == "assemble_data:1"
    env = cmd.envelope
    assert (env.queue, env.message_id, env.session_id, env.not_before) == (
        "agent-assemble", "app-1:assemble_data:1", None, None)
    assert env.body == {"application_id": "app-1", "step": "assemble_data", "token": "assemble_data:1",
                        "payload": cmd.payload}
    assert cmd.payload["token"] == "secret-token" and cmd.payload["consent_id"] == "c-1"
    consent_step = new["steps"][0]
    assert consent_step["step"] == "consent" and consent_step["duration_ms"] == 3000
    assert new["run"]["phase"] == "assemble" and new["run"]["running"] is None
    assert doc["status"] == "received"  # 입력 문서는 바꾸지 않는다


def test_incomplete_assembly_skips_to_officer_with_flag():
    incomplete = {**COMPLETE, "status": "incomplete", "missing_sources": ["transactions"]}
    doc, trace = drive(START, acts(assemble_data=lambda _: incomplete))
    assert statuses(doc) == ["received", "consent_granted", "data_incomplete", "awaiting_officer"]
    assert FLAG_DATA_INCOMPLETE in doc["flags"] and not trace.called("underwrite")
    assert doc["run"]["phase"] == "officer"


def test_policy_failure_flags_unavailable_and_waits_officer():
    doc, trace = drive(START, acts(evaluate_policy=boom))
    assert doc["status"] == "awaiting_officer" and doc["policy"] is None
    assert FLAG_POLICY_UNAVAILABLE in doc["flags"] and FLAG_ASSESSMENT_UNAVAILABLE in doc["flags"]
    assert not trace.called("assess_credit") and "assessed" not in statuses(doc)


def test_assess_content_failure_retries_once_then_fails():
    doc, trace = drive(START, acts(assess_credit=lambda _: failed_with("review_not_passed")))
    assert doc["status"] == "failed" and doc["error"]["stage"] == "assess_credit"
    assert len(trace.called("assess_credit")) == ASSESS_ATTEMPTS and trace.waits() == []
    (end,) = trace.called("end_consent_purpose")
    assert end.mode == "inline" and end.payload["purpose"] == "failed"
    assert doc["run"]["phase"] == "done" and doc["run"]["end_purpose"] == "failed"


def test_assess_transient_waits_60_then_120_seconds():
    doc, trace = drive(START, acts(assess_credit=lambda _: failed_with("analyst_unavailable")))
    assert trace.waits() == [60.0, 120.0]
    assert len(trace.called("assess_credit")) == ASSESS_MAX_ATTEMPTS
    assert doc["status"] == "failed"

    # 첫 일시 장애 직후 문서: 깨우기 시각과 예약 전송이 같다.
    before = next(d for d in trace.saved if d["run"]["token"] == "assess_credit:2")
    wake = datetime.fromisoformat(before["run"]["wake_at"])
    assert before["run"]["wake_kind"] == "assess_backoff" and before["run"]["transient"] == 1
    second = trace.called("assess_credit")[1]
    assert second.envelope.not_before == wake == second.at + timedelta(seconds=60)
    assert second.envelope.not_before.tzinfo is not None
    assert second.envelope.message_id == "app-1:assess_credit:2"


def test_assess_backoff_timer_resends_due_attempt():
    doc, trace = drive(START, acts(assess_credit=sequence(failed_with("analyst_unavailable"), ASSESSED)))
    waiting = next(d for d in trace.saved if d["run"]["token"] == "assess_credit:2")
    wake = waiting["run"]["wake_at"]
    due = datetime.fromisoformat(wake)
    step = transition(waiting, Event("timer", token=wake), due)
    (cmd,) = step.commands
    assert cmd.token == "assess_credit:2" and cmd.envelope.not_before is None
    assert cmd.envelope.message_id == "app-1:assess_credit:2"
    assert (step.doc["run"]["wake_at"], step.doc["run"]["wake_kind"]) == (None, None)
    stale = transition(waiting, Event("timer", token="2026-01-01T00:00:00+00:00"), due)
    assert stale.doc == waiting and stale.commands == []


def test_assess_backoff_timer_keeps_running_and_result():
    # 워커가 이미 받은 시도에 안전망 타이머가 와도 시작·완료 기록을 지우지 않고 다시 보내지 않는다.
    _, trace = drive(START, acts(assess_credit=sequence(failed_with("analyst_unavailable"), ASSESSED)))
    waiting = next(d for d in trace.saved if d["run"]["token"] == "assess_credit:2")
    wake = waiting["run"]["wake_at"]
    due = datetime.fromisoformat(wake)
    running = deepcopy(waiting)
    running["run"]["running"] = {"token": "assess_credit:2", "started_at": due.isoformat()}
    step = transition(running, Event("timer", token=wake), due + timedelta(seconds=5))
    assert step.commands == []
    run = step.doc["run"]
    assert run["running"] == running["run"]["running"] and run["token"] == "assess_credit:2"
    assert (run["wake_at"], run["wake_kind"]) == (None, None)
    failed = transition(step.doc, Event("step_failed", token="assess_credit:2", payload="RuntimeError: x"),
                        due + timedelta(seconds=30))
    assert failed.doc["steps"][-1]["started_at"] == due.isoformat()
    assert failed.doc["steps"][-1]["duration_ms"] == 30000

    done = deepcopy(waiting)
    done["run"]["result"] = {"token": "assess_credit:2", "value": {}}
    step = transition(done, Event("timer", token=wake), due)
    assert step.commands == [] and step.doc["run"]["result"] == done["run"]["result"]


def test_assess_backoff_timer_before_wake_at_is_ignored():
    _, trace = drive(START, acts(assess_credit=sequence(failed_with("analyst_unavailable"), ASSESSED)))
    waiting = next(d for d in trace.saved if d["run"]["token"] == "assess_credit:2")
    wake = waiting["run"]["wake_at"]
    early = transition(waiting, Event("timer", token=wake), datetime.fromisoformat(wake) - timedelta(seconds=1))
    assert early.doc == waiting and early.commands == []


def test_stale_step_done_is_ignored():
    doc = at_consent_done()
    step = transition(doc, Event("step_done", token="request_consent:0", payload=CONSENT), NOW)
    assert step.doc == doc and step.commands == []
    late = transition(doc, Event("step_failed", token="assemble_data:1", payload="boom"), NOW)
    assert late.doc == doc and late.commands == []


def test_step_failed_inline_fails_journey_with_stage():
    _, trace = drive(START, acts())
    at_underwrite = next(d for d in trace.saved if d["run"]["token"] == "underwrite:1")
    step = transition(at_underwrite, Event("step_failed", token="underwrite:1", payload="boom"), NOW)
    assert step.doc["status"] == "failed" and step.doc["error"] == {"stage": "underwrite", "message": "boom"}
    (cmd,) = step.commands
    assert (cmd.step, cmd.payload["purpose"]) == ("end_consent_purpose", "failed")


def test_duplicate_start_is_ignored():
    doc = transition(None, Event("start", payload=START), NOW).doc
    step = transition(doc, Event("start", payload=START), NOW)
    assert step.doc == doc and step.commands == []


def test_step_tables():
    assert INLINE_STEPS == ("request_consent", "underwrite", "evaluate_policy", "register_monitoring",
                            "end_consent_purpose")
    assert REMOTE_STEPS == {"assemble_data": "agent-assemble", "assess_credit": "agent-assess"}


# ---- test_journey.py에서 옮긴 테스트(평가까지) ----

def test_assessment_runs_after_policy_without_retry():
    doc, trace = drive(START, acts())
    (call,) = trace.called("assess_credit")
    assert call.mode == "send" and call.envelope.queue == "agent-assess"
    assert call.payload == {
        "application_id": "app-1", "consent_id": "c-1", "underwriting": UNDERWRITING, "policy": ELIGIBLE, **USD
    }
    names = [c.step for c in trace.calls]
    assert names.index("evaluate_policy") < names.index("assess_credit")
    assert doc["assessment"] == ASSESSMENT and doc["assessment_run"] == ASSESSED["record"]


def test_assessment_flags_are_recorded():
    not_passed = {**ASSESSED, "flags": ["review_not_passed"]}
    doc, _ = drive(START, acts(assess_credit=lambda _: not_passed))
    assert "review_not_passed" in doc["flags"] and "assessed" in statuses(doc)


@pytest.mark.parametrize("assess", [lambda _: UNAVAILABLE, lambda _: failed_with("contract_invalid")])
def test_assessment_failure_retries_once_then_fails_without_officer(assess):
    doc, trace = drive(START, acts(assess_credit=assess))
    assert doc["status"] == "failed"
    assert len(trace.called("assess_credit")) == 2
    assert "assessed" not in statuses(doc) and "awaiting_officer" not in statuses(doc)
    assert not trace.waits() and doc["officer_decision"] is None and doc["sla"] is None
    assert doc["assessment"] is None and doc["flags"].count(FLAG_ASSESSMENT_UNAVAILABLE) == 1
    assert doc["error"]["stage"] == "assess_credit"


def test_assessment_failure_message_hides_agent_error():
    doc, _ = drive(START, acts(assess_credit=lambda _: UNAVAILABLE))
    assert doc["error"]["message"] == f"No reviewed assessment after {ASSESS_ATTEMPTS} attempts."


def test_assessment_retry_recovers_and_reaches_officer():
    doc, trace = drive(START, acts(assess_credit=sequence(UNAVAILABLE, ASSESSED)))
    assert doc["status"] == "awaiting_officer"
    assert len(trace.called("assess_credit")) == 2 and "assessed" in statuses(doc)
    assert doc["assessment"] == ASSESSMENT and FLAG_ASSESSMENT_UNAVAILABLE not in doc["flags"]
    assert [s["outcome"] for s in doc["steps"] if s["step"] == "assess"] == ["failed", "ok"]


def test_assessment_attempts_accumulate_across_retries():
    first = {**UNAVAILABLE, "attempt": {"outcome": "review_not_passed", "rounds": [{"round": 1}]}}
    second = {**ASSESSED, "attempt": {"outcome": "passed", "rounds": [{"round": 1}]}}
    doc, _ = drive(START, acts(assess_credit=sequence(first, second)))
    assert doc["assessment_attempts"] == [
        {"attempt": 1, "outcome": "review_not_passed", "rounds": [{"round": 1}]},
        {"attempt": 2, "outcome": "passed", "rounds": [{"round": 1}]},
    ]


def test_activity_exception_is_an_attempt():
    # 버전 3만 남으므로 활동 예외(일시 장애)는 60·120초 대기로 3회까지 시도한다.
    doc, _ = drive(START, acts(assess_credit=boom))
    assert [a["outcome"] for a in doc["assessment_attempts"]] == ["activity_failed"] * ASSESS_MAX_ATTEMPTS


def test_attempt_numbers_continue_after_exception_and_missing_summary():
    doc, _ = drive(START, acts(assess_credit=sequence(boom, ASSESSED)))
    assert doc["assessment_attempts"] == [
        {"attempt": 1, "outcome": "activity_failed", "rounds": []},
        {"attempt": 2, "outcome": "unknown", "rounds": []},
    ]


def test_v2_transient_failure_waits_then_recovers():
    doc, trace = drive(START, acts(assess_credit=sequence(failed_with("analyst_unavailable"), ASSESSED)))
    assert doc["status"] == "awaiting_officer"
    assert len(trace.called("assess_credit")) == 2
    assert trace.waits() == [60.0]


def test_v2_two_transient_failures_extend_to_third_attempt():
    seq = sequence(failed_with("reviewer_unavailable"), boom, ASSESSED)
    doc, trace = drive(START, acts(assess_credit=seq))
    assert doc["status"] == "awaiting_officer" and len(trace.called("assess_credit")) == 3
    assert trace.waits() == [60.0, 120.0]
    assert [a["outcome"] for a in doc["assessment_attempts"]] == [
        "reviewer_unavailable", "activity_failed", "unknown"]


def test_v2_transient_then_content_failure_uses_extended_limit_without_wait():
    seq = sequence(failed_with("analyst_unavailable"), failed_with("review_not_passed"), ASSESSED)
    doc, trace = drive(START, acts(assess_credit=seq))
    assert doc["status"] == "awaiting_officer" and len(trace.called("assess_credit")) == 3
    assert trace.waits() == [60.0]


def test_v2_content_failures_stop_at_two_without_wait():
    doc, trace = drive(START, acts(assess_credit=lambda _: failed_with("review_not_passed")))
    assert doc["status"] == "failed" and len(trace.called("assess_credit")) == 2 and not trace.waits()
    assert doc["error"]["message"] == "No reviewed assessment after 2 attempts."


def test_v2_permanent_call_failures_stop_at_two_without_wait():
    permanent = {**UNAVAILABLE, "attempt": {"outcome": "analyst_unavailable", "rounds": [], "permanent": True}}
    doc, trace = drive(START, acts(assess_credit=lambda _: permanent))
    assert doc["status"] == "failed" and len(trace.called("assess_credit")) == 2 and not trace.waits()
    assert [a.get("permanent") for a in doc["assessment_attempts"]] == [True, True]


def test_v2_permanent_then_transient_failure_still_waits():
    permanent = {**UNAVAILABLE, "attempt": {"outcome": "reviewer_unavailable", "rounds": [], "permanent": True}}
    seq = sequence(permanent, failed_with("analyst_unavailable"), ASSESSED)
    doc, trace = drive(START, acts(assess_credit=seq))
    assert doc["status"] == "awaiting_officer" and len(trace.called("assess_credit")) == 3
    assert trace.waits() == [60.0]


def test_v2_three_transient_failures_fail_after_three_without_trailing_wait():
    doc, trace = drive(START, acts(assess_credit=boom))
    assert doc["status"] == "failed" and len(trace.called("assess_credit")) == 3
    assert trace.waits() == [ASSESS_BACKOFF_S, ASSESS_BACKOFF_S * 2]
    assert doc["error"]["message"] == "No reviewed assessment after 3 attempts."


def test_incomplete_data_skips_underwriting_and_waits_for_officer():
    incomplete = {**COMPLETE, "status": "incomplete", "missing_sources": ["transactions"], "flags": []}
    doc, trace = drive(START, acts(assemble_data=lambda _: incomplete))
    assert statuses(doc)[:4] == ["received", "consent_granted", "data_incomplete", "awaiting_officer"]
    assert not trace.called("underwrite") and not trace.called("evaluate_policy")
    assert not trace.called("assess_credit")
    assert doc["flags"] == [FLAG_DATA_INCOMPLETE]


@pytest.mark.parametrize(
    ("override", "stage"),
    [
        ({"request_consent": boom}, "request_consent"),
        ({"assemble_data": boom}, "assemble_data"),
        ({"underwrite": boom}, "underwrite"),
    ],
)
def test_stage_failure_marks_application_failed(override, stage):
    doc, _ = drive(START, acts(**override))
    assert doc["status"] == "failed"
    assert doc["error"] == {"stage": stage, "message": "down"}
    assert doc["sla"] is None and doc["run"]["phase"] == "done"


def test_input_as_json_string_is_accepted():
    doc, _ = drive(json.dumps(START), acts())
    assert doc["status"] == "awaiting_officer"


def purpose_ends(trace):
    return [c.payload for c in trace.called("end_consent_purpose")]


def test_failure_after_consent_ends_purpose():
    doc, trace = drive(START, acts(underwrite=boom))
    assert doc["status"] == "failed"
    assert purpose_ends(trace) == [{"consent_id": "c-1", "purpose": "failed", "application_id": "app-1",
                                    "requested_at": trace.clock.isoformat()}]
    assert trace.called("end_consent_purpose")[0].mode == "inline"


def test_failure_before_consent_sends_nothing():
    doc, trace = drive(START, acts(request_consent=boom))
    assert doc["status"] == "failed" and purpose_ends(trace) == []


# ---- test_journey_steps.py에서 옮긴 테스트(평가까지) ----

T = "2026-11-01T15:00:0{}+00:00"


def metered(result, step_outcome="ok", usage=None, substeps=None, s=1, e=2):
    meter = {"started_at": T.format(s), "ended_at": T.format(e), "outcome": step_outcome,
             "usage": usage or [], "substeps": substeps or []}
    return lambda _: {**result, METER_KEY: meter}


USAGE = [{"model": "gpt-5.4-mini", "input_tokens": 10, "output_tokens": 5, "calls": 2}]
FEATURES = {**UNDERWRITING["features"], "industry": "카페", "region": "서울 성동구", "business_age_months": 40}


def test_start_request_accepts_optional_meta():
    req = UsdStartRequest.model_validate({**START, "submitted_at": "2026-11-01T14:59:00+00:00", "source": "load",
                                          "run_id": "load-20261102010000"})
    assert req.source == "load" and req.submitted_at.tzinfo is not None
    naive = UsdStartRequest.model_validate({**START, "submitted_at": "2026-11-01T14:59:00"})
    assert naive.submitted_at.isoformat() == "2026-11-01T14:59:00+00:00"
    with pytest.raises(ValidationError):
        UsdStartRequest.model_validate({**START, "run_id": "bad id!"})
    with pytest.raises(ValidationError):
        UsdStartRequest.model_validate({**START, "source": "other"})


def test_steps_are_recorded_from_meter():
    classify = {"step": "classify", "started_at": T.format(3), "ended_at": T.format(4), "outcome": "ok",
                "usage": [{"model": "decision-1", "input_tokens": 0, "output_tokens": 0, "calls": 2}]}
    a = acts(
        request_consent=metered(CONSENT),
        assemble_data=metered(COMPLETE, usage=USAGE),
        underwrite=metered({**UNDERWRITING, "features": FEATURES}, substeps=[classify], s=3, e=4),
        evaluate_policy=metered(ELIGIBLE),
        assess_credit=metered(ASSESSED, usage=USAGE),
    )
    doc, _ = drive(START, a)
    assert [s["step"] for s in doc["steps"]] == ["consent", "assemble", "underwrite", "classify", "policy", "assess"]
    assert doc["steps"][1]["agent"] is False and doc["steps"][3]["agent"] is True
    assert doc["steps"][5]["usage"] == USAGE and doc["steps"][5]["agent"] is True
    assert doc["steps"][3]["duration_ms"] == 1000
    assert doc["segment"] == {"industry": "카페", "region": "서울", "business_age_band": "3년+"}


def test_meter_is_not_left_in_document():
    a = acts(assemble_data=metered(COMPLETE), underwrite=metered(UNDERWRITING), evaluate_policy=metered(ELIGIBLE),
             assess_credit=metered(ASSESSED))
    doc, trace = drive(START, a)
    assert all(METER_KEY not in json.dumps(d, ensure_ascii=False) for d in trace.saved)
    assert doc["policy"] == ELIGIBLE


def test_missing_or_bad_meter_falls_back_to_result():
    doc, _ = drive(START, acts(assemble_data=lambda _: {**COMPLETE, METER_KEY: "garbage"}))
    steps = {s["step"]: s for s in doc["steps"]}
    assert steps["assemble"]["outcome"] == "ok" and steps["assemble"]["usage"] == []
    assert steps["policy"]["outcome"] == "ok"  # 계량 없는 스텁도 결과로 기록
    assert doc["status"] == "awaiting_officer"


def test_failed_activity_is_recorded_as_failed_step():
    doc, _ = drive(START, acts(evaluate_policy=boom))
    policy = [s for s in doc["steps"] if s["step"] == "policy"][0]
    assert policy["outcome"] == "failed" and policy["detail"] == "RuntimeError"


def test_auto_adjust_consent_is_recorded_on_application():
    plain, _ = drive(START, acts())
    assert plain["auto_adjust"] is None
    opted, _ = drive({**START, "auto_adjust_consent": True}, acts())
    aa = opted["auto_adjust"]
    assert (aa["consented"], aa["terms_version"], aa["withdrawn_at"]) == (True, "aa-v1", None)
    assert aa["consented_at"] == opted["received_at"]


def test_secret_token_never_saved_in_document():
    _, trace = drive(START, acts())
    assert all("secret-token" not in json.dumps(d, ensure_ascii=False) for d in trace.saved)
