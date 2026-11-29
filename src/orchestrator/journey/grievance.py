"""이의제기(grievance) 접수와 심사역 처리.

접수 시점의 판단 기록(정책 사유, 분석 요약·counterfactual, 심사역 결정)을 스냅숏으로 남기고,
처리 결과(원결정 유지 또는 재심사)와 회신 초안을 grievances 문서에 기록한다. 신청 문서는 바꾸지 않는다
(재심사 결과의 실행은 별도 절차). 회신은 판단 기록으로 만든 템플릿이며 차주가 쓴 내용은 넣지 않는다.
재심사로는 정책 밖 예외 승인을 할 수 없다(`rereview_outside_policy`).
"""

import logging
from copy import deepcopy
from typing import Any

from pydantic import ValidationError

from agents.notices import grievance_facts, write_grievance_reply
from journey.activities import Deps, update_doc
from journey.models import UsdGrievanceDecision, UsdGrievanceSubmission
from shared.product_context import product_of
from journey.validation import usd_rereview_error
from shared.opinions import opinion_state, published_opinion

log = logging.getLogger("journey.grievance")
GRIEVANCES_CONTAINER = "grievances"
TOPIC_GRIEVANCE = "grievance"
EVENT_GRIEVANCE_SUBMITTED = "grievance.submitted"
PENDING = "pending_officer"
RESOLVED = {"uphold": "resolved_upheld", "rereview": "resolved_rereviewed"}


def _snapshot(application: dict[str, Any]) -> dict[str, Any]:
    policy, assessment = application.get("policy"), application.get("assessment")
    meta = product_of(application).model_dump()
    if policy and product_of(policy) != product_of(application):
        raise ValueError("Grievance and policy products differ")
    published = published_opinion(assessment, application.get("requested_amount_cents"))
    if published is not None:
        visible = {k: published[k] for k in ("schema_version", "recommendation", "review", "summary", "counterfactuals")
                   if k in published}
    else:
        visible = {"schema_version": "1"} if opinion_state(assessment) == "legacy" else None
    return {
        **meta,
        "status": application.get("status"),
        "policy": (
            {**meta, **{k: policy.get(k) for k in ("decision", "max_amount_cents", "rate_band", "reason_codes", "rules_version")}}
            if policy
            else None
        ),
        "assessment": visible,
        "assessment_audit": deepcopy(assessment),
        "officer_decision": application.get("officer_decision"),
    }


def handle_grievance(deps: Deps, body: str) -> str:
    """created | duplicate | unknown(신청·차주 불일치) | not_decided(결정 전) | invalid."""
    try:
        msg = UsdGrievanceSubmission.model_validate_json(body)
    except ValidationError as e:
        log.warning("잘못된 이의제기 메시지 폐기: %s", e.errors(include_input=False)[:3])
        return "invalid"
    if deps.store.read(GRIEVANCES_CONTAINER, msg.grievance_id, msg.application_id) is not None:
        return "duplicate"
    application = deps.store.read("applications", msg.application_id, msg.application_id)
    if application is None or application.get("applicant_id") != msg.applicant_id:
        log.warning("알 수 없는 신청의 이의제기 폐기: %s", msg.application_id)
        return "unknown"
    if not application.get("officer_decision"):
        return "not_decided"
    product = product_of(application)
    if product is None or product != product_of(msg.model_dump()):
        return "invalid"
    meta = product.model_dump()
    doc: dict[str, Any] = {
        **meta,
        "id": msg.grievance_id,
        "grievance_id": msg.grievance_id,
        "application_id": msg.application_id,
        "applicant_id": msg.applicant_id,
        "text": msg.text,
        "submitted_at": deps.clock().isoformat(),
        "status": PENDING,
        "record": _snapshot(application),
        "decision_attempts": [],
        "decision": None,
        "reply": None,
        "resolved_at": None,
        "event_published": False,
        "event_error": None,
    }
    if deps.events is None:
        doc["event_error"] = "servicebus_disabled"
    else:
        # 이의 내용은 개인정보가 섞일 수 있어 이벤트에 넣지 않는다.
        message = {**meta, "type": EVENT_GRIEVANCE_SUBMITTED, "grievance_id": msg.grievance_id, "application_id": msg.application_id}
        try:
            deps.events.publish(TOPIC_GRIEVANCE, message, f"{EVENT_GRIEVANCE_SUBMITTED}:{msg.grievance_id}")
            doc["event_published"] = True
        except Exception as e:  # noqa: BLE001 - 알림 실패가 접수를 막지 않는다
            doc["event_error"] = f"{type(e).__name__}: {e}"[:300]
    deps.store.upsert(GRIEVANCES_CONTAINER, doc)
    return "created"


def handle_grievance_decision(deps: Deps, body: str) -> str:
    """resolved | rejected(정책 밖 재심사) | ignored(이미 처리됨) | unknown | invalid."""
    try:
        msg = UsdGrievanceDecision.model_validate_json(body)
    except ValidationError as e:
        log.warning("잘못된 이의 처리 메시지 폐기: %s", e.errors(include_input=False)[:3])
        return "invalid"
    current = deps.store.read(GRIEVANCES_CONTAINER, msg.grievance_id, msg.application_id)
    if current is None:
        return "unknown"
    if current["status"] != PENDING:
        return "ignored"
    at = deps.clock().isoformat()
    record = current["record"]
    product = product_of(current)
    if product is None or product != product_of(msg.model_dump()) or product != product_of(record):
        return "invalid"
    if msg.outcome == "rereview":
        error = usd_rereview_error(msg, record.get("policy") or {})
        if error:
            attempt = {"at": at, "error": error, "payload": msg.model_dump(mode="json")}

            def reject(doc: dict[str, Any]) -> bool | None:
                if doc["status"] != PENDING:
                    return False
                doc["decision_attempts"].append(attempt)
                return None

            update_doc(deps.store, GRIEVANCES_CONTAINER, msg.grievance_id, msg.application_id, reject)
            return "rejected"
    decision = {**msg.model_dump(mode="json", exclude={"grievance_id", "application_id"}), "at": at}
    reply = write_grievance_reply(grievance_facts(record, decision), runner=deps.agents, model=deps.grievance_model)
    resolved = False

    def resolve(doc: dict[str, Any]) -> bool | None:
        nonlocal resolved
        resolved = doc["status"] == PENDING  # 재시도마다 다시 판단한다(그사이 다른 처리가 끝났을 수 있다)
        if not resolved:
            return False
        doc.update(status=RESOLVED[msg.outcome], decision=decision,
                   reply={**reply.as_dict(), "at": at, "full_request_review": True}, resolved_at=at)
        return None

    update_doc(deps.store, GRIEVANCES_CONTAINER, msg.grievance_id, msg.application_id, resolve)
    return "resolved" if resolved else "ignored"
