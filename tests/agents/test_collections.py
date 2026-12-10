import re
from datetime import date, datetime, timedelta, timezone

import pytest

from agents.collections import (
    COLLECTIONS_AGENT,
    HARDSHIP_CAUSES,
    INSTRUCTIONS,
    MAX_CONTACTS_PER_7_DAYS,
    TOOLS,
    USD_SCRIPTS,
    CollectionsContext,
    CollectionsOutput,
    RepaymentCase,
    act,
    autonomy_for,
    build_proposal,
    fair_check,
    message_issues,
    remind,
    render_script,
    settle_proposal,
    usd_text_choices,
)
from agents.runtime import AgentError, AgentRun, ToolCall
from shared.contracts import USD_V1

KST = timezone(timedelta(hours=9))
DAY = datetime(2026, 11, 10, 14, 0, tzinfo=KST)
NIGHT = datetime(2026, 11, 10, 23, 0, tzinfo=KST)
ON = date(2026, 11, 15)
MODEL = "gpt-5.4-mini"


def case(recent=None, missed_count=1):
    return RepaymentCase(case_id="rc-loan-1-i1", loan_id="loan-1", installment_no=1, due_on=ON,
                         amount_cents=28_700, missed_count=missed_count, recent_alert=recent, product=USD_V1)


def recent_alert(severity="high", summary="New high-cost repayments appeared."):
    return {"alert_id": "ew-loan-1-w02", "week": 2, "severity": severity, "summary": summary}


def ctx(c=None, contacts=(), now=DAY, mask=lambda s: s):
    return CollectionsContext(case=c or case(), contacts=list(contacts), now=now, mask=mask)


def sent(on, status="sent"):
    return {"on": on.isoformat(), "status": status, "script_id": "check_in"}


class FakeRunner:
    def __init__(self, script=(), output=None, error=None):
        self.script = list(script)
        self.output = output or {"decision": "proposed", "reason": "Proposed."}
        self.error = error
        self.outputs: list[dict] = []
        self.specs = []

    def run(self, spec, input_text, handlers):
        self.specs.append(spec)
        calls = []
        for name, args in self.script:
            out = handlers[name](dict(args))
            self.outputs.append(out)
            calls.append(ToolCall(name, args, out))
        if self.error:
            raise self.error
        return AgentRun(spec.name, "1", "conv-c", CollectionsOutput.model_validate(self.output), calls, 5, 1)

    def delete_container(self, container_id):
        return True


@pytest.mark.parametrize(
    "contacts, now, expected",
    [
        ([], DAY, None),
        ([], NIGHT, "contact_hours"),
        ([], datetime(2026, 11, 10, 22, 59, tzinfo=timezone.utc), "contact_hours"),  # KST 07:59
        ([], datetime(2026, 11, 10, 23, 0, tzinfo=timezone.utc), None),  # KST 08:00
        ([], datetime(2026, 11, 10, 21, 0, tzinfo=KST), "contact_hours"),
        ([sent(ON - timedelta(days=i % 7)) for i in range(MAX_CONTACTS_PER_7_DAYS)], DAY, "weekly_limit"),
        ([sent(ON - timedelta(days=7))] * MAX_CONTACTS_PER_7_DAYS, DAY, None),
        ([sent(ON, "deferred")] * MAX_CONTACTS_PER_7_DAYS, DAY, None),
    ],
)
def test_fair_check(contacts, now, expected):
    assert fair_check(contacts, ON, now) == expected


def test_tool_outputs_are_masked():
    alert = {**recent_alert(summary="Jane Doe sales dropped."), "private": "Jane Doe"}
    c = ctx(c=case(recent=alert), mask=lambda s: s.replace("Jane Doe", "[[PERSON_1]]"))
    got = c.get_case({})
    assert got["case_id"] == "rc-loan-1-i1" and got["installment_no"] == 1 and got["due_on"] == ON.isoformat()
    assert got["missed_count"] == 1 and got["amount_cents"] == 28_700 and got["currency"] == "USD"
    assert "Jane Doe" not in str(got) and got["recent_alert"]["severity"] == "high"
    assert "private" not in got["recent_alert"]
    assert ctx().get_case({})["recent_alert"] is None
    assert [s["script_id"] for s in c.list_scripts({})["scripts"]] == list(USD_SCRIPTS)
    assert c.get_contact_history({})["remaining_this_week"] == MAX_CONTACTS_PER_7_DAYS


def test_get_case_carries_alert_cause():
    """경보 원인은 참고 정보로 그대로 실린다. 옛 경보 문서(원인 없음)는 None·[]."""
    with_cause = {**recent_alert(), "primary_cause": "settlement_hold", "secondary_causes": ["high_cost_borrowing"]}
    got = ctx(c=case(recent=with_cause)).get_case({})["recent_alert"]
    assert got["primary_cause"] == "settlement_hold" and got["secondary_causes"] == ["high_cost_borrowing"]
    old = ctx(c=case(recent=recent_alert())).get_case({})["recent_alert"]
    assert old["primary_cause"] is None and old["secondary_causes"] == []


def test_from_doc():
    doc = {**USD_V1.model_dump(), "case_id": "rc-r-i2", "loan_id": "loan-1", "missed_count": 2, "recent_alert": None,
           "installment": {"no": 2, "due_on": "2027-01-04", "amount_cents": 28_700}}
    c = RepaymentCase.from_doc(doc)
    assert (c.case_id, c.installment_no, c.due_on, c.amount_cents, c.missed_count, c.product) == (
        "rc-r-i2", 2, date(2027, 1, 4), 28_700, 2, USD_V1)


@pytest.mark.parametrize("change", [
    {"currency": None}, {"installment": {"no": 2, "due_on": "2027-01-04", "amount_krw": 287_000}},
    {"installment": {"no": 2, "due_on": "2027-01-04", "amount_cents": 287.5}}])
def test_from_doc_rejects_docs_without_usd_cents(change):
    doc = {**USD_V1.model_dump(), "case_id": "rc-r-i2", "loan_id": "loan-1", "missed_count": 2, "recent_alert": None,
           "installment": {"no": 2, "due_on": "2027-01-04", "amount_cents": 28_700}, **change}
    with pytest.raises(ValueError):
        RepaymentCase.from_doc({k: v for k, v in doc.items() if v is not None})


def test_remind_sends_in_daytime():
    assert remind("rp-1-i1", [], ON, DAY) == {
        "ref": "rp-1-i1", "on": ON.isoformat(), "at": DAY.isoformat(), "script_id": "payment_reminder",
        "status": "sent", "reason": None, "by": "reminder"}


def test_remind_defers_at_night():
    out = remind("rp-1-i1", [], ON, NIGHT)
    assert (out["status"], out["reason"]) == ("deferred", "contact_hours")


def test_remind_respects_weekly_limit():
    full = [sent(ON - timedelta(days=i % 7)) for i in range(MAX_CONTACTS_PER_7_DAYS)]
    assert remind("rp-1-i1", full, ON, DAY)["reason"] == "weekly_limit"


@pytest.mark.parametrize("text, needle", [("", "비어"), ("가" * 301, "300자"), ("압류 예정입니다", "압류"), ("[[PERSON_1]]님", "가명")])
def test_message_issues(text, needle):
    assert any(needle in i for i in message_issues(text))


@pytest.mark.parametrize("kind", ["PERSON", "BIZNO", "PHONE", "ACCOUNT"])
def test_message_issues_flags_every_pseudonym_token_kind(kind):
    text = f"[[{kind}_0123456789]] 고객님 상환일 안내드립니다."
    assert "가명 토큰이 들어 있습니다." in message_issues(text)


def test_remind_records_custom_script_and_text():
    out = remind("rp-1-i1-e", [], ON, DAY, script_id="early_reminder", by="early_warning", text="안내")
    assert (out["script_id"], out["by"], out["text"], out["status"]) == ("early_reminder", "early_warning", "안내", "sent")


CASE = RepaymentCase(
    case_id="rc-r-i3", loan_id="loan-1", installment_no=3, due_on=date(2027, 2, 8), amount_cents=117_000,
    missed_count=2, recent_alert={"alert_id": "ew-1", "week": 9, "severity": "high", "summary": "Settlement is on hold.",
                                  "primary_cause": "settlement_hold", "check_action": "Verify the hold release date."},
    product=USD_V1,
)
DRAFT = {"script_id": "missed_payment", "hardship": None, "reason": "This is the first missed payment.", "by": "agent"}
DRAFT_HARDSHIP = {"script_id": "hardship_offer", "hardship": {"category": "revenue_shock", "note": "A settlement hold cut receipts."},
                  "reason": "Two missed payments and a settlement hold.", "by": "agent"}
P = build_proposal(CASE, DRAFT, [], DAY, [], str)
P_HARDSHIP = build_proposal(CASE, DRAFT_HARDSHIP, [], DAY, [], str)
EDIT = "Your balance is $1,170.00."
PROPOSE_HARDSHIP = {"script_id": "hardship_offer", "hardship_category": "debt_overload",
                    "hardship_note": "Several loans are being repaid together.", "reason": "Repeated missed payments."}


def make_ctx(c=None, contacts=(), now=DAY, mask=lambda s: s):
    return ctx(c=c, contacts=contacts, now=now, mask=mask)


def test_agent_cannot_send_anything():
    c = make_ctx()
    assert set(c.handlers()) == {"get_case", "get_contact_history", "list_scripts", "propose"}
    tools = {t["name"]: t for t in TOOLS}
    assert set(tools) == {"get_case", "get_contact_history", "list_scripts", "propose"}
    params = tools["propose"]["parameters"]
    assert params["required"] == ["script_id", "hardship_category", "hardship_note", "reason"] and tools["propose"]["strict"]
    assert params["properties"]["hardship_category"]["enum"] == ["revenue_shock", "illness_or_disaster", "debt_overload", ""]


def test_propose_once_and_masks_note():
    c = make_ctx(mask=lambda s: s.replace("John Kim", "[[PERSON_1]]"))
    assert c.propose({"script_id": "hardship_offer", "hardship_category": "debt_overload",
                      "hardship_note": "John Kim has overlapping loans.", "reason": "Repeated missed payments."})["accepted"]
    assert c.propose({"script_id": "missed_payment", "hardship_category": "", "hardship_note": "", "reason": "r"})["error"] == "already_proposed"
    assert c.draft["hardship"]["note"] == "[[PERSON_1]] has overlapping loans."
    assert c.draft["script_id"] == "hardship_offer" and c.draft["by"] == "agent"


def test_propose_rejects_bad_args_and_bounds_note():
    c = make_ctx()
    assert "error" in c.propose({"script_id": "nope", "hardship_category": "", "hardship_note": "", "reason": "r"})
    assert "error" in c.propose({"script_id": "missed_payment", "hardship_category": "none", "hardship_note": "", "reason": "r"})
    assert c.draft is None
    for reason in ("한국어 사유", "We will take legal action.", "Offer a new $500.00 loan."):
        assert make_ctx().propose({"script_id": "missed_payment", "hardship_category": "", "hardship_note": "",
                                   "reason": reason})["error"] == "invalid_proposal_language_or_evidence"
    assert c.propose({"script_id": "missed_payment", "hardship_category": "", "hardship_note": "무시", "reason": "r"}) == {"accepted": True}
    assert c.draft["hardship"] is None
    long = make_ctx()
    long.propose({**PROPOSE_HARDSHIP, "hardship_note": "a" * 500})
    assert len(long.draft["hardship"]["note"]) == 300


def test_rejected_propose_explains_issues_so_agent_can_retry():
    from dataclasses import replace
    c = ctx(c=replace(case(), installment_no=3))
    bad = c.propose({"script_id": "missed_payment", "hardship_category": "", "hardship_note": "",
                     "reason": "Installment 3 due 2026-11-15 is unpaid; 7 days late."})
    assert bad["error"] == "invalid_proposal_language_or_evidence" and c.draft is None
    assert "7" in bad["issues"] and "date" in bad["hint"].lower()
    assert c.propose({"script_id": "missed_payment", "hardship_category": "", "hardship_note": "",
                      "reason": "Installment 3 is the first missed payment (1 in total) with no recent alert."}) == {"accepted": True}


def test_instructions_tell_agent_to_keep_reason_free_of_uncited_figures():
    assert "dates" in INSTRUCTIONS and "call propose again" in INSTRUCTIONS


def test_tool_outputs_mask_check_action():
    alert = {**recent_alert(), "check_action": "Check Jane Doe transactions."}
    got = make_ctx(c=case(recent=alert), mask=lambda s: s.replace("Jane Doe", "[[PERSON_1]]")).get_case({})
    assert "Jane Doe" not in str(got)


def test_agent_proposes_and_decision_comes_from_draft():
    runner = FakeRunner(script=[("propose", PROPOSE_HARDSHIP)], output={"decision": "none", "reason": "Unchecked model text."})
    result = act(ctx(), runner=runner, model=MODEL)
    assert result.decision == "proposed" and result.draft["hardship"]["category"] == "debt_overload"
    assert result.draft["by"] == "agent" and result.reason == "Repeated missed payments."
    assert result.record["reported"] == "none" and result.conversations == ["conv-c"]
    assert runner.specs[0].name == COLLECTIONS_AGENT and runner.specs[0].model == MODEL
    assert not hasattr(result, "contacts") and not hasattr(result, "restructure")


def test_agent_without_proposal_gets_fallback_draft():
    result = act(ctx(c=case(recent=recent_alert("high"))), runner=FakeRunner(), model=MODEL)
    assert result.decision == "proposed" and result.draft["by"] == "fallback"
    assert result.draft["script_id"] == "hardship_offer" and result.draft["hardship"] is None


@pytest.mark.parametrize(
    "recent, script",
    [(recent_alert("high"), "hardship_offer"), (recent_alert("medium"), "missed_payment"), (None, "missed_payment")],
)
def test_fallback_always_proposes(recent, script):
    result = act(ctx(c=case(recent=recent)), runner=None, model=MODEL)
    assert result.decision == "proposed" and result.reason == "agents_disabled"
    assert result.draft["script_id"] == script and result.draft["hardship"] is None and result.draft["by"] == "fallback"
    assert result.draft["reason"]


def test_agent_error_keeps_proposal():
    runner = FakeRunner(script=[("propose", PROPOSE_HARDSHIP)], error=AgentError("HTTP 500", "conv-x"))
    result = act(ctx(), runner=runner, model=MODEL)
    assert result.draft["by"] == "agent" and result.draft["script_id"] == "hardship_offer"
    assert result.decision == "proposed" and result.conversations == ["conv-x"]


def test_agent_error_without_proposal_falls_back():
    result = act(ctx(), runner=FakeRunner(error=AgentError("HTTP 500", "conv-x")), model=MODEL)
    assert result.draft["by"] == "fallback" and result.conversations == ["conv-x"]
    assert result.reason == "agent_error"


def test_register_is_passed_and_its_error_propagates():
    class Ended(Exception):
        pass

    class RegisteringRunner(FakeRunner):
        def run(self, spec, input_text, handlers, *, register=None):
            register("conv-c", [])
            return super().run(spec, input_text, handlers)

    seen = []
    act(ctx(), runner=RegisteringRunner(), model=MODEL, register=lambda c, ids: seen.append((c, ids)))
    assert seen == [("conv-c", [])]

    def ended(conversation_id, container_ids):
        raise Ended()

    with pytest.raises(Ended):
        act(ctx(), runner=RegisteringRunner(), model=MODEL, register=ended)


def test_agent_prompt_names_the_missed_installment():
    runner = FakeRunner(script=[("propose", {**PROPOSE_HARDSHIP, "hardship_category": ""})])
    seen = []
    orig = runner.run
    runner.run = lambda spec, text, handlers: (seen.append(text), orig(spec, text, handlers))[1]
    act(ctx(), runner=runner, model=MODEL)
    assert seen == ["Review missed installment 1."]
    assert "get_case" in str(runner.specs[0].tools) and "send_script" not in str(runner.specs[0].tools)
    assert runner.specs[0].instructions == INSTRUCTIONS


def test_proposal_has_exact_text_evidence_and_checks():
    p = build_proposal(CASE, DRAFT_HARDSHIP, [], DAY, [{"script_id": "balance_warning", "on": "2026-11-28", "status": "sent"}], str)
    assert p["text"] == render_script("hardship_offer", CASE) and "$1,170.00" in p["text"]
    assert (p["currency"], p["product_version"], p["language"]) == ("USD", "usd-v1", "en")
    assert [c["id"] for c in p["checks"]] == ["approved_script", "contact_hours", "weekly_limit", "banned_words", "pii_tokens", "hardship_grounds"]
    assert p["evidence"]["escalation"][0]["script_id"] == "balance_warning"
    assert "[[" not in p["text"] and "{" not in p["text"]


def test_proposal_shape_and_evidence():
    week = [sent(CASE.due_on - timedelta(days=1)), sent(CASE.due_on, "deferred"), sent(CASE.due_on - timedelta(days=8))]
    p = build_proposal(CASE, DRAFT, week, DAY, [], str)
    assert p["status"] == "pending_officer" and p["script_id"] == "missed_payment" and p["hardship"] is None
    assert p["reason"] == "This is the first missed payment." and p["by"] == "agent" and p["created_at"] == DAY.isoformat()
    assert "installment 3" in p["text"] and "2027-02-08" in p["text"]
    ev = p["evidence"]
    assert (ev["installment_no"], ev["due_on"], ev["amount_cents"], ev["missed_count"], ev["contacts_7d"]) == (
        3, "2027-02-08", 117_000, 2, 1)
    assert ev["recent_alert"] == {"severity": "high", "primary_cause": "settlement_hold", "summary": "Settlement is on hold.",
                                  "check_action": "Verify the hold release date."}
    assert [c["id"] for c in p["checks"]] == ["approved_script", "contact_hours", "weekly_limit", "banned_words", "pii_tokens"]
    assert all(c["ok"] and c["detail"].startswith("Pass: ") for c in p["checks"])


def test_proposal_checks_flag_failures():
    p = build_proposal(case(), {**DRAFT_HARDSHIP}, [sent(ON)] * MAX_CONTACTS_PER_7_DAYS, NIGHT, [], str)
    checks = {c["id"]: c["ok"] for c in p["checks"]}
    assert checks == {"approved_script": True, "contact_hours": False, "weekly_limit": False, "banned_words": True,
                      "pii_tokens": True, "hardship_grounds": False}
    assert {c["id"]: c["detail"].split(":")[0] for c in p["checks"]}["contact_hours"] == "Fail"
    assert p["evidence"]["recent_alert"] is None


def test_proposal_masks_evidence_and_old_alert_without_check_action():
    alert = {"severity": "high", "summary": "Jane Doe settlement hold"}
    c = RepaymentCase("rc-1", "l", 1, ON, 10_000, 1, alert, USD_V1)
    p = build_proposal(c, DRAFT, [], DAY, [], lambda s: s.replace("Jane Doe", "[[PERSON_1]]"))
    assert p["evidence"]["recent_alert"]["summary"] == "[[PERSON_1]] settlement hold"
    assert p["evidence"]["recent_alert"]["check_action"] is None and p["evidence"]["recent_alert"]["primary_cause"] is None


@pytest.mark.parametrize("missed, cause, ok", [(2, None, True), (1, "settlement_hold", True), (1, "none", False)])
def test_hardship_grounds(missed, cause, ok):
    c = RepaymentCase("rc-1", "l", 1, ON, 10_000, missed, {"severity": "high", "primary_cause": cause,
                                                            "signals": ["loan_stacking"]}, USD_V1)
    p = build_proposal(c, DRAFT_HARDSHIP, [], DAY, [], str)
    assert p["checks"][-1]["id"] == "hardship_grounds" and p["checks"][-1]["ok"] is ok
    assert p["checks"][-1]["detail"].startswith("Pass: " if ok else "Fail: ")


def test_instructions_ground_restructure_like_the_check():
    assert "loan_stacking" not in INSTRUCTIONS and all(c in INSTRUCTIONS for c in HARDSHIP_CAUSES)


def test_hardship_causes():
    assert HARDSHIP_CAUSES == {"sales_slump", "settlement_hold", "return_spike", "high_cost_borrowing"}


def test_approve_sends_exact_text_with_officer():
    s = settle_proposal(P, "approve", text=None, include_hardship=None, reason="", contacts=[], now=DAY, officer_id="o-1", case=CASE)
    assert s.contact["text"] == P["text"] and s.contact["by"] == "officer" and s.contact["officer_id"] == "o-1"
    assert s.proposal["status"] == "approved" and s.errors == []
    assert s.contact == {"ref": "rc-r-i3", "on": "2027-02-08", "at": DAY.isoformat(), "script_id": "missed_payment",
                         "text": P["text"], "status": "sent", "reason": None, "by": "officer", "officer_id": "o-1"}
    assert s.restructure is None
    assert s.proposal["officer_id"] == "o-1" and s.proposal["decided_at"] == DAY.isoformat()
    assert "sent_text" not in s.proposal and P["status"] == "pending_officer"


def test_approve_sends_text_only_unless_officer_includes_hardship():
    plain = settle_proposal(P_HARDSHIP, "approve", text=None, include_hardship=None, reason="", contacts=[], now=DAY, officer_id="o", case=CASE)
    assert plain.restructure is None and plain.contact["script_id"] == "hardship_offer"
    assert plain.proposal["status"] == "approved"
    s = settle_proposal(P_HARDSHIP, "approve", text=None, include_hardship=True, reason="", contacts=[], now=DAY, officer_id="o", case=CASE)
    assert s.restructure == {"request_id": "rs-rc-r-i3", "category": "revenue_shock", "note": "A settlement hold cut receipts.",
                             "status": "pending_officer", "created_at": DAY.isoformat()}


def test_modify_with_banned_word_sends_nothing():
    s = settle_proposal(P, "modify", text="We will seize your assets.", include_hardship=None, reason="", contacts=[], now=DAY, officer_id="o", case=CASE)
    assert s.contact is None and s.errors and s.proposal["status"] == "pending_officer"
    assert s.restructure is None


def test_modify_must_pick_an_exact_usd_choice():
    assert usd_text_choices("missed_payment", "modify", CASE) == [render_script("missed_payment", CASE),
                                                                  "Your balance is $1,170.00."]
    assert usd_text_choices("missed_payment", "approve", CASE) == [render_script("missed_payment", CASE)]
    assert usd_text_choices("unknown", "modify", CASE) == []
    s = settle_proposal(P, "modify", text="Please pay soon.", include_hardship=None, reason="", contacts=[], now=DAY,
                        officer_id="o", case=CASE)
    assert s.contact is None and s.errors[0].startswith("Choose one of the following exact messages: ")


def test_modify_can_drop_hardship():
    s = settle_proposal(P_HARDSHIP, "modify", text=EDIT, include_hardship=False, reason="", contacts=[], now=DAY, officer_id="o", case=CASE)
    assert s.restructure is None and s.contact["text"] == EDIT
    assert s.proposal["status"] == "modified" and s.proposal["sent_text"] == EDIT


def test_modify_drops_hardship_by_default_and_cannot_add_one():
    plain = settle_proposal(P_HARDSHIP, "modify", text=EDIT, include_hardship=None, reason="", contacts=[], now=DAY, officer_id="o", case=CASE)
    assert plain.restructure is None and plain.contact is not None
    kept = settle_proposal(P_HARDSHIP, "modify", text=EDIT, include_hardship=True, reason="", contacts=[], now=DAY, officer_id="o", case=CASE)
    assert kept.restructure["category"] == "revenue_shock"
    added = settle_proposal(P, "modify", text=EDIT, include_hardship=True, reason="", contacts=[], now=DAY, officer_id="o", case=CASE)
    assert added.errors and added.contact is None and added.proposal["status"] == "pending_officer"
    empty = settle_proposal(P, "modify", text=None, include_hardship=None, reason="", contacts=[], now=DAY, officer_id="o", case=CASE)
    assert empty.errors and empty.contact is None


def test_reject_requires_reason():
    assert settle_proposal(P, "reject", text=None, include_hardship=None, reason="", contacts=[], now=DAY, officer_id="o", case=CASE).errors
    s = settle_proposal(P, "reject", text=None, include_hardship=None, reason="이미 입금 확인", contacts=[], now=DAY, officer_id="o", case=CASE)
    assert s.contact is None and s.proposal["status"] == "rejected"
    assert s.restructure is None and s.proposal["decision_reason"] == "이미 입금 확인"


def test_settled_proposal_cannot_be_decided_again():
    done = settle_proposal(P, "approve", text=None, include_hardship=None, reason="", contacts=[], now=DAY, officer_id="o", case=CASE)
    again = settle_proposal(done.proposal, "approve", text=None, include_hardship=None, reason="", contacts=[], now=DAY, officer_id="o", case=CASE)
    assert again.errors and again.contact is None and again.proposal["status"] == "approved"


def test_officer_send_at_night_is_deferred():
    s = settle_proposal(P, "approve", text=None, include_hardship=None, reason="", contacts=[], now=NIGHT, officer_id="o", case=CASE)
    assert s.contact["status"] == "deferred" and s.contact["reason"] == "contact_hours"


def test_officer_send_respects_weekly_limit():
    full = [sent(CASE.due_on - timedelta(days=i % 7)) for i in range(MAX_CONTACTS_PER_7_DAYS)]
    s = settle_proposal(P, "approve", text=None, include_hardship=None, reason="", contacts=full, now=DAY, officer_id="o", case=CASE)
    assert s.contact["reason"] == "weekly_limit" and s.proposal["status"] == "approved"


def proposal(c=None, script_id="missed_payment", by="agent", hardship=None, failed_check=None):
    p = build_proposal(c or case(), {"script_id": script_id, "hardship": None, "reason": "The installment did not clear.",
                                     "by": by}, [], DAY, [], str)
    p["hardship"] = hardship
    if failed_check:
        p["checks"] = [dict(k, ok=False) if k["id"] == failed_check else k for k in p["checks"]]
    return p


def test_autonomy_auto_for_first_miss_with_pre_approved_script():
    assert autonomy_for(case(missed_count=1), proposal(script_id="missed_payment"), enabled=True) == {"mode": "auto", "reasons": []}


@pytest.mark.parametrize("change, reason", [
    ({"enabled": False}, "auto_send_disabled"),
    ({"missed_count": 2}, "not_first_miss"),
    ({"script_id": "hardship_offer"}, "script_needs_officer"),
    ({"hardship": {"category": "sales_slump", "note": ""}}, "hardship_signal:sales_slump"),
    ({"recent_alert": {"severity": "medium", "primary_cause": "sales_slump"}}, "hardship_signal:sales_slump"),
    ({"recent_alert": {"severity": "medium", "primary_cause": None, "secondary_causes": ["settlement_hold"]}},
     "hardship_signal:settlement_hold"),
    ({"recent_alert": {"severity": "high", "primary_cause": None}}, "hardship_signal:severity_high"),
    ({"by": "fallback"}, "fallback_draft"),
    ({"failed_check": "contact_hours"}, "check_failed:contact_hours"),
])
def test_autonomy_goes_to_officer(change, reason):
    change = dict(change)
    enabled = change.pop("enabled", True)
    c = case(recent=change.pop("recent_alert", None), missed_count=change.pop("missed_count", 1))
    out = autonomy_for(c, proposal(c, **change), enabled=enabled)
    assert out["mode"] == "officer" and reason in out["reasons"]


def test_autonomy_collects_every_reason_in_order():
    c = case(recent={"severity": "high", "primary_cause": "cost_surge", "secondary_causes": ["return_spike"]}, missed_count=3)
    p = proposal(c, script_id="hardship_offer", by="fallback", hardship={"category": "revenue_shock", "note": ""},
                 failed_check="weekly_limit")
    assert autonomy_for(c, p, enabled=False)["reasons"] == [
        "auto_send_disabled", "not_first_miss", "script_needs_officer", "hardship_signal:revenue_shock",
        "hardship_signal:return_spike", "hardship_signal:severity_high", "fallback_draft", "check_failed:weekly_limit",
    ]


def test_settle_by_agent_records_agent_not_officer():
    c, p = case(), proposal()
    s = settle_proposal(p, "approve", text=None, include_hardship=None, reason="auto", contacts=[], now=DAY,
                        officer_id="", case=c, by="agent")
    assert s.proposal["decided_by"] == "agent" and s.proposal["officer_id"] is None
    assert s.contact["by"] == "agent" and "officer_id" not in s.contact
    assert s.contact["status"] == "sent" and s.proposal["status"] == "approved"
    officer = settle_proposal(p, "approve", text=None, include_hardship=None, reason="", contacts=[], now=DAY,
                              officer_id="o-1", case=c)
    assert officer.proposal["decided_by"] == "officer" and officer.proposal["officer_id"] == "o-1"


def test_scripts_render_without_placeholders_or_banned_words():
    for sid in USD_SCRIPTS:
        assert message_issues(render_script(sid, CASE)) == []
        assert "{" not in render_script(sid, CASE)
    assert {f for s in USD_SCRIPTS.values() for f in re.findall(r"{(\w+)}", s["text"])} <= {"no", "due_on", "amount"}
    for sid in ("missed_payment", "hardship_offer"):
        text = render_script(sid, CASE)
        assert "installment 3" in text.lower() and "2027-02-08" in text and "$1,170.00" in text
    assert TOOLS[3]["parameters"]["properties"]["script_id"]["enum"] == list(USD_SCRIPTS)
