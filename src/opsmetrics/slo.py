"""SLO1(접수 → 심사역 대기열 지연)과 SLO2(에이전트 단계 성공률)."""

import math
from datetime import date, datetime
from typing import Any

OUTCOMES = ("ok", "degraded", "failed")


def nearest_rank(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, math.ceil(p / 100 * len(ordered))) - 1]


def _reached_at(p: dict[str, Any]) -> str | None:
    """미도달은 None, 최초 도달에 시각이 없으면 빈 문자열로 구분한다."""
    for t in p.get("timeline") or []:
        if t.get("status") == "awaiting_officer":
            at = t.get("at")
            return at if isinstance(at, str) else ""
    return None


def _date_only(value: str) -> bool:
    """datetime.fromisoformat은 시각 없는 날짜도 자정으로 해석한다."""
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def latency(docs: list[dict[str, Any]], target_min: float = 10.0, min_samples: int = 20) -> dict[str, Any]:
    total = len(docs)
    minutes, reached, received_only = [], 0, 0
    failed_unreached = withdrawn_unreached = in_progress = 0
    for p in docs:
        end = _reached_at(p)
        if end is None:
            # 미도달: 실패는 영영 도달하지 않으므로 무한대 지연, 철회는 고객 선택, 나머지는 처리 중이다.
            status = p.get("status")
            if status == "failed":
                failed_unreached += 1
            elif status == "withdrawn":
                withdrawn_unreached += 1
            else:
                in_progress += 1
            continue
        reached += 1
        from_receipt = p.get("submitted_at") in (None, "")
        start = p.get("received_at") if from_receipt else p["submitted_at"]
        try:
            if _date_only(start) or _date_only(end):
                continue
            elapsed = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60
        except (TypeError, ValueError):
            continue
        if elapsed >= 0:
            minutes.append(elapsed)
            received_only += from_receipt
    within_target = sum(m <= target_min for m in minutes)
    p95 = nearest_rank(minutes, 95)
    p95_all = nearest_rank(minutes + [math.inf] * failed_unreached, 95)
    return {
        "total": total,
        "reached": reached,
        "within_target": within_target,
        "invalid_timing": reached - len(minutes),
        "reach_rate": reached / total if total else None,
        "within_target_rate": within_target / total if total else None,
        "n": len(minutes),
        "p50_min": nearest_rank(minutes, 50),
        "p95_min": p95,
        # 종결 신청 전체 기준(미도달 실패=무한대). SLO1 판정은 이 값으로 한다.
        "p95_all_min": p95_all,
        "max_min": max(minutes) if minutes else None,
        "target_min": target_min,
        "met": p95_all is not None and p95_all <= target_min,
        "insufficient": len(minutes) < min_samples,
        "unreached": total - reached,
        "failed_unreached": failed_unreached,
        "withdrawn_unreached": withdrawn_unreached,
        "in_progress": in_progress,
        "received_only": received_only,
    }


def agent_success(docs: list[dict[str, Any]], target: float = 0.99) -> dict[str, Any]:
    counts = dict.fromkeys(OUTCOMES, 0)
    by_step: dict[str, dict[str, int]] = {}
    for p in docs:
        for s in p.get("steps") or []:
            if not s.get("agent"):
                continue
            outcome = s.get("outcome") if s.get("outcome") in OUTCOMES else "failed"
            counts[outcome] += 1
            by_step.setdefault(s["step"], dict.fromkeys(OUTCOMES, 0))[outcome] += 1
    total = sum(counts.values())
    rate = counts["ok"] / total if total else None
    return {
        "total": total,
        **counts,
        "rate": rate,
        "degraded_rate": counts["degraded"] / total if total else None,
        "target": target,
        "met": rate is not None and rate >= target,
        "by_step": by_step,
    }
