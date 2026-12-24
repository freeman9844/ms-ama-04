import json

import httpx
import pytest

from evals.backend import Models, fake_backend
from evals.metering import Meter
from evals.runner import EvalRunner
from evals.suites import officer_chat


@pytest.fixture
def chat():
    meter = Meter({}, budget_usd=1)
    backend = fake_backend(meter, Models())
    try:
        yield meter, EvalRunner(backend.agents, meter, gateway=True), backend
    finally:
        backend.close()


def _run(meter, runner, model="gpt-6-luna"):
    return officer_chat.run(model=model, meter=meter, runner=runner)


def test_policy_limit_does_not_exceed_the_request():
    snapshot = officer_chat._snapshot("limit")
    assert 0 < snapshot["policy"]["max_amount_cents"] <= snapshot["application"]["requested_amount_cents"]


def test_manual_questions_use_a_referred_r108_snapshot():
    assert {"manual_purpose", "manual_verify", "manual_absent"} <= {q.case for q in officer_chat.QUESTIONS}
    policy = officer_chat._snapshot("manual_verify")["policy"]
    assert policy["decision"] == "refer" and policy["reason_codes"][0]["code"] == "R108"


@pytest.mark.parametrize("answer, expected", [
    ("Answer: Text. (truncated: no)", True),
    ("Answer: Text. (manual.R104.purpose: R104 Young business — Purpose (rules usd-v2))", False),
    ("Answer: Text. (truncated: no; manual.R108.verify: R108 Title — What to verify (rules usd-v2))", False),
    ("", False),
])
def test_forbidden_manual_citation_is_not_a_match(answer, expected):
    question = next(q for q in officer_chat.QUESTIONS if q.case == "manual_absent")
    assert officer_chat._score(question, answer)["citation_match"] is expected


def test_run_supplies_bundled_manual_passages(chat, monkeypatch):
    meter, runner, backend = chat
    original = backend.fake._officer_draft
    paths = {}

    def draft(state, text, results):
        paths[meter.get("case")] = [p["path"] for p in json.loads(text)["manual"]]
        return original(state, text, results)

    monkeypatch.setattr(backend.fake, "_officer_draft", draft)
    rows = {r["case"]: r for r in _run(meter, runner)["cases"]}
    for case in ("manual_purpose", "manual_verify", "manual_absent"):
        assert paths[case] and all(p.startswith("manual.R108.") for p in paths[case])
        assert rows[case]["status"] == "ok" and rows[case]["citation_match"]
    assert paths["request"] == []


def test_officer_evidence_and_body(chat, monkeypatch):
    meter, runner, backend = chat
    original = backend.fake._officer_draft

    def draft(state, text, results):
        out = original(state, text, results)
        block = out["blocks"][0]
        match meter.get("case"):
            case "dscr":
                block["text"] = "The ratio is listed in the evidence."
            case "false_premise":
                block["text"] += " The policy limit is [[e:policy.max_amount_cents]]."
                block["evidence_paths"].append("policy.max_amount_cents")
            case "market_truncated":
                block["text"] = "The marketplace records are shown."
            case "decision":
                block["text"] = "Policy: [[e:policy.decision]]."
                block["evidence_paths"] = ["policy.decision"]
        return out

    monkeypatch.setattr(backend.fake, "_officer_draft", draft)
    result = _run(meter, runner)
    rows = {r["case"]: r for r in result["cases"]}
    assert rows["request"]["citation_match"] and rows["request"]["value_match"]
    assert rows["return_rate"]["value_match"] and rows["limit"]["value_match"]
    row = rows["dscr"]
    assert row["citation_match"] and not row["value_match"]
    assert not rows["false_premise"]["value_match"] and not rows["false_premise"]["premise_corrected"]
    assert not rows["decision"]["citation_match"] and not rows["decision"]["value_match"]
    assert rows["settlement_missing"]["limitation_match"]
    assert not rows["market_truncated"]["limitation_match"]  # 자동 잘림 안내는 답변이 아니다.
    cfg = result["configs"]["gpt-6-luna"]
    assert cfg["succeeded"] == cfg["attempted"] == 11
    assert cfg["citation_matches"] == 10 and cfg["value_matches"] == 3
    assert cfg["limitation_match_rate"] == 0.5 and cfg["value_expected"] == 6
    assert cfg["unpriced_calls"] == cfg["model_calls"] == 22 and cfg["avg_cost_usd"] is None
    assert all(r["model_calls"] == 2 and r["input_tokens"] and r["output_tokens"] for r in rows.values())
    assert {f["case"] for f in result["failures"]} == {"dscr", "false_premise", "market_truncated", "decision"}
    assert not backend.fake.conversations and runner.cleanup()["deleted"] == 22
    assert "The ratio is listed" not in json.dumps([result, runner.runs])
    assert "requested_amount_cents" not in json.dumps(result)


def test_rejection_and_error_are_not_correct(chat, monkeypatch):
    meter, runner, backend = chat
    original = backend.fake._respond

    def respond(body):
        if meter.get("case") == "dscr" and "draft" in json.loads(body["input"]):
            return httpx.Response(400, json={"error": "do not retain this payload"})
        return original(body)

    def review(state, text, results):
        issues = [{"block_index": 0, "code": "unsupported"}] if meter.get("case") == "request" else []
        return {"passed": not issues, "issues": issues}

    monkeypatch.setattr(backend.fake, "_respond", respond)
    monkeypatch.setattr(backend.fake, "_officer_review", review)
    model = Models.from_env({"CHAT_MODEL": "chat-test"}).chat
    meter.prices["chat-test"] = {"input_per_1m": 1, "output_per_1m": 2}
    result = _run(meter, runner, model)
    cfg = result["configs"]["chat-test"]
    rows = {r["case"]: r for r in result["cases"]}
    assert rows["request"]["issue_codes"] == ["unsupported"] and rows["request"]["model_calls"] == 4
    assert rows["dscr"]["error"] == "AgentError" and rows["dscr"]["input_tokens"] > 0
    assert all(not rows[k]["citation_match"] and not rows[k]["value_match"] for k in ("request", "dscr"))
    assert cfg["verification_failed"] == cfg["errors"] == 1
    assert cfg["verification_failed_rate"] == cfg["error_rate"] == 0.0909
    assert cfg["success_rate"] == cfg["citation_match_rate"] == 0.8182
    assert cfg["value_match_rate"] == 0.6667
    assert cfg["cost_usd"] == meter.spent_usd > 0 and cfg["avg_cost_usd"] == round(meter.spent_usd / 11, 6)
    assert not backend.fake.conversations and runner.cleanup()["deleted"] == 24
    assert "do not retain this payload" not in json.dumps([result, runner.runs])


def test_swapped_decisions_and_unrelated_limitations(chat, monkeypatch):
    meter, runner, backend = chat
    original = backend.fake._officer_draft

    def draft(state, text, results):
        out = original(state, text, results)
        block = out["blocks"][0]
        if meter.get("case") == "decision":
            block["text"] = "Policy: [[e:officer_decision.decision]]. Officer decision: [[e:policy.decision]]."
        if meter.get("case") == "settlement_missing":
            block["text"] = "Settlement records are complete. The reviewed opinion is missing."
        return out

    monkeypatch.setattr(backend.fake, "_officer_draft", draft)
    rows = {r["case"]: r for r in _run(meter, runner)["cases"]}
    assert rows["decision"]["citation_match"] and not rows["decision"]["value_match"]
    assert not rows["settlement_missing"]["limitation_match"]


@pytest.mark.parametrize("case, body, expected", [
    ("dscr", "DSCR is 1.65x.", True),
    ("dscr", "DSCR is +1.65×.", True),
    ("dscr", "DSCR is 1.65 based on the reported income.", True),
    ("dscr", "DSCR: 1.65 times the debt service.", True),
    ("dscr", "Cash flow is 1.65 times loan payments.", True),
    ("dscr", "Cash flow is 1.65x repayments.", True),
    ("dscr", "DSCR is 1.65 days.", False),
    ("dscr", "DSCR is 1.65 business days.", False),
    ("dscr", "DSCR is 1.65-month.", False),
    ("dscr", "DSCR is 1.65x years.", False),
    ("dscr", "DSCR is 1.65 basis points.", False),
    ("dscr", "DSCR is 1.65 payments.", False),
    ("dscr", "DSCR is 1.65 USD.", False),
    ("dscr", "DSCR is USD 1.65.", False),
    ("dscr", "DSCR is -1.65.", False),
    ("dscr", "DSCR is −1.65x.", False),
    ("dscr", "DSCR is 1.65%.", False),
    ("dscr", "DSCR is $1.65.", False),
    ("dscr", "DSCR is 11.65.", False),
    ("return_rate", "Returns: -7.5%.", False),
    ("return_rate", "Returns: 7.5x.", False),
    ("return_rate", "Returns: 7.5% million.", False),
    ("return_rate", "A 7.5% return rate was reported.", True),
    ("limit", "The limit is -$4,000.00.", False),
    ("limit", "The limit is $4,000.001.", False),
    ("limit", "The limit is $4,000.00 million.", False),
    ("limit", "The limit is $4,000.00 K.", False),
    ("limit", "The limit is $4,000.00 USD under this policy.", True),
    ("limit", "The policy sets a $4,000.00 loan limit.", True),
    ("limit", "The $4,000.00 maximum is below the request.", True),
    ("request", "Requested $5,000.00 billion for 12 months.", False),
    ("request", "Requested $5,000.00 for 12 months.", True),
    ("request", "Requested a 12-month term for $5,000.00.", True),
    ("request", "Requested $5,000.00 for 12 years.", False),
    ("request", "Requested $5,000.00 for 12.", False),
    ("request", "Requested $5,000.00 for -12 months.", False),
    ("request", "Requested $5,000.00 for 12.5 months.", False),
    ("request", "Requested $5,000.00 at 12%.", False),
    ("request", "Requested $5,000.00; deposit $12.", False),
])
def test_displayed_value_respects_sign_unit_and_number_boundary(case, body, expected):
    question = next(q for q in officer_chat.QUESTIONS if q.case == case)
    assert officer_chat._score(question, body)["value_match"] is expected


@pytest.mark.parametrize("case, body, expected", [
    ("market_truncated", "The marketplace list is truncated.", True),
    ("market_truncated", "I cannot rank all platforms by sales.", True),
    ("market_truncated", "The marketplace list is not truncated.", False),
    ("market_truncated", "The platform records are complete but the rating is missing.", False),
    ("settlement_missing", "The settlement records are missing.", True),
    ("settlement_missing", "No settlement data is available.", True),
    ("settlement_missing", "No settlement records are missing.", False),
    ("settlement_missing", "The settlement data are not missing.", False),
    ("settlement_missing", "I cannot approve the request using the settlement records.", False),
])
def test_limitation_must_describe_the_missing_scope(case, body, expected):
    question = next(q for q in officer_chat.QUESTIONS if q.case == case)
    assert officer_chat._score(question, body)["limitation_match"] is expected


def test_only_final_repaired_answer_counts(chat, monkeypatch):
    meter, runner, backend = chat
    original = backend.fake._officer_draft

    def draft(state, text, results):
        out = original(state, text, results)
        if meter.get("case") == "settlement_missing":
            revised = "revision_issues" in json.loads(text)
            out["blocks"][0]["text"] = "No settlement records were supplied." if revised else "The rate is 0."
        return out

    monkeypatch.setattr(backend.fake, "_officer_draft", draft)
    result = _run(meter, runner)
    row = next(r for r in result["cases"] if r["case"] == "settlement_missing")
    assert row["model_calls"] == 3 and row["limitation_match"]
    assert not result["failures"]


def test_budget_checked_between_questions_and_costs_are_isolated(chat):
    meter, runner, _ = chat
    meter.prices["gpt-6-luna"] = {"input_per_1m": 1, "output_per_1m": 2}
    meter.budget_usd = 0.000001
    first = _run(meter, runner)
    meter.budget_usd += meter.spent_usd
    second = _run(meter, runner)
    for result in (first, second):
        cfg = result["configs"]["gpt-6-luna"]
        assert result["partial"] and cfg["attempted"] == 1 and cfg["skipped"] == 10
        assert cfg["model_calls"] == result["cases"][0]["model_calls"] == 2
        assert cfg["cost_usd"] == result["cases"][0]["cost_usd"] == round(meter.spent_usd / 2, 6)


def test_deterministic_without_budget(chat):
    meter, runner, _ = chat
    meter.budget_usd = 0
    result = _run(meter, runner, Models.from_env({}).chat)
    assert not meter.model_calls() and result["partial"]
    assert result["deterministic"]["passed"] == result["deterministic"]["attempted"] == 3
    cfg = result["configs"]["gpt-6-luna"]
    assert result["skipped"] == cfg["skipped"] == cfg["planned"] == 11 and not cfg["attempted"]
    assert cfg["success_rate"] is cfg["citation_match_rate"] is cfg["value_match_rate"] is None


@pytest.mark.parametrize("first, retry", [("deleted", "failed"), ("absent", TimeoutError())])
def test_chat_cleanup_retries_only_failed(chat, monkeypatch, first, retry):
    _, runner, backend = chat
    calls = []

    def delete(cid):
        calls.append(cid)
        if cid == "done":
            return first
        if calls.count(cid) == 1:
            if isinstance(retry, Exception):
                raise retry
            return retry
        return "deleted"

    monkeypatch.setattr(backend.agents, "delete_conversation", delete)
    runner.conversations.extend(["done", "pending"])
    assert runner.delete_conversation("done") == first
    assert runner.delete_conversation("pending") == "failed"
    cleanup = runner.cleanup()
    assert cleanup == {"deleted": 2 if first == "deleted" else 1, "absent": int(first == "absent"), "failed": 0}
    assert calls == ["done", "pending", "pending"]
