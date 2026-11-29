from datetime import date

import pytest

from agents.repayment import item_key
from agents.repayment_plan import (
    apply_change,
    apply_plan,
    next_payout,
    plan_options,
)
from shared.contracts import USD_V1, UsdTransaction
from shared.repayment import USD_DEBIT

# 2026-12 공휴일 없음(12/25 제외), 금요일 주간 지급
FRI = [date(2026, 11, 6), date(2026, 11, 13), date(2026, 11, 20), date(2026, 11, 27)]
SCHED = [{"no": 1, "due_on": "2026-11-02", "status": "paid"}, {"no": 2, "due_on": "2026-12-02", "status": "scheduled"},
         {"no": 3, "due_on": "2027-01-01", "status": "scheduled"}]


def opt(options, name):
    return next(o for o in options if o["option"] == name)


def _txn(txn_id, on, amount, balance, desc="Deposit", code="TRANSFER_IN", loan_id=None):
    return UsdTransaction(**USD_V1.model_dump(), txn_id=txn_id, booked_on=on, amount_cents=amount,
                          balance_after_cents=balance, description=desc, txn_type_code=code, loan_id=loan_id)


TXNS = (
    _txn("t0", date(2026, 11, 30), 2_000_000, 2_000_000),
    _txn("t1", date(2026, 12, 2), -1_000_000, 1_000_000, USD_DEBIT, "AUTO_DEBIT", "loan-a").model_copy(
        update={"scheduled_item_key": "i2"}),
    _txn("t2", date(2026, 12, 3), 500_000, 1_500_000),
    _txn("t3", date(2026, 12, 7), -300_000, 1_200_000, "Rent", "TRANSFER_OUT"),
    _txn("t4", date(2026, 12, 9), 100_000, 1_300_000),
)


def _move(amount=1_000_000, applied_from="2026-12-01"):
    return {"change_id": "c1", "applied_from": applied_from,
            "before": [{"key": "i2", "due_on": "2026-12-02", "amount_cents": 1_000_000}],
            "after": [{"key": "i2", "due_on": "2026-12-07", "amount_cents": amount}]}


def test_next_payout_projects_median_period():
    assert next_payout(FRI, date(2026, 12, 2)) == date(2026, 12, 4)
    assert next_payout(FRI, date(2026, 12, 4)) == date(2026, 12, 11)
    assert next_payout(FRI, date(2026, 11, 10)) == date(2026, 11, 13)
    assert next_payout(FRI[:1], date(2026, 12, 2)) is None


def test_move_goes_to_business_day_after_next_payout():
    move = opt(plan_options(SCHED, 1_170_001, after=date(2026, 11, 29), flow_end=date(2026, 12, 31), payouts=FRI), "move")
    assert [(i["no"], i["due_on"], i["from_due_on"]) for i in move["items"]] == [(2, "2026-12-07", "2026-12-02")]
    assert move["items"][0]["amount_cents"] == 1_170_001
    assert move["replaces"] == ["i2"]  # 3회차는 flow_end 밖이라 그대로


def test_move_is_capped_at_ten_days():
    monthly = [date(2026, 10, 25), date(2026, 11, 25)]
    move = opt(plan_options(SCHED, 1, after=date(2026, 11, 29), flow_end=date(2027, 1, 31), payouts=monthly), "move")
    assert move["items"][0]["due_on"] == "2026-12-11"


def test_move_absent_without_payout_history():
    assert [o["option"] for o in plan_options(SCHED, 1, after=date(2026, 11, 29), flow_end=date(2026, 12, 31), payouts=[])] == ["split", "keep"]


def test_split_halves_next_installment_keeping_total():
    split = opt(plan_options(SCHED, 1_170_001, after=date(2026, 11, 29), flow_end=date(2026, 12, 31), payouts=FRI), "split")
    assert [(i["part"], i["due_on"], i["amount_cents"]) for i in split["items"]] == [(1, "2026-12-02", 585_000), (2, "2026-12-17", 585_001)]
    assert split["replaces"] == ["i2"]


def test_split_absent_when_second_part_outside_flow():
    options = plan_options(SCHED, 1, after=date(2026, 11, 29), flow_end=date(2026, 12, 10), payouts=[])
    assert options == [{"option": "keep", "items": [], "replaces": []}]


def test_apply_change_replaces_items_and_resets_reminders():
    sched = [{**s, "reminded_on": "2026-11-29", "reminder_status": "sent", "early_reminded_on": "2026-11-27",
              "txn_id": None, "case_id": None} for s in SCHED]
    split = opt(plan_options(sched, 1_170_001, after=date(2026, 11, 29), flow_end=date(2027, 1, 31), payouts=FRI), "split")
    out = apply_change(sched, split)
    assert [item_key(s) for s in out] == ["i1", "i2p1", "i2p2", "i3"]
    new = [s for s in out if s.get("part")]
    assert all(s["status"] == "scheduled" and s["reminded_on"] is None and s["early_reminded_on"] is None for s in new)
    assert [(s["due_on"], s["amount_cents"]) for s in new] == [("2026-12-02", 585_000), ("2026-12-17", 585_001)]
    assert out[0] == sched[0] and sched[1]["reminded_on"] == "2026-11-29"  # 나머지는 그대로, 원본은 바뀌지 않는다
    moved = apply_change(sched, {"items": [{"no": 3, "part": None, "due_on": "2026-11-20", "amount_cents": 1,
                                            "from_due_on": "2027-01-01"}], "replaces": ["i3"]})
    assert [s["due_on"] for s in moved] == ["2026-11-02", "2026-11-20", "2026-12-02"]


def test_apply_plan_moves_debit_and_recomputes_later_balances():
    out = apply_plan(TXNS, [_move()], loan_id="loan-a")
    assert [t.txn_id for t in out] == ["t0", "t2", "t3", "c1-i2", "t4"]
    by_id = {t.txn_id: t for t in out}
    assert by_id["t2"].balance_after_cents == 2_500_000 and by_id["t3"].balance_after_cents == 2_200_000
    debit = by_id["c1-i2"]
    assert (debit.booked_on, debit.amount_cents, debit.balance_after_cents) == (date(2026, 12, 7), -1_000_000, 1_200_000)
    assert debit.description == USD_DEBIT and debit.loan_id == "loan-a" and debit.txn_type_code == "AUTO_DEBIT"
    assert by_id["t4"].balance_after_cents == 1_300_000


def test_apply_plan_misses_when_balance_is_short():
    out = apply_plan(TXNS, [_move(amount=3_000_000)], loan_id="loan-a")
    assert [t.txn_id for t in out] == ["t0", "t2", "t3", "t4"]
    assert out[-1].balance_after_cents == 2_300_000


def test_plan_move_does_not_remove_other_loans_debit():
    foreign = TXNS[1].model_copy(update={"loan_id": "loan-b", "txn_id": "foreign"})
    out = apply_plan([*TXNS[:2], foreign, *TXNS[2:]], [_move()], loan_id="loan-a")
    assert [t.txn_id for t in out] == ["t0", "foreign", "t2", "t3", "c1-i2", "t4"]
    assert next(t for t in out if t.txn_id == "c1-i2").loan_id == "loan-a"


def test_move_preserves_same_day_same_amount_catchup_and_unreplaced_installment():
    planned = TXNS[1]
    catchup = planned.model_copy(update={"txn_id": "catchup", "scheduled_item_key": None})
    separate = planned.model_copy(update={"txn_id": "separate", "scheduled_item_key": "i3"})
    txns = [TXNS[0].model_copy(update={"balance_after_cents": 5_000_000}), catchup, planned, separate, *TXNS[2:]]
    out = apply_plan(txns, [_move()], loan_id="loan-a")
    assert [t.txn_id for t in out] == ["t0", "catchup", "separate", "t2", "t3", "c1-i2", "t4"]


def test_legacy_history_never_renders_unmarked_and_replacement_debit_together():
    legacy = [t.model_copy(update={"scheduled_item_key": None}) for t in TXNS]
    assert apply_plan(legacy, [], loan_id="loan-a") == legacy
    with pytest.raises(ValueError, match="ambiguous_scheduled_debit"):
        apply_plan(legacy, [_move()], loan_id="loan-a")


def test_apply_plan_applies_changes_in_order():
    split = {"change_id": "c2", "applied_from": "2026-12-03",
             "before": [{"key": "i2", "due_on": "2026-12-07", "amount_cents": 1_000_000}],
             "after": [{"key": "i2p1", "due_on": "2026-12-07", "amount_cents": 500_000},
                       {"key": "i2p2", "due_on": "2026-12-09", "amount_cents": 500_000}]}
    out = apply_plan(TXNS, [_move(), split], loan_id="loan-a")
    assert [(t.txn_id, t.balance_after_cents) for t in out if t.booked_on >= date(2026, 12, 7)] == [
        ("t3", 2_200_000), ("c2-i2p1", 1_700_000), ("t4", 1_800_000), ("c2-i2p2", 1_300_000)]


def test_apply_plan_never_touches_txns_before_applied_from():
    out = apply_plan(TXNS, [_move(applied_from="2026-12-03")], loan_id="loan-a")  # 12/2 출금은 공개된 주차라 남는다
    assert out[:2] == list(TXNS[:2])
    assert [t.txn_id for t in out] == ["t0", "t1", "t2", "t3", "c1-i2", "t4"]
    assert out[-1].balance_after_cents == 300_000


def test_apply_plan_without_history_is_identity():
    assert apply_plan(TXNS, [], loan_id="loan-a") == list(TXNS)
