# 심사 근거와 운영 지표 신뢰성 1단계 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 잘못된 심사 수치와 분류 성공 판정을 막고 전체 접수 기준 도달률과 재현 가능한 개발 환경을 제공한다.

**Architecture:** 독립된 네 작업을 각각 회귀 검증한다. 심사 전용 단위 정보를 검사기에 전달하고 콘솔과 보고서는 기존 집계 모듈을 공유한다.

**Tech Stack:** Python 3.12, pytest, FastAPI, Jinja2, GitHub Actions, Ruff.

**Spec:** `docs\superpowers\specs\2026-12-12-review-reliability-design.md`

## Global Constraints

- 모델·정책·저장된 신청 및 과거 보고서는 변경하지 않는다. Azure 호출 없이 검증한다.
- 화면은 영어 원문과 한국어 카탈로그를 함께 제공한다. 기존 p95 목표 10분과 분류 품질 최소 표본 10건을 유지한다.
- 각 작업은 해당 파일만 커밋한다. 전체 검증은 `python -m pytest -q` 및 `ruff check src tests`로 수행한다.

## Review Focus

- 음수와 양수의 절댓값이 같아도 부호 오류는 반려한다.
- 본문에 인용하지 않은 근거만 일치하는 요약은 반려한다.
- 폴백으로 복구한 분류는 이중 실패와 다르게 표시한다.
- 분모가 0이거나 과거 기록에 값이 없으면 측정된 0%로 오인하지 않는다.
- 도달 시각이 접수보다 빠르면 지연 표본이나 기한 내 성공으로 세지 않는다.

---

### Task 1: 심사 수치 검증

**Files:** `src\agents\grounding.py`, `usd_language.py`, `underwriting.py`, `evidence.py`(같은 폴더), `tests\agents\test_usd_language.py`.

**Interfaces:** `UnderwritingContext.check_numbers(text, ids, txns=())`와 `check_grounding(draft, ctx) -> list[str]`의 외부 계약 유지. `usd_language.issues`에 심사 전용 단위별 근거를 선택 인자로 추가한다.

- [ ] `test_typed_claim_numbers`와 `test_summary_only_uses_cited_evidence`를 추가한다. `context()`와 `draft()`의 변형으로 검사한다.

```python
assert not ctx.check_numbers("DSCR is 2.0.", ["M:dscr"])
assert ctx.check_numbers("DSCR is -2.0.", ["M:dscr"])
assert ctx.check_numbers("DSCR is 200.", ["M:dscr"])
assert not ctx.check_numbers("Returns: 3%.", ["M:mkt_return_rate_90d"])
assert ctx.check_numbers("Returns: 0.03%.", ["M:mkt_return_rate_90d"])
assert any("summary" in s for s in uw.check_grounding(uncited_draft, ctx))
assert not uw.check_grounding(cited_draft, ctx)
```

- [ ] `python -m pytest tests\agents\test_usd_language.py -q`에서 부호·단위·미인용 사례 실패를 확인한다.
- [ ] `evidence.py`에서 필드명 및 정책 사유의 `field`로 근거 단위를 판별한다. `grounding.py`에서 부호와 `%`를 보존하고 비율만 퍼센트로 변환한다. 원래 값이 0인 경우, 음수, 정수 건수, 퍼센트포인트, 금액에 대한 설계의 비교 규칙을 적용한다. 다른 호출자는 기존 비교를 유지한다.
- [ ] `underwriting.py`에서 요약 근거를 주장·확인 사항·반사실의 지표와 주장 거래, `M:requested_amount_cents`, `M:requested_tenor_months`, `P:max_amount_cents`로 한정하고 분석가 지시문과 재작성 피드백을 맞춘다.
- [ ] `python -m pytest tests\agents -q` 통과를 확인한다.
- [ ] `git commit -m "fix: 심사 수치 부호·단위 및 요약 인용 검증"`으로 커밋한다.

### Task 2: 분류 품질

**Files:** `src\console\system_quality.py`, `src\console\templates\_system_agents.html`, `src\console\locales\ko\system.json`, `tests\console\test_system_quality.py`, `tests\console\test_system_page.py`.

**Interfaces:** `_classifier(apps: list[dict]) -> Quality`. `Quality`에 선택적 상세 비율 목록 `details: tuple[tuple[str, float | None], ...]`를 추가한다. 단위는 0~100이다.

- [ ] `test_classifier_recovery_and_unresolved`와 `test_classifier_missing_denominators`를 추가하고 기존 불완전한 표본의 기대치를 바로잡는다.

```python
assert (failed.total, failed.adopted, failed.rate) == (10, 0, 0)
assert recovered.rate == 100
assert empty.rate is None
assert dict(empty.details)["Fallback recovery"] is None
```

- [ ] `python -m pytest tests\console\test_system_quality.py -q`에서 이중 실패의 성공 오판을 확인한다.
- [ ] `error` 또는 판정 가능한 대상만 주 표본으로 세고 설계대로 네 상세 비율을 계산한다. 기존 폴백 사용률 및 다른 에이전트의 상세 표시는 유지한다.
- [ ] 표본 부족 시 주 판정을 유지하며 상세 라벨과 분모 없는 `—`를 두 언어로 확인한다. `python -m pytest tests\console -k 'system or i18n' -q` 통과를 확인한다.
- [ ] `git commit -m "fix: 거래 분류 실행과 해결 품질 분리"`로 커밋한다.

### Task 3: 전체 접수 대비 도달률

**Files:** `src\opsmetrics\slo.py`, `src\ops\opsreport.py`, `src\console\templates\ops.html`, `src\console\locales\ko\home.json`, `tests\opsmetrics\test_opsmetrics.py`, `tests\ops\test_opsreport.py`, `tests\console\test_ops_page.py`.

**Interfaces:** `latency(docs, target_min=10.0, min_samples=20)`에 `total`, `reached`, `within_target`, `invalid_timing` 정수 및 `reach_rate`, `within_target_rate`(0~1 또는 `None`)를 추가한다.

- [ ] `test_snapshot_reach_rates`와 `test_invalid_timing_and_boundary`를 작성한다. 20건 1분 도달과 미도달 20건, 정확히 10분 도달과 음수 지연 각 1건, 빈 입력을 각각 검사한다.

```python
assert (r["reach_rate"], r["within_target_rate"], r["p95_min"]) == (0.5, 0.5, 1)
assert (edge["invalid_timing"], edge["within_target"], edge["n"]) == (1, 1, 1)
assert latency([])["reach_rate"] is None
```

- [ ] `python -m pytest tests\opsmetrics\test_opsmetrics.py -q`에서 키 누락을 확인한다.
- [ ] 최초 도달과 지연 계산 가능 여부를 분리해 집계한다. 콘솔과 보고서에 분자·분모·비율 및 진행 중 포함 문구를 표시한다. 과거 요약은 없는 값 추정 없이 렌더링한다.
- [ ] `python -m pytest tests\opsmetrics tests\ops\test_opsreport.py tests\console\test_ops_page.py tests\console\test_i18n.py -q`에서 새 출력과 과거 요약 호환을 확인한다.
- [ ] `git commit -m "feat: 전체 신청 대비 심사역 도달률 표시"`로 커밋한다.

### Task 4: 로컬과 CI 의존성 통일

**Files:** `pyproject.toml`, `.github\workflows\tests.yml`, 기존 `tests\policy\test_app.py:106`.

**Interfaces:** `python -m pip install -e ".[dev]"`를 공통 진입점으로 쓴다.

- [ ] 기존 `test_instrumented_app_emits_no_asgi_send_receive_spans`에서 `assert instrument_fastapi(app, tracer_provider=provider) is True` 이전 계측 모듈 누락을 확인한다(리뷰에서 재현).
- [ ] `dev`에 `azure-monitor-opentelemetry==1.8.11`을 넣고 CI의 별도 설치 인자를 제거한다.
- [ ] 격리 환경에서 위 설치 명령 후 `python -m pytest tests\policy\test_app.py tests\ci -q` 통과를 확인한다.
- [ ] `git commit -m "build: 개발 환경과 CI의 계측 의존성 통일"`로 커밋한다.
