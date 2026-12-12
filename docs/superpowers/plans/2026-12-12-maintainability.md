# 모듈 분리·미사용 모델 설정 정리 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 콘솔·심사·사후 관리의 변경 범위를 줄이고, 사용하지 않는 모델 설정을 제거한다.

**Architecture:** 기존 진입점은 흐름을 조율하고, 세부 동작은 역할별 모듈로 이동한다. 세 영역의 동작 보존을 독립적으로 확인한 뒤 설정과 교차 검사를 정리한다.

**Tech Stack:** Python 3.12, FastAPI, Pydantic, Bicep, pytest, Ruff.

**Spec:** `docs\superpowers\specs\2026-12-12-maintainability-design.md`

## Global Constraints

- 1·2·3단계 동작, 기존 공개 진입점, 화면·메시지·저장 계약과 정책은 유지한다. 의도적으로 제거하는 것은 미사용 이의 회신 인자·의존성과 모델 환경 변수 두 개뿐이다.
- 동적 이름 주입, 순환 참조, 일괄 재포맷, 테스트 약화 금지. 내부 함수 패치는 실제 사용 모듈로 옮긴다. 분리 전 기존 행동 검사를 실행하고 누락된 사례만 추가한다.
- `gw-data-assembly`, `gw-grievance`와 과거 지표·가격은 유지한다. 운영 호출·배포·삭제·추가 설치 없이 `.venv`로 검증한다.

## Review Focus

- 두 콘솔 앱을 생성해도 신청 결정 대기·세션·큐가 섞이지 않고 `/applications/new`가 ID로 해석되지 않는다.
- 심사 모델의 실제 지시문·도구·스키마가 문자 단위로 유지된다.
- 상환 확정 저장 경합과 철회 뒤 재전달에서 정산만 복구한다.
- 자동 조정·추심 재시도 시 연락을 중복 발송하지 않는다.
- 단가 미확인, Decision 배포 별칭과 미사용 연결을 실제 활성 역할과 구분한다.

---

### Task 1: 콘솔 경로 분리

**Files:** `src\console\app.py`, 신규 `src\console\route_context.py`, `application_routes.py`, `loan_routes.py`, `borrower_routes.py`(모두 `src\console`), `tests\console\test_app.py`, `tests\console\test_officer_chat_route.py` 등 이동한 내부 참조가 있는 콘솔 테스트만.

**Interfaces:** 기존 `console.app.create_app(deps: ConsoleDeps) -> FastAPI`, `ConsoleDeps`, `state_tag`, `watch_url`, `retry_url` 유지. 각 경로 모듈은 `register(app: FastAPI, ctx: RouteContext) -> None`을 제공한다.

- [ ] `.\.venv\Scripts\python -m pytest tests\console -q`로 기존 동작을 고정한다. `test_second_decision_on_the_same_document_is_rejected`와 같은 입력으로 두 앱의 결정 대기와 큐가 격리되는지 확인하고 미보장 시 `test_decision_pending_is_app_local`을 추가한다. 등록 전후 `(method, path, name)`과 정적 경로 우선순위를 비교한다.
- [ ] `app.py`에 생성·공통 미들웨어·로그인·번역·운영 경로를 유지한다. 앱별 공유 도우미와 타입은 명시적 문맥으로 전달한다. 신청 목록·접수·상세·결정·채팅, 대출·재생·조정, 고객 신청·차주 동의·이의·플랜을 각각 등록한다. 원래 `Depends`, 역할 확인, 폼 검증, 상태 코드, 템플릿과 요청별 번역을 보존한다.
- [ ] 위 검사와 `.\.venv\Scripts\ruff check src\console tests\console` 통과 후 담당 경로만 `refactor: 콘솔 신청·대출·차주 경로 분리`로 커밋한다.

### Task 2: 심사 정의·검증과 실행 분리

**Files:** `src\agents\underwriting.py`, 신규 `src\agents\underwriting_specs.py`, `src\agents\underwriting_evidence.py`, `src\agents\agent_session.py`, 공용 도우미를 쓰는 `src\agents\collections.py`, `early_warning.py`, `usd_early_warning.py`. `notices.py`의 import는 Task 4가 담당한다.

**Interfaces:** `agents.underwriting`의 `assess`, `UnderwritingContext`, `check_grounding`, 초안·결과 타입, 상수, spec 함수 및 기존 사용 이름 유지. `agents.agent_session`에서 `AgentRunner`, `TargetCheckpoint`, `_Session`, `_fn`을 기존 서명으로 제공한다.

- [ ] `.\.venv\Scripts\python -m pytest tests\agents\test_underwriting.py tests\agents\test_usd_language.py tests\evals\test_label_invariance.py -q`로 기존 동작을 확인한다. 이동 전후 `analyst_spec("test")`, `reviewer_spec("test")`의 instructions·tools·output_schema를 직렬화해 동일성을 비교한다. 고정 해시를 저장소에 넣지 않는다.
- [ ] 프롬프트·도구 정의·출력 모델과 검증 문맥을 별도 모듈로 옮긴다. `underwriting.py`는 반성 루프와 결과 발행을 맡는다. 공용 실행 코드 이동 후 호출자 import를 갱신하고 기존 가져오기 계약도 보존한다. 가명처리·도구 입력과 재시도·대화 정리를 변경하지 않는다.
- [ ] `.\.venv\Scripts\python -m pytest tests\agents tests\evals tests\opsmetrics -q`와 `.\.venv\Scripts\ruff check src\agents` 통과 후 담당 파일만 `refactor: 심사 정의·근거 검증과 공용 실행 세션 분리`로 커밋한다.

### Task 3: 사후 관리 처리 분리

**Files:** `src\orchestrator\journey\monitoring.py`, 같은 위치의 신규 `payoff.py`, `repayment_week.py`, `monitoring_adjustments.py`, `monitoring_collections.py`, 필요 시 `monitoring_common.py`, `tests\orchestrator\test_monitoring_handlers.py`와 직접 참조하는 오케스트레이터 테스트.

**Interfaces:** `journey.monitoring`의 `handle_replay`, `handle_flow_update`, `handle_repayment_updated`, `handle_restructure_decision`, `start_replay`, `resume_replay`, `stop_replay`, `process_week`, `run_collections`, 토픽·예외 이름과 서명 보존. 기존 `Deps`를 그대로 전달한다.

- [ ] `.\.venv\Scripts\python -m pytest tests\orchestrator\test_monitoring_handlers.py -q`에서 재전달·경합·동시 연락 회귀를 확인한다. `test_final_week_redelivery_after_revocation_only_settles_pending_payoff`, `test_payoff_checkpoint_redelivery_only_retries_settlement`, `test_repayment_updated_runs_collections_once`의 부수 효과 단언을 유지한다.
- [ ] 완료 전이와 두 단계 정산, 주차별 상환 원장·안내, 자동 조정·플랜 결정, 연락 예약·추심 처리를 각각 옮긴다. 공유되는 연락 및 저장 도우미는 단일 구현으로 유지한다. 주차 진행·일시 정지·메시지 전달은 기존 모듈에서 조율한다. 호출 순서, 로그 식별자, ETag 재판단, 중복 방지 키를 보존한다.
- [ ] 이동한 내부 함수의 테스트 패치를 실제 사용 위치에 맞춘다. `.\.venv\Scripts\python -m pytest tests\orchestrator -q`와 `.\.venv\Scripts\ruff check src\orchestrator tests\orchestrator` 통과 후 담당 파일만 `refactor: 대출 재생에서 정산·상환·조정·추심 분리`로 커밋한다.

### Task 4: 미사용 인자 제거와 설정 정합성

**Files:** `infra\resources.bicep`, `infra\main.bicep`(현행 설명만), `src\orchestrator\journey`의 `activities.py`, `adapters.py`, `grievance.py`, `src\agents\notices.py`, `src\evals\prices.json`, `docs\agents.md`, `docs\limitations.md`. 테스트는 `tests\agents\test_notices.py`, `test_usd_language.py`, `tests\orchestrator\test_activities.py`, `tests\infra\test_app_runtime.py`, `tests\console\test_system_rules.py`와 관련 기존 설정 검사.

**Interfaces:** `write_grievance_reply(facts: Mapping[str, Any]) -> Notice`. Task 2의 `agents.agent_session`을 사용한다. `load_prices`의 단가 미확인 표기는 기존과 동일하다.

- [ ] 기존 이의 회신 테스트를 인자 없는 템플릿 호출로 갱신한다. `test_agent_settings_builds_agents_decider_and_models`와 인프라 설정 검사에 미사용 키 부재를 반영하고 오프라인 `test_active_model_configuration`을 추가한다.

```python
assert "grievance_model" not in settings
assert {"DATA_ASSEMBLY_MODEL", "GRIEVANCE_MODEL"}.isdisjoint(function_settings)
assert reply.source == "template"
assert prices["gpt-6-luna"]["input_per_1m"] is None
assert prices["gpt-6-luna"]["output_per_1m"] is None
```

- [ ] `.\.venv\Scripts\python -m pytest tests\agents\test_notices.py tests\agents\test_usd_language.py tests\orchestrator\test_activities.py tests\console\test_system_rules.py -q`에서 새 검사 실패를 확인한다.
- [ ] 모델을 부르지 않는 두 설정 및 이의 회신의 불필요한 인자·필드와 사용처를 제거한다. `notices.py`는 공용 세션을 직접 가져온다. 현재 설명만 갱신하고 게이트웨이·배포 모델과 과거 기록은 보존한다.
- [ ] 단가표에 미확인을 명시하고 기존 연결·TPM 대조를 재사용한다. 활성 역할·평가 모델의 Python 기본값과 Bicep 설정·배포 별칭·단가 키를 대조하고, 운영 역할별 TPM 합계가 기본 GlobalStandard 용량 × 1,000 이내인지 확인한다. 미사용·프로브·직접 판정자와 별도 Decision API는 이 합계에서 제외한다.
- [ ] 위 검사 및 `tests\docs`, `tests\evals`, `tests\opsmetrics`와 `.\.venv\Scripts\ruff check src tests` 통과 후 담당 경로만 `chore: 미사용 모델 설정 제거 및 배포·단가 일관성 확인`으로 커밋한다.
