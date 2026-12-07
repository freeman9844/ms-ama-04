"""운영 지표 화면(/ops): 측정 실행(run_id)별 또는 최근 신청(전체 채널) 투영 → opsmetrics 요약. 고정비는 계산하지 않는다."""

from collections import Counter
from collections.abc import Iterable
from typing import Any, Protocol

from console import translate
from console.i18n import _
from opsmetrics.fairness import gap_pp_from_env
from opsmetrics.labels import AXIS_LABELS, STEP_LABELS  # noqa: F401 - 화면 용어 테스트(test_ops_page)가 여기서 가져간다
from opsmetrics.prices import load_prices
from opsmetrics.projection import archetype_of
from opsmetrics.summary import summarize
from shared.opinions import CURRENT, opinion_state
from shared.segments import AGE_BANDS


RECENT_RUN = "recent"
RECENT_LIMIT = 100
RECENT_LABEL = "Latest 100 applications (all channels)"
# 업력 구간 값(shared.segments.AGE_BANDS)은 한국어 데이터 코드다. 세그먼트 표에는 이 표시명으로 보인다.
AGE_BAND_LABELS = dict(zip(AGE_BANDS, ("<1 yr", "1–3 yrs", "3+ yrs"), strict=True))


class OpsStore(Protocol):
    def runs(self) -> list[str]: ...
    def by_run(self, run_id: str) -> list[dict[str, Any]]: ...
    def recent(self, limit: int) -> list[dict[str, Any]]: ...


def _stamp(run_id: str) -> str:
    return run_id.rsplit("-", 1)[-1]


def sorted_runs(runs: Iterable[str]) -> list[str]:
    return sorted(set(runs), key=lambda r: (_stamp(r), r), reverse=True)


def default_run(runs: Iterable[str]) -> str | None:
    ordered = sorted_runs(runs)
    return next((r for r in ordered if r.startswith("load-")), ordered[0] if ordered else None)


def run_options(runs: Iterable[str]) -> list[tuple[str, str]]:
    """선택 목록: 맨 앞이 최근 신청, 그 뒤가 측정 실행(최신순)."""
    return [(RECENT_RUN, _(RECENT_LABEL))] + [(r, r) for r in sorted_runs(runs)]


def segment_value(value: Any) -> Any:
    """세그먼트 표의 값. 업력 구간은 표시명으로, 나머지(업종·지역)는 데이터 번역으로."""
    return _(AGE_BAND_LABELS[value]) if value in AGE_BAND_LABELS else translate.data(value)


def scope_docs(store: OpsStore, selected: str) -> list[dict[str, Any]]:
    return store.recent(RECENT_LIMIT) if selected == RECENT_RUN else store.by_run(selected)


def ops_view(docs: list[dict[str, Any]]) -> dict[str, Any]:
    summary = summarize(docs, load_prices(), gap_pp=gap_pp_from_env())
    summary["basis"] = _(summary["basis"])
    cost = summary["ai_cost"]
    if not any(m["calls"] and m["cost_usd"] is not None for m in cost["by_model"].values()):
        cost["per_application_usd"] = None
    for step in cost["by_step"].values():
        if step["calls"] == step["unpriced_calls"]:
            step["cost_usd"] = None
    for axis, a in summary["fairness"]["axes"].items():
        groups = [v for v in a["values"].values() if not v["insufficient"]]
        if sum(v["approve_rate"] is not None for v in groups) < 2:
            a["gap_pp"] = None
        if sum(v["eligible_rate"] is not None for v in groups) < 2:
            a["eligible_gap_pp"] = None
        # opsmetrics uses zero even without a comparison. A controlled pair requires
        # two reviewed recommendations per segment within the same load archetype.
        counts = Counter((arch, value) for doc in docs if (arch := archetype_of(doc.get("applicant_id")))
                         and (value := (doc.get("segment") or {}).get(axis)) is not None
                         and opinion_state(doc.get("assessment")) in CURRENT)
        comparable = Counter(arch for (arch, _), n in counts.items() if n >= 2)
        if not any(n >= 2 for n in comparable.values()):
            a["controlled"]["max_pp"] = None
    return summary
