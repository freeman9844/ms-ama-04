# 신용 평가 일시 장애 재시도 구현 계획 (계획 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**목표:** 몇 분 안에 풀리는 모델·게이트웨이 과부하에서 신용 평가가 `failed`로 끝나지 않게 한다. 방법은 두 가지다.

- 호출 단위: 연결 단계 오류와 429를 재시도한다.
- 시도 단위: 일시 장애 뒤 durable timer로 기다렸다가 다시 시도한다.

**아키텍처:**

- `FoundryAgents._call`이 요청이 서버에 도달하지 않은 오류(`httpx.ConnectError`·`httpx.ConnectTimeout`)를 429와 같은 백오프·횟수로 다시 보낸다.
- 신용 평가 분석·검토 스펙은 `throttle_retries=3`으로 한다.
- 오케스트레이션 `_assess`는 시작 입력의 `journey_version >= 2`인 새 인스턴스에서만 동작을 바꾼다.
  - 일시 장애(`analyst_unavailable`·`reviewer_unavailable`·`activity_failed`) 뒤 60초, 120초를 기다린다.
  - 시도를 최대 3회로 늘린다.

**기술 스택:** Python 3.12, httpx, Azure Durable Functions(Python 생성기), pytest.

**Spec:** `docs/superpowers/specs/2026-12-09-assess-transient-retry-design.md`

## Global Constraints

- 재시도 대상 오류는 `httpx.ConnectError`·`httpx.ConnectTimeout`뿐이다. 424, `ReadTimeout`을 포함한 다른 `httpx.HTTPError`, 5xx는 다시 보내지 않는다(입력 중복 위험).
- 연결 오류 재시도와 429 재시도는 한 호출의 `throttle_retries` 횟수를 함께 쓴다.
- 연결 오류 백오프는 `min(BACKOFF_BASE_S * 2**n, MAX_BACKOFF_S)`초다(1·2·4…, 상한 30초).
- `retry_throttle=False`이면 연결 오류도 다시 보내지 않는다.
- 횟수를 다 쓴 연결 오류는 지금과 같은 `AgentError(f"{method} {path}: {type(e).__name__}", conversation_id)`이다.
- 신용 평가 분석·검토 `AgentSpec.throttle_retries = 3`(상수 `ASSESS_THROTTLE_RETRIES = 3`).
- 상수 값:
  - `ASSESS_ATTEMPTS = 2`(기본 상한, 그대로)
  - `ASSESS_MAX_ATTEMPTS = 3`(일시 장애일 때 상한)
  - `ASSESS_BACKOFF_S = 60`
  - `JOURNEY_VERSION = 2`
- 일시 장애 결과는 `ROUND_ERROR_CODES`(`analyst_unavailable`·`reviewer_unavailable`)와 `"activity_failed"`다. 내용 실패(`review_not_passed`·`contract_invalid`)와 `policy_unknown`, `unknown`은 일시 장애가 아니다.
- 대기는 k번째 일시 장애 뒤 `ASSESS_BACKOFF_S * 2**(k-1)`초다(60, 120). `ctx.create_timer(_now(ctx) + timedelta(seconds=…))`를 직접 `yield`한다.
- 마지막 시도 뒤에는 기다리지 않는다.
- `journey_version`이 없는(=1) 입력은 지금 동작과 바이트 단위로 같아야 한다. 대기 없이 2회 시도하고, 같은 오류 문구를 쓴다.
- `assessment_attempts`의 요소 형식은 바꾸지 않는다.
- 실패 문구는 실제 시도 횟수를 쓴다: `f"No reviewed assessment after {n} attempts."`(버전 1은 n=2).
- 분석가에게 보이는 텍스트, 원문 프롬프트, 응답 원문은 로그·문서에 넣지 않는다(기존 규칙).

## Review Focus

- **배포 전에 시작돼 심사역을 기다리는 인스턴스(입력에 `journey_version` 없음):** 재생이 깨지면 안 된다. Task 2에서 버전 1 입력의 일시 장애 → 타이머 없음, 2회 테스트로 고정한다.
- **일시 장애 뒤 내용 실패:** 연장된 상한 안에서 대기 없이 다음 시도로 가야 한다. 예를 들어 `analyst_unavailable` → (60초) → `review_not_passed` → 3번째 시도. Task 2 테스트로 고정한다.
- **연결 오류와 429가 섞인 경우:** 횟수를 함께 쓰므로 합계가 `throttle_retries`를 넘지 않아야 한다. Task 1 테스트로 고정한다.
- **`ReadTimeout`(요청이 이미 도달했을 수 있음):** 다시 보내지 않고 곧바로 `AgentError`여야 한다. Task 1 테스트로 고정한다.
- **큐 메시지에 클라이언트가 `journey_version`을 넣어 보내는 경우:** entry가 항상 `JOURNEY_VERSION`으로 덮어써야 한다. Task 2 테스트로 고정한다.

---

### Task 1: 호출 단위 연결 오류 재시도와 신용 평가 스펙 재시도 횟수

**Files:**
- Modify: `src/agents/runtime.py` (`FoundryAgents._call`, 상수 근처 주석)
- Modify: `src/agents/underwriting.py` (`analyst_spec`, `reviewer_spec`, 상수 `ASSESS_THROTTLE_RETRIES`)
- Test: `tests/agents/test_runtime.py` (기존 `_gateway_agents` 도우미 옆)
- Test: `tests/agents/test_underwriting.py`

**Interfaces:**
- 이전 태스크에서 받는 것: 없음.
- 다음 태스크에 주는 것: `agents.underwriting.ASSESS_THROTTLE_RETRIES: int = 3`. `_call` 시그니처는 바뀌지 않는다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

`test_runtime.py`에 응답 대신 예외를 던질 수 있는 도우미를 더한다. 기존 `_gateway_agents`의 `handle`이 꺼낸 항목이 `Exception` 인스턴스면 `raise`하도록 확장하는 것이 가장 작다. 그 위에 테스트를 쓴다.

```python
def test_connect_timeout_is_retried_with_backoff():
    sleeps = []
    responses = [httpx.ConnectTimeout("t"), done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps)
    assert a._call("POST", "/openai/v1/responses", {}, throttle_retries=3)["status"] == "completed"
    assert sleeps == [1.0] and responses == []

def test_connect_error_exhausts_shared_budget_then_raises_agent_error():
    sleeps = []
    responses = [httpx.Response(429), httpx.ConnectError("c"), httpx.ConnectError("c"), done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps)
    with pytest.raises(AgentError) as info:
        a._call("POST", "/openai/v1/responses", {}, "conv-1", throttle_retries=2)
    assert str(info.value) == "POST /openai/v1/responses: ConnectError"
    assert info.value.conversation_id == "conv-1"
    assert sleeps == [1.0, 2.0] and len(responses) == 1

@pytest.mark.parametrize("error", [httpx.ReadTimeout("r"), httpx.RemoteProtocolError("p")])
def test_errors_after_request_may_have_reached_server_are_not_retried(error):
    sleeps = []
    responses = [error, done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps)
    with pytest.raises(AgentError):
        a._call("POST", "/openai/v1/responses", {}, throttle_retries=3)
    assert sleeps == [] and len(responses) == 1

def test_424_is_not_retried():
    sleeps = []
    responses = [httpx.Response(424, json={"error": {"message": "RequestTimedOut"}}), done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps)
    with pytest.raises(AgentError):
        a._call("POST", "/openai/v1/responses", {}, throttle_retries=3)
    assert sleeps == [] and len(responses) == 1

def test_probe_mode_does_not_retry_connect_errors():
    sleeps = []
    responses = [httpx.ConnectTimeout("t"), done({"status": "ok"})]
    a = _gateway_agents(responses, sleeps, retry_throttle=False)
    with pytest.raises(AgentError):
        a._call("POST", "/openai/v1/responses", {}, throttle_retries=3)
    assert sleeps == [] and len(responses) == 1
```

`test_underwriting.py`:

```python
def test_assess_specs_retry_gateway_and_connect_errors_three_times():
    assert ASSESS_THROTTLE_RETRIES == 3
    assert analyst_spec("m").throttle_retries == 3
    assert reviewer_spec("m").throttle_retries == 3
```

(`done`, `AgentError`, `SPEC`는 `test_runtime.py`에 이미 있는 도우미·임포트를 쓴다. 없는 이름만 임포트한다.)

- [ ] **Step 2: 실패를 확인한다**

실행: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest tests/agents/test_runtime.py tests/agents/test_underwriting.py -q -k "connect or not_retried or 424 or probe_mode or assess_specs"`
기대: 연결 오류 테스트와 스펙 테스트가 실패한다(재시도 없음 / `ASSESS_THROTTLE_RETRIES` 없음).

- [ ] **Step 3: `_call`과 스펙을 고친다**

- `_call`은 요청 한 번(`self._request`)과 그 결과(응답 또는 `httpx.ConnectError`·`httpx.ConnectTimeout`)를 한 루프에서 다룬다.
  - 재시도 조건: 429 응답이거나 연결 오류이고, `self._retry_throttle`이 참이고, `attempt < throttle_retries`.
  - 대기: 429는 기존 `_backoff(r, attempt)`, 연결 오류는 `min(BACKOFF_BASE_S * 2**attempt, MAX_BACKOFF_S)`.
  - 다른 `httpx.HTTPError`는 지금처럼 곧바로 `AgentError(f"{method} {path}: {type(e).__name__}", conversation_id)`이다. `from e`도 그대로 둔다.
  - 루프 뒤의 429·차단·한도·4xx 처리는 그대로다.
- 상수 주석 한 줄: 연결 단계 오류는 요청이 도달하지 않았으므로 다시 보내도 입력이 중복되지 않는다.
- `underwriting.py`: `ASSESS_THROTTLE_RETRIES = 3`을 오류 코드 상수 근처에 두고, `analyst_spec`·`reviewer_spec`에 `throttle_retries=ASSESS_THROTTLE_RETRIES`를 준다.

- [ ] **Step 4: 통과를 확인한다**

실행: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest tests/agents -q`
기대: 모두 통과한다(기존 429 테스트 포함).

- [ ] **Step 5: 커밋**

```powershell
git add src/agents/runtime.py src/agents/underwriting.py tests/agents/test_runtime.py tests/agents/test_underwriting.py
git commit -m "feat(runtime): 연결 단계 오류를 429와 같은 백오프로 재시도, 신용 평가 재시도 3회"
```

---

### Task 2: 신용 평가 시도 사이 백오프(버전 게이트)

**Files:**
- Modify: `src/orchestrator/journey/models.py` (`_StartRequest`에 `journey_version`)
- Modify: `src/orchestrator/journey/entry.py` (`handle_start`)
- Modify: `src/orchestrator/journey/orchestration.py` (상수, `journey`에서 버전 전달, `_assess`)
- Modify: `tests/orchestrator/conftest.py` (`drive`가 단독 타이머 yield를 처리)
- Test: `tests/orchestrator/test_journey.py`
- Test: `tests/orchestrator/test_validation.py` (`handle_start` 테스트 옆)

**Interfaces:**
- 이전 태스크에서 받는 것: `agents.underwriting.ROUND_ERROR_CODES`(이미 있음).
- 다음 태스크에 주는 것:
  - `journey.orchestration.JOURNEY_VERSION = 2`
  - `ASSESS_MAX_ATTEMPTS = 3`
  - `ASSESS_BACKOFF_S = 60`
  - `UsdStartRequest.journey_version: int`(기본 1, `ge=1`)

- [ ] **Step 1: conftest `drive`를 확장한다**

`drive`가 `FakeTask`를 받았는데 `kind == "timer"`이면 다음과 같이 처리한다. 활동 조회보다 먼저 분기한다.

1. `ctx.calls.append(yielded)`
2. `ctx.current_utc_datetime = yielded.input`
3. `value = yielded`
4. `continue`

`FakeContext.create_timer`는 만든 태스크에 `task.created_at = self.current_utc_datetime`을 기록한다(이미 `ctx.timers`에 쌓는다).

- [ ] **Step 2: 실패하는 테스트를 쓴다**

`test_journey.py`에 `V2 = {**START, "journey_version": 2}`를 둔다(`START`는 이 파일의 시작 입력). `UNAVAILABLE`과 `sequence`, `boom`, `acts`, `statuses`, `ASSESSED`, `APPROVE`는 기존 도우미다. 시도 요약이 있는 결과는 다음과 같이 만든다.

```python
def failed_with(outcome):
    return {**UNAVAILABLE, "attempt": {"outcome": outcome, "rounds": []}}

def waits(ctx):
    # 백오프 타이머만 센다. 심사역 대기 타이머는 sla_hours 단위라 훨씬 길다.
    return [s for s in ((t.input - t.created_at).total_seconds() for t in ctx.timers) if s <= ASSESS_BACKOFF_S * 2]
```

```python
def test_v2_transient_failure_waits_then_recovers(run_journey):
    result, ctx = run_journey(V2, acts(assess_credit=sequence(failed_with("analyst_unavailable"), ASSESSED)),
                              [("event", APPROVE)])
    assert result["status"] == "approved"
    assert len(ctx.called("assess_credit")) == 2
    assert waits(ctx) == [60.0]

def test_v2_two_transient_failures_extend_to_third_attempt(run_journey):
    seq = sequence(failed_with("reviewer_unavailable"), boom, ASSESSED)
    result, ctx = run_journey(V2, acts(assess_credit=seq), [("event", APPROVE)])
    assert result["status"] == "approved" and len(ctx.called("assess_credit")) == 3
    assert waits(ctx) == [60.0, 120.0]
    assert [a["outcome"] for a in ctx.saved[-1]["assessment_attempts"]] == [
        "reviewer_unavailable", "activity_failed", "unknown"]

def test_v2_transient_then_content_failure_uses_extended_limit_without_wait(run_journey):
    seq = sequence(failed_with("analyst_unavailable"), failed_with("review_not_passed"), ASSESSED)
    result, ctx = run_journey(V2, acts(assess_credit=seq), [("event", APPROVE)])
    assert result["status"] == "approved" and len(ctx.called("assess_credit")) == 3
    assert waits(ctx) == [60.0]

def test_v2_content_failures_stop_at_two_without_wait(run_journey):
    result, ctx = run_journey(V2, acts(assess_credit=lambda _: failed_with("review_not_passed")), [])
    assert result["status"] == "failed" and len(ctx.called("assess_credit")) == 2 and not ctx.timers
    assert ctx.saved[-1]["error"]["message"] == "No reviewed assessment after 2 attempts."

def test_v2_three_transient_failures_fail_after_three_without_trailing_wait(run_journey):
    result, ctx = run_journey(V2, acts(assess_credit=boom), [])
    assert result["status"] == "failed" and len(ctx.called("assess_credit")) == 3
    assert waits(ctx) == [60.0, 120.0]
    assert ctx.saved[-1]["error"]["message"] == "No reviewed assessment after 3 attempts."

def test_v1_input_keeps_two_immediate_attempts_on_transient_failure(run_journey):
    result, ctx = run_journey(START, acts(assess_credit=boom), [])
    assert result["status"] == "failed" and len(ctx.called("assess_credit")) == 2 and not ctx.timers
    assert ctx.saved[-1]["error"]["message"] == f"No reviewed assessment after {ASSESS_ATTEMPTS} attempts."
```

(`ASSESS_BACKOFF_S`·`ASSESS_ATTEMPTS`는 `journey.orchestration`에서 임포트한다.)

`test_validation.py`의 `handle_start` 테스트 옆:

```python
def test_handle_start_stamps_journey_version(...):
    # 유효한 USD 신청 본문에 "journey_version": 1을 넣어 보내도
    # client.start_new의 세 번째 인자["journey_version"] == JOURNEY_VERSION (== 2)
```

기존 유효 본문 도우미를 쓰고, `AsyncMock` 클라이언트의 `get_status`는 `None`을 돌려주게 한다.

- [ ] **Step 3: 실패를 확인한다**

실행: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest tests/orchestrator -q -k "v2 or v1_input or journey_version"`
기대: 새 테스트가 실패한다(대기·연장 없음, `journey_version` 필드 없음 → `extra="forbid"` 검증 오류).

- [ ] **Step 4: 구현한다**

- `models.py`: `_StartRequest`에 `journey_version: int = Field(default=1, ge=1)`을 더한다. 주석: 재생 호환 게이트이고, entry가 새 인스턴스에 찍는다.
- `entry.py`: `start_new` 입력을 `{**req.model_dump(mode="json", exclude_none=True), "journey_version": JOURNEY_VERSION}`로 바꾼다(`JOURNEY_VERSION`은 orchestration에서 임포트).
- `orchestration.py`:
  - 상수 `ASSESS_MAX_ATTEMPTS = 3`, `ASSESS_BACKOFF_S = 60`, `JOURNEY_VERSION = 2`를 `ASSESS_ATTEMPTS` 옆에 둔다.
  - `_TRANSIENT = frozenset({*ROUND_ERROR_CODES, "activity_failed"})`를 둔다.
  - `journey`는 `_assess`에 `req.journey_version`을 넘긴다.
  - `_assess(ctx, retry, doc, consent_id, underwriting, tags, version)`의 시도 루프:
    - `attempt`를 1부터 센다. 상한 `limit`은 `ASSESS_ATTEMPTS`에서 시작한다.
    - 버전 ≥ 2이고 방금 시도의 결과(`attempts[-1]["outcome"]`)가 `_TRANSIENT`이면:
      - `limit = ASSESS_MAX_ATTEMPTS`
      - `transient += 1`
      - 다음 시도가 남아 있으면 `yield ctx.create_timer(_now(ctx) + timedelta(seconds=ASSESS_BACKOFF_S * 2 ** (transient - 1)))`
    - 버전 1이면 이 분기 전체를 건너뛴다.
    - 실패 문구는 실제 시도 횟수를 쓴다.
  - docstring 첫 줄을 새 동작에 맞춘다.

- [ ] **Step 5: 통과를 확인한다**

실행: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest tests/orchestrator -q`
기대: 모두 통과한다. 버전 1 입력을 쓰는 기존 테스트(`test_assessment_failure_retries_once_then_fails_without_officer`, `test_activity_exception_is_an_attempt` 등)는 수정 없이 통과해야 한다.

- [ ] **Step 6: 커밋**

```powershell
git add src/orchestrator/journey/models.py src/orchestrator/journey/entry.py src/orchestrator/journey/orchestration.py tests/orchestrator/conftest.py tests/orchestrator/test_journey.py tests/orchestrator/test_validation.py
git commit -m "feat(journey): 신용 평가 일시 장애 뒤 durable timer 백오프와 3회 연장(journey_version 2)"
```

---

### Task 3: 라이브 배포·회귀 측정(컨트롤러)

**Files:**
- Create: `ops/reports/load-<run>/` (보고서 수집)
- Modify: `docs/runbook/deploy-history.md`(맨 끝에 항목 추가)

**Interfaces:**
- 이전 태스크에서 받는 것: Task 1·2 커밋.
- 다음 태스크에 주는 것: 새 부하 run ID, 에이전트 단계 성공률, p95, 시도 결과 분포, AI 비용.

- [ ] **Step 1: 전체 테스트**

실행: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`
기대: 모두 통과한다(기존 skip 160개 내외).

- [ ] **Step 2: 워크트리 코드로 배포한다**

PowerShell 세션 하나에서 다음을 실행한다. `ROOT` 출력이 워크트리 경로가 아니면 멈춘다.

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONPATH="$PWD\src"
..\..\ama-agent-04\.venv\Scripts\python.exe -c "import ops.deploy as d; print(d.ROOT)"
..\..\ama-agent-04\.venv\Scripts\python.exe -m ops window open --acr
..\..\ama-agent-04\.venv\Scripts\python.exe -m ops deploy orchestrator
```

처리 중인 부하가 없을 때 배포한다.

- [ ] **Step 3: smoke와 부하**

`ops smoke`가 성공한 뒤 `ops load --count 48 --budget 20`, `ops metrics --run <run>`을 실행하고 `ops window close`로 창을 닫는다. 그다음 `.azure\amalend\.env`를 `ama-agent-04\.azure\amalend\.env`로 복사한다.

기대:

- 에이전트 단계 성공률 ≥ 99%, p95 ≤ 10분.
- 과부하가 나오면 `시도 결과`에 일시 장애 다음 `passed`가 보인다.

- [ ] **Step 4: deploy-history 기록과 커밋**

deploy-history에 다음을 적는다.

- 범위
- 배포 순서(함수 앱 이름은 `func-<접미사>`)
- 결과: 성공률, p95, 시도 결과, 반려 범주, AI 비용
- 끝 상태
- 되돌리는 방법: main `1e6e93d`에서 `ops deploy orchestrator`

`docs/runbook/deploy-history.md`와 `ops/reports/load-<run>`을 커밋한다.

---

### Task 4: 문서·장표 정합성

**Files:**
- Modify:
  - `docs/architecture.md:256`(Foundry 실패 모드 행)
  - `docs/agents.md:69`
  - `docs/limitations.md:186,233`
  - `docs/evidence.md:24,54`
  - `docs/cost-model.md:56-58`
  - `docs/business-case.md:99`
  - `docs/demo/qa-bank.md:26`
  - `docs/thought-leadership.md:99,255`
  - `docs/deck/capstone.script.md:53,168`
- Modify:
  - `docs/deck/capstone.pptx`
  - `docs/deck/capstone.en.pptx`(89.5%·"9건" 문구가 있는 텍스트 상자만)

**Interfaces:**
- 이전 태스크에서 받는 것: Task 3의 run ID와 수치, 그리고 계획 1 기준선 `load-20261208180755`(100%, 96/96)와 무효 회차 `load-20261208173750`(과부하 59.8%).

- [ ] **Step 1: 재시도 동작 문구**

`architecture.md`와 `agents.md`의 "한 번 더 시도" 서술을 바꾼다.

- 내용 실패는 2회까지 시도한다.
- 일시 장애는 60/120초를 기다린 뒤 3회까지 시도한다.
- 호출 단위에서는 연결 오류와 429를 3회 재시도한다.
- 근거 링크로 이 계획의 spec을 건다.

- [ ] **Step 2: 증거 수치**

`limitations`, `evidence`, `cost-model`, `business-case`, `qa-bank`, `thought-leadership`의 "에이전트 단계 89.5%"를 최신 측정(Task 3 run, 없으면 `load-20261208180755`)으로 갱신한다.

- 11/30의 89.5%는 이력으로 남긴다.
- 무효 회차의 과부하 59.8%와 이번 재시도 대응을 한 줄로 적는다.
- `limitations.md:233`의 체크박스 문구도 상태에 맞게 고친다.

- [ ] **Step 3: 장표·대본 "9건" 정정과 수치 갱신**

- 대본 53·168행의 "9건은 재시도로 회복"을 PR #93 정정값과 맞춘다. 근거: `docs/limitations.md:186`, 7건 회복, 2건 fail-closed.
- 89.5% 문구는 Step 2와 같은 방식으로 최신 측정과 이력을 함께 적는다.
- PPTX는 해당 텍스트 run만 python-pptx로 치환해 서식을 유지한다.
- 치환 뒤 `msdeck_render`(또는 기존 render 폴더 방식)로 해당 슬라이드를 렌더해 넘침이 없는지 본다.

- [ ] **Step 4: 검증과 커밋**

실행: `..\..\ama-agent-04\.venv\Scripts\python.exe -m pytest tests/docs -q`
기대: 모두 통과한다.

`git commit -m "docs: 신용 평가 재시도 동작과 최신 에이전트 단계 증거, 장표 회복 건수 정정"`
