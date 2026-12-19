# Service Bus·ACA 런타임 측정 — load-20261219003724

> 합성 데이터 기준. 2026-12-19, 리소스 그룹 `rg-amalend`(Korea Central), 런타임 이미지 `runtime:20261219002831`. 시각은 UTC입니다. SLO·비용·공정성 수치는 같은 폴더의 [report.md](report.md)에 있습니다. 설계 기준은 spec §5.10(측정)·§6.2(pause)입니다.

## 1. 요약

| 항목 | 결과 | 판정 |
|---|---|---|
| SLO1 접수 → 심사역 대기 p95 | 6.2분(p50 2.2, 최대 6.5, n=48, 도달 48/48) | 충족(≤ 10분) |
| SLO2 에이전트 단계 성공률 | 95.0%(ok 96/101, failed 5 = `review_not_passed` 3·`analyst_unavailable` 2) | 미달(≥ 99%) |
| `wk-journey` `minReplicas: 1` 재측정(spec §5.10) | SLO1 충족이라 하지 않음 | — |
| AI 비용 | $16.6001, 신청당 $0.3458(직전 `load-20261209004615` $0.2804) | — |
| `job-wake` 로그량(R20) | 실행당 470 KB·1,474줄 → 0.84 KB·2줄 | 개선 확인 |
| pause → resume | 철회 202·inbox 처리·삭제 증명이 pause 중 생성, resume 뒤 SLA 상향·철회 반영 | 통과(아래 3절 편차 참고) |

## 2. 스케일(부하 00:37:23\~00:57:45)

`ContainerAppSystemLogs_CL`의 KEDA 이벤트(`KEDAScaleTargetActivated`·`KEDAScaleTargetDeactivated`)와 Azure Monitor `Replicas` 최대값으로 셌습니다. 워커는 모두 `minReplicas: 0`입니다.

| 앱 | 최대 복제본 | 첫 활성 | 0 복귀(마지막) | 비고 |
|---|---|---|---|---|
| `wk-journey` | 1 | 00:37:58 | 00:59:58 | 00:54:28에 한 번 0으로 내려갔다가 00:54:58 재활성 |
| `wk-agent-assemble` | 2 | 00:38:21 | 00:54:21 | 0↔2를 세 번 반복(00:38:21·00:43:51·00:49:22) |
| `wk-agent-assess` | 7 | 00:38:45 | 01:02:15 | 00:38:46에 2, 00:43\~00:45에 3\~5, 00:51:02에 7, 00:57:33부터 축소 |
| `wk-monitoring` | 5 | 00:44:19 | 01:02:28 | `pretranslate` 큐 스케일러로 활성, 00:49:19에 1로 축소 |
| `wk-consent` | 0 | — | — | 부하 중 활성 없음(배포 때 뜬 복제본이 00:36:36에 내려감) |

01:02:28에 모든 워커가 0이 됐습니다. 마지막 신청 도달(00:57:45) 뒤 약 5분입니다. 배포 직후(00:30\~00:31) 리비전 교체 중 `ScaledObjectCheckFailed`("Target resource doesn't exist")가 잠깐 났고, resume 때도 같았습니다. 리비전 교체가 끝나면 사라지는 일시 이벤트입니다.

## 3. pause → resume 검증

신청 세 건을 심사역 대기까지 보냈습니다. 각각 다음 용도입니다.

- A: SLA 상향 확인용
- B: 철회 확인용
- C: 삭제 증명 확인용

| 신청 | 용도 | SLA | 동의 |
|---|---|---|---|
| `t15-pause-a` | SLA 상향 | `sla_hours` 0.33, 기한 01:29:37 | `927c6e90…` |
| `t15-pause-b` | 동의 철회 → 신청 철회 | 기본(24시간) | `13c45e12…` |
| `t15-pause-c` | 만료 임박 동의 삭제 증명 | 기본 | `8aa7142a…` |

| 시각 | 단계 | 결과 |
|---|---|---|
| 01:13:06 → 01:28:13 | `ops pause`(907초) | DRAINING provision 5분 17초 → 드레인 → 비활성 provision 5분 14초 → 네임스페이스 삭제 |
| 01:29:11 | B 콘솔 동의 철회(`POST /borrower/seller-dailylook-01/consents/13c45e…/revoke`) | **202**, inbox 기록 01:29:11.64 |
| 01:29:15 | C 심사역 데모 `expire_now` | **202**, inbox 기록 01:29:15.05 |
| 01:29:23 | `job-wake`가 B inbox 처리 | 동의 `revoked`·`deleted`, 삭제 증명 complete(사유 revoked, 5항목), 신청 B `run.outbox`에 `journey` 철회 봉투 |
| 01:29:27 | `job-wake`가 C inbox 처리 | 동의 `expired`·`deleted`, 삭제 증명 complete(사유 expired, 8항목) |
| 01:29:37 이후 | A SLA 기한 경과 | pause 중이라 journey 타이머를 보내지 않아 `awaiting_officer`·`escalated=false` 유지(의도) |
| 01:34:58 → 01:42:44 | `ops resume`(466초, provision 7분 37초) | 네임스페이스 생성 1분 28초, Private Endpoint 45초 |
| 01:40·01:41 | `job-wake` | `ServiceBusConnectionError`·`ServiceBusAuthenticationError`로 보내지 못함(네임스페이스·권한 준비 전). 문서는 그대로 남아 다음 주기에 다시 보냄 |
| 01:42:24 | `job-wake` | `journey_timers 1`·`outbox 1` 전송 |
| 01:42:35 | `wk-journey--0000004` 컨테이너 시작 | resume이 만든 새 리비전의 첫 복제본 |
| 01:42:36 | A `escalated`(`sla.escalated=true`), B `withdrawn`(`run.phase=done`) | resume 명령 종료(01:42:44)보다 8초 먼저, 첫 정상 `job-wake` 뒤 12초 |

판정: 1분 기준을 충족합니다.

- pause 중 콘솔 철회는 202로 받아 inbox에 남았습니다.
- 삭제 증명도 pause 중에 생성됐습니다.
- resume 뒤 SLA 상향과 철회가 모두 1분 안에 반영됐습니다.

### 편차

- **짧은 `sla_hours`:** ops CLI에는 이 값을 정하는 옵션이 없습니다. 그래서 job-smoke Job을 명령 재정의로 실행해 smoke 신원으로 `journey` 시작 메시지를 직접 넣었습니다. `sla_hours`·`close_hours`는 시작 요청 계약에 있는 필드입니다. 신청자는 e2e 신청자 `seller-dailylook-01`입니다. 코드나 Cosmos 문서는 고치지 않았습니다.
- **신청 수:** 한 신청에서 SLA 상향과 철회를 함께 볼 수 없어 신청을 셋으로 나눴습니다.
- **만료 임박 동의:** 앞으로 6시간 안에 만료되는 동의가 없었습니다(보관 기간 365일). 그래서 심사역 데모 `expire_now` 명령으로 대신했고, 같은 inbox → `job-wake` 경로입니다. 자연 만료 경로(`lifecycle.wake_at` 타이머)는 이번에 확인하지 않았습니다.
- **C의 상태:** 동의가 만료돼 삭제됐지만 신청 C는 `awaiting_officer`로 남았습니다. 신청 철회 봉투는 철회(revoke)에서만 만들어지기 때문입니다.

## 4. R20 — `job-wake` 로그량

Log Analytics `ContainerAppConsoleLogs_CL`에서 `job-wake` 실행별 로그 바이트와 줄 수를 이미지별로 묶었습니다.

| 이미지 | 실행 | 평균 | p50 | 최대 | 하루 추정 |
|---|---|---|---|---|---|
| `runtime:20261218233450`(수정 전) | 55 | 470 KB·1,474줄 | 362 KB | 6.37 MB | 약 0.68 GB |
| `runtime:20261219002831`(`d97edc3` 포함) | 4 | 0.84 KB·2줄 | 0.84 KB | 0.84 KB | 약 1.2 MB |

수정 뒤 남는 줄은 둘입니다.

- opentelemetry "already instrumented" WARNING 1줄
- `job-wake 완료 {…}` 요약 INFO 1줄
