"""신청 여정 오케스트레이션(Durable 비의존 생성기).

function_app의 오케스트레이터가 `yield from journey(context, RETRY)`로 위임한다.
결정적이어야 한다: 시각은 ctx.current_utc_datetime만 쓰고, 입출력은 활동으로만 한다.
단계마다 신청 문서 스냅샷(deepcopy)을 save_document 활동으로 Cosmos에 남긴다.
"""

import hashlib
import json
import logging
from collections.abc import Generator
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

from agents.underwriting import FLAG_ASSESSMENT_UNAVAILABLE, ROUND_ERROR_CODES
from journey.metering import METER_KEY, TAGS_KEY, failed_record, step_records
from journey.models import KST, WITHDRAWN_EVENT, Status, UsdStartRequest
from journey.validation import parse_start_request, validate_officer_decision
from shared.auto_adjust import consent_record
from shared.segments import segment_of
from shared.product_context import require_product

ORCHESTRATOR = "application_journey"
EVENT_OFFICER_DECISION = "officer_decision"
FLAG_DATA_INCOMPLETE = "data_incomplete"
FLAG_POLICY_UNAVAILABLE = "policy_unavailable"
FLAG_MONITORING_UNAVAILABLE = "monitoring_unavailable"
ASSESS_ATTEMPTS = 2
# journey_version 2부터: 일시 장애 뒤 ASSESS_BACKOFF_S·2^(k-1)초 기다리고 시도 상한을 ASSESS_MAX_ATTEMPTS로 늘린다.
ASSESS_MAX_ATTEMPTS = 3
ASSESS_BACKOFF_S = 60
# 시작 입력에 찍는 여정 버전. 배포 전 인스턴스(입력에 없음 = 1)는 기록 재생이 깨지지 않게 옛 동작을 따른다.
# journey_version 3부터: 예외 승인 금액을 신청 금액 이하로 제한한다(amount_exceeds_request).
JOURNEY_VERSION = 3
# 에이전트 호출 자체가 안 된 시도(분석·검토 불가, 활동 예외). 내용 실패와 달리 기다렸다 다시 하면 풀릴 수 있다.
_TRANSIENT = frozenset({*ROUND_ERROR_CODES, "activity_failed"})
_FINAL = {
    "approve": Status.APPROVED,
    "conditional": Status.CONDITIONALLY_APPROVED,
    "decline": Status.DECLINED,
}

Steps = Generator[Any, Any, dict[str, Any]]
log = logging.getLogger(__name__)


def _now(ctx: Any) -> datetime:
    now = ctx.current_utc_datetime
    return now if now.tzinfo else now.replace(tzinfo=UTC)


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _result(doc: dict[str, Any]) -> dict[str, Any]:
    return {"application_id": doc["application_id"], "status": doc["status"]}


def _save(ctx: Any, retry: Any, doc: dict[str, Any]) -> Any:
    return ctx.call_activity_with_retry(
        "save_document", retry, {"container": "applications", "document": deepcopy(doc)}
    )


def _advance(ctx: Any, retry: Any, doc: dict[str, Any], status: Status) -> Generator[Any, Any, None]:
    at = _now(ctx).isoformat()
    doc["status"] = status.value
    doc["updated_at"] = at
    doc["timeline"].append({"status": status.value, "at": at})
    ctx.set_custom_status(status.value)
    yield _save(ctx, retry, doc)


def _fail(ctx: Any, retry: Any, doc: dict[str, Any], stage: str, error: Exception) -> Steps:
    doc["error"] = {"stage": stage, "message": str(error)[:300]}
    yield from _advance(ctx, retry, doc, Status.FAILED)
    yield from _end_purpose(ctx, retry, doc, "failed")
    return _result(doc)


def _end_purpose(ctx: Any, retry: Any, doc: dict[str, Any], purpose: str) -> Generator[Any, Any, None]:
    """끝난 신청의 심사 동의 목적을 종료한다(유예 뒤 원천 삭제). 실패해도 저장된 최종 상태는 그대로 둔다.

    명령은 먼저 기록된 delete_at을 유지하므로 재시도로 두 번 보내도 안전하다.
    """
    if doc["consent"] is None:
        return
    consent_id = doc["consent"]["consent_id"]
    try:
        yield ctx.call_activity_with_retry(
            "end_consent_purpose", retry,
            {"consent_id": consent_id, "purpose": purpose, "application_id": doc["application_id"],
             "requested_at": _now(ctx).isoformat()},
        )
    except Exception as e:  # noqa: BLE001 - 목적 종료 실패가 신청 결과를 바꾸지 않는다
        if not getattr(ctx, "is_replaying", False):
            ref = hashlib.sha256(consent_id.encode()).hexdigest()[:12]
            log.warning("동의 목적 종료 실패 ref=%s reason=%s", ref, type(e).__name__)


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


def journey(ctx: Any, retry: Any) -> Steps:
    req = parse_start_request(_json(ctx.get_input()))
    meta = require_product(req.model_dump()).model_dump()
    doc = _new_document(req, _now(ctx))
    yield from _advance(ctx, retry, doc, Status.RECEIVED)

    tags = _tags(req)
    started = _now(ctx)
    try:
        consent = yield ctx.call_activity_with_retry(
            "request_consent", retry,
            _tagged({**meta, "application_id": req.application_id, "applicant_id": req.applicant_id}, tags),
        )
    except Exception as e:  # noqa: BLE001 - 활동 실패는 문서에 기록하고 종료한다
        doc["steps"].append(failed_record("consent", started, _now(ctx), e))
        return (yield from _fail(ctx, retry, doc, "request_consent", e))
    consent = _metered(doc, "consent", consent, started, _now(ctx))
    # 동의 토큰은 문서에 남기지 않는다(활동 입력으로만 전달).
    doc["consent"] = {k: consent[k] for k in ("consent_id", "scopes", "expires_at")}
    yield from _advance(ctx, retry, doc, Status.CONSENT_GRANTED)

    started = _now(ctx)
    try:
        # 에이전트 실행은 비용이 들고 안전망이 있으므로 활동 재시도를 걸지 않는다.
        assembly = yield ctx.call_activity(
            "assemble_data",
            _tagged(
                {
                    "application_id": req.application_id,
                    "consent_id": consent["consent_id"],
                    "token": consent["token"],
                    **meta,
                    "scopes": consent["scopes"],
                },
                tags,
            ),
        )
    except Exception as e:  # noqa: BLE001
        doc["steps"].append(failed_record("assemble", started, _now(ctx), e))
        return (yield from _fail(ctx, retry, doc, "assemble_data", e))
    assembly = _metered(doc, "assemble", assembly, started, _now(ctx))
    doc["assembly"] = assembly
    doc["flags"].extend(assembly.get("flags", []))

    if assembly["status"] != "complete":
        doc["flags"].append(FLAG_DATA_INCOMPLETE)
        yield from _advance(ctx, retry, doc, Status.DATA_INCOMPLETE)
    else:
        yield from _advance(ctx, retry, doc, Status.DATA_ASSEMBLED)
        started = _now(ctx)
        try:
            underwriting = yield ctx.call_activity_with_retry(
                "underwrite",
                retry,
                _tagged(
                    {
                        "application_id": req.application_id,
                        "consent_id": consent["consent_id"],
                        "as_of": doc["as_of"],
                        **_principal(req),
                        "requested_tenor_months": req.requested_tenor_months,
                    },
                    tags,
                ),
            )
        except Exception as e:  # noqa: BLE001
            doc["steps"].append(failed_record("underwrite", started, _now(ctx), e))
            return (yield from _fail(ctx, retry, doc, "underwrite", e))
        underwriting = _metered(doc, "underwrite", underwriting, started, _now(ctx))
        doc["segment"] = segment_of(underwriting.get("features"))
        doc["underwriting"] = underwriting
        doc["flags"].extend(underwriting.get("flags", []))
        yield from _advance(ctx, retry, doc, Status.UNDERWRITTEN)
        started = _now(ctx)
        try:
            result = yield ctx.call_activity_with_retry(
                "evaluate_policy", retry, _tagged(underwriting["features"], tags)
            )
        except Exception as e:  # noqa: BLE001 - 정책 결과 없음 = 자동 승인 없음, 심사역 예외 승인만 가능(fail-closed)
            doc["steps"].append(failed_record("policy", started, _now(ctx), e))
            doc["flags"].append(FLAG_POLICY_UNAVAILABLE)
            doc["flags"].append(FLAG_ASSESSMENT_UNAVAILABLE)
        else:
            doc["policy"] = _metered(doc, "policy", result, started, _now(ctx))
            error = yield from _assess(
                ctx, retry, doc, consent["consent_id"], underwriting, tags, req.journey_version
            )
            if error is not None:
                # 심사역은 에이전트 평가를 근거로 결정한다. 평가 없이 심사역 대기로 넘기지 않는다.
                return (yield from _fail(ctx, retry, doc, "assess_credit", RuntimeError(error)))

    return (yield from _await_officer(ctx, retry, doc, req.sla_hours, req.close_hours, req.journey_version >= 3))


def _assess(
    ctx: Any,
    retry: Any,
    doc: dict[str, Any],
    consent_id: str,
    underwriting: dict[str, Any],
    tags: dict[str, str],
    version: int,
) -> Generator[Any, Any, str | None]:
    """정책 결과를 근거로 분석·검토 에이전트를 돌린다. 평가가 없으면 다시 시도하고, 끝내 없으면 오류 문구를 돌려준다.

    버전 2부터 일시 장애(_TRANSIENT) 뒤에는 durable timer로 기다리고 시도 상한을 ASSESS_MAX_ATTEMPTS로 늘린다.
    """
    # 시도마다 원문 없는 요약을 남긴다. assessment_run은 마지막 시도만 남으므로 실패 원인 진단은 이 목록으로 한다.
    attempts = doc.setdefault("assessment_attempts", [])
    attempt, limit, transient = 0, ASSESS_ATTEMPTS, 0
    while attempt < limit:
        attempt += 1
        started = _now(ctx)
        try:
            # 활동 재시도 정책 대신 여기서 센다: 반성 루프가 활동 안에 있고, 결과가 '평가 없음'인 경우도 다시 시도한다.
            result = yield ctx.call_activity(
                "assess_credit",
                _tagged(
                    {
                        "application_id": doc["application_id"],
                        "consent_id": consent_id,
                        "underwriting": underwriting,
                        "policy": doc["policy"],
                        **require_product(doc).model_dump(),
                    },
                    tags,
                ),
            )
        except Exception as e:  # noqa: BLE001
            doc["steps"].append(failed_record("assess", started, _now(ctx), e))
            attempts.append({"attempt": attempt, "outcome": "activity_failed", "rounds": []})
        else:
            result = _metered(doc, "assess", result, started, _now(ctx))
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
                yield from _advance(ctx, retry, doc, Status.ASSESSED)
                return None
        # 버전 1(배포 전 인스턴스)은 타이머 없이 2회로 끝난다. 기록에 없는 타이머를 내면 재생이 깨진다.
        # permanent 표시가 없는 옛 활동 결과는 예전처럼 일시 장애로 읽혀 재생이 같다.
        last = attempts[-1]
        if version >= 2 and last.get("outcome") in _TRANSIENT and last.get("permanent") is not True:
            limit = ASSESS_MAX_ATTEMPTS
            transient += 1
            if attempt < limit:
                yield ctx.create_timer(_now(ctx) + timedelta(seconds=ASSESS_BACKOFF_S * 2 ** (transient - 1)))
    doc["flags"].append(FLAG_ASSESSMENT_UNAVAILABLE)
    return f"No reviewed assessment after {attempt} attempts."


def _await_officer(
    ctx: Any, retry: Any, doc: dict[str, Any], sla_hours: float, close_hours: float, cap_request: bool = True
) -> Steps:
    started = _now(ctx)
    deadline = started + timedelta(hours=sla_hours)
    # SLA를 넘기면 escalated로 표시하고, 대기 시작부터 close_hours가 지나도 결정이 없으면 미결 종료한다.
    close_at = started + timedelta(hours=close_hours)
    doc["sla"] = {"hours": sla_hours, "close_hours": close_hours, "deadline": deadline.isoformat(), "escalated": False}
    yield from _advance(ctx, retry, doc, Status.AWAITING_OFFICER)

    # 이벤트 태스크는 완료될 때까지 재사용한다. 타이머가 이겼다고 새로 만들면
    # 버려진 태스크가 다음 이벤트를 소비해 결정이 유실될 수 있다.
    event = ctx.wait_for_external_event(EVENT_OFFICER_DECISION)
    withdrawn = ctx.wait_for_external_event(WITHDRAWN_EVENT)
    while True:
        timer = ctx.create_timer(deadline)
        winner = yield ctx.task_any([event, withdrawn, timer])
        if winner is withdrawn:
            timer.cancel()
            payload = _json(withdrawn.result)
            if isinstance(payload, dict) and payload.get("consent_id") == doc["consent"]["consent_id"]:
                doc["withdrawal"] = {
                    "consent_id": payload["consent_id"],
                    "requested_by": str(payload.get("requested_by", ""))[:64],
                    "at": _now(ctx).isoformat(),
                }
                yield from _advance(ctx, retry, doc, Status.WITHDRAWN)
                return _result(doc)
            # 다른 동의(사후 모니터링 동의 등)의 철회는 신청 여정을 끝내지 않는다.
            withdrawn = ctx.wait_for_external_event(WITHDRAWN_EVENT)
            continue
        if winner is event:
            timer.cancel()
            payload = _json(event.result)
            decision, error = validate_officer_decision(
                payload, doc["policy"], doc.get("requested_amount_cents") if cap_request else None)
            at = _now(ctx).isoformat()
            if error:
                recorded = payload if isinstance(payload, dict) else {"raw": str(payload)[:200]}
                doc["decision_attempts"].append({"at": at, "error": error, "payload": recorded})
                yield _save(ctx, retry, doc)
                event = ctx.wait_for_external_event(EVENT_OFFICER_DECISION)
                continue
            doc["officer_decision"] = {**decision.model_dump(mode="json"), "at": at}
            yield from _advance(ctx, retry, doc, _FINAL[decision.decision])
            if decision.decision != "decline":
                yield from _register_monitoring(ctx, retry, doc)
            else:
                yield from _end_purpose(ctx, retry, doc, "declined")
            return _result(doc)
        if doc["sla"]["escalated"]:
            yield from _advance(ctx, retry, doc, Status.CLOSED_NO_DECISION)
            yield from _end_purpose(ctx, retry, doc, "closed_no_decision")
            return _result(doc)
        deadline = close_at
        doc["sla"].update(escalated=True, deadline=deadline.isoformat())
        yield from _advance(ctx, retry, doc, Status.ESCALATED)


def _register_monitoring(ctx: Any, retry: Any, doc: dict[str, Any]) -> Steps:
    """승인된 대출을 사후 모니터링에 등록한다. 실패해도 승인은 유지하고 플래그만 남긴다."""
    decision = doc["officer_decision"]
    try:
        if doc["underwriting"] is None or doc["consent"] is None:
            raise ValueError("심사 결과 없음")
        result = yield ctx.call_activity_with_retry(
            "register_monitoring",
            retry,
            {
                "application_id": doc["application_id"],
                "applicant_id": doc["applicant_id"],
                "consent_id": doc["consent"]["consent_id"],
                "decision": decision["decision"],
                **require_product(doc).model_dump(),
                "amount_cents": decision["amount_cents"],
                "tenor_months": doc["requested_tenor_months"],
                "decided_at": decision["at"],
                "underwriting": {
                    k: doc["underwriting"][k]
                    for k in ("features", "monthly", "settlement_profile")
                    if k in doc["underwriting"]
                },
            },
        )
        doc["monitoring"] = {"loan_id": result["loan_id"], "registered_at": _now(ctx).isoformat()}
    except Exception:  # noqa: BLE001
        doc["flags"].append(FLAG_MONITORING_UNAVAILABLE)
    yield _save(ctx, retry, doc)
    return None
