import pytest
import yaml
from pydantic import ValidationError

from policy.engine import evaluate, explain
from policy.rules import (RULESETS_DIR, USD_CURRENT_RULES, UsdRuleSet, bundled_versions, current_usd_rules,
                          is_usd_rules, load_rules, parse_rules, published_hashes, rules_for_version, rules_sha256)
from shared.contracts import MKT_FEATURES, USD_V1, Decision, UsdPolicyDecision
from tests.policy.conftest import usd_features

USD_VERSIONS = ("usd-v1", "usd-v2")


def _codes(decision):
    return [r.code for r in decision.reason_codes]


def _data():
    return yaml.safe_load((RULESETS_DIR / "usd-v2.yaml").read_text(encoding="utf-8"))


def test_published_hashes_pin_every_bundled_yaml():
    assert set(published_hashes()) == set(bundled_versions())
    for v in bundled_versions():
        assert published_hashes()[v] == rules_sha256((RULESETS_DIR / f"{v}.yaml").read_bytes()), v


def test_usd_v2_monitor_values_match_former_basis_metrics():
    subs = {s.code: s.monitor for s in load_rules("usd-v2").substitutions}
    assert (subs["S003"].metric, subs["S003"].feature, subs["S003"].floor) == ("recon_ratio", "pg_reconciliation_ratio", 0.95)
    assert (subs["S005"].metric, subs["S005"].feature, subs["S005"].floor) == ("recon_ratio", "pg_reconciliation_ratio", 0.90)
    assert (subs["S004"].metric, subs["S004"].feature, subs["S004"].floor) == ("orders_vs_prior_year", None, 0.75)
    assert all(s.monitor is None for s in load_rules("usd-v1").substitutions)


def test_parse_rules_matches_load_rules_and_rejects_bad_metric():
    raw = (RULESETS_DIR / "usd-v2.yaml").read_bytes()
    assert parse_rules(raw) == load_rules("usd-v2")
    with pytest.raises(ValidationError):
        parse_rules(raw.replace(b"recon_ratio", b"mystery_ratio", 1))


def test_only_usd_rulesets_load():
    with pytest.raises(ValueError, match="v4"):
        load_rules("v4")
    assert load_rules("usd-v1").version == "usd-v1"
    assert load_rules("usd-v2").version == "usd-v2"


def test_rules_for_version_knows_only_usd_rulesets():
    assert sorted(p.stem for p in RULESETS_DIR.glob("*.yaml")) == list(bundled_versions()) == list(USD_VERSIONS)
    for v in USD_VERSIONS:
        assert rules_for_version(v).version == v
    assert rules_for_version("2026.11-v4") is None and rules_for_version(None) is None


@pytest.mark.parametrize("target", ["R002", "R003", "R900", "R901"])
def test_rejects_non_substitutable(target):
    data = _data()
    data["substitutions"][0]["replaces"] = target
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)


def test_rejects_knockout_substitution_with_pass():
    data = _data()
    data["substitutions"][0]["outcome"] = "pass"
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)


def test_rejects_unknown_replaces():
    data = _data()
    data["substitutions"][0]["replaces"] = "R999"
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)


def test_rejects_two_substitutions_for_one_rule():
    data = _data()
    data["substitutions"][1]["replaces"] = data["substitutions"][0]["replaces"]
    data["substitutions"][1]["outcome"] = "refer"
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)


def test_rejects_duplicate_substitution_code():
    data = _data()
    data["substitutions"][1]["code"] = "S001"
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)


def test_duplicate_codes_rejected():
    data = _data()
    data["refers"][0]["code"] = "R001"
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)


def test_reserved_code_rejected():
    data = _data()
    data["refers"][0]["code"] = "R900"
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)


def test_rate_bands_must_strictly_descend():
    data = _data()
    data["rate_bands"][1]["min_dscr"] = 2.0
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)


def test_unknown_field_rejected():
    data = _data()
    data["refers"][0]["field"] = "credit_score"
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)


def test_unknown_rules_version_rejected():
    data = _data() | {"version": "2026.11-v4"}
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)

def test_usd_v2_loads_with_new_rules_and_one_substitution_per_target():
    r = rules_for_version("usd-v2")
    assert isinstance(r, UsdRuleSet) and r.version == "usd-v2"
    assert {c.code: (c.field, c.op, c.threshold) for c in r.knockouts}["R004"] == ("tax_bank_match_ratio", "lt", 0.5)
    refers = {c.code: (c.field, c.op, c.threshold) for c in r.refers}
    assert refers["R111"] == ("mkt_cancel_rate_90d", "gt", 0.08)
    assert refers["R112"] == ("pg_advance_suspected_count", "gt", 0)
    assert refers["R113"] == ("pg_offset_rate_trend_pp", "gt", 3.0)
    subs = {s.code: (s.replaces, s.outcome) for s in r.substitutions}
    assert subs == {"S001": ("R001", "refer"), "S002": ("R104", "pass"), "S003": ("R103", "pass"),
                    "S004": ("R102", "pass"), "S005": ("R004", "refer")}
    assert r.limit_boost.substituted_max_amount_cents == 500_000
    assert set(r.alt_data_features) == {*MKT_FEATURES, "pg_reconciliation_ratio", "pg_top_platform_share",
        "pg_cash_conversion_days", "pg_advance_suspected_count", "pg_offset_rate_trend_pp"}
    assert all(c.message.isascii() for c in (*r.knockouts, *r.refers, *r.substitutions))


def test_usd_v1_is_unchanged_and_current_rules_map_to_v2():
    assert rules_for_version("usd-v1").alt_data_features is None
    assert current_usd_rules("usd-v1").version == "usd-v2"
    assert is_usd_rules("usd-v1") and is_usd_rules("usd-v2") and not is_usd_rules("2026.11-v4")
    assert is_usd_rules("usd-v9") and not is_usd_rules("2026.11-v4") and not is_usd_rules(None)


def test_load_rules_distinguishes_bad_pattern_from_missing_file():
    with pytest.raises(ValueError):
        load_rules("2026.11-v4")
    with pytest.raises(FileNotFoundError):
        load_rules("usd-v9")


def test_current_usd_rules_rejects_unknown_product_version(monkeypatch):
    with pytest.raises(ValueError, match="usd-v9"):
        current_usd_rules("usd-v9")
    monkeypatch.setitem(USD_CURRENT_RULES, "usd-v1", "2026.11-v4")
    with pytest.raises(ValueError):
        current_usd_rules("usd-v1")


def test_alt_data_features_must_be_optional_usd_fields():
    data = _data() | {"alt_data_features": ["dscr"]}
    with pytest.raises(ValidationError):
        UsdRuleSet.model_validate(data)


@pytest.mark.parametrize("version", USD_VERSIONS)
@pytest.mark.parametrize("kw", [{}, {"business_age_months": 11}, {"months_of_history": 5}, {"dscr": 0.99}])
def test_explain_matches_evaluate_across_versions(version, kw):
    rules = rules_for_version(version)
    f = usd_features(**kw)
    e = explain(f, rules)
    assert e.decision == evaluate(f, rules)
    assert e.rules_version == rules.version
    hits = [c.code for c in e.checks if c.result == "hit"]
    assert sorted(hits) == sorted(r.code for r in e.decision.reason_codes)


def test_explain_checks_cover_every_rule_plus_engine_codes():
    rules = rules_for_version("usd-v2")
    e = explain(usd_features(), rules)
    assert [c.code for c in e.checks] == [c.code for c in (*rules.knockouts, *rules.refers)] + ["R900", "R901"]
    assert {c.kind for c in e.checks if c.code in ("R900", "R901")} == {"engine"}
    assert {c.kind for c in e.checks if c.code in ("R001", "R002")} == {"knockout"}
    assert next(c for c in e.checks if c.code == "R104").kind == "refer"


def test_explain_limit_and_band_trace():
    rules = rules_for_version("usd-v2")
    e = explain(usd_features(requested_amount_cents=900_000, avg_monthly_inflow_cents=345_678, dscr=1.6), rules)
    lim = e.limit
    assert lim.inflow_cap_cents == 518_517
    assert lim.before_rounding_cents == 518_517 and lim.unit_cents == 10_000
    assert lim.limit_cents == 510_000 == e.decision.max_amount_cents
    assert e.band.bands == tuple((b.band, b.min_dscr) for b in rules.rate_bands) and e.band.band == "B"


def test_explain_r900_r901_hit():
    rules = rules_for_version("usd-v2")
    e = explain(usd_features(avg_monthly_inflow_cents=0, dscr=0.5), rules)
    by = {c.code: c for c in e.checks}
    assert by["R900"].result == "hit" and by["R900"].threshold == rules.product.min_amount_cents
    assert by["R901"].result == "hit" and by["R901"].threshold == rules.rate_bands[-1].min_dscr
    assert e.band.band is None and e.decision.max_amount_cents == 0


def test_explain_rejects_non_usd_features():
    with pytest.raises(ValueError):
        explain(usd_features().model_dump(), rules_for_version("usd-v2"))


@pytest.mark.parametrize("field,code,values,expected", [
    ("mkt_days_since_suspension", "R003", (89, 90, 91), (True, False, False)),
    ("mkt_return_rate_90d", "R109", (.1499, .15, .1501), (False, False, True)),
    ("mkt_rating", "R110", (3.99, 4, 4.01), (True, False, False)),
    ("pg_reconciliation_ratio", "R108", (.8999, .9, .9001), (True, False, False)),
])
def test_seller_risk_boundaries_and_missing_are_distinct(field, code, values, expected):
    rules = rules_for_version("usd-v2")
    for value, hit in zip(values, expected, strict=True):
        d = evaluate(usd_features(**{field: value}, mkt_pending_settlement_cents=500_000), rules)
        assert (code in _codes(d)) == hit
    checks = explain(usd_features(**{field: None}), rules).checks
    assert next(c for c in checks if c.code == code).result == "not_applied"


def test_v2_bank_only_strips_settlement_and_market_but_v1_keeps_settlement():
    f = usd_features(cash_buffer_days=6.0, pg_reconciliation_ratio=1.0, pg_cash_conversion_days=6.0,
                     pg_top_platform_share=0.6, mkt_tenure_months=30)
    v2 = explain(f, rules_for_version("usd-v2")).decision
    assert (v2.decision, v2.applied_substitutions) == ("eligible", ("S003",))
    assert (v2.cash_only.decision, {r.code for r in v2.cash_only.reason_codes}) == ("refer", {"R103"})
    v1 = explain(f, rules_for_version("usd-v1")).decision
    assert v1.cash_only.decision == "refer" and v1.applied_substitutions == ()


def test_monitor_basis_follows_applied_substitutions_with_monitor():
    f = usd_features(cash_buffer_days=6.0, pg_reconciliation_ratio=0.98, pg_cash_conversion_days=10.0)
    d = explain(f, rules_for_version("usd-v2")).decision
    assert d.applied_substitutions == ("S003",)
    assert [m.model_dump() for m in d.monitor_basis] == [
        {"code": "S003", "metric": "recon_ratio", "feature": "pg_reconciliation_ratio", "floor": 0.95}]
    # usd-v1과 대체가 없는 판정은 모니터링 기준이 없다
    assert explain(f, rules_for_version("usd-v1")).decision.monitor_basis == ()
    assert explain(usd_features(), rules_for_version("usd-v2")).decision.monitor_basis == ()


def test_s005_refers_tax_gap_and_caps_limit():
    f = usd_features(tax_bank_match_ratio=0.4, pg_reconciliation_ratio=1.0, mkt_tenure_months=20,
                     requested_amount_cents=1_000_000)
    d = explain(f, rules_for_version("usd-v2")).decision
    assert (d.decision, {r.code for r in d.reason_codes}, d.max_amount_cents) == ("refer", {"S005"}, 500_000)
    assert d.cash_only.decision == "ineligible" and {r.code for r in d.cash_only.reason_codes} == {"R004"}


def test_v2_without_alt_data_has_no_cash_only_and_no_substitution():
    f = usd_features(cash_buffer_days=6.0)  # pg_*, mkt_* 모두 None
    d = explain(f, rules_for_version("usd-v2")).decision
    assert d.cash_only is None and d.applied_substitutions == ()
    assert {r.code for r in d.reason_codes} == {"R103"}


@pytest.mark.parametrize("field,code,values,expected", [
    ("mkt_cancel_rate_90d", "R111", (.0799, .08, .0801), (False, False, True)),
    ("pg_advance_suspected_count", "R112", (0, 1), (False, True)),
    ("pg_offset_rate_trend_pp", "R113", (2.99, 3.0, 3.01), (False, False, True)),
])
def test_usd_v2_alt_data_refer_boundaries(field, code, values, expected):
    for value, hit in zip(values, expected, strict=True):
        d = explain(usd_features(**{field: value}), rules_for_version("usd-v2")).decision
        assert (code in _codes(d)) == hit, (field, value)


@pytest.mark.parametrize("overrides,applied", [
    ({"pg_reconciliation_ratio": .98, "pg_cash_conversion_days": 10.0}, True),
    ({"pg_reconciliation_ratio": .9799, "pg_cash_conversion_days": 10.0}, False),
    ({"pg_reconciliation_ratio": .98, "pg_cash_conversion_days": 10.01}, False),
])
def test_s003_waives_thin_cash_buffer_only_at_threshold(overrides, applied):
    d = explain(usd_features(cash_buffer_days=6.0, **overrides), rules_for_version("usd-v2")).decision
    assert ("S003" in d.applied_substitutions) == applied
    assert ("R103" in _codes(d)) != applied


@pytest.mark.parametrize("overrides,applied", [
    ({"mkt_tenure_months": 24, "mkt_review_count": 300, "mkt_rating": 4.5}, True),
    ({"mkt_tenure_months": 23, "mkt_review_count": 300, "mkt_rating": 4.5}, False),
    ({"mkt_tenure_months": 24, "mkt_review_count": 299, "mkt_rating": 4.5}, False),
    ({"mkt_tenure_months": 24, "mkt_review_count": 300, "mkt_rating": 4.49}, False),
])
def test_s004_explains_volatility_only_at_threshold(overrides, applied):
    d = explain(usd_features(revenue_volatility=0.6, **overrides), rules_for_version("usd-v2")).decision
    assert ("S004" in d.applied_substitutions) == applied
    assert ("R102" in _codes(d)) != applied


def test_usd_decision_accepts_v1_payload_without_new_fields():
    stored = {**USD_V1.model_dump(), "application_id": "a", "decision": "eligible", "max_amount_cents": 500000,
              "rate_band": "A", "reason_codes": [], "rules_version": "usd-v1"}
    assert UsdPolicyDecision.model_validate(stored).applied_substitutions == ()


# 대체(S001·S002)·한도 산식(엔진 117~144행)을 usd-v2 규칙셋으로 확인한다. 마켓 이력이 탄탄한 셀러.
SELLER = dict(mkt_tenure_months=24, mkt_rating=4.7, mkt_review_count=500, mkt_return_rate_90d=0.03,
              mkt_cancel_rate_90d=0.02, mkt_pending_settlement_cents=200_000)


def _v2(**kw):
    return explain(usd_features(**kw), rules_for_version("usd-v2"))


def test_s001_turns_r001_knockout_into_refer_and_caps_limit():
    e = _v2(months_of_history=4, business_age_months=8, requested_amount_cents=800_000,
            avg_monthly_inflow_cents=600_000, **SELLER)
    d = e.decision
    assert d.decision is Decision.REFER and _codes(d) == ["S001"]
    s001 = d.reason_codes[0]
    assert (s001.field, s001.observed, s001.threshold) == ("mkt_tenure_months", 24.0, 18.0)
    assert next(c for c in e.checks if c.code == "R001").result == "substituted"
    assert next(c for c in e.checks if c.code == "R104").result == "substituted"
    assert d.applied_substitutions == ("S001", "S002")
    assert all(t.applied and t.blocked_by == () for t in e.substitutions if t.target_hit)
    assert e.limit.before_rounding_cents == 500_000 == e.limit.substituted_cap_cents == d.max_amount_cents
    assert d.cash_only.decision is Decision.INELIGIBLE and set(_codes(d.cash_only)) == {"R001", "R104"}


def test_r002_blocks_substitution():
    e = _v2(months_of_history=4, dscr=0.9, **SELLER)
    s = next(t for t in e.substitutions if t.code == "S001")
    assert s.conditions_met and not s.applied and s.blocked_by == ("R002", "R901")
    assert {c.kind for c in s.conditions} == {"substitution"} and {c.result for c in s.conditions} == {"hit"}
    assert next(c for c in e.checks if c.code == "R001").result == "hit"
    assert {"R001", "R002"} <= set(_codes(e.decision)) and e.decision.applied_substitutions == ()
    assert e.limit.substituted_cap_cents is None


def test_substitution_needs_all_condition_values():
    e = _v2(months_of_history=4, **(SELLER | {"mkt_return_rate_90d": None}))
    s = next(t for t in e.substitutions if t.code == "S001")
    assert s.target_hit and not s.conditions_met and not s.applied and s.blocked_by == ()
    assert next(c for c in s.conditions if c.field == "mkt_return_rate_90d").result == "not_applied"
    assert e.decision.decision is Decision.INELIGIBLE and "R001" in _codes(e.decision)


def test_s002_waives_r104_without_reason():
    d = _v2(business_age_months=8, **SELLER).decision
    assert d.decision is Decision.ELIGIBLE and d.reason_codes == () and d.applied_substitutions == ("S002",)
    assert d.cash_only.decision is Decision.REFER and _codes(d.cash_only) == ["R104"]


def test_r900_cancels_tentative_substitution():
    e = _v2(months_of_history=4, business_age_months=8, requested_amount_cents=800_000,
            avg_monthly_inflow_cents=3_000, **(SELLER | {"mkt_pending_settlement_cents": 0}))
    s001 = next(t for t in e.substitutions if t.code == "S001")
    assert s001.target_hit and s001.conditions_met and not s001.applied and s001.blocked_by == ("R900",)
    d = e.decision
    assert d.decision is Decision.INELIGIBLE and d.max_amount_cents == 0
    assert "R900" in _codes(d) and "S001" not in _codes(d) and d.applied_substitutions == ()
    assert next(c for c in e.checks if c.code == "R001").result == "hit"


@pytest.mark.parametrize("avg,requested,limit", [
    (234_567, 400_000, 350_000),  # 유입 상한 351_850을 1만 센트 단위로 내림
    (1_000_000, 800_000, 800_000),  # 신청액이 상한
    (400_000, 1_000_000, 600_000),  # 유입 상한이 상한
    (1_000_000, 1_000_000, 1_000_000),  # 상품 최대
])
def test_limit_capped_and_rounded(avg, requested, limit):
    e = _v2(avg_monthly_inflow_cents=avg, requested_amount_cents=requested)
    assert e.decision.max_amount_cents == e.limit.limit_cents == limit
    assert e.limit.limit_cents % e.limit.unit_cents == 0


def test_limit_below_product_min_is_r900():
    d = _v2(avg_monthly_inflow_cents=3_000).decision
    assert d.decision is Decision.INELIGIBLE and _codes(d) == ["R900"]


def test_settlement_cap_raises_limit():
    e = _v2(avg_monthly_inflow_cents=200_000, requested_amount_cents=500_000, mkt_pending_settlement_cents=500_000)
    assert e.limit.inflow_cap_cents == 300_000 and e.limit.settlement_cap_cents == 400_000
    assert e.limit.pending_settlement_ratio == 0.8 and e.limit.substituted_cap_cents is None
    assert e.decision.max_amount_cents == 400_000
    assert e.decision.cash_only.max_amount_cents == 300_000


def test_reason_carries_observed_and_threshold():
    r002 = _v2(dscr=0.8).decision.reason_codes[0]
    assert (r002.code, r002.field, r002.observed, r002.threshold) == ("R002", "dscr", 0.8, 1.0)
