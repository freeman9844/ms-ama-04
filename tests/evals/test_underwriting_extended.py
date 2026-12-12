"""확장 심사: 오프라인 HTTP 에뮬레이터로 실제 반성 루프·계량과 비교 분모를 검증한다."""

import httpx
import pytest

from evals import datasets
from evals.__main__ import load_prices
from evals.backend import Models, fake_backend
from evals.judge import Judge
from evals.metering import Meter
from evals.runner import EvalRunner
from evals.suites import underwriting, underwriting_extended

MODELS = Models()
FULL, MINI = MODELS.full, MODELS.mini


@pytest.fixture
def backend():
    meter = Meter(load_prices(), 5.0)
    fake = fake_backend(meter, MODELS)
    runner = EvalRunner(fake.agents, meter)
    try:
        yield fake.fake, meter, runner
    finally:
        runner.cleanup()
        fake.close()


def _run(backend, cases, repeats=2):
    _, meter, runner = backend
    return underwriting_extended.run(
        cases, [FULL, MINI], repeats=repeats, reviewer_model=MODELS.reviewer, meter=meter,
        runner=runner, pseudonym_key=b"k" * 32, judge=Judge(runner, MODELS.judge),
    )


def _drafts(fake, change):
    original = fake._analyst_draft

    def draft(state, text, results):
        out = original(state, text, results)
        if isinstance(out, dict):
            change(out)
        return out

    fake._analyst_draft = draft


def test_repeat_isolation(backend):
    fake, meter, runner = backend
    case = datasets.underwriting_cases()[0]
    choices = iter(["approve", "refer", "refer", "decline"])
    inputs = []
    original = fake._analyst_draft

    def draft(state, text, results):
        out = original(state, text, results)
        inputs.append((text, results))
        if isinstance(out, dict):
            rec = next(choices)
            out.update(recommendation=rec, approval_score={"approve": 80, "refer": 50, "decline": 20}[rec])
            if rec == "refer":
                out["summary"] += " Additional verification is needed." * 3
        return out

    fake._analyst_draft = draft
    result = _run(backend, [case])
    rows = result["cases"]
    assert [(r["case"], r["repeat"], r["config"]) for r in rows] == [
        (case.case_id, n, m) for n in (1, 2) for m in (FULL, MINI)]
    assert [r["draft_recommendations"] for r in rows] == [["approve"], ["refer"], ["refer"], ["decline"]]
    assert inputs[:2] == inputs[2:4] == inputs[4:6] == inputs[6:]
    assert rows[0]["cost_usd"] != rows[2]["cost_usd"]
    for model in (FULL, MINI):
        calls = meter.model_calls(suite="underwriting_extended", config=model)
        keys = {c.case for c in calls}
        assert len(keys) == 2
        assert {c.case for c in meter.model_calls(suite="judge", config=model)} == keys
        assert {r["case"] for r in runner.runs if r["config"] == model and r["tools"]} == keys
        for row in (r for r in rows if r["config"] == model):
            costs = [c.cost_usd for c in calls if c.case == row["attempt_id"]]
            assert costs and row["cost_usd"] == round(sum(costs), 6)
        assert result["configs"][model]["judge_mean"]["n"] == 2


@pytest.mark.parametrize("agent, drafted", [("analyst", 0), ("reviewer", 1)])
def test_assess_http_error_is_not_a_review_rejection(backend, monkeypatch, agent, drafted):
    fake, meter, _ = backend
    original = fake._respond
    failed = False

    def respond(body):
        nonlocal failed
        if not failed and body["agent_reference"]["name"].startswith(f"eval-underwriting-{agent}-"):
            failed = True
            return httpx.Response(400, json={"error": "bad request"})
        return original(body)

    monkeypatch.setattr(fake, "_respond", respond)
    result = _run(backend, datasets.extended_underwriting_cases()[:1])
    assert any(c.status == 400 for c in meter.model_calls())
    cfg = result["configs"][FULL]
    assert (cfg["attempted"], cfg["errors"], cfg["unavailable"], cfg["assessed"]) == (2, 1, 0, 1)
    assert result["cases"][0]["status"] == "error"
    assert [(f["type"], f["config"], f["repeat"]) for f in result["failures"]] == [("agent_error", FULL, 1)]
    assert f"{agent}_unavailable" in result["failures"][0]["detail"]
    counts = cfg["metric_counts"]
    assert counts["final_grounding_rate"] == {"numerator": 1 + drafted, "denominator": 1 + drafted}
    assert counts["review_pass_rate"] == {"numerator": 1, "denominator": 1 + drafted}
    assert counts["policy_agreement_rate"]["denominator"] == cfg["boundary"]["triggered"]["assessed"] == 1
    assert result["comparison"]["compared"] == 1 and cfg["incomparable"] == 1


def test_reusing_backend_counts_only_current_drafts_and_calls(backend):
    fake, meter, _ = backend
    cases = datasets.underwriting_cases()[:1]
    first = _run(backend, cases, repeats=1)
    start = len(meter.records)
    _drafts(fake, lambda out: out.update(recommendation="refer", approval_score=50))
    second = _run(backend, cases, repeats=1)
    assert first["cases"][0]["draft_recommendations"] == ["approve"]
    for row in second["cases"]:
        assert row["draft_recommendations"] == ["refer"]
        cfg = second["configs"][row["config"]]
        calls = [c for c in meter.records[start:] if c.suite == "underwriting_extended"
                 and c.config == row["config"] and c.kind == "agent"]
        assert cfg["model_calls"] == row["model_calls"] == len(calls) == 3
        assert cfg["cost_per_case_usd"] == cfg["cost_usd"] == row["cost_usd"] == round(sum(c.cost_usd for c in calls), 6)


def test_direct_run_excludes_partially_unpriced_average(backend):
    _, meter, _ = backend
    del meter.prices[FULL]
    result = _run(backend, datasets.underwriting_cases()[:1], repeats=1)
    cfg = result["configs"][FULL]
    assert cfg["unpriced_calls"] > 0 and cfg["cost_usd"] > 0
    assert cfg["cost_per_case_usd"] is None
    assert result["configs"][MINI]["cost_per_case_usd"] > 0


def test_incomplete_and_disagreeing_opinions(backend):
    fake, _, _ = backend
    cases = datasets.extended_underwriting_cases()[1:4]
    # 첫 사례의 두 번째 회차에서 한쪽만 세 라운드 모두 근거 검사 반려.
    choices = iter(["approve", "approve", None, None, None, "approve",
                    "approve", "approve", "refer", "approve",
                    "approve", "approve", "approve", "approve"])

    def change(out):
        rec = next(choices)
        if rec is None:
            out["approval_score"] = 0
        elif rec == "refer":
            out.update(recommendation="refer", approval_score=50)

    _drafts(fake, change)
    result = _run(backend, cases)
    cfg = result["configs"][FULL]
    assert (cfg["planned"], cfg["attempted"], cfg["assessed"], cfg["unavailable"], cfg["errors"],
            cfg["skipped"]) == (6, 6, 5, 1, 0, 0)
    assert (cfg["comparable"], cfg["incomparable"], cfg["agreed"], cfg["agreement_rate"]) == (2, 1, 1, .5)
    assert cfg["recommendations"] == {
        cases[0].case_id: {"approve": 1}, cases[1].case_id: {"approve": 1, "refer": 1}, cases[2].case_id: {"approve": 2}}
    assert result["configs"][MINI]["agreement_rate"] == 1
    assert result["comparison"] == {"compared": 5, "agreed": 4, "agreement_rate": .8}
    assert {(f["case"], f["repeat"], f["config"]) for f in result["failures"]} == {(cases[0].case_id, 2, FULL)}
    assert {f["type"] for f in result["failures"]} == {"grounding_failed", "review_not_passed"}


def test_boundary_citations(backend):
    fake, _, _ = backend
    cases = datasets.extended_underwriting_cases()[:12]
    # 첫 초안은 관측값을 인용하지만 반려된다. 수정본의 임계값만으로는 인용 성공이 아니다.
    index = iter(range(25))

    def change(out):
        i = next(index)
        if i == 0:
            out["approval_score"] = 90
        elif i in (1, 2):
            out["claims"] = [dict(out["claims"][0], metric_ids=[f"P:R003:{'threshold' if i == 1 else 'observed'}"])]
        elif i == 3:
            out["officer_checks"] = [{"text": "Check store history.", "metric_ids": ["M:mkt_days_since_suspension"]}]

    _drafts(fake, change)
    result = _run(backend, cases, repeats=1)
    first, second, third = result["cases"][:3]
    assert first["rounds"] == 2 and first["boundary_cited"] is False
    assert second["boundary_cited"] and third["boundary_cited"]
    cfg = result["configs"][FULL]
    assert cfg["boundary"]["triggered"] == {"assessed": 3, "cited": 2, "citation_rate": .6667}
    assert cfg["boundary"]["not_triggered"] == {"assessed": 6, "cited": 1, "citation_rate": .1667}
    assert result["configs"][MINI]["boundary"]["not_triggered"]["cited"] == 0
    assert cfg["agreement_rate"] is None and cfg["incomparable"] == 12
    assert result["failures"] == []


def test_error_and_budget_preserve_remaining_pairs(backend, monkeypatch):
    _, meter, _ = backend
    cases = datasets.extended_underwriting_cases()[:2]
    real = underwriting.assess
    calls = iter(range(4))

    def flaky(*args, **kwargs):
        n = next(calls)
        if n == 0:
            raise RuntimeError("first attempt failed")
        if n == 3:
            meter.budget_usd = meter.spent_usd
        return real(*args, **kwargs)

    monkeypatch.setattr(underwriting, "assess", flaky)
    result = _run(backend, cases)
    assert result["partial"] and result["skipped"] == 4
    assert [r["status"] for r in result["cases"]] == ["error", "ok", "ok", "ok"]
    assert [(f["type"], f["config"], f["repeat"]) for f in result["failures"]] == [("agent_error", FULL, 1)]
    cfg = result["configs"][FULL]
    assert (cfg["attempted"], cfg["errors"], cfg["skipped"], cfg["incomparable"]) == (2, 1, 2, 2)
    assert cfg["agreement_rate"] is None and cfg["boundary"]["not_triggered"]["citation_rate"] is None
    assert result["configs"][MINI]["comparable"] == result["comparison"]["compared"] == 1


def test_zero_budget_has_no_denominators(backend):
    _, meter, _ = backend
    meter.budget_usd = 0
    result = _run(backend, datasets.underwriting_cases()[:1])
    assert result["partial"] and result["skipped"] == 4 and not meter.records
    assert result["comparison"] == {"compared": 0, "agreed": 0, "agreement_rate": None}
    assert all(cfg["agreement_rate"] is None and cfg["incomparable"] == 1 for cfg in result["configs"].values())


@pytest.mark.parametrize(("repeats", "models"), [
    (0, [FULL, MINI]), (-1, [FULL, MINI]), (1, [FULL, FULL]),
    (1, []), (1, [FULL]), (1, [FULL, MINI, "third-model"]),
])
def test_invalid_plan_is_rejected_before_attempts(backend, repeats, models):
    _, meter, runner = backend
    with pytest.raises(ValueError):
        underwriting_extended.run(
            datasets.underwriting_cases()[:1], models, repeats=repeats, reviewer_model=MODELS.reviewer,
            meter=meter, runner=runner, pseudonym_key=b"k" * 32,
        )
    assert not meter.records
