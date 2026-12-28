# Azure SRE Agent 조사 기록 — 2026-12-28

> 합성 데이터 기준. 원자료는 같은 폴더의 [threads.json](threads.json)입니다. SRE Agent 데이터 평면(`GET /api/v1/threads`, `/api/v1/threads/{id}/messages`)에서 내려받았고, 이메일·구독 ID·관리 ID GUID·대출 ID 뒷자리는 가렸습니다. 도구 출력 원문은 넣지 않았습니다.

## 무엇을 했나

- **에이전트:** `sre-amalend`(`rg-amalend-sre`, Korea Central). 월 AAU 한도를 넘어(771.49/500) 정지돼 있던 것을 한도 1000으로 올려 다시 시작했습니다. `python -m ops sre check`는 에이전트·AzMonitor 커넥터·역할·`alert-investigator`·`amalend-ops-alerts` 필터·`daily-health-check`가 모두 통과입니다.
- **트리거:** 따로 테스트 경보를 만들지 않았습니다. E 묶음 Task 5(사후 재생 유실 실험)와 Task 6(R21 혼합 부하, `load-20261228143553`)에서 실제로 울린 Sev2 경보 4건을 AzMonitor 인시던트 필터가 받아 `alert-investigator`(Review 모드, 읽기 전용)가 자동으로 조사했습니다. 같은 시각 `daily-health-check`도 한 번 돌았습니다(자동화 재적용 직후).

| 스레드 | 경보(발화 UTC) | 조사 시간(UTC) | az 명령 | 근본 원인 상태 |
|---|---|---|---|---|
| `381167f1` | `alert-agent-step-failure`(14:53:56) | 14:54\~15:02 | 19 | suspected |
| `628fbc15` | `alert-gateway-throttle`(14:51:32) | 14:54\~15:02 | 12 | suspected |
| `c3d755fc` | `alert-worker-data-403`(13:59:06) | 14:54\~14:56 | 3 | 결론 없음(진행 메모에서 멈춤) |
| `c92bf293` | `alert-sb-deadletter`(13:41:17) | 14:54\~15:03 | 27 | suspected |
| `8a316029` | `daily-health-check`(예약 작업) | 14:55\~15:01 | 19 + KQL 23 | — |

경보 4건은 조사가 시작되면서 Azure Monitor에서 `Acknowledged`가 됐습니다. 에이전트는 리소스를 바꾸지 않았습니다.

## 에이전트 결론과 실제 원인 대조

| 경보 | 에이전트 요약 | 실제 원인(우리 기록) | 판정 |
|---|---|---|---|
| `alert-gateway-throttle` | 1시간 APIM 요청 1,381건 중 313건 429(22.7%), 모두 `OpenAITokenLimitExceeded`, 백엔드 429 0건. `gw-analyst` 174·`gw-early-warning` 139. 부하 실행 `load-20261228143553`과 겹침. 14:20 정책 재배포의 기여는 이전 값을 못 구해 미확인 | R21 혼합 부하에서 신청 48건과 재생 10건이 제품별 TPM 한도를 넘음([deploy-history](../../../docs/runbook/deploy-history.md#2026-12-28-r21-혼합-부하와-7일-고정비-재측정)). 14:20 재배포는 B 방식 권한 수정이라 TPM 값은 안 바뀜 | 맞음(남은 의심은 근거 부족을 정직하게 표시) |
| `alert-agent-step-failure` | 98건 중 `assess` 실패 2건(2.04%), 한 건은 Foundry 429 2건과 같은 흐름, 다른 한 건 원인 미확인, 두 건 모두 뒤에 `assess=ok` | 같은 부하의 `review_not_passed` 2건(검토 미통과 뒤 재시도로 심사역 도달, 48/48) | 맞음(둘째 원인은 검토 미통과인데 429 쪽으로만 찾음) |
| `alert-sb-deadletter` | `flow.updated/early-warning` DLQ 1건, 13:22 설정 변경에서 `ReceiveDisabled`·TTL `PT20S` 확인, `wk-monitoring` 수신 비활성 오류 58행 → TTL 만료 의심. `DeadLetterReason`은 비공개 네트워크라 못 읽음, 지우지 말고 peek하라고 권고 | Task 5 유실 실험에서 일부러 만든 TTL 만료 1건(17:06 UTC VNet 안 peek로 `TTLExpiredException`·전달 0회 확인 뒤 삭제, [배포 기록](../../../docs/runbook/deploy-history.md#2026-12-28-추심-메시지-유실-복구-배포와-dlq-정리)) | 맞음 |
| `alert-worker-data-403` | 경보 스레드는 규칙 확인에서 멈춤. 같은 시각 health check가 Cosmos DB `Update` 403 29건을 찾아 "해당 워커 쓰기 권한 조사" 권고 | job-wake의 `loans` 쓰기 403 29회(B 방식으로 수정) | health check가 맞게 짚음 |

health check는 지난 24시간 APIM 3,096건 중 429 351건(11.3%), App Insights 예외 354건(`OpenAITokenLimitExceeded` 351·`ClientConnectionFailure` 2·`httpx.ReadTimeout` 1), `wk-*`·`job-wake` 런타임 예외 0건을 보고했습니다. 우리 보고서의 Foundry 429(76건)는 워커 `AppDependencies` 기준이고 에이전트 수치는 APIM 요청 기준이라 다릅니다.

## 쿼리

- az CLI 명령 80개(읽기 전용: `scheduled-query show`, `activity-log list`, `servicebus … list/show`, `containerapp list`, `deployment group list/show` 등)와 health check의 KQL 23개를 `threads.json`에 그대로 남겼습니다.
- 경보 스레드의 로그 조회는 하위 에이전트(`taskToolExecutionGroup`) 안에서 실행돼 스레드 메시지에 KQL 원문이 없습니다. 요약에 인용된 KQL(예: DLQ 경보의 `ContainerAppConsoleLogs_CL` 집계)만 남아 있습니다.

## 비용

- 월 AAU 사용량은 재시작 전 771.49에서 조사 뒤 **1001.55**(한도 1000)입니다. 약 1시간 반 동안 상시 4 AAU/시간과 조사 5건으로 약 230 AAU(약 $23, AAU당 $0.10)를 썼습니다. 조사 1건이 수십 AAU라는 뜻입니다(스레드별 사용량은 API가 주지 않아 나누지 않았습니다).
- 한도를 다시 넘었으므로 이번 달 남은 기간에는 조사가 더 돌지 않을 수 있습니다.

## 이전 실행

이 에이전트는 2026-12-04에 만들어졌고, 이번 전에도 `daily-health-check` 매일 실행(12-05\~12-19, 12-25)과 경보 자동 조사 9건(12-06 1건, 12-08·12-09·12-10·12-19 각 2건, 모두 `resolved`)이 있었습니다. 이번 기록은 내용을 내려받아 실제 원인과 대조한 첫 기록입니다.
