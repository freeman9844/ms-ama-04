# 시스템 상태(System health) 화면 설계 (2026-12-03)

## 의도

시스템 운영자가 심사역 콘솔에서 화면 하나만 열어 **전체 시스템이 안정적인지, 지금 이슈가 있는지**를 판단하게 한다. 지금 `Ops metrics`(`/ops`)는 Cosmos 신청 문서로 만든 업무 지표(단계 성공률·비용·공정성)만 보이고, 인프라·서비스 상태는 Azure 포털(App Insights, Workbook, 경보)에 흩어져 있다. 새 메뉴는 이를 아키텍처 흐름도와 **에이전트별** 상태로 모아 보여 준다.

운영자의 동선은 "콘솔에서 판단 → 조사는 포털"이다. 콘솔은 정상·주의·이상 판정과 핵심 수치까지 보이고, 깊은 조사는 항목마다 붙은 포털 딥링크로 넘긴다.

## 현재 상태(조사 결과)

- **사이드바**(`src/console/templates/base.html`): Applications · Post-loan monitoring · Grievances · Ops metrics. 새 메뉴는 `Ops metrics` 바로 아래다.
- **관측 자산(배포됨):** Log Analytics + 작업 영역 기반 App Insights(보존 30일, 로컬 인증 끔, `infra/modules/monitoring.bicep`). Foundry 프로젝트 → App Insights 트레이스 연결, 경보 4개(에이전트 단계 실패율, Policy 서킷 open, 게이트웨이 429 비율, 함수 실패), Workbook 1개(`infra/modules/ops-insights.bicep`, `ops-workbook.json`). APIM은 App Insights 로거·Azure Monitor 로거와 토큰 지표 `llm-emit-token-metric`(namespace `ama-llm`, 차원 `agent`=구독 이름, `model`, `api`)를 보낸다(`infra/modules/apim.bicep`). App Gateway WAF 로그(`AGWAccessLogs`·`AGWFirewallLogs`)가 같은 작업 영역에 있다.
- **텔레메트리 이름:** 콘솔 `OTEL_SERVICE_NAME=console`, 로거 `console`(하위 `console.chat`·`console.translate`가 `result=` 형식 로그를 남김, `src/console/app.py`). 오케스트레이터는 `journey.otel` 로거로 `journey.step`(step·outcome·duration_ms·agent·토큰)과 `policy.circuit`을 남긴다(`src/orchestrator/journey/telemetry.py`). Policy `policy.otel`, Mock API `mockapis`.
- **권한:** 콘솔 MI `id-console`은 App Insights에 `Monitoring Metrics Publisher`(쓰기)만 있다. 조회 권한이 없다.
- **네트워크:** 콘솔 서브넷 NSG는 `AzureMonitor` 443 아웃바운드를 허용하고, 전체 거부 아웃바운드 규칙이 없다(`infra/modules/network.bicep`). Log Analytics 쿼리와 ARM(Resource Health) 호출에 네트워크 변경이 필요 없다(배포 후 실제 호출로 확인 필요).
- **포털 임베드 불가:** Azure 포털 Workbook·대시보드는 iframe으로 넣을 수 없다.

## 목표

1. 사이드바 `Ops metrics` 아래에 `System health` 메뉴(`/system`, 한국어 "시스템 상태")를 추가한다. 접근 권한은 `/ops`와 같다(`viewer`, 심사역·감사자).
2. 화면 위에서 아래로:
   1. **요약 배지:** 전체 상태(정상·주의·이상·데이터 부족, 시스템 신호만), 옆에 "품질 주의 N개", 현재 충족된 경보 조건 수, Resource Health `Available` 리소스 수/전체, 마지막 갱신 시각, 기간 선택(최근 1시간·24시간, 기본 1시간).
   2. **아키텍처 흐름도:** `docs/architecture.md` "컨테이너" 다이어그램과 같은 구성요소·연결을 고정 배치 SVG로 그리고, 노드·화살표에 상태 색과 핵심 수치를 입힌다.
   3. **에이전트별 표:** 9개 에이전트(+ `txn-classifier`의 Decision-1.1 호출) 행마다 시스템 신호와 품질 신호.
   4. **경보 조건과 최근 예외:** 경보 4개 조건의 현재 충족 여부, 최근 예외 상위(역할·예외 종류별 건수).
3. 모든 행·노드에 포털 딥링크(App Insights 로그(해당 KQL 포함)·Workbook·Resource Health·APIM)를 단다.

### 화면 스케치

```
System health                                [최근 1시간 ▾]  갱신 17:56 (60초마다)
[● 정상 / ▲ 주의 / ■ 이상]   경보 조건 1/4 충족   리소스 12/12 Available

 [AppGW WAF ●]──99.9%──▶[Console ●]──▶[Queues ●]──▶[Orchestrator ▲]
                            │                         │   │   │
                         Cosmos ●◀────────────────────┘   │   └──▶[Policy ●] [Mock API ●]
                                                          ▼
                              [Foundry Agents ●]──▶[APIM ▲ 429 6%]──▶[Models ●]
                              [Blob ●] [Key Vault ●] [AI Search ●] [Service Bus ◌ 일시 정지]

Agents                      ─ 시스템(선택 기간) ─────────────────   ─ 품질(최근 24시간) ─────
                            호출  실패  429  차단  p95    토큰  TPM%   채택률  보조 지표        표본
underwriting-analyst    ●   42   0%   0    0    11.2s  310K  18%    94% ▲   검토 통과 88%·1.7R  17
early-warning-inv.      ▲  120   1%   9    0    6.8s   540K  72%    100%    ±1 조정 20%       10
officer-assistant       ●   15   0%   0    1    3.1s   48K   2%     —       표본 부족          3
...                                                                  [App Insights ↗] [Workbook ↗]

경보 조건                         최근 예외(상위 10)
 에이전트 단계 실패율   ● 미충족       console  CosmosHttpResponseError  2
 Policy 서킷 open      ● 미충족       func-…   GatewayThrottled         9
 APIM 429 비율         ▲ 충족
 함수 실패             ● 미충족
```

## 비목표·반목표

- **비목표:** 발화된 경보 이력(Alerts Management API), 콘솔에서의 조치(재시작·스케일·pause 해제), 추이 이력 저장(스냅샷), 새 텔레메트리 계측 추가(`console.translate` 로그 수준 조정은 예외), 콘솔 안 트레이스·예외 상세 조사 화면, 기존 Workbook·경보 수정(아래 "경보 기준 단일 원천" 제외).
- **반목표:**
  - 데이터가 없거나 조회가 실패했는데 **초록으로 보이는 것**. 데이터 없음·조회 실패·표본 부족은 항상 회색이다.
  - 화면의 판정 기준이 경보 메일과 달라지는 것.
  - 모니터링 조회가 느리거나 실패해서 콘솔의 다른 화면이나 이 화면의 다른 섹션이 깨지는 것.
  - 화면이나 로그에 원문 PII·프롬프트·모델 응답이 나오는 것.

## 접근 방법

| 안 | 내용 | 장단점 | 결정 |
|---|---|---|---|
| A. 콘솔이 화면을 열 때 직접 조회 | 콘솔이 Log Analytics KQL·Resource Health REST·Cosmos를 병렬 조회, 60초 메모리 캐시 | 항상 최신, 움직이는 부품 최소, `/ops`와 같은 패턴. 콘솔 MI에 읽기 역할 추가 필요(로그에 PII를 남기지 않는 원칙 + 콘솔은 이미 Cosmos 전체 읽기·Key Vault 비밀 읽기 보유라 위험 증가는 작다) | **채택**(사용자 선택) |
| B. 스냅샷 Job + 콘솔은 읽기만 | Container Apps Job이 5분마다 조회해 저장 | 콘솔 권한 불변, 빠름, 추이 이력. 최대 5분 지연, Job·스케줄·저장소 추가 | 기각. 추이가 필요해지면 A의 조회 모듈을 재사용해 옮긴다 |
| C. Workbook 확장 + 콘솔은 링크만 | 기존 Workbook에 섹션 추가 | 코드 최소. 흐름도 표현이 약하고 콘솔 메뉴로 보이려는 목적에 어긋남 | 기각 |

## 정해진 것

### 데이터 원천

| 섹션 | 원천 | 조회 |
|---|---|---|
| 노드 상태 | Resource Health `availabilityStatuses`(리소스 그룹 범위) + App Insights `AppRequests`(역할별 실패율) | ARM REST, KQL |
| 화살표 상태 | App Insights `AppDependencies`(호출 역할 × 대상별 호출 수·실패율·p95) | KQL |
| 에이전트 시스템 신호 | APIM 요청 로그(에이전트 = APIM 구독 이름 `gw-*`)와 `ama-llm` 토큰 지표 | KQL |
| 에이전트 품질 신호 | Cosmos 문서(7종) + App Insights `AppTraces`(콘솔 보조 2종) | Cosmos SQL, KQL |
| 경보 조건 | `ops-insights.bicep`의 경보 4개와 **같은 KQL** | KQL |
| 최근 예외 | `AppExceptions`(역할 × 예외 종류) | KQL |

### 판정 기준

경보 기준과 맞춘다. 숫자는 상수 한 곳에 둔다.

- **노드:** Resource Health `Unavailable` → 이상(빨강). `Degraded`, 또는 역할 요청 실패율 > 1%(표본 ≥ 20) → 주의(주황). `Unknown`·데이터 없음 → 회색. 그 밖 → 정상(초록).
- **Service Bus:** 평상시 pause(네임스페이스 삭제, `src/ops/lifecycle.py`)라서 리소스가 없으면 회색 "일시 정지"로 보이고 이상으로 세지 않는다.
- **화살표:** 실패율 > 1% 주의, > 5% 이상(표본 ≥ 20). 호출 0이면 회색 점선.
- **에이전트(시스템):** 429 비율 > 5%(표본 ≥ 20, 경보와 같음) 또는 실패율 > 1% → ▲.
- **에이전트(품질):** 채택률 < 95% → ▲. 단, `underwriting-reviewer`의 첫 라운드 통과율 기준은 80%다(평가에서 82\~94%, `docs/thought-leadership.md`). 표본 < 10이면 색 없이 "표본 부족". 기준값은 에이전트별로 상수 표에 둔다.
- **충족된 경보:** 경보 4개 중 조건이 충족된 것은 대응 노드(`func-*` → Orchestrator, `apim-*` → APIM) 또는 에이전트 행을 최소 이상(빨강)으로 올린다. 노드 판정 표본 기준(≥ 20)이 경보 기준(예: Functions 실패 ≥ 3건)과 달라 경보가 울리는데 노드가 초록인 일을 막기 위해서다. **(내 판단)**
- **전체 배지:** 시스템 신호(노드·화살표·에이전트 시스템 열·충족된 경보)만으로 판정한다. 이상이 하나라도 있으면 이상, 아니면 주의가 하나라도 있으면 주의, 아니면 정상. 회색(데이터 없음·일시 정지·표본 부족)은 판정에 넣지 않는다. 조회 자체가 실패한 섹션이 있으면 배지 옆에 "일부 조회 실패"를 표시한다.
- **품질은 배지와 분리:** 품질 ▲는 에이전트 표에만 보이고, 배지 옆에 "품질 주의 N개"를 따로 둔다. 배지는 "지금 시스템에 이슈가 있나"만 답한다.
- **데이터 부족 배지:** 흐름도 핵심 노드(Console·Orchestrator·APIM·Foundry) 중 하나라도 회색(데이터 없음)이면 배지는 "정상" 대신 회색 "데이터 부족"이다(이상·주의가 있으면 그것이 우선). 트래픽이 적은 데모 환경에서 1시간 창이 비어 초록으로 보이는 것을 막는다(반목표). **(내 판단)**

### 기간

- 시스템 신호(흐름도·에이전트 시스템 열·예외): 최근 1시간(기본)·24시간 선택.
- 품질 신호: 최근 24시간 고정. 열 머리에 기간을 밝힌다. 데모 환경은 트래픽이 적어 1시간으로 자르면 품질 표가 대부분 비기 때문이다.
- 경보 조건: 각 경보의 창(`PT15M`·`PT1H`)을 그대로 쓴다.

### 에이전트 품질 신호

공통 지표는 **채택률**(에이전트 결과가 쓰인 비율 = 1 − 결정적 폴백·템플릿 대체 비율)이고, 에이전트마다 보조 지표 하나를 더한다.

| 에이전트 | 채택률 정의 | 보조 지표 | 원천(확인된 필드) |
|---|---|---|---|
| `txn-classifier` | 분류 실행 중 `classification.error`가 없는 비율 | luna 폴백 비율(`fallback_items` ÷ Decision 처리 적요) | Cosmos `applications` `underwriting.classification` |
| `underwriting-analyst` | 심사 단계 중 검토를 통과한 의견이 생긴 비율 | `assessment_unavailable` 건수 | Cosmos `applications`(`flags`, `underwriting` 의견·`review`) |
| `underwriting-reviewer` | (채택률 대신) 첫 라운드 통과율 | 평균 라운드 | Cosmos `applications` `review.passed`·`rounds` |
| `early-warning-investigator` | 단계 결정 중 `agent == "agent"` 비율(나머지 `fallback`) | 기본 단계 대비 조정 비율 | Cosmos `loans` 주간 기록·`alerts`(`src/agents/usd_early_warning.py`) |
| `collections-agent` | 제안 중 `by != "fallback"` 비율 | 자동 발송(`autonomy.mode == "auto"`) 비중 | Cosmos `loans` 추심 제안(`src/agents/collections.py`) |
| `consent-notice-agent` | 안내문 중 `source == "agent"` 비율 | — | `Notice.source`(`src/agents/notices.py`). 저장 위치는 빌더가 확인 |
| `grievance-reply-agent` | 회신 초안 중 `source == "agent"` 비율 | — | 위와 같음, Cosmos `grievances` |
| `officer-assistant` | 모델 호출 답변 중 `result=ok` 비율(제안 칩 `topic=` 행은 제외) | `verification_failed` 비율 | `AppTraces` `console.chat` |
| `console-translator` | 즉시 번역 중 `result=ok` 비율 | 사전 번역 실패 로그 건수 | `AppTraces` `console.translate`, Functions `pretranslate … failed` |

- **`console.translate` 로그 수준:** 지금은 `console.chat`만 INFO로 올려져 있어(`src/console/main.py:15-16`) `machine_translate` INFO 로그가 `AppTraces`에 가지 않는다. `main.py`에서 `console.translate`도 INFO로 올린다. 로그 형식은 그대로이고 새 계측이 아니라 설정 한 줄이다. **(내 판단)**
- **합성 트래픽:** Cosmos 기반 품질 신호는 홈 목록과 같은 기준으로 부하·장애 주입·스모크 신청(`source` = load/fault, id `smoke-` 접두사)을 뺀다. 의도적 실패가 채택률을 왜곡하기 때문이다. App Insights·APIM 기반 시스템 신호는 이렇게 나눌 수 없어 전체 트래픽이고, 부하 시험 중에는 시스템 신호와 품질 신호의 표본이 다를 수 있다고 화면 도움말에 밝힌다. **(내 판단)**

### 구현 형태

- **라우트:** `GET /system`(화면 틀), 섹션별 부분 HTML(`/system/flow`, `/system/agents`, `/system/alerts` 등, 이름은 빌더 판단)을 htmx로 따로 불러 느린 조회가 다른 섹션을 막지 않게 한다. **(내 판단)** 60초마다 자동 갱신(`hx-trigger="every 60s"`)과 수동 갱신 버튼.
- **조회 모듈:** 콘솔 안에 원천별 어댑터(Log Analytics·Resource Health·Cosmos)를 두고 `ConsoleDeps`로 주입한다(`src/console/adapters.py`의 기존 패턴). 테스트는 가짜 어댑터로 한다. 조회마다 제한 시간(기본 10초)을 두고, 실패한 섹션만 회색 "조회 실패"로 그린다. 결과는 (섹션, 기간) 단위로 60초 프로세스 메모리 캐시.
- **의존성:** `azure-monitor-query`를 `requirements-console.txt`에 추가한다. Resource Health는 ARM REST를 직접 부른다(관리 SDK 추가 없음). **(내 판단)**
- **권한(인프라):** 콘솔 MI에 리소스 그룹 범위 `Monitoring Reader`(`43d0d8ad-25c7-4714-9337-8ba259a9fe05`) 하나를 준다. 작업 영역 쿼리와 Resource Health 읽기를 모두 덮는다. **(내 판단)** 부족하면 작업 영역 범위 `Log Analytics Reader`를 더한다.
- **설정:** 콘솔 환경 변수에 작업 영역 ID(`monitoring.outputs.lawCustomerId`), 구독 ID, 리소스 그룹 이름, 포털 딥링크용 리소스 ID(App Insights·Workbook·APIM)를 추가한다. 이름은 빌더 판단. 필수 설정이 없으면 `/ops`처럼 404("system health not configured")이고 사이드바 메뉴는 그대로 둔다.
- **경보 기준 단일 원천:** 경보 4개의 KQL·창·임계값을 파일 하나(JSON)로 옮겨 `ops-insights.bicep`(`loadJsonContent`)과 콘솔이 같이 읽는다. 위치와 이미지 복사 방법은 빌더 판단. 경보 동작은 바뀌지 않아야 한다(`infra/tests/expand.ps1` 펼침 결과 비교).
- **흐름도:** 노드·화살표 좌표를 고정한 SVG 템플릿이다. 노드 ↔ Azure 리소스(종류·이름 접두사)와 노드 ↔ App Insights 역할(`AppRoleName`), 화살표 ↔ (호출 역할, 의존성 대상)의 대응은 코드의 정적 표 하나에 둔다. 표에 없는 리소스는 흐름도 아래 "기타 리소스" 목록에 상태와 함께 보인다. 노드를 누르면 해당 포털 화면(또는 APIM이면 에이전트 표로 스크롤)으로 간다.
- **i18n:** 영어 원문 + `src/console/locales/ko/` 카탈로그(기존 규칙). 에이전트 이름·리소스 이름·예외 종류는 번역하지 않는다.
- **미리보기:** `consolepreview` 고정 데이터로 Azure 없이 화면을 볼 수 있게 한다.
- **문서:** `docs/architecture.md`(콘솔 행의 데이터·권한), `docs/runbook/operate.md`(새 화면 사용법·판정 기준), 필요하면 `docs/limitations.md`(단일 레플리카 캐시, 표본 기준)를 갱신한다.

## 위험·확인 필요(빌더가 먼저 실데이터로 확인)

1. **APIM 요청 로그의 구독 이름:** `AppRequests`(APIM App Insights 로거) 또는 `ApiManagementGatewayLogs`에서 요청을 에이전트(구독 `gw-*`)별로 나눌 수 있는 필드가 무엇인지. 안 되면 `ama-llm` 지표의 `agent` 차원으로 호출·토큰만 보이고 429·403·지연은 전체 APIM 단위로 낮춘다.
2. **Resource Health 지원 범위:** Container Apps·Flex Functions·APIM·Foundry 등에서 상태가 `Unknown`으로만 나오면 그 노드는 App Insights 신호로만 판정한다.
3. **Foundry 트레이스·`AppDependencies` 대상 이름:** 화살표 대응 표는 실제 `Target`·`Type` 값을 보고 정한다.
4. **NSG·ARM 접근:** 콘솔에서 `api.loganalytics.io`·`management.azure.com` 호출이 실제로 되는지 배포 후 확인.

### 실데이터 확인 결과(2026-12-03, `rg-amalend`·`log-amalend`, 읽기 전용 조회)

- **쿼리 실행:** `QUERIES` 9개와 경보 4개 KQL이 오류 없이 열을 돌려준다. `exceptions`의 열 별칭 `count`도 그대로 동작한다(열 `role`·`type`·`count`).
- **게이트웨이 구독(위험 1):** `ApiManagementGatewayLogs`의 `ApimSubscriptionId`가 `gw-analyst`·`gw-reviewer` 등 `gw-*`로 나오고 `ApiId`는 `openai`·`decision`이다. `decision` 호출은 구독 값이 빈 문자열이다. 에이전트별 429·403·지연을 나눌 수 있다.
- **토큰 지표:** AppMetrics의 합계 이름은 `Total Tokens`가 맞다. 그러나 `Properties["_MS.MetricNamespace"]`는 비어 있어 네임스페이스 `ama-llm` 필터는 0행이었다. `agent` 차원이 `gw-*`인 것으로 거르도록 `tokens` 쿼리를 고쳤다.
- **Resource Health 지원(위험 2):** 리소스 그룹 조회는 페이지가 4쪽이고 `nextLink`를 따라가야 전부 나온다. Cosmos·Key Vault·AI Search·Storage·APIM·Application Gateway·Foundry(`ais-`)·Functions(`Unknown`)만 나오고, Container Apps(`ca-*`)는 나오지 않는다. 그래서 `console`·`policy`·`mockapi` 노드는 `AppRequests` 신호로만 판정한다. 모델 배포(`accounts/deployments`)도 나오지 않아 `models` 노드는 APIM→모델 화살표 신호로만 판정한다.
- **의존성 대상(위험 3):** `AppDependencies.Target`은 호스트명(`*.documents.azure.com`, `*.queue.core.windows.net`, `*.blob.core.windows.net`, `*.vault.azure.net`, `ais-*.services.ai.azure.com`, `ca-policy.*`, `ca-mockapi.*`)이라 `EDGES.match`가 그대로 맞는다. 호출 역할 이름은 `console`·`orchestrator`·`policy`·`mockapi`이고 Functions 요청 역할은 `func-*`다. `Target`에는 SDK 스팬 이름(`ContainerProxy.read_item` 등)도 섞여 있으나 어느 `match`에도 걸리지 않는다. Service Bus 대상은 없다(일시 정지).
- **노드 이름 접두사:** 실제 이름은 Application Gateway `agw-*`, Foundry `ais-*`, Storage `stfn*`(큐·테이블)·`stdat*`(데이터 Blob)·`stagt*`(Foundry 에이전트 저장소)다. 기존 접두사 `appgw`·`aif`/`foundry`는 맞지 않았고 `queues`·`blob`이 같은 `st` 접두사로 세 계정에 모두 걸렸다. `appgw`→`agw`, `foundry`→`ais`, `queues`→`stfn`, `blob`→`stdat`로 고쳤다. `stagt*`는 "기타 리소스"에 나온다. `models`는 접두사가 비어 있어 어떤 리소스와도 맞지 않는다(의도대로).
- **채팅·번역 결과 코드:** `chat`의 `result`는 `ok`·`blocked` 같은 코드값이다. `translate`는 `console.translate` 로거가 INFO가 아니어서 0행이었다(`main.py`에서 INFO로 올림, 배포 뒤 확인 필요).
- **콘솔 실패율:** 24시간 `AppRequests`에서 `console` 역할은 3,769건 중 960건이 `Success == false`였고 대부분 4xx(404 등)였다. 결정: 노드 실패율에서 4xx(429 제외)는 실패로 세지 않는다(`requests` 쿼리 수정, 5xx·429·숫자가 아닌 코드는 실패). 수정 뒤 24시간 `console`은 3,790건 중 실패 0건이다.
- **Cosmos 원천:** 사설망 전용이라 이 단계에서는 실행하지 못했다. 쿼리는 코드(`monitoring.py`) 경로와 단위 테스트로만 확인했다.
- **아직 못 한 것(위험 4):** 콘솔 컨테이너에서의 `api.loganalytics.io`·`management.azure.com` 도달은 배포 뒤 확인한다.

## 빌더에게 맡기는 것

부분 HTML 경로 이름, 어댑터·모듈 구조, 캐시 구현, SVG 좌표·스타일(기존 `console.css` 톤), 딥링크 URL 형식, 환경 변수 이름, 경보 기준 JSON 위치, KQL 세부, 테스트 구성(기존 `tests/console/` 패턴).
