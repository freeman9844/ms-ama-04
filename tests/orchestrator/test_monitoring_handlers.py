import json
from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from agents.collections import COLLECTIONS_AGENT
from agents.data_assembly import SourceError
from agents.early_warning import EW_AGENT
from agents.escalation import plan_link
from agents.incident import new_watch
from agents.monitoring import WEEKS
from agents.repayment import item_key
from agents.runtime import AgentRun
from journey.activities import ENDED_CONSENT, Deps, assemble_data, raw_container, register_monitoring, request_consent, underwrite
from journey.adapters import HttpMockApi
from journey.consent import sweep_raw_repairs
from journey import monitoring as monitoring_module
from journey import monitoring_adjustments, monitoring_collections, monitoring_common, repayment_week
from journey.models import KST, REPLAY_GUARD
from journey.monitoring import (
    ALERTS,
    LOANS,
    OutOfOrder,
    PayoffCheckpointFailed,
    TOPIC_ALERT,
    TOPIC_FLOW,
    TOPIC_REPAYMENT,
    REPLAY_RECOVERY_LIMIT,
    REPLAY_WEEK_LOST,
    handle_flow_update,
    handle_replay,
    handle_restructure_decision,
    handle_repayment_updated,
    process_week,
    recover_stalled_replay,
)
from journey.payoff import _settle_payoff
from mockapis.app import create_app as create_mock_app
from mockapis.demo import FlowStore
from shared.auto_adjust import consent_record
from shared.consent_inbox import INBOX_CONTAINER
from shared.contracts import USD_V1
from shared.repayment import USD_DEBIT, due_dates
from shared.usd_source import UsdMarketFlow

AS_OF = date(2026, 11, 2)
SECRET = b"s" * 32
KEY = b"k" * 32
NOW = datetime(2026, 11, 2, 9, 0, tzinfo=KST)
LOAN = "app-1"
USD = USD_V1.model_dump()
AMOUNT_CENTS = 500_000
TENOR = 6
BAKERY = "seller-bakery-20"  # USD 정상 상환 셀러(재생이 멈추지 않고 끝난다)
FIRST_DUE = due_dates(AS_OF, WEEKS * 7)[0]  # 2026-12-02, 5주차
CAUSE_SIGNAL = {
    "sales_slump": "inflow_drop",
    "settlement_hold": "settlement_hold",
    "return_spike": "return_spike",
    "cost_surge": "cost_surge",
}


class MemoryStore:
    def __init__(self):
        self.docs, self.etags = {}, {}

    def upsert(self, container, document):
        key = (container, document["id"])
        self.docs[key] = {k: v for k, v in deepcopy(document).items() if k != "_etag"}
        self.etags[key] = self.etags.get(key, 0) + 1

    def read(self, container, item_id, partition_key):
        doc = self.docs.get((container, item_id))
        return {**deepcopy(doc), "_etag": str(self.etags[(container, item_id)])} if doc else None

    def replace(self, container, document, etag):
        key = (container, document["id"])
        if key not in self.docs or str(self.etags[key]) != etag:
            return False
        self.upsert(container, document)
        return True

    def replace_batch(self, container, partition_key, documents):
        assert all(d["loan_id"] == partition_key for d in documents)
        for doc in documents:
            current = self.read(container, doc["id"], partition_key)
            if (current or {}).get("_etag") != doc.get("_etag"):
                return False
        for doc in documents:
            self.upsert(container, doc)
        return True


class MemoryQueue:
    def __init__(self):
        self.sent = []

    def send(self, queue, message):
        self.sent.append((queue, message))


class MemoryRaw:
    def open_container(self, container):
        pass

    def __init__(self):
        self.blobs = {}

    def put_json(self, container, name, value):
        self.blobs[(container, name)] = json.loads(json.dumps(value))

    def get_json(self, container, name):
        return self.blobs.get((container, name))


class Outbox:
    def __init__(self, fail_topics=()):
        self.sent, self.fail_topics, self.delivered = [], set(fail_topics), 0

    def publish(self, topic, message, message_id, session_id=None):
        if topic in self.fail_topics:
            raise RuntimeError("sb down")
        self.sent.append((topic, message, message_id, session_id))

    def bodies(self, topic):
        return [json.dumps(m) for t, m, _, _ in self.sent if t == topic]


class ScriptedAgents:
    """EW: 기본 단계를 그대로 쓰는 USD 단계 에이전트(StageAgents). Collections: 상담 안내 + 재조정 상담 제안."""

    def __init__(self):
        self.calls = []

    def stage_agent(self):
        return StageAgents()

    def run(self, spec, input_text, handlers, *, register=None):
        if register is not None:
            register(f"conv-{len(self.calls) + 1}", [])
        self.calls.append(spec.name)
        if spec.name == EW_AGENT:
            run = self.stage_agent().run(spec, input_text, handlers)
            return replace(run, conversation_id=f"conv-{len(self.calls)}")
        out = handlers["propose"](
            {"script_id": "hardship_offer", "hardship_category": "debt_overload", "hardship_note": "Overlapping loans",
             "reason": "Repeated missed payments"}
        )
        assert out == {"accepted": True}, out
        output = {"decision": "proposed", "reason": "Proposed a counseling notice and a restructuring talk."}
        return AgentRun(spec.name, "1", f"conv-{len(self.calls)}", spec.output_model.model_validate(output), [], 1, 1)

    def delete_container(self, container_id):
        return True


class HighAgents(ScriptedAgents):
    """EW: 은행 강한 신호가 있으면 높음, 아니면 기본 단계(EnglishHigh)."""

    def stage_agent(self):
        return EnglishHigh()


@pytest.fixture(scope="module")
def mock_app():
    return create_mock_app(FlowStore(AS_OF), SECRET, lambda: NOW)


class RegistrationStore(MemoryStore):
    def pending_raw_repairs(self):
        return [i for (c, i), d in self.docs.items() if c == "consents" and (
                d.get("purpose_end_pending") or d.get("deletion_notice_pending") or d.get("raw_repair_pending")
                or d.get("raw_write_count") and d.get("status") in ENDED_CONSENT)]

    def prior_contact_slots(self, borrower, lo, hi):
        ids = {i for (c, i), d in self.docs.items() if c == LOANS and d.get("applicant_id") == borrower}
        return [dict(loan_id=d["loan_id"], **{k: s[k] for k in ("ref", "alert_id", "by", "on") if k in s})
                for (c, _), d in self.docs.items() if c == ALERTS and d.get("loan_id") in ids
                for s in d.get("contacts", []) if s["status"] == "sent" and lo <= s["on"] <= hi]

    def create_if_absent(self, container, document):
        key = (container, document["id"])
        self.docs.setdefault(key, deepcopy(document))
        self.etags.setdefault(key, 1)


def make_deps(mock_app, events=None, agents=None):
    return Deps(
        store=RegistrationStore(),
        raw=MemoryRaw(),
        mock=HttpMockApi(client=TestClient(mock_app)),
        policy=None,
        events=events,
        pseudonym_key=KEY,
        clock=lambda: NOW,
        agents=agents,
        queue=MemoryQueue(),
    )


def approved_loan(deps, applicant_id="seller-dailylook-01", auto_adjust=None):
    consent = request_consent(deps, {**USD, "application_id": LOAN, "applicant_id": applicant_id})
    assemble_data(
        deps,
        {**USD, "application_id": LOAN, "consent_id": consent["consent_id"], "token": consent["token"],
         "scopes": consent["scopes"]},
    )
    uw = underwrite(
        deps,
        {
            **USD,
            "application_id": LOAN,
            "consent_id": consent["consent_id"],
            "as_of": AS_OF.isoformat(),
            "requested_amount_cents": AMOUNT_CENTS,
            "requested_tenor_months": TENOR,
        },
    )
    decision = {**USD, "decision": "approve", "officer_id": "officer-1", "amount_cents": AMOUNT_CENTS,
                "at": NOW.isoformat()}
    deps.store.upsert("applications", {
        **USD, "id": LOAN, "application_id": LOAN, "applicant_id": applicant_id, "status": "approved",
        "requested_tenor_months": TENOR, "consent": {"consent_id": consent["consent_id"]},
        "officer_decision": decision, "policy": None, "auto_adjust": auto_adjust,
    })
    payload = {
            **USD,
            "application_id": LOAN,
            "applicant_id": applicant_id,
            "consent_id": consent["consent_id"],
            "decision": "approve",
            "amount_cents": AMOUNT_CENTS,
            "tenor_months": TENOR,
            "decided_at": NOW.isoformat(),
            "underwriting": {k: uw[k] for k in ("features", "monthly", "settlement_profile")},
        }
    registration = register_monitoring(deps, payload)
    assert registration == {"loan_id": LOAN}
    return dict(consent, registration=payload)


def replay(deps, **fields):
    return handle_replay(deps, json.dumps({**USD, "loan_id": LOAN} | fields))


def pump(deps, outbox, topics=(TOPIC_FLOW, TOPIC_REPAYMENT)):
    """Service Bus 흉내: 아직 전달하지 않은 메시지를 발행 순서대로 전달한다(처리 중 새로 발행된 메시지 포함)."""
    while outbox.delivered < len(outbox.sent):
        topic, message, _, _ = outbox.sent[outbox.delivered]
        outbox.delivered += 1
        if topic == TOPIC_FLOW and topic in topics:
            handle_flow_update(deps, json.dumps(message))
        elif topic == TOPIC_REPAYMENT and topic in topics:
            handle_repayment_updated(deps, json.dumps(message))


def flows(outbox):
    return [m for m in outbox.sent if m[0] == TOPIC_FLOW]


def resume_until_done(deps, replay_id, deliver=lambda: None):
    """미납이 다시 나오면 또 멈춘다. 대기 항목 처리·재개를 반복해 끝까지 돌리고 추가로 멈춘 횟수를 돌려준다."""
    pauses = 0
    while (mon := loan(deps)["monitoring"])["status"] in ("paused", "awaiting_customer"):
        pauses += 1
        settle_holds(deps)
        assert replay(deps, action="resume", replay_id=replay_id)["from_week"] == mon["paused_week"] + 1
        deliver()
    return pauses


def settle_holds(deps):
    """멈춘 재생의 대기 항목을 순서대로 푼다(추심 승인 → 재조정 결정 → 고객 플랜 응답은 유지). 끝나면 재개 대기다."""
    while (mon := loan(deps)["monitoring"])["status"] in ("paused", "awaiting_customer"):
        hold, case_id = mon["holds"][0], mon.get("pause_case_id") or mon.get("pause_alert_id")
        if hold == "collections_proposal":
            assert decide_collections(deps, case_id) is True
        elif hold == "customer_response":
            offer_id = loan(deps)["repayment"]["offer"]["offer_id"]
            assert handle_restructure_decision(deps, json.dumps(
                {**USD, "kind": "plan_choice", "loan_id": LOAN, "offer_id": offer_id, "option": "keep"})) is True
        else:
            assert hold == "restructure"
            assert decide_restructure(deps, case_id) is True
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


def decide_restructure(deps, alert_id, decision="approve"):
    body = {**USD, "loan_id": LOAN, "alert_id": alert_id, "decision": decision, "officer_id": "officer-1",
            "reason": "3개월 유예"}
    return handle_restructure_decision(deps, json.dumps(body))


def decide_collections(deps, case_id, decision="approve", **fields):
    body = {**USD, "kind": "collections", "loan_id": LOAN, "case_id": case_id, "decision": decision,
            "officer_id": "officer-1"} | fields
    return handle_restructure_decision(deps, json.dumps(body))


def officer_contacts(deps, replay_id):
    return [c for c in contacts(deps, replay_id) if c["by"] in ("agent", "fallback", "officer")]


def loan(deps):
    return deps.store.read(LOANS, LOAN, LOAN)


def test_contact_cap_across_currencies(mock_app):
    deps = make_deps(mock_app)
    from shared.contracts import USD_V1
    borrower = "same-borrower"
    deps.store.upsert(LOANS, dict(id="old", applicant_id=borrower))
    deps.store.upsert(ALERTS, dict(id="contacts-old", loan_id="old", contacts=[
        dict(ref=f"old-{i}", by="officer", on="2026-11-02", status="sent") for i in range(7)]))
    deps.store.upsert(LOANS, dict(USD_V1.model_dump(), id=LOAN, applicant_id=borrower))
    contact = dict(ref="new", by="reminder", on="2026-11-03", status="sent")
    assert hasattr(monitoring_collections, "_reserve_contact")
    monitoring_collections._reserve_contact(deps, LOAN, contact)
    assert (contact["status"], contact["reason"]) == ("deferred", "weekly_limit")


def test_cross_loan_slot_race_and_recovery_expose_no_case_or_amount(mock_app, monkeypatch):
    from shared.contracts import USD_V1
    deps = make_deps(mock_app)
    deps.store.upsert(LOANS, dict(id="legacy", applicant_id="same"))
    deps.store.upsert(LOANS, dict(USD_V1.model_dump(), id=LOAN, applicant_id="same"))
    def send(lid, ref):
        entry = dict(ref=ref, by="officer", on="2026-11-02", status="sent")
        monitoring_collections._reserve_contact(deps, lid, entry)
        return entry["status"]
    for i in range(6):
        assert send("legacy", str(i)) == "sent"
    real = deps.store.replace_batch
    def contend(*args):
        monkeypatch.setattr(deps.store, "replace_batch", real)
        assert send(LOAN, "rc-usd-i1-b49999") == "sent"
        return real(*args)
    monkeypatch.setattr(deps.store, "replace_batch", contend)
    assert send("legacy", "last-slot") == "deferred"
    assert send(LOAN, "rc-usd-i1-b49999") == "sent"  # retry of the winning slot
    records = [doc for (c, k), doc in deps.store.docs.items() if k.startswith("cap-")]
    assert records and "b49999" not in str(records)


def test_pre_ref_receipts_count_once_across_currencies(mock_app):
    from shared.contracts import USD_V1

    deps = make_deps(mock_app)
    borrower = "seller-bakery-20"
    deps.store.upsert(LOANS, dict(id="old", applicant_id=borrower))
    deps.store.upsert(LOANS, dict(USD_V1.model_dump(), id=LOAN, applicant_id=borrower))
    old = dict(alert_id="ew-one", by="agent", on="2026-11-02", at=NOW.isoformat(),
               status="sent", script_id="payment_reminder", reason=None)
    # One repeated historical receipt, plus five distinct modern receipts; the identical
    # string in the modern ref namespace denotes a different contact.
    current = [{k: v for k, v in old.items() if k != "alert_id"} | {"ref": ref}
               for ref in ("ew-one", "r2", "r3", "r4", "r5")]
    deps.store.upsert(ALERTS, dict(id="contacts-history", loan_id="old", contacts=[old, old, *current]))
    def attempt(ref):
        contact = dict(ref=ref, by="officer", on=old["on"], status="sent")
        monitoring_collections._reserve_contact(deps, LOAN, contact)
        return contact
    assert attempt("seventh")["status"] == "sent"
    assert attempt("seventh")["status"] == "sent"  # Redelivery consumes no additional slot.
    assert attempt("eighth")["reason"] == "weekly_limit"


@pytest.mark.parametrize("filename", ["flow.json", "pg_flow.json"])
@pytest.mark.parametrize("end_before_put", [True, False])
def test_replay_stops_if_raw_write_follows_deletion_proof(mock_app, monkeypatch, filename, end_before_put):
    from journey.consent import PROOFS_CONTAINER, delete_consent_data
    from tests.orchestrator.test_consent_lifecycle import MemoryRaw as DeletableRaw

    deps = replace(make_deps(mock_app, events=Outbox()), raw=DeletableRaw())
    approved_loan(deps)
    put = deps.raw.put_json
    ended = []
    def end_during_write(container, name, value):
        if not end_before_put:
            put(container, name, value)
        if name == filename:
            cid = container.removeprefix("consent-")
            reason, trigger = ("revoked", "revoke") if end_before_put else ("expired", "timer")
            result = delete_consent_data(deps, dict(consent_id=cid, reason=reason, trigger=trigger,
                                                    requested_by="test"))
            assert result["complete"] and deps.raw.manifest(container) is None
            ended.append(cid)
        if end_before_put:
            put(container, name, value)
    monkeypatch.setattr(deps.raw, "put_json", end_during_write)
    assert replay(deps) is None
    cid, = ended
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["complete"]
    assert deps.raw.manifest(f"consent-{cid}") is None
    assert deps.store.read("consents", cid, cid)["late_cleanup"][-1]["outcome"] == (
        "deleted" if end_before_put else "absent")
    assert loan(deps)["monitoring"]["status"] == "stopped" and not flows(deps.events)


@pytest.mark.parametrize("filename", ["flow.json", "pg_flow.json"])
def test_late_raw_cleanup_recovered_by_timer(mock_app, monkeypatch, filename):
    from journey.consent import sweep_raw_repairs
    from journey.consent import PROOFS_CONTAINER, delete_consent_data, send_consent_notice
    from tests.orchestrator.test_consent_lifecycle import MemoryRaw as DeletableRaw

    deps = replace(make_deps(mock_app, events=Outbox()), raw=DeletableRaw())
    approved_loan(deps)
    put, delete = deps.raw.put_json, deps.raw.delete_container
    failures, original = [], {}

    def revoke_then_write(container, name, value):
        if name == filename:
            cid = container.removeprefix("consent-")
            delete_consent_data(deps, dict(consent_id=cid, reason="revoked", trigger="revoke", requested_by="test"))
            send_consent_notice(deps, dict(consent_id=cid, kind="deletion"))
            original.update(deps.store.read(PROOFS_CONTAINER, cid, cid))
            failures.extend(["unavailable", "not_deleted"])
            monkeypatch.setattr(deps.mock, "revoke", lambda *_: pytest.fail("repeated registry deletion"))
        put(container, name, value)

    def intermittent(container):
        if failures:
            if failures.pop(0) == "unavailable":
                raise OSError("storage unavailable")
            return True  # Accepted but the blob is still visible.
        return delete(container)

    monkeypatch.setattr(deps.raw, "put_json", revoke_then_write)
    monkeypatch.setattr(deps.raw, "delete_container", intermittent)
    assert replay(deps) is None
    cid = original["id"]
    def proof():
        return deps.store.read(PROOFS_CONTAINER, cid, cid)
    def consent():
        return deps.store.read("consents", cid, cid)
    assert loan(deps)["monitoring"]["status"] == "stopped" and not flows(deps.events)
    assert not proof()["complete"] and not consent()["deletion_complete"]
    assert not next(i for i in proof()["items"] if i["kind"] == "raw_container")["verified"]
    events = list(deps.events.sent)
    sweep_raw_repairs(deps)
    assert not proof()["complete"] and not consent()["deletion_complete"]
    assert deps.raw.manifest(f"consent-{cid}")
    replace_doc = deps.store.replace
    def interrupt_checkpoint(container, doc, etag):
        if container == "consents" and doc.get("deletion_complete"):
            raise OSError("crash after proof checkpoint")
        return replace_doc(container, doc, etag)
    with monkeypatch.context() as m:
        m.setattr(deps.store, "replace", interrupt_checkpoint)
        sweep_raw_repairs(deps)
    assert proof()["complete"] and not consent()["deletion_complete"]
    monkeypatch.setattr(deps.raw, "delete_container", lambda *_: pytest.fail("repeated verified deletion"))
    sweep_raw_repairs(deps)
    assert proof()["complete"] and consent()["deletion_complete"]
    assert deps.raw.manifest(f"consent-{cid}") is None
    repaired = proof()
    sweep_raw_repairs(deps)
    assert proof() == repaired and repaired["manifest"] == original["manifest"]
    assert [n["kind"] for n in consent()["notices"]] == ["deletion"]
    assert deps.events.sent == events and loan(deps)["monitoring"]["status"] == "stopped"


def test_repair_marker_stops_replay_if_proof_checkpoint_is_unavailable(mock_app, monkeypatch):
    from journey.consent import sweep_raw_repairs
    from types import SimpleNamespace
    from console.adapters import CosmosPrivacy
    from journey.consent import PROOFS_CONTAINER, delete_consent_data, send_consent_notice
    from tests.orchestrator.test_consent_lifecycle import MemoryRaw as DeletableRaw

    deps = replace(make_deps(mock_app, events=Outbox()), raw=DeletableRaw())
    approved_loan(deps)
    put, replace_doc = deps.raw.put_json, deps.store.replace
    def fail_proof(container, doc, etag):
        if container == PROOFS_CONTAINER:
            raise OSError("checkpoint unavailable")
        return replace_doc(container, doc, etag)
    def revoke_then_write(container, name, value):
        cid = container.removeprefix("consent-")
        delete_consent_data(deps, dict(consent_id=cid, reason="revoked", trigger="revoke", requested_by="test"))
        monkeypatch.setattr(deps.store, "replace", fail_proof)
        put(container, name, value)
    monkeypatch.setattr(deps.raw, "put_json", revoke_then_write)
    assert replay(deps) is None
    cid = loan(deps)["monitoring"]["consent_id"]
    assert loan(deps)["monitoring"]["status"] == "stopped" and not flows(deps.events)
    assert not deps.store.read("consents", cid, cid)["deletion_complete"]
    assert deps.raw.manifest(f"consent-{cid}")
    def reader(container):
        return SimpleNamespace(read_item=lambda item, partition_key: deps.store.read(container, item, partition_key))
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["complete"]
    assert not CosmosPrivacy(reader("consents"), reader(PROOFS_CONTAINER), None).get_proof(cid)["complete"]
    with pytest.raises(LookupError):
        send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})
    monkeypatch.setattr(deps.store, "replace", replace_doc)
    sweep_raw_repairs(deps)
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["complete"]
    assert deps.store.read("consents", cid, cid)["deletion_complete"]
    assert not deps.raw.manifest(f"consent-{cid}")


@pytest.mark.parametrize("filename", ["flow.json", "pg_flow.json"])
def test_failed_write_intent_never_uploads(mock_app, monkeypatch, filename):
    deps = make_deps(mock_app, events=Outbox())
    approved_loan(deps)
    fetch, replace_doc = deps.mock.fetch, deps.store.replace
    def fail_after_fetch(source, token, terms):
        value = fetch(source, token, terms)
        if source + ".json" == filename:
            def fail_marker(container, doc, etag):
                if container == "consents":
                    raise OSError("intent unavailable")
                return replace_doc(container, doc, etag)
            monkeypatch.setattr(deps.store, "replace", fail_marker)
        return value
    monkeypatch.setattr(deps.mock, "fetch", fail_after_fetch)
    with pytest.raises(OSError, match="intent unavailable"):
        replay(deps)
    assert not any(name == filename for _, name in deps.raw.blobs)
    assert not flows(deps.events)


def test_abandoned_upload_keeps_intent_until_ended_cleanup(mock_app, monkeypatch):
    from journey.consent import sweep_raw_repairs
    from journey.consent import delete_consent_data
    from tests.orchestrator.test_consent_lifecycle import MemoryRaw as DeletableRaw

    deps = replace(make_deps(mock_app, events=Outbox()), raw=DeletableRaw())
    approved_loan(deps)
    put = deps.raw.put_json
    class WorkerLost(BaseException):
        pass
    def die_after_upload(container, name, value):
        put(container, name, value)
        raise WorkerLost()
    monkeypatch.setattr(deps.raw, "put_json", die_after_upload)
    with pytest.raises(WorkerLost):
        replay(deps)
    container, = [c for c, n in deps.raw.blobs if n == "flow.json"]
    cid = container.removeprefix("consent-")
    def consent():
        return deps.store.read("consents", cid, cid)
    assert consent().get("raw_write_count") == 1
    sweep_raw_repairs(deps)
    assert deps.raw.manifest(container) and consent()["raw_write_count"] == 1
    assert delete_consent_data(deps, dict(consent_id=cid, reason="revoked", trigger="revoke",
                                         requested_by="test"))["complete"]
    assert not deps.raw.manifest(container) and not consent().get("raw_write_count")


@pytest.mark.parametrize("source_name,code", [("pg_flow", "invalid_usd_pg_flow"), ("flow", "invalid_account_flow"),
                                              ("rejected", "account_flow_unavailable")])
def test_invalid_usd_flow_never_exposes_source_values(mock_app, monkeypatch, caplog, source_name, code):
    from shared.contracts import USD_V1

    deps = make_deps(mock_app, events=Outbox())
    prior = request_consent(deps, {**USD, "application_id": LOAN, "applicant_id": "seller-bakery-20"})["consent_id"]
    deps.store.upsert(LOANS, dict(USD_V1.model_dump(), id=LOAN, application_id=LOAN, applicant_id="seller-bakery-20",
                                  baseline={"avg_weekly_revenue_cents": 120000, "cash_buffer_days": 12},
                                  industry="Food", decision="approve",
                                  underwriting_consent_id=prior, amount_cents=500000, tenor_months=6))
    fetch = deps.mock.fetch
    sentinel = "SYNTHETIC-PRIVATE-PG-VALUE"
    def corrupt(source, token, terms):
        if source == "flow" and source_name == "rejected":
            from agents.data_assembly import SourceError
            raise SourceError(422, sentinel)
        if source == source_name:
            return {**USD_V1.model_dump(), "orders": sentinel, "settlements": []} if source == "pg_flow" else [sentinel]
        return fetch(source, token, terms)
    monkeypatch.setattr(deps.mock, "fetch", corrupt)
    with pytest.raises(ValueError) as exc:
        replay(deps, **USD_V1.model_dump())
    mon = loan(deps)["monitoring"]
    assert sentinel not in caplog.text and sentinel not in json.dumps(mon)
    assert str(exc.value) == code and exc.value.__context__ is None
    assert mon["status"] == "failed" and code in mon["error"] and not flows(deps.events)
    from console.app import create_app
    from consolepreview.fixtures import build_deps
    ui = build_deps()
    ui.monitoring.loans[LOAN] = loan(deps)
    page = TestClient(create_app(ui)).get(f"/loans/{LOAN}")
    assert page.status_code == 200 and code in page.text and sentinel not in page.text


def test_usd_worker_partial_redelivery_and_late_payoff(mock_app):
    from agents.repayment import usd_schedule
    from shared.contracts import USD_V1, UsdTransaction
    from shared.repayment import USD_DEBIT
    deps, meta = make_deps(mock_app), USD_V1.model_dump()
    led = usd_schedule(AS_OF, 150001, 3)
    doc = dict(meta, id=LOAN, applicant_id="borrower", monitoring={"alert_ids": [], "replay_id": "rp-usd"},
               repayment=led)
    deps.store.upsert(LOANS, doc)
    item = led["schedule"][0]
    due = date.fromisoformat(item["due_on"])
    penny = UsdTransaction(**meta, txn_id="one", loan_id=LOAN, scheduled_item_key="i1", amount_cents=-1,
                           balance_after_cents=50000, booked_on=due, description=USD_DEBIT, txn_type_code="AUTO_DEBIT")
    def post(txns, day):
        repayment_week._repayment_week(deps, LOAN, "rp-usd", doc, txns, day, day, 5, {})
    post([penny], due)
    cid = item["case_id"]
    assert (item["paid_cents"], item["balance_cents"], item["status"]) == (1, 49999, "partial")
    snapshot = deepcopy(doc)
    post([penny], due)
    assert doc == snapshot
    later = due + timedelta(days=1)
    post([penny.model_copy(update=dict(txn_id="rest", booked_on=later, amount_cents=-49999,
                                       scheduled_item_key=None))], later)
    assert (item["paid_cents"], item["balance_cents"], item["status"]) == (50000, 0, "paid")
    assert deps.store.read(ALERTS, cid, LOAN)["status"] == "paid"
    assert monitoring_module.run_collections(deps, LOAN, cid) is None


def test_usd_final_week_resolved_before_hold_does_not_publish_next_week(mock_app):
    from shared.contracts import USD_V1
    deps = make_deps(mock_app, events=Outbox())
    deps.store.upsert(LOANS, dict(USD_V1.model_dump(), id=LOAN, monitoring=dict(status="replaying",
        processed_week=WEEKS, replay_id="rp-final", weeks=[{"case_id": "rc-final"}])))
    deps.store.upsert(ALERTS, dict(id="rc-final", loan_id=LOAN, status="rejected", proposal={"status": "rejected"}))
    monitoring_module._continue(deps, LOAN, "rp-final", WEEKS, "rc-final")
    assert not deps.events.sent and loan(deps)["monitoring"]["status"] == "completed"


class StageAgents:
    """USD EW: get_baseline의 기본 단계를 그대로 쓰고, medium·high면 raise_alert(영어, 첫 원인 후보·신호 근거)를 먼저 부른다.
    호출 수를 센다. Collections는 오프라인 폴백이다."""

    def __init__(self):
        self.calls = 0

    def stage(self, base):
        return base["base_stage"]

    def adjust(self, base, stage):
        return ""

    def run(self, spec, input_text, handlers, *, register=None):
        if spec.name != EW_AGENT:
            raise RuntimeError("Offline collections fallback")
        if register is not None:
            register(f"conv-{self.calls + 1}", [])
        self.calls += 1
        base = handlers["get_baseline"]({})
        stage = self.stage(base)
        if stage in ("medium", "high"):
            candidates = base["cause_candidates"]
            cause = candidates[0] if candidates else None
            signals = [dict(kind=CAUSE_SIGNAL.get(cause["cause"], "other"), text="The main cause metric moved first.",
                            metric_ids=list(cause["evidence_ids"]), txn_ids=[])] if cause else []
            signals += [dict(kind="other", text="The detector flagged this signal.", metric_ids=list(s["metric_ids"]),
                             txn_ids=[]) for s in base["signals"] if s.get("metric_ids")]
            out = handlers["raise_alert"](dict(
                severity=stage, summary="Cash flow is under pressure.", check_action="Check available funds.",
                recommended_action="officer_review", primary_cause=cause["cause"] if cause else "",
                secondary_causes=[c["cause"] for c in candidates[1:3]], signals=signals[:6]))
            assert out["accepted"], out
        return AgentRun(spec.name, "1", f"conv-{self.calls}", spec.output_model.model_validate(dict(
            stage=stage, why_now="Settlement data moved first and bank receipts followed.",
            outlook="An officer should review the evidence before the next update.",
            adjust_reason=self.adjust(base, stage),
            reason="The stage follows the detector signals.")), [], 1, 1)


class EnglishHigh(StageAgents):
    """check_stage가 받아 주는 가장 높은 단계: 은행 강한 신호가 있으면 high, 아니면 기본 단계."""

    def stage(self, base):
        bank_strong = any(s["source"] == "bank" and s["strength"] == "strong" for s in base["signals"])
        return "high" if bank_strong else base["base_stage"]


class HoldMedium(StageAgents):
    """높음 기본 단계를 마켓 근거(W:n:mkt_*)를 인용해 중간으로 한 단계 낮춘다(check_stage 통과). 그 밖에는 기본 단계."""

    def stage(self, base):
        return "medium" if base["base_stage"] == "high" else base["base_stage"]

    def adjust(self, base, stage):
        if stage == base["base_stage"]:
            return ""
        market = next(m for s in base["signals"] if s["source"] == "market" for m in s["metric_ids"])
        return f"The marketplace grade in {market} still lets the seller sell, so the shortfall is checked first."


# 스트레스(높음 아님) 변형은 HoldMedium으로 사건을 중간에 묶어 추심 제안·7일 7회 경로를 본다. 에이전트 없이도
# 스펙 §5.4 폴백이 스스로 에스컬레이션하며, 그 경로는 test_usd_agents_disabled_still_escalates가 본다.
@pytest.mark.parametrize("seller,stress,high", [("seller-bakery-20", False, False),
    ("seller-dailylook-01", True, False), ("seller-dailylook-01", True, True)])
def test_usd_officer_to_servicing(seller, stress, high):
    from functools import partial
    from journey.activities import ACTIVITIES
    from journey.adapters import HttpPolicyApi
    from journey.driver import parse_decision, parse_start, start_payload
    from tests.orchestrator.graph_driver import drive
    from policy.app import create_app
    from shared.contracts import USD_V1
    from shared.product_context import validate_usd_evidence

    day = date(2026, 11, 24)
    outbox = Outbox()
    now = NOW.replace(day=day.day)
    deps = make_deps(create_mock_app(FlowStore(day), SECRET, lambda: now), outbox)
    deps = replace(deps, policy=HttpPolicyApi(client=TestClient(create_app())), clock=lambda: now)
    meta = USD_V1.model_dump()
    acts = {k: partial(f, deps) for k, f in ACTIVITIES.items()}
    acts["assess_credit"] = lambda _: {"assessment": {"review": {"passed": True}}}
    decision = dict(meta, decision="approve", amount_cents=500000, officer_id="test-officer")
    request = dict(meta, application_id=LOAN, applicant_id=seller, requested_amount_cents=500000,
                   requested_tenor_months=6)
    start = parse_start(json.dumps(request))
    message = parse_decision(json.dumps(dict(application_id=LOAN, decision=decision)))
    assert start and start.application_id == LOAN and message
    result, trace = drive(start_payload(start), acts, [("event", {**decision, "currency": "KRW"}),
                          ("event", message.decision)], start=now,
                          on_save=lambda doc: acts["save_document"]({"container": "applications", "document": doc}))
    assert result["status"] == "approved" and len(trace.saved[-1]["decision_attempts"]) == 1
    assert loan(deps)["amount_cents"] == 500000
    registration = trace.called("register_monitoring")[0].payload
    assert register_monitoring(deps, registration) == {"loan_id": LOAN}
    with pytest.raises(ValueError, match="registration"):
        register_monitoring(deps, registration | {"amount_cents": 499999})
    saved = deps.store.read("applications", LOAN, LOAN)
    deps.store.upsert("applications", {**saved, "officer_decision": None, "status": "awaiting_officer"})
    with pytest.raises(ValueError, match="approval"):
        register_monitoring(deps, registration)
    deps.store.upsert("applications", saved)
    assert handle_replay(deps, json.dumps({"loan_id": LOAN})) is None and loan(deps)["monitoring"] is None
    if stress and not high:
        deps.store.upsert(LOANS, dict(id="legacy-usd-peer", applicant_id=seller))
        deps.store.upsert(ALERTS, dict(id="contacts-old", loan_id="legacy-usd-peer", contacts=[
            dict(ref=f"old-{i}", by="officer", on="2027-02-18", status="sent") for i in range(7)]))
    started = replay(deps, **meta)
    rid = started["replay_id"]
    if high:
        deps = replace(deps, agents=EnglishHigh())
    elif stress:
        deps = replace(deps, agents=HoldMedium())
    pump(deps, outbox)
    if high:
        mon = loan(deps)["monitoring"]
        assert mon["status"] == "awaiting_customer" and mon["paused_week"] < 13
        offer = loan(deps)["repayment"]["offer"]
        assert handle_restructure_decision(deps, json.dumps(dict(meta, loan_id=LOAN, kind="plan_choice",
                                                                  offer_id=offer["offer_id"], option="split")))
        change = loan(deps)["repayment"]["plan_change"]
        assert loan(deps)["monitoring"]["holds"] == ["plan_change"]
        assert sum(i["amount_cents"] for i in change["items"]) == 83333
        assert handle_restructure_decision(deps, json.dumps(dict(meta, loan_id=LOAN, kind="plan_change",
                                        change_id=change["change_id"], decision="approve", officer_id="officer")))
        assert replay(deps, action="resume", replay_id=rid, **meta)
        pump(deps, outbox)
    if stress:
        mon = loan(deps)["monitoring"]
        assert (mon["status"], mon["holds"]) == ("paused", ["collections_proposal"])
        assert mon["alert_ids"]
        assert not officer_contacts(deps, rid)
        if not high:
            assert mon["paused_week"] == 13
            assert {w["watch"]["stage"] for w in mon["weeks"]} <= {"normal", "watch", "medium"}
            assert all(w["watch"]["agent"] == "agent" for w in mon["weeks"] if w["watch"]["agent"])
            assert cases(deps)[0]["proposal"]["evidence"]["amount_cents"] == 83333
            assert cases(deps)[0]["proposal"]["evidence"]["contacts_7d"] == 7
        while (mon := loan(deps)["monitoring"])["status"] == "paused":
            assert decide_collections(deps, mon["pause_case_id"], **meta)
            assert replay(deps, action="resume", replay_id=rid, **meta)
            pump(deps, outbox)
        assert officer_contacts(deps, rid)
        if not high:
            assert officer_contacts(deps, rid)[0]["reason"] == "weekly_limit"
    doc = loan(deps)
    assert doc["monitoring"]["status"] == "completed"
    assert [w["week"] for w in doc["monitoring"]["weeks"]] == list(range(1, WEEKS + 1))
    assert len(doc["monitoring"]["weeks"][0]["projection"]["path"]) == 28
    if not high:
        assert sum(i.get("paid_cents", 0) for i in doc["repayment"]["schedule"]) == (83333 * 2 if stress else 500000)
    else:
        assert len(doc["repayment"]["plan_history"]) == 1
        history = doc["repayment"]["plan_history"][0]
        assert sum(i["amount_cents"] for i in history["after"]) == sum(i["amount_cents"] for i in history["before"])
        assert all(c.get("text", "").isascii() for c in contacts(deps, rid))
    assert all(m["currency"] == "USD" for t, m, *_ in outbox.sent if t in (TOPIC_FLOW, TOPIC_REPAYMENT, TOPIC_ALERT))
    validate_usd_evidence([doc, *cases(deps), *alerts(deps)])
    assert handle_flow_update(deps, outbox.bodies(TOPIC_FLOW)[0]) is None
    assert doc["repayment"] == loan(deps)["repayment"]
    if not stress:
        class WrongLoanFeed:
            def __getattr__(self, key):
                return getattr(deps.mock, key)
            def fetch(self, source, token, params):
                rows = deps.mock.fetch(source, token, params)
                if source == "flow":
                    return [dict(r, loan_id="another") if r.get("loan_id") else r for r in rows]
                return rows
        # 다 갚은 대출은 새 재생을 막는다. 대출 불일치 검사는 repaid_at을 지운 문서로 본다.
        assert doc["repaid_at"] and monitoring_module.start_replay(replace(deps, mock=WrongLoanFeed()), LOAN) is None
        deps.store.upsert(LOANS, {k: v for k, v in loan(deps).items() if k != "repaid_at"})
        with pytest.raises(ValueError, match="loan"):
            monitoring_module.start_replay(replace(deps, mock=WrongLoanFeed()), LOAN)


def usd_registration(substitutions=None, ratio=None, seller="seller-dailylook-01"):
    """USD 승인 후 이미 등록된 대출을 지우고, 심사 근거(정책 대체 규칙·대사 비율)를 바꿔 다시 등록할 입력을 만든다."""
    from functools import partial
    from journey.activities import ACTIVITIES
    from journey.adapters import HttpPolicyApi
    from journey.driver import parse_decision, parse_start, start_payload
    from tests.orchestrator.graph_driver import drive
    from policy.app import create_app
    from shared.contracts import USD_V1

    day = date(2026, 11, 24)
    outbox = Outbox()
    now = NOW.replace(day=day.day)
    deps = make_deps(create_mock_app(FlowStore(day), SECRET, lambda: now), outbox)
    deps = replace(deps, policy=HttpPolicyApi(client=TestClient(create_app())), clock=lambda: now)
    meta = USD_V1.model_dump()
    acts = {k: partial(f, deps) for k, f in ACTIVITIES.items()}
    acts["assess_credit"] = lambda _: {"assessment": {"review": {"passed": True}}}
    decision = dict(meta, decision="approve", amount_cents=500000, officer_id="test-officer")
    request = dict(meta, application_id=LOAN, applicant_id=seller, requested_amount_cents=500000,
                   requested_tenor_months=6)
    start = parse_start(json.dumps(request))
    message = parse_decision(json.dumps(dict(application_id=LOAN, decision=decision)))
    assert start and start.application_id == LOAN and message
    _, trace = drive(start_payload(start), acts, [("event", {**decision, "currency": "KRW"}),
                     ("event", message.decision)], start=now,
                     on_save=lambda doc: acts["save_document"]({"container": "applications", "document": doc}))
    registration = deepcopy(trace.called("register_monitoring")[0].payload)
    deps.store.docs.pop((LOANS, LOAN))
    deps.store.etags.pop((LOANS, LOAN), None)
    saved = deps.store.read("applications", LOAN, LOAN)
    if substitutions is not None:
        # monitor_basis가 없는 옛 판정처럼 만들어 규칙 버전 폴백으로 근거를 만든다.
        policy = {k: v for k, v in (saved.get("policy") or {}).items() if k != "monitor_basis"}
        deps.store.upsert("applications", {**saved, "policy": {**policy, "applied_substitutions": substitutions}})
    if ratio is not None:
        registration["underwriting"]["features"]["pg_reconciliation_ratio"] = ratio
    return deps, outbox, registration, meta


def test_register_usd_loan_stores_approval_basis():
    deps, _, registration, _ = usd_registration(substitutions=["S003"], ratio=0.99)
    assert register_monitoring(deps, registration) == {"loan_id": LOAN}
    doc = loan(deps)
    assert doc["approval_basis"] == [{"code": "S003", "metric": "recon_ratio", "approved": 0.99, "floor": 0.95}]
    assert "approval_basis" not in doc["baseline"] and doc["monitoring"] is None


def test_register_v1_usd_loan_has_empty_basis():
    deps, _, registration, _ = usd_registration(substitutions=[])
    register_monitoring(deps, registration)
    assert loan(deps)["approval_basis"] == []


def test_usd_monitoring_consent_includes_marketplace():
    deps, _, registration, meta = usd_registration(seller="seller-bakery-20")
    register_monitoring(deps, registration)
    assert replay(deps, **meta)["replay_id"]
    doc = loan(deps)
    mon = doc["monitoring"]
    assert mon["consent_id"] == doc["underwriting_consent_id"]  # 재발급 토큰의 범위는 test_replay_passes_terms_and_pg_scope
    consent = deps.store.read("consents", mon["consent_id"], mon["consent_id"])
    assert "marketplace" in consent["scopes"]
    assert deps.raw.get_json(f"consent-{mon['consent_id']}", "market_flow.json")
    assert mon["market"] == "ok"


def test_market_flow_failure_keeps_replaying(monkeypatch, caplog):
    deps, outbox, registration, meta = usd_registration(seller="seller-bakery-20")
    register_monitoring(deps, registration)
    fetch = deps.mock.fetch
    sentinel = "SYNTHETIC-PRIVATE-MARKET-VALUE"
    def corrupt(source, token, params=None):
        if source == "market_flow":
            return {"weeks": [{"week_end": sentinel}]}
        return fetch(source, token, params)
    monkeypatch.setattr(deps.mock, "fetch", corrupt)
    assert replay(deps, **meta)["replay_id"]
    pump(deps, outbox)
    mon = loan(deps)["monitoring"]
    assert mon["market"] == "missing"
    assert mon["status"] == "completed" and mon["processed_week"] == WEEKS
    assert sentinel not in caplog.text
    assert caplog.text.count("저장된 마켓 흐름 없음") == 1


def test_usd_week_entry_records_both_tracks():

    deps, outbox, registration, meta = usd_registration()
    register_monitoring(deps, registration)
    assert replay(deps, **meta)["replay_id"]
    pump(deps, outbox)
    week = loan(deps)["monitoring"]["weeks"][0]
    assert {"bank_only_triggers", "explained", "basis"} <= week.keys()
    assert isinstance(week["bank_only_triggers"], list) and isinstance(week["explained"], list)
    assert week["basis"] == loan(deps)["approval_basis"]


def test_replay_restart_keeps_approval_basis():
    deps, _, registration, meta = usd_registration(substitutions=["S003"], ratio=0.99)
    register_monitoring(deps, registration)
    basis = loan(deps)["approval_basis"]
    assert basis
    replay(deps, **meta)
    replay(deps, **meta)
    assert loan(deps)["approval_basis"] == basis


def finish_usd(deps, outbox, meta, rid):
    """Service Bus 흉내로 USD 재생을 끝까지 돌린다. 대기 항목은 승인·유지로 풀고 재개한다."""
    pump(deps, outbox)
    while (mon := loan(deps)["monitoring"])["status"] in ("paused", "awaiting_customer", "awaiting_resume"):
        if mon["status"] == "awaiting_resume":
            assert replay(deps, action="resume", replay_id=rid, **meta)
            pump(deps, outbox)
        elif mon["holds"][0] == "collections_proposal":
            assert decide_collections(deps, mon["pause_case_id"], **meta)
        elif mon["holds"][0] == "customer_response":
            offer_id = loan(deps)["repayment"]["offer"]["offer_id"]
            assert handle_restructure_decision(deps, json.dumps(dict(meta, kind="plan_choice", loan_id=LOAN,
                                                                      offer_id=offer_id, option="keep")))
        else:
            raise AssertionError(mon["holds"])
    assert loan(deps)["monitoring"]["status"] == "completed"


def usd_watch_replay(seller, agents):
    deps, outbox, registration, meta = usd_registration(seller=seller)
    register_monitoring(deps, registration)
    deps = replace(deps, agents=agents)
    rid = replay(deps, **meta)["replay_id"]
    finish_usd(deps, outbox, meta, rid)
    return deps, outbox, rid, loan(deps)["monitoring"]


def ladder(mon):
    """일지 단계가 바뀐 (단계, 첫 주). 정상 줄은 뺀다."""
    out = []
    for w in mon["weeks"]:
        stage = w["watch"]["stage"]
        if stage != "normal" and (not out or out[-1][0] != stage):
            out.append((stage, w["week"]))
    return out


def ew_contacts_in(deps, rid, week):
    row = week["row"]
    return [c for c in contacts(deps, rid) if c["by"] == "early_warning" and row["start"] <= c["on"] <= row["end"]]


def test_usd_watch_journal_and_alerts():
    agents = StageAgents()
    deps, outbox, rid, mon = usd_watch_replay("seller-dailylook-01", agents)
    weeks = mon["weeks"]
    assert [w["week"] for w in weeks] == list(range(1, WEEKS + 1)) and all(w["watch"] for w in weeks)
    stages = [s for s, _ in ladder(mon)]
    assert stages[:3] == ["watch", "medium", "high"]
    ups = [w for w in weeks if w["watch"]["stage_up"]]
    assert len(alerts(deps)) == len(ups) and len(outbox.bodies(TOPIC_ALERT)) == len(alerts(deps))
    assert all(w["alert_id"] and w["watch"]["alert_action"] == "created" for w in ups)
    for w in weeks:
        if w["watch"]["stage"] == "watch":
            assert w["alert_id"] is None and w["watch"]["alert_action"] is None and not ew_contacts_in(deps, rid, w)
    first_high = next(w for w in weeks if w["watch"]["stage"] == "high")
    s1 = next(c for c in contacts(deps, rid) if c["ref"] == f"{rid}-s1")
    assert s1["on"] == first_high["row"]["end"]
    assert mon["escalation"]["stage1"]["alert_id"] == first_high["watch"]["alert_id"]
    assert all(w["investigation"] is None for w in weeks if w["watch"]["agent"] is None)
    assert 0 < agents.calls <= 10  # 26주 중 단계 변화·높음 재확인 주에만 부른다(조용한 주는 건너뜀)
    assert mon["watch"]["stages"] == [w["watch"]["stage"] for w in weeks]


def test_usd_gearstore_resolves_without_escalation():
    agents = StageAgents()
    deps, _, rid, mon = usd_watch_replay("seller-gearstore-06", agents)
    assert [s for s, _ in ladder(mon)] == ["watch", "medium", "resolved"]
    assert alerts(deps) and any(w["watch"]["kind"] == "resolved_quiet" for w in mon["weeks"])
    assert not [c for c in contacts(deps, rid) if c["ref"] in (f"{rid}-s1", f"{rid}-s2")]
    assert mon["escalation"] == {"stage1": None, "stage2": None, "stage3": None}
    assert agents.calls <= 8


def test_usd_cause_update_keeps_alert_id_and_does_not_republish(monkeypatch):
    # 장면마다 원인 후보가 하나뿐이라(dailylook은 sales_slump) 첫 경보가 다른 원인으로 저장된 것처럼 꾸민다.
    deps, outbox, registration, meta = usd_registration(seller="seller-dailylook-01")
    register_monitoring(deps, registration)
    agents = StageAgents()
    deps = replace(deps, agents=agents)
    real, seeded = deps.store.upsert, []

    def stale_first_alert(container, document):
        if container == ALERTS and document["id"].startswith("ew-") and not seeded:
            seeded.append(document["id"])
            document = dict(document, primary_cause="settlement_hold", secondary_causes=[])
        return real(container, document)

    monkeypatch.setattr(deps.store, "upsert", stale_first_alert)
    rid = replay(deps, **meta)["replay_id"]
    finish_usd(deps, outbox, meta, rid)
    mon = loan(deps)["monitoring"]
    created = [w["watch"]["alert_id"] for w in mon["weeks"] if w["watch"]["alert_action"] == "created"]
    updated = [w for w in mon["weeks"] if w["watch"]["alert_action"] == "updated"]
    assert len(updated) == 1 and updated[0]["alert_id"] is None and updated[0]["watch"]["stage_up"] is False
    alert_id = updated[0]["watch"]["alert_id"]
    assert alert_id == seeded[0] == created[0]
    doc = deps.store.read(ALERTS, alert_id, LOAN)
    assert doc["primary_cause"] == "sales_slump" and doc["id"] == alert_id and doc["why_now"]
    assert len(alerts(deps)) == len(created)
    published = [json.loads(b)["alert_id"] for b in outbox.bodies(TOPIC_ALERT)]
    assert published == created and published.count(alert_id) == 1
    assert agents.calls <= 10


def test_usd_agents_disabled_still_escalates():
    deps, _, rid, mon = usd_watch_replay("seller-dailylook-01", None)
    called = [w["watch"] for w in mon["weeks"] if w["watch"]["agent"] is not None]
    assert called and all(line["agent"] == "fallback" for line in called)
    assert [s for s, _ in ladder(mon)][:3] == ["watch", "medium", "high"]
    first_high = next(w for w in mon["weeks"] if w["watch"]["stage"] == "high")
    s1 = next(c for c in contacts(deps, rid) if c["ref"] == f"{rid}-s1")
    assert (s1["on"], s1["status"]) == (first_high["row"]["end"], "sent")


def test_usd_watch_retry_does_not_duplicate_alert(monkeypatch):
    deps, _, registration, meta = usd_registration(seller="seller-dailylook-01")
    register_monitoring(deps, registration)
    agents = StageAgents()
    deps = replace(deps, agents=agents)
    rid = replay(deps, **meta)["replay_id"]
    real, failed = deps.store.upsert, []

    def flaky(container, document):
        weeks = (document.get("monitoring") or {}).get("weeks") or [{}]
        if container == LOANS and weeks[-1].get("alert_id") and not failed:
            failed.append(weeks[-1]["week"])  # 경보를 쓴 뒤 대출 문서를 쓰다 실패한다
            raise RuntimeError("Cosmos 503")
        return real(container, document)

    monkeypatch.setattr(deps.store, "upsert", flaky)
    for week in range(1, WEEKS + 1):
        try:
            process_week(deps, LOAN, rid, week)
        except RuntimeError:
            break
    (week,) = failed
    alert_id = f"ew-{rid}-w{week:02d}"
    assert deps.store.read(ALERTS, alert_id, LOAN) and loan(deps)["monitoring"]["processed_week"] == week - 1
    calls = agents.calls
    entry = process_week(deps, LOAN, rid, week)
    assert agents.calls == calls
    assert entry["watch"]["agent"] == "stored" and entry["watch"]["stage_up"] and entry["alert_id"] == alert_id
    assert entry["watch"]["alert_action"] == "created"
    mon = loan(deps)["monitoring"]
    assert len(alerts(deps)) == 1 and mon["alert_ids"] == [alert_id]
    assert len(mon["watch"]["stages"]) == week and mon["watch"]["open"]["alert_id"] == alert_id


@pytest.mark.parametrize("stage_sent", ["stage1", "stage2"])
def test_usd_high_week_retry_does_not_duplicate_alert_or_outreach(monkeypatch, stage_sent):
    deps, _, registration, meta = usd_registration(seller="seller-dailylook-01")
    register_monitoring(deps, registration)
    deps = replace(deps, agents=StageAgents())
    rid = replay(deps, **meta)["replay_id"]
    real, failed = deps.store.upsert, []

    def flaky(container, document):
        mon = document.get("monitoring") or {}
        sent = (mon.get("escalation") or {}).get(stage_sent)
        if container == LOANS and sent and mon["weeks"][-1]["watch"]["stage"] == "high" and not failed:
            failed.append(mon["weeks"][-1]["week"])  # 경보·연락을 쓴 뒤 대출 문서를 쓰다 실패한다
            raise RuntimeError("Cosmos 503")
        return real(container, document)

    monkeypatch.setattr(deps.store, "upsert", flaky)
    for week in range(1, WEEKS + 1):
        try:
            process_week(deps, LOAN, rid, week)
        except RuntimeError:
            break
    (week,) = failed
    ref = f"{rid}-s{stage_sent[-1]}"
    before_alerts, before_contacts = len(alerts(deps)), [c["ref"] for c in contacts(deps, rid)]
    assert ref in before_contacts and loan(deps)["monitoring"]["processed_week"] == week - 1
    entry = process_week(deps, LOAN, rid, week)
    assert entry["watch"]["stage"] == "high"
    mon = loan(deps)["monitoring"]
    assert mon["processed_week"] == week and mon["escalation"][stage_sent]["status"] == "sent"
    assert len(alerts(deps)) == before_alerts and [c["ref"] for c in contacts(deps, rid)] == before_contacts
    assert len(set(mon["alert_ids"])) == len(mon["alert_ids"])


def test_usd_replay_without_watch_key_resumes_from_resume_week():
    # 이 브랜치 이전에 시작한 USD 재생 문서에는 monitoring.watch가 없다. 이어 처리하면 그 주부터 사건 상태를 새로 시작한다.
    deps, _, registration, meta = usd_registration(seller="seller-dailylook-01")
    register_monitoring(deps, registration)
    deps = replace(deps, agents=StageAgents())
    rid = replay(deps, **meta)["replay_id"]
    doc = loan(deps)
    del doc["monitoring"]["watch"]
    deps.store.upsert(LOANS, doc)
    entry = process_week(deps, LOAN, rid, 1)
    mon = loan(deps)["monitoring"]
    assert entry["watch"]["stage"] and mon["weeks"][0]["watch"] == entry["watch"]
    assert mon["watch"]["stages"] == [entry["watch"]["stage"]] and mon["processed_week"] == 1
    process_week(deps, LOAN, rid, 2)
    assert len(loan(deps)["monitoring"]["watch"]["stages"]) == 2


def test_usd_recent_alert_is_the_open_incidents_own(mock_app):
    from shared.contracts import USD_V1
    deps, meta = make_deps(mock_app), USD_V1.model_dump()
    for alert_id, week in (("ew-old", 3), ("ew-open", 5), ("ew-latest-other", 7)):
        deps.store.upsert(ALERTS, dict(id=alert_id, loan_id=LOAN, week=week, severity="high", summary=alert_id,
                                       signals=[], **meta))

    def doc(watch):
        return dict(meta, id=LOAN, monitoring={"alert_ids": ["ew-old", "ew-open", "ew-latest-other"], "watch": watch})

    recent = repayment_week._recent_alert
    assert recent(deps, doc({**new_watch(), "open": {"id": "inc-1", "alert_id": "ew-open"}}), LOAN)["alert_id"] == "ew-open"
    assert recent(deps, doc(new_watch()), LOAN) is None
    assert recent(deps, doc({**new_watch(), "open": {"id": "inc-2", "alert_id": None}}), LOAN) is None
    assert recent(deps, doc(None), LOAN) is None


def test_replay_restart_resets_watch():
    deps, _, registration, meta = usd_registration(seller="seller-bakery-20")
    register_monitoring(deps, registration)
    first = replay(deps, **meta)["replay_id"]
    doc = loan(deps)
    assert doc["monitoring"]["watch"] == new_watch()
    doc["monitoring"].update(status="completed", watch={**new_watch(), "stages": ["watch", "medium"]})
    deps.store.upsert(LOANS, doc)
    assert replay(deps, **meta)["replay_id"] != first
    assert loan(deps)["monitoring"]["watch"] == new_watch()


def test_market_reader_returns_stored_flow_or_none():
    deps, _, registration, meta = usd_registration(seller="seller-bakery-20")
    register_monitoring(deps, registration)
    replay(deps, **meta)
    mon = loan(deps)["monitoring"]
    assert isinstance(monitoring_module._market(deps, mon), UsdMarketFlow)
    assert monitoring_module._market(deps, {**mon, "consent_id": "absent"}) is None
    deps.raw.put_json(f"consent-{mon['consent_id']}", "market_flow.json", {"weeks": "bad"})
    assert monitoring_module._market(deps, mon) is None


def alerts(deps):
    return [d for (c, i), d in deps.store.docs.items() if c == ALERTS and i.startswith("ew-")]


def cases(deps):
    return sorted((d for (c, i), d in deps.store.docs.items() if c == ALERTS and i.startswith("rc-")),
                  key=lambda d: d["week"])


def contacts(deps, replay_id):
    return (deps.store.read(ALERTS, f"contacts-{replay_id}", LOAN) or {"contacts": []})["contacts"]


class DropDebits:
    """상환일 출금을 흐름에서 빼 미납을 만든다(데모 셀러는 마지막 회차만 미납이라 앞 회차 미납을 흉내 낸다)."""

    def __init__(self, inner, dates):
        self.inner, self.dates = inner, {d.isoformat() for d in dates}

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def fetch(self, kind, token, params=None):
        out = self.inner.fetch(kind, token, params)
        if kind != "flow":
            return out
        return [t for t in out if not (t["description"] == USD_DEBIT and t["booked_on"] in self.dates)]


def missing_first_due(deps):
    return replace(deps, mock=DropDebits(deps.mock, [FIRST_DUE]))


class RecordingMock:
    """fetch 호출(원천·params)과 재발급 토큰 범위를 기록한다. fail_on에 든 원천은 SourceError를 낸다."""

    def __init__(self, inner, fail_on=()):
        self.inner, self.fail_on = inner, set(fail_on)
        self.calls, self.token_scopes = [], []

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def reissue_token(self, consent_id, scopes):
        self.token_scopes.append(list(scopes))
        return self.inner.reissue_token(consent_id, scopes)

    def fetch(self, kind, token, params=None):
        self.calls.append((kind, params))
        if kind in self.fail_on:
            raise SourceError(503, "pg down")
        return self.inner.fetch(kind, token, params)

    def params_by_source(self):
        return dict(self.calls)


def test_register_monitoring_builds_baseline_and_keeps_replay_state(mock_app):
    deps = make_deps(mock_app)
    payload = approved_loan(deps, BAKERY)["registration"]
    doc = loan(deps)
    assert doc["amount_cents"] == AMOUNT_CENTS and doc["baseline"] and doc["monitoring"] is None
    replay(deps)
    before_retry = loan(deps)
    assert before_retry["monitoring"]["status"] == "completed" and before_retry["repayment"]["schedule"]
    assert register_monitoring(deps, payload) == {"loan_id": LOAN}
    assert loan(deps) == before_retry


def test_register_monitoring_copies_auto_adjust(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps, auto_adjust=consent_record("2026-11-01T00:00:00+00:00"))
    assert loan(deps)["auto_adjust"] == consent_record("2026-11-01T00:00:00+00:00")


def test_register_monitoring_without_consent_has_none(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps)
    assert loan(deps)["auto_adjust"] is None


def test_inline_replay_paces_each_week_so_the_console_sees_it_advance(mock_app):
    slept, seen = [], []
    deps = make_deps(mock_app)
    deps = replace(deps, week_pace_seconds=3.0,
                   sleep=lambda s: (slept.append(s), seen.append(loan(deps)["monitoring"]["processed_week"])))
    approved_loan(deps, BAKERY)
    replay(deps)
    # 주차마다(마지막 주 제외) 남은 시간만큼 쉰다. 쉬는 동안 콘솔은 방금 저장된 주차까지 본다.
    assert seen == list(range(1, WEEKS)) and all(0 < s <= 3.0 for s in slept)
    assert loan(deps)["monitoring"]["status"] == "completed"


@pytest.mark.parametrize("change", ["withdrawal", "replacement", "unchanged"])
def test_manual_resume_rechecks_after_acceptance_before_publishing(mock_app, monkeypatch, change):
    from journey.consent import delete_consent_data
    from tests.orchestrator.test_consent_lifecycle import MemoryRaw as DeletableRaw, end

    outbox = Outbox()
    deps = missing_first_due(replace(make_deps(mock_app, events=outbox), raw=DeletableRaw()))
    approved_loan(deps)
    rid = replay(deps)["replay_id"]
    pump(deps, outbox)
    settle_holds(deps)
    published = len(flows(outbox))
    resume = monitoring_module.resume_replay

    def interleave(*args):
        accepted = resume(*args)
        current = loan(deps)
        mon = current["monitoring"]
        assert accepted["from_week"] == 6 and mon["status"] == "replaying"
        if change == "withdrawal":
            delete_consent_data(deps, end(mon["consent_id"]))
        elif change == "replacement":
            mon.update(replay_id="replacement", processed_week=0)
            deps.store.upsert(LOANS, current)
        return accepted

    monkeypatch.setattr(monitoring_module, "resume_replay", interleave)
    assert replay(deps, action="resume", replay_id=rid)["from_week"] == 6
    new_weeks = [m[1]["week"] for m in flows(outbox)[published:]]
    if change == "unchanged":
        assert new_weeks == [6]
        assert handle_flow_update(deps, outbox.bodies(TOPIC_FLOW)[-1])["week"] == 6
    else:
        assert not new_weeks
        mon = loan(deps)["monitoring"]
        assert (mon["replay_id"], mon["status"]) == (
            (rid, "stopped") if change == "withdrawal" else ("replacement", "replaying"))


@pytest.mark.parametrize("fault", ["guard", "stop", "send_accepted", "processed_before_retry"])
def test_resume_queue_redelivery_recovers_only_its_pending_week(mock_app, monkeypatch, fault):
    from journey.consent import delete_consent_data
    from tests.orchestrator.test_consent_lifecycle import MemoryRaw as DeletableRaw, end

    outbox = Outbox()
    deps = missing_first_due(replace(make_deps(mock_app, events=outbox), raw=DeletableRaw()))
    approved_loan(deps)
    rid = replay(deps)["replay_id"]
    pump(deps, outbox)
    settle_holds(deps)
    def deliver(mid="original", replay_id=rid, **fields):
        body = json.dumps(dict(USD, loan_id=LOAN, action="resume", replay_id=replay_id, **fields))
        handle_replay(deps, body, command_id=mid)

    resume = monitoring_module.resume_replay
    before = len(flows(outbox))
    with monkeypatch.context() as patch:
        def accepted(*args, **kwargs):
            result = resume(*args, **kwargs)
            assert result["from_week"] == 6
            if fault == "stop":
                delete_consent_data(deps, end(loan(deps)["monitoring"]["consent_id"]))
                patch.setattr(deps.store, "replace", lambda *_: False)
            elif fault == "guard":
                read = deps.store.read
                def unavailable(container, *args):
                    if container == "consents":
                        raise TimeoutError("guard unavailable")
                    return read(container, *args)
                patch.setattr(deps.store, "read", unavailable)
            else:
                publish = outbox.publish
                def lost_ack(*args, **kwargs):
                    publish(*args, **kwargs)
                    raise TimeoutError("send acknowledgement lost")
                patch.setattr(outbox, "publish", lost_ack)
            return result
        patch.setattr(monitoring_module, "resume_replay", accepted)
        with pytest.raises((RuntimeError, TimeoutError)):
            deliver()

    ambiguous = fault in ("send_accepted", "processed_before_retry")
    assert len(flows(outbox)) == before + ambiguous
    deliver("fresh-click")
    deliver(replay_id="rp-stale")
    deliver(paused_week=4)
    assert len(flows(outbox)) == before + ambiguous
    assert loan(deps)["monitoring"]["status"] == "replaying"
    if fault == "processed_before_retry":
        assert handle_flow_update(deps, outbox.bodies(TOPIC_FLOW)[-1])["week"] == 6
        published = len(flows(outbox))
        deliver()
        assert len(flows(outbox)) == published and loan(deps)["monitoring"]["processed_week"] == 6
        return
    deliver()
    if fault == "stop":
        assert loan(deps)["monitoring"]["status"] == "stopped"
        assert len(flows(outbox)) == before
        return
    events = flows(outbox)[before:]
    assert len(events) == 1 + ambiguous
    assert all(m[2:] == (f"flow.updated:{LOAN}:{rid}:6", LOAN) for m in events)
    for i, event in enumerate(events):
        result = handle_flow_update(deps, json.dumps(event[1]))
        if i == 0:
            assert result["week"] == 6
        else:
            assert result is None
    mon = loan(deps)["monitoring"]
    assert [w["week"] for w in mon["weeks"]].count(6) == len(mon["resumed_at"]) == 1
    # A late dequeue of the accepted command cannot accept a different pause.
    current = loan(deps)
    current["monitoring"].update(status="awaiting_resume", paused_week=6)
    deps.store.upsert(LOANS, current)
    count = len(flows(outbox))
    deliver()
    deliver("late-click", paused_week=5)
    assert len(flows(outbox)) == count and loan(deps)["monitoring"]["status"] == "awaiting_resume"


def test_servicebus_replay_publishes_ordered_session_messages(mock_app):
    outbox = Outbox()
    deps = missing_first_due(make_deps(mock_app, events=outbox, agents=ScriptedAgents()))
    approved_loan(deps)
    started = replay(deps)
    replay_id = started["replay_id"]
    # 1주차만 발행하고, 다음 주차는 앞 주차 처리가 끝난 뒤 발행한다(재조정 요청이 나오면 멈출 수 있게).
    assert [m[1]["week"] for m in flows(outbox)] == [1]
    assert flows(outbox)[0][2] == f"flow.updated:{LOAN}:{replay_id}:1" and flows(outbox)[0][3] == LOAN
    assert loan(deps)["monitoring"]["processed_week"] == 0

    week1 = outbox.bodies(TOPIC_FLOW)[0]
    assert handle_flow_update(deps, week1)["week"] == 1
    assert handle_flow_update(deps, week1) is None  # 중복 전달: 다시 처리하지 않고 같은 ID로 다음 주차만 다시 낸다
    assert {m[2] for m in flows(outbox)} == {f"flow.updated:{LOAN}:{replay_id}:{w}" for w in (1, 2)}
    week3 = json.dumps({**USD, "type": "flow.updated", "loan_id": LOAN, "replay_id": replay_id, "week": 3})
    with pytest.raises(OutOfOrder):
        handle_flow_update(deps, week3)
    assert handle_flow_update(deps, json.dumps({"type": "smoke"})) is None
    pump(deps, outbox)
    mon = loan(deps)["monitoring"]
    # 2주차 경보는 추심을 부르지 않는다. 5주차 1회차 미납 → 추심이 제안 → 재생이 멈춘다. 결정 후 이어서 재생한다.
    case_id = f"rc-{replay_id}-i1"
    assert (mon["status"], mon["paused_week"], mon["processed_week"], mon["pause_case_id"]) == ("paused", 5, 5, case_id)
    assert mon["holds"] == ["collections_proposal"]
    assert [json.loads(b)["case_id"] for b in outbox.bodies(TOPIC_REPAYMENT)] == [case_id]
    assert [m for m in outbox.sent if m[0] == TOPIC_REPAYMENT][0][2:] == (f"repayment.updated:{case_id}", LOAN)
    published, sent_before = len(flows(outbox)), contacts(deps, replay_id)
    assert handle_repayment_updated(deps, outbox.bodies(TOPIC_REPAYMENT)[0]) is None  # 재전달은 다시 제안하지 않는다
    assert len(flows(outbox)) == published and loan(deps)["monitoring"]["status"] == "paused"
    assert contacts(deps, replay_id) == sent_before
    settle_holds(deps)
    assert replay(deps, action="resume", replay_id=replay_id)["from_week"] == 6
    assert flows(outbox)[-1][1]["week"] == 6
    pump(deps, outbox)
    pauses = resume_until_done(deps, replay_id, lambda: pump(deps, outbox))
    assert sorted({m[1]["week"] for m in flows(outbox)}) == list(range(1, WEEKS + 1))
    assert all(m[3] == LOAN for m in flows(outbox))
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "completed" and len(mon["resumed_at"]) == 1 + pauses
    raised = [m for m in outbox.sent if m[0] == TOPIC_ALERT]
    assert [m[1]["alert_id"] for m in raised] == mon["alert_ids"] and all(m[3] == LOAN for m in raised)
    alert = deps.store.read(ALERTS, mon["alert_ids"][0], LOAN)
    assert alert["severity"] in ("medium", "high") and alert["replay_id"] == started["replay_id"] and alert["collections"] is None
    # USD는 13주차 미납에도 재생을 멈추므로 모든 추심 제안이 심사역 결정을 거친다.
    assert all(c["proposal"]["status"] == "approved" for c in cases(deps))
    assert mon["case_ids"] == [c["case_id"] for c in cases(deps)]


def test_stale_replay_messages_are_ignored(mock_app):
    outbox = Outbox()
    deps = make_deps(mock_app, events=outbox)
    approved_loan(deps)
    replay(deps)
    old = outbox.bodies(TOPIC_FLOW)[0]
    expire_replay(deps)
    replay(deps)
    assert handle_flow_update(deps, old) is None
    assert loan(deps)["monitoring"]["processed_week"] == 0


def expire_replay(deps):
    doc = loan(deps)
    doc["monitoring"]["started_at"] = (NOW - REPLAY_GUARD).isoformat()
    deps.store.upsert(LOANS, doc)


def test_replay_in_progress_blocks_a_second_replay(mock_app):
    outbox = Outbox()
    deps = make_deps(mock_app, events=outbox)
    approved_loan(deps)
    first = replay(deps)
    assert replay(deps) is None  # 더블 클릭·중복 큐 메시지: 동시 재생은 대출 문서를 서로 덮어쓴다
    assert loan(deps)["monitoring"]["replay_id"] == first["replay_id"]
    assert len(outbox.bodies(TOPIC_FLOW)) == 1
    expire_replay(deps)  # 멈춘 재생(메시지 dead-letter 등)은 가드 시간이 지나면 다시 시작할 수 있다
    assert replay(deps)["replay_id"] != first["replay_id"]


def test_inline_replay_failure_is_recorded_without_retry(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps)

    def boom(*args, **kwargs):
        raise RuntimeError("foundry down")

    monkeypatch.setattr(monitoring_module, "process_week", boom)
    started = replay(deps)
    mon = loan(deps)["monitoring"]
    assert started["replay_id"] == mon["replay_id"]
    assert mon["status"] == "failed" and "foundry down" in mon["error"]
    assert replay(deps)["replay_id"] != started["replay_id"]  # 실패한 재생은 바로 다시 시작할 수 있다


def test_lost_claim_race_starts_nothing(mock_app):
    outbox = Outbox()
    deps = make_deps(mock_app, events=outbox)
    approved_loan(deps)
    store = deps.store
    store.replace = lambda container, document, etag: False  # 다른 재생이 먼저 대출 문서를 선점했다
    sent_before, published_before = len(deps.queue.sent), len(outbox.sent)
    consents_before = {k for k in store.docs if k[0] == "consents"}
    assert replay(deps) is None
    assert loan(deps)["monitoring"] is None
    assert {k for k in store.docs if k[0] == "consents"} == consents_before  # 모니터링 동의를 만들지 않는다
    assert len(deps.queue.sent) == sent_before and len(outbox.sent) == published_before


def write_during_start(deps, monkeypatch, change, then=None):
    """재생 시작이 흐름을 가져오는 사이 다른 쓰기가 대출 문서를 바꾼다."""
    fetch = monitoring_module._fetch_account_flow

    def concurrent(*args, **kwargs):
        stored = deps.store.read(LOANS, LOAN, LOAN)
        deps.store.upsert(LOANS, change({k: v for k, v in stored.items() if k != "_etag"}))
        return then() if then else fetch(*args, **kwargs)

    monkeypatch.setattr(monitoring_module, "_fetch_account_flow", concurrent)


def test_replay_start_keeps_fields_written_during_start(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps)
    write_during_start(deps, monkeypatch, lambda doc: doc | {"officer_note": "kept"})
    started = monitoring_module.start_replay(deps, LOAN)
    assert started is not None and loan(deps)["officer_note"] == "kept"
    assert loan(deps)["monitoring"]["replay_id"] == started["replay_id"] and loan(deps)["repayment"]


def test_replay_start_failure_keeps_fields_written_during_start(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps)

    def fail():
        raise RuntimeError("flow down")

    write_during_start(deps, monkeypatch, lambda doc: doc | {"officer_note": "kept"}, then=fail)
    with pytest.raises(RuntimeError, match="flow down"):
        monitoring_module.start_replay(deps, LOAN)
    assert loan(deps)["officer_note"] == "kept" and loan(deps)["monitoring"]["status"] == "failed"


def test_replay_start_does_not_overwrite_newer_replay(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps)
    write_during_start(deps, monkeypatch, lambda doc: doc | {"monitoring": {**doc["monitoring"], "replay_id": "rp-newer"}})
    assert monitoring_module.start_replay(deps, LOAN) is None
    assert loan(deps)["monitoring"]["replay_id"] == "rp-newer" and loan(deps)["monitoring"]["consent_id"] is None

def test_concurrent_claim_lets_only_one_replay_through(mock_app):
    deps = make_deps(mock_app, events=Outbox())
    approved_loan(deps)
    store, first_read = deps.store, deps.store.read
    stale = first_read(LOANS, LOAN, LOAN)
    reads = []

    def racing_read(container, item_id, partition_key):
        # 두 재생이 모두 같은 옛 문서를 읽은 뒤 서로 선점하려 한다.
        if container == LOANS and len(reads) < 2:
            reads.append(1)
            return deepcopy(stale)
        return first_read(container, item_id, partition_key)

    store.read = racing_read
    results = [replay(deps), replay(deps)]
    assert [r is None for r in results] == [False, True]
    assert len([k for k in store.docs if k[0] == "consents"]) == 1  # 심사 동의뿐(재생은 동의를 만들지 않는다)
    assert len(deps.events.bodies(TOPIC_FLOW)) == 1


def test_failure_after_claim_is_recorded_and_not_blocking(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps)

    class FlowDown:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def fetch(self, kind, token, params=None):
            raise RuntimeError("mock flow down")

    broken = replace(deps, mock=FlowDown(deps.mock))
    with pytest.raises(ValueError, match="account_flow_unavailable"):
        replay(broken)
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "failed" and "account_flow_unavailable" in mon["error"]
    assert replay(deps)["replay_id"] != mon["replay_id"]  # failed는 가드에 걸리지 않는다


def test_redelivery_recovers_week_saved_before_repayment_publish(mock_app, monkeypatch):
    outbox = Outbox()
    deps = missing_first_due(make_deps(mock_app, events=outbox, agents=ScriptedAgents()))
    approved_loan(deps)
    replay(deps)
    fail_once(monkeypatch, monitoring_module, "_publish_case")
    with pytest.raises(RuntimeError, match="503"):
        pump(deps, outbox)
    mon = loan(deps)["monitoring"]
    assert mon["processed_week"] == 5 and not outbox.bodies(TOPIC_REPAYMENT)
    body = outbox.bodies(TOPIC_FLOW)[-1]
    handle_flow_update(deps, body)
    assert json.loads(outbox.bodies(TOPIC_REPAYMENT)[0])["case_id"] == mon["weeks"][-1]["case_id"]
    pump(deps, outbox)
    assert loan(deps)["monitoring"]["holds"] == ["collections_proposal"]
    assert deps.agents.calls.count(COLLECTIONS_AGENT) == 1


@pytest.mark.parametrize("kind", ["collections", "restructure", "plan"])
def test_unstored_decision_retries_after_write_conflicts(mock_app, monkeypatch, kind):
    if kind == "plan":
        deps, _ = high_replay(mock_app)
        assert choose(deps, "move")
        def send():
            return decide_plan(deps)
    else:
        deps, _ = paused_inline(mock_app)
        case_id = loan(deps)["monitoring"]["pause_case_id"]
        if kind == "restructure":
            assert decide_collections(deps, case_id, include_hardship=True)
        def send():
            return (decide_restructure if kind == "restructure" else decide_collections)(deps, case_id)
    with monkeypatch.context() as patch:
        patch.setattr(deps.store, "replace", lambda *args: False)
        with pytest.raises(RuntimeError):
            send()
    assert send() is True
    assert send() is False


def test_repayment_updated_runs_collections_once(mock_app):
    outbox = Outbox()
    agents = ScriptedAgents()
    deps = missing_first_due(make_deps(mock_app, events=outbox, agents=agents))
    approved_loan(deps)
    replay(deps)
    pump(deps, outbox, topics=(TOPIC_FLOW,))
    assert loan(deps)["monitoring"]["processed_week"] == 5  # 추심이 끝나야 다음 주차를 낸다
    body = outbox.bodies(TOPIC_REPAYMENT)[0]
    result = handle_repayment_updated(deps, body)
    assert result["decision"] == "proposed" and result["contacts"] == []
    assert handle_repayment_updated(deps, body) is None
    assert agents.calls.count(COLLECTIONS_AGENT) == 1
    case_id = json.loads(body)["case_id"]
    doc = deps.store.read(ALERTS, case_id, LOAN)
    # 제안 1회: 심사역 승인 전에는 아무것도 보내지 않고 재조정 요청도 만들지 않는다.
    assert doc["status"] == "proposal_pending" and doc["restructure"] is None
    assert doc["proposal"]["script_id"] == "hardship_offer" and doc["proposal"]["by"] == "agent"
    assert doc["proposal"]["hardship"] == {"category": "debt_overload", "note": "Overlapping loans"}
    replay_id = loan(deps)["monitoring"]["replay_id"]
    assert [(c["by"], c["status"]) for c in contacts(deps, replay_id)] == [("reminder", "sent")]
    consent_id = loan(deps)["monitoring"]["consent_id"]
    monitoring_runs = [c for c in agents.calls if c in (EW_AGENT, COLLECTIONS_AGENT)]
    assert len(deps.store.read("consents", consent_id, consent_id)["foundry_conversations"]) == len(monitoring_runs)


def test_restructure_decision_requires_pending_request(mock_app):
    outbox = Outbox()
    deps = missing_first_due(make_deps(mock_app, events=outbox, agents=ScriptedAgents()))
    approved_loan(deps)
    replay(deps)
    pump(deps, outbox, topics=(TOPIC_FLOW,))
    case_id = json.loads(outbox.bodies(TOPIC_REPAYMENT)[0])["case_id"]
    decision = {**USD, "loan_id": LOAN, "alert_id": case_id, "decision": "approve", "officer_id": "officer-1",
                "reason": "3개월 유예"}
    assert handle_restructure_decision(deps, json.dumps(decision)) is False  # 아직 Collections 전
    assert loan(deps)["monitoring"]["status"] == "replaying"  # 추심 전에는 멈추지도 다음 주차를 내지도 않는다
    handle_repayment_updated(deps, outbox.bodies(TOPIC_REPAYMENT)[0])
    assert loan(deps)["monitoring"]["status"] == "paused"
    assert handle_restructure_decision(deps, json.dumps(decision)) is False  # 추심 승인 전에는 재조정 요청이 없다
    assert decide_collections(deps, case_id, include_hardship=True) is True
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["holds"]) == ("paused", ["restructure"])
    assert handle_restructure_decision(deps, json.dumps(decision)) is True
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"
    assert loan(deps)["monitoring"]["holds"] == []
    assert handle_restructure_decision(deps, json.dumps(decision)) is False
    assert handle_restructure_decision(deps, json.dumps({**decision, "decision": "maybe"})) is False
    doc = deps.store.read(ALERTS, case_id, LOAN)
    assert doc["status"] == "restructure_approved"
    assert doc["restructure"]["officer_id"] == "officer-1" and doc["restructure"]["reason"] == "3개월 유예"


@pytest.mark.parametrize("topic", [TOPIC_REPAYMENT, TOPIC_ALERT])
def test_publish_failure_is_recorded_and_replay_continues(mock_app, topic):
    outbox = Outbox(fail_topics={topic})
    deps = missing_first_due(make_deps(mock_app, events=outbox, agents=ScriptedAgents()))
    approved_loan(deps)
    replay_id = replay(deps)["replay_id"]
    pump(deps, outbox)
    # 미납 발행이 실패하면 주차 핸들러가 직접 추심을 돌리고 잇는다(재조정 요청이면 멈춘다).
    resume_until_done(deps, replay_id, lambda: pump(deps, outbox))
    assert loan(deps)["monitoring"]["status"] == "completed"
    docs = cases(deps) if topic == TOPIC_REPAYMENT else alerts(deps)
    assert docs and all("sb down" in d["event_error"] for d in docs)
    assert all(c["collections"] is not None for c in cases(deps))


def test_legacy_pause_alert_id_still_promotes(mock_app):
    # 배포 전에 멈춘 대출 문서는 옛 키(pause_alert_id)를 쓰고 holds가 없다. 결정 뒤 재개 대기로 올라가야 한다.
    deps, replay_id = paused_inline(mock_app)
    doc = loan(deps)
    case_id = doc["monitoring"].pop("pause_case_id")
    doc["monitoring"].pop("holds")
    doc["monitoring"]["pause_alert_id"] = case_id
    deps.store.upsert(LOANS, doc)
    assert decide_collections(deps, case_id, include_hardship=True) is True
    assert loan(deps)["monitoring"]["status"] == "paused"  # 재조정 상담이 들어 있어 재조정 결정까지 멈춘다
    assert decide_restructure(deps, case_id, "decline") is True
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


def commands(deps):
    """inbox(consent_commands)에 쓴 동의 명령(쓴 순서)."""
    return [d["command"] for (c, _), d in deps.store.docs.items() if c == INBOX_CONTAINER]


def clear_commands(deps):
    for key in [k for k in deps.store.docs if k[0] == INBOX_CONTAINER]:
        del deps.store.docs[key]


def purpose_ends(deps):
    return [m for m in commands(deps) if m["action"] == "purpose_end"]


def consent_ids(deps):
    return sorted(i for c, i in deps.store.docs if c == "consents")


POST_LOAN_RAW = ("flow.json", "pg_flow.json", "market_flow.json")


def legacy_consent(deps, status="granted"):
    """변경 전 재생이 만든 사후 감시 동의를 흉내 낸다(제공기관 동의를 만들고 심사 동의 문서·사후 원천을 복사)."""
    doc = loan(deps)
    uw = doc["underwriting_consent_id"]
    cid = deps.mock.create_consent(doc["applicant_id"], ["account", "pg", "marketplace"], "Post-loan monitoring",
                                   365, product=USD_V1)["consent_id"]
    deps.store.upsert("consents", {**deps.store.read("consents", uw, uw), "id": cid, "consent_id": cid,
                                   "raw_container": raw_container(cid), "purpose": "Post-loan monitoring",
                                   "status": status})
    for name in POST_LOAN_RAW:
        if (raw := deps.raw.get_json(raw_container(uw), name)) is not None:
            deps.raw.put_json(raw_container(cid), name, raw)
    return cid


def as_legacy_loan(deps, *cids):
    """대출 문서를 예전 모양(재생마다 사후 감시 동의를 따로 둔다)으로 바꾼다. 마지막 ID가 현재 재생의 동의다."""
    doc = loan(deps)
    doc["monitoring"]["consent_id"] = cids[-1]
    doc["monitoring_consent_ids"] = list(cids)
    deps.store.upsert(LOANS, doc)


def test_replay_reuses_underwriting_consent(mock_app):
    deps = make_deps(mock_app)  # dailylook: 8주차에 멈춘다
    uw = approved_loan(deps)["consent_id"]
    before = consent_ids(deps)
    first = replay(deps)["replay_id"]
    settle_holds(deps)
    replay(deps, action="stop", replay_id=first)
    replay(deps)
    doc = loan(deps)
    assert consent_ids(deps) == before
    assert doc["monitoring"]["consent_id"] == doc["underwriting_consent_id"] == uw
    assert "monitoring_consent_ids" not in doc
    assert deps.raw.get_json(raw_container(uw), "flow.json")


def test_replay_stops_when_provider_revoked_underwriting_consent(mock_app):
    deps = make_deps(mock_app)
    uw = approved_loan(deps, BAKERY)["consent_id"]
    assert deps.mock.revoke(uw) == "revoked"  # 우리 원장은 아직 granted
    assert replay(deps) is None
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["error"], mon["consent_id"]) == ("stopped", "monitoring_consent_ended", uw)


def _raise(error):
    def fail(*args, **kwargs):
        raise error
    return fail


def test_replay_fails_without_retry_when_consent_cannot_be_reissued(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    before = consent_ids(deps)
    monkeypatch.setattr(deps.mock, "reissue_token", _raise(SourceError(404, "unknown_consent")))
    assert replay(deps) is None
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["error"]) == ("failed", "consent_reissue_unavailable")
    assert consent_ids(deps) == before


def test_replay_reissue_outage_is_retried(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    monkeypatch.setattr(deps.mock, "reissue_token", _raise(SourceError(503, "unavailable")))
    with pytest.raises(SourceError):
        replay(deps)
    assert loan(deps)["monitoring"]["status"] == "failed"


def test_repaid_replay_ends_underwriting_consent_and_marks_loan(mock_app):
    deps = make_deps(mock_app)
    underwriting = approved_loan(deps, BAKERY)
    replay(deps)
    doc = loan(deps)
    assert doc["monitoring"]["status"] == "completed"
    assert all(s["status"] == "paid" for s in doc["repayment"]["schedule"])
    sent = purpose_ends(deps)
    assert {m["purpose"] for m in sent} == {"loan_repaid"} and {m["requested_by"] for m in sent} == {"system:monitoring"}
    assert {m["consent_id"] for m in sent} == {underwriting["consent_id"]}
    assert len(sent) == 1 and doc["repaid_at"] == NOW.isoformat()
    assert "monitoring_consent_ids" not in doc


def test_completed_with_missed_installment_keeps_consents(mock_app):
    deps = make_deps(mock_app)  # dailylook: 마지막 회차 미납
    approved_loan(deps)
    rid = replay(deps)["replay_id"]
    resume_until_done(deps, rid)
    doc = loan(deps)
    assert doc["monitoring"]["status"] == "completed"
    assert any(s["status"] != "paid" for s in doc["repayment"]["schedule"])
    assert not purpose_ends(deps) and not doc.get("repaid_at")


def test_settle_payoff_twice_sends_once(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    replay(deps)
    doc = loan(deps)
    doc.pop("repaid_at")
    deps.store.upsert(LOANS, doc)
    clear_commands(deps)
    assert _settle_payoff(deps, LOAN) is True
    assert len(purpose_ends(deps)) == 1
    assert _settle_payoff(deps, LOAN) is False  # 동의는 아직 granted(큐 미처리)여도 repaid_at이 막는다
    assert len(purpose_ends(deps)) == 1


def test_payoff_without_monitoring_consent_ids_uses_current(mock_app):
    # 예전 대출: 사후 감시 동의가 따로 있고 목록 키가 생기기 전에 만들어졌다.
    deps = make_deps(mock_app)
    underwriting = approved_loan(deps, BAKERY)
    replay(deps)
    legacy = legacy_consent(deps)
    as_legacy_loan(deps, legacy)
    doc = loan(deps)
    for key in ("repaid_at", "monitoring_consent_ids"):
        doc.pop(key)
    deps.store.upsert(LOANS, doc)
    clear_commands(deps)
    assert _settle_payoff(deps, LOAN) is True
    assert sorted(m["consent_id"] for m in purpose_ends(deps)) == sorted([underwriting["consent_id"], legacy])


def test_payoff_ends_earlier_replays_consents_and_survives_one_send_failure(mock_app, monkeypatch, caplog):
    # 예전 대출: 재생마다 사후 감시 동의를 따로 만들었다.
    deps = make_deps(mock_app)
    underwriting = approved_loan(deps, BAKERY)
    replay(deps)
    first, second = legacy_consent(deps), legacy_consent(deps)
    as_legacy_loan(deps, first, second)
    doc = loan(deps)
    doc.pop("repaid_at")
    deps.store.upsert(LOANS, doc)
    clear_commands(deps)
    send = deps.store.create_if_absent

    def flaky(container, document):
        if document["consent_id"] == first:
            raise RuntimeError("queue down")
        send(container, document)

    monkeypatch.setattr(deps.store, "create_if_absent", flaky)
    assert _settle_payoff(deps, LOAN) is True
    assert sorted(m["consent_id"] for m in purpose_ends(deps)) == sorted([underwriting["consent_id"], second])
    assert "상환 완료 목적 종료 명령 실패" in caplog.text
    assert first not in caplog.text and "queue down" not in caplog.text
    assert loan(deps)["repaid_at"] == NOW.isoformat()
    pending = deps.store.read("consents", first, first)["purpose_end_pending"]
    assert pending == {"purpose": "loan_repaid", "requested_by": "system:monitoring",
                       "delete_at": (NOW + timedelta(days=30)).isoformat()}
    monkeypatch.setattr(deps.store, "create_if_absent", send)
    later = replace(deps, clock=lambda: NOW + timedelta(days=1))
    sweep_raw_repairs(later)
    sweep_raw_repairs(later)
    assert len(purpose_ends(deps)) == 3
    assert purpose_ends(deps)[-1] == {**USD, "consent_id": first, "action": "purpose_end", **pending}
    assert not deps.store.read("consents", first, first).get("purpose_end_pending")


def test_payoff_requires_pending_checkpoint(mock_app, monkeypatch, caplog):
    outbox = Outbox()
    deps = make_deps(mock_app, events=outbox)
    cid = approved_loan(deps, BAKERY)["consent_id"]
    replay(deps)
    other = legacy_consent(deps)
    deps.store.upsert(LOANS, dict(loan(deps), monitoring_consent_ids=[other]))
    write = deps.store.replace

    def fail_checkpoint(container, doc, etag):
        if doc["id"] == cid and doc.get("purpose_end_pending"):
            raise TimeoutError("private store error")
        return write(container, doc, etag)

    with monkeypatch.context() as m:
        m.setattr(deps.store, "replace", fail_checkpoint)
        with pytest.raises(RuntimeError):
            pump(deps, outbox)
    assert loan(deps)["monitoring"]["status"] == "completed" and not loan(deps).get("repaid_at")
    assert [m["consent_id"] for m in purpose_ends(deps)] == [other]
    assert cid not in caplog.text and "private store error" not in caplog.text
    later = replace(deps, clock=lambda: NOW + timedelta(days=1))
    deps.store.upsert(LOANS, dict(loan(deps), updated_at=later.clock().isoformat()))
    handle_flow_update(later, outbox.bodies(TOPIC_FLOW)[-1])
    assert loan(deps)["repaid_at"] and cid in {m["consent_id"] for m in purpose_ends(deps)}
    assert {m["delete_at"] for m in purpose_ends(deps)} == {(NOW + timedelta(days=30)).isoformat()}


def test_redelivered_final_week_settles_payoff_once(mock_app):
    outbox = Outbox()
    deps = make_deps(mock_app, events=outbox)
    approved_loan(deps, BAKERY)
    replay(deps)
    pump(deps, outbox)
    assert loan(deps)["repaid_at"] and len(purpose_ends(deps)) == 1
    last = outbox.bodies(TOPIC_FLOW)[-1]
    handle_flow_update(deps, last)
    assert len(purpose_ends(deps)) == 1
    doc = loan(deps)  # 앞선 시도가 명령만 보내고 repaid_at 기록 전에 실패한 경우: 재전달이 다시 처리한다
    doc.pop("repaid_at")
    deps.store.upsert(LOANS, doc)
    handle_flow_update(deps, last)
    assert loan(deps)["repaid_at"] and len(purpose_ends(deps)) == 2


@pytest.mark.parametrize("fault", ["consents", "repaid_at"])
def test_final_week_redelivery_after_revocation_only_settles_pending_payoff(mock_app, monkeypatch, fault):
    outbox = Outbox()
    deps = make_deps(mock_app, events=outbox)
    cid = approved_loan(deps, BAKERY)["consent_id"]
    replay(deps)
    write = deps.store.replace

    def fail_checkpoint(container, doc, etag):
        if ((fault == "consents" and container == "consents" and doc.get("purpose_end_pending"))
                or (fault == "repaid_at" and container == LOANS and doc.get("repaid_at"))):
            raise TimeoutError()
        return write(container, doc, etag)

    with monkeypatch.context() as patch:
        patch.setattr(deps.store, "replace", fail_checkpoint)
        with pytest.raises(PayoffCheckpointFailed):
            pump(deps, outbox)
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "completed" and mon["payoff_pending"] == fault
    assert len(purpose_ends(deps)) == int(fault == "repaid_at")
    deps.store.upsert("consents", dict(deps.store.read("consents", cid, cid), status="revoked"))
    monkeypatch.setattr(deps.raw, "get_json", lambda *_: pytest.fail("read revoked data"))
    monkeypatch.setattr(deps.queue, "send", lambda *_: pytest.fail("sent for revoked consent"))
    monkeypatch.setattr(monitoring_module, "process_week", lambda *_: pytest.fail("week replayed"))
    previous, last = outbox.bodies(TOPIC_FLOW)[-2:]
    assert handle_flow_update(deps, previous) is None
    assert handle_flow_update(deps, json.dumps(dict(json.loads(last), replay_id="rp-stale"))) is None
    assert not loan(deps).get("repaid_at")
    assert handle_flow_update(deps, last) is None
    after = loan(deps)
    assert after["repaid_at"] and not after["monitoring"].get("payoff_pending")
    assert after["monitoring"]["status"] == "completed" and after["monitoring"]["weeks"] == mon["weeks"]
    assert handle_flow_update(deps, last) is None
    assert len(flows(outbox)) == WEEKS


@pytest.mark.parametrize("paused_week", [None, WEEKS - 1, WEEKS], ids=["inline", "inline-resume", "final-resume"])
@pytest.mark.parametrize("fault", ["consent", "checkpoint", "repaid_at"])
def test_payoff_checkpoint_redelivery_only_retries_settlement(mock_app, monkeypatch, caplog, paused_week, fault):
    deps = make_deps(mock_app)
    cid = approved_loan(deps, BAKERY)["consent_id"]
    payload = {**USD, "loan_id": LOAN}
    if paused_week is not None:
        rid = replay(deps)["replay_id"]
        doc = loan(deps)
        doc.pop("repaid_at")
        mon = doc["monitoring"]
        mon.update(status="awaiting_resume", paused_week=paused_week, processed_week=paused_week,
                   weeks=mon["weeks"][:paused_week])
        deps.store.upsert(LOANS, doc)
        payload.update(action="resume", replay_id=rid, paused_week=paused_week)
    clear_commands(deps)
    requested = NOW + timedelta(hours=2)
    deps = replace(deps, clock=lambda: requested)
    deadline = requested + timedelta(days=30)
    if fault == "repaid_at":
        deadline = requested + timedelta(days=3)
        consent = deps.store.read("consents", cid, cid)
        consent["purpose_end"] = {"purpose": "loan_repaid", "delete_at": deadline.isoformat(), "at": NOW.isoformat()}
        deps.store.upsert("consents", consent)
    body = json.dumps(payload)
    write = deps.store.replace

    def fail_checkpoint(container, doc, etag):
        if fault == "consent" and container == "consents" and doc.get("purpose_end_pending"):
            raise TimeoutError("private store error")
        if fault == "checkpoint" and container == LOANS and deps.store.read("consents", cid, cid).get("purpose_end_pending"):
            raise TimeoutError("private store error")
        if fault == "repaid_at" and container == LOANS and doc.get("repaid_at"):
            raise TimeoutError("private store error")
        return write(container, doc, etag)

    with monkeypatch.context() as patch:
        patch.setattr(deps.store, "replace", fail_checkpoint)
        with pytest.raises(RuntimeError):
            handle_replay(deps, body, command_id="original")
    failed = loan(deps)
    assert failed["monitoring"]["status"] == "completed" and not failed.get("repaid_at")
    assert len(purpose_ends(deps)) == int(fault == "repaid_at")
    assert cid not in caplog.text and LOAN not in caplog.text and "private store error" not in caplog.text
    later = replace(deps, clock=lambda: requested + timedelta(days=1))
    monkeypatch.setattr(monitoring_module, "process_week", lambda *_: pytest.fail("week replayed"))
    monkeypatch.setattr(deps.mock, "reissue_token", lambda *_: pytest.fail("replay restarted"))
    assert handle_replay(later, body, command_id="new-click") is None
    assert not loan(deps).get("repaid_at")
    if fault == "repaid_at":
        monkeypatch.setattr(deps.queue, "send", lambda *_: pytest.fail("purpose end sent again"))
    assert handle_replay(later, body, command_id="original") is None
    after = loan(deps)
    assert after["repaid_at"] and after["monitoring"]["replay_id"] == failed["monitoring"]["replay_id"]
    assert not after["monitoring"].get("payoff_pending")
    assert after["monitoring"]["weeks"] == failed["monitoring"]["weeks"]
    assert handle_replay(later, body, command_id="original") is None
    (sent,) = purpose_ends(deps)
    assert sent["delete_at"] == deadline.isoformat()


def test_payoff_repaid_at_redelivery_does_not_settle_replacement_replay(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    body = json.dumps({**USD, "loan_id": LOAN})
    write = deps.store.replace

    def fail_repaid(container, doc, etag):
        if container == LOANS and doc.get("repaid_at"):
            raise TimeoutError()
        return write(container, doc, etag)

    with monkeypatch.context() as patch:
        patch.setattr(deps.store, "replace", fail_repaid)
        with pytest.raises(RuntimeError):
            handle_replay(deps, body, command_id="original")
    read = deps.store.read

    def change_replay(container, item_id, partition_key):
        doc = read(container, item_id, partition_key)
        if container == LOANS and doc["monitoring"].get("start_command_id") == "original":
            replacement = deepcopy(doc)
            replacement["monitoring"].update(replay_id="rp-replacement", start_command_id="replacement")
            deps.store.upsert(LOANS, replacement)
        return doc

    monkeypatch.setattr(deps.store, "read", change_replay)
    monitoring_module.start_replay(deps, LOAN, command_id="original")
    assert loan(deps)["monitoring"]["replay_id"] == "rp-replacement"
    assert not loan(deps).get("repaid_at") and len(purpose_ends(deps)) == 1


@pytest.mark.parametrize("fault", ["read", "lost_completion_response"])
def test_payoff_checkpoint_retries_failure_after_completion(mock_app, monkeypatch, caplog, fault):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    body = json.dumps({**USD, "loan_id": LOAN})
    read = deps.store.read
    write = deps.store.replace

    def lose_response(container, doc, etag):
        saved = write(container, doc, etag)
        if saved and container == LOANS and doc["monitoring"]["status"] == "completed":
            raise TimeoutError("private loan write error")
        return saved

    def fail_read(container, item_id, partition_key):
        doc = read(container, item_id, partition_key)
        if container == LOANS and ((doc or {}).get("monitoring") or {}).get("status") == "completed":
            patch.setattr(deps.store, "read", read)
            raise TimeoutError("private loan read error")
        return doc

    with monkeypatch.context() as patch:
        if fault == "read":
            patch.setattr(deps.store, "read", fail_read)
        else:
            patch.setattr(deps.store, "replace", lose_response)
        with pytest.raises(PayoffCheckpointFailed):
            handle_replay(deps, body, command_id="original")
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "completed" and mon["payoff_pending"] == "consents"
    assert not purpose_ends(deps) and not loan(deps).get("repaid_at")
    assert "private loan" not in caplog.text and LOAN not in caplog.text
    monkeypatch.setattr(monitoring_module, "process_week", lambda *_: pytest.fail("week replayed"))
    assert handle_replay(deps, body, command_id="new-click") is None
    assert not loan(deps).get("repaid_at")
    assert handle_replay(deps, body, command_id="original") is None
    assert len(purpose_ends(deps)) == 1 and loan(deps)["repaid_at"]
    assert loan(deps)["monitoring"]["weeks"] == mon["weeks"]


def refuse_repaid_writes(monkeypatch, deps):
    """repaid_at 기록만 계속 etag 충돌로 만든다(update_doc이 Conflict를 낸다)."""
    replace_doc = deps.store.replace
    monkeypatch.setattr(deps.store, "replace", lambda c, doc, etag: False if doc.get("repaid_at") else replace_doc(c, doc, etag))


def test_inline_payoff_conflict_keeps_replay_completed(mock_app, monkeypatch, caplog):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    body = json.dumps({**USD, "loan_id": LOAN})
    with monkeypatch.context() as patch:
        refuse_repaid_writes(patch, deps)
        with pytest.raises(PayoffCheckpointFailed):
            handle_replay(deps, body, command_id="original")
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["processed_week"], mon["error"]) == ("completed", WEEKS, None)
    assert mon["payoff_pending"] == "repaid_at"
    assert not loan(deps).get("repaid_at") and len(purpose_ends(deps)) == 1
    assert LOAN not in caplog.text and mon["replay_id"] not in caplog.text
    monkeypatch.setattr(deps.mock, "reissue_token", lambda *_: pytest.fail("replay restarted"))
    assert handle_replay(deps, body, command_id="new-click") is None
    assert not loan(deps).get("repaid_at")
    assert handle_replay(deps, body, command_id="original") is None
    assert loan(deps)["repaid_at"] and not loan(deps)["monitoring"].get("payoff_pending")
    assert loan(deps)["monitoring"]["replay_id"] == mon["replay_id"] and len(purpose_ends(deps)) == 1


def test_resume_to_completion_survives_payoff_conflict(mock_app, monkeypatch, caplog):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    rid = replay(deps)["replay_id"]
    doc = loan(deps)  # 마지막 주차에서 멈췄다가 재개를 기다리는 상환 완료 대출
    doc.pop("repaid_at")
    doc["monitoring"].update(status="awaiting_resume", paused_week=WEEKS)
    deps.store.upsert(LOANS, doc)
    clear_commands(deps)
    body = json.dumps({**USD, "loan_id": LOAN, "action": "resume", "replay_id": rid})
    with monkeypatch.context() as patch:
        refuse_repaid_writes(patch, deps)
        with pytest.raises(PayoffCheckpointFailed):
            handle_replay(deps, body, command_id="original")
    assert loan(deps)["monitoring"]["status"] == "completed" and len(purpose_ends(deps)) == 1
    assert loan(deps)["monitoring"]["payoff_pending"] == "repaid_at"
    assert LOAN not in caplog.text and rid not in caplog.text
    assert replay(deps) is None
    assert handle_replay(deps, body, command_id="new-click") is None
    assert not loan(deps).get("repaid_at")
    assert handle_replay(deps, body, command_id="original") is None
    assert loan(deps)["repaid_at"] and not loan(deps)["monitoring"].get("payoff_pending")
    assert replay(deps, action="resume", replay_id=rid) is None  # 큐 재시도는 accept에서 걸러진다
    assert len(purpose_ends(deps)) == 1


def test_repaid_loan_rejects_new_replay(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    first = replay(deps)["replay_id"]
    before = loan(deps)
    consents = [i for c, i in deps.store.docs if c == "consents"]
    assert before["repaid_at"]
    assert replay(deps) is None
    after = loan(deps)
    assert after["monitoring"]["replay_id"] == first and "monitoring_consent_ids" not in after
    assert [i for c, i in deps.store.docs if c == "consents"] == consents


def test_new_replay_rebuilds_the_ledger(mock_app):
    # 다 갚은 대출은 다시 재생할 수 없다(test_repaid_loan_rejects_new_replay). 8주차 고객 응답 대기로 멈추는 대출을 멈춘 뒤 다시 재생한다.
    deps = make_deps(mock_app)
    approved_loan(deps)
    first = replay(deps)["replay_id"]
    settle_holds(deps)
    assert replay(deps, action="stop", replay_id=first)["status"] == "stopped"
    second = replay(deps)["replay_id"]
    assert second != first
    doc = loan(deps)
    schedule = doc["repayment"]["schedule"]
    assert len(schedule) == 6 and [s["status"] for s in schedule] == ["paid"] + ["scheduled"] * 5
    assert [c["by"] for c in contacts(deps, second)].count("reminder") == 1  # 이전 재생의 안내 기록을 물려받지 않는다
    assert doc["monitoring"]["consent_id"] == doc["underwriting_consent_id"]
    assert not doc.get("repaid_at")


def test_reminder_is_not_resent_when_a_week_is_retried(mock_app):
    # 연락 기록을 쓴 뒤 대출 문서를 쓰기 전에 실패하면 같은 주차가 다시 온다. 안내를 두 번 보내지 않는다.
    deps = make_deps(mock_app, events=Outbox())
    approved_loan(deps)
    replay_id = replay(deps)["replay_id"]
    for week in (1, 2, 3, 4):
        process_week(deps, LOAN, replay_id, week)
    doc = loan(deps)
    doc["monitoring"]["processed_week"] = 3
    doc["monitoring"]["weeks"].pop()
    doc["repayment"]["schedule"][0].update(reminded_on=None, reminder_status=None)
    deps.store.upsert(LOANS, doc)
    assert process_week(deps, LOAN, replay_id, 4)["repayment"]["reminders"] == [1]
    assert [c["ref"] for c in contacts(deps, replay_id)] == [f"{replay_id}-i1"]
    assert loan(deps)["repayment"]["schedule"][0]["reminded_on"] == "2026-11-29"


def test_reminder_uses_simulated_10am(mock_app):
    # 자동 안내는 시뮬레이션 날짜 10:00 KST에 보낸 것으로 본다. 밤에 재생해도 시간대 규칙에 걸리지 않는다.
    deps = make_deps(mock_app)
    deps = replace(deps, clock=lambda: NOW.replace(hour=23))
    approved_loan(deps)
    replay_id = replay(deps)["replay_id"]
    first = contacts(deps, replay_id)[0]
    assert (first["by"], first["status"], first["reason"]) == ("reminder", "sent", None)
    assert first["at"] == datetime(2026, 11, 29, 10, 0, tzinfo=KST).isoformat()
    assert loan(deps)["repayment"]["schedule"][0]["reminder_status"] == "sent"


def test_unknown_loan_and_bad_messages(mock_app):
    deps = make_deps(mock_app)
    assert handle_replay(deps, json.dumps({"loan_id": "nope-1"})) is None
    assert handle_replay(deps, "not json") is None
    assert handle_repayment_updated(deps, json.dumps({"type": "repayment.updated", "loan_id": LOAN, "case_id": "x"})) is None
    assert handle_repayment_updated(deps, json.dumps({"type": "alert.raised", "loan_id": LOAN, "alert_id": "x"})) is None
    assert process_week(deps, LOAN, "rp-x", 1) is None


def test_replay_does_not_schedule_another_consent_lifecycle(mock_app):
    deps = make_deps(mock_app)
    underwriting = approved_loan(deps)
    uw = underwriting["consent_id"]
    before = deps.store.read("consents", uw, uw)["lifecycle"]
    replay(deps)
    scheduled = [i for (c, i), d in deps.store.docs.items() if c == "consents" and d.get("lifecycle")]
    assert scheduled == [uw] and deps.store.read("consents", uw, uw)["lifecycle"] == before


def test_replay_refused_after_underwriting_consent_ended(mock_app):
    deps = make_deps(mock_app)
    underwriting = approved_loan(deps)
    doc = deps.store.read("consents", underwriting["consent_id"], underwriting["consent_id"])
    deps.store.upsert("consents", {**doc, "status": "expired"})
    assert replay(deps) is None
    assert loan(deps)["monitoring"] is None
    assert not deps.queue.sent and not commands(deps)


def paused_inline(mock_app):
    deps = missing_first_due(make_deps(mock_app, agents=ScriptedAgents()))
    approved_loan(deps)
    started = replay(deps)
    assert loan(deps)["monitoring"]["flow_start"] == AS_OF.isoformat()  # 상환일은 흐름 시작일(=심사 기준일) 기준
    return deps, started["replay_id"]


def test_inline_replay_pauses_on_restructure_request_and_resumes(mock_app):
    deps, replay_id = paused_inline(mock_app)
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "paused" and mon["paused_week"] == mon["processed_week"] == 5
    assert mon["pause_case_id"] == f"rc-{replay_id}-i1" and len(mon["weeks"]) == 5
    assert mon["holds"] == ["collections_proposal"]
    assert replay(deps) is None  # 멈춘 재생을 새 재생이 덮지 않는다
    assert replay(deps, action="resume", replay_id=replay_id) is None  # 결정 전에는 재개할 수 없다
    assert process_week(deps, LOAN, replay_id, 6) is None  # 멈춘 동안 들어온 주차 메시지는 무시
    assert decide_collections(deps, mon["pause_case_id"], include_hardship=True) is True
    assert replay(deps, action="resume", replay_id=replay_id) is None  # 재조정 결정 전에도 재개할 수 없다
    assert decide_restructure(deps, mon["pause_case_id"], "decline") is True
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"
    assert replay(deps, action="resume", replay_id="rp-other") is None
    resumed = replay(deps, action="resume", replay_id=replay_id)
    assert resumed["from_week"] == 6 and resumed["replay_id"] == replay_id
    pauses = resume_until_done(deps, replay_id)
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "completed" and mon["processed_week"] == WEEKS and len(mon["weeks"]) == WEEKS
    assert mon["resumed_at"] == [NOW.isoformat()] * (1 + pauses) and mon["started_at"] == NOW.isoformat()
    assert [w["week"] for w in mon["weeks"]] == list(range(1, WEEKS + 1))
    assert replay(deps, action="resume", replay_id=replay_id) is None  # 두 번째 재개는 무시


def test_stop_ends_paused_replay_and_allows_a_new_one(mock_app):
    deps, replay_id = paused_inline(mock_app)
    assert replay(deps, action="stop", replay_id=replay_id) is None  # 결정 전에는 끝낼 수 없다
    settle_holds(deps)
    assert replay(deps, action="stop", replay_id=replay_id) == {"loan_id": LOAN, "replay_id": replay_id, "status": "stopped"}
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "stopped" and mon["stopped_at"] == NOW.isoformat() and mon["processed_week"] == 5
    assert replay(deps, action="resume", replay_id=replay_id) is None
    assert replay(deps)["replay_id"] != replay_id  # 종료한 뒤에는 새 재생을 시작할 수 있다


@pytest.mark.parametrize("ended", ["expired", "revoked"])
def test_resume_after_underwriting_consent_ended_stops_with_reason(mock_app, ended):
    # 재조정을 기다리는 사이 심사 동의가 끝나면 원천 프로필이 지워져 남은 주차를 처리할 수 없다.
    # Service Bus 모드에서 재개를 받아 주면 주차 메시지가 계속 실패해 '재생 중'에 멈추므로 재개 전에 끝낸다.
    deps, replay_id = paused_inline(mock_app)
    settle_holds(deps)
    cid = loan(deps)["underwriting_consent_id"]
    consent = deps.store.read("consents", cid, cid)
    consent["status"] = ended
    deps.store.upsert("consents", consent)
    week = loan(deps)["monitoring"]["processed_week"]
    assert replay(deps, action="resume", replay_id=replay_id) is None
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["stopped_at"], mon["processed_week"]) == ("stopped", NOW.isoformat(), week)
    assert "심사 동의가 끝나" in mon["error"]
    assert replay(deps) is None  # 새 재생도 같은 이유로 시작하지 않는다


@pytest.mark.parametrize("ended", ["expired", "revoked"])
def test_resume_after_monitoring_consent_ended_stops_with_reason(mock_app, ended):
    # 예전 대출: 사후 동의가 끝나면 flow.json이 지워져 남은 주차를 읽을 수 없다. 재개 전에 이유를 남기고 끝낸다.
    deps, replay_id = paused_inline(mock_app)
    settle_holds(deps)
    as_legacy_loan(deps, legacy_consent(deps, status=ended))
    assert replay(deps, action="resume", replay_id=replay_id) is None
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["stopped_at"]) == ("stopped", NOW.isoformat())
    assert "사후 동의가 끝나" in mon["error"]


def test_decision_landing_between_pause_check_and_pause_write_still_awaits_resume(mock_app):
    # 주차 처리가 '대기 중' 요청을 읽은 직후 심사역 결정이 도착하면, 결정 쪽은 아직 '재생 중'인 대출을 보고
    # 재개 대기로 올리지 않는다. 뒤이어 멈춤을 쓰면 결정이 끝났는데도 '멈춤'에 영영 남는다.
    deps, replay_id = paused_inline(mock_app)
    doc = loan(deps)
    case_id = doc["monitoring"]["pause_case_id"]
    assert decide_collections(deps, case_id, include_hardship=True) is True  # 재조정 상담이 들어 있어 재조정 요청이 대기 중이다
    doc = loan(deps)
    doc["monitoring"].update(status="replaying", paused_week=None, pause_case_id=None, holds=[])
    deps.store.upsert(LOANS, doc)
    read = deps.store.read

    def racing_read(container, item_id, partition_key):
        got = read(container, item_id, partition_key)
        if container == ALERTS and item_id == case_id and deps.store.read is racing_read:
            deps.store.read = read
            assert decide_restructure(deps, case_id) is True
        return got

    deps.store.read = racing_read
    week = doc["monitoring"]["processed_week"]
    assert monitoring_module._after_week(deps, LOAN, replay_id, week, case_id) == "paused"
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["pause_case_id"], mon["holds"]) == ("awaiting_resume", case_id, [])
    assert replay(deps, action="resume", replay_id=replay_id)["from_week"] == week + 1


def test_restructure_decision_for_other_alert_does_not_unpause(mock_app):
    deps, _ = paused_inline(mock_app)
    case_id = cases(deps)[0]["id"]
    other = {k: v for k, v in deepcopy(cases(deps)[0]).items() if k != "_etag"} | {"id": "rc-elsewhere"}
    deps.store.upsert(ALERTS, other)  # 아직 제안이 대기 중인 다른 추심 건
    doc = loan(deps)
    doc["monitoring"]["pause_case_id"] = "rc-elsewhere"
    deps.store.upsert(LOANS, doc)
    assert decide_collections(deps, case_id, include_hardship=True) is True
    assert decide_restructure(deps, case_id) is True
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "paused" and mon["holds"][0] == "collections_proposal"


def test_refresh_hold_with_missing_pause_case_still_sees_loan_holds(mock_app):
    deps, _ = paused_inline(mock_app)
    doc = loan(deps)
    doc["monitoring"]["pause_case_id"] = "rc-missing"
    doc["repayment"]["offer"] = {"status": "open"}
    deps.store.upsert(LOANS, doc)
    monitoring_common._refresh_hold(deps, LOAN)
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["holds"]) == ("awaiting_customer", ["customer_response"])


def fail_once(monkeypatch, module, name):
    real, calls = getattr(module, name), []

    def flaky(*a, **k):
        if not calls:
            calls.append(1)
            raise RuntimeError("Cosmos 503")
        return real(*a, **k)

    monkeypatch.setattr(module, name, flaky)


@pytest.mark.parametrize("name", ["_append_contact", "_refresh_hold"])
def test_redelivered_collections_decision_repairs_state_after_failure(mock_app, monkeypatch, name):
    deps, replay_id, case = missed_without_agents(mock_app)
    fail_once(monkeypatch, monitoring_collections, name)
    with pytest.raises(RuntimeError):
        decide_collections(deps, case["case_id"])
    assert deps.store.read(ALERTS, case["case_id"], LOAN)["proposal"]["status"] == "approved"
    assert loan(deps)["monitoring"]["status"] == "paused"
    assert decide_collections(deps, case["case_id"]) is False  # 큐 재전달: 다시 결정하지 않고 상태만 고친다
    assert decide_collections(deps, case["case_id"]) is False
    (sent,) = officer_contacts(deps, replay_id)
    assert sent["text"] == case["proposal"]["text"]
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["holds"]) == ("awaiting_resume", [])


def test_contact_write_conflicts_raise_so_redelivery_repairs(mock_app, monkeypatch):
    deps, replay_id, case = missed_without_agents(mock_app)
    real = deps.store.replace_batch
    monkeypatch.setattr(deps.store, "replace_batch", lambda *args: False)
    with pytest.raises(RuntimeError):
        decide_collections(deps, case["case_id"])
    monkeypatch.setattr(deps.store, "replace_batch", real)
    assert officer_contacts(deps, replay_id) == []
    assert decide_collections(deps, case["case_id"]) is False
    assert len(officer_contacts(deps, replay_id)) == 1
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


def test_payoff_wins_between_validation_and_contact_commit(mock_app, monkeypatch):
    deps, rid, case = missed_without_agents(mock_app)
    store = deps.store
    races = []

    def pay_before_contact(docs):
        if races or not any(d["id"] == f"contacts-{rid}" for d in docs):
            return
        races.append(True)
        monitoring_collections._adjust_case(deps, LOAN, case["id"], 0)
        doc = loan(deps)
        doc["repayment"]["schedule"][0].update(status="paid", balance_cents=0)
        store.upsert(LOANS, doc)

    replace_one, replace_batch = store.replace, store.replace_batch

    def single(c, d, tag):
        pay_before_contact([d])
        return replace_one(c, d, tag)

    def batch(c, pk, docs):
        pay_before_contact(docs)
        return replace_batch(c, pk, docs)

    monkeypatch.setattr(store, "replace", single)
    monkeypatch.setattr(store, "replace_batch", batch)
    assert decide_collections(deps, case["id"])
    assert races and not officer_contacts(deps, rid)
    assert not decide_collections(deps, case["id"]) and not officer_contacts(deps, rid)


def test_reminder_retry_preserves_concurrent_officer_contact(mock_app, monkeypatch):
    deps = make_deps(mock_app, events=Outbox())
    approved_loan(deps)
    rid = replay(deps)["replay_id"]
    for week in range(1, 4):
        process_week(deps, LOAN, rid, week)
    real = repayment_week.remind
    officer = {"ref": "rc-earlier", "by": "officer", "on": "2026-11-28", "status": "sent"}

    def interleaved(*args, **kwargs):
        monkeypatch.setattr(repayment_week, "remind", real)
        history = monitoring_collections._contacts_doc(deps, LOAN, rid)
        history["contacts"].append(officer)
        deps.store.upsert(ALERTS, history)
        return real(*args, **kwargs)

    monkeypatch.setattr(repayment_week, "remind", interleaved)
    with pytest.raises(RuntimeError, match="연락 기록 충돌"):
        process_week(deps, LOAN, rid, 4)
    process_week(deps, LOAN, rid, 4)
    assert officer_contacts(deps, rid) == [officer]
    assert len(contacts(deps, rid)) == 2


def test_delivery_wins_before_payoff_cas_and_preserves_delivery_receipt(mock_app, monkeypatch):
    deps, rid, case = missed_without_agents(mock_app)
    fail_once(monkeypatch, monitoring_collections, "_append_contact")
    with pytest.raises(RuntimeError, match="503"):
        decide_collections(deps, case["id"])
    store = deps.store
    replace_one = store.replace

    def deliver_before_invalidation(container, doc, etag):
        if doc["id"] == case["id"] and doc.get("balance_cents") == 0:
            monkeypatch.setattr(store, "replace", replace_one)
            assert not decide_collections(deps, case["id"])
        return replace_one(container, doc, etag)

    monkeypatch.setattr(store, "replace", deliver_before_invalidation)
    assert not monitoring_collections._adjust_case(deps, LOAN, case["id"], 0)
    contact, = officer_contacts(deps, rid)
    stored = store.read(ALERTS, case["id"], LOAN)
    assert stored["balance_cents"] == 0 and stored["proposal"]["contact"] == contact
    assert not decide_collections(deps, case["id"]) and officer_contacts(deps, rid) == [contact]


@pytest.mark.parametrize("recover", [False, True])
def test_approval_counts_contacts_through_processed_end_of_origin_week(mock_app, monkeypatch, recover):
    deps, rid, case = missed_without_agents(mock_app)
    if recover:
        fail_once(monkeypatch, monitoring_collections, "_append_contact")
        with pytest.raises(RuntimeError, match="503"):
            decide_collections(deps, case["id"])
    log = deps.store.read(ALERTS, f"contacts-{rid}", LOAN)
    log["contacts"].extend({"on": "2026-12-05", "status": "sent", "by": "reminder", "ref": str(i)}
                           for i in range(7))
    deps.store.upsert(ALERTS, log)
    decide_collections(deps, case["id"])
    sent, = officer_contacts(deps, rid)
    assert (sent["on"], sent["status"], sent["reason"]) == ("2026-12-06", "deferred", "weekly_limit")


def test_undelivered_approval_rechecks_contact_limit_on_retry(mock_app, monkeypatch):
    deps, rid, case = missed_without_agents(mock_app)
    fail_once(monkeypatch, monitoring_collections, "_append_contact")
    with pytest.raises(RuntimeError, match="503"):
        decide_collections(deps, case["id"])
    history = deps.store.read(ALERTS, f"contacts-{rid}", LOAN)
    history["contacts"].extend({"on": str(FIRST_DUE), "status": "sent", "by": "reminder", "ref": str(i)}
                               for i in range(7))
    deps.store.upsert(ALERTS, history)
    assert not decide_collections(deps, case["id"])
    contact, = officer_contacts(deps, rid)
    assert (contact["status"], contact["reason"]) == ("deferred", "weekly_limit")
    assert deps.store.read(ALERTS, case["id"], LOAN)["proposal"]["contact"] == contact


def test_undelivered_approval_uses_current_replay_day_if_replay_advanced(mock_app, monkeypatch):
    deps, rid, case = missed_without_agents(mock_app)
    fail_once(monkeypatch, monitoring_collections, "_append_contact")
    with pytest.raises(RuntimeError, match="503"):
        decide_collections(deps, case["id"])
    doc = loan(deps)
    doc["monitoring"]["processed_week"] += 1
    deps.store.upsert(LOANS, doc)
    history = deps.store.read(ALERTS, f"contacts-{rid}", LOAN)
    history["contacts"].extend({"on": "2026-12-10", "status": "sent", "by": "reminder", "ref": str(i)}
                               for i in range(7))
    deps.store.upsert(ALERTS, history)
    assert not decide_collections(deps, case["id"])
    contact, = officer_contacts(deps, rid)
    assert (contact["status"], contact["reason"], contact["on"]) == ("deferred", "weekly_limit", "2026-12-13")
    assert deps.store.read(ALERTS, case["id"], LOAN)["installment"]["due_on"] == str(FIRST_DUE)


@pytest.mark.parametrize("balance", [0, 17])
@pytest.mark.parametrize("delivered", [False, True])
def test_recovery_after_payment_preserves_only_already_delivered_contact(mock_app, monkeypatch, balance, delivered):
    deps, rid, case = missed_without_agents(mock_app)
    if delivered:
        assert decide_collections(deps, case["id"])
    else:
        fail_once(monkeypatch, monitoring_collections, "_append_contact")
        with pytest.raises(RuntimeError, match="503"):
            decide_collections(deps, case["id"])
    history = officer_contacts(deps, rid)
    doc = loan(deps)
    doc["repayment"]["schedule"][0].update(status="partial" if balance else "paid", balance_cents=balance)
    deps.store.upsert(LOANS, doc)
    assert not decide_collections(deps, case["id"])
    assert officer_contacts(deps, rid) == history
    proposal = deps.store.read(ALERTS, case["id"], LOAN)["proposal"]
    if not delivered:
        assert not proposal.get("contact") and proposal["status"] == "approved"


def test_redelivered_restructure_decision_repairs_hold(mock_app, monkeypatch):
    deps, _ = paused_inline(mock_app)
    case_id = loan(deps)["monitoring"]["pause_case_id"]
    assert decide_collections(deps, case_id, include_hardship=True) is True
    fail_once(monkeypatch, monitoring_collections, "_refresh_hold")
    with pytest.raises(RuntimeError):
        decide_restructure(deps, case_id)
    assert loan(deps)["monitoring"]["status"] == "paused"
    assert decide_restructure(deps, case_id) is False
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["holds"]) == ("awaiting_resume", [])


def test_restructure_decision_keeps_concurrent_alert_update(mock_app, monkeypatch):
    deps, _ = paused_inline(mock_app)
    case_id = loan(deps)["monitoring"]["pause_case_id"]
    assert decide_collections(deps, case_id, include_hardship=True) is True
    real_read, raced = deps.store.read, []

    def racing_read(container, item_id, partition_key):
        doc = real_read(container, item_id, partition_key)
        if item_id == case_id and not raced:
            raced.append(1)  # 읽은 직후 다른 처리가 같은 문서를 고친다
            concurrent = real_read(container, item_id, partition_key)
            concurrent["event_error"] = "동시 수정"
            deps.store.upsert(container, concurrent)
        return doc

    monkeypatch.setattr(deps.store, "read", racing_read)
    assert decide_restructure(deps, case_id) is True
    doc = real_read(ALERTS, case_id, LOAN)
    assert doc["event_error"] == "동시 수정" and doc["restructure"]["status"] == "approved"
    assert doc["status"] == "restructure_approved"


def test_retried_week_reuses_stored_alert_without_reinvestigating(mock_app, monkeypatch):
    agents = HighAgents()
    deps = make_deps(mock_app, events=Outbox(), agents=agents)
    approved_loan(deps)
    replay_id = replay(deps)["replay_id"]
    real, failed = monitoring_module._repayment_week, []

    def flaky(*args):
        entry = args[-1]
        if entry["alert_id"] and not failed:
            failed.append(entry["week"])  # 경보를 쓴 뒤 대출 문서를 쓰기 전에 실패한다
            raise RuntimeError("Cosmos 503")
        return real(*args)

    monkeypatch.setattr(monitoring_module, "_repayment_week", flaky)
    for week in range(1, WEEKS + 1):
        try:
            process_week(deps, LOAN, replay_id, week)
        except RuntimeError:
            break
    (week,) = failed
    alert_id = f"ew-{replay_id}-w{week:02d}"
    doc = deps.store.read(ALERTS, alert_id, LOAN)
    doc.update(status="acknowledged", collections={"case_id": "rc-x"})
    deps.store.upsert(ALERTS, doc)
    investigations = agents.calls.count(EW_AGENT)
    entry = process_week(deps, LOAN, replay_id, week)
    assert agents.calls.count(EW_AGENT) == investigations
    assert entry["alert_id"] == alert_id and entry["investigation"]["decision"] == "alert"
    stored = deps.store.read(ALERTS, alert_id, LOAN)
    assert (stored["status"], stored["collections"], stored["created_at"]) == ("acknowledged", {"case_id": "rc-x"}, doc["created_at"])
    assert loan(deps)["monitoring"]["alert_ids"].count(alert_id) == 1


def missed_without_agents(mock_app, **fields):
    deps = missing_first_due(make_deps(mock_app))
    if fields:
        deps = replace(deps, **fields)
    approved_loan(deps)
    replay_id = replay(deps)["replay_id"]
    return deps, replay_id, cases(deps)[0]


@pytest.mark.parametrize("producer", [EW_AGENT, COLLECTIONS_AGENT])
@pytest.mark.parametrize("confirmed", [False, True])
def test_monitoring_withdrawal_during_remote_call(mock_app, producer, confirmed, caplog):
    from agents.runtime import AgentError
    from journey.consent import IncompleteDeletion, delete_consent_data, send_consent_notice
    from tests.orchestrator.test_consent_lifecycle import FoundryRunner, MemoryRaw as DeletableRaw, end

    deps = missing_first_due(replace(make_deps(mock_app), raw=DeletableRaw()))
    approved_loan(deps)

    class Withdrawing(FoundryRunner):
        def run(self, spec, text, handlers, *, register):
            if spec.name != producer:
                return ScriptedAgents().run(spec, text, handlers, register=register)
            register("conv_partial", ["known_partial"])  # Targets are recorded before the remote call.
            cid = loan(deps)["monitoring"]["consent_id"]
            with pytest.raises(IncompleteDeletion):
                delete_consent_data(worker, end(cid))
            with pytest.raises(LookupError):
                send_consent_notice(worker, {"consent_id": cid, "kind": "deletion"})
            if not confirmed:
                raise AgentError("synthetic-private-error", "conv_partial", ("known_partial",))
            return ScriptedAgents().run(spec, text, handlers)

    worker = replace(deps, agents=Withdrawing())
    replay(worker)
    assert loan(deps)["monitoring"]["status"] == "stopped"
    cid = loan(deps)["monitoring"]["consent_id"]
    proof = deps.store.read("deletion_proofs", cid, cid)
    # The targets were registered before the remote call and the attempt released its fence on either outcome.
    assert proof["complete"] is True and proof["event_published"] is False
    assert {"conv_partial", "known_partial"} <= {i["target"] for i in proof["items"] if i["verified"]}
    assert send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})["kind"] == "deletion"
    assert "synthetic-private-error" not in caplog.text


@pytest.mark.parametrize("producer", [EW_AGENT, COLLECTIONS_AGENT])
@pytest.mark.parametrize("timing", ["during", "before", "replacement", "conflict"])
def test_service_bus_withdrawal_stops_only_matching_delivery(mock_app, monkeypatch, producer, timing):
    from agents.runtime import AgentError
    from journey.activities import Conflict
    from journey.consent import IncompleteDeletion, delete_consent_data
    from tests.orchestrator.test_consent_lifecycle import FoundryRunner, MemoryRaw as DeletableRaw, end

    outbox = Outbox()
    deps = missing_first_due(replace(make_deps(mock_app, events=outbox), raw=DeletableRaw()))
    approved_loan(deps)
    replay_id = replay(deps)["replay_id"]
    cid = loan(deps)["monitoring"]["consent_id"]
    if producer == COLLECTIONS_AGENT:
        pump(deps, outbox, topics=(TOPIC_FLOW,))
    topic, deliver = ((TOPIC_FLOW, handle_flow_update) if producer == EW_AGENT
                      else (TOPIC_REPAYMENT, handle_repayment_updated))
    calls = []

    class Withdrawing(FoundryRunner):
        def run(self, spec, text, handlers, *, register):
            assert spec.name == producer
            register("conv_partial", [])
            calls.append(spec.name)
            with pytest.raises(IncompleteDeletion):
                delete_consent_data(worker, end(cid))
            raise AgentError("synthetic-private-error", "conv_partial")

    worker = replace(deps, agents=Withdrawing())
    def forbid_raw(*args):
        pytest.fail("A terminal/stale delivery must not access deleted raw data")

    replace_doc = deps.store.replace
    def race(container, doc, etag):
        if container == LOANS and doc["monitoring"].get("status") == "stopped":
            if timing == "conflict":
                return False
            if timing == "replacement":
                newer = loan(deps)
                newer["monitoring"].update(replay_id="replacement", consent_id="fresh-grant")
                deps.store.upsert(LOANS, newer)
                return False
        return replace_doc(container, doc, etag)

    if timing == "before":
        delete_consent_data(deps, end(cid))
        monkeypatch.setattr(deps.raw, "get_json", forbid_raw)
    monkeypatch.setattr(deps.store, "replace", race)
    conflicts = 0
    for _ in range(WEEKS):
        body = outbox.bodies(topic)[-1]
        published = len(flows(outbox))
        if timing == "conflict":
            try:
                result = deliver(worker, body)
            except Conflict:
                conflicts += 1
                assert calls and loan(deps)["monitoring"]["status"] == "replaying"
                monkeypatch.setattr(deps.store, "replace", replace_doc)
                monkeypatch.setattr(deps.raw, "get_json", forbid_raw)
                result = deliver(worker, body)
        else:
            result = deliver(worker, body)
        if calls or timing == "before":
            break
    assert result is None and len(flows(outbox)) == published
    monkeypatch.setattr(deps.raw, "get_json", forbid_raw)
    assert deliver(worker, body) is None and len(flows(outbox)) == published
    mon = loan(deps)["monitoring"]
    assert calls == ([] if timing == "before" else [producer])
    assert conflicts == int(timing == "conflict")
    if timing == "replacement":
        assert (mon["replay_id"], mon["status"]) == ("replacement", "replaying")
    else:
        assert (mon["replay_id"], mon["status"], mon["error"]) == (replay_id, "stopped", "monitoring_consent_ended")


@pytest.mark.parametrize("change", ["underwriting", "monitoring", "replacement", "read_failure", "missing"])
def test_next_week_checks_fresh_replay_and_both_grants_after_agentless_work(mock_app, monkeypatch, change):
    from journey.consent import delete_consent_data
    from tests.orchestrator.test_consent_lifecycle import MemoryRaw as DeletableRaw, end

    outbox = Outbox()
    deps = replace(make_deps(mock_app, events=outbox), raw=DeletableRaw())
    approved_loan(deps)
    replay(deps)
    if change == "monitoring":  # 사후 감시 동의가 따로 있던 예전 대출
        as_legacy_loan(deps, legacy_consent(deps))
    body, = outbox.bodies(TOPIC_FLOW)
    after_week = monitoring_module._after_week
    def interleave(*args):
        decision = after_week(*args)
        assert decision == "next"
        current = loan(deps)
        mon = current["monitoring"]
        assert mon["processed_week"] == 1
        if change == "replacement":
            mon.update(replay_id="replacement", processed_week=0)
            deps.store.upsert(LOANS, current)
        elif change in ("read_failure", "missing"):
            read = deps.store.read
            def fail(container, key, partition):
                if container == "consents":
                    if change == "missing":
                        return None
                    raise TimeoutError("synthetic checkpoint outage")
                return read(container, key, partition)
            monkeypatch.setattr(deps.store, "read", fail)
        else:
            cid = current["underwriting_consent_id"] if change == "underwriting" else mon["consent_id"]
            delete_consent_data(deps, end(cid))
        return decision
    monkeypatch.setattr(monitoring_module, "_after_week", interleave)
    if change in ("read_failure", "missing"):
        with pytest.raises(TimeoutError if change == "read_failure" else RuntimeError):
            handle_flow_update(deps, body)
    else:
        handle_flow_update(deps, body)
    assert outbox.bodies(TOPIC_FLOW) == [body]
    assert loan(deps)["monitoring"]["status"] == ("stopped" if change in ("underwriting", "monitoring") else "replaying")


@pytest.mark.parametrize("status", ["failed", "completed"])
@pytest.mark.parametrize("race", [False, True])
def test_withdrawal_cannot_overwrite_terminal_repayment_delivery(mock_app, monkeypatch, status, race):
    from journey.consent import delete_consent_data
    from tests.orchestrator.test_consent_lifecycle import MemoryRaw as DeletableRaw, end

    outbox = Outbox()
    deps = missing_first_due(replace(make_deps(mock_app, events=outbox), raw=DeletableRaw()))
    approved_loan(deps)
    replay(deps)
    pump(deps, outbox, topics=(TOPIC_FLOW,))
    body, = outbox.bodies(TOPIC_REPAYMENT)
    delete_consent_data(deps, end(loan(deps)["monitoring"]["consent_id"]))
    def terminal():
        current = loan(deps)
        current["monitoring"].update(status=status, error="original_result")
        deps.store.upsert(LOANS, current)
    if race:
        replace_doc = deps.store.replace
        def raced(container, doc, etag):
            if container == LOANS:
                monkeypatch.setattr(deps.store, "replace", replace_doc)
                terminal()
            return replace_doc(container, doc, etag)
        monkeypatch.setattr(deps.store, "replace", raced)
    else:
        terminal()
    monkeypatch.setattr(deps.raw, "get_json", lambda *_: pytest.fail("Read deleted raw data"))
    before = len(outbox.sent)
    for _ in range(2):
        assert handle_repayment_updated(deps, body) is None
        mon = loan(deps)["monitoring"]
        assert (mon["status"], mon["error"]) == (status, "original_result")
    assert len(outbox.sent) == before


def test_collections_crash_and_redelivery_certifies_registered_first_attempt(mock_app, monkeypatch):
    from journey.activities import Conflict
    from journey.consent import delete_consent_data
    from tests.orchestrator.test_consent_lifecycle import FoundryRunner, MemoryRaw as DeletableRaw, end

    deps, _, case = missed_without_agents(mock_app, raw=DeletableRaw())
    # Deliver the case as it stood before a proposal was saved.
    deps.store.upsert(ALERTS, dict(case, collections=None, status="open"))
    cid = loan(deps)["monitoring"]["consent_id"]
    calls = []

    class LostWorker(BaseException):
        pass

    class Interrupted(FoundryRunner):
        def run(self, *args, register):
            calls.append(True)
            if len(calls) == 1:
                register("conv_lost", [])
                raise LostWorker
            return ScriptedAgents().run(*args, register=register)

    worker = replace(deps, agents=Interrupted())
    def deliver():
        return monitoring_module.run_collections(worker, LOAN, case["id"])

    with monkeypatch.context() as m:
        m.setattr(deps.store, "replace", lambda *args: False)
        with pytest.raises(Conflict):
            deliver()
    assert not calls
    with pytest.raises(LostWorker):
        deliver()
    assert deliver() and deliver() is None
    # The crashed attempt registered its conversation before sending data and released its fence.
    assert delete_consent_data(worker, end(cid))["complete"]
    proof = deps.store.read("deletion_proofs", cid, cid)
    assert "conv_lost" in {i["target"] for i in proof["items"] if i["verified"]}


def _open_case_racing(mock_app, meanwhile):
    """The subscriber reads the case, then `meanwhile` writes it while the collections agent runs."""
    deps, _, case = missed_without_agents(mock_app)
    unpublished = {k: v for k, v in case.items() if k not in ("event_published", "event_error")}
    deps.store.upsert(ALERTS, dict(unpublished, collections=None, status="open"))

    class Racing(ScriptedAgents):
        def run(self, *args, register=None):
            meanwhile(deps, case["id"])
            return super().run(*args, register=register)

    agents = Racing()
    return replace(deps, agents=agents), agents, case["id"]


def test_collections_proposal_survives_publisher_recording_its_send(mock_app):
    # Live 412: _publish_case records event_published right after the subscriber read the case.
    def published(deps, case_id):
        assert monitoring_module._publish_case(replace(deps, events=Outbox()), LOAN, case_id) is True

    worker, agents, case_id = _open_case_racing(mock_app, published)
    assert monitoring_module.run_collections(worker, LOAN, case_id)
    saved = worker.store.read(ALERTS, case_id, LOAN)
    assert saved["event_published"] is True and saved["collections"] is not None
    assert agents.calls == [COLLECTIONS_AGENT]  # no redelivery, so the agent is not run twice


def test_collections_proposal_still_conflicts_when_the_case_itself_changed(mock_app):
    def superseded(deps, case_id):
        doc = deps.store.read(ALERTS, case_id, LOAN)
        assert deps.store.replace(ALERTS, dict(doc, status="superseded", balance_cents=0), doc["_etag"])

    worker, _, case_id = _open_case_racing(mock_app, superseded)
    with pytest.raises(RuntimeError, match="추심 제안 기록 충돌"):
        monitoring_module.run_collections(worker, LOAN, case_id)
    assert worker.store.read(ALERTS, case_id, LOAN)["collections"] is None


def test_missed_payment_creates_proposal_and_pauses_without_contact(mock_app):
    deps = missing_first_due(make_deps(mock_app)); approved_loan(deps); replay(deps)
    case, mon = cases(deps)[0], loan(deps)["monitoring"]
    assert case["status"] == "proposal_pending" and case["proposal"]["text"]
    assert mon["status"] == "paused" and mon["holds"] == ["collections_proposal"]
    assert not [c for c in contacts(deps, mon["replay_id"]) if c["by"] in ("agent", "fallback", "officer")]


class FirstMissAgents(ScriptedAgents):
    """Collections: 어려움 신호 없이 사전 승인 스크립트(missed_payment)만 제안한다."""

    def run(self, spec, input_text, handlers, *, register=None):
        if spec.name == EW_AGENT:
            return super().run(spec, input_text, handlers, register=register)
        if register is not None:
            register(f"conv-{len(self.calls) + 1}", [])
        self.calls.append(spec.name)
        assert handlers["propose"]({"script_id": "missed_payment", "reason": "The installment did not clear."}) == {"accepted": True}
        output = {"decision": "proposed", "reason": "Proposed a missed payment notice."}
        return AgentRun(spec.name, "1", f"conv-{len(self.calls)}", spec.output_model.model_validate(output), [], 1, 1)


def first_miss(mock_app, before=lambda deps: None, **fields):
    deps = replace(missing_first_due(make_deps(mock_app, agents=FirstMissAgents())), **fields)
    approved_loan(deps, applicant_id=BAKERY)
    before(deps)
    replay_id = replay(deps)["replay_id"]
    case = cases(deps)[0]
    assert case["missed_count"] == 1 and not case.get("recent_alert")
    return deps, replay_id, case


def test_first_miss_auto_sends_without_hold(mock_app):
    deps, rid, case = first_miss(mock_app)
    p = case["proposal"]
    assert case["status"] == "contacted" and p["status"] == "approved"
    assert p["decided_by"] == "agent" and p["officer_id"] is None and p["autonomy"] == {"mode": "auto", "reasons": []}
    (sent,) = [c for c in contacts(deps, rid) if c["by"] == "agent"]
    assert sent["status"] == "sent" and sent["text"] == p["text"] and "officer_id" not in sent
    mon = loan(deps)["monitoring"]
    # 첫 연체(5주차)에서 멈추지 않고 이어 간다. 다음 미납은 재연체라 심사역 승인을 기다린다.
    assert mon["paused_week"] > case["week"] and mon["pause_case_id"] != case["id"]
    second = cases(deps)[1]
    assert second["proposal"]["autonomy"] == {"mode": "officer", "reasons": ["not_first_miss"]}
    assert [c["by"] for c in officer_contacts(deps, rid)] == ["agent"]


def test_petcare_missed_debit_scene_auto_sends_then_retry_clears_the_case(mock_app):
    # 데모 장면(mock 시나리오 MISSED_DEBIT): 경보 없는 첫 미납 → 자동 발송, 재출금이 잔액을 갚아 재생은 끝까지 간다.
    deps = make_deps(mock_app, agents=FirstMissAgents())
    approved_loan(deps, applicant_id="seller-petcare-16")
    rid = replay(deps)["replay_id"]
    (case,) = cases(deps)
    assert case["missed_count"] == 1 and case["recent_alert"] is None
    assert case["proposal"]["autonomy"] == {"mode": "auto", "reasons": []}
    assert case["status"] == "contacted" and case["balance_cents"] == 0
    assert [c["by"] for c in officer_contacts(deps, rid)] == ["agent"]
    assert loan(deps)["monitoring"]["status"] == "completed"


def test_auto_send_redelivery_records_contact_once(mock_app, monkeypatch):
    outbox = Outbox()
    deps = missing_first_due(make_deps(mock_app, events=outbox, agents=FirstMissAgents()))
    approved_loan(deps, applicant_id=BAKERY)
    rid = replay(deps)["replay_id"]
    pump(deps, outbox, topics=(TOPIC_FLOW,))
    body = outbox.bodies(TOPIC_REPAYMENT)[0]
    fail_once(monkeypatch, monitoring_collections, "_append_contact")  # 문서는 썼지만 연락 기록 전에 실패한 경우
    with pytest.raises(RuntimeError, match="503"):
        handle_repayment_updated(deps, body)
    assert not officer_contacts(deps, rid)
    handle_repayment_updated(deps, body)
    handle_repayment_updated(deps, body)
    assert [c["by"] for c in officer_contacts(deps, rid)] == ["agent"]
    assert deps.store.read(ALERTS, json.loads(body)["case_id"], LOAN)["status"] == "contacted"


def test_auto_send_blocked_by_weekly_limit_goes_to_officer(mock_app):
    def full_week(deps):
        deps.store.upsert(LOANS, dict(id="old", applicant_id=BAKERY))
        deps.store.upsert(ALERTS, dict(id="contacts-old", loan_id="old", contacts=[
            dict(ref=f"old-{i}", by="officer", on=FIRST_DUE.isoformat(), status="sent") for i in range(7)]))

    deps, rid, case = first_miss(mock_app, full_week)
    p = case["proposal"]
    assert p["status"] == "pending_officer" and case["status"] == "proposal_pending"
    assert p["autonomy"]["mode"] == "officer" and "check_failed:weekly_limit" in p["autonomy"]["reasons"]
    assert loan(deps)["monitoring"]["status"] == "paused"
    assert not [c for c in contacts(deps, rid) if c["by"] == "agent"]


def test_auto_send_blocked_at_send_time_goes_to_officer(mock_app, monkeypatch):
    monkeypatch.setattr(monitoring_collections, "fair_check", lambda *a: "contact_hours")
    deps, rid, case = first_miss(mock_app)
    p = case["proposal"]
    assert p["status"] == "pending_officer" and case["status"] == "proposal_pending"
    assert p["autonomy"] == {"mode": "officer", "reasons": ["send_time_check:contact_hours"]}
    assert "decided_by" not in p and loan(deps)["monitoring"]["status"] == "paused"
    assert not [c for c in contacts(deps, rid) if c["by"] == "agent"]


def test_auto_send_disabled_keeps_officer_hold(mock_app):
    deps, rid, case = first_miss(mock_app, collections_auto_send=False)
    p = case["proposal"]
    assert p["status"] == "pending_officer" and p["autonomy"] == {"mode": "officer", "reasons": ["auto_send_disabled"]}
    assert loan(deps)["monitoring"]["holds"] == ["collections_proposal"]


def test_fallback_draft_never_auto_sends(mock_app):
    deps, rid, case = missed_without_agents(mock_app)
    p = case["proposal"]
    assert p["status"] == "pending_officer" and "fallback_draft" in p["autonomy"]["reasons"]
    assert loan(deps)["monitoring"]["status"] == "paused"

@pytest.mark.parametrize("live,accepted", [(70000, False), (70001, True)])
def test_usd_collection_worker_rechecks_live_cent_balance(mock_app, live, accepted):
    from shared.contracts import USD_V1
    deps, meta = make_deps(mock_app), USD_V1.model_dump()
    cid, rid = "rc-rp-1-i1", "rp-1"
    deps.store.upsert(LOANS, dict(meta, id=LOAN, applicant_id="same", monitoring=dict(replay_id=rid, processed_week=0),
        repayment={"schedule": [dict(case_id=cid, status="missed", balance_cents=live, due_on="2026-11-02")]}))
    deps.store.upsert(ALERTS, dict(meta, id=cid, case_id=cid, loan_id=LOAN, replay_id=rid,
        kind="repayment_case", week=1, missed_count=1, status="proposal_pending",
        installment={"no": 1, "due_on": "2026-11-02", "amount_cents": 70001},
        proposal=dict(status="pending_officer", script_id="missed_payment", evidence=dict(meta, amount_cents=70001))))
    text = "Your balance is $700.01."
    assert decide_collections(deps, cid, "modify", text=text, **meta) is accepted
    assert [c["text"] for c in officer_contacts(deps, rid)] == ([text] if accepted else [])


def test_approve_sends_exact_text_and_awaits_resume(mock_app):
    deps, replay_id, case = missed_without_agents(mock_app)
    assert decide_collections(deps, case["case_id"], "approve") is True
    (sent,) = officer_contacts(deps, replay_id)
    assert (sent["by"], sent["status"], sent["officer_id"]) == ("officer", "sent", "officer-1")
    assert sent["text"] == case["proposal"]["text"] and sent["ref"] == case["case_id"]
    doc = deps.store.read(ALERTS, case["case_id"], LOAN)
    assert doc["status"] == "contacted" and doc["proposal"]["status"] == "approved" and doc["restructure"] is None
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["holds"]) == ("awaiting_resume", [])


@pytest.mark.parametrize("balance", [0, 17])
@pytest.mark.parametrize("approval_interrupted", [False, True])
def test_next_week_payment_invalidates_prior_unsent_proposal(mock_app, monkeypatch, balance, approval_interrupted):
    deps, rid, original = missed_without_agents(mock_app)
    if approval_interrupted:
        fail_once(monkeypatch, monitoring_collections, "_append_contact")
        with pytest.raises(RuntimeError, match="503"):
            decide_collections(deps, original["id"])
    doc = loan(deps)
    mon, led = doc["monitoring"], doc["repayment"]
    # Older/imported replay with an outstanding proposal from a previous week.
    mon.update(status="replaying", holds=[])
    deps.store.upsert(LOANS, doc)
    container = f"consent-{mon['consent_id']}"
    flow = deps.raw.get_json(container, "flow.json")
    flow.append({**flow[-1], "txn_id": "late", "booked_on": "2026-12-09", "loan_id": LOAN, "description": USD_DEBIT,
                 "txn_type_code": "AUTO_DEBIT", "amount_cents": balance - led["installment_cents"]})
    deps.raw.put_json(container, "flow.json", flow)
    entry = process_week(deps, LOAN, rid, 6)
    row = loan(deps)["repayment"]["schedule"][0]
    assert row["balance_cents"] == balance and row["paid_cents"] == led["installment_cents"] - balance
    assert not decide_collections(deps, original["id"]) and not officer_contacts(deps, rid)
    assert deps.store.read(ALERTS, original["id"], LOAN)["proposal"]["status"] != "pending_officer"
    if approval_interrupted:
        previous = deps.store.read(ALERTS, original["id"], LOAN)["proposal"]
        assert previous["status"] == "approved" and previous["contact"] is None
    if balance:
        assert row["status"] == "partial" and entry["case_ids"] == [row["case_id"]]
        history = deps.store.read(ALERTS, f"contacts-{rid}", LOAN)
        history["contacts"].extend({"on": "2026-12-10", "status": "sent", "by": "reminder", "ref": str(i)}
                                   for i in range(5))
        deps.store.upsert(ALERTS, history)
        monitoring_module.run_collections(deps, LOAN, row["case_id"])
        case = deps.store.read(ALERTS, row["case_id"], LOAN)
        evidence = case["proposal"]["evidence"]
        assert evidence["amount_cents"] == 17 and evidence["missed_count"] == 1
        assert evidence["due_on"] == str(FIRST_DUE) and evidence["contacts_7d"] == 6
        assert evidence["contact_on"] == "2026-12-13"
        history["contacts"].append({"on": "2026-12-12", "status": "sent", "by": "reminder", "ref": "7"})
        deps.store.upsert(ALERTS, history)
        assert decide_collections(deps, case["id"])
        contact, = officer_contacts(deps, rid)
        assert (contact["status"], contact["reason"], contact["on"]) == ("deferred", "weekly_limit", "2026-12-13")
    else:
        assert row["status"] == "paid" and row["case_id"] == original["id"]


def test_all_same_week_cases_publish_and_block_resume_until_both_decided(mock_app):
    outbox = Outbox()
    deps = missing_first_due(make_deps(mock_app, events=outbox))
    approved_loan(deps)
    rid = replay(deps)["replay_id"]
    doc = loan(deps)
    doc["repayment"]["schedule"][1]["due_on"] = str(FIRST_DUE)
    container = f"consent-{doc['monitoring']['consent_id']}"
    flow = deps.raw.get_json(container, "flow.json")
    flow.append({**flow[-1], "txn_id": "one-cent", "booked_on": str(FIRST_DUE), "loan_id": LOAN,
                 "description": USD_DEBIT, "txn_type_code": "AUTO_DEBIT", "amount_cents": -1})
    deps.raw.put_json(container, "flow.json", flow)
    deps.store.upsert(LOANS, doc)
    pump(deps, outbox)
    ids = [json.loads(body)["case_id"] for body in outbox.bodies(TOPIC_REPAYMENT)]
    assert ids == [f"rc-{rid}-i1", f"rc-{rid}-i2"]
    assert [deps.store.read(ALERTS, cid, LOAN)["missed_count"] for cid in ids] == [2, 2]
    assert [json.loads(body)["balance_cents"] for body in outbox.bodies(TOPIC_REPAYMENT)] == [83_332, 83_333]
    assert loan(deps)["monitoring"]["weeks"][-1]["case_ids"] == ids
    assert decide_collections(deps, ids[0])
    assert loan(deps)["monitoring"]["status"] == "paused"
    assert decide_collections(deps, ids[1])
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


@pytest.mark.parametrize("balance", [0, 7])
def test_approval_rechecks_ledger_if_pending_quote_lags_payment(mock_app, balance):
    deps, rid, case = missed_without_agents(mock_app)
    doc = loan(deps)
    doc["repayment"]["schedule"][0].update(status="partial" if balance else "paid", balance_cents=balance)
    deps.store.upsert(LOANS, doc)
    assert not decide_collections(deps, case["id"])
    assert not officer_contacts(deps, rid)


def test_duplicate_collections_decision_sends_once(mock_app):
    deps, replay_id, case = missed_without_agents(mock_app)
    assert decide_collections(deps, case["case_id"]) is True
    before = deps.store.read(ALERTS, case["case_id"], LOAN)
    assert decide_collections(deps, case["case_id"]) is False  # 큐 재전달
    assert decide_collections(deps, case["case_id"], "reject", reason="중복") is False
    assert len(officer_contacts(deps, replay_id)) == 1
    after = deps.store.read(ALERTS, case["case_id"], LOAN)
    assert {k: v for k, v in after.items() if k != "_etag"} == {k: v for k, v in before.items() if k != "_etag"}
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


def test_modify_with_banned_text_is_dropped(mock_app):
    from shared.money import format_usd

    deps, replay_id, case = missed_without_agents(mock_app)
    text = "If you do not pay, we will take legal action."
    assert decide_collections(deps, case["case_id"], "modify", text=text) is False
    assert officer_contacts(deps, replay_id) == []
    doc = deps.store.read(ALERTS, case["case_id"], LOAN)
    assert doc["proposal"]["status"] == "pending_officer" and doc["status"] == "proposal_pending"
    assert loan(deps)["monitoring"]["status"] == "paused"
    # 고친 문구가 정책을 통과하면 그 문구를 보낸다.
    ok = f"Your balance is {format_usd(doc['proposal']['evidence']['amount_cents'])}."
    assert decide_collections(deps, case["case_id"], "modify", text=ok) is True
    (sent,) = officer_contacts(deps, replay_id)
    assert sent["text"] == ok
    assert deps.store.read(ALERTS, case["case_id"], LOAN)["proposal"]["sent_text"] == ok


def test_reject_sends_nothing_and_awaits_resume(mock_app):
    deps, replay_id, case = missed_without_agents(mock_app)
    assert decide_collections(deps, case["case_id"], "reject") is False  # 반려 사유 필수
    assert loan(deps)["monitoring"]["status"] == "paused"
    assert decide_collections(deps, case["case_id"], "reject", reason="고객과 통화로 해결") is True
    assert officer_contacts(deps, replay_id) == []
    doc = deps.store.read(ALERTS, case["case_id"], LOAN)
    assert doc["status"] == "rejected" and doc["proposal"]["decision_reason"] == "고객과 통화로 해결"
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


def test_approve_sends_text_only_and_skips_restructure_by_default(mock_app):
    deps, replay_id = paused_inline(mock_app)
    case_id = loan(deps)["monitoring"]["pause_case_id"]
    assert deps.store.read(ALERTS, case_id, LOAN)["proposal"]["hardship"]
    assert decide_collections(deps, case_id) is True
    doc = deps.store.read(ALERTS, case_id, LOAN)
    assert doc["restructure"] is None and doc["status"] == "contacted"
    assert [c["script_id"] for c in officer_contacts(deps, replay_id)] == ["hardship_offer"]
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


def test_approve_with_hardship_waits_for_restructure(mock_app):
    deps, replay_id = paused_inline(mock_app)
    case_id = loan(deps)["monitoring"]["pause_case_id"]
    assert decide_collections(deps, case_id, include_hardship=True) is True
    doc = deps.store.read(ALERTS, case_id, LOAN)
    assert doc["status"] == "restructure_pending" and doc["restructure"]["request_id"] == f"rs-{case_id}"
    assert doc["restructure"]["status"] == "pending_officer"
    assert [c["script_id"] for c in officer_contacts(deps, replay_id)] == ["hardship_offer"]
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["holds"]) == ("paused", ["restructure"])
    assert decide_restructure(deps, case_id) is True
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["holds"]) == ("awaiting_resume", [])


def test_modify_can_drop_hardship_and_skip_restructure(mock_app):
    deps, replay_id = paused_inline(mock_app)
    case_id = loan(deps)["monitoring"]["pause_case_id"]
    text = deps.store.read(ALERTS, case_id, LOAN)["proposal"]["text"]
    assert decide_collections(deps, case_id, "modify", text=text, include_hardship=False) is True
    doc = deps.store.read(ALERTS, case_id, LOAN)
    assert doc["restructure"] is None and doc["status"] == "contacted"
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


def test_officer_approval_at_night_is_deferred_but_decided(mock_app):
    deps, replay_id, case = missed_without_agents(mock_app, clock=lambda: NOW.replace(hour=23))
    assert decide_collections(deps, case["case_id"]) is True
    (sent,) = officer_contacts(deps, replay_id)
    assert (sent["status"], sent["reason"]) == ("deferred", "contact_hours")
    doc = deps.store.read(ALERTS, case["case_id"], LOAN)
    assert doc["status"] == "deferred" and doc["proposal"]["status"] == "approved"
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


def test_legacy_restructure_message_without_kind_still_decides(mock_app):
    deps, _ = paused_inline(mock_app)
    case_id = loan(deps)["monitoring"]["pause_case_id"]
    assert decide_collections(deps, case_id, include_hardship=True) is True
    body = {**USD, "loan_id": LOAN, "alert_id": case_id, "decision": "approve", "officer_id": "officer-1", "reason": "유예"}
    assert "kind" not in body
    assert handle_restructure_decision(deps, json.dumps(body)) is True
    assert deps.store.read(ALERTS, case_id, LOAN)["status"] == "restructure_approved"
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


def test_collections_decision_for_case_without_proposal_is_dropped(mock_app):
    # 옛 추심 건(proposal 없음)과 없는 건에 온 추심 결정은 버린다.
    deps, replay_id, case = missed_without_agents(mock_app)
    doc = deps.store.read(ALERTS, case["case_id"], LOAN)
    doc.pop("proposal")
    deps.store.upsert(ALERTS, doc)
    assert decide_collections(deps, case["case_id"]) is False
    assert decide_collections(deps, "rc-missing") is False
    assert officer_contacts(deps, replay_id) == []


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "plan_choice", "loan_id": LOAN, "offer_id": "of-1", "option": "move"},
        {"kind": "plan_change", "loan_id": LOAN, "change_id": "pc-1", "decision": "approve", "officer_id": "o-1"},
        {"kind": "offer_expire", "loan_id": LOAN, "offer_id": "of-1", "officer_id": "o-1"},
        {"kind": "auto_adjust_withdraw", "loan_id": LOAN, "requested_by": "b"},
        {"kind": "bogus", "loan_id": LOAN},
    ],
)
def test_plan_messages_without_matching_offer_are_dropped(mock_app, body):
    deps, _, _ = missed_without_agents(mock_app)
    before = loan(deps)["monitoring"]
    assert handle_restructure_decision(deps, json.dumps(body)) is False
    assert loan(deps)["monitoring"] == before


@pytest.mark.parametrize("fields", [{"action": "resume"}, {"action": "stop"}, {"action": "pause", "replay_id": "rp-1"},
                                    {"action": "resume", "replay_id": ""}])
def test_invalid_resume_stop_requests_are_dropped(mock_app, fields):
    deps, _ = paused_inline(mock_app)
    before = loan(deps)["monitoring"]
    assert replay(deps, **fields) is None
    assert loan(deps)["monitoring"] == before


def recording_deps(mock_app, fail_on=(), **fields):
    deps = make_deps(mock_app, **fields)
    return replace(deps, mock=RecordingMock(deps.mock, fail_on))


def test_monitoring_consent_lasts_one_year_to_cover_the_longest_tenor(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    replay(deps)
    cid = loan(deps)["monitoring"]["consent_id"]
    consent = deps.store.read("consents", cid, cid)
    granted, expires = (datetime.fromisoformat(str(consent[k])) for k in ("granted_at", "expires_at"))
    assert abs(expires - granted - timedelta(days=365)) < timedelta(days=1)


def test_replay_passes_terms_and_pg_scope(mock_app):
    deps = recording_deps(mock_app)
    approved_loan(deps, BAKERY)
    replay(deps)
    expected = AMOUNT_CENTS // TENOR
    assert deps.mock.token_scopes[-1] == ["account", "pg", "marketplace"]
    params = deps.mock.params_by_source()
    terms = {"loan_id": LOAN, "amount_cents": AMOUNT_CENTS, "tenor_months": TENOR, "installment_cents": expected}
    assert params["flow"] == params["pg_flow"] == terms
    doc = loan(deps)
    mon = doc["monitoring"]
    assert mon["pg"] == "ok" and mon["ledger_baseline"] is None
    assert deps.raw.get_json(f"consent-{mon['consent_id']}", "pg_flow.json")["settlements"]
    # 원장 상환액과 Mock에 넘긴 상환액은 같은 값이다(같아야 상환일 출금이 원장과 맞는다).
    assert doc["repayment"]["installment_cents"] == expected


def test_replay_continues_without_pg_flow(mock_app):
    deps = recording_deps(mock_app, fail_on={"pg_flow"})
    approved_loan(deps, BAKERY)
    started = replay(deps)
    mon = loan(deps)["monitoring"]
    assert mon["pg"] == "missing" and mon["ledger_baseline"] is None
    assert mon["status"] == "completed" and mon["processed_week"] == WEEKS
    assert [w["week"] for w in mon["weeks"]] == list(range(1, WEEKS + 1))
    assert all("order_gross_cents" not in w["row"] for w in mon["weeks"])
    assert all(not w["candidates"] or all(c["cause"] for c in w["candidates"]) for w in mon["weeks"])
    assert deps.raw.get_json(f"consent-{mon['consent_id']}", "pg_flow.json") is None
    assert started["replay_id"] == mon["replay_id"]


def test_replay_ignores_optional_flows_left_by_an_earlier_replay(mock_app, monkeypatch):
    # 재생은 모두 심사 동의 컨테이너에 쓴다. 이번 재생에서 받지 못한 PG·마켓 흐름은 지난 재생 파일로 대신하지 않는다.
    deps = recording_deps(mock_app)
    approved_loan(deps, BAKERY)
    replay(deps)
    doc = loan(deps)
    doc.pop("repaid_at")
    deps.store.upsert(LOANS, doc)
    deps.mock.fail_on = {"pg_flow", "market_flow"}
    seen = []
    observe = monitoring_module.observe_usd

    def spy(loan_doc, visible, pg, week, due, market=None):
        seen.append((pg, market))
        return observe(loan_doc, visible, pg, week, due, market=market)

    monkeypatch.setattr(monitoring_module, "observe_usd", spy)
    replay(deps)
    mon = loan(deps)["monitoring"]
    assert (mon["pg"], mon["market"], mon["status"]) == ("missing", "missing", "completed")
    assert len(seen) == WEEKS and all(s == (None, None) for s in seen)
    assert all("order_gross_cents" not in w["row"] for w in mon["weeks"])


# --- 조기경보 단계 자동 안내와 셀프 상환 플랜(Task 7) ---


def high_replay(mock_app, severities=(), applicant_id="seller-dailylook-01", auto_adjust=None, **fields):
    deps = make_deps(mock_app, agents=HighAgents())
    if fields:
        deps = replace(deps, **fields)
    approved_loan(deps, applicant_id, auto_adjust=auto_adjust)
    return deps, replay(deps)["replay_id"]


def by_kind(deps, replay_id, by):
    return [c for c in contacts(deps, replay_id) if c["by"] == by]


def week_end(week):
    return AS_OF + timedelta(days=7 * week - 1)


def plan_message(deps, kind, **fields):
    return handle_restructure_decision(deps, json.dumps({**USD, "kind": kind, "loan_id": LOAN} | fields))


def choose(deps, option, offer_id=None):
    offer_id = offer_id or loan(deps)["repayment"]["offer"]["offer_id"]
    return plan_message(deps, "plan_choice", offer_id=offer_id, option=option)


def decide_plan(deps, decision="approve", reason="", change_id=None):
    change_id = change_id or loan(deps)["repayment"]["plan_change"]["change_id"]
    return plan_message(deps, "plan_change", change_id=change_id, decision=decision, officer_id="officer-1",
                        reason=reason)


def expire_offer(deps):
    offer_id = loan(deps)["repayment"]["offer"]["offer_id"]
    return plan_message(deps, "offer_expire", offer_id=offer_id, officer_id="officer-1")


@pytest.mark.parametrize("balance, shown", [(10_000, True), (-5, False), (AMOUNT_CENTS, False)])
def test_stage_one_shows_balance_only_when_short_and_not_negative(mock_app, monkeypatch, balance, shown):
    real = monitoring_module._escalate

    def escalate(deps, loan_id, replay_id, doc, alert_id, history, row, *rest):
        return real(deps, loan_id, replay_id, doc, alert_id, history, {**row, "due_balance_cents": balance}, *rest)

    monkeypatch.setattr(monitoring_module, "_escalate", escalate)
    deps, replay_id = high_replay(mock_app)
    s1 = next(c for c in by_kind(deps, replay_id, "early_warning") if c["ref"].endswith("-s1"))
    assert s1["script_id"] == "balance_warning"
    assert ("(projected balance: $100.00)" in s1["text"]) is shown
    assert ("projected balance" in s1["text"]) is shown
    assert "-$0.05" not in s1["text"] and "$5,000.00" not in s1["text"]


def test_consecutive_high_alerts_open_offer_and_wait_for_customer(mock_app):
    deps, replay_id = high_replay(mock_app)
    doc = loan(deps)
    mon, offer = doc["monitoring"], doc["repayment"]["offer"]
    s1, s2 = by_kind(deps, replay_id, "early_warning")
    assert s1["ref"] == f"{replay_id}-s1" and s2["ref"] == f"{replay_id}-s2"
    assert (s2["script_id"], s2["status"]) == ("self_plan_offer", "sent") and plan_link(doc["applicant_id"]) in s2["text"]
    week = mon["processed_week"]
    assert s2["on"] == week_end(week).isoformat() and mon["escalation"]["stage2"]["status"] == "sent"
    assert (offer["offer_id"], offer["week"], offer["sent_on"], offer["status"]) == (f"of-{replay_id}", week, s2["on"], "open")
    assert offer["choice"] is None and offer["responded_at"] is None
    assert [o["option"] for o in offer["options"]] == ["move", "split", "keep"]
    assert (mon["status"], mon["holds"], mon["paused_week"]) == ("awaiting_customer", ["customer_response"], week)
    assert replay(deps, action="resume", replay_id=replay_id) is None  # 고객 응답 전에는 재개할 수 없다


def test_stage_messages_are_sent_once_per_replay(mock_app):
    deps, replay_id = high_replay(mock_app)
    assert choose(deps, "keep") is True
    assert replay(deps, action="resume", replay_id=replay_id) is not None
    resume_until_done(deps, replay_id)
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "completed" and len(mon["alert_ids"]) >= 1
    assert [c["ref"] for c in by_kind(deps, replay_id, "early_warning")] == [f"{replay_id}-s1", f"{replay_id}-s2"]


def test_auto_sends_ignore_real_night_clock(mock_app):
    deps, replay_id = high_replay(mock_app, clock=lambda: NOW.replace(hour=23))
    s1, s2 = by_kind(deps, replay_id, "early_warning")
    assert (s1["status"], s2["status"]) == ("sent", "sent")
    assert s1["at"] == datetime.combine(date.fromisoformat(s1["on"]), datetime.min.time(), KST).replace(hour=10).isoformat()
    assert loan(deps)["monitoring"]["status"] == "awaiting_customer"


def test_deferred_stage_two_opens_no_offer(mock_app):
    outbox = Outbox()
    deps = make_deps(mock_app, events=outbox, agents=HighAgents())
    approved_loan(deps)
    replay_id = replay(deps)["replay_id"]
    s2_on = week_end(8).isoformat()  # 2단계 주차(8주차) 끝
    full = [{"ref": f"x-{i}", "on": s2_on, "at": NOW.isoformat(), "script_id": "missed_payment", "status": "sent",
             "reason": None, "by": "officer"} for i in range(7)]
    deps.store.upsert(ALERTS, {"id": f"contacts-{replay_id}", "loan_id": LOAN, "replay_id": replay_id, "contacts": full})
    pump(deps, outbox)
    doc = loan(deps)
    mon = doc["monitoring"]
    s2 = next(c for c in by_kind(deps, replay_id, "early_warning") if c["ref"] == f"{replay_id}-s2")
    assert (s2["on"], s2["status"], s2["reason"]) == (s2_on, "deferred", "weekly_limit")
    assert mon["escalation"]["stage2"]["status"] == "deferred" and mon["escalation"]["stage2"]["reason"] == "weekly_limit"
    assert doc["repayment"].get("offer") is None
    resume_until_done(deps, replay_id, lambda: pump(deps, outbox))
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "completed" and mon["processed_week"] == WEEKS
    assert len(by_kind(deps, replay_id, "early_warning")) == 2  # deferred도 쓴 것으로 보고 다시 보내지 않는다


def test_approval_blocks_ambiguous_legacy_flow_without_changing_schedule(mock_app):
    deps, _ = high_replay(mock_app)
    assert choose(deps, "move")
    before = loan(deps)
    container = f"consent-{before['monitoring']['consent_id']}"
    flow = deps.raw.get_json(container, "flow.json")
    for t in flow:
        t.pop("scheduled_item_key", None)
    deps.raw.put_json(container, "flow.json", flow)
    assert not decide_plan(deps)
    led = loan(deps)["repayment"]
    assert led["plan_change"]["validation_error"] == "ambiguous_scheduled_debit"
    assert led["plan_change"]["status"] == "pending_officer" and not led.get("plan_history")
    assert led["schedule"] == before["repayment"]["schedule"]


def test_stored_legacy_plan_fails_replay_before_publishing_a_doubled_cashflow(mock_app, monkeypatch):
    outbox = Outbox()
    deps = make_deps(mock_app, events=outbox)
    approved_loan(deps)
    rid = replay(deps)["replay_id"]
    before = loan(deps)
    led = before["repayment"]
    row = led["schedule"][0]
    original = {"key": "i1", "due_on": row["due_on"], "amount_cents": led["installment_cents"]}
    row["due_on"] = "2026-12-09"
    led["plan_history"] = [{"change_id": "legacy", "applied_from": str(AS_OF), "before": [original],
                            "after": [{**original, "due_on": row["due_on"]}]}]
    deps.store.upsert(LOANS, before)
    container = f"consent-{before['monitoring']['consent_id']}"
    flow = deps.raw.get_json(container, "flow.json")
    for t in flow:
        t.pop("scheduled_item_key", None)
    deps.raw.put_json(container, "flow.json", flow)
    pump(deps, outbox)
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "failed" and mon["error"] == "ambiguous_scheduled_debit"
    assert mon["weeks"] == [] and loan(deps)["repayment"] == led and not contacts(deps, rid)
    assert len(outbox.bodies(TOPIC_FLOW)) == 1

    old_id = LOAN
    stopped = loan(deps)
    monkeypatch.setitem(globals(), "LOAN", "recovery-synthetic-loan")
    approved_loan(deps)
    new_rid = replay(deps)["replay_id"]
    assert new_rid != rid
    pump(deps, outbox)
    resume_until_done(deps, new_rid, lambda: pump(deps, outbox))
    recovered = loan(deps)
    mon = recovered["monitoring"]
    assert mon["status"] == "completed" and mon["processed_week"] == WEEKS
    regenerated = deps.raw.get_json(f"consent-{mon['consent_id']}", "flow.json")
    debits = {t["txn_id"]: -t["amount_cents"] for t in regenerated if t["description"] == USD_DEBIT}
    assert debits and all(t.get("scheduled_item_key") for t in regenerated if t["txn_id"] in debits)
    posted = {}
    for row in recovered["repayment"]["schedule"]:
        for allocation in row.get("allocations", ()):
            txn = allocation["txn_id"]
            posted[txn] = posted.get(txn, 0) + allocation["amount_cents"]
    assert posted == debits
    notices = contacts(deps, new_rid)
    assert len({(n["by"], n["ref"]) for n in notices}) == len(notices)
    assert deps.store.read(LOANS, old_id, old_id) == stopped
    assert deps.raw.get_json(container, "flow.json") == flow


def test_plan_choice_then_approval_changes_schedule_and_replay(mock_app):
    deps, replay_id = high_replay(mock_app)
    before = loan(deps)
    week = before["monitoring"]["processed_week"]
    original_debit = next(t for t in deps.raw.get_json(f"consent-{before['monitoring']['consent_id']}", "flow.json")
                          if t["description"] == USD_DEBIT and t["booked_on"] == before["repayment"]["schedule"][1]["due_on"])
    move = next(o for o in before["repayment"]["offer"]["options"] if o["option"] == "move")
    assert move["replaces"] == ["i2", "i3", "i4", "i5"]  # 26주 흐름 안으로 옮길 수 있는 회차 모두(6회차는 흐름 끝 뒤)
    assert choose(deps, "move") is True
    doc = loan(deps)
    change = doc["repayment"]["plan_change"]
    assert change == {"change_id": f"pc-{replay_id}", "option": "move", "items": move["items"], "replaces": move["replaces"],
                      "status": "pending_officer", "requested_at": NOW.isoformat(), "officer_id": None,
                      "decided_at": None, "reason": None}
    assert (doc["repayment"]["offer"]["status"], doc["repayment"]["offer"]["choice"]) == ("chosen", "move")
    assert doc["repayment"]["offer"]["responded_at"] == NOW.isoformat()
    assert doc["repayment"]["schedule"] == before["repayment"]["schedule"]  # 승인 전에는 일정 그대로
    assert (doc["monitoring"]["status"], doc["monitoring"]["holds"]) == ("paused", ["plan_change"])

    assert decide_plan(deps) is True
    doc = loan(deps)
    led, mon = doc["repayment"], doc["monitoring"]
    old = before["repayment"]["schedule"][1]
    (hist,) = led["plan_history"]
    assert hist == {
        "change_id": f"pc-{replay_id}", "option": "move", "applied_from": (AS_OF + timedelta(days=7 * week)).isoformat(),
        "before": [{"key": f"i{s['no']}", "due_on": s["due_on"], "amount_cents": led["installment_cents"]}
                   for s in before["repayment"]["schedule"][1:5]],
        "after": [{"key": item_key(i), "due_on": i["due_on"], "amount_cents": i["amount_cents"]} for i in move["items"]],
        "officer_id": "officer-1", "decided_at": NOW.isoformat(),
    }
    new_due = move["items"][0]["due_on"]
    assert [s["due_on"] for s in led["schedule"] if s["no"] == 2] == [new_due]
    assert (led["plan_change"]["status"], led["plan_change"]["officer_id"]) == ("approved", "officer-1")
    assert (mon["status"], mon["holds"]) == ("awaiting_resume", [])

    assert replay(deps, action="resume", replay_id=replay_id)["from_week"] == week + 1
    resume_until_done(deps, replay_id)
    doc = loan(deps)
    mon, schedule = doc["monitoring"], doc["repayment"]["schedule"]
    assert mon["status"] == "completed"
    moved = next(s for s in schedule if s["no"] == 2)
    # 옮긴 날짜에 새 출금으로 납부했다. 원래 날짜의 출금은 흐름에서 빠져 판정에 쓰이지 않는다.
    assert (moved["due_on"], moved["status"], moved["txn_id"]) == (new_due, "paid", f"pc-{replay_id}-i2")
    assert all(s["due_on"] != old["due_on"] for s in schedule)
    assert original_debit["txn_id"] not in {s["txn_id"] for s in schedule}
    # 공개된 주차의 행은 승인 전과 같다.
    assert [w["row"] for w in mon["weeks"][:week]] == [w["row"] for w in before["monitoring"]["weeks"]]


def test_keep_choice_needs_no_officer(mock_app):
    deps, replay_id = high_replay(mock_app)
    schedule = loan(deps)["repayment"]["schedule"]
    assert choose(deps, "keep") is True
    led, mon = loan(deps)["repayment"], loan(deps)["monitoring"]
    assert (led["offer"]["status"], led["offer"]["choice"]) == ("kept", "keep")
    assert led.get("plan_change") is None and led["schedule"] == schedule
    assert (mon["status"], mon["holds"]) == ("awaiting_resume", [])


def test_plan_decline_keeps_schedule(mock_app):
    deps, replay_id = high_replay(mock_app)
    schedule = loan(deps)["repayment"]["schedule"]
    assert choose(deps, "split") is True
    assert decide_plan(deps, "decline") is False  # 반려 사유 필수
    assert decide_plan(deps, "decline", reason="   ") is False
    assert loan(deps)["repayment"]["plan_change"]["status"] == "pending_officer"
    assert loan(deps)["monitoring"]["status"] == "paused"
    assert decide_plan(deps, "decline", reason="분할 대신 통화 상담") is True
    led, mon = loan(deps)["repayment"], loan(deps)["monitoring"]
    assert (led["plan_change"]["status"], led["plan_change"]["reason"]) == ("declined", "분할 대신 통화 상담")
    assert led["schedule"] == schedule and not led.get("plan_history")
    assert (mon["status"], mon["holds"]) == ("awaiting_resume", [])


def test_offer_expire_then_late_choice_is_dropped(mock_app):
    deps, replay_id = high_replay(mock_app)
    assert expire_offer(deps) is True
    led, mon = loan(deps)["repayment"], loan(deps)["monitoring"]
    assert (led["offer"]["status"], led["offer"]["expired_by"], led["offer"]["choice"]) == ("expired", "officer-1", None)
    assert (mon["status"], mon["holds"]) == ("awaiting_resume", [])
    assert choose(deps, "move") is False  # 심사역이 "고객 응답 없이 계속"을 누른 뒤 온 선택
    assert expire_offer(deps) is False
    assert loan(deps)["repayment"] == led
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


def test_duplicate_plan_decision_applies_once(mock_app):
    deps, replay_id = high_replay(mock_app)
    assert choose(deps, "move") is True
    assert choose(deps, "split") is False  # 이미 고른 제안
    assert decide_plan(deps) is True
    led = loan(deps)["repayment"]
    assert decide_plan(deps) is False  # 큐 재전달
    assert decide_plan(deps, "decline", reason="중복") is False
    assert loan(deps)["repayment"] == led and len(led["plan_history"]) == 1
    assert loan(deps)["monitoring"]["status"] == "awaiting_resume"


@pytest.mark.parametrize("step", ["keep", "approve", "expire"])
def test_redelivered_plan_message_repairs_hold_after_failure(mock_app, monkeypatch, step):
    deps, _ = high_replay(mock_app)
    if step == "approve":
        assert choose(deps, "move") is True
    send = {"keep": lambda: choose(deps, "keep"), "approve": lambda: decide_plan(deps),
            "expire": lambda: expire_offer(deps)}[step]
    fail_once(monkeypatch, monitoring_adjustments, "_refresh_hold")
    with pytest.raises(RuntimeError):
        send()
    held = loan(deps)
    assert held["monitoring"]["status"] in ("paused", "awaiting_customer")
    assert send() is False  # 다시 결정하지 않고 대기 항목만 고친다
    assert loan(deps)["repayment"] == held["repayment"]
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["holds"]) == ("awaiting_resume", [])


def test_moved_installment_gets_reminders_for_new_due_date(mock_app):
    # 7주차 1단계, 8주차(~12/27) 2단계. 2회차 상환일(1/4)을 옮기면 새 날짜 기준으로 안내한다.
    deps, replay_id = high_replay(mock_app)
    assert loan(deps)["monitoring"]["escalation"]["stage2"]["on"] == "2026-12-27"
    move = next(o for o in loan(deps)["repayment"]["offer"]["options"] if o["option"] == "move")
    new_due = move["items"][0]["due_on"]
    assert choose(deps, "move") is True and decide_plan(deps) is True
    assert replay(deps, action="resume", replay_id=replay_id)["from_week"] == 9
    resume_until_done(deps, replay_id)
    item = next(s for s in loan(deps)["repayment"]["schedule"] if s["no"] == 2)
    assert (item["due_on"], item["status"], item["txn_id"]) == (new_due, "paid", f"pc-{replay_id}-i2")
    remind_on = (date.fromisoformat(new_due) - timedelta(days=3)).isoformat()
    assert (item["reminded_on"], item["reminder_status"]) == (remind_on, "sent")
    assert any(c["on"] == remind_on and new_due in c.get("text", "") for c in contacts(deps, replay_id))


class LateHigh(HoldMedium):
    """9주차 전에는 높음을 중간으로 묶고 그 뒤에는 기본 단계를 쓴다. 1·2단계가 3회차(1/29) 직전으로 밀린다."""

    def stage(self, base):
        return super().stage(base) if base["current_week"] < 9 else base["base_stage"]


class LateHighAgents(ScriptedAgents):
    def stage_agent(self):
        return LateHigh()


def test_stage_two_without_plan_options_is_skipped(mock_app, monkeypatch):
    # 10주차 1단계, 11주차 2단계. 26주 흐름에서는 3회차(1/29)를 옮길 지급일이 있으므로, 흐름 끝이 가까워
    # 옮기거나 나눌 날이 없는 경우(유지만 남음)를 플랜 옵션을 비워 재현한다.
    monkeypatch.setattr(monitoring_adjustments, "_plan_options", lambda *a: [{"option": "keep", "items": [], "replaces": []}])
    deps = make_deps(mock_app, agents=LateHighAgents())
    approved_loan(deps, "seller-dailylook-01")
    replay_id = replay(deps)["replay_id"]
    resume_until_done(deps, replay_id)
    doc = loan(deps)
    mon = doc["monitoring"]
    assert mon["status"] == "completed" and doc["repayment"].get("offer") is None
    assert mon["escalation"]["stage2"] == {"alert_id": mon["weeks"][9]["alert_id"], "on": week_end(11).isoformat(),
                                           "status": "skipped", "reason": "no_options"}
    assert mon["escalation"]["stage1"]["on"] == week_end(10).isoformat()
    assert [c["ref"] for c in by_kind(deps, replay_id, "early_warning")] == [f"{replay_id}-s1"]


# --- 사전 동의 대출의 2·3단계 자동 적용 ---

AA = consent_record("2026-11-01T00:00:00+00:00")


def stage_week(rec):
    return (date.fromisoformat(rec["on"]) - AS_OF).days // 7 + 1


def test_auto_move_applies_without_pausing(mock_app):
    deps, rid = high_replay(mock_app, auto_adjust=AA)
    resume_until_done(deps, rid)  # 미납 추심 등 다른 이유의 멈춤만 푼다
    doc = loan(deps)
    esc, led = doc["monitoring"]["escalation"], doc["repayment"]
    s2 = next(c for c in by_kind(deps, rid, "early_warning") if c["ref"] == f"{rid}-s2")
    assert (s2["script_id"], s2["status"]) == ("auto_move_notice", "sent")
    assert (esc["stage2"]["status"], esc["stage2"]["auto"], esc["stage2"]["change_id"]) == ("sent", True, f"ac-{rid}-s2")
    (hist,) = [h for h in led["plan_history"] if h["change_id"] == f"ac-{rid}-s2"]
    assert (hist["option"], hist["decided_by"], hist["officer_id"], hist["consent_terms_version"]) == ("move", "auto", None, "aa-v1")
    assert hist["applied_from"] == (date.fromisoformat(s2["on"]) + timedelta(days=1)).isoformat()
    assert led.get("offer") is None and "customer_response" not in doc["monitoring"]["holds"]
    assert (esc["stage3"]["status"], esc["stage3"]["reason"]) == ("skipped", "already_moved")
    assert f"{rid}-s3" not in {c["ref"] for c in by_kind(deps, rid, "early_warning")}
    assert doc["monitoring"]["status"] == "completed"
    # 일정이 실제로 옮겨졌고, 옮긴 날짜의 새 출금으로 판정됐다.
    sched = {item_key(s): s for s in led["schedule"]}
    assert [(a["key"], sched[a["key"]]["due_on"], sched[a["key"]].get("from_due_on")) for a in hist["after"]] == [
        (a["key"], a["due_on"], b["due_on"]) for a, b in zip(hist["after"], hist["before"])]
    # 심사역 승인 이동과 같은 결과다. 첫 회차는 새 날짜 출금으로 납부되고, 이 셀러는 그 뒤 잔고가 모자라 미납이다.
    first, *rest = hist["after"]
    assert [(sched[a["key"]]["status"], sched[a["key"]]["txn_id"]) for a in hist["after"]] == [
        ("paid", f"ac-{rid}-s2-{first['key']}")] + [("missed", None)] * len(rest)
    assert not {b["due_on"] for b in hist["before"]} & {s["due_on"] for s in led["schedule"]}


def auto_through_week(mock_app, week, contacts=()):
    """동의한 대출을 Outbox 모드로 week주차까지만 처리한다(그 주차 직후의 일정·판정을 보려고)."""
    deps = make_deps(mock_app, events=Outbox(), agents=HighAgents())
    approved_loan(deps, auto_adjust=AA)
    rid = replay(deps)["replay_id"]
    if contacts:
        deps.store.upsert(ALERTS, {"id": f"contacts-{rid}", "loan_id": LOAN, "replay_id": rid, "contacts": list(contacts)})
    for w in range(1, week + 1):
        process_week(deps, LOAN, rid, w)
    return deps, rid


def test_auto_move_keeps_published_week_rows(mock_app):
    plain, _ = high_replay(mock_app)               # 비동의: 2단계 주차를 처리하고 멈춤
    week = stage_week(loan(plain)["monitoring"]["escalation"]["stage2"])
    auto, rid = auto_through_week(mock_app, week)
    assert loan(auto)["monitoring"]["escalation"]["stage2"]["change_id"] == f"ac-{rid}-s2"
    # 2단계 주차까지 주별 행과 납부·미납 판정, 그 주 끝까지의 회차 판정이 비동의 재생과 같다.
    judged = lambda d: [(w["row"], w["repayment"]) for w in loan(d)["monitoring"]["weeks"]]
    assert len(judged(auto)) == week and judged(auto) == judged(plain)
    hi = week_end(week).isoformat()
    due = lambda d: [(item_key(s), s["due_on"], s["status"], s["txn_id"])
                     for s in loan(d)["repayment"]["schedule"] if s["due_on"] <= hi]
    assert due(auto) and due(auto) == due(plain)


def test_auto_split_when_move_unavailable(mock_app, monkeypatch):
    real = monitoring_adjustments._plan_options
    monkeypatch.setattr(monitoring_adjustments, "_plan_options",
                        lambda *a: [o for o in real(*a) if o["option"] != "move"])
    deps, rid = high_replay(mock_app, auto_adjust=AA)
    esc, led = loan(deps)["monitoring"]["escalation"], loan(deps)["repayment"]
    assert (esc["stage2"]["status"], esc["stage2"]["reason"]) == ("skipped", "no_options")
    s3 = next(c for c in by_kind(deps, rid, "early_warning") if c["ref"] == f"{rid}-s3")
    assert (s3["script_id"], s3["status"]) == ("auto_split_notice", "sent")
    (hist,) = led["plan_history"]
    assert (hist["change_id"], hist["option"], hist["decided_by"]) == (f"ac-{rid}-s3", "split", "auto")
    assert [a["key"][-2:] for a in hist["after"]] == ["p1", "p2"]
    # 원래 회차는 일정에서 빠지고 둘로 나뉜 회차가 이력의 날짜·금액으로 들어갔다.
    (original,) = hist["before"]
    sched = {item_key(s): s for s in led["schedule"]}
    assert original["key"] not in sched
    assert [(a["key"], sched[a["key"]]["due_on"], sched[a["key"]]["amount_cents"]) for a in hist["after"]] == [
        (a["key"], a["due_on"], a["amount_cents"]) for a in hist["after"]]
    assert sum(a["amount_cents"] for a in hist["after"]) == original["amount_cents"]


def test_auto_adjust_deferred_notice_changes_nothing(mock_app):
    # test_deferred_stage_two_opens_no_offer와 같은 방식(2단계 날짜에 연락 7건을 미리 넣음)
    # 2단계 주차까지만 처리해, 그 주차 직후 일정을 같은 주차에서 멈춘 비동의 재생과 비교한다.
    plain, _ = high_replay(mock_app)  # 2단계 주차는 동의 여부와 무관하다
    s2_on = loan(plain)["monitoring"]["escalation"]["stage2"]["on"]
    full = [{"ref": f"x-{i}", "on": s2_on, "at": NOW.isoformat(), "script_id": "missed_payment", "status": "sent",
             "reason": None, "by": "officer"} for i in range(7)]
    deps, rid = auto_through_week(mock_app, stage_week({"on": s2_on}), full)
    doc = loan(deps)
    esc, led = doc["monitoring"]["escalation"], doc["repayment"]
    s2 = next(c for c in by_kind(deps, rid, "early_warning") if c["ref"] == f"{rid}-s2")
    assert (s2["on"], s2["script_id"], s2["status"]) == (s2_on, "auto_move_notice", "deferred")
    assert esc["stage2"]["status"] == "deferred" and esc["stage2"]["change_id"] is None
    assert f"ac-{rid}-s2" not in {h["change_id"] for h in led.get("plan_history") or ()}
    assert led.get("offer") is None
    assert led["schedule"] == loan(plain)["repayment"]["schedule"]


def test_auto_adjust_deferred_stage_two_then_stage_three_splits(mock_app):
    # 2단계 통지가 deferred(적용 안 함·재시도 없음)여도 다음 주 연속 높음이면 3단계가 다음 회차를 자동 분할한다.
    plain, _ = high_replay(mock_app)
    s2_on = loan(plain)["monitoring"]["escalation"]["stage2"]["on"]
    full = [{"ref": f"x-{i}", "on": s2_on, "at": NOW.isoformat(), "script_id": "missed_payment", "status": "sent",
             "reason": None, "by": "officer"} for i in range(7)]
    deps, rid = auto_through_week(mock_app, stage_week({"on": s2_on}) + 1, full)
    doc = loan(deps)
    esc, led = doc["monitoring"]["escalation"], doc["repayment"]
    assert (esc["stage2"]["status"], esc["stage2"]["change_id"]) == ("deferred", None)
    assert (esc["stage3"]["status"], esc["stage3"]["auto"], esc["stage3"]["change_id"]) == ("sent", True, f"ac-{rid}-s3")
    assert stage_week(esc["stage3"]) == stage_week({"on": s2_on}) + 1
    (hist,) = led["plan_history"]
    assert (hist["change_id"], hist["option"], hist["decided_by"]) == (f"ac-{rid}-s3", "split", "auto")
    assert hist["before"][0]["key"] not in {item_key(s) for s in led["schedule"]}
    s3 = next(c for c in by_kind(deps, rid, "early_warning") if c["ref"] == f"{rid}-s3")
    assert (s3["script_id"], s3["status"]) == ("auto_split_notice", "sent")
    assert led.get("offer") is None


def test_auto_adjust_ambiguous_flow_skips_without_notice(mock_app):
    # Outbox 모드: replay 뒤 flow.json의 scheduled_item_key를 지우고 pump
    outbox = Outbox()
    deps = make_deps(mock_app, events=outbox, agents=HighAgents())
    approved_loan(deps, auto_adjust=AA)
    rid = replay(deps)["replay_id"]
    container = f"consent-{loan(deps)['monitoring']['consent_id']}"
    flow = deps.raw.get_json(container, "flow.json")
    for t in flow:
        t.pop("scheduled_item_key", None)
    deps.raw.put_json(container, "flow.json", flow)
    pump(deps, outbox)
    doc = loan(deps)
    esc, led = doc["monitoring"]["escalation"], doc["repayment"]
    assert (esc["stage2"]["status"], esc["stage2"]["reason"]) == ("skipped", "ambiguous_scheduled_debit")
    assert (esc["stage2"]["auto"], esc["stage2"]["change_id"]) == (True, None)
    assert f"{rid}-s2" not in {c["ref"] for c in by_kind(deps, rid, "early_warning")}
    assert not led.get("plan_history") and led.get("offer") is None


def test_auto_adjust_week_retry_applies_once(mock_app, monkeypatch):
    # test_usd_high_week_retry_does_not_duplicate_alert_or_outreach처럼 2단계 주차 저장을 한 번 실패시킨 뒤 재전달
    deps = make_deps(mock_app, events=Outbox(), agents=HighAgents())
    approved_loan(deps, auto_adjust=AA)
    rid = replay(deps)["replay_id"]
    real, failed = deps.store.upsert, []

    def flaky(container, document):
        mon = document.get("monitoring") or {}
        sent = (mon.get("escalation") or {}).get("stage2")
        if container == LOANS and sent and mon["weeks"][-1]["watch"]["stage"] == "high" and not failed:
            failed.append(mon["weeks"][-1]["week"])  # 통지를 쓴 뒤 대출 문서를 쓰다 실패한다
            raise RuntimeError("Cosmos 503")
        return real(container, document)

    monkeypatch.setattr(deps.store, "upsert", flaky)
    for week in range(1, WEEKS + 1):
        try:
            process_week(deps, LOAN, rid, week)
        except RuntimeError:
            break
    (week,) = failed
    assert f"{rid}-s2" in {c["ref"] for c in contacts(deps, rid)}
    assert not loan(deps)["repayment"].get("plan_history")
    process_week(deps, LOAN, rid, week)
    doc = loan(deps)
    led, esc = doc["repayment"], doc["monitoring"]["escalation"]
    assert doc["monitoring"]["processed_week"] == week
    assert (esc["stage2"]["status"], esc["stage2"]["change_id"]) == ("sent", f"ac-{rid}-s2")
    assert [h["change_id"] for h in led["plan_history"]].count(f"ac-{rid}-s2") == 1
    assert [c["ref"] for c in by_kind(deps, rid, "early_warning")].count(f"{rid}-s2") == 1


# --- 고객의 자동 조정 끄기 ---


def withdraw(deps):
    return plan_message(deps, "auto_adjust_withdraw", requested_by="borrower:seller-dailylook-01")


def test_withdraw_auto_adjust(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps, auto_adjust=AA)
    assert withdraw(deps) is True
    aa = loan(deps)["auto_adjust"]
    assert (aa["withdrawn_at"], aa["withdrawn_by"]) == (NOW.isoformat(), "borrower:seller-dailylook-01")
    assert withdraw(deps) is False   # 재전달


def test_withdraw_without_consent_is_dropped(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps)
    assert withdraw(deps) is False and loan(deps)["auto_adjust"] is None


def test_withdraw_during_week_is_kept_and_stage_two_offers_plan(mock_app, monkeypatch):
    real, done = monitoring_module._repayment_week, []

    def wrapped(deps, *a, **k):
        if not done:
            done.append(withdraw(deps))  # 1주차 처리 도중(읽은 뒤·저장 전)에 끄기가 들어온다
        return real(deps, *a, **k)

    monkeypatch.setattr(monitoring_module, "_repayment_week", wrapped)
    deps, rid = high_replay(mock_app, auto_adjust=AA)
    assert done == [True]
    doc = loan(deps)
    assert doc["auto_adjust"]["withdrawn_at"] == NOW.isoformat()
    assert doc["repayment"]["offer"]["offer_id"] == f"of-{rid}"       # 비동의 흐름
    assert doc["monitoring"]["status"] == "awaiting_customer"
    assert f"ac-{rid}-s2" not in {h["change_id"] for h in doc["repayment"].get("plan_history") or ()}


def test_withdraw_during_stage_two_week_investigation_is_honoured(mock_app, monkeypatch):
    real, done = monitoring_module._escalate, []

    def escalate(deps, loan_id, replay_id, doc, *rest):
        if doc["monitoring"]["escalation"]["stage1"] and not done:
            done.append(withdraw(deps))  # 2단계 주차의 조사가 끝난 뒤·단계 결정 전에 끄기가 저장된다
        return real(deps, loan_id, replay_id, doc, *rest)

    monkeypatch.setattr(monitoring_module, "_escalate", escalate)
    deps, rid = high_replay(mock_app, auto_adjust=AA)
    assert done == [True]
    doc = loan(deps)
    esc = doc["monitoring"]["escalation"]
    assert doc["auto_adjust"]["withdrawn_at"] == NOW.isoformat()
    assert f"ac-{rid}-s2" not in {h["change_id"] for h in doc["repayment"].get("plan_history") or ()}
    assert esc["stage2"]["status"] == "sent" and "auto" not in esc["stage2"]
    s2 = next(c for c in by_kind(deps, rid, "early_warning") if c["ref"] == f"{rid}-s2")
    assert s2["script_id"] == "self_plan_offer"
    assert doc["repayment"]["offer"]["offer_id"] == f"of-{rid}"
    assert doc["monitoring"]["status"] == "awaiting_customer"


def _withdraw_on_first_plan_check(monkeypatch):
    """자동 조정 계획 검증(_stored_flow 첫 호출, 단계 결정 뒤·통지 전) 때 끄기를 저장한다."""
    real, done = monitoring_adjustments._stored_flow, []

    def flow(deps, consent_id):
        result = real(deps, consent_id)
        if not done:
            done.append(withdraw(deps))
        return result

    monkeypatch.setattr(monitoring_adjustments, "_stored_flow", flow)
    return done


def test_withdraw_after_stage_two_decision_skips_auto_notice(mock_app, monkeypatch):
    done = _withdraw_on_first_plan_check(monkeypatch)
    deps, rid = high_replay(mock_app, auto_adjust=AA)
    doc = loan(deps)
    esc = doc["monitoring"]["escalation"]
    assert done == [True]
    assert f"ac-{rid}-s2" not in {h["change_id"] for h in doc["repayment"].get("plan_history") or ()}
    assert esc["stage2"]["status"] == "sent" and "auto" not in esc["stage2"]
    s2 = next(c for c in by_kind(deps, rid, "early_warning") if c["ref"] == f"{rid}-s2")
    assert s2["script_id"] == "self_plan_offer"
    assert doc["repayment"]["offer"]["offer_id"] == f"of-{rid}"


def test_withdraw_before_stage_three_notice_records_skip(mock_app, monkeypatch):
    real = monitoring_adjustments._plan_options
    monkeypatch.setattr(monitoring_adjustments, "_plan_options",
                        lambda *a: [o for o in real(*a) if o["option"] != "move"])
    done = _withdraw_on_first_plan_check(monkeypatch)
    deps, rid = high_replay(mock_app, auto_adjust=AA)
    doc = loan(deps)
    esc = doc["monitoring"]["escalation"]
    assert done == [True]
    assert (esc["stage3"]["status"], esc["stage3"]["reason"], esc["stage3"]["auto"], esc["stage3"]["change_id"]) == \
        ("skipped", "auto_adjust_withdrawn", True, None)
    assert f"{rid}-s3" not in {c["ref"] for c in by_kind(deps, rid, "early_warning")}
    assert not doc["repayment"].get("plan_history")


@pytest.mark.parametrize("outcome", ["ok", "error", "consent_ended"])
def test_withdraw_during_replay_start_is_kept(mock_app, monkeypatch, outcome):
    real, done = monitoring_module._fetch_account_flow, []

    def fetch(deps, *a, **k):
        done.append(withdraw(deps))  # 재생 시작이 대출 문서를 선점한 뒤, 흐름을 가져오는 사이에 끄기가 저장된다
        if outcome == "error":
            raise RuntimeError("mock 503")
        if outcome == "consent_ended":
            raise monitoring_module.ConsentEnded("cid")
        return real(deps, *a, **k)

    monkeypatch.setattr(monitoring_module, "_fetch_account_flow", fetch)
    deps = make_deps(mock_app, events=Outbox())
    approved_loan(deps, auto_adjust=AA)
    if outcome == "error":
        with pytest.raises(RuntimeError):
            replay(deps)
    else:
        replay(deps)
    assert done == [True]
    doc = loan(deps)
    assert doc["auto_adjust"]["withdrawn_at"] == NOW.isoformat()
    assert doc["monitoring"]["status"] == {"ok": "replaying", "error": "failed", "consent_ended": "stopped"}[outcome]


# --- 주차 저장의 동시 수정(etag) ---


def _week_writes(deps, monkeypatch):
    """대출 문서 쓰기(주차 저장)와 etag 교체 시도를 기록한다. MemoryStore.replace는 self.upsert로 쓴다."""
    writes, replaces = [], []
    real_upsert, real_replace = deps.store.upsert, deps.store.replace

    def upsert(container, document):
        if container == LOANS:
            writes.append((document.get("monitoring") or {}).get("processed_week"))
        return real_upsert(container, document)

    def replace_doc(container, document, etag):
        if container == LOANS:
            replaces.append(etag)
        return real_replace(container, document, etag)

    monkeypatch.setattr(deps.store, "upsert", upsert)
    monkeypatch.setattr(deps.store, "replace", replace_doc)
    return writes, replaces


def _during_week(monkeypatch, action):
    """주차 처리 도중(대출 문서를 읽은 뒤·저장 전, 조사·연락 사이) 한 번 action을 실행한다."""
    real, done = monitoring_module._repayment_week, []

    def wrapped(deps, *a, **k):
        if not done:
            done.append(True)
            action(deps)
        return real(deps, *a, **k)

    monkeypatch.setattr(monitoring_module, "_repayment_week", wrapped)
    return done


def _sb_replay_until(mock_app, week, **loan_fields):
    deps = make_deps(mock_app, events=Outbox())
    approved_loan(deps, **loan_fields)
    rid = replay(deps)["replay_id"]
    for w in range(1, week):
        process_week(deps, LOAN, rid, w)
    return deps, rid


def test_week_commit_uses_etag_without_conflict(mock_app, monkeypatch):
    deps, rid = _sb_replay_until(mock_app, 4)
    etag = loan(deps)["_etag"]
    writes, replaces = _week_writes(deps, monkeypatch)
    entry = process_week(deps, LOAN, rid, 4)
    assert entry["repayment"]["reminders"] == [1]
    assert replaces == [etag] and writes == [4]  # 끼어든 쓰기가 없으면 처음 읽은 etag로 한 번에 저장한다
    doc = loan(deps)
    assert doc["monitoring"]["processed_week"] == 4 and doc["monitoring"]["weeks"][-1] == entry
    assert doc["repayment"]["schedule"][0]["reminded_on"] == "2026-11-29"


def test_week_commit_keeps_concurrent_writes_to_fields_it_does_not_own(mock_app, monkeypatch):
    deps, rid = _sb_replay_until(mock_app, 4, auto_adjust=AA)
    change = {"change_id": "pc-concurrent", "status": "declined", "reason": "test"}

    def concurrent(deps):
        assert withdraw(deps) is True  # 고객 끄기(auto_adjust)

        def mutate(doc):  # 콘솔 결정이 쓰는 repayment.plan_change와 다른 핸들러의 최상위 필드
            doc["repayment"]["plan_change"] = change
            doc["officer_note"] = "keep me"

        monitoring_module.update_doc(deps.store, LOANS, LOAN, LOAN, mutate)

    done = _during_week(monkeypatch, concurrent)
    writes, _ = _week_writes(deps, monkeypatch)
    entry = process_week(deps, LOAN, rid, 4)
    assert done == [True] and entry is not None and writes.count(4) == 1
    doc = loan(deps)
    assert doc["auto_adjust"]["withdrawn_at"] == NOW.isoformat()
    assert doc["repayment"]["plan_change"] == change and doc["officer_note"] == "keep me"
    # 이번 주차가 쓴 필드(monitoring, repayment.schedule)는 그대로 남는다
    assert doc["monitoring"]["processed_week"] == 4 and doc["monitoring"]["weeks"][-1] == entry
    assert doc["repayment"]["schedule"][0]["reminded_on"] == "2026-11-29"


@pytest.mark.parametrize("race", ["same_week_committed", "replay_stopped"])
def test_week_commit_drops_result_when_superseded(mock_app, monkeypatch, race):
    deps, rid = _sb_replay_until(mock_app, 4)

    def concurrent(deps):
        if race == "same_week_committed":
            # 세션 잠금이 LLM 처리 중 만료돼 같은 주차가 다른 인스턴스에 재전달되고 먼저 저장된다
            assert process_week(deps, LOAN, rid, 4) is not None
        else:
            def stop(doc):  # 동의 철회(_stop_withdrawn_replay) 등으로 재생이 멈춘다

                doc["monitoring"].update(status="stopped", stopped_at=NOW.isoformat())

            monitoring_module.update_doc(deps.store, LOANS, LOAN, LOAN, stop)

    done = _during_week(monkeypatch, concurrent)
    writes, _ = _week_writes(deps, monkeypatch)
    assert process_week(deps, LOAN, rid, 4) is None  # 늦게 끝난 쪽은 결과를 버린다
    assert done == [True]
    mon = loan(deps)["monitoring"]
    if race == "same_week_committed":
        assert writes.count(4) == 1 and mon["processed_week"] == 4 and len(mon["weeks"]) == 4
        assert [w["week"] for w in mon["weeks"]] == [1, 2, 3, 4]
        assert [c["ref"] for c in contacts(deps, rid)].count(f"{rid}-i1") == 1
    else:
        assert writes.count(4) == 0 and mon["status"] == "stopped" and mon["processed_week"] == 3


def test_inline_failure_record_keeps_concurrent_write(mock_app, monkeypatch):
    armed = []

    def clock():
        if armed:
            armed.clear()
            assert withdraw(deps) is True  # 실패를 기록하려고 다시 읽은 뒤·쓰기 전에 끄기가 저장된다
        return NOW

    deps = replace(make_deps(mock_app), clock=clock)
    approved_loan(deps, auto_adjust=AA)

    def boom(*args, **kwargs):
        armed.append(True)
        raise RuntimeError("foundry down")

    monkeypatch.setattr(monitoring_module, "process_week", boom)
    replay(deps)
    doc = loan(deps)
    assert doc["monitoring"]["status"] == "failed" and "foundry down" in doc["monitoring"]["error"]
    assert doc["auto_adjust"]["withdrawn_at"] == NOW.isoformat()


# --- 사후 재생 멈춤 자동 복구(job-wake) ---

STALLED = NOW + timedelta(minutes=16)  # 마지막 갱신(NOW) 뒤 기준 시간 15분이 지났다


def stalled_at_week(deps, outbox, week, *, drop=True):
    """week주차까지 처리하고 다음 주차 메시지를 전달하지 않는다(drop이면 유실로 버린다)."""
    while loan(deps)["monitoring"]["processed_week"] < week:
        topic, message, _, _ = outbox.sent[outbox.delivered]
        outbox.delivered += 1
        if topic == TOPIC_FLOW:
            handle_flow_update(deps, json.dumps(message))
    if drop:
        outbox.delivered = len(outbox.sent)


def bakery_replay(mock_app):
    outbox = Outbox()
    deps = make_deps(mock_app, events=outbox, agents=ScriptedAgents())
    approved_loan(deps, applicant_id=BAKERY)
    return deps, outbox, replay(deps)["replay_id"]


def test_recover_republishes_next_week_after_stall(mock_app):
    deps, outbox, replay_id = bakery_replay(mock_app)
    stalled_at_week(deps, outbox, 1)
    assert recover_stalled_replay(deps, LOAN, STALLED) is True
    topic, message, message_id, session = flows(outbox)[-1]
    assert message["week"] == 2 and message_id == f"{TOPIC_FLOW}:{LOAN}:{replay_id}:2" and session == LOAN
    doc = loan(deps)
    assert {k: doc["monitoring"]["recovery"][k] for k in ("week", "count")} == {"week": 2, "count": 1}
    assert doc["updated_at"] == NOW.isoformat()  # 복구 기록은 기준 시간을 밀지 않는다


def test_recover_waits_until_stall_threshold(mock_app):
    deps, outbox, _ = bakery_replay(mock_app)
    stalled_at_week(deps, outbox, 1)
    published = len(flows(outbox))
    assert recover_stalled_replay(deps, LOAN, NOW + timedelta(minutes=14)) is False
    assert len(flows(outbox)) == published and "recovery" not in loan(deps)["monitoring"]


def test_recover_waits_stall_between_attempts(mock_app):
    deps, outbox, _ = bakery_replay(mock_app)
    stalled_at_week(deps, outbox, 1)
    assert recover_stalled_replay(deps, LOAN, STALLED) is True
    published = len(flows(outbox))
    # 1분 주기 job-wake가 바로 다시 보면 재발행이 토픽 중복 감지 창(10분)에 버려지고 횟수만 쓴다.
    assert recover_stalled_replay(deps, LOAN, STALLED + timedelta(minutes=1)) is False
    assert len(flows(outbox)) == published and loan(deps)["monitoring"]["recovery"]["count"] == 1


def test_recover_republishes_lost_collections_message(mock_app):
    outbox = Outbox()
    deps = missing_first_due(make_deps(mock_app, events=outbox, agents=ScriptedAgents()))
    approved_loan(deps)
    replay(deps)
    pump(deps, outbox, topics=(TOPIC_FLOW,))  # 추심 메시지(repayment.updated)가 유실됐다
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["processed_week"]) == ("replaying", 5)
    [case] = cases(deps)
    assert case["status"] == "open"
    published = len(flows(outbox))
    assert recover_stalled_replay(deps, LOAN, STALLED) is True
    topic, message, message_id, session = outbox.sent[-1]
    assert (topic, message["case_id"], message_id, session) == (
        TOPIC_REPAYMENT, case["id"], f"{TOPIC_REPAYMENT}:{case['id']}", LOAN)
    assert len(flows(outbox)) == published  # 다음 주차는 추심 처리가 끝난 뒤 추심 핸들러가 낸다
    recovery = loan(deps)["monitoring"]["recovery"]
    assert (recovery["week"], recovery["count"]) == (6, 1)
    pump(deps, outbox)
    assert cases(deps)[0]["status"] != "open"
    assert loan(deps)["monitoring"]["status"] == "paused"  # 추심 제안이 심사역 승인으로 간다


def test_recover_republishes_lost_collections_message_in_last_week(mock_app):
    outbox = Outbox()
    last_due = due_dates(AS_OF, WEEKS * 7)[-1]
    deps = make_deps(mock_app, events=outbox, agents=ScriptedAgents())
    deps = replace(deps, mock=DropDebits(deps.mock, [last_due]))
    approved_loan(deps, applicant_id=BAKERY)
    replay(deps)
    pump(deps, outbox, topics=(TOPIC_FLOW,))  # 26주차 추심 메시지가 유실됐다
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["processed_week"]) == ("replaying", WEEKS)
    [case] = [c for c in cases(deps) if c["status"] == "open"]
    published = len(flows(outbox))
    assert recover_stalled_replay(deps, LOAN, STALLED) is True
    topic, message, message_id, _ = outbox.sent[-1]
    assert (topic, message["case_id"], message_id) == (TOPIC_REPAYMENT, case["id"], f"{TOPIC_REPAYMENT}:{case['id']}")
    assert len(flows(outbox)) == published  # 26주 뒤 주차는 없다
    pump(deps, outbox)
    assert all(c["status"] != "open" for c in cases(deps))


def test_recover_lost_collections_message_counts_toward_limit(mock_app):
    outbox = Outbox()
    deps = missing_first_due(make_deps(mock_app, events=outbox, agents=ScriptedAgents()))
    approved_loan(deps)
    replay(deps)
    pump(deps, outbox, topics=(TOPIC_FLOW,))
    at = STALLED
    for _ in range(REPLAY_RECOVERY_LIMIT):
        assert recover_stalled_replay(deps, LOAN, at) is True
        outbox.delivered = len(outbox.sent)  # 다시 낸 추심 메시지도 유실된다
        at += timedelta(minutes=16)
    sent = len(outbox.sent)
    assert recover_stalled_replay(deps, LOAN, at) is True
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["error"]) == ("failed", REPLAY_WEEK_LOST)
    assert len(outbox.sent) == sent


@pytest.mark.parametrize("status", ["paused", "awaiting_resume", "awaiting_customer", "stopped", "completed", "failed"])
def test_recover_ignores_held_or_finished_replay(mock_app, status):
    deps, outbox, _ = bakery_replay(mock_app)
    stalled_at_week(deps, outbox, 1)
    doc = loan(deps)
    doc["monitoring"]["status"] = status
    deps.store.upsert(LOANS, doc)
    before, published = loan(deps), len(flows(outbox))
    assert recover_stalled_replay(deps, LOAN, STALLED) is False
    assert loan(deps) == before and len(flows(outbox)) == published


def test_recover_stops_withdrawn_replay(mock_app):
    deps, outbox, _ = bakery_replay(mock_app)
    stalled_at_week(deps, outbox, 1)
    cid = loan(deps)["monitoring"]["consent_id"]
    consent = deps.store.read("consents", cid, cid)
    consent["status"] = "revoked"
    deps.store.upsert("consents", consent)
    published = len(flows(outbox))
    recover_stalled_replay(deps, LOAN, STALLED)
    assert len(flows(outbox)) == published
    assert loan(deps)["monitoring"]["status"] == "stopped"


def test_recover_marks_failed_after_limit(mock_app):
    deps, outbox, _ = bakery_replay(mock_app)
    stalled_at_week(deps, outbox, 1)
    at = STALLED
    for count in range(1, REPLAY_RECOVERY_LIMIT + 1):
        assert recover_stalled_replay(deps, LOAN, at) is True
        assert loan(deps)["monitoring"]["recovery"]["count"] == count
        outbox.delivered = len(outbox.sent)  # 재발행도 유실된다
        at += timedelta(minutes=16)
    published = len(flows(outbox))
    assert recover_stalled_replay(deps, LOAN, at) is True
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["error"]) == ("failed", REPLAY_WEEK_LOST)
    assert len(flows(outbox)) == published


def test_recover_count_resets_on_new_week(mock_app):
    deps, outbox, _ = bakery_replay(mock_app)
    stalled_at_week(deps, outbox, 1)
    assert recover_stalled_replay(deps, LOAN, STALLED) is True
    stalled_at_week(deps, outbox, 2)  # 재발행한 2주차를 처리하고 3주차를 잃는다
    assert recover_stalled_replay(deps, LOAN, STALLED + timedelta(minutes=16)) is True
    assert flows(outbox)[-1][1]["week"] == 3
    recovery = loan(deps)["monitoring"]["recovery"]
    assert (recovery["week"], recovery["count"]) == (3, 1)


def test_recovered_week_is_processed_once_when_original_arrives_late(mock_app):
    deps, outbox, _ = bakery_replay(mock_app)
    stalled_at_week(deps, outbox, 1, drop=False)  # 원래 2주차 메시지는 늦게 도착한다
    assert recover_stalled_replay(deps, LOAN, STALLED) is True
    pump(deps, outbox)
    mon = loan(deps)["monitoring"]
    assert mon["status"] == "completed"
    assert [e["week"] for e in mon["weeks"]] == list(range(1, WEEKS + 1))
    assert len({m[2] for m in flows(outbox) if m[1]["week"] == 3}) == 1


def recover_body(replay_id):
    return json.dumps({**USD, "loan_id": LOAN, "action": "recover", "replay_id": replay_id})


def test_recover_command_runs_recovery_in_monitoring_worker(mock_app):
    # job-wake는 loans를 읽기만 해서 감지만 하고, 쓰기 권한이 있는 monitoring 워커가 recover 명령으로 잇는다.
    deps, outbox, replay_id = bakery_replay(mock_app)
    stalled_at_week(deps, outbox, 1)
    later = replace(deps, clock=lambda: STALLED)
    result = handle_replay(later, recover_body(replay_id), command_id=f"recover:{LOAN}:{replay_id}:2:1")
    assert result == {"loan_id": LOAN, "replay_id": replay_id, "recovered": True}
    assert flows(outbox)[-1][1]["week"] == 2
    assert loan(deps)["monitoring"]["recovery"]["count"] == 1


def test_recover_command_for_other_replay_is_ignored(mock_app):
    deps, outbox, _ = bakery_replay(mock_app)
    stalled_at_week(deps, outbox, 1)
    published = len(flows(outbox))
    later = replace(deps, clock=lambda: STALLED)
    assert handle_replay(later, recover_body("rp-old")) is None
    assert len(flows(outbox)) == published and "recovery" not in loan(deps)["monitoring"]
