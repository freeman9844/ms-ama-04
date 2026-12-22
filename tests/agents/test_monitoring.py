from datetime import date, timedelta

from agents.monitoring import week_window

AS_OF = date(2026, 11, 2)


def test_week_window_is_seven_days():
    assert week_window(AS_OF, 1) == (AS_OF, AS_OF + timedelta(days=6))
    assert week_window(AS_OF, 2)[0] == AS_OF + timedelta(days=7)


# --- USD 잔고 전망(agents.forecast.project_usd) ---

def test_usd_forecast_does_not_repeat_initial_stock_purchase_or_surplus_sweeps():
    from agents.forecast import project_usd
    from mockapis.demo import FlowStore

    start = date(2026, 11, 24)
    store = FlowStore(start)
    flow = store.usd_flow("seller-bakery-20", "loan-bakery", 500000, 83333, 6)
    first_week = [t for t in flow.transactions if t.booked_on <= date(2026, 11, 30)]
    due = date(2026, 12, 24)
    path = project_usd(first_week, start, date(2026, 11, 30), {due: 83333})["path"]
    # Its ordinary business covers the payment. The opening inventory purchase happened once;
    # a transfer of surplus to the owner is not a fixed bill that can overdraw this account.
    assert min(p["balance_cents"] for p in path) > 0
    payment = next(p for p in path if p["date"] == due.isoformat())
    assert payment["before_payment_cents"] - payment["balance_cents"] == 83333


def _usd_history(hi):
    from shared.contracts import USD_V1, UsdTransaction

    return [UsdTransaction(**USD_V1.model_dump(), txn_id="c1", booked_on=hi, amount_cents=700,
                           balance_after_cents=10000, description="Card sales", txn_type_code="CARD_SETTLE")]


def test_project_usd_without_schedule_is_unchanged():
    from agents.forecast import project_usd

    hi = date(2026, 11, 27)
    visible = _usd_history(hi)
    dues = {date(2026, 12, 4): 5000}
    assert project_usd(visible, date(2026, 11, 2), hi, dues) == project_usd(visible, date(2026, 11, 2), hi, dues, None)


def test_scheduled_payouts_replace_trailing_average_until_known_day():
    from agents.forecast import project_usd

    hi, start = date(2026, 11, 27), date(2026, 11, 2)
    visible = _usd_history(hi)  # no Naver payouts in the last 4 weeks: they are held
    known = {date(2026, 11, 30): 1000, date(2026, 12, 1): 1000, date(2026, 12, 2): 1000}
    base = project_usd(visible, start, hi, {})["path"]
    planned = project_usd(visible, start, hi, {}, {"naver_smart_store": (date(2026, 12, 2), known)})["path"]
    gain = {b["date"]: p["before_payment_cents"] - b["before_payment_cents"] for b, p in zip(base, planned)}
    assert gain["2026-11-30"] == 1000 and gain["2026-12-01"] == 2000 and gain["2026-12-02"] == 3000
    assert gain["2026-12-03"] == 3000 and gain["2026-12-10"] == 3000  # the platform's own average (0) after the known day


def test_scheduled_platform_deposits_leave_the_general_average_and_set_its_own():
    from agents.forecast import project_usd
    from shared.contracts import USD_V1, UsdTransaction

    hi, start = date(2026, 11, 27), date(2026, 11, 2)  # 20 business days in the 4-week window
    naver = UsdTransaction(**USD_V1.model_dump(), txn_id="n1", booked_on=date(2026, 11, 10), amount_cents=4000,
                           platform_code="naver_smart_store", balance_after_cents=9000, description="Naver payout",
                           txn_type_code="PG_SETTLE")
    visible = [naver, *_usd_history(hi)]
    known = {date(2026, 11, 30): 1000, date(2026, 12, 1): 1000, date(2026, 12, 2): 1000}
    path = project_usd(visible, start, hi, {}, {"naver_smart_store": (date(2026, 12, 2), known)})["path"]
    balance = {p["date"]: p["balance_cents"] for p in path}
    # General average 700 // 20 = 35 a day; Naver's own average 4000 // 20 = 200 a day only after the known day.
    assert balance["2026-11-30"] == 10000 + 35 + 1000
    assert balance["2026-12-02"] == 10000 + 3 * (35 + 1000)
    assert balance["2026-12-03"] - balance["2026-12-02"] == 35 + 200
    assert balance["2026-12-04"] - balance["2026-12-03"] == 35 + 200
    assert balance["2026-12-06"] == balance["2026-12-04"]  # weekend: no payouts


def test_scheduled_payouts_are_discounted_by_reconciliation():
    from agents.usd_monitoring import _scheduled
    from shared.contracts import USD_V1
    from shared.usd_source import UsdPgFlow, UsdSettlement

    hi = date(2026, 11, 27)  # Friday; Naver pays within 5 business days -> known through 2026-12-04

    def paid(on, net, released=0):
        return UsdSettlement(**USD_V1.model_dump(), settled_on=on, platform_code="naver_smart_store",
                             gross_cents=net - released, fee_cents=0, released_cents=released, net_cents=net)

    pg = UsdPgFlow(**USD_V1.model_dump(), orders=(), settlements=(
        paid(date(2026, 11, 27), 9000),  # already settled by hi
        paid(date(2026, 12, 1), 1000),
        paid(date(2026, 12, 2), 1000, released=500),  # a hold release is not a recurring payout
        paid(date(2026, 12, 5), 1000),  # Saturday: rolls to Monday, past the known day
        paid(date(2026, 12, 8), 1000),  # past the known day
    ))
    assert _scheduled(pg, hi, .4) == {"naver_smart_store": (date(2026, 12, 4), {date(2026, 12, 1): 400})}
    assert _scheduled(pg, hi, None) == {"naver_smart_store": (date(2026, 12, 4), {date(2026, 12, 1): 1000})}


def test_approval_basis_uses_policy_monitor_basis():
    from agents.usd_monitoring import approval_basis

    policy = {"rules_version": "usd-v9", "applied_substitutions": ["S003"],
              "monitor_basis": [{"code": "S003", "metric": "recon_ratio", "feature": "pg_reconciliation_ratio",
                                 "floor": 0.97}]}
    assert approval_basis(policy, {"pg_reconciliation_ratio": .99}) == [
        {"code": "S003", "metric": "recon_ratio", "approved": .99, "floor": 0.97}]


def test_approval_basis_falls_back_to_rules_version():
    from agents.usd_monitoring import approval_basis

    old = {"rules_version": "usd-v2", "applied_substitutions": ["S003", "S004", "S005"]}
    assert [(b["code"], b["metric"], b["floor"]) for b in approval_basis(old, {"pg_reconciliation_ratio": .99})] == [
        ("S003", "recon_ratio", 0.95), ("S004", "orders_vs_prior_year", 0.75), ("S005", "recon_ratio", 0.90)]
    assert approval_basis({"rules_version": "usd-v1", "applied_substitutions": ["S001"]}, {}) == []


def test_approval_basis_empty_stored_basis_with_substitutions_falls_back_to_rules():
    from agents.usd_monitoring import approval_basis

    # 전환 창(옛 policy 응답)이나 policy 롤백 중 저장된 `monitor_basis: []`
    stored = {"rules_version": "usd-v2", "applied_substitutions": ["S003", "S005"], "monitor_basis": []}
    assert [(b["code"], b["floor"]) for b in approval_basis(stored, {"pg_reconciliation_ratio": .99})] == [
        ("S003", 0.95), ("S005", 0.90)]


def test_approval_basis_empty_stored_basis_without_substitutions_stays_empty():
    from agents.usd_monitoring import approval_basis

    for subs in ([], None):
        policy = {"rules_version": "usd-v2", "monitor_basis": [], "applied_substitutions": subs}
        assert approval_basis(policy, {"pg_reconciliation_ratio": .99}) == []


def test_basis_breach_signal_cites_stored_metric():
    from agents.usd_monitoring import signal_list

    basis = [{"code": "S004", "metric": "orders_vs_prior_year"}]
    out = signal_list({"basis_breach"}, {"basis_breached": ["S004"]}, 3, basis)
    assert out[0]["metric_ids"] == ["W:3:orders_vs_prior_year"]