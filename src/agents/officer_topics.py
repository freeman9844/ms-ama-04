"""심사 도우미 제안 칩. 칩마다 서버가 가명 스냅샷에서 정해진 근거만 골라 바로 답한다(모델 호출 없음).

칩은 근거가 있을 때만 보인다. 문장은 스냅샷 값으로 서버가 만들며 금액 대안이나 결정을 제시하지 않는다.
"""

from collections.abc import Callable, Mapping
from typing import Any

from agents.officer_facts import evidence_menu
from shared.money import format_usd

TOPICS = ("policy", "limit", "capacity", "opinion", "checks", "market", "cash_only")

_DECISIONS = {"eligible": "Eligible", "refer": "Refer", "ineligible": "Ineligible"}
_MARKET = (
    ("mkt_tenure_months", "Marketplace tenure (months)", "n"),
    ("mkt_rating", "Marketplace rating", "n"),
    ("mkt_review_count", "Review count", "n"),
    ("mkt_return_rate_90d", "90-day return rate", "pct"),
    ("mkt_cancel_rate_90d", "90-day cancellation rate", "pct"),
    ("mkt_days_since_suspension", "Days since last suspension", "n"),
    ("mkt_pending_settlement_cents", "Pending settlement", "money"),
)
_SETTLEMENT = (
    ("pg_reconciliation_ratio", "Settlement reconciliation rate", "pct"),
    ("pg_top_platform_share", "Top platform share", "pct"),
    ("pg_take_rate_trend_pp", "Take-rate trend (pp)", "n"),
    ("pg_cash_conversion_days", "Cash conversion days", "n"),
    ("pg_offset_rate_trend_pp", "Offset-rate trend (pp)", "n"),
    ("pg_advance_share", "Advance-settlement share", "pct"),
    ("pg_advance_suspected_count", "Suspected advance settlements", "n"),
    ("unmatched_count", "Unmatched settlements", "n"),
)


def _num(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def scoped(snapshot: Mapping[str, Any]) -> Mapping[str, Any]:
    """검토를 통과한 현행 의견만 근거로 쓴다(과거 의견 표시는 유지)."""
    opinion = snapshot.get("agent_opinion") or {}
    if opinion.get("review_passed") is not True and opinion.get("state") != "legacy":
        return {**snapshot, "agent_opinion": None}
    return snapshot


class _Fmt:
    def amount(self, value: Any) -> str:
        return format_usd(value) if type(value) is int else "not recorded"

    def value(self, kind: str, value: Any) -> str:
        if kind == "money":
            return self.amount(value)
        if kind == "pct":
            return f"{round(value * 100, 1):g}%"
        return f"{value:g}"

    def decision(self, value: Any) -> str:
        return _DECISIONS.get(value, str(value))

    def reason(self, row: Mapping[str, Any]) -> str:
        text = f"{row.get('code')} {row.get('message') or ''}".strip()
        observed, threshold = row.get("observed"), row.get("threshold")
        if _num(observed) and _num(threshold):
            text += f" — observed {observed:g}, threshold {threshold:g}"
        return text


def _policy(s: Mapping[str, Any], f: _Fmt) -> list[str]:
    policy = s.get("policy")
    if not policy:
        return []
    lines = [f"Policy decision: {f.decision(policy.get('decision'))} "
             f"(rules {policy.get('rules_version')})"]
    codes = [r for r in policy.get("reason_codes") or () if isinstance(r, Mapping)]
    lines += [f.reason(r) for r in codes] or ["No policy rule was hit."]
    return lines


def _limit(s: Mapping[str, Any], f: _Fmt) -> list[str]:
    policy = s.get("policy")
    if not policy:
        return []
    lines = [f"Policy limit: {f.amount(policy.get('max_amount_cents'))}",
             f"Rate band: {policy.get('rate_band') or '-'}"]
    trace = policy.get("trace")
    if not isinstance(trace, Mapping):
        if policy.get("trace_note"):
            lines.append(str(policy["trace_note"]))
        return lines
    lim = trace.get("limit") or {}
    lines.append(f"Requested amount: {f.amount(lim.get('requested_amount_cents'))}")
    if _num(lim.get("inflow_multiplier")):
        lines.append(f"Inflow cap: {f.amount(lim.get('avg_monthly_inflow_cents'))} × "
                     f"{lim['inflow_multiplier']:g} = {f.amount(lim.get('inflow_cap_cents'))}")
    lines.append(f"Product range: {f.amount(lim.get('product_min_cents'))} – "
                 f"{f.amount(lim.get('product_max_cents'))}")
    if _num(lim.get("pending_settlement_ratio")) and _num(lim.get("settlement_cap_cents")) and lim["settlement_cap_cents"] > 0:
        lines.append(f"Pending-settlement cap: {f.amount(lim['settlement_cap_cents'])} "
                     f"(ratio {lim['pending_settlement_ratio']:g})")
    if _num(lim.get("substituted_cap_cents")):
        lines.append(f"Substituted cap: {f.amount(lim['substituted_cap_cents'])}")
    lines.append(f"Before rounding: {f.amount(lim.get('before_rounding_cents'))} "
                 f"(unit {f.amount(lim.get('unit_cents'))}) → {f.amount(lim.get('limit_cents'))}")
    band = trace.get("band") or {}
    bands = ", ".join(f"{b.get('band')} ≥ {b.get('min_dscr'):g}" for b in band.get("bands") or ()
                      if isinstance(b, Mapping) and _num(b.get("min_dscr")))
    if _num(band.get("dscr")):
        lines.append(f"DSCR {band['dscr']:g} → rate band {band.get('band') or '-'}"
                     + (f" ({bands})" if bands else ""))
    return lines


def _capacity(s: Mapping[str, Any], f: _Fmt, menu: Mapping[str, str]) -> list[str]:
    cf = s.get("cashflow") or {}
    capacity = cf.get("capacity") or {}
    short = capacity.get("short_months") or []
    if not short:
        return []
    lines = [menu[k] for k in (f"cashflow.capacity.short_months.{i}" for i in range(len(short))) if k in menu]
    rate = capacity.get("assumed_annual_rate")
    lines.append(f"New monthly installment: {f.amount(capacity.get('new_installment_cents'))}"
                 + (f" (assumed annual rate {rate * 100:g}%)" if _num(rate) else ""))
    if _num(capacity.get("months")):
        lines.append(f"Short months: {len(short)} of {capacity['months']}")
    dscr = (cf.get("features") or {}).get("dscr")
    if _num(dscr):
        lines.append(f"DSCR: {dscr:g}")
    return lines


def _opinion_items(group: str) -> Callable[[Mapping[str, Any], _Fmt, Mapping[str, str]], list[str]]:
    def lines(_s: Mapping[str, Any], _f: _Fmt, menu: Mapping[str, str]) -> list[str]:
        prefix = f"agent_opinion.{group}."
        items = [text for key, text in menu.items() if key.startswith(prefix)]
        if items and group == "claims":
            recommendation = (_s.get("agent_opinion") or {}).get("recommendation")
            label = {"approve": "Approve the full request", "refer": "Refer",
                     "decline": "Do not approve the full request"}.get(recommendation)
            if label:
                items.insert(0, f"Reviewed recommendation: {label}")
        return items
    return lines


def _market(s: Mapping[str, Any], f: _Fmt) -> list[str]:
    cf = s.get("cashflow") or {}
    features = cf.get("features") or {}
    settlement = cf.get("settlement") or {}
    source = settlement if settlement.get("available") is True else features
    lines = []
    for field, label, kind in _MARKET:
        value = features.get(field)
        if _num(value):
            lines.append(f"{label}: {f.value(kind, value)}")
    for field, label, kind in _SETTLEMENT:
        if _num(source.get(field)):
            lines.append(f"{label}: {f.value(kind, source[field])}")
    if not lines:
        return []
    trace = (s.get("policy") or {}).get("trace") or {}
    for check in trace.get("checks") or ():
        if (isinstance(check, Mapping) and check.get("result") == "hit"
                and str(check.get("field") or "").startswith(("mkt_", "pg_"))):
            lines.append(f"Rule hit: {f.reason(check)}")
    return lines


def _cash_only(s: Mapping[str, Any], f: _Fmt) -> list[str]:
    policy = s.get("policy") or {}
    cash = policy.get("cash_only")
    if not isinstance(cash, Mapping):
        return []
    without = ("Bank and tax data only" if cash.get("excludes") == "alt_data"
               else "Without marketplace data")
    lines = [f"Current decision: {f.decision(policy.get('decision'))}, "
             f"limit {f.amount(policy.get('max_amount_cents'))}",
             f"{without}: {f.decision(cash.get('decision'))}, limit {f.amount(cash.get('max_amount_cents'))}"]
    same = (cash.get("decision"), cash.get("max_amount_cents")) == (policy.get("decision"), policy.get("max_amount_cents"))
    lines.append("Both decisions and limits are the same." if same
                 else "The decisions or limits differ.")
    lines += [f"{without} · {f.reason(r)}" for r in cash.get("reason_codes") or () if isinstance(r, Mapping)]
    return lines


_BUILDERS: dict[str, Callable[..., list[str]]] = {
    "policy": _policy, "limit": _limit, "market": _market, "cash_only": _cash_only,
}
_MENU_BUILDERS: dict[str, Callable[..., list[str]]] = {
    "capacity": _capacity, "opinion": _opinion_items("claims"), "checks": _opinion_items("officer_checks"),
}


def topic_lines(snapshot: Mapping[str, Any], topic: str) -> list[str]:
    """칩 하나의 근거 줄. 근거가 없으면 빈 목록이다."""
    snapshot = scoped(snapshot)
    f = _Fmt()
    if topic in _BUILDERS:
        return _BUILDERS[topic](snapshot, f)
    if topic in _MENU_BUILDERS:
        return _MENU_BUILDERS[topic](snapshot, f, evidence_menu(snapshot))
    raise ValueError(f"unknown topic: {topic}")


def available_topics(snapshot: Mapping[str, Any]) -> list[str]:
    return [t for t in TOPICS if topic_lines(snapshot, t)]
