"""과부하 회차 판정: 일시 장애로 끝난 신청과 내용 실패를 나누고 재시도·회복을 센다(Spec §5.4).

합격은 일시 장애로 끝난 신청이 없고, 모든 신청이 심사역 대기에 닿았거나 내용 실패로 끝난 경우다.
내용 실패(review_not_passed, permanent 표시된 오류 등)는 재시도 경로 검증 대상이 아니라 결과별로만 보고한다.
"""

from collections import Counter
from typing import Any

from opsmetrics.slo import _reached_at

# journey.orchestration._TRANSIENT와 같은 값(tests/opsmetrics/test_overload.py가 맞춰 본다).
TRANSIENT = frozenset({"analyst_unavailable", "reviewer_unavailable", "activity_failed"})


def _transient(a: dict[str, Any]) -> bool:
    return a.get("outcome") in TRANSIENT and a.get("permanent") is not True


def _attempts(p: dict[str, Any]) -> list[dict[str, Any]]:
    value = p.get("assessment_attempts")
    return [a for a in value if isinstance(a, dict)] if isinstance(value, list) else []


def overload_verdict(docs: list[dict[str, Any]], submitted: int) -> dict[str, Any]:
    reached = transient_failed = retried = recovered = 0
    content: Counter[str] = Counter()
    for p in docs:
        attempts = _attempts(p)
        retried += sum(_transient(a) for a in attempts[:-1])
        if _reached_at(p) is not None:
            reached += 1
            recovered += any(_transient(a) for a in attempts)
        elif attempts and _transient(attempts[-1]):
            transient_failed += 1
        elif attempts and attempts[-1].get("outcome") != "passed":
            content[str(attempts[-1].get("outcome") or "unknown")] += 1
    # 남은 미도달: 문서가 없거나 평가 시도 없이 멈춘 신청(진행 중 포함).
    unreached = max(submitted, len(docs)) - reached - transient_failed - sum(content.values())
    return {
        "submitted": submitted,
        "reached": reached,
        "unreached": unreached,
        "transient_failed": transient_failed,
        "content_failed": dict(content),
        "retried": retried,
        "recovered": recovered,
        "passed": transient_failed == 0 and unreached == 0,
    }
