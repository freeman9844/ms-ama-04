# 사업 문서 파일럿·손익 정합(루브릭 묶음 4) 실행 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**목표:** business-case의 파일럿 단계·관문·예산과 조기경보·신용비용 서술에서 산술 오류와 관측 불가능한 조건을 바로잡는다. 위협 모델·limitations의 데이터 관문 순서도 같이 맞춘다.

**구조:** 문서만 고친다. 숫자는 문서 테스트가 계산기(`opsmetrics.loan_pnl`, `opsmetrics.fairness`)와 대조한다. 태스크 3개를 PR 하나로 묶는다.

**기술:** Markdown, pytest(`tests/docs/test_docs.py`)

**Spec:** `docs/superpowers/specs/2026-12-25-business-case-pilot-accuracy-design.md`

## 전역 제약

- `docs/deck/**`, `docs/demo/**`, Q&A 은행은 고치지 않는다. 장표와 같은 숫자(67.9일, $60, $3M\~5M)는 유지하고 라벨만 보강한다.
- 파일은 CRLF·UTF-8(BOM 없음)로 저장한다. edit 도구를 쓴 뒤에는 PowerShell로 줄바꿈을 `\r\n`으로 다시 쓴다.
- Markdown의 범위 물결은 `\~`, 표 안의 파이프는 `\|`로 쓴다.
- `git add`는 파일을 하나씩 지정한다. `git add docs`처럼 넓게 add하지 않는다.
- 커밋은 `git -c core.autocrlf=false commit`으로 하고, trailer 두 줄을 붙인다.
- 계산값(계산기 기준):
  - 6개월 대출 기여 $198, 12개월 $375
  - 300건 예상 손실: 12개월 $46,409, 6개월 $24,532
  - 300건 조달비: 12개월 $73,145, 6개월 $38,664
  - 신청 1,000건 AI 변동비 $625
  - 평균 잔액 1% = $34(12개월)
  - 공정성 기본 임계값 20%p, 최소 표본 5

## 리뷰 초점

1. 관문 문구를 바꾸면 `test_business_case_pilot_gates_are_measurable_and_disjoint`의 파싱 키가 깨질 수 있다. 관문마다 한 줄이어야 하고, 굵은 키 형식은 `- **X:**`이다.
2. 0단계를 넣으면 business-case 안의 "섀도 3개월" "9개월" 서술이 서로 어긋날 수 있다. 단계 표, 예산표, 권고 문장을 함께 확인한다.
3. 900경로 계산식은 다섯 문서에 있다. 하나라도 빠지면 계산이 맞지 않는 문서가 남는다.
4. 영문 thought-leadership 문서도 같은 뜻으로 고쳐야 한다.
5. 새로 넣은 백틱 경로와 앵커는 기존 링크 검사 테스트를 통과해야 한다.

---

### Task 1: 파일럿 단계와 관문(25·26·29)

**Files:**
- Modify: `docs/business-case.md`
  - 191\~212: 단계 표와 관문 목록
  - 152: 섀도 권고 문장(0단계 언급 추가)
- Modify: `docs/security/threat-model.md:161`
- Modify: `docs/limitations.md:294`
- Test: `tests/docs/test_docs.py`
  - 기존 `test_business_case_pilot_gates_are_measurable_and_disjoint` 확장
  - 새 `test_threat_model_pilot_gate_has_synthetic_phase`

**Interfaces:**
- Produces: 관문 키 4개 `0단계 → 섀도`, `섀도 → 제한 실행`, `제한 실행 → 확대`, `중단`. Task 2가 `섀도 → 제한 실행`과 `제한 실행 → 확대`에 "기간 구성 가중" 문구를 넣는다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

기존 테스트의 관문 파싱 부분을 다음으로 바꾼다.

```python
from opsmetrics.fairness import DEFAULT_GAP_PP
zero, shadow, expand, stop = (
    pilot.split(f"- **{k}:**", 1)[1].split("\n", 1)[0]
    for k in ("0단계 → 섀도", "섀도 → 제한 실행", "제한 실행 → 확대", "중단")
)
assert all(g in zero for g in ("G1", "G2", "G4", "G5")) and "합성" in zero
assert "officer_pilot" in shadow and "승인률" in shadow and "G3" in shadow
assert f"{DEFAULT_GAP_PP:g}%p" in shadow and "기존 심사" in shadow
assert "기존 포트폴리오" in expand and "같은 경과월" in expand
assert "실제 손실률로 다시 계산" not in expand
assert "손실률 2배" not in stop and "리스크 책임자" in stop
```

새 테스트는 다음과 같다.

```python
def test_threat_model_pilot_gate_has_synthetic_phase():
    tm = (ROOT / "docs" / "security" / "threat-model.md").read_text(encoding="utf-8")
    gate = tm.split("**파일럿 전 관문(go/no-go).**", 1)[1].split("\n", 1)[0]
    assert "섀도 모드(결정에 쓰지 않음)로만 돈다" not in gate
    assert "합성" in gate and "G3" in gate
    lim = (ROOT / "docs" / "limitations.md").read_text(encoding="utf-8")
    g1 = lim.split("**파일럿 관문 G1**", 1)[1].split("\n", 1)[0]
    assert "섀도 모드로만 운영" not in g1 and "합성" in g1
```

- [ ] **Step 2: 실패를 확인한다**

Run: `.\.venv\Scripts\python.exe -m pytest tests/docs/test_docs.py -q -k "pilot_gates or synthetic_phase"`
Expected: 2 failed

- [ ] **Step 3: 문서를 고친다**

spec 25·26·29절의 문구를 그대로 반영한다.

- 단계 표에 `0. 합성` 행을 맨 앞에 넣는다.
  - 기간: G1·G2·G4·G5가 닫힐 때까지(최소 4주)
  - 요청: 심사역 참여 시간
- 섀도 행의 "쌍 실험"은 "0단계 합성 결과를 실제 신청으로 다시 잰다"로 바꾼다.
- 관문은 한 항목당 한 줄로 쓴다.
- 중단 항목에 리스크 책임자의 즉시 중단 권한을 넣는다.
- 152행 권고 문장에 "합성 0단계 뒤" 같은 표현을 넣는다.

- [ ] **Step 4: 통과를 확인한다**

Run: 같은 명령
Expected: 2 passed

- [ ] **Step 5: 커밋한다**

```bash
git add docs/business-case.md docs/security/threat-model.md docs/limitations.md tests/docs/test_docs.py
git commit -m "docs: 파일럿 합성 0단계와 관측 가능한 관문"
```

### Task 2: 예산과 대출 기간 구성(27·28)

**Files:**
- Modify: `docs/business-case.md`
  - 예산표 202·204·205행
  - 그 아래 문단
  - 관문 2개의 손익분기 문구
- Test: `tests/docs/test_docs.py`, 새 `test_business_case_pilot_budget_matches_calculator`

**Interfaces:**
- Consumes: Task 1의 관문 키

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_business_case_pilot_budget_matches_calculator():
    from opsmetrics.loan_pnl import BASE, loan_pnl
    text = (ROOT / "docs" / "business-case.md").read_text(encoding="utf-8")
    pilot = text.split("### 파일럿 요청과 계속/중단 기준", 1)[1].split("\n### ", 1)[0]
    six = loan_pnl(**{**BASE, "months": 6})
    assert "$190" not in pilot
    assert f"약 ${round(1000 * (0.2430 + 0.3823))}" in pilot
    for v in (six["expected_loss"] * 300, six["funding"] * 300, six["contribution"]):
        assert f"${v:,.0f}" in pilot
    assert "기간 구성" in pilot
```

- [ ] **Step 2: 실패를 확인한다**

Run: `.\.venv\Scripts\python.exe -m pytest tests/docs/test_docs.py -q -k pilot_budget`
Expected: 1 failed

- [ ] **Step 3: 문서를 고친다**

spec 27·28절을 반영한다.

- AI 변동비 행을 따로 둔다: (섀도 신청 수 + 제한 실행 약 1,000건) × 약 $0.63 = 제한 실행분 약 $625 + 섀도 월 신청 수 × 3 × $0.63
- 0단계 고정비 행을 둔다: 월 고정비 × 0단계 개월 수, 기존 데모 환경 사용.
- 예상 손실·조달비 행에 "모두 12개월(상한)"을 표시하고 6개월 값 $24,532·$38,664를 같이 적는다.
- 관문의 "$375"는 "기간 구성 가중값(12개월만 $375, 6개월만 $198)"으로 바꾼다.

- [ ] **Step 4: 통과를 확인한다**

Run: `.\.venv\Scripts\python.exe -m pytest tests/docs/test_docs.py -q -k "pilot_budget or pilot_gates or loan_pnl"`
Expected: all passed

- [ ] **Step 5: 커밋한다**

```bash
git add docs/business-case.md tests/docs/test_docs.py
git commit -m "docs: 파일럿 AI 변동비를 신청 단위로, 대출 기간 구성 반영"
```

### Task 3: 조기경보·신용비용·5/21 라벨(30·31·32)

**Files:**
- Modify:
  - `docs/business-case.md`: 61·77·134\~139·150행, 5/21 문단
  - `README.md:109`
  - `docs/thought-leadership.md:236`
  - `docs/thought-leadership.en.md:235`
  - `docs/evidence.md:65`
- Test: `tests/docs/test_docs.py`
  - 새 `test_lead_time_path_formula_notes_stable_exception`
  - 새 `test_credit_cost_per_loan_states_balance_basis`

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_lead_time_path_formula_notes_stable_exception():
    docs = [ROOT / "README.md", *(ROOT / "docs").glob("*.md")]
    for p in docs:
        for line in p.read_text(encoding="utf-8").splitlines():
            if "셀러 12 ×" in line or "12 usd-v2 sellers ×" in line or "셀러 12명 ×" in line:
                assert "stable은 0일만" in line or "stable only at day 0" in line, p.name

def test_credit_cost_per_loan_states_balance_basis():
    from opsmetrics.loan_pnl import BASE, loan_pnl
    text = (ROOT / "docs" / "business-case.md").read_text(encoding="utf-8")
    row = next(l for l in text.splitlines() if l.startswith("| 신용비용 100bp의 가치"))
    assert "$60" in row and "평균 잔액" in row
    assert f"약 ${round(loan_pnl(**BASE)['avg_balance'] * 0.01)}" in row
    assert "재현할 수 없" in text.split("판정은 5/21쌍", 1)[1].split("\n", 1)[0]
```

- [ ] **Step 2: 실패를 확인한다**

Run: `.\.venv\Scripts\python.exe -m pytest tests/docs/test_docs.py -q -k "stable_exception or balance_basis"`
Expected: 2 failed

- [ ] **Step 3: 문서를 고친다**

spec 30·31·32절을 반영한다.

- 다섯 곳의 계산식 "시드 3"(영문 "3 seeds") 뒤에 ", stable은 0일만"(영문 ", stable only at day 0")을 넣는다.
- 150행을 "리드 평균 67.9일(watch 이상)"로 바꾼다.
- 77행 근거 열에 평균 잔액 기준 약 $34를 적고, 자산 값은 "시나리오"라고 표시한다.
- 미추진 비용 절에 "시나리오" 라벨을 붙인다.
- 5/21 문단에 "저장된 산출물이 없어 재현할 수 없다"를 넣는다.

- [ ] **Step 4: 통과를 확인하고 문서 테스트 전체를 돌린다**

Run: `.\.venv\Scripts\python.exe -m pytest tests/docs -q`
Expected: all passed(기존 368개 + 새 테스트 4개)

- [ ] **Step 5: 커밋한다**

```bash
git add docs/business-case.md README.md docs/thought-leadership.md docs/thought-leadership.en.md docs/evidence.md tests/docs/test_docs.py
git commit -m "docs: 조기경보 경로 계산식·신용비용 기준·5/21 재현성 라벨"
```
