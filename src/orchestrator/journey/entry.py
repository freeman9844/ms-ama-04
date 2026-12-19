"""큐 트리거 처리. Durable 클라이언트는 get_status/start_new/raise_event만 쓴다."""

import logging
from typing import Any

from pydantic import ValidationError

from journey.models import OfficerMessage, UsdOfficerDecision, UsdStartRequest
from journey.orchestration import EVENT_OFFICER_DECISION, JOURNEY_VERSION, ORCHESTRATOR
from shared.contracts import MAX_TENOR_MONTHS, MIN_TENOR_MONTHS

log = logging.getLogger("journey.entry")
RESTARTABLE = ("Failed", "Terminated", "Canceled")


def _status(status: Any) -> str | None:
    runtime_status = getattr(status, "runtime_status", None)
    return getattr(runtime_status, "value", runtime_status)


def should_start(status: str | None) -> bool:
    return status is None or status in RESTARTABLE


def parse_start(body: str | dict[str, Any]) -> UsdStartRequest | None:
    """신청 메시지를 검증한다. 형식이 틀리거나 상품 기간 밖이면 경고를 남기고 None."""
    try:
        if isinstance(body, dict):
            req = UsdStartRequest.model_validate(body)
        else:
            req = UsdStartRequest.model_validate_json(body)
    except ValidationError as e:
        log.warning("잘못된 신청 메시지 폐기: %s", e.errors(include_input=False)[:3])
        return None
    # 스키마(1~12)는 재실행 호환용이라 넓다. 새 신청은 상품 기간만 받는다.
    if not MIN_TENOR_MONTHS <= req.requested_tenor_months <= MAX_TENOR_MONTHS:
        log.warning("상품 기간 밖 신청 폐기: %s (%d개월)", req.application_id, req.requested_tenor_months)
        return None
    return req


def start_payload(req: UsdStartRequest) -> dict[str, Any]:
    """새 신청은 현재 동작 버전으로 시작한다."""
    return {**req.model_dump(mode="json", exclude_none=True), "journey_version": JOURNEY_VERSION}


def parse_decision(body: str | dict[str, Any]) -> OfficerMessage | None:
    """콘솔 결정 메시지를 검증한다. 틀리면 경고를 남기고 None."""
    try:
        if isinstance(body, dict):
            msg = OfficerMessage.model_validate(body)
        else:
            msg = OfficerMessage.model_validate_json(body)
        UsdOfficerDecision.model_validate(msg.decision)
    except ValidationError as e:
        log.warning("잘못된 결정 메시지 폐기: %s", e.errors(include_input=False)[:3])
        return None
    return msg


async def handle_start(client: Any, body: str) -> str | None:
    req = parse_start(body)
    if req is None:
        return None
    status = _status(await client.get_status(req.application_id))
    if not should_start(status):
        log.info("중복 신청 무시: %s (%s)", req.application_id, status)
        return None
    return await client.start_new(ORCHESTRATOR, req.application_id, start_payload(req))


async def handle_decision(client: Any, body: str) -> bool:
    msg = parse_decision(body)
    if msg is None:
        return False
    status = _status(await client.get_status(msg.application_id))
    if status != "Running":
        log.warning("실행 중이 아닌 신청의 결정 폐기: %s (%s)", msg.application_id, status)
        return False
    await client.raise_event(msg.application_id, EVENT_OFFICER_DECISION, msg.decision)
    return True
