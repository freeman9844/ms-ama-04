# 아키텍처

동의 기반 합성 데이터로 SME 현금흐름 대출을 심사·모니터링·추심하는 에이전트 시스템의 as-built 아키텍처다. 신청 건별 흐름은 Service Bus 메시지로 구동되는 Container Apps 워커가 Cosmos 문서에 저장되는 결정론적 상태 그래프로 관리하고(2026-12-19 Durable Functions에서 전환, [ADR-014](adr/ADR-014-servicebus-aca-runtime.md)), 각 단계 안에서 Foundry 프롬프트 에이전트가 도구를 써서 자율 판단한다. 신용 규칙은 LLM 밖의 결정론적 Policy Engine이 판정하고, 최종 결정은 심사역이 콘솔에서 내린다. 데이터·제어 평면은 VNet 격리 + Private Endpoint로 닫혀 있고 무키(managed identity) 인증을 쓰며, 외부로 열린 진입점은 Application Gateway WAF v2 앞단의 콘솔뿐이고 WAF가 운영자 IP가 아닌 요청을 막는다([ADR-011](adr/ADR-011-appgw-waf-entry.md); 데모 모드는 Easy Auth 꺼짐, [ADR-007](adr/ADR-007-demo-auth-mode.md) 참조; 운영 전환 시 Entra 복원).

> **합성 데이터 기준.** 실제 마이데이터·홈택스·PG API 대신 합성 데이터와 Mock API를 쓴다. 현행 USD 평가 수치는 `eval/reports/job-eval-vt80bia/report.md`(심사·안전성, 2026-12-02), `eval/reports/job-eval-xv9ktac/report.md`(분류, 규칙 기준선은 이전 `eval/reports/job-eval-g4nnrya/report.md`), `eval/reports/job-eval-5qk0rop/report.md`(조기경보, 2026-12-02)에서, 조기경보 리드는 `eval/reports/usd-lead-20261202113554/report.md`에서, 부하·비용 수치는 Service Bus·ACA 런타임의 최신 USD 측정 `ops/reports/load-20261219022222/report.md`(R21 재측정, 균형 48건, 2026-12-19)와 첫 회차 `ops/reports/load-20261219003724/report.md`에서, Durable 런타임 마지막 회차는 `ops/reports/load-20261209004615/report.md`(균형 48건, 2026-12-09)에서 인용한다. 그보다 앞선 보고서(`load-20261130104720`, `load-20261128132033`, `load-20261102110233`, `job-eval-9imbutm` 등)는 이력이다. 배포·운영 실행 기록은 [runbook/deploy-history.md](runbook/deploy-history.md)에 있다.

> 상위 Spec 대비: 설계 Spec(`docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md`)은 에이전트를 5종으로 묶었으나, 구현은 역할을 9개 `AgentSpec`으로 분리했다(아래 [에이전트](agents.md) 참고). 데이터 수집은 에이전트가 아니라 결정적 코드다. 코드가 기준이다.

## 시스템 컨텍스트

```mermaid
flowchart LR
  customer["고객(마켓플레이스 셀러)"]
  borrower["고객 콘솔 · 내 대출 관리<br/>(데모: 셀러 선택)"]
  officer["심사역 / 심사 관리자 / 감사자"]
  operator["운영자"]
  subgraph azure["Azure 경계 (Korea Central, VNet 격리)"]
    console["Officer Console"]
    orch["Journey Orchestrator<br/>(Service Bus + ACA 워커)"]
    foundry["Foundry 에이전트 + 모델"]
    policy["Policy Engine"]
    subgraph ext["외부 데이터 제공자 대역 (데모)"]
      mock["Mock MyData/세무/PG API"]
    end
  end
  real["운영: 마이데이터 사업자·홈택스·PG사"]
  customer -->|/apply: 데이터 3종 동의·금액·기간| console
  borrower -->|동의 철회·이의제기| console
  officer -->|로그인 / 승인·거절| console
  operator -->|"상시: App Gateway WAF(운영자 IP만), 데모는 Easy Auth 꺼짐"| console
  operator -.->|배포 창: 데이터 평면 작업| orch
  console --> orch
  orch <--> foundry
  orch <--> policy
  orch <-->|동의 발급, 토큰으로 원천 조회| mock
  mock -.->|운영 전환 시 대체| real
```

고객(마켓플레이스 셀러)은 고객 콘솔에서 사업자를 고른 뒤(`/borrower`) 대출 신청 메뉴(`/apply?applicant_id=<사업자>`)에서 은행·세무·PG 데이터 3종에 모두 동의하고 금액($100\~$10,000)·기간(6\~12개월, 기본 6개월)을 넣어 신청한다(`src/console/customer.py`). 이 신청은 심사역 콘솔과 같은 접수 큐로 들어가 같은 흐름을 탄다. 심사역·운영자는 콘솔로 들어온다. 콘솔 앱은 internal 환경 `cae-int`에 있고, 인터넷에서는 공용 IP → Application Gateway WAF v2(`snet-appgw`)를 거쳐서만 닿는다. WAF 사용자 지정 규칙이 운영자 공인 IP(`CONSOLE_IP`)가 아닌 요청을 403으로 막는다([ADR-011](adr/ADR-011-appgw-waf-entry.md); 데모 모드는 Easy Auth 꺼짐, [ADR-007](adr/ADR-007-demo-auth-mode.md) 참조; 운영 전환 시 Entra 복원). 운영자 데이터 평면 작업(Foundry·ACR 빌드)만 배포 창에서 잠시 열린다(아래 [네트워크](#네트워크)). 결정 탭의 심사 도우미 채팅은 콘솔이 가명 스냅샷을 만들어 콘솔 관리 ID로 Foundry 에이전트 `officer-assistant`를 부르고, 모델 호출은 APIM 연결 `gw-officer-chat`(gpt-6-luna)을 거친다([에이전트](agents.md#심사역-결정-채팅)). 그 전에 콘솔은 판정의 규칙 버전과 걸린 코드에 맞는 [규정 해설](#규정-해설-검색2026-12-22)을 AI Search에서 찾아 근거로 넣는다. 데이터 기계 번역도 같은 방식으로 `console-translator`를 `gw-translator`로 부른다. 원문은 영어이고 대상 언어는 `TRANSLATION_TARGETS`(기본 `ko`)다([에이전트](agents.md#다국어-데이터-번역), [ADR-012](adr/ADR-012-usd-only-english-i18n.md)). 새 신청·대출·경보·이의 문서는 쓰는 쪽이 저장 직후 `pretranslate` 큐에 번역 요청(`pt:<source>:<id>:<_etag>`, `src/orchestrator/journey/publishing.py`)을 보내고, `wk-monitoring`이 가명처리한 문구를 미리 번역해 `translations` 컨테이너에 저장한다(원문은 저장하지 않음). 요청은 최선 노력이라 발송에 실패해도 쓰기는 실패하지 않고, job-wake가 2\~10분 전에 바뀐 문서의 요청을 같은 MessageId로 다시 보낸다(2026-12-19 전, Functions 시절에는 Cosmos 변경 피드 트리거 `pretranslate_<source>`), 콘솔은 한국어 렌더 때 이를 먼저 읽는다. 저장 번역이 없는 문구만 브라우저 즉시 번역이 맡는다.

## 컨테이너

```mermaid
flowchart TB
  agw["Application Gateway WAF v2<br/>(snet-appgw, 공용 IP)"]
  subgraph int["internal 환경 cae-int (snet-apps-int)"]
    console["Officer Console<br/>FastAPI + HTMX"]
    workers["Service Bus 워커 (KEDA 0→N)<br/>wk-journey · wk-agent-assemble · wk-agent-assess<br/>wk-consent · wk-monitoring"]
    wake["job-wake<br/>(cron 1분: 타이머·outbox·동의 inbox)"]
    policy["Policy Engine"]
    mock["Mock API<br/>(외부 기관 대역, 복제본 1)"]
    smoke["smoke / eval / ops Job"]
    rulesjob["job-rules<br/>(규칙 게시, 수동)"]
  end
  foundry["Foundry Agent Service<br/>프롬프트 에이전트 + 모델"]
  apim["API Management<br/>AI 게이트웨이 (내부 모드)"]
  search["AI Search"]
  acr["Container Registry"]
  cosmos["Cosmos DB (NoSQL)<br/>상태의 원천"]
  blob["Blob Storage"]
  rules["규칙 저장소<br/>Blob WORM(strul) + App Configuration"]
  sb["Service Bus (Premium)<br/>평상시 pause"]
  kv["Key Vault"]
  obs["App Insights / Log Analytics<br/>(+ AGWAccessLogs·AGWFirewallLogs)"]

  agw -->|HTTPS, 운영자 IP만| console
  agw -.->|진입·WAF 로그| obs
  console -->|읽기, consent_commands만 쓰기| cosmos
  console -->|시작·결정·명령| sb
  sb -->|메시지·KEDA 확장| workers
  workers -->|다음 단계 명령·이벤트| sb
  wake -->|만기 타이머·outbox 재전송| sb
  wake -->|동의 inbox·타이머, 삭제 복구| cosmos
  workers -->|에이전트 실행| foundry
  foundry -->|모델 호출, BYOM 연결 gw-*| apim
  workers -.->|거래 분류 Decision-1.1, 규칙 미분류 적요만| apim
  apim -->|MI 인증, 모델 배포| foundry
  foundry -.->|벡터 저장소| search
  console -.->|규정 해설 하이브리드 검색| search
  console -.->|질문 임베딩, 직접 호출| foundry
  rulesjob -.->|규정 해설 임베딩·색인| foundry
  rulesjob -.->|규정 해설 색인| search
  workers --> policy
  policy -.->|규칙·현행 포인터 읽기, 60초| rules
  console -.->|규칙 읽기(신호등·판정 설명)| rules
  rulesjob -->|동봉 YAML 게시| rules
  workers -->|동의 발급, Bearer 토큰 조회| mock
  workers -->|상태 문서 ETag 조건부 저장| cosmos
  workers --> blob
  workers --> kv
  acr -.->|이미지| console
  acr -.->|이미지| int
  console --> obs
  workers --> obs
  wake --> obs
  policy --> obs
```

| 구성요소 | 호스팅 | 책임 | 데이터 | 인증 | 코드 경로 |
|---|---|---|---|---|---|
| Officer Console | Container Apps internal `cae-int`(진입은 Application Gateway WAF v2) | 고객 콘솔(`/borrower` 사업자 선택 뒤 그 사업자 기준: `/apply?applicant_id=` 대출 신청, `/borrower/<신청인>` 신청 현황·상환 플랜·받은 안내·동의 관리·이의제기(최신 신청·최신 대출 기준, 2026-12-03), Easy Auth 모드에서는 CreditOfficer·CreditManager만 대리 진입(그 외 403, 2026-12-04), 데모 고정 역할 모드에서는 진입 통제만 받음 — 데모 비밀번호가 설정돼 있으면 심사역과 같은 데모 로그인 세션 필요), 신청 목록·탭형 상세 근거 열람, 승인/거절, 사후 재생(대기 항목 추심 승인·고객 응답·플랜 변경 승인·재조정 결정이 있으면 정지, 끝나면 재개·종료)·추심 제안 승인/수정/반려·플랜 변경 승인/반려·고객 응답 없이 계속·4주 잔고 전망, 공정성·이의제기 화면(심사역 사이드바 하단 `고객 콘솔 열기`), 시스템 상태 화면 `/system`(흐름도·에이전트별 신호·경보 조건·최근 예외, [운영](runbook/operate.md#시스템-상태-화면)) | Cosmos(읽기, 동의 명령 inbox `consent_commands`만 쓰기. 조회 상한: 홈 통계는 최신 5,000행(`STATUS_LIMIT`, 상한에 걸리면 "최신 N" 표시), 신청인별 신청·동의·이의는 100행(`APPLICANT_LIMIT`), 2026-12-20), Service Bus(시작·결정·명령 전송, pause 중에는 동의 명령만 inbox로 받고 그 밖의 쓰기는 503), Log Analytics 쿼리, Resource Health 읽기(시스템 상태 화면, 60초 프로세스 메모리 캐시) | Easy Auth(Entra, 리디렉션 URI는 게이트웨이 이름). 운영자 IP 제한은 WAF 규칙. `consoleAuthEnabled=false`면 데모 고정 역할 + 데모 로그인(공유 비밀번호, 클라이언트별 10분 10회 실패 시 429, 로그인 폼은 이중 제출 CSRF 쿠키 `ama_login_csrf`와 토큰, 로그아웃은 CSRF 토큰이 붙은 `POST /logout`만(`GET`은 405), 2026-12-20, [ADR-007](adr/ADR-007-demo-auth-mode.md)). 콘솔 관리 ID `id-console`에 리소스 그룹 Monitoring Reader(시스템 상태 화면 조회, 읽기 전용) | `src/console/app.py`, `src/console/auth.py`, `src/console/route_context.py`, `src/console/adapters.py`, `src/console/system_*.py` |
| Application Gateway WAF v2 | `snet-appgw`, 공용 IP `pip-agw-*`(DNS 레이블), WAF_v2 자동 확장 0–2. 테넌트 비용 자동화가 매일 밤 정지하고, 데모 사이에는 일부러 정지해 둔다([네트워크](#네트워크)) | HTTPS 종단(Key Vault 자체 서명 인증서), HTTP→HTTPS 영구 리디렉션, WAF 정책(Prevention, DRS 2.2·Bot Manager 1.1·HTTP DDoS 1.0(Preview, 2026-12-23), `allowOperatorOnly`), 재작성 규칙 세트 `client-ip`로 `X-Forwarded-For`를 게이트웨이가 본 클라이언트 주소로 덮어씀(2026-12-20), 백엔드 HTTPS·`/healthz` 프로브 | 없음 | 사용자 할당 ID `id-appgw-*`(비밀 `appgw-console` 범위 Key Vault Secrets User, 2026-12-20부터. 그 전에는 볼트 범위) | `infra/modules/appgw.bicep`, `src/ops/appgw_cert.py`, `src/ops/console_access.py` |
| Journey Orchestrator(Service Bus 워커) | Container Apps internal `cae-int`, 앱 5개 `wk-journey`·`wk-agent-assemble`·`wk-agent-assess`(최대 4, R21)·`wk-consent`·`wk-monitoring`, KEDA Service Bus 스케일러로 0→N. 이미지 하나(`src/runtime/Dockerfile`)를 역할 인수로 나눔 | 신청 건별 상태 그래프([상태 그래프](#상태-그래프)), HITL 대기, 재시도·보상, 단계 계약 검증, 계량, 동의 수명주기, 사후 모니터링 핸들러 | Cosmos(상태의 원천, ETag 조건부 저장), Blob, Service Bus | 역할별 Managed Identity(`id-wk-journey`·`id-wk-assemble`·`id-wk-assess`·`id-wk-consent`·`id-wk-monitoring`; Service Bus는 역할이 받는 큐·구독(Data Receiver)과 보내는 큐·토픽(Data Sender) 범위만, `infra/resources.bicep` `workerBusGrants`, 2026-12-20. 그 전에는 공유 ID `id-orch`에 네임스페이스 범위), Cosmos 컨테이너·Blob·가명 키·Foundry·Sandbox 권한도 역할별 매트릭스(`infra/worker-data-grants.json`, 2026-12-24 라이브 반영, 옛 할당 [정리](runbook/deploy.md#워커-데이터-평면-권한-분리-뒤-정리) 완료), KEDA는 `id-keda` | `src/runtime/worker.py`, `src/orchestrator/journey/graph.py`, `src/orchestrator/journey/driver.py`, `src/orchestrator/journey/consent_graph.py` |
| job-wake | Container Apps Job internal `cae-int`(cron 1분) | 만기 타이머 발송, 발행 대기(outbox) 재전송, 낡은 실행 표시(30분) 재전송, 동의 inbox·동의 타이머 처리(버스와 무관), 사전 번역 요청 보충, 삭제 복구. 운영 작업 `outbox-pending`도 인수만 바꿔 실행 | Cosmos, Blob, Service Bus | Managed Identity(`id-wake`; Service Bus는 보내는 큐·토픽 범위 Data Sender만) | `src/orchestrator/journey/wake.py`, `infra/modules/wake-job.bicep` |
| Sandbox Group(선택) | ACA Sandboxes `sbx-amalend`(공개 프리뷰, 환경 미연결) | 분석가 `run_python` 계산(`ANALYST_CODE_RUNTIME=sandbox`일 때만, 기본 `foundry`) | 없음(egress Deny·Full·Enforced) | `id-wk-assemble`을 뺀 워커·job-wake 관리 ID와 `id-eval`(Sandbox Data Owner) | `src/agents/sandbox.py`, `infra/modules/sandbox-group.bicep` |
| Policy Engine | Container Apps internal `cae-int` | 버전드 YAML 규칙으로 자격·한도·금리 구간 판정, reason code 반환(순수 함수). 규칙은 동봉 YAML 또는 [규칙 저장소](#규칙-저장소2026-12-22)에서 읽는다. 규칙을 못 읽으면 503 `rules_unavailable`(fail-closed) | 규칙 저장소(읽기) | Managed Identity(`id-apps`), 환경 내부 ingress(`internal: true`) | `src/policy/app.py`, `src/policy/engine.py`, `src/policy/rules.py`, `src/policy/store.py` |
| 규칙 저장소 | Blob 계정 `strul<sfx>`(컨테이너 `rulesets`, WORM)와 App Configuration `appcs-<sfx>`(Developer), 둘 다 PE 전용·로컬 인증 끔. 게시 Job `job-rules` | 규칙 YAML(`<version>.yaml`)과 규정 해설(`manual-<version>-r<N>.md`) 불변 보관, 해시 카탈로그와 상품별 현행 포인터. 상세는 [규칙 저장소](#규칙-저장소2026-12-22) | 규칙 YAML·해설 마크다운(버전마다 동봉)·카탈로그·포인터 | 읽기 `id-apps`·`id-console`·`id-eval`, 쓰기 `id-rules`만 | `infra/modules/appconfig.bicep`, `infra/modules/storage.bicep`, `src/opsjob/rules.py`, `src/ops/rules.py` |
| Mock API | Container Apps internal `cae-int`(복제본 1) | 합성 원천 데이터 제공, 동의 발급·철회, 토큰 범위·만료·활성 상태 확인, 대출 후 흐름 재생과 장애 주입(`FAULT_MODE`) | 합성 데이터(시드로 생성), Blob `consent-authority`(ID별 상태) | Managed Identity(`id-mockapi`), 환경 내부 ingress, `MOCK_CONSENT_SECRET` | `src/mockapis/app.py`, `src/mockapis/consent.py`, `src/mockapis/postloan.py` |
| 에이전트(9종) | Foundry Agent Service(standard setup, capability host) | 단계 안 자율 판단. 사내 도구는 오케스트레이터가 실행(function tool) | 도구 경유 | 워커 관리 ID(`id-wk-*`, `id-wk-assemble` 제외; 콘솔 보조 2종은 `id-console`) → `Azure AI User`/`Cognitive Services OpenAI User` | `src/agents/` |
| AI 게이트웨이 | API Management Developer, 내부 VNet 모드(`snet-apim`) | 에이전트별 TPM 한도, 콘텐츠 안전(Prompt Shields), 토큰 지표(agent·model) | 없음(본문 미기록) | 에이전트별 구독 키(Foundry 연결) → APIM MI로 Foundry 호출 | `infra/modules/apim.bicep`, `infra/modules/foundry/gateway-connections.bicep`, `src/agents/gateway.py` |
| AI Search | Azure AI Search Basic + PE | [규정 해설](#규정-해설-검색2026-12-22) 하이브리드 검색(인덱스 `policy-manual`) + Foundry 벡터 저장소 연결 | 규정 해설 인덱스, Foundry 벡터 저장소 | `id-console`(Index Data Reader)·`id-rules`(Index Data Contributor·Service Contributor)·Foundry 프로젝트 관리 ID(Index Data Contributor·Service Contributor), 키 인증 끔, `publicNetworkAccess: disabled` | `infra/modules/search.bicep`, `src/agents/manual_search.py`, `src/opsjob/manual_index.py` |
| 송신 방화벽 | Azure Firewall Basic `azfw-<env>` + 정책 `afwp-<env>`(`AzureFirewallSubnet`, 공용 IP 2개), 경로 테이블 `rt-egress`. `EGRESS_MODE`가 `off`가 아니면 존재 | `snet-apps-int`·`snet-agents` 송신 FQDN 허용 목록, catch-all 기록·거부, 위협 인텔리전스 Alert([송신 통제](#송신-통제2026-12-29)) | 방화벽 로그(LAW) | 없음(경로로 강제) | `infra/modules/egress-firewall.bicep`, `infra/modules/network.bicep`, `src/ops/egress.py` |
| Container Registry | Azure Container Registry + PE | 콘솔·Policy·Mock·Job 컨테이너 이미지 | 이미지 | MI `AcrPull`, 배포 창에 운영자 push | `infra/modules/acr.bicep` |
| smoke/eval/ops Job | Container Apps Job internal `cae-int` | 배포 후 스모크, 분류·심사 평가(현행 규칙 버전 기준), 운영 리포트 생성. 규칙·규정 해설 게시·상태는 전용 `job-rules`(`id-rules`, 수동 트리거, eval 이미지, `OPS_TASK=rules-publish`·`rules-manual`·`rules-index`·`rules-status`) | id-eval: Blob `eval-reports`(쓰기)·Foundry/OpenAI·규칙 저장소(읽기); id-rules: 규칙 Blob(쓰기)·App Configuration(Data Owner)·AI Search(색인)·Foundry OpenAI(임베딩); id-ops: Cosmos(읽기)·큐; id-smoke: Cosmos·Blob(읽기)·큐·Service Bus(송신)·Key Vault(비밀 목록만, Key Vault Reader)·Foundry(전 경로 점검) | Managed Identity(`id-smoke`/`id-eval`/`id-ops`) | `infra/modules/smoke-job.bicep`, `infra/modules/eval-job.bicep` |
| Service Bus | Service Bus Premium + PE | `consent.events`·`flow.updated`·`alert.raised`·`repayment.updated`·`grievance` 토픽, 워커 큐 `journey`·`consent`(세션)·`agent-assemble`·`agent-assess`·`grievances`·`grievance-decisions`·`monitoring-replay`·`restructure-decisions`·`pretranslate`(중복 감지 1시간), DLQ 경보 `alert-sb-deadletter`. 평상시 pause(드레인 뒤 네임스페이스 삭제) | 없음 | Managed Identity. 네임스페이스 범위에는 Data Sender 4개(`id-apps`·`id-smoke`·`id-console`·`id-ops`)와 KEDA 스케일러 `id-keda`(Data Owner)만 남고, 워커·job-wake는 엔터티 범위(2026-12-20) | `infra/modules/servicebus.bicep`, `src/ops/lifecycle.py` |
| 데이터 저장소 | Cosmos DB(NoSQL), Blob Storage(계정 4개: 에이전트·데이터·동의 기관 `stAuthority`·규칙 `strul`), App Configuration | 신청(`run` 상태)·동의(`lifecycle` 상태)·동의 명령 inbox·분류·대출·경보·삭제 증명·이의, 원천 데이터·리포트. 규칙 YAML·포인터는 별도 계정과 App Configuration에 둔다(쓰기 주체를 `id-rules` 하나로 좁히려고 데이터 계정과 분리) | — | Cosmos SQL RBAC, Storage Entra RBAC | `infra/modules/cosmos.bicep`, `infra/modules/storage.bicep` |
| 플랫폼 | Key Vault, Managed Identity, App Insights, Log Analytics | 비밀·무키 인증·관측성([관측·경보](#관측경보)). 사용자 할당 관리 ID는 15개(`id-wk-*` 5·`id-wake`·`id-apps`·`id-smoke`·`id-mockapi`·`id-console`·`id-eval`·`id-ops`·`id-keda`·`id-appgw`, 2026-12-20 `id-orch` 삭제 뒤. 2026-12-22 규칙 게시 전용 `id-rules` 추가. SRE 그룹의 `id-sre-<env>`는 별도) | — | RBAC | `infra/modules/keyvault.bicep`, `infra/modules/identities.bicep`, `infra/modules/monitoring.bicep` |
| Azure SRE Agent(선택) | 별도 그룹 `rg-<env>-sre`의 `Microsoft.App/agents@2025-05-01-preview`(프리뷰), 데이터 평면 `azuresre.dev` | Sev0\~2 경보 자동 조사(Review 모드, 실행 전 사람 승인)·일일 상태 점검. 있는 동안 상시 과금이라 `ops sre down`으로 지울 수 있다 | 본 그룹 App Insights·Log Analytics(읽기) | 사용자 할당 ID `id-sre-<env>` + 시스템 ID. 본 그룹에 Reader·Log Analytics Reader(기본 Low, High일 때만 Contributor) | `infra/sre-agent/`, `src/ops/sre_agent.py` |

**경계 원칙:** 구성요소 사이에는 `src/shared/contracts.py`의 버전드 Pydantic 계약만 오간다. 에이전트는 서로 직접 호출하지 않고, handoff는 오케스트레이터나 이벤트로만 일어난다. 사내 도구(Mock API·Policy·데이터 조회)는 Foundry가 아니라 VNet 안 오케스트레이터가 실행해 감사 로그에 남긴다.

### 외부 데이터 제공자 경계 (Mock API)

Mock API는 우리 시스템 구성요소가 아니라 **외부 기관의 대역**이다. 데모라서 VNet 안 Container App으로 띄웠지만, 오케스트레이터는 외부 API를 부르듯 동의를 받고 그 토큰으로만 원천을 조회한다(`src/orchestrator/journey/adapters.py`의 `HttpMockApi`). 그래서 운영 전환 때는 이 어댑터와 연결 대상만 바뀌고 여정·에이전트·계약은 그대로다.

| 엔드포인트 | 대역 대상 | 운영 전환 시 |
|---|---|---|
| `POST /consents`, `POST /consents/{id}/revoke`, `POST /consents/{id}/token` | 제공기관의 동의·토큰 발급과 철회, 같은 동의의 범위를 좁힌 토큰 재발급(사후 감시, 2026-12-03) | 제공기관 표준 인증·동의 절차와 토큰 수명 관리 |
| `/mydata/profile`, `/mydata/transactions`, `/mydata/flow` | 마이데이터 사업자(은행 계좌 프로필·거래, 대출 후 거래) | 마이데이터 표준 API |
| `/tax/filings` | 홈택스(세금 신고) | 세무 데이터 제공 경로 |
| `/pg/settlements`, `/pg/flow` | PG사(카드·간편결제 정산, 대출 후 정산·주문) | PG사 정산 API |
| `/marketplace/flow` | 마켓 플랫폼(USD 대출 후 주간 스냅샷: 주문·취소·평점·등급·미정산·패널티) | 마켓 플랫폼 판매자 API(실제 연동은 운영 전환 과제) |
| `/admin/faults`, `FAULT_MODE` | 제공기관 장애(503 전부·원천별 첫 요청) | 없음(시연·장애 시나리오 전용) |

동의 원장은 둘이다. **우리 쪽 원장**은 Cosmos `consents`(범위·만료·철회 상태)와 `deletion_proofs`(삭제 증명)로, 콘솔과 수명주기 오케스트레이션이 이것을 기준으로 삼는다. **제공기관 쪽 원장**은 전용 Blob 컨테이너 `consent-authority`에 동의 ID별 상태와 동의 내용(범위·만료, 토큰 아님)을 보관한다. 동의 내용은 토큰 재발급에만 쓴다. 토큰의 HMAC 서명·만료·범위가 맞아도 매 접근 시 `active`를 확인하지 못하면 원천을 반환하지 않는다. 철회는 `revoked` 저장 후 응답하며 재시작·복제본 전환으로 되돌아가지 않는다. [전환 절차](runbook/usd-cutover.md), [ADR-009](adr/ADR-009-deletion-vs-explainability.md), [한계](limitations.md).
> 상위 Spec 대비: Spec §2.3은 Service Bus Premium을 상시 가정하지만, 비용 때문에 평상시 pause(네임스페이스 삭제)한다. 2026-12-19 전환 뒤에는 Service Bus가 모든 비동기 처리의 전달 수단이라 pause 동안 신청 처리·사후 재생이 멈추고 워커는 0으로 내려간다. 진실의 원천은 Cosmos라 resume 뒤 job-wake가 만기 타이머와 발행 대기를 다시 보낸다. 동의 철회·만료만은 pause 중에도 콘솔 inbox(`consent_commands`)와 job-wake로 계속 처리한다([ADR-014](adr/ADR-014-servicebus-aca-runtime.md#pause-중-동의-처리콘솔-쓰기-권한-예외)). Durable 시절에는 `SERVICEBUS_FQDN`이 비면 `monitoring-replay` 큐가 같은 처리를 인라인으로 했다.

## 네트워크

```mermaid
flowchart TB
  subgraph vnet["Spoke VNet 192.168.0.0/16 (Korea Central)"]
    agents["snet-agents 192.168.0.0/24<br/>Foundry Agent"]
    pe["snet-pe 192.168.1.0/24<br/>Private Endpoint"]
    appsint["snet-apps-int 192.168.4.0/24<br/>cae-int (internal, 콘솔·워커 포함)"]
    appgwnet["snet-appgw 192.168.7.0/24<br/>Application Gateway WAF v2"]
    apimnet["snet-apim 192.168.6.0/27<br/>APIM (internal)"]
    fw["AzureFirewallSubnet 192.168.8.0/26<br/>Azure Firewall Basic (송신 허용 목록)"]
  end
  operator["운영자 IP"]
  pe -->|Private DNS| data["Foundry·Cosmos·Storage·Search·KV·Service Bus·ACR"]
  operator -->|상시: HTTPS, WAF가 운영자 IP만 통과, 데모는 Easy Auth 꺼짐| appgwnet
  operator -.->|배포 창: Foundry·ACR public 허용| data
  appgwnet --> appsint
  agents --> apimnet
  appsint -.->|rt-egress 0.0.0.0/0, audit·enforced| fw
  agents -.->|rt-egress 0.0.0.0/0, audit·enforced| fw
  fw -->|허용 목록 FQDN만: Entra·MCR·App Insights·ARM 등| internet["인터넷"]
```

평상시 모든 PaaS 리소스의 public network access는 꺼져 있고 Private Endpoint로만 접근한다. 운영자 데이터 평면 작업(배포·시드)에는 `operatorIp` 파라미터로 Foundry 계정의 public access를 잠시 켜고 기본 거부 + 운영자 IP 허용을 적용한 뒤 작업이 끝나면 다시 끈다(`infra/modules/foundry/account.bicep`: `publicNetworkAccess`는 `operatorIp`가 있을 때만 `Enabled`). ACR는 `az acr build` 에이전트가 IP 규칙 밖이라 빌드 창(`window open --acr`) 동안 IP 제한 없이 전체 공개(`defaultAction: Allow`)했다가 `window close`로 닫는다([ADR-004](adr/ADR-004-private-network-deploy-window.md)). 콘솔은 internal 환경 `cae-int`에 있어 VNet 밖에서 직접 닿지 않는다. 인터넷 진입은 공용 IP의 Application Gateway WAF v2 하나뿐이고(상시, 배포 창 토글과 무관), WAF 사용자 지정 규칙 `allowOperatorOnly`가 `CONSOLE_IP`(`window open`이 비어 있을 때만 설정) 밖의 요청을 막는다. Bicep(`infra/modules/appgw.bicep`의 `allowedIp`)은 IP를 하나만 받아, 손으로 더한 허용 IP는 다음 `azd provision`에서 사라진다. 비어 있으면 `192.0.2.0/32`만 허용해 fail-closed다. 게이트웨이는 재작성 규칙 세트 `client-ip`(규칙 `set-x-forwarded-for`, `{var_client_ip}`)로 백엔드에 보내는 `X-Forwarded-For`를 자신이 본 클라이언트 주소로 덮어쓴다. 콘솔 데모 로그인의 클라이언트별 시도 제한이 이 머리글 첫 주소를 쓰므로, 요청이 머리글을 위조해 제한을 피하지 못하게 한 것이다(2026-12-20). 게이트웨이는 Key Vault의 자체 서명 인증서(비밀 `appgw-console`)를 그 비밀 범위 권한만 가진 사용자 할당 ID로 읽고(2026-12-20부터, 그 전에는 볼트 범위), 백엔드는 콘솔 FQDN으로 HTTPS 연결한다([ADR-011](adr/ADR-011-appgw-waf-entry.md); 데모 모드는 Easy Auth 꺼짐, [ADR-007](adr/ADR-007-demo-auth-mode.md) 참조; 운영 전환 시 Entra 복원). 진입·WAF 로그(`AGWAccessLogs`, `AGWFirewallLogs`)는 Log Analytics로 간다. 테넌트 비용 자동화가 매일 밤(00:50 KST 전후, 2026-11-30·12-01 활동 로그) 게이트웨이를 멈추고, 데모 사이에는 대기 비용을 줄이려고 정지 상태로 둔다(2026-12-20·12-21). 정지 동안 콘솔 URL은 쓸 수 없다. `python -m ops smoke`가 콘솔 관문을 보기 전에 `Stopped`인 게이트웨이를 다시 시작한다(약 6분, `src/ops/console_access.py`의 `ensure_gateway_running`).

| 서브넷 | 주소 | 위임 | 용도 |
|---|---|---|---|
| `snet-agents` | `192.168.0.0/24` | 예 | Foundry Agent Service 전용 |
| `snet-pe` | `192.168.1.0/24` | 아니오 | Private Endpoint |
| `snet-apps-int` | `192.168.4.0/24` | 예 | internal Container Apps 환경(콘솔·Policy·Mock·Service Bus 워커·job-wake·Job) |
| `snet-appgw` | `192.168.7.0/24` | 예 | Application Gateway WAF v2(`Microsoft.Network/applicationGateways` 위임(네트워크 격리 필수), `nsg-appgw`(GatewayManager·AzureLoadBalancer·Internet 80/443 허용; IP 제한은 WAF 사용자 지정 규칙)) |
| `snet-apim` | `192.168.6.0/27` | 아니오 | APIM 내부 모드(게이트웨이 사설 IP, 공인 IP 없음) |
| `AzureFirewallSubnet` | `192.168.8.0/26` | 아니오 | 송신 방화벽 `azfw-<env>`(Basic, 사설 IP `192.168.8.4`). NSG를 붙일 수 없는 서브넷이라 NSG 없음. `EGRESS_MODE`와 관계없이 늘 둔다 |
| `AzureFirewallManagementSubnet` | `192.168.8.64/26` | 아니오 | Basic 필수 관리 IP 구성(공용 IP 하나). NSG 없음 |

주소·프리픽스는 `infra/modules/network.bicep`의 템플릿 값이다. 서브넷은 7개이고, 방화벽 서브넷 두 개를 뺀 서브넷마다 Bicep이 소유한 NSG가 하나씩 붙어 NSG는 5개다: `snet-appgw`는 `nsg-appgw`, `snet-apim`은 `nsg-apim`(APIM 관리·LB·VNet 443과 Storage·SQL·Key Vault·Monitor 아웃바운드), 나머지 세 서브넷은 `nsg-agents`·`nsg-pe`·`nsg-apps-int`(사용자 규칙 없이 Azure 기본 규칙만: VNet·AzureLoadBalancer 인바운드 허용, 인터넷 인바운드 거부. 아웃바운드는 기본 허용이라 송신 통제는 아래 [송신 통제](#송신-통제2026-12-29)의 방화벽이 맡는다). 테넌트 정책이 NSG 없는 서브넷에 빈 NSG를 붙이지만 Bicep이 소유하지 않으면 프로비저닝마다 연결이 풀려 "NSG 없는 서브넷" 경고가 뜨므로 직접 둔다(2026-11-10). 옛 Functions VNet 통합 서브넷 `snet-functions`(`192.168.2.0/26`)와 `nsg-functions`는 2026-12-20에 Bicep과 Azure에서 뺐다([Functions 제거 뒤 정리](runbook/deploy.md#functions-제거-뒤-남은-리소스-정리)). Private Endpoint·DNS zone은 `infra/modules/pe.bicep`와 `infra/modules/dns.bicep`로 리소스별(`infra/resources.bicep` 호출부)에 붙는다. Private Endpoint는 11개다(Service Bus가 pause면 10개): Key Vault, Storage blob(계정 4개: 에이전트·데이터·동의 기관용 `stAuthority`·규칙용 `strul`), Cosmos, AI Search, Foundry 계정, Service Bus, ACR, App Configuration. 규칙 저장소 PE·DNS는 `RULES_STORE_ENABLED`와 관계없이 항상 만든다. 사설 DNS 영역은 12개다: `dns.bicep`의 11개(privatelink 10개(`privatelink.azconfig.io` 포함, blob 영역은 규칙 계정과 공유)와 APIM `azure-api.net`)와 internal 환경 기본 도메인(`infra/modules/aca-dns.bicep`). 옛 Functions 저장소 계정은 이름(`stfn*`)을 유지한 채 2026-12-20부터 Bicep 기호가 `stAuthority`(azd 환경 `AUTHORITY_STORAGE_NAME`, 그 전 `FUNC_STORAGE_NAME`)이고, 지금은 목업 동의 기관 blob `consent-authority`만 담는다.

### 송신 통제(2026-12-29)

에이전트 코드가 실행되는 두 서브넷(`snet-apps-int`의 워커·콘솔·Job, `snet-agents`의 Agent Service)의 인터넷 송신을 Azure Firewall Basic으로 보내고, 이름 붙은 FQDN 허용 목록 밖은 기록(`audit`)하거나 거부(`enforced`)한다([ADR-016](adr/ADR-016-agent-egress-firewall.md)). Hosted Agent의 RAI `egressPolicy`는 prompt agent에 적용되지 않아 네트워크 계층에서 같은 원칙을 재현했다. 데모 환경 `rg-amalend`는 `audit`로 유지해 목록 밖 송신을 기록·경보만 하고 막지 않으며, `enforced`는 운영 전 별도 요청으로 전환한다.

- **경로:** `rt-egress`(`0.0.0.0/0` → `192.168.8.4`, ACA 예약 대역 `100.64.0.0/10` → `None`)는 `EGRESS_MODE`가 `audit`·`enforced`일 때만 두 서브넷에 붙는다. VNet 주소 공간은 시스템 경로가 처리해 PE·APIM·내부 환경 호출은 방화벽을 지나지 않는다. `snet-apim`·`snet-appgw`·`snet-pe`에는 붙이지 않는다.
- **규칙:** `rcg-allow`(200)의 `platform`·`app` 컬렉션에 8규칙(`entra-identity`, `aca-platform`, `aca-monitoring`, `law-ingest`, `app-insights`, `arm`, `log-query`, `sandbox-dataplane`)이 있고, 그 밖은 `rcg-catchall`(65000)이 잡는다. catch-all의 `action`만 모드에 따라 `Allow`(audit)·`Deny`(enforced)로 바뀌어, 목록 밖 호출은 늘 `rcg-catchall` 이름이 붙은 행으로 남는다. 웹 포트는 애플리케이션 규칙(`catchall-web`)이, 나머지 포트는 네트워크 규칙(`catchall-net`)이 잡아 웹 송신도 FQDN과 함께 기록된다.
- **관측:** 방화벽 로그는 리소스별 테이블(`AZFWApplicationRule`·`AZFWNetworkRule`·`AZFWThreatIntel`)로 LAW에 간다. 경보는 `alert-egress-denied`(catch-all·Deny 행, enforced Sev2·그 밖 Sev3)와 `alert-egress-firewall-health`(Sev1)다. `python -m ops egress probe`가 `job-ops`에서 허용·차단 탐침을 돌려 방화벽 행과 대조하고, `ops egress review`가 catch-all 흐름을 서브넷·목적지별로 모은다. `ops smoke`는 `audit`·`enforced`에서 방화벽 상태와 사설 IP를 확인한다.
- **모드 전환과 롤백:** [배포 런북](runbook/deploy.md#송신-통제egress_mode). 방화벽은 앱이 도는 동안 늘 켜 둬야 한다(할당 해제 시 Entra 토큰까지 끊긴다).

## 규칙 저장소(2026-12-22)

신용 정책 규칙셋은 이제 코드 이미지에 박힌 파일만이 아니라 **Git YAML → 게시 Job → Blob WORM + App Configuration 포인터** 경로로도 공급된다([ADR-003 개정](adr/ADR-003-deterministic-policy.md#2026-12-22-개정-규칙-저장소-분리)). `RULES_STORE_ENABLED`(azd 환경, 기본 `false`)가 꺼져 있으면 기존대로 동봉 YAML(`rules_source=bundled`)을 쓴다.

| 항목 | 내용 |
|---|---|
| 불변 보관 | 저장소 계정 `strul<sfx>`의 컨테이너 `rulesets`, **컨테이너 수준 WORM**(시간 기반 보존 1,825일, 처음에는 unlocked). Blob 이름 `<version>.yaml`, 메타데이터 `sha256`·`source_image`. 덮어쓰기·삭제는 보존 기간 동안 거부된다(`allowProtectedAppendWrites: false`) |
| 포인터 | App Configuration `appcs-<sfx>`(Developer SKU). `policy:ruleset:<version>`은 `{sha256, published_at, source_image}`, `policy:current:<product_version>`은 `{rules_version, sha256}`. 앱은 포인터가 가리키는 Blob을 읽고 해시가 다르면 거부한다 |
| 읽는 쪽 | policy·콘솔·eval이 60초(`RULES_REFRESH_S`)마다 포인터를 확인한다. 통신 장애 때는 마지막 정상본을 마지막 정상 확인 뒤 15분(`RULES_MAX_STALE_S`)까지만 쓰며 `rules_stale`로 표시한다. policy는 규칙을 한 번도 못 읽었거나 15분을 넘겼거나, 해시가 맞지 않으면(이전 정상본으로 돌아가지 않음, 경보 `alert-rules-integrity`) 503 `rules_unavailable`을 돌려주고 오케스트레이터는 fail-closed로 `awaiting_officer`에 보낸다. 포인터가 없는 상품 버전은 400 `unsupported_product_version`이다. `/healthz`는 `rules_version`·`rules_source`(`bundled`\|`azure`)·`rules_stale`을 보여 준다 |
| 쓰는 쪽 | 전용 Job `job-rules`(`id-rules`)만 쓴다. 입력은 자기 이미지에 든 YAML뿐이라 임의 내용을 넣을 수 없고, `If-None-Match: *`로 올려 멱등이다. 결과는 `RULESRESULT {json}`으로 출력한다 |
| 네트워크 | Blob·App Configuration 모두 `publicNetworkAccess: disabled`, 로컬(키) 인증 끔, PE 전용. App Configuration 감사 로그는 Log Analytics로 보낸다 |
| 파생 값 | 콘솔 신호등 기준과 조기경보 하한은 결정이 기록한 `rules_version`을 따른다(`signal_rules(rules_version)`, `monitor_basis`). 평가는 현행 버전 기준으로 채점한다(버전별 `UW_EXPECTED`) |

게시는 `python -m ops rules publish <version> [--current <product_version>]`로 하며, 사전 점검이 추적 변경 없음·HEAD가 origin/main 안에 있음·`src/policy/rulesets/published.json` 해시 일치를 요구한다. 상태는 `python -m ops rules status`로 본다. 절차·잠금·철거는 [런북](runbook/deploy.md#규칙-저장소blob-worm--app-configuration), 위협은 [위협 모델](security/threat-model.md#stride), 한계는 [한계](limitations.md#규칙-저장소)에 있다. 코드는 `src/policy/store.py`, `src/opsjob/rules.py`, `src/ops/rules.py`, `infra/modules/appconfig.bicep`다.

## 규정 해설 검색(2026-12-22)

심사역 채팅이 판정에 적용된 규칙 버전의 해설(규칙의 취지·확인 방법·오탐 가능성)을 인용하게 한다. 해설은 판정을 설명할 뿐 판정에 관여하지 않는다([ADR-015](adr/ADR-015-policy-manual-search.md)).

1. **원문:** `src/policy/manuals/<version>.md`(영어, 규칙 코드마다 세 절, 본문에 코드 외 숫자 없음). `published.json`이 개정 번호 `r<N>`과 sha256을 고정한다.
2. **게시·색인:** `job-rules`가 WORM `rulesets`에 `manual-<version>-r<N>.md`를 올리고, 다시 읽어 해시를 확인한 뒤 절마다 임베딩해 인덱스 `policy-manual`에 넣는다. 색인 원본은 늘 WORM Blob이다. 명령은 `ops rules publish`(규칙에 이어)·`manual`·`index`·`status`다.
3. **검색:** 콘솔이 질문을 가명 처리한 뒤 `rules_version`과 `reason_codes`·적용된 대체 코드로 필터한 하이브리드(BM25+벡터) 검색을 하고 상위 3단락을 `manual.<code>.<section>` 근거로 생성·검토 모델에 준다. 걸린 코드가 없으면 검색하지 않는다. 정책·확인 칩은 `verify` 절을 id로 읽는다.
4. **장애:** 검색·임베딩 실패는 해설 없이 답하는 것으로 끝난다(`officer_chat manual_unavailable`). 판정·채팅을 막지 않는다. 자유 질문 검색에 쓴 단락은 App Insights 커스텀 이벤트 `manual_retrieval`로 남긴다(칩의 id 조회는 남기지 않는다).

임베딩(`text-embedding-3-small`, 1536차원)은 APIM을 거치지 않고 Foundry 계정 `/openai/v1/embeddings`를 관리 ID로 직접 부른다([ADR-010](adr/ADR-010-ai-gateway.md)의 예외). 코드는 `src/policy/manual.py`, `src/agents/manual_search.py`, `src/opsjob/manual_index.py`다.

## AI 게이트웨이

모든 운영 LLM 호출은 APIM(Developer, 내부 VNet 모드)을 지난다([ADR-010](adr/ADR-010-ai-gateway.md)). `AI_GATEWAY_ROUTING=true`(Bicep)면 에이전트마다 Foundry BYOM 연결 `gw-*`가 있고, Agent Service는 `POST /openai/deployments/<모델>/chat/completions`로 APIM을 부른다. 정책은 제품 확인(제품 없는 `master` 등 구독은 403) → 콘텐츠 안전(Prompt Shields) → 에이전트별 `llm-token-limit`(TPM, 제품 단위 카운터) → 관리 ID 인증 → 토큰 지표 순이다. 프롬프트가 1만 자를 넘으면 Prompt Shields가 거부하므로 그때는 카테고리 검사만 돌고 모델 배포의 `Microsoft.DefaultV2` 필터가 남는다. 거래 분류 Decision-1.1(`decision-1-1`)은 `AI_GATEWAY_URL`의 decision API(콘텐츠 안전 없음)로 간다. USD 심사는 규칙 `classify-v1`이 못 푼 적요만 가명 처리해 보내고, 기권·저신뢰·오류 항목만 `txn-classifier` 폴백(`gw-txn-classifier`)으로 넘긴다([ADR-005](adr/ADR-005-classification-model.md#usd-경로-복원2026-11-30)). 평가 채점자(quality-judge)와 규정 해설 임베딩은 직접 호출한다([규정 해설 검색](#규정-해설-검색2026-12-22)). 429는 `GatewayThrottled`, 403(Agent Service에는 HTTP 424 + `innerStatusCode 403`으로 전달)은 `GatewayBlocked`로 분류한다. 게이트웨이 경로는 도구 호출이 적어 라우팅된 에이전트에만 `GATEWAY_MAX_ROUNDS = 12`를 쓴다([에이전트](agents.md#공통-런타임)). 에이전트별 연결·TPM은 [에이전트](agents.md#공통-런타임)에 있다.

## 신청 1건 흐름

```mermaid
sequenceDiagram
  participant Q as journey 큐 (세션 = 신청 ID)
  participant O as wk-journey (상태 그래프)
  participant M as Mock API
  participant A as 에이전트
  participant P as Policy Engine
  participant C as Cosmos
  participant U as 심사역
  Q->>O: 신청 접수 (콘솔 새 신청 또는 고객 /apply)
  O->>M: 동의 요청·토큰 발급 (동의)
  O->>M: 데이터 수집 (agent-assemble 큐 → wk-agent-assemble, 결정적 안전망, 동의 범위 한정·재시도 3회, LLM 없음)
  O->>O: 심사 지표 산출 — 거래 분류 포함 (규칙 classify-v1 → 미분류 적요만 Decision-1.1, 기권·저신뢰는 luna 폴백), 정산 원장 대사 (pg.json 대사)
  O->>P: 정책 판정 (fail-closed, 정책 usd-v2)
  O->>A: 신용 평가 (agent-assess 큐 → wk-agent-assess, analyst ↔ reviewer, 최대 3회)
  O->>C: 단계마다 run 상태·스냅샷 ETag 조건부 저장
  O->>U: 심사역 대기 (run.wake_at SLA 타이머, job-wake가 만기 발송)
  U->>O: 승인 / 거절
  O->>C: 모니터링 등록 (거절 아니면)
```

단계 이름은 `src/opsmetrics/labels.py`의 `STEP_LABELS`를 따른다: 동의(consent) → 데이터 수집(assemble) → 거래 분류(classify) → 심사 지표 산출(underwrite) → 정책 판정(policy) → 신용 평가(assess). 거래 분류는 심사 지표 산출 활동 안의 하위 단계다(`src/orchestrator/journey/metering.py`). 에이전트 단계(`AGENT_STEPS`)는 거래 분류와 신용 평가이고, 데이터 수집은 결정적 단계다. 데이터가 불완전하면(`FLAG_DATA_INCOMPLETE`) 심사를 건너뛰고 바로 심사역 대기로 간다(`src/orchestrator/journey/graph.py`).

**정산 원장 데이터 흐름(2026-11-08, 새 지표·확인 사항 2026-11-10).** 데이터 수집이 원천 저장소(Blob)에 넣은 `pg.json`을 심사 지표 산출 활동이 선택으로 읽어(없거나 손상되면 빈 목록 + 손상이면 `pg_ledger_unavailable` 플래그) 계좌 거래와 대조한다(`src/agents/pg_ledger.py`의 `ledger_summary`, [에이전트](agents.md#정산-원장-대사)). 결과는 세 곳으로 간다. ① 정산 지표(`pg_reconciliation_ratio`·`pg_top_platform_share`)가 심사 특성에 들어가 현행 정책 `usd-v2`(R107·R108, 2026-11-08 당시는 KRW 정책 v3)가 판정한다. 값이 없으면 그 규칙은 적용하지 않는다. 나머지 지표(`pg_hhi`·`pg_take_rate_trend_pp`·`pg_offset_rate_trend_pp`·`pg_cash_conversion_days`·`pg_advance_suspected_count`·`pg_advance_share`, 선정산 추정 포함)는 정책에는 쓰이지 않고 심사 신호(signals)로만 남는다. ② 상세(플랫폼별 비중·월별 공제율·미매칭 정산 최근 10건과 짝지어진 선정산 추정)가 신청 문서의 `underwriting.pg_ledger`에 저장되어 신용 평가 단계의 분석가 도구 `get_settlement_summary`와 `M:pg_*` 근거 ID가 된다. `get_settlement_summary`가 LLM에 돌려주는 값은 기간·건수·지표 ID·플랫폼 비중·월별 공제율·미입금 건수뿐인 집계이며, 미입금 개별 금액과 선정산 짝의 날짜·금액은 넘기지 않는다(심사역 채팅 스냅샷도 같다). 분석가는 이 정산 근거(`M:pg_*` 또는 `P:R107`·`P:R108`)를 들어 심사역이 확인할 사항(`officer_checks`, 최대 3개)을 낼 수 있고, 검토자의 `check_verdicts` 판정을 거쳐 `CreditAssessment.officer_checks`에 담긴다. ③ 같은 집계 값과 확인 사항을 콘솔 상세 현금흐름 탭의 "정산 대사" 카드가 읽는다(카드 안에 "에이전트 확인 사항" 패널이 함께 있다 — 별도 탭·패널이 아니다). 정책·에이전트·콘솔 모두 정산 값을 다시 계산하지 않는다.

## 상태 그래프

신청 여정과 동의 수명주기는 Cosmos 문서에 저장되는 명시적 상태 기계다(2026-12-19, [ADR-014](adr/ADR-014-servicebus-aca-runtime.md)). 신청은 `applications.run.phase`, 동의는 `consents.lifecycle.state`가 현재 상태이고, 전이는 입출력 없는 순수 함수(`transition`과 처리기 표 `TRANSITIONS`, `src/orchestrator/journey/graph.py`; `consent_transition`, `src/orchestrator/journey/consent_graph.py`)가 정한다. 드라이버(`src/orchestrator/journey/driver.py`)가 문서를 ETag 조건부로 저장한 뒤 명령을 보내므로, 메시지가 다시 와도 `run.token`(`<단계>:<시도>`)·세대가 맞지 않는 이벤트는 문서를 바꾸지 않는다. 그래프를 코드 상수와 이 그림으로 함께 드러내는 것이 루브릭 A7(의도적인 상태 그래프)의 근거다.

```mermaid
stateDiagram-v2
  [*] --> consent: 시작 메시지(journey 큐)
  consent --> assemble: 동의·토큰 발급
  consent --> done: 실패(동의 없음)
  assemble --> underwrite: 수집 완료
  assemble --> officer: 데이터 불완전
  assemble --> end_purpose: 실패
  underwrite --> policy: 지표 산출
  underwrite --> end_purpose: 실패
  policy --> assess: 정책 판정
  policy --> officer: 정책 장애(fail-closed)
  assess --> assess: 재시도(내용 2회, 일시 장애 3회·60/120초)
  assess --> officer: 검토 통과 평가
  assess --> end_purpose: 평가 없음(failed)
  officer --> officer: SLA 만기 시 상향(escalated)
  officer --> monitoring: 승인
  officer --> end_purpose: 거절, 미결 종료
  officer --> done: 동의 철회(withdrawn)
  monitoring --> done: 사후 모니터링 등록
  end_purpose --> done: 동의 목적 종료 명령
  done --> [*]
```

| 이벤트 | 보내는 쪽 | 받는 상태 |
|---|---|---|
| 시작(`start`) | 콘솔 새 신청·고객 `/apply`, 전환 재시작 | 문서 없음 → `consent` |
| 단계 완료·실패(`step_done`·`step_failed`) | 인라인 단계는 `wk-journey`, `assemble_data`·`assess_credit`은 `wk-agent-assemble`·`wk-agent-assess` | 현재 단계(토큰이 맞을 때만) |
| 타이머(`timer`) | job-wake(`run.wake_at` 만기: 평가 재시도 대기, SLA 상향, 미결 종료) | `assess`·`officer` |
| 심사역 결정(`officer_decision`) | 콘솔 | `officer`(그 전에 오면 기록만) |
| 동의 철회(`withdrawn`) | `wk-consent` | `officer`(그 전에 오면 `run.pending_withdrawal`에 보관했다가 대기에 들어갈 때 적용) |

에이전트 단계 워커(`wk-agent-assemble`·`wk-agent-assess`)는 결과를 먼저 `run.result`(같은 `run.token`)에 남기고 그 결과를 `journey` 큐로 보낸다(MessageId `<token>:done`). 실행 중 표시가 30분(`STALE_RUNNING`)을 넘겨 job-wake가 다시 보낸 메시지를 다른 복제본이 받아 먼저 결과를 남겼다면, 늦게 끝난 원래 워커는 그 결과를 덮어쓰지 않고 이미 기록된 결과를 다시 보낸다(`src/orchestrator/journey/agent_steps.py`의 `_record`, 2026-12-20). 그래서 한 시도의 결과는 하나만 남는다.

```mermaid
stateDiagram-v2
  [*] --> waiting: 동의 발급
  waiting --> waiting: 갱신 시각(만료 7일 전) 안내 한 번, 목적 종료 명령은 삭제 시각을 30일 뒤로
  waiting --> deleting: 만료·삭제 시각 도래, 철회·expire_now 명령
  deleting --> deleting: 처리자가 30분 안에 못 끝내면 같은 사유로 다시 삭제
  deleting --> deleted: 원천 삭제·삭제 증명
  deleting --> deletion_failed: 삭제 실패
  deletion_failed --> deleting: 새 명령(retried)
  deleted --> deleting: 미완료 항목이 남았을 때 새 명령
  deleted --> [*]
```

동의 명령(철회·목적 종료·데모 `expire_now`·`remind_now`)은 `consent_commands` inbox를 거쳐 `consent` 큐(세션 = 동의 ID)로 `wk-consent`가 처리하고, 버스가 꺼져 있거나 2분 넘게 처리되지 않은 명령과 동의 타이머(`lifecycle.wake_at`)는 job-wake가 직접 처리한다. 철회로 삭제가 걸리면 신청 여정에 철회 알림(`<app>:withdrawn:<consent_id>`)을 보낸다.

## 사후 흐름

```mermaid
flowchart LR
  replay["monitoring-replay 큐<br/>(시간 압축 재생)"]
  ew["early-warning-investigator (L4)"]
  alert["alert.raised<br/>(심사역 검토, 구독 없음)"]
  stage["높음 경보 단계 안내<br/>(결정적 정책 · 사전 승인 템플릿)"]
  borrower["차주<br/>(고객 콘솔 상환 플랜·받은 안내)"]
  ledger["상환 원장<br/>(안내 D-3 · 1단계 뒤 D-5 · 납부/미납 대조)"]
  repay["repayment.updated"]
  col["collections-agent (L3, 단계 자율)"]
  officer["심사역 콘솔<br/>(승인 · 수정 · 반려)"]
  decisions["restructure-decisions 큐<br/>(kind별 결정)"]
  rs["재조정 상담 요청<br/>(심사역 결정)"]
  replay --> ew
  ew -->|raise_alert| alert
  ew -->|높음 경보| stage
  stage -->|1단계 부족 안내 · 2단계 셀프 상환 플랜| borrower
  borrower -->|플랜 선택| decisions
  replay --> ledger
  ledger -->|상환 안내| borrower
  ledger -->|미납| repay
  repay --> col
  alert -.->|최근 경보 요약| col
  col -->|저위험 첫 연체: 자동 발송| borrower
  col -->|그 밖: propose| officer
  officer --> decisions
  decisions -->|승인 문구 발송| borrower
  decisions -->|재조정 상담 포함 승인| rs
  decisions -->|플랜 변경 승인| ledger

  subgraph consent["동의 수명주기 (consents.lifecycle 상태 기계, wk-consent·job-wake)"]
    renew["갱신 안내"] --> expire["만료"] --> delete["원천 삭제"] --> proof["삭제 증명"]
    purpose["목적 종료<br/>(거절·미결·실패·상환 완료)"] -->|30일 유예| delete
  end
  grv["grievances 큐"] --> reply["템플릿 회신<br/>(write_grievance_reply, 모델 없음)"]
```

조기경보는 `flow.updated` 토픽(`wk-monitoring`, 구독 `early-warning`)으로 재생되어 통계 탐지기 트리거 시 조사 에이전트가 돈다. 경보는 심사역 검토용이다. `alert.raised`는 발행하지만 현재 구독자가 없다. 경보가 높음이면 오케스트레이터가 LLM 없이 결정적 정책으로 단계 안내를 사전 승인 템플릿으로 보낸다(`src/agents/escalation.py`, 2026-11-11): 재생에서 처음 높음이면 1단계(잔고 부족 예상 알림, 이후 회차 5일 전 추가 안내), 직전 경보도 높음이면 2단계(상환일 이동·분할납부 안내와 셀프 상환 플랜 링크, 고객 응답 대기). 단계마다 재생당 한 번이고 공정 연락 규칙은 시뮬레이션 날짜 10:00 KST 기준으로 검사한다. 고객이 고객 콘솔 `상환 플랜` 메뉴에서 이동·분할을 고르면 플랜 변경 요청이 되고, 심사역이 승인해야 상환 원장 일정이 바뀐다. 같은 주차 처리에서 상환 원장이 상환일 3일 전 안내(LLM 없음)를 보내고, 확인된 동일 대출 출금을 출금일에 이미 도래한 오래된 회차부터 충당한 뒤 잔액이 남은 회차별로 추심 건(`rc-`)을 만들어 `repayment.updated`로 Collections를 부른다(추심 에이전트는 최근 경보 요약을 참고만 한다). Collections 에이전트는 `propose`로 초안을 남기고, 오케스트레이터가 제안서(제안 조치와 이유·판단 근거·정책 확인 결과·고객에게 보낼 문구)를 조립한 뒤 LLM 없이 자율 수준을 판정한다(`autonomy_for`, 2026-12-02 단계 자율, [ADR-013](adr/ADR-013-agent-autonomy-mapping.md)). 첫 연체이고 상환 곤란 신호가 없으며 사전 승인 문구이고 모든 검사와 발송 시점 재검사를 통과하면 승인 없이 보낸다(`by="agent"`, 재생을 멈추지 않음). 그 밖에는 사유 코드를 남기고 심사역 승인으로 간다. 심사역이 콘솔에서 승인·수정·반려하면 `restructure-decisions` 큐(`kind`로 결정 종류를 가른다)를 거쳐 오케스트레이터가 승인·수정된 문구만 실제 시각 기준 공정 연락 검사 뒤 발송(또는 보류)하고, 에이전트가 권고한 재조정 상담을 심사역이 포함하기로 체크했을 때만 재조정 상담 요청(`rs-<추심 건>`)을 만든다(기본은 문구만 발송). 재조정은 다시 심사역이 결정한다. 주차는 한 주씩 발행되고(앞 주차와 추심 제안이 끝난 뒤 다음 주차), 대기 항목(추심 승인·고객 응답·플랜 변경 승인·재조정 결정, `src/orchestrator/journey/holds.py`)이 있으면 재생이 멈췄다가 모두 끝난 뒤 재개·종료를 고른다(`_after_week`, `src/orchestrator/journey/monitoring.py`). 승인으로 간 추심 제안이 있는 미납 주차는 멈추고, 자동 발송된 주차는 멈추지 않는다. 매주 `agents.forecast`가 최근 28일 일반 입출금의 영업일 평균, 플랫폼별 지급 예정액, 이번 대출 상환 회차, 대표자 인출(잔여 자금만 쓸어 간다고 봄)로 다음 28일 잔고를 전망하고(`project_usd`), $0 아래로 내려가면 `projected_shortfall` 트리거를 건다. 경보 근거는 `F:<주차>:projected_min_balance`처럼 전망 지표를 인용할 수 있다. 사후 재생은 새 동의를 만들지 않고 심사 동의로 재발급한 좁은 범위 토큰을 쓰므로 사후 원천도 심사 동의 컨테이너에 저장되고 같은 수명주기로 지워진다(2026-12-03). 동의마다 동의 문서의 `lifecycle` 상태 기계([상태 그래프](#상태-그래프))가 만료(동의 기간 365일)까지 기다렸다가 원천 데이터(Blob)·목업 레지스트리·Foundry 대화를 지우고 `deletion_proofs`에 삭제 증명을 남긴다(`src/orchestrator/journey/consent_graph.py`, 2026-12-19 전에는 Durable `consent_lifecycle` 오케스트레이션). 만기는 `lifecycle.wake_at`에 두고 job-wake가 버스와 무관하게 처리한다. 신청이 거절·결정 없이 종료·실패로 끝나거나 사후 재생이 모든 회차 납부로 끝나면(상환 완료, 대출에 `repaid_at`을 남기고 새 재생을 막음) 동의 명령 inbox(`consent_commands`)에 `purpose_end`를 남기고 `consent` 큐로도 보내며, 수명주기는 만료를 30일 뒤로 당겨 같은 경로로 지운다(삭제 사유 `purpose_ended`, 2026-12-02). 이의제기는 `grievances` 큐로 접수되고, 심사역이 결정하면 기록된 결과로 템플릿 회신을 만든다(모델 호출 없음, `src/orchestrator/journey/grievance.py`).

## 구성요소 계약

모든 계약은 `src/shared/contracts.py`(원천 계약은 `src/shared/usd_source.py`)에 있고, `Contract` 기반(frozen, `extra="forbid"`)에 `schema_version="1"`을 붙인다. 금액은 USD cents 정수이고, KRW 계약은 2026-11-29 코드에서 제거했다([ADR-012](adr/ADR-012-usd-only-english-i18n.md)).

| 계약 | 용도 |
|---|---|
| `ConsentGrant` v1 | 동의 토큰(범위·만료) |
| `UsdProfile` v1 | 사업자 프로필(업종·지역·업력, `src/shared/usd_source.py`) |
| `UsdTransaction` v1 | 거래(유형 코드·적요·금액 cents) |
| `UsdTaxFiling` v1 | 세무 신고 |
| `UsdSettlement` v1 | 카드·PG 정산(`deduction_cents` 광고비·물류비 상계, `held_cents` 정산 보류, `released_cents` 보류 해제, 모두 기본값 0, `net = gross − fee − deduction − held + released`) |
| `UsdOrderDay` v1 | 플랫폼·일자별 주문 총액과 반품액(`returns ≤ gross`, 사후 원장) |
| `UsdPgFlow` v1 | 사후 PG 원장 묶음(`settlements`·`orders`, Mock `/pg/flow`) |
| `UsdMarketFlow` v1 | USD 사후 마켓 주간 스냅샷 묶음(`weeks`: 플랫폼·주별 `UsdMarketWeek`, Mock `/marketplace/flow`). 없어도 재생은 계속된다 |
| `CashFlowFeatures` v1 | 심사 지표(DSCR·버퍼·변동성 등) |
| `PolicyDecision` v1 | 정책 판정(자격·한도·금리·`rules_version`·reason code) |
| `CreditAssessment` v1 | 평가(추천·근거 `Claim`·`ProposedStructure`·`Counterfactual`) |
| `EarlyWarningAlert` v1 | 경보(심각도·`AlertSignal`·권고 조치·원인 `primary_cause`/`secondary_causes`(`AlertCause`, 부원인 최대 2개, 옛 경보는 없음)) |

`ReasonCode`, `Claim`, `ProposedStructure`, `Counterfactual`, `ReviewOutcome`, `AlertSignal`은 위 계약의 하위 모델이다.

## 관측·경보

워커·콘솔·Policy·Mock API는 App Insights(작업 영역 기반, Log Analytics)로 보내고, Foundry 프로젝트 트레이스도 같은 App Insights에 연결된다(`infra/modules/ops-insights.bicep`의 `AppInsights` 연결). Service Bus 워커는 받은 메시지의 `traceparent`(없으면 `Diagnostic-Id`)를 부모로 하는 CONSUMER 스팬 `ServiceBus.process <엔터티>`를 열고 그 안에서 처리하므로, 처리기의 호출과 후속 발행이 보낸 쪽 추적에 붙는다(`src/runtime/worker.py`, 2026-12-20). 텔레메트리가 실패해도 처리는 막지 않는다. 배포 뒤 1시간 동안 `ServiceBus.process` 33개가 모두 부모를 가졌고 그중 26개는 다른 워커의 송신 스팬과 이어졌으며, 한 추적이 워커 4종·mockapi·policy·APIM·Foundry까지 8개 역할에 걸쳤다(나머지 7개는 송신 스팬이 수집되지 않는 경로로 추정, [배포 기록](runbook/deploy-history.md#2026-12-20-워커-역할별-관리-id엔터티-범위-service-bus-rbac-배포pr-141142-7f7df3d)). job-wake가 나중에 다시 깨우거나 남은 outbox를 다시 보내는 경로는 새 추적으로 시작하므로, 신청 한 건 전체는 여전히 `application_id` KQL 조인으로 본다([한계](limitations.md#운영관측)). 운영 워크북(`infra/modules/ops-workbook.json`)이 같은 데이터를 보여 주고, 콘솔 시스템 상태 화면도 경보 조건과 최근 예외를 보여 준다([운영](runbook/operate.md#시스템-상태-화면)).

경보는 모두 Sev2다. `alertEmail` 파라미터가 있을 때만 Action Group `ag-ops`(이메일)로 보내고, 없으면 발생 기록만 남는다. Azure SRE Agent(선택)의 일일 점검은 이 중 일일 상한·워커 403을 뺀 여섯 경보를 조회한다(`infra/sre-agent/automations.json`).

| 경보 | 조건 | 창·주기 | 정의 |
|---|---|---|---|
| `alert-agent-step-failure` | 에이전트 단계(assemble·classify·assess) 실패·안전망 비율 > 1%, 표본 ≥ 10 | 1시간·15분 | `src/shared/ops_alerts.json` → `infra/modules/ops-insights.bicep` |
| `alert-policy-circuit-open` | Policy 서킷 open 이벤트 | 15분·5분 | 같음 |
| `alert-rules-integrity` | 규칙 무결성 실패(본문·포인터 해시 불일치) 이벤트 `rules_integrity_failed` | 15분·5분 | 같음 |
| `alert-gateway-throttle` | AI 게이트웨이(APIM) 429 비율 > 5%, 표본 ≥ 20 | 1시간·15분 | 같음 |
| `alert-runtime-exceptions` | 워커(`wk-*`)·job-wake 예외 ≥ 3건 | 1시간·15분 | 같음 |
| `alert-law-daily-cap` | Log Analytics 일일 상한 도달(`_LogOperation`) | 15분·15분 | `infra/modules/ops-insights.bicep` |
| `alert-worker-data-403` | 워커 관리 ID 6개의 Cosmos·Key Vault·Blob 쓰기/삭제·Foundry 403 > 0(`agent-assess` Blob 삭제 403 제외). 권한 매트릭스 누락 신호 | 15분·15분 | `infra/modules/ops-insights.bicep` |
| `alert-sb-deadletter` | Service Bus DLQ 메시지 > 0(네임스페이스 최대값, 자동 해제) | 5분·1분 | `infra/modules/servicebus.bicep`(pause 때 네임스페이스와 함께 지워짐) |

`alert-runtime-exceptions`는 SDK가 재시도로 회복한 일시 장애에도 울린다. 2026-12-21 12:13 KST에 job-wake 시작 시 Cosmos 계정 조회 연결 시간 초과(3초) 3회가 재시도마다 예외로 기록돼 발생했지만, 재시도로 회복된 뒤 호출은 정상이었다.

## 장애 도메인

| 장애 도메인 | 영향 | 격리·대응(as-built) | 실측 증거 |
|---|---|---|---|
| Foundry 에이전트·모델 | 심사 단계 지연·실패 | 평가가 없으면 오케스트레이터가 다시 시도한다. 검토 미통과 같은 내용 실패는 대기 없이 2회까지(`ASSESS_ATTEMPTS=2`), 분석가·검토자 호출 장애 같은 일시 장애는 예약 메시지(안전망 `run.wake_at` 타이머)로 60초·120초를 기다려 3회까지 시도한다(`ASSESS_MAX_ATTEMPTS=3`). 콘텐츠 차단·요청 4xx·도구 라운드 한도·스키마 불일치처럼 기다려도 풀리지 않는 호출 오류는 `permanent`로 표시해 대기 없이 2회로 끝낸다. 호출 단위에서도 연결 오류와 429를 백오프로 3회까지 다시 보낸다(2026-12-09, [설계](superpowers/specs/2026-12-09-assess-transient-retry-design.md)). 그래도 없으면 `assessment_unavailable` 플래그와 함께 `failed`(오류 단계 `assess_credit`)로 끝낸다. 심사역은 에이전트 평가를 근거로 결정하므로 평가 없는 건을 심사역 대기로 넘기지 않는다(2026-11-07 변경, 이전에는 플래그만 남기고 넘겼다). 데이터 부족·정책 장애는 평가를 만들 근거가 없어 기존대로 심사역에게 간다(fail-closed) | Service Bus·ACA 전환 뒤 `ops/reports/load-20261219022222/report.md` 100%(96/96, R21 적용 뒤, 다만 assess 최대 동시 6이라 상한 8은 미검증)·첫 회차 `ops/reports/load-20261219003724/report.md` 95.0%(96/101, assess 동시 14건이 `gw-analyst` 429 447건을 내 `analyst_unavailable` 2건). Durable 마지막 USD 균형 48건 `ops/reports/load-20261209004615/report.md`(재시도 배포 뒤): 에이전트 단계 98.97%(96/97), 실패 1건은 검토 반려 뒤 재시도에서 통과. 직전 `ops/reports/load-20261208180755/report.md` 100%(96/96). 그 사이 과부하 회차 `ops/reports/load-20261208173750`은 59.8%(Foundry 424·연결 시간 초과·APIM 토큰 한도)로 일시 장애 재시도를 넣은 계기다. 재시도는 신청이 `failed`로 끝나지 않게 하는 도달 개선이다. 에이전트 단계 성공률은 시도마다 기록하므로 재시도로 오르지 않는다. 이력: USD 균형 48건 `ops/reports/load-20261130104720/report.md`: 신용 평가 failed 11번(전부 검토 미통과, 7건 재시도 회복, 2건은 두 번 모두 실패해 `failed`·`assessment_unavailable`로 fail-closed), 에이전트 단계 89.5%(94/105). USD 전환 전 균형 48건은 100%(144/144) `ops/reports/load-20261128132033/report.md`. 이력: 에이전트 단계 성공률 100.0%(ok 72/72) `ops/reports/load-20261102110233/report.md` |
| Mock API | 데이터 수집 실패 | 동의 범위 안 재시도 + 안전망 수집. 불완전이면 "데이터 불완전"으로 심사역에게 넘김. 원천 오류(`SourceError`)에는 응답 본문을 담지 않고 `HTTP <status>`만 남긴다(`src/orchestrator/journey/adapters.py`의 `HttpMockApi`, 2026-12-20) | source-flaky 회복: mockapi 호출 일부 실패에도 전 신청 `awaiting_officer` 복귀(`ops/reports/fault-20261102111447/`) — `ops/reports/load-20261102110233/report.md` 4장 |
| Policy Engine | 판정 불가 | fail-closed: 판정 없이 진행 안 함. `policy_unavailable`+`assessment_unavailable` 플래그, 심사역 판단으로 넘김. 호출에 프로세스 단위 서킷(`src/orchestrator/journey/circuit.py`) | policy-down: 3건 모두 `policy:failed`로 멈추고 `awaiting_officer`(`ops/reports/fault-20261102111750/`) — `ops/reports/load-20261102110233/report.md` 4장 |
| Container Apps 환경 | 영역 장애 시 콘솔·Policy Engine·Mock API·Service Bus 워커·job(job-wake·평가·운영·규칙 게시·스모크)이 함께 멈춘다 | 모든 앱과 job이 내부 환경 하나에 있고 영역 중복이 꺼져 있다(`infra/modules/aca-env.bicep`의 `zoneRedundant: false`). 영역 중복은 환경을 새로 만들어야 켤 수 있어 운영 전환 과제다. 그전까지 대응은 같은 리전 재배포다 | 없음(영역 장애를 재현하지 않았다) |
| Cosmos DB | 리전·영역 장애 시 심사 전체 중단(신청·실행 상태·outbox와 Foundry 에이전트 스레드가 모두 이 계정에 있다) | 단일 리전, 영역 중복 꺼짐(`infra/modules/cosmos.bicep`의 `isZoneRedundant: false`). 진실의 원천이 한 계정이고, Foundry 프로젝트도 같은 계정을 스레드 저장소로 쓴다(`infra/modules/foundry/caphost.bicep`의 `threadStorageConnections`). 다중 리전 쓰기·영역 중복은 운영 전환 과제다 | 없음(리전·영역 장애를 재현하지 않았다) |
| Service Bus | 모든 비동기 처리 지연(신청 여정·에이전트 단계·사후 재생) | 진실의 원천은 Cosmos. 세션 큐(`journey`·`consent`)·중복 감지 1시간(MessageId 규칙으로 멱등)·최대 전달 10회·만료 dead-letter(`alert-sb-deadletter`). 보내지 못한 메시지는 outbox에 남아 job-wake가 재전송, 낡은 실행 표시(30분)도 재전송. 다음 주차 메시지나 열린 추심 건의 `repayment.updated`가 유실돼 15분 넘게 멈춘 사후 재생은 job-wake가 `monitoring-replay` 큐로 복구 명령을 보내고 `wk-monitoring`이 그 메시지를 원래 MessageId로 다시 발행(같은 주차 3회까지, 넘으면 `replay_week_lost`로 실패 기록, 2026-12-28 라이브 확인). pause 중에는 처리가 멈추고 동의 명령·타이머만 job-wake가 처리 | 세션·중복 감지·`deadLetteringOnMessageExpiration` 설정 `infra/modules/servicebus.bicep` |
| AI 게이트웨이(APIM) | 모든 LLM 호출 실패·지연 | 429는 `GatewayThrottled`, 403은 `GatewayBlocked`로 구분해 사용량 `gateway`(`rate_limited`·`content_blocked`) 태그로 남긴다. 단계 결과는 단계 규칙을 따른다: 신용 평가는 평가가 비면 `failed`(부하 실측에서 `gw-analyst` 429로 1건), 안전망·폴백이 있는 단계는 폴백으로 이어진다. 콘솔 배지는 콘텐츠 차단(403)만 표시한다. 장애 시 `AI_GATEWAY_ROUTING=false`로 직접 호출 복귀 | 프로브 재현 `eval/reports/<실행>/probe.json`(Task 11): 콘텐츠 차단 `job-eval-aw9qy70`, 토큰 한도 `job-eval-5zu5jnw` |

**한계:** 서킷 브레이커는 프로세스(워커 복제본, 전환 전에는 Flex 인스턴스) 단위다(`src/orchestrator/journey/circuit.py`). 워커가 여러 복제본으로 확장되면 서킷 상태가 복제본별로 따로 쌓여 전역 open이 보장되지 않는다. 분산 서킷은 운영 전환 과제다([ADR-001](adr/ADR-001-orchestration.md) 재검토 조건, [ADR-014](adr/ADR-014-servicebus-aca-runtime.md)).

## 확장 경로

| 축 | 현재 | 확장 |
|---|---|---|
| 처리량 | Service Bus 워커 KEDA 확장(최대 복제본 `wk-journey`·`wk-agent-assemble` 10, `wk-agent-assess` 4(R21, 동시 8), `wk-consent` 3, `wk-monitoring` 5). 2026-12-19 전에는 Functions Flex `maximumInstanceCount: 40` | 먼저 모델·게이트웨이 TPM 쿼터(`gw-analyst` 250k TPM)를 올리고, 그다음 복제본 상한·동시성을 올린다. 첫 전환 회차에서 assess 동시 14건이 복제본이 아니라 `gw-analyst` 토큰 한도에서 429 447건을 냈고(`ops/reports/load-20261219003724/report.md`), 그래서 R21로 `wk-agent-assess` 상한을 4(동시 8)로 묶었다. 쿼터를 그대로 두고 복제본만 늘리면 429가 다시 는다 |
| 데이터 | Cosmos DB 서버리스(`infra/modules/cosmos.bicep`의 `EnableServerless`) | 프로비저닝 처리량(컨테이너별 RU·자동 확장)으로 전환 |
| 모델 | Global Standard, 배포 `gpt-5.4`/`gpt-5.6-luna`(소형 에이전트, 2026-11-08 `gpt-5.4-mini`에서 변경)/`gpt-5.6-sol`(분석가·평가)/`gpt-6.1-sol`(보유만)/`decision-1-1`(2026-11-28 `decision-1`에서 변경). 실 계정에는 Bicep 밖 배포 `gpt-5.4-mini`·`decision-1`이 증분 배포로 남아 총 8개다(호출 없음, 되돌리기용 보유, 2026-11-30 확인) | TPM 쿼터 상향 |
| 분류 비용 | USD 심사는 규칙(classify-v1)으로 먼저 거르고 미분류 적요만 Decision-1.1에, 기권·저신뢰·오류만 luna 폴백에 보낸다(2026-11-30 복원, [ADR-005](adr/ADR-005-classification-model.md#usd-경로-복원2026-11-30)). 평가 `job-eval-xv9ktac`에서 신청 10건 $0.002438(신청당 약 $0.00024), 데모 셀러는 신청당 Decision 약 1회다(규칙만 쓴 기준선 `job-eval-g4nnrya`는 $0) | 아래는 KRW 기준(이력): 규칙 커버리지 80.0%(최신 평가(`job-eval-yprpqzo`, 거래 6,718건)는 76.3%)·캐시 적중 25.0%. `decision-1+mini` 구성은 범용 LLM 폴백 비율 25.0%(mini 단독 100.0%)로 범용 LLM 호출을 줄인다. `decision-1+mini` 구성의 분류 호출은 신청당 8.375회(Decision-1 7.5회 + mini 폴백)지만 Decision-1 단가 미확인이라 총비용 효과는 미검증(`eval/reports/job-eval-9imbutm/report.md` 2장) |
| 지연·단가 | Global Standard | PTU 전환(예측 가능 지연·단가, [ADR-002](adr/ADR-002-model-deployment.md)) |
| 가용성 | 단일 리전(Korea Central) | 다중 리전 DR(문서만) |

## 비용 구조

건당 총비용은 건당 AI 비용 + 건당 AI 부대비용 + (월 고정비 ÷ 월 물량)이다([비용 모델](cost-model.md#계산식)). 2026-12-20부터 모델 호출에 비례하는 Content Safety 텍스트 레코드와 Defender for AI 토큰을 고정비에서 빼고 "AI 부대비용"으로 신청당 금액에 넣는다(`src/ops/costs.py`). 같은 창(Cost Management 2026-12-11\~12-17) 재계산으로 부대비용 비율 1.5733(신청당 $0.3823)을 얻었다. 옛 정의(Foundry Models만 제외) 값은 월 $1,253.15·건당 $1.50이다(이력). 같은 창 월 고정비 $1,206.97은 2026-12-19 런타임 전환 전 값이다. 전환 뒤 첫 완전한 7일 창(2026-12-20\~12-26)의 월 고정비는 App Gateway를 뺀 대표값 $1,072.48(포함 $1,138.94)이고, 월 1,000건 기준 건당 $1.70이다([배포 기록](runbook/deploy-history.md#2026-12-28-r21-혼합-부하와-7일-고정비-재측정)). 고정비의 큰 항목인 Service Bus Premium은 평상시 pause로, Application Gateway는 데모 사이 정지로 줄인다([네트워크](#네트워크)).

## 운영 아키텍처

이 절은 데모와 운영의 차이로 남은 운영 전환 과제다.

| 항목 | 데모 | 운영 전환 시 |
|---|---|---|
| 외부 진입 | Application Gateway WAF v2(Prevention, DRS 2.2·Bot Manager·HTTP DDoS, 운영자 IP만), 자체 서명 인증서([ADR-011](adr/ADR-011-appgw-waf-entry.md)). 데모: Easy Auth 꺼짐([ADR-007](adr/ADR-007-demo-auth-mode.md)) | 공인 CA 인증서·사용자 도메인, 운영자 IP 규칙 대신 Entra 단일 진입 |
| 심사역 인증 | Easy Auth implicit id_token, `consoleAuthEnabled=false` 시 데모 역할 + 데모 로그인 화면(`/login`, 공유 비밀번호 `CONSOLE_DEMO_PASSWORD` 관문일 뿐 사용자 식별 없음·심사역 ID 고정. 클라이언트별 10분 10회 실패 제한(프로세스 메모리, 2026-12-07. 이전에는 시도 횟수 제한 없음), 로그인 CSRF·로그아웃 POST(2026-12-20)) | Entra 로그인 복원(비밀 또는 FIC 기반 인증 코드 흐름, [ADR-007](adr/ADR-007-demo-auth-mode.md)) |
| 서킷 브레이커 | 프로세스(워커 복제본) 단위 | 분산 서킷(공유 상태) |
| 가용성 | 단일 리전 | 다중 리전 DR |
| 모델 배포 | Global Standard | Data Zone / PTU([ADR-002](adr/ADR-002-model-deployment.md)) |
| 입력 방어 | AI 게이트웨이(APIM)의 Prompt Shields·유해 카테고리 검사([ADR-010](adr/ADR-010-ai-gateway.md)). 프롬프트 1만 자 초과는 카테고리 검사 + 모델 필터 `Microsoft.DefaultV2`만, Decision-1.1 decision API에는 미적용(입력은 가명 처리한 거래 적요뿐) | 프롬프트 길이 제한에 걸리지 않는 입력 방어 보강, Standard v2 이상에서 게이트웨이 SLA 확보 |

모든 아키텍처 결정은 [ADR 색인](adr/README.md)에 정리되어 있다. 위 표의 결정은 [ADR-001](adr/ADR-001-orchestration.md)·[ADR-002](adr/ADR-002-model-deployment.md)·[ADR-007](adr/ADR-007-demo-auth-mode.md)·[ADR-010](adr/ADR-010-ai-gateway.md)·[ADR-011](adr/ADR-011-appgw-waf-entry.md)과 연결된다. 이 과제들의 운영 전환 체크리스트는 [한계와 운영 전환](limitations.md)에 있다.
