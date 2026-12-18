"""신청 여정 전이 함수 테스트 공용 자료와 작은 드라이버 흉내.

테스트 모듈에서 `from tests.orchestrator.graph_driver import ...`로 가져다 쓴다.
"""

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from journey.graph import Command, Event, Step, transition
from journey.orchestration import FLAG_ASSESSMENT_UNAVAILABLE
from shared.contracts import USD_V1

# test_journey.py와 같은 상수.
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
        "register_monitoring": lambda p: {"loan_id": p["application_id"]},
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


# 각본: ("timer",) = run.wake_at 만기, ("event", 결정), ("withdraw", 철회 페이로드).
_OUTCOMES = {"event": "officer_decision", "withdraw": "withdrawn"}


def drive(payload, activities, outcomes=(), *, start=NOW,
          on_wait: Callable[[], Any] | None = None, on_save: Callable[[dict], Any] | None = None):
    """시작 요청부터 여정을 돌린다. 각본·멈춤 규칙은 resume과 같다."""
    step = transition(None, Event("start", payload=payload), start)
    return resume(step, activities, outcomes, clock=start, on_wait=on_wait, on_save=on_save)


def resume(step: Step, activities, outcomes=(), *, clock=NOW,
           on_wait: Callable[[], Any] | None = None, on_save: Callable[[dict], Any] | None = None):
    """드라이버 흉내: 실행 중 표시를 채우고, 명령을 스텁으로 실행해 결과 이벤트를 되먹인다.

    예약 전송(not_before)은 그 시각에 도착한 것으로 보고 시계를 옮긴다. 명령이 없으면 심사역 대기일 때만
    각본(outcomes 또는 on_wait)의 다음 이벤트를 넣고, 각본이 없거나 대기가 아니면 멈춘다.
    """
    trace = Trace(clock=clock)
    script = list(outcomes)
    pending: list[Command] = []
    for _ in range(1000):
        doc = step.doc
        trace.saved.append(deepcopy(doc))
        if on_save is not None:
            on_save(deepcopy(doc))
        pending.extend(step.commands)
        if pending:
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
        else:
            if doc["run"]["phase"] != "officer":
                return doc, trace
            outcome = on_wait() if on_wait is not None else (script.pop(0) if script else None)
            if outcome is None:
                return doc, trace
            if outcome[0] == "timer":
                wake_at = doc["run"]["wake_at"]
                trace.clock = datetime.fromisoformat(wake_at)
                event = Event("timer", token=wake_at)
            else:
                event = Event(_OUTCOMES[outcome[0]], payload=outcome[1])
        step = transition(doc, event, trace.clock)
    raise AssertionError("여정이 끝나지 않음(각본 이벤트가 무시되는 중일 수 있음)")


class _Called:
    """명령과 보낸 시각."""

    def __init__(self, cmd: Command, at: datetime):
        self.cmd, self.at = cmd, at

    def __getattr__(self, name: str) -> Any:
        return getattr(self.cmd, name)


def statuses(doc):
    return [s["status"] for s in doc["timeline"]]


def purpose_ends(trace):
    return [c.payload for c in trace.called("end_consent_purpose")]
