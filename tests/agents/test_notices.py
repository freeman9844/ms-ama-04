import pytest

from agents.notices import (
    CONSENT_NOTICE_AGENT,
    Draft,
    check_grievance_reply,
    check_notice,
    consent_facts,
    grievance_facts,
    template_grievance_reply,
    write_grievance_reply,
    write_notice,
)
from agents.runtime import AgentError, AgentRun
from shared.contracts import USD_V1

USD = USD_V1.model_dump()
CONSENT = {
    **USD,
    "consent_id": "c1",
    "purpose": "working capital underwriting",
    "scopes": ["account", "tax", "pg"],
    "expires_at": "2027-01-31T09:00:00+09:00",
}
PROOF = {
    "id": "c1",
    "reason": "revoked",
    "deleted_at": "2026-11-03T10:00:00+09:00",
    "items": [{}, {}, {}],
    "manifest": [{"name": "a.json"}, {"name": "b.json"}, {"name": "c.json"}, {"name": "d.json"}],
}


class FakeRunner:
    def __init__(self, draft=None, error=None):
        self.draft, self.error = draft, error
        self.calls, self.deleted = [], []

    def run(self, spec, input_text, handlers):
        self.calls.append((spec, input_text, handlers))
        if self.error:
            raise AgentError(self.error, "conv_err")
        return AgentRun(spec.name, "1", "conv_1", self.draft, [], 42, 0)

    def delete_container(self, container_id):
        return True

    def delete_conversation(self, conversation_id):
        self.deleted.append(conversation_id)
        return "deleted"


def renewal_facts():
    return consent_facts("renewal", CONSENT)


def good_renewal():
    return Draft(
        title="Consent expiring",
        body="Your consent to share bank transactions, tax filings, payment settlements ends on 2027-01-31. "
        "To stop sharing now, open Consent management > Revoke consent.",
    )


def test_renewal_facts_have_labels_and_no_identifiers():
    facts = renewal_facts()
    assert facts["expires_on"] == "2027-01-31" and facts["product_version"] == USD["product_version"]
    assert facts["scopes"] == ["bank transactions", "tax filings", "payment settlements"]
    assert "applicant_id" not in facts and "consent_id" not in facts


@pytest.mark.parametrize("call", [
    lambda: consent_facts("renewal", {k: v for k, v in CONSENT.items() if k not in USD}),
    lambda: check_notice({"kind": "renewal"}, good_renewal()),
    lambda: grievance_facts({"policy": {}}, {"outcome": "uphold", "reason": "r"}),
])
def test_non_usd_records_are_rejected(call):
    with pytest.raises(ValueError, match="USD product"):
        call()


def test_check_notice_requires_date_scopes_and_revoke_path():
    facts = renewal_facts()
    assert check_notice(facts, good_renewal()) == []
    missing = Draft(title="Notice", body="Your consent ends soon. Open Consent management > Revoke consent.")
    assert check_notice(facts, missing)
    fee = Draft(title="Notice", body=good_renewal().body + " A $300.00 fee applies.")
    assert check_notice(facts, fee)


def test_write_notice_uses_agent_and_deletes_conversation():
    runner = FakeRunner(good_renewal())
    notice = write_notice(renewal_facts(), runner=runner, model="gpt-5.4-mini")
    assert (notice.source, notice.title, notice.issues) == ("agent", "Consent expiring", [])
    spec, text, handlers = runner.calls[0]
    assert spec.name == CONSENT_NOTICE_AGENT and spec.tools == () and handlers == {}
    assert "2027-01-31" in text
    assert runner.deleted == ["conv_1"]
    assert notice.record["conversations"] == {"conv_1": "deleted"} and notice.record["model"] == "gpt-5.4-mini"


@pytest.mark.parametrize(
    "runner",
    [None, FakeRunner(error="model down"), FakeRunner(Draft(title="Notice", body="Your consent ends soon."))],
)
def test_write_notice_falls_back_to_template(runner):
    facts = renewal_facts()
    notice = write_notice(facts, runner=runner, model="m")
    assert notice.source == "template"
    assert check_notice(facts, Draft(title=notice.title, body=notice.body)) == []
    if runner is None:
        assert notice.record == {"error": "agents_disabled"}
    elif runner.error:
        assert runner.deleted == ["conv_err"] and notice.record["error"] == "notice_agent_unavailable"
    else:
        assert notice.issues and runner.deleted == ["conv_1"]


def test_deletion_notice_template_mentions_proof_reason_and_retained_record():
    facts = consent_facts("deletion", CONSENT, proof=PROOF)
    assert (facts["reason"], facts["deleted_items"], facts["deleted_files"], facts["proof_id"]) == (
        "consent withdrawal", 3, 4, "c1")
    notice = write_notice(facts, runner=None, model="m")
    assert "c1" in notice.body and "consent withdrawal" in notice.body and "decision record" in notice.body
    assert check_notice(facts, Draft(title="Deleted", body=notice.body)) == []
    assert check_notice(facts, Draft(title="Deleted", body="We deleted your data.")) != []


def test_deletion_notice_names_purpose_end_reason():
    facts = consent_facts("deletion", CONSENT, proof={**PROOF, "reason": "purpose_ended"})
    assert facts["reason"] == "end of the purpose (application closed or loan repaid)"
    body = write_notice(facts, runner=None, model="m").body
    assert facts["reason"] in body and check_notice(facts, Draft(title="Deleted", body=body)) == []


def test_deletion_check_ignores_digits_inside_proof_id():
    facts = consent_facts("deletion", CONSENT, proof={**PROOF, "id": "489ba880b39a4849a0b05c9f2557dfae"})
    body = write_notice(facts, runner=None, model="m").body
    assert check_notice(facts, Draft(title="Deleted", body=body)) == []


APPLICATION = {
    **USD,
    "application_id": "app-1",
    "requested_amount_cents": 500_000,
    "policy": {
        **USD,
        "decision": "refer",
        "reason_codes": [
            {"code": "R201", "message": "Debt service coverage is low", "field": "dscr", "observed": 1.1, "threshold": 1.25}
        ],
    },
    "officer_decision": {"decision": "decline", "officer_id": "o1", "amount_cents": None, "reason": "weak capacity"},
}


def uphold():
    return {"outcome": "uphold", "reason": "no change", "new_decision": None}


def rereview():
    return {"outcome": "rereview", "reason": "new revenue", "new_decision": "conditional", "amount_cents": 300_000}


def test_grievance_facts_come_from_record_only():
    facts = grievance_facts(APPLICATION, uphold())
    assert (facts["original_decision"], facts["outcome"]) == ("declined", "upheld")
    assert facts["reasons"] == [{"message": "Debt service coverage is low", "observed": 1.1, "threshold": 1.25}]
    assert "applicant_id" not in facts and "officer_id" not in facts
    re = grievance_facts(APPLICATION, rereview())
    assert (re["outcome"], re["new_decision"], re["amount_cents"]) == ("reviewed again", "conditionally approved", 300_000)
    with pytest.raises(ValueError, match="non-USD"):
        grievance_facts(APPLICATION, {**rereview(), "amount_krw": 1})
    with pytest.raises(ValueError, match="mismatch"):
        grievance_facts({**APPLICATION, "policy": {"decision": "refer"}}, uphold())


def test_grievance_reply_is_the_recorded_template_without_model_call(monkeypatch):
    def unexpected_run(*args, **kwargs):
        pytest.fail("Grievance replies must not run a model")

    monkeypatch.setattr("agents.agent_session._Session.run", unexpected_run)
    facts = grievance_facts(APPLICATION, rereview())
    reply = write_grievance_reply(facts)
    assert reply.source == "template" and reply.record == {}
    assert "conditionally approved" in reply.body and "$3,000.00" in reply.body
    assert check_grievance_reply(facts, template_grievance_reply(facts)) == []
    assert check_grievance_reply(facts, Draft(title="Result", body="Approved.")) != []
    up = write_grievance_reply(grievance_facts(APPLICATION, uphold()))
    assert up.source == "template" and up.record == {}
    assert "upheld" in up.body and "Debt service coverage is low" in up.body
