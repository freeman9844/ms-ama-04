"""신청 여정 상태 기계(Service Bus + Container Apps). 순수 전이 함수로 여정을 진행한다.

`transition(doc, event, now)`는 입출력도 시계 읽기도 하지 않는다. 문서와 이벤트를 받아 새 문서와 명령을 돌려준다.
드라이버가 `run.running.started_at`을 채우고, 문서를 저장한 뒤 봉투를 보내고 인라인 명령을 실행한다.
진행 정보는 문서의 `run`에 둔다. `token`("<단계>:<시도>")과 맞지 않는 늦은 이벤트는 문서를 바꾸지 않고 버린다.
"""

import json
import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Literal

from agents.underwriting import FLAG_ASSESSMENT_UNAVAILABLE, ROUND_ERROR_CODES
from journey.metering import METER_KEY, TAGS_KEY, failed_record, step_records
from journey.models import KST, Status, UsdStartRequest
from journey.validation import parse_start_request, validate_officer_decision
from runtime.bus import Envelope
from shared.auto_adjust import consent_record
from shared.product_context import require_product
from shared.segments import segment_of

FLAG_DATA_INCOMPLETE = "data_incomplete"
FLAG_POLICY_UNAVAILABLE = "policy_unavailable"
FLAG_MONITORING_UNAVAILABLE = "monitoring_unavailable"
ASSESS_ATTEMPTS = 2
# journey_version 2부터: 일시 장애 뒤 ASSESS_BACKOFF_S·2^(k-1)초 기다리고 시도 상한을 ASSESS_MAX_ATTEMPTS로 늘린다.
ASSESS_MAX_ATTEMPTS = 3
ASSESS_BACKOFF_S = 60
# job-wake가 잡히지 않은 원격 단계를 끝낼 때 쓰는 step_failed 오류 이름(리뷰 #6). assess도 재시도하지 않는다.
DISPATCH_UNCLAIMED_ERROR = "DispatchUnclaimed"
# 시작 입력에 찍는 여정 버전. 입력에 없으면 1로 보고 그 버전의 동작을 따른다.
# journey_version 3부터: 예외 승인 금액을 신청 금액 이하로 제한한다(amount_exceeds_request).
JOURNEY_VERSION = 3
# 에이전트 호출 자체가 안 된 시도(분석·검토 불가, 활동 예외). 내용 실패와 달리 기다렸다 다시 하면 풀릴 수 있다.
_TRANSIENT = frozenset({*ROUND_ERROR_CODES, "activity_failed"})
_FINAL = {
    "approve": Status.APPROVED,
    "conditional": Status.CONDITIONALLY_APPROVED,
    "decline": Status.DECLINED,
}

INLINE_STEPS = ("request_consent", "underwrite", "evaluate_policy", "register_monitoring", "end_consent_purpose")
REMOTE_STEPS = {"assemble_data": "agent-assemble", "assess_credit": "agent-assess"}
# 심사역 대기 전 단계. 이때 온 결정은 기록만 하고, 철회는 대기에 들어갈 때까지 보관한다.
_PRE_OFFICER = ("consent", "assemble", "underwrite", "policy", "assess")
_STEP_ERROR = re.compile(r"([A-Za-z_][A-Za-z0-9_]*): ?(.*)", re.S)
# 신청을 끝낸 동의 종료 사유. 모르는 값은 철회로 본다.
WITHDRAWAL_REASONS = ("consent_revoked", "consent_expired", "consent_purpose_ended", "consent_missing")


@dataclass(frozen=True)
class Event:
    # "resume"은 전이에 넣지 않고 드라이버가 처리한다(판정 R1). transition에 오면 무시된다.
    kind: Literal["start", "step_done", "step_failed", "timer", "officer_decision", "withdrawn", "resume"]
    token: str | None = None
    payload: Any = None
    # 세대 범위 메시지(단계 완료·실패, 타이머, resume)의 세대(판정 R14). None이면 세대와 무관한 이벤트다
    # (시작, 콘솔 결정, 동의 철회). 드라이버가 run 세대와 다르면 버린다. 전이 함수는 보지 않는다.
    generation: int | None = None
    # 드라이버가 결정 직전에 읽은 동의가 끝났으면 그 사유(WITHDRAWAL_REASONS). 결정 대신 신청을 끝낸다.
    consent_ended: str | None = None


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


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _tags(req: UsdStartRequest) -> dict[str, str]:
    return {k: v for k, v in (("source", req.source), ("run_id", req.run_id)) if v}


def _tagged(payload: dict[str, Any], tags: dict[str, str]) -> dict[str, Any]:
    return {**payload, TAGS_KEY: tags} if tags else payload


def _metered(doc: dict[str, Any], step: str, result: Any, started: datetime, ended: datetime) -> Any:
    """`_meter`를 떼어 steps[]에 옮긴다. 결과 객체는 고치지 않는다."""
    meter = result.get(METER_KEY) if isinstance(result, dict) else None
    clean = {k: v for k, v in result.items() if k != METER_KEY} if isinstance(result, dict) else result
    doc["steps"].extend(step_records(step, meter, clean, started, ended))
    return clean


def _principal(req: UsdStartRequest) -> dict[str, Any]:
    return {**require_product(req.model_dump()).model_dump(), "requested_amount_cents": req.requested_amount_cents}


def _new_document(req: UsdStartRequest, received: datetime) -> dict[str, Any]:
    return {
        "id": req.application_id,
        "application_id": req.application_id,
        "applicant_id": req.applicant_id,
        **_principal(req),
        "requested_tenor_months": req.requested_tenor_months,
        "received_at": received.isoformat(),
        "submitted_at": req.submitted_at.isoformat() if req.submitted_at else None,
        "source": req.source,
        "run_id": req.run_id,
        "segment": None,
        "steps": [],
        "as_of": received.astimezone(KST).date().isoformat(),
        "status": None,
        "updated_at": None,
        "timeline": [],
        "consent": None,
        "assembly": None,
        "underwriting": None,
        "policy": None,
        "assessment": None,
        "assessment_run": None,
        "flags": [],
        "sla": None,
        "decision_attempts": [],
        "officer_decision": None,
        "monitoring": None,
        "withdrawal": None,
        "auto_adjust": consent_record(received.isoformat()) if req.auto_adjust_consent else None,
        "error": None,
    }


def transition(doc: dict | None, event: Event, now: datetime) -> Step:
    if event.kind == "start":
        # 같은 신청의 시작 재전달은 무시한다.
        return _start(event.payload, now) if doc is None else Step(doc, [])
    if doc is None:
        return Step(doc, [])
    if doc["run"]["phase"] in _PRE_OFFICER:
        if event.kind == "officer_decision":
            return _decision_not_awaiting(doc, event, now)
        if event.kind == "withdrawn":
            return _hold_withdrawal(doc, event, now)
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
        "pending_withdrawal": None,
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
    run.pop("dispatch", None)
    return _emit(doc, step, payload, token, not_before)


def _emit(doc: dict[str, Any], step: str, payload: dict[str, Any], token: str,
          not_before: datetime | None = None) -> Command:
    """run을 건드리지 않고 명령만 만든다."""
    if step not in REMOTE_STEPS:
        return Command("inline", step, payload, token)
    app_id = doc["application_id"]
    generation = generation_of(doc)
    envelope = Envelope(
        queue=REMOTE_STEPS[step],
        body={"application_id": app_id, "step": step, "token": token, "payload": payload, "generation": generation},
        message_id=message_id(app_id, generation, token),
        not_before=not_before,
    )
    return Command("send", step, payload, token, envelope)


def generation_of(doc: dict[str, Any]) -> int:
    """문서의 실행 세대. run.generation이 없으면 1(판정 R12)."""
    run = doc.get("run")
    generation = run.get("generation") if isinstance(run, dict) else None
    return generation if isinstance(generation, int) and generation > 1 else 1


def message_id(application_id: str, generation: int | None, *parts: str) -> str:
    """신청 여정 MessageId(단계·완료·타이머·resume 공용, 판정 R12).

    1세대(generation 없음·1)는 "<app>:<parts>"다. 실패 뒤 재시작한 세대는 "<app>~g<세대>:<parts>"로 바꿔
    1시간 중복 감지 창에 이전 실행의 같은 토큰이 걸리지 않게 한다. 토큰 자체는 세대와 무관하다.
    """
    prefix = application_id if not generation or generation <= 1 else f"{application_id}~g{generation}"
    return ":".join((prefix, *parts))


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
    doc["run"].update(phase="done", running=None, result=None, wake_at=None, wake_kind=None, pending_withdrawal=None)


def _await_officer(doc: dict[str, Any], now: datetime) -> Step:
    run = doc["run"]
    deadline = now + timedelta(hours=run["sla_hours"])
    doc["sla"] = {"hours": run["sla_hours"], "close_hours": run["close_hours"], "deadline": deadline.isoformat(),
                  "escalated": False}
    _advance(doc, Status.AWAITING_OFFICER, now)
    run.update(phase="officer", token="await_officer:1", attempt=1, running=None, result=None,
               wake_at=deadline.isoformat(), wake_kind="sla")
    # 대기 전에 온 철회 이벤트는 보관해 두었다가 대기에 들어가자마자 처리한다.
    pending = run.get("pending_withdrawal")
    run["pending_withdrawal"] = None
    if _is_application_consent(doc, pending):
        return _withdraw(doc, pending, now)
    return Step(doc, [])


def _is_application_consent(doc: dict[str, Any], payload: Any) -> bool:
    return (isinstance(payload, dict) and doc["consent"] is not None
            and payload.get("consent_id") == doc["consent"]["consent_id"])


def _withdrawal_reason(payload: dict[str, Any]) -> str:
    reason = payload.get("reason")
    return reason if reason in WITHDRAWAL_REASONS else "consent_revoked"


def _withdraw(doc: dict[str, Any], payload: dict[str, Any], now: datetime) -> Step:
    """신청 동의가 끝나면(철회·만료 등) 신청을 끝낸다. 동의 자체가 끝났으므로 목적 종료 명령은 내지 않는다."""
    doc["withdrawal"] = {
        "consent_id": payload["consent_id"],
        "requested_by": str(payload.get("requested_by", ""))[:64],
        "at": now.isoformat(),
        "reason": _withdrawal_reason(payload),
    }
    _advance(doc, Status.WITHDRAWN, now)
    _finish(doc)
    return Step(doc, [])


def _record_attempt(doc: dict[str, Any], payload: Any, error: str, now: datetime) -> None:
    recorded = payload if isinstance(payload, dict) else {"raw": str(payload)[:200]}
    doc["decision_attempts"].append({"at": now.isoformat(), "error": error, "payload": recorded})


def _decision_not_awaiting(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    """대기 전에 온 결정(콘솔 중복 제출 등)은 기록만 하고 버린다. 상태와 run은 그대로 둔다."""
    doc = deepcopy(doc)
    _record_attempt(doc, _json(event.payload), "not_awaiting", now)
    return Step(doc, [])


def _hold_withdrawal(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    """대기 전에 온 철회를 run.pending_withdrawal에 보관한다. 신청 동의가 아니면 무시한다.

    동의가 아직 정해지지 않았으면(동의 단계) 일단 보관하고, 대기에 들어갈 때 동의와 맞춰 본다.
    """
    payload = _json(event.payload)
    if not isinstance(payload, dict) or not isinstance(payload.get("consent_id"), str):
        return Step(doc, [])
    known = doc["consent"] is not None
    if known and not _is_application_consent(doc, payload):
        return Step(doc, [])
    held = doc["run"].get("pending_withdrawal")
    if held is not None and (not known or _is_application_consent(doc, held)):
        return Step(doc, [])
    doc = deepcopy(doc)
    doc["run"]["pending_withdrawal"] = {
        "consent_id": payload["consent_id"],
        "requested_by": str(payload.get("requested_by", ""))[:64],
        "at": now.isoformat(),
        "reason": _withdrawal_reason(payload),
    }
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
    return Step(doc, [_command(doc, "assemble", "assemble_data", _assemble_payload(doc, consent["token"]))])


def _assemble_payload(doc: dict[str, Any], token: str) -> dict[str, Any]:
    """조립 단계 입력. 동의 토큰은 문서에 없어 부르는 쪽이 넘긴다(낡은 표시 재전송은 재발급 토큰)."""
    consent = doc["consent"]
    return _tagged(
        {
            "application_id": doc["application_id"],
            "consent_id": consent["consent_id"],
            "token": token,
            **_product(doc),
            "scopes": consent["scopes"],
        },
        _doc_tags(doc),
    )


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
        error = _step_error(event.payload)
        doc["steps"].append(failed_record("assess", started, now, error))
        attempts.append({"attempt": attempt, "outcome": "activity_failed", "rounds": []})
        if type(error).__name__ == DISPATCH_UNCLAIMED_ERROR:
            # job-wake가 3회 다시 보내도 워커가 잡지 않았다(리뷰 #6). 다시 시도해도 같은 큐라 여기서 끝낸다.
            doc["flags"].append(FLAG_ASSESSMENT_UNAVAILABLE)
            return _fail(doc, "assess_credit", "Assess command was not claimed after 3 resends.", now)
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


def _on_officer(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    """심사역 결정·철회·마감 타이머를 기다린다. 결정이 없으면 SLA에 상향하고, 대기 시작부터 close_hours에 미결 종료한다."""
    if event.kind == "timer":
        return _on_officer_timer(doc, event, now)
    if event.kind == "withdrawn":
        payload = _json(event.payload)
        # 다른 동의(사후 모니터링 동의 등)의 철회는 신청 여정을 끝내지 않는다.
        if not _is_application_consent(doc, payload):
            return Step(doc, [])
        return _withdraw(deepcopy(doc), payload, now)
    if event.kind != "officer_decision":
        return Step(doc, [])
    doc = deepcopy(doc)
    payload = _json(event.payload)
    if event.consent_ended:
        # 결정 직전에 읽은 동의가 이미 끝났다. 철회 이벤트가 아직 오지 않았어도 결정을 반영하지 않는다.
        _record_attempt(doc, payload, "consent_ended", now)
        return _withdraw(doc, {"consent_id": doc["consent"]["consent_id"], "requested_by": "system",
                               "reason": event.consent_ended}, now)
    decision, error = validate_officer_decision(payload, doc["policy"], doc.get("requested_amount_cents"))
    if error:
        _record_attempt(doc, payload, error, now)
        return Step(doc, [])
    doc["officer_decision"] = {**decision.model_dump(mode="json"), "at": now.isoformat()}
    _advance(doc, _FINAL[decision.decision], now)
    if decision.decision == "decline":
        return _end_purpose(doc, "declined", now)
    return _register_monitoring(doc)


def _on_officer_timer(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    run = doc["run"]
    wake_at = run["wake_at"]
    if not wake_at or event.token != wake_at or now < datetime.fromisoformat(wake_at):
        return Step(doc, [])
    doc = deepcopy(doc)
    if doc["sla"]["escalated"]:
        _advance(doc, Status.CLOSED_NO_DECISION, now)
        return _end_purpose(doc, "closed_no_decision", now)
    # 미결 종료 시각은 대기 시작 시각 + close_hours다.
    started = next(t["at"] for t in reversed(doc["timeline"]) if t["status"] == Status.AWAITING_OFFICER.value)
    close_at = (datetime.fromisoformat(started) + timedelta(hours=doc["sla"]["close_hours"])).isoformat()
    doc["sla"].update(escalated=True, deadline=close_at)
    _advance(doc, Status.ESCALATED, now)
    doc["run"].update(wake_at=close_at, wake_kind="close")
    return Step(doc, [])


def _register_monitoring(doc: dict[str, Any]) -> Step:
    """승인된 대출을 사후 모니터링에 등록한다. 실패해도 승인은 유지하고 플래그만 남긴다."""
    if doc["underwriting"] is None or doc["consent"] is None:
        doc["flags"].append(FLAG_MONITORING_UNAVAILABLE)
        _finish(doc)
        return Step(doc, [])
    decision = doc["officer_decision"]
    payload = {
        "application_id": doc["application_id"],
        "applicant_id": doc["applicant_id"],
        "consent_id": doc["consent"]["consent_id"],
        "decision": decision["decision"],
        **_product(doc),
        "amount_cents": decision["amount_cents"],
        "tenor_months": doc["requested_tenor_months"],
        "decided_at": decision["at"],
        "underwriting": {
            k: doc["underwriting"][k] for k in ("features", "monthly", "settlement_profile") if k in doc["underwriting"]
        },
    }
    return Step(doc, [_command(doc, "monitoring", "register_monitoring", payload)])


def _on_monitoring(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    if not _matches(doc, event):
        return Step(doc, [])
    doc = deepcopy(doc)
    result = event.payload
    loan_id = result.get("loan_id") if event.kind == "step_done" and isinstance(result, dict) else None
    if loan_id is None:
        doc["flags"].append(FLAG_MONITORING_UNAVAILABLE)
    else:
        doc["monitoring"] = {"loan_id": loan_id, "registered_at": now.isoformat()}
    _finish(doc)
    return Step(doc, [])


def _on_done(doc: dict[str, Any], event: Event, now: datetime) -> Step:
    """끝난 신청에 늦게 온 타이머·결정·철회·단계 완료는 무시한다."""
    return Step(doc, [])


TRANSITIONS: dict[str, Callable[[dict[str, Any], Event, datetime], Step]] = {
    "consent": _on_consent,
    "assemble": _on_assemble,
    "underwrite": _on_underwrite,
    "policy": _on_policy,
    "assess": _on_assess,
    "officer": _on_officer,
    "monitoring": _on_monitoring,
    "end_purpose": _on_end_purpose,
    "done": _on_done,
}
