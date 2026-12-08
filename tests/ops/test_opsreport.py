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
