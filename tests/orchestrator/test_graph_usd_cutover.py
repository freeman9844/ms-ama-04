"""오프라인 전환 리허설을 전이 함수로: 실제 HTTP·큐 계약, 클라우드·전달 없음.

Durable 진입점(handle_start/handle_decision) 대신 같은 메시지 검증을 거쳐 전이 함수 드라이버 흉내로 돌린다.
"""
import json
from dataclasses import replace
from functools import partial

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agents.runtime import AgentRun
from agents.underwriting import ANALYST_AGENT, REVIEWER_AGENT
from consolepreview.fixtures import build_deps
from console.app import create_app as console_app
from journey.activities import ACTIVITIES
from journey.adapters import HttpPolicyApi
from journey.graph import Event, transition
from journey.metering import STEPS, run_metered
from journey.models import OfficerMessage, UsdOfficerDecision, UsdStartRequest
from journey.monitoring import handle_replay, handle_restructure_decision
from mockapis.app import create_app as mock_app
from mockapis.demo import FlowStore
from policy.app import create_app as policy_app
from shared.contracts import USD_V1
from tests.console.test_usd_views import state, token
from tests.orchestrator.graph_driver import acts as stub_acts
from tests.orchestrator.graph_driver import drive
from tests.orchestrator.test_monitoring_handlers import NOW, SECRET, Outbox, make_deps, pump


class ScriptedReview:
    def run(self, spec, text, handlers, *, register=None):
        if register is not None:
            register("offline-" + spec.name, [])
        if spec.name == ANALYST_AGENT:
            evidence = handlers["get_metrics"]({})
            key = "M:pg_reconciliation_ratio"
            value = evidence["metrics"][key]
            outcome = evidence["policy"]["decision"]
            rec = {"eligible": "approve", "ineligible": "decline", "refer": "refer"}[outcome]
            output = dict(recommendation=rec, approval_score={"approve": 85, "refer": 55, "decline": 20}[rec],
                          summary="Review the settlement record.", counterfactuals=[], officer_checks=[],
                          claims=[dict(text=f"Settlement reconciliation ratio: {value}.", metric_ids=[key], txn_ids=[])])
        else:
            assert spec.name == REVIEWER_AGENT
            output = dict(summary_supported=True, score_supported=True,
                          verdicts=[dict(claim_index=0, supported=True, reason="Verified.")],
                          check_verdicts=[], feedback="")
        return AgentRun(spec.name, "1", "offline-" + spec.name, spec.output_model.model_validate(output), [], 1, 1)


def test_native_decline_with_principal_rejected_at_queue_and_projection():
    from opsmetrics.insights import decision_funnel
    from opsmetrics.projection import project
    from journey.validation import validate_officer_decision

    bad = dict(USD_V1.model_dump(), decision="decline", reason="Reviewed.", officer_id="officer", amount_cents=500000)
    OfficerMessage.model_validate(dict(application_id="app-1", decision=bad))
    with pytest.raises(ValidationError):
        UsdOfficerDecision.model_validate(bad)
    assert validate_officer_decision(bad, None)[0] is None
    # 큐 검증을 지나 들어오더라도 전이 함수는 기록만 하고 대기를 이어 간다.
    doc, _ = drive(dict(USD_V1.model_dump(), application_id="app-1", applicant_id="seller-dailylook-01",
                        requested_amount_cents=500000, requested_tenor_months=6), stub_acts())
    step = transition(doc, Event("officer_decision", payload=bad), NOW)
    assert step.commands == [] and step.doc["status"] == "awaiting_officer"
    assert [a["error"] for a in step.doc["decision_attempts"]] == ["invalid_payload"]
    row = project(dict(USD_V1.model_dump(), officer_decision=bad))
    assert row["approved_amount_cents"] is None and decision_funnel([row])["overrides"]["approved"] == 0


@pytest.mark.parametrize("seller,policy,codes,decision", [
    ("seller-bakery-20", "eligible", [], "approve"),
    ("seller-petfood-07", "ineligible", ["R003"], "decline"),
    ("seller-knitroom-04", "refer", ["R107", "S001"], None),
    ("seller-dailylook-01", "eligible", [], "approve"),
])
def test_four_seller_cutover(seller, policy, codes, decision):
    now = NOW.replace(day=24)
    outbox = Outbox()
    worker = make_deps(mock_app(FlowStore(now.date()), SECRET, lambda: now), outbox)
    worker = replace(worker, policy=HttpPolicyApi(client=TestClient(policy_app())), clock=lambda: now)
    app_id = "rehearsal-" + seller
    ui = build_deps()
    ui.clock, ui.new_application_id = lambda: now, lambda: app_id
    ui.raw, ui.usd_origination_enabled = worker.raw, True
    client = TestClient(console_app(ui), follow_redirects=False)
    csrf = token(client.get("/apply", params={"applicant_id": seller}).text)
    form = dict(applicant_id=seller, csrf=csrf, requested_amount_usd="5000.00", requested_tenor_months="6",
                consent_account="on", consent_tax="on", consent_pg="on")
    assert client.post("/apply", data=form).status_code == 303
    (queue, start), = ui.queue.sent
    assert queue == "applications-start" and start["application_id"] == app_id
    ui.usd_origination_enabled = False
    assert client.post("/apply", data=form).status_code == 503 and len(ui.queue.sent) == 1
    UsdStartRequest.model_validate(start)

    def officer_event():
        doc = worker.store.read("applications", app_id, app_id)
        assert doc["policy"], doc["flags"]
        assert doc["status"] == "awaiting_officer" and doc["policy"]["decision"] == policy
        assert sorted(r["code"] for r in doc["policy"]["reason_codes"]) == codes
        assert doc["assessment"]["review"]["passed"] and doc["assessment"]["claims"][0]["text"].isascii()
        assert doc["requested_amount_cents"] == 500000 and doc["requested_tenor_months"] == 6
        transactions = worker.raw.get_json("consent-" + doc["consent"]["consent_id"], "transactions.json")
        assert transactions and all("amount_cents" in t and t["description"].isascii() for t in transactions)
        ui.store.docs[app_id] = doc
        detail = client.get("/applications/" + app_id).text
        assert "$5000" in detail and "Settlement reconciliation ratio" in detail
        if decision is None:
            return None
        response = client.post(f"/applications/{app_id}/decision", data=dict(csrf=token(detail), state=state(detail),
                               decision=decision, amount_usd="5000" if decision == "approve" else "", reason="Reviewed."))
        assert response.status_code == 202
        queue, msg = ui.queue.sent[-1]
        assert queue == "officer-decisions"
        msg = OfficerMessage.model_validate(msg)
        UsdOfficerDecision.model_validate(msg.decision)
        return ("event", msg.decision)

    review = replace(worker, agents=ScriptedReview())
    acts = {k: partial(run_metered, k, f, review if k == "assess_credit" else worker)
            if k in STEPS else partial(f, worker) for k, f in ACTIVITIES.items()}

    def save(doc):
        acts["save_document"]({"container": "applications", "document": doc})

    drive(start, acts, start=now, on_wait=officer_event, on_save=save)
    doc = worker.store.read("applications", app_id, app_id)
    ui.store.docs[app_id] = doc
    assert doc["status"] == {None: "awaiting_officer", "approve": "approved", "decline": "declined"}[decision]
    assert app_id in client.get("/").text and client.get("/legacy").status_code == 404
    assert "$5000" in client.get("/apply/" + app_id).text
    loan = worker.store.read("loans", app_id, app_id)
    if decision != "approve":
        assert not loan and not (doc.get("officer_decision") or {}).get("amount_cents")
        return
    assert loan["amount_cents"] == doc["officer_decision"]["amount_cents"] == 500000
    ui.monitoring.loans[app_id] = loan
    assert client.post(f"/loans/{app_id}/replay", data={"csrf": csrf}).status_code == 202
    queue, msg = ui.queue.sent[-1]
    assert queue == "monitoring-replay" and handle_replay(worker, json.dumps(msg))
    pump(worker, outbox)
    bakery = seller == "seller-bakery-20"
    if not bakery:  # 폴백도 스펙 §5.4대로 높음 다음 주(8주)에 상환 플랜을 제안한다. 유지로 답하고 이어 간다.
        loan = worker.store.read("loans", app_id, app_id)
        assert (loan["monitoring"]["status"], loan["monitoring"]["holds"]) == ("awaiting_customer", ["customer_response"])
        assert handle_restructure_decision(worker, json.dumps(dict(USD_V1.model_dump(), kind="plan_choice", loan_id=app_id,
                                                                   offer_id=loan["repayment"]["offer"]["offer_id"],
                                                                   option="keep")))
        assert worker.store.read("loans", app_id, app_id)["monitoring"]["status"] == "awaiting_resume"
        assert handle_replay(worker, json.dumps(dict(msg, action="resume", replay_id=loan["monitoring"]["replay_id"])))
        pump(worker, outbox)
    loan = worker.store.read("loans", app_id, app_id)
    schedule = loan["repayment"]["schedule"]
    assert [i["amount_cents"] for i in schedule] == [83333] * 5 + [83335]
    assert sum(i["paid_cents"] for i in schedule) == (500000 if bakery else 166666)
    assert loan["monitoring"]["processed_week"] == (26 if bakery else 13)
    assert loan["monitoring"]["status"] == ("completed" if bakery else "paused")
    if not bakery:
        assert loan["monitoring"]["holds"] == ["collections_proposal"]
