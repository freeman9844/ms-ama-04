import importlib
import sys

import pytest
from fastapi.testclient import TestClient

from policy import store as store_mod
from policy.app import create_app
from policy.store import RulesIntegrityError, RulesUnavailable
from shared.contracts import UsdPolicyDecision
from tests.policy.conftest import usd_features_payload


@pytest.fixture
def client():
    return TestClient(create_app())


def test_usd_application_is_judged_with_current_usd_rules(client):
    body = client.post("/v1/decisions", json=usd_features_payload()).json()
    assert body["rules_version"] == "usd-v2" and "applied_substitutions" in body


def test_decision_carries_rules_sha256(client):
    from policy.rules import RULESETS_DIR, rules_sha256

    body = client.post("/v1/decisions", json=usd_features_payload()).json()
    assert body["rules_sha256"] == rules_sha256((RULESETS_DIR / "usd-v2.yaml").read_bytes())
    UsdPolicyDecision.model_validate(body)


def _raise(exc):
    def fail(self, *args, **kwargs):
        raise exc
    return fail


def test_healthz_reports_source_and_stale(client):
    assert client.get("/healthz").json() == {"status": "ok", "rules_version": "usd-v2",
                                             "rules_source": "bundled", "rules_stale": False}


def test_healthz_is_200_with_null_version_when_rules_unavailable(client, monkeypatch):
    monkeypatch.setattr(store_mod.RuleStore, "current", _raise(RulesUnavailable("down")))
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json()["rules_version"] is None and r.json()["status"] == "ok"


@pytest.mark.parametrize("exc", [RulesUnavailable("down"), RulesIntegrityError("sha")])
def test_rules_failure_returns_503(client, monkeypatch, exc):
    monkeypatch.setattr(store_mod.RuleStore, "current", _raise(exc))
    r = client.post("/v1/decisions", json=usd_features_payload())
    assert (r.status_code, r.json()) == (503, {"code": "rules_unavailable"})


def test_unknown_product_stays_400_even_with_invalid_features(client):
    r = client.post("/v1/decisions", json={**usd_features_payload(), "product_version": "usd-v9", "dscr": -1})
    assert r.status_code == 400 and r.json()["code"] == "unsupported_product_version"


def test_decision_carries_monitor_basis_for_applied_substitutions(client):
    payload = usd_features_payload(cash_buffer_days=6.0, pg_reconciliation_ratio=0.98, pg_cash_conversion_days=10.0)
    body = client.post("/v1/decisions", json=payload).json()
    assert body["applied_substitutions"] == ["S003"]
    assert body["monitor_basis"] == [{"code": "S003", "metric": "recon_ratio",
                                      "feature": "pg_reconciliation_ratio", "floor": 0.95}]


def test_decision_roundtrip(client):
    r = client.post("/v1/decisions", json=usd_features_payload())
    assert r.status_code == 200
    d = UsdPolicyDecision.model_validate(r.json())
    assert d.decision == "eligible"
    assert d.rules_version == "usd-v2"


def test_ineligible_response_shape(client):
    body = client.post("/v1/decisions", json=usd_features_payload(months_of_history=3)).json()
    assert body["decision"] == "ineligible"
    assert body["max_amount_cents"] == 0
    assert body["rate_band"] is None
    assert [c["code"] for c in body["reason_codes"]] == ["R001"]


@pytest.mark.parametrize("version", [None, "2026.11-v4", "usd-v9", 1])
def test_other_product_versions_are_400(client, version):
    body = {k: v for k, v in usd_features_payload().items() if k != "product_version"}
    if version is not None:
        body["product_version"] = version
    r = client.post("/v1/decisions", json=body)
    assert r.status_code == 400 and r.json()["code"] == "unsupported_product_version"


def test_krw_application_is_400(client):
    krw = {"schema_version": "1", "application_id": "app-1", "months_of_history": 12, "dscr": 1.8,
           "cash_buffer_days": 30.0, "revenue_volatility": 0.2, "tax_bank_match_ratio": 0.95,
           "avg_monthly_inflow_krw": 3_000_000, "requested_amount_krw": 3_000_000, "requested_tenor_months": 12,
           "industry": "Food", "region": "Seoul", "business_age_months": 38}
    assert client.post("/v1/decisions", json=krw).status_code == 400


@pytest.mark.parametrize(
    "patch",
    [
        {"dscr": -1},
        {"requested_amount_cents": 0},
        {"unexpected": "x"},
        {"schema_version": "2"},
        {"currency": "KRW"},
        {"dscr": None},
        {"dscr": True},
        {"months_of_history": True},
        {"dscr": "1.8"},
        {"months_of_history": "12"},
    ],
)
def test_invalid_input_is_422(client, patch):
    r = client.post("/v1/decisions", json={**usd_features_payload(), **patch})
    assert r.status_code == 422 and r.json()["detail"]


def test_non_object_body_is_422(client):
    assert client.post("/v1/decisions", json=[1, 2]).status_code == 422


def test_unavailable_fault_returns_503_for_decisions_only():
    c = TestClient(create_app(fault="unavailable"))
    assert c.get("/healthz").status_code == 200
    r = c.post("/v1/decisions", json=usd_features_payload())
    assert r.status_code == 503 and r.json() == {"code": "unavailable"}


def test_unknown_fault_mode_is_rejected():
    with pytest.raises(ValueError):
        create_app(fault="weird")


@pytest.mark.parametrize("name", ["RULES_APPCONFIG_ENDPOINT", "RULES_BLOB_CONTAINER_URL"])
def test_half_configured_rules_store_fails_app_creation(monkeypatch, name):
    for var in ("RULES_APPCONFIG_ENDPOINT", "RULES_BLOB_CONTAINER_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv(name, "https://example.invalid")
    with pytest.raises(ValueError, match="must be set together"):
        create_app()


def test_main_reads_fault_mode(monkeypatch):
    monkeypatch.setenv("FAULT_MODE", "unavailable")
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    sys.modules.pop("policy.main", None)
    module = importlib.import_module("policy.main")
    r = TestClient(module.app).post("/v1/decisions", json=usd_features_payload())
    assert r.status_code == 503
    monkeypatch.delenv("FAULT_MODE")
    sys.modules.pop("policy.main", None)


def test_instrumented_app_emits_no_asgi_send_receive_spans():
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from shared.otel import instrument_fastapi

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    app = create_app()
    assert instrument_fastapi(app, tracer_provider=provider) is True
    try:
        r = TestClient(app).post("/v1/decisions", json=usd_features_payload())
    finally:
        FastAPIInstrumentor.uninstrument_app(app)
    assert r.status_code == 200
    names = [s.name for s in exporter.get_finished_spans()]
    assert "POST /v1/decisions" in names
    assert not [n for n in names if n.endswith(" http send") or n.endswith(" http receive")]


@pytest.mark.parametrize("configured", [True, False])
def test_main_instruments_fastapi_manually_only_when_monitor_is_on(monkeypatch, configured):
    import shared.otel

    seen = {}
    monkeypatch.setattr(shared.otel, "configure_monitor", lambda name, **kw: seen.update(name=name, **kw) or configured)
    monkeypatch.setattr(shared.otel, "instrument_fastapi", lambda app, **kw: seen.setdefault("app", app))
    monkeypatch.delenv("FAULT_MODE", raising=False)
    sys.modules.pop("policy.main", None)
    try:
        module = importlib.import_module("policy.main")
    finally:
        sys.modules.pop("policy.main", None)
    assert seen["name"] == "policy" and seen["fastapi_auto"] is False
    assert (seen.get("app") is module.app) is configured


def test_api_omits_cash_only_without_alt_data(client):
    body = client.post("/v1/decisions", json=usd_features_payload(months_of_history=3)).json()
    assert "cash_only" not in body and body["rate_band"] is None


def test_api_includes_cash_only_with_marketplace_features(client):
    payload = usd_features_payload(mkt_tenure_months=24, mkt_rating=3.8, mkt_review_count=500)
    body = client.post("/v1/decisions", json=payload).json()
    assert body["decision"] == "refer" and [c["code"] for c in body["reason_codes"]] == ["R110"]
    assert body["cash_only"]["decision"] == "eligible" and body["cash_only"]["reason_codes"] == []
    assert UsdPolicyDecision.model_validate(body).cash_only.decision == "eligible"
