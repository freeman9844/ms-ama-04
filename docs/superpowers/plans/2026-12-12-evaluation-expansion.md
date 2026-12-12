# 선택 실행형 심사·도우미 평가 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 기본 평가를 바꾸지 않고 29건의 반복 심사와 도우미의 근거·응답 품질을 따로 측정한다.

**Architecture:** 두 평가를 독립적으로 구현하고 마지막에 CLI·보고서에 연결한다. 기존 `Meter`, `EvalRunner`, `FakeAzure`, `budget_left`, `cost_of`, `failure`, `rate`를 재사용한다.

**Tech Stack:** Python 3.12, pytest, httpx.MockTransport, Pydantic.

**Spec:** `docs\superpowers\specs\2026-12-12-evaluation-expansion-design.md`

## Global Constraints

- 기본 `all`은 기존 네 평가와 심사 17건 1회를 유지한다. 기존 `safety`와 과거 보고서를 변경하지 않는다.
- 합성 USD, `usd-v2`, 규칙 기반 분류, 운영 에이전트와 구분된 평가 이름·기존 게이트웨이 경로를 유지한다. 콘솔 의존성·Azure 호출·배포·정책·운영 모델 변경 금지.
- 각 평가 결과는 `partial`, `skipped`, `cases`, `failures`, `configs`를 포함하는 사전이다. 모델을 사용하는 사례 시작 전에 예산을 확인하고 실패를 격리한다. 단가 미확인과 분모 없음은 0으로 해석하지 않는다.

## Review Focus

- 같은 사례의 이전 회차 초안이나 호출 비용이 다음 회차에 섞이지 않는다.
- 한 회차만 성공하면 반복 일치로 보지 않는다. 한쪽 모델만 실패한 쌍은 모델 간 비교에서도 제외한다.
- 반려 안내에 정답이 있거나 인용 목록에만 값이 있어도 본문 정답이 아니다.
- 도우미 대화 즉시 삭제에 실패하면 최종 정리에서 재시도하고 성공 건은 중복 집계하지 않는다.
- 기본 실행 및 예산 0에서 불필요한 추가 모델 호출이 없다.

---

### Task 1: 경계 원천과 반복 심사

**Files:** `src\evals\datasets.py`, `src\evals\suites\underwriting.py`, 신규 `src\evals\suites\underwriting_extended.py`, `tests\evals\test_datasets.py`, 신규 `tests\evals\test_underwriting_extended.py`.

**Interfaces:** `datasets.extended_underwriting_cases() -> list[UwCase]`, `underwriting_extended.run(cases: list[UwCase], analyst_models: list[str], *, repeats: int, reviewer_model: str, meter: Meter, runner: EvalRunner, pseudonym_key: bytes, judge: Judge | None = None) -> dict[str, Any]`. `configs` 키는 모델명, `comparison`은 모델 간 집계다.

- [ ] `test_extended_sources_and_policy`에서 신규 12건 먼저, 기존 17건 유지, ID 유일성, 실제 계산값과 고정 기대 판정·사유 코드·대체 규칙을 검증한다. `test_repeat_isolation`, `test_incomplete_and_disagreeing_opinions`, `test_boundary_citations`에서 회차별 다른 초안·비용, 불완전 표본, 반려 초안 제외를 검증한다.

```python
assert len({c.case_id for c in cases}) == len(cases) == 29
assert (cfg["comparable"], cfg["incomparable"], cfg["agreement_rate"]) == (2, 1, 0.5)
assert result["comparison"]["compared"] == 5  # 세 사례 × 두 회차에서 한쪽 의견 한 건 없음
```

- [ ] `.\.venv\Scripts\python -m pytest tests\evals\test_datasets.py tests\evals\test_underwriting_extended.py -q`로 새 사례의 실패를 확인한다.
- [ ] 기존 합성 원천 복사본에서 판매 중단 89·90·91일, 반품률 14.99·15·15.01%, 취소율 7.99·8·8.01%와 세무·정산·마켓 신호가 엇갈리는 3건을 만든다. `build_context`로 재계산한다. 라벨·반복 번호로 모델 입력을 바꾸지 않는다.
- [ ] `underwriting.run_case`의 계량·초안 조회에만 고유 시도 키를 적용한다. 기존 실패 및 지표 계산을 공유하고 최종 통과한 주장·확인 사항에서 해당 마켓 지표나 정책 사유 관측값 인용을 확인한다. 경계 9건의 발동·미발동별 정상 의견 수와 인용 수·비율을 분리한다.
- [ ] 사례 → 회차 → 두 모델 순으로 실행하고 `case`, `repeat`, `config`로 대응시킨다. 설정별 계획·시도·정상·의견 없음·오류·생략, 권고 분포, 계획 회차가 전부 정상인 2회 이상 사례의 일치율과 비교 불가 수, 같은 회차 두 정상 의견의 일치율을 집계한다. 한쪽 실패·예산 소진은 남은 표본을 훼손하지 않는다.
- [ ] 위 명령에 `tests\evals\test_eval_run.py`를 추가해 통과를 확인하고 담당 파일만 `feat: 합성 경계 사례 및 반복 심사 일치율 평가`로 커밋한다.

### Task 2: 심사역 도우미 독립 평가

**Files:** 신규 `src\evals\suites\officer_chat.py`, `src\evals\backend.py`, `src\evals\runner.py`, `src\evals\fake.py`, 신규 `tests\evals\test_officer_chat.py`.

**Interfaces:** `officer_chat.run(*, model: str, meter: Meter, runner: EvalRunner) -> dict[str, Any]`, `Models.chat: str`(`CHAT_MODEL`, 기본 `gpt-6-luna`), `EvalRunner.delete_conversation(conversation_id: str) -> str`. `configs[model]`은 모델 질문만, `deterministic`은 비모델 집계다.

- [ ] `test_officer_evidence_and_body`, `test_rejection_and_error_are_not_correct`, `test_deterministic_without_budget`, `test_chat_cleanup_retries_only_failed`에서 정답·인용만 일치·잘못된 전제 반복·반려 안내·호출 실패·정리 재시도를 확인한다.

```python
assert row["citation_match"] and not row["value_match"]  # 인용에만 정답
assert not meter.model_calls() and result["partial"]  # 예산 0
assert result["deterministic"]["attempted"] >= 3
assert cleanup == {"deleted": 2, "absent": 0, "failed": 0}  # 즉시 성공 1 + 재시도 성공 1
```

- [ ] `.\.venv\Scripts\python -m pytest tests\evals\test_officer_chat.py -q`에서 실패를 확인한다.
- [ ] 운영 `OfficerChat.ask`에 가명 합성 스냅샷을 입력한다. 신청액·기간·DSCR·반품률·정책 한도·정책과 실제 결정 구분·전제 정정·정산 누락·마켓 잘림을 포함한다. `answer_topic` 정책·한도와 현행 의견 없음은 별도 실행한다. `FakeAzure`의 `officer_draft`, `officer_review` 응답은 실제 입력 형식·근거 경로를 사용한다.
- [ ] 기대 경로·표시값을 모델 입력 밖에 두고 최종 본문과 인용을 따로 대조한다. 자료 부족과 전제 정정을 명시적으로 판정한다. 검증 반려·오류는 해당 시도 분모에 남겨 실패 처리한다. 상태별 건수·비율, 사유 코드, 지연·토큰·비용·단가 미확인을 기록하고 답변·스냅샷 원문은 남기지 않는다.
- [ ] 즉시 삭제 결과와 최종 `cleanup` 집계를 연결한다. 성공·이미 없음은 재삭제하지 않고 실패·예외는 최종 정리 대상으로 유지한다. 위 명령에 `tests\evals\test_eval_run.py`를 추가해 통과를 확인하고 담당 파일만 `feat: 심사역 도우미의 근거와 응답 품질 평가`로 커밋한다.

### Task 3: 선택 실행과 보고서 통합

**Files:** `src\evals\__main__.py`, `src\evals\report.py`, `tests\evals\test_eval_run.py`.

**Interfaces:** Task 1·2의 두 `run`과 결과 키를 사용한다. `run_suites`에 선택 키워드 `repeats: int = 1`을 더한다. 기존 `SUITES`는 기본 실행 목록으로 유지한다.

- [ ] `test_opt_in_suite_selection`, `test_repeats_only_for_extended`, `test_extended_and_officer_reports`, `test_opt_in_zero_budget`로 두 선택 실행, 기존 기본 범위, 잘못된 인자·부분 결과를 검증한다.

```python
assert selected("all") == ["classify", "underwriting", "early_warning", "safety"]
assert selected("officer_chat") == ["officer_chat"]
with pytest.raises(SystemExit):
    parse(["--suite", "officer_chat", "--repeats", "1"], {})
assert len(extended["cases"]) == 29 * 2 * 2  # 두 회차·두 모델, 충분한 예산
```

- [ ] `.\.venv\Scripts\python -m pytest tests\evals\test_eval_run.py -q`에서 새 검사 실패를 확인한다.
- [ ] `--suite underwriting_extended`와 `--suite officer_chat`을 각각 단독 연결한다. `--repeats`는 확장 심사만 양의 정수로 허용하며 생략 시 1이다. `EVAL_SUITE`도 같은 경로로 처리한다. 기존 판정자와 모델 설정을 재사용한다.
- [ ] JSON·Markdown에 실제 선택 데이터셋 건수, 모델별 수치와 분모, 누락·비교 불가·비용·부분 결과·가짜 실행 한계를 표시한다. 기존 `summary.json`, `report.md`, `calls.jsonl` 및 `--emit` 경로를 유지한다.
- [ ] `.\.venv\Scripts\python -m pytest tests\evals tests\docs -q` 및 `.\.venv\Scripts\ruff check src tests` 통과를 확인하고 담당 파일만 `feat: 선택 평가 CLI와 결과 보고서 연결`로 커밋한다.
