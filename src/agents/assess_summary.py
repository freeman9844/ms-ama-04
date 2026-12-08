"""신용 평가 한 번(assess 기록)을 원문 없는 시도 요약으로 줄인다. 순수 함수(I/O 없음)."""

import re
from typing import Any

from agents.underwriting import REVIEW_CATEGORIES

ERROR_CODES = frozenset(
    {"policy_unknown", "analyst_unavailable", "reviewer_unavailable", "contract_invalid", "review_not_passed"}
)
AGENTS_DISABLED = "agents_disabled"
_METRIC_ID = re.compile(r"^[A-Z]{1,3}:[A-Za-z0-9_.:-]{1,64}$")


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _count(value: Any) -> int:
    return len(value) if isinstance(value, list) else 0


def _outcome(record: Any, passed: bool) -> str:
    if passed:
        return "passed"
    if not isinstance(record, dict):
        return "unknown"
    if record.get("error_code") in ERROR_CODES:
        return record["error_code"]
    return AGENTS_DISABLED if record.get("error") == AGENTS_DISABLED else "unknown"


def _round(entry: dict[str, Any]) -> dict[str, Any]:
    codes = entry.get("review_codes")
    codes = codes if isinstance(codes, dict) else {}
    out: dict[str, Any] = {
        "round": _int(entry.get("round")),
        "grounding": _count(entry.get("grounding_issues")),
        "review": [c for c in _list(codes.get("categories")) if c in REVIEW_CATEGORIES],
        "rejected_metric_ids": [m for m in _list(codes.get("rejected_metric_ids"))
                                if isinstance(m, str) and _METRIC_ID.match(m)],
        "summary_phrase": codes.get("summary_phrase") is True,
        "rejected_checks": [i for i in _list(codes.get("rejected_checks"))
                            if isinstance(i, int) and not isinstance(i, bool)],
        "contract": _count(entry.get("contract_issues")),
    }
    if "analyst_error" in entry:
        out["error"] = "analyst_unavailable"
    elif "reviewer_error" in entry:
        out["error"] = "reviewer_unavailable"
    return out


def summarize_attempt(record: Any, *, passed: bool) -> dict[str, Any]:
    """`outcome`과 라운드별 개수·코드만 남긴다. 반려 문구·검토 사유·분석가 문장은 담지 않는다."""
    rounds = _list(record.get("rounds")) if isinstance(record, dict) else []
    return {"outcome": _outcome(record, passed), "rounds": [_round(e) for e in rounds if isinstance(e, dict)]}
