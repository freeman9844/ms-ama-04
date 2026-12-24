# 대출 건별 손익분기와 파일럿 요청 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**목표:** USD 6,000 대출 1건의 손익분기 취급 원가를 계산기로 산출하고, business-case에 손익·민감도·파일럿 요청·계속/중단 기준을 넣는다.

**구조:** 순수 함수 계산기 `src/opsmetrics/loan_pnl.py`(CLI는 마크다운 표 출력)를 만들고, `docs/business-case.md`의 숫자는 그 출력에서 옮긴다. 문서 숫자와 계산기 값이 같은지 docs 테스트가 지킨다.

**기술:** Python 3.12 표준 라이브러리, pytest.

**스펙:** `docs/superpowers/specs/2026-12-24-loan-pnl-pilot-ask-design.md`

## 전역 제약

- 기본 가정: 대출 $6,000, 12개월, APR 22.99%, 조달 7.25%, 연 손실률 4.6%, 수수료 0%. 범위: 기간 6·12, APR 9.99·22.99·35.99%, 손실률 4.6·9.2·13.8%, 조달 4.14% 대안.
- 출처(조회 2026-12-24): QuickBooks Term Loan 9.99\~35.99%·6\~24개월·수수료 없음, 연준 H.15 2026-12-22(프라임 7.25%, 연방기금 실효 4.14%), Enova 2025년 4분기 소상공인 순상각률 4.6%(2026-01-27 실적 발표 통화).
- 파일럿: 섀도 3개월 → 제한 실행 6개월, 300건 × $6,000 = $1.8M. 심사역 시급 가정 $40/h(기존 파일럿 CSV 예시와 같음).
- 장표·Q&A·데모 문서는 건드리지 않는다. 마크다운 범위 물결은 `\~`, 표 셀 파이프는 `\|`.

## 검토 초점

1. APR 0%(무이자) 입력 — 0으로 나누지 않고 이자 0, 원금 균등 상환이어야 한다 → Task 1 테스트.
2. 재대출 표의 n = 1 — 재대출 원가가 정의되지 않으므로 `None`이어야 한다 → Task 1 테스트.
3. 첫 대출 원가가 기여 × n보다 커서 재대출 원가 한도가 음수 — 음수를 그대로 돌려 "불가능"으로 표시한다 → Task 1 테스트.
4. 음수·0 원금이나 기간 — `ValueError` → Task 1 테스트.
5. 문서의 기본 사례 숫자가 가정 변경 뒤 어긋남 → Task 2 docs 테스트.

---

### Task 1: 건당 손익 계산기

**Files:**
- Create: `src/opsmetrics/loan_pnl.py`
- Test: `tests/opsmetrics/test_loan_pnl.py`

**Interfaces:**
- 생산:
  - `BASE: dict` — `{"principal": 6000.0, "apr": 0.2299, "months": 12, "funding_rate": 0.0725, "loss_rate": 0.046, "fee_rate": 0.0}`
  - `loan_pnl(principal: float, apr: float, months: int, funding_rate: float, loss_rate: float, fee_rate: float = 0.0) -> dict` — 키 `interest`, `fee`, `funding`, `expected_loss`, `contribution`, `avg_balance`(반올림 없음). 원리금 균등 월상환, 평균 잔액 = 각 월초 잔액의 평균, 조달비·예상 손실 = 평균 잔액 × 연율 × (months/12), 수수료 = principal × fee_rate, contribution = interest + fee − funding − expected_loss.
  - `renewal_cost_ceiling(first_cost: float, contribution: float, loans: int) -> float | None` — `(contribution × loans − first_cost) / (loans − 1)`, loans == 1이면 `None`.
  - `main(argv: list[str] | None = None) -> int` — `python -m src.opsmetrics.loan_pnl` 실행 시 기본 사례, 민감도 표(기간 × APR × 손실률), 재대출 표(첫 대출 원가 $1,400·$3,500, n = 2\~4)를 마크다운으로 출력.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
from opsmetrics.loan_pnl import BASE, loan_pnl, main, renewal_cost_ceiling

def test_base_case_matches_public_assumptions():
    r = loan_pnl(**BASE)
    assert [round(r[k]) for k in ("interest", "funding", "expected_loss", "contribution")] == [773, 244, 155, 375]

def test_zero_apr_has_no_interest():
    r = loan_pnl(6000, 0.0, 12, 0.0725, 0.046)
    assert r["interest"] == 0 and r["avg_balance"] == pytest.approx(3250)

def test_six_month_default_term_is_thinner():
    assert round(loan_pnl(**(BASE | {"months": 6}))["contribution"]) == 198

def test_fee_adds_to_contribution():
    assert loan_pnl(**(BASE | {"fee_rate": 0.02}))["contribution"] - loan_pnl(**BASE)["contribution"] == pytest.approx(120)

def test_renewal_ceiling():
    assert renewal_cost_ceiling(1400, 375, 1) is None
    assert renewal_cost_ceiling(1400, 375, 4) == pytest.approx((1500 - 1400) / 3)
    assert renewal_cost_ceiling(3500, 375, 2) < 0

@pytest.mark.parametrize("bad", [{"principal": 0}, {"months": 0}, {"apr": -0.1}])
def test_rejects_invalid_inputs(bad):
    with pytest.raises(ValueError):
        loan_pnl(**(BASE | bad))

def test_cli_prints_tables(capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "375" in out and "| 기간" in out
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/opsmetrics/test_loan_pnl.py -q`
Expected: FAIL(`ModuleNotFoundError: opsmetrics.loan_pnl`)

- [ ] **Step 3: `src/opsmetrics/loan_pnl.py` 구현** — 위 Interfaces 그대로. 모듈 docstring에 가정 출처 한 줄.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/opsmetrics/test_loan_pnl.py -q; python -m ruff check src/opsmetrics/loan_pnl.py tests/opsmetrics/test_loan_pnl.py`
Expected: 모두 통과, `All checks passed!`

- [ ] **Step 5: 커밋** — `feat(opsmetrics): 대출 건별 손익·손익분기 계산기`

### Task 2: business-case 손익·파일럿 요청 절과 일치 테스트

**Files:**
- Modify: `docs/business-case.md` — 「단위 경제」 절 뒤에 「대출 건별 손익과 손익분기」 새 절, 「파일럿에서 잴 것」 절 표 뒤에 「파일럿 요청과 계속/중단 기준」 하위 절
- Test: `tests/docs/test_docs.py`(파일 끝에 추가)

**Interfaces:**
- 사용: Task 1의 `BASE`, `loan_pnl`, `python -m src.opsmetrics.loan_pnl` 출력.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_business_case_loan_pnl_matches_calculator():
    from opsmetrics.loan_pnl import BASE, loan_pnl
    text = (ROOT / "docs" / "business-case.md").read_text(encoding="utf-8")
    section = text.split("## 대출 건별 손익과 손익분기", 1)[1].split("\n## ", 1)[0]
    r = loan_pnl(**BASE)
    for key in ("interest", "funding", "expected_loss", "contribution"):
        assert f"${round(r[key]):,}" in section, key
    assert f"${round(loan_pnl(**(BASE | {'months': 6}))['contribution']):,}" in section
```

(`ROOT`가 `test_docs.py`에 없으면 같은 방식으로 정의한다.)

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/docs/test_docs.py::test_business_case_loan_pnl_matches_calculator -q`
Expected: FAIL(`IndexError` — 절 없음)

- [ ] **Step 3: `docs/business-case.md` 작성** — CLI 출력을 옮긴다.
  - 새 절: 원문 목표 한 줄 → 가정·출처 표(스펙의 표) → 기본 사례 손익 → "60% 절감($1,400)이면 건당 약 $1,025 적자, 손익분기 취급 원가 약 $375 = 수작업 대비 약 89% 절감" → 심사역 시간 예산((기여 − 기술비 $1.83) ÷ $40/h) → 민감도 표 → 재대출 표와 "가설" 표시 → 빠진 항목(획득 비용, 자본 비용, 최고금리 규제, 아시아 기관 자기 값으로 교체) → 재현 명령.
  - 「미추진 시 비용」의 원가 구조 문단에 새 절 링크 한 줄.
  - 파일럿 하위 절: 단계(섀도 3개월·제한 실행 6개월, 300건·$1.8M), 요청 예산(기술 고정비 측정값 × 9개월, 계산기 기본값의 예상 손실·조달비 × 300, 심사역 시간은 측정), 원금은 회수 자금으로 별도 표기, 계속/중단 기준 세 줄(스펙 그대로).

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/docs tests/opsmetrics -q`
Expected: 모두 통과

- [ ] **Step 5: 커밋** — `docs(business): 대출 건별 손익분기·파일럿 요청과 계속/중단 기준`
