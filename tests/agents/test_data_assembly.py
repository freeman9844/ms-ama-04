from datetime import date

import pytest
from pydantic_core import to_jsonable_python

from agents.data_assembly import FLAG_AGENT_FALLBACK, SourceError, assemble, build_pseudonymizer, case_entities
from mockapis.demo import build_usd_cases
from mockapis.synth import generate_usd_case
from shared.contracts import USD_V1
from shared.pseudonymize import Pseudonymizer

KEY = b"p" * 32
ALL_SCOPES = ("account", "tax", "pg", "marketplace")
SOURCES = ("profile", "transactions", "tax", "pg", "marketplace")


@pytest.fixture(scope="module")
def cases():
    return build_usd_cases(date(2026, 11, 2))


class CaseApi:
    def __init__(self, case, failures=None, payloads=None):
        self.case = case
        self.failures = {k: list(v) for k, v in (failures or {}).items()}
        self.payloads = payloads or {}
        self.calls: list[str] = []

    def fetch(self, source, token, params=None):
        assert token == "tok"
        self.calls.append(source)
        if self.failures.get(source):
            raise SourceError(self.failures[source].pop(0))
        if source in self.payloads:
            return self.payloads[source]
        c = self.case
        data = {
            "profile": c.profile,
            "transactions": c.transactions,
            "tax": c.tax_filings,
            "pg": c.pg_settlements,
            "marketplace": c.marketplace,
        }
        return to_jsonable_python(data[source])


def run_assembly(case, *, scopes=ALL_SCOPES, **api_kwargs):
    api = CaseApi(case, **api_kwargs)
    result = assemble("app-1", scopes=scopes, token="tok", api=api, product=USD_V1)
    return result, api


def test_collects_every_consented_source_deterministically(cases):
    case = cases["seller-dailylook-01"]
    result, api = run_assembly(case)
    r = result.report
    assert (r["status"], r["missing_sources"], r["flags"]) == ("complete", [], [FLAG_AGENT_FALLBACK])
    assert (r["agent"], r["agent_assessment"], r["agent_error"], r["conversation_id"]) == (None, None, None, None)
    assert {s: v["fetched_by"] for s, v in r["sources"].items()} == dict.fromkeys(SOURCES, "safety_net")
    assert r["sources"]["transactions"]["records"] == len(case.transactions)
    assert result.data["marketplace"] == to_jsonable_python(case.marketplace)
    assert api.calls == list(SOURCES)


def _legacy_shape(value):
    """상품 태그 없이 원 단위 키를 쓰던 옛 응답 모양으로 바꾼다(다른 상품 응답 거절 확인용)."""
    if isinstance(value, dict):
        return {k.replace("_cents", "_krw"): _legacy_shape(v) for k, v in value.items()
                if k not in USD_V1.model_dump()}
    if isinstance(value, list):
        return [_legacy_shape(v) for v in value]
    return value


def test_usd_optional_marketplace_absence_is_not_a_wrong_product_response():
    seller = "seller-petfood-07"
    usd = generate_usd_case(seller, date(2026, 11, 24), 107)
    unavailable = CaseApi(usd, failures={"marketplace": [404] * 3})
    report = assemble("app-usd", scopes=ALL_SCOPES, token="tok", api=unavailable, product=USD_V1).report
    assert (report["status"], report["missing_sources"]) == ("complete", ["marketplace"])

    legacy_market = _legacy_shape(usd.marketplace.model_dump(mode="json"))
    mixed = CaseApi(usd, payloads={"marketplace": legacy_market})
    with pytest.raises(ValueError, match="marketplace"):
        assemble("app-usd", scopes=ALL_SCOPES, token="tok", api=mixed, product=USD_V1)


def test_unconsented_source_is_not_fetched_and_not_missing(cases):
    result, api = run_assembly(cases["seller-dailylook-01"], scopes=("account",))
    assert api.calls == ["profile", "transactions"]
    r = result.report
    assert (r["status"], r["missing_sources"]) == ("complete", [])
    assert not r["sources"]["tax"]["consented"] and not r["sources"]["marketplace"]["consented"]


def test_unavailable_source_is_retried_within_budget_then_missing(cases):
    result, api = run_assembly(cases["seller-dailylook-01"], failures={"pg": [503, 503, 503]})
    assert api.calls.count("pg") == 3
    r = result.report
    assert (r["status"], r["missing_sources"]) == ("complete", ["pg"])
    assert (r["sources"]["pg"]["attempts"], r["sources"]["pg"]["last_error"]) == (3, "unavailable")


def test_transient_failure_recovers_on_retry(cases):
    result, _ = run_assembly(cases["seller-dailylook-01"], failures={"transactions": [None]})
    t = result.report["sources"]["transactions"]
    assert (t["fetched"], t["attempts"], t["last_error"]) == (True, 2, None)


def test_missing_required_source_makes_application_incomplete(cases):
    result, _ = run_assembly(cases["seller-dailylook-01"], failures={"transactions": [503, 503, 503]})
    assert (result.report["status"], result.report["missing_sources"]) == ("incomplete", ["transactions"])


def test_consent_rejection_is_not_retried(cases):
    result, api = run_assembly(cases["seller-dailylook-01"], failures={"tax": [403]})
    assert api.calls.count("tax") == 1
    assert result.report["sources"]["tax"]["last_error"] == "consent_rejected"
    assert result.report["missing_sources"] == ["tax"]


def test_invalid_payload_is_rejected(cases):
    with pytest.raises(ValueError, match="usd-v1 source payload: transactions"):
        run_assembly(cases["seller-dailylook-01"], payloads={"transactions": [{"bad": 1}]})


def test_case_entities_registers_profile_and_names_and_matches_build_pseudonymizer(cases):
    case = cases["seller-dailylook-01"]
    entities = case_entities(case.profile, case.transactions)
    assert entities[case.profile.business_name] == "BIZNAME"
    assert entities[case.profile.representative_name] == "PERSON"
    assert entities[case.profile.business_reg_no] == "BIZNO"
    text = f"{case.profile.business_name} {case.profile.representative_name}"
    assert build_pseudonymizer(KEY, case.profile, case.transactions).mask(text) == Pseudonymizer(KEY, entities).mask(text)
    assert case_entities(None, []) == {}
