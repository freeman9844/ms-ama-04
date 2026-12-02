import re
from datetime import date

import pytest

from agents.evidence import build_catalog
from agents.features import compute_usd_underwriting
from mockapis.demo import build_usd_cases
from policy.engine import decision_payload, evaluate
from policy.rules import rules_for_version
from shared.contracts import EVIDENCE_ID_PATTERN, USD_V1

AS_OF = date(2026, 11, 2)
USD = USD_V1.model_dump()


def _inputs(applicant_id):
    case = build_usd_cases(AS_OF)[applicant_id]
    uw = compute_usd_underwriting(
        f"app-{applicant_id}", case.profile, case.transactions, case.tax_filings, as_of=AS_OF,
        requested_amount_cents=500_000, requested_tenor_months=6,
        pg_settlements=case.pg_settlements, marketplace=case.marketplace,
    )
    policy = decision_payload(evaluate(uw.features, rules_for_version("usd-v2")))
    return uw.features.model_dump(mode="json"), uw.signals, uw.monthly, policy


@pytest.fixture(scope="module")
def catalogs():
    return {a: build_catalog(*_inputs(a)) for a in ("seller-dailylook-01", "seller-mugshop-21")}


def test_catalog_exposes_features_signals_and_policy(catalogs):
    c = catalogs["seller-dailylook-01"]
    assert c["M:dscr"] == 7.449
    assert c["M:requested_amount_cents"] == 500_000
    assert c["M:avg_monthly_noi_cents"] == 635_300
    assert c["M:new_installment_cents"] == 85_289
    assert c["P:max_amount_cents"] == 500_000
    assert not [k for k in c if k.endswith("_krw")]


def test_catalog_monthly_series_and_seasonality_index(catalogs):
    c = catalogs["seller-dailylook-01"]
    revenues = [v for k, v in c.items() if k.startswith("S:") and k.endswith(":revenue_cents")]
    assert len(revenues) == 12 and c["S:2025-11:revenue_cents"] > 0
    assert "S:2026-10:debt_service_cents" in c
    indexes = [v for k, v in c.items() if k.endswith(":index")]
    assert abs(sum(indexes) / len(indexes) - 1) < 0.01


def test_catalog_includes_reason_code_observations(catalogs):
    c = catalogs["seller-mugshop-21"]
    assert (c["P:R002:observed"], c["P:R002:threshold"]) == (0.011, 1.0)
    assert c["P:R112:observed"] == 56
    assert c["P:max_amount_cents"] == 0


def test_catalog_requires_matching_usd_products():
    features, signals, monthly, policy = _inputs("seller-dailylook-01")
    with pytest.raises(ValueError, match="USD product"):
        build_catalog({"dscr": 1.2}, {}, [], policy)
    with pytest.raises(ValueError, match="differ"):
        build_catalog(features, signals, monthly, {"decision": "eligible", "reason_codes": []})


def test_all_catalog_ids_are_valid_evidence_ids(catalogs):
    for c in catalogs.values():
        assert all(re.fullmatch(EVIDENCE_ID_PATTERN, k) for k in c)
        assert all(isinstance(v, int | float) and not isinstance(v, bool) for v in c.values())
