from opsmetrics.assess import CATEGORIES
from opsmetrics.summary import summarize
from ops.opsreport import render


def _data(diag=None, *, drop=False):
    s = summarize([], {})
    if drop:
        del s["assess_diagnostics"]
    elif diag is not None:
        s["assess_diagnostics"] = diag
    return {"run_id": "load-1", "generated_at": "2026-12-01T00:00:00+00:00", "summary": s}


def _diag(**over):
    categories = dict.fromkeys(CATEGORIES, 0) | {"claims": 3, "grounding": 1, "contract": 1}
    base = {
        "applications": 4, "first_pass": 1, "first_pass_rate": 0.25, "reached_officer": 3, "reach_rate": 0.75,
        "recorded": 4, "outcomes": {"passed": 3, "review_not_passed": 2}, "problem_rounds": 5,
        "categories": categories, "shares": {c: n / 5 for c, n in categories.items()}, "fix": ["claims", "grounding", "contract"],
        "top_metric_ids": [["M:dscr", 2], ["M:dti", 1]],
    }
    return base | over


def test_assess_section_renders_fix_table_after_slo():
    report = render(_data(_diag()))
    assert report.index("## 1. SLO") < report.index("### 신용 평가 진단") < report.index("## 2. 비용")
    assert "첫 시도 통과 1/4(25.0%), 심사역 도달 3/4(75.0%)." in report
    assert "| 반려 범주 | 문제 라운드 | 비중 | 수정 대상 |" in report
    assert "표본이 작아 경향으로만 읽습니다." in report
    assert "수정 대상은 비중 20% 이상인 범주입니다." in report and "가장 많은 범주 하나" not in report
    assert "| 주장 | 3 | 60.0% | ● |" in report
    assert "| 근거 검사 | 1 | 20.0% | ● |" in report
    assert "| 검토자 호출 실패 | 0 | 0.0% |  |" in report
    assert "시도 결과: passed 3, review_not_passed 2." in report
    assert "반려 지표 상위: M:dscr(2), M:dti(1)." in report


def test_assess_section_explains_fallback_fix_below_threshold():
    categories = dict.fromkeys(CATEGORIES, 0) | {c: 1 for c in CATEGORIES[:5]} | {"claims": 2}
    report = render(_data(_diag(problem_rounds=11, categories=categories,
                                shares={c: n / 11 for c, n in categories.items()}, fix=["claims"])))
    assert "| 주장 | 2 | 18.2% | ● |" in report
    assert "20% 이상인 범주가 없어 가장 많은 범주 하나를 수정 대상으로 표시했습니다." in report
    assert "수정 대상은 비중" not in report


def test_assess_section_without_attempt_records_skips_table():
    diag = _diag(recorded=0, outcomes={}, problem_rounds=0, categories=dict.fromkeys(CATEGORIES, 0), shares={},
                 fix=[], top_metric_ids=[], first_pass=0, first_pass_rate=None, applications=0, reached_officer=0,
                 reach_rate=None)
    report = render(_data(diag))
    assert "첫 시도 통과 0/0(—), 심사역 도달 0/0(—)." in report
    assert "시도별 기록 없음(계측 전 실행)." in report
    assert "| 반려 범주 |" not in report and "시도 결과:" not in report


def test_assess_section_omitted_for_old_metrics():
    assert "신용 평가 진단" not in render(_data(drop=True))


def test_slo_shows_reach_and_timely_reach_for_all_applications():
    docs = [
        {"submitted_at": "2026-12-01T00:00:00Z", "timeline": [{"status": "awaiting_officer", "at": end}]}
        for end in ("2026-12-01T00:01:00Z", "2026-12-01T00:11:00Z", None)
    ] + [{"status": "received"}]
    data = _data()
    data["summary"] = summarize(docs, {})
    slo = render(data).split("### 신용 평가 진단")[0]
    assert "심사역 도달 3/4 (75.0%)" in slo and "10분 내 도달 1/4 (25.0%)" in slo
    assert "진행 중 포함" in slo and "도달 시간 측정 불가 1건" in slo
    assert "n=2" in slo


def test_slo_distinguishes_empty_snapshot_from_old_summary():
    data = _data(drop=True)
    empty = render(data)
    assert "심사역 도달 0/0 (—)" in empty and "10분 내 도달 0/0 (—)" in empty
    lat = data["summary"]["latency"]
    for key in ("total", "reached", "within_target", "invalid_timing", "reach_rate", "within_target_rate"):
        del lat[key]
    data["summary"]["applications"] = 5
    lat.update(n=4, unreached=1)
    report = render(data)
    assert "미도달 1건" in report and "n=4" in report
    assert "심사역 도달" not in report and "분 내 도달" not in report


def _agent(ok, total, target=0.99):
    rate = ok / total
    return {"target": target, "rate": rate, "ok": ok, "total": total, "degraded": 0, "failed": total - ok,
            "met": rate >= target, "by_step": {}}


def test_slo_rate_below_target_never_rounds_up_to_target():
    data = _data()
    data["summary"]["agent_success"] = _agent(96, 97)
    report = render(data)
    assert "| 에이전트 단계 성공률 | ≥ 99.0% | 98.97% (ok 96/97," in report
    assert "| 미달 |" in report.split("에이전트 단계 성공률")[1].splitlines()[0]


def test_slo_rate_keeps_one_decimal_when_distinct_from_target():
    data = _data()
    data["summary"]["agent_success"] = _agent(17, 19)
    assert "| 에이전트 단계 성공률 | ≥ 99.0% | 89.5% (ok 17/19," in render(data)

def _overload(**over):
    base = {"submitted": 24, "reached": 23, "unreached": 0, "transient_failed": 0,
            "content_failed": {"review_not_passed": 1}, "retried": 7, "recovered": 5, "passed": True,
            "fault": {"scenario": "analyst-overload", "product": "gw-analyst", "tpm": 25000, "original_tpm": 250000,
                      "reverted": True},
            "dependencies": {"load-1-01": [{"target": "foundry", "role": "orchestrator", "total": 9, "failed": 2,
                                            "throttled": 2}],
                             "load-1-02": [{"target": "foundry", "role": "orchestrator", "total": 4, "failed": 0,
                                            "throttled": 1}]},
            "dependencies_error": None}
    return base | over


def test_report_overload_section():
    report = render(_data() | {"overload": _overload()})
    section = report.split("## 5. 과부하 복원력")[1]
    assert "판정: **합격**" in section
    assert "gw-analyst TPM 250,000 → 25,000" in section and "원복 확인" in section
    assert "도달 23/24" in section and "일시 장애 실패 0건" in section
    assert "| review_not_passed | 1 |" in section
    assert "재시도 7회" in section and "회복 5건" in section
    assert "| foundry | orchestrator | 13 | 2 | 3 |" in section
    assert "과부하 조건, 합격 기준 아님" in report.split("## 2. 비용")[0]

    failed = render(_data() | {"overload": _overload(passed=False, transient_failed=2, dependencies=None,
                                                     dependencies_error="boom")})
    assert "판정: **불합격**" in failed and "일시 장애 실패 2건" in failed and "의존성 조회 실패: boom" in failed


def test_report_without_overload_has_no_note():
    report = render(_data())
    assert "과부하" not in report


def test_report_mixed_replay_line():
    replays = {"requested": 3, "sent": ["a", "b", "c"], "status": {
        "a": {"status": "replaying", "processed_week": 4}, "b": {"status": "completed", "processed_week": 26},
        "c": {"status": "replaying", "processed_week": 2}}}
    report = render(_data() | {"load": {"replays": replays}})
    assert "혼합 재생 요청 3 · 발송 3 · 상태 completed 1, replaying 2" in report
    assert "혼합 재생" not in render(_data() | {"load": {}})

def test_slo_judges_all_closed_applications_with_failed_as_infinite():
    reached = [{"submitted_at": "2026-12-01T00:00:00Z", "timeline": [{"status": "awaiting_officer", "at": "2026-12-01T00:02:00Z"}]}
               for _ in range(20)]
    docs = reached + [{"status": "failed", "timeline": []}] * 2 + [{"status": "withdrawn"}, {"status": "assessed"}]
    data = _data()
    data["summary"] = summarize(docs, {})
    slo = render(data).split("### 신용 평가 진단")[0]
    row = next(line for line in slo.splitlines() if line.startswith("| 접수 → 심사역 대기열"))
    assert row.startswith("| 접수 → 심사역 대기열 p95(종결 신청 전체, 미도달 실패=∞) | ≤ 10분 | ∞(미도달 실패 2건) ")
    assert "도달 건 p95 2.0" in row and "처리 중 1" in row and row.endswith("| 미달 |")
    assert "전체 종결 기준 p95" in slo and "철회 1건" in slo


def test_slo_old_summary_without_all_case_p95_shows_dash():
    data = _data()
    del data["summary"]["latency"]["p95_all_min"]
    row = next(line for line in render(data).splitlines() if line.startswith("| 접수 → 심사역 대기열"))
    assert "| ≤ 10분 | — " in row


def test_cost_line_calls_uncached_value_a_measurement_not_upper_bound():
    section = render(_data()).split("## 2. 비용")[1]
    assert "캐시 할인 미반영 측정값" in section and "상한" not in section
