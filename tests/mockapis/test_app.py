from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from mockapis.app import create_app
from mockapis.consent import ConsentRegistry, issue_token
from mockapis.demo import FlowStore
from shared.contracts import USD_V1, ConsentScope, UsdTransaction
from shared.krcalendar import next_business_day
from shared.usd_source import UsdMarketplace, UsdProfile, UsdSettlement, UsdTaxFiling

KST = timezone(timedelta(hours=9))
AS_OF = date(2026, 10, 1)
SECRET = b"s" * 32
SELLER = "seller-dailylook-01"
TERMS = {"loan_id": "loan-usd", "amount_cents": 500_000, "installment_cents": 84_000}


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 10, 1, 9, 0, tzinfo=KST)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture(scope="module")
def store():
    return FlowStore(AS_OF)


@pytest.fixture
def client(clock, store):
    return TestClient(create_app(store, SECRET, clock))


def _consent(client, scopes=("account", "tax", "pg"), ttl_days=90, applicant_id=SELLER):
    r = client.post(
        "/consents",
        json={**USD_V1.model_dump(), "applicant_id": applicant_id, "scopes": list(scopes),
              "purpose": "loan-application", "ttl_days": ttl_days},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_full_flow_returns_valid_usd_contracts(client):
    consent = _consent(client)
    assert {k: consent[k] for k in USD_V1.model_dump()} == USD_V1.model_dump()
    h = _auth(consent["token"])
    assert UsdProfile.model_validate(client.get("/mydata/profile", headers=h).json()).applicant_id == SELLER
    txns = client.get("/mydata/transactions", headers=h).json()
    assert len(txns) > 300
    for t in txns:
        UsdTransaction.model_validate(t)
    filings = client.get("/tax/filings", headers=h).json()
    assert [UsdTaxFiling.model_validate(f) for f in filings]
    settlements = client.get("/pg/settlements", headers=h).json()
    assert [UsdSettlement.model_validate(s) for s in settlements]


def test_labels_not_exposed(client):
    r = client.get("/mydata/transactions", headers=_auth(_consent(client)["token"]))
    assert all(set(t) <= set(UsdTransaction.model_fields) for t in r.json())
    assert "label" not in r.text and "_krw" not in r.text


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer garbage"}, {"Authorization": "Basic x"}])
def test_missing_or_bad_token_401(client, headers):
    r = client.get("/mydata/transactions", headers=headers)
    assert r.status_code == 401
    assert r.json() == {"detail": {"code": "invalid"}}


def test_expired_token_returns_401(client, clock):
    h = _auth(_consent(client, ttl_days=1)["token"])
    clock.now += timedelta(days=1)  # 정확히 expires_at
    r = client.get("/mydata/transactions", headers=h)
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "expired"


def test_scope_enforced_403(client):
    h = _auth(_consent(client, scopes=("account",))["token"])
    assert client.get("/mydata/transactions", headers=h).status_code == 200
    r = client.get("/tax/filings", headers=h)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "scope"


def test_marketplace_store_endpoint(client):
    h = _auth(_consent(client, scopes=("marketplace",))["token"])
    r = client.get("/marketplace/store", headers=h)
    assert r.status_code == 200
    assert UsdMarketplace.model_validate(r.json()).platforms


def test_marketplace_scope_enforced_403(client):
    h = _auth(_consent(client, scopes=("account",))["token"])
    r = client.get("/marketplace/store", headers=h)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "scope"


def test_revoke_then_401(client):
    c = _consent(client)
    assert client.post(f"/consents/{c['consent_id']}/revoke").status_code == 204
    r = client.get("/mydata/transactions", headers=_auth(c["token"]))
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "revoked"
    assert client.post("/consents/unknown/revoke").status_code == 404


def test_revoke_after_restart_rejects_old_token(clock, store):
    # 레지스트리는 인메모리라 재시작하면 원장이 비지만, 철회는 그대로 받아 그 토큰을 막아야 한다.
    c = _consent(TestClient(create_app(store, SECRET, clock)))
    restarted = TestClient(create_app(store, SECRET, clock))
    assert restarted.post(f"/consents/{c['consent_id']}/revoke").status_code == 204
    assert restarted.post(f"/consents/{c['consent_id']}/revoke").status_code == 204
    r = restarted.get("/mydata/transactions", headers=_auth(c["token"]))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "revoked"


def test_unknown_applicant_404(client):
    r = client.post("/consents", json={**USD_V1.model_dump(), "applicant_id": "zz", "scopes": ["account"],
                                       "purpose": "p"})
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "unknown_applicant"


@pytest.mark.parametrize(
    "body",
    [
        {"applicant_id": SELLER, "scopes": [], "purpose": "p"},
        {"applicant_id": SELLER, "scopes": ["account"], "purpose": "p", "ttl_days": 0},
        {"applicant_id": SELLER, "scopes": ["account"], "purpose": "p", "extra": 1},
        {"applicant_id": SELLER, "scopes": ["account"], "purpose": "p", "currency": "KRW"},
    ],
)
def test_invalid_consent_request_422(client, body):
    assert client.post("/consents", json={**USD_V1.model_dump(), **body}).status_code == 422


def test_consent_without_product_is_rejected(client):
    r = client.post("/consents", json={"applicant_id": SELLER, "scopes": ["account"], "purpose": "p"})
    assert r.status_code == 422


def test_token_without_product_cannot_read_data(clock, store):
    registry = ConsentRegistry()
    client = TestClient(create_app(store, SECRET, clock, registry=registry))
    grant = registry.grant(SELLER, [ConsentScope.ACCOUNT], "p", timedelta(days=1), clock(), None)
    r = client.get("/mydata/profile", headers=_auth(issue_token(grant, SECRET)))
    assert r.status_code == 404 and r.json()["detail"]["code"] == "unknown_applicant"


def test_fault_injection_503(client):
    h = _auth(_consent(client)["token"])
    assert client.post("/admin/faults", json={"mode": "unavailable"}).status_code == 204
    r = client.get("/mydata/transactions", headers=h)
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "unavailable"
    assert client.post("/admin/faults", json={"mode": "none"}).status_code == 204
    assert client.get("/mydata/transactions", headers=h).status_code == 200


def test_postloan_flow_needs_account_scope_and_filters_by_window(client, store):
    assert client.get("/mydata/flow", headers=_auth(_consent(client, scopes=("tax",))["token"]),
                      params=TERMS).status_code == 403
    h = _auth(_consent(client, scopes=("account",))["token"])
    everything = client.get("/mydata/flow", headers=h, params=TERMS).json()
    flow = store.usd_flow(SELLER, TERMS["loan_id"], TERMS["amount_cents"], TERMS["installment_cents"], None)
    assert len(everything) == len(flow.transactions)
    week = client.get("/mydata/flow", headers=h, params=TERMS | {"start": "2026-10-01", "end": "2026-10-07"}).json()
    assert week and {t["booked_on"] for t in week} <= {f"2026-10-0{d}" for d in range(1, 8)}
    assert any(t["loan_id"] == "loan-usd" and t["amount_cents"] == 500_000 for t in everything)


@pytest.mark.parametrize("params", [
    {},
    {"amount_krw": 30_000_000, "installment_krw": 2_610_000},
    TERMS | {"amount_cents": 0},
    TERMS | {"installment_cents": 600_000},
    TERMS | {"loan_id": ""},
])
def test_flow_without_valid_usd_terms_is_422(client, params):
    for path, scope in (("/mydata/flow", "account"), ("/pg/flow", "pg"), ("/marketplace/flow", "marketplace")):
        h = _auth(_consent(client, scopes=(scope,))["token"])
        r = client.get(path, headers=h, params=params)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "loan_terms", (path, params)


def test_pg_flow_endpoint_requires_pg_scope_and_covers_pre_loan(client):
    h_account = _auth(_consent(client, scopes=("account",))["token"])
    assert client.get("/pg/flow", headers=h_account, params=TERMS).status_code == 403
    h_pg = _auth(_consent(client, scopes=("pg",))["token"])
    r = client.get("/pg/flow", headers=h_pg, params=TERMS)
    assert r.status_code == 200
    body = r.json()
    assert body["currency"] == "USD" and body["settlements"] and body["orders"]
    for s in body["settlements"]:
        UsdSettlement.model_validate(s)
    start = next_business_day(AS_OF)
    assert min(o["order_on"] for o in body["orders"]) == str(start - timedelta(days=56))


def test_marketplace_flow_requires_marketplace_scope(client):
    h_account = _auth(_consent(client, scopes=("account",))["token"])
    assert client.get("/marketplace/flow", headers=h_account, params=TERMS).status_code == 403
    h_pg = _auth(_consent(client, scopes=("pg",))["token"])
    assert client.get("/marketplace/flow", headers=h_pg, params=TERMS).status_code == 403


def test_marketplace_flow_returns_usd_weeks(client, store):
    platforms = store.usd_case(SELLER).marketplace.platforms
    h = _auth(_consent(client, scopes=("marketplace",))["token"])
    r = client.get("/marketplace/flow", headers=h, params=TERMS)
    assert r.status_code == 200
    body = r.json()
    assert body["currency"] == "USD"
    assert len(body["weeks"]) == 34 * len(platforms)

    flow_start = next_business_day(AS_OF)
    week = client.get("/marketplace/flow", headers=h, params=TERMS | {"start": flow_start.isoformat()}).json()
    assert len(week["weeks"]) == 26 * len(platforms)
    assert all(w["week_end"] >= flow_start.isoformat() for w in week["weeks"])


def test_flaky_fails_first_request_per_consent_and_path(clock, store):
    client = TestClient(create_app(store, SECRET, clock, fault="flaky"))
    auth = _auth(_consent(client)["token"])
    first = client.get("/mydata/profile", headers=auth)
    assert first.status_code == 503 and first.json()["detail"] == {"code": "flaky"}
    assert client.get("/mydata/profile", headers=auth).status_code == 200
    assert client.get("/tax/filings", headers=auth).status_code == 503  # 다른 경로는 다시 첫 요청
    other = _auth(_consent(client)["token"])
    assert client.get("/mydata/profile", headers=other).status_code == 503  # 다른 동의도 첫 요청


def test_flaky_does_not_hide_auth_errors(clock, store):
    client = TestClient(create_app(store, SECRET, clock, fault="flaky"))
    assert client.get("/mydata/profile").status_code == 401


def test_admin_fault_flaky_and_reset(client):
    auth = _auth(_consent(client)["token"])
    assert client.post("/admin/faults", json={"mode": "flaky"}).status_code == 204
    assert client.get("/mydata/profile", headers=auth).status_code == 503
    assert client.post("/admin/faults", json={"mode": "none"}).status_code == 204
    assert client.get("/mydata/profile", headers=auth).status_code == 200


def test_unknown_fault_mode_rejected(clock, store):
    with pytest.raises(ValueError):
        create_app(store, SECRET, clock, fault="weird")


def _reissue(client, cid, scopes):
    return client.post(f"/consents/{cid}/token", json={"scopes": list(scopes)})


UNDERWRITING = ("account", "tax", "pg", "marketplace")
MONITORING = ("account", "pg", "marketplace")


def test_reissue_narrows_scope_and_keeps_id_and_expiry(client):
    c = _consent(client, scopes=UNDERWRITING, ttl_days=365)
    r = _reissue(client, c["consent_id"], MONITORING)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["consent_id"] == c["consent_id"] and body["expires_at"] == c["expires_at"]
    assert body["token"] != c["token"] and body["product_version"] == c["product_version"] == "usd-v1"
    assert client.get("/mydata/profile", headers=_auth(body["token"])).status_code == 200


def test_reissued_token_cannot_read_tax(client):
    c = _consent(client, scopes=UNDERWRITING, ttl_days=365)
    token = _reissue(client, c["consent_id"], MONITORING).json()["token"]
    r = client.get("/tax/filings", headers=_auth(token))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "scope"


@pytest.mark.parametrize("scopes", [("account", "marketplace"), ()])
def test_reissue_wider_or_empty_scope_403(client, scopes):
    c = _consent(client, scopes=("account", "pg"))
    r = _reissue(client, c["consent_id"], scopes)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "scope"


def test_reissue_revoked_401(client):
    c = _consent(client)
    assert client.post(f"/consents/{c['consent_id']}/revoke").status_code == 204
    r = _reissue(client, c["consent_id"], ("account",))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "revoked"


def test_reissue_expired_401(client, clock):
    c = _consent(client, ttl_days=1)
    clock.now += timedelta(days=1)
    r = _reissue(client, c["consent_id"], ("account",))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "expired"


@pytest.mark.parametrize("cid", ["0" * 32, "not-a-consent"])
def test_reissue_unknown_or_malformed_consent_404(client, cid):
    r = _reissue(client, cid, ("account",))
    assert r.status_code == 404 and r.json()["detail"]["code"] == "unknown_consent"


def test_reissue_unavailable_fault_503(clock, store):
    client = TestClient(create_app(store, SECRET, clock, fault="unavailable"))
    assert _reissue(client, "0" * 32, ("account",)).status_code == 503
