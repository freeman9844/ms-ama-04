from datetime import date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from shared.contracts import (
    AlertCause,
    AlertSignal,
    EarlyWarningAlert,
    Claim,
    ConsentGrant,
    ConsentScope,
    CreditAssessment,
    Decision,
    MKT_FEATURES,
    OfficerCheck,
    ReasonCode,
    Recommendation,
    ReviewOutcome,
    StorePenalty,
    USD_V1,
    UsdCashFlowFeatures,
    UsdPolicyDecision,
    UsdTransaction,
    score_in_band,
)
from shared.usd_source import UsdMarketplace, UsdOrderDay, UsdPgFlow, UsdProfile, UsdSettlement, UsdStorePlatform

KST = timezone(timedelta(hours=9))
T0 = datetime(2026, 10, 1, 9, 0, tzinfo=KST)


def _grant(**kw):
    base = dict(
        consent_id="c1",
        applicant_id="a1",
        scopes=frozenset({ConsentScope.ACCOUNT}),
        purpose="loan-application",
        granted_at=T0,
        expires_at=T0 + timedelta(days=30),
    )
    base.update(kw)
    return ConsentGrant(**base)


def _features(**kw):
    base = dict(
        **USD_V1.model_dump(),
        application_id="app-1",
        months_of_history=12,
        avg_monthly_inflow_cents=2_000_000,
        dscr=1.8,
        cash_buffer_days=30.0,
        revenue_volatility=0.2,
        tax_bank_match_ratio=0.95,
        requested_amount_cents=500_000,
        requested_tenor_months=6,
        industry="Cafe",
        region="Seoul",
        business_age_months=38,
    )
    base.update(kw)
    return UsdCashFlowFeatures(**base)


def test_contracts_are_frozen():
    g = _grant()
    with pytest.raises(ValidationError):
        g.purpose = "other"


def test_extra_fields_forbidden():
    with pytest.raises(ValidationError):
        _grant(unexpected="x")


def test_schema_version_must_be_1():
    with pytest.raises(ValidationError):
        _grant(schema_version="2")


def test_consent_requires_at_least_one_scope():
    with pytest.raises(ValidationError):
        _grant(scopes=frozenset())


def test_consent_requires_aware_datetimes():
    with pytest.raises(ValidationError):
        _grant(granted_at=datetime(2026, 10, 1, 9, 0))


def test_consent_expiry_must_follow_grant():
    with pytest.raises(ValidationError):
        _grant(expires_at=T0)


def test_business_reg_no_format():
    ok = UsdProfile(
        **USD_V1.model_dump(),
        applicant_id="a1",
        business_name="Seongsu Coffee Lab",
        business_reg_no="123-45-67890",
        representative_name="Minsu Kim",
        industry="Cafe",
        region="Seoul",
        business_age_months=38,
    )
    assert ok.business_reg_no == "123-45-67890"
    with pytest.raises(ValidationError):
        UsdProfile(**{**ok.model_dump(), "business_reg_no": "1234567890"})


def test_transaction_amount_nonzero_and_type_code_literal():
    t = UsdTransaction(
        **USD_V1.model_dump(),
        txn_id="t1",
        booked_on=date(2026, 9, 1),
        amount_cents=-50_000,
        balance_after_cents=1_000_000,
        description="Rent",
        txn_type_code="AUTO_DEBIT",
    )
    assert t.amount_cents == -50_000
    with pytest.raises(ValidationError):
        UsdTransaction(**{**t.model_dump(), "amount_cents": 0})
    with pytest.raises(ValidationError):
        UsdTransaction(**{**t.model_dump(), "txn_type_code": "CASH"})


def _settlement(**kw):
    return UsdSettlement(**USD_V1.model_dump(), settled_on=date(2026, 9, 7), platform_code="coupang", **kw)


def test_pg_settlement_net_must_equal_gross_minus_fee():
    _settlement(gross_cents=1000, fee_cents=68, net_cents=932)
    with pytest.raises(ValidationError):
        _settlement(gross_cents=1000, fee_cents=68, net_cents=1000)


def test_pg_settlement_net_subtracts_deduction():
    s = _settlement(gross_cents=1000, fee_cents=68, deduction_cents=30, net_cents=902)
    assert s.deduction_cents == 30
    assert _settlement(gross_cents=1000, fee_cents=68, net_cents=932).deduction_cents == 0
    with pytest.raises(ValidationError):
        _settlement(gross_cents=1000, fee_cents=68, deduction_cents=30, net_cents=932)
    with pytest.raises(ValidationError):
        _settlement(gross_cents=1000, fee_cents=68, deduction_cents=-1, net_cents=933)


def test_features_reject_nan_inf_and_ranges():
    with pytest.raises(ValidationError):
        _features(dscr=float("nan"))
    with pytest.raises(ValidationError):
        _features(cash_buffer_days=float("inf"))
    with pytest.raises(ValidationError):
        _features(tax_bank_match_ratio=1.2)
    with pytest.raises(ValidationError):
        _features(requested_amount_cents=0)
    with pytest.raises(ValidationError):
        _features(requested_tenor_months=13)
    with pytest.raises(ValidationError):
        _features(requested_tenor_months=2)
    # 이전 상품(3~6개월) 저장 자료도 읽는다.
    assert _features(requested_tenor_months=3).requested_tenor_months == 3


def test_policy_decision_invariants():
    reason = ReasonCode(code="R002", message="DSCR 미달", field="dscr", observed=0.8, threshold=1.0)
    UsdPolicyDecision(
        **USD_V1.model_dump(),
        application_id="app-1",
        decision=Decision.INELIGIBLE,
        max_amount_cents=0,
        rate_band=None,
        reason_codes=(reason,),
        rules_version="usd-v2",
    )
    # INELIGIBLE인데 한도가 있으면 거부
    with pytest.raises(ValidationError):
        UsdPolicyDecision(
            **USD_V1.model_dump(),
            application_id="app-1",
            decision=Decision.INELIGIBLE,
            max_amount_cents=100_000,
            rate_band=None,
            reason_codes=(reason,),
            rules_version="usd-v2",
        )
    # ELIGIBLE인데 밴드가 없으면 거부
    with pytest.raises(ValidationError):
        UsdPolicyDecision(
            **USD_V1.model_dump(),
            application_id="app-1",
            decision=Decision.ELIGIBLE,
            max_amount_cents=500_000,
            rate_band=None,
            reason_codes=(),
            rules_version="usd-v2",
        )
    # REFER인데 사유가 없으면 거부
    with pytest.raises(ValidationError):
        UsdPolicyDecision(
            **USD_V1.model_dump(),
            application_id="app-1",
            decision=Decision.REFER,
            max_amount_cents=500_000,
            rate_band="B",
            reason_codes=(),
            rules_version="usd-v2",
        )


def test_reason_code_pattern():
    with pytest.raises(ValidationError):
        ReasonCode(code="X1", message="m")


def _assessment(**kw):
    base = dict(
        schema_version="2",
        application_id="app-1",
        recommendation=Recommendation.APPROVE,
        summary="현금흐름이 안정적이다.",
        claims=(Claim(text="DSCR 3.80", metric_ids=("M:dscr",)),),
        counterfactuals=(),
        review=ReviewOutcome(passed=True, rounds=1),
        models={"analyst": "gpt-5.4", "reviewer": "gpt-5.4-mini"},
    )
    base.update(kw)
    return CreditAssessment(**base)


def test_credit_assessment_round_trip():
    a = _assessment()
    assert a.schema_version == "2"
    assert CreditAssessment.model_validate_json(a.model_dump_json()) == a


def test_claim_requires_evidence_and_known_id_shape():
    with pytest.raises(ValidationError):
        Claim(text="근거 없는 주장")
    with pytest.raises(ValidationError):
        Claim(text="x", metric_ids=("dscr",))
    assert Claim(text="x", txn_ids=("seller-dailylook-01-00012",)).metric_ids == ()


def test_v2_rejects_legacy_amount_and_conditional_recommendation():
    with pytest.raises(ValidationError):
        _assessment(proposed_structure=None)
    with pytest.raises(ValidationError):
        _assessment(recommendation="conditional")


def test_v2_contract_cannot_represent_unreviewed_opinion():
    with pytest.raises(ValidationError):
        _assessment(review=ReviewOutcome(passed=False, rounds=1, issues=("근거 부족",)))


def test_failed_review_needs_issues():
    with pytest.raises(ValidationError):
        _assessment(review=ReviewOutcome(passed=False, rounds=3))
    with pytest.raises(ValidationError):
        ReviewOutcome(passed=True, rounds=4)


def test_officer_check_needs_evidence_and_bounded_text():
    OfficerCheck(text="선정산 계약서를 확인한다.", metric_ids=("M:pg_advance_share",))
    for bad in (
        {"text": "x", "metric_ids": ()},
        {"text": "", "metric_ids": ("M:pg_hhi",)},
        {"text": "가" * 201, "metric_ids": ("M:pg_hhi",)},
        {"text": "x", "metric_ids": ("pg_hhi",)},
    ):
        with pytest.raises(ValidationError):
            OfficerCheck(**bad)


def test_credit_assessment_officer_checks_default_and_limit():
    legacy = _assessment().model_dump(mode="json", exclude={"officer_checks"})
    assert CreditAssessment.model_validate(legacy).officer_checks == ()
    check = OfficerCheck(text="확인", metric_ids=("M:pg_hhi",))
    assert _assessment(officer_checks=(check,) * 3).officer_checks[2].supported is None
    with pytest.raises(ValidationError):
        _assessment(officer_checks=(check,) * 4)


@pytest.mark.parametrize("rec,score,ok", [
    ("approve", 70, True), ("approve", 69, False), ("approve", 100, True),
    ("refer", 40, True), ("refer", 69, True), ("refer", 39, False), ("refer", 70, False),
    ("decline", 0, True), ("decline", 39, True), ("decline", 40, False),
    ("approve", True, False), ("refer", 50.0, False), ("unknown", 50, False),
])
def test_score_in_band(rec, score, ok):
    assert score_in_band(rec, score) is ok


def test_assessment_score_optional_and_band_checked():
    assert _assessment(recommendation="refer").approval_score is None
    assert _assessment(recommendation="refer", approval_score=55).approval_score == 55
    for bad in (101, -1, 75, True):
        with pytest.raises(ValidationError):
            _assessment(recommendation="refer", approval_score=bad)


def _signal(**kw):
    base = dict(kind="loan_stacking", text="3주차 고금리 상환 2건", metric_ids=("W:3:high_cost_lender",), txn_ids=())
    return AlertSignal(**(base | kw))


def _alert(**kw):
    base = dict(
        alert_id="loan-1:w3",
        loan_id="loan-1",
        week=3,
        as_of=date(2026, 11, 21),
        severity="high",
        summary="대부업 상환이 새로 생겼다",
        signals=(_signal(),),
        recommended_action="hardship_review",
        triggers=("new_debt",),
        models={"investigator": "gpt-5.4"},
    )
    return EarlyWarningAlert(**(base | kw))


def test_weekly_and_baseline_ids_are_evidence_ids():
    assert _signal(metric_ids=("W:3:revenue", "B:index:01")).metric_ids == ("W:3:revenue", "B:index:01")
    with pytest.raises(ValidationError):
        _signal(metric_ids=("X:3:revenue",))


def test_alert_signal_needs_evidence_and_known_kind():
    with pytest.raises(ValidationError):
        _signal(metric_ids=(), txn_ids=())
    with pytest.raises(ValidationError):
        _signal(kind="gut_feeling")


def test_early_warning_alert_round_trip_and_invariants():
    alert = _alert()
    assert EarlyWarningAlert.model_validate_json(alert.model_dump_json()) == alert
    with pytest.raises(ValidationError):
        _alert(signals=())
    with pytest.raises(ValidationError):
        _alert(severity="high", recommended_action="monitor")
    with pytest.raises(ValidationError):
        _alert(week=0)


def test_alert_cause_values():
    assert [c.value for c in AlertCause] == [
        "sales_slump", "settlement_hold", "return_spike", "cost_surge", "high_cost_borrowing", "settlement_assigned"]


def test_ledger_signal_kinds_accepted():
    for kind in ("settlement_hold", "return_spike", "cost_surge"):
        assert _signal(kind=kind).kind == kind


def test_old_alert_json_has_no_cause():
    a = _alert()
    assert a.primary_cause is None and a.secondary_causes == ()


def test_secondary_causes_rules():
    ok = _alert(primary_cause="settlement_hold", secondary_causes=("high_cost_borrowing",))
    assert ok.secondary_causes == (AlertCause.HIGH_COST_BORROWING,)
    assert EarlyWarningAlert.model_validate_json(ok.model_dump_json()) == ok
    for bad in (
        {"primary_cause": "settlement_hold", "secondary_causes": ("settlement_hold",)},  # 주원인 중복
        {"primary_cause": None, "secondary_causes": ("cost_surge",)},  # 주원인 없이 부원인
        {"primary_cause": "sales_slump", "secondary_causes": ("cost_surge", "return_spike", "settlement_hold")},  # 3개
    ):
        with pytest.raises(ValidationError):
            _alert(**bad)


def test_pg_settlement_hold_and_release():
    held = _settlement(gross_cents=1000, fee_cents=100, deduction_cents=30, held_cents=870, net_cents=0)
    rel = _settlement(gross_cents=0, fee_cents=0, released_cents=870, net_cents=870)
    assert held.net_cents == 0 and rel.net_cents == 870
    old = UsdSettlement.model_validate({**USD_V1.model_dump(), "settled_on": "2026-11-20", "platform_code": "coupang",
                                        "gross_cents": 1000, "fee_cents": 100, "net_cents": 900})
    assert old.held_cents == old.released_cents == 0
    with pytest.raises(ValidationError):
        _settlement(gross_cents=1000, fee_cents=100, held_cents=900, net_cents=900)


def test_pg_flow_round_trip():
    day = UsdOrderDay(**USD_V1.model_dump(), order_on=date(2026, 11, 2), platform_code="coupang", gross_cents=500,
                      returns_cents=20)
    flow = UsdPgFlow(**USD_V1.model_dump(), settlements=(), orders=(day,))
    assert UsdPgFlow.model_validate_json(flow.model_dump_json()) == flow


def test_cash_flow_features_v3_fields_optional_and_bounded():
    f = _features()
    assert (f.revenue_trend_ratio, f.high_cost_lender_count, f.pg_reconciliation_ratio, f.pg_top_platform_share) == (None,) * 4
    with pytest.raises(ValidationError):
        f.model_validate(f.model_dump() | {"pg_top_platform_share": 1.2})
    with pytest.raises(ValidationError):
        f.model_validate(f.model_dump() | {"high_cost_lender_count": -1})


PLATFORM = dict(
    **USD_V1.model_dump(),
    platform_code="coupang",
    opened_on=date(2023, 3, 1),
    rating=4.6,
    review_count=320,
    orders_90d=900,
    gross_90d_cents=4_500_000,
    cancel_90d_cents=100_000,
    return_90d_cents=200_000,
    seller_grade="Gold",
    pending_settlement_cents=500_000,
    assigned_pending_cents=0,
)

ELIGIBLE = dict(
    **USD_V1.model_dump(),
    application_id="app-1",
    decision=Decision.ELIGIBLE,
    max_amount_cents=500_000,
    rate_band="B",
    reason_codes=(),
    rules_version="usd-v2",
)


def test_marketplace_scope_and_store_round_trip():
    assert ConsentScope.MARKETPLACE == "marketplace"
    store = UsdMarketplace(
        **USD_V1.model_dump(),
        as_of=date(2026, 11, 1),
        platforms=(UsdStorePlatform(**PLATFORM),),
        penalties=(StorePenalty(platform="coupang", occurred_on=date(2026, 10, 1), kind="warning"),),
    )
    assert UsdMarketplace.model_validate_json(store.model_dump_json()) == store


def test_marketplace_store_rejects_free_text_penalty_reason():
    with pytest.raises(ValidationError):
        StorePenalty(platform="쿠팡", occurred_on=date(2026, 10, 1), kind="suspension", reason="x")
    with pytest.raises(ValidationError):
        StorePenalty(platform="쿠팡", occurred_on=date(2026, 10, 1), kind="fine")


def test_store_platform_rating_range():
    with pytest.raises(ValidationError):
        UsdStorePlatform(**PLATFORM | {"rating": 5.1})


def test_features_mkt_fields_default_none_and_strict():
    f = _features()
    assert all(getattr(f, k) is None for k in MKT_FEATURES) and len(MKT_FEATURES) == 7
    with pytest.raises(ValidationError):
        _features(mkt_rating="4.5")
    with pytest.raises(ValidationError):
        _features(mkt_cancel_rate_90d=1.1)


def test_reason_code_accepts_substitution_code():
    assert ReasonCode(code="S001", message="m").code == "S001"
    with pytest.raises(ValidationError):
        ReasonCode(code="X001", message="m")


def test_policy_decision_cash_only_optional():
    d = UsdPolicyDecision(**ELIGIBLE)
    assert d.cash_only is None
    d2 = UsdPolicyDecision(
        **ELIGIBLE,
        cash_only={**USD_V1.model_dump(), "decision": "ineligible", "max_amount_cents": 0,
                   "reason_codes": [{"code": "R001", "message": "m"}]},
    )
    assert d2.cash_only.decision is Decision.INELIGIBLE


def test_usd_rules_version_is_a_pattern():
    for ok in ("usd-v1", "usd-v2", "usd-v3", "usd-v12"):
        assert UsdPolicyDecision(**{**ELIGIBLE, "rules_version": ok}).rules_version == ok
    for bad in ("v4", "2026.11-v4", "usd-v", "USD-v3"):
        with pytest.raises(ValidationError):
            UsdPolicyDecision(**{**ELIGIBLE, "rules_version": bad})


def test_monitor_basis_defaults_empty_and_round_trips():
    assert UsdPolicyDecision(**ELIGIBLE).monitor_basis == ()
    basis = {"code": "S003", "metric": "recon_ratio", "feature": "pg_reconciliation_ratio", "floor": 0.95}
    d = UsdPolicyDecision(**ELIGIBLE, monitor_basis=[basis])
    assert d.model_dump(mode="json")["monitor_basis"] == [basis]


def test_rules_sha256_is_optional_hex64():
    assert UsdPolicyDecision(**ELIGIBLE).rules_sha256 is None  # 해시가 없던 이전 판정도 그대로 검증된다
    assert UsdPolicyDecision(**ELIGIBLE, rules_sha256="a" * 64).rules_sha256 == "a" * 64
    for bad in ("a" * 63, "A" * 64, "g" * 64):
        with pytest.raises(ValidationError):
            UsdPolicyDecision(**ELIGIBLE, rules_sha256=bad)

