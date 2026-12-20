"""보고서·console이 공유하는 요약."""

from typing import Any

from opsmetrics.assess import assess_diagnostics
from opsmetrics.cost import ai_cost, unit_economics
from opsmetrics.fairness import DEFAULT_GAP_PP, fairness
from opsmetrics.insights import decision_funnel, flag_counts, reason_code_counts, sla_status, step_latency, throughput
from opsmetrics.slo import agent_success, latency

BASIS = "Synthetic data"


def summarize(
    docs: list[dict[str, Any]],
    prices: dict[str, dict[str, Any]],
    fixed_monthly_usd: float | None = None,
    fixed_source: str | None = None,
    gap_pp: float = DEFAULT_GAP_PP,
    addon_ratio: float | None = None,
) -> dict[str, Any]:
    cost = ai_cost(docs, prices)
    per_app = cost["per_application_usd"]
    addon = per_app * addon_ratio if per_app is not None and addon_ratio is not None else None
    return {
        "basis": BASIS,
        "applications": len(docs),
        "latency": latency(docs),
        "agent_success": agent_success(docs),
        "ai_cost": cost,
        "ai_addon": {"ratio": addon_ratio, "per_application_usd": addon},
        "fixed": {"monthly_usd": fixed_monthly_usd, "source": fixed_source},
        "unit_economics": unit_economics(per_app, fixed_monthly_usd, addon_per_app=addon),
        "fairness": fairness(docs, gap_pp=gap_pp),
        "funnel": decision_funnel(docs),
        "step_latency": step_latency(docs),
        "reason_codes": reason_code_counts(docs),
        "flags": flag_counts(docs),
        "throughput": throughput(docs),
        "sla": sla_status(docs),
        "assess_diagnostics": assess_diagnostics(docs),
    }
