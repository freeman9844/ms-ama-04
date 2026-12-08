import json

import pytest

from console.opinion import evidence_label, evidence_value, opinion_panel, review_history
from console.views import detail_view

pytestmark = pytest.mark.usefixtures("korean")


def view(make_doc, claims=(), run=None, steps=None, **assessment):
    doc = make_doc()
    doc["assessment"] = {**doc["assessment"], **assessment}
    doc["assessment_run"] = run
    if steps is not None:
        doc["steps"] = steps
    return {"doc": doc, "policy": doc["policy"], "assessment": doc["assessment"], "claims": list(claims)}


def test_no_assessment_has_no_panel(make_doc):
    assert opinion_panel({"doc": make_doc(), "assessment": None}) is None


def test_eligibility_permits_but_does_not_decide_full_approval(make_usd_doc):
    v = view(make_usd_doc, recommendation="approve")
    v["doc"]["requested_amount_cents"] = v["policy"]["max_amount_cents"]
    same = opinion_panel(v)["recommendation"]
    v["assessment"]["recommendation"] = "decline"
    against = opinion_panel(v)["recommendation"]
    assert same["aligned"] and same["policy"] == "적격" and same["meaning"]
    assert "적격은 전액 승인을 뜻하지 않습니다" in against["relation"] and against["tone"] == "red"


def test_claims_table_labels_values_and_evidence_mix(make_usd_doc):
    claims = [
        {"text": "a", "evidence": [("M:dscr", 1.8), ("M:avg_monthly_inflow_cents", 900_000)], "txn_ids": ["t2"]},
        {"text": "b", "evidence": [("S:2026-09:revenue_cents", 900_000), ("P:R101:threshold", 1.25),
                                   ("M:unknown", None)], "txn_ids": []},
    ]
    v = view(make_usd_doc, claims)
    v["transactions"] = [{"txn_id": "t2"}]
    p = opinion_panel(v)
    first, second = p["claims"]
    assert [(e["label"], e["value"]) for e in first["evidence"]] == [("DSCR", "1.8"), ("월평균 입금", "$9000")]
    assert first["ok"] and first["sources"] == 3
    assert [e["label"] for e in second["evidence"]] == ["2026-09 매출", "정책 R101 기준값", "unknown"]
    assert not second["ok"] and second["evidence"][2]["value"] == "없음"
    assert p["kpi"]["grounded"] == "1/2" and p["kpi"]["grounded_tone"] == "amber"
    assert p["mix"]["legend"] == [("현금흐름 지표", "blue", "2건"), ("월별 흐름", "teal", "1건"),
                                  ("정책 결과", "purple", "1건"), ("근거 거래", "orange", "1건"),
                                  ("확인 안 됨", "red", "1건")]


def test_evidence_label_and_value_formats():
    assert evidence_label("P:max_amount_cents") == "정책 한도"
    assert evidence_label("S:2026-08:index") == "2026-08 매출 지수"
    assert evidence_value("M:cash_buffer_days", 12.345) == "12.3"
    assert evidence_value("M:dscr", "x") == "없음"


def test_eligible_but_over_cap_explains_full_request_nonapproval(make_usd_doc):
    v = view(make_usd_doc, recommendation="decline")
    v["doc"]["requested_amount_cents"] = 500_000
    v["policy"]["max_amount_cents"] = 300_000
    rec = opinion_panel(v)["recommendation"]
    assert rec["aligned"] and "신청액이 정책 한도를 초과" in rec["relation"]
    assert "3000" not in rec["relation"]


def test_counterfactual_rows_show_change(make_doc):
    p = opinion_panel(view(make_doc, counterfactuals=[
        {"metric_id": "M:cash_buffer_days", "current": 20, "target": 30, "explanation": "버퍼"},
        {"metric_id": "M:revenue_volatility", "current": 0.6, "target": 0.45, "explanation": "변동"}]))
    up, down = p["counterfactuals"]
    assert (up["label"], up["change"], up["pct"], up["direction"]) == ("현금 완충일수", "+10", "+50%", "올리기")
    assert (down["change"], down["pct"], down["direction"]) == ("-0.15", "-25%", "낮추기")


RUN = {"models": {"analyst": "gpt-5.6-sol", "reviewer": "gpt-5.4-mini"}, "rounds": [
    {"round": 1, "analyst": {"total_tokens": 900, "tool_calls": [
        {"name": "get_metrics", "arguments": {"secret": "ARG-BODY"}, "error": None},
        {"name": "query_transactions", "arguments": {}, "error": None}]},
     "grounding_issues": ["claim 1: 근거 목록에 없는 숫자 3.2"]},
    {"round": 2, "analyst": {"total_tokens": 800, "tool_calls": [{"name": "get_metrics", "arguments": {}}]},
     "grounding_issues": [], "reviewer": {"total_tokens": 300}, "review_issues": ["감액 월 근거 부족"]},
    {"round": 3, "analyst": {"total_tokens": 700, "tool_calls": []}, "grounding_issues": [],
     "reviewer": {"total_tokens": 200}, "review_issues": []},
]}


def test_reflection_loop_rounds_tools_and_no_arguments():
    loop = review_history({"assessment_run": RUN}, published=True)
    assert [(r["n"], r["outcome"], r["tone"], r["tools"], r["tokens"], r["reviewer"]) for r in loop["rows"]] == [
        (1, "근거 보완 요청", "amber", 2, 900, "건너뜀(근거 검사 미통과)"),
        (2, "검토 지적", "amber", 1, 1100, "지적 1건"),
        (3, "통과", "green", 0, 900, "지적 0건")]
    assert [(b["label"], b["value"]) for b in loop["tools"]["bars"]] == [("지표 조회", 2), ("거래 조회", 1)]
    assert [[p["value"] for p in g["bars"][0]["parts"]] for g in loop["issues_chart"]["groups"]] == [
        [1, None], [0, 1], [0, 0]]
    assert "ARG-BODY" not in json.dumps(loop, ensure_ascii=False, default=str)


def test_failed_analyst_round_shows_error():
    run = {"rounds": [{"round": 1, "analyst_error": "HTTP 400 bad"}]}
    row = review_history({"assessment_run": run}, published=False)["rows"][0]
    assert (row["outcome"], row["tone"]) == ("분석 실패", "red") and "HTTP 400 bad" not in str(row)


@pytest.mark.parametrize("record", [
    {"error_code": "review_not_passed", "error": "The opinion did not pass grounding or independent review."},
    {"error_code": "analyst_unavailable"},
])
def test_failed_history_matches_step_error_code(record):
    run = {**record, "rounds": [{"round": 1, "analyst_error": "analyst_unavailable"}]}
    failed = {"step": "assess", "outcome": "failed", "detail": record["error_code"]}
    assert review_history({"assessment_run": run, "steps": [failed]}, published=False)["rows"][0]["n"] == 1
    thrown = {"step": "assess", "outcome": "failed", "detail": "RuntimeError"}
    assert review_history({"assessment_run": run, "steps": [failed, thrown]}, published=False) is None


def test_usage_uses_last_assess_step_by_model(make_doc):
    steps = [
        {"step": "assess", "outcome": "failed", "duration_ms": 2000, "usage": []},
        {"step": "assess", "outcome": "ok", "duration_ms": 28500, "usage": [
            {"model": "gpt-5.6-sol", "input_tokens": 1000, "output_tokens": 200, "calls": 2},
            {"model": "gpt-5.4-mini", "input_tokens": 300, "output_tokens": 50, "calls": 1},
            {"model": "gpt-5.6-sol", "input_tokens": 500, "output_tokens": 100, "calls": 1}]},
    ]
    p = opinion_panel(view(make_doc, steps=steps, models={"analyst": "gpt-5.6-sol", "reviewer": "gpt-5.4-mini"}))
    assert p["usage"]["rows"] == [
        {"model": "gpt-5.6-sol", "role": "분석", "calls": 3, "input": 1500, "output": 300},
        {"model": "gpt-5.4-mini", "role": "검토", "calls": 1, "input": 300, "output": 50}]


def test_score_kpi_replaces_tokens(make_usd_doc):
    p = opinion_panel(view(make_usd_doc, recommendation="refer", approval_score=62))
    assert (p["kpi"]["score"], p["kpi"]["score_sub"]) == ("62 / 100", "판단 보류 구간(40–69)")
    assert p["kpi"]["score_tone"] == p["recommendation"]["tone"] == "purple"
    assert "tokens" not in p["kpi"] and "tokens_sub" not in p["kpi"]


@pytest.mark.parametrize("raw", [None, "62", True, 101, 80])  # 80은 refer 구간 밖
def test_score_kpi_dash_for_missing_or_invalid(make_usd_doc, raw):
    v = view(make_usd_doc, recommendation="refer")
    v["assessment"].pop("approval_score", None)
    if raw is not None:
        v["assessment"]["approval_score"] = raw
    p = opinion_panel(v)
    assert (p["kpi"]["score"], p["kpi"]["score_sub"], p["kpi"]["score_tone"]) == ("—", "", "neutral")


def test_officer_checks_states(make_usd_doc, key):
    view = detail_view(make_usd_doc(), None, key, restore=False)  # 평가서에 officer_checks 키 없음
    assert opinion_panel(view)["officer_checks"]["state"] == "empty"
    doc = make_usd_doc()
    doc["assessment"]["officer_checks"] = [
        {"text": "선정산 계약서를 확인한다.", "metric_ids": ["M:pg_reconciliation_ratio"], "supported": True},
        {"text": "정산계좌 변경을 확인한다.", "metric_ids": ["P:R108:threshold"], "supported": None}]
    panel = opinion_panel(detail_view(doc, None, key, restore=False))["officer_checks"]
    assert panel["state"] == "listed" and (panel["verified"], panel["total"]) == (1, 2)
    assert [i["status_text"] for i in panel["items"]] == ["검토 통과", "검토 결과 없음"]
    assert panel["items"][0]["evidence"][0]["label"] == "정산금 계좌 입금 비율"
    doc["assessment"]["officer_checks"] = []
    assert opinion_panel(detail_view(doc, None, key, restore=False))["officer_checks"]["state"] == "empty"


def test_score_survives_published_opinion(make_usd_doc, key):
    doc = make_usd_doc()
    doc["assessment"] |= {"recommendation": "approve", "approval_score": 82}
    assert opinion_panel(detail_view(doc, None, key, restore=False))["kpi"]["score"] == "82 / 100"
