# 동의 펜스: 대상 사전 기록 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 동의 데이터가 들어갈 Foundry 대화·컨테이너를 데이터 전송 전에 만들고 동의 문서에 기록해, 펜스를 시도 종료 즉시 풀고 컨테이너 목록 대조 코드를 없앤다.

**Architecture:** `FoundryAgents.run`이 대화 → (템플릿이면) 컨테이너 → `register` 콜백 → `/responses` 순서로 호출한다. analyst의 Code Interpreter는 `{{container_id}}` 템플릿과 `structured_inputs`로 미리 만든 컨테이너에 고정된다. `run_consent_agent`와 `_semantic`이 동의 문서에 조건부 쓰기로 기록하는 `register`를 넘기고, `consent.py`는 원격 호출 없이 오래된(1시간) 표시 펜스만 푼다.

**Tech Stack:** Python 3.12, httpx, pydantic, pytest, Azure AI Foundry Agent Service(`/openai/v1`), Cosmos DB(`update_doc` ETag 조건부 쓰기)

**Spec:** `docs/superpowers/specs/2026-12-10-consent-fence-precreated-container-design.md`

## Global Constraints

- 템플릿 이름은 상수 하나: `CONTAINER_INPUT = "container_id"`, 도구 값은 `"{{container_id}}"`.
- `structured_inputs` 선언: `{"container_id": {"description": ..., "required": True, "schema": {"type": "string"}}}`.
- 컨테이너 생성: `POST /openai/v1/containers`, `expires_after = {"anchor": "last_active_at", "minutes": 20}`, `name = spec.name`(작성자 결정).
- `register(conversation_id: str, container_ids: list[str]) -> None`. 예외는 감싸지 않고 그대로 올린다(`AgentError` 금지).
- 끝난 동의(`status != "granted"`)에 대한 등록은 아무것도 쓰지 않고 `ConsentEnded`를 올린다.
- 컨테이너 기록 형식은 기존과 같다: `{"id": ..., "deleted": False}`.
- 펜스 메타: `assessment_run_meta[run_id] = {"started_at": ..., "targets": "registered"}`.
- `FENCE_STALE_AFTER = timedelta(hours=1)` 유지. `FENCE_STOP_GRACE`, `FENCE_CLOCK_SKEW` 삭제.
- `fence_reconciliations` 항목: `{"runs": [...], "reason": "stale", "at": <iso>}`.
- 표시 없는 펜스는 자동으로 풀지 않고 `log.warning("fence_legacy_pending ref=%s", ref)`(ref = 동의 ID sha256 앞 12자).
- 범위 밖: `officer_chat`, `translator`, `notices`, `judge`, `gateway_probe`는 바꾸지 않는다.
- 로그·예외 메시지에 동의 원천 데이터·원격 오류 본문을 넣지 않는다(기존 규칙).
- 테스트 fake와 평가 runner(`evals/runner.py`, `evals/suites/early_warning.py`)는 `register`를 받지 않아도 동작해야 한다. `_Session`은 `register`가 `None`이 아닐 때만 키워드로 넘긴다(작성자 결정, spec §10).
- 계획·커밋 메시지·주석 언어는 기존 코드 관례를 따른다. 커밋 트레일러 2줄을 붙인다.

## Review Focus

1. **reviewer 단계 직전에 동의가 끝남:** analyst 등록은 성공, reviewer 등록에서 `ConsentEnded` → reviewer `/responses` 0회, analyst 대상은 기록된 채 남고 펜스는 풀린다. (Task 3)
2. **시도 종료 시 펜스 해제 쓰기 실패(Cosmos 오류):** 원래 결과나 원래 예외가 바뀌지 않고 `fence_release_deferred` 경고만 남는다. 1시간 뒤 stale 해제가 덮는다. (Task 3)
3. **컨테이너 생성 실패(5xx):** `register`와 `/responses`가 호출되지 않고, 빈 대화 ID를 실은 `AgentError`가 난다. (Task 1)
4. **등록 실패 후 정리 삭제까지 실패:** 정리 삭제의 예외는 삼키고, 원래 등록 예외가 그대로 올라간다. (Task 1)
5. **`register` 키워드를 모르는 runner(평가·fake):** `register=None`이면 `_Session`이 키워드를 넘기지 않아 `TypeError`가 나지 않는다. (Task 2)

---

### Task 1: runtime — 사전 생성·등록·structured_inputs

**Files:**
- Modify: `src/agents/runtime.py` (`AgentSpec.definition` ~108, `run` ~346, `_loop.respond` ~450)
- Test: `tests/agents/test_runtime.py` (`FakeFoundry` ~48)

**Interfaces:**
- Produces:
  - `CONTAINER_INPUT: str = "container_id"`, `CONTAINER_TEMPLATE: str = "{{container_id}}"`
  - `Register = Callable[[str, list[str]], None]`
  - `AgentSpec.uses_container_template -> bool` (property: 도구 중 `type == "code_interpreter"`이고 `container == CONTAINER_TEMPLATE`)
  - `FoundryAgents.run(spec, input_text, handlers, *, max_rounds=6, register: Register | None = None) -> AgentRun`

- [ ] **Step 1: `FakeFoundry` 확장 + 실패 테스트 작성**

`FakeFoundry`에 `POST /openai/v1/containers` → `{"id": "cntr_pre", "status": "running"}` 처리와 호출 순서 기록(`calls: list[(method, path, body)]`)을 더한다. 생성 실패를 흉내 내는 옵션(`container_status=500`)을 둔다.

```python
TEMPLATED = ({"type": "code_interpreter", "container": CONTAINER_TEMPLATE},)

def test_definition_declares_container_input_only_for_template():
    assert spec(tools=TEMPLATED).definition()["structured_inputs"] == {
        "container_id": {"description": ANY, "required": True, "schema": {"type": "string"}}}
    assert "structured_inputs" not in spec(tools=({"type": "code_interpreter"},)).definition()

def test_templated_run_creates_container_registers_then_responds():
    fake, seen = FakeFoundry(...), []
    run = agents(fake).run(spec(tools=TEMPLATED), "hi", {}, register=lambda c, ids: seen.append((c, ids, len(fake.responses))))
    assert seen == [("conv_1", ["cntr_pre"], 0)]           # 등록 시점에 /responses 0회
    assert [p for m, p, _ in fake.calls if m == "POST"][1:3] == ["/openai/v1/conversations", "/openai/v1/containers"]
    assert all(b["structured_inputs"] == {"container_id": "cntr_pre"} for b in fake.responses)  # 도구 라운드 포함
    assert run.containers[0] == "cntr_pre"

def test_register_failure_deletes_empty_targets_and_reraises_unwrapped():
    class Boom(Exception): ...
    with pytest.raises(Boom):
        agents(fake).run(spec(tools=TEMPLATED), "hi", {}, register=raise_(Boom()))
    assert fake.responses == [] and fake.deleted_containers == ["cntr_pre"] and fake.deleted_conversations == ["conv_1"]

def test_register_failure_survives_cleanup_errors():          # Review Focus 4
    fake = FakeFoundry(delete_status=500)
    with pytest.raises(Boom): ...

def test_container_create_failure_never_registers_or_responds():  # Review Focus 3
    fake = FakeFoundry(container_status=500)
    with pytest.raises(AgentError) as e:
        agents(fake).run(spec(tools=TEMPLATED), "hi", {}, register=seen.append)
    assert e.value.conversation_id == "conv_1" and not seen and fake.responses == []

def test_foreign_container_in_output_is_tracked_and_warned(caplog):
    # 응답 code_interpreter_call.container_id = "cntr_other"
    assert run.containers == ("cntr_pre", "cntr_other") and "unexpected_container" in caplog.text

def test_untemplated_spec_creates_no_container_and_sends_no_structured_inputs():
    assert not any(p == "/openai/v1/containers" for _, p, _ in fake.calls)
    assert all("structured_inputs" not in b for b in fake.responses)
    assert seen == [("conv_1", [])]
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/agents/test_runtime.py -q -p no:cacheprovider -k "container_input or templated or register or container_create or foreign or untemplated"`
Expected: FAIL (`CONTAINER_TEMPLATE` import 오류 또는 `register` 키워드 없음)

- [ ] **Step 3: 구현**

- `definition()`은 `uses_container_template`이면 `structured_inputs`를 더한다.
- `run`: 대화 생성 → `try` 안에서 템플릿이면 컨테이너 생성(ID를 `containers` 맨 앞에) → `register` 호출 → `_loop`. `register` 예외는 기존 `except Exception → AgentError` 감싸기보다 먼저 잡아 `delete_conversation`·`delete_container`(각각 예외 삼킴) 뒤 `raise` 그대로. 예: 등록을 별도 `try`로 두고 그 밖에서 `_loop`를 부른다.
- `_loop`는 `container_id: str | None` 인자를 받아 `respond` 본문에 `structured_inputs`를 넣는다. `_collect_containers`가 새 ID를 추가하면(미리 만든 ID 외) `log.warning("unexpected_container")`.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/agents/test_runtime.py -q -p no:cacheprovider`
Expected: 전부 PASS (기존 `{"type":"code_interpreter"}` 테스트 포함)

- [ ] **Step 5: Commit** — `feat(agents): 컨테이너 사전 생성과 등록 훅`

---

### Task 2: `_Session`·agent 함수·analyst 도구에 `register` 전달

**Files:**
- Modify: `src/agents/underwriting.py` (`ANALYST_TOOLS` ~119–133, `AgentRunner` ~315, `_Session` ~681, `assess` ~717)
- Modify: `src/agents/usd_early_warning.py` (~301), `src/agents/collections.py` (~349)
- Modify: `src/evals/runner.py` (프로토콜 `run` ~20에 `register` 키워드만 추가; `EvalRunner.run` ~43은 그대로)
- Test: `tests/agents/test_underwriting.py`, `tests/agents/test_gateway_routing.py`, `tests/orchestrator/test_metering.py`

**Interfaces:**
- Consumes: `Register`, `CONTAINER_TEMPLATE` (Task 1)
- Produces:
  - `_Session(runner, checkpoint=None, register: Register | None = None)`
  - `assess(ctx, *, runner, analyst_model, reviewer_model, max_rounds=MAX_ROUNDS, checkpoint=None, register: Register | None = None)`
  - `investigate_usd(..., checkpoint=None, register=None)`, collections agent 함수 `(..., checkpoint=None, register=None)`
  - 등록 예외는 `assess`/EW/collections 밖으로 그대로 올라간다.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_analyst_code_interpreter_uses_precreated_container():
    assert {"type": "code_interpreter", "container": CONTAINER_TEMPLATE} in analyst_spec("m").tools

def test_register_error_propagates_without_assessment_or_checkpoint():
    class Ended(Exception): ...
    runner = RegisteringRunner(fail_with=Ended())      # run(..., register)이 register를 호출, 실패 시 그대로 raise
    checkpoints = []
    with pytest.raises(Ended):
        assess(ctx, runner=runner, analyst_model="a", reviewer_model="r",
               checkpoint=lambda *a: checkpoints.append(a), register=lambda c, ids: (_ for _ in ()).throw(Ended()))
    assert checkpoints == []

def test_runner_without_register_keyword_still_works_when_register_is_none():   # Review Focus 5
    assert assess(ctx, runner=PlainRunner(), analyst_model="a", reviewer_model="r").assessment is not None

def test_gateway_runner_forwards_register():          # test_gateway_routing.py, 기존 kwargs fake 사용
    GatewayRunner(inner, ...).run(spec, "x", {}, register=reg)
    assert inner.kwargs["register"] is reg

def test_metered_runner_forwards_register(): ...      # test_metering.py, 같은 형태
```

EW·collections는 각 테스트 파일에 등록 예외 전파 1건씩(`test_register_error_propagates`)을 더한다.

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/agents/test_underwriting.py tests/agents/test_usd_early_warning.py tests/agents/test_collections.py tests/agents/test_gateway_routing.py tests/orchestrator/test_metering.py -q -p no:cacheprovider`
Expected: FAIL (`register` 키워드 없음, 도구 정의 불일치)

- [ ] **Step 3: 구현**

`_Session.run`은 `register`가 있으면 감싼 콜백(등록 예외를 `self._register_error`에 표시 후 다시 raise)을 `runner.run(..., register=wrapped)`로 넘긴다. `except` 분기에서 표시된 예외가 있으면 `cleanup` 없이 그것을 `raise`한다(runtime이 빈 대상을 이미 지웠고, 끝난 동의에 체크포인트하면 repair 경로가 열린다). `AgentRunner` 프로토콜 `run`에 `register` 키워드(기본 `None`)를 더한다.

- [ ] **Step 4: 통과 확인** — Step 2 명령, Expected: PASS

- [ ] **Step 5: Commit** — `feat(agents): 심사 세션에 대상 등록 전달`

---

### Task 3: `run_consent_agent` — 등록 콜백과 즉시 펜스 해제

**Files:**
- Modify: `src/orchestrator/journey/activities.py` (`run_consent_agent` ~378, `_mark_stopped` ~412 삭제, `_remember_foundry` ~427)
- Test: `tests/orchestrator/test_activities.py` (~470–560)

**Interfaces:**
- Consumes: Task 2의 `register` 키워드(`assess`, `investigate_usd`, collections `act`)
- Produces:
  - `_register_targets(deps, consent_id, conversation_id: str, container_ids: list[str]) -> None` — 끝난 동의면 무기록 + `ConsentEnded`. Task 4가 재사용한다.
  - `_remember_foundry(deps, consent_id, conversations, containers, *, run_id=None, final=True)` — `complete` 인자 삭제. `run_id`가 있고 `final`이면 펜스 제거. 이미 기록된 컨테이너는 `deleted`만 갱신(False→True).
  - `_release_fence(deps, consent_id, run_id) -> None` — 실패 시 `log.warning("fence_release_deferred")`, 예외 없음.

- [ ] **Step 1: 기존 테스트 정리 + 실패 테스트 작성**

`UnderwritingRunner.run`이 `register=None` 키워드를 받아 호출 전에 `register(f"conv_{n}", [f"cntr_{n}"] 또는 [])`을 부르게 바꾼다. 다음 기존 테스트를 새 규칙으로 고친다: `test_finished_attempt_marks_its_fence_stopped_but_keeps_it`, `test_interrupted_attempt_marks_its_fence_stopped`, `test_unreported_assessment_result_is_not_evidence_of_empty_inventory`, `test_complete_attempt_releases_fence_and_its_metadata`(`test_assessment_in_flight_blocks_deletion_notice`는 유지 확인).

```python
def test_fence_is_marked_registered_and_targets_recorded_before_responses(deps):
    # register 시점의 동의 문서를 캡처
    assert snap["assessment_run_meta"][run]["targets"] == "registered"
    assert "conv_1" in snap["foundry_conversations"] and {"id": "cntr_1", "deleted": False} in snap["foundry_containers"]

def test_finished_attempt_releases_fence(deps):
    assess_credit(...)
    c = consent(deps)
    assert c["assessment_runs"] == [] and c["assessment_run_meta"] == {}
    assert {"id": "cntr_1", "deleted": True} in c["foundry_containers"]     # 사후 체크포인트가 deleted 갱신

def test_interrupted_attempt_releases_fence(deps):           # runner가 register 후 TimeoutError
    assert assess_credit(...)["assessment"] is None and consent(deps)["assessment_runs"] == []

def test_register_on_ended_consent_records_nothing(deps):
    # begin 뒤, register 전에 동의를 expired로 바꾼다
    with pytest.raises(ConsentEnded): run_consent_agent(...)
    c = consent(deps)
    assert "conv_1" not in c.get("foundry_conversations", []) and not c.get("foundry_repair_pending")

def test_consent_ends_between_analyst_and_reviewer(deps):    # Review Focus 1
    # 1번째 register 성공 → 동의 종료 → 2번째 register ConsentEnded
    assert runner.names == [ANALYST_AGENT] and "conv_1" in consent(deps)["foundry_conversations"]
    assert consent(deps)["assessment_runs"] == []

def test_fence_release_write_failure_keeps_original_outcome(deps, caplog):   # Review Focus 2
    # 마지막 update_doc만 실패하게 monkeypatch
    with pytest.raises(TimeoutError): ...                    # 원래 예외 유지
    assert "fence_release_deferred" in caplog.text
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/orchestrator/test_activities.py -q -p no:cacheprovider`
Expected: 새·수정 테스트 FAIL

- [ ] **Step 3: 구현**

`begin`에 `"targets": "registered"`. `register`는 `_register_targets`로 기록한다(조건부 쓰기의 mutate 안에서 `status != "granted"`면 `ConsentEnded`, 문서 없음도 `ConsentEnded`). 체크포인트는 `final=False`. 성공 시 `_remember_foundry(..., run_id=run_id)`; `BaseException` 시 `_release_fence` 뒤 `raise`. `_mark_stopped`와 `stopped_at` 분기 삭제. 끝난 동의의 사후 보고 경로(`foundry_repair_pending`·세대 증가·`repair_foundry`·`ConsentEnded`)는 새 대상이 추가됐을 때만 유지한다.

- [ ] **Step 4: 통과 확인** — Step 2 명령 + `tests/orchestrator/test_monitoring_handlers.py`, Expected: PASS

- [ ] **Step 5: Commit** — `feat(journey): 동의 대상 사전 기록과 펜스 즉시 해제`

---

### Task 4: 거래 분류 보조(`txn-classifier`) 등록

**Files:**
- Modify: `src/agents/txn_classify.py` (`AgentRunner` ~84, `LlmFallback` ~188)
- Modify: `src/orchestrator/journey/activities.py` (`_semantic` ~473)
- Test: `tests/agents/test_txn_classify.py`, `tests/orchestrator/test_activities.py`

**Interfaces:**
- Consumes: `_register_targets` (Task 3), `Register` (Task 1)
- Produces: `LlmFallback(runner, model, register: Register | None = None)`

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_llm_fallback_forwards_register():                   # test_txn_classify.py
    LlmFallback(runner, "m", register=reg).classify(...)
    assert runner.kwargs["register"] is reg

def test_semantic_records_conversation_before_call(deps):     # test_activities.py
    # fake runner가 register 시점의 동의 문서를 캡처
    assert "conv_cls" in snap["foundry_conversations"] and snap.get("assessment_runs", []) == []

def test_semantic_on_ended_consent_raises_and_never_responds(deps):
    with pytest.raises(ConsentEnded): _semantic(deps, profile, txns, cid)
    assert runner.responses == 0
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/agents/test_txn_classify.py tests/orchestrator/test_activities.py -q -p no:cacheprovider -k "fallback or semantic"`
Expected: FAIL

- [ ] **Step 3: 구현** — `LlmFallback`은 `register`가 있을 때만 키워드로 넘긴다. `_semantic`은 `partial(_register_targets, deps, consent_id)`를 넘기고, `except ConsentEnded: raise`를 `except Exception` 앞에 둔다. `finally: _remember_foundry`는 유지.

- [ ] **Step 4: 통과 확인** — Step 2 명령, Expected: PASS

- [ ] **Step 5: Commit** — `feat(journey): 거래 분류 보조 대화 사전 기록`

---

### Task 5: 목록 대조 제거와 stale 해제

**Files:**
- Modify: `src/orchestrator/journey/consent.py` (상수 ~38–44, `_fence_released` ~190, 펜스 함수 ~285–380, `delete_consent_data` ~411)
- Modify: `src/agents/runtime.py` (`container_gone` ~398, `list_containers` ~410 삭제)
- Test: `tests/orchestrator/test_consent_lifecycle.py` (~400–610, ~1317–1340), `tests/agents/test_runtime.py` (~378–430 삭제)

**Interfaces:**
- Produces: `_release_stale_fences(deps, consent: dict) -> dict` (갱신된 동의 문서, 바뀐 게 없으면 입력 그대로). 원격 호출 없음.

- [ ] **Step 1: 기존 테스트 정리 + 실패 테스트 작성**

삭제: `Inventory` fake, `live()`, `test_listed_running_container_confirmed_expired_releases_fence`, `test_probe_waits_for_listed_expiry`, `test_unknown_or_live_inventory_keeps_fence`, `test_running_fence_is_not_reconciled`, runtime의 `list_containers`·`container_gone` 테스트.
수정: `test_unknown_assessment_survives_successful_redelivery`(중단된 시도도 펜스가 풀려 삭제 완료), `test_text_only_analyst_inventory_remains_pending_after_confirmed_redelivery`, `test_overlapping_delivery_cannot_release_other_assessment`(겹친 전달 보호는 유지), `exhausted_fence` 계열(아래 새 테스트로 대체).

```python
def test_transient_failure_then_delete_completes_without_inventory(mock_client):   # smoke 실패 재현
    # 1회 실패(register 후 TimeoutError) → 재전달 성공 → expire_now
    proof = delete_consent_data(deps, end(cid))
    assert proof["complete"] and not deps.store.read(PROOFS_CONTAINER, cid, cid).get("foundry_inventory_pending")

def fenced(deps, cid, *, age, registered=True): ...         # 펜스를 직접 심는 헬퍼

def test_stale_registered_fence_is_released_without_remote_calls(mock_client):
    deps = fenced(..., age=FENCE_STALE_AFTER + timedelta(minutes=1))
    runner = NoRemoteRunner()                                # list/get 호출 시 AssertionError
    assert delete_consent_data(replace(deps, agents=runner), end(cid))["complete"]
    assert consent(deps)["fence_reconciliations"][-1] == {"runs": [run], "reason": "stale", "at": ANY}

def test_fresh_registered_fence_is_kept(mock_client):
    deps = fenced(..., age=timedelta(minutes=59))
    with pytest.raises(IncompleteDeletion): delete_consent_data(...)

@pytest.mark.parametrize("meta", [None, {"started_at": OLD}, {"started_at": OLD, "stopped_at": OLD}])
def test_legacy_fence_is_never_auto_released(mock_client, meta, caplog):
    with pytest.raises(IncompleteDeletion): delete_consent_data(...)
    assert "fence_legacy_pending" in caplog.text and consent(deps)["assessment_runs"] == [run]

def test_exhausted_stale_fence_only_deletion_completes(mock_client, monkeypatch):   # 시도 한도 뒤 경로
    sweep_raw_repairs(deps)
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["complete"] is True
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/orchestrator/test_consent_lifecycle.py tests/agents/test_runtime.py -q -p no:cacheprovider`
Expected: 새 테스트 FAIL

- [ ] **Step 3: 구현** — `_release_stale_fences`를 만들고 `delete_consent_data`·`_fence_released`가 부르게 한다. `FENCE_STOP_GRACE`, `FENCE_CLOCK_SKEW`, `_fence_cutoffs`, `_granted_cutoff`, `_listed_expiry`, `_confirmed_live`, `_reconcile_fences`와 runtime의 `container_gone`, `list_containers`를 삭제하고 `FENCE_STALE_AFTER` 주석을 새 의미("작업자 종료 여유, 안전 조건 아님")로 고친다. 남은 참조는 `grep -rn "FENCE_STOP_GRACE\|list_containers\|container_gone\|_reconcile_fences" src tests`로 0건 확인.

- [ ] **Step 4: 통과 확인** — Step 2 명령, Expected: PASS

- [ ] **Step 5: Commit** — `refactor(consent): 목록 대조 제거, 표시 펜스 stale 해제`

---

### Task 6: smoke 메시지와 문서

**Files:**
- Modify: `src/ops/smoke_checks.py` (`check_consent_deletion` ~315)
- Test: `tests/ops/test_smoke_checks.py` (~359)
- Modify: `docs/superpowers/specs/2026-12-10-consent-fence-reconcile-design.md` (머리), `docs/runbook/usd-cutover.md` (~182–205), `docs/runbook/troubleshooting.md` (~67), `docs/runbook/deploy-history.md` (끝, LF·BOM 없음)

- [ ] **Step 1: 실패 테스트** — 증명 미완료 메시지에 `inventory_pending=True`가 들어간다.

```python
with pytest.raises(sc.CheckFailed, match=r"inventory_pending=True"):
    sc.check_consent_deletion(CFG, http, token_for(http), lambda s: None, "smoke-e2e-test")
```

- [ ] **Step 2: 실패 확인** — `python -m pytest tests/ops/test_smoke_checks.py -q -p no:cacheprovider`, Expected: FAIL
- [ ] **Step 3: 구현** — 메시지에 `inventory_pending={proof.get('foundry_inventory_pending')}`를 더한다.
- [ ] **Step 4: 통과 확인** — Step 2 명령, Expected: PASS
- [ ] **Step 5: 문서**
  - 옛 펜스 설계 문서 머리: "> 이 문서는 `2026-12-10-consent-fence-precreated-container-design.md`로 대체됐다."
  - `usd-cutover.md`·`troubleshooting.md`: 펜스 = 사전 기록 + 시도 종료 즉시 해제 + 표시 펜스 1시간 stale 해제. `fence_legacy_pending` 수동 절차(컨테이너 만료 20분 확인 → `assessment_runs`·`assessment_run_meta`에서 해당 run 제거 → sweep 대기)를 추가.
  - `deploy-history.md`: #108 배포 결과(smoke `job-smoke-m8o900p` 성공, 14:10~14:30 조회 없는 보류, 14:35 `dc0a2709…` 해제). 범위 물결은 `\~`로 이스케이프.
- [ ] **Step 6: Commit** — `docs: 펜스 사전 기록 운영 문서`

---

### 마무리 검증

- [ ] `& $env:TEMP\ruff0176\bin\ruff.exe check src tests` → 오류 0
- [ ] 전체 테스트: `python -m pytest -q -p no:cacheprovider > $env:TEMP\fence-full.log` → 실패 0
- [ ] push, PR 생성, CI 통과 확인. 머지는 사용자 승인 후.

### 배포 (사용자 승인 후, spec §7)

1. `ops window open` → 운영 Cosmos `consents`에서 `ARRAY_LENGTH(c.assessment_runs) > 0` 건수 조회 → 0건이 아니면 중단·보고.
2. `ops deploy orchestrator` → `ops window close` → `ops smoke`(`agent`·`consent` 통과 확인).
3. 결과를 `deploy-history.md`에 기록.
