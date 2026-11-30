import json
from dataclasses import replace
from datetime import date

import pytest

from agents.early_warning import TOOLS, _INVALID_ALERT, EwContext, _check_cause, build_alert, check_alert
from agents.ledger_monitor import CauseCandidate
from agents.usd_early_warning import usd_fallback_alert
from evals.usd_scenes import scene_context
from shared.contracts import USD_V1, AlertCause, UsdEarlyWarningAlert
from shared.money import format_usd

REJECTED = ["Invalid alert: check language, cited values, cause and schema."]
GEARSTORE_WEEK = 5
HIGH_COST = CauseCandidate(AlertCause.HIGH_COST_BORROWING, 5, ("W:5:revenue_cents",), True)


@pytest.fixture(scope="module")
def gearstore():
    """gearstore 5주차 조사 문맥. 원인 후보 = [SETTLEMENT_HOLD w3], 기본 단계 medium."""
    return scene_context("seller-gearstore-06", GEARSTORE_WEEK)


@pytest.fixture
def ctx(gearstore):
    return replace(gearstore)


def held_alert(ctx, week=3, **overrides):
    """정산 보류액을 인용하는 신호."""
    value = int(ctx.catalog[f"W:{week}:held_cents"])
    args = {
        "severity": "medium",
        "summary": "A settlement hold delayed receipts.",
        "check_action": "Verify payout status with the platform.",
        "recommended_action": "officer_review",
        "signals": [
            {
                "kind": "settlement_hold",
                "text": f"Pending settlement of {format_usd(value)}.",
                "metric_ids": [f"W:{week}:held_cents"],
                "txn_ids": [],
            }
        ],
        "primary_cause": "settlement_hold",
        "secondary_causes": [],
    }
    args.update(overrides)
    return args


def balance_alert(ctx, **overrides):
    """원인 주장이 없는 경보(근거: 그 주 말 잔고)."""
    value = int(ctx.catalog[f"W:{ctx.week}:end_balance_cents"])
    args = {
        "severity": "medium",
        "summary": "The balance was reviewed this week.",
        "check_action": "Check available funds before the next payment.",
        "recommended_action": "monitor",
        "signals": [
            {
                "kind": "other",
                "text": f"Balance of {format_usd(value)}.",
                "metric_ids": [f"W:{ctx.week}:end_balance_cents"],
                "txn_ids": [],
            }
        ],
        "primary_cause": "",
        "secondary_causes": [],
    }
    args.update(overrides)
    return args


def test_ctx_hides_future_weeks(ctx):
    series = ctx.get_weekly_series({})
    assert [r["week"] for r in series["weeks"]] == [1, 2, 3, 4, 5]
    assert ctx.by_id and all(t.booked_on <= ctx.as_of for t in ctx.by_id.values())
    assert ctx.query_transactions({"category": "revenue", "week": 6}) == {"error": "invalid_week"}
    assert ctx.query_transactions({"category": "nope", "week": 0}) == {"error": "invalid_category"}
    rows = ctx.query_transactions({"category": "revenue", "week": 0, "limit": 99})
    assert 1 <= len(rows["transactions"]) <= 20 and rows["total"] >= len(rows["transactions"])
    assert all(r["txn_id"] in ctx.by_id and isinstance(r["amount_cents"], int) for r in rows["transactions"])


def test_query_transactions_masks_descriptions(ctx):
    masked = replace(ctx, mask=lambda text: "[masked]")
    rows = masked.query_transactions({"category": "revenue", "week": 0})
    assert rows["transactions"] and {r["description"] for r in rows["transactions"]} == {"[masked]"}


def test_rejected_then_accepted_first_wins(ctx):
    first = ctx.raise_alert(held_alert(ctx) | {"summary": "Pending settlement of $9,999,999.99."})
    second = ctx.raise_alert(held_alert(ctx))
    third = ctx.raise_alert(held_alert(ctx))
    assert first == {"accepted": False, "issues": REJECTED}
    assert second == {"accepted": True, "alert_id": ctx.alert_id}
    assert third == {"accepted": False, "issues": ["An alert was already accepted."]}
    assert ctx.rejected == [REJECTED] and ctx.accepted.primary_cause is AlertCause.SETTLEMENT_HOLD


@pytest.mark.parametrize(
    "change",
    [
        {"signals": []},
        {"signals": [{"kind": "settlement_hold", "text": "Held.", "metric_ids": ["W:9:held_cents"], "txn_ids": []}]},
        {"signals": [{"kind": "settlement_hold", "text": "Held.", "metric_ids": [], "txn_ids": []}]},
        {"summary": "정산 보류가 생겼다."},
        {"check_action": "Verify the $1,234,567.89 balance."},
        {"severity": "high", "recommended_action": "nope"},
    ],
)
def test_raise_alert_rejects(ctx, change):
    assert ctx.raise_alert(held_alert(ctx) | change) == {"accepted": False, "issues": REJECTED}
    assert ctx.accepted is None


def test_evidence_ids_in_txn_ids_are_moved(ctx):
    args = held_alert(ctx)
    args["signals"][0]["txn_ids"], args["signals"][0]["metric_ids"] = args["signals"][0]["metric_ids"], []
    assert ctx.raise_alert(args)["accepted"] is True
    assert ctx.accepted.signals[0].metric_ids == ("W:3:held_cents",)


def test_alert_can_cite_projected_balance(ctx):
    ctx = replace(ctx, candidates=())
    metric = f"F:{ctx.week}:projected_min_balance_cents"
    low = int(ctx.catalog[metric])
    signal = {"kind": "projected_shortfall", "metric_ids": [metric], "txn_ids": []}
    ok = balance_alert(ctx, signals=[{**signal, "text": f"Balance of {format_usd(low)}."}])
    bad = balance_alert(ctx, signals=[{**signal, "text": "Balance of $1,234,567.89."}])
    assert check_alert(bad, ctx) == [_INVALID_ALERT]
    assert check_alert(ok, ctx) == []


def test_build_alert_is_usd_and_keeps_check_action(ctx):
    alert = build_alert(held_alert(ctx), ctx, {"investigator": "agent"})
    assert isinstance(alert, UsdEarlyWarningAlert) and alert.currency == "USD"
    assert (alert.week, alert.as_of, alert.triggers) == (ctx.week, ctx.as_of, tuple(ctx.triggers))
    assert alert.check_action == "Verify payout status with the platform."
    assert build_alert(held_alert(ctx, check_action=""), ctx, {}).check_action is None


@pytest.mark.parametrize("change", [
    {"terms": {"amount_krw": 5_000_000, "tenor_months": 6}},
    {"rows": [{"week": 1, "revenue": 1000}]},
])
def test_ctx_rejects_non_usd_inputs(gearstore, change):
    with pytest.raises(ValueError):
        replace(gearstore, **change)


# --- 원인 분류·정산 원장 도구 ---

def test_primary_cause_must_be_a_candidate(ctx):
    args = held_alert(ctx, primary_cause="sales_slump")
    assert "primary_cause: not a candidate sales_slump" in _check_cause(args, ctx, args["signals"])
    assert check_alert(args, ctx) == [_INVALID_ALERT]
    assert check_alert(balance_alert(ctx), ctx) == [_INVALID_ALERT]  # 후보가 있으면 primary가 필요하다


def test_primary_cause_must_cite_its_metric(ctx):
    bad = balance_alert(ctx, primary_cause="settlement_hold")
    assert _check_cause(bad, ctx, bad["signals"]) == ["primary_cause: cite a settlement_hold metric"]
    assert check_alert(held_alert(ctx), ctx) == []


def test_secondary_cause_must_be_candidate_and_exclude_primary(ctx):
    two = replace(ctx, candidates=[*ctx.candidates, HIGH_COST])
    for secondary, issue in ((["sales_slump"], "secondary_causes: candidates only"),
                             (["settlement_hold"], "secondary_causes: must not repeat the primary cause")):
        args = held_alert(two, secondary_causes=secondary)
        assert _check_cause(args, two, args["signals"]) == [issue]
    assert two.raise_alert(held_alert(two, secondary_causes=["high_cost_borrowing"]))["accepted"] is True
    assert two.accepted.secondary_causes == (AlertCause.HIGH_COST_BORROWING,)


def test_no_candidates_means_no_primary(ctx):
    none = replace(ctx, candidates=())
    assert check_alert(held_alert(none), none) == [_INVALID_ALERT]
    assert none.raise_alert(balance_alert(none))["accepted"] is True
    assert none.accepted.primary_cause is None


def test_fallback_uses_earliest_candidate(ctx):
    alert = usd_fallback_alert(replace(ctx, candidates=[*ctx.candidates, HIGH_COST]), "medium")
    assert alert.primary_cause is AlertCause.SETTLEMENT_HOLD
    assert alert.secondary_causes == (AlertCause.HIGH_COST_BORROWING,)


def test_settlement_ledger_tool(ctx):
    out = ctx.get_settlement_ledger({"from_week": 3, "to_week": 4})
    assert out["available"] and {w["week"] for w in out["weeks"]} == {3, 4}
    assert ctx.get_settlement_ledger({"from_week": 0, "to_week": 99}) == {"error": "invalid_week"}
    assert replace(ctx, pg_weeks=None).get_settlement_ledger({"from_week": 1, "to_week": 1})["available"] is False


def test_get_baseline_lists_candidates_signals_and_journal(ctx):
    out = ctx.get_baseline({})
    assert out["cause_candidates"] == [c.to_dict() for c in ctx.candidates]
    assert out["signals"] == [dict(s) for s in ctx.signals] and out["base_stage"] == ctx.base_stage
    assert out["journal"] == [dict(line) for line in ctx.journal][-6:]
    assert out["loan"]["currency"] == "USD" and all(k.startswith("B:") for k in out["metrics"])
    long = replace(ctx, journal=[{"week": w} for w in range(1, 9)])
    assert [line["week"] for line in long.get_baseline({})["journal"]] == [3, 4, 5, 6, 7, 8]


def test_tool_schema_lists_causes_and_requires_check_action():
    raise_alert = next(t for t in TOOLS if t["name"] == "raise_alert")
    assert "primary_cause" in json.dumps(raise_alert) and "get_settlement_ledger" in {t["name"] for t in TOOLS}
    assert "check_action" in raise_alert["parameters"]["required"]


# --- 합성 USD 행 ---

def usd_week_row(week):
    return {"week": week, "revenue_vs_expected": 0.5}


def usd_ctx(rows, triggers=("inflow_drop",), signals=()):
    return EwContext("alert", "loan", rows[-1]["week"], date(2026, 11, 24), "retail", list(triggers), rows, {}, [], {},
                     str, dict(USD_V1.model_dump(), amount_cents=500000), signals=signals)


@pytest.mark.parametrize("codes,metric,kind", [
    (["S003"], "recon_ratio", "settlement_assigned"), (["S004"], "orders_vs_prior_year", "inflow_drop")])
def test_fallback_basis_breach_cites_breached_metric(codes, metric, kind):
    row = {**usd_week_row(week=3), "recon_ratio": 0.81, "orders_vs_prior_year": 0.6, "basis_breached": codes}
    signal = {"code": "basis_breach", "source": "settlement", "metric_ids": [f"W:3:{metric}"]}
    ctx = usd_ctx(rows=[row], triggers=["basis_breach"], signals=[signal])
    alert = usd_fallback_alert(ctx, "medium")
    sig = next(s for s in alert.signals if s.kind.value == kind)
    assert sig.metric_ids == (f"W:3:{metric}",) and f"W:3:{metric}" in ctx.catalog


def test_usd_catalog_includes_new_week_fields():
    row = {**usd_week_row(week=2), "expected_orders_cents": 1000, "unreconciled_payout_cents": 0, "recon_ratio": 1.0}
    ctx = usd_ctx(rows=[row])
    assert {"W:2:expected_orders_cents", "W:2:unreconciled_payout_cents", "W:2:recon_ratio"} <= ctx.catalog.keys()


def usd_alert_args(text, summary="Payouts fell behind."):
    signal = {"kind": "settlement_assigned", "text": text, "metric_ids": ["W:3:recon_ratio", "W:3:unreconciled_payout_cents"],
              "txn_ids": []}
    return {"severity": "medium", "summary": summary, "check_action": "Review the weekly evidence.",
            "recommended_action": "officer_review", "signals": [signal], "primary_cause": "", "secondary_causes": []}


@pytest.fixture
def usd_alert_ctx():
    row = {**usd_week_row(week=3), "recon_ratio": 0.8, "unreconciled_payout_cents": 68869}
    return usd_ctx(rows=[row], triggers=["basis_breach"])


@pytest.mark.parametrize("text,ok", [
    ("Basis breach in week 3.", True),
    ("Week 3 ratio 0.7.", False),
    ("Settlement of 68869 cents.", False),
    ("Settlement of $688.69.", True),
    ("Settlement of $688.69. Basis breach in week 3.", False),
    ("Settlement of $688.69 in week 3.", False),
    ("Basis breach in week 3, ratio 79.8%.", True)])
def test_usd_alert_text_allows_week_and_dollars_only(usd_alert_ctx, text, ok):
    assert (check_alert(usd_alert_args(text), usd_alert_ctx) == []) is ok
    assert (check_alert(usd_alert_args("Payouts fell behind.", summary=text), usd_alert_ctx) == []) is ok


def test_usd_fallback_for_assigned_settlement_names_the_basis_breach():
    row = {**usd_week_row(week=3), "recon_ratio": 0.81, "basis_breached": ["S003"]}
    signal = {"code": "basis_breach", "source": "settlement", "metric_ids": ["W:3:recon_ratio"]}
    ctx = usd_ctx(rows=[row], triggers=["basis_breach"], signals=[signal])
    ctx.candidates = [CauseCandidate(AlertCause.SETTLEMENT_ASSIGNED, 3, ("W:3:recon_ratio",), False)]
    summary = usd_fallback_alert(ctx, "medium").summary
    assert "approval basis" in summary and "no longer reaching" in summary
