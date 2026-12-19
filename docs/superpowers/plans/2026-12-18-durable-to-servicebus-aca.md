# Durable → Service Bus + Container Apps 전환 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Functions·Durable을 걷어내고, 신청 여정과 동의 수명주기를 Cosmos 상태 기계 + Service Bus 메시지 + KEDA로 0→N 확장하는 ACA 워커로 옮긴다. 분석가 코드 실행은 ACA Sandboxes로 옮길 수 있게 한다.

**Architecture:** 업무 코드(`journey/activities.py`, `consent.py`의 삭제·안내, `monitoring.py`, `src/agents/*`)는 그대로 쓴다. Durable 생성기 두 개만 순수 전이 함수(`transition(doc, event, now) -> Step`)로 바꾼다. 드라이버가 Cosmos ETag로 상태를 저장하고 outbox로 메시지를 보낸다. 하나의 워커 이미지(`python -m runtime <role>`)를 역할별 ACA 앱으로 띄우고, 1분 cron Job `job-wake`가 타이머·outbox·동의 inbox를 쓸어 담는다.

**Tech Stack:** Python 3.12, `azure-servicebus` 7.15, `azure-cosmos` 4.17, `azure-containerapps-sandbox`(프리뷰), Bicep(ACA KEDA `azure-servicebus` 스케일러 + 관리 ID), pytest.

**Spec:** `docs/superpowers/specs/2026-12-18-durable-to-servicebus-aca-design.md`

## Global Constraints

- 문서·주석·커밋 메시지는 한국어. 코드 식별자는 영어.
- Python 3.12, 실행은 `.venv\Scripts\python.exe -X utf8`, `$env:PYTHONPATH='src'`. 인프라 테스트는 `$env:RUN_INFRA_TESTS='1'`.
- 키 없는 관리 ID만 쓴다. 워커는 기존 오케스트레이터 ID(`identities.outputs.orchestrator*`)를 쓴다. 데이터 경로는 VNet + Private Endpoint.
- 실제 Azure를 바꾸거나 비용이 드는 단계(T14 이후 전부)는 **실행 직전에 사용자 승인**을 받는다. 병합은 merge commit 방식, 사용자 승인 뒤.
- 상태 값은 기존 `journey.models.Status`만 쓴다. 문서 스키마의 기존 필드는 바꾸지 않고, 새 필드는 `applications.run`, `consents.lifecycle`만 더한다.
- 재시도 값(스펙 그대로): `ASSESS_ATTEMPTS = 2`, `ASSESS_MAX_ATTEMPTS = 3`, `ASSESS_BACKOFF_S = 60`(일시 장애 k번째 뒤 `60·2^(k-1)`초), 짧은 활동 재시도 5초 간격 3회.
- 동작 버전은 `journey_version = 3` 하나만 남긴다(예외 승인 금액 ≤ 신청 금액).
- `MessageId` 형식(모든 생산자 공통, 중복 감지 창 1시간):
  - 시작 `start:<application_id>`
  - 단계 명령 `<application_id>:<step>:<attempt>`
  - 단계 완료 `<application_id>:<step>:<attempt>:done`
  - 타이머 `<application_id>:timer:<wake_at ISO>`
  - 철회 `<application_id>:withdrawn:<consent_id>`
  - 심사역 결정 `decision:<uuid4>`
  - 동의 명령 `consent-cmd:<inbox id>`
  - 번역 `pt:<source>:<id>:<_etag>`
- 큐(모두 최대 전달 10회, 잠금 5분, 만료 시 DLQ): `journey`(세션), `agent-assemble`, `agent-assess`, `consent`(세션), `grievances`, `grievance-decisions`, `monitoring-replay`, `restructure-decisions`, `pretranslate`. 기존 토픽·구독은 그대로.
- 실행 중 표시가 낡았다고 보는 시간 `STALE_RUNNING = 30분`(잠금 자동 갱신 상한과 같다). `job-wake` 주기 1분. 동의 inbox는 SB가 켜져 있으면 2분 넘게 처리되지 않은 명령만, 꺼져 있으면 모두 `job-wake`가 처리한다.
- Sandbox 전환 기준(스펙 5.8): 경로마다 2회 평가. 검토 통과율 평균 하락 ≤ 5%p, 안전성 지표 악화 0건, 분석 단계 p95 증가 ≤ 20%.
- 측정만 주장한다. SLO1 p95 ≤ 10분, SLO2 ≥ 99%.

## Review Focus

1. **심사역 결정이 대기 상태 전에 도착함**(평가 중 콘솔 중복 제출 등): Durable은 이벤트를 쌓아 두었다. 새 구조는 `decision_attempts`에 `error="not_awaiting"`으로 남기고 버리며, 상태를 바꾸지 않는다. → T3 테스트 `test_decision_before_awaiting_is_recorded_and_ignored`.
2. **늦게 도착한 타이머·단계 완료**(이미 결정됐거나 다음 시도로 넘어간 신청): 토큰이 맞지 않으면 문서를 바꾸지 않고 명령도 내지 않는다. → T2 `test_stale_step_done_is_ignored`, T3 `test_stale_timer_after_decision_is_ignored`.
3. **같은 메시지 재전달**(잠금 만료, 복제본 축소): LLM 단계는 결과가 있으면 다시 실행하지 않는다. 실행 중 표시가 30분 안이면 미룬다. → T5 `test_redelivered_assess_with_result_does_not_rerun`, `test_fresh_running_marker_defers`.
4. **pause 직전 남은 메시지**: 비워지지 않으면 pause를 거부하고 `SERVICEBUS_ENABLED`를 되돌린다. → T12 `test_pause_refuses_when_queues_do_not_drain`.
5. **더 늦은 `delete_at`의 목적 종료 명령**: 더 이른 값이 이긴다. pause 중 inbox 경로도 같다. → T6 `test_earlier_purpose_end_wins`, T7 `test_wake_applies_inbox_purpose_end_when_bus_off`.

---

## 파일 구조

| 경로 | 책임 |
|------|------|
| `src/runtime/bus.py` (신규) | `Envelope`, `BusSender` 프로토콜, `ServiceBusSender`, `is_bus_enabled(env)` |
| `src/runtime/worker.py` (신규) | 큐·구독 수신 루프(세션, 잠금 자동 갱신, SIGTERM 정리) |
| `src/runtime/__main__.py` (신규) | `python -m runtime <role>` 역할 배선 |
| `src/runtime/Dockerfile`, `requirements-runtime.txt` (신규) | 워커 이미지 |
| `src/orchestrator/journey/graph.py` (신규) | 신청 여정 전이 함수와 전이 표 |
| `src/orchestrator/journey/driver.py` (신규) | 신청 드라이버: ETag 저장, outbox, 짧은 활동 인라인 실행 |
| `src/orchestrator/journey/agent_steps.py` (신규) | `assemble_data`·`assess_credit` 워커(실행 중 표시, 결과 저장) |
| `src/orchestrator/journey/consent_graph.py` (신규) | 동의 수명주기 전이 함수와 드라이버 |
| `src/orchestrator/journey/wake.py` (신규) | `job-wake` 한 회차 |
| `src/orchestrator/journey/publishing.py` (신규) | 번역 요청을 쓰기 시점에 보내는 저장소 래퍼 |
| `src/shared/consent_inbox.py` (신규) | 동의 명령 inbox 문서 형식(콘솔·워커 공용) |
| `src/agents/sandbox.py` (신규) | Sandbox 코드 실행기와 `run_python` 도구 |
| `src/orchestrator/journey/{activities,consent,entry,adapters}.py` | 큐 송신을 버스로, 수명주기 예약을 문서 필드로 |
| `src/console/{adapters,route_context,application_routes,borrower_routes,loan_routes}.py` | 버스 송신, pause 503, 동의 inbox |
| `src/opsjob/azure.py`, `src/ops/{smoke_checks,lifecycle,deploy}.py`, `src/ops/cutover.py`(신규) | 생산자 전환, pause 비우기, 배포, 컷오버 |
| `infra/modules/{servicebus,cosmos}.bicep`, `worker-app.bicep`·`wake-job.bicep`·`sandbox-group.bicep`(신규), `infra/resources.bicep` | 큐, 워커 앱, Job, Sandbox Group, 역할 |
| T17에서 삭제 | `src/orchestrator/function_app.py`, `host.json`, `journey/orchestration.py`의 생성기, `consent.py`의 `consent_lifecycle`·`handle_*`, `entry.py`, `infra/modules/functions.bicep`, Storage 큐 |

---

### Task 1: 버스 추상화

**Files:**
- Create: `src/runtime/__init__.py`, `src/runtime/bus.py`
- Create: `tests/runtime/__init__.py`, `tests/runtime/fakes.py`, `tests/runtime/test_bus.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Envelope: queue: str; body: dict[str, Any]; message_id: str; session_id: str | None = None; not_before: datetime | None = None`, plus `to_dict() -> dict` and `Envelope.from_dict(d) -> Envelope` (outbox 저장용, `not_before`는 ISO 문자열)
  - `class BusSender(Protocol): def send(self, envelope: Envelope) -> None`
  - `class ServiceBusSender(BusSender)`: `__init__(self, fqdn: str, credential: Any)`
  - `def is_bus_enabled(env: Mapping[str, str]) -> bool`
  - `tests/runtime/fakes.py`: `class FakeBus(BusSender)`. It has `sent: list[Envelope]` and `fail_next: int`. When `fail_next > 0`, `send` raises `RuntimeError` and decrements the counter. It applies the same duplicate-detection rule: an envelope whose `message_id` was already sent is ignored.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_bus.py`
  - `test_envelope_round_trips_through_outbox_dict`: `Envelope.from_dict(e.to_dict()) == e`, `not_before` 포함.
  - `test_service_bus_sender_sets_ids_and_schedule`: SDK 송신자를 가짜로 바꿔 `message_id`, `session_id`, `scheduled_enqueue_time_utc`, `content_type="application/json"`, 본문 `json.dumps(..., ensure_ascii=False)`를 확인.
  - `test_is_bus_enabled`: `{"SERVICEBUS_ENABLED": "true", "SERVICEBUS_FQDN": "x"}`이면 True. 하나라도 비거나 `"false"`면 False.
- [ ] **Step 2:** `pytest tests\runtime\test_bus.py -q` → FAIL(모듈 없음).
- [ ] **Step 3:** 구현. `ServiceBusSender`는 큐별 sender를 캐시하고, `not_before`가 있으면 `scheduled_enqueue_time_utc`를 쓴다.
- [ ] **Step 4:** 같은 명령 → PASS.
- [ ] **Step 5:** 커밋 `feat(runtime): Service Bus 송신 추상화`.

### Task 2: 신청 상태 기계 — 접수부터 평가까지

**Files:**
- Create: `src/orchestrator/journey/graph.py`
- Create: `tests/orchestrator/test_graph_pipeline.py`

**Interfaces:**
- Consumes: `Envelope` (T1); `_new_document`, `_metered`, `_tags`, `_tagged`, `_principal` and the constants from `journey.orchestration`, imported as-is. They move into `graph.py` in T17.
- Produces:
  - `@dataclass(frozen=True) class Event`, with fields:
    - `kind: Literal["start", "step_done", "step_failed", "timer", "officer_decision", "withdrawn"]`
    - `token: str | None = None`
    - `payload: Any = None`
  - `@dataclass(frozen=True) class Command`, with fields:
    - `mode: Literal["inline", "send"]`
    - `step: str`
    - `payload: dict`
    - `token: str`
    - `envelope: Envelope | None = None`
  - `@dataclass class Step: doc: dict; commands: list[Command]`
  - `def transition(doc: dict | None, event: Event, now: datetime) -> Step` — pure. It performs no I/O and does not read the clock.
  - `INLINE_STEPS = ("request_consent", "underwrite", "evaluate_policy", "register_monitoring", "end_consent_purpose")`
  - `REMOTE_STEPS = {"assemble_data": "agent-assemble", "assess_credit": "agent-assess"}`
  - `doc["run"]` 스키마, 정확히 이 키들:
    - `phase`: `"consent" | "assemble" | "underwrite" | "policy" | "assess" | "officer" | "monitoring" | "end_purpose" | "done"`
    - `token`: str, `"<step>:<attempt>"`
    - `attempt`, `transient`: int
    - `wake_at`: ISO str | None
    - `wake_kind`: `"assess_backoff" | "sla" | "close"` | None
    - `running`: `{"token", "started_at"}` | None
    - `result`: `{"token", "value"}` | None
    - `outbox`: list[dict]
    - `end_purpose`: str | None

- [ ] **Step 1: 실패하는 테스트 작성** (표 기반, `now`를 직접 넣는다)
  - `test_start_creates_received_doc_and_inline_consent`: `transition(None, Event("start", payload=<UsdStartRequest json>), START)` → `status == "received"`, `commands == [Command("inline","request_consent",…,token="request_consent:1")]`.
  - `test_consent_done_sends_assemble_to_agent_queue`: `step_done(token="request_consent:1", payload={consent_id,scopes,expires_at,token,…})` → `status == "consent_granted"`, 문서 `consent`에 토큰 없음, 명령 1개 `mode="send"`, `envelope.queue == "agent-assemble"`, `message_id == "<id>:assemble_data:1"`.
  - `test_incomplete_assembly_skips_to_officer_with_flag`: `status`가 `data_incomplete`를 거쳐 `awaiting_officer`가 되고 `"data_incomplete" in flags`.
  - `test_policy_failure_flags_unavailable_and_waits_officer` (기존 fail-closed 동작).
  - `test_assess_content_failure_retries_once_then_fails`: 내용 실패 2회 → `status == "failed"`, `error.stage == "assess_credit"`, `end_consent_purpose` 인라인 명령(`purpose="failed"`).
  - `test_assess_transient_waits_60_then_120_seconds`: 일시 장애 결과 → `run.wake_kind == "assess_backoff"`, `wake_at == now+60s`, 명령 `send` with `not_before == now+60s`. Two transients → +120s. On the third attempt the limit is 3.
  - `test_stale_step_done_is_ignored`: `token`이 `run.token`과 다르면 `Step.doc == doc`(변경 없음), `commands == []`.
  - `test_step_failed_inline_fails_journey_with_stage`: `Event("step_failed", token="underwrite:1", payload="boom")` → `failed`, `error.stage == "underwrite"`.
  - **포팅 규칙:** `tests/orchestrator/test_journey.py`, `test_journey_steps.py`, `test_usd_cutover.py`의 `run_journey`/`drive` 테스트 가운데 평가까지의 단계를 검증하는 것은 **같은 함수 이름**으로 이 파일에 옮긴다. 기대 상태·플래그·`steps[]` 기록은 그대로 둔다.
- [ ] **Step 2:** `pytest tests\orchestrator\test_graph_pipeline.py -q` → FAIL.
- [ ] **Step 3:** `graph.py` 구현.
  - 전이 표는 `TRANSITIONS: dict[str, Callable]`로 `phase`별 처리기를 둔다.
  - `_advance` 의미(상태·`updated_at`·`timeline` 추가)는 `orchestration.py`와 같다.
  - `steps[]` 기록은 `_metered`·`failed_record`를 그대로 쓴다. `started`는 `run.running.started_at`이고, 드라이버가 채운다.
- [ ] **Step 4:** PASS, 기존 `tests\orchestrator` 전체도 PASS(아직 생성기는 남아 있음).
- [ ] **Step 5:** 커밋 `feat(journey): 신청 여정 전이 함수(접수~평가)`.

### Task 3: 신청 상태 기계 — 심사역 대기·SLA·철회·종료

**Files:**
- Modify: `src/orchestrator/journey/graph.py`
- Create: `tests/orchestrator/test_graph_officer.py`

**Interfaces:**
- Consumes: T2의 `transition`, `Event`, `Step`, `run` 스키마. `validate_officer_decision`, `_FINAL`.
- Produces: `phase == "officer"` 처리, `phase in ("monitoring", "end_purpose", "done")` 처리.

- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_awaiting_sets_sla_and_wake`: 평가 완료 → `status == "awaiting_officer"`, `sla == {"hours", "close_hours", "deadline", "escalated": False}`, `run.wake_kind == "sla"`, `run.wake_at == deadline`.
  - `test_sla_timer_escalates_then_close_timer_closes`: `Event("timer", token=<wake_at>)` → `escalated`, `wake_at == close_at`. 다시 timer → `closed_no_decision` + `end_consent_purpose(purpose="closed_no_decision")`.
  - `test_valid_decision_approves_and_registers_monitoring` / `test_decline_ends_purpose_declined`.
  - `test_invalid_decision_is_recorded_and_keeps_waiting`: `decision_attempts`에 오류, 상태 그대로, 명령 없음.
  - `test_decision_before_awaiting_is_recorded_and_ignored`: `phase == "assess"`에서 결정 → `decision_attempts[-1].error == "not_awaiting"`, 상태·`run` 그대로.
  - `test_withdrawal_of_application_consent_ends_withdrawn` / `test_withdrawal_of_other_consent_keeps_waiting`.
  - `test_stale_timer_after_decision_is_ignored`: `phase == "done"`에서 timer → 변화 없음.
  - `test_monitoring_failure_keeps_approval_and_flags`: `step_failed(register_monitoring)` → 상태 유지, `"monitoring_unavailable" in flags`, `phase == "done"`.
  - `test_amount_above_request_is_rejected` (버전 3 상한).
  - **포팅 규칙:** T2에서 옮기지 않은 `test_journey.py`·`test_journey_steps.py` 테스트를 같은 이름으로 모두 옮긴다.
- [ ] **Step 2:** FAIL 확인.
- [ ] **Step 3:** 구현. `timer` 이벤트의 `token`은 `run.wake_at`과 같아야 한다. 결정·철회 이벤트는 `phase == "officer"`에서만 상태를 바꾼다(철회는 다른 phase에서도 `withdrawal`만 남기지 않고 무시 — 기존과 같다).
- [ ] **Step 4:** PASS. 포팅 확인:
  ```powershell
  $old = Select-String tests\orchestrator\test_journey.py,tests\orchestrator\test_journey_steps.py,tests\orchestrator\test_usd_cutover.py -Pattern '^def (test_\w+)' | % { $_.Matches[0].Groups[1].Value }
  $new = Select-String tests\orchestrator\test_graph_*.py -Pattern '^def (test_\w+)' | % { $_.Matches[0].Groups[1].Value }
  $old | ? { $_ -notin $new }
  ```
  Expected: 출력 없음(Durable 재생 호환 전용 테스트는 예외로, 이름과 이유를 커밋 메시지에 적는다).
- [ ] **Step 5:** 커밋 `feat(journey): 심사역 대기·SLA·철회 전이`.

### Task 4: 신청 드라이버

**Files:**
- Create: `src/orchestrator/journey/driver.py`
- Create: `tests/orchestrator/test_driver.py`

**Interfaces:**
- Consumes:
  - from T2/T3: `transition`, `Command`, `INLINE_STEPS`
  - from T1: `BusSender`, `Envelope`
  - `ACTIVITIES` and `run_metered`
  - `DocumentStore.read/replace/create_if_absent`
- Produces:
  - `class JourneyDriver`: `__init__(self, deps: Deps, bus: BusSender, clock: Callable[[], datetime], sleep: Callable[[float], None] = time.sleep)`
  - `def handle(self, application_id: str, event: Event) -> None`
    - read (with ETag) → `transition` → save `run.outbox` and the document with If-Match → send the outbox → clear the outbox (ETag again) → run inline commands in a loop
    - On ETag conflict it re-reads and reapplies `transition`, up to 5 times. After that it raises `Conflict` and the message is redelivered.
  - `def flush_outbox(self, application_id: str) -> int` (T7에서 씀)
  - `def event_from_message(body: dict) -> tuple[str, Event]` (메시지 본문 → 이벤트)

- [ ] **Step 1: 실패하는 테스트 작성** (메모리 저장소 + `FakeBus`, 활동은 스텁)
  - `test_start_runs_inline_consent_and_sends_assemble`: `start` 처리 뒤 `bus.sent[-1].message_id == "<id>:assemble_data:1"`, 저장 문서 `status == "consent_granted"`, `run.outbox == []`.
  - `test_outbox_survives_send_failure`: `bus.fail_next = 1` → 예외, 저장 문서 `run.outbox`에 봉투 1개 남음. `flush_outbox` 뒤 전송·비움.
  - `test_inline_activity_retries_three_times_5s`: 2회 실패 뒤 성공, `sleep` 호출 `[5, 5]`.
  - `test_inline_activity_exhausted_becomes_step_failed`.
  - `test_underwrite_with_recorded_result_is_not_rerun`: `run.result.token == run.token`이면 활동 스텁을 부르지 않는다.
  - `test_etag_conflict_reapplies_transition`.
  - `test_start_for_existing_application_is_ignored` (기존 `should_start` 의미: `failed`가 아닌 문서가 있으면 무시, `failed`면 새로 시작).
  - `test_decision_message_maps_to_event`: 콘솔 `OfficerMessage` 본문 → `Event("officer_decision", payload=decision)`.
- [ ] **Step 2:** FAIL 확인.
- [ ] **Step 3:** 구현. 인라인 실행 전 `run.running`을 저장하고, 실행 뒤 `run.result`를 저장한 다음 `step_done`을 적용한다(underwrite 재실행 방지, 스펙 5.1).
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** 커밋 `feat(journey): ETag·outbox 신청 드라이버`.

### Task 5: 에이전트 단계 워커

**Files:**
- Create: `src/orchestrator/journey/agent_steps.py`
- Create: `tests/orchestrator/test_agent_steps.py`

**Interfaces:**
- Consumes: T4 `JourneyDriver`, `Envelope`, `ACTIVITIES["assemble_data"|"assess_credit"]` via `run_metered`.
- Produces:
  - `class Deferred(Exception)`: the receive loop responds by moving the message to deferral or abandoning it (T9).
  - `def run_agent_step(deps: Deps, bus: BusSender, body: dict, clock: Callable[[], datetime]) -> None`. `body` is `{"application_id", "step", "token", "payload"}`. The flow:
    1. read the document;
    2. if `run.token != token`, return (stale);
    3. if `run.result.token == token`, only send `step_done` again;
    4. if `run.running` is less than 30 minutes old, raise `Deferred`;
    5. otherwise record `running`, run the step, store `result`, and send `step_done`.

    An activity exception sends `step_failed` with `payload = type(e).__name__ + str(e)[:300]`.

- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_assess_runs_once_and_sends_done`: 활동 1회, `bus.sent[-1].message_id == "<id>:assess_credit:1:done"`, `session_id == "<id>"`, `queue == "journey"`.
  - `test_redelivered_assess_with_result_does_not_rerun`.
  - `test_fresh_running_marker_defers` (시작 29분 전 → `Deferred`).
  - `test_stale_running_marker_reruns` (31분 전 → 실행).
  - `test_stale_token_is_dropped` (다음 시도로 넘어간 신청).
  - `test_activity_exception_sends_step_failed`.
- [ ] **Step 2:** FAIL. **Step 3:** 구현. **Step 4:** PASS.
- [ ] **Step 5:** 커밋 `feat(journey): 에이전트 단계 워커와 중복 실행 방지`.

### Task 6: 동의 수명주기 상태 기계와 inbox

**Files:**
- Create: `src/orchestrator/journey/consent_graph.py`, `src/shared/consent_inbox.py`
- Modify: `src/orchestrator/journey/activities.py`, `src/orchestrator/journey/consent.py`
- Create: `tests/orchestrator/test_consent_graph.py`

**Interfaces:**
- Consumes: `delete_consent_data`, `send_consent_notice`, `renewal_at`, `_END`, `UsdConsentCommand`, `Envelope`, `BusSender`.
- Produces:
  - `consents.lifecycle` 스키마:
    - `state`: `"waiting" | "deleting" | "deleted" | "deletion_failed"`
    - `expires_at`, `renewal_at`, `wake_at`: ISO
    - `reminded`, `purposed`: bool
    - `purpose_by`, `delete_at`
    - `ended`: `{"action", "by"}` | None
  - `def consent_transition(consent: dict, event: ConsentEvent, now: datetime) -> ConsentStep` — `ConsentEvent(kind: Literal["timer","command"], action: str|None = None, payload: dict|None = None)`, `ConsentStep(consent: dict, commands: list[Command])` (`Command`은 T2 것, `inline` 단계 이름은 `send_consent_notice`·`delete_consent_data`, `send`는 신청 철회 봉투).
  - `class ConsentDriver`: `__init__(deps, bus: BusSender | None, clock)`; `handle(consent_id: str, event: ConsentEvent) -> str` 반환은 기존 결과 어휘 `raised|started|retried|unknown|ignored|invalid`를 유지. `bus is None`이면 신청 철회 봉투는 신청 문서 `run.outbox`에만 넣는다(스펙 5.5b).
  - `shared/consent_inbox.py`:
    - `INBOX_CONTAINER = "consent_commands"`
    - `def inbox_doc(cmd: dict, now: datetime) -> dict`, returning `{"id": uuid4, "consent_id", "command": cmd, "received_at", "processed_at": None}`
    - `def envelope_for(doc: dict) -> dict`, returning the `consent` queue message: `message_id = "consent-cmd:<id>"`, `session_id = consent_id`.
  - `activities.schedule_lifecycle(deps, doc)`: drops the queue send and writes `doc["lifecycle"]` in the same upsert. The `queue_disabled` and `void` branches are removed.
  - `activities.send_purpose_end` / `retry_purpose_end`: change to write an inbox doc and send to the bus. The `checkpoint` semantics stay.

- [ ] **Step 1: 실패하는 테스트 작성**
  - **포팅 규칙:** `test_consent_lifecycle.py`에서 `run_lifecycle`/`run_orchestrator`/가짜 Durable 클라이언트를 쓰는 테스트(`test_lifecycle_*`, `test_revoke_during_*`, `test_remind_now_*`, `test_initial_*`, `test_already_expired_*`, `test_renewal_notice_failure_*`, `test_deletion_failure_skips_*`, `test_purpose_end_*`, `test_earlier_purpose_end_wins`, `test_past_delete_at_*`, `test_command_*`, `test_cutover_revoke_and_prove_usd_consent`, `test_lifecycle_and_command_dispatch_only_for_matching_stored_contract`)를 같은 이름으로 옮긴다. 삭제·증명·sweep 테스트는 그대로 둔다.
  - 새 테스트:
    - `test_schedule_lifecycle_sets_wake_at_renewal_without_queue`: `lifecycle.wake_at == renewal_at(expires)`, `deps.queue` 미사용.
    - `test_revoke_command_sends_withdrawal_to_journey_session`: 봉투 `queue == "journey"`, `message_id == "<app>:withdrawn:<consent>"`.
    - `test_revoke_without_bus_puts_withdrawal_in_application_outbox`.
- [ ] **Step 2:** FAIL. **Step 3:** 구현(삭제 실패로 끝난 동의에 명령이 오면 같은 사유로 다시 `deleting` — 기존 `retried`). **Step 4:** `pytest tests\orchestrator -q` PASS.
- [ ] **Step 5:** 커밋 `feat(consent): 수명주기 상태 기계와 명령 inbox`.

### Task 7: `job-wake` 한 회차

**Files:**
- Create: `src/orchestrator/journey/wake.py`
- Modify: `src/orchestrator/journey/adapters.py` (`CosmosStore`에 질의 3개 추가)
- Create: `tests/orchestrator/test_wake.py`

**Interfaces:**
- Consumes: `JourneyDriver.flush_outbox`, `ConsentDriver`, `sweep_raw_repairs`, `envelope_for`, `Envelope`.
- Produces:
  - `def run_wake(deps: Deps, bus: BusSender | None, clock: Callable[[], datetime]) -> dict[str, int]`. It returns `{"journey_timers", "outbox", "consent_timers", "inbox", "repairs"}`. Each item is processed separately: one failure is logged by type only, and the rest continue.
  - `DocumentStore` 추가: `due_journeys(now_iso: str) -> list[str]`, `pending_outboxes(before_iso: str) -> list[tuple[str, str]]`(container, id), `due_consents(now_iso: str) -> list[str]`, `pending_inbox(before_iso: str | None) -> list[dict]`.
  - 동작:
    - `bus`가 있으면 만기 신청마다 `Envelope("journey", {"kind": "timer", "token": wake_at}, "<id>:timer:<wake_at>", session_id=id)`를 보내고, 1분 넘은 outbox를 다시 보낸다.
    - 동의 타이머는 `bus` 유무와 관계없이 `ConsentDriver`로 직접 처리한다.
    - inbox는 `bus`가 있으면 2분 넘은 것만, 없으면 전부 처리한다.
    - `sweep_raw_repairs`는 항상 실행한다.

- [ ] **Step 1: 실패하는 테스트 작성**
  - `test_wake_sends_due_journey_timer_once` (`FakeBus` 중복 감지로 두 회차 연속 실행해도 1건).
  - `test_wake_skips_journey_timers_when_bus_off`.
  - `test_wake_deletes_expired_consent_when_bus_off` (삭제 증명 생성 확인).
  - `test_wake_applies_inbox_purpose_end_when_bus_off` (더 이른 `delete_at`이 이긴다, 처리 뒤 `processed_at` 채움).
  - `test_wake_leaves_fresh_inbox_to_worker_when_bus_on`.
  - `test_wake_resends_stale_outbox`.
  - `test_wake_isolates_item_failure`.
- [ ] **Step 2:** FAIL. **Step 3:** 구현. **Step 4:** PASS.
- [ ] **Step 5:** 커밋 `feat(wake): 타이머·outbox·동의 inbox 쓸기 Job`.

### Task 8: 번역 요청 쓰기 시 발행

**Files:**
- Create: `src/orchestrator/journey/publishing.py`
- Create: `tests/orchestrator/test_publishing.py`

**Interfaces:**
- Consumes: `DocumentStore`, `BusSender`, `agents.pretranslate.SOURCES`, `journey.pretranslate.handle_changes`.
- Produces:
  - `class PublishingStore(DocumentStore)`: `__init__(inner: DocumentStore, bus: BusSender)`.
    - After `upsert`, `replace` (on success), `create_if_absent` and `replace_batch` (on success) for a container in `SOURCES`, it sends `Envelope("pretranslate", {"source", "id", "pk"}, "pt:<source>:<id>:<_etag>")`. It reads the document again to get the `_etag`.
    - If the send fails it only logs the type and does not fail the write.
    - Delivery is still guaranteed (spec 5.7, "같은 outbox 규칙"): `run_wake` (T7) re-sends the same envelope for `SOURCES` documents whose `_ts` falls in the window "now −10 min to now −2 min". Because the message id includes the `_etag`, duplicates are removed. This sweep replaces a per-document outbox (plan-level judgment); the 4 source containers do not get an `outbox` field.
  - `CosmosStore.recent_changes(container: str, since_ts: int, until_ts: int) -> list[dict]` (`id`, partition key, `_etag` only). Add `"pretranslate"` to the `run_wake` return keys.
  - `def handle_pretranslate(deps: Deps, body: dict) -> dict[str, int]` — 문서를 읽어 `handle_changes(deps, source, [doc])`.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_upsert_on_source_publishes_once`, `test_non_source_container_does_not_publish`, `test_failed_replace_does_not_publish`, `test_publish_failure_does_not_fail_write`, `test_wake_resends_recent_source_changes_with_same_message_id`(T7 `run_wake`에 연결), `test_handle_pretranslate_reads_and_translates`, `test_missing_doc_is_skipped`.
- [ ] **Step 2:** FAIL. **Step 3:** 구현. **Step 4:** PASS.
- [ ] **Step 5:** 커밋 `feat(pretranslate): 변경 피드 대신 쓰기 시 번역 요청`.

### Task 9: 워커 런타임과 이미지

**Files:**
- Create: `src/runtime/worker.py`, `src/runtime/__main__.py`, `src/runtime/Dockerfile`, `requirements-runtime.txt`
- Modify: `src/orchestrator/journey/adapters.py`. `build_deps` gets a bus-based queue and the `PublishingStore` wrapper.
- Create: `tests/runtime/test_worker.py`, `tests/runtime/test_main.py`

**Interfaces:**
- Consumes: T1–T8 모두, 기존 `handle_grievance`, `handle_grievance_decision`, `handle_replay`, `handle_restructure_decision`, `handle_flow_update`, `handle_repayment_updated`.
- Produces:
  - `ROLES: dict[str, list[Source]]` with `Source(entity: str, subscription: str | None, sessions: bool, handler: Callable[[Deps, BusSender, dict, ReceivedMessage], None], concurrency: int)`. The roles:
    - `journey` → `journey`(sessions, concurrency 8)
    - `agent-assemble` → `agent-assemble`(2)
    - `agent-assess` → `agent-assess`(2)
    - `consent` → `consent`(sessions, 4)
    - `monitoring` → the 4 existing queues, `pretranslate`, `flow.updated/early-warning` (sessions) and `repayment.updated/collections` (sessions), concurrency 2 each.
      - `monitoring-replay` uses the SB `message_id` as its `command_id`.
    - `wake` → `run_wake` once, then exit.
  - `def serve(role: str, env: Mapping[str, str] = os.environ, stop: threading.Event | None = None) -> None`
    - **Success:** complete the message.
    - **`Deferred`:** abandon it. The redelivery count goes up, so set `max_delivery_count` with deferrals in mind. This is my call: deferral happens at most once per 30 minutes, and lock expiry is 5 minutes, so it fits within 10 deliveries.
    - **`ValidationError`:** dead-letter with reason `invalid_body`.
    - **Other exceptions:** abandon.
  - Lock auto-renewal: `AutoLockRenewer(max_lock_renewal_duration=1800)`. On SIGTERM it stops receiving new messages and waits up to 240 seconds for in-flight work to finish.
  - `build_deps` changes:
    - `queue` → `BusQueueSender(bus)`, which keeps `QueueSender.send(queue, message)` and uses a `message_id` generated from `message.get("message_id")` or a uuid4.
    - `store` → `PublishingStore`.
    - When SB is off, `events=None`, `queue=None` and `bus=None`.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_success_completes`, `test_deferred_abandons`, `test_validation_error_dead_letters`, `test_unexpected_error_abandons`, `test_sigterm_drains_in_flight`, `test_replay_uses_message_id_as_command_id`, `test_wake_role_runs_once_and_exits`, `test_every_function_app_trigger_has_a_role` (`function_app.py`의 큐·토픽 이름 집합 ⊆ 역할 소스 집합 ∪ {`applications-start`,`officer-decisions`,`consent-lifecycle`,`consent-commands`} → `journey`·`consent`로 대체됨을 명시).
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** 구현.
  - The Dockerfile follows `src/evals/Dockerfile`: the same Azure Linux Python 3.12 base, a non-root `65532` user, and `COPY src/shared src/agents src/policy src/orchestrator/journey src/runtime`. Set `PYTHONPATH` to `/app:/app/orchestrator`.
  - Entrypoint: `CMD ["/opt/venv/bin/python","-m","runtime"]`, with the role passed in `args`.
  - `requirements-runtime.txt` takes `src/orchestrator/requirements.txt`, minus `azure-functions*` and `azure-storage-queue`.
- [ ] **Step 4:** PASS. 이미지 로컬 빌드 확인은 하지 않는다(ACR Build가 T14에서 확인).
- [ ] **Step 5:** 커밋 `feat(runtime): 역할별 Service Bus 워커와 이미지`.

### Task 10: 분석가 Sandbox 코드 실행

**Files:**
- Create: `src/agents/sandbox.py`, `tests/agents/test_sandbox.py`
- Modify: `src/agents/underwriting_specs.py`, `src/agents/runtime.py`, `src/orchestrator/journey/consent.py` (`_delete_container` dispatch), `src/orchestrator/journey/adapters.py` (`agent_settings`), `requirements-runtime.txt`

**Interfaces:**
- Consumes: `AgentSpec`, `FoundryAgents.run(..., register=...)`, `ToolHandler`.
- Produces:
  - `ANALYST_CODE_RUNTIME` 환경 변수 `foundry`(기본) | `sandbox`.
  - `class SandboxRunner`:
    - `__init__(self, client_factory: Callable[[], Any], tier: str = "S", timeout_s: int = 120)`
    - `open(self) -> str`: creates a sandbox and returns `"sandbox:<id>"`.
    - `run_python(self, target: str, code: str) -> dict`: returns `{"stdout": str[:20000], "stderr": str[:4000], "exit_code": int}`.
    - `delete(self, target: str) -> bool`
    - `exists(self, target: str) -> bool | None`
  - `def analyst_tools(runtime: str) -> tuple[dict, ...]`. With `sandbox`, it swaps `code_interpreter` for the function tool `run_python` (parameter `code: string`).
  - `FoundryAgents.run`: when the spec uses `run_python`, `sandbox.open()` replaces container creation. It adds `"sandbox:<id>"` to `containers`, so `register` records it exactly like a container.
  - In `consent._delete_container`, targets starting with `sandbox:` go to `SandboxRunner.delete/exists`. The `_item(kind, target, ...)` shape is unchanged; only the kind value is new (`"sandbox"`).

- [ ] **Step 1: 실패하는 테스트 작성** — `test_foundry_runtime_keeps_code_interpreter`, `test_sandbox_runtime_swaps_tool_and_registers_target`, `test_run_python_truncates_output_and_returns_exit_code`, `test_sandbox_target_deleted_on_consent_deletion_with_same_item_shape`, `test_sandbox_open_failure_is_agent_error_with_no_leftover`.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3: SDK 확인 후 구현.**
  - Run `pip install azure-containerapps-sandbox` on Python 3.12. The quickstart asks for 3.13 or later.
  - If the install fails, call the same API with `httpx` instead. The endpoint is `endpoint_for_region("koreacentral")`, and you need the exec and delete paths for sandboxes.
  - The SDK surface to use is:
    - `SandboxGroupClient(endpoint_for_region(region), credential, subscription_id=, resource_group=, sandbox_group=)`
    - `begin_create_sandbox(disk=<image>).result()`
    - `sandbox.exec(cmd).stdout`
    - `sandbox.delete()`
  - Pass the code with `python3 - <<'EOF'` or write it to a file before running it. Do not interpolate it directly into the command string.
- [ ] **Step 4:** `pytest tests\agents tests\orchestrator -q` PASS.
- [ ] **Step 5:** 커밋 `feat(agents): 분석가 run_python Sandbox 경로(플래그)`.

### Task 11: 생산자 전환(콘솔·opsjob·스모크)

**Files:**
- Modify: `src/console/adapters.py`, `src/console/route_context.py`, `src/console/application_routes.py`, `src/console/borrower_routes.py`, `src/console/loan_routes.py`, `src/opsjob/azure.py`, `src/opsjob/__main__.py`, `src/ops/smoke_checks.py`, `src/console/Dockerfile`(필요 시 `src/runtime/bus.py` 복사)
- Test: `tests/console/…`(기존 파일에 추가), `tests/opsjob/…`, `tests/ops/test_smoke_checks.py`

**Interfaces:**
- Consumes: `Envelope`, `ServiceBusSender`, `is_bus_enabled`, `inbox_doc`, `envelope_for`.
- Produces:
  - 콘솔 `ConsoleBusSender.send(queue, message)` 매핑: `applications-start` → `journey`(`start:<id>`, 세션 id), `officer-decisions` → `journey`(`decision:<uuid4>`), `consent-commands` → inbox 쓰기 + `consent`, 나머지 큐 이름은 같은 이름 큐. 호출부(`deps.queue.send(...)`)는 바꾸지 않는다.
  - `class Paused(HTTPException)` 503, 본문 "시스템 일시정지 중입니다. 잠시 뒤 다시 시도하세요." / 영문 UI 문구 "The system is paused. Please try again later." — 동의 명령을 뺀 모든 쓰기 경로.
  - `loan_routes`의 `monitoring-replay` 인라인 처리(SB 꺼짐 시 직접 `handle_replay` 호출)를 없앤다(스펙 5.6). pause 중에는 503.
  - opsjob `QueueSender`: SB `journey` 큐, `start:<id>`.
  - 스모크 `enqueue(cfg, http, token, queue, message)`: SB REST `POST https://{servicebus_host}/{queue}/messages`, 토큰 대상 `https://servicebus.azure.net`, 헤더 `BrokerProperties: {"MessageId","SessionId"}`, 기대 201.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_start_goes_to_journey_with_session`, `test_decision_ids_are_unique_per_submission`, `test_consent_command_writes_inbox_then_sends`, `test_consent_command_when_paused_writes_inbox_only`, `test_writes_when_paused_return_503`, `test_replay_when_paused_returns_503_without_inline_run`, `test_reads_when_paused_still_work`, `test_smoke_enqueue_uses_servicebus_rest`, `test_opsjob_sends_start_to_journey`.
- [ ] **Step 2:** FAIL. **Step 3:** 구현. **Step 4:** `pytest tests\console tests\opsjob tests\ops -q` PASS.
- [ ] **Step 5:** 커밋 `feat(console): Service Bus 생산자와 pause 503`.

### Task 12: 운영 도구 — pause 비우기, 배포, 컷오버

**Files:**
- Modify: `src/ops/lifecycle.py`, `src/ops/deploy.py`, `src/ops/cli.py`
- Create: `src/ops/cutover.py`
- Test: `tests/ops/test_lifecycle.py`, `tests/ops/test_deploy.py`, `tests/ops/test_cutover.py`

**Interfaces:**
- Produces:
  - `pause(runner, *, drain_timeout_s: float = 900, poll_s: float = 15, sleep=time.sleep) -> bool`. The order:
    1. set `SERVICEBUS_ENABLED=false` and provision, which turns on 503 for console writes;
    2. wait until all queues and subscriptions have 0 active messages and 0 scheduled messages due within 1 hour (`az servicebus queue show --query countDetails`) and `pending_outboxes` returns 0;
    3. delete the namespace.

    On timeout, set `SERVICEBUS_ENABLED=true`, provision again, and raise `OpsError("pause 거부: 남은 메시지 …")`.
  - `deploy`: add `ContainerService("runtime", "src/runtime/Dockerfile", "SERVICE_RUNTIME_IMAGE_NAME", (("app","WK_JOURNEY_APP_NAME"),("app","WK_ASSEMBLE_APP_NAME"),("app","WK_ASSESS_APP_NAME"),("app","WK_CONSENT_APP_NAME"),("app","WK_MONITORING_APP_NAME"),("job","WAKE_JOB_NAME")))`. Add `"runtime"` to `TARGETS`. `orchestrator` stays until T17.
  - `python -m ops cutover [--dry-run]`. `migrate(store, now) -> dict[str,int]` follows spec 5.9:
    - **`awaiting_officer`/`escalated`:** fill `run` from `sla` (`phase="officer"`, `wake_at`=`sla.deadline`, `wake_kind`=`"close" if escalated else "sla"`).
    - **Intermediate states (`received`…`assessed`):** set `status="failed"`, `error.stage="cutover"` and send a restart `start` message.
      - Plan-level judgment: the existing `should_start` restart rule (restart after `failed`) carries over as-is.
    - **Live consents:** fill `lifecycle` from `expires_at`, `purpose_end` and `renewal_notices`.

    Then it terminates Running/Pending Durable instances (`az functionapp keys list` → `POST …/runtime/webhooks/durabletask/instances/<id>/terminate`). `--dry-run` only counts.

- [ ] **Step 1: 실패하는 테스트 작성** — `test_pause_waits_for_drain_then_deletes`, `test_pause_refuses_when_queues_do_not_drain`, `test_pause_refuses_when_outbox_pending`, `test_deploy_runtime_swaps_all_worker_images`, `test_migrate_awaiting_officer_restores_sla_wake`, `test_migrate_mid_pipeline_fails_and_restarts`, `test_migrate_live_consent_sets_lifecycle_wake`, `test_cutover_dry_run_changes_nothing`.
- [ ] **Step 2:** FAIL. **Step 3:** 구현. **Step 4:** `pytest tests\ops -q` PASS.
- [ ] **Step 5:** 커밋 `feat(ops): pause 비우기·runtime 배포·컷오버`.

### Task 13: 인프라(Bicep)

**Files:**
- Modify: `infra/modules/servicebus.bicep`, `infra/modules/cosmos.bicep`, `infra/resources.bicep`, `infra/main.bicep`(출력)
- Create: `infra/modules/worker-app.bicep`, `infra/modules/wake-job.bicep`, `infra/modules/sandbox-group.bicep`
- Test: `tests/infra/…`(기존 Bicep 테스트 방식에 추가)

**Interfaces:**
- Produces:
  - `servicebus.bicep` `param queues array` — `[{ name, sessions: bool }]`, 공통 `lockDuration: 'PT5M'`, `maxDeliveryCount: 10`, `requiresDuplicateDetection: true`, `duplicateDetectionHistoryTimeWindow: 'PT1H'`, `deadLetteringOnMessageExpiration: true`. 워커 ID에 Data Receiver·Sender, 콘솔·opsjob·smoke ID에 Data Sender.
  - `worker-app.bicep`:
    - params: `name`, `role`, `queue`, `subscription` (`''` for queues), `topic` (`''`), `messageCount: int`, `maxReplicas: int`, `cpu`, `memory`, `serviceBusEnabled: bool`, plus the existing `container-app.bicep` common params.
    - No ingress. `minReplicas: 0`. `terminationGracePeriodSeconds: 300`. The KEDA rule is `type: 'azure-servicebus'` with `metadata { namespace, queueName | topicName+subscriptionName, messageCount }` and `identity: <uami id>`.
    - When `serviceBusEnabled == false`, omit the scale rules (they never start).
    - The `monitoring` role puts several sources in several rules.
  - 값:
    | 앱 | messageCount | maxReplicas | cpu/mem |
    |---|---|---|---|
    | `wk-journey` | 20 | 10 | 0.5/1Gi |
    | `wk-agent-assemble` | 2 | 10 | 1/2Gi |
    | `wk-agent-assess` | 2 | 4(R21, 2026-12-19에 20에서 낮춤: 복제본당 2건 × 4 = 동시 8건) | 1/2Gi |
    | `wk-consent` | 10 | 3 | 0.5/1Gi |
    | `wk-monitoring` | 5 | 5 | 1/2Gi |
  - DLQ 경보(스펙 5.4): `servicebus.bicep`에 `Microsoft.Insights/metricAlerts` — 지표 `DeadletteredMessages`, 집계 Maximum, 임계 `> 0`, 5분 창, 기존 경보 action group(`monitoring.outputs`의 것) 연결. 네임스페이스와 함께 만들어지고 지워진다.
  - `wake-job.bicep`: `triggerType: 'Schedule'`, `cronExpression: '* * * * *'`, `replicaTimeout: 300`, `replicaRetryLimit: 0`, `parallelism: 1`, 인수 `wake`.
  - `sandbox-group.bicep`: `Microsoft.App/sandboxGroups`(api 버전은 배포 시점 최신 프리뷰), VNet 서브넷(신규 `snet-sandbox` /27 — `network.bicep`에 추가), 워커 ID에 "Container Apps SandboxGroup Data Owner"(`c24cf47c-5077-412d-a19c-45202126392c`), ACR pull은 워커 사용자 할당 ID.
  - `cosmos.bicep`:
    - Add the container `{ name: 'consent_commands', partitionKey: '/consent_id' }`.
    - `sqlRoleAssignments.scope` supports `'container:<name>'`, and the console ID gets Contributor scoped to `container:consent_commands`.
    - `leases` stays until T17.
  - Environment variables (workers, `job-wake`): the existing Functions app settings minus the Functions/Storage-queue entries, plus:
    - `SERVICEBUS_FQDN`, `SERVICEBUS_ENABLED`
    - `ANALYST_CODE_RUNTIME=foundry`
    - `SANDBOX_GROUP`, `SANDBOX_REGION=koreacentral`

    The console and opsjob drop `QUEUE_ENDPOINT` and get `SERVICEBUS_FQDN` and `SERVICEBUS_ENABLED`.
- [ ] **Step 1: 실패하는 테스트 작성** — 기존 인프라 테스트 방식(`az bicep build` 결과 JSON 검사)으로 `test_worker_apps_scale_from_zero_with_identity_rule`, `test_worker_apps_have_no_scale_rule_when_bus_paused`, `test_queues_have_duplicate_detection_and_sessions`, `test_dead_letter_alert_on_namespace`, `test_wake_job_runs_every_minute`, `test_console_can_write_only_consent_commands`, `test_sandbox_group_in_vnet_with_data_owner_role`.
- [ ] **Step 2:** `$env:RUN_INFRA_TESTS='1'; pytest tests\infra -q` → FAIL. **Step 3:** 구현. **Step 4:** PASS, `az bicep build -f infra\main.bicep` 경고 증가 없음.
- [ ] **Step 5:** 커밋 `feat(infra): 큐·워커 앱·wake Job·Sandbox Group`. PR을 만들고 CI 녹색 확인 뒤 사용자 승인으로 병합.

### Task 14: 실환경 배포와 컷오버 (승인 필요)

- [ ] **Step 1:** 사용자 승인 요청(예상 비용: Service Bus Premium 일할 약 $14/일 + ACA·Sandbox 사용량).
- [ ] **Step 2:** `python -m ops resume` → `python -m ops window open --acr` → `python -m ops deploy runtime` → `python -m ops deploy console` → `python -m ops deploy eval`(opsjob). Expected: 워커 5개 복제본 0, `job-wake` 실행 기록 성공.
- [ ] **Step 3:** `az functionapp stop`(Functions 트리거 중지) → `python -m ops cutover --dry-run`(수치 기록) → `python -m ops cutover`.
- [ ] **Step 4:** `python -m ops smoke` Expected: 전 항목 통과, 신청 1건 `awaiting_officer` 도달, 동의 명령 처리.
- [ ] **Step 5:** 실패 시 스펙 5.9 롤백(생산자 되돌림 = 이전 콘솔 이미지 재배포, Functions start, 새 쪽 미완료 `failed`). `docs/runbook/deploy-history.md`에 실행 기록 추가 후 커밋.

### Task 15: 측정 (승인 필요)

- [ ] **Step 1:** `python -m ops load` (48건 균형). Expected 기록: SLO1 p95, SLO2, 앱별 최대 복제본 수, 0 복귀 시각(Log Analytics `ContainerAppSystemLogs`의 스케일 이벤트).
- [ ] **Step 2:** SLO1 미달이면 `wk-journey` `minReplicas: 1`로 바꿔 다시 측정하고, 두 결과와 비용 차이를 모두 기록(스펙 5.10).
- [ ] **Step 3:** pause→resume 검증: 심사역 대기 신청 1건(짧은 `sla_hours`) 만든 뒤 `python -m ops pause` → 대기 중 콘솔 동의 철회 제출(202, inbox 기록) → 만료 임박 동의의 삭제 증명이 pause 중 생성됐는지 확인 → `python -m ops resume` → 1분 안에 SLA 상향·철회 반영 확인.
- [ ] **Step 4:** 결과를 `ops/reports/`와 `docs/evidence.md`에 기록, 커밋.

### Task 16: Sandbox 평가와 전환 결정 (승인 필요)

- [ ] **Step 1:** `ANALYST_CODE_RUNTIME=foundry`로 `python -m ops eval --suite all` 2회, `sandbox`로 2회.
- [ ] **Step 2:** Global Constraints의 기준으로 판정. 통과면 Bicep 기본값을 `sandbox`로 바꾸고 재배포, 아니면 `foundry` 유지.
- [ ] **Step 3:** 판정 근거(실행 이름 4개, 지표 표)를 `docs/evidence.md`와 ADR-014에 기록, 커밋.

### Task 17: Functions·Durable·Storage 큐 제거 (승인 필요)

**Files:**
- Delete: `src/orchestrator/function_app.py`, `src/orchestrator/host.json`, `src/orchestrator/requirements.txt`, `infra/modules/functions.bicep`
- Modify: `journey/orchestration.py` (delete the generator; move the helpers to `graph.py`), `journey/consent.py` (delete `consent_lifecycle`, `handle_lifecycle_start`, `handle_consent_command`), `journey/entry.py` (delete), `infra/resources.bicep`, `src/ops/deploy.py` (`orchestrator` target and Function zip deploy)
- Modify: `infra/resources.bicep`. Remove the `stFunc` queues, the queue-sender role, the Cosmos `leases` container and the `QUEUE_ENDPOINT` env var.
- Delete tests: `tests/orchestrator/conftest.py` (the `FakeContext`/`drive` part), `test_journey.py`, `test_journey_steps.py`, `test_usd_cutover.py`, and the Durable-driven tests in `test_consent_lifecycle.py`. T2/T3/T6 have already ported them.

- [ ] **Step 1:** Run the full suite and check that `pytest -q` passes.
- [ ] **Step 2:** Delete the files and wiring, then confirm `rg -n "durable|DFApp|orchestration_trigger|QUEUE_ENDPOINT" src infra` returns no output. Matches in docs are exceptions.
- [ ] **Step 3:** Run `pytest -q` and, with `RUN_INFRA_TESTS=1`, `pytest tests\infra -q`. Both must pass.
- [ ] **Step 4:** After approval, run `python -m ops provision`. Then confirm that the Functions app, the Storage queues and the `lending` task hub tables are gone.
- [ ] **Step 5:** Commit `refactor: Functions·Durable 제거`, open a PR, and merge after approval.

### Task 18: 문서

**Files:**
- Create: `docs/adr/ADR-014-servicebus-aca-runtime.md`
- Modify:
  - `docs/architecture.md`: remove the Durable mentions at lines 3, 47, 94, 123, 229 and 256, and add the state-graph diagram
  - `docs/AGENTS.md`
  - `docs/cost-model.md`: remove Functions and add ACA workers and Sandbox
  - `docs/limitations.md`: add the monitoring redesign as follow-up work, the translation-request issue being best effort, and the Sandbox preview
  - `docs/evidence.md`
  - `docs/runbook/{deploy,operate,troubleshooting}.md`: the `deploy runtime` and `cutover` commands, the pause rejection, and DLQ checks
  - `README.md` (if it mentions Durable)

- [ ] **Step 1:** Write the ADR-014 sections:
  - 배경
  - 결정
  - 상태 그래프(A7 근거)
  - pause 동의 처리(콘솔 쓰기 권한 예외)
  - 대안 A/C
  - 결과(T15/T16 수치)
- [ ] **Step 2:** Edit each document. Escape range tildes as `\~` and pipes in tables as `\|`.
- [ ] **Step 3:** `pytest tests\docs -q` PASS.
- [ ] **Step 4:** Commit `docs: Service Bus + ACA 전환 반영`, open a PR, and merge after approval.
