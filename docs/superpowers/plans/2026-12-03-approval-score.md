# 에이전트 의견 승인 가능성 점수 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 분석 에이전트가 권고와 함께 0~100 승인 가능성 점수를 내고, 콘솔 의견 카드의 `사용 토큰` KPI 대신 그 점수를 보인다.

**Architecture:** 구간 상수와 검증은 `shared/contracts.py`에 둔다. 분석가 초안은 점수를 필수로 내고 `check_grounding`이 범위·구간을 검사한다. 검토자는 `score_supported`로 정합성을 판정한다. 콘솔은 저장된 원 문서를 방어적으로 읽어 KPI를 그린다.

**Tech Stack:** Python 3, pydantic v2, Jinja2, pytest

**Spec:** `docs/superpowers/specs/2026-12-03-approval-score-design.md`

## Global Constraints

- 구간: `approve` 70~100, `refer` 40~69, `decline` 0~39(양 끝 포함).
- 필드 이름: 의견·초안 `approval_score`, 검토자 출력 `score_supported`.
- `schema_version`은 `"2"` 유지. 점수 없는 기존 의견은 현행 의견 그대로(`approval_score=None`).
- 표시는 `N / 100`(확률 % 아님). 점수 없으면 `—`.
- `Reflection loop` 토큰 열과 `Model usage` 카드는 유지.
- 심사역 채팅·평가 지표·운영 집계는 손대지 않는다.
- 에이전트 지시문·이슈 문구는 영어, 문서는 한국어.

## Review Focus

- 경계값 39/40, 69/70은 정확히 해당 구간에 들어가야 한다 → Task 1, Task 2 테스트.
- 모델이 `true`·`62.5`·`-1`·`101` 같은 값을 내면 실행을 죽이지 않고 재작성 이슈가 나야 한다(초안 모델에 범위 제약을 두지 않는다) → Task 2 테스트.
- 저장 문서의 `approval_score`가 문자열·불리언·범위 밖이면 콘솔이 예외 없이 `—`를 보여야 한다 → Task 3 테스트.
- 검토자 `score_supported=false`는 재시도 이슈가 되고, 검토자 문구가 기록에 새지 않아야 한다 → Task 2 테스트.
- 정책 한도 초과(`decline` 강제)인데 점수 70 이상이면 반려돼야 한다 → Task 2 테스트(구간 검사로 덮임).

---

### Task 1: 계약 — 점수 필드와 구간

**Files:**
- Modify: `src/shared/contracts.py` (`Recommendation` 아래, `CreditAssessment`)
- Test: `tests/shared/test_contracts.py`

**Interfaces:**
- Produces: `APPROVAL_SCORE_BANDS: dict[Recommendation, tuple[int, int]]`, `score_in_band(recommendation: Recommendation | str, score: object) -> bool`(점수가 `bool`이 아닌 `int`이고 그 권고 구간 안이면 `True`, 모르는 권고면 `False`), `CreditAssessment.approval_score: int | None`.

- [ ] **Step 1: 실패 테스트 작성**

```python
@pytest.mark.parametrize("rec,score,ok", [
    ("approve", 70, True), ("approve", 69, False), ("approve", 100, True),
    ("refer", 40, True), ("refer", 69, True), ("refer", 39, False), ("refer", 70, False),
    ("decline", 0, True), ("decline", 39, True), ("decline", 40, False),
    ("approve", True, False), ("refer", 50.0, False), ("unknown", 50, False),
])
def test_score_in_band(rec, score, ok):
    assert score_in_band(rec, score) is ok

def test_assessment_score_optional_and_band_checked():
    # 기존 테스트 파일의 유효 UsdCreditAssessment 생성 헬퍼/딕셔너리를 재사용한다
    assert make_assessment(recommendation="refer").approval_score is None
    assert make_assessment(recommendation="refer", approval_score=55).approval_score == 55
    for bad in (101, -1, 75):  # 75는 refer 구간 밖
        with pytest.raises(ValidationError):
            make_assessment(recommendation="refer", approval_score=bad)
```

- [ ] **Step 2: 실패 확인** — `python -m pytest tests/shared/test_contracts.py -q -k "score"` → ImportError/FAIL.
- [ ] **Step 3: 구현** — 상수·`score_in_band` 추가. `CreditAssessment`에 `approval_score: StrictInt | None = Field(default=None, ge=0, le=100)`와, 값이 있으면 `score_in_band` 위반 시 `ValueError`인 검증기를 기존 `_reviewed`에 이어 둔다.
- [ ] **Step 4: 통과 확인** — `python -m pytest tests/shared -q` → PASS.
- [ ] **Step 5: 커밋** — `feat: approval score bands in assessment contract`

### Task 2: 분석가·검토자 — 점수 생성·검사·검토

**Files:**
- Modify: `src/agents/underwriting.py` (지시문 2개, `ANALYST_OUTPUT_SCHEMA`, `REVIEWER_OUTPUT_SCHEMA`, `AnalystDraft`, `ReviewerOutput`, `check_grounding`, `_reviewer_input`, `_review_issues`, `_to_assessment`)
- Modify (fixture에 새 필수 필드 추가): `src/evals/fake.py`(`_draft`가 권고별 구간 중앙값 `approve` 85·`refer` 55·`decline` 20, `_review`가 `score_supported: True`), `tests/agents/test_underwriting.py`(`GOOD`에 `"approval_score": 85`, `SUPPORTED`에 `"score_supported": True`, 권고를 바꾸는 곳은 점수도 같이), `tests/agents/test_usd_language.py`, `tests/orchestrator/test_activities.py`, `tests/orchestrator/test_usd_cutover.py`
- Test: `tests/agents/test_underwriting.py`

**Interfaces:**
- Consumes: `APPROVAL_SCORE_BANDS`, `score_in_band` (Task 1)
- Produces: `AnalystDraft.approval_score: int`(범위 제약 없음), `ReviewerOutput.score_supported: bool`, 발행 의견의 `approval_score`.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_schemas_require_score():
    assert ANALYST_OUTPUT_SCHEMA["properties"]["approval_score"] == {"type": "integer"}
    assert "approval_score" in ANALYST_OUTPUT_SCHEMA["required"]
    assert "score_supported" in REVIEWER_OUTPUT_SCHEMA["required"]
    assert "70" in ANALYST_INSTRUCTIONS and "40" in ANALYST_INSTRUCTIONS

@pytest.mark.parametrize("score", [101, -1, 69])  # GOOD은 approve
def test_grounding_rejects_score_outside_band(cases, score):
    issues = check_grounding(draft(approval_score=score), context(cases))
    assert any(i.startswith("approval_score:") for i in issues)

def test_grounding_accepts_band_edge(cases):
    assert not [i for i in check_grounding(draft(approval_score=70), context(cases)) if i.startswith("approval_score")]

def test_reviewer_sees_score_and_bands(cases):
    payload = json.loads(_reviewer_input(context(cases), draft()).split("\n", 1)[1])
    assert payload["approval_score"] == 85 and payload["score_bands"]["refer"] == [40, 69]

def test_score_not_supported_triggers_retry_without_leaking_reason(cases):
    runner = FakeRunner([GOOD, GOOD], [SUPPORTED | {"score_supported": False, "feedback": "private-score-text"}, SUPPORTED])
    result = assess(context(cases), runner=runner, analyst_model="a", reviewer_model="r")
    assert result.assessment.approval_score == 85 and result.assessment.review.rounds == 2
    assert any(i.startswith("approval_score:") for i in result.record["rounds"][0]["review_issues"])
    assert "private-score-text" not in str(result.record["rounds"][0]["review_issues"])
```

정책 한도 초과 케이스(기존 `decline` 강제 테스트가 쓰는 컨텍스트)에 `recommendation="decline", approval_score=75` 초안을 넣으면 `approval_score:` 이슈가 나는 테스트도 추가한다.

- [ ] **Step 2: 실패 확인** — `python -m pytest tests/agents/test_underwriting.py -q` → FAIL.
- [ ] **Step 3: 구현**
  - 분석가 지시문에 한 문장 추가: 점수는 현재 근거가 신청액 전액 승인을 뒷받침하는 정도(0~100 정수)이며 approve 70–100, refer 40–69, decline 0–39 안에서 고른다.
  - 검토자 지시문에 한 문장 추가: 점수가 요약·주장 근거의 강약과 맞는지 `score_supported`로 판정.
  - `check_grounding`: `type(score) is not int` 또는 범위 밖, 또는 `not score_in_band(...)`면 `"approval_score: use an integer within the {rec} band {lo}-{hi}."`. 초안 모델에는 `int` 외 제약을 두지 않는다(`bool`은 pydantic이 int로 받아 주므로 여기서 거절).
  - `_reviewer_input` payload에 `"approval_score"`와 `"score_bands": {rec.value: [lo, hi]}`.
  - `_review_issues`: `not review.score_supported`면 `"approval_score: align the score with the strength of the cited evidence within the recommendation band."`(검토자 문구 비포함).
  - `_to_assessment`가 `approval_score=draft.approval_score`.
  - 위 fixture 파일들에 새 필드 추가.
- [ ] **Step 4: 통과 확인** — `python -m pytest tests/agents tests/orchestrator tests/evals -q` → PASS.
- [ ] **Step 5: 커밋** — `feat: analyst approval score with band check and review`

### Task 3: 콘솔 KPI 교체와 문서

**Files:**
- Modify: `src/console/opinion.py` (`opinion_panel`의 `kpi`)
- Modify: `src/console/templates/detail.html:293`
- Modify: `src/console/locales/ko/detail.json` (`Tokens used`·`Agent step %(s)ss` 제거, 새 키 추가)
- Modify: `docs/agents.md` (심사(분석가·검토자) 절에 항목 추가), `docs/limitations.md` (`## 에이전트·모델` 절에 한 줄)
- Test: `tests/console/test_opinion.py`

**Interfaces:**
- Consumes: `APPROVAL_SCORE_BANDS`, `score_in_band` (Task 1)
- Produces: `opinion_panel(...)["kpi"]`의 `score: str`, `score_sub: str`, `score_tone: str`(`tokens`·`tokens_sub` 제거). `op.usage`는 그대로.

- [ ] **Step 1: 실패 테스트 작성** (기존 `test_usage_uses_last_assess_step_by_model`의 마지막 `tokens` 단언 삭제)

```python
def test_score_kpi_replaces_tokens(make_usd_doc):
    p = opinion_panel(view(make_usd_doc, recommendation="refer", approval_score=62))
    assert (p["kpi"]["score"], p["kpi"]["score_sub"]) == ("62 / 100", "판단 보류 구간(40–69)")
    assert p["kpi"]["score_tone"] == p["recommendation"]["tone"]
    assert "tokens" not in p["kpi"] and "tokens_sub" not in p["kpi"]

@pytest.mark.parametrize("raw", [None, "62", True, 101, 80])  # 80은 refer 구간 밖
def test_score_kpi_dash_for_missing_or_invalid(make_usd_doc, raw):
    v = view(make_usd_doc, recommendation="refer")
    if raw is not None:
        v["assessment"]["approval_score"] = raw
    p = opinion_panel(v)
    assert (p["kpi"]["score"], p["kpi"]["score_sub"], p["kpi"]["score_tone"]) == ("—", "", "neutral")
```

- [ ] **Step 2: 실패 확인** — `python -m pytest tests/console/test_opinion.py -q` → FAIL.
- [ ] **Step 3: 구현**
  - `opinion_panel`: `score_in_band(rec, raw)`일 때만 `f"{raw} / 100"`, 보조 문구 `_("%(band)s band (%(lo)s–%(hi)s)", band=<권고 라벨>, lo=, hi=)`, 톤은 권고 톤. 아니면 `"—"`, `""`, `"neutral"`. 권고 라벨은 기존 `RECOMMENDATION_LABELS`(ko "판단 보류" 등)를 쓴다.
  - `detail.html:293` → `{{ ch.kpi(_("Approval likelihood score"), op.kpi.score, op.kpi.score_sub, op.kpi.score_tone) }}`.
  - ko 카탈로그: `"Approval likelihood score": "승인 가능성 점수"`, `"%(band)s band (%(lo)s–%(hi)s)": "%(band)s 구간(%(lo)s–%(hi)s)"`. 다른 곳에서 안 쓰는 `Tokens used`·`Agent step %(s)ss` 삭제.
  - `docs/agents.md` 심사 절에 "**승인 가능성 점수(2026-12-03):**" 항목 — 의미, 구간 표 값, `check_grounding` 구간 검사, 검토자 `score_supported`, 선택 필드라 기존 v2 의견은 `—`, 콘솔 KPI가 `사용 토큰`을 대체(토큰은 `Model usage` 카드에 남음).
  - `docs/limitations.md` `## 에이전트·모델`에 "승인 가능성 점수는 LLM 의견이라 같은 입력에서도 흔들릴 수 있고, 실모델 점수 분포·변동은 아직 측정하지 않았다(2026-12-03)."
- [ ] **Step 4: 통과 확인** — `python -m pytest tests/console tests/docs -q` → PASS(`test_every_msgid_has_korean`, `test_korean_page_has_no_untranslated_ui_text` 포함).
- [ ] **Step 5: 전체 확인** — `python -m pytest -q` → PASS.
- [ ] **Step 6: 커밋** — `feat: show approval likelihood score instead of tokens on opinion card`
