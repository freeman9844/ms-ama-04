"""신청 문서 → 지표 계산용 투영. 허용 필드만 남긴다(원문 PII·에이전트 서술 제외)."""

import re
from typing import Any

from opsmetrics.assess import clean_attempts
from shared.opinions import CURRENT, opinion_state
from shared.product_context import require_product

_LOAD_ID = re.compile(r"^load-(healthy|mismatch|stress|thin)-\d+$")
_STEP_KEYS = ("step", "outcome", "started_at", "ended_at", "duration_ms", "agent", "usage", "detail")


def archetype_of(applicant_id: str | None) -> str | None:
    m = _LOAD_ID.match(applicant_id or "")
    return m.group(1) if m else None


def _reason(r: Any) -> Any:
    return {k: r[k] for k in ("code", "message") if k in r} if isinstance(r, dict) else r


def project(doc: dict[str, Any]) -> dict[str, Any]:
    policy, assessment, officer = doc.get("policy"), doc.get("assessment"), doc.get("officer_decision")
    rec = opinion_state(assessment)
    return {
        **require_product(doc).model_dump(),
        "application_id": doc.get("application_id"),
        "applicant_id": doc.get("applicant_id"),
        "status": doc.get("status"),
        "submitted_at": doc.get("submitted_at"),
        "received_at": doc.get("received_at"),
        "source": doc.get("source"),
        "run_id": doc.get("run_id"),
        "segment": doc.get("segment"),
        "steps": [{k: s[k] for k in _STEP_KEYS if k in s} for s in doc.get("steps") or []],
        "timeline": [{"status": t.get("status"), "at": t.get("at")} for t in doc.get("timeline") or []],
        "flags": list(doc.get("flags") or []),
        "policy": {"decision": policy.get("decision"), "reason_codes": [_reason(r) for r in policy.get("reason_codes") or []]}
        if isinstance(policy, dict) else None,
        "assessment": ({"schema_version": "2", "recommendation": rec, "review": {"passed": True}}
                       if rec in CURRENT else {"recommendation": "legacy"} if rec == "legacy" else None),
        "officer_decision": officer.get("decision") if isinstance(officer, dict) else None,
        "approved_amount_cents": officer.get("amount_cents") if isinstance(officer, dict)
        and officer.get("decision") in ("approve", "conditional") else None,
        "policy_override": isinstance(officer, dict) and officer.get("policy_override") is True,
        "requested_amount_cents": doc.get("requested_amount_cents"),
        "sla_escalated": isinstance(doc.get("sla"), dict) and doc["sla"].get("escalated") is True,
        "assessment_attempts": clean_attempts(doc.get("assessment_attempts")),
    }
