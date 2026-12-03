import random
from datetime import date, datetime, timedelta, timezone
from functools import cache

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agents import features, pg_ledger
from agents.classify import Category, classify
from mockapis import demo, postloan
from mockapis.app import create_app as mock_app
from mockapis.sellerdata.usd import PLATFORM_RETURN_PERCENT, business_reg_no, is_valid_brn, platform_share_factor
from policy.app import create_app
from policy.engine import explain
from policy.rules import rules_for_version
from shared.contracts import UsdPolicyDecision, UsdTransaction
from shared.segments import LOAD_GRID
from shared.sellers import (CROSS_BORDER_CODES, LOAD_SELLERS, USD_SCENE_SELLER_IDS, USD_SELLERS,
                            cross_border_code)
from shared.usd_source import UsdSettlement

AS_OF = date(2026, 11, 24)
BAKERY = "seller-bakery-20"
DAILY = "seller-dailylook-01"


@cache
def cases():
    return demo.build_usd_cases(AS_OF)


def case_for(seller):
    return cases()[seller]


def test_usd_catalog_keeps_scene_identities_and_channels():
    assert set(cases()) == set(USD_SCENE_SELLER_IDS)
    for applicant_id in USD_SCENE_SELLER_IDS:
        case = case_for(applicant_id)
        assert all(value.isascii() for value in (case.profile.business_name, case.profile.representative_name,
                                                  case.profile.region, case.profile.industry))
        assert {s.platform_code for s in case.pg_settlements} == dict(USD_SELLERS[applicant_id].channel_percent).keys()


def test_cross_border_channel_follows_industry_and_ships_late_more_often():
    sellers = {**USD_SELLERS, **LOAD_SELLERS}
    for seller in sellers.values():
        abroad = {code for code, _ in seller.channel_percent} & CROSS_BORDER_CODES
        assert abroad <= {cross_border_code(seller.industry)}
    assert {cross_border_code(i) for i in ("Beauty", "Food", "Apparel")} == {"qoo10"}
    assert {cross_border_code(i) for i in ("Handmade", "Home and living", "Electronics")} == {"ebay"}
    rows = {p.platform_code: p for p in case_for(DAILY).marketplace.platforms}
    assert set(rows) == {"naver_smart_store", "coupang", "qoo10"}
    late = {code: p.late_shipment_orders_90d / p.orders_90d for code, p in rows.items()}
    assert all(0 < rate < .08 for rate in late.values()) and late["qoo10"] > min(late.values())


def test_order_value_differs_by_platform_while_reviews_keep_the_industry_basis():
    rows = {p.platform_code: p for p in case_for(DAILY).marketplace.platforms}
    aov = {code: p.gross_90d_cents // p.orders_90d for code, p in rows.items()}
    assert aov["coupang"] < aov["naver_smart_store"] < aov["qoo10"]
    assert rows["naver_smart_store"].orders_90d == rows["naver_smart_store"].gross_90d_cents // 4500


def test_return_and_cancel_rates_differ_by_platform_but_keep_the_seller_rate():
    rows = {p.platform_code: p for p in case_for(DAILY).marketplace.platforms}
    returns = {c: p.return_90d_cents / p.gross_90d_cents for c, p in rows.items()}
    cancels = {c: p.cancel_90d_cents / p.gross_90d_cents for c, p in rows.items()}
    assert returns["qoo10"] < returns["naver_smart_store"] < returns["coupang"]
    assert cancels["coupang"] < cancels["naver_smart_store"] < cancels["qoo10"]
    seller = USD_SELLERS[DAILY]
    assert sum(platform_share_factor(seller, PLATFORM_RETURN_PERCENT, c) * pct for c, pct in seller.channel_percent) == 100

def underwrite(case, principal=500_000):
    return features.compute_usd_underwriting(
        "app-demo", case.profile, case.transactions, case.tax_filings, as_of=AS_OF,
        requested_amount_cents=principal, requested_tenor_months=6,
        pg_settlements=case.pg_settlements, marketplace=case.marketplace,
    )


@pytest.mark.parametrize("seller,outcome,codes", [
    (BAKERY, "eligible", set()), ("seller-petfood-07", "ineligible", {"R003"}),
    ("seller-knitroom-04", "refer", {"R107", "S001"}), (DAILY, "eligible", set()),
])
def test_usd_seller_paths(seller, outcome, codes):
    case = case_for(seller)
    assert case.profile.business_name.isascii() and case.profile.region.isascii()
    assert all(isinstance(t, UsdTransaction) and t.description.isascii() for t in case.transactions)
    balance = case.opening_balance_cents
    for t in case.transactions:
        balance += t.amount_cents
        assert t.balance_after_cents == balance
    uw = underwrite(case, principal=600_099)
    assert uw.features.pg_reconciliation_ratio == 1
    month = uw.monthly[-1]
    assert month.get("revenue_cents") == sum(t.amount_cents for t in case.transactions
                                              if t.booked_on.isoformat().startswith(month["month"])
                                              and t.platform_code)
    assert "unclassified_cents" in uw.expense_monthly[-1]
    decision = explain(uw.features, rules_for_version("usd-v1")).decision
    assert (decision.decision, {r.code for r in decision.reason_codes}) == (outcome, codes)
    assert decision.max_amount_cents == {"eligible": 600_000, "refer": 500_000, "ineligible": 0}[outcome]
    assert all(r.message.isascii() for r in decision.reason_codes)
    assert "_krw" not in str(uw) and "_krw" not in decision.model_dump_json()


# 데모 셀러별 위험 원형이 USD 장부에서 내는 usd-v1 판정과 사유.
USD_ARCHETYPES = {
    "seller-dailylook-01": ("eligible", set()),
    "seller-mangwon-02": ("eligible", set()),
    "seller-glowlab-03": ("refer", {"R105", "R106"}),
    "seller-knitroom-04": ("refer", {"R107", "S001"}),
    "seller-candle-05": ("refer", {"R107"}),
    "seller-gearstore-06": ("eligible", set()),
    "seller-petfood-07": ("ineligible", {"R003"}),
    "seller-ceramic-08": ("refer", {"R107", "R109"}),
    "seller-kimchi-09": ("eligible", set()),
    "seller-linen-10": ("eligible", set()),
    "seller-skinlab-11": ("refer", {"R105", "R106"}),
    "seller-kitchen-12": ("eligible", set()),
    "seller-cable-13": ("refer", {"R105", "R106"}),
    "seller-leather-14": ("refer", {"R107", "S001"}),
    "seller-tangerine-15": ("eligible", set()),
    "seller-petcare-16": ("eligible", set()),
    "seller-tint-17": ("refer", {"R107", "S001"}),
    "seller-sofa-18": ("refer", {"R105", "R106"}),
    "seller-streetfit-19": ("ineligible", {"R001", "R002", "R104", "R110", "R901"}),
    "seller-bakery-20": ("eligible", set()),
    "seller-mugshop-21": ("ineligible", {"R002", "R106", "R108", "R901"}),
}


@pytest.mark.parametrize("seller", list(USD_ARCHETYPES))
def test_usd_policy_outcome_matches_the_seller_archetype(seller):
    """The USD books must carry each demo seller's risk archetype into the policy decision."""
    decision, codes = USD_ARCHETYPES[seller]
    usd = explain(underwrite(case_for(seller)).features, rules_for_version("usd-v1")).decision
    assert usd.decision == decision
    assert {r.code for r in usd.reason_codes} == codes


def test_usd_exact_match_and_currency_isolation():
    case = case_for(BAKERY)
    s = next(s for s in case.pg_settlements if s.settled_on.month == 10 and s.settled_on.year == AS_OF.year)
    t = next(t for t in case.transactions if t.amount_cents == s.net_cents and t.platform_code == s.platform_code
             and t.booked_on == s.settled_on)
    def summary(*txns):
        return pg_ledger.usd_ledger_summary([s], txns, AS_OF)
    assert summary(t.model_copy(update={"description": "Settlement"}))["unmatched_count"] == 0
    assert summary(t.model_copy(update={"platform_code": None}))["unmatched_count"] == 0
    assert summary(t.model_copy(update={"amount_cents": t.amount_cents + 1}))["unmatched_count"] == 1
    assert classify(t) == Category.REVENUE
    assert classify(t.model_copy(update={"txn_type_code": "TRANSFER_IN", "description": "Payout"})) == Category.REVENUE


def test_refunds_reduce_settleable_sales_not_advertising_deductions():
    case = case_for(BAKERY)
    from shared.krcalendar import add_business_days
    order = next(o for o in case.orders if o.platform_code == "qoo10" and o.returns_cents)
    payout = next(s for s in case.pg_settlements if s.platform_code == order.platform_code
                  and s.settled_on == add_business_days(order.order_on, 8))
    assert payout.gross_cents == order.gross_cents - order.returns_cents


def test_actual_policy_endpoint_selects_by_contract():
    f = underwrite(case_for(BAKERY)).features.model_dump(mode="json")
    client = TestClient(create_app())
    d = client.post("/v1/decisions", json=f)
    assert d.status_code == 200 and d.json()["max_amount_cents"] == 500_000
    for bad in [dict(f, currency="KRW"), dict(f, requested_amount_krw=500000),
                dict(f, requested_amount_cents=9999), dict(f, requested_amount_cents=1000001)]:
        assert client.post("/v1/decisions", json=bad).status_code == 422
    with pytest.raises(ValidationError):
        UsdPolicyDecision.model_validate(d.json() | {"decision": "ineligible"})


def test_usd_flow_rejects_a_gap_that_would_drop_pending_receipts():
    case = case_for(BAKERY)
    delayed = date(2026, 12, 1)
    assert sum(s.net_cents for s in case.pending if AS_OF <= s.settled_on < delayed) == 369666
    with pytest.raises(ValueError, match="contiguous"):
        postloan.generate_usd_postloan(case, delayed, 1120, loan_id="after-gap",
                                       amount_cents=500000, installment_cents=84000)


def test_zero_gross_settlement_has_no_concentration_evidence():
    s = UsdSettlement(product_version="usd-v1", currency="USD", language="en", platform_code="coupang",
                      settled_on=date(2026, 10, 15), gross_cents=0, fee_cents=0, net_cents=0)
    summary = pg_ledger.usd_ledger_summary([s], [], AS_OF)
    assert summary["settlement_count"] == 1
    assert summary["pg_top_platform_share"] is None and summary["pg_hhi"] is None
    assert summary["platforms"][0]["share"] is None


def test_signed_consent_serves_usd_source_and_flow():
    client = _consent_client()
    req = dict(applicant_id=BAKERY, purpose="test", scopes=["account", "tax", "pg", "marketplace"])
    meta = dict(product_version="usd-v1", language="en", currency="USD")
    def auth(body):
        res = client.post("/consents", json=body)
        assert res.status_code == 201
        return {"Authorization": "Bearer " + res.json()["token"]}
    usd = auth(req | meta)
    assert client.post("/consents", json=req).status_code == 422
    for path in ("/mydata/profile", "/mydata/transactions", "/pg/settlements", "/tax/filings", "/marketplace/store"):
        raw = client.get(path, headers=usd)
        assert raw.status_code == 200 and "_krw" not in raw.text
        record = raw.json()[0] if isinstance(raw.json(), list) else raw.json()
        assert record["currency"] == "USD"
    flow = {"loan_id": "usd-loan", "amount_cents": 500000, "installment_cents": 84000}
    assert client.get("/mydata/flow", params=flow, headers=usd).json()[0]["amount_cents"] == 500000
    assert client.get("/pg/flow", params=flow, headers=usd).json()["orders"][0]["gross_cents"] > 0
    assert "prior_year_orders" in client.get("/pg/flow", params=flow, headers=usd).json()
    assert client.get("/pg/flow", params={"amount_krw": 500000, "installment_krw": 84000}, headers=usd).status_code == 422


@pytest.mark.parametrize("seller,slump", [(BAKERY, False), (DAILY, True)])
def test_post_loan_flow_is_native_and_seeded(seller, slump):
    case = case_for(seller)
    kwargs = dict(start=AS_OF, seed=1001, loan_id="loan-usd", amount_cents=500_000, installment_cents=84_000)
    flow = postloan.generate_usd_postloan(case, **kwargs)
    assert flow == postloan.generate_usd_postloan(case, **kwargs)
    assert flow.end == AS_OF + timedelta(days=postloan.POSTLOAN_DAYS - 1)
    assert any(t.loan_id == "loan-usd" and t.amount_cents == 500_000 for t in flow.transactions)
    early = sum(o.gross_cents for o in flow.orders if AS_OF <= o.order_on < AS_OF + timedelta(weeks=3))
    late = sum(o.gross_cents for o in flow.orders if flow.end - timedelta(weeks=3) < o.order_on <= flow.end)
    assert (late < early / 2) == slump
    if not slump:
        assert sum(t.amount_cents == -84_000 for t in flow.transactions) == 6  # 26주 = 월 6회


@pytest.mark.parametrize("seller,cause", [
    (BAKERY, None), (DAILY, "sales_slump"), ("seller-gearstore-06", "settlement_hold"),
    ("seller-linen-10", "return_spike"), ("seller-tangerine-15", "cost_surge")])
def test_usd_postloan_cause_reaches_the_detector(seller, cause):
    from agents.usd_monitoring import observe_usd
    from shared.contracts import USD_V1
    from shared.usd_source import UsdPgFlow
    case = case_for(seller)
    flow = postloan.generate_usd_postloan(case, AS_OF, 1001, loan_id="loan-usd", amount_cents=500_000,
                                          installment_cents=84_000)
    assert flow.scenario.value == (cause or "stable")
    pg = UsdPgFlow(**USD_V1.model_dump(), settlements=flow.pg_settlements, orders=flow.orders)
    mon = {"flow_start": flow.start.isoformat(), "weeks": []}
    loan = {"monitoring": mon, "baseline": {"avg_weekly_revenue_cents": USD_SELLERS[seller].weekly_sales_cents}}
    causes = set()
    for week in range(1, 14):
        hi = flow.start + timedelta(days=7 * week - 1)
        visible = [t for t in flow.transactions if t.booked_on <= hi]
        rows, triggers, candidates, *_ = observe_usd(loan, visible, pg, week, {})
        mon["weeks"].append({"week": week, "row": rows[-1], "triggers": triggers})
        causes |= {c.cause.value for c in candidates}
        assert all(e.split(":")[2] in rows[c.first_week - 1] for c in candidates for e in c.evidence_ids)
    assert causes == ({cause} if cause else set())
    if cause == "settlement_hold":
        assert sum(s.released_cents for s in flow.pg_settlements) == sum(s.held_cents for s in flow.pg_settlements) > 0


def _consent_client():
    now = datetime(2026, 11, 24, tzinfo=timezone.utc)
    return TestClient(mock_app(demo.FlowStore(AS_OF), bytes(32), lambda: now))


def test_usd_only_seller_consent_is_usd_only():
    client = _consent_client()
    req = dict(purpose="test", scopes=["account", "tax", "pg", "marketplace"])
    meta = dict(product_version="usd-v1", language="en", currency="USD")
    def post(seller, usd):
        return client.post("/consents", json=req | {"applicant_id": seller} | (meta if usd else {}))
    assert post("seller-snackbox-22", True).status_code == 201
    assert post("seller-snackbox-22", False).status_code in (400, 404, 422)
    assert post("seller-unknown-99", True).status_code in (400, 404, 422)


def test_advance_after_loan_diverts_top_platform_payouts():
    case = case_for("seller-snackbox-22")
    flow = postloan.generate_usd_postloan(case, AS_OF, 1001, loan_id="loan-usd", amount_cents=500_000,
                                          installment_cents=84_000)
    onset = flow.start + timedelta(days=14)
    assert flow.scenario is postloan.FlowScenario.ADVANCE_AFTER_LOAN
    naver_paid = [s for s in flow.pg_settlements if s.platform_code == "naver_smart_store" and s.settled_on >= onset]
    assert naver_paid  # the ledger keeps them
    assert not any(t.platform_code == "naver_smart_store" and t.booked_on >= onset for t in flow.transactions)
    adv = [t for t in flow.transactions if t.description == "Marketplace payout"]
    assert adv and all(t.platform_code is None and t.booked_on >= onset - timedelta(days=5) for t in adv)


def test_missed_debit_skips_first_installment_and_retries_a_week_later():
    from agents.repayment import repayment_debit
    from shared.krcalendar import add_business_days
    case = case_for("seller-petcare-16")
    flow = postloan.generate_usd_postloan(case, AS_OF, 1001, loan_id="loan-usd", amount_cents=500_000,
                                          installment_cents=84_000)
    assert flow.scenario is postloan.FlowScenario.MISSED_DEBIT
    debits = [t for t in flow.transactions if repayment_debit(t, "loan-usd")]
    first_due = postloan.due_dates(flow.start, postloan.POSTLOAN_DAYS)[0]
    assert [t.scheduled_item_key for t in debits] == [None, "i2", "i3", "i4", "i5", "i6"]
    retry = debits[0]
    assert retry.booked_on == add_business_days(first_due, postloan.USD_DEBIT_RETRY_BUSINESS_DAYS)
    assert retry.amount_cents == -84_000
    # 잔액은 건강하다: 출금 동의 문제일 뿐 자금 부족이 아니다.
    assert min(t.balance_after_cents for t in flow.transactions if t.booked_on >= first_due) > 84_000


def test_prior_year_orders_cover_loan_period_shifted_one_year():
    case = case_for("seller-campgear-23")
    flow = postloan.generate_usd_postloan(case, AS_OF, 1001, loan_id="loan-usd", amount_cents=500_000,
                                          installment_cents=84_000)
    days = {o.order_on for o in flow.prior_year_orders}
    assert min(days) >= flow.start - timedelta(days=21 + 364) and max(days) <= flow.end - timedelta(days=364)
    dec = sum(o.gross_cents for o in flow.prior_year_orders if o.order_on.month == 12)
    nov = sum(o.gross_cents for o in flow.prior_year_orders if o.order_on.month == 11)
    assert dec < nov  # autumn peak, December off-season shows in last year's record


def test_old_pg_flow_payload_without_prior_year_still_validates():
    from shared.contracts import USD_V1
    from shared.usd_source import UsdPgFlow
    flow = UsdPgFlow(**USD_V1.model_dump(), settlements=(), orders=())
    assert flow.prior_year_orders == ()


@pytest.mark.parametrize("seller", ["seller-snackbox-22", "seller-campgear-23", "seller-popup-29"])
def test_approved_scene_sellers_generate_stable_postloan(seller):
    # "stable" here means the flow is complete, not that the cause is STABLE: snackbox runs ADVANCE_AFTER_LOAN.
    flow = demo.FlowStore(AS_OF).usd_flow(seller, "loan", 500_000, 83_333, 6)
    assert flow is not None and len({t.booked_on.isocalendar()[1] for t in flow.transactions}) >= 13
    assert any(t.description == "AMALend loan repayment" for t in flow.transactions)


def test_load_applicants_resolve_to_usd_sellers():
    """부하 실행 신청자(load-*)도 USD 장부를 받는다. 예전에는 KRW 생성기로만 응답했다."""
    store = demo.FlowStore(AS_OF)
    assert set(LOAD_SELLERS) == {a.applicant_id for a in LOAD_GRID}
    assert not set(LOAD_SELLERS) & set(USD_SELLERS)
    for a in LOAD_GRID:
        case = store.usd_case(a.applicant_id)
        p = case.profile
        assert (p.currency, p.industry, p.region, p.business_age_months) == (
            "USD", a.industry, a.region, a.business_age_months)
        assert all(v.isascii() for v in (p.business_name, p.representative_name, p.region, p.industry))
    names = [store.usd_case(a.applicant_id).profile.business_name for a in LOAD_GRID]
    assert len(set(names)) == len(names)
    assert not set(names) & {s.business_name for s in USD_SELLERS.values()}
    assert store.usd_case("load-healthy-01") == store.usd_case("load-healthy-01")
    assert store.usd_case("load-unknown-99") is None


def test_load_applicant_consent_serves_usd_data_and_flow():
    client = _consent_client()
    body = dict(applicant_id="load-stress-03", purpose="load", scopes=["account", "pg"],
                product_version="usd-v1", language="en", currency="USD")
    res = client.post("/consents", json=body)
    assert res.status_code == 201, res.text
    auth = {"Authorization": "Bearer " + res.json()["token"]}
    profile = client.get("/mydata/profile", headers=auth).json()
    assert profile["currency"] == "USD" and profile["applicant_id"] == "load-stress-03"
    flow = {"loan_id": "load-loan", "amount_cents": 500000, "installment_cents": 84000}
    txns = client.get("/mydata/flow", params=flow, headers=auth)
    assert txns.status_code == 200 and any(t["loan_id"] == "load-loan" for t in txns.json())


@pytest.mark.parametrize("archetype,outcome", [("healthy", "eligible"), ("stress", "refer"), ("thin", "refer")])
def test_load_archetypes_keep_their_policy_signal(archetype, outcome):
    case = demo.FlowStore(AS_OF).usd_case(f"load-{archetype}-01")
    assert explain(underwrite(case).features, rules_for_version("usd-v1")).decision.decision == outcome


def test_business_reg_no_checksum():
    assert is_valid_brn("123-45-67891") and not is_valid_brn("123-45-67892")
    rng = random.Random(9)
    for _ in range(200):
        brn = business_reg_no(rng)
        assert is_valid_brn(brn) and 1 <= int(brn[4:6]) <= 79
    assert all(is_valid_brn(c.profile.business_reg_no) for c in cases().values())
