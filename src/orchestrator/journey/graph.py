"""신청 여정 상태 기계(Service Bus + Container Apps). Durable 생성기 `orchestration.journey`의 순수 전이 함수판.

`transition(doc, event, now)`는 입출력도 시계 읽기도 하지 않는다. 문서와 이벤트를 받아 새 문서와 명령을 돌려준다.
드라이버가 `run.running.started_at`을 채우고, 문서를 저장한 뒤 봉투를 보내고 인라인 명령을 실행한다.
진행 정보는 문서의 `run`에 둔다. `token`("<단계>:<시도>")과 맞지 않는 늦은 이벤트는 문서를 바꾸지 않고 버린다.
"""

import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Literal

from agents.underwriting import FLAG_ASSESSMENT_UNAVAILABLE
from journey.metering import failed_record
from journey.models import Status
from journey.orchestration import (
    _TRANSIENT,
    ASSESS_ATTEMPTS,
    ASSESS_BACKOFF_S,
    ASSESS_MAX_ATTEMPTS,
    FLAG_DATA_INCOMPLETE,
    FLAG_POLICY_UNAVAILABLE,
    _json,
    _metered,
    _new_document,
    _tagged,
    _tags,
)
from journey.validation import parse_start_request
from runtime.bus import Envelope
from shared.product_context import require_product
from shared.segments import segment_of

INLINE_STEPS = ("request_consent", "underwrite", "evaluate_policy", "register_monitoring", "end_consent_purpose")
REMOTE_STEPS = {"assemble_data": "agent-assemble", "assess_credit": "agent-assess"}
_STEP_ERROR = re.compile(r"([A-Za-z_][A-Za-z0-9_]*): ?(.*)", re.S)


@dataclass(frozen=True)
class Event:
    kind: Literal["start", "step_done", "step_failed", "timer", "officer_decision", "withdrawn"]
    token: str | None = None
    payload: Any = None


@dataclass(frozen=True)
class Command:
    mode: Literal["inline", "send"]
    step: str
    payload: dict
    token: str
    envelope: Envelope | None = None


@dataclass
class Step:
    doc: dict
    commands: list[Command] = field(default_factory=list)


def transition(doc: dict | None, event: Event, now: datetime) -> Step:
    if event.kind == "start":
        # 같은 신청의 시작 재전달은 무시한다.
        return _start(event.payload, now) if doc is None else Step(doc, [])
    if doc is None:
        return Step(doc, [])
    handler = TRANSITIONS.get(doc["run"]["phase"])
    if handler is None:
        return Step(doc, [])
    return handler(doc, event, now)


# ---- 공통 ----

def _advance(doc: dict[str, Any], status: Status, now: datetime) -> None:
    at = now.isoformat()
    doc["status"] = status.value
    doc["updated_at"] = at
    doc["timeline"].append({"status": status.value, "at": at})


def _new_run(sla_hours: float, close_hours: float) -> dict[str, Any]:
    return {
        "phase": "consent",
        "token": "request_consent:1",
        "attempt": 1,
        "transient": 0,
        "wake_at": None,
        "wake_kind": None,
        "running": None,
        "result": None,
        "outbox": [],
        "end_purpose": None,
        # 심사역 대기에 들어갈 때 SLA를 정하려고 시작 요청 값을 남긴다.
        "sla_hours": sla_hours,
        "close_hours": close_hours,
    }


def _command(doc: dict[str, Any], phase: str, step: str, payload: dict[str, Any], attempt: int = 1,
             not_before: datetime | None = None) -> Command:
    """다음 단계를 run에 걸고 명령을 만든다. 원격 단계는 에이전트 큐 봉투를 단다."""
    token = f"{step}:{attempt}"
    run = doc["run"]
    run.update(phase=phase, token=token, attempt=attempt, running=None, result=None, wake_at=None, wake_kind=None)
    return _emit(doc, step, payload, token, not_before)


def _emit(doc: dict[str, Any], step: str, payload: dict[str, Any], token: str,
          not_before: datetime | None = None) -> Command:
    """run을 건드리지 않고 명령만 만든다."""
    if step not in REMOTE_STEPS:
        return Command("inline", step, payload, token)
    app_id = doc["application_id"]
    envelope = Envelope(
        queue=REMOTE_STEPS[step],
        body={"application_id": app_id, "step": step, "token": token, "payload": payload},
        message_id=f"{app_id}:{token}",
        not_before=not_before,
    )
    return Command("send", step, payload, token, envelope)


def _doc_tags(doc: dict[str, Any]) -> dict[str, str]:
    return _tags(SimpleNamespace(source=doc.get("source"), run_id=doc.get("run_id")))


def _product(doc: dict[str, Any]) -> dict[str, Any]:
    return require_product(doc).model_dump()


def _started(doc: dict[str, Any], now: datetime) -> datetime:
    running = doc["run"].get("running")
    if isinstance(running, dict) and running.get("token") == doc["run"]["token"] and running.get("started_at"):
        return datetime.fromisoformat(running["started_at"])
    return now


def _step_error(payload: Any) -> Exception:
    """step_failed 페이로드("<예외 종류>: <메시지>" 문자열)를 failed_record용 예외로 되살린다."""
    text = str(payload if payload is not None else "")
    m = _STEP_ERROR.fullmatch(text)
    name, message = (m.group(1), m.group(2)) if m else ("StepFailed", text)
    return type(name, (Exception,), {})(message)


def _matches(doc: dict[str, Any], event: Event) -> bool:
    return event.kind in ("step_done", "step_failed") and event.token == doc["run"]["token"]


def _fail(doc: dict[str, Any], stage: str, message: str, now: datetime) -> Step:
    doc["error"] = {"stage": stage, "message": message[:300]}
    _advance(doc, Status.FAILED, now)
    return _end_purpose(doc, "failed", now)


def _end_purpose(doc: dict[str, Any], purpose: str, now: datetime) -> Step:
    """끝난 신청의 심사 동의 목적을 종료한다. 동의가 없으면 바로 끝낸다."""
    if doc["consent"] is None:
        _finish(doc)
        return Step(doc, [])
    payload = {"consent_id": doc["consent"]["consent_id"], "purpose": purpose,
               "application_id": doc["application_id"], "requested_at": now.isoformat()}
    command = _command(doc, "end_purpose", "end_consent_purpose", payload)
    doc["run"]["end_purpose"] = purpose
    return Step(doc, [command])


def _finish(doc: dict[str, Any]) -> None:
    doc["run"].update(phase="done", running=None, result=None, wake_at=None, wake_kind=None)


def _await_officer(doc: dict[str, Any], now: datetime) -> Step:
    run = doc["run"]
    deadline = now + timedelta(hours=run["sla_hours"])
    doc["sla"] = {"hours": run["sla_hours"], "close_hours": run["close_hours"], "deadline": deadline.isoformat(),
                  "escalated": False}
    _advance(doc, Status.AWAITING_OFFICER, now)
    run.update(phase="officer", token="await_officer:1", attempt=1, running=None, result=None,
               wake_at=deadline.isoformat(), wake_kind="sla")
    return Step(doc, [])


# ---- 단계별 처리기 ----

def _start(payload: Any, now: datetime) -> Step:
    req = parse_start_request(_json(payload))
    doc = _new_document(req, now)
    doc["run"] = _new_run(req.sla_hours, req.close_hours)
    _advance(doc, Status.RECEIVED, now)
    consent_payload = _tagged(
        {**_product(doc), "application_id": req.application_id, "applicant_id": req.applicant_id}, _tags(req)
    )
    return Step(doc, [_command(doc, "consent", "request_consent", consent_payload)])


def _on_consent(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    if not _matches(doc, event):
        return Step(doc, [])
    doc = deepcopy(doc)
    started = _started(doc, now)
    if event.kind == "step_failed":
        error = _step_error(event.payload)
        doc["steps"].append(failed_record("consent", started, now, error))
        return _fail(doc, "request_consent", str(error), now)
    consent = _metered(doc, "consent", event.payload, started, now)
    # 동의 토큰은 문서에 남기지 않는다(단계 입력으로만 전달).
    doc["consent"] = {k: consent[k] for k in ("consent_id", "scopes", "expires_at")}
    _advance(doc, Status.CONSENT_GRANTED, now)
    payload = _tagged(
        {
            "application_id": doc["application_id"],
            "consent_id": consent["consent_id"],
            "token": consent["token"],
            **_product(doc),
            "scopes": consent["scopes"],
        },
        _doc_tags(doc),
    )
    return Step(doc, [_command(doc, "assemble", "assemble_data", payload)])


def _on_assemble(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    if not _matches(doc, event):
        return Step(doc, [])
    doc = deepcopy(doc)
    started = _started(doc, now)
    if event.kind == "step_failed":
        error = _step_error(event.payload)
        doc["steps"].append(failed_record("assemble", started, now, error))
        return _fail(doc, "assemble_data", str(error), now)
    assembly = _metered(doc, "assemble", event.payload, started, now)
    doc["assembly"] = assembly
    doc["flags"].extend(assembly.get("flags", []))
    if assembly["status"] != "complete":
        doc["flags"].append(FLAG_DATA_INCOMPLETE)
        _advance(doc, Status.DATA_INCOMPLETE, now)
        return _await_officer(doc, now)
    _advance(doc, Status.DATA_ASSEMBLED, now)
    payload = _tagged(
        {
            "application_id": doc["application_id"],
            "consent_id": doc["consent"]["consent_id"],
            "as_of": doc["as_of"],
            **_principal_of(doc),
            "requested_tenor_months": doc["requested_tenor_months"],
        },
        _doc_tags(doc),
    )
    return Step(doc, [_command(doc, "underwrite", "underwrite", payload)])


def _principal_of(doc: dict[str, Any]) -> dict[str, Any]:
    return {**_product(doc), "requested_amount_cents": doc["requested_amount_cents"]}


def _on_underwrite(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    if not _matches(doc, event):
        return Step(doc, [])
    doc = deepcopy(doc)
    started = _started(doc, now)
    if event.kind == "step_failed":
        error = _step_error(event.payload)
        doc["steps"].append(failed_record("underwrite", started, now, error))
        return _fail(doc, "underwrite", str(error), now)
    underwriting = _metered(doc, "underwrite", event.payload, started, now)
    doc["segment"] = segment_of(underwriting.get("features"))
    doc["underwriting"] = underwriting
    doc["flags"].extend(underwriting.get("flags", []))
    _advance(doc, Status.UNDERWRITTEN, now)
    payload = _tagged(underwriting["features"], _doc_tags(doc))
    return Step(doc, [_command(doc, "policy", "evaluate_policy", payload)])


def _on_policy(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    if not _matches(doc, event):
        return Step(doc, [])
    doc = deepcopy(doc)
    started = _started(doc, now)
    if event.kind == "step_failed":
        # 정책 결과 없음 = 자동 승인 없음, 심사역 예외 승인만 가능(fail-closed).
        doc["steps"].append(failed_record("policy", started, now, _step_error(event.payload)))
        doc["flags"].append(FLAG_POLICY_UNAVAILABLE)
        doc["flags"].append(FLAG_ASSESSMENT_UNAVAILABLE)
        return _await_officer(doc, now)
    doc["policy"] = _metered(doc, "policy", event.payload, started, now)
    doc.setdefault("assessment_attempts", [])
    return Step(doc, [_assess_command(doc, 1)])


def _assess_payload(doc: dict[str, Any]) -> dict[str, Any]:
    return _tagged(
        {
            "application_id": doc["application_id"],
            "consent_id": doc["consent"]["consent_id"],
            "underwriting": doc["underwriting"],
            "policy": doc["policy"],
            **_product(doc),
        },
        _doc_tags(doc),
    )


def _assess_command(doc: dict[str, Any], attempt: int, not_before: datetime | None = None) -> Command:
    return _command(doc, "assess", "assess_credit", _assess_payload(doc), attempt, not_before)


def _on_assess_timer(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    """백오프 대기의 안전망. 예약 메시지가 사라졌을 때만 의미가 있다.

    token·running·result는 그대로 둔다(워커가 이미 받았을 수 있다). 대기 표시만 지우고,
    아직 시작·완료 기록이 없으면 같은 봉투를 다시 낸다. 같은 MessageId라 이미 보냈으면 중복 감지가 거른다.
    """
    run = doc["run"]
    wake_at = run["wake_at"]
    if run["wake_kind"] != "assess_backoff" or event.token != wake_at or now < datetime.fromisoformat(wake_at):
        return Step(doc, [])
    doc = deepcopy(doc)
    run = doc["run"]
    run.update(wake_at=None, wake_kind=None)
    token = run["token"]
    seen = any(isinstance(run.get(k), dict) and run[k].get("token") == token for k in ("running", "result"))
    if seen:
        return Step(doc, [])
    return Step(doc, [_emit(doc, "assess_credit", _assess_payload(doc), token)])


def _on_assess(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    """평가가 없으면 다시 시도한다. 내용 실패는 2회, 일시 장애가 한 번이라도 있으면 3회까지(60·120초 대기)."""
    if event.kind == "timer":
        return _on_assess_timer(doc, event, now)
    if not _matches(doc, event):
        return Step(doc, [])
    doc = deepcopy(doc)
    run = doc["run"]
    attempt = run["attempt"]
    attempts = doc.setdefault("assessment_attempts", [])
    started = _started(doc, now)
    if event.kind == "step_failed":
        doc["steps"].append(failed_record("assess", started, now, _step_error(event.payload)))
        attempts.append({"attempt": attempt, "outcome": "activity_failed", "rounds": []})
    else:
        result = _metered(doc, "assess", event.payload, started, now)
        summary = result.get("attempt")
        attempts.append(
            {"attempt": attempt, **summary}
            if isinstance(summary, dict)
            else {"attempt": attempt, "outcome": "unknown", "rounds": []}
        )
        doc["assessment"] = result.get("assessment")
        doc["assessment_run"] = result.get("record")
        if doc["assessment"] is not None:
            doc["flags"].extend(f for f in result.get("flags", []) if f != FLAG_ASSESSMENT_UNAVAILABLE)
            _advance(doc, Status.ASSESSED, now)
            return _await_officer(doc, now)
    last = attempts[-1]
    wait = None
    if last.get("outcome") in _TRANSIENT and last.get("permanent") is not True:
        run["transient"] += 1
        wait = timedelta(seconds=ASSESS_BACKOFF_S * 2 ** (run["transient"] - 1))
    limit = ASSESS_MAX_ATTEMPTS if run["transient"] else ASSESS_ATTEMPTS
    if attempt < limit:
        if wait is None:
            return Step(doc, [_assess_command(doc, attempt + 1)])
        wake = now + wait
        command = _assess_command(doc, attempt + 1, wake)
        run.update(wake_at=wake.isoformat(), wake_kind="assess_backoff")
        return Step(doc, [command])
    # 심사역은 에이전트 평가를 근거로 결정한다. 평가 없이 심사역 대기로 넘기지 않는다.
    doc["flags"].append(FLAG_ASSESSMENT_UNAVAILABLE)
    return _fail(doc, "assess_credit", f"No reviewed assessment after {attempt} attempts.", now)


def _on_end_purpose(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    """목적 종료 실패는 저장된 최종 상태를 바꾸지 않는다(명령이 더 이른 delete_at을 유지하므로 재시도해도 안전)."""
    if not _matches(doc, event):
        return Step(doc, [])
    doc = deepcopy(doc)
    _finish(doc)
    return Step(doc, [])


TRANSITIONS: dict[str, Callable[[dict[str, Any], Event, datetime], Step]] = {
    "consent": _on_consent,
    "assemble": _on_assemble,
    "underwrite": _on_underwrite,
    "policy": _on_policy,
    "assess": _on_assess,
    "end_purpose": _on_end_purpose,
}
