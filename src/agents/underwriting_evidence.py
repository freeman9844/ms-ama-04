"""Masked underwriting evidence, tool handlers, grounding and review checks."""

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from agents import usd_language
from agents.evidence import build_catalog, numeric_evidence
from agents.features import WATCH_METRICS
from agents.grounding import matches_evidence
from agents.runtime import ToolHandler
from agents.underwriting_specs import CATEGORIES, AnalystDraft, ReviewerOutput
from shared.amount_advice import has_proposal
from shared.contracts import APPROVAL_SCORE_BANDS, Recommendation, UsdProduct, UsdTransaction, score_in_band
from shared.money import format_usd
from shared.product_context import is_usd, require_product

MAX_TXNS = 20
MAX_OFFICER_CHECKS = 3
REQUEST_AND_CAP = ("M:requested_amount_cents", "M:requested_tenor_months", "P:max_amount_cents")
OFFICER_CHECK_PREFIXES = (
    "M:pg_", "M:mkt_", "P:R003:", "P:R004:", "P:R107:", "P:R108:", "P:R109:", "P:R110:", "P:R111:", "P:R112:",
    "P:R113:", "P:S001:", "P:S002:", "P:S003:", "P:S004:", "P:S005:",
)
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


@dataclass(frozen=True)
class UnderwritingContext:
    application_id: str
    features: Mapping[str, Any]
    signals: Mapping[str, Any]
    flags: Sequence[str]
    monthly: Sequence[Mapping[str, Any]]
    policy: Mapping[str, Any]
    classification: Mapping[str, Any] | None
    transactions: Sequence[UsdTransaction]
    categories: Mapping[str, str]
    mask: Callable[[str], str]
    settlement: Mapping[str, Any] | None = None
    marketplace: Mapping[str, Any] | None = None
    catalog: dict[str, int | float] = field(init=False)
    by_id: dict[str, UsdTransaction] = field(init=False)
    product: UsdProduct = field(init=False)

    def __post_init__(self) -> None:
        if not is_usd(self.features) or any(not isinstance(t, UsdTransaction) for t in self.transactions):
            raise ValueError("Underwriting requires USD features and transactions")
        object.__setattr__(self, "product", require_product(self.features))
        object.__setattr__(self, "catalog", build_catalog(self.features, self.signals, self.monthly, self.policy))
        object.__setattr__(self, "by_id", {t.txn_id: t for t in self.transactions})

    @property
    def policy_bound(self) -> Recommendation | None:
        if self.policy["decision"] == "ineligible" or self.features["requested_amount_cents"] > self.policy["max_amount_cents"]:
            return Recommendation.DECLINE
        if self.policy["decision"] == "refer":
            return Recommendation.REFER
        return None  # Eligibility permits, but does not establish, full-request approval.

    def check_numbers(self, text, ids, txns=()):
        amounts = [self.by_id[t].amount_cents for t in txns if t in self.by_id]
        evidence = [numeric_evidence(k, self.catalog[k], self.policy) for k in ids if k in self.catalog]
        return usd_language.issues(text, amounts, evidence=evidence, requested=self.features["requested_amount_cents"])

    def txn(self, t: UsdTransaction) -> dict[str, Any]:
        return {
            "txn_id": t.txn_id,
            "date": t.booked_on.isoformat(),
            "amount_cents": t.amount_cents,
            "category": self.categories.get(t.txn_id),
            "description": self.mask(t.description),
        }

    def get_metrics(self, _: dict[str, Any]) -> dict[str, Any]:
        p = self.policy
        return {
            **self.product.model_dump(),
            "metrics": {k: v for k, v in self.catalog.items() if not k.startswith("S:")},
            "policy": {
                "decision": p["decision"],
                "rate_band": p.get("rate_band"),
                "rules_version": p.get("rules_version"),
                "reason_codes": [
                    {k: r.get(k) for k in ("code", "message", "field", "observed", "threshold")}
                    for r in p.get("reason_codes", ())
                ],
            },
            "classification": dict(self.classification or {}),
            "flags": list(self.flags),
            "watch": self.watch(),
        }

    def watch(self) -> list[dict[str, Any]]:
        out = []
        for name, floor in WATCH_METRICS.items():
            value = self.catalog.get(f"M:{name}")
            if value is not None and 0 < value < floor:
                out.append({"metric_id": f"M:{name}", "observed": value})
        return out

    def get_monthly_series(self, _: dict[str, Any]) -> dict[str, Any]:
        rows = [{**row, "index": self.catalog[f"S:{row['month']}:index"]} for row in self.monthly]
        return {"id_format": "S:{month}:{field}", "months": rows}

    def query_transactions(self, args: dict[str, Any]) -> dict[str, Any]:
        category, month = args.get("category"), str(args.get("month") or "")
        if category not in CATEGORIES:
            return {"error": "invalid_category"}
        if month and not _MONTH.match(month):
            return {"error": "invalid_month"}
        limit = max(1, min(int(args.get("limit") or MAX_TXNS), MAX_TXNS))
        hits = [
            t
            for t in self.transactions
            if self.categories.get(t.txn_id) == category and (not month or t.booked_on.isoformat().startswith(month))
        ]
        return {"total": len(hits), "transactions": [self.txn(t) for t in hits[:limit]]}

    def get_settlement_summary(self, _: dict[str, Any]) -> dict[str, Any]:
        s = self.settlement or {}
        if not s.get("available"):
            return {"available": False}
        ids = (
            "M:pg_reconciliation_ratio", "M:pg_top_platform_share", "M:pg_hhi", "M:pg_take_rate_trend_pp",
            "M:pg_cash_conversion_days", "M:pg_offset_rate_trend_pp", "M:pg_advance_share",
            "M:pg_advance_suspected_count", "M:pg_unmatched_count",
        )
        return {
            "available": True,
            "period": s.get("period"),
            "settlement_count": s.get("settlement_count"),
            "metric_ids": {k: self.catalog[k] for k in ids if k in self.catalog},
            "platforms": [{k: p.get(k) for k in ("platform", "share", "lag_days")} for p in s.get("platforms", ())],
            "monthly_take_rate": list(s.get("monthly_take_rate", ())),
            "unmatched_count": s.get("unmatched_count"),
        }

    def handlers(self) -> dict[str, ToolHandler]:
        return {
            "get_metrics": self.get_metrics,
            "get_monthly_series": self.get_monthly_series,
            "get_settlement_summary": self.get_settlement_summary,
            "query_transactions": self.query_transactions,
        }


# --- 결정적 grounding 검사 ---

def check_grounding(draft: AnalystDraft, ctx: UnderwritingContext) -> list[str]:
    issues: list[str] = []
    texts = [
        ("summary", draft.summary),
        *((f"claims[{i}]", c.text) for i, c in enumerate(draft.claims)),
        *((f"counterfactuals[{i}]", cf.explanation) for i, cf in enumerate(draft.counterfactuals)),
        *((f"officer_checks[{i}]", chk.text) for i, chk in enumerate(draft.officer_checks)),
    ]
    for location, text in texts:
        if has_proposal(text, ctx.features["requested_amount_cents"], usd=True):
            issues.append(f"{location}: Use qualitative English prose about the full request, without monetary figures or alternative terms.")
    if ctx.policy_bound is not None and draft.recommendation != ctx.policy_bound:
        issues.append(f"recommendation: use {ctx.policy_bound.value} for the full request.")
    if not score_in_band(draft.recommendation, draft.approval_score):
        lo, hi = APPROVAL_SCORE_BANDS[draft.recommendation]
        issues.append(f"approval_score: use an integer within the {draft.recommendation.value} band {lo}-{hi}.")
    if not draft.claims:
        issues.append("claims: provide at least one evidence-backed claim.")
    for i, c in enumerate(draft.claims):
        if not c.metric_ids and not c.txn_ids:
            issues.append(f"claims[{i}]: cite an exact evidence ID from the tools.")
        unknown = [m for m in c.metric_ids if m not in ctx.catalog] + [t for t in c.txn_ids if t not in ctx.by_id]
        if unknown:
            issues.append(f"claims[{i}]: copy an exact evidence ID from the tools.")
        if ctx.check_numbers(c.text, c.metric_ids, c.txn_ids):
            issues.append(f"claims[{i}]: use qualitative English or preserve the cited value's sign and unit; "
                          "use % only for ratios, and exact counts and USD amounts.")
    for i, cf in enumerate(draft.counterfactuals):
        if ctx.check_numbers(cf.explanation, [cf.metric_id]):
            issues.append(f"counterfactuals[{i}]: explain only the cited observation in its original unit, not the target.")
        if cf.metric_id in REQUEST_AND_CAP:
            issues.append(f"counterfactuals[{i}]: do not vary the requested terms or cap.")
        if cf.metric_id not in ctx.catalog:
            issues.append(f"counterfactuals[{i}]: copy an exact evidence ID from the tools.")
            continue
        evidence = numeric_evidence(cf.metric_id, ctx.catalog[cf.metric_id], ctx.policy)
        if evidence.unit == "cents" and not cf.target.is_integer():
            issues.append(f"counterfactuals[{i}]: invalid cent value")
        if not matches_evidence(cf.current, evidence):
            issues.append(f"counterfactuals[{i}]: use the observed current value.")
    summary_ids = set(REQUEST_AND_CAP)
    summary_ids.update(m for item in (*draft.claims, *draft.officer_checks) for m in item.metric_ids)
    summary_ids.update(cf.metric_id for cf in draft.counterfactuals)
    if ctx.check_numbers(draft.summary, summary_ids, [t for c in draft.claims for t in c.txn_ids]):
        issues.append("summary: use qualitative English or only cited observations, claim transactions, the requested "
                      "amount and tenor or policy cap. Preserve signs, label durations in months or days, "
                      "and omit hypothetical targets.")
    for i, chk in enumerate(draft.officer_checks):
        if not chk.metric_ids:
            issues.append(f"officer_checks[{i}]: cite an exact evidence ID.")
        unknown = [m for m in chk.metric_ids if m not in ctx.catalog]
        if unknown:
            issues.append(f"officer_checks[{i}]: copy an exact evidence ID from the tools.")
        known = [m for m in chk.metric_ids if m in ctx.catalog]
        if known and not any(m.startswith(OFFICER_CHECK_PREFIXES) for m in known):
            issues.append(f"officer_checks[{i}]: cite a settlement or marketplace metric.")
        if ctx.check_numbers(chk.text, known):
            issues.append(f"officer_checks[{i}]: write a qualitative verification step or match its cited sign and unit.")
    if len(draft.officer_checks) > MAX_OFFICER_CHECKS:
        issues.append("officer_checks: use at most three checks.")
    has_data = (ctx.settlement or {}).get("available") or (ctx.marketplace or {}).get("available")
    if draft.officer_checks and not has_data:
        issues.append("officer_checks: omit checks when settlement and marketplace data are absent.")
    return issues


def _masked_json(value: Any, ctx: UnderwritingContext) -> str:
    return ctx.mask(json.dumps(value, ensure_ascii=False))


def _analyst_input(ctx: UnderwritingContext, previous: AnalystDraft | None, issues: list[str]) -> str:
    f, p = ctx.features, ctx.policy
    head = (f"USD full request: {format_usd(f['requested_amount_cents'])}, {f['requested_tenor_months']} months. "
            f"Policy: {p['decision']}, maximum {format_usd(p['max_amount_cents'])}. Inspect the evidence tools.")
    return head if previous is None else head + "\nRevise the draft:\n" + _masked_json(
        {"previous": previous.model_dump(mode="json"), "issues": issues}, ctx)


def _reviewer_input(ctx: UnderwritingContext, draft: AnalystDraft) -> str:
    claims = [
        {
            "claim_index": i,
            "text": c.text,
            "evidence": {m: ctx.catalog[m] for m in c.metric_ids if m in ctx.catalog},
            "transactions": [ctx.txn(ctx.by_id[t]) for t in c.txn_ids if t in ctx.by_id],
        }
        for i, c in enumerate(draft.claims)
    ]
    payload = {
        **ctx.product.model_dump(),
        "policy": {k: ctx.policy.get(k) for k in ("decision", "max_amount_cents", "rate_band", "reason_codes")},
        "requested_amount_cents": ctx.features["requested_amount_cents"],
        "requested_tenor_months": ctx.features["requested_tenor_months"],
        "recommendation": draft.recommendation.value,
        "approval_score": draft.approval_score,
        "score_band": {draft.recommendation.value: list(APPROVAL_SCORE_BANDS[draft.recommendation])},
        "summary": draft.summary,
        "market_evidence": {k: v for k, v in ctx.catalog.items() if k.startswith("M:mkt_")},
        "cash_evidence": {k: ctx.catalog[k] for k in (
            "M:dscr", "M:cash_buffer_days", "M:pg_reconciliation_ratio",
        ) if k in ctx.catalog},
        "counterfactuals": [cf.model_dump() | {"observed": ctx.catalog.get(cf.metric_id)} for cf in draft.counterfactuals],
        "claims": claims,
        "officer_checks": [
            {
                "check_index": i,
                "text": chk.text,
                "evidence": {m: ctx.catalog[m] for m in chk.metric_ids if m in ctx.catalog},
            }
            for i, chk in enumerate(draft.officer_checks)
        ],
    }
    if any(m.endswith(":index") for c in draft.claims for m in c.metric_ids):
        payload["seasonal_index"] = {
            "basis": "Monthly revenue / mean monthly revenue",
            "months": {r["month"]: ctx.catalog[f"S:{r['month']}:index"] for r in ctx.monthly},
        }
    cited = {m for c in draft.claims for m in c.metric_ids}
    if ctx.monthly and any(m.startswith("S:") for m in cited):
        payload["monthly_basis"] = {
            "months": "Complete calendar months before the assessment date",
            "latest_complete_month": ctx.monthly[-1]["month"],
        }
    if watch := [w for w in ctx.watch() if w["metric_id"] in cited]:
        payload["watch"] = watch
    return "Review every claim and check.\n" + _masked_json(payload, ctx)


def _phrase(phrase: str, text: str) -> str:
    """Quote the reviewer-flagged phrase from the analyst's own text; reviewer wording never reaches the analyst."""
    needle = " ".join(phrase.split()).strip(" \"'").casefold()
    hay = " ".join(text.split())
    at = hay.casefold().find(needle) if needle else -1
    return f' Unsupported phrase: "{hay[at:at + len(needle)]}".' if at >= 0 else ""


REVIEW_CATEGORIES = ("summary", "approval_score", "coverage", "claims", "officer_checks", "language")


def _review_findings(draft: AnalystDraft, review: ReviewerOutput) -> tuple[list[str], dict[str, Any]]:
    """One traversal yields the analyst-facing issues and text-free codes, so the two never diverge."""
    issues: list[str] = []
    categories: set[str] = set()
    metric_ids: set[str] = set()
    rejected_checks: list[int] = []
    summary_phrase = ""

    def reject(category: str, issue: str) -> None:
        categories.add(category)
        issues.append(issue)

    if not review.summary_supported:
        summary_phrase = _phrase(review.summary_unsupported_phrase, draft.summary)
        reject("summary", "summary: remove conclusions not established by cited observations or request and policy facts; qualify uncertainties "
               "and distinguish pending settlements from cash." + summary_phrase)
    if not review.score_supported:
        reject("approval_score", "approval_score: align the score with the strength of the cited evidence within "
               "the recommendation band.")
    if len(review.verdicts) != len(draft.claims) or len(review.check_verdicts) != len(draft.officer_checks):
        reject("coverage", "Review coverage: one verdict per claim and officer check is required.")
    # A missing verdict is a reviewer-output defect (coverage), not a rejected claim or check.
    verdicts = {v.claim_index: v for v in review.verdicts}
    for i, claim in enumerate(draft.claims):
        v = verdicts.get(i)
        if v is None:
            reject("coverage", f"claims[{i}]: missing verdict.")
            continue
        if v.supported:
            continue
        metric_ids.update(claim.metric_ids)
        reject("claims", f"claims[{i}]: the cited evidence does not establish this claim. Recheck the cited "
               "metric's meaning; narrow the claim or replace it with a supported observation."
               + _phrase(v.unsupported_phrase, claim.text))
    check_verdicts = {v.check_index: v for v in review.check_verdicts}
    for i, chk in enumerate(draft.officer_checks):
        v = check_verdicts.get(i)
        if v is None:
            reject("coverage", f"officer_checks[{i}]: missing verdict.")
            continue
        if v.supported:
            continue
        rejected_checks.append(i)
        reject("officer_checks", f"officer_checks[{i}]: cite the settlement or marketplace evidence that calls for "
               "this verification; do not present an unverified concern as fact."
               + _phrase(v.unsupported_phrase, chk.text))
    comments = [review.feedback, *(v.reason for v in (*review.verdicts, *review.check_verdicts))]
    if any(s and not usd_language.english(s) for s in comments):
        reject("language", "Review language: reasons and feedback must be in English.")
    codes = {
        "categories": [c for c in REVIEW_CATEGORIES if c in categories],
        "rejected_metric_ids": sorted(metric_ids),
        "summary_phrase": bool(summary_phrase),
        "rejected_checks": rejected_checks,
    }
    return issues, codes
