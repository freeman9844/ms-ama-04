# 에이전트 의견 승인 가능성 점수 설계

- 날짜: 2026-12-03
- 규모: 작은 변경
- 상태: 승인됨(2026-12-03)

## 의도

신청 상세 `에이전트 의견` 탭은 권고를 `approve`·`refer`·`decline` 세 단계로만 보여 준다. 같은 "판단 보류" 안에서도 승인에 가까운 건과 비권고에 가까운 건을 구분할 수 없다. 단계 사이 간극을 줄이기 위해, 분석 에이전트가 0~100점 **승인 가능성 점수**를 의견에 함께 내고 화면에 표시한다. 함께 심사역 판단에 쓰이지 않는 `사용 토큰` KPI를 의견 카드에서 뺀다.

## 목표

- 분석 에이전트 출력에 `approval_score`(0~100 정수)를 추가한다.
- 점수가 권고 구간과 맞는지 결정적으로 검사한다.
- 검토 에이전트가 점수가 요약·주장 근거와 어울리는지 판정한다.
- 의견 카드 KPI의 `사용 토큰`을 `승인 가능성 점수`로 바꾼다.

## 비목표

- 심사역 채팅 스냅샷, 평가 suite 지표, 운영 집계에 점수를 넣지 않는다.
- `Reflection loop` 표의 토큰 열과 `Model usage` 카드는 그대로 둔다.
- 기존 의견의 점수를 다시 만들지 않는다.

## 안티 목표

- 점수가 정책 결과나 권고를 바꾸거나, 심사역 결정을 대신하는 값으로 보이면 안 된다. 점수는 "에이전트 의견"이고 최종 결정은 심사역이 한다.
- 점수가 확률(%)로 읽히면 안 된다. 표시는 "N / 100"이다.
- 점수가 없는 기존 v2 의견을 과거 의견으로 강등하면 안 된다.

## 접근 방식

| 안 | 내용 | 장단점 | 결정 |
|---|---|---|---|
| A | 분석 에이전트가 권고와 함께 점수 산출, 코드가 구간 검사, 검토자가 근거 정합성 판정 | "에이전트 의견" 취지에 맞음. LLM 응답이라 같은 입력에서도 점수가 흔들릴 수 있음 | **선택** |
| B | 코드가 지표·정책 결과로 점수 계산 | 재현 가능하고 기존 건에도 표시 가능. 하지만 에이전트 의견이 아니라 신용 점수 모델이 되고 가중치 설계가 필요 | 제외 |

사용자가 A를 골랐다(2026-12-03).

## 설계

### 점수 구간(사용자 승인)

| 권고 | 점수 구간 |
|---|---|
| `approve` | 70~100 |
| `refer` | 40~69 |
| `decline` | 0~39 |

부적격·한도 초과는 이미 `decline`만 허용되므로 점수는 자동으로 0~39가 된다.

### 에이전트(`src/agents/underwriting.py`)

- `ANALYST_OUTPUT_SCHEMA`·`AnalystDraft`에 `approval_score`(정수, 필수)를 더한다. 지시문에 구간 정의와 "점수는 현재 근거로 신청액 전액 승인을 뒷받침하는 정도"라는 의미를 적는다.
- `check_grounding`: 0~100 범위 밖이거나 권고 구간과 맞지 않으면 이슈를 낸다(같은 라운드 재작성 경로).
- 검토자 입력에 `approval_score`와 구간 표를 넣고, `REVIEWER_OUTPUT_SCHEMA`·`ReviewerOutput`에 `score_supported`(불리언)를 더한다. `false`면 `_review_issues`가 점수 수정 이슈를 낸다.
- `_to_assessment`가 점수를 의견에 싣는다.

### 계약(`src/shared/contracts.py`)

- `CreditAssessment`에 `approval_score: int | None = Field(default=None, ge=0, le=100)`를 추가한다. `schema_version`은 `"2"` 그대로 둔다(기존 의견 유지).
- 점수가 있으면 권고 구간과 맞아야 한다(모델 검증기).

### 콘솔(`src/console/opinion.py`, `templates/detail.html`, `locales/ko/detail.json`)

- KPI `Tokens used`를 `Approval likelihood score`(ko: "승인 가능성 점수")로 바꾼다. 값은 `62 / 100`, 보조 문구는 해당 구간(예: "Refer band (40–69)"), 색은 권고 톤을 따른다. 점수가 없으면 `—`.
- `opinion_panel`의 `kpi.tokens`·`tokens_sub`를 제거한다. `usage`(Model usage 카드)는 유지한다.

### 문서

- `docs/agents.md` 심사 절에 점수·구간·검사·검토를 적는다.
- `docs/limitations.md`에 실모델 점수 분포·변동을 측정하지 않았다는 한계를 적는다.

## 빌더 재량

- 구간 상수 위치와 이름, 지시문 문구, 이슈 문구.
- 콘솔 보조 문구의 정확한 표현과 번역.
- 테스트 배치(기존 `tests/agents/test_underwriting.py`, `tests/console/test_opinion.py`, `tests/shared/test_contracts.py`에 추가).
