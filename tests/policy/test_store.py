import json
import logging
import sys
import threading
import types

import pytest
from azure.core.exceptions import ResourceNotFoundError

from policy.rules import RULESETS_DIR, bundled_versions, current_usd_rules, published_hashes, rules_for_version
from policy.store import (CLIENT_OPTIONS, AzureSource, Pointer, RulesIntegrityError, RulesUnavailable, RuleStore,
                          default_store, reset_default_store, store_from_env)


class FakeSource:
    name = "azure"

    def __init__(self):
        self.catalog = published_hashes()
        self.bodies = {v: (RULESETS_DIR / f"{v}.yaml").read_bytes() for v in bundled_versions()}
        self.pointers = {}
        self.fail = False
        self.pointer_calls = 0
        self.fetch_calls = {}
        self.point("usd-v1", "usd-v2")

    def point(self, product_version, version):
        self.pointers[product_version] = Pointer(version, self.catalog.get(version))

    def pointer(self, product_version):
        self.pointer_calls += 1
        if self.fail:
            raise ConnectionError("appconfig down")
        return self.pointers.get(product_version)

    def catalog_sha(self, version):
        return self.catalog.get(version)

    def fetch(self, version):
        self.fetch_calls[version] = self.fetch_calls.get(version, 0) + 1
        return self.bodies.get(version)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


@pytest.fixture
def fake():
    return FakeSource()


@pytest.fixture
def clock():
    return Clock()


def test_bundled_is_default_without_env():
    assert store_from_env({}).status()["source"] == "bundled"
    assert store_from_env({}).current("usd-v1").version == "usd-v2"


def test_half_configured_env_raises():
    with pytest.raises(ValueError):
        store_from_env({"RULES_APPCONFIG_ENDPOINT": "https://x.azconfig.io"})
    with pytest.raises(ValueError):
        store_from_env({"RULES_BLOB_CONTAINER_URL": "https://x.blob.core.windows.net/rulesets"})


def test_pointer_is_reread_only_after_refresh_interval(fake, clock):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    store.current("usd-v1"); clock.advance(59); store.current("usd-v1")
    assert fake.pointer_calls == 1
    fake.point("usd-v1", "usd-v1"); clock.advance(2)
    assert store.current("usd-v1").version == "usd-v1" and fake.pointer_calls == 2


def test_refresh_failure_keeps_last_good_and_marks_stale(fake, clock):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    assert store.current("usd-v1").version == "usd-v2"
    fake.fail = True; clock.advance(61)
    assert store.current("usd-v1").version == "usd-v2" and store.status()["stale"] is True
    fake.fail = False; clock.advance(61); store.current("usd-v1")
    assert store.status()["stale"] is False


def test_first_failure_raises_unavailable(fake, clock):
    fake.fail = True
    with pytest.raises(RulesUnavailable):
        RuleStore(fake, refresh_s=60, clock=clock).current("usd-v1")


def test_unknown_product_raises_value_error(fake, clock):
    with pytest.raises(ValueError):
        RuleStore(fake, clock=clock).current("usd-v9")


def test_pointer_to_tampered_version_is_rejected(fake, clock):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    store.current("usd-v1")
    fake.bodies["usd-v1"] = fake.bodies["usd-v1"] + b"\n# tampered\n"
    fake.point("usd-v1", "usd-v1"); clock.advance(61)
    with pytest.raises(RulesIntegrityError):
        store.current("usd-v1")
    fake.point("usd-v1", "usd-v2")
    assert store.current("usd-v1").version == "usd-v2" and store.status()["stale"] is False


def test_pointer_sha_mismatch_is_integrity_error(fake, clock):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    store.current("usd-v1")
    fake.pointers["usd-v1"] = Pointer("usd-v2", "0" * 64); clock.advance(61)
    with pytest.raises(RulesIntegrityError):
        store.current("usd-v1")
    with pytest.raises(RulesIntegrityError):  # 이전 정상값으로 돌아가지 않는다
        store.current("usd-v1")


def test_for_version_integrity_error_raises(fake, clock):
    fake.bodies["usd-v1"] = fake.bodies["usd-v1"] + b"\n# tampered\n"
    store = RuleStore(fake, clock=clock)
    with pytest.raises(RulesIntegrityError):
        store.for_version("usd-v1")
    assert store.for_version("usd-v9") is None


def test_integrity_failure_logs_fixed_event(fake, clock, caplog):
    fake.bodies["usd-v1"] = fake.bodies["usd-v1"] + b"\n# tampered\n"
    with caplog.at_level(logging.WARNING, logger="policy.rules"), pytest.raises(RulesIntegrityError):
        RuleStore(fake, clock=clock).for_version("usd-v1")
    (rec,) = [r for r in caplog.records if r.getMessage() == "rules_integrity_failed"]
    assert (rec.name, rec.levelno, rec.rules_version) == ("policy.rules", logging.ERROR, "usd-v1")
    assert rec.expected == published_hashes()["usd-v1"] and rec.actual != rec.expected


def test_outage_keeps_last_good_for_fifteen_minutes(fake, clock):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    store.current("usd-v1")
    fake.fail = True
    for _ in range(14):
        clock.advance(61)
        assert store.current("usd-v1").version == "usd-v2" and store.status()["stale"] is True
    clock.advance(899 - 14 * 61)
    assert store.current("usd-v1").version == "usd-v2"


def test_stale_rules_expire_after_max_stale(fake, clock):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    store.current("usd-v1")
    fake.fail = True
    clock.advance(61); store.current("usd-v1")
    clock.advance(838); store.current("usd-v1")  # 마지막 정상 확인 뒤 899초: 아직 쓴다
    clock.advance(2)
    with pytest.raises(RulesUnavailable):
        store.current("usd-v1")
    with pytest.raises(RulesUnavailable):  # refresh_s 안의 다음 호출도 오래된 규칙을 주지 않는다
        store.current("usd-v1")
    fake.fail = False
    assert store.current("usd-v1").version == "usd-v2" and store.status()["stale"] is False


def test_store_from_env_reads_max_stale():
    assert store_from_env({"RULES_MAX_STALE_S": "120"}).max_stale_s == 120
    assert store_from_env({}).max_stale_s == 900


def test_loaded_versions_are_cached_forever(fake, clock):
    store = RuleStore(fake, clock=clock)
    store.for_version("usd-v2"); store.for_version("usd-v2")
    assert fake.fetch_calls == {"usd-v2": 1}


def test_cached_reads_do_not_wait_on_slow_refresh(fake, clock):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    store.current("usd-v1")
    entered, release, served = threading.Event(), threading.Event(), threading.Event()
    hung = fake.pointer

    def slow_pointer(product_version):
        entered.set()
        release.wait(5)
        return hung(product_version)

    fake.pointer = slow_pointer
    clock.advance(61)
    refresher = threading.Thread(target=store.current, args=("usd-v1",))
    refresher.start()
    try:
        assert entered.wait(5)
        results = []

        def read_cached():
            results.extend([store.current("usd-v1").version, store.for_version("usd-v2").version, store.status()])
            served.set()

        threading.Thread(target=read_cached).start()
        # 갱신이 멈춰 있는 동안에도 다른 스레드는 캐시를 바로 받는다(갱신은 하나만 돈다).
        assert served.wait(2)
        assert results == ["usd-v2", "usd-v2", {"source": "azure", "stale": False}]
        assert fake.pointer_calls == 1
    finally:
        release.set()
        refresher.join(5)
    assert fake.pointer_calls == 2 and not refresher.is_alive()


def test_pointer_sha_must_match_catalog(fake, clock):
    fake.pointers["usd-v1"] = Pointer("usd-v2", "0" * 64)
    with pytest.raises(RulesUnavailable):
        RuleStore(fake, clock=clock).current("usd-v1")


def test_pointer_change_is_logged(fake, clock, caplog):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    store.current("usd-v1")
    fake.point("usd-v1", "usd-v1"); clock.advance(60)
    with caplog.at_level(logging.INFO, logger="policy.rules"):
        store.current("usd-v1")
    rec = next(r for r in caplog.records if r.name == "policy.rules" and getattr(r, "rules_version", None) == "usd-v1")
    assert (rec.levelno, rec.product_version, rec.previous) == (logging.INFO, "usd-v1", "usd-v2")
    assert rec.sha256 == published_hashes()["usd-v1"]


def test_public_rules_api_delegates_to_default_store(monkeypatch, fake, clock):
    import policy.store as store_mod

    monkeypatch.setattr(store_mod, "default_store", lambda: RuleStore(fake, clock=clock))
    fake.point("usd-v1", "usd-v1")
    assert current_usd_rules("usd-v1").version == "usd-v1"
    assert rules_for_version("usd-v2").version == "usd-v2" and fake.fetch_calls["usd-v2"] == 1


def test_default_store_is_cached_until_reset(monkeypatch):
    monkeypatch.delenv("RULES_APPCONFIG_ENDPOINT", raising=False)
    monkeypatch.delenv("RULES_BLOB_CONTAINER_URL", raising=False)
    first = default_store()
    assert default_store() is first
    reset_default_store()
    assert default_store() is not first


class _Setting:
    def __init__(self, value):
        self.value = value


def _fake_azure_sdk(monkeypatch, settings, blobs):
    calls = {}

    class AppConfig:
        def __init__(self, base_url, credential, **kwargs):
            calls["appconfig"] = (base_url, credential, kwargs)

        def get_configuration_setting(self, key):
            if key not in settings:
                raise ResourceNotFoundError("missing")
            return _Setting(json.dumps(settings[key]))

    class Downloader:
        def __init__(self, data):
            self.data = data

        def readall(self):
            return self.data

    class Container:
        @classmethod
        def from_container_url(cls, url, credential, **kwargs):
            calls["container"] = (url, credential, kwargs)
            return cls()

        def download_blob(self, name):
            if name not in blobs:
                raise ResourceNotFoundError("missing")
            return Downloader(blobs[name])

    monkeypatch.setitem(sys.modules, "azure.appconfiguration", types.SimpleNamespace(AzureAppConfigurationClient=AppConfig))
    monkeypatch.setitem(sys.modules, "azure.storage.blob", types.SimpleNamespace(ContainerClient=Container))
    return calls


def test_azure_source_reads_appconfig_keys_and_blob_names(monkeypatch):
    body = (RULESETS_DIR / "usd-v2.yaml").read_bytes()
    sha = published_hashes()["usd-v2"]
    calls = _fake_azure_sdk(
        monkeypatch,
        {"policy:current:usd-v1": {"rules_version": "usd-v2", "sha256": sha},
         "policy:ruleset:usd-v2": {"sha256": sha, "published_at": "2026-12-22T00:00:00Z", "source_image": "x"}},
        {"usd-v2.yaml": body},
    )
    cred = object()
    src = AzureSource("https://x.azconfig.io", "https://x.blob.core.windows.net/rulesets", cred)
    assert calls == {"appconfig": ("https://x.azconfig.io", cred, CLIENT_OPTIONS),
                     "container": ("https://x.blob.core.windows.net/rulesets", cred, CLIENT_OPTIONS)}
    assert CLIENT_OPTIONS["retry_total"] <= 1 and CLIENT_OPTIONS["read_timeout"] <= 5
    assert src.name == "azure"
    assert src.pointer("usd-v1") == Pointer("usd-v2", sha) and src.pointer("usd-v9") is None
    assert src.catalog_sha("usd-v2") == sha and src.catalog_sha("usd-v9") is None
    assert src.fetch("usd-v2") == body and src.fetch("usd-v9") is None
    store = RuleStore(src)
    assert store.current("usd-v1").version == "usd-v2" and store.status() == {"source": "azure", "stale": False}


def test_store_from_env_builds_azure_source(monkeypatch):
    _fake_azure_sdk(monkeypatch, {}, {})
    import policy.store as store_mod

    monkeypatch.setattr(store_mod, "_credential", lambda client_id: ("cred", client_id))
    store = store_from_env({"RULES_APPCONFIG_ENDPOINT": "https://x.azconfig.io",
                            "RULES_BLOB_CONTAINER_URL": "https://x.blob.core.windows.net/rulesets",
                            "RULES_REFRESH_S": "15", "AZURE_CLIENT_ID": "cid"})
    assert store.status()["source"] == "azure" and store.refresh_s == 15.0
    with pytest.raises(ValueError):
        store.current("usd-v1")
