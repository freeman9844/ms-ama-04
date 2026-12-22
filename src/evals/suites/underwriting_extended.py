"""확장 심사: 고정된 근거에서 반복 권고와 두 모델의 같은 회차 권고를 비교한다."""

from collections import Counter
from typing import Any

from evals.datasets import UwCase
from evals.judge import Judge
from evals.metering import Meter
from evals.metrics import rate
from evals.runner import EvalRunner
from evals.suites import budget_left, cost_of, failure, underwriting

SUITE = underwriting.EXTENDED_SUITE


def _repeat_metrics(cases: list[UwCase], repeats: int, rows: list[dict[str, Any]]) -> dict[str, Any]:
    planned = len(cases) * repeats
    recommendations: dict[str, Counter[str]] = {c.case_id: Counter() for c in cases}
    for row in rows:
        if row["status"] == "ok":
            recommendations[row["case"]][row["recommendation"]] += 1
    comparable = [counts for counts in recommendations.values() if repeats >= 2 and counts.total() == repeats]
    agreed = sum(len(counts) == 1 for counts in comparable)
    boundary = {}
    for key, triggered in (("triggered", True), ("not_triggered", False)):
        opinions = [r for r in rows if r["status"] == "ok" and r.get("boundary_triggered") is triggered]
        cited = sum(r["boundary_cited"] for r in opinions)
        boundary[key] = {"assessed": len(opinions), "cited": cited, "citation_rate": rate(cited, len(opinions))}
    return {
        "planned": planned,
        "attempted": len(rows),
        "unavailable": sum(r["status"] == "unavailable" for r in rows),
        "errors": sum(r["status"] == "error" for r in rows),
        "skipped": planned - len(rows),
        "recommendations": {case: dict(counts) for case, counts in recommendations.items()},
        "comparable": len(comparable),
        "incomparable": len(cases) - len(comparable),
        "agreed": agreed,
        "agreement_rate": rate(agreed, len(comparable)),
        "boundary": boundary,
    }


def run(
    cases: list[UwCase],
    analyst_models: list[str],
    *,
    repeats: int,
    reviewer_model: str,
    meter: Meter,
    runner: EvalRunner,
    pseudonym_key: bytes,
    judge: Judge | None = None,
) -> dict[str, Any]:
    if type(repeats) is not int or repeats < 1:
        raise ValueError("repeats는 양의 정수여야 합니다.")
    if len(analyst_models) != 2 or len(set(analyst_models)) != 2:
        raise ValueError("확장 심사에는 서로 다른 분석가 모델이 정확히 두 개 필요합니다.")
    result: dict[str, Any] = {
        "partial": False, "skipped": 0, "reviewer_model": reviewer_model, "rules_version": underwriting.rules_version(),
        "case_count": len(cases), "repeats": repeats, "configs": {}, "cases": [], "failures": [],
    }
    compared = agreed = 0
    run_start = len(meter.records)
    for c in cases:
        for repeat in range(1, repeats + 1):
            pair = {}
            attempt_id = f"{c.case_id}-r{repeat}"
            for model in analyst_models:
                if not budget_left(meter, result):
                    continue
                attempt_start = len(meter.records)
                row, failures = underwriting.run_attempt(
                    c, model, reviewer_model=reviewer_model, meter=meter, runner=runner, pseudonym_key=pseudonym_key,
                    judge=judge, suite=SUITE, attempt_id=attempt_id,
                )
                calls = meter.model_calls(start=attempt_start, suite=SUITE, config=model, case=attempt_id)
                row.update(repeat=repeat, attempt_id=attempt_id, **cost_of(calls))
                if row["status"] == "ok":
                    pair[model] = row["recommendation"]
                    if judge is not None and not underwriting.has_judge_score(row):
                        result["partial"] = True
                        error = (row.get("judge") or {}).get("error", "채점 결과 누락")
                        failures.append(failure("judge_error", SUITE, c.case_id, error, model))
                result["cases"].append(row)
                result["failures"].extend(f | {"repeat": repeat} for f in failures)
            if len(pair) == 2:
                compared += 1
                agreed += len(set(pair.values())) == 1

    for model in analyst_models:
        rows = [r for r in result["cases"] if r["config"] == model]
        config = underwriting.config_metrics(rows, model, meter, SUITE, include_counts=True, start=run_start)
        scored = (config["judge_mean"] or {}).get("n", 0)
        config["judge_scored"] = scored if judge is not None else None
        config["judge_missing"] = config["assessed"] - scored if judge is not None else None
        result["configs"][model] = config | _repeat_metrics(cases, repeats, rows)
    result["comparison"] = {"compared": compared, "agreed": agreed, "agreement_rate": rate(agreed, compared)}
    return result
