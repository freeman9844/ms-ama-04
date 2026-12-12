"""Early-Warning 조사 에이전트의 공용 부분(L4, 스펙 §3.3).

- 도구 목록(TOOLS), 조사 문맥(EwContext), 경보 검사(check_alert)와 조립(build_alert)을 둔다.
  단계형 조사 흐름과 지시문은 `agents/usd_early_warning.py`에 있다.
- raise_alert는 결정적 grounding 검사를 통과해야 받아들여지고(첫 번째 성공만 유효),
  실패하면 issues를 돌려줘 같은 실행 안에서 고치게 한다.
- 모델로 가는 모든 문자열은 가명처리한다.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pydantic import ValidationError

from agents.classify import Category
from agents import usd_language
from agents.agent_session import _fn
from shared.product_context import has_foreign_money, is_usd, require_product, validate_usd_evidence
from agents.ledger_monitor import CAUSE_FIELDS, CauseCandidate
from agents.monitoring import FORECAST_FIELDS, WEEK_FIELDS, week_window
from agents.runtime import ToolHandler
from shared.contracts import (
    EVIDENCE_ID_PATTERN,
    AlertCause,
    AlertSeverity,
    AlertSignal,
    EarlyWarningAlert,
    RecommendedAction,
    SignalKind,
    UsdTransaction,
    UsdProduct,
    UsdEarlyWarningAlert,
)

EW_AGENT = "early-warning-investigator"
# 인라인 재생은 26주 조사를 몇 분 안에 몰아 돌려 게이트웨이 토큰 한도(429)에 걸리기 쉽다. 지수 백오프로 최대 5번 다시 보낸다.
EW_THROTTLE_RETRIES = 5
MAX_TXNS = 20
MAX_SIGNALS = 6
CATEGORIES = [c.value for c in Category]
_EVIDENCE_ID = re.compile(EVIDENCE_ID_PATTERN)
# 트리거 → 폴백 경보 신호 종류.
_TRIGGER_KIND = {
    "inflow_drop": "inflow_drop",
    "buffer_drop": "buffer_drop",
    "volatility_spike": "volatility_spike",
    "new_debt": "loan_stacking",
    "projected_shortfall": "projected_shortfall",
    "sales_slump": "inflow_drop",
    "settlement_hold": "settlement_hold",
    "return_spike": "return_spike",
    "cost_surge": "cost_surge",
    "due_shortfall": "projected_shortfall",
    "basis_breach": "settlement_assigned",
}
_USD_TRIGGERS = {
    "inflow_drop": ("Settlement receipts are below expectations.", "Check recent orders and deposits."),
    "buffer_drop": ("The cash buffer has decreased.", "Check available funds before the next payment."),
    "volatility_spike": ("Recent receipts are unusually variable.", "Compare receipts with the settlement schedule."),
    "new_debt": ("New borrowing or high-cost debt payments were detected.", "Verify the new debt and its payment schedule."),
    "projected_shortfall": ("The projected cash balance falls below zero.", "Verify pending receipts and upcoming payments."),
    "sales_slump": ("Recent orders are below expectations.", "Compare orders with the recent sales history."),
    "settlement_hold": ("A settlement hold may delay receipts.", "Verify payout status with the platform."),
    "return_spike": ("Returns have increased relative to baseline.", "Check returns and deductions from settlements."),
    "cost_surge": ("Settlement deductions have increased.", "Review current costs and upcoming deductions."),
    "due_shortfall": ("Projected funds are below the scheduled payment.", "Check receipts expected before the due date."),
    "basis_breach": ("An approval basis from alternative data no longer holds.",
                     "Review the approval basis against recent settlements and orders."),
    "settlement_assigned": ("Platform payouts are no longer reaching this account, so the approval basis (fast settlement) no longer holds.",
                            "Ask whether payouts were sold to an early-payout lender."),
}
_CENT_FIELDS = frozenset("revenue expected_revenue operating_out debt_service high_cost_lender loan_proceeds "
                         "unclassified_in end_balance advance_in order_gross held returns deductions "
                         "settle_net projected_min_balance due_balance expected_orders unreconciled_payout mkt_gross mkt_pending".split())
_INVALID_ALERT = "Invalid English alert, cause or cited evidence"


def _usd_field(name):
    return name + "_cents" if name in _CENT_FIELDS else name


_SIGNAL_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": [k.value for k in SignalKind]},
        "text": {"type": "string"},
        "metric_ids": {"type": "array", "items": {"type": "string"}},
        "txn_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["kind", "text", "metric_ids", "txn_ids"],
    "additionalProperties": False,
}
# 도구 설명은 usd_language.native_spec이 영어 설명으로 바꾼다.
TOOLS: tuple[dict[str, Any], ...] = (
    _fn("get_weekly_series", "Read weekly metrics and forecasts up to the observation date.", {}),
    _fn("get_baseline", "Read baseline metrics, loan terms, triggers and possible causes.", {}),
    _fn("get_peer_cohort", "Read available peer metrics.", {}),
    _fn(
        "get_settlement_ledger",
        "Read settlement aggregates for the specified inclusive week range.",
        {
            "from_week": {"type": "integer"},
            "to_week": {"type": "integer"},
        },
    ),
    _fn(
        "query_transactions",
        "Read up to twenty masked transactions matching the category and period.",
        {
            "category": {"type": "string", "enum": CATEGORIES},
            "week": {"type": "integer"},
            "limit": {"type": "integer"},
        },
    ),
    _fn(
        "raise_alert",
        "Submit an evidence-backed alert. Only the first accepted alert is recorded.",
        {
            "severity": {"type": "string", "enum": [s.value for s in AlertSeverity]},
            "summary": {"type": "string"},
            "check_action": {"type": "string"},
            "recommended_action": {"type": "string", "enum": [a.value for a in RecommendedAction]},
            "signals": {"type": "array", "items": _SIGNAL_SCHEMA},
            "primary_cause": {"type": "string", "enum": [c.value for c in AlertCause] + [""]},
            "secondary_causes": {"type": "array", "items": {"type": "string", "enum": [c.value for c in AlertCause]}},
        },
    ),
)


@dataclass
class EwContext:
    alert_id: str
    loan_id: str
    week: int
    start: date
    industry: str
    triggers: Sequence[str]
    rows: Sequence[Mapping[str, Any]]
    baseline: Mapping[str, Any]
    transactions: Sequence[UsdTransaction]
    categories: Mapping[str, Category]
    mask: Callable[[str], str]
    terms: Mapping[str, Any]
    candidates: Sequence[CauseCandidate] = ()
    pg_weeks: Sequence[Mapping[str, Any]] | None = None
    # USD 단계형 감시: 이번 주 신호, 기본 단계, 사건 일지(최근 6줄), 사건 ID.
    signals: Sequence[Mapping[str, Any]] = ()
    base_stage: str | None = None
    journal: Sequence[Mapping[str, Any]] = ()
    incident_id: str | None = None
    catalog: dict[str, int | float | str] = field(init=False)
    by_id: dict[str, UsdTransaction] = field(init=False)
    product: UsdProduct = field(init=False)
    accepted: EarlyWarningAlert | None = field(default=None, init=False)
    rejected: list[list[str]] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        if not is_usd(self.terms) or not all(isinstance(t, UsdTransaction) for t in self.transactions):
            raise ValueError("Alert and transaction products differ")
        self.product = require_product(self.terms)
        if not isinstance(self.baseline, Mapping):
            raise ValueError("USD alerts require a cent-denominated baseline")
        validate_usd_evidence((self.rows, self.baseline, self.pg_weeks, self.terms))
        if any(k in _CENT_FIELDS or k == "released" for row in self.pg_weeks or () for k in row):
            raise ValueError("USD settlement amounts must be in cents")
        self.catalog = {}
        for row in self.rows:
            if has_foreign_money(row) or any(k in _CENT_FIELDS for k in row):
                raise ValueError("USD weekly amounts must be in cents")
            for group, keys in (("W", WEEK_FIELDS), ("F", FORECAST_FIELDS)):
                for key in map(_usd_field, keys):
                    if row.get(key) is not None:
                        self.catalog[f"{group}:{row['week']}:{key}"] = row[key]
        for key in ("avg_weekly_revenue_cents", "revenue_volatility", "cash_buffer_days", "operating_daily_cents", "tax_bank_match_ratio"):
            if _is_num(v := self.baseline.get(key)):
                self.catalog[f"B:{key}"] = v
        self.by_id = {t.txn_id: t for t in self.transactions if t.booked_on <= self.as_of}

    @property
    def as_of(self) -> date:
        return week_window(self.start, self.week)[1]

    def txn(self, t: UsdTransaction) -> dict[str, Any]:
        return {
            "txn_id": t.txn_id,
            "date": t.booked_on.isoformat(),
            "amount_cents": t.amount_cents,
            "category": self.categories[t.txn_id].value,
            "description": self.mask(t.description),
        }

    def get_weekly_series(self, _: dict[str, Any]) -> dict[str, Any]:
        return {
            "id_format": "W:{week}:{field}; forecasts F:{week}:{field}",
            "current_week": self.week,
            "weeks": list(self.rows),
        }

    def get_baseline(self, _: dict[str, Any]) -> dict[str, Any]:
        return {
            "metrics": {k: v for k, v in self.catalog.items() if k.startswith("B:") and not k.startswith("B:cohort:")},
            "current_week": self.week,
            "triggers": list(self.triggers),
            "loan": dict(self.terms),
            "cause_candidates": [c.to_dict() for c in self.candidates],
            "signals": [dict(s) for s in self.signals],
            "base_stage": self.base_stage,
            "journal": [dict(line) for line in self.journal][-6:],
        }

    def get_peer_cohort(self, _: dict[str, Any]) -> dict[str, Any]:
        return {"industry": self.industry, "metrics": {k: v for k, v in self.catalog.items() if k.startswith("B:cohort:")}}

    def get_settlement_ledger(self, args: dict[str, Any]) -> dict[str, Any]:
        if self.pg_weeks is None:
            return {"available": False, "weeks": [], "note": "No settlement ledger"}
        try:
            lo = int(args.get("from_week"))
            hi = int(args.get("to_week"))
        except (TypeError, ValueError):
            return {"error": "invalid_week"}
        if not 1 <= lo <= hi <= self.week:
            return {"error": "invalid_week"}
        return {"available": True, "weeks": [dict(w) for w in self.pg_weeks if lo <= w["week"] <= hi]}

    def query_transactions(self, args: dict[str, Any]) -> dict[str, Any]:
        category = args.get("category")
        if category not in CATEGORIES:
            return {"error": "invalid_category"}
        try:
            week = int(args.get("week") or 0)
        except (TypeError, ValueError):
            return {"error": "invalid_week"}
        if not 0 <= week <= self.week:
            return {"error": "invalid_week"}
        lo, hi = week_window(self.start, week) if week else (self.start, self.as_of)
        limit = max(1, min(int(args.get("limit") or MAX_TXNS), MAX_TXNS))
        hits = [
            t
            for t in self.transactions
            if self.categories[t.txn_id].value == category and lo <= t.booked_on <= hi
        ]
        return {"total": len(hits), "transactions": [self.txn(t) for t in hits[-limit:]]}

    def raise_alert(self, args: dict[str, Any]) -> dict[str, Any]:
        if self.accepted is not None:
            return {"accepted": False, "issues": ["An alert was already accepted."]}
        issues = check_alert(args, self)
        if not issues:
            try:
                self.accepted = build_alert(args, self, {"investigator": "agent"})
            except ValidationError:
                issues = [_INVALID_ALERT]
        if issues:
            issues = ["Invalid alert: check language, cited values, cause and schema."]
            self.rejected.append(issues)
            return {"accepted": False, "issues": [self.mask(i) for i in issues]}
        return {"accepted": True, "alert_id": self.alert_id}

    def handlers(self) -> dict[str, ToolHandler]:
        return {
            "get_weekly_series": self.get_weekly_series,
            "get_baseline": self.get_baseline,
            "get_peer_cohort": self.get_peer_cohort,
            "get_settlement_ledger": self.get_settlement_ledger,
            "query_transactions": self.query_transactions,
            "raise_alert": self.raise_alert,
        }


def _is_num(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


def _ids(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else []


def check_alert(args: Mapping[str, Any], ctx: EwContext) -> list[str]:
    """raise_alert 인자의 결정적 검사. 어긋나면 항목을 밝히지 않는 영어 issue 하나를 돌려준다."""
    weeks = [row["week"] for row in ctx.rows if _is_num(row.get("week"))]
    signals = args.get("signals")
    if not isinstance(signals, list) or not signals or len(signals) > MAX_SIGNALS:
        return [_INVALID_ALERT]
    cents = [v for k, v in ctx.catalog.items() if k.endswith("_cents")]
    numbers = [v for k, v in ctx.catalog.items() if not k.endswith("_cents") and _is_num(v)] + weeks
    for s in signals:
        if not isinstance(s, dict):
            return [_INVALID_ALERT]
        # 모델이 근거 ID를 txn_ids에 넣는 경우가 있어 형식으로 옮긴다(Underwriting과 같은 처리).
        txn_ids = [t for t in _ids(s.get("txn_ids")) if not _EVIDENCE_ID.match(t)]
        metric_ids = _ids(s.get("metric_ids")) + [t for t in _ids(s.get("txn_ids")) if _EVIDENCE_ID.match(t)]
        s["metric_ids"], s["txn_ids"] = metric_ids, txn_ids
        if not metric_ids and not txn_ids:
            return [_INVALID_ALERT]
        if any(m not in ctx.catalog for m in metric_ids) or any(t not in ctx.by_id for t in txn_ids):
            return [_INVALID_ALERT]
        amounts = [ctx.by_id[t].amount_cents for t in txn_ids]
        if usd_language.issues(str(s.get("text", "")), amounts + [ctx.catalog[k] for k in metric_ids if k.endswith("_cents")],
                               [ctx.catalog[k] for k in metric_ids if not k.endswith("_cents") and _is_num(ctx.catalog[k])]
                               + weeks):
            return [_INVALID_ALERT]
    for text in (args.get("summary", ""), args.get("check_action", "")):
        if usd_language.issues(str(text), cents, numbers):
            return [_INVALID_ALERT]
    return [_INVALID_ALERT] if _check_cause(args, ctx, signals) else []


def _check_cause(args: Mapping[str, Any], ctx: EwContext, signals: list[Any]) -> list[str]:
    """primary_cause·secondary_causes 검증(후보 소속, 근거 인용)."""
    issues: list[str] = []
    cause_values = {c.value for c in AlertCause}
    candidate_causes = {c.cause for c in ctx.candidates}
    primary_raw = str(args.get("primary_cause") or "")
    primary = AlertCause(primary_raw) if primary_raw in cause_values else None
    if primary_raw and primary is None:
        issues.append(f"primary_cause: unknown cause {primary_raw}")
    elif candidate_causes:
        if primary is None:
            issues.append("primary_cause: required when candidates exist")
        elif primary not in candidate_causes:
            issues.append(f"primary_cause: not a candidate {primary_raw}")
    elif primary is not None:
        issues.append("primary_cause: must be empty without candidates")

    secondary: list[AlertCause] = []
    for v in _ids(args.get("secondary_causes")):
        if v not in cause_values:
            issues.append(f"secondary_causes: unknown cause {v}")
            continue
        secondary.append(AlertCause(v))
    if len(secondary) > 2:
        issues.append("secondary_causes: at most two")
    if primary is not None and primary in secondary:
        issues.append("secondary_causes: must not repeat the primary cause")
    if any(c not in candidate_causes for c in secondary):
        issues.append("secondary_causes: candidates only")

    if primary is not None:
        fields = list(map(_usd_field, CAUSE_FIELDS[primary]))
        pattern = re.compile(r"^W:\d+:(" + "|".join(re.escape(f) for f in fields) + r")$")
        cited = {m for s in signals[:MAX_SIGNALS] if isinstance(s, dict) for m in _ids(s.get("metric_ids"))}
        if not any(pattern.match(m) for m in cited):
            issues.append(f"primary_cause: cite a {primary.value} metric")
    return issues


def build_alert(args: Mapping[str, Any], ctx: EwContext, models: dict[str, str]) -> EarlyWarningAlert:
    primary_raw = str(args.get("primary_cause") or "")
    return UsdEarlyWarningAlert(
        **ctx.product.model_dump(),
        alert_id=ctx.alert_id,
        loan_id=ctx.loan_id,
        week=ctx.week,
        as_of=ctx.as_of,
        severity=args.get("severity"),
        summary=str(args.get("summary") or "")[:600],
        signals=tuple(
            AlertSignal(
                kind=s["kind"], text=str(s["text"])[:400], metric_ids=tuple(s["metric_ids"]), txn_ids=tuple(s["txn_ids"])
            )
            for s in args["signals"][:MAX_SIGNALS]
        ),
        recommended_action=args.get("recommended_action"),
        triggers=tuple(ctx.triggers),
        models=models,
        primary_cause=AlertCause(primary_raw) if primary_raw else None,
        secondary_causes=tuple(AlertCause(v) for v in _ids(args.get("secondary_causes"))),
        check_action=str(args.get("check_action") or "").strip()[:200] or None,
    )


_BREACH_SIGNAL = {
    "S003": ("settlement_assigned", "W:{week}:recon_ratio"),
    "S005": ("settlement_assigned", "W:{week}:recon_ratio"),
    "S004": ("inflow_drop", "W:{week}:orders_vs_prior_year"),
}


def _first_breach_code(ctx: EwContext) -> str:
    codes = ctx.rows[-1].get("basis_breached") if ctx.rows else None
    return str(codes[0]) if isinstance(codes, list | tuple) and codes else ""


@dataclass
class EwResult:
    alert: EarlyWarningAlert | None
    decision: str
    reason: str
    record: dict[str, Any]
    conversations: list[str]
    stage: str | None = None
    agent: str | None = None
    why_now: str | None = None
    outlook: str | None = None
    adjust_reason: str | None = None
