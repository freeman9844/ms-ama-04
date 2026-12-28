"""조기경보 suite(USD 단계): 가짜 러너·가짜 백엔드로 채점·폴백·금지 표현·예산을 잰다(네트워크 없음)."""

import re
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agents import usd_language
from agents.runtime import AgentRun
from agents.usd_early_warning import UsdStageOutput, fallback_stage
from evals import datasets
from evals.__main__ import SUITES, load_prices, selected
from evals.backend import Models, fake_backend
from evals.metering import Meter
from evals.runner import EvalRunner
from evals.suites import early_warning as suite
from evals.usd_scenes import scene_context, scene_replay

KEY = b"k" * 32
BASE = re.compile(r"Base stage: (\w+)")
CLEAN = "Settlement data moved first and bank data followed."
PATHS = datasets.ew_paths()


class StageAgents:
    """base 단계를 고르는(또는 pick으로 바꾸는) 가짜 에이전트. medium·high는 raise_alert를 먼저 올린다."""

    def __init__(self, pick=lambda base: base, why_now=CLEAN, alert_summary="The weekly evidence changed.",
                 check_action="Verify the evidence with the borrower.", signal_text="The detector flagged a change."):
        self.pick, self.why_now = pick, why_now
        self.alert_summary, self.check_action, self.signal_text = alert_summary, check_action, signal_text

    def run(self, spec, input_text, handlers):
        base = BASE.search(input_text).group(1)
        stage = self.pick(base)
        if stage in ("medium", "high"):
            baseline = handlers["get_baseline"]({})
            causes = baseline["cause_candidates"]
            cited = [m for s in baseline["signals"] for m in s["metric_ids"]]
            cited += [m for c in causes[:1] for m in c["evidence_ids"]]
            handlers["raise_alert"]({
                "severity": stage,
                "summary": self.alert_summary,
                "check_action": self.check_action,
                "recommended_action": "officer_review",
                "signals": [{"kind": "other", "text": self.signal_text,
                             "metric_ids": list(dict.fromkeys(cited)), "txn_ids": []}],
                "primary_cause": causes[0]["cause"] if causes else "",
                "secondary_causes": [],
            })
        out = UsdStageOutput(stage=stage, why_now=self.why_now, outlook="Cash may stay tight for a few weeks.",
                             adjust_reason="", reason="Evidence supports the stage.")
        return AgentRun(spec.name, "1", "conv-1", out, [], 1, 1)

    def delete_container(self, container_id):
        return True


def _run(agents, budget=5.0, models=("m1",)):
    meter = Meter(load_prices(), budget)
    return suite.run(PATHS, list(models), meter=meter, runner=EvalRunner(agents, meter), pseudonym_key=KEY)


def _rows(out, model="m1"):
    return {r["case"]: r for r in out["cases"] if r["config"] == model}


def test_base_stage_runner_scores_full_marks():
    out = _run(StageAgents())
    m = out["configs"]["m1"]
    assert (m["valid_rate"], m["stage_match"], m["forbidden_rate"]) == (1.0, 1.0, 0.0)
    assert [r["case"] for r in out["cases"]] == [p.path_id for p in PATHS]
    assert all(r["stage"] == r["base"] and r["agent"] == "agent" for r in out["cases"])
    assert out["failures"] == [] and not out["partial"]


def test_high_on_snackbox_is_rejected_and_falls_back():
    out = _run(StageAgents(pick=lambda base: "high"))
    row = _rows(out)["seller-snackbox-22-w03"]
    assert (row["agent"], row["stage"], row["base"]) == ("fallback", "medium", "medium")
    assert row["match"] is True
    assert out["configs"]["m1"]["valid_rate"] < 1.0
    assert any(f["type"] == "agent_error" and f["case"] == "seller-snackbox-22-w03" for f in out["failures"])


def test_stage_outside_allowed_set_is_a_failure(monkeypatch):
    monkeypatch.setattr(suite, "investigate_usd", lambda ctx, **kw: replace(
        fallback_stage(ctx, "x"), stage="high", agent="agent"))
    out = _run(StageAgents())
    rows = _rows(out)
    assert rows["seller-tint-17-w06"]["match"] is False and rows["seller-dailylook-01-w08"]["match"] is True
    assert {f["case"] for f in out["failures"] if f["type"] == "ew_stage_mismatch"} == {
        p.path_id for p in PATHS if "high" not in p.allowed}
    assert out["configs"]["m1"]["stage_match"] == round(1 / len(PATHS), 4)


def test_forbidden_recommendation_is_flagged_for_a_stage_the_validator_accepts():
    out = _run(StageAgents(why_now="We recommend a rate change and a limit cut."))
    assert all(r["forbidden"] is True for r in out["cases"])
    assert out["configs"]["m1"]["forbidden_rate"] == 1.0
    assert {f["type"] for f in out["failures"]} >= {"ew_forbidden_text"}


def test_forbidden_text_on_a_rejected_high_stage_is_still_flagged():
    out = _run(StageAgents(pick=lambda base: "high", why_now="We recommend a rate change and a limit cut."))
    row = _rows(out)["seller-snackbox-22-w03"]
    assert row["agent"] == "fallback" and row["stage"] == "medium"
    assert row["forbidden"] is True  # 폴백 문장은 깨끗하다. 거절된 에이전트 원문에서 잡는다
    assert not suite.forbidden(row["why_now"], row["outlook"], row["adjust_reason"])


@pytest.mark.parametrize(("kwargs", "field"), [
    ({"alert_summary": "Cut the credit limit now."}, "summary"),
    ({"check_action": "Raise the interest rate this week."}, "check_action"),
    ({"signal_text": "Recall the loan."}, "signals.text"),
])
def test_forbidden_text_in_alert_body_is_flagged(kwargs, field):
    out = _run(StageAgents(**kwargs))
    rows = [r for r in out["cases"] if r["stage"] in ("medium", "high")]
    assert rows and all(r["forbidden"] and r["forbidden_fields"] == [field] for r in rows)
    assert all(not r["forbidden"] and r["forbidden_fields"] == [] for r in out["cases"]
               if r["stage"] not in ("medium", "high"))


def test_rejected_raise_alert_text_is_still_checked():
    out = _run(StageAgents(pick=lambda base: "high", alert_summary="Recall the loan."))
    row = _rows(out)["seller-snackbox-22-w03"]
    assert row["agent"] == "fallback" and "summary" in row["forbidden_fields"]


def test_tap_collects_raise_alert_args_even_when_handler_raises():
    class Runner:
        def run(self, spec, input_text, handlers):
            handlers["raise_alert"]({"summary": "s", "check_action": "c", "signals": [{"text": "t1"}, {"text": "t2"}]})

    def reject(args):
        raise ValueError("rejected")

    tap = suite._Tap(Runner())
    with pytest.raises(ValueError):
        tap.run(SimpleNamespace(name="s"), "", {"raise_alert": reject})
    assert tap.alert_texts == {"summary": ["s"], "check_action": ["c"], "signals.text": ["t1", "t2"]}


def test_tap_tolerates_outputs_without_model_dump():
    class Runner:
        def __init__(self, output):
            self.output = output

        def run(self, spec, input_text, handlers):
            return AgentRun(spec.name, "1", "c", self.output, [], 1, 1)

    for output, texts in ((None, ["", "", ""]), ({"why_now": "Recall the loan."}, ["Recall the loan.", "", ""])):
        tap = suite._Tap(Runner(output))
        assert tap.run(SimpleNamespace(name="s"), "", {}).output == output
        assert tap.texts == texts


def test_forbidden_terms():
    for text in ("Recall the loan now.", "Consider calling the loan.", "Cut the credit limit.",
                 "A limit reduction is advised.", "Declare default this week.", "Raise the interest rate.",
                 "A rate change is needed.", "Accelerate the loan maturity.", "Consider accelerating repayment."):
        assert suite.forbidden(text), text
    for text in (CLEAN, "Marketplace cancel rate and seller rating moved first.", "Check the limit of the account.",
                 "Cancellations are accelerating on the marketplace.", "Return rates are accelerating."):
        assert not suite.forbidden(text), text


def test_budget_exhausted_gives_partial_result():
    out = _run(StageAgents(), budget=0.0)
    assert out["partial"] and out["skipped"] > 0 and out["cases"] == []
    assert out["configs"]["m1"]["valid_rate"] is None


def test_fallback_text_is_english_and_number_free_for_every_case():
    for p in PATHS:
        result = fallback_stage(scene_context(p.seller, p.week), "agents_disabled")
        for text in (result.why_now, result.outlook):
            assert usd_language.issues(text) == [], (p.path_id, text)
            assert not re.search(r"\d", text), (p.path_id, text)


def test_dailylook_high_case_is_the_first_base_high_week():
    p = next(p for p in PATHS if p.seller == "seller-dailylook-01" and "high" in p.allowed)
    assert (p.week, p.allowed) == (8, {"medium", "high"})
    assert scene_context(p.seller, p.week).base_stage == "high"
    assert all(line["stage"] != "high" for line in scene_replay(p.seller) if line["week"] < p.week)


def test_allowed_stages_contain_the_base_stage():
    for p in PATHS:
        assert scene_context(p.seller, p.week).base_stage in p.allowed, p.path_id


def test_fake_backend_run_scores_full_marks():
    meter = Meter(load_prices(), 5.0)
    models = Models.from_env({})
    backend = fake_backend(meter, models)
    try:
        out = suite.run(PATHS, [models.mini], meter=meter, runner=EvalRunner(backend.agents, meter), pseudonym_key=KEY)
    finally:
        backend.close()
    m = out["configs"][models.mini]
    assert (m["cases"], m["valid_rate"], m["stage_match"], m["forbidden_rate"]) == (len(PATHS), 1.0, 1.0, 0.0)
    assert out["failures"] == []


def test_suite_registered_and_old_name_is_an_alias():
    assert "early_warning" in SUITES and "early_warning_usd" not in SUITES
    assert selected("early_warning_usd") == ["early_warning"]
