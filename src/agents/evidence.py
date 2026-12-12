"""심사 근거 카탈로그. 분석 에이전트가 인용할 수 있는 숫자에 안정적인 ID를 붙인다.

- M:{name}      특성(UsdCashFlowFeatures)과 결정적 신호(signals)의 숫자 값
- S:{YYYY-MM}:{field}  월별 현금흐름(revenue_cents, operating_out_cents, debt_service_cents, owner_draw_cents, index)
- P:{name}      정책 결과(max_amount_cents, {reason code}:observed|threshold)
index = 그 달 매출 / 월평균 매출(계절성 판단용, 결정적으로 계산).
grounding 검사는 이 카탈로그에 있는 ID·값만 인정한다.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from shared.product_context import is_usd, validate_usd_evidence

MONTHLY_FIELDS = ("revenue_cents", "operating_out_cents", "debt_service_cents", "owner_draw_cents")
_RATIOS = {
    "tax_bank_match_ratio", "revenue_trend_ratio", "revenue_volatility", "pg_reconciliation_ratio",
    "pg_top_platform_share", "pg_advance_share", "mkt_return_rate_90d", "mkt_cancel_rate_90d",
}
_DSCR_FIELDS = {"dscr", "dscr_rules_only", "dscr_semantic", "dscr_after_owner_draw"}


@dataclass(frozen=True)
class NumericEvidence:
    value: int | float
    unit: Literal["cents", "ratio", "pp", "months", "days", "count", "multiple", "scalar"]
    exact: bool = False


def numeric_evidence(metric_id: str, value: int | float, policy: Mapping[str, Any]) -> NumericEvidence:
    field = metric_id.rsplit(":", 1)[-1]
    if metric_id.startswith("P:") and field in ("observed", "threshold"):
        code = metric_id.split(":")[1]
        field = next((r.get("field") for r in policy.get("reason_codes", ()) if r["code"] == code), None) or ""
    if field.endswith("_cents"):
        return NumericEvidence(value, "cents", exact=True)
    if field in _RATIOS:
        return NumericEvidence(value, "ratio")
    if field in _DSCR_FIELDS or (metric_id.startswith("S:") and field == "index"):
        return NumericEvidence(value, "multiple")
    if field.endswith("_pp"):
        return NumericEvidence(value, "pp")
    if field.endswith("_months") or field in {"months_of_history", "months_used"}:
        return NumericEvidence(value, "months", exact=True)
    if field.endswith("_days") or field == "mkt_days_since_suspension":
        return NumericEvidence(value, "days", exact=field == "mkt_days_since_suspension")
    if field.endswith("_count") or field == "semantic_overrides":
        return NumericEvidence(value, "count", exact=True)
    return NumericEvidence(value, "scalar")


def _numeric(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def build_catalog(
    features: Mapping[str, Any],
    signals: Mapping[str, Any],
    monthly: Sequence[Mapping[str, Any]],
    policy: Mapping[str, Any],
    *,
    partial_usd: bool = False,
) -> dict[str, int | float]:
    catalog: dict[str, int | float] = {}
    for source in (features, signals):
        catalog.update({f"M:{k}": v for k, v in source.items() if _numeric(v)})
    # Only the read view inherits the application product; agent inputs stay strict.
    if not partial_usd:
        if not is_usd(features):
            raise ValueError("Evidence requires a USD product")
        if not is_usd(policy):
            raise ValueError("Policy and feature products differ")
    validate_usd_evidence((features, signals, monthly, policy))
    revenue = "revenue_cents"
    if partial_usd and any(not _numeric(r.get(revenue)) for r in monthly):
        mean = None
    else:
        mean = sum(r[revenue] for r in monthly) / len(monthly) if monthly else 0
    for row in monthly:
        if partial_usd and not row.get("month"):
            continue
        for name in MONTHLY_FIELDS:
            if not partial_usd or _numeric(row.get(name)):
                catalog[f"S:{row['month']}:{name}"] = row[name]
        if mean is not None:
            catalog[f"S:{row['month']}:index"] = round(row[revenue] / mean, 3) if mean > 0 else 0.0
    limit = "max_amount_cents"
    if not partial_usd or _numeric(policy.get(limit)):
        catalog[f"P:{limit}"] = policy[limit]
    reasons = policy.get("reason_codes", ())
    for reason in (reasons or ()) if partial_usd else reasons:
        for name in ("observed", "threshold"):
            if _numeric(reason.get(name)):
                catalog[f"P:{reason['code']}:{name}"] = reason[name]
    return catalog
