import pytest
import yaml
from pydantic import ValidationError

from policy.engine import evaluate, explain
from policy.rules import (RULESETS_DIR, USD_CURRENT_RULES, UsdRuleSet, current_usd_rules, is_usd_rules, load_rules,
                          rules_for_version)
from shared.contracts import MKT_FEATURES, USD_V1, UsdPolicyDecision
from tests.policy.conftest import usd_features

USD_VERSIONS = ("usd-v1", "usd-v2")


def _codes(decision):
    return [r.code for r in decision.reason_codes]


def _data():
    return yaml.safe_load((RULESETS_DIR / "usd-v2.yaml").read_text(encoding="utf-8"))


def test_only_usd_rulesets_load():
    with pytest.raises(ValueError, match="v4"):
        load_rules("v4")
    assert load_rules("usd-v1").version == "usd-v1"
    assert load_rules("usd-v2").version == "usd-v2"


def test_rules_for_version_knows_only_usd_rulesets():
    assert sorted(p.stem for p in RULESETS_DIR.glob("*.yaml")) == list(USD_VERSIONS)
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
    assert set(r.alt_data_features) == {*(k for k in MKT_FEATURES if k != "mkt_pending_settlement_krw"),
        "mkt_pending_settlement_cents", "pg_reconciliation_ratio", "pg_top_platform_share",
        "pg_cash_conversion_days", "pg_advance_suspected_count", "pg_offset_rate_trend_pp"}
    assert all(c.message.isascii() for c in (*r.knockouts, *r.refers, *r.substitutions))


def test_usd_v1_is_unchanged_and_current_rules_map_to_v2():
    assert rules_for_version("usd-v1").alt_data_features is None
    assert current_usd_rules("usd-v1").version == "usd-v2"
    assert is_usd_rules("usd-v1") and is_usd_rules("usd-v2") and not is_usd_rules("2026.11-v4")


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
