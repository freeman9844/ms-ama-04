import asyncio
import hashlib
import json
import sqlite3
import sys
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import ModuleType, SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from agents.notices import Draft
from agents.runtime import AgentRun, FoundryAgents
from journey.activities import ConsentEnded, Deps, _remember_foundry, assemble_data, request_consent
from journey.adapters import BlobRawStore, CosmosStore, HttpMockApi, HttpPolicyApi
from journey.models import KST
from journey import consent as consent_module
from journey.consent import (
    CONSENT_ACTIVITIES,
    LIFECYCLE_ORCHESTRATOR,
    PROOFS_CONTAINER,
    IncompleteDeletion,
    consent_lifecycle,
    delete_consent_data,
    handle_consent_command,
    handle_lifecycle_start,
    send_consent_notice,
    sweep_raw_repairs,
)
from mockapis.app import create_app as create_mock_app
from mockapis.demo import FlowStore
from policy.app import create_app as create_policy_app
from shared.contracts import USD_V1


AS_OF = date(2026, 11, 2)
SECRET = b"s" * 32
KEY = b"k" * 32
NOW = datetime(2026, 11, 2, 9, 0, tzinfo=KST)
START = datetime(2026, 11, 1, 15, 0, tzinfo=UTC)  # conftest의 오케스트레이션 시작 시각
RETRY = "RETRY"  # conftest가 오케스트레이터에 넘기는 재시도 정책 자리표시
USD = USD_V1.model_dump()


class MemoryStore:
    def __init__(self):
        self.docs, self.etags, self.conflicts = {}, {}, 0

    def upsert(self, container, document):
        self.docs[(container, document["id"])] = deepcopy(document)
        self.etags[(container, document["id"])] = self.etags.get((container, document["id"]), 0) + 1

    def create_if_absent(self, container, document):
        if (container, document["id"]) not in self.docs:
            self.upsert(container, document)

    def read(self, container, item_id, partition_key):
        doc = self.docs.get((container, item_id))
        return {**deepcopy(doc), "_etag": str(self.etags[(container, item_id)])} if doc else None

    def replace(self, container, document, etag):
        key = (container, document["id"])
        if self.conflicts:
            self.conflicts -= 1
            self.etags[key] += 1
        if key not in self.docs or str(self.etags[key]) != etag:
            return False
        self.upsert(container, {k: v for k, v in document.items() if k != "_etag"})
        return True


class MemoryRaw:
    def open_container(self, container):
        pass

    def __init__(self):
        self.blobs = {}

    def put_json(self, container, name, value):
        self.blobs[(container, name)] = json.loads(json.dumps(value))

    def get_json(self, container, name):
        return self.blobs.get((container, name))

    def manifest(self, container):
        names = sorted(n for c, n in self.blobs if c == container)
        if not names:
            return None
        return [{"name": n, "size": len(json.dumps(self.blobs[(container, n)])), "sha256": "h"} for n in names]

    def delete_container(self, container):
        keys = [k for k in self.blobs if k[0] == container]
        for k in keys:
            del self.blobs[k]
        return bool(keys)


class MemoryQueue:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, queue, message):
        if self.fail:
            raise RuntimeError("queue down")
        self.sent.append((queue, message))


class Outbox:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def publish(self, topic, message, message_id):
        if self.fail:
            raise RuntimeError("sb down")
        self.sent.append((topic, message, message_id))



class FoundryRunner:
    """안내문 에이전트는 검사에 걸리는 초안을 내 템플릿을 쓰게 하고, 삭제·확인 호출을 기록한다."""

    def __init__(self, exists=False):
        self.deleted_conversations, self.deleted_containers, self.exists = [], [], exists

    def run(self, spec, input_text, handlers):
        return AgentRun(spec.name, "1", "conv_notice", Draft(title="안내", body="필수 사실이 빠진 초안"), [], 1, 0)

    def delete_conversation(self, conversation_id):
        self.deleted_conversations.append(conversation_id)
        return "deleted"

    def conversation_exists(self, conversation_id):
        return self.exists

    def delete_container(self, container_id):
        self.deleted_containers.append(container_id)
        return True


@pytest.fixture
def mock_client():
    return usd_mock_client()


def usd_mock_client():
    return TestClient(create_mock_app(FlowStore(AS_OF), SECRET, lambda: NOW))


def make_deps(mock_client, agents=None):
    return Deps(
        store=MemoryStore(),
        raw=MemoryRaw(),
        mock=HttpMockApi(client=mock_client),
        policy=HttpPolicyApi(client=TestClient(create_policy_app())),
        events=Outbox(),
        pseudonym_key=KEY,
        clock=lambda: NOW,
        agents=agents,
        queue=MemoryQueue(),
    )


def granted(deps, conversations=("conv_a",)):
    consent, _ = assembled(replace(deps, agents=None))  # 수집 에이전트는 이 테스트의 관심이 아니다
    cid = consent["consent_id"]
    containers = [{"id": "cntr_1", "deleted": False}, {"id": "cntr_2", "deleted": True}]
    _remember_foundry(deps, cid, list(conversations), containers if conversations else [])
    return consent


def consent_for(deps, applicant_id="seller-dailylook-01", application_id="app-1"):
    return request_consent(deps, {**USD, "application_id": application_id, "applicant_id": applicant_id})


def assembled(deps, applicant_id="seller-dailylook-01"):
    consent = consent_for(deps, applicant_id)
    report = assemble_data(
        deps,
        {
            **USD,
            "application_id": "app-1",
            "consent_id": consent["consent_id"],
            "token": consent["token"],
            "scopes": consent["scopes"],
        },
    )
    return consent, report


def end(cid, reason="revoked", trigger="revoke", by="borrower:seller-dailylook-01"):
    return {"consent_id": cid, "reason": reason, "trigger": trigger, "requested_by": by}


def test_delete_consent_data_removes_everything_and_writes_proof(mock_client):
    runner = FoundryRunner()
    deps = make_deps(mock_client, runner)
    consent = granted(deps)
    cid = consent["consent_id"]
    raw = deps.raw.manifest(f"consent-{cid}")

    result = delete_consent_data(deps, end(cid))

    assert result == {"proof_id": cid, "complete": True, "reason": "revoked"}
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert (proof["consent_id"], proof["application_id"], proof["applicant_id"]) == (cid, "app-1", "seller-dailylook-01")
    assert (proof["reason"], proof["trigger"], proof["requested_by"]) == ("revoked", "revoke", "borrower:seller-dailylook-01")
    assert proof["deleted_at"] == NOW.isoformat() and proof["complete"] is True and proof["attempts"] == 1
    assert [(i["kind"], i["target"], i["outcome"]) for i in proof["items"]] == [
        ("raw_container", f"consent-{cid}", "deleted"),
        ("consent_registry", cid, "revoked"),
        ("conversation", "conv_a", "deleted"),
        ("container", "cntr_1", "deleted"),
        ("container", "cntr_2", "deleted"),
    ]
    assert all(i["verified"] for i in proof["items"])
    assert proof["manifest"] == raw and len(proof["manifest_sha256"]) == 64
    assert {r["kind"] for r in proof["retained"]} == {"application_record"}
    assert deps.raw.manifest(f"consent-{cid}") is None
    assert runner.deleted_conversations == ["conv_a"] and runner.deleted_containers == ["cntr_1"]
    doc = deps.store.read("consents", cid, cid)
    assert (doc["status"], doc["ended_at"], doc["deletion_proof_id"]) == ("revoked", NOW.isoformat(), cid)
    assert doc["deletion_complete"] is True
    # 철회 뒤에는 토큰으로 원천 데이터를 다시 가져올 수 없다.
    response = mock_client.get("/mydata/profile", headers={"Authorization": f"Bearer {consent['token']}"})
    assert response.status_code == 401
    topic, message, message_id = deps.events.sent[-1]
    assert (topic, message["type"], message_id) == ("consent", "consent.revoked", f"consent.revoked:{cid}")
    assert message["proof_id"] == cid and proof["event_published"] is True


def test_delete_consent_data_is_idempotent_once_complete(mock_client):
    runner = FoundryRunner()
    deps = make_deps(mock_client, runner)
    cid = granted(deps)["consent_id"]
    delete_consent_data(deps, end(cid))
    again = delete_consent_data(deps, end(cid, "expired", "timer", "system"))
    assert again == {"proof_id": cid, "complete": True, "reason": "revoked"}
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["attempts"] == 1
    assert runner.deleted_conversations == ["conv_a"] and len(deps.events.sent) == 2  # granted + revoked


@pytest.mark.parametrize("enabled", [True, False])
def test_cutover_revoke_and_prove_usd_consent(run_orchestrator, enabled):
    from functools import partial
    from unittest.mock import AsyncMock

    from console.app import create_app
    from consolepreview.fixtures import build_deps
    from shared.contracts import USD_V1
    from tests.console.test_privacy import FakePrivacy
    from tests.console.test_usd_views import token

    mock_client = TestClient(create_mock_app(FlowStore(AS_OF), SECRET, lambda: NOW))
    worker = make_deps(mock_client)
    ui = build_deps()
    ui.usd_origination_enabled = enabled
    ui.privacy = FakePrivacy([], [], [])
    client = TestClient(create_app(ui))
    seller = "seller-bakery-20"
    tags = USD_V1.model_dump()
    app_id = "privacy-usd"
    grant = request_consent(worker, dict(tags, application_id=app_id, applicant_id=seller))
    cid, bearer = grant["consent_id"], grant["token"]
    result = assemble_data(worker, dict(tags, application_id=app_id,
                           **{k: grant[k] for k in ("consent_id", "token", "scopes")}))
    assert result["status"] == "complete"
    ui.privacy.consents[cid] = worker.store.read("consents", cid, cid)

    path = f"/borrower/{seller}/consents"
    csrf = token(client.get(path).text)
    assert client.post(f"{path}/{cid}/revoke", data={"csrf": csrf}).status_code == 202
    queue, msg = ui.queue.sent[-1]
    durable = AsyncMock()
    durable.get_status.return_value = None
    assert queue == "consent-commands"
    for message in (msg, next(s for q, s in worker.queue.sent if s["consent_id"] == cid)):
        assert all(message.get(k) == tags.get(k) for k in tags)
    assert asyncio.run(handle_consent_command(durable, json.dumps(msg), worker.store)) == "started"
    activities = {k: partial(f, worker) for k, f in CONSENT_ACTIVITIES.items()}
    result, _ = run_orchestrator(consent_lifecycle, durable.start_new.await_args.args[-1], activities)
    assert result["reason"] == "revoked" and result["status"] == "deleted"
    proof = worker.store.read(PROOFS_CONTAINER, cid, cid)
    event = worker.events.sent[-1][1]
    assert event["type"] == "consent.revoked" and all(event.get(k) == tags.get(k) for k in tags)
    assert proof["complete"] and proof["manifest"] and all(i["verified"] for i in proof["items"])
    assert worker.raw.manifest(f"consent-{cid}") is None
    assert mock_client.get("/mydata/profile", headers={"Authorization": "Bearer " + bearer}).status_code == 401
    ui.privacy.proofs[cid] = proof
    assert "transactions.json" in client.get(f"{path}/{cid}/proof").text


def test_unverified_foundry_deletion_is_recorded_and_raises(mock_client):
    deps = make_deps(mock_client, FoundryRunner(exists=True))
    cid = granted(deps)["consent_id"]
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(deps, end(cid))
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    conv = next(i for i in proof["items"] if i["kind"] == "conversation")
    assert conv["outcome"] == "deleted" and conv["verified"] is False and proof["complete"] is False
    assert deps.store.read("consents", cid, cid)["status"] == "revoked"
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(deps, end(cid, "expired"))
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert proof["attempts"] == 2 and proof["reason"] == "revoked"  # 처음 끝난 사유를 유지한다


def test_late_foundry_target_invalidates_and_repairs_proof(mock_client, monkeypatch):
    from console.adapters import CosmosPrivacy
    deps = make_deps(mock_client, FoundryRunner())
    cid = granted(deps, conversations=())["consent_id"]
    assert delete_consent_data(deps, end(cid))["complete"]
    send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})
    def reader(container):
        return SimpleNamespace(read_item=lambda item, partition_key: deps.store.read(container, item, partition_key))
    privacy = CosmosPrivacy(reader("consents"), reader(PROOFS_CONTAINER), None)
    def current():
        return privacy.get_proof(cid)["complete"]
    deps.agents.exists = True
    _remember_foundry(deps, cid, ["late"], [])
    assert not current()
    assert not [n for n in privacy.get_consent(cid)["notices"] if n["kind"] == "deletion"]
    with pytest.raises(LookupError):
        send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})
    cosmos = repair_scan(deps.store, cid)
    monkeypatch.setattr(deps.store, "pending_raw_repairs", cosmos.pending_raw_repairs, raising=False)
    assert cosmos.pending_raw_repairs() == [cid]
    deps.agents.exists = False
    sweep_raw_repairs(deps)
    assert current()
    _remember_foundry(deps, cid, ["late"], [])
    assert current() and deps.agents.deleted_conversations.count("late") == 2
    assert any(i["target"] == "late" and i["verified"] for i in deps.store.read(PROOFS_CONTAINER, cid, cid)["items"])
    sweep_raw_repairs(deps)
    sweep_raw_repairs(deps)
    assert len([n for n in privacy.get_consent(cid)["notices"] if n["kind"] == "deletion"]) == 1
    assert not cosmos.pending_raw_repairs()


def test_origination_does_not_use_wrong_product_grant(mock_client, monkeypatch):
    from shared.contracts import USD_V1
    deps = make_deps(mock_client)
    create = deps.mock.create_consent
    # Mock은 상품 없는 동의를 받지 않는다. 상품 필드를 빼고 답하는 Mock을 흉내 내 오케스트레이터 검사를 확인한다.
    monkeypatch.setattr(deps.mock, "create_consent", lambda *a, **kw: {
        k: v for k, v in create(*a, **kw).items() if k not in USD_V1.model_dump()})
    with pytest.raises(ValueError, match="product mismatch"):
        request_consent(deps, dict(USD_V1.model_dump(), application_id="app-1", applicant_id="seller-bakery-20"))
    assert not deps.store.docs and not deps.queue.sent and not deps.events.sent


def test_wrong_product_grant_is_revoked_at_provider(mock_client, monkeypatch):
    from shared.contracts import USD_V1
    deps = make_deps(mock_client)
    create, revoke, revoked = deps.mock.create_consent, deps.mock.revoke, []
    monkeypatch.setattr(deps.mock, "create_consent", lambda *a, **kw: {
        k: v for k, v in create(*a, **kw).items() if k not in USD_V1.model_dump()})
    monkeypatch.setattr(deps.mock, "revoke", lambda cid: revoked.append(cid) or revoke(cid))
    with pytest.raises(ValueError, match="product mismatch"):
        request_consent(deps, dict(USD_V1.model_dump(), application_id="app-1", applicant_id="seller-bakery-20"))
    assert len(revoked) == 1 and not deps.store.docs

def test_deletion_without_agents_is_incomplete_only_when_foundry_items_exist(mock_client):
    deps = make_deps(mock_client)
    cid = granted(deps)["consent_id"]
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(deps, end(cid))
    conv = next(i for i in deps.store.read(PROOFS_CONTAINER, cid, cid)["items"] if i["kind"] == "conversation")
    assert (conv["outcome"], conv["detail"]) == ("failed", "agents_disabled")

    clean = granted(deps, conversations=())["consent_id"]
    assert delete_consent_data(deps, end(clean, "expired", "timer", "system"))["complete"] is True


def test_revoke_after_mock_restart_is_recorded_and_verified(mock_client):
    deps = make_deps(mock_client, FoundryRunner())
    cid = granted(deps)["consent_id"]
    restarted = usd_mock_client()
    fresh = replace(deps, mock=HttpMockApi(client=restarted))
    delete_consent_data(fresh, end(cid))
    item = next(i for i in deps.store.read(PROOFS_CONTAINER, cid, cid)["items"] if i["kind"] == "consent_registry")
    assert (item["outcome"], item["verified"]) == ("revoked", True)


@pytest.mark.parametrize("status", [404, 200, 202, 503])
def test_registry_requires_acknowledgement_before_proof_and_notice(mock_client, status, caplog):
    deps = make_deps(mock_client)
    cid = consent_for(deps)["consent_id"]
    replies = iter([status, 204])
    with httpx.Client(base_url="https://synthetic.invalid", transport=httpx.MockTransport(
        lambda _: httpx.Response(next(replies), text="synthetic-private-body")
    )) as client:
        worker = replace(deps, mock=HttpMockApi(client=client))
        with pytest.raises(IncompleteDeletion):
            delete_consent_data(worker, end(cid))
        proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
        registry = next(i for i in proof["items"] if i["kind"] == "consent_registry")
        assert not proof["complete"] and not registry["verified"]
        with pytest.raises(LookupError):
            send_consent_notice(worker, {"consent_id": cid, "kind": "deletion"})
        assert delete_consent_data(worker, end(cid))["complete"]
        assert send_consent_notice(worker, {"consent_id": cid, "kind": "deletion"})["kind"] == "deletion"
        assert "synthetic-private-body" not in caplog.text + str(registry)


@pytest.mark.parametrize("partial", [False, True])
def test_interrupted_assessment_is_deleted_after_successful_redelivery(mock_client, partial, caplog):
    from agents.runtime import AgentError
    from journey.activities import assess_credit
    from tests.orchestrator.test_activities import UnderwritingRunner, assess_input

    deps = make_deps(mock_client)
    grant, payload = assess_input(deps)
    cid = grant["consent_id"]

    class Interrupted(FoundryRunner):
        def run(self, *args, register):
            register("conv_partial", ["container_partial"])
            if partial:
                raise AgentError("synthetic-private-error", "conv_partial", ("container_partial",))
            raise TimeoutError("synthetic-private-error")

    worker = replace(deps, agents=Interrupted())
    assert assess_credit(worker, payload)["assessment"] is None
    assert assess_credit(replace(deps, agents=UnderwritingRunner()), payload)["assessment"]
    # Both attempts released their fences; the interrupted one had registered its targets before sending data.
    assert delete_consent_data(worker, end(cid))["complete"]
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert proof["event_published"] and not proof["foundry_inventory_pending"]
    verified = {i["target"] for i in proof["items"] if i["verified"]}
    assert {"conv_1", "conv_2", "conv_partial", "container_partial"} <= verified
    assert send_consent_notice(worker, {"consent_id": cid, "kind": "deletion"})["kind"] == "deletion"
    assert "synthetic-private-error" not in caplog.text


def test_retry_of_unfinished_legacy_proof_rechecks_absent_registry(mock_client):
    deps = make_deps(mock_client)
    cid = granted(deps)["consent_id"]
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(deps, end(cid))
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    registry = next(i for i in proof["items"] if i["kind"] == "consent_registry")
    registry.update(outcome="absent", verified=True)
    deps.store.upsert(PROOFS_CONTAINER, proof)
    assert delete_consent_data(replace(deps, agents=FoundryRunner()), end(cid))["complete"]
    registry = next(i for i in deps.store.read(PROOFS_CONTAINER, cid, cid)["items"] if i["kind"] == "consent_registry")
    assert registry["outcome"] == "revoked"


def test_text_only_analyst_targets_are_deleted_after_confirmed_redelivery(mock_client):
    from journey.activities import assess_credit
    from tests.agents.test_runtime import FakeFoundry, agents, ci, done, fc, tool_round
    from tests.orchestrator.test_activities import ANALYST_DRAFT, REVIEW, assess_input

    deps = make_deps(mock_client)
    grant, payload = assess_input(deps)
    cid = grant["consent_id"]
    text_only = httpx.Response(200, json={"status": "completed", "output_text": json.dumps(ANALYST_DRAFT)})
    first = agents(FakeFoundry(tool_round(ci("cntr_known"), fc("f", "get_metrics", {})), text_only, done(REVIEW)))
    assert assess_credit(replace(deps, agents=first), payload)["assessment"] is None
    good = agents(FakeFoundry(done(ANALYST_DRAFT), done(REVIEW)))
    assert assess_credit(replace(deps, agents=good), payload)["assessment"]
    worker = replace(deps, agents=FoundryRunner())
    # The unenumerated output no longer holds the fence: the only container it could use was pre-registered.
    assert delete_consent_data(worker, end(cid))["complete"]
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert not proof["foundry_inventory_pending"]
    assert {"conv_1", "cntr_pre"} <= {i["target"] for i in proof["items"] if i["verified"]}
    assert send_consent_notice(worker, {"kind": "deletion", "consent_id": cid})["kind"] == "deletion"


def test_overlapping_delivery_cannot_release_other_assessment(mock_client):
    from journey.activities import assess_credit
    from tests.orchestrator.test_activities import UnderwritingRunner, assess_input

    deps = make_deps(mock_client)
    grant, payload = assess_input(deps)
    cid = grant["consent_id"]

    class Overlapping(FoundryRunner):
        def run(self, *args, register):
            assert assess_credit(replace(deps, agents=UnderwritingRunner()), payload)["assessment"]
            with pytest.raises(IncompleteDeletion):
                delete_consent_data(worker, end(cid))
            return UnderwritingRunner().run(*args, register=register)

    worker = replace(deps, agents=Overlapping())
    with pytest.raises(ConsentEnded):
        assess_credit(worker, payload)
    assert delete_consent_data(worker, end(cid))["complete"]
    assert not worker.store.read(PROOFS_CONTAINER, cid, cid)["foundry_inventory_pending"]


class Inventory(FoundryRunner):
    """Project container inventory for fence reconciliation."""

    def __init__(self, listed=(), gone=(), **kw):
        super().__init__(**kw)
        self.listed, self.cutoffs, self.gone, self.probed = listed, [], set(gone), []

    def list_containers(self, created_after):
        self.cutoffs.append(created_after)
        return None if self.listed is None else list(self.listed)

    def container_gone(self, container_id):
        self.probed.append(container_id)
        return container_id in self.gone


def live(cid, offset=60, status="running"):
    return {"id": cid, "created_at": int(NOW.timestamp()) + offset, "status": status}


def failed_then_redelivered(mock_client):
    from agents.runtime import AgentError
    from journey.activities import assess_credit
    from tests.orchestrator.test_activities import UnderwritingRunner, assess_input

    deps = make_deps(mock_client)
    grant, payload = assess_input(deps)

    class Transient(FoundryRunner):
        def run(self, *args, register):
            register("conv_partial", ["container_partial"])
            raise AgentError("POST /openai/v1/responses: HTTP 424", "conv_partial", ("container_partial",))

    assert assess_credit(replace(deps, agents=Transient()), payload)["assessment"] is None
    assert assess_credit(replace(deps, agents=UnderwritingRunner()), payload)["assessment"]
    # Attempts now release their own fences. Leave a stopped pre-registration fence so the inventory
    # reconciliation below stays covered until it is removed.
    fenced(deps, grant["consent_id"], {"started_at": NOW.isoformat(), "stopped_at": NOW.isoformat()})
    return deps, grant["consent_id"]


def test_transient_failure_then_retry_completes_deletion_after_empty_inventory(mock_client):
    deps, cid = failed_then_redelivered(mock_client)
    runner = Inventory([live("cntr_old", offset=-3600), live("cntr_gone", status="expired"), live("container_partial")])
    # The server may still be running the abandoned response, so a just-stopped fence waits out the grace period.
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(replace(deps, agents=runner), end(cid))
    assert runner.cutoffs == []
    later = NOW + consent_module.FENCE_STOP_GRACE
    proof = delete_consent_data(replace(deps, agents=runner, clock=lambda: later), end(cid))
    assert proof["complete"]
    assert runner.cutoffs == [int(NOW.timestamp()) - 300]
    stored = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert not stored["foundry_inventory_pending"] and stored["event_published"]
    doc = deps.store.read("consents", cid, cid)
    assert doc["assessment_runs"] == [] and doc["assessment_run_meta"] == {}
    (entry,) = doc["fence_reconciliations"]
    assert (len(entry["runs"]), entry["checked"]) == (1, 3)


@pytest.mark.parametrize("listed", [None, [live("cntr_other")]])
def test_unknown_or_live_inventory_keeps_fence(mock_client, listed):
    deps, cid = failed_then_redelivered(mock_client)
    runner = Inventory(listed)
    later = NOW + consent_module.FENCE_STOP_GRACE
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(replace(deps, agents=runner, clock=lambda: later), end(cid))
    assert runner.cutoffs == [int(NOW.timestamp()) - 300]
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["foundry_inventory_pending"]
    doc = deps.store.read("consents", cid, cid)
    assert len(doc["assessment_runs"]) == 1 and "fence_reconciliations" not in doc


def test_listed_running_container_confirmed_expired_releases_fence(mock_client):
    # The list endpoint can keep reporting an expired container as running; its own GET is authoritative.
    deps, cid = failed_then_redelivered(mock_client)
    runner = Inventory([live("cntr_stale")], gone={"cntr_stale"})
    later = NOW + consent_module.FENCE_STOP_GRACE
    assert delete_consent_data(replace(deps, agents=runner, clock=lambda: later), end(cid))["complete"]
    assert runner.probed == ["cntr_stale"]


@pytest.mark.parametrize(("idle_minutes", "probed"), [(10, False), (22, False), (26, True)])
def test_probe_waits_for_listed_expiry(mock_client, idle_minutes, probed):
    # Retrieving a container refreshes last_active_at, so probing a live one would keep it alive forever.
    deps, cid = failed_then_redelivered(mock_client)
    later = NOW + consent_module.FENCE_STOP_GRACE
    listed = dict(live("cntr_busy"), last_active_at=int((later - timedelta(minutes=idle_minutes)).timestamp()),
                  expires_after={"anchor": "last_active_at", "minutes": 20})
    runner = Inventory([listed], gone={"cntr_busy"})
    run = lambda: delete_consent_data(replace(deps, agents=runner, clock=lambda: later), end(cid))  # noqa: E731
    if probed:
        assert run()["complete"]
    else:
        with pytest.raises(IncompleteDeletion):
            run()
    assert runner.probed == (["cntr_busy"] if probed else [])


def fenced(deps, cid, meta):
    def add(doc):
        doc.setdefault("assessment_runs", []).append("run_x")
        if meta is not None:
            doc.setdefault("assessment_run_meta", {})["run_x"] = meta

    consent_module.update_doc(deps.store, "consents", cid, cid, add)


def test_running_fence_is_not_reconciled(mock_client):
    deps = make_deps(mock_client)
    cid = granted(deps)["consent_id"]
    fenced(deps, cid, {"started_at": (NOW - timedelta(minutes=30)).isoformat()})
    runner = Inventory([])
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(replace(deps, agents=runner), end(cid))
    assert runner.cutoffs == [] and deps.store.read("consents", cid, cid)["assessment_runs"] == ["run_x"]


@pytest.mark.parametrize(("meta", "granted_at", "cutoff"), [
    ({"started_at": (NOW - timedelta(hours=1)).isoformat()}, True, int((NOW - timedelta(hours=1, minutes=5)).timestamp())),
    (None, True, int(NOW.timestamp()) - 300),
    (None, False, 0),
])
def test_stale_or_legacy_fence_is_reconciled(mock_client, meta, granted_at, cutoff):
    deps = make_deps(mock_client)
    cid = granted(deps)["consent_id"]
    fenced(deps, cid, meta)
    if not granted_at:
        consent_module.update_doc(deps.store, "consents", cid, cid, lambda doc: doc.pop("granted_at") and None)
    runner = Inventory([])
    assert delete_consent_data(replace(deps, agents=runner), end(cid))["complete"]
    assert runner.cutoffs == [cutoff]


def test_delete_unknown_consent_raises(mock_client):
    with pytest.raises(LookupError):
        delete_consent_data(make_deps(mock_client), end("nope"))


def test_renewal_notice_is_appended_to_consent(mock_client):
    deps = make_deps(mock_client)
    cid = granted(deps, conversations=())["consent_id"]
    result = send_consent_notice(deps, {"consent_id": cid, "kind": "renewal"})
    assert result == {"kind": "renewal", "source": "template", "title": result["title"]}
    (notice,) = deps.store.read("consents", cid, cid)["notices"]
    assert (notice["kind"], notice["source"], notice["at"]) == ("renewal", "template", NOW.isoformat())
    assert "Revoke consent" in notice["body"] and notice["record"] == {"error": "agents_disabled"}


def test_deletion_notice_needs_complete_proof_and_is_sent_once(mock_client):
    deps = make_deps(mock_client, FoundryRunner())
    cid = granted(deps)["consent_id"]
    with pytest.raises(LookupError):
        send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})
    delete_consent_data(deps, end(cid))
    first = send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})
    second = send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})
    assert first == second
    notices = deps.store.read("consents", cid, cid)["notices"]
    assert [n["kind"] for n in notices] == ["deletion"] and cid in notices[0]["body"]
    assert notices[0]["source"] == "template" and notices[0]["issues"]
    assert notices[0]["record"]["conversations"] == {"conv_notice": "deleted"}


def test_consent_activities_are_registered_separately():
    assert set(CONSENT_ACTIVITIES) == {"delete_consent_data", "send_consent_notice"}


# --- 수명주기 오케스트레이션 ---

EXPIRES = START + timedelta(days=20)


def lifecycle_acts(**overrides):
    base = {
        "send_consent_notice": lambda p: {"kind": p["kind"], "source": "template", "title": "t"},
        "delete_consent_data": lambda p: {"proof_id": p["consent_id"], "complete": True, "reason": p["reason"]},
    }
    return base | overrides


@pytest.fixture
def run_lifecycle(run_orchestrator):
    def run(outcomes=(), acts=None, **start):
        payload = {**USD, "consent_id": "c-1", "expires_at": EXPIRES.isoformat(), **start}
        return run_orchestrator(consent_lifecycle, json.dumps(payload), acts or lifecycle_acts(), outcomes)

    return run


def names(ctx):
    return [(c.name, c.input.get("kind") or c.input.get("trigger")) for c in ctx.calls]


def boom(_):
    raise RuntimeError("down")


def test_lifecycle_waits_in_chunks_reminds_then_expires(run_lifecycle):
    result, ctx = run_lifecycle([("timer",)] * 5)
    assert result == {"consent_id": "c-1", "status": "deleted", "reason": "expired", "notice": "sent"}
    days = [(t.input - START).days for t in ctx.timers]
    assert days == [6, 12, 13, 19, 20]
    assert names(ctx) == [
        ("send_consent_notice", "renewal"),
        ("delete_consent_data", "timer"),
        ("send_consent_notice", "deletion"),
    ]
    delete = ctx.called("delete_consent_data")[0]
    assert delete.retry == RETRY and delete.input == {
        **USD, "consent_id": "c-1", "reason": "expired", "trigger": "timer", "requested_by": "system"
    }
    assert ctx.called("send_consent_notice")[0].retry is None
    assert ctx.custom_status == "deleted"


def test_revoke_during_wait_deletes_without_renewal(run_lifecycle):
    result, ctx = run_lifecycle([("timer",), ("revoke", {"requested_by": "borrower:seller-dailylook-01"})])
    assert result["reason"] == "revoked" and result["status"] == "deleted"
    assert names(ctx) == [("delete_consent_data", "revoke"), ("send_consent_notice", "deletion")]
    assert ctx.called("delete_consent_data")[0].input["requested_by"] == "borrower:seller-dailylook-01"
    assert ctx.timers[-1].cancelled


def test_remind_now_sends_renewal_once_and_expire_now_ends(run_lifecycle):
    outcomes = [("remind_now", {"requested_by": "officer"}), ("timer",), ("expire_now", json.dumps({"requested_by": "officer"}))]
    result, ctx = run_lifecycle(outcomes)
    assert result["reason"] == "expired"
    assert names(ctx) == [
        ("send_consent_notice", "renewal"),
        ("delete_consent_data", "expire_now"),
        ("send_consent_notice", "deletion"),
    ]
    assert [e.name for e in ctx.events].count("remind_now") == 2
    # 안내를 보냈으니 다음 대기는 갱신 시점이 아니라 만료 시점을 향한다.
    assert (ctx.timers[1].input - START).days == 6 and (ctx.timers[2].input - START).days == 12


def test_initial_action_runs_without_waiting(run_lifecycle):
    result, ctx = run_lifecycle(initial="revoke", requested_by="borrower:x")
    assert result["reason"] == "revoked" and not ctx.timers
    assert ctx.called("delete_consent_data")[0].input["requested_by"] == "borrower:x"


def test_initial_remind_now_then_waits_for_expiry(run_lifecycle):
    result, ctx = run_lifecycle([("timer",)] * 4, initial="remind_now")
    assert names(ctx)[0] == ("send_consent_notice", "renewal")
    assert [(t.input - START).days for t in ctx.timers] == [6, 12, 18, 20]
    assert result["status"] == "deleted"


def test_already_expired_consent_is_deleted_without_renewal(run_lifecycle):
    result, ctx = run_lifecycle(expires_at=(START - timedelta(days=1)).isoformat())
    assert names(ctx) == [("delete_consent_data", "timer"), ("send_consent_notice", "deletion")]
    assert result["reason"] == "expired" and not ctx.timers


def test_renewal_notice_failure_does_not_stop_expiry(run_lifecycle):
    acts = lifecycle_acts(send_consent_notice=boom)
    result, ctx = run_lifecycle([("timer",)] * 5, acts)
    assert result == {"consent_id": "c-1", "status": "deleted", "reason": "expired", "notice": "failed"}


def test_deletion_failure_skips_deletion_notice(run_lifecycle):
    result, ctx = run_lifecycle(initial="expire_now", acts=lifecycle_acts(delete_consent_data=boom))
    assert result == {"consent_id": "c-1", "status": "deletion_failed", "reason": "expired", "error": "down"}
    assert not ctx.called("send_consent_notice") and ctx.custom_status == "deletion_failed"


def end_payload(days, purpose="declined"):
    return {"requested_by": "system:journey", "purpose": purpose,
            "delete_at": (START + timedelta(days=days)).isoformat()}


def test_purpose_end_moves_expiry_and_skips_renewal(run_lifecycle):
    result, ctx = run_lifecycle([("purpose_end", end_payload(3)), ("timer",)])
    assert result == {"consent_id": "c-1", "status": "deleted", "reason": "purpose_ended", "notice": "sent"}
    assert names(ctx) == [("delete_consent_data", "purpose_end"), ("send_consent_notice", "deletion")]
    assert ctx.timers[-1].input == START + timedelta(days=3)
    assert ctx.called("delete_consent_data")[0].input["requested_by"] == "system:journey"


def test_earlier_purpose_end_wins(run_lifecycle):
    _, ctx = run_lifecycle([("purpose_end", end_payload(3)), ("purpose_end", end_payload(9)), ("timer",)])
    assert ctx.timers[-1].input == START + timedelta(days=3)
    assert [e.name for e in ctx.events].count("purpose_end") == 3


def test_revoke_during_purpose_grace_deletes_as_revoked(run_lifecycle):
    result, ctx = run_lifecycle([("purpose_end", end_payload(3)), ("revoke", {"requested_by": "borrower:x"})])
    assert result["reason"] == "revoked"
    assert ctx.called("delete_consent_data")[0].input["requested_by"] == "borrower:x"


def test_past_delete_at_deletes_without_timer(run_lifecycle):
    result, ctx = run_lifecycle([("purpose_end", end_payload(-1))])
    assert result["reason"] == "purpose_ended" and len(ctx.timers) == 1  # 첫 대기 타이머만


def test_remind_now_after_purpose_end_sends_no_renewal(run_lifecycle):
    outcomes = [("purpose_end", end_payload(3)), ("remind_now", {"requested_by": "officer"}), ("timer",)]
    result, ctx = run_lifecycle(outcomes)
    assert result["reason"] == "purpose_ended"
    assert names(ctx) == [("delete_consent_data", "purpose_end"), ("send_consent_notice", "deletion")]
    assert [e.name for e in ctx.events].count("remind_now") == 2
    assert ctx.timers[-1].input == START + timedelta(days=3)
    assert ctx.called("delete_consent_data")[0].input["requested_by"] == "system:journey"
    assert ctx.custom_status == "deleted"


def test_initial_purpose_end_waits_for_grace(run_lifecycle):
    result, ctx = run_lifecycle([("timer",)], initial="purpose_end", requested_by="system:journey",
                                delete_at=(START + timedelta(days=2)).isoformat())
    assert result["reason"] == "purpose_ended" and ctx.timers[0].input == START + timedelta(days=2)
    assert names(ctx) == [("delete_consent_data", "purpose_end"), ("send_consent_notice", "deletion")]
    assert ctx.custom_status == "deleted"


# --- 큐 처리 ---


class FakeClient:
    def __init__(self, statuses=None):
        self.statuses = statuses or {}
        self.started, self.raised = [], []

    async def get_status(self, instance_id):
        return SimpleNamespace(runtime_status=self.statuses.get(instance_id))

    async def start_new(self, name, instance_id, payload):
        self.started.append((name, instance_id, payload))
        return instance_id

    async def raise_event(self, instance_id, name, payload):
        self.raised.append((instance_id, name, payload))


def command(**fields):
    return json.dumps({**USD, "consent_id": "c-1", "action": "revoke", "requested_by": "borrower:a", **fields})


def test_lifecycle_start_starts_once():
    body = json.dumps({**USD, "consent_id": "c-1", "expires_at": EXPIRES.isoformat()})
    store = MemoryStore()
    store.upsert("consents", {**USD, "id": "c-1", "consent_id": "c-1", "expires_at": EXPIRES.isoformat()})
    client = FakeClient()
    assert asyncio.run(handle_lifecycle_start(client, body, store)) == "consent-c-1"
    (name, instance, payload) = client.started[0]
    assert (name, instance, payload["consent_id"]) == (LIFECYCLE_ORCHESTRATOR, "consent-c-1", "c-1")
    running = FakeClient({"consent-c-1": "Running"})
    assert asyncio.run(handle_lifecycle_start(running, body, store)) is None and not running.started
    assert asyncio.run(handle_lifecycle_start(client, "{}", store)) is None


def test_lifecycle_start_input_omits_absent_delete_at():
    # 이전 빌드의 LifecycleStart는 delete_at을 모른다(extra="forbid"). 롤백 뒤 재생이 깨지지 않게 None은 싣지 않는다.
    body = json.dumps({**USD, "consent_id": "c-1", "expires_at": EXPIRES.isoformat()})
    store = MemoryStore()
    store.upsert("consents", {**USD, "id": "c-1", "consent_id": "c-1", "expires_at": EXPIRES.isoformat(), "status": "granted"})
    client = FakeClient()
    asyncio.run(handle_lifecycle_start(client, body, store))
    backfill = FakeClient({"consent-c-1": "Failed"})
    asyncio.run(handle_consent_command(backfill, command(action="expire_now"), store))
    for (_, _, payload) in (client.started[0], backfill.started[0]):
        assert "delete_at" not in payload


@pytest.mark.parametrize("status", ["Running", "Pending"])
def test_command_raises_event_and_withdraws_running_journey(status):
    client = FakeClient({"consent-c-1": status, "app-1": "Running"})
    store = MemoryStore()
    store.upsert("consents", {**USD, "id": "c-1", "application_id": "app-1"})
    assert asyncio.run(handle_consent_command(client, command(application_id="app-1"), store)) == "raised"
    assert client.raised == [
        ("consent-c-1", "revoke", {**USD, "requested_by": "borrower:a"}),
        ("app-1", "consent_withdrawn", {**USD, "consent_id": "c-1", "requested_by": "borrower:a"}),
    ]


def test_command_does_not_withdraw_finished_journey_or_on_other_actions():
    client = FakeClient({"consent-c-1": "Running", "app-1": "Completed"})
    store = MemoryStore()
    store.upsert("consents", {**USD, "id": "c-1", "application_id": "app-1"})
    asyncio.run(handle_consent_command(client, command(application_id="app-1"), store))
    asyncio.run(handle_consent_command(client, command(action="remind_now", application_id="app-1"), store))
    assert [r[1] for r in client.raised] == ["revoke", "remind_now"]


def test_command_without_lifecycle_backfills_from_consent_doc():
    store = MemoryStore()
    store.upsert("consents", {**USD, "id": "c-1", "consent_id": "c-1", "expires_at": EXPIRES.isoformat(), "status": "granted"})
    client = FakeClient({"consent-c-1": "Failed"})
    assert asyncio.run(handle_consent_command(client, command(action="expire_now", requested_by="officer"), store)) == "started"
    (name, instance, payload) = client.started[0]
    assert (name, instance) == (LIFECYCLE_ORCHESTRATOR, "consent-c-1")
    assert (payload["initial"], payload["requested_by"]) == ("expire_now", "officer")
    assert datetime.fromisoformat(payload["expires_at"]) == EXPIRES


@pytest.mark.parametrize(("ended", "initial"), [("revoked", "revoke"), ("expired", "expire_now")])
def test_command_after_failed_deletion_restarts_lifecycle_to_retry(ended, initial):
    store = MemoryStore()
    store.upsert("consents", {**USD, "id": "c-1", "consent_id": "c-1", "expires_at": EXPIRES.isoformat(), "status": ended,
                              "application_id": "app-1", "deletion_complete": False})
    client = FakeClient({"consent-c-1": "Completed", "app-1": "Running"})
    cmd = command(action="remind_now", requested_by="officer", application_id="app-1")
    assert asyncio.run(handle_consent_command(client, cmd, store)) == "retried"
    (name, instance, payload) = client.started[0]
    assert (name, instance, payload["initial"], payload["requested_by"]) == (
        LIFECYCLE_ORCHESTRATOR, "consent-c-1", initial, "officer")
    assert not client.raised
    store.upsert("consents", {**store.read("consents", "c-1", "c-1"), "deletion_complete": True})
    again = FakeClient({"consent-c-1": "Completed"})
    assert asyncio.run(handle_consent_command(again, cmd, store)) == "ignored" and not again.started


DELETE_AT = (START + timedelta(days=30)).isoformat()


def purpose_command(delete_at=DELETE_AT, purpose="declined"):
    return command(action="purpose_end", requested_by="system:journey", purpose=purpose, delete_at=delete_at)


def granted_doc(store, **fields):
    store.upsert("consents", {**USD, "id": "c-1", "consent_id": "c-1", "application_id": "app-1",
                              "expires_at": EXPIRES.isoformat(), "status": "granted", **fields})


def test_purpose_end_command_records_schedule_and_raises_event():
    store = MemoryStore()
    granted_doc(store)
    client = FakeClient({"consent-c-1": "Running", "app-1": "Running"})
    assert asyncio.run(handle_consent_command(client, purpose_command(), store)) == "raised"
    record = store.read("consents", "c-1", "c-1")["purpose_end"]
    assert (record["purpose"], datetime.fromisoformat(record["delete_at"])) == ("declined", START + timedelta(days=30))
    assert datetime.fromisoformat(record["at"]).tzinfo is not None
    assert store.read("consents", "c-1", "c-1")["status"] == "granted"
    ((instance, name, payload),) = client.raised  # 철회가 아니므로 신청 여정에는 알리지 않는다
    assert (instance, name) == ("consent-c-1", "purpose_end")
    assert payload == {**USD, "requested_by": "system:journey", "purpose": "declined", "delete_at": record["delete_at"]}


def test_purpose_end_keeps_earlier_recorded_delete_at():
    store = MemoryStore()
    earlier = {"purpose": "declined", "at": START.isoformat(), "delete_at": (START + timedelta(days=5)).isoformat()}
    granted_doc(store, purpose_end=earlier)
    client = FakeClient({"consent-c-1": "Running"})
    assert asyncio.run(handle_consent_command(client, purpose_command(purpose="loan_repaid"), store)) == "raised"
    assert store.read("consents", "c-1", "c-1")["purpose_end"] == earlier
    assert client.raised[0][1] == "purpose_end"
    assert datetime.fromisoformat(client.raised[0][2]["delete_at"]) == START + timedelta(days=5)


def test_purpose_end_without_lifecycle_starts_with_delete_at():
    store = MemoryStore()
    granted_doc(store)
    client = FakeClient({"consent-c-1": "Failed"})
    assert asyncio.run(handle_consent_command(client, purpose_command(), store)) == "started"
    (_, _, payload) = client.started[0]
    assert payload["initial"] == "purpose_end" and payload["requested_by"] == "system:journey"
    assert datetime.fromisoformat(payload["delete_at"]) == START + timedelta(days=30)
    assert store.read("consents", "c-1", "c-1")["purpose_end"]["purpose"] == "declined"


def test_purpose_end_for_deleted_consent_is_ignored_and_doc_untouched():
    store = MemoryStore()
    granted_doc(store, status="purpose_ended", deletion_complete=True)
    before = store.read("consents", "c-1", "c-1")
    client = FakeClient({"consent-c-1": "Completed"})
    assert asyncio.run(handle_consent_command(client, purpose_command(), store)) == "ignored"
    assert store.read("consents", "c-1", "c-1") == before and not client.raised and not client.started


def test_command_after_failed_purpose_end_deletion_retries_with_recorded_delete_at():
    store = MemoryStore()
    record = {"purpose": "declined", "at": START.isoformat(), "delete_at": (START + timedelta(days=5)).isoformat()}
    granted_doc(store, status="purpose_ended", deletion_complete=False, purpose_end=record)
    before = store.read("consents", "c-1", "c-1")
    client = FakeClient({"consent-c-1": "Completed"})
    assert asyncio.run(handle_consent_command(client, command(action="remind_now", requested_by="officer"), store)) == "retried"
    (_, _, payload) = client.started[0]
    assert payload["initial"] == "purpose_end"
    assert datetime.fromisoformat(payload["delete_at"]) == START + timedelta(days=5)
    assert store.read("consents", "c-1", "c-1") == before


def test_command_for_unknown_completed_or_invalid_is_dropped():
    assert asyncio.run(handle_consent_command(FakeClient(), command(), MemoryStore())) == "unknown"
    done = FakeClient({"consent-c-1": "Completed", "app-1": "Running"})
    assert asyncio.run(handle_consent_command(done, command(application_id="app-1"), MemoryStore())) == "ignored"
    assert not done.raised and not done.started
    assert asyncio.run(handle_consent_command(FakeClient(), command(action="extend"), MemoryStore())) == "invalid"


@pytest.mark.parametrize("stored", [USD, {}])
def test_lifecycle_and_command_dispatch_only_for_matching_stored_contract(stored):
    store = MemoryStore()
    store.upsert("consents", dict(stored, id="c-1", application_id="app-1", expires_at=EXPIRES.isoformat()))
    client = FakeClient()

    def start(meta):
        return asyncio.run(handle_lifecycle_start(client, json.dumps(dict(meta, consent_id="c-1",
                                  expires_at=EXPIRES.isoformat())), store))

    untagged = json.dumps({k: v for k, v in json.loads(command()).items() if k not in USD})
    assert start({}) is None
    assert asyncio.run(handle_consent_command(client, untagged, store)) == "invalid"
    if not stored:  # 태그 없는 옛 동의는 USD 명령으로도 다루지 않는다.
        assert start(USD) is None
        assert asyncio.run(handle_consent_command(client, command(), store)) == "invalid"
        assert not client.raised and not client.started
        return
    assert start(USD) == "consent-c-1"
    client.statuses["consent-c-1"] = "Running"
    assert asyncio.run(handle_consent_command(client, command(application_id="other"), store)) == "invalid"
    assert not client.raised
    assert asyncio.run(handle_consent_command(client, command(), store)) == "raised"
    assert client.raised[-1][2] == dict(USD, requested_by="borrower:a")


class PendingDeleteRaw(MemoryRaw):
    """Azure는 컨테이너 삭제를 202로 받고 나중에 지워서, 직후에는 빈 컨테이너가 남아 보인다."""

    def __init__(self):
        super().__init__()
        self.pending = set()

    def manifest(self, container):
        found = super().manifest(container)
        return [] if found is None and container in self.pending else found

    def delete_container(self, container):
        self.pending.add(container)
        return super().delete_container(container)


def test_raw_container_is_verified_while_empty_container_deletion_is_pending(mock_client):
    deps = replace(make_deps(mock_client, FoundryRunner()), raw=PendingDeleteRaw())
    cid = granted(deps)["consent_id"]

    assert delete_consent_data(deps, end(cid))["complete"] is True
    item = deps.store.read(PROOFS_CONTAINER, cid, cid)["items"][0]
    assert (item["kind"], item["outcome"], item["verified"]) == ("raw_container", "deleted", True)


class AsyncDeleteContainer:
    """컨테이너 삭제 요청은 받아 두기만 하고 blob 목록은 그대로 보이는 Azure 동작을 흉내 낸다."""

    def __init__(self, names):
        self.blobs = {n: b"{}" for n in names}
        self.delete_requested = False

    def list_blobs(self):
        return [SimpleNamespace(name=n) for n in self.blobs]

    def download_blob(self, name):
        return SimpleNamespace(readall=lambda: self.blobs[name])

    def delete_blob(self, name):
        del self.blobs[name]

    def delete_container(self):
        self.delete_requested = True


@pytest.fixture
def azure_errors(monkeypatch):
    """개발 venv에는 azure-core가 없어 함수 앱 의존성의 예외 모듈만 대신 넣는다."""
    try:
        import azure.core.exceptions  # noqa: F401
    except ModuleNotFoundError:
        errors = ModuleType("azure.core.exceptions")
        errors.ResourceNotFoundError = type("ResourceNotFoundError", (Exception,), {})
        monkeypatch.setitem(sys.modules, "azure.core", ModuleType("azure.core"))
        monkeypatch.setitem(sys.modules, "azure.core.exceptions", errors)


def test_blob_store_deletes_blobs_so_pending_container_is_empty_at_once(azure_errors):
    container = AsyncDeleteContainer(["pg.json", "tax.json"])
    store = BlobRawStore.__new__(BlobRawStore)
    store._svc = SimpleNamespace(
        get_container_client=lambda name: container,
        delete_container=lambda name: container.delete_container(),
    )

    assert store.delete_container("consent-x") is True
    assert container.delete_requested and store.manifest("consent-x") == []


def test_deletion_includes_marketplace_json(azure_errors):
    container = AsyncDeleteContainer(["marketplace.json", "pg.json"])
    store = BlobRawStore.__new__(BlobRawStore)
    store._svc = SimpleNamespace(
        get_container_client=lambda name: container,
        delete_container=lambda name: container.delete_container(),
    )
    assert [b["name"] for b in store.manifest("consent-x")] == ["marketplace.json", "pg.json"]

    assert store.delete_container("consent-x") is True
    assert container.blobs == {} and container.delete_requested
    assert store.manifest("consent-x") == []


def test_deletion_proof_manifest_lists_marketplace_json(mock_client):
    deps = make_deps(mock_client, FoundryRunner())
    cid = granted(deps)["consent_id"]

    delete_consent_data(deps, end(cid))

    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert "marketplace.json" in [m["name"] for m in proof["manifest"]]
    assert deps.raw.manifest(f"consent-{cid}") is None


class FoundryLike(FoundryRunner):
    """실제 Foundry처럼 이미 지운 컨테이너를 다시 지우면 404라 False, 첫 대화 확인은 일시 실패(None)."""

    def __init__(self):
        super().__init__()
        self.checks = 0

    def conversation_exists(self, conversation_id):
        self.checks += 1
        return None if self.checks == 1 else False

    def delete_container(self, container_id):
        if container_id in self.deleted_containers:
            return False
        return super().delete_container(container_id)


def test_retry_keeps_items_verified_on_an_earlier_attempt(mock_client):
    runner = FoundryLike()
    deps = make_deps(mock_client, runner)
    cid = granted(deps)["consent_id"]
    with pytest.raises(IncompleteDeletion, match="conversation:conv_a"):
        delete_consent_data(deps, end(cid))

    assert delete_consent_data(deps, end(cid))["complete"] is True
    assert runner.deleted_containers == ["cntr_1"]
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert proof["attempts"] == 2 and all(i["verified"] for i in proof["items"])


def test_container_retry_after_proof_conflict_requires_confirmed_absence(mock_client):
    deps = make_deps(mock_client)
    cid = consent_for(deps)["consent_id"]
    _remember_foundry(deps, cid, [], [{"id": "cntr_actual", "deleted": False}])
    remaining = {"cntr_actual"}
    probe_status = 403

    def handle(request):
        if request.url.path != "/api/projects/demo/openai/v1/containers/cntr_actual":
            return httpx.Response(400)
        if request.method == "GET":
            return httpx.Response(probe_status)
        if request.method == "DELETE" and remaining:
            remaining.remove("cntr_actual")
            deps.store.conflicts = 1  # Another writer advances the proof ETag after the DELETE.
            return httpx.Response(200, json={"id": "cntr_actual", "deleted": True})
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        agents = FoundryAgents("https://example.invalid/api/projects/demo", lambda: "tok", client=client)
        deps = replace(deps, agents=agents)
        with pytest.raises(IncompleteDeletion, match="proof changed"):
            delete_consent_data(deps, end(cid))
        assert not remaining
        with pytest.raises(IncompleteDeletion, match="container:cntr_actual"):
            delete_consent_data(deps, end(cid))
        proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
        assert not proof["complete"] and not next(i for i in proof["items"] if i["kind"] == "container")["verified"]

        probe_status = 404
        assert delete_consent_data(deps, end(cid))["complete"]
        item = next(i for i in deps.store.read(PROOFS_CONTAINER, cid, cid)["items"] if i["kind"] == "container")
        assert (item["target"], item["outcome"], item["verified"]) == ("cntr_actual", "absent", True)


@pytest.fixture
def cosmos_proofs(monkeypatch):
    # Keep the production store's conflict handling; substitute only its SDK transport.
    backing = MemoryStore()
    errors = SimpleNamespace(**{name: type(name, (Exception,), {}) for name in
                             ("CosmosResourceExistsError", "CosmosResourceNotFoundError", "CosmosAccessConditionFailedError")})
    match = SimpleNamespace(IfNotModified=object())
    monkeypatch.setitem(sys.modules, "azure.cosmos.exceptions", errors)
    monkeypatch.setitem(sys.modules, "azure.core", SimpleNamespace(MatchConditions=match))

    class Container:
        def read_item(self, cid, partition_key):
            doc = backing.read(PROOFS_CONTAINER, cid, partition_key)
            if not doc:
                raise errors.CosmosResourceNotFoundError()
            return doc

        def create_item(self, doc):
            if backing.read(PROOFS_CONTAINER, doc["id"], doc["id"]):
                raise errors.CosmosResourceExistsError()
            backing.upsert(PROOFS_CONTAINER, doc)

        def replace_item(self, cid, doc, etag, match_condition):
            assert cid == doc["id"] and match_condition is match.IfNotModified
            if not backing.replace(PROOFS_CONTAINER, doc, etag):
                raise errors.CosmosAccessConditionFailedError()

    real = CosmosStore.__new__(CosmosStore)
    real._db = SimpleNamespace(get_container_client=lambda _: Container())
    return real


@pytest.mark.parametrize("pause_at", ["manifest", "delete"])
def test_interleaved_first_proof_keeps_original_manifest(mock_client, monkeypatch, cosmos_proofs, pause_at):
    deps = make_deps(mock_client)
    for method in ("create_if_absent", "read", "replace"):
        local, cosmos = getattr(deps.store, method), getattr(cosmos_proofs, method)
        monkeypatch.setattr(deps.store, method, lambda c, *args, local=local, cosmos=cosmos:
                            (cosmos if c == PROOFS_CONTAINER else local)(c, *args))
    cid = consent_for(deps)["consent_id"]
    container = f"consent-{cid}"
    deps.raw.put_json(container, "flow.json", {"sample": 1})
    original = deps.raw.manifest(container)
    digest = hashlib.sha256(json.dumps(original, sort_keys=True).encode()).hexdigest()
    deps.store.upsert("consents", dict(deps.store.read("consents", cid, cid), raw_write_count=1))
    monkeypatch.setattr(deps.store, "pending_raw_repairs", lambda: [cid], raising=False)
    method = "manifest" if pause_at == "manifest" else "delete_container"
    operation = getattr(deps.raw, method)
    winner = {}

    def interleave(target):
        monkeypatch.setattr(deps.raw, method, operation)
        if pause_at == "delete":
            result = operation(target)
        sweep_raw_repairs(deps)
        winner.update(deps.store.read(PROOFS_CONTAINER, cid, cid))
        return operation(target) if pause_at == "manifest" else result

    monkeypatch.setattr(deps.raw, method, interleave)
    try:
        delete_consent_data(deps, end(cid))
    except IncompleteDeletion:
        pass  # A stale replacement may lose to the sweep.
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert proof["complete"] and proof == winner
    assert (proof["manifest"], proof["manifest_sha256"]) == (original, digest)


@pytest.mark.parametrize("other_verified", [False, True])
def test_repair_resumes_lifecycle_generation_without_restore_flag(mock_client, monkeypatch, other_verified):
    deps = make_deps(mock_client, FoundryRunner(exists=not other_verified))
    cid = granted(deps)["consent_id"]
    container = f"consent-{cid}"
    # The late writer arrives after the lifecycle marked the consent, before its first proof.
    doc = deps.store.read("consents", cid, cid)
    deps.store.upsert("consents", dict(doc, status="revoked", raw_repair_generation=1, raw_repair_pending=True))
    with monkeypatch.context() as m:
        m.setattr(deps.raw, "delete_container", lambda _: False)
        with pytest.raises(IncompleteDeletion):
            delete_consent_data(deps, end(cid))
    monkeypatch.setattr(deps.store, "pending_raw_repairs", lambda: [cid], raising=False)
    sweep_raw_repairs(deps)
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert deps.raw.manifest(container) is None and proof["items"][0]["verified"]
    assert proof["complete"] is other_verified
    assert not deps.store.read("consents", cid, cid)["raw_repair_pending"]
    assert any(m["type"] == "consent.revoked" for _, m, _ in deps.events.sent) is other_verified


def repair_scan(store, cid):
    def query(sql, enable_cross_partition_query):
        doc = store.read("consents", cid, cid)
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE c (id,status,raw_write_count,raw_repair_pending,deletion_notice_pending,foundry_repair_pending,deletion_complete)")
            db.execute("INSERT INTO c VALUES (?,?,?,?,?,?,?)", [doc.get(k) for k in
                       ("id", "status", "raw_write_count", "raw_repair_pending", "deletion_notice_pending", "foundry_repair_pending",
                        "deletion_complete")])
            return [r[0] for r in db.execute(sql.replace("SELECT VALUE", "SELECT"))]

    cosmos = CosmosStore.__new__(CosmosStore)
    cosmos._db = SimpleNamespace(get_container_client=lambda _: SimpleNamespace(query_items=query))
    return cosmos


def unfinished_deletion_without_raw_writes(mock_client, monkeypatch):
    deps = make_deps(mock_client, FoundryRunner(exists=True))  # 대화 삭제 확인 실패
    cid = consent_for(deps)["consent_id"]  # 수집 전이라 원천 쓰기 없음
    _remember_foundry(deps, cid, ["conv_a"], [])
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(deps, end(cid))
    doc = deps.store.read("consents", cid, cid)
    assert doc["deletion_complete"] is False and not doc.get("deletion_request") and not doc.get("raw_write_count")
    cosmos = repair_scan(deps.store, cid)
    monkeypatch.setattr(deps.store, "pending_raw_repairs", cosmos.pending_raw_repairs, raising=False)
    return deps, cid, cosmos


def test_sweep_retries_deletion_of_consent_without_raw_writes(mock_client, monkeypatch):
    deps, cid, cosmos = unfinished_deletion_without_raw_writes(mock_client, monkeypatch)
    assert cosmos.pending_raw_repairs() == [cid]
    sweep_raw_repairs(replace(deps, agents=FoundryRunner()))
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["complete"] is True
    consent = deps.store.read("consents", cid, cid)
    assert consent["deletion_complete"] is True and [n["kind"] for n in consent["notices"]] == ["deletion"]
    assert cosmos.pending_raw_repairs() == []


def test_sweep_stops_retrying_deletion_after_attempt_cap(mock_client, monkeypatch, caplog):
    deps, cid, _ = unfinished_deletion_without_raw_writes(mock_client, monkeypatch)
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    deps.store.upsert(PROOFS_CONTAINER, {k: v for k, v in proof.items() if k != "_etag"} | {"attempts": 20})
    calls = []
    monkeypatch.setattr(consent_module, "delete_consent_data", lambda *a: calls.append(a))
    sweep_raw_repairs(deps)
    assert not calls and "deletion_retry_exhausted" in caplog.text


def exhausted_fence(mock_client, monkeypatch):
    deps, cid = failed_then_redelivered(mock_client)
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(replace(deps, agents=FoundryRunner()), end(cid))
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert proof["foundry_inventory_pending"] and all(i["verified"] for i in proof["items"])
    deps.store.upsert(PROOFS_CONTAINER, {k: v for k, v in proof.items() if k != "_etag"} | {"attempts": 20})
    monkeypatch.setattr(deps.store, "pending_raw_repairs", repair_scan(deps.store, cid).pending_raw_repairs, raising=False)
    later = NOW + consent_module.FENCE_STOP_GRACE
    return replace(deps, clock=lambda: later), cid


def test_exhausted_fence_only_deletion_keeps_reconciling_until_complete(mock_client, monkeypatch):
    deps, cid = exhausted_fence(mock_client, monkeypatch)
    sweep_raw_repairs(replace(deps, agents=Inventory([])))
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["complete"] is True
    consent = deps.store.read("consents", cid, cid)
    assert consent["deletion_complete"] is True and [n["kind"] for n in consent["notices"]] == ["deletion"]


def test_exhausted_fence_with_live_container_stays_pending(mock_client, monkeypatch, caplog):
    deps, cid = exhausted_fence(mock_client, monkeypatch)
    runner = Inventory([live("cntr_other")])
    sweep_raw_repairs(replace(deps, agents=runner))
    assert runner.cutoffs and "deletion_retry_exhausted" in caplog.text
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["attempts"] == 20


def test_sweep_settles_flag_when_proof_already_complete(mock_client, monkeypatch):
    # 증명은 완료로 저장됐지만 동의 문서 표시(finish)만 실패한 경우: 다시 지우지 않고 표시만 맞춘다.
    deps, cid, cosmos = unfinished_deletion_without_raw_writes(mock_client, monkeypatch)
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    deps.store.upsert(PROOFS_CONTAINER, {k: v for k, v in proof.items() if k != "_etag"} | {"complete": True})
    calls = []
    monkeypatch.setattr(consent_module, "delete_consent_data", lambda *a: calls.append(a))
    sweep_raw_repairs(deps)
    consent = deps.store.read("consents", cid, cid)
    assert not calls and consent["deletion_complete"] is True
    assert [n["kind"] for n in consent["notices"]] == ["deletion"] and cosmos.pending_raw_repairs() == []

def test_sweep_prefers_raw_repair_branch_over_deletion_retry(mock_client, monkeypatch):
    deps, cid, _ = unfinished_deletion_without_raw_writes(mock_client, monkeypatch)
    doc = deps.store.read("consents", cid, cid)
    deps.store.upsert("consents", {k: v for k, v in doc.items() if k != "_etag"} | {"raw_repair_pending": True})
    repaired, deleted = [], []
    monkeypatch.setattr(consent_module, "_repair_raw", lambda *a: repaired.append(a) or True)
    monkeypatch.setattr(consent_module, "delete_consent_data", lambda *a: deleted.append(a))
    sweep_raw_repairs(deps)
    assert len(repaired) == 1 and not deleted

def test_sweep_rediscovers_failed_notice_without_repeating_deletion(mock_client, monkeypatch):
    deps = make_deps(mock_client, FoundryRunner())
    cid = granted(deps)["consent_id"]
    doc = deps.store.read("consents", cid, cid)
    deps.store.upsert("consents", dict(doc, status="revoked", raw_write_count=1, deletion_request=end(cid)))
    cosmos = repair_scan(deps.store, cid)
    monkeypatch.setattr(deps.store, "pending_raw_repairs", cosmos.pending_raw_repairs, raising=False)
    replace_doc = deps.store.replace

    def fail_notice(c, doc, etag):
        if c == "consents" and doc.get("notices"):
            raise OSError("notice write interrupted")
        return replace_doc(c, doc, etag)

    with monkeypatch.context() as m:
        m.setattr(deps.store, "replace", fail_notice)
        sweep_raw_repairs(deps)
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert proof["complete"] and not deps.store.read("consents", cid, cid)["raw_write_count"]
    assert cosmos.pending_raw_repairs() == [cid]
    sweep_raw_repairs(deps)
    send_consent_notice(deps, dict(consent_id=cid, kind="deletion"))
    assert not cosmos.pending_raw_repairs()
    assert [n["kind"] for n in deps.store.read("consents", cid, cid)["notices"]] == ["deletion"]
    assert deps.store.read(PROOFS_CONTAINER, cid, cid) == proof
    assert deps.agents.deleted_conversations.count("conv_a") == 1
    assert deps.agents.deleted_containers == ["cntr_1"]


def test_sweep_deletes_raw_leftover_of_purpose_ended_consent(mock_client, monkeypatch):
    # 목적 종료로 지우는 중에 원천 쓰기가 끼어들어 남은 데이터도 정리 스캔이 찾아 지운다.
    deps = make_deps(mock_client, FoundryRunner())
    cid = granted(deps)["consent_id"]
    request = end(cid, reason="purpose_ended", trigger="purpose_end", by="system:journey")
    doc = deps.store.read("consents", cid, cid)
    deps.store.upsert("consents", dict(doc, status="purpose_ended", raw_write_count=1, deletion_request=request))
    deps.raw.put_json(f"consent-{cid}", "flow.json", {"sample": 1})
    cosmos = repair_scan(deps.store, cid)
    monkeypatch.setattr(deps.store, "pending_raw_repairs", cosmos.pending_raw_repairs, raising=False)
    assert cosmos.pending_raw_repairs() == [cid]
    sweep_raw_repairs(deps)
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert proof["complete"] and proof["reason"] == "purpose_ended" and proof["trigger"] == "purpose_end"
    assert deps.raw.manifest(f"consent-{cid}") is None
    assert not cosmos.pending_raw_repairs()


def test_foundry_repair_without_request_keeps_purpose_end_trigger(monkeypatch):
    seen = []
    deps = SimpleNamespace(store=SimpleNamespace(read=lambda *_: None))
    monkeypatch.setattr(consent_module, "delete_consent_data", lambda _, request: seen.append(request))
    consent_module.repair_foundry(deps, {"id": "c-9", "status": "purpose_ended"})
    assert seen == [{"consent_id": "c-9", "reason": "purpose_ended", "trigger": "purpose_end", "requested_by": "system"}]


def test_repair_accepts_verified_legacy_checkpoint_before_ack(mock_client, monkeypatch):
    deps = make_deps(mock_client)
    cid = consent_for(deps)["consent_id"]
    delete_consent_data(deps, end(cid))
    # Older repair persisted verified items with restore_complete=False, then died before ack.
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    deps.store.upsert(PROOFS_CONTAINER, dict(proof, complete=False, restore_complete=False, raw_repair_generation=1))
    doc = deps.store.read("consents", cid, cid)
    deps.store.upsert("consents", dict(doc, raw_repair_pending=True, raw_repair_generation=1, deletion_complete=False))
    monkeypatch.setattr(deps.store, "pending_raw_repairs", lambda: [cid], raising=False)
    monkeypatch.setattr(deps.raw, "delete_container", lambda _: pytest.fail("repeated verified deletion"))
    sweep_raw_repairs(deps)
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["complete"]
    assert deps.store.read("consents", cid, cid)["deletion_complete"]


@pytest.mark.parametrize("prior_notice", [False, True])
def test_pending_generation_hides_stale_proof_and_blocks_notice(mock_client, prior_notice, monkeypatch):
    from console.adapters import CosmosPrivacy

    deps = make_deps(mock_client)
    cid = consent_for(deps)["consent_id"]
    delete_consent_data(deps, end(cid))
    payload = dict(consent_id=cid, kind="deletion")
    if prior_notice:
        send_consent_notice(deps, payload)
    consent = deps.store.read("consents", cid, cid)
    deps.store.upsert("consents", dict(consent, raw_repair_pending=True, raw_repair_generation=2,
                                       deletion_complete=False))
    def reader(container):
        return SimpleNamespace(read_item=lambda item, partition_key: deps.store.read(container, item, partition_key))
    api = CosmosPrivacy(reader("consents"), reader(PROOFS_CONTAINER), None)
    assert not api.get_proof(cid)["complete"]
    with pytest.raises(LookupError):
        send_consent_notice(deps, payload)
    deleted = []
    delete = deps.raw.delete_container
    def record(target):
        deleted.append(target)
        return delete(target)
    monkeypatch.setattr(deps.raw, "delete_container", record)
    delete_consent_data(deps, end(cid))
    assert len(deleted) == 1
    assert api.get_proof(cid)["complete"]
    send_consent_notice(deps, payload)
    assert len(deps.store.read("consents", cid, cid)["notices"]) == 1


def test_sweep_isolates_failed_item_and_reports_without_payload(mock_client, monkeypatch, caplog):
    from journey.consent import sweep_raw_repairs

    deps = make_deps(mock_client)
    ids = [consent_for(deps)["consent_id"] for _ in range(2)]
    for cid in ids:
        delete_consent_data(deps, end(cid))
        doc = deps.store.read("consents", cid, cid)
        deps.store.upsert("consents", dict(doc, raw_repair_pending=True, raw_repair_generation=1,
                                           deletion_complete=False))
        deps.raw.put_json(f"consent-{cid}", "flow.json", "synthetic")
    monkeypatch.setattr(deps.store, "pending_raw_repairs", lambda: ids, raising=False)
    replace_doc = deps.store.replace
    def fail_first(container, doc, etag):
        if doc["id"] == ids[0]:
            raise OSError("synthetic-private-payload")
        return replace_doc(container, doc, etag)
    monkeypatch.setattr(deps.store, "replace", fail_first)
    sweep_raw_repairs(deps)
    assert deps.raw.manifest(f"consent-{ids[0]}") and not deps.raw.manifest(f"consent-{ids[1]}")
    assert deps.store.read("consents", ids[0], ids[0])["raw_repair_pending"]
    assert "raw_repair_deferred" in caplog.text and "synthetic-private-payload" not in caplog.text
    monkeypatch.setattr(deps.store, "replace", replace_doc)
    sweep_raw_repairs(deps)
    assert not deps.raw.manifest(f"consent-{ids[0]}")
    assert deps.store.read("consents", ids[0], ids[0])["deletion_complete"]


def test_overlapping_writers_fenced_before_certifying_abandoned_intent(mock_client, monkeypatch, azure_errors):
    from azure.core.exceptions import ResourceNotFoundError
    from journey.activities import put_consent_raw
    from journey.consent import sweep_raw_repairs

    class Namespace(AsyncDeleteContainer):
        exists = False

        def create_container(self):
            assert not self.exists
            self.exists = True

        def list_blobs(self):
            if not self.exists:
                raise ResourceNotFoundError()
            return super().list_blobs()

        def upload_blob(self, name, data, overwrite):
            if name == "flow.json":
                overlap()
            if not self.exists:
                raise ResourceNotFoundError()
            self.blobs[name] = data

    ns = Namespace([])
    raw = BlobRawStore.__new__(BlobRawStore)
    raw._svc = SimpleNamespace(get_container_client=lambda _: ns)
    deps = replace(make_deps(mock_client), raw=raw)
    cid = consent_for(deps)["consent_id"]
    monkeypatch.setattr(deps.store, "pending_raw_repairs", lambda: [cid], raising=False)
    def doc():
        return deps.store.read("consents", cid, cid)
    def overlap():
        assert doc()["raw_write_count"] == 1
        put_consent_raw(deps, cid, "pg_flow.json", {})
        assert doc()["raw_write_count"] == 1  # the second writer cannot acknowledge the first
        with pytest.raises(IncompleteDeletion):
            delete_consent_data(deps, end(cid))
        sweep_raw_repairs(deps)
        assert ns.delete_requested and ns.exists and not ns.blobs
        assert doc()["raw_write_count"] and not doc()["deletion_complete"]
        ns.exists = False  # the service has now actually removed the namespace
        sweep_raw_repairs(deps)
        assert doc()["deletion_complete"] and not doc()["raw_write_count"]
    with pytest.raises(ConsentEnded):
        put_consent_raw(deps, cid, "flow.json", {})
    assert not ns.exists and not ns.blobs and doc()["deletion_complete"]


class RevokeOnWriteRaw(MemoryRaw):
    """데이터 조립 에이전트가 끝나 쓰기 직전에 철회 삭제가 먼저 끝난 경우를 흉내 낸다."""

    def __init__(self):
        super().__init__()
        self.before_first_write = None

    def put_json(self, container, name, value):
        hook, self.before_first_write = self.before_first_write, None
        if hook:
            hook()
        super().put_json(container, name, value)


def test_raw_data_written_after_deletion_is_removed_and_assembly_stops(mock_client):
    deps = replace(make_deps(mock_client), raw=RevokeOnWriteRaw())
    consent = consent_for(deps)
    cid = consent["consent_id"]
    deps.raw.before_first_write = lambda: delete_consent_data(deps, end(cid))

    with pytest.raises(ConsentEnded):
        assemble_data(
            deps,
            {**USD, "application_id": "app-1", "consent_id": cid, "token": consent["token"], "scopes": consent["scopes"]},
        )
    assert deps.raw.manifest(f"consent-{cid}") is None
    late = deps.store.read("consents", cid, cid)["late_cleanup"]
    assert [(i["kind"], i["target"], i["outcome"]) for i in late] == [("raw_container", f"consent-{cid}", "deleted")]
