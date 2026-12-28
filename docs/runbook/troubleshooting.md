# 문제 대응 (troubleshooting)

증상별로 찾아보는 문제 대응 모음입니다. 항목은 README의 단계별 `문제 대응` 절(P2~P6b)을 **원문 그대로** 주제별로 묶은 것이고, 항목 끝의 `(P5b)` 같은 표시는 원문이 있던 단계입니다. 당시 기준의 명령·수치이므로 단계별 맥락은 [deploy-history](deploy-history.md)를 함께 봅니다.

2026-12-19부터 신청 여정·동의·사후 감시는 Durable Functions가 아니라 Service Bus 워커와 `job-wake`가 처리합니다([ADR-014](../adr/ADR-014-servicebus-aca-runtime.md)). Functions·Storage 큐를 전제로 한 Durable 시기 항목은 Functions를 지우며(T17) 뺐습니다. 지금 런타임의 증상은 [아래 절](#service-bus--aca-런타임)을 먼저 봅니다.

## 배포·네트워크

- Decision 배포(`decision-1-1`, 모델 `Microsoft-Decision-1.1`; 2026-11-28 `decision-1`/`Microsoft-Decision-1`에서 교체)가 SKU/지역 오류로 실패하면 `azd env set DECISION_MODEL_SKU DataZoneStandard` 후 다시 프로비저닝합니다([ADR-002](../adr/ADR-002-model-deployment.md) 전환 조건). 배포 이름에는 예약어 `Microsoft`를 쓸 수 없어 모델 이름과 다르게 둡니다. (P2)
- 재시도 전에 capability host가 이미 만들어졌는지 확인합니다. `Succeeded`면 `azd env set DEPLOY_CAPHOST false`: (P2)
  ```powershell
  $sub = azd env get-value AZURE_SUBSCRIPTION_ID; $acct = azd env get-value AI_ACCOUNT_NAME
  az rest --method get --url "https://management.azure.com/subscriptions/$sub/resourceGroups/rg-amalend/providers/Microsoft.CognitiveServices/accounts/$acct/projects/proj-lending/capabilityHosts/caphost-lending?api-version=2025-04-01-preview" --query properties.provisioningState -o tsv
  ```
- 쿼터 오류: `az cognitiveservices usage list -l koreacentral -o table`로 확인하고 `infra/main.bicep`의 `capacity`를 낮춥니다. (P2)
- `ops deploy`가 "ACR 빌드 창" 오류: `python -m ops window open --acr` 후 다시 실행합니다. (P3)
- `health:*`가 404: 앱이 아직 자리표시 이미지입니다. `azd env get-value SERVICE_POLICY_IMAGE_NAME`을 확인하고
  `python -m ops deploy policy`(또는 `mockapi`)를 다시 실행합니다. (P3)
- 운영자 PC 공인 IP가 연결마다 바뀌어 Foundry 접근이 403: `ops window status`의 IP를 확인하고 `window open --ip <현재 IP>`로 다시 엽니다. 콘솔이 403이면 App Gateway WAF가 막은 것입니다. `window open`은 `CONSOLE_IP`가 비어 있을 때만 정하므로 `python -m ops waf ip-filter on --ip <현재 IP>`로 갱신합니다([deploy](deploy.md#운영자-ip가-바뀔-때)). (P6b, 2026-12 갱신)

## 신청 여정·오케스트레이터

- `journey`가 `awaiting_officer`에 도달하지 못함: [아래 절](#service-bus--aca-런타임)의 `journey` 큐·`wk-journey` 확인을 봅니다.
- `journey`가 `failed`: 결과의 `error.stage`(`request_consent`, `assemble_data`, `underwrite`)로 구간을 찾습니다.
  `assemble_data`는 Foundry 에이전트 호출, 나머지는 Mock API·정책 엔진 연결 문제입니다. (P3)
- 대출 목록이 비어 있음: P5a 배포 전에 승인한 신청은 `loans` 문서가 없습니다. 새로 신청해 승인합니다. (P5a)
- 재생 상태가 `재생 실패`: 화면의 오류와 App Insights `traces`(`journey.monitoring`)를 봅니다. 버튼으로 바로 다시 시작할 수 있습니다. (P5a)
- Service Bus 모드에서 주차가 멈춤: 다음 주차 메시지가 유실돼 15분 넘게 `재생 중`·같은 주차에 머물면 job-wake가 `monitoring-replay` 큐로 복구 명령을 보내고 `wk-monitoring`이 그 주차를 다시 발행합니다(job-wake 로그 `'replay': 1`, 워커 로그 "멈춘 재생 주차를 다시 발행"). 같은 주차를 3번 다시 내도 이어지지 않으면 `재생 실패`(`replay_week_lost`)로 기록되니 버튼으로 다시 시작합니다. 주차는 처리됐는데 추심 건이 `open`인 채 멈춘 경우(`repayment.updated` 유실, 26주차 포함)도 같은 방식으로 그 추심 메시지를 다시 발행합니다(워커 로그 "멈춘 재생의 추심 메시지를 다시 발행", 같은 3회 상한). 원인은 `flow.updated/early-warning`·`repayment.updated` 구독의 dead-letter에서 확인합니다. 마지막 주차 진행 뒤 24시간이 지난 재생은 자동 복구 대상이 아닙니다. (P5a, 2026-12-28)
- 재생이 `심사역 결정 대기`·`고객 응답 대기`·`재개 확인 대기`에서 멈춤: 정상입니다. 주차 처리 뒤 대기 항목이 남으면 재생이 멈추고, 대출 화면 위 배너가 남은 항목을 이 순서로 보여 줍니다(`HOLD_ORDER`, `src/orchestrator/journey/holds.py`). 심사역 항목이 하나라도 있으면 `심사역 결정 대기`, 고객 응답만 남으면 `고객 응답 대기`입니다. 항목별로 이렇게 풉니다. (P9, 2026-11-11)
  - `추심 승인 대기`(`collections_proposal`): 미납 추심 건의 `추심 제안` 카드에서 `추심 제안 결정`(승인·수정 후 승인·반려)을 보냅니다. 심사역 승인으로 간 미납 주차는 이 항목으로 멈춥니다(저위험 첫 연체를 에이전트가 자동 발송한 주차는 멈추지 않고, 카드에 `에이전트 발송(자동, 사전 승인 문구)`가 보입니다. [ADR-013](../adr/ADR-013-agent-autonomy-mapping.md)). 발송 결과가 `보류`(연락 시간 밖·7일 7회 초과)여도 결정은 끝난 것이고 다시 보내지 않습니다.
  - `고객 응답 대기`(`customer_response`): 높음 경보 2단계로 연 `상환 플랜 제안`입니다. 고객 콘솔 `상환 플랜` 메뉴에서 고객이 옵션을 고르거나(`지금 일정 유지`면 바로 끝남), 심사역이 대출 화면의 `고객 응답 없이 계속`으로 제안을 만료시킵니다.
  - `플랜 변경 승인 대기`(`plan_change`): 고객이 상환일 이동·분할을 골랐습니다. `플랜 변경 요청` 카드의 `플랜 변경 결정`(승인·반려, 반려는 사유 필수)을 보냅니다. 승인하면 아직 공개되지 않은 주차의 상환 일정이 바뀝니다.
  - `재조정 결정 대기`(`restructure`): 추심 제안을 승인·수정할 때 심사역이 `재조정 상담 요청도 만들기`를 체크해 만든 요청입니다. `재조정 상담 요청`의 `재조정 결정`(승인·거절)을 보냅니다.
  - 항목이 모두 끝나면 `재개 확인 대기`가 되고 [이어서 재생]·[여기서 종료]를 고릅니다. 결정 폼은 재생 중에는 잠기고 멈춘 뒤에 열립니다. 결정을 보냈는데 항목이 그대로면 `restructure-decisions` 큐의 DLQ와 App Insights `traces`(`journey.monitoring`)를 봅니다.
  - 주차는 앞 주차(미납이 있으면 추심 제안까지)가 끝나야 다음 주차가 발행됩니다. 추심은 미납 주차에만 돌며, 미납 주차에서 멈춰 있는데 추심 제안이 안 보이면 `repayment.updated/collections` 구독의 dead-letter도 봅니다.

## Service Bus + ACA 런타임

2026-12-19 전환 뒤 증상입니다. 이름은 `azd env get-values`의 `AZURE_RESOURCE_GROUP`·Service Bus 네임스페이스·`WK_*_APP_NAME`·`WAKE_JOB_NAME`에서 읽습니다. 절차는 [배포](deploy.md#service-bus--aca-런타임)에 있습니다.

- **큐가 쌓이거나 DLQ 경보(`alert-sb-deadletter`)가 울림:** 큐별 활성·DLQ 수를 봅니다. DLQ 메시지는 워커가 처리하지 못한 것이므로 해당 워커 로그(`ContainerAppConsoleLogs_CL`, 앱 이름 `wk-*`)에서 원인을 찾습니다.
  ```powershell
  az servicebus queue show -g <resource-group> --namespace-name <servicebus-namespace> -n <queue> --query countDetails
  ```
- **`journey`가 `awaiting_officer`에 도달하지 못함:** `journey` 큐가 비었는지, `wk-journey`·`wk-agent-assemble`·`wk-agent-assess`가 KEDA로 깨어났는지(`ContainerAppSystemLogs_CL`의 `KEDAScaleTargetActivated`) 봅니다. 처리 중 멈춘 단계는 `job-wake`가 30분 뒤 다시 보냅니다(`stale`).
- **원격 단계가 워커에 잡히지 않음(`run.dispatch`가 남음, 2026-12-25):** 브로커는 `agent-assemble`·`agent-assess` 명령을 받았는데 워커가 잡기 전에 메시지가 DLQ로 갔거나 지연된 경우입니다. 신청 문서의 `run.dispatch`(`token`·`due`·`resends`)가 있고 `run.running`이 없으면 이 상태입니다. Cosmos `applications`에서 `SELECT c.id, c.run.dispatch FROM c WHERE IS_DEFINED(c.run.dispatch) AND NOT IS_OBJECT(c.run.running) AND c.run.phase != 'done'`로 찾습니다. `job-wake`는 `due`(브로커 수신 뒤 30분)가 지나면 같은 단계를 새 MessageId(`<app>:<token>:redispatch:<n>`)로 다시 보내고 기한을 30분 늘립니다(`job-wake 완료` 요약의 `redispatch` 수). 원래 명령이 늦게 와도 같은 토큰이라 한 번만 실행됩니다. 3회 다시 보낸 뒤에도 잡히지 않으면 `DispatchUnclaimed` step_failed로 신청을 실패 종료하고 동의 목적을 끝냅니다(`error.stage`가 `assemble_data`·`assess_credit`). 이때는 해당 에이전트 큐의 DLQ와 워커(`wk-agent-*`) 로그·KEDA 상태를 위 순서로 확인하고, 원인을 고친 뒤 같은 신청을 다시 접수하면 다음 세대로 재시작됩니다(판정 R12).
- **`ScaledObjectCheckFailed`("Target resource doesn't exist"):** 배포·resume 중 리비전 교체 때 잠깐 나고 사라집니다(2026-12-19 관측). 계속 남으면 워커 리비전 상태를 봅니다.
- **resume 직후 `job-wake`의 `ServiceBusConnectionError`·`ServiceBusAuthenticationError`:** 네임스페이스·권한이 준비되기 전 1\~2분 동안 납니다. 보낼 일은 문서(outbox·inbox·타이머)에 남아 다음 주기에 다시 보내므로 기다립니다. 5분 넘게 계속되면 Private Endpoint와 `id-wake`의 엔터티 범위 Service Bus 역할(`az role assignment list --assignee <principalId> --all`)을 확인합니다.
- **콘솔 새 리비전이 `KeyError: 'QUEUE_ENDPOINT'`로 뜨지 않음(`Deployment Progress Deadline Exceeded`):** 콘솔 이미지가 환경 변수보다 옛것입니다. 창을 열고 `python -m ops deploy console`을 합니다(2026-12-19 08:22\~08:45 KST 사례).
- **콘솔 쓰기가 503(Paused):** Service Bus가 pause됐거나 `SERVICEBUS_DRAINING=true`가 남았습니다(`azd env get-value SERVICEBUS_DRAINING`). pause 중이면 정상입니다(동의 철회·만료만 받음). pause가 삭제 단계에서 끊겼거나 되돌리기에 실패했다면(`SERVICEBUS_FENCED`도 true일 수 있음) `python -m ops resume`으로 풉니다.
- **"pause 거부: 남은 메시지 …":** 15분 안에 큐·outbox가 비지 않았습니다. 명령이 DRAINING·FENCED를 이미 되돌렸으니 남은 큐와 DLQ를 위 명령으로 확인하고, 처리가 끝난 뒤 다시 `ops pause`를 합니다.
- **"pause 거부: 배달 못 한 메시지(DLQ) …":** 큐·구독의 DLQ에 메시지가 있습니다(콘솔 결정일 수 있음). 메시지에 큐·구독별 수가 나옵니다. 내용을 확인해 처리한 뒤 다시 하거나, 버려도 되면 `python -m ops pause --discard-dlq`를 합니다.
- **"pause 거부: 펜스 뒤 남은 메시지 …":** job-wake 펜스(`SERVICEBUS_FENCED=true`) 뒤에도 큐가 10분 안에 비지 않았습니다. 플래그는 되돌려졌습니다. 워커 상태를 보고 다시 `ops pause`를 합니다.
- **"… OUTBOX_PENDING 결과가 없습니다":** `job-wake outbox-pending` 실행이 성공해도 로그에 `OUTBOX_PENDING n` 줄이 없으면 결과를 모르는 것으로 보고 거부합니다. job-wake 이미지(자리표시 이미지인지)·역할·Log Analytics 수집을 확인합니다.
- **"pause 삭제 단계 실패 …":** 네임스페이스 삭제나 마지막 프로비저닝이 실패했거나 끊겼습니다. DRAINING·FENCED가 true로 남을 수 있습니다. `python -m ops pause`를 다시 하거나 `python -m ops resume`으로 버스를 되살립니다.
- **pause 중 동의 철회가 처리되지 않음:** `job-wake`가 Cosmos `consent_commands`(동의 명령 inbox)의 `processed_at`이 빈 문서를 1분마다 읽습니다. `job-wake` 실행 기록과 로그(`job-wake 완료` 요약의 `inbox` 수)를 봅니다.
- **job-wake 로그가 많음:** `azure.*` 로거를 WARNING으로 낮춘 이미지(`d97edc3` 이후)인지 봅니다. 남는 opentelemetry "already instrumented" WARNING과 세션 큐 유휴 `OperationTimeoutError`(INFO)는 오류가 아닙니다.

### `alert-runtime-exceptions` 경보가 울렸을 때

이 경보는 워커(`wk-*`)·`job-wake`의 `AppExceptions`가 1시간에 3건 이상이면 울립니다(15분 주기, `src/shared/ops_alerts.json`). Azure SDK가 재시도할 때마다 예외를 1건씩 기록하므로, 재시도로 회복된 일시 장애도 3건을 채워 경보가 납니다. 2026-12-21 12:13 KST 경보가 그런 경우였습니다. `job-wake`가 시작할 때 Cosmos 계정 조회가 연결 시간 초과(3초, `urllib3.exceptions.ConnectTimeoutError`)로 3번 실패했고(03:13:22\~29 UTC), SDK 재시도로 회복한 뒤 호출은 정상이었습니다(아래 2번 쿼리 기준 03:10 구간 실패 6건, 이후 0건)([아키텍처](../architecture.md#관측경보)). 실제 장애인지 아래 순서로 가립니다.

1. 어떤 예외인지 봅니다(Log Analytics, 경보 시각 앞뒤).
   ```kusto
   AppExceptions
   | where TimeGenerated between (datetime(<경보 시각>) - 1h .. datetime(<경보 시각>) + 15m)
   | where AppRoleName startswith "wk-" or AppRoleName == "job-wake"
   | summarize n = count(), first_seen = min(TimeGenerated), last_seen = max(TimeGenerated), sample = take_any(OuterMessage) by AppRoleName, ExceptionType
   | order by n desc
   ```
2. 예외가 한 역할·짧은 시간(몇 초\~1분)에 몰려 있고 종류가 연결 시간 초과(`urllib3.exceptions.ConnectTimeoutError`, 메시지 `timed out`)라면, 그 뒤 같은 역할의 Cosmos 호출이 성공했는지 봅니다. 경보 시각이 든 5분 구간에만 `failed`가 있고 그 뒤 구간이 0이면 재시도로 회복된 일시 장애이므로 조치하지 않고 경보가 풀리기를 기다립니다(창이 1시간이라 최대 1시간 남음).
   ```kusto
   AppDependencies
   | where TimeGenerated between (datetime(<경보 시각>) - 1h .. datetime(<경보 시각>) + 30m)
   | where AppRoleName == "job-wake" and Target contains "documents.azure.com"
   | summarize calls = count(), failed = countif(Success == false) by bin(TimeGenerated, 5m)
   ```
   `job-wake` 실행 기록도 확인합니다. 그 실행과 다음 실행이 `Succeeded`면 회복된 것입니다.
   ```powershell
   az containerapp job execution list -g <resource-group> -n <wake-job> --query "[0:10].{name:name, status:properties.status, start:properties.startTime}" -o table
   ```
3. 다음이면 실제 장애로 보고 원인을 찾습니다.
   - 다음 주기(15분)에도 경보 조건이 계속 충족되거나, 여러 실행·여러 역할에 걸쳐 같은 예외가 이어집니다.
   - 2번 쿼리의 `failed`가 계속 0이 아니거나, `job-wake` 실행이 `Failed`입니다.
   - 연결 시간 초과가 이어지면 Cosmos 사설 엔드포인트·사설 DNS(`privatelink.documents.azure.com`)와 Cosmos 계정 상태(Resource Health)를 봅니다. 403이면 해당 역할 관리 ID(`id-wake`, `id-wk-*`)의 Cosmos SQL 역할 할당을, Service Bus 오류면 위 항목들을 봅니다.
4. 예외 종류가 연결 오류가 아니면(코드 예외 등) 해당 워커 로그(`ContainerAppConsoleLogs_CL`)와 `OperationId`로 추적을 따라가 원인을 찾습니다.

## 에이전트·Foundry

- `decision`이 401/403: smoke 관리 ID(`id-smoke`)에 Foundry 계정 `Cognitive Services User` 역할이 필요할 수 있습니다
  (운영자 계정은 `Azure AI User`로 동작 확인). 역할을 추가하고 5분 뒤 다시 실행합니다. 당시(P4a)는 Function 관리 ID도 대상이었고, 지금 신청 여정은 워커 역할별 ID(`id-wk-*`)가 처리합니다. (P4a)
- 신청이 `failed`(오류 `assess_credit: 에이전트 평가 없음(2회 시도): …`): 평가가 두 번 모두 비었다. 오류 문구에 마지막 에이전트 오류가 남는다. `HTTP 400 … Function tools with reasoning_effort are not supported`면 그 모델은 게이트웨이(chat completions)에서 함수 도구를 못 쓴다 — `ANALYST_MODEL`을 게이트웨이에서 동작하는 모델로 바꾼다(2026-11-07 `gpt-6.1-sol` 사례).
- `journey`가 "심사 에이전트 결과 없음": 결과의 `flags`에 `assessment_unavailable`이 있으면 App Insights `traces`에서
  `assess_credit` 오류를 찾습니다. 근거 검사·검토를 3라운드 안에 통과하지 못하면 `assessment`는 남지만
  `review.passed=false`이고 `review_not_passed` 플래그가 붙습니다(smoke는 통과, 출력에 "not passed"). (P4a)
- 에이전트 정의를 바꾸면 Foundry에 새 버전이 생깁니다(같은 정의는 같은 버전). (P4a)
- 경보 모델이 `detector_only`: 에이전트 호출이 실패해 탐지기만으로 만든 경보입니다(조사 기록의 `record.error`). (P5a)

## 규칙 저장소·규정 해설

2026-12-22부터 규칙은 Blob WORM `rulesets`(`strul<sfx>`)와 App Configuration `appcs-<sfx>` 포인터에서 읽고([아키텍처](../architecture.md#규칙-저장소2026-12-22)), 심사역 채팅은 걸린 규칙의 해설을 AI Search `policy-manual`에서 찾습니다([ADR-015](../adr/ADR-015-policy-manual-search.md)). 절차는 [deploy](deploy.md#규칙-저장소blob-worm--app-configuration)에 있습니다.

- 정책 엔진이 503 `rules_unavailable`: 첫 적재에 실패했거나 해시가 카탈로그와 다릅니다. 신규 신청은 오케스트레이터가 fail-closed로 `awaiting_officer`에 보냅니다(판정 없음). App Configuration·Blob의 PE·DNS(`privatelink.azconfig.io`·blob)와 앱 관리 ID의 읽기 역할을 확인합니다([deploy](deploy.md#규칙을-읽지-못할-때)). 저장소가 비어 있는데 `RULES_STORE_ENABLED=true`면(teardown 뒤 재생성) 모든 신청이 막히므로 먼저 `ops rules publish`로 두 버전을 게시합니다.
- 정책 엔진이 400 `unsupported_product_version`: 그 상품 버전의 현행 포인터(`policy:current:<product_version>`)가 없습니다. `ops rules publish <version> --current <product_version>`로 포인터를 만듭니다.
- `/healthz`의 `rules_stale=true`: 마지막 정상본으로 계속 판정하지만 60초(`RULES_REFRESH_S`) 주기 갱신이 실패하고 있습니다. 마지막 정상 확인 뒤 15분(`RULES_MAX_STALE_S`)이 지나면 503 `rules_unavailable`로 닫힙니다. 같은 연결 확인을 하고, App Configuration Developer SKU는 SLA가 없고 시간당 약 6,000건 요청 한도가 있다는 점을 봅니다([한계](../limitations.md#규칙-저장소)). `rules_source=bundled`면 저장소 스위치가 꺼진 동봉 YAML 모드입니다.
- 경보 `alert-rules-integrity`(`rules_integrity_failed` 로그): 포인터나 Blob 본문의 해시가 카탈로그와 다릅니다. 장애가 아니라 변조 신호라 이전 정상본으로 돌아가지 않고 503으로 닫혀 있습니다. 로그의 `rules_version`·`expected`·`actual`로 어느 버전인지 보고, `ops rules status`로 드리프트를 확인한 뒤 App Configuration 감사 로그에서 포인터·카탈로그를 바꾼 주체를 찾습니다. 원인을 확인하기 전에는 포인터를 되돌리지 않습니다.
- `python -m ops rules status`에 `drift`가 있음: 규칙 항목(`version`·`image_sha`·`catalog_sha`)은 App Configuration 카탈로그 해시가 `published.json`과 다르다는 뜻입니다. 해설 항목(`kind: manual`)은 `issue`가 `blob`(WORM 원문 해시가 `published.json`과 다름)·`index_revision`(인덱스 문서의 개정·해시가 다름)·`document_count`(문서 수 ≠ 코드 수 × 3) 중 하나입니다. 저장소를 손으로 고치지 않습니다. 규칙·`blob`은 새 버전(또는 새 해설 개정)으로 다시 게시하고(같은 이름 다른 내용은 WORM이 거부), `index_revision`·`document_count`는 아래처럼 다시 색인합니다.
- 해설 인덱스 재색인: `python -m ops rules index <version>`은 WORM에 올라간 해설 원문을 다시 읽어 해시를 확인한 뒤 `policy-manual`을 다시 채웁니다(원문을 새로 올리지 않음). 해설 원문 자체를 바꿨으면 `python -m ops rules manual <version>`으로 새 개정(`manual-<version>-r<N>.md`)을 올립니다. 끝나면 `ops rules status`에서 `drift []`와 문서 수(코드 수 × 3)를 확인합니다.
- 심사역 채팅에 `Policy manual` 인용이 안 나옴: 걸린 사유 코드(`reason_codes`·적용된 대체 코드)가 없는 신청은 검색하지 않는 것이 정상입니다(예: `app-20261219-79cab4`). 코드가 있는데도 없으면 검색·임베딩이 실패해 해설 없이 답한 것입니다(fail-open, 연결 3초·읽기 5초, 재시도 없음). 이 경고 `officer_chat manual_unavailable reason=<type>`는 `agents.officer_chat` 로거로 남는데, App Insights로 내보내는 것은 `console.*` 로거뿐이라 App Insights `traces`에는 없습니다. 컨테이너 콘솔 로그(`ContainerAppConsoleLogs_CL`, `ca-console`)에서 찾습니다. 검색이 성공한 자유 질문만 App Insights `customEvents | where name == "manual_retrieval"`로 남습니다(칩의 id 조회는 남지 않음). AI Search PE·DNS, `id-console`의 Search Index Data Reader 역할, 임베딩 배포 `text-embedding-3-small`을 확인합니다.

## 콘솔

- 콘솔 URL이 응답하지 않음(연결 시간 초과, 403 아님): App Gateway가 멈춰 있을 가능성이 큽니다. 테넌트 비용 자동화가 매일 밤 멈추고, 2026-12-20부터는 데모 사이에도 멈춰 둡니다. `az network application-gateway show -g <rg> -n <게이트웨이> --query operationalState`가 `Stopped`이면 `python -m ops smoke`를 돌립니다. smoke가 게이트웨이를 시작하고(약 6분) 콘솔 관문까지 확인합니다([deploy](deploy.md#app-gateway-야간-정지)).
- 콘솔이 403(빈 화면): 현재 공인 IP가 WAF 허용 IP `CONSOLE_IP`와 다릅니다. `python -m ops waf ip-filter on --ip <현재 IP>`로 갱신합니다. IP가 자주 바뀌는 기간이면 `python -m ops waf ip-filter off`로 IP 규칙을 끄고 데모 비밀번호로 막습니다([deploy](deploy.md#콘솔-테스트-기간에-ip-규칙-끄기)). `ops smoke`의 콘솔 관문 오류 문구도 이 두 명령을 안내합니다(`src/ops/console_gate.py`). `window open`은 `CONSOLE_IP`가 비어 있을 때만 정하므로 IP를 바꾸는 데 쓰지 않습니다. 상태는 `python -m ops waf ip-filter status`로 봅니다. (P4b, 2026-12 갱신)
- 데모 로그인이 403 "로그인 화면이 만료되었습니다"(The sign-in form expired): 로그인 CSRF 토큰(쿠키 `ama_login_csrf`, 1시간)이 없거나 맞지 않습니다. `/login`을 새로 열어 다시 입력합니다. 스크립트로 로그인할 때는 `GET /login`의 쿠키와 폼의 `login_csrf` 값을 함께 보내야 합니다(2026-12-20, `src/console/auth.py`).
- 데모 로그인이 429 "로그인 시도가 너무 많습니다": 같은 클라이언트 주소에서 10분 안에 10번 틀렸습니다. 10분 기다립니다. 비밀번호는 `azd env get-value CONSOLE_DEMO_PASSWORD`로 확인합니다.
- 로그아웃 링크가 405: 로그아웃은 `POST /logout`만 받습니다(2026-12-20). 화면의 로그아웃 버튼을 씁니다.
- 로그인 시 "관리자 승인 필요": 테넌트가 사용자 동의를 막았습니다. 관리자가 앱에 관리자 동의(openid·profile·email)를 하거나,
  운영자 본인에 대한 위임 권한 부여(`oauth2PermissionGrants`, consentType `Principal`)를 만들거나, 데모 모드를 씁니다. (P4b)
- 로그인 후 `AADSTS50105`(역할 미할당): 엔터프라이즈 애플리케이션에서 사용자에게 앱 역할을 할당합니다. (P4b)
- 로그인 후 `AADSTS50011`(redirect URI 불일치): `azd provision`이 Container Apps 기본 도메인으로 redirect URI를 다시 씁니다.
  `python -m ops window open --provision`(또는 `close --provision`)으로 다시 프로비저닝하세요. 빠른 경로의 `window open`/`close`는 프로비저닝하지 않습니다. (P4b)
- 로그인은 되지만 403 "역할 없음": 토큰에 `roles` 클레임이 없습니다. 역할을 할당한 뒤 로그아웃(`/.auth/logout`)하고 다시 로그인합니다. (P4b)
- 상세 화면의 실명이 "원천 데이터 없음": 동의 컨테이너(`consent-<동의 ID>`)가 없거나 만료 처리되었습니다(가명 그대로 표시). (P4b)

## 동의·삭제·이의제기

- 삭제 증명이 `미완료`: 증명의 `items`에서 `검증 실패` 항목과 비고를 봅니다(`agents_disabled`면 Foundry 설정 없음). 오케스트레이션이 재시도하며,
  끝내 실패하면 수명주기 결과가 `deletion_failed`입니다. 같은 동의에 아무 명령이나(예: `consent-commands` 큐에 `{"consent_id": "…", "action": "remind_now", "requested_by": "ops"}` JSON 원문) 다시 보내면 끝난 사유(철회·만료) 그대로 수명주기를 다시 시작해 검증되지 않은 항목만 다시 지웁니다. (P5b) 2026-12-19 뒤로는 Storage `consent-commands` 큐 대신 Service Bus `consent` 큐(`wk-consent`)가 명령을 받고, `deletion_failed` 동의는 `job-wake`의 삭제 복구(`sweep_raw_repairs`)가 매 주기 다시 시도합니다.
- 삭제 증명이 `미완료`인데 실패 항목이 없고 `foundry_inventory_pending`이 참: 동의 문서의 `assessment_runs`에 펜스가 남아 있습니다. 펜스는 대상을 보내기 전에 `assessment_run_meta[run]`에 `targets: registered`로 기록되고(사전 기록), 시도가 끝나는 즉시 풀립니다. 풀지 못했으면(해제 쓰기 실패 시 `fence_release_deferred` 경고) 시작 뒤 1시간이 지난 펜스를 삭제 흐름이 `stale` 해제로 풀고, `fence_reconciliations`에 남깁니다. 이 해제는 `repair_consent_deletions` 타이머(5분, 2026-12-19부터는 1분 주기 `job-wake`의 `sweep_raw_repairs`)가 삭제를 다시 시도할 때 일어납니다. `foundry_repair_deferred` 경고는 펜스가 이미 풀렸고 repair 타이머가 삭제를 다시 시도한다는 뜻이므로 stale 해제를 기다릴 필요가 없습니다.
- App Insights에 `fence_legacy_pending ref=<sha12>`가 보이면 `ref`는 동의 ID의 sha256 앞 12자입니다. 사전 기록 표시가 없는 레거시 펜스는 자동으로 풀지 않습니다. 배포 전에 Cosmos `consents` 컨테이너에서 `SELECT VALUE COUNT(1) FROM c WHERE IS_DEFINED(c.assessment_runs) AND ARRAY_LENGTH(c.assessment_runs) > 0`를 실행해 결과가 0이 아니면 배포를 멈춥니다. 수동 절차: (1) `assessment_run_meta[run].started_at`로부터 1시간이 지났는지 확인합니다(Function 실행 한도 30분 + 유휴 만료 20분 + 여유). `started_at`이 없으면 오케스트레이터 배포가 끝난 시각부터 1시간을 셉니다. 컨테이너를 직접 조회(GET)해서 확인하지 마십시오. 살아 있는 컨테이너를 GET하면 `last_active_at`이 갱신될 수 있습니다. (2) 동의 문서의 `assessment_runs`에서 해당 run을 지우고 `assessment_run_meta`에서도 그 항목을 지웁니다. (3) `repair_consent_deletions` 타이머(지금은 `job-wake`의 `sweep_raw_repairs`)가 삭제를 다시 시도할 때까지 기다립니다.
- 이의제기가 목록에 안 보임: 결정 전 신청이나 다른 차주의 신청이면 큐 처리기가 버립니다(App Insights `journey.grievance`). (P5b)
- 재심사가 `거부된 처리 시도`로 남음: 접수 시점 정책 한도를 넘었거나 사유가 없습니다. (P5b)

## 평가·운영 지표

- `ops eval`이 `평가 실패: … 상태 Failed`: 출력된 Log Analytics 쿼리로 Job 로그를 봅니다(`[eval]` 줄, 예외). 이미지가 자리표시면 `ops deploy eval`부터. (P6a)
- `리포트 복원 실패: 조각 누락`: 로그 수집이 늦었거나 Job이 리포트를 쓰기 전에 끝났습니다. 몇 분 뒤 `python -m ops eval --collect <실행 이름>`으로
  Job을 다시 돌리지 않고 회수만 다시 합니다(일시적 조회 오류·잘린 조각 줄도 재조회 대상). Blob `eval-reports/<실행 이름>/` 사본은 데이터 스토리지가
  공용 접근 차단·사설 엔드포인트 전용이라 운영자 PC에서는 바로 읽을 수 없습니다(VNet 안에서만, 운영자 Blob 역할 없음). (P6a)
- 리포트에 `agent_error`가 많음: `calls.jsonl`의 `status`·`retries`·`error`를 봅니다(429 → 쿼터, 401/403 → `id-eval` 역할). (P6a)
- 로컬에서 실제 모델로 돌릴 때(`AzureCliCredential`)는 `AI_PROJECT_ENDPOINT`·`AI_ACCOUNT_ENDPOINT`를 설정하고 운영자 IP 창을 엽니다.
  토큰은 만료 5분 전까지 재사용합니다(호출마다 `az`를 띄우면 느리고 간헐적으로 실패). (P6a)
- `ops load`가 `측정 실패: … 상태 Failed`: 출력된 쿼리로 `[opsjob]` 줄을 봅니다. 이미지가 자리표시면 `ops deploy eval`부터. (P6b)
- `summary.json`의 `unreached`가 많음: 워커 로그(`ContainerAppConsoleLogs_CL`, `wk-*`)에서 해당 `application_id`를 찾고, Service Bus 큐 길이·DLQ를 봅니다. (P6b 때는 Functions 로그였습니다)
- `고정비 측정 불가(…)`: Cost Management 429·권한·지연(약 1일)입니다. 다시 실행하거나 `--fixed-monthly-usd`로 수동 입력합니다.
  청구 통화가 원화면 `--fx-krw-per-usd`를 줍니다. (P6b)
- 장애 토글이 남음(`ops fault status`에 `flaky`·`unavailable`): `python -m ops fault source off` / `policy off`, 또는 `azd provision`. (P6b)
