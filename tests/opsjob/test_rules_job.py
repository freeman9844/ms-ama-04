import json
import shutil
from datetime import UTC, datetime

import pytest

from opsjob import __main__ as opsjob_main
from opsjob import rules as opsjob_rules
from opsjob.rules import PublishError, publish, status
from policy.rules import RULESETS_DIR, published_hashes

NOW = datetime(2026, 12, 22, 3, 0, tzinfo=UTC)


class FakeClients:
    def __init__(self):
        self.blobs: dict[str, tuple[bytes, dict]] = {}
        self.keys: dict[str, dict] = {}
        self.puts = 0

    def get_blob(self, name):
        return self.blobs.get(name)

    def put_blob_if_absent(self, name, data, metadata):
        if name in self.blobs:
            return False
        self.puts += 1
        self.blobs[name] = (data, metadata)
        return True

    def list_blobs(self):
        return sorted(self.blobs)

    def immutability(self):
        return {"has_immutability_policy": True}

    def get_key(self, key):
        return self.keys.get(key)

    def set_key(self, key, value):
        self.keys[key] = value

    def list_keys(self, prefix):
        return {k: v for k, v in self.keys.items() if k.startswith(prefix)}


@pytest.fixture
def fake_clients():
    return FakeClients()


@pytest.fixture
def tmp_rulesets(tmp_path):
    dest = tmp_path / "rulesets"
    shutil.copytree(RULESETS_DIR, dest)
    return dest


def test_publish_uploads_catalogs_and_points(fake_clients):
    r = publish(fake_clients, "usd-v2", "usd-v1", source_image="acr/eval:t1", now=NOW)
    assert (r["blob"], r["catalog"], r["pointer"]["rules_version"]) == ("uploaded", "written", "usd-v2")
    assert r["pointer"] == {"product": "usd-v1", "previous": None, "rules_version": "usd-v2"}
    sha = published_hashes()["usd-v2"]
    assert fake_clients.keys["policy:current:usd-v1"] == {"rules_version": "usd-v2", "sha256": sha}
    assert fake_clients.keys["policy:ruleset:usd-v2"] == {
        "sha256": sha, "published_at": NOW.isoformat(), "source_image": "acr/eval:t1"}
    data, meta = fake_clients.blobs["usd-v2.yaml"]
    assert data == (RULESETS_DIR / "usd-v2.yaml").read_bytes()
    assert meta == {"sha256": sha, "source_image": "acr/eval:t1"}


def test_publish_is_idempotent(fake_clients):
    publish(fake_clients, "usd-v2", None, source_image="i", now=NOW)
    r = publish(fake_clients, "usd-v2", None, source_image="i", now=NOW)
    assert (r["blob"], r["catalog"], r["pointer"]) == ("exists", "exists", None)
    assert fake_clients.puts == 1


def test_publish_reports_previous_pointer(fake_clients):
    publish(fake_clients, "usd-v1", "usd-v1", source_image="i", now=NOW)
    r = publish(fake_clients, "usd-v2", "usd-v1", source_image="i", now=NOW)
    assert r["pointer"] == {"product": "usd-v1", "previous": "usd-v1", "rules_version": "usd-v2"}


def test_publish_rejects_image_yaml_not_matching_published_json(tmp_rulesets):
    (tmp_rulesets / "usd-v2.yaml").write_bytes(b"# edited\n" + (tmp_rulesets / "usd-v2.yaml").read_bytes())
    clients = FakeClients()
    with pytest.raises(PublishError):
        publish(clients, "usd-v2", None, source_image="i", now=NOW, rulesets_dir=tmp_rulesets)
    assert not clients.blobs and not clients.keys


@pytest.mark.parametrize("version", ["", "usd-v9", "usd-v2/../x", "usd-v2 ", "v2"])
def test_publish_rejects_bad_or_missing_version(fake_clients, version):
    with pytest.raises(PublishError):
        publish(fake_clients, version, None, source_image="i", now=NOW)


def test_publish_rejects_unparsable_yaml(tmp_rulesets):
    bad = b"not: [valid"
    (tmp_rulesets / "usd-v2.yaml").write_bytes(bad)
    with pytest.raises(PublishError):
        publish(FakeClients(), "usd-v2", None, source_image="i", now=NOW, rulesets_dir=tmp_rulesets)


def test_publish_conflicting_blob_fails_without_pointer_change(fake_clients):
    fake_clients.blobs["usd-v2.yaml"] = (b"other", {})
    with pytest.raises(PublishError):
        publish(fake_clients, "usd-v2", "usd-v1", source_image="i", now=NOW)
    assert "policy:current:usd-v1" not in fake_clients.keys
    assert "policy:ruleset:usd-v2" not in fake_clients.keys


def test_publish_conflict_detected_when_blob_appears_during_upload(fake_clients):
    class Racing(FakeClients):
        def put_blob_if_absent(self, name, data, metadata):
            self.blobs[name] = (b"other", {})
            return False

    clients = Racing()
    with pytest.raises(PublishError):
        publish(clients, "usd-v2", "usd-v1", source_image="i", now=NOW)
    assert not clients.keys


def test_publish_conflicting_catalog_fails_without_pointer_change(fake_clients):
    fake_clients.keys["policy:ruleset:usd-v2"] = {"sha256": "0" * 64}
    with pytest.raises(PublishError):
        publish(fake_clients, "usd-v2", "usd-v1", source_image="i", now=NOW)
    assert "policy:current:usd-v1" not in fake_clients.keys


def test_status_reports_drift(fake_clients):
    fake_clients.keys["policy:ruleset:usd-v1"] = {"sha256": "0" * 64}
    fake_clients.keys["policy:current:usd-v1"] = {"rules_version": "usd-v1", "sha256": "0" * 64}
    s = status(fake_clients)
    assert s["drift"] == [{"version": "usd-v1", "image_sha": published_hashes()["usd-v1"], "catalog_sha": "0" * 64}]
    assert s["catalog"] == {"usd-v1": "0" * 64}
    assert s["pointers"] == {"usd-v1": {"rules_version": "usd-v1", "sha256": "0" * 64}}
    assert s["immutability"] == {"has_immutability_policy": True}


def test_main_dispatches_ops_task(monkeypatch):
    called = {}
    monkeypatch.setattr(opsjob_rules, "main_rules", lambda env: called.setdefault("t", env["OPS_TASK"]) and 0)
    monkeypatch.setenv("OPS_TASK", "rules-status")
    assert opsjob_main.main() == 0 and called["t"] == "rules-status"


def test_main_rejects_unknown_ops_task(monkeypatch):
    monkeypatch.setenv("OPS_TASK", "bogus")
    assert opsjob_main.main() == 1


def test_main_rules_prints_result(monkeypatch, capsys, fake_clients):
    monkeypatch.setattr(opsjob_rules, "build_clients", lambda env: fake_clients)
    env = {"OPS_TASK": "rules-publish", "RULES_VERSION": "usd-v2", "RULES_CURRENT_PRODUCT": "usd-v1"}
    assert opsjob_rules.main_rules(env) == 0
    line = capsys.readouterr().out.strip().splitlines()[-1]
    assert line.startswith("RULESRESULT ")
    result = json.loads(line.removeprefix("RULESRESULT "))
    assert result["pointer"]["rules_version"] == "usd-v2"
    assert fake_clients.keys["policy:ruleset:usd-v2"]["source_image"] == "unknown"


def test_main_rules_publish_error_exits_1(monkeypatch, capsys, fake_clients):
    monkeypatch.setattr(opsjob_rules, "build_clients", lambda env: fake_clients)
    assert opsjob_rules.main_rules({"OPS_TASK": "rules-publish"}) == 1
    out = capsys.readouterr().out
    assert out.startswith("RULESRESULT ") and "error" in json.loads(out.removeprefix("RULESRESULT "))


def test_main_rules_status_does_not_need_version(monkeypatch, capsys, fake_clients):
    monkeypatch.setattr(opsjob_rules, "build_clients", lambda env: fake_clients)
    assert opsjob_rules.main_rules({"OPS_TASK": "rules-status"}) == 0
    assert "RULESRESULT " in capsys.readouterr().out
