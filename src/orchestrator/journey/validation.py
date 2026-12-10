"""심사역 결정 검증(fail-closed, 스펙 §4.1).

- 정책 결과가 없거나 ineligible이면 심사역이 예외 승인을 확인(`policy_override`)하고 사유를 적어야만
  승인할 수 있다. 예외 승인 금액은 상품 금액 범위(RequestedUsdCents) 안이고 신청 금액 이하다
  (`amount_exceeds_request`). 신청 금액이 없는 과거 문서는 상품 범위만 본다.
- 승인 금액은 정책 한도 이하만 허용한다. refer 건 승인과 거절은 사유가 필요하다.
- 조건부 승인은 P9에서 폐지했다(`conditional_retired`). 과거 문서를 읽기 위해 모델의 값은 남긴다.
- 이의 재심사는 정책 밖 예외 승인을 지원하지 않는다(`rereview_outside_policy`). 예외 승인은 원 심사 결정에서만 한다.
"""

from typing import Any

from pydantic import ValidationError

from journey.models import UsdGrievanceDecision, UsdOfficerDecision, UsdStartRequest
from shared.product_context import is_usd

REREVIEW_ERRORS = {
    "rereview_outside_policy": "A case whose policy result is decline or missing cannot be approved through a grievance re-review. Overrides are only possible in the original review decision.",
}


def parse_start_request(raw: dict[str, Any]) -> UsdStartRequest:
    return UsdStartRequest.model_validate(raw)


def validate_officer_decision(
    raw: Any, policy: dict[str, Any] | None, requested_amount_cents: int | None = None
) -> tuple[UsdOfficerDecision | None, str | None]:
    try:
        d = UsdOfficerDecision.model_validate(raw)
        if policy is not None and not is_usd(policy):
            return None, "invalid_payload"
    except ValidationError:
        return None, "invalid_payload"
    if d.decision == "conditional":
        return None, "conditional_retired"
    if d.decision == "decline":
        d = d.model_copy(update={"policy_override": False})
        return (d, None) if d.reason.strip() else (None, "reason_required")
    if policy is None or policy.get("decision") not in ("eligible", "refer"):
        if not d.policy_override or not d.reason.strip() or d.amount_cents is None:
            return None, ("override_required" if not d.policy_override else
                          "reason_required" if not d.reason.strip() else "amount_required")
        if requested_amount_cents is not None and d.amount_cents > requested_amount_cents:
            return None, "amount_exceeds_request"
        return d, None
    d = d.model_copy(update={"policy_override": False})
    if d.amount_cents is None:
        return None, "amount_required"
    if d.amount_cents > int(policy.get("max_amount_cents") or 0):
        return None, "amount_exceeds_policy"
    if policy["decision"] == "refer" and not d.reason.strip():
        return None, "reason_required"
    return d, None


def usd_rereview_error(msg: UsdGrievanceDecision, policy: dict[str, Any]) -> str | None:
    if msg.new_decision == "conditional":
        return "conditional_retired"
    if msg.new_decision == "decline":
        return "invalid_payload" if msg.amount_cents is not None else None
    if policy.get("decision") not in ("eligible", "refer") or not is_usd(policy) or not is_usd(msg.model_dump()):
        return "rereview_outside_policy"
    if msg.amount_cents is None:
        return "amount_required"
    cap = policy.get("max_amount_cents")
    return None if type(cap) is int and msg.amount_cents <= cap else "amount_exceeds_policy"
