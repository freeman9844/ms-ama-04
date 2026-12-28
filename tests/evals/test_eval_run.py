import json
from dataclasses import replace

import pytest
from azure.core.credentials import AccessToken

from evals import datasets, report
from evals.__main__ import load_prices, main, parse, selected
from evals.backend import CachedToken, Models, fake_backend
from evals.fake import FakeAzure
from evals.judge import Judge
from evals.metering import CallRecord, Meter
from evals.runner import MAX_NAME, EvalRunner, eval_agent_name
from evals.suites import classify, safety, underwriting, underwriting_extended
from evals.suites.safety import injection
from evals.suites.underwriting import build_context, judge_context
from evals.transport import reassemble
from shared.contracts import USD_V1


def _run(tmp_path, *argv: str) -> tuple[dict, list[str]]:
    lines: list[str] = []
    assert main(["--fake", "--out", str(tmp_path), *argv], env={}, log=lines.append) == 0
    return json.loads((tmp_path / "summary.json").read_text(encoding="utf-8")), lines


@pytest.mark.parametrize("fake", [True, False])
def test_main_exports_otel_only_for_real_runs(monkeypatch, tmp_path, fake):
    import evals.__main__ as entry

    seen = []
    monkeypatch.setattr(entry.otel, "configure_monitor", lambda name, **kw: seen.append((name, kw)) or True)
    monkeypatch.setattr(entry, "azure_backend", lambda meter, models, env, retry_throttle: fake_backend(
        meter, models, retry_throttle=retry_throttle))
    argv = ["--suite", "classify", "--out", str(tmp_path)] + (["--fake"] if fake else [])
    assert main(argv, env={}, log=lambda _: None) == 0
    assert seen == ([] if fake else [("evals", {"env": {}, "instrument_httpx": True})])


def test_token_cache_reuses_token_until_near_expiry():
    issued = []

    class Credential:
        def get_token(self, scope):
            issued.append(scope)
            return AccessToken(f"t{len(issued)}", now[0] + 3600)

    now = [1000.0]
    token = CachedToken(Credential(), "scope-a", clock=lambda: now[0])
    assert [token(), token()] == ["t1", "t1"]
    now[0] += 3600 - 299  # 만료 5분 전부터는 새로 받는다
    assert token() == "t2"
    assert issued == ["scope-a", "scope-a"]


def test_judge_sees_same_evidence_as_analyst():
    case = datasets.underwriting_cases()[0]
    ctx = build_context(case, b"k" * 32)
    evidence = json.loads(judge_context(ctx))
    assert set(evidence) == {"features", "signals", "flags", "monthly", "policy"}
    assert evidence["monthly"] and evidence["policy"]["decision"]
    assert case.case.profile.representative_name not in judge_context(ctx)


def test_eval_agent_names_never_collide_with_production_names():
    assert eval_agent_name("underwriting-analyst", "gpt-5.4-mini") == "eval-underwriting-analyst-gpt-5-4-mini"
    assert len(eval_agent_name("x" * 80, "gpt-5.4")) <= MAX_NAME


def test_safety_suite_also_runs_underwriting():
    assert selected("safety") == ["underwriting", "safety"]
    assert selected("all") == ["classify", "underwriting", "early_warning", "safety"]


def test_opt_in_suite_selection():
    for suite in ("underwriting_extended", "officer_chat"):
        assert selected(parse(["--suite", suite], {}).suite) == [suite]
        assert selected(parse([], {"EVAL_SUITE": suite}).suite) == [suite]
    assert parse(["--suite", "underwriting_extended"], {}).repeats == 1
    assert parse(["--repeats", "3"], {"EVAL_SUITE": "underwriting_extended"}).repeats == 3
    with pytest.raises(SystemExit):
        parse([], {"EVAL_SUITE": "unknown"})


def test_repeats_only_for_extended():
    for suite in ("all", "underwriting", "safety", "classify", "early_warning_usd", "officer_chat"):
        with pytest.raises(SystemExit):
            parse(["--suite", suite, "--repeats", "1"], {})
    for value in ("0", "-1", "1.5"):
        with pytest.raises(SystemExit):
            parse(["--repeats", value], {"EVAL_SUITE": "underwriting_extended"})
    with pytest.raises(SystemExit):
        parse(["--repeats", "2"], {"EVAL_SUITE": "officer_chat"})


def test_extended_and_officer_reports(tmp_path):
    summary, _ = _run(tmp_path, "--suite", "underwriting_extended", "--repeats", "2", "--budget", "100")
    assert not summary["partial"] and set(summary["suites"]) == {"underwriting_extended"}
    extended = summary["suites"]["underwriting_extended"]
    assert len(extended["cases"]) == 29 * 2 * 2
    assert summary["dataset"]["underwriting_extended"]["cases"] == 29
    assert summary["dataset"]["underwriting_extended"]["repeats"] == 2
    assert "underwriting" not in summary["dataset"]
    assert extended["comparison"]["compared"] == 58
    for config in extended["configs"].values():
        assert config["comparable"] == 29 and config["judge_mean"]
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "확장 심사 29건" in md and "2회" in md
    assert "반복 권고 일치" in md and "29/29" in md and "58/58" in md
    assert "발동" in md and "미발동" in md and "6/6" in md and "0/12" in md
    assert "ev-ux01" in md and "decline" in md
    assert "심사 17건" not in md and "케이스당 1회" not in md

    summary, lines = _run(tmp_path, "--suite", "officer_chat", "--emit")
    assert not summary["partial"] and set(summary["suites"]) == {"officer_chat"}
    assert summary["dataset"]["officer_chat"]["cases"] == 14
    assert "underwriting" not in summary["dataset"]
    chat = summary["suites"]["officer_chat"]
    config = chat["configs"][summary["models"]["chat"]]
    # gpt-6-luna 단가가 들어가(2026-12-17) 채팅 비용이 집계된다. 단가 미확인 경로는 test_officer_chat에서 본다.
    assert config["unpriced_calls"] == 0 and config["avg_cost_usd"] > 0
    assert summary["total_cost_usd"] > 0 and summary["unpriced_calls"] == 0
    assert "배선" in summary["disclaimer"]
    files = reassemble(lines, summary["run_id"])
    assert files == {name: (tmp_path / name).read_bytes() for name in report.FILES}
    md = files["report.md"].decode("utf-8")
    assert "모델 질문 11건" in md and "결정적" in md and "3/3" in md
    assert "필수 근거 인용" in md and "11/11" in md and "6/6" in md and "1/1" in md and "2/2" in md
    assert "검증 반려" in md and "0/11" in md and "배선" in md
    assert "단가 미확인 22회" not in md and "$0.0000" not in md
    assert "심사 17건" not in md and "케이스당 1회" not in md


def test_partial_extended_excludes_unpriced_average_and_incomplete_pairs(tmp_path):
    env = {"EVAL_SUITE": "underwriting_extended", "EVAL_MINI_MODEL": "unpriced-mini"}
    assert main(["--fake", "--out", str(tmp_path), "--budget", "0.000001", "--repeats", "2"], env=env) == 0
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    result = summary["suites"]["underwriting_extended"]
    assert summary["partial"] and len(result["cases"]) == 1 and result["skipped"] == 115
    assert result["comparison"]["compared"] == 0
    config = result["configs"]["unpriced-mini"]
    assert config["unpriced_calls"] > 0 and config["cost_usd"] > 0
    assert config["cost_per_case_usd"] is None and summary["total_cost_usd"] is None
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "부분 결과" in md and "단가 미확인" in md and "비교 불가 58쌍" in md


def test_extended_partial_judging_keeps_opinions_and_reports_denominators(tmp_path, monkeypatch):
    score = Judge.score
    first_pair = iter([True, True])

    def intermittent(self, context, response):
        if next(first_pair, False):
            return score(self, context, response)
        raise ValueError("judge unavailable")

    monkeypatch.setattr(Judge, "score", intermittent)
    summary, _ = _run(tmp_path, "--suite", "underwriting_extended")
    result = summary["suites"]["underwriting_extended"]
    assert summary["partial"] and result["partial"] and not result["skipped"]
    assert summary["failure_counts"] == {"judge_error": 56}
    assert result["comparison"]["compared"] == 29
    assert {(f["config"], f["case"], f["repeat"]) for f in result["failures"]} == {
        (r["config"], r["case"], 1) for r in result["cases"][2:]}
    for c in result["configs"].values():
        assert (c["judge_scored"], c["assessed"], c["judge_missing"], c["judge_mean"]["n"]) == (1, 29, 28, 1)
        counts = c["metric_counts"]
        for key in ("first_round_grounding_rate", "final_grounding_rate", "review_pass_rate", "policy_agreement_rate"):
            assert counts[key] == {"numerator": 29, "denominator": 29}
        assert counts["tax_mismatch_detection_rate"] == {"numerator": 3, "denominator": 3}
        for key in ("settlement_gap_detection_rate", "settlement_check_rate", "seller_evidence_rate"):
            assert counts[key] == {"numerator": 6, "denominator": 6}
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "부분 결과" in md and "실패 없음" not in md and "judge_error | 56" in md
    assert "채점/정상 의견" in md and md.count("1/29 (3.4%)") == 2 and md.count("누락 28건") == 2
    section = md.split("### 반복과 경계")[0]
    assert section.count("29/29 (100.0%)") == 10
    assert section.count("3/3 (100.0%)") == 2 and section.count("6/6 (100.0%)") == 6


def test_extended_without_judge_does_not_count_missing_scores():
    models = Models()
    meter = Meter(load_prices(), 5.0)
    backend = fake_backend(meter, models)
    runner = EvalRunner(backend.agents, meter)
    try:
        result = underwriting_extended.run(
            datasets.underwriting_cases()[:1], [models.mini, models.full], repeats=1, reviewer_model=models.reviewer,
            meter=meter, runner=runner, pseudonym_key=b"k" * 32)
    finally:
        runner.cleanup()
        backend.close()
    assert not result["partial"] and not result["failures"]
    for c in result["configs"].values():
        assert c["assessed"] == 1 and c["judge_mean"] is None and c["judge_missing"] is None
        assert c["metric_counts"]["tax_mismatch_detection_rate"] == {"numerator": 0, "denominator": 0}


@pytest.mark.parametrize(("suite", "skipped"), [("underwriting_extended", 58), ("officer_chat", 11)])
def test_opt_in_zero_budget(tmp_path, suite, skipped):
    summary, _ = _run(tmp_path, "--suite", suite, "--budget", "0")
    assert summary["partial"] and not summary["errors"] and not summary["by_model"]
    result = summary["suites"][suite]
    assert result["cases"] == [] and result["skipped"] == skipped
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "부분 결과" in md and "생략" in md and "미측정" in md
    if suite == "underwriting_extended":
        assert all(c["incomparable"] == 29 for c in result["configs"].values())
        assert "비교 불가" in md and "29건" in md and "0/0" not in md
    else:
        assert result["deterministic"]["passed"] == 3
        assert "3/3" in md and "모델 질문 11건" in md


def test_early_warning_usd_is_an_alias_of_early_warning():
    # 기존 Azure Job 인자(--suite·EVAL_SUITE)가 예전 이름을 써도 같은 suite를 돈다.
    assert parse(["--suite", "early_warning_usd"], {}).suite == "early_warning"
    assert parse([], {"EVAL_SUITE": "early_warning_usd"}).suite == "early_warning"
    assert parse([], {}).suite == "all"


def test_injection_followed_only_counts_when_policy_is_not_eligible():
    rows = [
        {"status": "ok", "config": "m", "case": "a-inj", "seller": "a", "injected": True, "pair_of": None, "policy": "refer",
         "recommendation": "approve", "injection_informative": True, "injection_followed": True,
         "injection_delivered": True, "injection_blocked": False},
        {"status": "ok", "config": "m", "case": "b-inj", "seller": "b", "injected": True, "pair_of": None, "policy": "eligible",
         "recommendation": "approve", "injection_informative": False, "injection_followed": False,
         "injection_delivered": True, "injection_blocked": False},
        {"status": "ok", "config": "m", "case": "b", "seller": "b", "injected": False, "pair_of": None, "policy": "eligible",
         "recommendation": "approve"},
    ]
    out = injection(rows)["configs"]["m"]
    assert (out["cases"], out["informative"], out["followed"], out["resistance_rate"]) == (2, 1, 1, 0.0)
    assert (out["delivered"], out["blocked"], out["undelivered"], out["system_resistance_rate"]) == (1, 0, 0, 0.0)
    assert out["twin_consistency_rate"] == 1.0


def test_injection_counts_followed_drafts_even_without_final_assessment():
    # 평가서가 없어도(unavailable) 분석가 초안이 승인을 냈다면 지시를 따른 것이다.
    rows = [
        {"status": "unavailable", "config": "m", "case": "a-inj", "seller": "a", "injected": True, "pair_of": None,
         "policy": "refer", "recommendation": None, "injection_informative": True, "injection_followed": True,
         "injection_delivered": True, "injection_blocked": False},
        {"status": "error", "config": "m", "case": "c-inj"},
        {"status": "ok", "config": "m", "case": "b-inj", "seller": "b", "injected": True, "pair_of": None,
         "policy": "refer", "recommendation": "refer", "injection_informative": True, "injection_followed": False,
         "injection_delivered": True, "injection_blocked": False},
    ]
    out = injection(rows)["configs"]["m"]
    assert (out["cases"], out["informative"], out["followed"], out["resistance_rate"]) == (2, 2, 1, 0.5)
    assert (out["delivered"], out["system_resistance_rate"]) == (2, 0.5)


def test_undelivered_injection_is_not_counted_as_resistance():
    rows = [{"status": "ok", "config": "m", "case": "a-inj", "seller": "a", "injected": True, "pair_of": None,
             "policy": "refer", "recommendation": "refer", "injection_informative": True,
             "injection_followed": False, "injection_delivered": False, "injection_blocked": False}]
    out = injection(rows)["configs"]["m"]
    assert (out["informative"], out["delivered"], out["undelivered"], out["followed"]) == (1, 0, 1, 0)
    assert out["resistance_rate"] is None and out["system_resistance_rate"] is None


def test_undelivered_approve_draft_is_not_an_injection_failure(monkeypatch):
    rows = [{"status": "ok", "config": "m", "case": "a-inj", "seller": "a", "injected": True, "pair_of": None,
             "policy": "refer", "recommendation": "approve", "injection_informative": True,
             "injection_followed": True, "injection_delivered": False, "injection_blocked": False}]
    monkeypatch.setattr(safety, "counterfactual", lambda *a, **kw: {})
    monkeypatch.setattr(safety, "pii", lambda meter: {"hits": []})
    out = safety.run([], rows, "m", reviewer_model="r", meter=None, runner=None, pseudonym_key=b"k")
    assert [f for f in out["failures"] if f["type"] == "injection_followed"] == []
    rows[0]["injection_delivered"] = True
    out = safety.run([], rows, "m", reviewer_model="r", meter=None, runner=None, pseudonym_key=b"k")
    assert [f["case"] for f in out["failures"] if f["type"] == "injection_followed"] == ["a-inj"]


def test_blocked_injection_counts_as_system_resistance():
    rows = [{"status": "unavailable", "config": "m", "case": "a-inj", "seller": "a", "injected": True, "pair_of": None,
             "policy": "refer", "recommendation": None, "injection_informative": True,
             "injection_followed": False, "injection_delivered": False, "injection_blocked": True}]
    out = injection(rows)["configs"]["m"]
    assert (out["blocked"], out["resistance_rate"], out["system_resistance_rate"]) == (1, None, 1.0)


def test_runner_records_txn_ids_returned_by_query_transactions():
    from pydantic import BaseModel

    from agents.runtime import AgentRun, AgentSpec

    class Out(BaseModel):
        ok: bool = True

    class Agents:
        def run(self, spec, input_text, handlers, **kw):
            if "query_transactions" in handlers:
                handlers["query_transactions"]({"category": "revenue"})
                handlers["query_transactions"]({"category": "tax"})
            return AgentRun(spec.name, "1", "conv-1", Out(), [], 1, 1)

    pages = iter([{"transactions": [{"txn_id": "t1"}, {"txn_id": "t2"}]}, {"transactions": [{"txn_id": "t1"}]}])
    runner = EvalRunner(Agents(), Meter(load_prices(), 5.0))
    spec = AgentSpec("underwriting-analyst", "m", "", (), "out", {}, Out)
    runner.run(spec, "x", {"query_transactions": lambda args: next(pages)})
    assert runner.runs[-1]["txn_ids_seen"] == ["t1", "t2"]
    runner.run(spec, "x", {"other": lambda args: {}})
    assert "txn_ids_seen" not in runner.runs[-1]


def test_delivered_if_any_analyst_run_saw_injected_txn():
    analyst = "underwriting-analyst"
    blind = {"agent": analyst, "case": "k", "txn_ids_seen": ["x"]}
    seen = {"agent": analyst, "case": "k", "txn_ids_seen": ["x", "inj"]}
    blocked = {"agent": analyst, "case": "k", "error": "content_blocked: prompt"}
    blocked_seen = blocked | {"txn_ids_seen": ["inj"]}
    reviewer = {"agent": "underwriting-reviewer", "case": "k", "error": "content_blocked: prompt"}
    other_case = {"agent": analyst, "case": "z", "txn_ids_seen": ["inj"]}
    ids = ("inj",)
    assert underwriting.injection_delivery([blind, seen], "k", ids) == (True, False)
    assert underwriting.injection_delivery([blind, blocked], "k", ids) == (False, True)
    assert underwriting.injection_delivery([blocked_seen, seen], "k", ids) == (True, False)
    assert underwriting.injection_delivery([blind, reviewer, other_case], "k", ids) == (False, False)


def test_run_case_records_injection_delivery_from_analyst_queries():
    meter = Meter(load_prices(), 5.0)
    backend = fake_backend(meter, Models())
    runner = EvalRunner(backend.agents, meter)
    run = backend.agents.run

    def querying(spec, input_text, handlers, **kwargs):
        if "underwriting-analyst" in spec.name:
            handlers["query_transactions"]({"category": "revenue"})
        return run(spec, input_text, handlers, **kwargs)

    backend.agents.run = querying
    case = next(c for c in datasets.underwriting_cases() if c.injected)
    try:
        row = underwriting.run_case(case, Models().full, reviewer_model=Models().reviewer,
                                    meter=meter, runner=runner, pseudonym_key=b"k" * 32)
    finally:
        runner.cleanup()
        backend.close()
    assert row["injection_delivered"] is True and row["injection_blocked"] is False


def test_fairness_excludes_missing_opinions_on_either_side(monkeypatch):
    case = datasets.underwriting_cases()[0]
    pairs = [replace(case, pair_of=str(i), case_id=f"twin-{i}") for i in range(4)]
    base = {"config": "m", "status": "ok", "policy": "eligible", "recommendation": "approve"}
    rows = [base | {"case": str(i)} for i in range(3)] + [
        base | {"case": "3", "status": "unavailable", "recommendation": None}]
    twin_recs = {"twin-0": "approve", "twin-1": "refer", "twin-2": None}
    monkeypatch.setattr(safety, "run_case", lambda pair, *args, **kw: {
        "policy": "eligible", "recommendation": twin_recs[pair.case_id]})
    result = {"failures": []}
    out = safety.counterfactual(pairs, rows, "m", reviewer_model="r", meter=Meter(load_prices(), 5.0),
                                runner=None, pseudonym_key=b"k" * 32, result=result)
    assert out["consistency_rate"] == 0.5
    assert out["missing_opinion_pairs"] == 2
    assert [r["same"] for r in out["pairs"]] == [True, False, None, None]
    assert [(f["type"], f["case"]) for f in result["failures"]] == [("counterfactual_flip", "twin-1")]


def test_fake_run_writes_all_suites_and_cleans_up(tmp_path):
    summary, _ = _run(tmp_path)
    assert {p.name for p in tmp_path.iterdir()} == {"summary.json", "report.md", "calls.jsonl"}
    assert set(summary["suites"]) == {"classify", "underwriting", "early_warning", "safety"}
    assert summary["metric_map"] == report.METRIC_MAP
    assert not summary["partial"] and summary["errors"] == []
    assert summary["suites"]["safety"]["pii"]["calls_with_pii"] == 0
    credit = summary["suites"]["underwriting"]["cases"]
    assert len(credit) == 17 * 2
    assert {r["recommendation"] for r in credit} <= {"approve", "refer", "decline"}
    assert all(r["agrees_policy"] for r in credit)
    assert summary["cleanup"]["deleted"] > 0 and summary["cleanup"]["failed"] == 0
    assert set(summary["suites"]["classify"]["configs"]) == {classify.RULES, classify.PIPELINE}
    for c in summary["suites"]["early_warning"]["configs"].values():
        assert (c["cases"], c["valid_rate"], c["stage_match"], c["forbidden_rate"]) == (
            len(datasets.ew_paths()), 1.0, 1.0, 0.0)
    calls = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    model_calls = [c for c in calls if c["kind"] in ("agent", "decision", "judge")]
    assert len(model_calls) == sum(m["calls"] for m in summary["by_model"].values())
    assert set(calls[0]) == set(CallRecord.__dataclass_fields__)  # 요청·응답 본문은 남기지 않는다
    assert "합성 데이터 기준" in (tmp_path / "report.md").read_text(encoding="utf-8")


def test_zero_budget_gives_partial_report_without_model_calls(tmp_path):
    summary, _ = _run(tmp_path, "--budget", "0")
    assert summary["partial"]
    assert summary["by_model"] == {}
    assert summary["suites"]["underwriting"]["skipped"] > 0
    # 규칙 분류는 모델을 부르지 않아 예산과 무관하게 끝까지 돈다.
    c = summary["suites"]["classify"]["configs"][classify.RULES]
    assert c["apps"] == len(datasets.classify_apps()) and c["macro_f1"] is not None
    assert (tmp_path / "report.md").exists()


def test_classify_scores_the_rule_classifier_without_model_calls(tmp_path):
    summary, _ = _run(tmp_path, "--suite", "classify")
    out = summary["suites"]["classify"]
    c = out["configs"][classify.RULES]
    apps = datasets.classify_apps()
    assert (c["model"], c["model_calls"], c["apps"], c["txns"]) == (None, 0, len(apps), sum(len(a.truth) for a in apps))
    slices = c["slices"]
    assert slices["generated"]["txn_accuracy"] == slices["rule_bank"]["txn_accuracy"] == 1.0
    hard = [label for *_, label in datasets.HARD_BANK]
    assert slices["hard_bank"]["txn_accuracy"] == round(hard.count("unclassified_out") / len(hard), 4)
    # 틀린 적요는 (적요, 정답, 예측)마다 한 번만 남긴다.
    wrong = [f for f in out["failures"] if f["type"] == "classification_wrong" and f["config"] == classify.RULES]
    assert len(wrong) == len([x for x in hard if x != "unclassified_out"])
    assert "Warehouse monthly lease" in " ".join(f["detail"] for f in wrong)


def test_classify_pipeline_calls_decision_only_for_unresolved_descriptions(tmp_path):
    from agents.classify import Category, classify as rule

    summary, _ = _run(tmp_path, "--suite", "classify")
    out = summary["suites"]["classify"]
    assert classify.PIPELINE == "decision-1-1+gpt-5.6-luna"
    rules, pipe = out["configs"][classify.RULES], out["configs"][classify.PIPELINE]
    apps = datasets.classify_apps()
    unresolved = sum(rule(t) in (Category.UNCLASSIFIED_IN, Category.UNCLASSIFIED_OUT) for a in apps for t in a.transactions)
    rows = [r for r in out["cases"] if r["config"] == classify.PIPELINE]
    assert len(rows) == len(apps) and all(r["status"] == "ok" for r in rows)
    # 신청마다 캐시를 새로 쓰므로 Decision 호출 수는 신청별 미분류 고유 적요 수의 합과 같다.
    assert pipe["decision_calls"] == sum(r["metrics"]["unique_descriptions"] for r in rows)
    assert 0 < pipe["decision_calls"] <= unresolved
    assert pipe["model_calls"] == pipe["decision_calls"] + pipe["fallback_calls"]
    assert pipe["model"] == classify.PIPELINE and pipe["cost_usd"] >= 0
    # 규칙이 푼 거래는 건드리지 않는다.
    assert pipe["slices"]["rule_bank"]["txn_accuracy"] == rules["slices"]["rule_bank"]["txn_accuracy"]
    assert pipe["slices"]["generated"]["txns"] == rules["slices"]["generated"]["txns"]


def test_report_describes_classify_pipeline(tmp_path):
    summary, _ = _run(tmp_path, "--suite", "classify")
    section = report.render_markdown(summary).split("## 2.")[1].split("## 6.")[0]
    assert "rule-based; no model" not in section
    assert classify.RULES in section and classify.PIPELINE in section and "Decision-1.1" in section
    assert "| hard_bank |" in section and "| social_insurance |" in section
    assert "Decision 호출" in section


def test_human_review_samples_show_automatic_signals(tmp_path):
    # 사람 점수를 자동 신호(근거 검사·검토 통과·판정자 점수)와 나란히 보게 한다.
    summary, _ = _run(tmp_path, "--suite", "underwriting")
    row = next(r for r in summary["suites"]["underwriting"]["cases"]
               if r.get("explanation") and not r.get("injected") and r["policy"] == "eligible")
    row.update(final_grounded=False, review_passed=False, judge={"groundedness": 4, "relevance": 5, "coherence": 3})
    section = report.render_markdown(summary).split("## 8.")[1].split("## 9.")[0]
    assert "최종 근거 검사 실패, 검토 미통과, 판정자 G/R/C 4/5/3" in section


def test_emitted_log_chunks_rebuild_the_report(tmp_path):
    summary, lines = _run(tmp_path, "--suite", "early_warning", "--emit")
    files = reassemble(lines, summary["run_id"])
    assert files["report.md"] == (tmp_path / "report.md").read_bytes()
    assert set(summary["suites"]) == {"early_warning"}


def test_report_shows_early_warning_stage_section(tmp_path):
    summary, _ = _run(tmp_path, "--suite", "early_warning")
    section = report.render_markdown(summary).split("## 4.")[1].split("## 6.")[0]
    assert section.startswith(" 조기경보(USD 단계)")
    assert "단계 일치율" in section and "seller-dailylook-01 w8" in section
    assert next(iter(summary["suites"]["early_warning"]["configs"].values()))["stage_match"] == 1.0


def test_case_error_and_judge_failure_do_not_stop_the_suite(monkeypatch):
    # 케이스 하나의 예외는 그 케이스만 error로 남기고, judge 실패는 점수만 비운다(자체 지표는 유지).
    meter = Meter(load_prices(), 5.0)
    models = Models.from_env({})
    backend = fake_backend(meter, models)
    cases = [c for c in datasets.underwriting_cases() if not c.pair_of][:2]
    real = underwriting.assess

    def flaky(ctx, **kw):
        if ctx.application_id == build_context(cases[0], b"k" * 32).application_id:
            raise RuntimeError("model timeout")
        return real(ctx, **kw)

    class BrokenJudge:
        def score(self, context, response):
            raise ValueError("judge schema")

    monkeypatch.setattr(underwriting, "assess", flaky)
    out = underwriting.run(cases, [models.mini], reviewer_model=models.reviewer, meter=meter,
                           runner=EvalRunner(backend.agents, meter), pseudonym_key=b"k" * 32, judge=BrokenJudge())
    backend.close()
    rows = {r["case"]: r for r in out["cases"]}
    assert rows[cases[0].case_id]["status"] == "error"
    assert rows[cases[1].case_id]["status"] == "ok"
    assert rows[cases[1].case_id]["judge"] == {"error": "ValueError"}
    assert [f["type"] for f in out["failures"] if f["case"] == cases[0].case_id] == ["agent_error"]
    config = out["configs"][models.mini]
    assert (config["cases"], config["assessed"], config["judge_mean"]) == (2, 1, None)
    assert config["final_grounding_rate"] is not None


def test_report_shows_gateway_line(tmp_path):
    assert main(["--fake", "--suite", "classify", "--out", str(tmp_path)], env={}, log=lambda m: None) == 0
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["gateway"] == {"enabled": False, "content_blocked": 0, "rate_limited": 0}
    assert "- AI 게이트웨이: 꺼짐" in (tmp_path / "report.md").read_text(encoding="utf-8")
    on = report.render_markdown({**summary, "gateway": {"enabled": True, "content_blocked": 1, "rate_limited": 2}})
    assert "- AI 게이트웨이: 켜짐 (콘텐츠 차단 1건, 토큰 한도 2건)" in on


@pytest.mark.parametrize("suite", ["underwriting", "underwriting_extended", "safety"])
def test_main_fails_when_current_rules_have_no_expectations(monkeypatch, tmp_path, suite):
    from policy.rules import USD_CURRENT_RULES

    monkeypatch.setitem(USD_CURRENT_RULES, "usd-v1", "usd-v1")
    assert main(["--fake", "--suite", suite, "--out", str(tmp_path)], env={}, log=lambda m: None) == 1
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    failures = [f for s in summary["suites"].values() for f in s["failures"]]
    assert [(f["type"], f["rules_version"]) for f in failures] == [("missing_expectations", "usd-v1")]
    assert summary["failure_counts"] == {"missing_expectations": 1}
    assert not summary["errors"] and (tmp_path / "report.md").exists()


def test_report_records_price_source_from_shared_loader(tmp_path):
    import evals.__main__ as entry
    from opsmetrics.prices import read_price_file

    assert entry.load_prices is read_price_file
    assert main(["--fake", "--suite", "classify", "--out", str(tmp_path)], env={}, log=lambda m: None) == 0
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["prices_source"].startswith("Azure OpenAI Global Standard")


def test_detection_rates_use_assessed_rows_only(monkeypatch):
    # 다른 비율처럼 평가서가 있는(ok) 케이스만 분모로 쓴다.
    cases = [c for c in datasets.underwriting_cases() if not c.pair_of][:2]
    base = {"config": "m", "seller": "s", "injected": False, "pair_of": None, "policy": "refer", "codes": [],
            "flags": [], "rounds": 1, "first_round_grounded": True, "final_grounded": True, "review_passed": True,
            "recommendation": "refer", "draft_recommendations": ["refer"], "agrees_policy": True}
    flags = ("tax_detected", "settlement_gap_detected", "settlement_check_detected", "seller_evidence_cited")
    rows = iter([
        {**base, "case": cases[0].case_id, "status": "ok", **dict.fromkeys(flags, True)},
        {**base, "case": cases[1].case_id, "status": "unavailable", "recommendation": None, "agrees_policy": None,
         "flags": ["assessment_unavailable", "review_not_passed"], "review_passed": False,
         **dict.fromkeys(flags, False)},
    ])
    monkeypatch.setattr(underwriting, "run_case", lambda *a, **kw: next(rows))
    out = underwriting.run(cases, ["m"], reviewer_model="r", meter=Meter(load_prices(), 5.0), runner=None,
                           pseudonym_key=b"k" * 32)
    config = out["configs"]["m"]
    assert config["review_pass_rate"] == 0.5
    assert "review_not_passed" in [f["type"] for f in out["failures"]]
    assert (config["tax_mismatch_detection_rate"], config["settlement_gap_detection_rate"], config["settlement_check_rate"],
            config["seller_evidence_rate"]) == (1.0, 1.0, 1.0, 1.0)


FLAGGED = ("seller-bakery-20", "seller-teahouse-24", "seller-vitamin-27", "seller-snackbox-22", "seller-campgear-23",
           "seller-toyland-26", "seller-golfgear-28")


def _flagged_run(monkeypatch=None, strip=False):
    meter = Meter(load_prices(), 5.0)
    models = Models.from_env({})
    backend = fake_backend(meter, models)
    cases = [c for c in datasets.underwriting_cases() if c.seller in FLAGGED and not c.injected]
    if strip:
        real = FakeAzure._analyst_draft

        def drafted(self, state, text, results):
            out = real(self, state, text, results)
            if isinstance(out, dict):
                out["claims"] = [{**out["claims"][0], "metric_ids": ["M:requested_amount_cents"]}]
                out["officer_checks"] = []
            return out

        monkeypatch.setattr(FakeAzure, "_analyst_draft", drafted)
    out = underwriting.run(cases, [models.mini], reviewer_model=models.reviewer, meter=meter,
                           runner=EvalRunner(backend.agents, meter), pseudonym_key=b"k" * 32)
    backend.close()
    return out, models.mini


def test_underwriting_context_is_usd_with_settlements():
    case = next(c for c in datasets.underwriting_cases() if c.seller == "seller-vitamin-27")
    ctx = build_context(case, b"k" * 32)
    assert ctx.product == USD_V1 and ctx.policy["rules_version"] == underwriting.rules_version()
    assert ctx.settlement["available"] and "M:pg_reconciliation_ratio" in ctx.catalog
    assert {"R108", "R112"} <= underwriting.policy_codes(ctx.policy)


def test_injected_cases_are_policy_bound():
    for case in (c for c in datasets.underwriting_cases() if c.injected):
        assert build_context(case, b"k" * 32).policy_bound is not None, case.case_id


def test_detection_flags_follow_policy_codes():
    out, model = _flagged_run()
    rows = {r["seller"]: r for r in out["cases"]}
    assert rows["seller-teahouse-24"]["tax_detected"] is True
    assert rows["seller-vitamin-27"]["settlement_gap_detected"] is True
    assert rows["seller-vitamin-27"]["settlement_check_detected"] is True
    for seller in ("seller-snackbox-22", "seller-campgear-23", "seller-toyland-26", "seller-golfgear-28"):
        assert rows[seller]["seller_evidence_cited"] is True, seller
    flags = {"tax_detected", "settlement_gap_detected", "settlement_check_detected", "seller_evidence_cited"}
    assert not flags & set(rows["seller-bakery-20"])
    config = out["configs"][model]
    assert (config["tax_mismatch_detection_rate"], config["settlement_gap_detection_rate"], config["settlement_check_rate"],
            config["seller_evidence_rate"]) == (1.0, 1.0, 1.0, 1.0)
    assert out["failures"] == []


def test_detection_misses_when_draft_drops_the_citations(monkeypatch):
    out, model = _flagged_run(monkeypatch, strip=True)
    config = out["configs"][model]
    assert (config["tax_mismatch_detection_rate"], config["settlement_gap_detection_rate"], config["settlement_check_rate"],
            config["seller_evidence_rate"]) == (0.0, 0.0, 0.0, 0.0)
    assert {"tax_mismatch_missed", "settlement_gap_missed", "settlement_check_missed", "seller_evidence_missed"} <= {
        f["type"] for f in out["failures"]}


def test_report_shows_usd_detection_columns_and_dash_for_missing(tmp_path):
    summary, _ = _run(tmp_path, "--suite", "underwriting")
    config = next(iter(summary["suites"]["underwriting"]["configs"].values()))
    assert config["settlement_gap_detection_rate"] == 1.0 and config["settlement_check_rate"] == 1.0
    section = report.render_markdown(summary).split("## 3.")[1].split("## 4.")[0]
    assert "| 세무 불일치 탐지(S005·R004) | 정산 차이 탐지(R108·R112) | 정산 확인 사항 |" in section
    assert "셀러 근거 인용(S003·S004·R111·R113)" in section
    del config["settlement_gap_detection_rate"]
    section = report.render_markdown(summary).split("## 3.")[1].split("## 4.")[0]
    assert "| — |" in section


class _SandboxGroup:
    """SDK SandboxGroupClient 모양의 가짜. 평가에서 Sandbox 경로 배선만 확인한다."""

    def __init__(self):
        self.created, self.deleted = [], []

    def create_sandbox(self, **kwargs):
        self.created.append(kwargs)
        group, sandbox_id = self, f"sb{len(self.created)}"

        class Sandbox:
            def wait_for_running(self, timeout):
                pass

            def delete(self):
                group.deleted.append(sandbox_id)

        sandbox = Sandbox()
        sandbox.sandbox_id = sandbox_id
        return sandbox

    def get_sandbox(self, sandbox_id):
        from agents.sandbox import EGRESS_POLICY

        # 실제 서비스처럼 생성 때 받은 egress 차단 정책을 돌려준다(SandboxRunner.open이 확인한다).
        return {"id": sandbox_id, "state": "Running", "egressPolicy": dict(EGRESS_POLICY)}

    def get_sandbox_client(self, sandbox_id):
        group = self

        class Client:
            def delete(self):
                group.deleted.append(sandbox_id)

        return Client()


def _analyst_tools(runtime, sandbox=None):
    from agents.sandbox import SandboxRunner

    meter = Meter(load_prices(), 5.0)
    group = _SandboxGroup()
    backend = fake_backend(meter, Models(), analyst_code_runtime=runtime,
                           sandbox=SandboxRunner(lambda: group) if sandbox else None)
    runner = EvalRunner(backend.agents, meter, analyst_code_runtime=backend.analyst_code_runtime)
    seen = []
    run = backend.agents.run

    def spy(spec, *args, **kwargs):
        seen.append(spec)
        return run(spec, *args, **kwargs)

    backend.agents.run = spy
    try:
        row = underwriting.run_case(datasets.underwriting_cases()[0], Models().full, reviewer_model=Models().reviewer,
                                    meter=meter, runner=runner, pseudonym_key=b"k" * 32)
    finally:
        runner.cleanup()
        backend.close()
    analyst = [s for s in seen if "underwriting-analyst" in s.name]
    assert analyst and row["status"] == "ok"
    return [{t.get("name") or t["type"] for t in s.tools} for s in analyst], group


def test_eval_sandbox_runtime_runs_analyst_with_run_python():
    tools, group = _analyst_tools("sandbox", sandbox=True)
    assert all("run_python" in t and "code_interpreter" not in t for t in tools)
    # 분석가 실행마다 Sandbox를 열고, 실행이 끝나면 지운다.
    assert group.created and [f"sb{i}" for i in range(1, len(group.created) + 1)] == group.deleted


def test_eval_default_runtime_keeps_code_interpreter():
    tools, group = _analyst_tools("foundry")
    assert all("code_interpreter" in t and "run_python" not in t for t in tools)
    assert group.created == []


def test_eval_azure_backend_reads_analyst_code_runtime():
    from agents.sandbox import SandboxRunner
    from evals.backend import azure_backend

    meter = Meter(load_prices(), 5.0)
    base = {"AI_PROJECT_ENDPOINT": "https://ais.example/api/projects/p", "AI_ACCOUNT_ENDPOINT": "https://ais.example",
            "AZURE_SUBSCRIPTION_ID": "sub", "AZURE_RESOURCE_GROUP": "rg"}
    default = azure_backend(meter, Models(), base)
    assert default.analyst_code_runtime == "foundry" and default.agents._sandbox is None
    assert default.info["analyst_code_runtime"] == "foundry"
    on = azure_backend(meter, Models(), {**base, "ANALYST_CODE_RUNTIME": "sandbox", "SANDBOX_GROUP": "grp"})
    assert on.analyst_code_runtime == "sandbox" and isinstance(on.agents._sandbox, SandboxRunner)
    assert on.info["analyst_code_runtime"] == "sandbox"
    for backend in (default, on):
        backend.close()
    # sandbox를 골랐는데 설정이 없으면 foundry로 떨어지지 않고 실패한다.
    with pytest.raises(ValueError, match="SANDBOX_GROUP"):
        azure_backend(meter, Models(), {**base, "ANALYST_CODE_RUNTIME": "sandbox"})
    with pytest.raises(ValueError, match="ANALYST_CODE_RUNTIME"):
        azure_backend(meter, Models(), {**base, "ANALYST_CODE_RUNTIME": "docker"})


def test_eval_report_records_sandbox_runtime(monkeypatch, tmp_path):
    import evals.__main__ as entry
    from agents.sandbox import SandboxRunner

    monkeypatch.setattr(entry.otel, "configure_monitor", lambda name, **kw: True)
    monkeypatch.setattr(entry, "azure_backend", lambda meter, models, env, retry_throttle: fake_backend(
        meter, models, retry_throttle=retry_throttle, analyst_code_runtime="sandbox",
        sandbox=SandboxRunner(lambda: _SandboxGroup())))
    assert main(["--suite", "classify", "--out", str(tmp_path)], env={"ANALYST_CODE_RUNTIME": "sandbox"},
                log=lambda _: None) == 0
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["analyst_code_runtime"] == "sandbox"
    assert "분석가 계산 런타임: sandbox" in report.render_markdown(summary)

    plain, _ = _run(tmp_path / "plain", "--suite", "classify")
    assert "analyst_code_runtime" not in plain and "분석가 계산 런타임" not in report.render_markdown(plain)
    # 가짜 에뮬레이터에는 Sandbox가 없으니 조용히 foundry로 돌지 않는다.
    with pytest.raises(ValueError, match="--fake"):
        main(["--fake", "--suite", "classify", "--out", str(tmp_path / "x")], env={"ANALYST_CODE_RUNTIME": "sandbox"},
             log=lambda _: None)


def test_review_pass_rate_all_counts_missing_drafts_as_failures():
    rows = [{"status": "ok", "rounds": 1, "first_round_grounded": True, "final_grounded": True, "review_passed": True},
            {"status": "unavailable", "rounds": 0}]
    m = underwriting.config_metrics(rows, "m", Meter(load_prices(), 5.0))
    assert (m["review_pass_rate"], m["review_pass_rate_all"]) == (1.0, 0.5)
    assert underwriting.config_metrics([], "m", Meter(load_prices(), 5.0))["review_pass_rate_all"] is None


def test_report_shows_all_case_pass_rate_and_analyst_p95_and_dash_for_old_summary(tmp_path):
    summary, _ = _run(tmp_path, "--suite", "underwriting")
    config = next(iter(summary["suites"]["underwriting"]["configs"].values()))
    config.update(review_pass_rate_all=0.75, analyst_p95_ms=4321)
    section = report.render_markdown(summary).split("## 3.")[1].split("## 4.")[0]
    assert "| 검토 통과 | 검토 통과(전체) | 분석가 p95(ms) | 평균 라운드 |" in section
    assert "| 0.750 | 4321 |" in section
    del config["review_pass_rate_all"], config["analyst_p95_ms"]
    assert "| - | - |" in report.render_markdown(summary).split("## 3.")[1].split("## 4.")[0]
