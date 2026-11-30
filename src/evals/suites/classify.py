"""분류 suite: USD 운영 심사의 거래 분류를 두 구성으로 정답과 비교한다.

- `rules:classify-v1`: 규칙 분류기(`agents.classify.classify`)만. 모델 호출이 없다.
- `decision-1-1+gpt-5.6-luna`(운영 구성): 규칙이 못 푼 적요만 Decision-1.1에 보내고, 기권·저신뢰·오류는 gpt-5.6-luna
  폴백 한 번으로 묶는다(`agents.txn_classify.classify_unresolved`, 임계값 0.7).

정답과 예측은 모두 규칙 범주(`Category`) 값이다. 운영 구성의 예측은 거래마다 부채 override → 의미 라벨
(`LABEL_CATEGORY`로 규칙 범주에 맞춤) → 규칙 범주 순이고, 입금 미분류는 규칙 범주를 유지한다.
채점 단위는 거래이고, 구간(generated·rule_bank·hard_bank)별 정확도를 따로 낸다. hard_bank는 규칙 키워드에 걸리지
않는 적요라 의미 분류가 메우는 빈틈을 보여 준다. 틀린 적요는 구성별 (적요, 정답, 예측)마다 한 번만 실패로 남긴다.
캐시는 신청마다 새로 써서 모델 호출 수를 정직하게 잰다.
"""

from collections import Counter
from collections.abc import Callable
from typing import Any

from agents.classify import RULES_VERSION, Category, classify
from agents.data_assembly import build_pseudonymizer
from agents.txn_classify import Decider, LlmFallback, classify_unresolved
from evals.backend import Models
from evals.datasets import ClassifyApp, entities
from evals.metering import Meter
from evals.metrics import accuracy, macro_f1, per_label, rate
from evals.runner import EvalRunner
from evals.suites import budget_left, cost_of, failure

SUITE = "classify"
RULES = f"rules:{RULES_VERSION}"
PIPELINE = f"{Models.from_env({}).decision}+{Models.from_env({}).mini}"
SLICES = ("generated", "rule_bank", "hard_bank")
_UNRESOLVED = {Category.UNCLASSIFIED_IN.value, Category.UNCLASSIFIED_OUT.value}
# 분류기 라벨 → 규칙 범주 값. 규칙 범주에 없는 라벨만 적는다(나머지는 이름이 같다).
LABEL_CATEGORY = {
    "supplier": Category.UNCLASSIFIED_OUT.value,
    "other_operating": Category.UNCLASSIFIED_OUT.value,
    "tax_or_insurance": Category.TAX.value,
}


class MemoryCache:
    def __init__(self) -> None:
        self.data: dict[str, dict[str, Any]] = {}

    def get(self, key: str) -> dict[str, Any] | None:
        return self.data.get(key)

    def put(self, key: str, entry: dict[str, Any]) -> None:
        self.data[key] = entry


def _score(truth: list[str], pred: list[str]) -> dict[str, Any]:
    return {"txns": len(truth), "txn_accuracy": accuracy(truth, pred), "macro_f1": macro_f1(truth, pred)}


class _Tally:
    def __init__(self) -> None:
        self.truth: list[str] = []
        self.pred: list[str] = []
        self.by_slice: dict[str, tuple[list[str], list[str]]] = {s: ([], []) for s in SLICES}
        self.reported: set[tuple[str, str, str]] = set()

    def add(self, app: ClassifyApp, predict: Callable[[Any], str], config: str, result: dict[str, Any]) -> int:
        correct = 0
        for t in app.transactions:
            label, pred = app.truth[t.txn_id], predict(t)
            self.truth.append(label)
            self.pred.append(pred)
            self.by_slice[app.slices[t.txn_id]][0].append(label)
            self.by_slice[app.slices[t.txn_id]][1].append(pred)
            if pred == label:
                correct += 1
            elif (key := (t.description, label, pred)) not in self.reported:
                self.reported.add(key)
                result["failures"].append(failure(
                    "classification_wrong", SUITE, app.app_id,
                    f"'{t.description}' 정답 {label}, 예측 {pred}({app.slices[t.txn_id]})", config))
        return correct

    def scores(self) -> dict[str, Any]:
        unresolved = sum(p in _UNRESOLVED and t not in _UNRESOLVED for t, p in zip(self.truth, self.pred, strict=True))
        return {
            **_score(self.truth, self.pred),
            "unresolved_rate": rate(unresolved, len(self.truth)),
            "slices": {s: _score(*self.by_slice[s]) for s in SLICES},
            "per_label": per_label(self.truth, self.pred),
            "labels": dict(sorted(Counter(self.truth).items())),
        }


def _rules(apps: list[ClassifyApp], result: dict[str, Any]) -> None:
    tally = _Tally()
    for app in apps:
        correct = tally.add(app, lambda t: classify(t).value, RULES, result)
        result["cases"].append({"config": RULES, "case": app.app_id, "status": "ok", "txns": len(app.transactions),
                                "correct": correct})
    result["configs"][RULES] = {"model": None, "model_calls": 0, "apps": len(apps), **tally.scores()}


def _pipeline(apps: list[ClassifyApp], result: dict[str, Any], *, meter: Meter, runner: EvalRunner, decider: Decider,
              pseudonym_key: bytes, models: Models) -> None:
    name = f"{models.decision}+{models.mini}"
    tally = _Tally()
    totals: Counter[str] = Counter()
    attempted = done = 0
    for app in apps:
        if not budget_left(meter, result):
            continue
        attempted += 1
        fallback = LlmFallback(runner, models.mini)
        with meter.scope(suite=SUITE, config=name, case=app.app_id, entities=entities(app.case)):
            try:
                out = classify_unresolved(
                    app.transactions,
                    industry=app.case.profile.industry,
                    mask=build_pseudonymizer(pseudonym_key, app.case.profile, app.transactions).mask,
                    decider=decider,
                    fallback=fallback,
                    cache=MemoryCache(),
                )
            except Exception as e:  # noqa: BLE001 - 파이프라인은 예외를 던지지 않지만 평가는 계속한다
                result["cases"].append({"config": name, "case": app.app_id, "status": "error"})
                result["failures"].append(failure("agent_error", SUITE, app.app_id, f"{type(e).__name__}: {e}", name))
                continue
        done += 1
        totals.update({k: v for k, v in out.metrics.items() if isinstance(v, int) and not isinstance(v, bool)})

        def predict(t: Any, out: Any = out) -> str:
            rule = classify(t)
            if t.txn_id in out.overrides:
                return out.overrides[t.txn_id].value
            if rule == Category.UNCLASSIFIED_OUT and (label := out.labels.get(t.txn_id)):
                return LABEL_CATEGORY.get(label, label)
            return rule.value

        correct = tally.add(app, predict, name, result)
        if out.metrics["fallback_errors"] or out.metrics["decision_errors"]:
            result["failures"].append(failure(
                "agent_error", SUITE, app.app_id,
                f"decision 오류 {out.metrics['decision_errors']}건, 폴백 오류 {out.metrics['fallback_errors']}건", name))
        result["cases"].append({"config": name, "case": app.app_id, "status": "ok", "txns": len(app.transactions),
                                "correct": correct, "metrics": out.metrics})
    calls = meter.model_calls(suite=SUITE, config=name)
    result["configs"][name] = {
        "model": name,
        "attempted_apps": attempted,
        "apps": done,
        **tally.scores(),
        **cost_of(calls),
        "decision_calls": sum(c.kind == "decision" for c in calls),
        "fallback_calls": sum(c.kind == "agent" for c in calls),
        "unique_descriptions": totals["unique_descriptions"],
        "fallback_items": totals["fallback_items"],
        "fallback_rate": rate(totals["fallback_items"], totals["unique_descriptions"]),
    }


def run(apps: list[ClassifyApp], *, meter: Meter, runner: EvalRunner, decider: Decider, pseudonym_key: bytes,
        models: Models) -> dict[str, Any]:
    result: dict[str, Any] = {"partial": False, "skipped": 0, "configs": {}, "cases": [], "failures": []}
    _rules(apps, result)
    _pipeline(apps, result, meter=meter, runner=runner, decider=decider, pseudonym_key=pseudonym_key, models=models)
    txns = [t for a in apps for t in a.transactions]
    result["total_txns"] = len(txns)
    result["rule_resolved_ratio"] = rate(sum(classify(t).value not in _UNRESOLVED for t in txns), len(txns))
    return result