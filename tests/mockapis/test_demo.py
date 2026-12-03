import importlib
import sys
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from mockapis.demo import USD_SCENE_SEEDS, FlowStore, build_usd_cases, load_secret, resolve_as_of
from mockapis.postloan import USD_POSTLOAN_SCENARIOS, FlowScenario
from shared.contracts import USD_V1
from shared.krcalendar import next_business_day
from shared.repayment import due_dates
from shared.sellers import USD_SCENE_SELLER_IDS

TERMS = {"loan_id": "loan-usd", "amount_cents": 500_000, "installment_cents": 84_000}


def test_scene_seeds_follow_seller_catalog():
    assert [a for a, _ in USD_SCENE_SEEDS] == list(USD_SCENE_SELLER_IDS)
    assert [s for _, s in USD_SCENE_SEEDS] == list(range(101, 130))
    assert set(build_usd_cases(date(2026, 10, 1))) == set(USD_SCENE_SELLER_IDS)


def test_load_secret_requires_32_chars():
    with pytest.raises(RuntimeError):
        load_secret({})
    with pytest.raises(RuntimeError):
        load_secret({"MOCK_CONSENT_SECRET": "short"})
    assert load_secret({"MOCK_CONSENT_SECRET": "x" * 32}) == b"x" * 32


def test_resolve_as_of_env_override():
    assert resolve_as_of({"MOCK_AS_OF": "2026-10-01"}) == date(2026, 10, 1)


def test_resolve_as_of_uses_kst_date():
    utc_evening = datetime(2026, 9, 30, 16, 0, tzinfo=timezone.utc)  # KST 10-01 01:00
    assert resolve_as_of({}, now=utc_evening) == date(2026, 10, 1)


def test_main_builds_app(monkeypatch, authority_container):
    monkeypatch.setenv("MOCK_CONSENT_SECRET", "x" * 32)
    monkeypatch.setenv("MOCK_AS_OF", "2026-10-01")
    sys.modules.pop("mockapis.main", None)
    module = importlib.import_module("mockapis.main")
    assert TestClient(module.app).get("/healthz").status_code == 200


@pytest.mark.parametrize("configured", [True, False])
def test_main_exports_otel_only_when_monitor_is_on(monkeypatch, authority_container, configured):
    import shared.otel

    seen = {}
    monkeypatch.setattr(shared.otel, "configure_monitor", lambda name, **kw: seen.update(name=name, **kw) or configured)
    monkeypatch.setattr(shared.otel, "instrument_fastapi", lambda app, **kw: seen.setdefault("app", app))
    monkeypatch.setenv("MOCK_CONSENT_SECRET", "x" * 32)
    sys.modules.pop("mockapis.main", None)
    try:
        module = importlib.import_module("mockapis.main")
    finally:
        sys.modules.pop("mockapis.main", None)
    assert seen["name"] == "mockapis" and seen["fastapi_auto"] is False
    assert (seen.get("app") is module.app) is configured


def test_flow_store_caches_cases_and_flows():
    store = FlowStore(date(2026, 11, 2))
    assert store.usd_case("seller-gearstore-06") is store.usd_case("seller-gearstore-06")
    args = ("seller-gearstore-06", "loan", 500_000, 84_000)
    assert store.usd_flow(*args) is store.usd_flow(*args)
    assert store.usd_flow("seller-gearstore-06", "other", 500_000, 84_000) is not store.usd_flow(*args)
    assert store.usd_case("nobody") is None and store.usd_flow("nobody", *args[1:]) is None


def test_postloan_flows_cast_the_scene_sellers_in_their_causes():
    as_of = date(2026, 11, 2)
    store = FlowStore(as_of)
    flows = {a: store.usd_flow(a, "loan", 500_000, 84_000) for a in USD_SCENE_SELLER_IDS}
    assert {k: f.scenario for k, f in flows.items() if k in USD_POSTLOAN_SCENARIOS} == USD_POSTLOAN_SCENARIOS
    assert {f.scenario for k, f in flows.items() if k not in USD_POSTLOAN_SCENARIOS} == {FlowScenario.STABLE}
    assert all(f.start == next_business_day(as_of) for f in flows.values())


@pytest.fixture
def authority_container(monkeypatch):
    from types import ModuleType, SimpleNamespace
    from unittest.mock import Mock

    markers = {}

    def upload_blob(name, data, *, overwrite=False):
        assert overwrite or name not in markers
        markers[name] = data

    def download_blob(name):
        if name not in markers:
            raise KeyError(name)
        return SimpleNamespace(readall=lambda: markers[name])

    container = SimpleNamespace(upload_blob=upload_blob, download_blob=download_blob)
    monkeypatch.setenv("MOCK_AUTHORITY_URL", "https://synthetic.invalid/consent-authority")
    monkeypatch.setenv("AZURE_CLIENT_ID", "synthetic")
    for name in ("azure.storage", "azure.storage.blob", "azure.identity", "azure.core.exceptions"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    sys.modules["azure.core.exceptions"].ResourceNotFoundError = KeyError
    sys.modules["azure.storage.blob"].ContainerClient = SimpleNamespace(from_container_url=lambda *a, **kw: container)
    sys.modules["azure.identity"].ManagedIdentityCredential = Mock()
    return container


def _grant(client, applicant_id="load-healthy-12", **extra):
    r = client.post("/consents", json={**USD_V1.model_dump(), "applicant_id": applicant_id, "scopes": ["account"],
                                       "purpose": "loan-application", **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_main_serves_flow_for_load_applicant(monkeypatch, authority_container):
    """부하 신청을 심사역이 승인해도 사후 재생이 no_flow로 끊기지 않는다."""
    monkeypatch.setenv("MOCK_CONSENT_SECRET", "x" * 32)
    monkeypatch.setenv("MOCK_AS_OF", "2026-10-01")
    sys.modules.pop("mockapis.main", None)
    client = TestClient(importlib.import_module("mockapis.main").app)
    token = _grant(client, ttl_days=90)["token"]
    flow = client.get("/mydata/flow", headers={"Authorization": f"Bearer {token}"}, params=TERMS)
    assert flow.status_code == 200 and flow.json()


def test_revocations_survive_fresh_production_app(monkeypatch, authority_container):
    monkeypatch.setenv("MOCK_CONSENT_SECRET", "x" * 32)
    def replica():
        sys.modules.pop("mockapis.main", None)
        return TestClient(importlib.import_module("mockapis.main").app)
    first = replica()
    dead, live = _grant(first), _grant(first)
    assert first.post(f"/consents/{dead['consent_id']}/revoke").status_code == 204
    other = replica()
    def read(g):
        return other.get("/mydata/profile", headers={"Authorization": "Bearer " + g["token"]}).status_code
    assert read(dead) == 401 and read(live) == 200
    def unavailable(name):
        raise OSError("synthetic outage")
    monkeypatch.setattr(authority_container, "download_blob", unavailable)
    assert read(live) == 503


def test_postloan_ledger_start_matches_mock_dues_on_weekend_as_of():
    # 오케스트레이터는 첫 거래일로 원장을 만든다. 주말 as_of에서도 Mock 상환일과 같아야 납부 건이 미납이 되지 않는다.
    from mockapis.postloan import POSTLOAN_DAYS

    saturday = date(2026, 11, 7)
    store = FlowStore(saturday)
    for applicant_id in USD_SCENE_SELLER_IDS:
        flow = store.usd_flow(applicant_id, "loan", 500_000, 84_000)
        flow_start = min(t.booked_on for t in flow.transactions)
        assert flow_start == flow.start == next_business_day(saturday), applicant_id
        # 재출금(MISSED_DEBIT)은 회차 표시 없이 상환일 밖에 나간다. 예정 출금만 상환일과 맞아야 한다.
        debits = {t.booked_on for t in flow.transactions if t.amount_cents == -84_000 and t.scheduled_item_key}
        assert debits <= set(due_dates(flow_start, POSTLOAN_DAYS)), applicant_id
