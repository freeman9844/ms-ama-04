import json
from copy import deepcopy
from datetime import date, datetime
from functools import partial

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agents.data_assembly import SourceError
from agents.gateway import GatewayRunner
from agents.runtime import AgentError, AgentRun, FoundryAgents
from agents.underwriting import ANALYST_AGENT, FLAG_ASSESSMENT_UNAVAILABLE, REVIEWER_AGENT
from journey import activities
from journey.activities import (
    ACTIVITIES,
    Deps,
    assemble_data,
    assess_credit,
    evaluate_policy,
    Conflict,
    _remember_foundry,
    request_consent,
    save_document,
    underwrite,
    update_doc,
)
from agents.txn_classify import DecisionClient
from journey.adapters import HttpMockApi, HttpPolicyApi, PolicyUnavailable, agent_settings
from journey.models import KST, new_lifecycle
from mockapis.app import create_app as create_mock_app
from mockapis.demo import FlowStore
from policy.app import create_app as create_policy_app
from shared.consent_inbox import INBOX_CONTAINER
from shared.contracts import USD_V1
from tests.orchestrator.graph_driver import drive

AS_OF = date(2026, 11, 2)
SECRET = b"s" * 32
KEY = b"k" * 32
NOW = datetime(2026, 11, 2, 9, 0, tzinfo=KST)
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


class FailingRunner:
    def run(self, spec, input_text, handlers, *, register=None):
        raise AgentError("model down", "conv_x")


@pytest.fixture
def mock_client():
    return TestClient(create_mock_app(FlowStore(AS_OF), SECRET, lambda: NOW))


@pytest.fixture
def deps(mock_client):
    return Deps(
        store=MemoryStore(),
        raw=MemoryRaw(),
        mock=HttpMockApi(client=mock_client),
        policy=HttpPolicyApi(client=TestClient(create_policy_app())),
        events=Outbox(),
        pseudonym_key=KEY,
        clock=lambda: NOW,
        queue=MemoryQueue(),
    )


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


def underwrite_input(consent_id):
    return {
        **USD,
        "application_id": "app-1",
        "consent_id": consent_id,
        "as_of": AS_OF.isoformat(),
        "requested_amount_cents": 500_000,
        "requested_tenor_months": 6,
    }


def test_explicit_usd_inputs_through_source_and_decision_activities(deps):
    from dataclasses import replace
    from mockapis.demo import FlowStore
    from shared.contracts import USD_V1

    app = create_mock_app(FlowStore(AS_OF), SECRET, lambda: NOW)
    deps = replace(deps, mock=HttpMockApi(client=TestClient(app)))
    meta = USD_V1.model_dump()
    common = {**meta, "application_id": "app-usd", "applicant_id": "seller-bakery-20"}
    consent = request_consent(deps, common)
    cid = consent["consent_id"]
    assert deps.store.read("consents", cid, cid).get("currency") == "USD"
    assert deps.store.read("consents", cid, cid)["purpose"].isascii()
    assert assemble_data(deps, {**common, **consent})["status"] == "complete"
    payload = {**common, "consent_id": cid, "as_of": AS_OF.isoformat(),
               "requested_amount_cents": 500000, "requested_tenor_months": 6}
    uw = underwrite(deps, payload)
    assert "_krw" not in str(uw)
    assert evaluate_policy(deps, uw["features"])["max_amount_cents"] == 500000


def test_save_document_rejects_unknown_container(deps):
    with pytest.raises(ValueError):
        save_document(deps, {"container": "secrets", "document": {"id": "x"}})
    assert save_document(deps, {"container": "applications", "document": {"id": "a"}}) == {"id": "a"}
    assert ("applications", "a") in deps.store.docs


def test_request_consent_stores_doc_without_token_and_publishes(deps):
    consent = consent_for(deps)
    assert consent["token"] and consent["scopes"] == ["account", "tax", "pg", "marketplace"]
    doc = deps.store.read("consents", consent["consent_id"], consent["consent_id"])
    assert doc["application_id"] == "app-1"
    assert doc["raw_container"] == f"consent-{consent['consent_id']}"
    assert doc["event_published"] is True
    assert consent["token"] not in json.dumps(doc)
    topic, message, message_id = deps.events.sent[0]
    assert topic == "consent.events"
    assert message["type"] == "consent.granted"
    assert message_id == f"consent.granted:{consent['consent_id']}"


@pytest.mark.parametrize("events, error", [(None, "servicebus_disabled"), (Outbox(fail=True), "RuntimeError: sb down")])
def test_consent_event_failure_is_recorded_not_fatal(deps, events, error):
    d = Deps(**{**deps.__dict__, "events": events})
    consent = consent_for(d)
    doc = d.store.read("consents", consent["consent_id"], consent["consent_id"])
    assert doc["event_published"] is False
    assert doc["event_error"] == error


def test_request_consent_unknown_applicant_raises(deps):
    with pytest.raises(httpx.HTTPStatusError):
        consent_for(deps, applicant_id="nobody")


def test_assemble_data_writes_raw_blobs_per_consent(deps):
    consent, report = assembled(deps)
    assert report["status"] == "complete"
    assert report["flags"] == []
    container = f"consent-{consent['consent_id']}"
    names = {name for (c, name) in deps.raw.blobs if c == container}
    assert names == {"profile.json", "transactions.json", "tax.json", "pg.json", "marketplace.json"}
    assert "token" not in json.dumps(report)


def test_underwrite_and_policy_on_real_apps(deps):
    consent, _ = assembled(deps)
    result = underwrite(deps, underwrite_input(consent["consent_id"]))
    assert result["features"]["application_id"] == "app-1"
    assert result["features"]["months_of_history"] == 12
    assert all(result[k] == v for k, v in USD.items()) and "_krw" not in json.dumps(result)
    assert (result["settlement_profile"], result["classification"], result["category_overrides"]) == (None, None, {})
    assert [r["month"] for r in result["expense_monthly"]] == [m["month"] for m in result["monthly"]]
    decision = evaluate_policy(deps, result["features"])
    assert decision["decision"] == "eligible"
    assert decision["max_amount_cents"] == 500_000


def test_underwrite_flags_high_cost_lender(deps):
    consent, _ = assembled(deps, "seller-glowlab-03")
    assert "high_cost_lender_detected" in underwrite(deps, underwrite_input(consent["consent_id"]))["flags"]


class ScriptedDecider:
    def __init__(self, answer):
        self.answer, self.states = answer, []

    def choose(self, state):
        self.states.append(state)
        return self.answer


def test_underwrite_uses_decision_for_unclassified_usd_txns(deps):
    consent, _ = assembled(deps)
    decider = ScriptedDecider(("high_cost_lender", 0.9))
    result = underwrite(with_deps(deps, decider=decider), underwrite_input(consent["consent_id"]))
    m = result["classification"]["metrics"]
    assert m["pipeline"] == "semantic-usd-v1" and m["decision_calls"] >= 1
    assert decider.states and all(s["business_industry"] == "Apparel" for s in decider.states)
    assert result["category_overrides"] and set(result["category_overrides"].values()) == {"high_cost_lender"}
    assert result["signals"]["semantic_overrides"] == len(result["category_overrides"])
    assert {i["source"] for i in result["classification"]["items"]} == {"decision"}


def test_underwrite_semantic_never_raises_dscr(deps):
    consent, _ = assembled(deps)
    result = underwrite(with_deps(deps, decider=ScriptedDecider(("loan_repayment", 0.95))),
                        underwrite_input(consent["consent_id"]))
    assert result["category_overrides"]
    assert result["features"]["dscr"] <= result["signals"]["dscr_rules_only"]


def test_underwrite_falls_back_to_rules_when_classification_raises(deps, monkeypatch):
    consent, _ = assembled(deps)
    baseline = underwrite(deps, underwrite_input(consent["consent_id"]))

    def boom(*args, **kwargs):
        raise RuntimeError("decision down")

    monkeypatch.setattr(activities, "classify_unresolved", boom)
    result = underwrite(with_deps(deps, decider=ScriptedDecider(("supplier", 0.9))),
                        underwrite_input(consent["consent_id"]))
    assert result["classification"] == {"error": "RuntimeError: decision down"}
    assert result["category_overrides"] == {} and result["features"] == baseline["features"]


def test_underwrite_propagates_pseudonym_key_load_failure(deps):
    consent, _ = assembled(deps)

    def denied():
        raise PermissionError("key vault denied")

    d = with_deps(deps, decider=ScriptedDecider(("supplier", 0.9)), pseudonym_key=denied)
    with pytest.raises(PermissionError):
        underwrite(d, underwrite_input(consent["consent_id"]))


class ClassifierRunner:
    """Captures the consent document at register time; counts calls that reach /responses."""

    def __init__(self, deps, cid):
        self.deps, self.cid, self.snapshot, self.responses = deps, cid, None, 0

    def run(self, spec, input_text, handlers, *, register=None):
        if register is not None:
            register("conv_cls", [])
            self.snapshot = deepcopy(self.deps.store.read("consents", self.cid, self.cid))
        self.responses += 1
        return AgentRun(spec.name, "1", "conv_cls", spec.output_model.model_validate({"items": []}), [], 10, 0)


def test_semantic_records_conversation_before_call(deps):
    consent, _ = assembled(deps)
    cid = consent["consent_id"]
    runner = ClassifierRunner(deps, cid)
    d = with_deps(deps, decider=ScriptedDecider(("cannot_tell", 0.2)), agents=runner)
    result = underwrite(d, underwrite_input(cid))
    assert result["classification"]["metrics"]["fallback_items"] == 1
    assert "conv_cls" in runner.snapshot["foundry_conversations"] and runner.snapshot.get("assessment_runs", []) == []
    assert deps.store.read("consents", cid, cid)["foundry_conversations"].count("conv_cls") == 1


def test_semantic_on_ended_consent_raises_and_never_responds(deps):
    consent, _ = assembled(deps)
    cid = consent["consent_id"]
    end_consent(deps, cid)
    before = stored_consent(deps, cid)
    runner = ClassifierRunner(deps, cid)
    d = with_deps(deps, decider=ScriptedDecider(("cannot_tell", 0.2)), agents=runner)
    with pytest.raises(activities.ConsentEnded):
        underwrite(d, underwrite_input(cid))
    after = stored_consent(deps, cid)
    assert runner.responses == 0
    assert after.get("foundry_conversations") == before.get("foundry_conversations")


def test_underwrite_records_fallback_conversations_for_deletion(deps):
    consent, _ = assembled(deps)
    cid = consent["consent_id"]
    d = with_deps(deps, decider=ScriptedDecider(("cannot_tell", 0.2)), agents=FailingRunner())
    result = underwrite(d, underwrite_input(cid))
    m = result["classification"]["metrics"]
    assert (m["fallback_items"], m["fallback_errors"], m["fallback_resolved"]) == (1, 1, 0)
    assert result["category_overrides"] == {}
    assert "conv_x" in deps.store.read("consents", cid, cid)["foundry_conversations"]


def test_underwrite_caches_decision_labels(deps):
    consent, _ = assembled(deps)
    container = f"consent-{consent['consent_id']}"
    txns = deps.raw.get_json(container, "transactions.json")
    debit = next(t for t in txns if t["amount_cents"] < 0)
    deps.raw.put_json(
        container,
        "transactions.json",
        [*txns, {**debit, "txn_id": "t-acme", "txn_type_code": "AUTO_DEBIT", "description": "ACME Holdings LLC"}],
    )
    store = MemoryStore()
    d = with_deps(deps, decider=ScriptedDecider(("supplier", 0.9)), cache=activities.StoreCache(store))
    underwrite(d, underwrite_input(consent["consent_id"]))
    # 이체(TRANSFER_*) 적요는 개인명이 섞일 수 있어 캐시하지 않고, 자동이체 적요만 캐시된다.
    (entry,) = [doc for (c, _), doc in store.docs.items() if c == "classifications"]
    assert entry["label"] == "supplier" and entry["pipeline"] == "semantic-usd-v1"


def test_underwrite_returns_pg_ledger(deps):
    consent, _ = assembled(deps)
    result = underwrite(deps, underwrite_input(consent["consent_id"]))
    assert result["pg_ledger"]["available"] is True
    assert result["features"]["pg_reconciliation_ratio"] == result["pg_ledger"]["pg_reconciliation_ratio"]


def test_underwrite_without_pg_json_has_no_ledger(deps):
    consent, _ = assembled(deps)
    deps.raw.blobs.pop((f"consent-{consent['consent_id']}", "pg.json"))
    result = underwrite(deps, underwrite_input(consent["consent_id"]))
    assert result["pg_ledger"]["available"] is False and "pg_ledger_unavailable" not in result["flags"]
    assert result["features"]["pg_reconciliation_ratio"] is None


def test_underwrite_returns_marketplace_features(deps):
    consent, _ = assembled(deps)
    result = underwrite(deps, underwrite_input(consent["consent_id"]))
    assert result["marketplace"]["available"] is True
    assert result["features"]["mkt_rating"] == result["marketplace"]["mkt_rating"] is not None
    assert "marketplace_unavailable" not in result["flags"]


def test_underwrite_missing_marketplace_no_flag(deps):
    consent, _ = assembled(deps)
    deps.raw.blobs.pop((f"consent-{consent['consent_id']}", "marketplace.json"))
    result = underwrite(deps, underwrite_input(consent["consent_id"]))
    assert result["marketplace"]["available"] is False and "marketplace_unavailable" not in result["flags"]
    assert all(v is None for k, v in result["features"].items() if k.startswith("mkt_"))


def test_underwrite_requires_raw_data(deps):
    with pytest.raises(ValidationError):
        underwrite(deps, underwrite_input("missing"))


def test_mock_fetch_maps_errors(mock_client):
    api = HttpMockApi(client=mock_client)
    with pytest.raises(SourceError) as bad:
        api.fetch("profile", "not-a-token")
    assert bad.value.status == 401
    mock_client.post("/admin/faults", json={"mode": "unavailable"})
    with pytest.raises(SourceError) as down:
        api.fetch("profile", "not-a-token")
    assert down.value.status == 503


def test_source_error_omits_response_body():
    body = "seller-x 계좌 110-123 잔액"
    client = httpx.Client(base_url="http://mock", transport=httpx.MockTransport(lambda _: httpx.Response(422, text=body)))
    api = HttpMockApi(client=client)
    for call in (lambda: api.fetch("profile", "t"), lambda: api.reissue_token("c-1", ["profile"])):
        with pytest.raises(SourceError) as err:
            call()
        assert err.value.status == 422 and str(err.value) == "HTTP 422"


def test_policy_rejects_invalid_features(deps):
    with pytest.raises(PolicyUnavailable):
        deps.policy.decide({"application_id": "app-1"})


def journey_activities(deps):
    return {name: partial(fn, deps) for name, fn in ACTIVITIES.items()}


START = {
    **USD,
    "application_id": "app-1",
    "applicant_id": "seller-dailylook-01",
    "requested_amount_cents": 500_000,
    "requested_tenor_months": 6,
}


def test_full_journey_approved_end_to_end(deps):
    approve = {**USD, "decision": "approve", "officer_id": "officer-1", "amount_cents": 500_000}
    acts = journey_activities(with_deps(deps, agents=UnderwritingRunner()))
    result, trace = drive(START, acts, [("event", approve)],
                          on_save=lambda doc: acts["save_document"]({"container": "applications", "document": doc}))
    assert (result["application_id"], result["status"]) == ("app-1", "approved")
    called = {c.step for c in trace.calls}
    # 승인은 동의 목적을 끝내지 않는다(대출 상환 때 끝낸다). 문서 저장은 단계가 아니라 드라이버 몫이다.
    assert called == set(ACTIVITIES) - {"end_consent_purpose", "save_document"}
    final = trace.saved[-1]
    assert final["policy"]["decision"] == "eligible"
    assert final["assembly"]["status"] == "complete"
    assert final["consent"]["consent_id"] in {doc["consent_id"] for (c, _), doc in deps.store.docs.items() if c == "consents"}
    token = trace.called("assemble_data")[0].payload["token"]
    assert token and token not in json.dumps(trace.saved)


def test_full_journey_sources_down_goes_incomplete(deps, mock_client):
    mock_client.post("/admin/faults", json={"mode": "unavailable"})
    decline = {**USD, "decision": "decline", "officer_id": "officer-1", "reason": "자료 미비"}
    result, trace = drive(START, journey_activities(deps), [("event", decline)])
    assert result["status"] == "declined"
    final = trace.saved[-1]
    assert final["assembly"]["status"] == "incomplete"
    assert "data_incomplete" in final["flags"]
    assert not trace.called("underwrite")
    (command,) = [d["command"] for (c, _), d in deps.store.docs.items() if c == INBOX_CONTAINER]
    assert (command["consent_id"], command["action"], command["purpose"]) == (
        final["consent"]["consent_id"], "purpose_end", "declined")


ANALYST_DRAFT = {
    "recommendation": "approve",
    "summary": "Repayment capacity is sufficient.",
    "claims": [{"text": "Debt service coverage is strong.", "metric_ids": ["M:dscr"], "txn_ids": []}],
    "counterfactuals": [],
    "officer_checks": [],
    "approval_score": 85,
}
REVIEW = {"verdicts": [{"claim_index": 0, "supported": True, "reason": "Consistent with the evidence."}], "feedback": "", "check_verdicts": [], "summary_supported": True, "score_supported": True}


class UnderwritingRunner:
    def __init__(self):
        self.names, self.deleted = [], []

    def run(self, spec, input_text, handlers, *, register=None):
        n = len(self.names) + 1
        out = ANALYST_DRAFT if spec.name == ANALYST_AGENT else REVIEW
        containers = (f"cntr_{n}",) if spec.name == ANALYST_AGENT else ()
        if register is not None:
            register(f"conv_{n}", list(containers))
        self.names.append(spec.name)  # Only calls that reached /responses.
        return AgentRun(spec.name, "1", f"conv_{n}", spec.output_model.model_validate(out), [], 10, 1, containers)

    def delete_container(self, container_id):
        self.deleted.append(container_id)
        return True


def with_deps(deps, **changes):
    return Deps(**{**deps.__dict__, **changes})


def assess_input(deps, applicant_id="seller-dailylook-01"):
    consent, _ = assembled(deps, applicant_id)
    uw = underwrite(deps, underwrite_input(consent["consent_id"]))
    policy = evaluate_policy(deps, uw["features"])
    payload = {**USD, "application_id": "app-1", "consent_id": consent["consent_id"], "underwriting": uw,
               "policy": policy}
    return consent, json.loads(json.dumps(payload))


def test_assess_credit_returns_assessment_and_records_foundry_artifacts(deps, monkeypatch):
    consent, payload = assess_input(deps)
    runner = UnderwritingRunner()
    seen = {}
    real = activities.UnderwritingContext

    def spy(**kwargs):
        seen.update(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(activities, "UnderwritingContext", spy)
    result = assess_credit(with_deps(deps, agents=runner), payload)
    a = result["assessment"]
    assert a["schema_version"] == "2" and "proposed_structure" not in a
    assert (a["recommendation"], a["review"]["passed"], a["models"]["analyst"]) == ("approve", True, "gpt-5.6-sol")
    assert result["flags"] == [] and result["record"]["rounds"][0]["grounding_issues"] == []
    assert result["attempt"]["outcome"] == "passed"
    assert seen["settlement"] == payload["underwriting"]["pg_ledger"]
    assert runner.names == [ANALYST_AGENT, REVIEWER_AGENT] and runner.deleted == ["cntr_1"]
    doc = deps.store.read("consents", consent["consent_id"], consent["consent_id"])
    assert doc["foundry_conversations"] == ["conv_1", "conv_2"]
    assert doc["foundry_containers"] == [{"id": "cntr_1", "deleted": True}]


def test_assessment_in_flight_blocks_deletion_notice(deps, monkeypatch):
    from journey.consent import delete_consent_data, send_consent_notice, IncompleteDeletion
    from tests.orchestrator.test_consent_lifecycle import MemoryStore as LifecycleStore, end
    deps = with_deps(deps, store=LifecycleStore(), agents=UnderwritingRunner())
    grant, payload = assess_input(with_deps(deps, agents=None))
    cid = grant["consent_id"]
    assess = activities.assess
    def finish_after_revoke(*args, **kwargs):
        with pytest.raises(IncompleteDeletion):
            delete_consent_data(deps, end(cid))
        with pytest.raises(LookupError):
            send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})
        return assess(*args, **kwargs)
    monkeypatch.setattr(activities, "assess", finish_after_revoke)
    with pytest.raises(activities.ConsentEnded):
        assess_credit(deps, payload)
    # Registration is refused once the consent ended, so nothing reaches /responses and the released fence
    # lets the reopened deletion finish.
    proof = deps.store.read("deletion_proofs", cid, cid)
    assert deps.agents.names == [] and proof["complete"]
    assert not any(i["target"] == "conv_1" for i in proof["items"])


def test_assess_credit_without_agents_is_unavailable(deps):
    _, payload = assess_input(deps)
    result = assess_credit(deps, payload)
    assert (result["assessment"], result["flags"]) == (None, [FLAG_ASSESSMENT_UNAVAILABLE])
    assert result["attempt"] == {"outcome": "agents_disabled", "rounds": []}


def stored_consent(deps, cid):
    return deps.store.read("consents", cid, cid)


def end_consent(deps, cid):
    update_doc(deps.store, "consents", cid, cid, lambda doc: doc.update(status="expired"))


class EndsBeforeRegister(UnderwritingRunner):
    """The consent ends right before the `at`-th call registers its targets."""

    def __init__(self, deps, cid, at):
        super().__init__()
        self.deps, self.cid, self.at = deps, cid, at
        self.deleted_conversations = []

    def run(self, spec, input_text, handlers, *, register=None):
        if len(self.names) + 1 == self.at:
            end_consent(self.deps, self.cid)
        return super().run(spec, input_text, handlers, register=register)

    def delete_conversation(self, conversation_id):
        self.deleted_conversations.append(conversation_id)
        return "deleted"

    def conversation_exists(self, conversation_id):
        return False


def lifecycle_deps(deps):
    from tests.orchestrator.test_consent_lifecycle import MemoryStore as LifecycleStore
    return with_deps(deps, store=LifecycleStore())


def test_fence_is_marked_registered_and_targets_recorded_before_responses(deps):
    grant, payload = assess_input(deps)
    cid, snaps = grant["consent_id"], []

    class Snapshot(UnderwritingRunner):
        def run(self, spec, input_text, handlers, *, register=None):
            def spy(conversation_id, container_ids):
                register(conversation_id, container_ids)
                register(conversation_id, container_ids)  # Idempotent on redelivery of the same targets.
                snaps.append(stored_consent(deps, cid))
            return super().run(spec, input_text, handlers, register=spy)

    assert assess_credit(with_deps(deps, agents=Snapshot()), payload)["assessment"]
    snap = snaps[0]
    (run,) = snap["assessment_runs"]
    assert snap["assessment_run_meta"][run]["targets"] == "registered"
    assert snap["foundry_conversations"] == ["conv_1"]
    assert snap["foundry_containers"] == [{"id": "cntr_1", "deleted": False}]
    assert snaps[1]["foundry_conversations"] == ["conv_1", "conv_2"]


def test_finished_attempt_releases_fence(deps):
    grant, payload = assess_input(deps)
    assert assess_credit(with_deps(deps, agents=UnderwritingRunner()), payload)["assessment"]
    c = stored_consent(deps, grant["consent_id"])
    assert c["assessment_runs"] == [] and c["assessment_run_meta"] == {}
    assert c["foundry_containers"] == [{"id": "cntr_1", "deleted": True}]  # The checkpoint updated `deleted`.


def test_unenumerated_result_records_targets_and_releases_fence(deps, monkeypatch):
    from agents.underwriting import AssessmentResult
    grant, payload = assess_input(deps)
    monkeypatch.setattr(activities, "assess", lambda *a, **kw: AssessmentResult(
        None, [FLAG_ASSESSMENT_UNAVAILABLE], {}, ["conv_returned"], [{"id": "cntr_returned", "deleted": False}]))
    assess_credit(with_deps(deps, agents=UnderwritingRunner()), payload)
    c = stored_consent(deps, grant["consent_id"])
    assert c["assessment_runs"] == [] and c["assessment_run_meta"] == {}
    assert "conv_returned" in c["foundry_conversations"]
    assert {"id": "cntr_returned", "deleted": False} in c["foundry_containers"]


def test_interrupted_attempt_releases_fence(deps):
    grant, payload = assess_input(deps)

    class Interrupted(UnderwritingRunner):
        def run(self, spec, input_text, handlers, *, register=None):
            register("conv_1", ["cntr_1"])
            raise TimeoutError("synthetic")

    assert assess_credit(with_deps(deps, agents=Interrupted()), payload)["assessment"] is None
    c = stored_consent(deps, grant["consent_id"])
    assert c["assessment_runs"] == [] and c["assessment_run_meta"] == {}
    assert "conv_1" in c["foundry_conversations"] and {"id": "cntr_1", "deleted": False} in c["foundry_containers"]


def test_crashed_attempt_releases_fence_and_keeps_its_exception(deps, monkeypatch):
    grant, payload = assess_input(deps)

    def crash(*a, **kw):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(activities, "assess", crash)
    with pytest.raises(RuntimeError, match="synthetic"):
        assess_credit(with_deps(deps, agents=UnderwritingRunner()), payload)
    assert stored_consent(deps, grant["consent_id"])["assessment_runs"] == []


def test_register_on_ended_consent_records_nothing(deps):
    deps = lifecycle_deps(deps)
    grant, payload = assess_input(deps)
    cid = grant["consent_id"]
    runner = EndsBeforeRegister(deps, cid, at=1)
    with pytest.raises(activities.ConsentEnded):
        assess_credit(with_deps(deps, agents=runner), payload)
    c = stored_consent(deps, cid)
    assert runner.names == [] and c["assessment_runs"] == []
    assert "conv_1" not in c.get("foundry_conversations", []) and not c.get("foundry_containers")
    assert not c.get("foundry_repair_pending")


def test_consent_ends_between_analyst_and_reviewer(deps):
    deps = lifecycle_deps(deps)
    grant, payload = assess_input(deps)
    cid = grant["consent_id"]
    runner = EndsBeforeRegister(deps, cid, at=2)
    with pytest.raises(activities.ConsentEnded):
        assess_credit(with_deps(deps, agents=runner), payload)
    c = stored_consent(deps, cid)
    assert runner.names == [ANALYST_AGENT] and c["foundry_conversations"] == ["conv_1"]
    assert c["assessment_runs"] == [] and c["assessment_run_meta"] == {}
    # Releasing the fence re-runs the deletion that the in-flight attempt held open.
    assert runner.deleted_conversations == ["conv_1"]
    assert deps.store.read("deletion_proofs", cid, cid)["complete"] and not c.get("foundry_repair_pending")


@pytest.mark.parametrize("raises", [True, False])
def test_fence_release_write_failure_keeps_original_outcome(deps, monkeypatch, caplog, raises):
    from agents.underwriting import AssessmentResult
    grant, payload = assess_input(deps)
    cid = grant["consent_id"]
    real, down = activities.update_doc, []

    def flaky(*args, **kwargs):
        if down:
            raise RuntimeError("synthetic-cosmos-body")
        return real(*args, **kwargs)

    def attempt(*a, register, **kw):
        register("conv_1", ["cntr_1"])
        down.append(True)
        if raises:
            raise TimeoutError("synthetic")
        return AssessmentResult(None, [FLAG_ASSESSMENT_UNAVAILABLE], {}, ["conv_1"], [])

    monkeypatch.setattr(activities, "update_doc", flaky)
    monkeypatch.setattr(activities, "assess", attempt)
    worker = with_deps(deps, agents=UnderwritingRunner())
    if raises:
        with pytest.raises(TimeoutError, match="synthetic"):
            assess_credit(worker, payload)
    else:
        assert assess_credit(worker, payload)["assessment"] is None
    assert "fence_release_deferred RuntimeError" in caplog.text and "synthetic-cosmos-body" not in caplog.text
    assert "foundry_repair_deferred" not in caplog.text
    assert cid not in caplog.text
    c = stored_consent(deps, cid)
    assert len(c["assessment_runs"]) == 1 and c["foundry_conversations"] == ["conv_1"]


def test_repair_failure_after_fence_release_logs_repair_deferred(deps, monkeypatch, caplog):
    import journey.consent as consent_mod
    deps = lifecycle_deps(deps)
    grant, payload = assess_input(deps)
    cid = grant["consent_id"]

    def broken_repair(*args, **kwargs):
        raise RuntimeError("synthetic-repair-body")

    monkeypatch.setattr(consent_mod, "repair_foundry", broken_repair)
    runner = EndsBeforeRegister(deps, cid, at=2)
    with pytest.raises(activities.ConsentEnded):
        assess_credit(with_deps(deps, agents=runner), payload)
    assert "foundry_repair_deferred RuntimeError" in caplog.text
    assert "fence_release_deferred" not in caplog.text and "synthetic-repair-body" not in caplog.text
    c = stored_consent(deps, cid)
    assert c["assessment_runs"] == [] and c["foundry_repair_pending"]


def test_register_targets_is_idempotent_and_refuses_ended_consent(deps):
    deps.store.upsert("consents", {"id": "c1", "status": "granted", "foundry_containers": [{"id": "k", "deleted": True}]})
    activities._register_targets(deps, "c1", "a", ["k", "n"])
    activities._register_targets(deps, "c1", "a", ["k", "n"])
    doc = stored_consent(deps, "c1")
    assert doc["foundry_conversations"] == ["a"]
    assert doc["foundry_containers"] == [{"id": "k", "deleted": True}, {"id": "n", "deleted": False}]
    end_consent(deps, "c1")
    etag = deps.store.etags[("consents", "c1")]
    with pytest.raises(activities.ConsentEnded):
        activities._register_targets(deps, "c1", "b", ["m"])
    assert deps.store.etags[("consents", "c1")] == etag
    with pytest.raises(activities.ConsentEnded):
        activities._register_targets(deps, "missing", "b", [])


def test_agent_settings_disabled_without_endpoints():
    assert agent_settings({}, lambda scope: "t") == {}


def test_agent_settings_builds_agents_decider_and_models():
    scopes = []
    env = {
        "AI_PROJECT_ENDPOINT": "https://ais.services.ai.azure.com/api/projects/p",
        "AI_ACCOUNT_ENDPOINT": "https://ais.services.ai.azure.com",
        "DECISION_DEPLOYMENT": "decision-1",
        "ANALYST_MODEL": "gpt-x",
        "GRIEVANCE_MODEL": "unused",
        "DATA_ASSEMBLY_MODEL": "unused",
    }
    settings = agent_settings(env, lambda scope: scopes.append(scope) or "t")
    assert isinstance(settings["decider"], DecisionClient)
    assert settings["agents"] is not None
    assert (settings["analyst_model"], settings["reviewer_model"]) == ("gpt-x", "gpt-5.6-luna")
    assert settings["notice_model"] == "gpt-5.6-luna"
    assert "grievance_model" not in settings and "data_assembly_model" not in settings
    assert settings["ew_model"] == Deps.ew_model and settings["collections_model"] == Deps.collections_model
    assert settings["translate_model"] == "gpt-6-luna" and settings["translator"] is not None
    assert agent_settings({**env, "TRANSLATE_MODEL": "gpt-y"}, lambda scope: "t")["translate_model"] == "gpt-y"
    assert settings["classifier_model"] == "gpt-5.6-luna"
    assert agent_settings({**env, "CLASSIFIER_MODEL": "gpt-z"}, lambda scope: "t")["classifier_model"] == "gpt-z"


def test_agent_settings_routes_via_gateway():
    env = {
        "AI_PROJECT_ENDPOINT": "https://ais.services.ai.azure.com/api/projects/p",
        "AI_ACCOUNT_ENDPOINT": "https://ais.services.ai.azure.com",
        "DECISION_DEPLOYMENT": "decision-1",
        "AI_GATEWAY": "apim",
        "AI_GATEWAY_URL": "https://apim-x.azure-api.net",
    }
    settings = agent_settings(env, lambda scope: "t")
    assert isinstance(settings["agents"], GatewayRunner)
    assert settings["decider"]._url == "https://apim-x.azure-api.net/decision/providers/microsoft/v1/systemone"


def test_agent_settings_gateway_off_calls_directly():
    env = {
        "AI_PROJECT_ENDPOINT": "https://ais.services.ai.azure.com/api/projects/p",
        "AI_ACCOUNT_ENDPOINT": "https://ais.services.ai.azure.com",
        "DECISION_DEPLOYMENT": "decision-1",
        "AI_GATEWAY": "off",
        "AI_GATEWAY_URL": "https://apim-x.azure-api.net",
    }
    settings = agent_settings(env, lambda scope: "t")
    assert isinstance(settings["agents"], FoundryAgents)
    assert settings["decider"]._url == "https://ais.services.ai.azure.com/providers/microsoft/v1/systemone"


def test_request_consent_schedules_lifecycle(deps):
    consent = consent_for(deps)
    assert not deps.queue.sent  # 수명주기 큐는 없다. 동의 문서의 lifecycle이 타이머다.
    doc = deps.store.read("consents", consent["consent_id"], consent["consent_id"])
    assert doc["lifecycle"] == new_lifecycle(datetime.fromisoformat(consent["expires_at"]))
    assert "lifecycle_error" not in doc and doc["status"] == "granted"


def test_request_consent_without_queue_still_schedules_lifecycle(deps):
    d = with_deps(deps, queue=None)
    consent = consent_for(d)
    doc = d.store.read("consents", consent["consent_id"], consent["consent_id"])
    assert doc["lifecycle"]["state"] == "waiting" and "lifecycle_error" not in doc


def fail_lifecycle_write(monkeypatch, store):
    """수명주기를 담은 동의 문서 쓰기만 실패시킨다(무효 처리 기록은 남는다)."""
    write = store.upsert

    def upsert(container, document):
        if container == "consents" and "lifecycle" in document:
            raise RuntimeError("cosmos down")
        write(container, document)

    monkeypatch.setattr(store, "upsert", upsert)


def test_request_consent_fails_closed_when_lifecycle_cannot_be_scheduled(deps, monkeypatch):
    d = deps
    fail_lifecycle_write(monkeypatch, d.store)
    with pytest.raises(RuntimeError, match="cosmos down"):
        consent_for(d)
    ((_, doc),) = [(k, v) for k, v in d.store.docs.items() if k[0] == "consents"]
    assert doc["status"] == "void" and "cosmos down" in doc["lifecycle_error"] and "lifecycle" not in doc
    # 재시도가 새 동의를 만들므로 버린 동의는 제공기관에서 철회하고 원천 컨테이너도 지운다.
    assert doc["void_cleanup"] == {"provider": "revoked", "raw": "absent"}
    with pytest.raises(SourceError) as err:
        d.mock.reissue_token(doc["consent_id"], doc["scopes"])
    assert err.value.status == 401


def test_request_consent_does_not_publish_when_lifecycle_fails(deps, monkeypatch):
    fail_lifecycle_write(monkeypatch, deps.store)
    with pytest.raises(RuntimeError, match="cosmos down"):
        consent_for(deps)
    assert not deps.events.sent


def test_request_consent_cleans_up_when_raw_container_fails(deps, monkeypatch):
    def broken(container):
        raise RuntimeError("blob down")

    monkeypatch.setattr(deps.raw, "open_container", broken)
    with pytest.raises(RuntimeError, match="blob down"):
        consent_for(deps)
    ((_, doc),) = [(k, v) for k, v in deps.store.docs.items() if k[0] == "consents"]
    assert doc["status"] == "void" and "blob down" in doc["lifecycle_error"]
    assert doc["void_cleanup"]["provider"] == "revoked"
    assert not deps.events.sent


def test_request_consent_revokes_once_when_lifecycle_write_fails(deps, monkeypatch):
    d = deps
    fail_lifecycle_write(monkeypatch, d.store)
    calls = []
    revoke = d.mock.revoke
    monkeypatch.setattr(d.mock, "revoke", lambda cid: calls.append(cid) or revoke(cid))
    with pytest.raises(RuntimeError):
        consent_for(d)
    assert len(calls) == 1

def test_update_doc_retries_on_etag_conflict(deps):
    deps.store.upsert("consents", {"id": "c1", "n": 0})
    deps.store.conflicts = 2
    doc = update_doc(deps.store, "consents", "c1", "c1", lambda d: d.update(n=d["n"] + 1))
    assert doc["n"] == 1 and deps.store.read("consents", "c1", "c1")["n"] == 1
    assert update_doc(deps.store, "consents", "zz", "zz", lambda d: None) is None
    deps.store.conflicts = 10
    with pytest.raises(Conflict):
        update_doc(deps.store, "consents", "c1", "c1", lambda d: d.update(n=5), attempts=3)


def test_update_doc_skips_write_when_mutate_returns_false(deps):
    deps.store.upsert("consents", {"id": "c1", "n": 0})
    before = deps.store.etags[("consents", "c1")]
    update_doc(deps.store, "consents", "c1", "c1", lambda d: False)
    assert deps.store.etags[("consents", "c1")] == before


class CleanupRunner:
    def __init__(self):
        self.deleted_conversations, self.deleted_containers = [], []

    def delete_conversation(self, conversation_id):
        self.deleted_conversations.append(conversation_id)
        return "deleted"

    def delete_container(self, container_id):
        self.deleted_containers.append(container_id)
        return True

    def conversation_exists(self, conversation_id):
        return False


def test_remember_foundry_on_ended_consent_deletes_immediately(deps):
    from tests.orchestrator.test_consent_lifecycle import MemoryStore as LifecycleStore
    runner = CleanupRunner()
    d = with_deps(deps, agents=runner, store=LifecycleStore())
    cid = consent_for(d)["consent_id"]
    update_doc(d.store, "consents", cid, cid, lambda doc: doc.update(status="revoked"))
    _remember_foundry(d, cid, ["conv_late"], [{"id": "cntr_late", "deleted": False}])
    doc = d.store.read("consents", cid, cid)
    assert runner.deleted_conversations == ["conv_late"] and runner.deleted_containers == ["cntr_late"]
    proof = d.store.read("deletion_proofs", cid, cid)
    assert doc["deletion_complete"] and proof["complete"]
    assert {(i["kind"], i["target"]) for i in proof["items"] if i["verified"]} >= {
        ("conversation", "conv_late"), ("container", "cntr_late")}


def test_remember_foundry_on_live_consent_appends(deps):
    deps.store.upsert("consents", {"id": "c1", "consent_id": "c1", "status": "granted", "foundry_conversations": ["a"]})
    _remember_foundry(deps, "c1", ["a", "b"], [{"id": "k", "deleted": True}])
    doc = deps.store.read("consents", "c1", "c1")
    assert doc["foundry_conversations"] == ["a", "b"] and doc["foundry_containers"] == [{"id": "k", "deleted": True}]


def test_mock_revoke(mock_client, deps):
    consent = consent_for(deps)
    api = HttpMockApi(client=mock_client)
    assert api.revoke(consent["consent_id"]) == "revoked"
    with pytest.raises(SourceError):
        api.fetch("profile", consent["token"])
    assert api.revoke("unknown") == "absent"
