# Durable Functions → Service Bus + Container Apps(+ Sandboxes) 전환 설계

작성 2026-12-18 · 상태: 초안(사용자 승인 전)

## 1. 의도와 이유

사용자는 AMALend의 에이전트 실행 구조를 **"좀 더 에이전트 운영환경 같은 구성"**으로 바꾸고 싶어 한다. 사용자가 말한 운영환경의 뜻은 **"서버리스에 필요시 부하에 따른 자동 확장"**이다.

지금은 Azure Functions Flex Consumption(FC1) 한 앱 안에서 Durable Functions가 신청 여정과 동의 수명주기를 돌리고, 에이전트 호출(`src/agents/runtime.py`)은 Durable 활동 안에서 실행된다. 그래서 다음 한계가 있다.

- 에이전트별로 따로 확장할 수 없다. 가벼운 상태 전이와 수 분짜리 분석가 호출이 같은 인스턴스 풀(최대 40)을 나눠 쓴다.
- 상태 그래프가 Durable 재생(replay) 규칙에 묶여 있다. `journey_version`처럼 재생 호환을 위한 분기가 코드에 쌓인다.
- 분석가 코드 실행은 Foundry `code_interpreter`에 맡겨져 있어, 실행 환경(이미지·egress·격리)을 직접 통제하지 못한다.

사용자는 세 가지 접근 중 **B(Durable 완전 제거, Service Bus 이벤트 + Cosmos 상태)**를 골랐다. Service Bus는 **Premium 유지 + 데모가 없을 때 `ops pause`**로 정했다.

## 2. 목표 · 비목표 · 반목표

**목표**

1. Functions 앱과 Durable 작업 허브(`lending`)를 없앤다. 모든 비동기 처리를 Service Bus 메시지로 구동되는 Container Apps(ACA)로 옮긴다.
2. 처리 단위(여정 구동, 에이전트 단계, 동의, 사후 모니터링)마다 별도 ACA 앱을 두고, KEDA Service Bus 스케일러로 **0에서 N까지** 메시지 적체에 따라 확장한다.
3. 신청 여정과 동의 수명주기를 **Cosmos 문서에 저장되는 명시적 상태 기계**로 다시 쓴다. 상태 그래프는 코드(전이 표)와 문서 그림으로 드러나야 한다(루브릭 A7).
4. 분석가 코드 실행을 **ACA Sandboxes**(microVM, egress 기본 차단)로 옮길 수 있게 한다. 기능 플래그로 켜고, 평가를 통과해야 기본값으로 바꾼다.
5. 기존 동작 계약을 지킨다: 상태 값(`Status`), 문서 스키마, 재시도·백오프, HITL 마감(SLA·미결 종료), 동의 삭제와 삭제 증명, fail-closed.
6. 전환 뒤 USD 균형 48건 부하로 SLO1(p95 ≤ 10분)과 SLO2(에이전트 단계 성공률 ≥ 99%)를 다시 재고, 0→N→0 확장을 실측해 근거 문서에 남긴다.

**비목표**

- 에이전트 지침·모델·검토 기준 변경(분석가 코드 실행 경로 변경은 예외, 목표 4).
- 콘솔 UI와 API 계약 변경. 콘솔은 Cosmos 문서를 읽으므로 화면은 그대로다. 메시지를 보내는 대상만 바뀐다.
- Service Bus Standard 전환. Private Endpoint가 없어 VNet+PE 원칙이 깨진다.
- 멀티 리전 전환, 장표·블로그 갱신(별도 요청).

**반목표** (돌아가더라도 실패로 본다)

- 메시지 재전달 때문에 LLM 단계가 두 번 돌아 비용이 두 배가 되거나, 결과가 두 번 기록되는 것.
- 심사역 결정, 동의 철회, 목적 종료 명령이 유실되는 것.
- 만료·철회된 동의의 원천 데이터 삭제가 누락되거나, 삭제 증명(`deletion_proofs`)이 바뀌는 것.
- pause 뒤 resume했을 때 대기 중이던 타이머(SLA 마감, 동의 만료 등)가 되살아나지 않는 것.
- fail-closed 동작이나 검토 기준을 느슨하게 하는 것.
- 측정하지 않은 확장성·지연 개선을 근거 문서에 주장하는 것.

## 3. 제약

- **네트워크:** 모든 데이터 경로는 VNet + Private Endpoint. 새 ACA 앱은 기존 VNet 통합 환경(`infra/modules/aca-env.bicep`, Consumption 워크로드 프로필)에 둔다. Sandbox Group도 VNet 서브넷을 쓴다.
  - **편차(2026-12-19 배포):** Sandbox Group은 VNet에 연결하지 못했다. 자세한 내용과 격리 방식은 §5.8 편차 메모에 있다.
- **인증:** 키 없는 관리 ID만. KEDA 스케일 규칙도 관리 ID로 Service Bus에 붙는다.
- **Service Bus pause:** pause는 네임스페이스를 **삭제**한다(약 5.8분, resume 약 4.7분). pause 동안 예약 메시지와 미처리 메시지가 모두 사라지고 시스템 전체가 멈춘다. 따라서 **진실의 원천은 Cosmos**이고, Service Bus는 언제든 비워질 수 있는 전달 수단으로 취급한다.
- **ACA Sandboxes는 공개 프리뷰다**(Korea Central 지원, `Microsoft.App/SandboxGroups`). 프리뷰 중단·변경에 대비해 Foundry `code_interpreter`로 되돌릴 수 있어야 한다.
- **루브릭:** 사례 연구의 "Journey orchestrator per application"과 A7(상태 그래프·핸드오프를 의도적으로 쓰고 정당화)을 계속 충족해야 한다. A5(운영: 신뢰성·성능·비용)의 근거도 다시 잰다.
- 실제 Azure를 바꾸거나 비용이 드는 단계(배포, Sandbox Group 생성, 부하, 평가 Job, Functions 삭제)는 **실행 직전에 사용자 승인**을 받는다.

## 4. 접근 비교

| 접근 | 내용 | 장점 | 단점 |
|------|------|------|------|
| A | Durable은 상태 그래프에만 남기고, 에이전트는 Service Bus로 구동되는 ACA 워커(KEDA)로, 코드는 Sandbox로 | 변경 범위가 작고 재생 의미를 유지 | Functions와 ACA 두 런타임을 운영. "서버리스 에이전트 운영환경"이 반쪽 |
| **B (선택)** | Durable 완전 제거. Service Bus 메시지 + Cosmos 상태 기계 + ACA 워커 + Sandbox | 단일 런타임(ACA), 단계별 독립 확장, 상태 그래프가 데이터로 드러남 | 타이머·멱등·동시성을 직접 구현. pause 시 예약 재구성 필요. 작업량이 큼 |
| C | 구조 유지, 코드 실행만 Sandbox로 | 가장 작음 | 확장 구조가 그대로라 사용자의 이유를 충족하지 못함 |

사용자는 **B**를 골랐다.

## 5. 정해진 설계

### 5.1 런타임 구성

| ACA 앱(가칭) | 받는 메시지 | 하는 일 | 확장 |
|------|------|------|------|
| `wk-journey` | 큐 `journey`(세션 = `application_id`) | 신청 상태 기계 전이, 활동 명령 발행 | KEDA, min 0 |
| `wk-agent-assemble` | 큐 `agent-assemble` | 자료 수집 단계(`assemble_data`) | KEDA, min 0 |
| `wk-agent-assess` | 큐 `agent-assess` | 분석·검토(`assess_credit`), Sandbox 코드 실행 | KEDA, min 0 |
| `wk-consent` | 큐 `consent`(세션 = `consent_id`) | 동의 수명주기 상태 기계, 삭제·안내 | KEDA, min 0 |
| `wk-monitoring` | 기존 토픽 `flow.updated`·`repayment.updated` 구독, 큐 `grievances`·`grievance-decisions`·`monitoring-replay`·`restructure-decisions`·`pretranslate` | 기존 일반 핸들러 이전 | KEDA, min 0 |
| `job-wake` | ACA cron Job(1분) | 만기 타이머 깨우기, 발행 대기(outbox) 재전송, 삭제 복구(`sweep_raw_repairs`) | cron |

- `underwrite`, `evaluate_policy`, `request_consent`, `register_monitoring`, `end_consent_purpose`, `save_document`처럼 짧은 단계는 `wk-journey` 안에서 직접 실행한다. 큐를 따로 두는 단계는 **오래 걸리는 에이전트 단계**(자료 수집, 분석·검토)뿐이다. `underwrite`는 거래 분류에서 모델(Decision-1.1, `gpt-5.6-luna` 폴백)을 부르므로 5.4의 실행 중 표시를 똑같이 적용한다.
- 에이전트 실행 코드(`src/agents/*`)와 활동 함수(`journey/activities.py`)는 그대로 쓰고, Functions 바인딩만 걷어낸다.
- 컨테이너 이미지는 하나(공용 코드)로 빌드하고, 앱마다 진입점 인수로 역할을 나눈다.

### 5.2 상태 기계(신청 여정)

- `journey/orchestration.py`의 생성기를 **순수 전이 함수** `transition(doc, event) -> (doc', commands)`로 바꾼다. 입력은 문서와 이벤트(단계 결과, 심사역 결정, 철회, 타이머 만기)이고, 출력은 새 문서와 보낼 명령 목록이다. 입출력·시각은 호출자가 넣는다.
- 상태 값은 기존 `Status`를 그대로 쓰고, 진행 정보는 문서의 새 필드 `run`에 둔다: 현재 단계, 시도 횟수(`assess` 내용 실패 2회, 일시 장애 3회와 60·120초 백오프), 기다리는 이벤트 토큰, 다음 깨우기 시각(`wake_at`), 발행 대기 명령(`outbox`).
- 전이 표는 코드 상수로 두고, 문서(`docs/architecture.md`)에 같은 그래프를 그림으로 싣는다. 이것이 A7의 "의도적인 상태 그래프" 근거가 된다.
- 기존 `journey_version` 1·2 분기는 Durable 재생 호환용이므로 버린다. 버전 3 동작(예외 승인 금액 상한 포함)만 남긴다.

### 5.3 동의 수명주기

- `consent_lifecycle`도 같은 방식으로 전이 함수로 바꾼다. 상태는 `consents` 문서에 둔다: 대기, 갱신 안내 완료, 목적 종료(더 이른 `delete_at`이 이긴다), 삭제 중, 삭제 완료, 삭제 실패.
- 명령(`revoke`, `expire_now`, `remind_now`, `purpose_end`)은 Cosmos inbox `consent_commands`에 먼저 기록되고 큐 `consent`로도 들어온다(5.5b). 철회 명령에 `application_id`가 있고 신청이 진행 중이면, `journey` 큐에 철회 이벤트를 보낸다(지금의 `raise_event`와 같은 의미).
- 삭제 증명(`deletion_proofs`) 형식과 기록 시점은 바꾸지 않는다.

### 5.4 메시지 전달 규칙

- **순서:** `journey`와 `consent` 큐는 세션을 켜고 세션 ID를 각각 `application_id`, `consent_id`로 둔다. 한 신청의 이벤트는 한 번에 하나만 처리된다.
- **동시성:** 문서 갱신은 Cosmos ETag(If-Match)로 한다. 충돌하면 다시 읽고 전이를 다시 적용한다.
- **멱등:** 모든 명령·이벤트의 `MessageId`는 결정적으로 만든다(예: `<application_id>:<단계>:<시도>`). Service Bus 중복 감지를 켠다. 처리자는 문서의 `run` 토큰과 맞지 않는 늦은 메시지를 버린다.
- **발행 일관성(outbox):** 전이 결과 명령은 먼저 문서의 `outbox`에 저장하고, 저장이 끝난 뒤 보낸다. 보내고 나서 `outbox`에서 지운다. 보내기 전에 죽으면 `job-wake`가 다시 보낸다.
- **LLM 단계 중복 방지:** 에이전트 워커는 시작 전에 문서에 "실행 중(시도 번호, 시작 시각)" 표시를 하고, 같은 시도의 결과가 이미 있으면 다시 실행하지 않는다. 메시지 잠금은 자동 갱신하고, 잠금 만료로 재전달된 메시지는 이 표시로 거른다.
- **실패 처리:** 최대 전달 횟수를 넘긴 메시지는 DLQ로 간다. DLQ 적체는 기존 경보 체계(Log Analytics)에 붙인다.
- **사후 모니터링 범위(내 판단):** `wk-monitoring`은 상태 기계로 다시 쓰지 않는다. 기존 핸들러와 기존 멱등 키(재생의 `command_id` 등)를 그대로 옮기고, 지금보다 나빠지지 않는 것만 보장한다. 위 반목표의 "LLM 두 번 실행 금지"는 신청 여정·동의·에이전트 단계에 적용한다. 사후 쪽 재설계는 후속 과제로 `limitations.md`에 적는다.

### 5.5 타이머

- 모든 타이머는 **Cosmos의 `wake_at`이 원천**이다. 짧은 타이머(분석 백오프 60·120초)는 Service Bus 예약 메시지로도 보내 지연을 줄인다. 긴 타이머(SLA 마감·미결 종료, 동의 갱신 안내·만료 365일·목적 종료 30일)는 `job-wake`가 1분마다 만기를 찾아 깨운다.
- 이 구조 덕분에 **pause 뒤 resume 전용 재구성 절차가 따로 필요 없다.** resume 뒤 `job-wake`가 돌면 밀린 만기가 모두 깨어난다. 예약 메시지가 사라져도 같은 경로로 복구된다.
- `job-wake`는 Service Bus가 꺼져 있으면 신청 여정 타이머는 건너뛰고(여정은 pause 동안 멈춘다), **동의 타이머와 동의 명령은 직접 처리한다**(5.5b).

### 5.5a pause 절차(내 판단)

콘솔의 심사역 결정, 철회, 재조정 결정, 사후 재생 체인은 Cosmos에 먼저 남지 않고 메시지로만 존재한다. pause가 네임스페이스를 지우면 이 메시지들이 사라진다. 그래서 콘솔을 Cosmos에 쓰게 바꾸는 대신 **pause 쪽에서 막는다.**

1. `ops pause`는 먼저 유지보수 표시(`SERVICEBUS_ENABLED=false`)를 켜 콘솔 쓰기를 503으로 막는다.
2. 모든 큐·구독의 활성 메시지, 예약 메시지(만기 1시간 안), 문서 `outbox`가 0이 될 때까지 기다린다(상한 시간을 두고, 넘으면 pause를 거부하고 표시를 되돌린다).
3. 그 뒤에 네임스페이스를 지운다. 장기 타이머는 Cosmos `wake_at`에 있으므로 잃지 않는다.

### 5.5b pause 중 동의 처리(사용자 결정: A)

동의 삭제 기한과 대출자의 철회 권리는 pause 중에도 지킨다.

- **삭제:** `job-wake`는 Service Bus 상태와 관계없이 만기된 동의 타이머(만료, 목적 종료 `delete_at`)를 찾아 동의 상태 기계를 **직접** 실행하고 삭제·안내·삭제 증명을 남긴다. 이 경로에는 LLM이 없다. Service Bus가 켜져 있을 때도 같은 코드 경로를 쓰고, 처리자는 문서 ETag로 `wk-consent`와 겹치지 않게 한다.
- **동의 명령:** 콘솔은 동의 명령(`revoke`, `purpose_end` 등)을 Cosmos 새 컨테이너 `consent_commands`에 **먼저 기록**한다(inbox). Service Bus가 켜져 있으면 같은 `MessageId`로 `consent` 큐에도 보내 빠르게 처리하고, 꺼져 있으면 `job-wake`가 1분 안에 inbox에서 집어 처리한다. 처리한 명령은 처리 완료로 표시한다.
- **권한 변경:** 콘솔 관리 ID에 `consent_commands` 컨테이너 하나의 쓰기 권한을 준다. 다른 컨테이너는 읽기 전용 그대로다. 이 변경을 ADR-014에 적는다.
- **신청 여정 쪽 철회:** 철회된 동의에 진행 중 신청이 있으면, 철회 이벤트를 신청 문서의 `outbox`에 넣는다. pause 동안 여정은 멈춰 있고 심사역 결정도 503으로 막혀 있으므로, resume 뒤 철회가 먼저 전달된다.
- 콘솔의 다른 쓰기(신청 제출, 심사역 결정, 재조정 결정, 민원)는 pause 중 503 그대로다.

### 5.6 메시지 생산자 전환

- 콘솔(`src/console/*`), 운영 Job(`src/opsjob/azure.py`), 스모크 Job, 동의 활동(`journey/activities.py`의 `consent-lifecycle`·`consent-commands`)이 Storage 큐 대신 Service Bus 큐로 보낸다.
- Storage 큐 8개는 전환이 끝나면 지운다.
- pause 동안 콘솔의 쓰기 동작(신청 제출, 심사역 결정 등)은 "시스템 일시정지" 안내와 함께 503을 돌려준다. 동의 명령은 예외다(5.5b). 읽기는 Cosmos라 그대로 된다. 지금의 `monitoring-replay` 인라인 처리(Service Bus pause 시 우회)는 없앤다.

### 5.7 사전 번역(pretranslate)

- Cosmos 변경 피드 트리거가 Functions에만 있으므로, **쓰기 시 발행**으로 바꾼다. 4개 원천(`applications`, `loans`, `alerts`, `grievances`)의 문서를 저장하는 지점에서 `pretranslate` 큐로 번역 요청을 보낸다(같은 outbox 규칙).

### 5.8 분석가 코드 실행(Sandboxes)

- Sandbox Group 하나를 VNet 서브넷에 두고, 분석용 Python 이미지(ACR, 사용자 할당 관리 ID로 pull)를 쓴다. egress는 기본 차단, 크기는 작은 등급, 유휴 자동 일시정지·자동 삭제를 켠다.
  - **편차(2026-12-19 배포, `308ebde`):**
    - 라이브 Sandbox Group(`sbx-amalend`)은 Container Apps 환경에 연결하지 않았다. `cae-int`가 Consumption 프로필이라 ARM이 `environmentId`를 `AdcEnvironmentNotExpress`로 거부한다. 그래서 sandbox는 VNet 밖에서 돈다.
    - 격리는 sandbox마다 거는 egress 정책(Deny-all, `trafficInspection` Full, `enforcementMode` Enforced)에 기댄다. 생성 뒤 GET으로 이 정책이 걸렸는지 다시 확인하고, 확인되지 않으면 코드를 실행하지 않는다(fail-closed, `src/agents/sandbox.py`).
    - `ANALYST_CODE_RUNTIME`을 `sandbox`로 바꾸려면 먼저 T16에서 라이브로 두 가지를 확인한다. 하나는 돌려받은 egressPolicy가 Deny/Full/Enforced인지, 다른 하나는 인터넷·VNet 사설 IP·IMDS 접근 시도가 모두 실패하는지다.
- 분석가에게 Foundry `code_interpreter` 대신 함수 도구 `run_python`을 준다. 도구 호출은 `src/agents/runtime.py`의 도구 루프가 받아 Sandbox에서 실행하고 결과를 돌려준다.
- 기능 플래그 `ANALYST_CODE_RUNTIME = foundry | sandbox`. 기본값은 `foundry`로 시작한다.
- **전환 기준(내 판단):** 같은 평가 데이터로 두 경로를 각각 2회 돌린다. 검토 통과율 평균이 `foundry`보다 5%p 넘게 낮지 않고, 안전성 지표(주입 저항, PII 노출, 반사실 일관성)가 하나도 나빠지지 않고, 분석 단계 p95 지연이 20% 넘게 늘지 않을 때만 `sandbox`로 바꾼다. 못 미치면 `foundry`를 유지하고 결과만 기록한다(Sandbox 인프라는 남겨 둔다).
- 현재 `runtime.py`의 `code_interpreter_call` 항목 처리와 비용 항목화(`itemized`)는 Sandbox 경로에도 같은 형태의 기록을 남기게 맞춘다.

### 5.9 전환(컷오버)

- 데모 환경이므로 **진행 중인 Durable 인스턴스를 그대로 옮기지 않고 Cosmos 문서에서 상태를 다시 만든다.** 한 번 실행하는 이전 스크립트가 다음을 한다.
  - 심사역 대기(`AWAITING_OFFICER`, `ESCALATED`) 신청: `sla` 필드로 `run`과 `wake_at`을 채운다.
  - 처리 중간 상태(접수\~평가 완료 사이) 신청: 처음 단계부터 다시 시작하도록 명령을 넣는다.
  - 살아 있는 동의: 만료·갱신·목적 종료 정보로 `wake_at`을 채운다.
- 순서: 새 앱 배포(생산자는 아직 Storage 큐) → Functions 트리거 중지 → 이전 스크립트 → 생산자 전환 → 스모크 → Functions 앱·Durable 허브·Storage 큐 삭제.
- 이전 스크립트가 끝나면 남은 Durable 인스턴스를 모두 종료(terminate)한다. 두 시스템이 같은 문서에 타이머를 이중으로 실행하지 않게 하기 위해서다.
- **롤백(내 판단):** 데모 환경이므로 새 구조에서만 진행된 건은 버려도 된다고 본다. 롤백은 Functions 삭제 전까지만 가능하며, 생산자를 Storage 큐로 되돌리고 Functions 트리거를 켠 뒤 새 쪽 미완료 건은 `failed`로 표시한다. 역방향 이전 스크립트는 만들지 않는다. Functions 삭제는 스모크와 48건 부하가 통과한 뒤에만 한다.

### 5.10 검증

- **단위:** 전이 함수는 표 기반 테스트로 검증한다. 기존 `tests/orchestrator/test_journey.py`, `test_journey_steps.py`, `test_consent_lifecycle.py`의 시나리오(재시도·백오프, SLA 상향·미결 종료, 철회, 잘못된 결정 재대기, 목적 종료, 삭제 실패 재시작)를 그대로 옮긴다.
- **멱등·장애:** 같은 메시지 두 번, 순서 뒤바뀐 늦은 메시지, outbox 미발송 뒤 재시작, 분석 중 복제본 종료(재전달 시 LLM 재실행 없음)를 테스트한다.
- **실환경:** 스모크 Job, USD 균형 48건 부하로 SLO1·SLO2 재측정, 복제본 수 0→N→0 관측, pause→resume 뒤 대기 타이머 복구 확인, pause 중 동의 철회 접수와 만기 삭제 실행 확인.
- **min 0과 SLO1이 부딪힐 때(내 판단):** 한 신청이 큐를 다섯 번 건너므로 단계마다 0에서 시작하는 지연이 쌓일 수 있다. 기본은 모든 앱 min 0이다. 48건 부하에서 SLO1을 못 맞추면 `wk-journey`만 min 1로 올려 다시 재고, 그 비용과 결과를 둘 다 기록한다. SLO를 맞추려고 측정값을 고르지 않는다.
- **문서:** `pytest tests/docs`가 통과해야 한다.

### 5.11 문서

새 ADR(ADR-014, Durable → Service Bus + ACA)을 쓰고, `docs/architecture.md`(Durable 언급과 그림), `docs/AGENTS.md`, `docs/cost-model.md`(Functions 제거, ACA·Sandbox 추가), `docs/limitations.md`, `docs/evidence.md`, `docs/deploy-history.md`를 고친다. 측정한 것만 적는다.

## 6. 빌더에게 남기는 것

- ACA 앱 이름, 큐 이름, 스케일 규칙 수치(메시지 수 기준, 최대 복제본), CPU·메모리 크기.
- `run` 필드의 정확한 스키마와 전이 표의 내부 단계 이름.
- 잠금 기간, 최대 전달 횟수, 중복 감지 창, `terminationGracePeriodSeconds`.
- Sandbox 이미지 구성(분석에 쓰는 라이브러리), 등급, 유휴 시간.
- Bicep 모듈 구성(기존 `container-app.bicep` 재사용 여부), 역할 할당 범위.
- 작업 순서와 PR 분할.
