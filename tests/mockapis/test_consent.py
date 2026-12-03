import base64
from datetime import datetime, timedelta, timezone

import pytest

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError

from mockapis.consent import (
    AuthorityUnavailable,
    BlobConsentRegistry,
    ConsentError,
    ConsentRegistry,
    issue_token,
    verify_token,
)
from shared.contracts import USD_V1, ConsentGrant, ConsentScope

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 10, 1, 9, 0, tzinfo=KST)
SECRET = b"s" * 32
ACCOUNT = ConsentScope.ACCOUNT


def _grant(**kw):
    base = dict(
        consent_id="c1",
        applicant_id="a1",
        scopes=frozenset({ACCOUNT, ConsentScope.TAX}),
        purpose="loan-application",
        granted_at=NOW,
        expires_at=NOW + timedelta(days=30),
    )
    base.update(kw)
    return ConsentGrant(**base)


def _code(token, *, secret=SECRET, scope=ACCOUNT, now=NOW, revoked=frozenset()):
    with pytest.raises(ConsentError) as exc:
        verify_token(token, secret, scope, now, revoked)
    return exc.value.code


def test_issue_and_verify_roundtrip():
    g = _grant()
    assert verify_token(issue_token(g, SECRET), SECRET, ACCOUNT, NOW) == g


def test_tampered_payload_is_invalid():
    token = issue_token(_grant(), SECRET)
    forged = _grant(applicant_id="attacker").model_dump_json().encode()
    forged_body = base64.urlsafe_b64encode(forged).rstrip(b"=").decode()
    assert _code(f"{forged_body}.{token.split('.')[1]}") == "invalid"


def test_wrong_secret_is_invalid():
    token = issue_token(_grant(), SECRET)
    assert _code(token, secret=b"x" * 32) == "invalid"


@pytest.mark.parametrize("token", ["", "abc", "a.b.c", "!!!.???", "abc.가나"])
def test_garbage_token_is_invalid(token):
    assert _code(token) == "invalid"


def test_expired_at_exact_boundary():
    g = _grant()
    token = issue_token(g, SECRET)
    assert _code(token, now=g.expires_at) == "expired"
    assert verify_token(token, SECRET, ACCOUNT, g.expires_at - timedelta(microseconds=1)) == g


def test_missing_scope():
    token = issue_token(_grant(), SECRET)
    assert _code(token, scope=ConsentScope.PG) == "scope"


def test_revoked_checked_before_expiry():
    g = _grant()
    token = issue_token(g, SECRET)
    assert _code(token, now=g.expires_at + timedelta(days=1), revoked={"c1"}) == "revoked"


def test_registry_grant_get_and_revoke():
    reg = ConsentRegistry()
    g = reg.grant("a1", [ACCOUNT], "loan-application", timedelta(days=90), NOW)
    assert len(g.consent_id) == 32
    assert g.expires_at == NOW + timedelta(days=90)
    assert reg.get(g.consent_id) == g
    assert reg.revoke(g.consent_id) is True
    assert g.consent_id in reg.revoked_ids


def test_registry_revoke_unknown_returns_false():
    assert ConsentRegistry().revoke("nope") is False


def test_registry_revokes_well_formed_id_it_never_granted():
    reg = ConsentRegistry()
    consent_id = "0123456789abcdef0123456789abcdef"
    assert reg.revoke(consent_id) is True
    assert consent_id in reg.revoked_ids


@pytest.mark.parametrize("ttl", [timedelta(hours=23), timedelta(days=366)])
def test_registry_ttl_bounds(ttl):
    with pytest.raises(ValueError):
        ConsentRegistry().grant("a1", [ACCOUNT], "loan-application", ttl, NOW)

class _Blob:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def readall(self) -> bytes:
        return self.data


class FakeContainer:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.reads: list[str] = []

    def upload_blob(self, name, data, overwrite=False):
        if name in self.blobs and not overwrite:
            raise ResourceExistsError("exists")
        self.blobs[name] = data

    def download_blob(self, name):
        self.reads.append(name)
        if name not in self.blobs:
            raise ResourceNotFoundError("missing")
        return _Blob(self.blobs[name])


class BrokenContainer(FakeContainer):
    def download_blob(self, name):
        raise RuntimeError("storage down")


def _blob_grant(reg, scopes=(ACCOUNT, ConsentScope.TAX), ttl=timedelta(days=365)):
    return reg.grant("seller-x", scopes, "loan-application", ttl, NOW, USD_V1)


def test_blob_registry_keeps_grant_for_get():
    c = FakeContainer()
    reg = BlobConsentRegistry(c)
    g = _blob_grant(reg)
    assert reg.get(g.consent_id) == g
    assert reg.active(g.consent_id) is True
    assert c.blobs[g.consent_id] == b"active"
    assert set(c.blobs) == {g.consent_id, f"{g.consent_id}.grant"}


def test_blob_registry_get_unknown_returns_none():
    assert BlobConsentRegistry(FakeContainer()).get("0" * 32) is None


@pytest.mark.parametrize("cid", ["../x", "A" * 32, "0" * 32 + ".grant"])
def test_blob_registry_get_rejects_malformed_id(cid):
    c = FakeContainer()
    assert BlobConsentRegistry(c).get(cid) is None
    assert c.reads == []


def test_blob_registry_revoke_keeps_grant():
    reg = BlobConsentRegistry(FakeContainer())
    g = _blob_grant(reg, scopes=(ACCOUNT,), ttl=timedelta(days=30))
    assert reg.revoke(g.consent_id) is True
    assert reg.active(g.consent_id) is False and reg.get(g.consent_id) == g


def test_blob_registry_get_read_failure_is_unavailable():
    with pytest.raises(AuthorityUnavailable):
        BlobConsentRegistry(BrokenContainer()).get("0" * 32)
