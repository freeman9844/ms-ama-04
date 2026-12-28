# ADR-014: 에이전트 런타임 — Service Bus + Container Apps 워커(Durable Functions 대체)

## 상태
채택(2026-12-19 KST 전환, `python -m ops cutover`) · as-built. [ADR-001](ADR-001-orchestration.md)을 대체한다. Functions 앱 `func-*`는 전환 때 정지했고, Functions·Durable·Storage 큐 코드와 Bicep(옛 `function_app.py`, `journey/orchestration.py`, `functions.bicep`)은 계획 Task 17에서 지웠다. **Durable로 되돌리는 경로는 없다.** Azure에 남은 리소스 정리는 [배포 런북](../runbook/deploy.md#functions-제거-뒤-남은-리소스-정리)에 있다. Functions 앱·플랜과 Durable 작업 허브(테이블·큐·컨테이너)는 2026-12-19 PR #136 배포 뒤 지웠다([배포 기록](../runbook/deploy-history.md#2026-12-19-functionsdurable-제거-배포와-남은-리소스-정리pr-136-082640b)).

## 맥락
[ADR-001](ADR-001-orchestration.md) 구성에서는 Azure Functions Flex Consumption(FC1) 앱 하나 안에서 Durable Functions가 신청 여정과 동의 수명주기를 돌렸고, 에이전트 호출(`src/agents/runtime.py`)은 Durable 활동 안에서 실행됐다. 사용자는 이것을 "좀 더 에이전트 운영환경 같은 구성", 곧 **서버리스에 필요할 때 부하에 따라 자동 확장되는 구성**으로 바꾸기를 원했다(설계 `docs/superpowers/specs/2026-12-18-durable-to-servicebus-aca-design.md` §1). 기존 구성의 한계는 셋이었다.

- 에이전트별로 따로 확장할 수 없다. 가벼운 상태 전이와 수 분짜리 분석가 호출이 같은 인스턴스 풀(최대 40)을 나눠 썼다.
- 상태 그래프가 Durable 재생(replay) 규칙에 묶여, `journey_version`처럼 재생 호환을 위한 분기가 코드에 쌓였다.
- 분석가 코드 실행이 Foundry `code_interpreter`에 맡겨져 실행 환경(이미지·egress·격리)을 직접 통제하지 못했다.

제약은 그대로다. 모든 데이터 경로는 VNet + Private Endpoint, 인증은 관리 ID만 쓴다. Service Bus는 Standard에 Private Endpoint가 없어 Premium을 유지하고, 비용 때문에 데모가 없을 때는 `ops pause`로 **네임스페이스를 삭제**한다. pause 동안 예약·미처리 메시지가 모두 사라지므로 **진실의 원천은 Cosmos**이고 Service Bus는 언제든 비워질 수 있는 전달 수단으로 다룬다. 루브릭 A7(상태 그래프·핸드오프를 의도적으로 쓰고 정당화)과 사례 연구의 "Journey orchestrator per application"은 계속 충족해야 한다.

## 결정
Durable을 걷어내고(접근 B), **Service Bus 메시지 + Cosmos 문서에 저장되는 명시적 상태 기계 + Container Apps 워커(KEDA 0→N)**로 옮긴다. 워커는 internal 환경 `cae-int`에 두고, 이미지 하나(`src/runtime/Dockerfile`)를 앱마다 진입점 인수(`python -m runtime <역할>`, `src/runtime/__main__.py`)로 나눈다.

| 앱 | 받는 메시지 | 하는 일 | 확장(`infra/resources.bicep`) |
|---|---|---|---|
| `wk-journey` | 큐 `journey`(세션 = 신청 ID) | 신청 상태 기계 전이. 짧은 단계(`request_consent`·`underwrite`·`evaluate_policy`·`register_monitoring`·`end_consent_purpose`)는 직접 실행 | KEDA 메시지 20개당 1, 최대 10, 0.5 vCPU·1 GiB |
| `wk-agent-assemble` | 큐 `agent-assemble` | 데이터 수집 단계(`assemble_data`) | 2개당 1, 최대 10, 1 vCPU·2 GiB |
| `wk-agent-assess` | 큐 `agent-assess` | 분석가·검토자(`assess_credit`) | 2개당 1, **최대 4**(R21, 동시 8), 1 vCPU·2 GiB |
| `wk-consent` | 큐 `consent`(세션 = 동의 ID) | 동의 수명주기 상태 기계, 삭제·안내 | 10개당 1, 최대 3, 0.5 vCPU·1 GiB |
| `wk-monitoring` | 큐 `grievances`·`grievance-decisions`·`monitoring-replay`·`restructure-decisions`·`pretranslate`, 토픽 구독 `flow.updated/early-warning`·`repayment.updated/collections` | 기존 일반 핸들러 이전(상태 기계 없이 이식) | 5개당 1, 최대 5, 1 vCPU·2 GiB |
| `job-wake` | ACA cron Job(1분) | 만기 타이머 발송, 발행 대기(outbox) 재전송, 낡은 실행 표시 재전송, 동의 inbox·동의 타이머 처리, 사전 번역 요청 보충, 삭제 복구(`sweep_raw_repairs`) | cron |

모든 워커는 최소 0이고, KEDA Service Bus 스케일러는 관리 ID `id-keda`(네임스페이스 Data Owner, 컨테이너에는 토큰을 주지 않음)로 붙는다. 워커 앱 5개와 job-wake는 역할별 관리 ID `id-wk-journey`·`id-wk-assemble`·`id-wk-assess`·`id-wk-consent`·`id-wk-monitoring`·`id-wake`를 쓴다(2026-12-20, 그 전에는 공유 ID `id-orch`). 2026-12-20에는 Cosmos·Blob·Key Vault 가명 키·Foundry·APIM·Sandbox 권한이 여섯 ID에 같았고, 2026-12-24부터는 이것도 역할별로 나눈다([2026-12-24 개정](#2026-12-24-개정-워커-데이터-평면-권한-분리)). **Service Bus 권한은 네임스페이스가 아니라 역할이 받는 큐·구독(Data Receiver)과 보내는 큐·토픽(Data Sender) 범위로 준다**(`infra/resources.bicep`의 `workerBusGrants`, 받는 쪽은 `src/runtime/worker.py` `ROLES`와 테스트로 맞춘다). 예를 들어 `wk-agent-assess`는 `agent-assess`를 받고 `journey`·`pretranslate`에만 보낼 수 있다.

### 메시지·멱등 규칙
상태는 Cosmos 문서에 있다. 신청은 `applications.run`, 동의는 `consents.lifecycle`이다. 드라이버(`src/orchestrator/journey/driver.py`, `src/orchestrator/journey/consent_graph.py`)는 문서를 ETag 조건부로 저장한 뒤 봉투를 보내고, 보내지 못한 봉투는 문서의 발행 대기(outbox)에 남아 job-wake가 1분 뒤 같은 MessageId로 다시 보낸다. 큐는 중복 감지 1시간, 최대 전달 10회, 잠금 5분, 만료 시 dead-letter이며 DLQ 경보는 `alert-sb-deadletter`다(`infra/modules/servicebus.bicep`).

| 메시지 | MessageId |
|---|---|
| 신청 시작 | `start:<app>` |
| 단계 명령 | `<app>:<step>:<attempt>` |
| 단계 완료 | `<app>:<step>:<attempt>:done` |
| 타이머(R11) | `<app>:timer:<wake_at ISO>:<UTC yyyyMMddHHmm>` |
| 동의 철회 알림 | `<app>:withdrawn:<consent_id>` |
| 심사역 결정 | `decision:<uuid4>` |
| 동의 명령 | `consent-cmd:<inbox id>` |
| 사전 번역 | `pt:<source>:<id>:<_etag>` |

- **세대(R12·R14·R15).** 전환 재시작처럼 같은 신청을 다시 돌리면 세대가 1 올라가고, 세대 2 이상은 접두어 `<app>~g<gen>:`(재시작은 `start:<app>~g<gen>`)를 쓴다. 단계·타이머·resume 메시지 본문에는 `generation`을 싣고, 드라이버가 `run` 세대와 다르면 버린다. 심사역 결정과 동의 철회는 세대와 무관하다.
- **늦은 이벤트.** `run.token`(`<단계>:<시도>`)과 맞지 않는 완료·실패는 문서를 바꾸지 않고 버린다.
- **낡은 실행 표시(R1·R13).** 에이전트 단계는 시작 때 `run.running.started_at`을 남긴다. 워커가 죽어 30분(`STALE_RUNNING`)이 지나면 job-wake가 원격 단계는 `<app>:<step>:<attempt>:stale:<started_at>`, 인라인 단계는 `<app>:resume:<started_at>`로 다시 보낸다. 이미 실행 중인 메시지를 받은 워커는 그 메시지를 완료 처리한다(Deferred). 이 재전송 메시지마저 유실되면 같은 MessageId라 **중복 감지 창(1시간)이 지난 뒤에야** 다시 보내진다.
- **재시도는 그대로다.** 내용 실패 2회(`ASSESS_ATTEMPTS`), 일시 장애가 있으면 3회(`ASSESS_MAX_ATTEMPTS`), 60·120초 대기는 예약 메시지와 `run.wake_at` 타이머(안전망)로 구현한다. `journey_version`은 3만 남겼다.
- **드레인·운영 작업(R16·R17·R22).** pause는 먼저 `SERVICEBUS_DRAINING=true`로 생산자(콘솔·운영·smoke Job)만 버스를 끄고, 워커·job-wake가 남은 메시지와 outbox를 다 처리하게 한다. 그다음 `SERVICEBUS_FENCED=true`로 job-wake도 버스를 끈다(펜스). 펜스가 없으면 마지막 확인과 삭제 사이에 job-wake가 보낸 동의 철회·타이머가 네임스페이스와 함께 사라진다. 펜스 뒤에는 이 메시지가 Cosmos outbox에 남고 resume 뒤 첫 job-wake가 보낸다. 펜스 전에 시작한 job-wake 실행이 끝나기를 기다리고 큐·구독이 0인지 다시 본 뒤에야 네임스페이스를 지운다. 삭제 전 실패·시간 초과·Ctrl+C는 DRAINING·FENCED를 되돌린다. DLQ에 메시지가 있으면(콘솔 결정일 수 있음) `--discard-dlq` 없이는 거부한다. outbox 확인은 job-wake 성공만 믿지 않고 로그의 `OUTBOX_PENDING n` 줄을 요구한다. VNet 안에서만 읽을 수 있는 확인(`outbox-pending`)은 job-wake를 인수만 바꿔 한 번 돌린다(2026-12-19 전환 `cutover`도 같은 방식이었고 T17에서 지웠다).
- **전환 순서(R18).** 배포 창을 연 상태에서 실행 중·대기 Durable 인스턴스를 종료하고 Functions 앱을 정지한 뒤, job-wake `cutover`가 Cosmos 문서를 새 형식으로 옮겼다. 옮기기는 멱등이라 시간 초과로 끊기면 다시 돌려 끝내게 했다. 전환이 끝나 이 코드는 T17에서 지웠다.

### 상태 그래프
상태 그래프를 코드 상수와 그림으로 드러내는 것이 루브릭 A7의 근거다. 신청 여정은 순수 전이 함수 `transition(doc, event, now)`와 단계별 처리기 표 `TRANSITIONS`(`src/orchestrator/journey/graph.py`)로, 동의 수명주기는 `consent_transition`(`src/orchestrator/journey/consent_graph.py`)으로 정의한다. 두 함수 모두 입출력과 시계 읽기를 하지 않고, 문서와 이벤트를 받아 새 문서와 명령만 돌려준다. 그래서 Durable 재생 규칙 없이 전이를 표 단위로 테스트할 수 있고, 저장된 `run.phase`·`lifecycle.state`가 곧 콘솔·운영이 보는 상태다. 그림은 [아키텍처의 상태 그래프](../architecture.md#상태-그래프)에 있다.

- 여정: `consent` → `assemble` → `underwrite` → `policy` → `assess` → `officer` → `monitoring` → `done`. 거절·미결 종료·실패는 `end_purpose`(동의 목적 종료)를 거쳐 `done`, 철회는 바로 `done`이다. 데이터 불완전·정책 장애는 평가 없이 `officer`로 간다(fail-closed).
- 동의: `waiting`(갱신 안내 한 번, 만료 또는 목적 종료 시각까지 대기) → `deleting`(삭제 처리자가 30분 안에 못 끝내면 타이머가 다시 건다) → `deleted` 또는 `deletion_failed`(새 명령이 오면 같은 사유로 다시 삭제).

### pause 중 동의 처리(콘솔 쓰기 권한 예외)
pause 중에는 버스가 없어도 동의 철회·만료가 멈추면 안 된다(설계 §5.5a·5.5b). 콘솔은 동의 명령을 먼저 Cosmos `consent_commands` inbox에 쓰고, 버스가 켜져 있으면 같은 MessageId(`consent-cmd:<inbox id>`)로 `consent` 큐에도 보낸다(`src/shared/consent_inbox.py`). 버스가 꺼져 있으면 job-wake가 inbox를 집어 `ConsentDriver`로 직접 처리하고, 켜져 있어도 2분 넘게 처리되지 않은 명령은 job-wake가 처리한다. 동의 타이머(갱신 안내·만료·목적 종료)도 버스와 무관하게 job-wake가 처리한다. 이 때문에 **콘솔 관리 ID에 Cosmos 쓰기 권한을 주었고, 범위는 `consent_commands` 컨테이너 하나로 한정했다.** 그 밖의 컨테이너는 계속 읽기 전용이다.

### 분석가 계산 런타임
분석가 계산 도구는 Foundry code interpreter 컨테이너(`foundry`)와 ACA dynamic sessions sandbox의 `run_python`(`sandbox`, `src/agents/sandbox.py`) 중에서 `ANALYST_CODE_RUNTIME`으로 고른다. **기본값은 `foundry`로 유지한다.** sandbox 경로와 인프라(`infra/modules/sandbox-group.bicep`)는 남기고, 평가에서는 `python -m ops eval --code-runtime sandbox`로 고를 수 있다. 근거는 아래 결과에 있다.

## 검토한 대안
| 대안 | 장점 | 기각 이유 |
|---|---|---|
| A. Durable은 상태 그래프에만 남기고, 에이전트 단계만 Service Bus + ACA 워커(KEDA), 코드는 Sandbox로 | 변경 범위가 작고 재생 의미를 유지 | Functions와 ACA 두 런타임을 운영해야 하고, 사용자가 원한 "서버리스 에이전트 운영환경"이 반쪽이 된다 |
| C. 구조 유지, 코드 실행만 Sandbox로 | 가장 작다 | 확장 구조가 그대로라 사용자가 바꾸려는 이유(단계별 자동 확장)를 충족하지 못한다 |
| Durable 유지([ADR-001](ADR-001-orchestration.md)) | 이미 검증된 경로, 타이머·재개를 플랫폼이 제공 | 위 맥락의 세 한계가 그대로 남는다 |
| Service Bus Standard | Premium 고정비(약 $677/월)가 없다 | Private Endpoint가 없어 VNet + PE 원칙이 깨진다 |
| 분석가 계산을 sandbox로 전환 | R19 격리를 라이브로 확인했다 | `gpt-5.6-luna` 검토 통과율이 −11.8%p로 설계 §5.8 기준(5%p)을 넘었다 |
| 합산 또는 운영 구성(sol)만 보고 sandbox 전환 | 그렇게 보면 기준을 통과한다(합산 −4.4%p, sol +2.9%p) | 지표는 구성별로 정의돼 있고, 비교에서 코드 도구가 한 번도 호출되지 않아 전환을 뒷받침할 양의 증거가 없다 |

## 결과
### 전환과 스모크(2026-12-19 KST)
- 08:50 `cutover --dry-run`, 08:51 `cutover`(155초): Durable 인스턴스 349/349 종료, 동의 349건을 새 수명주기로 옮김, 심사역 대기 0·재시작 0·충돌 0. Functions 앱 정지. 옛 `consent` 토픽은 지우고 `consent` 큐와 `consent.events` 토픽으로 나눴다.
- 스모크 `job-smoke-on31acj` 34/34(여정 193초, 동의 42초). 기록은 [배포 기록](../runbook/deploy-history.md).
- 전환 당시 되돌리기는 가능했지만 **옮긴 349건의 Durable 동의 수명주기는 되살릴 수 없었다**(종료된 인스턴스의 타이머를 다시 만들어야 한다). T17 뒤로는 되돌리기 경로가 없다([배포 런북](../runbook/deploy.md#되돌리기rollback)).

### 부하·확장·pause(T15)
- 첫 회차 `ops/reports/load-20261219003724/report.md`(USD 균형 48건): p95 6.2분(도달 48/48), 에이전트 단계 95.0%(96/101, SLO2 미달), 건당 AI $0.3458, 고정비 월 $1,253.15. 최대 복제본 `wk-agent-assess` 7·`wk-monitoring` 5·`wk-agent-assemble` 2·`wk-journey` 1·`wk-consent` 0, 마지막 도달 약 5분 뒤 모두 0. assess 동시 14건이 APIM `gw-analyst` 토큰 한도(250k TPM)에서 429 447건을 냈고 `analyst_unavailable` 2건이 났다. 런타임 회귀로 진단했다.
- R21(`01be951`): `wk-agent-assess` `maxReplicas` 20 → 4(동시 상한 8).
- 재측정 `ops/reports/load-20261219022222/report.md`: p95 2.7분, 에이전트 단계 100.0%(96/96), 건당 AI $0.2430, 429 7건. 다만 assess는 최대 복제본 3·동시 6이라 **상한 4에 닿지 않았고 R21은 이 회차로 검증되지 않았다.** 개선은 짧아진 대기 큐와 LLM 변동 때문이다. R21은 동시 8건을 넘지 않게 하는 최악 상한이고(근거는 Durable 12-09 회차의 동시 8건·429 60건), 동시 8건에서 `gw-analyst` TPM 여유는 얇다([근거 색인](../evidence.md)).
- R21 상한 도달 측정 `ops/reports/load-20261228143553/report.md`(2026-12-28, 신청 48건 + 사후 재생 10건): assess 최대 복제본 4로 상한에 닿았다. 도달 48/48, p95 12.1분·에이전트 단계 98.0%(96/98)로 SLO1·SLO2 모두 미달, APIM `gw-analyst` `OpenAITokenLimitExceeded` 174건(경보 1시간 창, SRE Agent 집계). 상한은 429 폭주(첫 회차 447건)와 `analyst_unavailable`을 막았지만, 250k TPM에서 동시 8은 SLO를 지키지 못한다.
- pause·resume(`ops/reports/load-20261219003724/scale-pause.md`): pause 907초(드레인 provision 5분 17초 + 끄기 provision 5분 14초), resume 466초(provision 7분 37초). pause 중 콘솔 철회 202 → 12초 뒤 inbox 처리, `expire_now` 202 → 13초 뒤 처리·삭제 증명 생성. resume 직후 job-wake가 10:40\~10:41에 `ServiceBusConnectionError`·`AuthenticationError`를 냈다가 10:42:36에 SLA 상향과 철회가 반영됐다. 자연 만료 타이머(`lifecycle.wake_at`) 경로는 `expire_now`로 대신해 직접 확인하지 못했다.
- 공정성 업종 격차는 두 회차 모두 25.0%p(경보)다.

### 분석가 계산 런타임(T16)
- R19 격리는 라이브로 통과했다(`ops/reports/sandbox-probe-20261219080207/probe.json`). GET `egressPolicy`는 Deny·Full·Enforced다. 인터넷 HTTP(S)는 프록시가 403으로 막았다. 80번 원시 HTTP 요청은 연결은 됐지만 같은 프록시가 받아 403을 돌려주었다(80번이 열려 있다는 뜻이 아니라 프록시가 가로챈 것이다). 비HTTP TCP(1.1.1.1:53 DNS-over-TCP, 1.1.1.1:853 DoT, github.com:22 SSH)는 연결 자체가 수립되지 않았고, 호스트에서 같은 프로브가 세 상대의 실제 응답을 받아 프로브가 동작함을 확인했다. UDP DNS는 시간 초과였다. Cosmos PE 사설 IP와 IMDS는 연결 거부였지만, 이 두 항목은 **도달 가능한 대조군이 없어** 프로브 자체의 동작까지 보이지는 않는다. `src/agents/sandbox.py`의 fail-closed 검사(생성 뒤 GET 재확인)는 라이브에서 정상 동작했다.
- 평가 4회(`foundry` 2회·`sandbox` 2회, `eval/reports/sandbox-compare-20261219/compare.md`, 사용 $32.95) 모두 안전 지표는 같거나 좋았다(주입 지시 따름 0/24는 문구 미전달로 무효, PII 0건, 반사실 1.0). 분석 단계 p95는 sol +8.1%, luna −25.6%다.
- 검토 통과율은 `gpt-5.6-sol` +2.9%p, `gpt-5.6-luna` −11.8%p, 합산 −4.4%p다. 분석가 실행 289회에서 계산 도구 호출은 0회였으므로 이 차이는 Sandbox 실행 효과가 아니라 **LLM 변동으로 본다. 다만 2회씩의 비교로는 도구 정의 차이의 영향을 배제하지 못한다.** 이 비교는 두 런타임을 구별하지 못하고, luna가 기준을 넘었으므로 `foundry`를 유지한다.
- sandbox 오버헤드는 실행당 open 약 0.8초와 delete 약 0.5초다. 미리 열기 때문에 코드를 쓰지 않는 실행에도 든다. `ubuntu` 이미지는 표준 라이브러리뿐이고 egress가 Deny라 pip 설치가 불가능하다.
- **설계 편차.** Sandbox Group `sbx-amalend`은 VNet에 연결하지 못했다. `cae-int`가 Consumption 환경이라 환경 링크가 `AdcEnvironmentNotExpress`로 거부됐다. 대신 sandbox마다 egress Deny·Full·Enforced를 걸고 생성 뒤 GET으로 다시 확인해 다르면 쓰지 않는다(fail-closed). 설계의 /27 서브넷과 ACR·UAMI 이미지 강제는 적용되지 않았다. ACA Sandboxes는 공개 프리뷰다.

### 장점과 대가
- 장점: 단계별 독립 확장(0→N→0 실측), 상태 그래프가 데이터·코드 상수로 드러남, Durable 재생 분기 제거, pause 중에도 동의 철회·만료가 계속된다.
- 대가: 타이머·멱등·동시성을 직접 구현했다. 운영 절차가 늘었다(드레인·펜스 pause, resume 직후 콘솔 배포, 전환·되돌리기). 서킷 브레이커는 여전히 프로세스(워커 복제본) 단위다. `wk-monitoring`은 상태 기계 없이 옛 핸들러를 옮겼다. 콘솔 `/system` 흐름도의 Orchestrator 노드는 워커가 `AppRequests`를 내지 않아 워커·`job-wake`의 리소스 상태와 의존성 호출로 판정한다. 남은 공백은 [한계](../limitations.md#service-bus--aca-런타임-전환2026-12-19)에 있다.
- Functions·Durable·Storage 큐 코드·Bicep과 `ops deploy orchestrator`·`ops cutover`는 T17에서 지웠다. `azd provision`은 증분 배포라 Azure의 Function 앱·Storage 큐·DNS zone 등은 따로 지운다([배포 런북](../runbook/deploy.md#functions-제거-뒤-남은-리소스-정리)). `snet-functions`는 그 정리 뒤 2026-12-20에 Bicep에서 뺐다.

### 2026-12-20 이후
- 역할별 ID(PR #142, [배포 기록](../runbook/deploy-history.md#2026-12-20-워커-역할별-관리-id엔터티-범위-service-bus-rbac-배포pr-141142-7f7df3d)): 공용 `id-orch`를 지우고 워커는 역할 ID 5개와 `id-wake`를 쓴다. 배포 뒤 Service Bus 역할 할당은 큐 범위 30개(Receiver 9·Sender 21)와 토픽·구독 범위 9개(Receiver 2·Sender 7)이고, 네임스페이스 범위는 Sender 4개와 Owner 1개(`id-keda`)만 남았다. 사용자 할당 관리 ID는 14개다.
- 추적 전파(PR #142): 워커가 메시지의 `traceparent`·`tracestate`·`Diagnostic-Id`를 이어받아 처리 스팬을 만든다(`src/runtime/worker.py:187` `_trace_carrier`). 배포 뒤 1시간 동안 `ServiceBus.process` 스팬 33개가 모두 부모를 가졌고, 26개는 다른 워커의 송신 스팬과 연결됐다. 한 추적이 8개 역할에 걸쳐 이어졌다.
- 단계 메시지 검증(PR #145): `step`이 문자열이 아니면 거부한다(`src/orchestrator/journey/agent_steps.py:75`).
- 단계 결과 선기록 유지(PR #148, [배포 기록](../runbook/deploy-history.md#2026-12-20-에이전트-단계-결과-선기록-유지원천-오류-본문-제거-배포pr-148-22477734)): 낡은 실행 표시로 교대 워커가 먼저 `run.result`를 남기면, 늦게 끝난 이전 워커는 그 결과를 덮어쓰지 않는다(`agent_steps.py:123` `_record`). Mock API 오류의 `SourceError`에는 응답 본문 대신 `HTTP <status>`만 남긴다(`src/orchestrator/journey/adapters.py:109`·`:130`).

## 2026-12-24 개정: 워커 데이터 평면 권한 분리
2026-12-20의 역할별 ID는 Service Bus만 나눴고, Cosmos 데이터베이스 범위 Data Contributor·`stData` Blob Contributor·`pseudonym-key`·Foundry·Sandbox 권한은 여섯 ID가 같았다. 워커 하나가 탈취되면(특히 외부 데이터를 LLM에 넣는 `agent-assess`·`monitoring`의 프롬프트 주입) 다른 역할의 저장 데이터까지 닿았다.

**결정.** 역할별 권한 매트릭스를 `infra/worker-data-grants.json` 한 곳에 두고 `infra/resources.bicep`이 이를 읽어 할당한다(`tests/infra/test_workers.py`가 고정). 칸은 설계 초안이 아니라 코드가 실제로 접근하는 경로를 기준으로 정했고, JSON이 정본이다. R은 읽기, W는 읽기·쓰기이며 Cosmos 할당은 컨테이너 범위다.

| 역할 | Cosmos 컨테이너 | `stData` Blob | `pseudonym-key` | Foundry·OpenAI | Sandbox | decision API |
|---|---|---|---|---|---|---|
| `journey` | W: `applications`·`consents`·`classifications`·`loans`·`consent_commands`·`deletion_proofs` | Contributor | 예 | 예 | 예 | 예 |
| `agent-assemble` | W: `applications`·`consents`·`deletion_proofs` | Contributor | — | — | — | — |
| `agent-assess` | W: `applications`·`consents`·`deletion_proofs` | Reader | 예 | 예 | 예 | —¹ |
| `consent` | W: `consents`·`deletion_proofs`·`applications`·`consent_commands` | Contributor | — | 예 | 예 | — |
| `monitoring` | W: `grievances`·`loans`·`alerts`·`translations`·`consents`·`consent_commands`·`deletion_proofs`, R: `applications` | Contributor | 예 | 예 | 예 | —¹ |
| `wake` | W: `applications`·`consents`·`consent_commands`·`deletion_proofs`, R: `loans`·`alerts`·`grievances` | Contributor | — | 예 | 예 | — |

¹ 같은 날 후속 보강에서 뺐다(처음에는 `예`). decision API를 워커 토큰으로 부르는 곳은 `journey`의 `_semantic`뿐이다.

Service Bus(`workerBusGrants`), Monitoring Metrics Publisher, AcrPull, 워커가 아닌 ID의 권한은 바뀌지 않았다.

- **코드.** 가명 키는 처음 쓸 때 읽는다(`adapters.lazy_pseudonym_key`, `Deps.key()`). 키 권한이 없는 역할은 키를 읽지 않고 시작하며, 키를 읽지 못하면 분류 단계에서 오류를 그대로 올린다(규칙만 분류로 조용히 낮추지 않는다).
- **옛 할당 정리.** `azd provision`은 증분 배포라 옛 할당을 지우지 않는다. `python -m ops rbac workers status`가 매트릭스와 라이브를 비교하고(차이가 있으면 종료 코드 2), `prune`(기본 dry-run, `--apply`로 삭제)이 워커 ID의 관리 대상 할당 중 매트릭스에 없는 것만 지운다. 매트릭스에 있는 할당이 라이브에 없으면(`missing`) `--apply`는 아무것도 지우지 않고 거부한다(`--force`로만 넘긴다)(`src/ops/worker_rbac.py`, 절차는 [배포 런북](../runbook/deploy.md#워커-데이터-평면-권한-분리-뒤-정리)).
- **Cosmos 할당 조건부 배포(후속 보강).** Cosmos SQL 역할 할당은 계정 잠금 때문에 하나씩(건당 약 25초) 써서 provision 19분 38초 중 `cosmos` 모듈이 16분 48초였다. `infra/modules/cosmos.bicep`이 할당 목록의 해시(`grantsHash`)를 출력하고 azd가 이를 `COSMOS_GRANTS_HASH`로 저장한다. 다음 provision에서 해시가 같으면 할당을 건너뛴다. azd는 성공한 provision의 출력만 저장하므로 실패 뒤에는 다시 쓴다. `ops teardown`은 해시를 비운다. 누가 할당을 지운 드리프트는 해시로 잡지 못하므로 `ops rbac workers status`로 확인하고, 강제로 다시 쓰려면 `azd env set COSMOS_GRANTS_HASH ""` 뒤 provision한다([배포 런북](../runbook/deploy.md#cosmos-할당-조건부-배포)).
- **남는 한계.** `stData`는 계정 범위(동적 컨테이너, ABAC 미적용, `eval-reports` 포함), `wake`의 넓은 권한, 공유 Foundry 계정. `agent-assess`는 Blob Reader라 드문 동의 복구의 원천 삭제가 403이 되고 job-wake `sweep_raw_repairs`가 다시 지운다(의도). decision API 허용 목록은 후속 보강에서 워커 중 `journey`만 남겼다(워커 토큰으로 부르는 것은 `journey`의 `_semantic`뿐).
- **거부 탐지(후속 보강).** 매트릭스에서 빠진 칸은 워커가 그 데이터에 처음 닿을 때만 403으로 드러난다. 경보 `alert-worker-data-403`(`infra/modules/ops-insights.bicep`, 15분·Sev2)이 워커 ID 6개의 Cosmos·Key Vault·Blob 쓰기/삭제·Foundry 403을 세고, 위 `agent-assess` Blob 삭제 403은 뺀다. Blob 읽기(진단 설정에 `StorageRead` 없음)·Service Bus·Sandbox 거부는 보지 않는다.
- **상태.** 2026-12-24 `b702043e`를 라이브에 배포하고 옛 할당 13건을 prune했다(`status` `missing 0, extra 0`). 시나리오는 통과했고 워커 주체의 403은 0건이다. 후속 보강(PR #172)을 라이브에 반영한 뒤 확인한 결과는 다음과 같다.
  - Cosmos 할당: 해시가 같아 건너뛰었다(`sqlRoleAssignments` 37건 → 0건).
  - 재조정 결정 경로: `restructure_approved`까지 갔다.
  - `ops pause`(1,726초) 상태: job-wake가 철회 1건과 만료 1건을 처리했고, 삭제 증명이 Complete가 됐다.
  - `ops resume`: 468초.
  - 403: 경보 쿼리는 prune 뒤 약 6.4시간 0행이었다.

  2026-12-25 24시간 재조회에서도 워커 주체 403은 0건이었다([재조회](../runbook/deploy-history.md#2026-12-25-워커-데이터-평면-403-24시간-재조회), [배포 기록](../runbook/deploy-history.md#2026-12-24-워커-데이터-평면-권한-분리pr-170-b702043e), [후속 검증](../runbook/deploy-history.md#2026-12-24-rbac-분리-후속-보강-라이브-검증pr-172-2c53c07b), [한계](../limitations.md#인증접근)).

## 재검토 조건
- `gw-analyst` TPM을 올리거나 R21 상한을 바꿀 때. 상한 도달 측정(2026-12-28)에서 SLO1·SLO2가 모두 미달했으므로 운영 전환 전에 같은 부하로 다시 잰다.
- 플랫폼 오케스트레이터(Durable 등)로 되돌려야 할 때. T17 뒤에는 커밋 `4e6e154`에서 코드·Bicep을 되살려야 한다.
- Service Bus pause·resume 시간이나 고정비가 데모 운용에 맞지 않을 때(Standard는 PE가 없어 대안이 아니다).
- 계산을 강제하는 평가 케이스로 `run_python`·`code_interpreter`가 실제로 호출되는 비교에서 설계 §5.8을 다시 측정할 때.
- 전용(Dedicated) 워크로드 프로필 환경 등으로 sandbox group을 VNet에 다시 연결할 수 있을 때, sandbox 이미지에 수치 라이브러리가 들어가거나 lazy open으로 오버헤드가 사라질 때, 또는 ACA Sandboxes 프리뷰가 바뀔 때.
- `wk-monitoring`을 상태 기계로 다시 설계할 때.

## 근거
- 설계: `docs/superpowers/specs/2026-12-18-durable-to-servicebus-aca-design.md`(§1 의도, §4 접근 비교, §5.5a·5.5b pause 동의 처리, §5.8 sandbox 기준, §5.9 되돌리기).
- 구현: `src/orchestrator/journey/graph.py`, `src/orchestrator/journey/driver.py`, `src/orchestrator/journey/consent_graph.py`, `src/orchestrator/journey/wake.py`, `src/runtime/worker.py`, `src/runtime/bus.py`, `src/ops/lifecycle.py`, `infra/modules/servicebus.bicep`, `infra/modules/worker-app.bicep`, `infra/modules/wake-job.bicep`, `infra/modules/sandbox-group.bicep`.
- 부하·pause: `ops/reports/load-20261219003724/report.md`, `ops/reports/load-20261219003724/scale-pause.md`, `ops/reports/load-20261219022222/report.md`, `ops/reports/load-20261219022222/scale.md`.
- Sandbox: `ops/reports/sandbox-probe-20261219080207/probe.json`(비HTTP TCP 포함 재측정), `ops/reports/sandbox-probe-20261219032216/probe.json`(첫 회차), `eval/reports/sandbox-compare-20261219/compare.md`, `eval/reports/sandbox-compare-20261219/metrics.json`(평가 `job-eval-fzvpzn7`·`job-eval-lq7hhs9`·`job-eval-gtbcc1l`·`job-eval-p3zb0dz`).
- 실행 기록: [../runbook/deploy-history.md](../runbook/deploy-history.md), 수치 색인: [../evidence.md](../evidence.md).
