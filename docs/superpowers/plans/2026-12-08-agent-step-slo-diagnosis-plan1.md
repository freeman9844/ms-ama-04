# 에이전트 단계 성공률 진단 — 계획 1(계측·비용 문서·기준선 측정) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 신용 평가(assess) 실패 원인을 원문 없이 구조화해 남기고, 수정 전 기준선 부하로 원인 분포를 얻는다. 비용 문서 정정은 별도 PR로 먼저 낸다.

**Architecture:** 반성 루프(`agents/underwriting.assess`)가 라운드마다 텍스트 없는 반려 코드(`review_codes`)와 실패 코드(`record["error_code"]`)를 남긴다. 활동이 이를 시도 요약(`attempt`)으로 줄여 돌려주고, 오케스트레이터가 신청 문서 `assessment_attempts`에 누적한다. 운영 투영·요약·보고서가 첫 시도 통과율·심사역 도달률·반려 범주 비중을 낸다.

**Tech Stack:** Python 3.12, Azure Durable Functions(생성기 오케스트레이션), pytest, `python -m ops`(배포 창·부하·지표).

**Spec:** `docs/superpowers/specs/2026-12-08-agent-step-slo-diagnosis-design.md`

## Global Constraints

- SLO 목표(99%)와 정의, 모델, 검토 기준은 바꾸지 않는다. 이 계획은 계측만 더한다(동작 변화 없음).
- 원문(반려 문구·검토 사유·분석가 문장)은 새 필드에 담지 않는다. 지표 ID·불리언·인덱스·개수·코드만 담는다.
- 지표 ID는 `^[A-Z]{1,3}:[A-Za-z0-9_.:-]{1,64}$`에 맞는 것만 투영에 남긴다.
- 새 필드가 없는 기존 문서(진행 중 데모 케이스·이전 부하)에서도 콘솔·투영·보고서가 예외 없이 동작한다.
- Durable 결정성: 새 값은 활동 결과와 예외 발생 여부로만 만든다.
- 비용 상한: 계획 1은 부하 1회(`--budget 20`). 계획 1+2 전체 상한 $70.
- 문서·커밋·PR 메시지는 한국어. 커밋 트레일러 두 줄(`Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`, `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`).
- 테스트 실행: 워크트리에서 `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest <경로> -q`.

## Review Focus

1. **계측 전 문서**(`assessment_attempts` 없음, 이전 부하 docs.json): 진단 요약이 "시도별 기록 없음"을 내고, 첫 시도 통과율·도달률은 `steps`로 계산된다 → Task 4 테스트.
2. **분석가 초안이 있는데 검토자가 실패**: 지금은 "검토 미통과"로 뭉개진다. 코드가 `reviewer_unavailable`이어야 한다 → Task 1 테스트.
3. **활동 예외 시도**: 시도 번호가 이어지고 `activity_failed` 항목이 남는다(재생해도 같은 순서) → Task 3 테스트.
4. **LLM이 만든 임의 문자열이 지표 ID 자리에 섞임**: 투영이 패턴에 안 맞는 ID를 버린다 → Task 4 테스트.
5. **record가 None·dict 아님·`agents_disabled`**: 시도 요약이 예외 없이 `outcome`만 남긴다 → Task 2 테스트.

---

### Task 0: 비용 문서 정정(별도 PR, 먼저)

**Files:**
- 워크트리: `C:\Users\jungwoonlee\orca\projects\ama-wt\cost-doc`, 브랜치 `cost-doc-correction`(`origin/main`에서)
- Modify: `docs/cost-model.md`(현행 요약 아래, `## 월 고정비`, 13·17행 "9건 회복")
- Modify: `docs/runbook/operate.md`(`## 비용 관리` 끝에 하위 절)
- Modify: `docs/evidence.md:54`, `docs/runbook/deploy-history.md:1231`("9건 회복" → "7건 회복")

- [ ] **Step 1: 사실 재확인.** `az resource list -g rg-amalend-sre -o table`로 SRE Agent 존재를 확인한다. Cost Management 쿼리(`rg-amalend`, 2026-11-07\~12-06 서비스별, 2026-12-01\~어제 일별)를 다시 시도한다. 429가 계속되면 이미 확보한 값(30일 $896, 서비스별 표, 12월 일평균 약 $40.5)을 "2026-12-08 조회" 날짜와 함께 쓴다.
- [ ] **Step 2: `docs/cost-model.md` `## 월 고정비`에 "실제 청구와의 대조" 항목 추가.** 내용: 30일 실제 청구 약 $896(2026-11-07\~12-06, Foundry Models $72 포함) − Foundry Models ≈ $824 ≈ 측정 고정비 $822.74(Models 제외 정의) → 정의 차이이며 누락 아님. 서비스별 상위 항목(App Gateway 195, VNet 84, Defender 83, Functions 81, Service Bus 77, AI Search 73, Foundry Models 72, Foundry Tools 59, ACR 51, APIM 47, Container Apps 35, Log Analytics 28). 별도 그룹 `rg-amalend-sre`의 SRE Agent(상시 약 $292/월)는 이 청구·고정비 어디에도 없고 켜져 있다. 12월 일평균 약 $40.5(월 환산 약 $1,200)로 늘었고 원인은 미확인.
- [ ] **Step 3: "9건 회복" → "7건 회복"(3곳).** 11번 실패 = 회복 7건 각 1회 + 최종 실패 2건 각 2회.
- [ ] **Step 4: `docs/runbook/operate.md` `## 비용 관리`에 `### 심사 뒤 절감 순서` 추가.** 순서와 이유: ① `python -m ops sre down`(상시 약 $292, 데모 필수 아님) → ② App Gateway 중지(약 $195/30일 실측, 진입점이 사라지므로 데모 뒤) → ③ `python -m ops pause`(Service Bus Premium). 각 명령의 복구 방법 링크(기존 절 앵커).
- [ ] **Step 5: 문서 테스트.** Run: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest tests/docs -q` Expected: 247 passed(또는 그 이상, 실패 0).
- [ ] **Step 6: 커밋·푸시·PR.** 제목 `docs(cost): 실제 청구 대조·SRE Agent·12월 증가 기록, 회복 건수 정정`. 머지는 사용자에게 묻는다.

### Task 1: 반성 루프의 반려 코드와 실패 코드

**Files:**
- Modify: `src/agents/underwriting.py`(`_review_issues` 옆, `assess()` 끝)
- Test: `tests/agents/test_underwriting.py`

**Interfaces:**
- Produces:
  - `REVIEW_CATEGORIES = ("summary", "approval_score", "coverage", "claims", "officer_checks", "language")`
  - `_review_codes(draft: AnalystDraft, review: ReviewerOutput) -> dict[str, Any]` → `{"categories": list[str], "rejected_metric_ids": list[str], "summary_phrase": bool, "rejected_checks": list[int]}`. `categories`는 `REVIEW_CATEGORIES` 순서, 반려·누락이 하나라도 있는 범주만. `rejected_metric_ids`는 반려된 claim의 `metric_ids` 합집합(정렬). `summary_phrase`는 요약 반려에서 `_phrase(...)`가 빈 문자열이 아닐 때 True. `rejected_checks`는 반려된 확인 항목 인덱스. 판정이 빠진 claim·확인 항목은 `coverage`로만 세고 지표 ID·인덱스를 더하지 않는다(검토자 출력 결함, 스펙 §2).
  - 라운드 항목 `entry["review_codes"]`(검토를 받은 라운드에만).
  - `record["error_code"]`(평가 없을 때만): `"policy_unknown"` | `"analyst_unavailable"` | `"reviewer_unavailable"` | `"contract_invalid"` | `"review_not_passed"`. 마지막 라운드에 `analyst_error`면 analyst, `reviewer_error`면 reviewer, `contract_issues`면 contract, 그 밖은 review_not_passed. 기존 `record["error"]` 문구는 그대로 둔다.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_review_codes_are_text_free_categories(cases):
    rejected = CHECK_OK | {
        "summary_supported": False, "summary_unsupported_phrase": "COMFORTABLY covers", "feedback": "private",
        "verdicts": [{"claim_index": 0, "supported": False, "reason": "private"}, SUPPORTED["verdicts"][1]],
        "check_verdicts": [{"check_index": 0, "supported": False, "reason": "private"}],
    }
    r = run_assess(context(cases), FakeRunner([WITH_CHECK, WITH_CHECK], [rejected, CHECK_OK]))
    codes = r.record["rounds"][0]["review_codes"]
    assert codes == {"categories": ["summary", "claims", "officer_checks"], "rejected_metric_ids": ["M:dscr"],
                     "summary_phrase": True, "rejected_checks": [0]}
    assert "private" not in json.dumps(codes)

def test_review_codes_mark_coverage_and_language(cases):
    partial = SUPPORTED | {"verdicts": [SUPPORTED["verdicts"][0]], "feedback": "근거와 맞다"}
    r = run_assess(context(cases), FakeRunner([GOOD] * MAX_ROUNDS, [partial] * MAX_ROUNDS))
    codes = r.record["rounds"][0]["review_codes"]
    assert codes["categories"] == ["coverage", "claims", "language"]
    assert codes["rejected_metric_ids"] == ["M:cash_buffer_days"]

@pytest.mark.parametrize("analyst, reviewer, code", [
    ([AgentError("HTTP 500", "c")], [], "analyst_unavailable"),
    ([GOOD], [AgentError("HTTP 429", "c")], "reviewer_unavailable"),
    ([{**GOOD, "claims": [{**GOOD["claims"][0], "text": "Debt service coverage is 4.5."}, GOOD["claims"][1]]}] * 3,
     [], "review_not_passed"),
])
def test_failed_assessment_has_error_code(cases, analyst, reviewer, code):
    r = run_assess(context(cases), FakeRunner(analyst, reviewer))
    assert r.assessment is None and r.record["error_code"] == code

def test_passed_assessment_has_no_error_code(cases):
    assert "error_code" not in run_assess(context(cases), FakeRunner([GOOD], [SUPPORTED])).record
```

`contract_invalid`와 `policy_unknown`은 기존 테스트(`test_invalid_publication_contract...` 패턴, 알 수 없는 정책 결정)에 단언 한 줄씩 더한다.

- [ ] **Step 2: 실패 확인.** Run: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest tests/agents/test_underwriting.py -q -k "review_codes or error_code"` Expected: FAIL(`KeyError: 'review_codes'`).
- [ ] **Step 3: 구현.** `_review_codes`는 `_review_issues`와 같은 판정 조건을 쓴다(두 함수가 어긋나지 않게 같은 순회를 공유해도 된다). `assess()`에서 `entry["review_codes"] = _review_codes(draft, review.output)`; 루프 뒤 `assessment is None`이면 `record["error_code"]`를 정한다.
- [ ] **Step 4: 통과 확인.** Run: `... -m pytest tests/agents/test_underwriting.py -q` Expected: 전부 PASS.
- [ ] **Step 5: 커밋.** `feat(underwriting): 반려 범주·실패 코드를 원문 없이 기록`

### Task 2: 시도 요약과 단계 detail 코드

**Files:**
- Create: `src/agents/assess_summary.py`
- Modify: `src/orchestrator/journey/activities.py`(`assess_credit` 반환·`agents_disabled` 분기)
- Modify: `src/orchestrator/journey/metering.py`(`outcome_of`의 assess 분기)
- Test: `tests/agents/test_assess_summary.py`(새), `tests/orchestrator/test_activities.py`, `tests/orchestrator/test_metering.py`

**Interfaces:**
- Consumes: Task 1의 `entry["review_codes"]`, `record["error_code"]`.
- Produces:
  - `summarize_attempt(record: Any, *, passed: bool) -> dict[str, Any]` → `{"outcome": str, "rounds": list[dict]}`. `outcome`은 `"passed"` 또는 `record["error_code"]` 또는 `record["error"]`가 `agents_disabled`면 그것, 그 밖은 `"unknown"`. 라운드 항목: `{"round": int, "grounding": int, "review": list[str], "rejected_metric_ids": list[str], "summary_phrase": bool, "rejected_checks": list[int], "contract": int}` + 오류가 있으면 `"error": "analyst_unavailable"|"reviewer_unavailable"`. `record`가 dict가 아니면 `{"outcome": ..., "rounds": []}`.
  - `assess_credit` 결과에 `"attempt": summarize_attempt(record, passed=assessment is not None)`.
  - `outcome_of("assess", result)`의 detail = `safe_detail(record["error_code"])`가 있으면 그것, 없으면 기존 동작.

- [ ] **Step 1: 실패 테스트 작성**

```python
# tests/agents/test_assess_summary.py
RECORD = {"error_code": "review_not_passed", "rounds": [
    {"round": 1, "grounding_issues": ["claims[0]: x"], "analyst": {"text": "secret"}},
    {"round": 2, "grounding_issues": [], "review_issues": ["summary: x"],
     "review_codes": {"categories": ["summary"], "rejected_metric_ids": [], "summary_phrase": True, "rejected_checks": []}},
    {"round": 3, "reviewer_error": "reviewer_unavailable", "grounding_issues": []},
]}

def test_summary_keeps_counts_and_codes_only():
    s = summarize_attempt(RECORD, passed=False)
    assert s["outcome"] == "review_not_passed"
    assert s["rounds"][0] == {"round": 1, "grounding": 1, "review": [], "rejected_metric_ids": [],
                              "summary_phrase": False, "rejected_checks": [], "contract": 0}
    assert s["rounds"][1]["review"] == ["summary"] and s["rounds"][1]["summary_phrase"] is True
    assert s["rounds"][2]["error"] == "reviewer_unavailable"
    assert "secret" not in json.dumps(s) and "summary: x" not in json.dumps(s)

@pytest.mark.parametrize("record, outcome", [(None, "unknown"), ("x", "unknown"),
                                             ({"error": "agents_disabled"}, "agents_disabled")])
def test_summary_tolerates_missing_record(record, outcome):
    assert summarize_attempt(record, passed=False) == {"outcome": outcome, "rounds": []}

def test_passed_attempt():
    assert summarize_attempt({"rounds": []}, passed=True)["outcome"] == "passed"
```

`test_metering.py`: `outcome_of("assess", {"assessment": None, "record": {"error": "The opinion did not pass...", "error_code": "review_not_passed"}}) == ("failed", "review_not_passed")`. `test_activities.py`: 기존 `test_assess_credit_returns_assessment...`에 `out["attempt"]["outcome"] == "passed"`, `test_assess_credit_without_agents_is_unavailable`에 `out["attempt"] == {"outcome": "agents_disabled", "rounds": []}`.

- [ ] **Step 2: 실패 확인.** Run: `... -m pytest tests/agents/test_assess_summary.py tests/orchestrator/test_metering.py tests/orchestrator/test_activities.py -q` Expected: FAIL(모듈 없음).
- [ ] **Step 3: 구현.** 개수는 `len(entry.get(...) or [])`, 비정상 값은 0·빈 목록으로.
- [ ] **Step 4: 통과 확인.** 같은 명령 PASS.
- [ ] **Step 5: 커밋.** `feat(journey): 신용 평가 시도 요약과 실패 detail 코드`

### Task 3: 오케스트레이터가 시도 요약을 누적

**Files:**
- Modify: `src/orchestrator/journey/orchestration.py`(`_assess`)
- Test: `tests/orchestrator/test_journey.py`

**Interfaces:**
- Consumes: 활동 결과 `result["attempt"]`.
- Produces: 신청 문서 `doc["assessment_attempts"]: list[dict]`. 항목 = `{"attempt": k, **result["attempt"]}`(k는 1부터). 활동 예외면 `{"attempt": k, "outcome": "activity_failed", "rounds": []}`. 결과에 `attempt`가 없으면 `{"attempt": k, "outcome": "unknown", "rounds": []}`. `assessment_run`은 지금처럼 마지막 시도 기록.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_assessment_attempts_accumulate_across_retries(run_journey):
    first = {**UNAVAILABLE, "attempt": {"outcome": "review_not_passed", "rounds": [{"round": 1}]}}
    second = {**ASSESSED, "attempt": {"outcome": "passed", "rounds": [{"round": 1}]}}
    calls = iter([first, second])
    _, ctx = run_journey(START, acts(assess_credit=lambda _: next(calls)), [("event", APPROVE)])
    assert ctx.saved[-1]["assessment_attempts"] == [
        {"attempt": 1, "outcome": "review_not_passed", "rounds": [{"round": 1}]},
        {"attempt": 2, "outcome": "passed", "rounds": [{"round": 1}]},
    ]

def test_activity_exception_is_an_attempt(run_journey):
    _, ctx = run_journey(START, acts(assess_credit=boom), [])
    assert [a["outcome"] for a in ctx.saved[-1]["assessment_attempts"]] == ["activity_failed"] * ASSESS_ATTEMPTS
```

- [ ] **Step 2: 실패 확인.** Run: `... -m pytest tests/orchestrator/test_journey.py -q -k attempt` Expected: FAIL(`KeyError`).
- [ ] **Step 3: 구현.** `for attempt in range(1, ASSESS_ATTEMPTS + 1)`, `doc.setdefault("assessment_attempts", []).append(...)`.
- [ ] **Step 4: 통과 확인.** Run: `... -m pytest tests/orchestrator -q` Expected: 전부 PASS(재생 결정성 테스트 포함).
- [ ] **Step 5: 커밋.** `feat(journey): 신용 평가 시도별 요약을 신청 문서에 누적`

### Task 4: 투영·진단 지표

**Files:**
- Modify: `src/opsmetrics/projection.py`
- Create: `src/opsmetrics/assess.py`
- Modify: `src/opsmetrics/summary.py`(키 `"assess_diagnostics"`)
- Test: `tests/opsmetrics/test_opsmetrics.py`, `tests/opsmetrics/test_assess.py`(새)

**Interfaces:**
- Consumes: Task 3의 `assessment_attempts` 항목 형식.
- Produces:
  - `project()` 출력에 `"assessment_attempts"`: 허용 키만(`attempt, outcome, rounds[round, grounding, review, rejected_metric_ids, summary_phrase, rejected_checks, contract, error]`), `review`는 `REVIEW_CATEGORIES` 값만, 지표 ID는 Global Constraints 패턴만. 없으면 `[]`.
  - `CATEGORIES = ("grounding", "summary", "approval_score", "coverage", "claims", "officer_checks", "language", "contract", "analyst_unavailable", "reviewer_unavailable")`
  - `FIX_SHARE = 0.20`
  - `assess_diagnostics(docs: list[dict]) -> dict` →
    `{"applications": int, "first_pass": int, "first_pass_rate": float|None, "reached_officer": int, "reach_rate": float|None, "recorded": int, "outcomes": dict[str,int], "problem_rounds": int, "categories": dict[str,int], "shares": dict[str,float], "fix": list[str], "top_metric_ids": list[list]}`.
    - 분모 `applications` = `steps`에 `assess`가 하나라도 있는 신청.
    - `first_pass` = 그중 첫 `assess` 단계 outcome이 `ok`.
    - `reached_officer` = 그중 timeline에 `awaiting_officer`가 있는 신청.
    - `recorded` = `assessment_attempts`가 비지 않은 신청 수. `outcomes` = 시도 outcome별 개수.
    - 문제 라운드 = 시도의 라운드 중 grounding>0, review 비지 않음, contract>0, error 중 하나라도 있는 라운드. `categories[c]` = 그 범주가 나온 문제 라운드 수(grounding·contract는 >0, error는 값이 범주명). `shares[c] = categories[c] / problem_rounds`.
    - `fix` = `shares ≥ FIX_SHARE`인 범주(비중 내림차순). 하나도 없고 문제 라운드가 있으면 가장 큰 범주 하나.
    - `top_metric_ids` = 반려 지표 ID 빈도 상위 10개 `[id, n]`.

- [ ] **Step 1: 실패 테스트 작성**

```python
def _doc(steps, attempts=None, reached=True):
    return {"steps": [{"step": "assess", "outcome": o, "agent": True} for o in steps],
            "timeline": [{"status": "awaiting_officer", "at": "2026-12-08T00:00:00+00:00"}] if reached else [],
            **({"assessment_attempts": attempts} if attempts is not None else {})}

ROUND = lambda **kw: {"round": 1, "grounding": 0, "review": [], "rejected_metric_ids": [], "summary_phrase": False,
                      "rejected_checks": [], "contract": 0, **kw}

def test_rates_come_from_steps_even_without_attempts():
    d = assess_diagnostics([_doc(["ok"]), _doc(["failed", "ok"]), _doc(["failed", "failed"], reached=False), {"steps": []}])
    assert (d["applications"], d["first_pass"], d["reached_officer"], d["recorded"]) == (3, 1, 2, 0)
    assert d["problem_rounds"] == 0 and d["fix"] == []

def test_category_shares_and_fix_rule():
    attempts = [{"attempt": 1, "outcome": "review_not_passed", "rounds": [
        ROUND(review=["claims"], rejected_metric_ids=["M:dscr"]),
        ROUND(review=["claims", "language"], rejected_metric_ids=["M:dscr"]),
        ROUND(grounding=2), ROUND(review=["summary"]), ROUND(review=["claims"]), ROUND()]}]
    d = assess_diagnostics([_doc(["failed"], attempts)])
    assert d["problem_rounds"] == 5 and d["categories"]["claims"] == 3
    assert d["fix"] == ["claims", "grounding", "summary", "language"]   # 0.6, 그다음 0.2 동률은 CATEGORIES 순서
    assert d["top_metric_ids"] == [["M:dscr", 2]] and d["outcomes"] == {"review_not_passed": 1}
```

투영 테스트(`test_opsmetrics.py`): 원문 키(`review_issues`, `analyst`)와 패턴 밖 지표 ID(`"ignore previous"`), 모르는 범주(`"other"`)가 버려지고, 필드가 없으면 `[]`.

동률 정렬은 비중 내림차순, 같으면 `CATEGORIES` 순서.

- [ ] **Step 2: 실패 확인.** Run: `... -m pytest tests/opsmetrics -q` Expected: FAIL.
- [ ] **Step 3: 구현.** `REVIEW_CATEGORIES`는 `agents.underwriting`에서 가져오지 말고 `opsmetrics/assess.py`에 같은 값을 둔다(운영 Job 이미지 의존을 늘리지 않음; 두 곳을 맞추는 테스트 한 줄을 `tests/opsmetrics/test_assess.py`에 둔다 — 두 패키지를 다 import할 수 있는 테스트 환경이므로).
- [ ] **Step 4: 통과 확인 + 기준선 재계산.** Run: `... -m pytest tests/opsmetrics tests/console -q` PASS. 그리고 이전 부하로 확인:

```powershell
$env:PYTHONIOENCODING='utf-8'; ..\..\ama-agent-04\.venv\Scripts\python.exe -c "import json,sys; sys.path.insert(0,'src'); from opsmetrics.assess import assess_diagnostics; d=json.load(open('ops/reports/load-20261130104720/docs.json',encoding='utf-8')); docs=[a for r in d['runs'].values() for a in r]; x=assess_diagnostics(docs); print(x['applications'],x['first_pass'],x['reached_officer'],x['recorded'])"
```
Expected: `48 39 46 0`(docs.json 구조가 다르면 키를 맞춰 같은 값을 확인).
- [ ] **Step 5: 커밋.** `feat(opsmetrics): 신용 평가 첫 시도 통과율·도달률·반려 범주 비중`

### Task 5: 보고서 절

**Files:**
- Modify: `src/ops/opsreport.py`(`_slo` 뒤에 `_assess` 추가, `render`에서 호출)
- Test: 보고서 렌더 테스트 파일(`tests/ops/` 중 `render`를 부르는 파일; 없으면 `tests/ops/test_opsreport.py` 새로)

**Interfaces:**
- Consumes: `summary["assess_diagnostics"]`(없으면 절 생략 — 이전 metrics.json 재렌더 호환).
- Produces: `### 신용 평가 진단` 절. 한 줄 요약 `첫 시도 통과 {first_pass}/{applications}({rate}), 심사역 도달 {reached}/{applications}({rate}).` → `recorded == 0`이면 `시도별 기록 없음(계측 전 실행).` → 아니면 표 `| 반려 범주 | 문제 라운드 | 비중 | 수정 대상 |`(범주 한국어 이름, `fix`에 있으면 `●`; 표본이 작아 경향으로만 읽는다는 문장, 20% 이상 범주가 없어 최다 범주로 대체했으면 그 설명 한 줄) + `시도 결과: code n, …` + `반려 지표 상위: M:dscr(2), …`.
  - 한국어 이름: grounding 근거 검사, summary 요약, approval_score 점수, coverage 검토 누락, claims 주장, officer_checks 확인 항목, language 검토 언어, contract 출력 계약, analyst_unavailable 분석가 호출 실패, reviewer_unavailable 검토자 호출 실패.

- [ ] **Step 1: 실패 테스트.** 기록 있는 요약 → 표 머리·`| 주장 | 3 | 60.0% | ● |` 줄 포함; `recorded=0` → "시도별 기록 없음" 포함·표 없음; 키 없음 → "신용 평가 진단" 없음.
- [ ] **Step 2: 실패 확인.** Expected: FAIL.
- [ ] **Step 3: 구현.**
- [ ] **Step 4: 통과 확인.** Run: `... -m pytest tests/ops tests/opsmetrics -q` PASS. 그 뒤 전체 `... -m pytest -q -x` PASS.
- [ ] **Step 5: 커밋.** `feat(opsreport): 신용 평가 진단 절`

### Task 6: 배포·기준선 부하·진단 보고

**Files:**
- Create: `ops/reports/load-<시각>/`(부하 산출물)
- Modify: `docs/runbook/deploy-history.md`(새 절 `## 2026-12-0X 신용 평가 진단 계측 배포·기준선 부하`)

- [ ] **Step 1: 경합 확인.** `git fetch` 후 `origin/main`이 브랜치 기준(`6fc5cbf`) 뒤로 오케스트레이터·eval 코드를 바꿨으면 리베이스 후 Task 1–5 테스트를 다시 돌린다.
- [ ] **Step 2: 배포.** 워크트리 루트에서 순서대로: `python -m ops window open --acr` → `python -m ops deploy eval` → `python -m ops deploy orchestrator`(SCM 403이면 창 다시 열고 재시도) → `python -m ops smoke` 성공 확인. 운영 지표 Job은 eval 이미지(`src/evals/Dockerfile`)에 들어 있어 eval을 다시 배포한다.
- [ ] **Step 3: 기준선 부하.** `python -m ops load --budget 20`(48건). 끝나면 `python -m ops window close`. 출력 run ID로 `ops/reports/load-<시각>/report.md`에 "신용 평가 진단" 절이 있고 `recorded`가 assess에 들어간 신청 수와 같은지 확인한다. 비용이 $20 가드에 걸려 멈추면 그 표본으로 진행하고 기록한다.
- [ ] **Step 4: 기록.** deploy-history에 배포 순서·이미지 태그·smoke Job·부하 run ID·비용·단계 성공률·첫 시도 통과율·도달률·범주 비중·수정 대상(`fix`)을 적는다. 커밋 `docs(ops): 신용 평가 진단 기준선 부하 기록`.
- [ ] **Step 5: PR·보고.** 브랜치 푸시, PR 생성(제목 `feat: 신용 평가 실패 원인 계측과 기준선 진단`). 사용자에게 원인 분포와 `fix` 범주를 짧게 보고하고(승인 대기 없이) 계획 2 작성으로 넘어간다. 머지는 사용자에게 묻는다.
