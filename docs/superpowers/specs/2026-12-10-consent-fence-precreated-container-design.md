# 동의 펜스: 대상 사전 기록 설계 (컨테이너 미리 만들기)

## 1. 왜 바꾸는가

동의 삭제 펜스(`assessment_runs`)는 "이 시도가 우리가 모르는 원격 대상을 만들었을 수 있다"는 표시다. 지금은 analyst가 Code Interpreter를 `{"type": "auto"}`로 쓴다. 그래서 컨테이너는 `/responses` 처리 중 서버가 만들고, 응답이 실패하면 그 ID를 알 길이 없다. 이를 메우려고 프로젝트 전체 컨테이너 목록과 대조하는 경로를 만들었다(#105~#108). 그런데 고칠 때마다 Foundry 동작에서 새 문제가 나왔다.

- 목록의 `status`가 늦게 갱신된다.
- 레거시 펜스는 프로젝트 전체(약 7,300개)를 읽는다.
- 개별 조회가 `last_active_at`을 갱신해 컨테이너를 살려 둔다.

또 일시 실패 한 번이면 30분 유예 때문에 smoke의 동의 삭제 확인(300초)이 실패한다.

근본 원인은 "데이터가 들어갈 대상을 나중에 알게 되는 구조"다. 이번 변경은 대상을 먼저 만들고 기록한 뒤 데이터를 보내도록 순서를 바꾼다. 그러면 모르는 대상 자체가 생기지 않으므로 목록 대조를 없앨 수 있다. 사용자는 12-10에 최소 수정(A, #108)을 먼저 배포하고 이 구조 수정(B)을 따로 설계하기로 했다.

## 2. 실측 (2026-12-10, 운영 프로젝트 `proj-lending`, 배포 창 안)

테스트 agent `spike-ci-container`(모델 `gpt-5.6-luna`)로 확인했다. 사용한 리소스는 모두 삭제했다.

- `POST /openai/v1/containers` → 200, `status: running`.
- agent 정의의 도구를 `{"type": "code_interpreter", "container": "{{container_id}}"}`로 두고 `structured_inputs.container_id`(required, string)를 선언하자 버전 생성이 성공했다.
- `/responses`에 `structured_inputs: {"container_id": <미리 만든 ID>}`를 넘겨 2회 호출했다. 두 번 모두 `code_interpreter_call.container_id`가 미리 만든 ID와 같았다. 모델이 다른 컨테이너를 만들지 않았다.
- `structured_inputs`를 빼고 호출하면 400 `invalid_payload`("Required inputs [container_id] not provided")로 거부되고, 아무것도 만들어지지 않는다.
- 삭제(`DELETE`) 뒤 `GET`은 404다.
- 운영과 같은 APIM 연결 경로(모델 `gw-analyst/gpt-5.6-sol`)로 반복해도 결과가 같았다. 2회 모두 미리 만든 컨테이너를 썼다. 컨테이너 지정은 Agent Service가 처리하고, 게이트웨이는 모델 호출만 받는다.

근거 문서: Microsoft Learn "Customize Agent Behavior at Runtime with Structured Inputs". 이 문서는 Code Interpreter `container (string)`을 "Container ID for a preconfigured container"로 설명한다. 이 기능은 preview다.

## 3. 목표, 비목표, 실패 조건

**목표**
- Foundry에 동의 데이터가 들어갈 수 있는 대상(대화, 컨테이너)은 데이터를 보내기 전에 그 ID가 동의 문서에 기록된다.
- 시도가 실패하면(일시 오류 포함) 펜스가 바로 풀리고, 동의 삭제는 기록된 대상을 지우는 것만으로 완료된다.
- 컨테이너 목록 대조 코드(`list_containers`, `container_gone`, `_confirmed_live`, `_listed_expiry`, cutoff와 유예 계산)를 없앤다.

**비목표**
- 삭제 증명 형식, 이벤트, 안내 흐름은 바꾸지 않는다.
- 응답 출력 검사(`_collect_containers`의 "Incomplete response inventory")의 판정 기준은 바꾸지 않는다.
- Code Interpreter를 쓰지 않는 agent의 동작은 대화 사전 기록 외에는 바꾸지 않는다.

**범위:** 동의 데이터를 Foundry로 보내는 경로 전부다. 펜스 안의 analyst·reviewer, 조기경보, 추심과 펜스 밖의 거래 분류 보조(`txn-classifier`, `LlmFallback`)가 해당한다. 담당자용 채팅(`officer_chat`, 호출 직후 대화 삭제), 번역(`translator`), 안내문(`notices`)은 동의 원천 데이터를 보내지 않으므로 범위 밖이다.

**실패 조건** (동작하더라도 실패로 본다)
- 범위 안 경로에서 `/responses` 호출이 대상 기록보다 먼저 나가는 경우가 하나라도 남는다.
- 동의가 끝난 뒤 새 대상이 기록되거나 데이터가 전송된다.
- 기록 안 된 컨테이너를 썼을 가능성이 있는 옛 펜스를 증거 없이 푼다.

## 4. 접근 방식

| | ① 대상 사전 기록 + 목록 대조 제거 **(선택)** | ② ①에 목록 대조를 예비로 유지 | ③ `auto` 유지 + smoke 허용치만 조정 |
|---|---|---|---|
| 내용 | 대화와 컨테이너를 먼저 만들고 기록한 뒤 호출한다. 펜스는 시도가 끝나면 바로 풀린다. | ①과 같다. 다만 대상 기록이 없는 펜스는 기존 목록 대조로 처리한다. | 현재 구조(#108)를 유지한다. |
| 장점 | 모르는 대상이 없다. 코드가 줄고 해제가 즉시다. | 옛 펜스도 자동으로 풀린다. | 변경이 없다. |
| 단점 | Python을 안 쓰는 심사에서도 빈 컨테이너가 하나 생긴다. preview 기능에 의존한다. | 문제 많던 코드가 그대로 남는다. 막아 줄 실제 사례가 없다. | 근본 원인이 남는다. |

사용자는 ①을 골랐다. ②의 예비 경로가 막아 줄 사례는 "컨테이너는 만들었으나 기록 전에 중단"뿐이다. 이 컨테이너에는 데이터가 없고 20분 유휴 뒤 만료된다.

## 5. 설계

### 5.1 agent 정의

- `ANALYST_TOOLS`의 Code Interpreter를 `{"type": "code_interpreter", "container": "{{container_id}}"}`로 바꾼다.
- `AgentSpec.definition()`은 도구 중 이 템플릿을 쓰는 것이 있으면 `structured_inputs: {"container_id": {"description": ..., "required": true, "schema": {"type": "string"}}}`을 함께 낸다.
- 템플릿 이름 `container_id`는 상수 하나로 둔다.
- 정의가 바뀌므로 `ensure_agent`가 새 버전을 만든다. 기존 버전 고정 동작은 그대로다.

### 5.2 `FoundryAgents.run`: 만들고, 기록하고, 보낸다

`run(spec, input_text, handlers, *, max_rounds=6, register=None)` 순서:

1. `ensure_agent`
2. `POST /openai/v1/conversations` → `conversation_id`
3. spec이 Code Interpreter 템플릿을 쓰면 `POST /openai/v1/containers`(`expires_after` 20분, last_active_at 기준) → `container_id`. 만든 ID는 `containers` 목록 맨 앞에 넣는다. 그래서 성공이든 실패든 `AgentRun.containers`나 `AgentError.containers`에 들어가 기존 정리 경로가 지운다.
4. `register`가 있으면 `register(conversation_id, [container_id] 또는 [])`를 부른다. 여기서 예외가 나면 다음과 같이 처리한다.
   - 만든 대상은 모두 즉시 삭제를 시도한다(best effort). 아직 데이터가 없는 빈 대상이다.
   - 그 예외를 **그대로** 올린다. `AgentError`로 감싸지 않는다.
5. `/responses`. Code Interpreter 템플릿을 쓰면 요청마다 `structured_inputs: {"container_id": ...}`를 넣는다.
6. 응답 출력에서 `code_interpreter_call.container_id`가 미리 만든 ID와 다르면 기존처럼 `containers`에 추가하고(정리 대상) `log.warning("unexpected_container")`를 남긴다. 실측상 일어나지 않지만, 일어나도 그 ID는 실행 뒤 체크포인트로 기록된다.

`register`가 없으면(평가 runner, 동의 없는 호출) 1→2→3→5 순서다. 이때도 컨테이너는 `run.containers`로 정리된다.

### 5.3 `_Session`과 agent 함수

- `_Session(runner, checkpoint, register=None)`: `register`를 `runner.run(..., register=...)`로 넘긴다.
- `_Session.run`의 `except Exception`이 등록 예외(`ConsentEnded` 등)를 심사 오류로 삼키면 안 된다. `_Session`이 `register`를 감싸 등록 중 예외를 표시해 두고, `runner.run`이 실패하면 그 예외를 다시 올린다. 구현 방법은 builder가 정한다. 요구 조건은 다음 두 가지다.
  - 등록이 실패한 시도는 심사 결과(`flags`, `error`)를 만들지 않는다.
  - 그 예외는 `run_consent_agent`까지 올라간다.
- `AgentRunner` 프로토콜의 `run`에 `register` 키워드(기본 `None`)를 더한다. 테스트 fake와 `evals/runner.py`가 이 키워드를 받아야 한다.
- `assess`, `usd_early_warning`, `collections`의 agent 함수는 `register`를 받아 `_Session`에 넘긴다. `notices`는 범위 밖이므로 바꾸지 않는다.
- `GatewayRunner.run`은 `**kwargs`를 그대로 넘기므로 바꿀 필요가 없다. 다만 `register`가 전달되는지 테스트로 확인한다.

### 5.3a 거래 분류 보조 (`txn-classifier`)

- `LlmFallback(runner, model, register=None)`은 `runner.run(..., register=register)`로 넘긴다.
- `_semantic`은 동의 ID로 대화만 기록하는 `register`를 만든다. 펜스(`run_id`)는 쓰지 않는다. 규칙은 5.4와 같다. 동의가 끝났으면 기록하지 않고 `ConsentEnded`를 올린다.
- `_semantic`의 `except Exception`이 `ConsentEnded`를 분류 오류로 바꾸면 안 된다. 끝난 동의의 심사는 멈춘다. 지금도 뒤의 `run_consent_agent`에서 `ConsentEnded`로 멈추므로 결과는 같고, 시점만 빨라진다.
- 실행 뒤의 `finally: _remember_foundry(...)`는 유지한다. 이미 기록된 ID는 건너뛴다.

### 5.4 `run_consent_agent`: 펜스 수명

- `begin`은 지금처럼 `run_id`와 `started_at`을 기록하고, 메타에 `"targets": "registered"`를 더한다. 이 표시가 있는 펜스만 5.5의 규칙으로 풀 수 있다.
- `register(conversation_id, container_ids)`
  - 조건부 쓰기 하나로 대상을 `foundry_conversations`와 `foundry_containers`에 기록한다. 컨테이너는 `{"id": ..., "deleted": False}`로 넣는다.
  - 동의가 이미 끝났으면 **아무것도 기록하지 않고** `ConsentEnded`를 올린다(결정: 작성자). 이 대상은 아직 데이터가 없는 빈 대상이고, 5.2의 4단계에서 runtime이 바로 삭제를 시도한다. 이렇게 하면 완료된 삭제 증명과 안내가 빈 대상 때문에 다시 열리지 않는다. 기존 `_remember_foundry`의 "끝난 동의 → `repair_foundry`·세대 증가" 경로는 실행 뒤 보고(데이터가 이미 들어간 대상)에만 남는다.
  - 기록과 동의 종료 표시는 같은 동의 문서의 조건부 쓰기(ETag)라서 순서가 정해진다. 다음 중 하나만 일어난다.
    - 기록이 먼저면, 삭제가 그 대상을 지운다.
    - 종료가 먼저면, 기록이 거부되고 데이터는 보내지지 않는다.
- 실행 뒤 체크포인트(`_Session.cleanup` → `checkpoint`)는 지금처럼 대상과 `deleted` 여부를 기록한다. 이미 기록된 컨테이너 ID면 `deleted`만 갱신한다. 지금은 같은 ID를 건너뛰므로 고쳐야 한다.
- 시도가 끝나면 **성공이든 예외든** 펜스(`run_id`)를 바로 뺀다.
  - 기존의 `complete`/`enumerated` 판정과 `_mark_stopped`의 `stopped_at`은 펜스 해제 조건에서 빠진다.
  - 응답 출력 검사가 불완전하다고 판정해도 펜스는 풀린다. 이 시도가 쓴 컨테이너는 미리 기록된 하나뿐이기 때문이다.
- 펜스 해제 쓰기 자체가 실패하면(Cosmos 오류) 5.5의 stale 해제가 덮는다.

### 5.5 남은 펜스 처리 (`consent.py`)

목록 대조를 없애고 `_release_stale_fences(deps, consent)`로 바꾼다. 원격 호출은 없다.

- `targets == "registered"`이고 `started_at`이 `FENCE_STALE_AFTER`(1시간)보다 오래된 펜스는 푼다. 작업자가 죽어 5.4의 해제를 못 한 경우다.
  - 대상은 모두 이미 기록돼 삭제 단계가 지운다. 그래서 1시간은 안전 조건이 아니라 "그 작업자가 끝났다"를 보장하는 여유다(Function 실행 한도 30분).
  - `fence_reconciliations`에 `{runs, reason: "stale", at}`를 남긴다.
- 표시가 없는 펜스(이 변경 전의 옛 펜스)는 자동으로 풀지 않는다. 실패 조건 3을 지키기 위해서다. 그 대신 다음 두 가지로 처리한다.
  - `log.warning("fence_legacy_pending ref=…")`를 남긴다.
  - 배포 전 확인(7절)으로 옛 펜스가 0건임을 보장한다.
- `delete_consent_data`와 `_fence_released`(시도 한도 뒤 경로)는 `_reconcile_fences` 대신 이 함수를 부른다.
- 다음 상수를 삭제한다: `FENCE_STOP_GRACE`, `FENCE_CLOCK_SKEW`. 다음 함수를 삭제한다: `_fence_cutoffs`, `_granted_cutoff`, `_listed_expiry`, `_confirmed_live`, `_reconcile_fences`.
- `runtime.py`의 `list_containers`와 `container_gone`을 삭제한다. 삭제 검증용 `container_exists`는 유지한다.

### 5.6 smoke

5.4로 일시 실패 뒤에도 펜스가 즉시 풀리므로 300초 확인은 그대로 둔다. 다만 실패 메시지에 증명의 `foundry_inventory_pending` 값을 넣어, 펜스 때문인지 대상 삭제 실패 때문인지 구분되게 한다(builder 재량의 작은 변경).

## 6. 안전성 근거

- **데이터가 들어가는 경로는 `/responses` 하나다.** 이 호출은 5.2의 4단계 등록이 성공한 뒤에만 나간다. 따라서 데이터가 있는 대화나 컨테이너는 모두 동의 문서에 기록돼 있다.
- **기록 전에 남을 수 있는 대상은 비어 있다.** 대화나 컨테이너를 만든 직후, 기록 전에 중단되면 기록 안 된 대상이 남을 수 있다. 하지만 그 대상은 비어 있다. 컨테이너는 20분 유휴 뒤 만료된다.
- **클라이언트가 포기해도 서버 쪽 응답은 기록된 대상만 쓴다.** 컨테이너가 템플릿으로 고정돼 있기 때문이다(실측). 삭제가 404로 확인된 대상은 다시 살아나지 않는다.
- **동의 종료 뒤의 신규 등록은 막힌다.** 5.4의 조건부 쓰기가 막는다. 같은 시도의 두 번째 `runner.run`(예: reviewer)도 등록 단계에서 멈춘다.

## 7. 배포와 전환

1. 배포 전에 운영 Cosmos `consents`에서 `assessment_runs`가 비어 있지 않은 문서 수를 조회한다(배포 창 안). 0건이 아니면 배포를 멈추고 보고한다(12-10 14:35 기준 0건).
2. 오케스트레이터 배포 → smoke. smoke의 `agent`·`consent` 확인으로 다음 두 가지를 본다.
   - 새 analyst 버전 생성과 `structured_inputs` 경로가 동작한다.
   - 증명이 완료된다.
3. 배포 중 옛 인스턴스가 처리하던 시도는 표시 없는 펜스를 남길 수 있다. 1단계 직후부터 smoke 전까지 사용자 트래픽이 없으면 생기지 않는다. 생기면 `fence_legacy_pending` 로그로 보이고, 운영자가 컨테이너 만료(20분)를 확인한 뒤 수동으로 푼다. 절차는 `troubleshooting.md`에 둔다.
4. **위험:** `structured_inputs`가 preview라 동작이 바뀌면 `/responses`가 400을 낸다. 그러면 analyst가 실패하고 기존 대체 경로(`FLAG_ASSESSMENT_UNAVAILABLE`)로 간다. 데이터 유출 방향의 실패는 아니다.

## 8. 영향 범위

- `src/agents/runtime.py`: `AgentSpec.definition`, `run`(컨테이너 생성, `register`, `structured_inputs`). `list_containers`와 `container_gone`은 삭제.
- `src/agents/underwriting.py`: `ANALYST_TOOLS`, `AgentRunner`, `_Session`, `assess`
- `src/agents/usd_early_warning.py`, `src/agents/collections.py`: `register` 전달
- `src/agents/txn_classify.py`(`LlmFallback`), `src/orchestrator/journey/activities.py`(`_semantic`): 5.3a
- `src/evals/runner.py`: 프로토콜 키워드
- `src/orchestrator/journey/activities.py`: `run_consent_agent`, `_remember_foundry`(`deleted` 갱신). `_mark_stopped`는 펜스 해제로 대체.
- `src/orchestrator/journey/consent.py`: 5.5
- `src/ops/smoke_checks.py`: 실패 메시지
- 테스트: `tests/agents/test_runtime.py`, `tests/orchestrator/test_consent_lifecycle.py`, 그 밖에 fake runner를 쓰는 테스트
- 문서
  - 기존 펜스 설계 문서 머리에 "이 문서로 대체됨" 한 줄을 넣는다.
  - `docs/runbook/usd-cutover.md`와 `troubleshooting.md`의 펜스 문단을 고친다.
  - `deploy-history.md`에 #108 배포 결과를 추가한다: smoke `job-smoke-m8o900p` 성공, 14:10~14:30 조회 없는 보류, 14:35 `dc0a2709…` 해제.

## 9. 테스트 (실패를 먼저 확인)

- **runtime**
  - 템플릿 도구가 있으면 `definition()`에 `structured_inputs`가 들어간다.
  - 호출 순서는 conversations → containers → register → responses다. 모든 `/responses` 본문에 같은 `container_id`가 들어간다.
  - `register` 예외 시 `/responses`가 0회이고, 만든 대화와 컨테이너에 삭제를 시도하며, 같은 예외가 올라온다.
  - 응답이 다른 container_id를 쓰면 정리 목록에 추가된다.
  - Code Interpreter가 없는 spec은 컨테이너를 만들지 않는다.
- **underwriting**: 등록 예외가 심사 오류로 삼켜지지 않고 올라간다.
- **txn-classifier**: 호출 전에 대화가 동의에 기록된다. 동의가 끝났으면 `/responses`가 0회이고 `ConsentEnded`가 `_semantic` 밖으로 올라간다.
- **gateway**: `GatewayRunner`가 `register`를 넘긴다.
- **consent/activities**
  - 일시 실패한 시도 → 펜스 즉시 해제 → 삭제가 대상 삭제만으로 완료된다. 이것이 smoke 실패의 재현이다.
  - 동의가 끝난 뒤의 등록은 `ConsentEnded`이고, `/responses`가 0회다.
  - 표시 있는 펜스가 1시간을 넘으면 원격 호출 없이 풀린다. 1시간 안이면 남는다.
  - 표시 없는 옛 펜스는 풀리지 않고 경고를 남긴다.
  - 사후 체크포인트가 이미 기록된 컨테이너의 `deleted`를 갱신한다.
- 목록 대조 전용 테스트(`Inventory` fake, probe와 유예 테스트)는 삭제한다. 겹친 전달 보호 테스트는 새 규칙에 맞게 유지한다.

## 10. builder에게 남긴 것

- `_Session`이 등록 예외를 전달하는 구체적 방법
- 컨테이너 생성 요청의 `name` 값(예: spec 이름)
- 로그 문구
- 테스트 fake 정리 방식
