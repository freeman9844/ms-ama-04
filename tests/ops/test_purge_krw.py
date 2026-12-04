"""일회성 KRW 삭제 명령: 메모리 가짜 Cosmos·Blob으로 판별·삭제·안전 정지를 확인한다."""

import json
import signal
from types import SimpleNamespace

import pytest

from ops import purge_krw
from shared.contracts import USD_V1

USD = USD_V1.model_dump()
PARTITIONS = {
    "applications": "application_id", "loans": "loan_id", "grievances": "application_id",
    "consents": "consent_id", "alerts": "loan_id", "classifications": "id",
    "deletion_proofs": "consent_id", "translations": "owner_id", "leases": "id",
}


class FakeContainer:
    def __init__(self, pk, docs):
        self.pk, self.docs = pk, [dict(d) for d in docs]

    def read_all_items(self):
        return [dict(d) for d in self.docs]

    def delete_item(self, item, partition_key):
        match = [d for d in self.docs if d["id"] == item and d.get(self.pk) == partition_key]
        if not match:
            raise KeyError(f"not found: {item} @ {partition_key}")
        self.docs.remove(match[0])


class FakeDatabase:
    def __init__(self, docs):
        self.containers = {name: FakeContainer(pk, docs.get(name, [])) for name, pk in PARTITIONS.items()}
        self.opened = []

    def get_container_client(self, name):
        self.opened.append(name)
        return self.containers[name]

    def ids(self, name):
        return {d["id"] for d in self.containers[name].docs}


class FakeBlobs:
    def __init__(self, names):
        self.names = set(names)

    def list_containers(self, name_starts_with=None):
        return [SimpleNamespace(name=n) for n in sorted(self.names) if n.startswith(name_starts_with or "")]

    def delete_container(self, name):
        self.names.remove(name)


def _docs():
    return {
        "applications": [
            {"id": "a-krw", "application_id": "a-krw", "requested_amount_krw": 30_000_000},
            {"id": "a-usd", "application_id": "a-usd", **USD, "requested_amount_cents": 2_500_000},
            {"id": "a-mixed", "application_id": "a-mixed", "currency": "USD"},
            {"id": "a-bare", "application_id": "a-bare"},
        ],
        "loans": [
            {"id": "l-krw", "loan_id": "l-krw", "amount_krw": 10_000_000},
            {"id": "l-usd", "loan_id": "l-usd", **USD, "amount_cents": 1_000_000},
        ],
        "grievances": [
            {"id": "g-krw", "application_id": "a-krw"},
            {"id": "g-usd", "application_id": "a-usd", **USD},
        ],
        "consents": [
            {"id": "c-krw", "consent_id": "c-krw"},
            {"id": "c-usd", "consent_id": "c-usd", **USD},
        ],
        "alerts": [
            {"id": "ew-krw", "loan_id": "l-krw"},
            {"id": "ew-usd", "loan_id": "l-usd", **USD},
            {"id": "cap-abc:2026-01-01", "loan_id": "cap-abc", "slots": []},
        ],
        "classifications": [
            {"id": "k-krw", "description": "스마트스토어 정산"},
            {"id": "k-usd", "description": "Amazon payout"},
        ],
        "deletion_proofs": [
            {"id": "c-krw", "consent_id": "c-krw"},
            {"id": "c-usd", "consent_id": "c-usd", **USD},
            {"id": "c-gone", "consent_id": "c-gone"},
        ],
        "translations": [
            {"id": "t0", "owner_id": "a-krw", "source": "s", "en": "old shape", "model": "m",
             "translated_at": "2026-01-01T00:00:00+00:00"},
            {"id": "t1", "owner_id": "a-usd", "lang": "ko"},
            {"id": "t2", "owner_id": "a-krw", "lang": "en"},
        ],
        "leases": [{"id": "lease-1"}],
    }


def _run(capsys, mode, db, blobs):
    code = purge_krw.main([mode], env={}, connect=lambda env: (db, blobs))
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    return code, json.loads(lines[0])


def _snapshot(db):
    return {name: container.docs for name, container in db.containers.items()}


def _blobs():
    return FakeBlobs({"consent-c-krw", "consent-c-usd", "consent-c-other", "eval-reports"})


def test_dry_run_counts_and_writes_nothing(capsys):
    db, blobs = FakeDatabase(_docs()), _blobs()
    code, out = _run(capsys, "--dry-run", db, blobs)
    assert code == 0
    assert out == {
        "applications": {"krw": 1, "usd": 1, "unknown": 2, "deleted": 0},
        "loans": {"krw": 1, "usd": 1, "unknown": 0, "deleted": 0},
        "grievances": {"krw": 1, "usd": 1, "unknown": 0, "deleted": 0},
        "consents": {"krw": 1, "usd": 1, "unknown": 0, "deleted": 0},
        "alerts": {"krw": 1, "usd": 1, "unknown": 1, "deleted": 0},
        "classifications": {"krw": 1, "usd": 1, "unknown": 0, "deleted": 0},
        "deletion_proofs": {"krw": 1, "usd": 1, "unknown": 1, "deleted": 0},
        "translations": {"krw": 1, "usd": 2, "unknown": 0, "deleted": 0},
        "blobs": {"krw": 1, "usd": 1, "unknown": 1, "deleted": 0},
    }
    assert _snapshot(db) == _snapshot(FakeDatabase(_docs()))
    assert blobs.names == _blobs().names


def test_execute_keeps_usd_cap_and_unknown_documents(capsys):
    db, blobs = FakeDatabase(_docs()), _blobs()
    code, out = _run(capsys, "--execute", db, blobs)
    assert code == 0
    assert {name: counts["deleted"] for name, counts in out.items()} == {
        "applications": 1, "loans": 1, "grievances": 1, "consents": 1, "alerts": 1,
        "classifications": 1, "deletion_proofs": 1, "translations": 1, "blobs": 1,
    }
    assert db.ids("applications") == {"a-usd", "a-mixed", "a-bare"}
    assert db.ids("loans") == {"l-usd"}
    assert db.ids("grievances") == {"g-usd"}
    assert db.ids("consents") == {"c-usd"}
    assert db.ids("alerts") == {"ew-usd", "cap-abc:2026-01-01"}
    assert db.ids("classifications") == {"k-usd"}
    assert db.ids("deletion_proofs") == {"c-usd", "c-gone"}
    assert db.ids("translations") == {"t1", "t2"}
    assert db.ids("leases") == {"lease-1"}
    assert "leases" not in db.opened


def test_execute_deletes_only_krw_consent_blob_containers(capsys):
    db, blobs = FakeDatabase(_docs()), _blobs()
    _run(capsys, "--execute", db, blobs)
    assert blobs.names == {"consent-c-usd", "consent-c-other", "eval-reports"}


@pytest.mark.parametrize("mode", ["--dry-run", "--execute"])
def test_broken_rule_putting_usd_in_delete_set_exits_2_without_deleting(capsys, monkeypatch, mode):
    monkeypatch.setattr(purge_krw, "classify_tagged", lambda doc: "krw")
    db, blobs = FakeDatabase(_docs()), _blobs()
    code, out = _run(capsys, mode, db, blobs)
    assert code == 2
    assert all(counts["deleted"] == 0 for counts in out.values())
    assert _snapshot(db) == _snapshot(FakeDatabase(_docs()))
    assert blobs.names == _blobs().names


@pytest.mark.parametrize("mode", ["--dry-run", "--execute"])
def test_broken_translation_rule_never_deletes_current_translations(capsys, monkeypatch, mode):
    monkeypatch.setattr(purge_krw, "translation_label", lambda doc: "krw")
    db, blobs = FakeDatabase(_docs()), _blobs()
    code, out = _run(capsys, mode, db, blobs)
    assert code == 2 and all(counts["deleted"] == 0 for counts in out.values())
    assert db.ids("translations") == {"t0", "t1", "t2"}


def test_usd_tagged_proof_of_krw_consent_exits_2(capsys):
    docs = _docs()
    docs["deletion_proofs"].append({"id": "c-krw2", "consent_id": "c-krw2", **USD})
    docs["consents"].append({"id": "c-krw2", "consent_id": "c-krw2"})
    db, blobs = FakeDatabase(docs), _blobs()
    code, _ = _run(capsys, "--execute", db, blobs)
    assert code == 2
    assert db.ids("consents") == {"c-krw", "c-usd", "c-krw2"}


def test_execute_failure_reports_partial_progress_and_keeps_blobs(capsys):
    db, blobs = FakeDatabase(_docs()), _blobs()

    def forbidden(item, partition_key):
        raise PermissionError("403 Forbidden")

    db.containers["loans"].delete_item = forbidden
    code, out = _run(capsys, "--execute", db, blobs)
    assert code == purge_krw.EXIT_FAILED != purge_krw.EXIT_USD_IN_DELETE_SET
    assert out["error"] == {"container": "loans", "id": "l-krw", "type": "PermissionError",
                            "message": "403 Forbidden", "blobs_pending": ["consent-c-krw"]}
    assert {name: counts["deleted"] for name, counts in out.items() if name != "error"} == {
        "applications": 1, "loans": 0, "grievances": 0, "consents": 0, "alerts": 0,
        "classifications": 0, "deletion_proofs": 1, "translations": 0, "blobs": 0,
    }
    assert out["loans"]["krw"] == 1
    assert db.ids("consents") == {"c-krw", "c-usd"}
    assert blobs.names == _blobs().names


def test_execute_deletes_consent_blobs_after_other_cosmos_and_before_consent_docs(capsys):
    db, blobs, log = FakeDatabase(_docs()), _blobs(), []
    for name, container in db.containers.items():
        container.delete_item = lambda item, partition_key, c=container, n=name: (
            log.append(("cosmos", n)), FakeContainer.delete_item(c, item, partition_key))
    blobs.delete_container = lambda name: (log.append(("blob", name)), FakeBlobs.delete_container(blobs, name))
    code, _ = _run(capsys, "--execute", db, blobs)
    assert code == 0
    blob_at = log.index(("blob", "consent-c-krw"))
    assert [kind for kind, _ in log].count("blob") == 1
    assert {n for kind, n in log[:blob_at]} >= {"deletion_proofs", "applications", "translations"}
    assert ("cosmos", "consents") not in log[:blob_at]
    assert log[blob_at + 1:] == [("cosmos", "consents")]


def test_rerun_after_blob_failure_still_finds_krw_consent_blob(capsys):
    db, blobs = FakeDatabase(_docs()), _blobs()

    def unavailable(name):
        raise ConnectionError("blob down")

    blobs.delete_container = unavailable
    code, out = _run(capsys, "--execute", db, blobs)
    assert code == purge_krw.EXIT_FAILED
    assert out["error"]["container"] == "blobs" and out["error"]["blobs_pending"] == ["consent-c-krw"]
    assert out["consents"]["deleted"] == 0 and db.ids("consents") == {"c-krw", "c-usd"}

    del blobs.delete_container
    code, out = _run(capsys, "--execute", db, blobs)
    assert code == 0
    assert out["blobs"] == {"krw": 1, "usd": 1, "unknown": 1, "deleted": 1}
    assert blobs.names == {"consent-c-usd", "consent-c-other", "eval-reports"}
    assert db.ids("consents") == {"c-usd"}


def test_interrupt_still_prints_partial_report(capsys):
    db, blobs = FakeDatabase(_docs()), _blobs()

    def interrupted(item, partition_key):
        raise KeyboardInterrupt

    db.containers["loans"].delete_item = interrupted
    code, out = _run(capsys, "--execute", db, blobs)
    assert code == purge_krw.EXIT_FAILED
    assert out["error"]["type"] == "KeyboardInterrupt" and out["error"]["container"] == "loans"
    assert out["applications"]["deleted"] == 1 and out["blobs"]["deleted"] == 0
    assert blobs.names == _blobs().names


def test_sigterm_during_execute_prints_partial_report_and_restores_handler(capsys):
    db, blobs = FakeDatabase(_docs()), _blobs()
    before = signal.getsignal(signal.SIGTERM)

    def terminated(item, partition_key):
        handler = signal.getsignal(signal.SIGTERM)
        handler(signal.SIGTERM, None)

    db.containers["grievances"].delete_item = terminated
    code, out = _run(capsys, "--execute", db, blobs)
    assert code == purge_krw.EXIT_FAILED
    assert out["error"]["type"] == "Terminated" and out["error"]["container"] == "grievances"
    assert out["loans"]["deleted"] == 1 and out["blobs"]["deleted"] == 0
    assert signal.getsignal(signal.SIGTERM) == before


def _untagged_usd_docs():
    docs = _docs()
    docs["consents"].append({"id": "c-plain", "consent_id": "c-plain", "terms": {"max_amount_cents": 100}})
    docs["grievances"].append({"id": "g-plain", "application_id": "a-usd", "claim_cents": 500})
    docs["alerts"].append({"id": "ew-plain", "loan_id": "l-usd", "detail": [{"due_cents": 1}]})
    return docs


def _untagged_usd_blobs():
    return FakeBlobs({*_blobs().names, "consent-c-plain"})


def test_untagged_docs_with_cents_are_unknown_and_kept(capsys):
    db, blobs = FakeDatabase(_untagged_usd_docs()), _untagged_usd_blobs()
    code, out = _run(capsys, "--execute", db, blobs)
    assert code == 0
    assert out["consents"]["unknown"] == 1 and out["grievances"]["unknown"] == 1 and out["alerts"]["unknown"] == 2
    assert out["blobs"]["unknown"] == 2
    assert "c-plain" in db.ids("consents") and "g-plain" in db.ids("grievances") and "ew-plain" in db.ids("alerts")
    assert "consent-c-plain" in blobs.names


@pytest.mark.parametrize("doc", [
    {"id": "x", "consent_id": "x", "application_id": "a", "loan_id": "l", "terms": {"max_amount_cents": 1}},
    {"id": "x", "consent_id": "x", "application_id": "a", "loan_id": "l", "language": "fr"},
])
@pytest.mark.parametrize("container", ["consents", "grievances", "alerts"])
def test_guard_protects_untagged_usd_signals_when_rule_breaks(capsys, monkeypatch, container, doc):
    monkeypatch.setattr(purge_krw, "classify_tagged", lambda d: "krw")
    docs = {name: [] for name in PARTITIONS}
    docs[container] = [doc]
    db, blobs = FakeDatabase(docs), FakeBlobs({"consent-x"})
    code = purge_krw.main(["--execute"], env={}, connect=lambda env: (db, blobs))
    assert code == purge_krw.EXIT_USD_IN_DELETE_SET
    assert f"USD 문서가 삭제 대상에 있음: {container}/x" in capsys.readouterr().err
    assert db.ids(container) == {"x"} and blobs.names == {"consent-x"}
