"""신용 평가 시도 요약의 투영 정리와 진단: 첫 시도 통과율, 심사역 대기 도달률, 문제 라운드의 반려 범주 비중.

모두 순수 함수다. `assessment_attempts`가 없는 이전 문서에서도 비율은 `steps`로 계산한다.
"""

import re
from collections import Counter
from typing import Any

from opsmetrics.slo import _reached_at

# agents.underwriting의 범주·오류 코드와 같은 값(tests/opsmetrics/test_assess.py가 맞춰 본다).
# 투영이 agents 패키지에 기대지 않고 스스로 화이트리스트를 갖도록 따로 둔다.
REVIEW_CATEGORIES = ("summary", "approval_score", "coverage", "claims", "officer_checks", "language")
ERRORS = ("analyst_unavailable", "reviewer_unavailable")
CATEGORIES = ("grounding", *REVIEW_CATEGORIES, "contract", *ERRORS)
OUTCOMES = frozenset({"passed", "policy_unknown", "analyst_unavailable", "reviewer_unavailable", "contract_invalid",
                      "review_not_passed", "agents_disabled", "unknown", "activity_failed"})
METRIC_ID = re.compile(r"[A-Z]{1,3}:[A-Za-z0-9_.:-]{1,64}")
FIX_SHARE = 0.20
TOP_METRIC_IDS = 10


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _code(value: Any, allowed: frozenset[str] | tuple[str, ...]) -> bool:
    # 문자열만 비교한다: 리스트·dict 같은 비해시 값이 frozenset 멤버십에서 TypeError를 내지 않게.
    return isinstance(value, str) and value in allowed


def _outcome(a: dict[str, Any]) -> str:
    return a["outcome"] if _code(a.get("outcome"), OUTCOMES) else "unknown"


def is_metric_id(value: Any) -> bool:
    # fullmatch: `$`는 끝 줄바꿈 앞에서도 맞으므로 쓰지 않는다.
    return isinstance(value, str) and METRIC_ID.fullmatch(value) is not None


def _clean_round(r: dict[str, Any]) -> dict[str, Any]:
    out = {
        "round": _int(r.get("round")),
        "grounding": _int(r.get("grounding")),
        "review": [c for c in _list(r.get("review")) if _code(c, REVIEW_CATEGORIES)],
        "rejected_metric_ids": [m for m in _list(r.get("rejected_metric_ids")) if is_metric_id(m)],
        "summary_phrase": r.get("summary_phrase") is True,
        "rejected_checks": [i for i in _list(r.get("rejected_checks")) if isinstance(i, int) and not isinstance(i, bool)],
        "contract": _int(r.get("contract")),
    }
    if _code(r.get("error"), ERRORS):
        out["error"] = r["error"]
    return out


def clean_attempts(value: Any) -> list[dict[str, Any]]:
    """투영용 시도 요약. 허용 키만 남기고 범주·오류·결과는 정해진 값만, 지표 ID는 패턴에 맞는 것만 둔다."""
    return [
        {"attempt": _int(a.get("attempt")),
         "outcome": _outcome(a),
         "rounds": [_clean_round(r) for r in _list(a.get("rounds")) if isinstance(r, dict)],
         **({"permanent": True} if a.get("permanent") is True else {})}
        for a in _list(value) if isinstance(a, dict)
    ]


def _round_categories(r: dict[str, Any]) -> set[str]:
    found = {c for c in _list(r.get("review")) if _code(c, REVIEW_CATEGORIES)}
    if _int(r.get("grounding")) > 0:
        found.add("grounding")
    if _int(r.get("contract")) > 0:
        found.add("contract")
    if _code(r.get("error"), ERRORS):
        found.add(r["error"])
    return found


def _first_assess(p: dict[str, Any]) -> dict[str, Any] | None:
    return next((s for s in p.get("steps") or [] if s.get("step") == "assess"), None)


def assess_diagnostics(docs: list[dict[str, Any]]) -> dict[str, Any]:
    applications = first_pass = reached = recorded = problem_rounds = 0
    outcomes: Counter[str] = Counter()
    categories = dict.fromkeys(CATEGORIES, 0)
    metric_ids: Counter[str] = Counter()
    for p in docs:
        first = _first_assess(p)
        if first is not None:
            applications += 1
            first_pass += first.get("outcome") == "ok"
            reached += _reached_at(p) is not None
        attempts = [a for a in _list(p.get("assessment_attempts")) if isinstance(a, dict)]
        recorded += bool(attempts)
        for a in attempts:
            outcomes[_outcome(a)] += 1
            for r in _list(a.get("rounds")):
                if not isinstance(r, dict):
                    continue
                metric_ids.update(m for m in _list(r.get("rejected_metric_ids")) if is_metric_id(m))
                found = _round_categories(r)
                problem_rounds += bool(found)
                for c in found:
                    categories[c] += 1
    shares = {c: n / problem_rounds for c, n in categories.items()} if problem_rounds else {}
    ranked = sorted((c for c in CATEGORIES if categories[c]), key=lambda c: (-categories[c], CATEGORIES.index(c)))
    fix = [c for c in ranked if shares[c] >= FIX_SHARE] or ranked[:1]
    return {
        "applications": applications,
        "first_pass": first_pass,
        "first_pass_rate": first_pass / applications if applications else None,
        "reached_officer": reached,
        "reach_rate": reached / applications if applications else None,
        "recorded": recorded,
        "outcomes": dict(sorted(outcomes.items(), key=lambda kv: (-kv[1], kv[0]))),
        "problem_rounds": problem_rounds,
        "categories": categories,
        "shares": shares,
        "fix": fix,
        "top_metric_ids": [[m, n] for m, n in sorted(metric_ids.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_METRIC_IDS]],
    }
