"""신청 상세 '에이전트 평가' 패널 계산(P9 §5). 순수 함수이고 그리기는 `_charts.html` 매크로가 한다.

신호등 기준값은 판정의 rules_version 규칙에서 만든다(`signal_rules`). 콘솔은 정책 패키지를 심사 도우미의 판정 설명
(`console.officer_chat`)과 이 신호등 기준에서만 쓴다.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from agents.features import EXPENSE_GROUPS, WATCH_METRICS
from console import charts, i18n
from console.dashboard import EXPENSE_COLORS, EXPENSES, POLICY_DECISIONS, RECOMMENDATION_LABELS, display_usd, usd_tick
from console.i18n import _
from console.officer_chat import policy_for_view
from console.statuses import FLAG_LABELS
from policy.rules import rules_for_version
from policy.store import RulesUnavailable

CAPACITY_CHART = {"width": 480, "height": 240}  # 반 폭 카드에서 글자가 너무 작아지지 않게 한다.
# 값이 없으면(정산 자료 없음, 옛 심사분) 신호등에 올리지 않는다.
OPTIONAL_SIGNALS = frozenset({"high_cost_lender_count", "revenue_trend_ratio", "pg_top_platform_share",
                              "pg_reconciliation_ratio", "mkt_days_since_suspension", "mkt_return_rate_90d",
                              "mkt_rating"})
# (지표, 이름, 방향, 강점 기준, 쉬운 설명). 설명의 %(v)s·%(pct)s·%(t)s는 관측값·백분율·정책 기준으로 채운다.
# 이름·설명은 화면에 낼 때 번역한다.
SIGNALS: tuple[tuple[str, str, str, float, str], ...] = (
    ("dscr", "DSCR", "min", 1.5, "DSCR %(v)s — earnings are %(v)s× the monthly repayments (threshold %(t)s or more)."),
    ("cash_buffer_days", "Cash buffer days", "min", 30,
     "Cash buffer %(v)s days — if revenue stopped, the account balance would cover operating costs for %(v)s days (threshold %(t)s days or more)."),
    ("revenue_volatility", "Revenue volatility", "max", 0.3,
     "Revenue volatility %(v)s — monthly revenue swings about %(pct)s%% around the average (threshold %(t)s or less)."),
    ("tax_bank_match_ratio", "Tax-to-bank match rate", "min", 0.9,
     "Tax-to-bank match rate %(v)s — %(pct)s%% of reported revenue is confirmed by bank deposits (reference metric, %(t)s or more recommended)."),
    ("business_age_months", "Business age", "min", 24, "Business age %(v)s months — the business has operated for %(v)s months (threshold %(t)s months or more)."),
    ("months_of_history", "Transaction history", "min", 12,
     "Transaction history %(v)s months — the bank transactions used cover %(v)s months (threshold %(t)s months or more)."),
    ("revenue_trend_ratio", "Recent revenue trend", "min", 1.0,
     "Recent revenue trend %(v)s — daily revenue over the last 60 days is %(pct)s%% of the prior level (threshold %(t)s or more)."),
    ("high_cost_lender_count", "High-cost loan repayments", "max", -1,
     "High-cost loan repayments %(v)s — the account shows repayments to money lenders or high-interest loans (threshold %(t)s)."),
    ("pg_reconciliation_ratio", "Settlement deposits to account", "min", 0.98,
     "Settlement deposits %(v)s — %(pct)s%% of platform settlements reached this account (threshold %(t)s or more)."),
    ("pg_top_platform_share", "Largest channel share", "max", 0.6,
     "Largest channel share %(v)s — %(pct)s%% of settlement revenue comes from one platform (threshold %(t)s or less)."),
    ("mkt_days_since_suspension", "Days since suspension", "min", 365,
     "Days since suspension %(v)s — the last marketplace suspension was %(v)s days ago (threshold %(t)s days or more)."),
    ("mkt_return_rate_90d", "Marketplace return rate", "max", 0.05,
     "Marketplace return rate %(v)s — %(pct)s%% of orders in the last 90 days were returned (threshold %(t)s or less)."),
    ("mkt_rating", "Marketplace rating", "min", 4.5, "Marketplace rating %(v)s — the average star rating from buyer reviews (threshold %(t)s or more)."),
)
SIGNAL_TONES = {"pass": "green", "refer": "amber", "watch": "amber", "knockout": "red", "unknown": "grey"}
SIGNAL_STATE_LABELS = {"pass": "Passed", "refer": "Warning (referral threshold)", "watch": "Warning (reference metric)",
                       "knockout": "Breach (decline threshold)", "unknown": "No value"}
RECOMMENDATION_TONES = {"approve": "green", "refer": "purple", "decline": "red"}
# 요약 탭 심사역 결정 카드. 옛 문서의 conditional은 승인으로 본다(심사역 결정에 조건부 승인 없음).
OFFICER_DECISIONS = {"approve": ("Approved", "green"), "conditional": ("Approved", "green"), "decline": ("Declined", "red")}
APPROVED = frozenset({"approve", "conditional"})
LEFTOVER = ("leftover", "Left over", "green")
EXPENSE_LABELS = dict(EXPENSE_GROUPS)


def signal_rules(rules_version: object) -> dict[str, tuple[str, float]]:
    """판정의 규정 버전에서 신호등 기준을 만든다: 지표 → (기준 종류, 임계값). 규칙을 못 읽으면 빈 dict."""
    try:
        rules = rules_for_version(rules_version)
    except RulesUnavailable:
        return {}
    if rules is None:
        return {}
    shown = {s[0] for s in SIGNALS}
    out: dict[str, tuple[str, float]] = {}
    for kind, conditions in (("refer", rules.refers), ("knockout", rules.knockouts)):  # 탈락이 회부를 덮는다
        out.update({c.field: (kind, c.threshold) for c in conditions if c.field in shown})
    out.update({f: ("watch", t) for f, t in WATCH_METRICS.items() if f in shown and f not in out})
    return out


def _num_text(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def _signal(field: str, name: str, direction: str, strong: float, text: str, features: Mapping[str, Any],
            rules: Mapping[str, tuple[str, float]]) -> dict:
    name = _(name)
    kind, threshold = rules.get(field) or (None, None)
    v = features.get(field)
    if kind is None or not charts.is_num(v) or (kind == "watch" and v <= 0):
        return {"field": field, "name": name, "value": None, "state": "unknown", "tone": "grey", "strong": False,
                "label": i18n.label(SIGNAL_STATE_LABELS, "unknown"), "text": _("%(name)s — no value.", name=name),
                "bar": None, "threshold": threshold}
    violated = v < threshold if direction == "min" else v > threshold
    state = kind if violated else "pass"
    return {
        "field": field, "name": name, "value": v, "state": state, "tone": SIGNAL_TONES[state],
        "label": i18n.label(SIGNAL_STATE_LABELS, state), "threshold": threshold,
        "strong": not violated and (v >= strong if direction == "min" else v <= strong),
        "text": _(text, v=_num_text(v), pct=round(v * 100), t=_num_text(threshold)),
        "bar": charts.marker_bar(v, threshold),
    }


def _summary(view: Mapping[str, Any], doc: Mapping[str, Any]) -> dict[str, Any]:
    policy, assessment = view.get("policy") or {}, view.get("assessment") or {}
    decision = policy.get("decision")
    decision_label, decision_tone = POLICY_DECISIONS.get(decision, (decision or "No decision", "neutral"))
    rec = view.get("opinion_state") or assessment.get("recommendation") or "none"
    review = assessment.get("review") or {}
    review_text = "-"
    if review:
        review_text = _("Passed") if review.get("passed") else _("Not passed")
        if charts.is_num(review.get("rounds")):
            review_text = _("%(result)s · %(n)s rounds", result=review_text, n=review["rounds"])
    requested, limit = doc.get("requested_amount_cents"), policy.get("max_amount_cents")
    money = display_usd
    gauge = charts.gauge(limit, requested)
    return {
        "decision": _(decision_label), "decision_tone": decision_tone,
        "recommendation": i18n.label(RECOMMENDATION_LABELS, rec),
        "recommendation_tone": RECOMMENDATION_TONES.get(rec or "", "neutral"),
        "review": review_text, "review_tone": "green" if review.get("passed") else ("red" if review else "neutral"),
        "gauge": gauge,
        "gauge_text": f"{gauge['pct']:.0f}%" if gauge["frac"] is not None else "-",
        "gauge_sub": _("Limit %(limit)s / requested %(requested)s", limit=money(limit), requested=money(requested)),
    }


def _officer(doc: Mapping[str, Any]) -> dict[str, Any] | None:
    od = doc.get("officer_decision")
    if not isinstance(od, Mapping) or od.get("decision") not in OFFICER_DECISIONS:
        return None
    label, tone = OFFICER_DECISIONS[od["decision"]]
    return {
        "label": _(label), "tone": tone,
        "requested": doc.get("requested_amount_cents"), "tenor": doc.get("requested_tenor_months"),
        "approved": od.get("amount_cents") if od["decision"] in APPROVED else None,
        "override": bool(od.get("policy_override")), "at": od.get("at"),
    }


def _capacity(monthly: Sequence[Mapping[str, Any]], installment: Any) -> dict[str, Any] | None:
    if not monthly:
        return None
    new = installment if charts.is_num(installment) else None
    suffix = "_cents"
    money, tick_fmt = display_usd, usd_tick
    groups, obligations = [], []
    short_months = compared = 0
    top = 0
    for m in monthly:
        month = str(m.get("month") or "")
        rev, opex, debt = (m.get(k + suffix) for k in ("revenue", "operating_out", "debt_service"))
        cap = (rev - opex) if charts.is_num(rev) and charts.is_num(opex) else None
        owed = debt + new if charts.is_num(debt) and new is not None else None
        top = max(top, cap or 0, owed or 0)
        if cap is None or owed is None:
            color = "grey"
        else:
            short = cap is None or cap < owed
            short_months += short
            compared += 1
            color = "red" if short else "green"
        tip = _("%(month)s revenue − operating costs %(cap)s · repayments due %(owed)s", month=month, cap=money(cap), owed=money(owed))
        groups.append((month[2:] if len(month) == 7 else month, [[("capacity", cap, color, tip)]]))
        obligations.append(owed)
    chart = charts.columns(groups, tick_fmt=tick_fmt, vmax=top or None, **CAPACITY_CHART)
    return {
        "chart": chart, "line": charts.line(obligations, vmax=chart["vmax"], tick_fmt=tick_fmt, **CAPACITY_CHART),
        "short_months": short_months, "months": compared,
        "installment": new,
        "legend": [(_("Revenue − operating costs (headroom)"), "green"), (_("Months short of repayments"), "red"),
                   (_("Existing repayments + this loan's installment (line)"), "purple")],
    }


def _limit(trace: Mapping[str, Any], policy: Mapping[str, Any]) -> dict[str, Any]:
    cap = (_("Avg. monthly deposits × %(m)s", m=f"{trace['inflow_multiplier']:g}"), trace["inflow_cap_cents"])
    if trace["settlement_cap_cents"] > cap[1]:
        cap = (_("Pending settlements×%(r)s", r=f"{trace['pending_settlement_ratio']:g}"), trace["settlement_cap_cents"])
    candidates = [(_("Requested amount"), trace["requested_amount_cents"]), cap, (_("Product maximum"), trace["product_max_cents"])]
    if trace["substituted_cap_cents"] is not None:
        candidates.append((_("Substitution cap"), trace["substituted_cap_cents"]))
    low = trace["before_rounding_cents"]
    bars = [(label, v, "blue" if v == low else "grey") for label, v in candidates]
    return {
        "bars": charts.hbars(bars, width=420, label_w=120),
        "binding": next(label for label, v in candidates if v == low),
        "computed": trace["limit_cents"], "unit_cents": trace["unit_cents"], "policy_limit": policy["max_amount_cents"],
    }


def _usd_expenses(uw: Mapping[str, Any], features: Mapping[str, Any]) -> dict[str, Any] | None:
    breakdown = uw.get("expense_breakdown") or []
    groups = {r.get("group") for r in breakdown if isinstance(r, Mapping) and type(r.get("monthly_avg_cents")) is int}
    revenue = features.get("avg_monthly_inflow_cents")
    if type(revenue) is int and groups == EXPENSE_COLORS.keys() and len(groups) == len(breakdown):
        # 저장된 label은 옛 기록에서 그룹 키를 바꾼 영문("Tax Insurance")이라, 그룹 키로 화면 라벨을 찾아 번역한다.
        parts = [(_(EXPENSE_LABELS[r["group"]]), r["monthly_avg_cents"], EXPENSE_COLORS[r["group"]]) for r in breakdown]
        source, divisor = "breakdown", 1
    else:
        monthly = uw.get("monthly") or []
        keys = ["revenue", *(k for k, _, _ in EXPENSES)]
        if not monthly or not all(isinstance(m, Mapping) and all(type(m.get(k + "_cents")) is int for k in keys)
                                  for m in monthly):
            return None
        # Preserve integer totals and their common denominator, even for a fractional-cent monthly average.
        parts = [(_(label), sum(m[k + "_cents"] for m in monthly), color) for k, label, color in EXPENSES]
        revenue, source, divisor = sum(m["revenue_cents"] for m in monthly), "monthly", len(monthly)
    leftover = revenue - sum(v for _, v, _ in parts)
    segments = [*parts, (_(LEFTOVER[1]), max(leftover, 0), LEFTOVER[2])]
    donut = charts.donut(segments)
    for arc in donut["arcs"]:
        arc["text"] = display_usd(arc["value"], divisor=divisor)
    donut["total_text"] = display_usd(donut["total"], divisor=divisor)
    return {
        "donut": donut, "source": source, "divisor": divisor, "leftover": leftover,
        "overspend_text": display_usd(-leftover, divisor=divisor) if leftover < 0 else None,
        "legend": [(arc["label"], arc["color"], arc["text"]) for arc in donut["arcs"]],
    }


def claim_check(claim: Mapping[str, Any], found_transactions: set[str]) -> dict[str, Any]:
    metrics, transactions = claim.get("evidence") or (), claim.get("txn_ids") or ()
    missing = [m for m, value in metrics if value is None]
    missing.extend(t for t in transactions if t not in found_transactions)
    return {"ok": bool(metrics or transactions) and not missing, "missing": missing}


def _strengths_risks(signals: Sequence[Mapping[str, Any]], policy: Mapping[str, Any],
                     flags: Sequence[str]) -> tuple[list[str], list[str]]:
    strengths = [s["text"] for s in signals if s["strong"]]
    risks = [f"{s['label']}: {s['text']}" for s in signals if s["state"] in ("knockout", "refer", "watch")]
    covered = {s["field"] for s in signals if s["state"] in ("knockout", "refer", "watch")}
    for r in policy.get("reason_codes") or []:
        if r.get("field") not in covered:
            risks.append(f"{r.get('code')} {r.get('message')}")
    risks.extend(i18n.label(FLAG_LABELS, f) for f in dict.fromkeys(flags))
    return strengths, risks


def _signals(doc: Mapping[str, Any], features: Mapping[str, Any],
             rules: Mapping[str, tuple[str, float]]) -> list[dict]:
    if not features:
        return []
    assembly = doc.get("assembly") or {}
    tax = (assembly.get("sources") or {}).get("tax") or {}
    scopes = (doc.get("consent") or {}).get("scopes")
    if (tax.get("fetched") is False or tax.get("consented") is False or tax.get("records") == 0
            or "tax" in (assembly.get("missing_sources") or ()) or (scopes is not None and "tax" not in scopes)):
        features = {**features, "tax_bank_match_ratio": None}
    return [_signal(*s, features, rules) for s in SIGNALS
            if s[0] not in OPTIONAL_SIGNALS or charts.is_num(features.get(s[0]))]


def assessment_panels(view: Mapping[str, Any]) -> dict[str, Any]:
    doc = view["doc"]
    uw = doc.get("underwriting") or {}
    features = view.get("features") or uw.get("features") or {}
    policy = view.get("policy") or {}
    monthly = [m for m in uw.get("monthly") or [] if isinstance(m, Mapping)]
    signals = _signals(doc, features, signal_rules(policy.get("rules_version")))
    flags = [*(doc.get("flags") or ()), *(uw.get("flags") or ())]
    strengths, risks = _strengths_risks(signals, policy, flags)
    trace = ((policy_for_view(view) or {}).get("trace") or {}).get("limit")
    limit = _limit(trace, policy) if trace else None
    found_transactions = {t["txn_id"] for t in view.get("transactions") or ()}
    return {
        "summary": _summary(view, doc),
        "officer": _officer(doc),
        "signals": signals,
        "capacity": _capacity(monthly, (uw.get("signals") or {}).get("new_installment_cents")),
        "limit": limit,
        "limit_note": _("The limit calculation could not be verified against the stored decision.") if policy and not limit else None,
        "expenses": _usd_expenses(uw, features),
        "claims": [claim_check(c, found_transactions) for c in view.get("claims") or ()],
        "strengths": strengths,
        "risks": risks,
    }
