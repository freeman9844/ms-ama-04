# 동의 삭제 펜스 인벤토리 대조 설계

> 이 문서는 `2026-12-10-consent-fence-precreated-container-design.md`로 대체됐다.

## 1. 문제

C2 배포 뒤 첫 smoke(`job-smoke-a2dh8em`, 신청 `smoke-20261210-080931`)가 동의 삭제 확인에서 실패했다.

- 08:10:25 `assess` 1차 시도가 실패했다. analyst의 `POST /openai/v1/responses`가 HTTP 424를 받았고, 원인은 APIM 뒤 `chat/completions` 500이었다. 08:12:49 재시도는 성공했다.
- 실패한 시도는 `_Session.run`에서 `cleanup(..., complete=False)`로 기록된다. 그래서 `run_consent_agent`가 그 시도의 펜스(`assessment_runs`의 `run_id`)를 풀지 않는다.
- `delete_consent_data`는 `assessment_runs`가 남아 있으면 `foundry_inventory_pending=True`로 증명을 미완료로 두고 `IncompleteDeletion`을 올린다. 타이머(`repair_consent_deletions`)가 다시 시도해도 결과는 같다.
- 이 펜스를 지우는 코드는 어디에도 없다(`activities.py`의 정상 완료 경로뿐).

**근본 원인:** 펜스 설계 자체는 맞다. analyst는 Code Interpreter를 쓰므로, 424를 받기 전 서버 쪽에서 컨테이너가 만들어졌을 가능성을 배제할 수 없다. 다만 `docs/runbook/usd-cutover.md`가 요구하는 "동일 프로젝트 인벤토리와 대상 대조" 경로가 구현되지 않았다. assess 일시 장애 재시도(12-09)가 들어간 뒤로는 모델 500 한 번이면 그 동의의 삭제가 영구히 보류된다. 조기경보와 추심도 같은 `run_consent_agent`를 쓴다.

## 2. 목표와 비목표

**목표**
- 끝난(또는 충분히 오래된) 시도의 펜스를 Foundry 프로젝트 컨테이너 인벤토리로 대조해 자동 해제한다.
- 기존 안전 불변식을 지킨다. 나이만으로, 알려진 ID 정리만으로, 재전달 성공만으로는 펜스를 풀지 않는다.

**비목표**
- 대화 목록 대조는 하지 않는다. 근거는 4절에 있다.
- 다른 동의의 컨테이너를 지우지 않는다.
- smoke 판정 기준은 바꾸지 않는다.

## 3. 설계

### 3.1 펜스 메타데이터

`run_consent_agent`의 `begin`이 `run_id`를 넣을 때 `assessment_run_meta[run_id] = {"started_at": <ISO>}`도 남긴다.

시도가 끝나면(`agent()`가 반환하거나 예외를 던지면) 펜스가 남은 경우 `stopped_at`을 기록한다. 이 기록은 해제가 아니라 "이 클라이언트는 더는 요청을 보내지 않는다"는 표시다. 클라이언트가 타임아웃으로 포기해도 서버는 그 응답을 계속 처리하며 Code Interpreter 컨테이너를 늦게 만들 수 있다. 그래서 `stopped_at` 직후에는 아직 후보가 아니다. 기존 주석("No finally")의 뜻은 유지된다. 펜스는 여전히 남는다.

### 3.2 해제 후보

`assessment_runs` 중 다음 중 하나에 해당하는 펜스가 후보다.
- `stopped_at` 이후 `FENCE_STOP_GRACE`(30분)가 지났다. 그 사이 서버가 만든 컨테이너는 목록에 살아 있는 상태로 잡힌다(유휴 만료 약 20분). sweep 재시도 한도(5분 × 20회) 안에 들어간다.
- `started_at`이 `FENCE_STALE_AFTER`(1시간)보다 오래됐다. 작업자가 죽어 `stopped_at`을 못 남긴 경우다. Flex Consumption 기본 실행 한도(30분)에 중단 유예(30분)를 더한 값이고, sweep 재시도 한도(약 95분) 안에 들어간다.
- 메타데이터가 없다. 이번 변경 전에 생긴 레거시 펜스다.

실행 중인 펜스(`stopped_at` 없음, 1시간 이내)와 막 중단된 펜스(30분 이내)는 후보가 아니다. 겹친 전달의 보호(`test_overlapping_delivery_cannot_release_other_assessment`)는 그대로다.

### 3.3 인벤토리 대조

`FoundryAgents.list_containers(created_after: int) -> list[dict] | None`을 추가한다.
- `GET /openai/v1/containers?limit=100&order=desc&after=<last_id>`로 페이지를 넘기다가, `created_at`이 기준보다 이르거나 `has_more`가 false면 멈춘다.
- 어떤 오류나 형식 이상이 있어도 `None`을 돌려준다. 이는 "인벤토리 미확인"이다.

`delete_consent_data`는 동의를 끝난 상태로 표시한 뒤, 증명을 계산하기 전에 `_reconcile_fences`를 부른다.

1. 후보가 없거나 runner에 `list_containers`가 없으면 아무것도 하지 않는다.
2. 기준 시각 = 후보 중 가장 이른 `started_at` − 5분(시계 오차). 메타데이터가 없거나 읽을 수 없는 레거시 펜스는 동의 문서의 `granted_at` − 5분을 쓴다(동의 전에 생긴 컨테이너에는 이 동의의 데이터가 없다). `granted_at`도 없으면 0(프로젝트 전체)이다.
3. `list_containers(기준)`가 `None`이면 보류한다.
4. 목록에서 `status == "expired"`와 이 동의의 알려진 대상(`foundry_containers`)을 뺀다. 알려진 대상은 같은 호출의 삭제 단계가 지우고 확인한다.
5. 남은 후보는 하나씩 확인한다. 컨테이너를 조회하면 `last_active_at`이 갱신되므로(OpenAI 문서: "Any container operation, like retrieving the container, … will automatically refresh the container's `last_active_at` time"), 목록의 `last_active_at` + `expires_after.minutes`에 시계 오차 5분을 더한 시각이 아직 안 지난 후보는 조회하지 않고 살아 있는 것으로 본다. 그 시각이 지났거나 목록에 만료 정보가 없으면 `container_gone(id)`(`GET /openai/v1/containers/{id}`)로 확인한다. 404나 `status == "expired"`만 사라진 것으로 보고, 그 밖의 응답·오류는 살아 있는 것으로 본다. 살아 있는 컨테이너가 하나라도 확인되면 그 자리에서 멈추고 보류한다. 다른 동의의 실행 중 컨테이너일 수 있으므로 지우지 않고, 주인이 지우거나 만료될 때까지 기다린다. runner에 `container_gone`이 없으면 목록 상태만 쓴다.
6. 남은 것이 없으면, 조건부 쓰기로 후보 `run_id`를 `assessment_runs`와 `assessment_run_meta`에서 뺀다. 그리고 `fence_reconciliations`에 `{runs, cutoff, checked, at}`를 남긴다.

해제 뒤의 흐름은 기존과 같다. 증명은 알려진 대상이 모두 확인 삭제돼야 완료되고, 그 뒤 이벤트와 안내가 나간다.

**운영 관찰(#106 배포 뒤):** 목록 API의 `status`는 늦게 갱신된다. 운영 프로젝트(컨테이너 약 7,300개)에서 smoke가 만든 컨테이너 16개가 `last_active_at` + 20분이 한참 지나도 목록에서는 `running`이었고, 같은 컨테이너의 개별 GET은 `expired`였다. 그래서 목록 상태만으로는 펜스가 풀리지 않았다(`fence_reconcile_deferred reason=live_containers`). 또 레거시 펜스가 기준 0으로 프로젝트 전체를 읽느라 sweep 한 번에 약 4.5분이 걸렸다. 5단계의 개별 확인과 2단계의 `granted_at` 기준은 이 두 문제를 고친다.

**운영 관찰(#107 배포 뒤):** 첫 버전은 목록에서 `running`인 후보를 바로 조회했다. 만료 전(12:50)에 처음 조회된 smoke 컨테이너는 5분마다 조회될 때마다 `last_active_at`이 갱신돼 만료되지 않았고, 같은 id로 계속 보류됐다. 목록의 `last_active_at`은 이 갱신을 반영했다(13:45 sweep 뒤 목록 값 13:45:12). 그래서 5단계는 목록상 만료 시각이 지난 후보만 조회한다. 만료된 컨테이너는 다시 살아나지 않으므로 이 조회는 상태를 바꾸지 않는다.

### 3.4 늦게 보고되는 대상

후보로 해제된 시도가 나중에 대상을 보고하면(1시간 넘게 살아 있던 작업자), `_remember_foundry`의 기존 경로가 처리한다. 즉 `foundry_repair_pending`과 세대 증가로 증명을 다시 연다. 새 코드가 필요 없다.

### 3.5 재시도 한도를 다 쓴 경우

sweep은 증명 `attempts`가 20회(`MAX_SWEEP_DELETION_ATTEMPTS`)에 닿으면 삭제 재시도를 멈춘다. 다른 대상이 모두 확인 삭제됐고 남은 원인이 펜스 대조(`foundry_inventory_pending`)뿐이면, 한도 뒤에도 5분마다 목록 대조만 한다(GET 1회, 원격 삭제 없음). 펜스가 풀리면 `delete_consent_data`를 한 번 불러 증명을 완료한다. 이 수정 전에 한도를 다 쓴 동의(운영 1건)도 이 경로로 풀린다.

## 4. 안전성 근거

- **컨테이너:** 동의 데이터가 올라갈 수 있는 미확인 원격 대상은 Code Interpreter 컨테이너뿐이다. 펜스 시작 이후 프로젝트에 살아 있는 컨테이너가 하나도 없다면, 그 시도가 만든 컨테이너도 없다(지워졌거나 만료됐다).
- **대화:** `FoundryAgents.run`은 대화를 만든 뒤의 모든 실패를 `AgentError(conversation_id, containers)`로 감싸므로 대화 ID는 체크포인트로 기록된다. 대화 생성 요청 자체가 모호하게 실패하면 ID를 모르는 대화가 남을 수 있다. 하지만 입력은 대화 ID를 안 뒤에만 `/responses`로 보내므로 그 대화는 비어 있고 동의 데이터가 없다.
- **보수성:** 목록 실패, 페이지 이상, 개별 확인 실패, 미확인 상태(만료가 아닌 모든 상태)는 모두 보류다. 동시 실행이 많으면 해제가 늦어질 뿐이고 잘못 풀리지는 않는다.
- **레거시 기준:** `granted_at`은 동의를 만들 때 한 번만 기록된다. 평가는 동의 뒤에만 시작되므로 그보다 이른 컨테이너에는 이 동의의 데이터가 없다.

## 5. 영향 범위

- `src/agents/runtime.py`: `list_containers`, `container_gone`
- `src/orchestrator/journey/activities.py`: 펜스 메타데이터(`started_at`, `stopped_at`)
- `src/orchestrator/journey/consent.py`: `_fence_cutoffs`·`_reconcile_fences`, `delete_consent_data` 호출(대조 근거는 동의 문서 `fence_reconciliations`)
- 문서: `docs/runbook/usd-cutover.md`(펜스 문단), `docs/runbook/troubleshooting.md`(삭제 보류 대응)

권한: 오케스트레이터 관리 ID는 이미 `GET /openai/v1/containers/{id}`를 호출한다. 목록 호출에 같은 데이터 권한이 쓰이는지는 배포 뒤 smoke로 확인한다. 실패해도 `None`이 되어 기존처럼 보류될 뿐이다.

## 6. 테스트

- **runtime:** 페이지 넘김, 기준 시각에서 멈춤, HTTP 오류·형식 이상 → `None`. `container_gone`: 404·`expired` → True, `running` → False, 상태 없음·500 → `None`.
- **activities:** 실패 시도 뒤 `stopped_at`이 기록되고 펜스는 남는다.
- **consent:**
  - (재현) 일시 실패 → 재시도 성공 → 삭제가, 살아 있는 컨테이너가 없는 인벤토리로 완료된다.
  - 살아 있는 미확인 컨테이너가 있으면 보류된다.
  - 목록은 `running`이지만 개별 GET이 만료를 확인하면 해제된다.
  - 목록상 만료 시각(+5분)이 지나지 않은 후보는 조회하지 않고 보류한다.
  - 목록 실패면 보류된다.
  - 실행 중 펜스는 후보가 아니다.
  - 레거시 펜스는 `granted_at` − 5분 기준으로, `granted_at`이 없으면 프로젝트 전체 기준으로 대조한다.
- 기존의 "펜스 유지" 테스트는 목록 API가 없는 runner를 쓰므로 그대로 통과해야 한다.

## 7. 배포

PR을 머지하고 승인을 받은 뒤 오케스트레이터만 배포하고 smoke를 돌린다. 지금 운영 Cosmos에 남은 레거시 펜스는 다음 타이머 주기에 대조된다.
