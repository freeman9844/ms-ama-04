"""분류 suite(규칙 분류기, 모델 호출 없음): USD 운영 심사가 쓰는 `agents.classify.classify`(classify-v1)를 정답과 비교한다.

USD 심사는 의미 분류(txn_classify)를 쓰지 않고 거래마다 규칙 분류기만 쓴다(`classification`이 None). 그래서 이 suite는
규칙 분류기 자체를 잰다. 정답과 예측은 모두 규칙 범주(`Category`) 값이라 라벨 변환이 없다.
채점 단위는 거래이고, 구간(generated·rule_bank·hard_bank)별 정확도를 따로 낸다. hard_bank는 규칙 키워드에 걸리지
않는 적요라 규칙의 빈틈을 보여 준다. 틀린 적요는 (적요, 정답, 예측)마다 한 번만 실패로 남긴다.
"""

from collections import Counter
from typing import Any

from agents.classify import RULES_VERSION, Category, classify
from evals.datasets import ClassifyApp
from evals.metrics import accuracy, macro_f1, per_label, rate
from evals.suites import failure

SUITE = "classify"
CONFIG = f"rules:{RULES_VERSION}"
SLICES = ("generated", "rule_bank", "hard_bank")
_UNRESOLVED = {Category.UNCLASSIFIED_IN.value, Category.UNCLASSIFIED_OUT.value}


def _score(truth: list[str], pred: list[str]) -> dict[str, Any]:
    return {"txns": len(truth), "txn_accuracy": accuracy(truth, pred), "macro_f1": macro_f1(truth, pred)}


def run(apps: list[ClassifyApp]) -> dict[str, Any]:
    result: dict[str, Any] = {"partial": False, "skipped": 0, "configs": {}, "cases": [], "failures": []}
    truth_all: list[str] = []
    pred_all: list[str] = []
    by_slice: dict[str, tuple[list[str], list[str]]] = {s: ([], []) for s in SLICES}
    reported: set[tuple[str, str, str]] = set()
    for app in apps:
        correct = 0
        for t in app.transactions:
            label, pred = app.truth[t.txn_id], classify(t).value
            truth_all.append(label)
            pred_all.append(pred)
            by_slice[app.slices[t.txn_id]][0].append(label)
            by_slice[app.slices[t.txn_id]][1].append(pred)
            if pred == label:
                correct += 1
            elif (key := (t.description, label, pred)) not in reported:
                reported.add(key)
                result["failures"].append(failure(
                    "classification_wrong", SUITE, app.app_id,
                    f"'{t.description}' 정답 {label}, 예측 {pred}({app.slices[t.txn_id]})", CONFIG))
        result["cases"].append({"config": CONFIG, "case": app.app_id, "status": "ok", "txns": len(app.transactions),
                                "correct": correct})
    unresolved = sum(p in _UNRESOLVED and t not in _UNRESOLVED for t, p in zip(truth_all, pred_all, strict=True))
    result["configs"][CONFIG] = {
        "model": None,
        "model_calls": 0,
        "apps": len(apps),
        **_score(truth_all, pred_all),
        "unresolved_rate": rate(unresolved, len(truth_all)),
        "slices": {s: _score(*by_slice[s]) for s in SLICES},
        "per_label": per_label(truth_all, pred_all),
        "labels": dict(sorted(Counter(truth_all).items())),
    }
    result["total_txns"] = len(truth_all)
    result["rule_resolved_ratio"] = rate(sum(p not in _UNRESOLVED for p in pred_all), len(pred_all))
    return result