"""에이전트별 품질 집계. 순수 모듈이다(I/O·Azure 의존 없음).

옛 문서에는 필드가 없거나 None일 수 있다. 그런 문서는 예외 없이 분모에서 빠진다.
"""
from dataclasses import dataclass, field

from console.system_rules import AGENTS

NO_SOURCE_AGENTS = frozenset({"data-assembly"})


@dataclass(frozen=True)
class Quality:
    total: int
    adopted: int
    extra_label: str = ""
    extra: float | int | None = None
    details: tuple[tuple[str, float | None], ...] = ()

    @property
    def rate(self) -> float | None:
        return self.adopted * 100 / self.total if self.total else None


@dataclass
class QualityInputs:
    apps: list[dict] = field(default_factory=list)
    ew_lines: list[dict] = field(default_factory=list)
    proposals: list[dict] = field(default_factory=list)
    notice_sources: list[str | None] = field(default_factory=list)
    reply_sources: list[str | None] = field(default_factory=list)
    chat_results: dict[str, int] = field(default_factory=dict)
    translate_results: dict[str, int] = field(default_factory=dict)
    pretranslate_failures: int = 0


def _pct(part: int, whole: int) -> float | None:
    return part * 100 / whole if whole else None


def _num(value) -> int | float:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _flags(app: dict) -> list:
    flags = app.get("flags")
    return flags if isinstance(flags, list) else []


def _count(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _classifier(apps: list[dict]) -> Quality:
    docs = [c for a in apps if isinstance(c := a.get("classification"), dict)]
    total = adopted = errors = 0
    descriptions = unresolved = 0
    fallback = fresh = 0
    recovered = attempted = 0
    for c in docs:
        metrics = c.get("metrics") or {}
        unique = _count(metrics.get("unique_descriptions"))
        remaining = _count(metrics.get("unresolved"))
        failed = "error" in c
        errors += failed
        measurable = unique is not None and unique > 0 and remaining is not None and remaining <= unique
        if failed or measurable:
            total += 1
            adopted += not failed and remaining == 0
        if measurable:
            descriptions += unique
            unresolved += remaining

        items = _count(metrics.get("fallback_items"))
        hits = _count(metrics.get("cache_hits"))
        resolved = _count(metrics.get("fallback_resolved"))
        if unique and hits is not None and items is not None and items <= unique - hits:
            fallback += items
            fresh += unique - hits
        if items and resolved is not None and resolved <= items:
            recovered += resolved
            attempted += items

    return Quality(total, adopted, "luna fallback", _pct(fallback, fresh), details=(
        ("Execution success", _pct(len(docs) - errors, len(docs))),
        ("Unique descriptions resolved", _pct(descriptions - unresolved, descriptions)),
        ("Unique descriptions unresolved", _pct(unresolved, descriptions)),
        ("Fallback recovery", _pct(recovered, attempted)),
    ))


def _analyst(apps: list[dict]) -> Quality:
    unavailable = [a for a in apps if "assessment_unavailable" in _flags(a)]
    docs = [a for a in apps if a.get("has_run") or "assessment_unavailable" in _flags(a)]
    return Quality(len(docs), sum(1 for a in docs if a.get("has_assessment")), "no assessment", len(unavailable))


def _reviewer(apps: list[dict]) -> Quality:
    docs = [a for a in apps if isinstance(a.get("review"), dict) or "review_not_passed" in _flags(a)]
    reviews = [a["review"] for a in docs if isinstance(a.get("review"), dict)]
    adopted = sum(1 for r in reviews if r.get("passed") and r.get("rounds") == 1)
    rounds = [_num(r.get("rounds")) for r in reviews if _num(r.get("rounds")) > 0]
    return Quality(len(docs), adopted, "avg rounds", sum(rounds) / len(rounds) if rounds else None)


def _early_warning(lines: list[dict]) -> Quality:
    scored = [x for x in lines if x.get("agent") in ("agent", "fallback")]
    adjusted = sum(1 for x in scored if x.get("kind") == "call" and x.get("stage") != x.get("base_stage"))
    return Quality(len(scored), sum(1 for x in scored if x["agent"] == "agent"), "±1 adjusted",
                   _pct(adjusted, len(scored)))


def _collections(proposals: list[dict]) -> Quality:
    docs = [p for p in proposals if p.get("by")]
    auto = sum(1 for p in docs if p.get("mode") == "auto")
    return Quality(len(docs), sum(1 for p in docs if p["by"] != "fallback"), "auto send", _pct(auto, len(docs)))


def _sources(sources: list[str | None]) -> Quality:
    present = [s for s in sources if s is not None]
    return Quality(len(present), sum(1 for s in present if s == "agent"), "", None)


def _chat(results: dict[str, int]) -> Quality:
    total = sum(results.values())
    return Quality(total, results.get("ok", 0), "verification failed",
                   _pct(results.get("verification_failed", 0), total))


def _translator(results: dict[str, int], pretranslate_failures: int) -> Quality:
    return Quality(sum(results.values()), results.get("ok", 0), "pretranslate failures", pretranslate_failures)


def quality_rows(inputs: QualityInputs) -> dict[str, Quality]:
    rows = {
        "txn-classifier": _classifier(inputs.apps),
        "underwriting-analyst": _analyst(inputs.apps),
        "underwriting-reviewer": _reviewer(inputs.apps),
        "early-warning-investigator": _early_warning(inputs.ew_lines),
        "collections-agent": _collections(inputs.proposals),
        "consent-notice-agent": _sources(inputs.notice_sources),
        "grievance-reply-agent": _sources(inputs.reply_sources),
        "officer-assistant": _chat(inputs.chat_results),
        "console-translator": _translator(inputs.translate_results, inputs.pretranslate_failures),
    }
    return {a.name: rows[a.name] for a in AGENTS if a.name not in NO_SOURCE_AGENTS}
