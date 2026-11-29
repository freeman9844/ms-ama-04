from datetime import date
from functools import partial

import pytest

from agents.repayment import (
    EARLY_REMINDER_DAYS,
    RepaymentWeek,
    early_reminder_on,
    item_amount,
    item_key,
    reminder_on,
    usd_schedule,
    week_events as repayment_events,
)
from shared.contracts import USD_V1, Transaction, UsdTransaction
from shared.repayment import USD_DEBIT

START = date(2026, 11, 2)
week_events = partial(repayment_events, installment_cents=28_700, loan_id="loan-a")


def _debit(on, desc=USD_DEBIT, amount=-28_700, txn_id="t1"):
    return UsdTransaction(**USD_V1.model_dump(), txn_id=txn_id, booked_on=on, amount_cents=amount, balance_after_cents=0,
                          description=desc, txn_type_code="AUTO_DEBIT", loan_id="loan-a")


def _schedule():
    return usd_schedule(START, 86_100, 3)["schedule"]


def test_usd_schedule():
    led = usd_schedule(START, 86_100, 3)
    assert (led["currency"], led["installment_cents"]) == ("USD", 28_700)
    assert [s["due_on"] for s in led["schedule"]] == ["2026-12-02", "2027-01-04", "2027-01-29"]
    assert led["schedule"][0] == {"no": 1, "due_on": "2026-12-02", "amount_cents": 28_700, "paid_cents": 0,
                                  "balance_cents": 28_700, "status": "scheduled", "reminded_on": None,
                                  "reminder_status": None, "txn_id": None, "case_id": None}


def test_week_events_rejects_items_or_transactions_without_cents():
    legacy = Transaction(txn_id="k", booked_on=date(2026, 12, 2), amount_krw=-1, balance_after_krw=0,
                         description=USD_DEBIT, txn_type_code="AUTO_DEBIT")
    with pytest.raises(ValueError):
        week_events(_schedule(), [legacy], date(2026, 11, 30), date(2026, 12, 6))
    with pytest.raises(ValueError):
        week_events([{"no": 1, "due_on": "2026-12-02", "status": "scheduled"}], [], date(2026, 11, 30), date(2026, 12, 6))


def test_usd_fifo_cent_and_remainder():
    from agents import repayment
    from shared.contracts import USD_V1, UsdTransaction

    assert hasattr(repayment, "usd_schedule")
    ledger = repayment.usd_schedule(START, 150001, 3)
    items = ledger["schedule"]
    assert [s["amount_cents"] for s in items] == [50000, 50000, 50001]
    due = date.fromisoformat(items[1]["due_on"])
    penny = UsdTransaction(**USD_V1.model_dump(), txn_id="penny", loan_id="A", amount_cents=-1,
                           balance_after_cents=42, booked_on=due, description="AMALend loan repayment",
                           txn_type_code="AUTO_DEBIT")
    events = partial(repayment_events, items, lo=due, hi=due, installment_cents=50000, loan_id="A")
    foreign = penny.model_copy(update={"txn_id": "other", "loan_id": "B"})
    penny = penny.model_copy(update={"description": "Scheduled payment", "scheduled_item_key": "i2"})
    allocations = events([foreign, penny, penny]).allocations
    assert list(allocations) == ["i1"]
    assert items[0]["amount_cents"] - sum(a["amount_cents"] for a in allocations["i1"]) == 49999
    items[0].update(paid_cents=1, status="partial", allocations=allocations["i1"])
    assert events([penny]).allocations == {}


def test_reminder_on():
    assert reminder_on(date(2026, 12, 2)) == date(2026, 11, 29)
    assert EARLY_REMINDER_DAYS == 5 and early_reminder_on(date(2026, 12, 2)) == date(2026, 11, 27)


def test_item_key_and_amount_handle_old_and_split_items():
    old = {"no": 2, "due_on": "2026-12-02", "status": "scheduled"}
    part = {"no": 2, "part": 1, "due_on": "2026-12-02", "status": "scheduled", "amount_cents": 58_500}
    assert item_key(old) == "i2" and item_key({**old, "part": None}) == "i2" and item_key(part) == "i2p1"
    assert item_amount(old, 117_001) == 117_001 and item_amount(part, 117_001) == 58_500


def test_week_events_reminder_paid_missed():
    sched = _schedule()
    assert week_events(sched, [], date(2026, 11, 23), date(2026, 11, 29)) == RepaymentWeek(("i1",), (), ())
    paid = week_events(sched, [_debit(date(2026, 12, 2))], date(2026, 11, 30), date(2026, 12, 6))
    assert (paid.paid, paid.missed) == ((("i1", "t1"),), ())
    others = [_debit(date(2026, 12, 1)), _debit(date(2026, 12, 2), desc="Other repayment"),
              _debit(date(2026, 12, 2), amount=28_700)]
    assert week_events(sched, others, date(2026, 11, 30), date(2026, 12, 6)) == RepaymentWeek((), (), ("i1",))


def test_week_events_skips_done_items():
    sched = _schedule()
    sched[0].update(status="paid", reminded_on="2026-11-29")
    assert week_events(sched, [], date(2026, 11, 23), date(2026, 12, 6)) == RepaymentWeek((), (), ())


def test_week_events_returns_item_keys_for_split_parts():
    sched = [
        {"no": 2, "part": 1, "due_on": "2026-12-02", "status": "scheduled", "reminded_on": "2026-11-29",
         "amount_cents": 58_500},
        {"no": 2, "part": 2, "due_on": "2026-12-04", "status": "scheduled", "reminded_on": "2026-12-01",
         "amount_cents": 58_501},
    ]
    got = week_events(sched, [_debit(date(2026, 12, 2), amount=-58_500)], date(2026, 11, 30), date(2026, 12, 6))
    assert (got.paid, got.missed) == ((("i2p1", "t1"),), ("i2p2",))


def test_week_events_same_day_items_need_separate_debits():
    sched = [
        {"no": 2, "part": 1, "due_on": "2026-12-02", "status": "scheduled", "reminded_on": "x", "amount_cents": 28_700},
        {"no": 3, "due_on": "2026-12-02", "status": "scheduled", "reminded_on": "x", "amount_cents": 28_700},
    ]
    got = week_events(sched, [_debit(date(2026, 12, 2))], date(2026, 11, 30), date(2026, 12, 6))
    assert (got.paid, got.missed) == ((("i2p1", "t1"),), ("i3",))


def test_one_cent_of_500_dollars_is_partial_and_only_confirmed_loan_debits_count():
    due = date(2026, 12, 2)
    row = {"no": 1, "due_on": str(due), "status": "scheduled", "amount_cents": 50_000}
    wrong_loan = _debit(due, txn_id="other").model_copy(update={"loan_id": "loan-b"})
    debit = _debit(due, amount=-1)
    ev = week_events([row], [wrong_loan, debit, debit], due, due, installment_cents=50_000)
    assert ev.paid == () and ev.missed == ("i1",)
    assert ev.allocations == {"i1": [{"txn_id": "t1", "booked_on": str(due), "amount_cents": 1}]}


def test_late_multiple_debits_clear_oldest_first_and_never_prepay():
    day = date(2026, 12, 10)
    legacy = {"no": 1, "due_on": "2026-11-01", "status": "paid", "txn_id": "legacy", "amount_cents": 50_000}
    oldest = {"no": 2, "due_on": "2026-12-01", "status": "partial", "paid_cents": 1, "amount_cents": 50_000,
              "allocations": [{"txn_id": "first", "booked_on": "2026-12-01", "amount_cents": 1}]}
    second = {"no": 3, "due_on": str(day), "status": "scheduled", "amount_cents": 50_000}
    future = {"no": 4, "due_on": "2026-12-11", "status": "scheduled", "amount_cents": 50_000}
    earlier = _debit(date(2026, 12, 9), amount=-25_000, txn_id="z")
    later = _debit(day, amount=-80_000, txn_id="a")
    replayed_on = date(2026, 12, 8)
    txns = [later, earlier, earlier, _debit(replayed_on, txn_id="legacy"), _debit(replayed_on, txn_id="first")]
    ev = week_events([future, second, oldest, legacy], txns, date(2026, 12, 7), day, installment_cents=50_000)
    assert ev.paid == (("i2", "a"), ("i3", "a"))
    assert {k: [(a["txn_id"], a["amount_cents"]) for a in v] for k, v in ev.allocations.items()} == {
        "i2": [("z", 25_000), ("a", 24_999)], "i3": [("a", 50_000)]}


def test_early_reminders_only_after_stage_one():
    sched = _schedule()  # 12/2 상환 → 5일 전 11/27
    lo, hi = date(2026, 11, 23), date(2026, 11, 29)
    assert week_events(sched, [], lo, hi).early_reminders == ()
    assert week_events(sched, [], lo, hi, early_from=date(2026, 11, 20)).early_reminders == ("i1",)
    assert week_events(sched, [], lo, hi, early_from=date(2026, 11, 27)).early_reminders == ("i1",)
    assert week_events(sched, [], lo, hi, early_from=date(2026, 11, 28)).early_reminders == ()  # 5일 전이 지난 뒤 1단계
    sched[0]["early_reminded_on"] = "2026-11-27"
    assert week_events(sched, [], lo, hi, early_from=date(2026, 11, 20)).early_reminders == ()
    sched[0].update(early_reminded_on=None, status="paid")
    assert week_events(sched, [], lo, hi, early_from=date(2026, 11, 20)).early_reminders == ()
