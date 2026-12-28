"""화면 집계(순수 함수, P7·P9): 홈 KPI·분포, 신청 7단계 진행, 사후 모니터링 요약, 운영 지표 게이지·패널.

저장된 값만 쓴다. 홈 KPI는 모든 신청(테스트 포함)의 상태·권고로 계산하고, 홈 목록은 따로 최신 건만 읽는다.
"""

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from agents.features import EXPENSE_GROUPS
from agents.monitoring import WEEKS
from console import charts, i18n
from console.i18n import _
from console.monitoring import CONTACT_STATUS_LABELS, PROPOSAL_LABELS, SEVERITY_LABELS, TRIGGER_LABELS
from console.ops import segment_value
from console.statuses import FLAG_LABELS, STATUS_LABELS, TERMINAL, status_labels_for
from console.watch_chart import watch_chart
from opsmetrics.labels import STEP_LABELS
from shared.contracts import MKT_FEATURES
from shared.sellers import USD_CHANNEL_NAMES, USD_PAYOUT_BUSINESS_DAYS

AWAITING = frozenset({"awaiting_officer", "escalated"})
APPROVED = frozenset({"approved", "conditionally_approved"})
DECIDED = APPROVED | {"declined"}
CLOSED = frozenset({"withdrawn", "closed_no_decision", "failed"})
GROUPS = (
    ("approved", "Approved / conditional", "green"),
    ("awaiting", "Awaiting officer", "amber"),
    ("declined", "Declined", "red"),
    ("closed", "Other closed", "neutral"),
    ("progress", "In progress", "blue"),
)
RECOMMENDATIONS = (
    ("approve", "Recommend full approval", "green"),
    ("refer", "Defer judgment", "purple"),
    ("decline", "Do not recommend full approval", "red"),
    ("legacy", "Historical opinion", "neutral"),
    ("none", "No opinion", "neutral"),
)
RECOMMENDATION_LABELS = {key: label for key, label, _color in RECOMMENDATIONS}
POLICY_DECISIONS = {"eligible": ("Eligible", "green"), "refer": ("Refer to officer", "amber"), "ineligible": ("Ineligible", "red")}
MARKET_PENALTY_LABELS = {"suspension": "Suspension", "warning": "Warning"}
OFFICER_DECISIONS = {"approve": ("Approved", "green"), "decline": ("Declined", "red")}
FUNNEL_NONE = {"policy": "No decision", "recommendation": "No opinion", "officer": "Undecided"}
MODEL_COLORS = ("blue", "purple", "teal", "orange", "pink")
KST_OFFSET = timezone(timedelta(hours=9))
STEPS = (
    ("received", "Received"),
    ("consent", "Consent given"),
    ("data", "Data collection"),
    ("underwrite", "Underwriting metrics"),
    ("assess", "Agent assessment"),
    ("officer", "Awaiting officer"),
    ("decision", "Decision"),
)
STEP_OF = {
    "received": 0,
    "consent_granted": 1,
    "data_assembled": 2,
    "data_incomplete": 2,
    "underwritten": 3,
    "assessed": 4,
    "awaiting_officer": 5,
    "escalated": 5,
    "approved": 6,
    "conditionally_approved": 6,
    "declined": 6,
}
STEP_NOTES = {"data_incomplete": "Insufficient data", "escalated": "SLA breached"}
EXPENSES = (("operating_out", "Operating costs", "amber"), ("debt_service", "Repayments", "red"), ("owner_draw", "Owner draw", "purple"))
# 지출 세부 그룹 색. 월별 현금흐름의 매출(파랑)·순현금흐름(초록)과 겹치지 않게 거래처·물류는 짙은 회색이다.
EXPENSE_COLORS = {
    "supplier": "neutral", "rent": "purple", "payroll": "amber", "tax_insurance": "teal", "other_operating": "orange",
    "debt_service": "red", "owner_draw": "pink", "unclassified": "grey",
}
NET_LABEL = "Net cash flow (revenue − spending)"
RESTRUCTURE_NOTES = {"pending_officer": "Awaiting officer", "approved": "Approved", "declined": "Declined"}
REPLAY_WEEKS = WEEKS
LOAN_CHART = {"width": 960, "height": 300}  # 26주 막대와 버퍼 선이 같은 칸을 쓰도록 크기를 맞춘다.
FORECAST_CHART = {"width": 960, "height": 260}
SHORT_OF_EXPECTED = 0.85  # 한 주 단위 주의 색. 탐지(inflow_drop)는 3주 합 0.75로 더 넓게 본다


def _dt(iso: Any) -> datetime | None:
    if not isinstance(iso, str):
        return None
    try:
        return datetime.fromisoformat(iso)
    except ValueError:
        return None


def clock(iso: Any) -> str:
    d = _dt(iso)
    if d and d.tzinfo:
        d = d.astimezone(KST_OFFSET)
    return d.strftime("%H:%M:%S") if d else ""


def elapsed_text(seconds: int | None) -> str:
    if seconds is None:
        return ""
    if seconds < 60:
        return _("+%(s)ss", s=seconds)
    if seconds < 3600:
        return _("+%(m)sm %(s)ss", m=seconds // 60, s=seconds % 60)
    return _("+%(h)sh %(m)sm", h=seconds // 3600, m=seconds % 3600 // 60)


def _int(v: Any) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _step(key: str, label: str, state: str, note: str = "") -> dict[str, Any]:
    return {"key": key, "label": label, "state": state, "at": None, "time": "", "elapsed": "", "elapsed_s": None,
            "note": note}


def _group(status: Any) -> str:
    if status in APPROVED:
        return "approved"
    if status in AWAITING:
        return "awaiting"
    if status == "declined":
        return "declined"
    if status in TERMINAL:
        return "closed"
    return "progress"


def home_summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    counts = dict.fromkeys((k for k, _label, _color in GROUPS), 0)
    recs = dict.fromkeys((k for k, _label, _color in RECOMMENDATIONS), 0)
    escalated = 0
    for r in rows:
        counts[_group(r.get("status"))] += 1
        escalated += r.get("status") == "escalated"
        rec = r.get("recommendation")
        recs[rec if rec in recs else "none"] += 1
    decided = counts["approved"] + counts["declined"]
    groups = [(_(label), color, counts[k]) for k, label, color in GROUPS]
    recommendations = [(_(label), recs[k], color) for k, label, color in RECOMMENDATIONS]
    return {
        "total": len(rows),
        "awaiting": counts["awaiting"],
        "escalated": escalated,
        "in_progress": counts["progress"],
        "approved": counts["approved"],
        "declined": counts["declined"],
        "approval_rate": counts["approved"] / decided if decided else None,
        "groups": groups,
        "donut": charts.donut([(label, n, color) for label, color, n in groups]),
        "recommendations": recommendations,
    }


def journey_steps(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    """7단계 진행. 단계마다 처음 도달한 시각과 직전 시각이 있는 단계로부터 걸린 초."""
    status = doc.get("status")
    timeline = [t for t in doc.get("timeline") or [] if isinstance(t, Mapping)]
    if status and all(t.get("status") != status for t in timeline):
        timeline.append({"status": status, "at": None})
    first_at: dict[int, Any] = {}
    notes: dict[int, str] = {}
    last, closed_at = -1, None
    for t in timeline:
        s = t.get("status")
        if s in CLOSED:
            closed_at = closed_at or t.get("at")
            continue
        i = STEP_OF.get(s)
        if i is None:
            continue
        first_at.setdefault(i, t.get("at"))
        last = max(last, i)
        if s in STEP_NOTES:
            notes[i] = _(STEP_NOTES[s])
    fail_at = min(last + 1, len(STEPS) - 1) if status in CLOSED else None
    finished = status in DECIDED or fail_at is not None
    steps, prev = [], None
    for i, (key, label) in enumerate(STEPS):
        at = first_at.get(i)
        label = _(label)
        if fail_at is not None and i == fail_at:
            state, label, at = "failed", i18n.label(status_labels_for(doc.get("withdrawal")), status), closed_at
        elif fail_at is not None and i > fail_at:
            state = "todo"
        elif i < last or (i == last and finished):
            state = "done"
        elif i == last:
            state = "current"
        else:
            state = "todo"
        if i == len(STEPS) - 1 and status in DECIDED:
            label = i18n.label(STATUS_LABELS, status)
        note = notes.get(i, "")
        if note and state in ("done", "current"):
            state = "warn"
        elapsed = None
        a, b = _dt(at), _dt(prev)
        if a and b:
            try:
                elapsed = int((a - b).total_seconds())
            except TypeError:
                elapsed = None
            if elapsed is not None and elapsed < 0:
                elapsed = None
        if a:
            prev = at
        steps.append({"key": key, "label": label, "state": state, "at": at, "time": clock(at),
                      "elapsed": elapsed_text(elapsed), "elapsed_s": elapsed, "note": note})
    return steps


def gateway_blocks(doc: Mapping[str, Any]) -> list[str]:
    """AI 게이트웨이 콘텐츠 차단이 있었던 단계 이름(처음 나온 순서, 중복 없음)."""
    labels: list[str] = []
    for step in doc.get("steps") or []:
        if any(u.get("gateway") == "content_blocked" for u in step.get("usage") or [] if isinstance(u, Mapping)):
            label = i18n.label(STEP_LABELS, step.get("step"), str(step.get("step")))
            if label not in labels:
                labels.append(label)
    return labels


RECONCILIATION_WARN = 0.90
TOP_SHARE_WARN = 0.80
# "지표 읽는 법" 접기 패널 문구. (제목, 설명) 순서는 카드에 보이는 순서와 다르다(스펙 §4.5 스케치).
SETTLEMENT_GUIDE: tuple[tuple[str, str], ...] = (
    ("Settlement deposits to account", "Share of settlement-ledger payouts whose exact amount reached this account within 3 business days of the payout date. A low value means revenue is not arriving in this account (policy ≥ 90%, R108)."),
    ("Monthly deduction rate", "Share of the month's total settlements the platforms kept (fees + ad-spend offsets). Rising bars mean shrinking margins."),
    ("Days to cash", "Standard settlement cycle per platform, weighted by revenue share. An estimate, not actual per-payout delays."),
    ("Estimated early settlement", "Number of settlements that never reached the account but match an advance-like deposit by amount and timing. A clue for checking whether settlement receivables were assigned."),
    ("Channel concentration (HHI)", "Sum of squared revenue shares per platform. Closer to 1 means revenue is concentrated in one channel. For reference only; there is no policy threshold. The policy threshold (≤ 80%, R107) applies to the largest channel share KPI."),
)


def _unmatched_cause(u: Mapping[str, Any]) -> str:
    if "advance" not in u:
        return "—"
    advance = u["advance"]
    if not isinstance(advance, Mapping):
        return _("Cause unknown — check for delays, another account, or offsets")
    lead, amount, net = advance.get("lead_days"), advance.get("amount_cents"), u.get("net_cents")
    if not (charts.is_num(lead) and charts.is_num(amount) and charts.is_num(net) and net):
        return _("Cause unknown — check for delays, another account, or offsets")
    return _("Estimated advance (%(lead)s days early, %(pct)s%% of settlement)", lead=lead, pct=round(amount / net * 100))


def _settlement_cycle(platform: str) -> str:
    days = USD_PAYOUT_BUSINESS_DAYS.get(platform)
    return _("%(n)s business days after the order date", n=days) if days is not None else "—"


def _platform(code: str | None) -> str:
    if code == "own_store":  # 2026-12-01 eBay·Qoo10 도입 전에 저장된 문서
        return _("Own store (legacy)")
    return USD_CHANNEL_NAMES.get(code, code or "—")


def settlement_card(pg: Mapping[str, Any] | None) -> dict[str, Any]:
    """정산 원장 대사 카드. 옛 문서(pg_ledger 없음)·자료 없음은 available=False."""
    if not isinstance(pg, Mapping) or not pg.get("available"):
        return {"available": False}
    recon, share, trend = pg.get("pg_reconciliation_ratio"), pg.get("pg_top_platform_share"), pg.get("pg_take_rate_trend_pp")
    cash_days, advance_n, advance_share = (pg.get("pg_cash_conversion_days"), pg.get("pg_advance_suspected_count"),
                                           pg.get("pg_advance_share"))
    pct = lambda v: f"{round(v * 100)}%" if charts.is_num(v) else "—"  # noqa: E731
    advance_sub = (_("Advance payments matched to unpaid settlements") if not charts.is_num(advance_share)
                   else _("%(pct)s%% of the unpaid amount", pct=round(advance_share * 100)))
    kpis = [
        {"label": _("Settlement deposits to account"), "value": _rate_text(recon), "sub": _("Policy ≥ 90%"),
         "tone": "red" if charts.is_num(recon) and recon < RECONCILIATION_WARN else "green"},
        {"label": _("Largest channel share"), "value": pct(share), "sub": _("Policy ≤ 80%"),
         "tone": "amber" if charts.is_num(share) and share > TOP_SHARE_WARN else "blue"},
        {"label": _("Days to cash"), "value": _("%(n)s days", n=f"{cash_days:.1f}") if charts.is_num(cash_days) else "—",
         "sub": _("Estimated from standard settlement cycles"), "tone": "blue" if charts.is_num(cash_days) else "neutral"},
        {"label": _("Deduction rate change (6 months)"), "value": f"{trend:+.1f}%p" if charts.is_num(trend) else "—",
         "sub": _("Fees + ad-spend offset"), "tone": "amber" if charts.is_num(trend) and trend >= 1.0 else "blue"},
        {"label": _("Estimated early settlement"), "value": _("%(n)s", n=advance_n) if charts.is_num(advance_n) else "—",
         "sub": advance_sub if charts.is_num(advance_n) else "",
         "tone": ("red" if advance_n >= 1 else "green") if charts.is_num(advance_n) else "neutral"},
    ]
    platforms_list = [p for p in pg.get("platforms") or () if isinstance(p, Mapping)]
    platforms = charts.hbars([(_platform(p.get("platform")), round(p["share"] * 100, 1), "blue")
                              for p in platforms_list if charts.is_num(p.get("share"))],
                             width=320, label_w=88)
    cycles = [{"platform": _platform(p.get("platform")), "cycle": _settlement_cycle(p.get("platform", "")),
               "lag_days": p.get("lag_days")} for p in platforms_list]
    monthly = [m for m in pg.get("monthly_take_rate") or () if isinstance(m, Mapping) and isinstance(m.get("month"), str)]
    split = bool(monthly) and all(charts.is_num(m.get("fee_rate")) and charts.is_num(m.get("offset_rate"))
                                  for m in monthly)
    if split:
        groups = []
        fee, offset = _("Fees"), _("Ad-spend offset")
        for m in monthly:
            fee_pct, offset_pct = round(m["fee_rate"] * 100, 2), round(m["offset_rate"] * 100, 2)
            month = m["month"][2:]
            groups.append((month, [[(fee, fee_pct, "purple", f"{month} {fee} {fee_pct}%"),
                                    (offset, offset_pct, "orange", f"{month} {offset} {offset_pct}%")]]))
        take = charts.columns(groups, width=320, height=200, tick_fmt=lambda v: f"{v:.1f}%")
        take_rate_legend = [(fee, "purple"), (offset, "orange")]
    else:
        take = charts.hbars([(m["month"][2:], round(m["rate"] * 100, 2), "purple")
                             for m in monthly if charts.is_num(m.get("rate"))],
                            width=320, label_w=56)
        take_rate_legend = []
    unmatched = [{**u, "cause": _unmatched_cause(u)} for u in pg.get("unmatched") or ()]
    period = pg.get("period") or {}
    unmatched_count = pg.get("unmatched_count")
    settlement_count = pg.get("settlement_count")
    return {"available": True, "kpis": kpis, "guide": [(_(title), _(text)) for title, text in SETTLEMENT_GUIDE],
            "platforms": platforms, "cycles": cycles,
            "take_rate_kind": "split" if split else "single", "take_rate": take, "take_rate_legend": take_rate_legend,
            "unmatched": unmatched, "unmatched_count": unmatched_count, "settlement_count": settlement_count,
            "unmatched_heading": _("Settlements not deposited to the account: %(n)s (latest 10)",
                                   n=_count_text(unmatched_count)),
            "note": _("%(start)s – %(end)s: %(n)s settlements", start=period.get("from", ""), end=period.get("to", ""),
                      n=_count_text(settlement_count))}


def _rate_text(v: Any) -> str:
    return f"{v * 100:.1f}%" if charts.is_num(v) else "—"


def _count_text(v: Any) -> str:
    return f"{v:,}" if charts.is_num(v) else "—"


def _sum_amounts(values: Sequence[Any]) -> int | None:
    return sum(values) if values and all(type(v) is int for v in values) else None


def marketplace_card(summary: Any) -> dict[str, Any]:
    """마켓 셀러 탭 카드. 옛 문서(marketplace 없음)·자료 없음은 available=False."""
    if not isinstance(summary, Mapping) or not summary.get("available"):
        return {"available": False}
    pending_key = "pending_settlement_cents"
    net_key = f"mkt_{pending_key}"
    feature_keys = (*MKT_FEATURES[:-1], net_key)
    rows = [p for p in summary.get("platforms") or () if isinstance(p, Mapping)]
    gross_total = _sum_amounts([p.get("gross_90d_cents") for p in rows])

    def _avg_order(p: Mapping[str, Any]) -> int | None:
        gross, orders = p.get("gross_90d_cents"), p.get("orders_90d")
        return gross // orders if type(gross) is int and type(orders) is int and orders > 0 else None

    def _payout(code: Any) -> str:
        days = USD_PAYOUT_BUSINESS_DAYS.get(code)
        return _("D+%(n)s business days", n=days) if days is not None else "—"

    platforms = [{
        "platform": _platform(p.get("platform")), "opened_on": p.get("opened_on") or "—",
        "gross": p.get("gross_90d_cents"),
        "share": (_rate_text(p["gross_90d_cents"] / gross_total)
                  if gross_total and type(p.get("gross_90d_cents")) is int else "—"),
        "orders_90d": _count_text(p.get("orders_90d")), "avg_order": _avg_order(p),
        "rating": str(p["rating"]) if charts.is_num(p.get("rating")) else "—",
        "review_count": _count_text(p.get("review_count")),
        "return_rate": _rate_text(p.get("return_rate_90d")), "cancel_rate": _rate_text(p.get("cancel_rate_90d")),
        "late_rate": _rate_text(p.get("late_shipment_rate_90d")), "payout": _payout(p.get("platform")),
        "pending": p.get(pending_key), "assigned": p.get("assigned_pending_cents"),
    } for p in rows]
    penalty_records = summary.get("penalties")
    penalties = [{"platform": _platform(p.get("platform")), "occurred_on": p.get("occurred_on"),
                  "kind": i18n.label(MARKET_PENALTY_LABELS, p.get("kind"))}
                 for p in penalty_records if isinstance(p, Mapping)] if isinstance(penalty_records, (list, tuple)) else None
    return {"available": True, "as_of": summary.get("as_of"), "platforms": platforms, "penalties": penalties,
            "features": {k: summary.get(k) for k in feature_keys},
            "pending": {"total": _sum_amounts([p["pending"] for p in platforms]),
                        "assigned": _sum_amounts([p["assigned"] for p in platforms]),
                        "net": summary.get(net_key)}}


def detail_summary(view: Mapping[str, Any]) -> dict[str, Any]:
    doc = view["doc"]
    suffix = "_cents"
    money = display_usd
    tick_fmt = usd_tick
    uw = doc.get("underwriting") or {}
    monthly = [m for m in uw.get("monthly") or [] if isinstance(m, Mapping)]
    # 세부 그룹(expense_monthly)은 2026-11-08 이후 심사분에만 있다. 한 달이라도 없으면 3구분으로 그린다.
    by_month = {r.get("month"): r for r in uw.get("expense_monthly") or [] if isinstance(r, Mapping)}
    detailed = bool(monthly) and all(m.get("month") in by_month for m in monthly)
    spec = ([(g, _(label), EXPENSE_COLORS[g]) for g, label in EXPENSE_GROUPS] if detailed
            else [(k, _(label), color) for k, label, color in EXPENSES])
    groups, net = [], []
    revenue_label = _("Revenue")
    for m in monthly:
        month = str(m.get("month") or "")
        src = by_month[m.get("month")] if detailed else m
        rev = m.get("revenue" + suffix)
        revenue = [("revenue", rev, "blue", f"{month} {revenue_label} {money(rev)}")]
        expenses = []
        for k, label, color in spec:
            amount = src.get(k + suffix)
            expenses.append((k, amount, color, f"{month} {label} {money(amount)}"))
        groups.append((month[2:] if len(month) == 7 else month, [revenue, expenses]))
        total = _sum_amounts([v for _k, v, _c, _t in expenses])
        net.append(rev - total if charts.is_num(rev) and total is not None else None)
    monthly_chart = charts.columns(groups, tick_fmt=tick_fmt) if groups else None
    markers = []
    for r in (view.get("policy") or {}).get("reason_codes") or []:
        bar = charts.marker_bar(r.get("observed"), r.get("threshold"))
        if bar:
            markers.append({"code": r.get("code"), "field": r.get("field"), "observed": r.get("observed"),
                            "threshold": r.get("threshold"), "bar": bar})
    assessment = view.get("assessment") or {}
    counterfactuals = []
    for cf in assessment.get("counterfactuals") or []:
        cur, tgt = cf.get("current"), cf.get("target")
        comparable = charts.is_num(cur) and charts.is_num(tgt) and cur >= 0 and tgt >= 0
        bar = charts.hbars([(_("Current"), cur, "neutral"), (_("Target"), tgt, "blue")], width=300, label_w=48)
        counterfactuals.append({**cf, "bar": bar if comparable else None})
    review = None
    if assessment.get("review"):
        rv = assessment["review"]
        rounds = rv.get("rounds")
        review = [
            _step("analyst", _("Analyst agent"), "done", (assessment.get("models") or {}).get("analyst") or ""),
            _step("reviewer", _("Review agent"), "done" if rv.get("passed") else "failed",
                  _("%(n)s×", n=rounds) if rounds is not None else ""),
        ]
    return {
        "steps": journey_steps(doc),
        "monthly": monthly_chart,
        "monthly_net": charts.line(net, vmax=monthly_chart["vmax"], tick_fmt=tick_fmt) if monthly_chart else None,
        "monthly_legend": ([(_("Revenue"), "blue")] + [(label, color) for _k, label, color in spec]
                           + [(_(NET_LABEL), "green")]),
        "markers": markers,
        "counterfactuals": counterfactuals,
        "review": review,
        "gateway_blocks": gateway_blocks(doc),
        "settlement": settlement_card(uw.get("pg_ledger")),
        "marketplace": marketplace_card(uw.get("marketplace")),
    }


def loans_summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    statuses = [r.get("monitoring_status") for r in rows]
    return {
        "total": len(rows),
        "replaying": statuses.count("replaying"),
        "completed": statuses.count("completed"),
        "not_started": statuses.count(None),
        "alerts": sum(_int(r.get("alerts")) for r in rows),
    }


def alert_followups(cases: Sequence[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """미납 추심 건을 그 건이 근거로 본 최근 경보(recent_alert)에 묶는다. 경보 카드에 그 경보로 나간 연락을 보인다."""
    links: dict[str, list[dict[str, Any]]] = {}
    for c in cases:
        alert_id = (c.get("recent_alert") or {}).get("alert_id")
        if not alert_id:
            continue
        collections = c.get("collections") or {}
        proposal = c.get("proposal") or {}
        # 2026-11-11부터 추심 연락은 심사역이 승인·수정한 제안의 발송(proposal.contact) 한 건이다.
        sent = [*(collections.get("contacts") or ()), *([proposal["contact"]] if proposal.get("contact") else [])]
        links.setdefault(alert_id, []).append({
            "case_id": c.get("case_id"),
            "no": (c.get("installment") or {}).get("no"),
            "decision": collections.get("decision"),
            "proposal": proposal.get("status"),
            "restructure": (c.get("restructure") or {}).get("status"),
            "contacts": [{k: x.get(k) for k in ("at", "script_id", "status")} for x in sent],
        })
    return links


def _restructure_note(status: str | None) -> str:
    return _(RESTRUCTURE_NOTES[status]) if status in RESTRUCTURE_NOTES else status or ""


def _proposal_step(status: str | None) -> dict[str, Any]:
    return _step("proposal", _("Officer approval"), "current" if status == "pending_officer" else "done",
                 i18n.label(PROPOSAL_LABELS, status, status or ""))


def _restructure_step(status: str | None) -> dict[str, Any]:
    return _step("restructure", _("Restructuring decision"), "current" if status == "pending_officer" else "done",
                 _restructure_note(status))


def alert_steps(alert: Mapping[str, Any], followups: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    collections = alert.get("collections") or {}
    head = [
        _step("detect", _("Detected"), "done", _("Week %(n)s", n=alert.get("week"))),
        _step("investigate", _("Early-warning investigation"), "done", i18n.label(SEVERITY_LABELS, alert.get("severity"), "")),
    ]
    if not collections and not alert.get("restructure"):
        # 높음 경보는 단계 자동 안내(잔고 부족 예상 알림·상환 플랜 제안)를 보낼 수 있다. 그 밖의 차주 연락은
        # 상환 원장의 미납 추심 건이 맡고(제안 → 심사역 승인), 그 건이 이 경보를 근거로 보면 잇는다.
        auto = alert.get("auto_contacts") or ()
        if auto:
            notes = " · ".join(_("Stage %(stage)s %(status)s", stage=a["stage"],
                                 status=i18n.label(CONTACT_STATUS_LABELS, a["status"])) for a in auto)
            head.append(_step("escalation", _("Automatic stage notice"), "done", notes))
        if not followups:
            return [*head, _step("review", _("Officer review"), "done", _("No missed-payment collections") if auto else _("No contact"))]
        f = followups[-1]
        scripts = ", ".join(x["script_id"] for x in f["contacts"] if x.get("script_id"))
        steps = [*head, _step("followup", _("Missed-payment collections contact"), "done" if f["decision"] else "current",
                              _("Installment %(n)s", n=f["no"]) + (f" · {scripts}" if scripts else ""))]
        if f.get("proposal"):
            steps.append(_proposal_step(f["proposal"]))
        if f["restructure"]:
            steps.append(_restructure_step(f["restructure"]))
        return steps
    steps = [*head, _step("collections", _("Collections agent"), "done" if collections else "current",
                          collections.get("decision") or "")]
    restructure = alert.get("restructure")
    if restructure:
        steps.append(_restructure_step(restructure.get("status")))
    return steps


def case_steps(case: Mapping[str, Any]) -> list[dict[str, Any]]:
    inst = case.get("installment") or {}
    collections = case.get("collections") or {}
    steps = [
        _step("missed", _("Missed"), "done", _("Installment %(n)s %(due)s", n=inst.get("no"), due=inst.get("due_on"))),
        _step("collections", _("Collections agent"), "done" if collections else "current",
              collections.get("decision") or ""),
    ]
    proposal = case.get("proposal")
    if proposal:
        steps.append(_proposal_step(proposal.get("status")))
    restructure = case.get("restructure")
    if restructure:
        steps.append(_restructure_step(restructure.get("status")))
    return steps


def _repayment(loan: Mapping[str, Any]) -> dict[str, int] | None:
    schedule = (loan.get("repayment") or {}).get("schedule")
    if not schedule:
        return None
    statuses = [s.get("status") for s in schedule]
    return {"paid": statuses.count("paid"), "total": len(statuses), "missed": statuses.count("missed")}


def loan_summary(view: Mapping[str, Any]) -> dict[str, Any]:
    loan, mon, weeks, alerts = view["loan"], view["monitoring"] or {}, view["weeks"], view["alerts"]
    journal = view.get("journal")
    usd = loan.get("currency") == "USD"
    suffix = "_cents"
    money = usd_tick
    baseline = loan.get("baseline") or {}
    processed = _int(mon.get("processed_week"))
    severity = dict.fromkeys(("high", "medium", "low"), 0)
    for a in alerts:
        if a.get("severity") in severity:
            severity[a["severity"]] += 1
    buffers = [(w.get("week"), (w.get("row") or {}).get("buffer_days")) for w in weeks]
    numeric = [(wk, b) for wk, b in buffers if charts.is_num(b)]
    min_week, min_buffer = min(numeric, key=lambda x: x[1]) if numeric else (None, None)
    followups = alert_followups(view.get("cases") or ())
    groups = []
    for w in weeks:
        r = w.get("row") or {}
        triggers = w.get("triggers") or []
        buffer = r.get("buffer_days")
        tip = _("Week %(week)s %(start)s–%(end)s · revenue %(revenue)s · buffer %(buffer)s days", week=w.get("week"),
                start=r.get("start", ""), end=r.get("end", ""), revenue=money(r.get("revenue" + suffix)),
                buffer=buffer if charts.is_num(buffer) else "-")
        if triggers:
            tip += " · " + ", ".join(i18n.label(TRIGGER_LABELS, t) for t in triggers)
        bar_color = "red" if triggers else "blue"
        groups.append((_("W%(n)s", n=w.get("week")), [[("revenue", r.get("revenue" + suffix), bar_color, tip)]]))
    base_rev = baseline.get("avg_weekly_revenue" + suffix)
    refs = [(_("Baseline weekly revenue"), base_rev, "neutral")] if charts.is_num(base_rev) else []
    chart = charts.columns(groups, refs=refs, tick_fmt=usd_tick, **LOAN_CHART) if groups else None
    markers = []
    if chart:
        for w, g in zip(weeks, chart["groups"], strict=True):
            if w.get("new_triggers"):
                names = ", ".join(i18n.label(TRIGGER_LABELS, t) for t in w["new_triggers"])
                markers.append({"x": g["cx"], "y": round(g["bars"][0]["top"] - 6, 2), "week": w.get("week"),
                                "tip": _("Week %(week)s new triggers: %(names)s", week=w.get("week"), names=names)})
    return {
        "processed": processed,
        "weeks_total": REPLAY_WEEKS,
        "progress_pct": round(min(max(processed / REPLAY_WEEKS, 0.0), 1.0) * 100, 1),
        "severity": severity,
        "alerts": len(alerts),
        "min_buffer": min_buffer,
        "min_buffer_week": min_week,
        "baseline_buffer": baseline.get("cash_buffer_days"),
        "chart": chart,
        "line": charts.line([b for _week, b in buffers], **LOAN_CHART) if numeric else None,
        "markers": markers,
        "legend": [(_("Revenue"), "blue"), (_("Trigger week"), "red"), (_("Baseline weekly revenue"), "neutral")] +
                  ([(_("Cash buffer (days, right axis)"), "purple")] if numeric else []),
        "alert_followups": followups,
        "alert_steps": {a.get("alert_id"): alert_steps(a, followups.get(a.get("alert_id"), ())) for a in alerts},
        "case_steps": {c.get("case_id"): case_steps(c) for c in view.get("cases") or ()},
        "repayment": _repayment(loan),
        **_expected_vs_actual(weeks),
        "forecast": _forecast(weeks),
        "watch_chart": watch_chart(weeks, journal["lines"], (loan.get("repayment") or {}).get("schedule") or [],
                                   total=REPLAY_WEEKS) if usd and journal else None,
    }


def display_usd(cents: int, *, divisor: int = 1) -> str:
    if type(cents) is not int:
        return "-"
    dollars = (abs(cents) + 50 * divisor) // (100 * divisor)
    return f"{'-' if cents < 0 and dollars else ''}${dollars}"


def usd_tick(value: Any) -> str:
    return display_usd(int(value)) if charts.is_num(value) else "-"


def _expected_vs_actual(weeks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """주차별 실제 입금 막대와 기대 입금 선(같은 축)."""
    rows = [w.get("row") or {} for w in weeks]
    suffix = "_cents"
    money = usd_tick
    expected = [r.get("expected_revenue" + suffix) for r in rows]
    if not any(charts.is_num(v) for v in expected):
        return {"expected_chart": None, "expected_line": None}
    groups = []
    for w, r, exp in zip(weeks, rows, expected, strict=True):
        rev = r.get("revenue" + suffix)
        short = charts.is_num(exp) and charts.is_num(rev) and rev < exp * SHORT_OF_EXPECTED
        tip = _("Week %(week)s actual %(actual)s · expected %(expected)s", week=w.get("week"), actual=money(rev),
                expected=money(exp))
        groups.append((_("W%(n)s", n=w.get("week")), [[("revenue", rev, "amber" if short else "blue", tip)]]))
    top = max([v for v in expected + [r.get("revenue" + suffix) for r in rows] if charts.is_num(v)], default=0)
    chart = charts.columns(groups, vmax=top or None, tick_fmt=usd_tick, **LOAN_CHART)
    return {"expected_chart": chart, "expected_line": charts.line(expected, vmax=chart["vmax"], **LOAN_CHART)}


def _forecast(weeks: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """가장 최근 주차의 4주 잔고 전망. 전망이 없는(정산 프로필이 없던) 대출은 None."""
    latest = next((w for w in reversed(weeks) if w.get("projection")), None)
    if latest is None:
        return None
    p, r = latest["projection"], latest.get("row") or {}
    path = p.get("path") or []
    suffix = "_cents"
    dated_balances = [(day[5:], d.get("balance" + suffix)) for d in path
                      if isinstance(day := d.get("date"), str) and day]
    return {
        "week": latest.get("week"),
        "start_balance": p.get("start_balance" + suffix),
        "min_balance": r.get("projected_min_balance" + suffix),
        "min_date": r.get("projected_min_date"),
        "shortfall_date": r.get("shortfall_date"),
        "shortfall_known": "shortfall_date" in r,
        "chart": charts.signed_line(dated_balances, tick_fmt=usd_tick, **FORECAST_CHART),
        "payments": [d for d in path if d.get("installment_cents")],
    }


def _pct_text(v: float) -> str:
    return f"{v:.0f}%"


def _funnel_parts(kind: str, counts: Mapping[str, int]) -> list[tuple[str, Any, str]]:
    labels = {"policy": POLICY_DECISIONS, "officer": OFFICER_DECISIONS,
              "recommendation": {k: (label, color) for k, label, color in RECOMMENDATIONS}}[kind]
    parts = []
    for key, n in counts.items():
        label, color = (FUNNEL_NONE[kind], "neutral") if key == "none" else labels.get(key, (key, "grey"))
        parts.append((_(label), n, color))
    return parts


def _seconds(ms: Any) -> float | None:
    return round(ms / 1000, 1) if charts.is_num(ms) else None


def _sec_text(v: float) -> str:
    return _("%(n)ss", n=f"{v:,.0f}" if v >= 10 else f"{v:,.1f}")


def _bucket_label(iso: str, index: int) -> str:
    d = _dt(iso)
    return d.astimezone(KST_OFFSET).strftime("%H:%M") if d and index % 6 == 0 else ""


def ops_insights(s: Mapping[str, Any], step_labels: Mapping[str, str]) -> dict[str, Any]:
    """P9 §8 운영 패널 기하: 결정 퍼널, 단계별 처리 시간, AI 비용, 사유 코드·플래그 빈도, 10분 처리량."""
    funnel = s.get("funnel") or {}
    funnel_rows = charts.stacked([(_(title), _funnel_parts(kind, funnel.get(kind) or {}))
                                  for kind, title in (("policy", "Policy decision"), ("recommendation", "Agent recommendation"),
                                                      ("officer", "Officer decision"))])
    lat_groups = []
    for step, r in (s.get("step_latency") or {}).items():
        name, p50, p95 = _(step_labels.get(step, step)), _seconds(r.get("p50_ms")), _seconds(r.get("p95_ms"))
        lat_groups.append((name, [[("p50", p50, "blue", _("%(name)s p50 %(sec)ss · %(n)s runs", name=name, sec=p50,
                                                          n=r.get("n")))],
                                  [("p95", p95, "purple", _("%(name)s p95 %(sec)ss · %(n)s runs", name=name, sec=p95,
                                                            n=r.get("n")))]]))
    cost = s.get("ai_cost") or {}
    priced = [(m, round(v["cost_usd"], 4)) for m, v in (cost.get("by_model") or {}).items()
              if charts.is_num(v.get("cost_usd"))]
    model_donut = charts.donut([(m, c, MODEL_COLORS[i % len(MODEL_COLORS)]) for i, (m, c) in enumerate(priced)])
    model_donut["total"] = round(model_donut["total"], 4)
    step_cost = charts.hbars([(_(step_labels.get(k, k)), round(v["cost_usd"], 4), "purple")
                              for k, v in (cost.get("by_step") or {}).items() if charts.is_num(v.get("cost_usd"))],
                             width=480, label_w=120)
    reasons = charts.hbars([(r["key"], r["count"], "amber" if r["key"].startswith("R1") else "red")
                            for r in s.get("reason_codes") or []], width=480, label_w=72)
    flags = charts.hbars([(i18n.label(FLAG_LABELS, f["key"]), f["count"], "orange") for f in s.get("flags") or []],
                         width=560, label_w=232)
    groups = []
    received, reached = _("Received"), _("Reached officer queue")
    for i, b in enumerate((s.get("throughput") or {}).get("buckets") or []):
        at = _bucket_label(b["start"], 0)
        groups.append((_bucket_label(b["start"], i),
                       [[(received, b["received"], "blue", _("%(at)s received: %(n)s", at=at, n=b["received"]))],
                        [(reached, b["reached"], "green",
                          _("%(at)s reached officer queue: %(n)s", at=at, n=b["reached"]))]]))
    throughput = charts.columns(groups, width=720, height=220) if groups else None
    return {
        "funnel": funnel_rows,
        "step_latency": charts.columns(lat_groups, width=640, height=220, tick_fmt=_sec_text) if lat_groups else None,
        "model_cost": model_donut,
        "model_colors": [(m, MODEL_COLORS[i % len(MODEL_COLORS)], f"${c:,.4f}") for i, (m, c) in enumerate(priced)],
        "step_cost": step_cost,
        "reasons": reasons,
        "flags": flags,
        "throughput": throughput,
    }


def ops_summary(s: Mapping[str, Any], step_labels: Mapping[str, str]) -> dict[str, Any]:
    lat = s.get("latency") or {}
    target = lat.get("target_min")
    # SLO1은 종결 신청 전체 기준 p95(미도달 실패=∞)로 본다. 옛 요약에는 없어 도달 건 p95로 대신한다.
    p95_all = lat.get("p95_all_min", lat.get("p95_min"))
    infinite = isinstance(p95_all, float) and math.isinf(p95_all)
    vmax = target * 2 if charts.is_num(target) else None
    latency = charts.gauge(vmax if infinite else p95_all, vmax)
    success_src = s.get("agent_success") or {}
    success = charts.gauge(success_src.get("rate"), 1.0)
    steps = charts.stacked([
        (_(step_labels.get(name, name)), [("ok", c.get("ok"), "green"), ("degraded", c.get("degraded"), "amber"),
                                          ("failed", c.get("failed"), "red")])
        for name, c in sorted((success_src.get("by_step") or {}).items())
    ])
    fairness = {}
    for axis, a in ((s.get("fairness") or {}).get("axes") or {}).items():
        values = a.get("values") or {}
        groups, sufficient = [], []
        for raw_value, r in values.items():
            value = segment_value(raw_value)
            rate = r.get("approve_rate")
            pct = rate * 100 if charts.is_num(rate) else None
            if pct is None:
                tip = _("%(value)s no recommendations", value=value)
            else:
                tip = _("%(value)s full-approval recommendation rate %(pct)s%% · %(n)s assessed", value=value, pct=f"{pct:.1f}",
                        n=r.get("assessed"))
                if r.get("insufficient"):
                    tip += " · " + _("Too few samples")
                else:
                    sufficient.append(pct)
            groups.append((value, [[("approve_rate", pct, "grey" if r.get("insufficient") else "blue", tip)]]))
        tone = "red" if a.get("alert") else "neutral"
        refs = [(_("Max"), max(sufficient), tone), (_("Min"), min(sufficient), tone)] if len(sufficient) >= 2 else []
        fairness[axis] = (charts.columns(groups, height=200, refs=refs, vmax=100, tick_fmt=_pct_text)
                          if groups else None)
    return {
        "latency": latency,
        "latency_p95": p95_all,
        "latency_infinite": infinite,
        "latency_tone": "neutral" if latency["frac"] is None else ("green" if lat.get("met") else "red"),
        "success": success,
        "success_tone": "neutral" if success["frac"] is None else ("green" if success_src.get("met") else "red"),
        "steps": steps,
        "fairness": fairness,
        **ops_insights(s, step_labels),
    }
