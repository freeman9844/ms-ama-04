import json
import re
from dataclasses import replace
from datetime import date, datetime, timezone

import pytest

from agents import collections, notices, underwriting as uw
from agents.early_warning import EwContext
from agents.usd_early_warning import investigate_usd, usd_fallback_alert
from agents.officer_facts import counteroffer, evidence_menu, reviewed_detail
from console.officer_chat import build_snapshot
from journey.pretranslate import _by_owner
from shared.contracts import USD_V1
from shared.pseudonymize import Pseudonymizer

META = USD_V1.model_dump()


def english(value):
    assert not re.search("[가-힣₩]", json.dumps(value, ensure_ascii=False))


def test_usd_evidence_not_alternative_offer():
    assert reviewed_detail("Verify the $700.01 deposit", 500000)
    assert counteroffer("Offer $300 instead", 500000)
    assert not reviewed_detail("Verify the $700.01 deposit; offer $300 instead", 500000)


def context():
    return uw.UnderwritingContext(
        "app", {**META, "requested_amount_cents": 500000, "requested_tenor_months": 6,
                "mkt_pending_settlement_cents": 70001, "dscr": 2}, {}, [], [],
        {**META, "decision": "eligible", "max_amount_cents": 500000}, {}, [], {}, str, marketplace={"available": True})


def draft(text):
    return uw.AnalystDraft.model_validate(dict(recommendation="approve", summary="Review the deposits.",
        claims=[dict(text=text, metric_ids=["M:mkt_pending_settlement_cents"], txn_ids=[])],
        counterfactuals=[], officer_checks=[], approval_score=85))


@pytest.mark.parametrize("text,valid", [
    ("Verify the $700.01 deposit.", True), ("Verify the $700.02 deposit.", False),
    ("Verify the $700.01 deposit. Settlement timing remains uncertain.", True),
    ("Verify the $700.01 deposit. The loan file is incomplete.", True),
    ("Verify the $700.01 deposit. That amount is unverified.", True),
    ("Set the loan principal to that amount.", False),
    ("Verify the $700.01 deposit. Settlement takes 99 days.", False),
    ("Verify the KRW 70001 deposit.", False), ("입금을 확인하세요.", False),
    ("Offer $700.01 instead.", False), ("Verify the $2 deposit.", False)])
def test_usd_grounding(text, valid):
    assert (not uw.check_grounding(draft(text), context())) is valid


@pytest.mark.parametrize("metric,valid,invalid", [
    ("M:dscr", "DSCR is 2.0.", "DSCR is -2.0."),
    ("M:dscr", "DSCR is 2.", "DSCR is − 2."),
    ("M:dscr", "DSCR is +2.", "DSCR is 200."),
    ("M:dscr", "DSCR is 1.96.", "DSCR is 2%."),
    ("M:dscr", "DSCR is 2.04.", "DSCR is 2.041."),
    ("M:mkt_return_rate_90d", "Returns: 3%.", "Returns: 0.03%."),
    ("M:mkt_return_rate_90d", "Returns: 0.03.", "Returns: 3."),
    ("M:mkt_return_rate_90d", "Returns: .03.", "Returns: 0.03 percent."),
    ("M:mkt_cancel_rate_90d", "Cancellations: 0%.", "Cancellations: 0.001."),
    ("M:pg_take_rate_trend_pp", "Change: -1.5 pp.", "Change: 1.5 pp."),
    ("M:pg_take_rate_trend_pp", "Change: -1.5%p.", "Change: 1.5%p."),
    ("M:pg_offset_rate_trend_pp", "Offset: -0.002.", "Offset: +0.002."),
    ("M:mkt_review_count", "Reviews: 1,000.", "Reviews: 1,001."),
    ("M:mkt_review_count", "There are 1,000 reviews.", "There are 1,000 months."),
    ("M:requested_tenor_months", "Term: 6 months.", "Term: 600 months."),
    ("M:requested_tenor_months", "A 6-month term.", "A 6-day term."),
    ("M:requested_tenor_months", "Term: 6 mos.", "There are 6 transactions."),
    ("M:cash_buffer_days", "Buffer: 20.4 days.", "Buffer: 20 months."),
    ("M:pg_cash_conversion_days", "Lag: 4.5 business days.", "Lag: 4.5 weeks."),
    ("M:unknown", "Value: 0.5.", "Value: 50%."),
    ("M:unknown", "Value: 0.5.", "Value: 0.5x."),
    ("M:mkt_return_rate_90d", "Returns: 3%.", "Returns: 0.03×."),
    ("S:2026-10:index", "S:2026-10:index was 1 in 2026-10.", "Index: 100%."),
    ("S:2026-10:index", "Index: 1×.", "Index: 1%."),
    ("S:2026-10:revenue_cents", "Revenue: $123.45.", "Revenue: $123.46."),
    ("P:R109:threshold", "Threshold: 15%.", "Threshold: 0.15%."),
    ("P:R002:observed", "Coverage: 0.8.", "Coverage: 80%."),
    ("P:R002:observed", "Coverage: 0.8x.", "Coverage: -0.8×."),
    ("P:R003:threshold", "Period: 90 days.", "Period: 91 days."),
    ("P:R003:threshold", "Period: 90 days.", "Verify 90 deposits."),
    ("P:R113:threshold", "Change: 3 percentage points.", "Change: 300 pp."),
    ("P:R113:threshold", "Change: 3 pp.", "Change: 3 bps."),
    ("P:R113:threshold", "Change: 3 pp.", "Change: 3 basis points."),
    ("P:R113:threshold", "A 3-pp change.", "A 3-basis-point change."),
    ("P:R999:observed", "Balance: -$700.01.", "Balance: $700.01."),
])
def test_typed_claim_numbers(metric, valid, invalid):
    ctx = context()
    ctx = replace(ctx,
        features=dict(ctx.features, mkt_return_rate_90d=0.03, mkt_cancel_rate_90d=0, mkt_review_count=1000,
                      cash_buffer_days=20.0, pg_cash_conversion_days=4.5),
        signals=dict(pg_take_rate_trend_pp=-1.5, pg_offset_rate_trend_pp=-0.002, unknown=0.5),
        monthly=[dict(month="2026-10", revenue_cents=12345, operating_out_cents=0,
                      debt_service_cents=0, owner_draw_cents=0)],
        policy=dict(ctx.policy, reason_codes=[
            dict(code="R109", field="mkt_return_rate_90d", threshold=0.15),
            dict(code="R002", field="dscr", observed=0.8),
            dict(code="R003", field="mkt_days_since_suspension", threshold=90.0),
            dict(code="R113", field="pg_offset_rate_trend_pp", threshold=3.0),
            dict(code="R999", field="avg_monthly_noi_cents", observed=-70001.0),
        ]))
    assert not ctx.check_numbers(valid, [metric])
    assert ctx.check_numbers(invalid, [metric])


@pytest.mark.parametrize("scale", ["K", " k", "M", "B", " thousand", " million", " billion"])
def test_review_count_rejects_scale_suffixes(scale):
    ctx = replace(context(), signals={"mkt_review_count": 2})
    assert not ctx.check_numbers("There are 2 reviews.", ["M:mkt_review_count"])
    assert ctx.check_numbers(f"There are 2{scale} reviews.", ["M:mkt_review_count"])


@pytest.mark.parametrize("field", ["dscr_rules_only", "dscr_semantic", "dscr_after_owner_draw"])
def test_dscr_signals_support_multiples(field):
    ctx = replace(context(), signals={field: 4.905})
    assert not ctx.check_numbers("Coverage is 4.905x.", [f"M:{field}"])
    assert ctx.check_numbers("Coverage is 4.905%.", [f"M:{field}"])


@pytest.mark.parametrize("suffix", ["x", " X", "×", " ×", "-fold", "‑fold", "fold", " times"])
def test_multiplier_requires_multiple_evidence(suffix):
    ctx = replace(context(), signals={"mkt_review_count": 2})
    assert ctx.check_numbers(f"Reviews increased 2{suffix}.", ["M:mkt_review_count"])
    assert not ctx.check_numbers(f"DSCR is 2{suffix}.", ["M:dscr"])


def test_summary_only_uses_cited_evidence():
    ctx = context()
    txn = uw.UsdTransaction(**META, txn_id="deposit", booked_on=date(2026, 10, 1), amount_cents=4321,
                            balance_after_cents=5000, description="Payout", txn_type_code="PG_SETTLE")
    ctx = replace(ctx, transactions=[txn], policy=dict(ctx.policy, max_amount_cents=600000),
                  features=dict(ctx.features, mkt_return_rate_90d=0.03))
    candidate = draft("Review pending deposits.")
    candidate.summary = "DSCR is 2.0."
    assert any("summary" in s for s in uw.check_grounding(candidate, ctx))
    candidate.claims[0].metric_ids.append("M:dscr")
    assert not uw.check_grounding(candidate, ctx)

    candidate.summary = "Deposit: $43.21."
    assert any("summary" in s for s in uw.check_grounding(candidate, ctx))
    candidate.claims[0].txn_ids.append("deposit")
    candidate.claims[0].metric_ids.remove("M:dscr")
    candidate.officer_checks = [uw.DraftCheck(text="Verify returns.", metric_ids=["M:mkt_return_rate_90d"])]
    candidate.counterfactuals = [uw.DraftCounterfactual(metric_id="M:dscr", current=2, target=4,
                                                        explanation="Higher coverage would help.")]
    candidate.summary = "Deposit: $43.21. Approve the full requested amount of $5,000. Policy limit: $6,000."
    assert not uw.check_grounding(candidate, ctx)
    candidate.summary = "Returns: 3%. DSCR is 2.0. The requested term is 6 months."
    assert not uw.check_grounding(candidate, ctx)
    payload = json.loads(uw._reviewer_input(ctx, candidate).split("\n", 1)[1])
    assert payload["requested_tenor_months"] == 6
    candidate.summary = "DSCR is 4."
    assert any("summary" in s for s in uw.check_grounding(candidate, ctx))


@pytest.mark.parametrize("unit", ["years", "weeks", "days", "reviews"])
def test_summary_requires_requested_tenor_in_months(unit):
    candidate = draft("Review pending deposits.")
    candidate.summary = f"The requested term is 6 {unit}."
    assert any("summary" in s for s in uw.check_grounding(candidate, context()))


@pytest.mark.parametrize("phrase", ["6 pending deposits", "6 customer reviews"])
def test_summary_cannot_borrow_counts_from_the_requested_tenor(phrase):
    candidate = draft("Review pending deposits.")
    candidate.summary = f"There are {phrase}."
    assert any("summary" in s for s in uw.check_grounding(candidate, context()))


@pytest.mark.parametrize("field,unit", [("mkt_tenure_months", "months"), ("cash_buffer_days", "days")])
def test_duration_needs_a_unit_in_prose_but_not_in_counterfactual_current(field, unit):
    ctx = context()
    ctx = replace(ctx, features={**ctx.features, field: 12})
    candidate = draft("Review pending deposits.")
    cf = uw.DraftCounterfactual(metric_id=f"M:{field}", current=12, target=18,
                                explanation=f"The duration is 12 {unit}.")
    candidate.counterfactuals = [cf]
    assert not uw.check_grounding(candidate, ctx)
    for text in ("The duration is 12.", "There are 12 pending deposits."):
        cf.explanation = text
        assert any("counterfactuals[0]" in s for s in uw.check_grounding(candidate, ctx))


@pytest.mark.parametrize("suffix", ["pct.", "PCT", "per cent", "per-cent", "percentage", "p.c.", "％"])
def test_ratio_cannot_use_nonstandard_percent_suffix(suffix):
    ctx = replace(context(), signals={"mkt_return_rate_90d": 0.03})
    assert ctx.check_numbers(f"Returns: 0.03 {suffix}", ["M:mkt_return_rate_90d"])
    assert ctx.check_numbers(f"Returns: 3 {suffix}", ["M:mkt_return_rate_90d"])


def test_check_and_counterfactual_use_their_own_typed_evidence():
    ctx = replace(context(), signals={"pg_unmatched_count": 100})
    candidate = draft("Review pending deposits.")
    candidate.officer_checks = [uw.DraftCheck(text="Verify 101 deposits.", metric_ids=["M:pg_unmatched_count"])]
    candidate.counterfactuals = [uw.DraftCounterfactual(metric_id="M:pg_unmatched_count", current=101,
                                                        target=90, explanation="There are 100 deposits.")]
    errors = uw.check_grounding(candidate, ctx)
    assert any("officer_checks[0]" in s for s in errors)
    assert any("counterfactuals[0]" in s for s in errors)
    candidate.counterfactuals[0].current = 100
    candidate.counterfactuals[0].explanation = "There are 100% unmatched."
    assert any("counterfactuals[0]" in s for s in uw.check_grounding(candidate, ctx))


def test_negative_balance_preserves_sign_separately_from_amount_role():
    from agents.usd_language import issues
    assert not issues("Balance: -$700.01", [-70001])
    assert issues("Balance: -$700.01", [70001])


def test_usd_retry_identifies_the_repair_without_echoing_rejected_evidence():
    ctx = context()
    rejected = draft("Revenue was $700.02, which supports full approval.")
    feedback = uw.check_grounding(rejected, ctx)
    assert any("claims[0]" in issue and "qualitative" in issue for issue in feedback)
    assert "$700.02" not in str(feedback)
    unknown = draft("Verify the deposit.")
    unknown.claims[0].metric_ids = ["M:private_unknown"]
    feedback = uw.check_grounding(unknown, ctx)
    assert any("exact evidence ID" in issue for issue in feedback)
    assert "private_unknown" not in str(feedback)


def test_review_language_is_a_publication_gate():
    from agents.runtime import AgentRun

    class Runner:
        def run(self, spec, text, handlers):
            english(text)
            assert "English" in spec.instructions
            output = draft("Verify the $700.01 deposit.") if handlers else uw.ReviewerOutput.model_validate(
                dict(summary_supported=True, score_supported=True, verdicts=[dict(claim_index=0, supported=True, reason="확인")],
                     check_verdicts=[], feedback=""))
            return AgentRun(spec.name, "1", "conversation", output, [], 10, 1, ())

    result = uw.assess(context(), runner=Runner(), analyst_model="a", reviewer_model="r", max_rounds=1)
    assert result.assessment is None
    assert result.record["rounds"][0]["review_issues"]
    english(result.record["error"])


def test_independent_review_retry_points_to_rejected_claim_without_copying_reviewer_text():
    from agents.runtime import AgentRun

    class Runner:
        reviews = 0

        def run(self, spec, text, handlers):
            if handlers:
                if self.reviews:
                    issues = json.loads(text.split("Revise the draft:\n")[1])["issues"]
                    assert any("claims[0]" in issue for issue in issues)
                    assert "private-review-text" not in str(issues)
                output = draft("Verify the pending settlement." if self.reviews else "The deposit is available.")
            else:
                self.reviews += 1
                supported = "Verify the pending settlement." in text
                output = uw.ReviewerOutput.model_validate(dict(summary_supported=True, score_supported=True, check_verdicts=[],
                    feedback="", verdicts=[dict(claim_index=0, supported=supported, reason="private-review-text")]))
            return AgentRun(spec.name, "1", "conversation", output, [], 10, 1, ())

    result = uw.assess(context(), runner=Runner(), analyst_model="a", reviewer_model="r", max_rounds=2)
    assert result.assessment and result.assessment.review.rounds == 2
    assert "private-review-text" not in str(result.record)


def test_english_output_without_translator():
    consent = dict(META, purpose="Working capital", scopes=["account", "marketplace"],
                   expires_at="2026-12-01T00:00:00+09:00")
    for kind in ("renewal", "deletion"):
        facts = notices.consent_facts(kind, consent, proof={"reason": "expired", "id": "proof-123",
            "deleted_at": consent["expires_at"]})
        note = notices.write_notice(facts, runner=None, model="n")
        english([note.title, note.body])
        assert not notices.check_notice(facts, notices.Draft(title=note.title, body=note.body))
    decision = {"outcome": "rereview", "new_decision": "approve", "amount_cents": 70001, "reason": "사람 원문"}
    facts = notices.grievance_facts(META, decision)
    reply = notices.write_grievance_reply(facts)
    assert "$700.01" in reply.body
    english(reply.body)
    assert decision["reason"] == "사람 원문"
    # 영어 USD 기록도 사전 번역 대상이다(대상 언어 TRANSLATION_TARGETS로 옮긴다).
    assert list(_by_owner("applications", [{**consent, "application_id": "app"}])) == ["app"]
    masked = Pseudonymizer(b"x"*32, {"Daejeon Bakery": "BIZNAME"}).mask("DAEJEON BAKERY received $700.01")
    assert "[[BIZNAME_" in masked and "$700.01" in masked


def test_collection_fallback_is_a_checked_proposal_only():
    case = collections.RepaymentCase.from_doc(dict(META, case_id="case", loan_id="loan",
        installment={"no": 1, "amount_cents": 70001, "due_on": "2026-11-24"}, missed_count=1))
    ctx = collections.CollectionsContext(case, [], datetime.now(timezone.utc), str)
    assert ctx.get_case({})["amount_cents"] == 70001
    assert not ctx.propose(dict(script_id="missed_payment", reason="한글")).get("accepted")
    result = collections.act(ctx, runner=None, model="c")
    proposal = collections.build_proposal(case, result.draft, [], ctx.now, [], str)
    english(proposal)
    assert proposal["status"] == "pending_officer" and "$700.01" in proposal["text"]
    assert collections.message_issues("We will take legal action.")


def test_detector_only_usd_alert():
    ctx = EwContext("alert", "loan", 1, date(2026, 11, 24), "retail", ["inflow_drop"],
        [{"week": 1, "revenue_vs_expected": 0.5}], {}, [], {}, str, dict(META, amount_cents=500000),
        signals=[{"source": "bank", "code": "inflow_drop", "metric_ids": ["W:1:revenue_vs_expected"]}])
    alert = usd_fallback_alert(ctx, "medium").model_dump(mode="json")
    english(alert)
    assert alert["currency"] == "USD" and alert["severity"] == "medium"
    assert alert["signals"][0]["metric_ids"] == ["W:1:revenue_vs_expected"]


def test_snapshot_to_evidence_uses_native_amounts():
    from console.views import detail_view

    features = dict(META, application_id="app", industry="retail", region="Seoul", business_age_months=30,
        dscr=2.0, cash_buffer_days=45, revenue_volatility=.2, tax_bank_match_ratio=.95, months_of_history=6,
        avg_monthly_inflow_cents=600000, requested_amount_cents=500000, requested_tenor_months=6)
    monthly = [dict(month=f"2026-{m:02}", revenue_cents=600000, operating_out_cents=250000,
                    debt_service_cents=70000, owner_draw_cents=30000) for m in range(5, 11)]
    doc = dict(META, application_id="app", requested_amount_cents=500000, requested_tenor_months=6,
        underwriting=dict(features=features, signals={"new_installment_cents": 85289}, monthly=monthly),
        policy=dict(META, application_id="app", rules_version="usd-v1", decision="eligible", rate_band="B",
                    reason_codes=[], max_amount_cents=500000),
        officer_decision=dict(META, decision="approve", amount_cents=490001, reason="Private officer note."))
    snapshot = build_snapshot(detail_view(doc, None, b"test-key", restore=False))
    menu = evidence_menu(snapshot)
    assert "$5,000.00" in menu["application.requested_amount_cents"]
    assert "$4,900.01" in menu["officer_decision.amount_cents"]
    assert "_krw" not in json.dumps(snapshot) and "Private officer note." not in json.dumps(snapshot)


def test_grievance_snapshot_keeps_product_and_original_reason():
    from journey.grievance import _snapshot
    original = {"decision": "decline", "reason": "감사 원문"}
    record = _snapshot(dict(META, officer_decision=original, policy=dict(META, decision="ineligible", max_amount_cents=0)))
    reply = notices.write_grievance_reply(notices.grievance_facts(record, dict(outcome="uphold", reason="원문")))
    english(reply.body)
    assert record["policy"]["max_amount_cents"] == 0 and record["officer_decision"] == original


def test_application_and_loan_raw_maskers_load_native_sources():
    from agents.pretranslate import load_case_raw
    from console.views import load_raw
    from mockapis.synth import generate_usd_case
    from types import SimpleNamespace
    case = generate_usd_case("seller-bakery-20", date(2026, 11, 24), 120)
    files = {"profile.json": case.profile.model_dump(mode="json"),
             "transactions.json": [case.transactions[0].model_dump(mode="json")]}
    files["flow.json"] = files["transactions.json"]
    raw = SimpleNamespace(get_json=lambda container, key: files[key])
    doc = dict(META, consent={"consent_id": "c"})
    assert load_raw(raw, doc).transactions[0].amount_cents == case.transactions[0].amount_cents
    for source, doc in (("applications", doc), ("loans", dict(META, underwriting_consent_id="c", monitoring={"consent_id": "m"}))):
        profile, txns = load_case_raw(source, doc, raw, None)
        assert profile == case.profile and txns == [case.transactions[0]]


@pytest.mark.parametrize("bad", ["We could extend a $700.01 loan instead.", "A smaller facility of $700.01 is advisable.",
                                 "Use €700.01.", "Verify the $700.01 million deposit."])
def test_no_alternative_credit_or_scale_alias(bad):
    assert uw.check_grounding(draft(bad), context())


def test_alert_rejects_a_korean_signal_and_wrong_unit_without_publishing():
    ctx = EwContext("alert", "loan", 1, date(2026, 11, 24), "retail", ["settlement_hold"],
        [{"week": 1, "held_cents": 70001}], {}, [], {}, str, dict(META, amount_cents=500000))
    args = dict(severity="medium", recommended_action="officer_review", summary="Settlement funds are on hold.",
                check_action="Verify pending deposits.", signals=[dict(kind="settlement_hold", text="Verify $700.01.",
                metric_ids=["W:1:held_cents"], txn_ids=[])])
    for text in ("보류 중", "Verify KRW 70001.", "Verify $700.02."):
        args["signals"][0]["text"] = text
        assert not ctx.raise_alert(args)["accepted"] and ctx.accepted is None
    args["signals"][0]["text"] = "Verify $700.01."
    assert ctx.raise_alert(args)["accepted"]


def test_product_specific_agent_versions_do_not_poison_the_legacy_cache():
    import httpx
    from agents.runtime import FoundryAgents
    versions = []

    def register(request):
        versions.append(json.loads(request.content)["definition"]["instructions"])
        return httpx.Response(200, json={"version": str(len(versions))})

    with httpx.Client(transport=httpx.MockTransport(register)) as client:
        runner = FoundryAgents("https://example.invalid", lambda: "test", client=client)
        korean = uw.analyst_spec("a")
        american = replace(korean, instructions="English USD")
        assert [runner.ensure_agent(s) for s in (korean, american, korean)] == ["1", "2", "1"]


def test_persisted_usd_collection_activity_loads_the_correct_mask_and_case():
    from types import SimpleNamespace
    from journey.monitoring import run_collections
    from mockapis.synth import generate_usd_case
    case = generate_usd_case("seller-bakery-20", date(2026, 11, 24), 120)
    loan = dict(META, id="loan", applicant_id=case.profile.applicant_id,
                underwriting_consent_id="c", monitoring={"consent_id": "m"})
    doc = dict(META, case_id="case", loan_id="loan", kind="repayment_case", replay_id="r",
               installment={"no": 1, "amount_cents": 70001, "due_on": "2026-11-24"}, missed_count=1)
    raw = {"profile.json": case.profile.model_dump(mode="json"), "flow.json": [case.transactions[0].model_dump(mode="json")]}
    stored = {"case": doc, "loan": loan}
    deps = SimpleNamespace(store=SimpleNamespace(read=lambda _, key, pk: stored.get(key), replace=lambda *_: True,
                                                 prior_contact_slots=lambda borrower, lo, hi: []),
        raw=SimpleNamespace(get_json=lambda _, key: raw[key]), clock=lambda: datetime.now(timezone.utc),
        pseudonym_key=b"x"*32, agents=None, collections_model="c", collections_auto_send=True)
    run_collections(deps, "loan", "case")
    assert doc["proposal"]["status"] == "pending_officer" and "$700.01" in doc["proposal"]["text"]
    assert not doc["collections"]["contacts"]


def test_reviewed_activity_uses_native_tools_and_masks_source_names():
    from types import SimpleNamespace
    from agents.runtime import AgentRun
    from mockapis.synth import generate_usd_case
    from journey.activities import assess_credit
    case = generate_usd_case("seller-bakery-20", date(2026, 11, 24), 120)
    txn = case.transactions[0].model_copy(update={"description": "Payroll Jamie Park", "amount_cents": 70001,
                                                  "txn_type_code": "PG_SETTLE"})
    profile = case.profile.model_dump(mode="json")
    source = {"profile.json": profile, "transactions.json": [txn.model_dump(mode="json")]}
    seen = []

    class Runner:
        def run(self, spec, text, handlers, *, register=None):
            seen.append((spec.definition(), text))
            if handlers:
                rows = handlers["query_transactions"]({"category": "revenue", "limit": 1})
                seen.append(("transactions", rows))
                output = draft("Verify the $700.01 deposit.")
                output.claims[0].txn_ids = [txn.txn_id]
                output.claims[0].metric_ids = []
            else:
                output = uw.ReviewerOutput.model_validate(dict(summary_supported=True, score_supported=True, check_verdicts=[], feedback="",
                    verdicts=[dict(claim_index=0, supported=True, reason="The deposit matches the transaction.")]))
            return AgentRun(spec.name, "1", "", output, [], 10, 1, ())

    ctx = context()
    from tests.orchestrator.test_activities import MemoryStore
    store = MemoryStore()
    store.upsert("consents", dict(id="c", status="granted", **META))
    deps = SimpleNamespace(store=store, raw=SimpleNamespace(get_json=lambda _, k: source[k]), agents=Runner(), analyst_model="a",
                           reviewer_model="r", pseudonym_key=b"x"*32, clock=lambda: datetime.now(timezone.utc))
    res = assess_credit(deps, dict(application_id="app", consent_id="c", policy=ctx.policy,
        underwriting={**META, "features": ctx.features, "signals": {}, "monthly": [], "category_overrides": {txn.txn_id: "revenue"}}))
    assert res["assessment"]["currency"] == "USD" and res["assessment"]["review"]["passed"]
    english(seen)
    packet = json.dumps(seen)
    assert "Jamie Park" not in packet and "[[PERSON_" in packet and "amount_cents" in packet


def test_bad_counterfactual_cent_does_not_pass_legacy_tolerance():
    candidate = draft("Verify the $700.01 deposit.")
    candidate.counterfactuals = [uw.DraftCounterfactual(metric_id="M:mkt_pending_settlement_cents",
        current=70002, target=80000, explanation="Verify future deposits.")]
    assert uw.check_grounding(candidate, context())


def test_alert_and_chat_reject_mixed_evidence_before_model():
    from dataclasses import replace
    ctx = context()
    with pytest.raises(ValueError):
        replace(ctx, signals={"new_installment_krw": 70001})
    with pytest.raises(ValueError):
        build_snapshot({"doc": dict(META, requested_amount_cents=70001),
                        "policy": dict(max_amount_krw=70001, decision="refer")})


def test_grievance_reply_cannot_add_a_fee_or_unrecorded_promise():
    promise = "We guarantee approval next time and a $7.999 fee."
    facts = notices.grievance_facts(META, {"outcome": "uphold", "reason": promise})
    reply = notices.write_grievance_reply(facts)
    assert reply.source == "template" and "fee" not in reply.body and "guarantee" not in reply.body
    assert notices.check_grievance_reply(facts, notices.Draft(title=reply.title, body=f"{reply.body} {promise}"))


def test_english_officer_edit_cannot_turn_collection_into_new_credit():
    case = collections.RepaymentCase.from_doc(dict(META, case_id="c", loan_id="l",
        installment={"no": 1, "amount_cents": 70001, "due_on": "2026-11-24"}, missed_count=1))
    proposal = {"status": "pending_officer", "script_id": "missed_payment"}
    for text in ("Offer $300 instead", "We will sue if you do not pay.", "Your balance is $700.02."):
        result = collections.settle_proposal(proposal, "modify", text=text, include_hardship=False, reason="audit",
            contacts=[], now=datetime.now(timezone.utc), officer_id="o", case=case)
        assert result.contact is None and result.errors


def test_notice_does_not_persist_exception_body():
    class Broken:
        def run(self, *args):
            raise RuntimeError("비공개 applicant details")

    consent = dict(META, purpose="Working capital", scopes=["account"], expires_at="2026-12-01T00:00:00+09:00")
    note = notices.write_notice(notices.consent_facts("renewal", consent), runner=Broken(), model="n")
    assert "applicant details" not in str(note.as_dict()) and note.source == "template"


def test_alert_rejected_tool_arguments_are_not_a_stored_system_narrative():
    from agents.runtime import AgentRun, ToolCall
    ctx = EwContext("alert", "loan", 1, date(2026, 11, 24), "retail", ["inflow_drop"],
        [{"week": 1, "revenue_vs_expected": 0.5}], {}, [], {}, str, dict(META, amount_cents=500000))

    class Runner:
        def run(self, spec, text, handlers):
            args = {"summary": "Unverified private text", "signals": []}
            rejected = handlers["raise_alert"](args)
            out = spec.output_model(stage="watch", why_now="No verified change.", outlook="Keep watching.",
                                    reason="No verified alert.")
            return AgentRun(spec.name, "1", "", out, [ToolCall("raise_alert", args, rejected)], 10, 1)

    result = investigate_usd(ctx, runner=Runner(), model="e")
    assert result.alert is None and result.record["tool_calls"] == [{"name": "raise_alert", "error": True}]
    assert "Unverified private text" not in str(result.record)
    english(result.record)


def test_native_alert_tool_refuses_legacy_settlement_rows():
    with pytest.raises(ValueError):
        EwContext("a", "l", 1, date(2026, 11, 24), "retail", ["settlement_hold"],
            [{"week": 1, "held_cents": 70001}], {}, [], {}, str, dict(META, amount_cents=500000),
            pg_weeks=[{"week": 1, "platforms": {"coupang": {"held_krw": 70001}}}])


def test_usd_chat_has_no_opinion_when_review_is_missing():
    from agents.officer_chat import OfficerChat
    snapshot = {"application": dict(META, requested_amount_cents=500000),
                "agent_opinion": {"recommendation": "approve", "review_passed": False}}
    answer = OfficerChat(None, "c").ask(snapshot, [], "What is the recommendation?")
    assert "no current reviewed opinion" in answer.answer


def test_grievance_can_explain_recorded_policy_evidence_not_borrower_text():
    app = {**META, "officer_decision": {"decision": "decline"},
           "policy": {**META, "reason_codes": [{"code": "R002", "message": "DSCR below 1.0",
                                               "field": "dscr", "observed": 0.8, "threshold": 1.0}]}}
    facts = notices.grievance_facts(app, {"outcome": "uphold", "reason": "감사 원문"})
    note = notices.write_grievance_reply(facts)
    assert "DSCR below 1.0" in note.body and not notices.check_grievance_reply(
        facts, notices.Draft(title=note.title, body=note.body))


@pytest.mark.parametrize("text", ["Verify the CAD $700.01 deposit.", "Verify the A$700.01 deposit."])
def test_non_us_dollar_is_not_usd_evidence(text):
    assert uw.check_grounding(draft(text), context())


def test_requested_dollars_cannot_be_replaced_by_another_cited_amount():
    candidate = draft("Approve the requested $700.01 in full.")
    assert uw.check_grounding(candidate, context())
    candidate.claims[0].metric_ids = ["M:requested_amount_cents", "P:max_amount_cents"]
    candidate.claims[0].text = "Policy limit: $5,000.00. Approve the requested $5,000.00 in full."
    assert not uw.check_grounding(candidate, context())


@pytest.mark.parametrize("text", ["Approval of $700.01 is appropriate.", "Extend credit of $700.01.", "Extend credit of $ 700.01.",
                                  "The principal should be $700.01.", "Verify the $700.01 deposit. Offer that amount.",
                                  "Verify the $700.01 deposit. Disburse that sum."])
def test_cited_deposit_cannot_be_reassigned_as_principal(text):
    assert uw.check_grounding(draft(text), context())


@pytest.mark.parametrize("clause", ["Set the loan principal to that amount.", "Size the facility accordingly.",
                                   "The principal equals the preceding figure."])
def test_usd_evidence_cannot_be_repurposed_in_either_agent(clause):
    text = f"Verify the $700.01 deposit. {clause}"
    case = collections.RepaymentCase.from_doc(dict(META, case_id="c", loan_id="l",
        installment={"no": 1, "amount_cents": 70001, "due_on": "2026-11-24"}, missed_count=1))
    ctx = collections.CollectionsContext(case, [], datetime.now(timezone.utc), str)
    assert ctx.propose(dict(script_id="missed_payment", reason=text)).get("error")
    assert ctx.draft is None
    assert uw.check_grounding(draft(text), context())


def test_usd_propose_distinguishes_a_balance_from_a_new_credit_amount():
    case = collections.RepaymentCase.from_doc(dict(META, case_id="c", loan_id="l",
        installment={"no": 1, "amount_cents": 70001, "due_on": "2026-11-24"}, missed_count=1))
    ctx = collections.CollectionsContext(case, [], datetime.now(timezone.utc), str)
    assert ctx.propose(dict(script_id="missed_payment", reason="Extend credit of $700.01.")).get("error")
    assert ctx.propose(dict(script_id="missed_payment", reason="Make a counteroffer at half the balance.")).get("error")
    assert ctx.propose(dict(script_id="missed_payment", reason="The outstanding balance is $700.01."))["accepted"]


def test_upheld_approval_renders_original_amount_not_policy_limit():
    app = dict(META, officer_decision=dict(decision="approve", amount_cents=70001),
               policy=dict(META, decision="eligible", max_amount_cents=90000))
    facts = notices.grievance_facts(app, dict(outcome="uphold", reason="Recorded reason"))
    note = notices.write_grievance_reply(facts)
    assert "$700.01" in note.body and "$900.00" not in note.body and "upheld" in note.body


@pytest.mark.parametrize("text", ["Your balance is CHF 1.", "Your balance is $700.01 trillion.",
                                  "Your balance is seven million pesos.", "Your balance is 1."])
def test_usd_final_contact_cannot_invent_money(text):
    case = collections.RepaymentCase.from_doc(dict(META, case_id="c", loan_id="l",
        installment={"no": 1, "amount_cents": 70001, "due_on": "2026-11-24"}, missed_count=1))
    proposal = {"status": "pending_officer", "script_id": "missed_payment"}
    for edited, accepted in ((text, False), ("Your balance is $700.01.", True)):
        result = collections.settle_proposal(proposal, "modify", text=edited, include_hardship=False, reason="audit",
            contacts=[], now=datetime(2026,11,24,3,tzinfo=timezone.utc), officer_id="o", case=case)
        assert (result.contact is not None) == accepted
