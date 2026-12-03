import pytest
from pydantic import ValidationError

from agents.officer_answers import AnswerBlock, AnswerDraft, answer_facts, render_draft, validate_draft


def draft(text, paths=(), kind="answer"):
    return AnswerDraft(blocks=[AnswerBlock(kind=kind, text=text, evidence_paths=list(paths))])


def test_placeholder_uses_its_own_typed_fact():
    facts = answer_facts({"policy": {"max_amount_cents": 300_000}})
    reply = draft("The policy limit is [[e:policy.max_amount_cents]].", ["policy.max_amount_cents"])
    assert validate_draft(reply, facts, 500_000) == []
    assert "$3,000.00" in render_draft(reply, facts)
    assert "policy.max_amount_cents: $3,000.00" in render_draft(reply, facts)


@pytest.mark.parametrize("text,paths", [
    ("Limit [[e:unknown.path]].", ["unknown.path"]),
    ("Limit [[e:policy.max_amount_cents]].", []),
    ("Limit $3,000.", ["policy.max_amount_cents"]),
    ("The ratio is 81%.", ["policy.max_amount_cents"]),
    ("Check 2026-09-30 for R108.", ["policy.max_amount_cents"]),
    ("The limit is three thousand dollars.", ["policy.max_amount_cents"]),
    ("Policy [[e:policy.max_amount_cents]", ["policy.max_amount_cents"]),
    ("Policy [[e:[[e:policy.max_amount_cents]]]]", ["policy.max_amount_cents"]),
])
def test_unknown_uncited_and_literal_values_are_rejected(text, paths):
    facts = answer_facts({"policy": {"max_amount_cents": 300_000}})
    assert validate_draft(draft(text, paths), facts, 500_000)


@pytest.mark.parametrize("opinion", [
    {"state": "legacy", "summary": "Old approval", "claims": [{"text": "old"}]},
    {"review_passed": False, "recommendation": "approve", "summary": "Unreviewed"},
])
def test_fact_menu_excludes_unreviewed_prose(opinion):
    facts = answer_facts({"agent_opinion": opinion})
    assert "agent_opinion.recommendation" not in facts
    assert not any("summary" in path or "claims" in path for path in facts)
    assert facts["agent_opinion.state"].value in ("legacy", "unavailable")


@pytest.mark.parametrize("value", [True, float("nan"), float("inf")])
def test_boolean_nonfinite_and_missing_values_are_not_numbers(value):
    with pytest.raises(ValueError):
        answer_facts({"policy": {"max_amount_cents": value}})
    facts = answer_facts({"policy": {"max_amount_cents": None}})
    assert facts["policy.max_amount_cents"].display == "not recorded"


def test_amount_and_ratio_do_not_share_formatting():
    facts = answer_facts({"cashflow": {
        "monthly": [{"month": "2026-09", "revenue_cents": -802}],
        "settlement": {"available": True, "pg_reconciliation_ratio": .802, "pg_take_rate_trend_pp": 1.4},
    }})
    assert facts["cashflow.monthly.0.revenue_cents"].display == "-$8.02"
    assert facts["cashflow.monthly.0.month"].display == "2026-09"
    assert facts["cashflow.settlement.pg_reconciliation_ratio"].display == "80.2%"
    assert facts["cashflow.settlement.pg_take_rate_trend_pp"].display == "1.4 pp"
    assert facts["cashflow.settlement.pg_reconciliation_ratio"].unit == "percent"


def test_markup_in_evidence_is_plain_text():
    opinion = {"review_passed": True, "recommendation": "refer", "claims": [
        {"text": "<script>alert('x')</script>", "evidence": {"M:dscr": 1.4}}]}
    facts = answer_facts({"agent_opinion": opinion})
    answer = draft("[[e:agent_opinion.claims.0]]", ["agent_opinion.claims.0"])
    assert validate_draft(answer, facts, None) == []
    assert isinstance(render_draft(answer, facts), str)


def test_invalid_placeholder_is_not_rendered():
    with pytest.raises(ValueError):
        render_draft(draft("The value is [[e:unknown.path]].", ["unknown.path"]), {})


@pytest.mark.parametrize("text", [
    "Lend [[e:policy.max_amount_cents]].",
    "Reduce the loan to [[e:policy.max_amount_cents]].",
    "Approve the full request.",
])
def test_bounds_and_counteroffer_are_rejected(text):
    facts = answer_facts({"policy": {"max_amount_cents": 300_000}})
    assert validate_draft(draft(text, ["policy.max_amount_cents"]), facts, 500_000)
    with pytest.raises(ValidationError):
        AnswerDraft(blocks=[AnswerBlock(kind="answer", text="x", evidence_paths=[])] * 6)
    with pytest.raises(ValidationError):
        draft("x" * 601)


def test_duplicate_refs_and_ungrounded_explanations_are_rejected():
    facts = answer_facts({"policy": {"max_amount_cents": 300_000}})
    assert validate_draft(draft("A fact.", ["policy.max_amount_cents"] * 2), facts, None)
    assert validate_draft(draft("The business is healthy."), facts, None)


def test_unavailable_state_is_explicit_and_not_an_invented_zero():
    facts = answer_facts({})
    assert facts["marketplace.available"].value is False
    assert facts["agent_opinion.state"].value == "unavailable"
    assert "cashflow.features.dscr" not in facts
    assert validate_draft(draft("The requested evidence is not available."), facts, None) == []


def test_platform_names_and_unapproved_officer_amount_have_correct_identity():
    facts = answer_facts({
        "marketplace": {"available": True, "platforms": [{"platform": "coupang", "gross_90d_cents": 100}]},
        "officer_decision": {"decision": "decline", "amount_cents": 100},
    })
    assert facts["marketplace.platforms.0.platform"].display == "Coupang"
    assert facts["marketplace.platforms.0.gross_90d_cents"].display == "$1.00"
    assert facts["officer_decision.amount_cents"].value is None


@pytest.mark.parametrize("text,paths", [
    ("Revenue declined from [[e:cashflow.monthly.0.revenue_cents]] to "
     "[[e:cashflow.monthly.1.revenue_cents]].",
     ["cashflow.monthly.0.revenue_cents", "cashflow.monthly.1.revenue_cents"]),
    ("The approved amount was [[e:officer_decision.amount_cents]].",
     ["officer_decision.amount_cents"]),
])
def test_recorded_trends_and_decisions_are_not_new_verdicts(text, paths):
    facts = answer_facts({
        "cashflow": {"monthly": [{"revenue_cents": 100_000}, {"revenue_cents": 80_000}]},
        "officer_decision": {"decision": "approve", "amount_cents": 50_000},
    })
    reply = draft(text, paths)
    assert validate_draft(reply, facts, 100_000) == []
    assert render_draft(reply, facts).startswith("Answer: ")


def test_policy_trace_cents_preserve_currency():
    facts = answer_facts({"policy": {"trace": [
        {"field": "max_amount_cents", "observed": 300_000.0, "threshold": 10_000.0},
    ]}})
    path = "policy.trace.0.threshold"
    assert facts[path].unit == "USD"
    assert facts[path].value == 10_000
    assert "$100.00" in render_draft(draft("The minimum is [[e:" + path + "]].", [path]), facts)


@pytest.mark.parametrize("value", [True, 1.5, float("inf")])
def test_policy_trace_rejects_nonintegral_cents(value):
    with pytest.raises(ValueError):
        answer_facts({"policy": {"trace": [{"field": "max_amount_cents", "threshold": value}]}})
