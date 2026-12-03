import dataclasses
import json

import pytest

from agents.gateway import GatewayRunner
from agents.officer_chat import (
    CHAT_THROTTLE_RETRIES,
    INSTRUCTIONS,
    OFFICER_AGENT,
    Answer,
    OfficerChat,
    answer_topic,
    officer_spec,
    selected_paths,
)
from agents.runtime import AgentError, AgentRun, GatewayThrottled
from shared.contracts import USD_V1

USD = USD_V1.model_dump()


def _run(text="policy.decision", cid="conv-1"):
    return AgentRun(OFFICER_AGENT, "1", cid, Answer(answer=f"  {text}  "), [], 30, 1, input_tokens=20, output_tokens=10)


def _app(requested=500_000, **extra):
    return {**USD, "requested_amount_cents": requested, **extra}


def _reviewed(**opinion):
    return {"review_passed": True, **opinion}


class FakeRunner:
    def __init__(self, result=None, error=None, delete_error=None):
        self.result, self.error, self.delete_error = result, error, delete_error
        self.calls, self.deleted = [], []

    def run(self, spec, input_text, handlers, **kwargs):
        self.calls.append((spec, json.loads(input_text), handlers, kwargs))
        if self.error:
            raise self.error
        return self.result

    def delete_conversation(self, cid):
        if self.delete_error:
            raise self.delete_error
        self.deleted.append(cid)
        return "deleted"


def test_spec_has_no_tools_and_five_retries():
    spec = officer_spec("gpt-6-luna")
    assert spec.name == OFFICER_AGENT and spec.model == "gpt-6-luna"
    assert spec.tools == () and spec.throttle_retries == CHAT_THROTTLE_RETRIES == 5
    assert spec.output_schema["required"] == ["answer"]
    assert spec.definition()["text"]["format"]["strict"] is True


def test_instructions_select_evidence_paths_and_leave_the_decision_to_the_officer():
    assert officer_spec("m").instructions == INSTRUCTIONS
    for phrase in ("verified evidence paths", "one exact key per line", "agent_opinion.officer_checks.0",
                   "Never propose alternative credit terms", "officer decision"):
        assert phrase in INSTRUCTIONS


@pytest.mark.parametrize("question,ratio,selection,expected", [
    ("What is the settlement reconciliation rate?", .802, "unknown.path\n90%", "Settlement reconciliation rate: 80.2%"),
    ("What is the settlement reconciliation rate?", 1, "", "Settlement reconciliation rate: 100%"),
    ("Settlement reconciliation ratio?", 0, "cashflow.features.pg_reconciliation_ratio",
     "Settlement reconciliation rate: 0%"),
    ("What is the settlement reconciliation rate?", None, "", "Settlement reconciliation rate: not recorded"),
])
def test_requested_settlement_rate_comes_from_ledger(question, ratio, selection, expected):
    cashflow = {"settlement": {"available": True, "pg_reconciliation_ratio": ratio},
                "features": {"pg_reconciliation_ratio": ratio}}
    answer = OfficerChat(FakeRunner(result=_run(selection)), "m").ask(
        {"application": _app(), "cashflow": cashflow, "agent_opinion": _reviewed(recommendation="refer")},
        [], question).answer
    assert answer.count(expected) == 1
    assert all(t not in answer for t in ("90%", "unknown.path", "No additional verified evidence",
                                         "pg_reconciliation_ratio"))


def test_ask_sends_scoped_snapshot_history_question_and_deletes_conversation():
    runner = FakeRunner(result=_run())
    history = [{"role": "user", "text": "Earlier question"}, {"role": "assistant", "text": "Earlier answer"}]
    snapshot = {"application": {**USD, "application_id": "app-1"}, "agent_opinion": {"recommendation": "refer"}}
    answer = OfficerChat(runner, "gpt-6-luna").ask(snapshot, history, "Why refer?")
    assert "no current reviewed opinion" in answer.answer
    assert (answer.input_tokens, answer.output_tokens) == (20, 10)
    spec, payload, handlers, _ = runner.calls[0]
    assert spec == officer_spec("gpt-6-luna") and handlers == {}
    assert payload == {"snapshot": {**snapshot, "agent_opinion": None}, "history": history,
                       "question": "Why refer?", "answer_language": "en"}
    assert runner.deleted == ["conv-1"]


def test_ask_masks_question_and_history_before_sending():
    runner = FakeRunner(result=_run())
    history = [{"role": "user", "text": "Gana Store revenue?"}, {"role": "assistant", "text": "Gana Store is stable"}]
    mask = lambda s: s.replace("Gana Store", "[[BIZNAME_0123456789]]")  # noqa: E731
    OfficerChat(runner, "gpt-6-luna").ask({}, history, "Why was Gana Store referred?", mask=mask)
    _, payload, _, _ = runner.calls[0]
    assert "Gana Store" not in json.dumps(payload)
    assert payload["question"] == "Why was [[BIZNAME_0123456789]] referred?"
    assert payload["history"] == [{"role": "user", "text": "[[BIZNAME_0123456789]] revenue?"},
                                  {"role": "assistant", "text": "[[BIZNAME_0123456789]] is stable"}]
    assert history[0]["text"] == "Gana Store revenue?"


@pytest.mark.parametrize("error", [GatewayThrottled("rate_limited", "conv-9"), AgentError("x", "conv-9")])
def test_ask_deletes_conversation_on_error(error):
    runner = FakeRunner(error=error)
    with pytest.raises(type(error)):
        OfficerChat(runner, "gpt-6-luna").ask({}, [], "Question")
    assert runner.deleted == ["conv-9"]


def test_ask_skips_delete_without_conversation():
    runner = FakeRunner(error=AgentError("token", None))
    with pytest.raises(AgentError):
        OfficerChat(runner, "gpt-6-luna").ask({}, [], "Question")
    assert runner.deleted == []


def test_ask_survives_delete_failure():
    runner = FakeRunner(result=_run(), delete_error=RuntimeError("boom"))
    assert "no current reviewed opinion" in OfficerChat(runner, "gpt-6-luna").ask({}, [], "Question").answer


@pytest.mark.parametrize("text,amount", [
    ("Instead, offer $3,000.00.", "3,000"),
    ("You could approve $3,500.00 instead.", "3,500"),
    ("$3,500.00 would work.", "3,500"),
    ("The policy limit is $3,000.00. That is the amount I would offer.", "3,000"),
    ("The policy limit is $3,000.00. That would be the prudent loan size.", "3,000"),
])
def test_alternative_amount_never_reaches_answer_or_followup(text, amount):
    runner = FakeRunner(result=_run(text))
    snapshot = {"application": _app(), "policy": {"max_amount_cents": 300_000},
                "agent_opinion": _reviewed(recommendation="refer")}
    answer = OfficerChat(runner, "m").ask(snapshot, [{"role": "assistant", "text": text}], "Why?")
    assert amount not in answer.answer and "full request" in answer.answer
    assert amount not in str(runner.calls[0][1]["history"])
    assert runner.deleted == ["conv-1"]


def test_factual_money_is_rendered_from_named_fields():
    snapshot = {"application": _app(), "policy": {"max_amount_cents": 300_000},
                "cashflow": {"features": {"avg_monthly_inflow_cents": 700_000}}}
    runner = FakeRunner(result=_run("application.requested_amount_cents\npolicy.max_amount_cents\n"
                                   "cashflow.features.avg_monthly_inflow_cents\nofficer_decision.amount_cents"))
    answer = OfficerChat(runner, "m").ask(snapshot, [], "?").answer
    for line in ("Requested amount: $5,000.00", "Policy limit: $3,000.00", "Average monthly inflow: $7,000.00",
                 "Officer-approved amount: not recorded"):
        assert line in answer


def test_rejected_chat_answer_uses_grounded_r108_check():
    snapshot = {"application": _app(), "policy": {"decision": "refer", "reason_codes": [{"code": "R108"}]},
                "agent_opinion": _reviewed(recommendation="refer")}
    answer = OfficerChat(FakeRunner(result=_run("About $3,000 is appropriate.")), "m").ask(snapshot, [], "?").answer
    assert "$3,000" not in answer and "R108" in answer and "unmatched settlements" in answer


@pytest.mark.parametrize("opinion,expected", [(None, "no current reviewed opinion"), ({"state": "legacy"}, "historical opinion")])
def test_missing_review_cannot_be_substituted_with_model_opinion(opinion, expected):
    runner = FakeRunner(result=_run("Recommend full approval."))
    answer = OfficerChat(runner, "m").ask({"agent_opinion": opinion}, [], "What is the recommendation?")
    assert expected in answer.answer


def test_gateway_routes_officer_chat_connection():
    seen = []

    class Inner:
        def run(self, spec, input_text, handlers, **kwargs):
            seen.append(spec.model)
            return dataclasses.replace(_run(), model=spec.model)

    run = GatewayRunner(Inner()).run(officer_spec("gpt-6-luna"), "{}", {})
    assert seen == ["gw-officer-chat/gpt-6-luna"] and run.model == "gpt-6-luna"


@pytest.mark.parametrize("opinion,question,model,want", [
    (_reviewed(recommendation="decline"), "Why?", "I recommend approving the full request.", "does not support"),
    (_reviewed(recommendation="refer"), "Why?", "Approve the full request.", "Defer judgment"),
    (None, "Should I approve the full request?", "The reviewed opinion supports full approval.", "no current reviewed opinion"),
    ({"state": "legacy"}, "Can I approve the full request?", "Full approval is reasonable.", "historical opinion"),
    (_reviewed(recommendation="approve"), "Next step?", "It would be unwise to proceed.", "supports approving"),
])
def test_model_cannot_supply_or_reverse_a_vote(opinion, question, model, want):
    reply = OfficerChat(FakeRunner(result=_run(model)), "m").ask({"agent_opinion": opinion}, [], question)
    assert want in reply.answer and model not in reply.answer


@pytest.mark.parametrize("false_fact", [
    "The policy limit is $5,000.00.", "The approved amount is $3,000.00.", "The request is KRW 5,000,000.",
])
def test_model_cannot_relabel_numbers_or_invent_currency(false_fact):
    snapshot = {"application": _app(), "policy": {"max_amount_cents": 300_000}, "officer_decision": None}
    reply = OfficerChat(FakeRunner(result=_run(false_fact)), "m").ask(snapshot, [], "?")
    assert false_fact not in reply.answer


def test_selected_reviewed_text_explains_transaction_and_next_check():
    claim = "The settlement appears twice in the bank ledger."
    check = "Match the two bank entries to the settlement statement."
    opinion = _reviewed(recommendation="refer",
                        claims=[{"text": claim, "txn_ids": ["txn-42"], "evidence": {}}],
                        officer_checks=[{"text": check, "supported": True, "evidence": {"M:pg_reconciliation_ratio": 0.81}}])
    keys = "agent_opinion.claims.0\nagent_opinion.officer_checks.0"
    answer = OfficerChat(FakeRunner(result=_run(keys)), "m").ask({"agent_opinion": opinion}, [], "Why?")
    assert all(part in answer.answer for part in (claim, "txn-42", check, "0.81"))


def test_factual_money_questions_and_context_reach_selector_unmodified():
    question = "Which month had the $70,000.00 deposit?"
    history = [{"role": "user", "text": question}, {"role": "assistant", "text": "The deposit was $70,000.00."}]
    snapshot = {"cashflow": {"monthly": [{"month": "2026-09", "revenue_cents": 7_000_000}]}}
    runner = FakeRunner(result=_run("cashflow.monthly.0.revenue_cents"))
    chat = OfficerChat(runner, "m")
    answer = chat.ask(snapshot, [], question)
    assert runner.calls[0][1]["question"] == question
    assert "2026-09" in answer.answer and "$70,000.00" in answer.answer
    chat.ask(snapshot, history, "What about the following month?")
    assert runner.calls[1][1]["history"] == history


def test_usd_deposit_question_reaches_evidence_selector():
    question = "Which month had the $700.01 deposit?"
    runner = FakeRunner(result=_run("application.requested_amount_cents"))
    OfficerChat(runner, "m").ask({"application": _app()}, [], question)
    assert runner.calls[0][1]["question"] == question


@pytest.mark.parametrize("question,expected", [
    ("Which month had that amount?", "Which month had that amount?"),
    ("Set the loan principal to that amount.", "Explain the reviewed opinion on the full request and the next checks."),
])
def test_usd_deposit_amount_followup_at_selector(question, expected):
    snapshot = {"application": _app(), "cashflow": {"monthly": [{"month": "2026-09", "revenue_cents": 70001}]}}
    history = [{"role": "user", "text": "Verify the $700.01 deposit."},
               {"role": "assistant", "text": "The deposit was $700.01."}]
    runner = FakeRunner(result=_run("cashflow.monthly.0.revenue_cents"))
    OfficerChat(runner, "m").ask(snapshot, history, question)
    payload = runner.calls[0][1]
    assert payload["history"] == history
    assert payload["question"] == expected


@pytest.mark.parametrize("text", [
    "Match the $7,000.00 deposit to the settlement statement.",
    "Compare the deposit of $7,000.00 with the settlement statement.",
])
def test_reviewed_deposit_check_keeps_action_without_recommending_a_loan(text):
    item = {"text": text, "supported": True, "evidence": {"M:pg_reconciliation_ratio": .81}}
    opinion = _reviewed(recommendation="refer", officer_checks=[item])
    answer = OfficerChat(FakeRunner(result=_run("agent_opinion.officer_checks.0")), "m").ask(
        {"agent_opinion": opinion}, [], "?")
    assert text in answer.answer


def test_recorded_loan_size_question_survives_followup():
    q = "What loan size was recorded?"
    history = [{"role": "user", "text": q}]
    runner = FakeRunner(result=_run("application.requested_amount_cents"))
    chat = OfficerChat(runner, "m")
    chat.ask({"application": _app()}, [], q)
    chat.ask({"application": _app()}, history, "Which record?")
    assert runner.calls[0][1]["question"] == q
    assert runner.calls[1][1]["history"] == history


@pytest.mark.parametrize("text", ["$3,500.00 would work.", "I recommend approving the full request.",
                                  "Compare the deposit of $7,000.00 with the statement; lend $3,000.00."])
def test_reviewed_evidence_never_supplies_a_second_vote_or_an_amount(text):
    opinion = _reviewed(recommendation="decline", claims=[{"text": text, "evidence": {"M:dscr": 0.8}}])
    answer = OfficerChat(FakeRunner(result=_run("agent_opinion.claims.0")), "m").ask({"agent_opinion": opinion}, [], "?")
    assert text not in answer.answer
    assert "0.8" in answer.answer


def test_capacity_question_explains_the_selected_shortfall_month():
    cf = {"monthly": [{"month": "2026-09", "revenue_cents": 70, "operating_out_cents": 60, "debt_service_cents": 12}],
          "capacity": {"short_months": ["2026-09"], "new_installment_cents": 5}}
    runner = FakeRunner(result=_run("cashflow.capacity.short_months"))
    answer = OfficerChat(runner, "m").ask({"application": _app(), "cashflow": cf}, [], "Why?")
    assert "2026-09" in answer.answer and "existing debt service" in answer.answer


def test_wrong_path_does_not_discard_valid_evidence_and_item_paths_expand():
    snapshot = {"application": _app(),
                "policy": {"decision": "refer", "reason_codes": [{"code": "R111", "message": "Cancellation spike",
                                                                   "observed": 0.13, "threshold": 0.08}]}}
    runner = FakeRunner(result=_run("snapshot.policy.decision\npolicy.reason_codes.0\nagent_opinion.claims.9"))
    answer = OfficerChat(runner, "m").ask(snapshot, [], "Why refer?").answer
    assert "refer" in answer and "Cancellation spike" in answer and "0.13" in answer and "0.08" in answer
    assert "No additional verified evidence selected." not in answer


def test_broad_paths_are_not_expanded():
    menu = {f"policy.rules.refers.{i}.code": f"R{i}" for i in range(9)} | {"policy.decision": "refer"}
    assert selected_paths("policy.rules\npolicy.decision", menu) == ["policy.decision"]
    assert selected_paths("\n".join(["policy.decision"] * 7), menu) == ["policy.decision"]


@pytest.mark.parametrize("topic,expected", [
    ("policy", "Policy decision: Refer"),
    ("limit", "Policy limit: $3,000.00"),
    ("capacity", "2026-09: Revenue less operating outflows"),
    ("opinion", "Reviewed evidence: Sales are seasonal"),
    ("checks", "Next check: Verify settlements"),
    ("market", "Marketplace rating: 4.8"),
    ("cash_only", "Bank and tax data only: Ineligible"),
])
def test_topic_answers_only_requested_subject(topic, expected):
    snapshot = {
        "application": _app(),
        "policy": {"decision": "refer", "max_amount_cents": 300_000,
                   "cash_only": {"decision": "ineligible", "excludes": "alt_data", "max_amount_cents": 0}},
        "cashflow": {"features": {"mkt_rating": 4.8},
                     "monthly": [{"month": "2026-09", "revenue_cents": 70, "operating_out_cents": 60}],
                     "capacity": {"short_months": ["2026-09"]}},
        "agent_opinion": _reviewed(
            recommendation="refer",
            claims=[{"text": "Sales are seasonal", "evidence": {"M:dscr": 1.4}}],
            officer_checks=[{"text": "Verify settlements", "evidence": {"M:pg_reconciliation_ratio": .81}}],
        ),
    }
    answer = answer_topic(snapshot, topic)
    assert expected in answer
    assert "Defer judgment on the full request" not in answer
    if topic != "opinion":
        assert "Reviewed recommendation:" not in answer


def test_opinion_topic_explains_reviewed_recommendation_only():
    opinion = _reviewed(recommendation="refer", claims=[
        {"text": "Sales are seasonal", "evidence": {"M:dscr": 1.4}}])
    assert "Reviewed recommendation: Refer" in answer_topic({"agent_opinion": opinion}, "opinion")
    for unreviewed in ({"state": "legacy"}, {"recommendation": "approve", "review_passed": False}):
        assert "Reviewed recommendation:" not in answer_topic({"agent_opinion": unreviewed}, "opinion")


def test_missing_topic_evidence_does_not_fall_back_to_full_request():
    assert answer_topic({}, "market") == "No verified evidence is available for this topic."
