import json
import shutil

import pytest

from opsjob.manual_index import index_manual, manual_status, publish_manual
from opsjob.rules import PublishError
from policy.manual import (
    MANUALS_DIR,
    manual_manifest,
    manual_manifest_name,
    manual_published,
    parse_manual,
    passage_sha256,
    read_manual,
    rule_codes,
)
from policy.rules import load_rules, rules_sha256

BLOB = "manual-usd-v2-r1.md"


class FakeClients:
    def __init__(self):
        self.blobs: dict[str, tuple[bytes, dict]] = {}
        self.puts = 0

    def get_blob(self, name):
        return self.blobs.get(name)

    def put_blob_if_absent(self, name, data, metadata):
        if name in self.blobs:
            return False
        self.puts += 1
        self.blobs[name] = (data, metadata)
        return True


class FakeIndex:
    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.ensured = 0

    def ensure(self):
        self.ensured += 1

    def upload(self, docs):
        self.docs.update({doc["id"]: dict(doc) for doc in docs})

    def documents(self, version):
        return {doc_id: {"revision": doc["revision"], "sha256": doc["sha256"]}
                for doc_id, doc in self.docs.items() if doc["rules_version"] == version}

    def delete(self, ids):
        for doc_id in ids:
            del self.docs[doc_id]


class FakeEmbedder:
    def __init__(self):
        self.calls: list[list[str]] = []

    def embed(self, texts):
        self.calls.append(list(texts))
        return [[0.0] * 1536 for _ in texts]


@pytest.fixture
def clients():
    return FakeClients()


@pytest.fixture
def index():
    return FakeIndex()


@pytest.fixture
def embedder():
    return FakeEmbedder()


def _stale(doc_id, version):
    return {"id": doc_id, "rules_version": version, "revision": 1, "sha256": "0" * 64}


def _manuals_without_last_code(tmp_path):
    dest = tmp_path / "manuals"
    shutil.copytree(MANUALS_DIR, dest)
    raw = (dest / "usd-v2.md").read_bytes()
    raw = raw[:raw.rindex(b"\n## ") + 1]
    (dest / "usd-v2.md").write_bytes(raw)
    published = manual_published(dest)
    published["usd-v2"]["sha256"] = rules_sha256(raw)
    (dest / "published.json").write_text(json.dumps(published), encoding="utf-8")
    return dest, raw


def test_publish_manual_puts_worm_blob_then_indexes_from_blob(clients, index, embedder):
    result = publish_manual(clients, index, embedder, "usd-v2", source_image="img")

    sha = manual_published()["usd-v2"]["sha256"]
    count = 3 * len(rule_codes(load_rules("usd-v2")))
    assert clients.blobs[BLOB] == (read_manual("usd-v2"), {"sha256": sha, "source_image": "img"})
    assert result == {"version": "usd-v2", "revision": 1, "sha256": sha, "blob": "uploaded", "manifest": "uploaded",
                      "documents": count, "deleted": []}
    assert len(index.docs) == count and index.ensured == 1
    assert "usd-v2-R108-verify" in index.docs
    assert all(d["revision"] == 1 and d["sha256"] == sha and len(d["content_vector"]) == 1536
               for d in index.docs.values())
    passage = parse_manual("usd-v2", read_manual("usd-v2"))[0]
    doc = index.docs[passage.id]
    assert {k: v for k, v in doc.items() if k != "content_vector"} == {
        "id": passage.id, "rules_version": "usd-v2", "code": passage.code, "section": passage.section,
        "title": passage.title, "content": passage.content, "sha256": sha, "revision": 1}
    assert len(embedder.calls) == 1 and embedder.calls[0][0] == f"{passage.title}\n{passage.content}"


def test_publish_manual_is_idempotent(clients, index, embedder):
    first = publish_manual(clients, index, embedder, "usd-v2", source_image="img")
    second = publish_manual(clients, index, embedder, "usd-v2", source_image="img2")
    assert second["blob"] == "exists" and second["manifest"] == "exists" and clients.puts == 2
    assert second["documents"] == first["documents"] == len(index.docs) and second["deleted"] == []


def test_publish_manual_rejects_image_manual_not_matching_published_json(tmp_path, clients, index, embedder):
    dest = tmp_path / "manuals"
    shutil.copytree(MANUALS_DIR, dest)
    (dest / "usd-v2.md").write_bytes(read_manual("usd-v2") + b"\n")
    with pytest.raises(PublishError, match="published.json"):
        publish_manual(clients, index, embedder, "usd-v2", source_image="i", manuals_dir=dest)
    assert not clients.blobs and not index.docs


def test_publish_manual_does_not_put_manual_whose_codes_differ_from_rules(tmp_path, clients, index, embedder):
    dest, _ = _manuals_without_last_code(tmp_path)
    with pytest.raises(PublishError, match="codes"):
        publish_manual(clients, index, embedder, "usd-v2", source_image="i", manuals_dir=dest)
    assert not clients.blobs and not index.docs


def test_publish_manual_refuses_to_overwrite_blob(clients, index, embedder):
    clients.blobs[BLOB] = (b"other", {})
    with pytest.raises(PublishError, match="different content"):
        publish_manual(clients, index, embedder, "usd-v2", source_image="i")
    assert clients.blobs[BLOB] == (b"other", {}) and not index.docs


@pytest.mark.parametrize("version", ["", "usd-v9", "usd-v2/../x"])
def test_manual_publish_and_index_reject_unknown_version(clients, index, embedder, version):
    with pytest.raises(PublishError):
        publish_manual(clients, index, embedder, version, source_image="i")
    with pytest.raises(PublishError):
        index_manual(clients, index, embedder, version)
    assert not clients.blobs


def test_index_refuses_tampered_blob(clients, index, embedder):
    clients.blobs[BLOB] = (b"## R001 \xe2\x80\x94 X\n...", {})
    with pytest.raises(PublishError, match="sha256"):
        index_manual(clients, index, embedder, "usd-v2")
    assert index.docs == {} and not embedder.calls


def test_index_requires_blob(clients, index, embedder):
    with pytest.raises(PublishError, match="not published"):
        index_manual(clients, index, embedder, "usd-v2")
    assert index.docs == {}


def test_index_refuses_blob_whose_codes_differ_from_rules(tmp_path, clients, index, embedder):
    dest, raw = _manuals_without_last_code(tmp_path)
    clients.blobs[BLOB] = (raw, {})
    with pytest.raises(PublishError, match="codes"):
        index_manual(clients, index, embedder, "usd-v2", manuals_dir=dest)
    assert index.docs == {}


def test_index_deletes_only_stale_ids_of_same_version(clients, index, embedder):
    publish_manual(clients, index, embedder, "usd-v2", source_image="i")
    index.upload([_stale("usd-v2-R999-purpose", "usd-v2"), _stale("usd-v1-R001-purpose", "usd-v1")])

    result = index_manual(clients, index, embedder, "usd-v2")

    assert result["deleted"] == ["usd-v2-R999-purpose"] and result["blob"] == BLOB
    assert "usd-v2-R999-purpose" not in index.docs and "usd-v1-R001-purpose" in index.docs
    assert clients.puts == 2


def _published_both(clients, index, embedder):
    for version in ("usd-v1", "usd-v2"):
        publish_manual(clients, index, embedder, version, source_image="i")


def test_manual_status_without_drift(clients, index, embedder):
    _published_both(clients, index, embedder)
    state, drift = manual_status(clients, index)
    count = 3 * len(rule_codes(load_rules("usd-v2")))
    sha = manual_published()["usd-v2"]["sha256"]
    assert drift == []
    assert state["usd-v2"] == {"revision": 1, "sha256": sha, "blob_sha256": sha,
                               "documents": count, "expected_documents": count}
    assert set(state) == {"usd-v1", "usd-v2"}


def test_manual_status_reports_missing_publication(clients, index):
    _, drift = manual_status(clients, index)
    assert {(d["kind"], d["version"], d["issue"]) for d in drift} == {
        ("manual", v, issue) for v in ("usd-v1", "usd-v2") for issue in ("blob", "manifest", "document_count")}


def test_manual_manifest_is_deterministic_and_covers_passages():
    raw = manual_manifest("usd-v2")
    assert raw == manual_manifest("usd-v2")
    manifest = json.loads(raw)
    record = manual_published()["usd-v2"]
    passages = parse_manual("usd-v2", read_manual("usd-v2"))
    assert (manifest["version"], manifest["revision"], manifest["sha256"]) == (
        "usd-v2", record["revision"], record["sha256"])
    assert manifest["passages"] == {p.id: passage_sha256(p.title, p.content) for p in passages}
    assert raw == json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")


def test_publish_manual_uploads_manifest_after_body(clients, index, embedder):
    result = publish_manual(clients, index, embedder, "usd-v2", source_image="img")
    manifest = manual_manifest_name("usd-v2", 1)
    assert list(clients.blobs) == [BLOB, manifest]
    assert clients.blobs[manifest] == (manual_manifest("usd-v2"),
                                       {"sha256": rules_sha256(manual_manifest("usd-v2")), "source_image": "img"})
    assert result["manifest"] == "uploaded"
    assert publish_manual(clients, index, embedder, "usd-v2", source_image="img")["manifest"] == "exists"


def _drop_manifest(clients, index):
    del clients.blobs[manual_manifest_name("usd-v2", 1)]


def _alter_manifest(clients, index):
    name = manual_manifest_name("usd-v2", 1)
    clients.blobs[name] = (clients.blobs[name][0] + b" ", {})


@pytest.mark.parametrize("damage", [_drop_manifest, _alter_manifest])
def test_manual_status_reports_missing_manifest(clients, index, embedder, damage):
    _published_both(clients, index, embedder)
    damage(clients, index)
    _, drift = manual_status(clients, index)
    assert drift == [{"kind": "manual", "version": "usd-v2", "issue": "manifest"}]


def _break_blob(clients, index):
    clients.blobs[BLOB] = (b"other", {})


def _old_revision(clients, index):
    index.docs["usd-v2-R108-verify"]["revision"] = 0


def _old_sha(clients, index):
    index.docs["usd-v2-R108-verify"]["sha256"] = "0" * 64


def _missing_document(clients, index):
    del index.docs["usd-v2-R108-verify"]


@pytest.mark.parametrize("damage,issue", [
    (_break_blob, "blob"), (_old_revision, "index_revision"), (_old_sha, "index_revision"),
    (_missing_document, "document_count")])
def test_manual_status_reports_drift(clients, index, embedder, damage, issue):
    _published_both(clients, index, embedder)
    damage(clients, index)
    _, drift = manual_status(clients, index)
    assert [(d["kind"], d["version"], d["issue"]) for d in drift] == [("manual", "usd-v2", issue)]
