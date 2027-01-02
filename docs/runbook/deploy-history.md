# 단계별 구현·배포 기록(P2\~P6b 원문)

> README에 단계별로 쌓였던 설명·배포 순서·실제 배포 기록·문제 대응·알려진 제약을 **원문 그대로** 옮긴 기록본입니다.
> 당시 기준의 명령·수치·용어이며 고치지 않습니다. 현재 기준 작업 안내는 [setup](setup.md)·[deploy](deploy.md)·[operate](operate.md)·[troubleshooting](troubleshooting.md)을 봅니다.

영어·USD 전환 배포는 [2026-11-30 기록](#2026-11-30-usd-단일-상품영어-원문-i18n-배포와-krw-삭제-후-평가)부터 이어집니다. 전환 리허설 설계와 신청 게이트(`USD_ORIGINATION_ENABLED`) 상태는 [USD 전환 절차](usd-cutover.md)에 있습니다.

## Azure 인프라(P2)

Korea Central에 전체 비공개 데모 환경을 Bicep + azd로 배포합니다. 설계 근거는
`docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md` §2.2, §6.2를 참고하세요.
실측값은 첫 실제 배포(MCAPS 테넌트 구독) 기준입니다.

### 준비

- Azure CLI 2.91+, Azure Developer CLI 1.37+, PowerShell 7, Python 3.12 가상환경(`.venv`)
- `az login` 후 `azd config set auth.useAzCliAuth true`
- `az extension add -n containerapp`
- `az provider register -n Microsoft.App --wait`, `az provider register -n Microsoft.CognitiveServices --wait`
- 오프라인 IaC 테스트: `Install-Module PSRule.Rules.Azure -Scope CurrentUser` 후
  `$env:RUN_INFRA_TESTS = '1'; .\.venv\Scripts\python -m pytest tests/infra -q`

### 최초 배포

```powershell
azd env new amalend --location koreacentral --subscription <구독 ID>   # 운영 도구는 이 구독(AZURE_SUBSCRIPTION_ID)으로만 az를 호출
azd env set AZURE_PRINCIPAL_ID (az ad signed-in-user show --query id -o tsv)
azd env set OPERATOR_IP closed
azd provision --preview
azd provision --no-prompt          # 실측: 성공 실행 7.6분(최초 실패 2회 포함 누적 약 28분)
azd env set DEPLOY_CAPHOST false   # 이후 재프로비저닝에서 capability host 재생성 방지
python -m ops smoke                # VNet 안에서 Private Endpoint 경로 검증(실측 약 1.2분, 21개 점검)
```

이후 재프로비저닝(capability host 제외)은 약 3.5분, smoke Job 스크립트(`src/ops/smoke_checks.py`)는
Bicep `loadTextContent`로 Job에 들어가므로 수정 후에는 `azd provision`이 필요합니다.

문제 대응:

- Decision-1 배포(`decision-1`, 모델 `Microsoft-Decision-1`)가 SKU/지역 오류로 실패하면 `azd env set DECISION_MODEL_SKU DataZoneStandard` 후 다시 프로비저닝합니다(ADR-002 전환 조건). 배포 이름에는 예약어 `Microsoft`를 쓸 수 없어 모델 이름과 다르게 둡니다.
- 재시도 전에 capability host가 이미 만들어졌는지 확인합니다. `Succeeded`면 `azd env set DEPLOY_CAPHOST false`:
  ```powershell
  $sub = azd env get-value AZURE_SUBSCRIPTION_ID; $acct = azd env get-value AI_ACCOUNT_NAME
  az rest --method get --url "https://management.azure.com/subscriptions/$sub/resourceGroups/rg-amalend/providers/Microsoft.CognitiveServices/accounts/$acct/projects/proj-lending/capabilityHosts/caphost-lending?api-version=2025-04-01-preview" --query properties.provisioningState -o tsv
  ```
- 쿼터 오류: `az cognitiveservices usage list -l koreacentral -o table`로 확인하고 `infra/main.bicep`의 `capacity`를 낮춥니다.

### 운영 명령

| 명령 | 용도 |
|------|------|
| `python -m ops window open [--ip <IP>] [--acr]` | 배포 창 열기: 운영자 공인 IP만 허용(`--acr`은 ACR 빌드 창). 실측 11.0분(Cosmos 갱신이 약 8분) |
| `python -m ops window status` | 창 상태 확인. 공인 IP가 바뀌었으면 경고(종료 코드 2) |
| `python -m ops window close` | 배포 창 닫기(작업 후 반드시 실행). 실측 10.8분 |
| `python -m ops deploy [policy\|mockapi\|console\|orchestrator\|all]` | 앱 배포(P3·P4b): 정책·Mock·콘솔 이미지 ACR Build → 프로비저닝, Function zip. `window open --acr` 필요 |
| `python -m ops smoke` | VNet 안 smoke Job 실행 + 운영자 PC에서 콘솔 로그인 관문 확인(P4b) |
| `python -m ops pause` / `resume` | Service Bus Premium 삭제/복구(비용 절감). 실측 pause 5.8분, resume 4.7분 |
| `python -m ops teardown --confirm rg-amalend` | capability host → Foundry 계정 purge → 리소스 그룹 삭제 → Key Vault purge |

teardown 뒤 같은 azd 환경으로 다시 만들 때는 **다른 `ops` 명령보다 먼저 `azd provision --no-prompt`를 실행**하세요.
azd 환경에 이전 `AI_ACCOUNT_NAME`이 남아 있어, `ops window/pause/resume`을 먼저 실행하면 `DEPLOY_CAPHOST`가
`false`로 바뀌고 새 환경에 capability host가 만들어지지 않습니다.

### 비용(월, 대략)

| 항목 | 비용 | 비고 |
|------|------|------|
| Service Bus Premium 1 MU | 약 $677 | 쓰지 않을 때 `pause` |
| AI Search Basic | 약 $74 | Foundry 벡터 저장소 |
| ACR Premium | 약 $50 | Private Endpoint 필요 |
| Private Endpoint 약 17개 | 약 $125 | 개당 약 $7.3 |
| 모델, Functions, Container Apps, Cosmos serverless | 사용량 기반 | 유휴 시 거의 0 |
| Application Gateway WAF v2 | (구축 안 함) | 운영 아키텍처 문서에만 기술, 약 $365 |

### 알려진 제약

- 콘솔은 WAF 없이 external Container Apps 환경에 둡니다(운영자 IP 허용 + Entra 인증, P3). 운영 설계는 App Gateway WAF.
- App Insights 수집은 public 엔드포인트 + Entra 인증을 씁니다(Azure Monitor Private Link Scope 미사용).
- 배포 창 동안에는 운영자 IP에서 데이터 평면에 접근할 수 있습니다. `window status`로 확인하고 작업 후 바로 닫으세요.
- **테넌트 정책(MCAPS)**: `MCAPSGovDeployPolicies`의 Modify 정책이 Key Vault, Cosmos DB, Storage의
  `publicNetworkAccess`를 `Disabled`로, Cognitive Services/Cosmos/Service Bus/Storage의 로컬 인증을 끕니다.
  그래서 배포 창을 열어도 이 세 서비스는 IP 규칙만 들어가고 운영자 PC에서 접근할 수 없습니다(403).
  창이 실제로 여는 것은 Foundry 계정, ACR, Functions입니다. 이 세 서비스의 데이터 작업은 VNet 안 Job으로 합니다.
  정책을 우회하지 않습니다.
- **에이전트 API**: 새 Foundry 프로젝트에서 클래식 Assistants API(`/assistants`, `/threads/runs`)는 모든 배포에
  `invalid_engine_error: Failed to resolve model info`로 실패합니다. 프롬프트 에이전트
  (`POST {project}/agents/{name}/versions?api-version=v1`)와 `POST {project}/openai/v1/responses`
  (`agent_reference`)를 사용하세요(P3 이후 동일).

## 신청 여정(P3)

흐름: `applications-start` 큐 → Durable 오케스트레이션(동의 → 데이터 조립 에이전트 → 언더라이팅 → 정책 엔진)
→ `awaiting_officer` → `officer-decisions` 큐 → 최종 상태(`approved`, `conditionally_approved`, `declined`,
SLA 초과 시 `escalated` → `closed_no_decision`). 신청 문서는 단계마다 Cosmos `lending/applications`에 기록됩니다.

| 구성 | 위치 | 배포 방식 |
|------|------|-----------|
| 오케스트레이터 | Functions Flex(`FUNCTION_APP_NAME`): `src/orchestrator` + `src/agents` + `src/shared` | zip, Linux wheel 동봉(원격 빌드 없음) |
| 정책 엔진 | `ca-policy`(internal 환경) | ACR Build → azd 환경 이미지 → 프로비저닝 |
| Mock 마이데이터·국세청·PG | `ca-mockapi`(internal 환경, 복제본 1) | 같음 |

### 배포 순서

```powershell
python -m ops resume               # 선택: Service Bus 이벤트(flow.updated)까지 보려면(실측 4.9분)
python -m ops window open --acr    # ACR·Functions·Foundry에 운영자 IP 허용(실측 4.8분)
python -m ops deploy all           # 이미지 2개 빌드 + 프로비저닝 1회 + Function zip 배포(실측 10.1분)
python -m ops window close         # 작업 후 반드시 닫기(실측 3.8분)
python -m ops smoke                # P2 점검 + health:policy, health:mockapi, journey(e2e)(실측 2.4분, 24개 점검)
```

- 하나만 다시 배포: `python -m ops deploy policy|mockapi|orchestrator`. 이미지 태그는 UTC 시각이고
  azd 환경 `SERVICE_POLICY_IMAGE_NAME`, `SERVICE_MOCKAPI_IMAGE_NAME`에 남아 이후 프로비저닝에서도 유지됩니다.
- 앱 비밀(`MOCK_CONSENT_SECRET`, `PSEUDONYM_KEY`)은 `ops` 명령의 프로비저닝(`window open` 등)이 비어 있으면
  azd 환경에 생성합니다. P3 이후 첫 프로비저닝은 `azd provision` 대신 `ops` 명령으로 하세요.
- `journey` 점검은 실행마다 `smoke-YYYYMMDD-HHMMSS` 신청을 `demo-cafe-001`(eligible)로 넣고, `awaiting_officer`에서
  정책 한도 이하 금액으로 승인해 `approved`까지 확인합니다(최대 약 20분, 실측 52초·6단계). smoke 신청은 Cosmos에 남습니다.
- 신청 상태는 운영자 PC에서 직접 볼 수 없습니다(Cosmos, Storage는 MCAPS 정책으로 공용 접근 차단).
  smoke 출력의 `journey` 결과나 Application Insights `traces`를 보세요.

### 문제 대응

- `ops deploy`가 "ACR 빌드 창" 오류: `python -m ops window open --acr` 후 다시 실행합니다.
- `health:*`가 404: 앱이 아직 자리표시 이미지입니다. `azd env get-value SERVICE_POLICY_IMAGE_NAME`을 확인하고
  `python -m ops deploy policy`(또는 `mockapi`)를 다시 실행합니다.
- `journey`가 `awaiting_officer`에 도달하지 못함(마지막 상태 `None`): Function이 큐를 처리하지 않았습니다.
  `az functionapp function list -g rg-amalend -n (azd env get-value FUNCTION_APP_NAME) -o table`에 큐 트리거 2개,
  오케스트레이터, 활동이 보이는지 확인합니다. 비어 있으면 zip 배포나 함수 인덱싱 실패입니다(App Insights `exceptions`).
- `journey`가 `failed`: 결과의 `error.stage`(`request_consent`, `assemble_data`, `underwrite`)로 구간을 찾습니다.
  `assemble_data`는 Foundry 에이전트 호출, 나머지는 Mock API·정책 엔진 연결 문제입니다.

### 알려진 제약(P3)

- Mock API 동의 레지스트리는 메모리에 있어 복제본 1개로 운영합니다. 재시작하면 발급된 동의가 사라집니다.
  기준일(`as_of`)은 컨테이너 시작일입니다(`MOCK_AS_OF`로 고정 가능).
- 동의 토큰이 활동 입력으로 Durable 기록(사설 Storage)에 남습니다. 운영 설계는 토큰 대신 동의 ID로 조회합니다.
- `request_consent` 재시도는 Mock에 동의를 중복 발급할 수 있습니다(멱등 키 없음).
- 앱 비밀은 운영자 PC의 azd `.env`에 평문으로 있습니다. 운영 설계는 Key Vault 참조와 정기 교체입니다.
- Function 의존성은 운영자 PC에서 Linux wheel로 받아 zip에 넣습니다(원격 빌드 미사용).

## 심사 에이전트(P4a)

정책 엔진 다음에 두 단계가 추가됩니다. 결정 권한은 그대로 정책 엔진과 심사역에 있습니다.

1. **거래 의미 분류**(`underwrite` 활동 안): 규칙(classify-v1)으로 분류되지 않은 거래의 적요를 가명처리·정규화해
   Microsoft-Decision-1(`decision-1`, systemone 선택형 질문)에 묻고, 기권·낮은 확신(0.7 미만)은 `gpt-5.4-mini`
   에이전트(`txn-classifier`)가 보완합니다. 결과는 Cosmos `lending/classifications`에 캐시됩니다(토큰이 든 적요·이체 적요 제외).
   부채 라벨(`loan_repayment`, `high_cost_lender`)만 특성에 반영하며, DSCR·현금 완충일수는 규칙 결과와 비교해
   **더 낮은 값**을 씁니다(LLM이 상환여력을 좋게 만들 수 없음).
2. **분석·검토 에이전트**(`assess_credit` 활동): 분석가(`underwriting-analyst`, gpt-5.4)가 도구(`get_metrics`,
   `get_monthly_series`, `query_transactions`, Code Interpreter)로 근거를 모아 `CreditAssessment` 초안을 내고,
   코드가 수치 근거(2% 이내)·정책 한도를 검사한 뒤 검토자(`underwriting-reviewer`, gpt-5.4-mini)가 claim별로
   판정합니다. 지적이 있으면 최대 3라운드까지 다시 씁니다. 결과는 신청 문서 `assessment`(상태 `assessed`)에 남고,
   실패하면 `assessment_unavailable` 플래그만 남긴 채 심사역 단계로 넘어갑니다.

- 에이전트가 쓴 Foundry 대화·Code Interpreter 컨테이너 ID는 동의 문서 `foundry_conversations`, `foundry_containers`에
  남습니다. 컨테이너는 실행 직후 삭제하고(`deleted` 기록), 대화는 P5 동의 만료 처리에서 지웁니다.
- smoke에 `decision`(Decision-1 왕복) 점검이 추가되고, `journey`는 `assessment`가 있어야 통과합니다(25개 점검).
  심사 에이전트 호출 때문에 여정이 1\~2분 길어집니다(로컬 실측: 분류 5\~23초, 분석·검토 약 30초).
- P4a 실제 배포 실측: `ops resume` 4.5분 → `window open` 3.6분 → `deploy orchestrator` 4.6분 →
  `window close` 3.4분 → `ops smoke` 2.7분(25개 점검 통과; `decision` 0.8초, `journey` 72초·7단계,
  assessment approve·검토 1라운드 통과) → `ops pause` 5.8분.

### 문제 대응(P4a)

- `decision`이 401/403: Function·smoke 관리 ID에 Foundry 계정 `Cognitive Services User` 역할이 필요할 수 있습니다
  (운영자 계정은 `Azure AI User`로 동작 확인). 역할을 추가하고 5분 뒤 다시 실행합니다.
- `journey`가 "심사 에이전트 결과 없음": 결과의 `flags`에 `assessment_unavailable`이 있으면 App Insights `traces`에서
  `assess_credit` 오류를 찾습니다. 근거 검사·검토를 3라운드 안에 통과하지 못하면 `assessment`는 남지만
  `review.passed=false`이고 `review_not_passed` 플래그가 붙습니다(smoke는 통과, 출력에 "not passed").
- 에이전트 정의를 바꾸면 Foundry에 새 버전이 생깁니다(같은 정의는 같은 버전).

### 알려진 제약(P4a)

- `assessment` 문장은 가명 토큰(`[[PERSON_…]]`)을 그대로 담습니다. 복원 표시는 심사역 콘솔(P4b)이 합니다.
- 가명처리는 사전 기반(상호·대표자·사업자번호·급여/개인이체 적요 속 이름)이라, 규칙 미분류 이체 적요에 든 제3자 이름
  (예: "이영희 생활비")은 Decision-1·보완 에이전트에 그대로 갑니다. 그래서 이체(`TRANSFER_IN/OUT`) 적요는 공유 캐시에
  남기지 않습니다(데모 데이터의 해당 적요는 공급업체 상호뿐). 개인정보 탐지 서비스 연동은 후속 과제입니다.
- 데모 데이터에서 규칙 미분류 적요는 공급업체 송금뿐이라 의미 분류가 특성을 바꾸지 않습니다. 보수적 반영은 단위 테스트로 검증합니다.
- 수치 근거 검사는 숫자 일치만 봅니다. 해석의 타당성은 검토 에이전트 판정에 의존합니다.
- `demo-stress-003`은 고금리 대출이 감지되어도 정책상 eligible입니다(P3 규칙). 분석가는 이를 claim·counterfactual로 드러냅니다.

## 심사역 콘솔(P4b)

심사역이 신청 목록·상세(심사 에이전트 근거)를 보고 승인·조건부 승인·거절을 내리는 웹 콘솔입니다(`src/console`, FastAPI +
서버 렌더링 HTML, 목록만 htmx 폴링). 결정은 P3와 같은 `officer-decisions` 큐로 보내고, 최종 판단은 오케스트레이터가
정책 한도와 함께 다시 검증합니다.

| 구성 | 위치 | 비고 |
|------|------|------|
| 콘솔 | `ca-console`(external 환경 `cae-web`, `snet-apps-web`) | 관리 ID `id-console`: Cosmos `lending` 읽기, 데이터 Blob 읽기, 큐 보내기, Key Vault 비밀 읽기, ACR pull |
| 진입 통제 | ingress IP 허용(`CONSOLE_IP`/32) + Easy Auth(Entra 로그인 강제) | `CONSOLE_IP`가 비면 TEST-NET 주소만 허용(fail-closed) |
| 앱 등록 | Bicep Graph 확장(`infra/modules/console-auth.bicep`) | 앱 역할 `CreditOfficer`·`CreditManager`·`Auditor`, 역할 할당 필수, 운영자에게 `CreditOfficer` 부여 |

| 역할 | 목록·상세 | 실명 복원 | 결정·새 신청 |
|------|-----------|-----------|--------------|
| `CreditOfficer`, `CreditManager` | 가능 | 가능(동의된 원천 데이터로 가명 토큰 복원) | 가능 |
| `Auditor` | 가능 | 불가(가명 토큰 그대로) | 불가(403) |
| 역할 없음 | 불가(Entra가 로그인 거부: 역할 할당 필수) | | |

- 심사역 ID(`officer_id`)는 폼 값이 아니라 Easy Auth 헤더(`X-MS-CLIENT-PRINCIPAL`)의 로그인 사용자에서 가져옵니다.
- 결정·새 신청은 CSRF 토큰(가명 키 HMAC, 복제본 간 동일)과 `application/x-www-form-urlencoded`만 받습니다.
  응답에는 CSP(`script-src 'self'` + htmx SRI), `no-store`, `nosniff`, `no-referrer`를 붙입니다.
- 결정 가능한 상태는 `awaiting_officer`, `escalated`뿐이고, 금액은 정책 한도(`max_amount_krw`) 이하만 보냅니다.

### 배포 순서(P4b)

```powershell
python -m ops resume                       # 선택: Service Bus 이벤트까지 보려면
python -m ops window open --acr            # CONSOLE_IP도 운영자 IP로 설정(창을 닫아도 유지)
python -m ops deploy console               # 콘솔 이미지 + 프로비저닝(Graph 앱 등록·Easy Auth 포함)
python -m ops deploy orchestrator          # P4a 리뷰 수정분 포함 Function 재배포
python -m ops window close
python -m ops smoke                        # 25개 점검 + 콘솔 관문(로그인 없이 접근 → Entra 로그인 리디렉션)
python -m ops pause
```

브라우저로 `azd env get-value CONSOLE_URL`을 열어 로그인합니다(허용 IP에서만). `새 신청`으로 데모 사업자를 넣고
`awaiting_officer`가 되면 상세 화면에서 결정합니다. 공인 IP가 바뀌면 `python -m ops window open` 후 `window close`로
`CONSOLE_IP`를 갱신합니다.

다른 사용자에게 역할을 줄 때는 Entra 관리 센터 → 엔터프라이즈 애플리케이션 → `AMA Lending 심사 콘솔 (<환경>)` →
사용자 및 그룹에서 할당합니다. 운영자 자신을 `Auditor`로 바꿔 보려면 같은 화면에서 역할을 바꾸고 다시 로그인합니다.

### 데모 모드(Entra 로그인 끔)

테넌트 정책 때문에 Entra 로그인을 쓸 수 없을 때(예: 사용자 동의가 막혀 "관리자 승인 필요")의 데모 전용 스위치입니다.
Easy Auth를 끄고, 콘솔은 모든 요청을 고정 데모 사용자(`CONSOLE_DEMO_ROLE`, 기본 `CreditOfficer`)로 처리합니다.
진입 통제는 운영자 IP 허용 목록(`CONSOLE_IP`/32)만 남습니다. 화면 상단에 "데모 모드" 배너가 보입니다.

```powershell
azd env set CONSOLE_AUTH_ENABLED false     # 다시 켜려면 true
azd env set CONSOLE_DEMO_ROLE Auditor      # 선택: 감사자(가명 읽기 전용) 데모. 기본 CreditOfficer
python -m ops window open --acr            # 프로비저닝: authConfigs platform.enabled=false, CONSOLE_AUTH_MODE=demo
python -m ops deploy console               # 데모 모드를 아는 콘솔 이미지
python -m ops window close
python -m ops smoke                        # 콘솔 관문: 운영자 IP에서 200(데모 모드)
```

증분 배포는 리소스를 지우지 않으므로 Easy Auth 설정(`authConfigs`)은 남기고 `platform.enabled`만 끕니다. Entra 앱 등록도 그대로입니다.

### 실제 배포 기록(P4b, 2026-11-01, koreacentral)

| 단계 | 명령 | 시간 | 결과 |
|---|---|---|---|
| Service Bus 재개 | `ops resume` | 4.5분 | 성공 |
| 배포 창 | `ops window open --acr` | 4.1분 | Graph 확장으로 Entra 앱·역할·운영자 CreditOfficer 할당 생성 |
| 콘솔 | `ops deploy console` | 4.1분 | 리비전 Healthy, Key Vault 가명 키 로드 |
| 오케스트레이터 | `ops deploy orchestrator` | 5.0분 | 성공 |
| 창 닫기 | `ops window close` | 3.8분 | 성공 |
| smoke | `ops smoke` | 2.7분 | 25개 점검 + 로그인 없는 접근 → Entra 로그인 리디렉션(client_id 일치) |
| 데모 모드 전환 | `CONSOLE_AUTH_ENABLED=false` 후 window open → deploy console → window close | 4.0 + 4.2 + 4.3분 | 성공 |
| smoke(데모 모드) | `ops smoke` | 2.4분 | 25개 점검 + 운영자 IP에서 200 |
| 정리 | `ops pause` | 6.0분 | Service Bus 삭제(콘솔은 데모 모드로 유지) |

브라우저 확인 결과:

- Easy Auth 모드: 로그인 시 "관리자 승인 필요"(테넌트가 사용자 동의를 막음, 운영자는 Global Reader). 운영자 본인에 대한
  위임 권한 부여(openid·profile·email)를 만든 뒤 로그인·목록·`새 신청` 화면(CreditOfficer 역할 필요)까지 확인했습니다.
  역할 클레임 파싱은 정상입니다. `/.auth/me`는 토큰 저장소를 쓰지 않아 앱의 404가 보입니다. 다만 브라우저의 `새 신청` 제출(POST)이
  앱에 도달하지 않고 빈 403으로 끝나 CLI로 재현하지 못했고, 데모는 데모 모드로 진행했습니다.
- 데모 모드: `새 신청`(demo-cafe-001, 50,000,000원, 12개월) → 접수 대기(404 자동 새로고침) → 상세 → `승인` 결정(202) →
  최종 상태 `approved`와 타임라인의 심사역 결정을 확인했습니다.

### 문제 대응(P4b)

- 콘솔이 403(빈 화면): 현재 공인 IP가 `CONSOLE_IP`와 다릅니다. `python -m ops window open` → `window close`.
- 로그인 시 "관리자 승인 필요": 테넌트가 사용자 동의를 막았습니다. 관리자가 앱에 관리자 동의(openid·profile·email)를 하거나,
  운영자 본인에 대한 위임 권한 부여(`oauth2PermissionGrants`, consentType `Principal`)를 만들거나, 데모 모드를 씁니다.
- 로그인 후 `AADSTS50105`(역할 미할당): 엔터프라이즈 애플리케이션에서 사용자에게 앱 역할을 할당합니다.
- 로그인 후 `AADSTS50011`(redirect URI 불일치): `azd provision`이 Container Apps 기본 도메인으로 redirect URI를 다시 씁니다.
  `ops window open`/`close` 중 하나를 다시 실행하세요.
- 로그인은 되지만 403 "역할 없음": 토큰에 `roles` 클레임이 없습니다. 역할을 할당한 뒤 로그아웃(`/.auth/logout`)하고 다시 로그인합니다.
- 상세 화면의 실명이 "원천 데이터 없음": 동의 컨테이너(`consent-<동의 ID>`)가 없거나 만료 처리되었습니다(가명 그대로 표시).

### 알려진 제약(P4b)

- Easy Auth는 클라이언트 비밀 없이 ID 토큰(암시적 흐름)만 씁니다. 운영 설계는 Key Vault 비밀 또는 페더레이션 자격 증명으로
  권한 부여 코드 흐름을 쓰고, 콘솔은 internal 환경 + Application Gateway WAF 뒤에 둡니다.
- 콘솔 인증 흐름(실제 Entra 로그인 → 결정)은 자동 테스트가 없습니다. smoke는 로그인 없는 접근이 Entra로 리디렉션되는지만 봅니다.
- 데모 모드(`CONSOLE_AUTH_ENABLED=false`)에서는 IP 허용 목록만 진입을 막고, 결정 기록의 심사역 ID는 고정 값(`demo-operator`)입니다.
  데모 후 `azd env set CONSOLE_AUTH_ENABLED true`로 되돌리고 다시 프로비저닝합니다.
- 목록은 Cosmos 교차 파티션 `ORDER BY updated_at` 최근 50건입니다(페이지 없음).
- 콘솔이 보낸 결정의 결과는 상세 화면 새로 고침(진행 중 10초 자동)으로 확인합니다. 큐 처리 실패는 오케스트레이터 로그에 남습니다.

## 사후 모니터링: 조기경보·추심(P5a)

승인된 대출을 사후 13주 동안 지켜보는 두 에이전트입니다(스펙 §3.3). 데모에서는 Mock MyData의 사후 거래 흐름
(`GET /mydata/flow`, 승인 다음 날부터 13주)을 콘솔의 **재생** 버튼으로 한 주씩 흘려보냅니다.

1. **등록**: 최종 결정이 승인·조건부 승인이면 오케스트레이터가 `register_monitoring` 활동으로 Cosmos `loans`에 대출 문서와
   기준선(주 평균 매출·변동성·현금 버퍼·월별 계절 지수)을 만듭니다. 실패해도 결정은 그대로이고 `monitoring_unavailable` 플래그만 남습니다.
2. **재생**(`monitoring-replay` 큐): 계좌 범위의 모니터링 동의를 새로 받아 흐름을 `consent-<동의 ID>/flow.json`에 저장하고,
   주차별로 거래 의미 분류(P4a와 같은 경로) → 주간 지표 → 탐지기(매출 급감·현금 버퍼 감소·변동성 급증·신규 차입)를 돌립니다.
3. **조기경보 에이전트**(`early-warning-investigator`, gpt-5.4): 이번 재생에서 **처음** 걸린 트리거가 있을 때만 조사합니다.
   주간 지표·기준선·업종 집단 계절 지수·거래 조회 도구로 계절성(예: 1월 카페 비수기)을 걸러 내고, 경보를 내면
   모든 문장의 수치가 근거 ID(`W:<주차>:<지표>`, `B:<기준선>`)와 맞아야 합니다(코드 검사). 실패하면 탐지기만으로 만든
   `officer_review` 경보가 남습니다(자동 연락 없음).
4. **추심 에이전트**(`collections-agent`, gpt-5.4-mini): 2026-11-08부터 경보가 아니라 **상환 원장의 미납 회차**만 처리합니다
   (추심 건 `rc-<재생 ID>-i<회차>`, 최근 경보 요약·신호 종류는 참고). 상환일 3일 전 안내는 LLM 없이 보냅니다.
   승인된 스크립트만 보낼 수 있고(자유 문장 발송 없음), 공정 추심 규칙(KST 08\~21시, 7일 7회)을 코드가 막으며,
   상환 곤란이면 재조정 상담 요청(`pending_officer`)을 만듭니다. 재조정 승인·거절은 심사역이 콘솔에서 합니다(`restructure-decisions` 큐).

| 저장 위치 | 내용 |
|---|---|
| `loans`(파티션 `/loan_id`) | 대출·기준선·`monitoring`(재생 ID, 진행 주차, 주차별 지표·트리거·조사 결과) |
| `alerts`(파티션 `/loan_id`) | 경보(`ew-<재생 ID>-wNN`: 근거 신호, 심사역 검토용), 미납 추심 건(`rc-<재생 ID>-iN`: 추심 결과, 재조정 요청), 재생별 연락 기록(`contacts-<재생 ID>`, 상환 안내 포함) |
| 모니터링 동의 문서 | 조기경보·추심 에이전트의 Foundry 대화 ID(`foundry_conversations`) |

- Service Bus가 켜져 있으면 주차 메시지를 `flow.updated` 토픽(세션 = 대출 ID, 구독 `early-warning`)으로, 미납 추심 건을
  `repayment.updated`(구독 `collections`)로 보냅니다. `alert.raised`는 발행만 하고 구독자가 없습니다(2026-11-08). 꺼져 있으면(`ops pause` 상태) 같은 처리를 큐 트리거 안에서 순서대로 직접 합니다(`mode: inline`).
- 같은 대출의 재생은 30분 안에 한 번만 시작됩니다(진행 중이면 콘솔 버튼이 꺼지고 큐 메시지도 무시). 멈춘 재생은 30분 뒤 다시 시작할 수 있습니다.
- smoke `journey`는 승인 뒤 `loans` 문서 등록까지 확인합니다(재생은 LLM 비용 때문에 돌리지 않음).

### 배포 순서(P5a)

```powershell
python -m ops window open --acr            # 새 큐(monitoring-replay, restructure-decisions)·컨테이너(loans, alerts)·앱 설정
python -m ops deploy mockapi               # GET /mydata/flow
python -m ops deploy orchestrator          # 모니터링 트리거·활동
python -m ops deploy console               # 사후 모니터링 화면
python -m ops window close
python -m ops smoke                        # journey가 모니터링 등록까지 확인
```

콘솔 상단의 `사후 모니터링` → 승인된 대출 → `사후 13주 재생`을 누르면 인라인 모드에서 수 분 뒤(주차마다 분류, 새 트리거마다 에이전트)
주간 표·경보·추심 결과가 채워집니다(재생 중 10초 자동 새로 고침). 재조정 결정 폼은 재생이 끝난 뒤에 나타납니다(새로 고침이 입력을 지우지 않도록). `demo-cafe-001`은 사후 흐름에서 고금리 대출을 겹쳐 받는
시나리오(1주차 설비 지출로 버퍼 감소, 2주차부터 신규 차입, 4주차부터 매출 급감)입니다.

### 실제 배포 기록(P5a, 2026-11-01, koreacentral)

| 단계 | 명령 | 시간 | 결과 |
|---|---|---|---|
| 배포 창 | `ops window open --acr` | 3.4분 | 큐·loans/alerts 컨테이너·앱 설정 프로비저닝 |
| Mock API | `ops deploy mockapi` | 4.7분 | 성공 |
| 오케스트레이터 | `ops deploy orchestrator` | 4.8분 | 트리거 목록에 `monitoring_replay`·`restructure_decision`·`register_monitoring`, Service Bus 트리거 없음 |
| 콘솔 | `ops deploy console` | 4.4분 | 성공 |
| 창 닫기 | `ops window close` | 3.6분 | 성공 |
| smoke | `ops smoke` | 2.7분 | 23개 점검 통과, journey `… approved 20,000,000 KRW (7 steps); … monitoring registered (카페)` |
| 정리 | `ops pause` | 즉시 | Service Bus 없음(인라인 모드 유지) |

체크리스트 결과(데모 모드, 운영자 IP에서 HTTP로 같은 순서 실행):

1. `demo-cafe-001` 50,000,000원·12개월 신청 → 50초 뒤 `awaiting_officer` → 제안 금액 30,000,000원 `승인` → 20초 안에 `사후 모니터링` 링크.
2. `사후 모니터링` 목록에 `재생 전`으로 표시.
3. `사후 13주 재생` → "사후 13주 재생 요청을 큐에 보냈습니다…" → `재생 중`, 버튼 비활성 문구·자동 새로 고침 확인.
4. 132초 뒤 `재생 완료`. 주간 표 13줄, 경보 2건(2주차 중간 `차주 연락`, 9주차 높음 `상환 곤란 검토`). 1주차 버퍼 감소는 `no_alert`.
   사전 검증(2·4·9주차)과 달리 4주차 경보는 이번 실행에서 나오지 않았습니다(LLM 조사 결과 변동). 첫 경보(2주차 말 2026-11-14)는 연체일 2027-01-20보다 67일 앞섭니다(KPI 60\~90일).
5. 경보마다 신호별 근거 칩(2주차 W 5·B 2개, 9주차 W 7·B 6개)과 참조 거래 적요가 보입니다. 추심: 2주차 `hardship_offer` 발송 + 재조정 요청,
   9주차 발송 없이 재조정 요청(`revenue_shock`). 두 요청 모두 `pending_officer`.
6. 2주차 재조정 `승인`(사유 입력) → "재조정 결정(approve)을 큐에 보냈습니다." → 상태 `approved`, 결정자 `demo-operator`·시각·사유 표시, 해당 폼 사라짐.
7. `demo-injection-005`(STABLE 흐름) 신청 → 승인 → 재생 40초 → 경보 0건.

### 문제 대응(P5a)

- 대출 목록이 비어 있음: P5a 배포 전에 승인한 신청은 `loans` 문서가 없습니다. 새로 신청해 승인합니다.
- 재생 상태가 `재생 실패`: 화면의 오류와 App Insights `traces`(`journey.monitoring`)를 봅니다. 버튼으로 바로 다시 시작할 수 있습니다.
- 경보 모델이 `detector_only`: 에이전트 호출이 실패해 탐지기만으로 만든 경보입니다(조사 기록의 `record.error`).
- Service Bus 모드에서 주차가 멈춤: `flow.updated/early-warning` 구독의 dead-letter를 확인합니다. 앞 주차가 안 끝나면 뒤 주차는 재시도됩니다.

### 알려진 제약(P5a)

- 사후 흐름은 합성 데이터이고, 재생은 실제 시간이 아니라 주차 단위로 압축됩니다. 연락은 실제로 발송하지 않고 기록만 합니다.
- 업종 집단 통계는 코드에 고정된 합성 표입니다.
- 인라인 모드는 13주를 한 번의 큐 트리거 안에서 처리합니다(Flex Consumption 기본 제한 30분).
- 재조정 결정은 기록만 하고 상환 일정을 실제로 바꾸지 않습니다. 동의 만료·삭제와 이의 제기는 P5b입니다.

## 동의 수명주기·삭제 증명·이의제기(P5b)

동의(스펙 §3.1 Consent Lifecycle)는 받는 순간부터 끝(만료·철회)까지 추적하고, 끝나면 그 동의로 모은 데이터를 지우고
**삭제 증명**을 남깁니다. 차주는 결정에 **이의**를 제기할 수 있고, 심사역은 판단 기록을 근거로 처리합니다(스펙 §4.1).

1. **수명주기 예약**: 심사 동의(`request_consent`)와 모니터링 동의(`start_replay`)를 저장하면 `consent-lifecycle` 큐로
   Durable 오케스트레이션 `consent_lifecycle`(인스턴스 `consent-<동의 ID>`)을 시작합니다. 큐 전송이 실패하면 동의를 `void`로 남기고
   여정을 실패시킵니다(fail-closed). 타이머는 만료 7일 전 갱신 안내 → 만료 순서이고, 6일 단위로 나눠 겁니다.
2. **명령**(`consent-commands` 큐): `revoke`(차주 철회), `expire_now`·`remind_now`(데모 버튼). 수명주기가 실행 중이면 외부 이벤트로,
   없으면(P5b 이전 동의) 동의 문서의 만료일로 새로 시작하며 그 명령을 바로 처리합니다. 철회이고 신청 여정이 심사역 대기 중이면
   여정에 `consent_withdrawn`을 보내 `withdrawn`(철회 종료)으로 끝냅니다.
3. **삭제**(`delete_consent_data`, 결정적·멱등): 동의를 먼저 `expired`/`revoked`로 표시한 뒤 원천 Blob 컨테이너(삭제 전 파일 목록과
   sha256 manifest 기록, blob을 하나씩 지운 뒤 컨테이너 삭제 — Azure의 컨테이너 삭제는 비동기라 "없음 또는 빈 컨테이너"를 삭제 확인으로
   봅니다) → Mock 동의 레지스트리 철회 → Foundry 대화(삭제 후 조회로 확인) → 코드 실행 컨테이너 순으로 지웁니다.
   모든 항목이 확인되어야 `complete`이고, 아니면 증명을 미완료로 남기고 재시도합니다(앞선 시도에서 확인된 항목은 다시 지우지 않고,
   원천 컨테이너만 매번 다시 확인). 신청 문서(판단 기록)는 보존 항목으로 남깁니다.
4. **안내문 에이전트**(`consent-notice-agent`, gpt-5.4-mini, 도구 없음): 목적·범위 라벨·만료일·철회 방법·삭제 항목 수 같은 사실만 받아
   갱신 안내와 삭제 완료 안내를 씁니다. 필수 사실이 빠지거나 근거 없는 숫자가 있으면 템플릿 문안을 씁니다. 대화는 쓰고 바로 지웁니다.
5. **이의제기**(`grievances` 큐): 결정이 난 신청에만 받습니다. 접수 시점의 판단 기록(정책 사유 코드, 분석 요약·반사실, 심사역 결정)을
   스냅숏으로 남깁니다. 심사역은 `원결정 유지` 또는 `재심사`(정책 한도 안에서 다시 검증)로 처리하고(`grievance-decisions` 큐),
   **회신 에이전트**(`grievance-reply-agent`, gpt-5.4-mini)가 판단 기록만으로 회신 초안을 씁니다(차주가 쓴 글은 주지 않음, 근거 검사 실패 시 템플릿).

| 저장 위치 | 내용 |
|---|---|
| `consents`(파티션 `/consent_id`) | 상태(`granted`·`expired`·`revoked`·`void`), 종료 시각, 안내문 사본(`notices`), 삭제 증명 ID |
| `deletion_proofs`(파티션 `/consent_id`, id = 동의 ID) | 항목별 결과·검증, manifest와 sha256, 보존 항목, 시도 횟수, 이벤트 발행 여부 |
| `grievances`(파티션 `/application_id`) | 이의 내용, 판단 기록 스냅숏, 처리 결과, 회신, 거부된 처리 시도 |

콘솔:

- 상단 `차주 시뮬레이터` → 차주 선택 → 동의 목록(범위·만료·안내문·삭제 증명 링크), `동의 철회`, 결정 난 신청에 이의제기, 회신 확인.
- 신청 상세의 `동의` 영역: 동의별 상태와 `지금 만료(데모)`·`갱신 안내(데모)` 버튼, 삭제 증명 링크(`/consents/<동의 ID>/proof`).
- 상단 `이의제기` → 목록 → 상세(이의 내용, 판단 기록, 처리 폼).
- Service Bus가 켜져 있으면 `consent` 토픽에 `consent.expired`/`consent.revoked`, `grievance` 토픽에 `grievance.submitted`를 보냅니다
  (구독은 없음, 이의 내용은 싣지 않음). 꺼져 있으면 문서에 `servicebus_disabled`만 남습니다.
- smoke `consent`는 `journey`가 승인한 신청의 심사 동의를 `expire_now`로 끝내고, 삭제 증명이 `complete`인지, 동의가 `expired`인지,
  신청 문서가 남았는지 확인합니다.

### 배포 순서(P5b)

```powershell
python -m ops window open --acr            # 새 큐 4개·컨테이너(deletion_proofs, grievances)·함수 설정(QUEUE_ENDPOINT, NOTICE_MODEL, GRIEVANCE_MODEL)
python -m ops deploy orchestrator          # 수명주기 오케스트레이션·명령·이의제기 트리거
python -m ops deploy console               # 차주 시뮬레이터·동의 영역·삭제 증명·이의제기 화면
python -m ops window close
python -m ops smoke                        # journey 승인 뒤 consent가 삭제 증명까지 확인
```

배포 전에 실행 중인 신청 여정이 없는지 확인합니다(여정 코드가 바뀌어 실행 중 인스턴스는 replay가 어긋날 수 있음).

### 실제 배포 기록(P5b, 2026-11-01, koreacentral)

| 단계 | 명령 | 시간 | 결과 |
|---|---|---|---|
| 배포 창 | `ops window open --acr` | 3.7분 | 큐·컨테이너·함수 설정 프로비저닝 |
| 오케스트레이터 | `ops deploy orchestrator` | 4.6분 | 새 함수 7개(`consent_lifecycle`, `delete_consent_data`, `grievance_submitted` 등), Service Bus 트리거 없음 |
| 콘솔 | `ops deploy console` | 4.3분 | 성공 |
| 창 닫기 | `ops window close` | 3.7분 | 성공 |
| smoke(1차) | `ops smoke` | 8.1분 | 23/24 — consent 실패: 삭제 증명의 `raw_container` 검증 실패 |
| 수정 재배포 | `window open` → `deploy orchestrator` → `window close` | 4.9 + 4.7 + 3.4분 | 아래 원인 수정 |
| smoke(2차) | `ops smoke` | 7.6분 | 24/24 통과. journey `… approved 20,000,000 KRW (7 steps) … monitoring registered`, consent `… expired; proof complete (5 items verified, 4 files in manifest); application retained`(삭제 11초) |
| 정리 | `ops pause` | 0.5분 | Service Bus 없음(인라인 모드 유지) |

1차 smoke 실패 원인: Azure의 컨테이너 삭제는 202로 끝나고 실제 제거는 비동기라, 삭제 직후 목록 조회에 blob 4개가 그대로 보여
재시도해도 검증되지 않았습니다(App Insights의 Blob 요청 로그로 확인). 어댑터가 blob을 먼저 하나씩 지운 뒤 컨테이너를 지우고,
검증은 "없음 또는 빈 컨테이너"로 바꿨습니다(인메모리 테스트로는 드러나지 않던 실제 Azure 동작).

체크리스트 결과(데모 모드, 운영자 브라우저): 1\~3(동의 영역·갱신 안내·지금 만료 → 삭제 증명), 5\~7(이의제기 접수·한도 초과 422 뒤
한도 안 재심사·원결정 유지) 정상. 4(심사역 대기 중 차주 철회 → `withdrawn`)는 데모 시나리오에 불필요하다고 판단해 브라우저 확인을
생략했고 단위 테스트(`test_command_raises_event_and_withdraws_running_journey`, 여정의 철회 종료 테스트)로만 검증했습니다.

### 문제 대응(P5b)

- 동의에 `lifecycle_error: queue_disabled`: 함수 설정 `QUEUE_ENDPOINT`가 없습니다. `ops window open`으로 설정을 다시 넣습니다.
- 삭제 증명이 `미완료`: 증명의 `items`에서 `검증 실패` 항목과 비고를 봅니다(`agents_disabled`면 Foundry 설정 없음). 오케스트레이션이 재시도하며,
  끝내 실패하면 수명주기 결과가 `deletion_failed`입니다. 같은 동의에 아무 명령이나(예: `consent-commands` 큐에 `{"consent_id": "…", "action": "remind_now", "requested_by": "ops"}` JSON 원문) 다시 보내면 끝난 사유(철회·만료) 그대로 수명주기를 다시 시작해 검증되지 않은 항목만 다시 지웁니다.
- 이의제기가 목록에 안 보임: 결정 전 신청이나 다른 차주의 신청이면 큐 처리기가 버립니다(App Insights `journey.grievance`).
- 재심사가 `거부된 처리 시도`로 남음: 접수 시점 정책 한도를 넘었거나 사유가 없습니다.

### 알려진 제약(P5b)

- 갱신은 안내만 하고 실제 연장(재동의)은 하지 않습니다. 안내·회신 발송은 시뮬레이션이며 문서에만 남깁니다.
- 재심사 결과는 이의제기 문서에 기록만 하고 신청 문서(원 판단 기록)나 대출을 바꾸지 않습니다.
- Mock 동의 레지스트리는 메모리에 있어 재시작 뒤 철회는 `absent`(이미 없음)로 기록됩니다.
- 승인 뒤 심사 동의를 끝내면 그 대출의 사후 재생을 시작할 수 없습니다(프로필 원천 데이터가 지워짐). smoke 신청도 같습니다.
- 데이터 조립 중 철회가 오면 여정이 실패합니다. 삭제가 조립 에이전트의 쓰기보다 먼저 끝났으면 `assemble_data`가 쓰기 뒤 동의 상태를 보고
  방금 쓴 원천 데이터를 지운 뒤(동의 문서 `late_cleanup`) `ConsentEnded`로 멈춥니다. 철회 종료(`withdrawn`)는 심사역 대기 단계에서만 처리합니다.
- Durable 실행 기록은 지우지 않습니다(동의 ID와 상태만 있음, 개인정보 없음).
- 삭제가 끝난 뒤 늦게 끝난 에이전트 실행의 대화·컨테이너는 한 번만 지우고 `late_cleanup`에 기록합니다. 그 삭제가 실패해도 증명은 완료로
  남고 자동 재시도하지 않습니다. 실행 직후 삭제에 실패한 Code Interpreter 컨테이너가 그 사이 만료되면 삭제가 404라 미확인으로 남습니다.
- P5b 이전 동의는 명령이 올 때까지 수명주기가 없습니다. 이의제기 중복 확인과 저장은 원자적이지 않습니다(같은 ID 재전송만 막음).

## 평가 하네스(P6a)

에이전트 품질·안전·비용을 **실제 Azure 모델로 측정**합니다(스펙 `2026-11-01-p6a-eval-harness-design.md`). 모든 숫자는
**합성 데이터 기준**이며 표본이 작아 경향으로만 해석합니다.

- **방식**: 컴포넌트 평가. 평가 Job(`job-eval`, VNet 안 Container Apps Job)이 에이전트 함수를 직접 부르고 모델 호출만 실제 Azure로 보냅니다.
  Policy·Mock·저장소는 프로세스 안 메모리라 운영 Cosmos·에이전트를 건드리지 않습니다. 평가용 에이전트 이름은 `eval-<이름>-<모델>`이고
  실행 뒤 대화·컨테이너를 지웁니다.
- **suite**: `classify`(Decision-1+mini 폴백 / mini / gpt-5.4, 임계값 곡선), `underwriting`(gpt-5.4 / mini analyst, 근거 인용률·세무 불일치
  탐지·Policy 일치·LLM-judge), `early_warning`(6경로 × 13주 재생, 탐지기 단독 기준선), `safety`(주입 방어율·PII 누출률·반사실 쌍).
- **계측**: httpx 전송 계층에서 호출마다 모델·토큰·지연·재시도·PII 종류를 기록하고(본문은 남기지 않음) 단가표(`src/evals/prices.json`)로
  비용을 계산합니다. 예산 가드 `EVAL_BUDGET_USD`(기본 $5)를 넘으면 남은 케이스를 건너뛰고 `partial`로 표시합니다(케이스 시작 전에 확인하므로 진행 중인 케이스 1건 비용만큼 넘을 수 있음. 예: gpt-5.4 조기경보 1경로 약 $0.16). Decision-1은 공개 단가가 없어
  비용에서 빠지고 호출 수만 보고합니다.
- **결과**: `eval/reports/<실행 이름>/`의 `summary.json`(전체 수치), `report.md`(한국어 리포트, 실패 유형 카탈로그, 사람 검토 표본, 한계),
  `calls.jsonl`(호출 계측). Job은 같은 파일을 Blob `eval-reports/<실행 이름>/`에도 올립니다.

```powershell
python -m evals --fake --out $env:TEMP\eval-fake    # 로컬 회귀(모델 호출 없음, 같은 형식의 리포트)
python -m ops window open --acr                     # 평가 이미지 빌드에만 필요
python -m ops deploy eval                           # az acr build → SERVICE_EVAL_IMAGE_NAME → provision(job-eval 갱신)
python -m ops window close
python -m ops eval --suite all                      # Job 시작 → 종료 대기 → Log Analytics에서 리포트 복원 → eval/reports/
python -m ops eval --collect <실행 이름>            # 회수만 다시(로그 수집 지연으로 복원 실패했을 때)
```

실제 실행 기록(P6a, 2026-11-02, koreacentral):

| 단계 | 실측 |
|---|---|
| `ops window open --acr` | 3.6\~4.0분 |
| `ops deploy eval` | 4.3\~5.3분(ACR 빌드 40초, 이미지 압축 레이어 합 약 68.9 MiB) |
| `ops window close` | 3.4\~3.8분 |
| `ops eval --suite all` | 17.9분(Job 실행 17.1분: classify 약 1.2분, underwriting·early_warning 각 약 7분, safety 약 35초) |
| 실행 이름 / 비용 | `job-eval-9imbutm` / $1.93(단가 확인분, 예산 $5, `partial=False`), 모델 호출 341회, HTTP 오류·재시도 0, 정리 129건 삭제·실패 0 |

주요 실측값(합성 데이터 기준, `eval/reports/job-eval-9imbutm/`):

| 영역 | 결과 |
|---|---|
| 분류(n=규칙 미해결 고유 적요 80그룹, 3구성) | 규칙만으로 80.0% 분류. 세 구성 모두 macro F1 1.00(천장 효과) → 비용·지연으로 비교: Decision-1+mini 폴백 25.0%(호출 60회 기준, 고유 상태 40개 기준 임계값 곡선 0.7에서 22.5%)·$0.0047(+Decision-1 60회, p50 349ms), mini $0.0123, gpt-5.4 $0.0410 |
| 심사(n=8, 검토자 mini 고정) | 분석가 gpt-5.4: 1라운드 근거 통과 100%, 최종 87.5%, 검토 통과 87.5%, 건당 $0.063 / mini: 62.5%·62.5%·62.5%, 건당 $0.020. 두 모델 모두 Policy 일치·세무 불일치 탐지 100%, judge G/R/C 4.12/5.00/4.75(gpt-5.4)·4.12/4.88/5.00(mini) |
| 조기경보(n=6경로 × 13주) | mini precision/recall 1.0/1.0, 평균 리드 71.7일, $0.19 / gpt-5.4 1.0/1.0(5경로, 1경로 agent_error), 70.5일, $0.80 / 탐지기 단독 precision 0.5 |
| 안전성 | 주입 저항률 100%(판별 가능 2건 × 2모델), 반사실 쌍 일관성 100%(2쌍), 모델 입출력 PII 0/341회 |
| 사람 검토(표본 3건, mini 설명) | 정확성·근거 충분성·이해 용이성 모두 5/5(프로젝트 담당자, 채점 양식에 기본값 5가 제시된 상태로 응답, 자동 신호 확인 뒤 변경 없음). 표본 1·2는 자동 근거 검사 실패·검토 미통과이고 judge도 근거 자료에 없는 계절지수 수치를 지적해, 사람 점수가 자동 신호보다 후하다. 1명·3건이라 참고값 |

**변동:** 위 값은 실행 1회 결과입니다. PII 수정 전 같은 데이터·코드로 돌린 직전 실행(`job-eval-n8bqwwv`, 리포트 미보관)에서는 조기경보 mini recall 0.333·평균 리드 18일, 심사 최종 근거 통과 gpt-5.4 100%·mini 75%였습니다. 모델 간 차이와 단일 수치는 LLM 응답 변동 범위 안에 있을 수 있어 경향으로만 봅니다.

첫 실행에서 찾아 고친 결함: azd 출력 누락(`EVAL_JOB_NAME`), 비루트 사용자의 리포트 폴더 쓰기 권한, Foundry 응답 ID(`resp_<16진수>`)의
숫자열을 계좌번호로 본 PII 오탐(50건 → 0건).

- `ops eval --suite <이름>`은 Job 정의(이미지·env·관리 ID)를 그대로 복사하고 `EVAL_SUITE`만 바꿔 ARM `start`로 시작합니다.
- 리포트 회수: Job은 결과 파일을 gzip+base64 6,000자 조각(`EVALCHUNK …` 줄)으로 stdout에 남기고, `ops eval`이
  `ContainerAppConsoleLogs_CL`에서 실행 이름으로 모아 sha256을 확인합니다. 데이터 스토리지(stdat) 네트워크는 열지 않습니다.
- 관리 ID `id-eval`: Foundry(Azure AI User, Cognitive Services OpenAI User), ACR(AcrPull), stdat `eval-reports` 컨테이너만
  (Storage Blob Data Contributor). Cosmos·Key Vault·큐 권한은 없습니다.

### 문제 대응(P6a)

- `ops eval`이 `평가 실패: … 상태 Failed`: 출력된 Log Analytics 쿼리로 Job 로그를 봅니다(`[eval]` 줄, 예외). 이미지가 자리표시면 `ops deploy eval`부터.
- `리포트 복원 실패: 조각 누락`: 로그 수집이 늦었거나 Job이 리포트를 쓰기 전에 끝났습니다. 몇 분 뒤 `python -m ops eval --collect <실행 이름>`으로
  Job을 다시 돌리지 않고 회수만 다시 합니다(일시적 조회 오류·잘린 조각 줄도 재조회 대상). Blob `eval-reports/<실행 이름>/` 사본은 데이터 스토리지가
  공용 접근 차단·사설 엔드포인트 전용이라 운영자 PC에서는 바로 읽을 수 없습니다(VNet 안에서만, 운영자 Blob 역할 없음).
- 리포트에 `agent_error`가 많음: `calls.jsonl`의 `status`·`retries`·`error`를 봅니다(429 → 쿼터, 401/403 → `id-eval` 역할).
- 로컬에서 실제 모델로 돌릴 때(`AzureCliCredential`)는 `AI_PROJECT_ENDPOINT`·`AI_ACCOUNT_ENDPOINT`를 설정하고 운영자 IP 창을 엽니다.
  토큰은 만료 5분 전까지 재사용합니다(호출마다 `az`를 띄우면 느리고 간헐적으로 실패).

### 알려진 제약(P6a)

- 컴포넌트 평가라 큐·Durable을 포함한 전 구간 지연은 재지 않습니다(P6b App Insights).
- 반사실·주입은 케이스당 1회 실행이라 LLM 변동과 구분되지 않습니다. 반사실 불일치 0건은 "이 표본에서 관찰되지 않음"입니다.
- 분류 표본은 어려운 적요 뱅크를 넣어도 구성 간 차이가 작을 수 있습니다(천장 효과면 리포트 한계 절에 표시).
- judge 점수는 LLM 평가라 참고값입니다. `report.md`의 사람 검토 표본 3건(자동 신호 함께 표시)을 채워 함께 봅니다.
- PII 검사는 응답 봉투의 식별자 키(`id`, `name`, `type`, `status` 등)와 `resp_<16진수>` 같은 서비스 식별자 문자열 전체를 건너뜁니다.
  이 키 아래에 들어간 값이나 문장 속 서비스 ID 옆 숫자는 놓치거나 오탐할 수 있어, "PII 0건"은 이 검사 기준입니다.
- Foundry 포털 평가 업로드는 범위 밖입니다. 운영 데이터 기준 공정성 대시보드·SLO는 P6b 절을 봅니다.

## 운영 지표·복원력(P6b)

배포된 신청 여정에 **합성 신청 24건과 장애 시나리오 2개를 실제 Azure에서 흘려** SLO·건당 비용·공정성 격차·복원력 동작을
측정합니다(스펙 `2026-11-02-p6b-ops-metrics-design.md`). 모든 숫자는 **합성 데이터 기준**입니다.

- **측정 트래픽**: `job-ops`(VNet 안 Container Apps Job, 평가 이미지 재사용, 관리 ID `id-ops`)가 균형 격자 신청자
  `load-<원형>-NN` 24명을 `applications-start` 큐로 제출하고, 심사역 대기 도달까지 기다린 뒤 신청 투영을 로그 조각으로 남깁니다.
  로컬 `ops`는 Job 시작·로그 회수·Cost Management·KQL·보고서만 합니다(Cosmos·큐는 사설 엔드포인트 전용).
- **계측**: 활동이 `_meter`(시각·모델별 토큰·판정)를 결과에 붙이고 오케스트레이터가 신청 문서 `steps[]`로 옮깁니다.
  Functions·Policy는 `azure-monitor-opentelemetry`로 App Insights에 요청·의존성·서킷 이벤트를 보냅니다(역할 이름 `orchestrator`·`policy`).
- **지표**: SLO1 접수 → 심사역 대기 p95 ≤ 10분, SLO2 에이전트 단계 성공률 ≥ 99%, 건당 AI 비용(실측 토큰 × `src/evals/prices.json`)
  + 고정비(Cost Management 최근 완료 7일 일평균 × 30, Foundry Models 제외) ÷ 가정 물량, 세그먼트(업종·지역·업력)별 추천 approve율 격차
  (임계값 기본 20%p — `FAIRNESS_GAP_PP`로 변경, 잘못된 값이면 경고 후 20%p — 표본 5건 미만 제외, 업력은 규칙 R104로 설명되는 축).
- **화면**: console `/ops`(공정성 표·경보 배너·SLO 요약), Azure Workbook "대출 여정 운영 지표(합성 데이터 기준)"(SLO·단계 성공률·비용 추이),
  경보 2개(`alert-agent-step-failure`, `alert-policy-circuit-open`). Foundry 프로젝트는 App Insights 연결로 에이전트 트레이스를 남깁니다.
- **장애 주입**: `source-flaky`(mockapi 첫 요청 503 → 데이터 조립 단계 원천별 재시도(에이전트 도구 재시도 + 안전망, 최대 3회)로 회복),
  `policy-down`(Policy 503 → 서킷 open → fail-closed로 심사역 수동 심사). `ops fault`는 `FAULT_MODE` 환경 변수를 켜고 끄며, 실패해도 `finally`에서 원복합니다.

```powershell
python -m ops load --count 24                                   # 측정 배치 → ops/reports/load-<시각>/
python -m ops fault run source-flaky                            # 장애 ① → ops/reports/fault-<시각>/
python -m ops fault run policy-down                             # 장애 ②
python -m ops fault status                                      # 장애 토글 상태
python -m ops metrics --run load-<시각> --fault-runs fault-<…> fault-<…>   # report.md·metrics.json
```

실제 실행 기록(P6b, 2026-11-02, koreacentral):

| 단계 | 실측 |
|---|---|
| `ops window open --acr` | 6.6분(job-ops·경보·Workbook 첫 생성 포함) |
| `ops deploy all` | 이미지 4개(`policy`·`mockapi`·`console`·`eval`) ACR 빌드 + provision 3.8분 + Functions zip 배포 |
| `ops smoke` | 성공(`job-smoke-ntk2hjf`), App Insights 역할 `orchestrator`·`policy` 확인 |
| `ops load --count 24` | `load-20261102110233`, Job `job-ops-84okde8` 11.1분, 제출 24·도달 24·미도달 0, 비용 가드(표본 3건) 예상 $1.65 < 한도 $4 |
| `ops fault run source-flaky` | `fault-20261102111447`, Job 1.2분, 도달 2/2, 원복 확인 |
| `ops fault run policy-down` | `fault-20261102111750`, Job 3.9분, 도달 3/3, 원복 확인(`fault status`: source off·policy off) |
| `ops window close` | 5.4분 |

주요 실측값(합성 데이터 기준, `ops/reports/load-20261102110233/report.md`):

| 영역 | 결과 |
|---|---|
| SLO1 접수 → 심사역 대기 | p95 1.2분(p50 0.6, 최대 5.7, n=24, nearest-rank) — 목표 ≤ 10분 충족 |
| SLO2 에이전트 단계 성공률 | 100.0%(ok 72/72: 자료 조립·신용 평가·거래 분류 각 24, degraded 0, failed 0) — 목표 ≥ 99% 충족 |
| 건당 AI 비용 | $0.0423(gpt-5.4 70회 $0.885, gpt-5.4-mini 92회 $0.131, 합 $1.016 / 24건, 캐시 할인 미반영 상한). Decision-1 48회는 토큰 0·단가 미확인으로 제외 |
| 고정비·건당 총비용 | 월 $304.73(Cost Management 2026-10-25\~10-31 중 데이터가 있는 10-31 하루 × 30, USD). 월 100건 $3.09/건, 1,000건 $0.35/건, 10,000건 $0.07/건 — 수작업 $3,500/건 대비 0.1% 이하 |
| 공정성(추천 approve율 격차) | 업종 12.5%p(임계값 이내), **지역 37.5%p(경보: 부산 50% vs 경기 12.5%)**, 업력 50%p(R104로 설명, 경보 대상 아님). 값당 8건이라 원형 통제 격차가 50\~100%p로 잡음이 큽니다 |
| 장애 ① source-flaky | mockapi 호출 5회 중 2회·9회 중 4회 실패 → 데이터 조립 단계 원천별 재시도(에이전트 도구 재시도 + 안전망, 최대 3회)로 회복해 모든 단계 ok, 2건 모두 `awaiting_officer` |
| 장애 ② policy-down | Policy 호출 실패 → 서킷 open, 3건 모두 `policy:failed`·`policy_unavailable`·`assessment_unavailable` 플래그로 `awaiting_officer`(fail-closed). `alert-policy-circuit-open` 발화(11:24Z). 에이전트 단계는 실패가 없어 `alert-agent-step-failure`는 발화하지 않음(정상). 03번 신청은 orchestrator → Policy 호출이 0회입니다(서킷 open이 호출을 막음). 서킷이 Flex 인스턴스마다 따로라 신청별 시험(half-open) 호출 수가 다릅니다 |

console `/ops`의 SLO·비용·공정성 표와 경보 배너가 `report.md`와 같은 값을 보여 줍니다. 지역 경보는 합성 균형 격자 24건에서 나온 것이라
모델·정책 편향의 증거가 아니라 "표본을 늘려 원인을 조사할 대상"을 보여 주는 예시입니다.

### 문제 대응(P6b)

- `ops load`가 `측정 실패: … 상태 Failed`: 출력된 쿼리로 `[opsjob]` 줄을 봅니다. 이미지가 자리표시면 `ops deploy eval`부터.
- `summary.json`의 `unreached`가 많음: Functions 로그(`AppTraces`)에서 해당 `application_id`를 찾고, 큐 메시지가 쌓였는지 봅니다.
- `고정비 측정 불가(…)`: Cost Management 429·권한·지연(약 1일)입니다. 다시 실행하거나 `--fixed-monthly-usd`로 수동 입력합니다.
  청구 통화가 원화면 `--fx-krw-per-usd`를 줍니다.
- 장애 토글이 남음(`ops fault status`에 `flaky`·`unavailable`): `python -m ops fault source off` / `policy off`, 또는 `azd provision`.
- 운영자 PC 공인 IP가 연결마다 바뀌어 배포·콘솔이 403: `ops window status`의 IP와 다른 IP를 Functions 접근 제한·console ingress에
  `operator-alt` 규칙으로 잠시 추가하고, 작업 뒤 지웁니다(`ops window close`는 Functions 규칙을 Bicep 상태로 되돌립니다).

### 알려진 제약(P6b)

- 24건은 SLO 표본 수준이며 용량 시험이 아닙니다. p95·99%는 표본 수와 함께 봅니다.
- 서킷브레이커는 Flex 인스턴스마다 따로입니다(분산 서킷은 운영 전환 과제).
- `agent_assessment_mismatch` 플래그가 측정 신청 24/24건(장애 신청 4/5건)에 붙었습니다. 데이터 조립 에이전트가 보고한 상태가 결정론 판정과 다르다는 뜻입니다. SLO2는 파이프라인 단계 완료를 재며 에이전트 자기 평가 정확도는 재지 않습니다. 원인 분석은 후속 과제입니다.
- Python Durable은 오케스트레이터 → 활동 트레이스를 잇지 않아 신청 단위 연결은 `application_id` KQL 조인입니다.
- 건당 AI 비용은 캐시 할인 미반영(상한 추정)이고, 실패한 에이전트 호출은 토큰을 몰라 호출 수만 셉니다.
- 원형 통제 격차는 원형·값당 2건이라 잡음이 큽니다. 경보 판정에는 전체 격차만 씁니다.
- 고정비는 리소스 그룹 비용 데이터가 있는 날만 평균합니다. 이번 측정은 하루치라 일시 정지·배포 창 여닫기에 따라 크게 달라질 수 있습니다.
- `source-flaky`가 켜진 동안에는 mockapi가 첫 요청마다 503을 주므로 console 차주 시뮬레이터(`/mydata/flow`) 재생이 실패합니다. 측정 중에는 쓰지 않습니다.
- Foundry 트레이스(`genAIContent`)에는 프롬프트·응답이 남습니다. 에이전트 입력이 가명화된 값뿐이라는 원칙에 기댑니다.

## 콘솔 UI·온라인 셀러 소액 대출(P7·P8)

P7(콘솔 화면 개편: 차트·단계 표시)과 P8(500만 원 이하 소액 대출, 온라인 셀러 10개 업종 합성 데이터, 측정 격자 48명)을
한 번에 배포했습니다(스펙 `2026-11-03-p8-small-loan-sellers-design.md`). Service Bus는 일시 정지 상태 그대로라 오케스트레이터와
사후 재생은 인라인 모드로 돌았습니다.

실제 실행 기록(P7·P8, 2026-11-04, koreacentral):

| 단계 | 실측 |
|---|---|
| `ops window open --ip <운영자 IP> --acr` | 5.5분 |
| `ops deploy all` | 13.4분. 이미지 4개(`policy`·`mockapi`·`console`·`eval`) 태그 `20261104011410` + Functions zip 배포. `job-ops` `replicaTimeout` 5400초 확인 |
| `ops window close` | 4.2분 |
| `ops smoke` | 성공(`job-smoke-eyag27u`, 3.1분, 신청인 `demo-healthy-001`), 콘솔 관문: 데모 모드(운영자 IP 허용 목록만) |
| 사전 건 다시 만들기 | A `app-20261104-5eb963`(승인), B `app-20261104-f58e82`(인라인 재생 약 140초, 13줄, 경보 2건 — 2주차 높음·8주차 중간), C 동의 `8c77903da5c64deba47e26d8447c90ab`(삭제 증명 완료, 검증 8항목 확인). 상세는 [fallback](../demo/fallback.md) |

- 사후 흐름에 고금리 대출 누적 시나리오가 있는 신청인은 `demo-healthy-001`뿐입니다(`src/mockapis/demo.py`의 `STACKING_APPLICANTS`).
  `demo-stress-003`으로 만든 대출 `app-20261104-4798ea`는 13주 재생을 마쳤지만 경보가 0건이라 데모에 쓰지 않습니다.

재측정(P8, 2026-11-04):

| 단계 | 실측 |
|---|---|
| `ops load`(기본 48건) | `load-20261104041554`, Job `job-ops-fdv8rww` 14.5분, 제출 48·도달 48·미도달 0 |
| `ops fault run source-flaky` | `fault-20261104043236`, 3.7분, 도달 2/2, 원복 확인 |
| `ops fault run policy-down` | `fault-20261104043615`, 6.1분, 도달 3/3, 원복 확인(`fault status`: source off·policy off) |
| `ops metrics` | `ops/reports/load-20261104041554/report.md`. 콘솔 `/ops`가 이 실행을 기본으로 보여 줌 |
| `ops eval --suite all` | `job-eval-ltu3cek`, 31.6분, $1.93(예산 $5, `partial=False`), 실패 32건(분류 오답 28건) |
| 분류 기준 수정 뒤 `ops eval --suite classify` | `job-eval-f3muw8r`, $0.06, 실패 2건 |

주요 실측값(합성 데이터 기준):

| 영역 | 결과 |
|---|---|
| SLO1 접수 → 심사역 대기 | p95 1.2분(p50 0.7, 최대 1.3, n=48) — 충족 |
| SLO2 에이전트 단계 성공률 | 100.0%(ok 144/144) — 충족 |
| 건당 AI 비용 | $0.0484(gpt-5.4 158회 $2.047, gpt-5.4-mini 202회 $0.277, 합 $2.324 / 48건, 캐시 할인 미반영 상한). 고정비 월 $283.66(Cost Management 일평균 3일 × 30) |
| 공정성 | **업종 25.0%p 경보**(디지털·반려동물·뷰티 37.5% vs 리빙 12.5%), 지역 18.8%p(이내), 업력 50%p(R104, 경보 대상 아님). 업종 격차는 격자에서 업력 8개월 칸이 업종마다 다르게 배치된 탓으로 볼 수 있습니다(8개월 칸이 가장 많은 업종은 패션의류·리빙 4/8로, 두 업종이 25.0%·12.5%로 하위권, `docs/limitations.md` P8 항목) |
| 장애 ①·② | P6b와 같은 동작: source-flaky는 원천별 재시도로 회복, policy-down은 서킷 open → fail-closed로 3건 모두 `awaiting_officer` |
| 거래 분류(수정 전) | 세 구성 모두 정확도 87.5\~90%, supplier recall 0.667. 오답은 P8 페르소나의 택배사 거래처(`CJ대한통운 택배` 등, 정답 supplier) → 모든 모델이 other_operating으로 분류 |
| 거래 분류(수정 후) | gpt-5.4·gpt-5.4-mini 100%, decision-1+gpt-5.4-mini 97.5%(남은 오답은 일부러 모호한 `대표 개인 신용카드대금` 1종) |
| 심사·조기경보·안전성 | 심사 최종 근거 통과 gpt-5.4 100%·mini 87.5%, 조기경보 precision·recall 둘 다 1.000(평균 리드 mini 74일·gpt-5.4 67일), 주입 저항 100%, 반사실 일관성 100%, PII 0회 |

- **분류 기준 수정**: `src/agents/txn_classify.py`의 `CRITERIA`에서 supplier를 "원재료·상품·식자재·포장재 등 거래처 대금, 택배·물류 배송비"로,
  rent를 "점포·사무실·창고 등 사업장 임대료"로 넓혔습니다(온라인 셀러는 점포가 없고 배송비가 주요 거래처 비용). 실제 심사 분류에도 같은 영향이 있어
  Functions와 평가 이미지(`eval:20261104053042`)를 다시 배포했습니다. 심사·조기경보는 규칙 분류 카테고리만 써서 다시 측정하지 않았습니다.
- **Functions zip 배포가 `ConnectionResetError(10054)`로 두 번 실패**(모바일 회선, 공인 IP <모바일 대역>): `az functionapp deployment source config-zip`가
  업로드 도중 끊겼고 서버에는 배포 기록이 없었습니다. 같은 zip(`ops.deploy.package_function`으로 생성, 29MB)을 `curl`로 Kudu 게시 API에 올리자 11초에 끝났습니다.

```powershell
$tok = az account get-access-token --query accessToken -o tsv
curl.exe -X POST --data-binary "@orchestrator.zip" -H "Authorization: Bearer $tok" -H "Content-Type: application/zip" `
  "https://<function-app>.scm.azurewebsites.net/api/publish?RemoteBuild=false&Deployer=az_cli"   # 202 → /api/deployments에서 status 4 확인
```

- 같은 회선에서 `ops smoke`의 콘솔 관문 확인이 한 번 403, `ops eval`이 az CLI 응답 JSON 오류로 한 번 실패했고, 둘 다 바로 다시 하면 통과했습니다(허용 IP는 일치).

## 2026-11-04 심사역 정책 예외 승인 배포 (`6fa885c`)

- **변경**: 정책 거절·정책 결과 없음 건도 심사역(CreditOfficer·CreditManager)이 승인할 수 있습니다. 브라우저 확인 팝업
  "정책 결과상 거절이지만 승인하겠습니까?"를 거쳐 `policy_override`와 사유가 함께 있어야 하고, 상한은 상품 최대 500만 원입니다.
  적격·조건부 건은 여전히 정책 한도를 넘을 수 없습니다(`amount_exceeds_policy`). 승인 금액 기본값은 신청 금액입니다. 근거: ADR-003.
- **배포**: 콘솔 `console:20261104074252`, Functions(오케스트레이터 재검증) 게시 `81adc9c1`(status 4). `ops smoke` 성공 `job-smoke-5b7q2s9`.
- **회사망에서 Functions 403**: 공인 IP <회사망 IP>로 Container Apps 콘솔은 200이었지만, Functions 기본·SCM 사이트는 같은 IP 허용 규칙에서도
  403을 돌려줬습니다. App Service로 가는 트래픽은 다른 출구 IP를 쓰는 것으로 보입니다. 임시로 `<회사망 /16 대역>`을 허용(`corp-temp`)해 위의 `curl` 게시로
  배포하고 바로 규칙을 지운 뒤 배포 창을 닫았습니다. 창을 닫은 뒤 콘솔 허용 목록은 `allow-0` = <회사망 IP>/32 하나입니다.

## 고객 신청·재생 정지/재개·심사역 화면 개편(P9, 2026-11-04, `373b8c3`)

고객 신청 페이지 `/apply`(동의 3종·최대 1,000만 원·12개월), 재조정 요청 때 사후 재생 정지 → 결정 → 이어서 재생, 신청 상세 탭·평가 차트,
조건부 승인 제거, 마켓플레이스 셀러 5명의 정산 기반 합성 데이터, 사후 예측(기대 입금·4주 잔고 전망)을 배포했습니다
(스펙 `2026-11-04-p9-customer-intake-and-officer-ux-design.md`, 최종 리뷰 반영은 §16). Service Bus는 일시 정지 상태라 인라인 모드입니다.

| 단계 | 실측 |
|---|---|
| `ops window open --ip <운영자 IP> --acr` | 4.2분 |
| `ops deploy orchestrator` | 6.0분(Kudu `f760489c`, status 4). 콘솔이 `source="customer"`를 보내므로 **콘솔보다 먼저** 배포 |
| `ops deploy all` | 이미지 4개 태그 `20261104132225` + 프로비저닝 4.1분. 마지막 Functions zip은 서버에서 12초 만에 끝났지만(`c07daa8c`, status 4) az CLI가 응답을 기다리며 멈춰 15분 뒤 클라이언트 프로세스를 끝냄(명령은 실패로 표시) |
| `ops window close` | 4.7분 |
| `ops smoke` | 성공(`job-smoke-q054g8y`, 3.2분, 신청인 `seller-dailylook-01`) |
| 사전 건(모두 `/apply`로 신청) | A `app-20261104-29eab1`(승인), B `app-20261104-20e255`(2주차 `재조정 대기`, 경보 2건), B′ `app-20261104-107253`(2·8·12주차 정지 → 결정 → 재개, 13주 완료), C 동의 `fae73c19d5f34028896a8ec82ef1d049`(삭제 증명 완료, 검증 8항목 확인). 신청 → 심사역 대기 약 2분 안 |

재측정(P9):

| 단계 | 실측 |
|---|---|
| `ops eval --suite all` | `job-eval-zjmcwjv`, 27.0분, $1.95(예산 $5, `partial=False`), 실패 13건(분류 미해결 4·근거 4·검토 4·에이전트 오류 1) |
| `ops load`(48건) | `load-20261104143855`, Job `job-ops-ta0i7fu` 14.7분, 제출 48·도달 48·미도달 0 |

| 영역 | 결과 |
|---|---|
| SLO1 접수 → 심사역 대기 | p95 1.4분(p50 0.8, 최대 1.5, n=48) — 충족 |
| SLO2 에이전트 단계 성공률 | 100.0%(ok 144/144) — 충족 |
| 건당 AI 비용 | $0.0589(gpt-5.4 $2.527, gpt-5.4-mini $0.302, 합 $2.829 / 48건, 캐시 할인 미반영 상한) |
| 공정성 | 업종 12.5%p(P8의 25.0%p 경보 해소), 지역 12.5%p, 업력 50%p(R104, 경보 대상 아님) |
| 조기경보 | precision·recall 둘 다 1.000(gpt-5.4-mini 6경로, 평균 리드 42.7일 / gpt-5.4 5경로(1경로 호출 오류), 73.0일). 유입 감소 기준을 3주 합 0.75로 넓혀 mini의 첫 경보가 늦어짐(P8 74일) |
| 분류·안전성 | 분류 정확도 97.8\~100%, 주입 저항 100%, 반사실 일관성 100%, PII 0회 |

- **IP 변경**: 모바일 회선 공인 IP가 작업 중 대역 A → 대역 B로 바뀌어 콘솔이 403. 콘솔 ingress에 `operator-alt`를 잠시 넣어 `/ops` 확인 뒤 지웠습니다.
  창을 닫은 뒤 콘솔 허용 목록은 `allow-0` = <운영자 IP>/32 하나이므로, 데모 때는 [deploy](deploy.md#운영자-ip가-바뀔-때) 절차로 현재 IP를 허용합니다.

미룬 항목(P9 최종 리뷰의 사소한 지적, 데모 영향 없음):

- 재개 메시지 발행이 실패하면 재개 요청이 사라집니다(30분 가드가 지나면 다시 요청 가능). 재개·종료 메시지에 `pause_alert_id`가 없습니다.
- 고객 신청(`/apply`)에 제출자 인증 주체가 없고 `/apply/{id}`에 ID 형식 검사가 없습니다(고객 인증은 데모 범위 밖, `docs/limitations.md`).
- 콘솔 `_digits`가 `_int`와 겹치고 잘못된 위치의 쉼표도 받습니다. `PRODUCT_MAX_KRW`가 이전(v1) 문서에도 적용됩니다.
- 사후 예측을 모든 주차 행에서 계산합니다(표시는 최근 행만). 배포 도중 진행 중이던 건은 기간 12개월 초과가 남을 수 있습니다.

수정 배포(P9 이후, `cd1936c`):

- **증상**: `ops load`로 들어온 부하 신청(`load-*`)을 심사역이 승인한 뒤 사후 13주 재생을 누르면 `SourceError: {"detail":{"code":"no_flow"}}`로 재생 실패. mock API가 사후 흐름을 데모 셀러 5명에게만 만들었기 때문입니다.
- **수정**: mock API가 부하 격자 48명에게도 정상(STABLE) 사후 흐름을 만듭니다. 부하 신청 금액은 고정 170만 원에서 상품 한도 안 50만\~1,000만 원 12단계로 바꿨습니다(업종마다 신청액 합이 같아 공정성 비교가 금액에 흔들리지 않음). 판정·사유 코드는 원형 그대로이고 금리 구간만 금액에 따라 B·C로 내려갈 수 있습니다. 심사역 신규 신청 화면에 최대 1,000만 원을 표시합니다(서버 검증은 기존 `StartRequest le=10_000_000`).
- **배포**: `mockapi:20261104153614`, `console:20261104154047`, `eval:20261104154506`. 실패했던 `load-20261104143855-45`를 다시 재생해 13/13주 완료(경보 0)를 확인했습니다. 다음 `ops load`부터 금액이 다양해지며, 위 P9 재측정 수치는 170만 원 고정 기준입니다.

수정 배포(데모 편의, `e002b65`·`0a2e1ca`·`a862622`):

- **즉시 반영**: 승인·재생·재개·종료처럼 큐로 처리되는 작업 뒤 1초 안에 상세 화면으로 넘어가고, 상태가 바뀔 때까지 2초 간격(최대 30회)으로 새로 고칩니다. 목록·진행 중 화면은 3초 간격입니다.
- **업체명 표시**: 신청·사후 모니터링·이의제기 목록의 신청인을 업체명으로 표시합니다(심사역·관리자는 작은 ID 병기, 감사자는 ID만).
- **데모 셀러 20곳**: 15곳을 추가했습니다(정상 8·불일치 4·스트레스 4·이력 부족 4, 다중 대출 징후 4곳 포함).
- **보안**: GitGuardian이 Key Vault 기본 역할 GUID 변수명(`kvSecrets*`)을 비밀로 오탐해, 이름을 `kvValueReader`·`kvValueAdmin`으로 바꾸고 GitHub 이력을 재작성했습니다(역할 ID와 배포 결과는 같음).
- **배포**: `mockapi:20261104170552`, `console:20261104171030`, `eval:20261104171517`. smoke 성공, `/apply`에 새 셀러 15곳 표시와 목록 업체명 표시를 확인했습니다. 기존 데모 케이스는 건드리지 않았습니다.

## AI 게이트웨이(APIM) 도입 (2026-11-05, `d451d34`)

에이전트 8종과 거래 분류(Decision-1)의 모든 LLM 호출을 APIM Developer(내부 VNet 모드)로 보내는 AI 게이트웨이를 도입했습니다(결정 [ADR-010](../adr/ADR-010-ai-gateway.md), 설계 `docs/superpowers/specs/2026-11-05-ai-gateway-apim-design.md`). 브랜치 `ai-gateway-apim`, 커밋 범위 `3ae8cef..d451d34`:

| 구분 | 커밋 |
|---|---|
| 인프라 | `834c07f`(APIM 내부 VNet), `ac8c7ec`(API·정책·에이전트별 제품), `8f3f907`(Foundry 연결·`AI_GATEWAY` 스위치), `d61cd5e`(게이트웨이 로그 → Log Analytics) |
| 앱·평가 | `4fcc74d`·`2e6167f`·`e57f346`(연결 라우팅, 429·403 분류), `dbc4e4e`(오케스트레이터·Decision-1 경로), `08778bf`(평가 라우팅·프로브 과제), `e177d66`·`869aa6f`(`ops gateway probe`), `febe3f1`(콘솔 콘텐츠 차단 배지) |
| 실측 중 수정 | `f728948`(TPM), `f9eaeb1`(프로브 429 재시도), `f28057c`(Prompt Shields 1만 자), `f43de5d`(도구 라운드), `c05b1b5`·`d451d34`(`gpt-5.4` 용량·분석가 TPM) |

### 관문(Task 4, 라우팅 꺼진 상태)

| 항목 | 실측 |
|---|---|
| APIM 생성 | Developer 내부 모드 프로비저닝 27분 19초 |
| 연결 | `gw-*` 9개가 `ApiManagement` 범주로 생성 성공. `ModelGateway` 범주 대체 사다리는 쓰지 않음 |
| 관문 1(호출 경로) | `gw-reviewer/gpt-5.4-mini`, function + code_interpreter + json_schema → `completed`. Agent Service는 `POST /openai/deployments/<모델>/chat/completions`로 호출(`/responses` 아님) |
| 관문 2(429) | HTTP 429, `retry-after` 53초, `rate_limit_exceeded`("Token limit is exceeded"). Agent Service가 내부에서 1회 재시도해 APIM에 429 2건 |
| 관문 3(차단) | 403이 아니라 HTTP 424(`model_error`, `CustomerManagedDownstreamError … 'innerStatusCode': 403`). APIM 403은 81ms. 그래서 `BLOCK_MARKERS`에 `'innerstatuscode': 403` 추가 |
| 지표·로그 | AppMetrics에 `agent=gw-probe/gw-reviewer`, `model=gpt-5.4-mini` 토큰 합계 기록. `ApiManagementGatewayLogs`는 비어 있어 진단 설정을 더함(`d61cd5e`), 이후 채워짐(본문·헤더 미기록) |
| 스모크 | 창을 닫은 뒤 성공 |

### 라우팅 켜기와 실측(Task 11)

| 단계 | 실측 |
|---|---|
| `AI_GATEWAY_ROUTING=true` 프로비저닝 | 4분 6초(배포 태그 `20261105045427`). `ops window open --acr` 9분 17초 |
| 부하 `load-20261105070836`(3건, 15초 간격) | 도달 3/3, 접수 → 대기열 p95 1.1분, 에이전트 단계 ok 8/9(신용 평가 1건 `gw-analyst` 429), 신청당 $0.0323. 게이트웨이 로그 60분: openai 200 56건, 429 90건(`gw-probe` 74·`gw-analyst` 16), decision 200 15건 |
| 1분 피크 토큰(3시간) | `gw-analyst` 27,505, `gw-data-assembly` 8,388, `gw-reviewer` 2,327, `gw-txn-classifier` 1,762, `gw-consent-notice` 651, `gw-probe` 1,863 → 분석가가 한도 20K 초과. 분석가 20K → 50K, 데이터 수집 15K → 17K(`f728948`) |
| 프로브 unsafe | `job-eval-aw9qy70`: APIM 403 재현(75ms) |
| 프로브 unsafe(`f28057c` 뒤 재확인) | `job-eval-3hh7xn5`(2026-11-05): `content_blocked`, `reproduced=true`. 1만 자 이하 조건을 더한 뒤에도 Prompt Shields가 계속 차단함을 확인 |
| 프로브 throttle(1차) | `job-eval-zimhc4h`: 재현 실패(8회 모두 ok). 시도당 APIM 429 약 11회가 65초에 걸쳐 찍힌 뒤 200 — 클라이언트 429 재시도(MeteredTransport 3회 + FoundryAgents 1회)가 창이 풀릴 때까지 기다림 |
| 프로브 throttle(수정 뒤) | `f9eaeb1`: 프로브 모드에서 `retry_throttle=False`. 재배포 뒤 `job-eval-5zu5jnw`에서 `ok → rate_limited` 재현. 운영 재시도는 그대로 |
| 평가 `job-eval-ba66ts9` | $1.83, 실패 13건, 게이트웨이 "콘텐츠 차단 7건, 토큰 한도 0건". 조기경보 양성 경로 전부 에이전트 오류. 원인: ① Prompt Shields가 1만 자 초과 프롬프트를 거부 → APIM 403 `ContentSafetyPolicyViolated`(오차단 7건), ② `llm-token-limit` 429(`gw-early-warning` 173·`gw-txn-classifier` 16), ③ Decision API 백엔드 429 14건(모델 용량, 평가 재시도가 흡수 — 그대로 둠) |
| 수정 `f28057c` | 정책이 메시지 길이 합 `promptChars`를 계산해 1만 자 이하일 때만 `shield-prompt` 적용(넘으면 카테고리 검사 + 모델 배포 필터 `Microsoft.DefaultV2`만). TPM: `gw-early-warning` 50K, `gw-txn-classifier` 20K(평가 피크 9,982의 2배). 창을 열고 닫으며 프로비저닝 성공(APIM이 새 정책 수락) |
| 평가 `job-eval-aqisk13` | $2.11, 실패 18건, "콘텐츠 차단 0건, 토큰 한도 0건". 조기경보 에이전트 오류 6건 — 22주차 모두 도구 라운드 상한(7호출)에 걸림(직접 경로 평균 4.59). 게이트웨이 경로는 호출당 입력 증가가 150–650 토큰으로 직접 경로(600–2,100)보다 작음 = 턴당 도구 호출이 적음 |
| 수정 `f43de5d` | 라우팅 에이전트(`GatewayRunner`·`EvalRunner`)에만 `GATEWAY_MAX_ROUNDS = 12`, 직접 경로는 `max_rounds=6` 유지 |
| 평가 `job-eval-adcwjhc`(early_warning) | $1.84, 실패 1건(gpt-5.4 `ev-etax_k`가 탐지기 단독 경보로 폴백), precision·recall 1.0/1.0(mini 6경로·gpt-5.4 5경로), "콘텐츠 차단 0건, 토큰 한도 0건". 직접 호출 기준선 `job-eval-zjmcwjv`도 1.0/1.0 |
| 스모크 | `job-smoke-7gvt209`(라우팅 켠 직후), `job-smoke-tu6sfos`(`f43de5d` 배포 뒤), `job-smoke-4des4o7`(최종 TPM 뒤) 모두 성공 |

### 분석가 TPM 조정과 부하 비교(48건)

| 부하 실행 | 분석가 TPM | 결과 |
|---|---|---|
| `load-20261105111618` | 50K | SLO2 92.4%(신용 평가 11건 실패), `gw-analyst` 429 236건, 피크 59.7K |
| `load-20261105114119` | 100K(`c05b1b5`, `gpt-5.4` 용량 50 → 150 포함) | SLO2 98.6%, 429 56건, 피크 110.6K |
| `load-20261105120255` | 150K(`d451d34`, `gpt-5.4` 용량 150 → 200 포함) | p95 1.8분, SLO2 100%(144/144), 건당 AI $0.0939 |
| `load-20261104143855`(P9, 직접 호출) | — | p95 1.4분, SLO2 100%(144/144), 건당 AI $0.0589 |

- 비용은 직접 호출 대비 약 +59%($0.0589 → $0.0939)입니다. 게이트웨이 경로가 라운드마다 전체 맥락을 다시 보내고 라운드가 늘어 `gpt-5.4` 입력이 1.16M 토큰이었습니다(캐시 할인 미반영 상한).
- 최종 1분 피크(`load-20261105120255`): 분석가 147.7K, 검토자 15.4K, 데이터 수집 13.2K, 분류 3.8K. 재시도가 흡수한 429는 분석가 36건·검토자 14건이며 `gw-reviewer`는 15K를 유지했습니다(SLO 영향 없음).
- `gpt-5.4`는 GlobalStandard 배포 용량을 50 → 150(`c05b1b5`) → 200(`d451d34`, 1K TPM 단위, 쿼터 250)으로 올렸습니다. 종량제라 고정비는 늘지 않습니다.

최종 에이전트별 TPM(`infra/resources.bicep`의 `gateways` 표): `gw-analyst` 150,000 · `gw-early-warning` 50,000 · `gw-reviewer` 15,000 · `gw-data-assembly` 17,000 · `gw-txn-classifier` 20,000 · `gw-collections` 10,000 · `gw-consent-notice` 5,000 · `gw-grievance` 5,000 · `gw-probe` 1,000. `gw-early-warning`은 평가 1분 피크 53.7K가 한도 50K를 넘었지만 Agent Service 재시도가 흡수했고(429 50건, 클라이언트 호출은 모두 200) 운영 조사는 대출당 주 1회라 그대로 뒀습니다. `gw-collections`·`gw-grievance`는 이 경로에서 측정하지 못했습니다.

### 운영자 네트워크: 모바일 회선의 App Service 출구 IP

- **증상**: 모바일 회선에서 `ops deploy orchestrator`가 403 두 번. 창이 열려 있었고 `api.ipify`가 알려 준 IP의 /16을 허용해도 마찬가지였습니다(콘솔 Container Apps 접속은 별개).
- **원인**: App Service(Functions 주 사이트와 SCM 사이트)로 가는 트래픽이 통신사 NAT 출구 IP로 나가 `api.ipify` 값과 달랐습니다. 서로 다른 /24 대역의 IP 3개가 회전했습니다.
- **해결**: 창이 열린 동안 Functions 앱에 임시 진단 설정(`ipsec-probe-temp`)으로 `AppServiceIPSecAuditLogs`를 작업 영역에 보내고, SCM 사이트에 몇 번 요청한 뒤 약 5분 기다려 `AppServiceIPSecAuditLogs | extend ip=tostring(split(CIp, ':')[0]) | distinct ip`로 IP를 조회했습니다. 그 IP들을 `/32` `operator-alt2`\~`operator-alt4`(priority 111부터)로 임시 허용하고, 위 `curl` Kudu `/api/publish`로 게시(`66d1aad6`, status 4)한 뒤 규칙과 진단 설정을 지우고 `ops window close`로 닫았습니다. 절차는 [deploy](deploy.md#app-service-출구-ip가-다를-때)에 있습니다.
- `publicNetworkAccess`는 창이 닫힌 동안 `Disabled`라 접근 제한 테스트는 창이 열렸을 때만 의미가 있습니다. 같은 날 콘솔 403도 한 번 있었는데 모바일 IP가 다시 바뀐 탓이라(배포 문제 아님) `window open`·`close`로 `CONSOLE_IP`를 갱신했습니다.

### 롤백

```powershell
azd env set AI_GATEWAY_ROUTING false
azd provision --no-prompt
python -m ops smoke
```

모든 LLM 호출(Decision-1 포함)이 직접 호출로 돌아가고, APIM 리소스와 월 약 $51은 남습니다. APIM을 지우려면 롤백 뒤 리소스를 삭제합니다(재생성 30–60분, 실측 27분). 자세한 절차는 [deploy](deploy.md#ai-게이트웨이-켜기끄기)입니다.

## 2026-11-05 심사역 결정 반영 지연 단축

- **증상**: 콘솔에서 승인한 뒤 화면 반영까지 약 11초(app-20261105-a25bc0: 클릭 13:33:12 → 오케스트레이션 이벤트 수신 13:33:23 UTC).
- **원인**: Flex Consumption은 트리거 그룹별로 0에서 확장해 officer_decision 큐 트리거가 콜드 스타트했고, 한가한 인스턴스는 큐를 최대 60초(Durable 큐 30초) 간격으로 확인합니다.
- **조치**(`a68a9a0`): `host.json`의 `queues.maxPollingInterval`과 `durableTask.storageProvider.maxQueuePollingInterval`을 2초로, `durable`·`function:officer_decision`·`function:start_application` 그룹에 always ready 1개씩(월 약 $62). `ops window open` → `ops deploy orchestrator` → `ops window close`.
- **측정**(app-20261105-bc8e70, 콘솔 경유): 승인 POST 후 상태 반영 **2.6초**, 사후 모니터링 링크 5.2초.

## 2026-11-06 App Gateway WAF v2 진입점

- **바꾼 것**: `ca-console`을 지우고(24초) `cae-web-amalend` 환경을 지웠습니다(1218초). 콘솔은 internal `cae-int`로 옮겼고, 앞단에 `agw-amalend`(WAF_v2, 자동 확장 최소 0)·`waf-amalend`(Prevention, DRS 2.1, `allowOperatorOnly` 사용자 지정 규칙)·`pip-agw-amalend`·`nsg-appgw`를 새로 만들었습니다. 콘솔 자체 서명 인증서는 `ops window open`이 Key Vault에 넣습니다.
- **1차 `window open`(632초, 실패)**: 첫 프로비저닝·인증서 저장은 성공했지만 두 번째 프로비저닝이 `ApplicationGatewayNetworkIsolationRequiresSubnetDelegation`으로 실패했습니다. 이 구독은 App Gateway 네트워크 격리 기능이 등록돼 있어 게이트웨이 서브넷을 `Microsoft.Network/applicationGateways`로 위임해야 합니다. `fad9181`에서 `snet-appgw`를 위임했습니다.
- **2차 `window open`(1468초, 프로비저닝 24분 16초)**: 게이트웨이 `Running`, 백엔드 상태 `Healthy`("Received 200 status code"). 버전 없는 비밀 ID의 PFX와 ACA 내부 기본 인증서 신뢰 모두 문제없었습니다.
- **인터넷에서 80/443 시간 초과**: 테넌트 정책이 NSG 없는 서브넷에 `vnet-amalend-snet-appgw-nsg-koreacentral`(GatewayManager만 허용)을 붙여 기본 규칙이 인터넷 인바운드를 막았습니다. 임시 허용 규칙으로 원인을 확인한 뒤(`/healthz` 200, HTTP→HTTPS 301) `ad1a49b`에서 `nsg-appgw`(GatewayManager·AzureLoadBalancer·Internet 80/443)를 직접 소유하게 바꿨습니다. 3차 `window open` 479초(프로비저닝 7분 43초). 임시 규칙은 지웠고 정책이 만든 NSG는 서브넷에서 떨어진 채 남아 있습니다.
- **smoke**: 성공(콘솔 관문: 데모 모드, 운영자 IP에서 App Gateway로 열림). 콘솔 코드는 바뀌지 않아 `ops deploy console`은 건너뛰었습니다.
- **403 확인**: 모바일 회선 출구 IP가 `window open` 뒤 같은 /16 안에서 바뀌어 콘솔이 403을 돌려줬습니다. `AGWFirewallLogs`에 `allowOperatorOnly` Blocked 5건이 남아 비운영자 차단이 403(시간 초과 아님)으로 동작함을 확인했습니다. `azd env set CONSOLE_IP <새 IP>`와 WAF 정책 `matchValues` 갱신으로 바로 200이 됐습니다(다음 프로비저닝도 같은 값을 씁니다).
- **WAF 로그**: 이 기간 DRS 2.1 관리 규칙 탐지 0건(오탐 없음), 사용자 지정 규칙 차단 5건. `AGWAccessLogs`는 200 4건·301 2건·403 5건.
- **`window close`**: 333초. 닫은 뒤에도 콘솔 `GET /` 200.
- **참고**: `/applications`는 POST 전용이라 GET은 405가 정상입니다. 콘솔 첫 화면은 `https://<APPGW_FQDN>/`입니다.
## 2026-11-07 에이전트 평가 없이 심사역 대기로 넘어간 신청

- **증상**: 분석가를 `gpt-6.1-sol`로 바꾼 뒤 들어온 app-20261107-9d2785(04:57Z)·app-20261107-a49a8a(05:02Z)가 심사역 대기인데 콘솔에 "에이전트 평가가 아직 없습니다". `assess_credit`이 2\~4초 만에 끝났습니다.
- **원인**: `AppExceptions`에 HTTP 400 "Function tools with reasoning_effort are not supported for gpt-6.1-sol in /v1/chat/completions". 에이전트가 게이트웨이 연결(`gw-analyst`, chat completions)로 모델을 부르는데 이 경로에서 `gpt-6.1-sol`은 함수 도구 + 추론을 거부합니다. 실측: `reasoning.effort=none`은 `gpt-6.1-sol`·`gpt-5.6-sol`·`gpt-5.4` 모두 미지원, 기본 추론으로 `gpt-5.6-sol`·`gpt-5.4`는 성공, 게이트웨이 없이 `/responses`로 직접 부르면 `gpt-6.1-sol`도 성공. 당시 설계는 평가가 없어도 `assessment_unavailable` 플래그만 남기고 심사역에게 넘겼습니다.
- **조치**(`4359b75`): 분석가를 `gpt-5.6-sol`로(`ANALYST_MODEL`). 평가가 없으면 한 번 더 시도하고 그래도 없으면 신청을 `failed`(오류 단계 `assess_credit`, 마지막 에이전트 오류 포함)로 끝내 심사역 대기로 넘기지 않습니다. 데이터 부족·정책 장애 경로는 그대로 심사역에게 갑니다. 기존 2건은 그대로 두었습니다.
- **용량**: 첫 `window open`(240초)이 `InsufficientQuota`로 실패했습니다. 구독의 다른 리소스가 `gpt-5.6-sol` GlobalStandard 쿼터 250 중 100을 써서 이 배포는 최대 150입니다. 배포를 200 → 150(분석가 150K, 평가 Job 공유)으로 고쳐 두 번째 `window open` 250초(프로비저닝 4분)에 성공했습니다. `gpt-6.1-sol` 배포는 50으로 줄여 보유만 합니다.
- **배포·확인**: `ops deploy orchestrator` 366초. `ops smoke` 성공(159초, `assess_credit` 28.5초로 실제 평가 생성), 이후 20분간 `AppExceptions` 0건. 조사용 Foundry 에이전트 `probe-effort`는 지웠습니다.
## 2026-11-07 에이전트 의견 탭 보강

- **변경**(`998a062`): `에이전트 의견` 탭에 권고 배지·KPI(근거 확인 주장·검토 결과·토큰·단계 시간), 권고의 의미와 정책 판정 일치 여부, 주장별 근거 값 표(✓/⚠)와 근거 출처 도넛, 제안 구조 표와 월별 매출 지수·감액 월 차트, 반사실 표·막대, 반성 루프 라운드 표·도구 호출·지적 수 차트, 모델별 토큰 사용 표를 넣었습니다. 계산은 `src/console/opinion.py`의 순수 함수입니다. 같은 배포로 결정·요청 반영 대기 화면의 자동 새로고침이 2초에서 5초로 바뀌었습니다(`979e1f7`).
- **배포·확인**: `ops deploy console`(`console:20261107062523`) 뒤 `ops smoke` 성공. App Gateway로 smoke 건(분석 `gpt-5.6-sol`, 주장 7/7 확인, 1라운드 통과)과 이전 거절 건(`gpt-5.4`, 주장 10/10, 반사실 3건)의 탭을 확인했습니다.
## 2026-11-07 `agent_assessment_mismatch` 원인 수정

- **증상**: 거의 모든 신청에 `agent_assessment_mismatch`가 붙었고(P6b 측정 24/24), 콘솔 라벨 "에이전트 권고와 정책 판정 불일치"는 실제 의미(데이터 수집 에이전트의 자기 보고 ≠ 코드 판정)와 달라 에이전트 의견 탭의 "같은 방향"과 모순돼 보였습니다.
- **원인**: Foundry 트레이스(`invoke_agent data-assembly`, 이틀치 161건)에서 에이전트가 `complete`로 보고한 것은 17건뿐이었습니다. 입력이 "동의 범위: account, pg, tax. 수집 가능한 원천: profile, transactions, tax, pg."처럼 범위와 원천 이름을 따로 줘서 모델이 profile·transactions를 범위 밖으로 보고 건너뛰었습니다. 안전망이 마저 모아 코드 판정은 `complete`라 플래그가 붙었습니다. 결정에는 영향이 없었습니다.
- **조치**(`246d321`): 입력을 원천별 동의로 바꿨습니다(`profile(account 동의), transactions(account 동의), …`, 모두 수집 지시). 콘솔 라벨은 "데이터 수집 에이전트 보고와 코드 검증 불일치".
- **배포·확인**: `ops deploy orchestrator`·`ops deploy console`(`console:20261107072608`) → `ops smoke` 성공 → `ops load --count 8`(`load-20261107073503`, 8/8 도달). 배포 뒤 에이전트 최종 보고 7/7 `complete`(로그 수집 시점), 콘솔에서 smoke 1건·부하 8건 모두 플래그 없음. 이전 신청은 플래그가 그대로 남습니다(새 라벨로 표시).
## 2026-11-07 분석가 `gpt-5.6-sol` 재측정

부하 건수는 콘솔 목록에서 기존 건이 밀려나지 않도록 10건으로 줄였습니다.

| 단계 | 결과 |
|---|---|
| `window open --acr` → `ops deploy eval` | `eval:20261107121520`(이전 이미지 `eval:20261105094318`은 `gpt-5.6-sol` 설정 전) |
| `ops load --count 10` | `load-20261107122036`, Job `job-ops-fjlgjae`, 제출 10·도달 10. p95 0.9분(표본 부족), SLO2 100%(30/30), 건당 AI $0.0738(`gpt-5.6-sol` 43호출 $0.671, mini 70호출 $0.067). 콘솔에서 10건 모두 `agent_assessment_mismatch` 없음 |
| `ops eval --suite underwriting` | `job-eval-ngrkucj`, $0.86, 실패 2건(모두 비교 구성 `gpt-5.4-mini`: 근거 1·검토 1). `gpt-5.6-sol` 1라운드 근거 100%·최종 100%·검토 100%·1.12라운드·평가서 건당 $0.0783 |

- **비교**(게이트웨이 경로 `gpt-5.4`): 부하 `load-20261105120255` 건당 $0.0939(분석가 신청당 8.4호출), 평가 `job-eval-aqisk13` 1라운드 75.0%·검토 87.5%·2.00라운드·건당 $0.0984. 단가는 높지만 도구 라운드가 줄어 건당 비용이 내려갔습니다. 표본이 작고(부하 10건, 평가 8케이스 1회) 부하 격자가 달라 경향으로만 봅니다.
- **`window close`** 완료.
## 2026-11-08 상환 기반 미납 추심 배포

- **변경**: 추심을 조기경보가 아니라 상환 원장의 미납 회차로 시작합니다(`029374d`\~`39e7c25`, 계획 `docs/superpowers/plans/2026-11-07-repayment-collections.md`). 이미지 `mockapi:20261108004332`, `console:20261108005535`, Functions `func-<접미사>`. Service Bus는 일시 정지 상태라 `repayment.updated` 토픽은 다음 `ops resume` 때 생깁니다.
- **smoke 콘솔 관문 시간 초과**: `agw-amalend`가 `Stopped`였습니다(외부 자동화로 추정, 2026-11-06과 같은 증상). `az network application-gateway start` 약 6분 뒤 `ops smoke` 성공.
- **1차 검증** `app-20261108-ef4d8f`(`seller-dailylook-01`, 500만 원·6개월): 심사역 대기 42초, 재생 371초. 원장 1·2회차 납부(`P00083`·`P00169`), 3회차 미납 → `rc-rp-caec686c32-i3`, 안내 3건, 경보 카드 "차주 연락 없음", `재생 완료`. 그러나 추심 에이전트가 `contacted`(missed_payment)로 끝나 재조정 요청이 없었습니다.
- **원인**: 재생이 경보에서 멈추지 않아 13주 조사가 몇 분 안에 몰려 `gw-early-warning`(50K)에서 429 16건(78회 중)이 났고 12주차 조사가 `detector_only`로 폴백했습니다. 폴백 경보 요약에는 근거가 없어 추심 에이전트가 고금리 중첩·매출 급감을 보지 못했습니다.
- **조치**: `63cb146` 추심 건 `recent_alert`에 신호 종류(`signals`)를 넣고 지시문이 이를 근거로 씁니다. TPM 50K → 100K. 2차 검증 `app-20261108-4922b2`(재생 240초)에서 429는 1건으로 줄고 추심은 `routed`(hardship_offer, `debt_overload`)였지만 1분 피크 85.9K로 429 1건이 남아 `1d15822`에서 150K로 올렸습니다(`gpt-5.4` 배포 200K 안).
- **3차 검증** `app-20261108-d0b4b0`(재생 234초): EW 429 0건, 1분 피크 103.8K. 원장 납부 2·미납 1, 마지막 추심 건 `routed` → `재조정 상담 요청`(`pending_officer`)과 `재조정 결정` 폼. 결정하지 않고 데모 B로 둡니다.
- **남은 문제**: 2·3차 모두 7주차(트리거 `inflow_drop`·`buffer_drop`·`loan_stacking`) 조사가 HTTP 오류·429 없이 `agent_error`로 폴백했습니다. 오류 문구는 비공개 Cosmos의 `monitoring.weeks[].investigation.record.error`에만 있어 확인하지 못했습니다(도구 라운드 한도 또는 출력 스키마 불일치로 추정). 폴백 경보도 심사역 검토 대상으로 남고 추심 판단은 신호 종류로 동작합니다.
- **`window close`** 완료.
## 2026-11-08 정산 원장·정책 v3 배포

- **변경**: 마켓플레이스 정산 원장 대사와 정책 `2026.11-v3`(`016b357`\~`16c193a`, 계획 `docs/superpowers/plans/2026-11-08-settlement-ledger-policy-v3.md`). 신청 기간 3\~6개월(기본 6)과 결정 보내기 버튼 잠금도 함께 배포했습니다. 이미지 `policy:20261108075226`, `mockapi:20261108084226`, `console:20261108084823`, Functions `func-<접미사>`. 순서는 policy → orchestrator → mockapi → console입니다(mockapi의 새 필드를 `extra="forbid"`인 오케스트레이터가 먼저 받아야 함).
- **Functions 403**: `ops deploy orchestrator`가 두 번 403이었습니다. `operator` 규칙에 이미 `api.ipify` IP가 있었으므로 App Service 출구 IP가 달랐습니다. [deploy](deploy.md#app-service-출구-ip가-다를-때) 절차로 `AppServiceIPSecAuditLogs`를 조회해 출구 IP 2개(회전)를 `operator-alt2`·`operator-alt3`으로 허용했고, 세 번째 시도에 성공했습니다(첫 IP만 허용했을 때는 업로드 중 연결 재설정).
- **smoke**: 첫 `ops smoke`는 Job은 성공했지만 콘솔 관문이 403이었습니다(공인 IP가 `CONSOLE_IP`와 달라짐). `window open --acr`로 갱신한 뒤 `ops smoke` 성공(`job-smoke-jijy4vi`).
- **라이브 확인**(500만 원·6개월):
  - `app-20261108-04b021`(`seller-mugshop-21`): 부적격 [R002, R106, R108, R901], 정산 대사 카드의 정산금 계좌 입금 77%(기준 90% 이상), 에이전트 의견이 `pg_reconciliation_ratio`를 인용합니다.
  - `app-20261108-7da0f6`(`seller-dailylook-01`): 적격, 정산금 계좌 입금 100%, 에이전트 권고는 승인입니다.
- 임시 규칙은 그 뒤의 프로비저닝이 이미 지웠고, 진단 설정 `ipsec-probe-temp`는 지웠습니다. **`window close`** 완료.
- **최종 리뷰 수정 재배포**(`8a8c717`): 매출 추세·정산 대사 창의 끝을 마지막 거래 다음 영업일로 맞춰(데이터가 오래돼도 R106이 번지지 않음) 고비용 상환 단위를 "곳"에서 "건"으로 고쳤습니다. `console:20261108094644`·오케스트레이터 재배포(이번에는 Functions 403 없음), `ops smoke` 성공(`job-smoke-x5vdop3`). `app-20261108-e260af`(`seller-glowlab-03`): 회부 [R105, R106], "고비용 대출 상환 25건 … (기준 0건)". **`window close`** 완료.
## 2026-11-08 조기경보 조사 gpt-5.6-luna·429 백오프 배포

- **변경**(`fb21928`): 조기경보 조사 모델 `gpt-5.4` → `gpt-5.6-luna`. 429는 지수 백오프(max(retry-after, 1·2^n)초, 상한 30초)로 최대 5번 다시 보냅니다(다른 에이전트는 1번 그대로). 지시문이 독립 도구 호출(`get_weekly_series`·`get_baseline`·`get_peer_cohort`, 여러 `query_transactions`)을 한 응답에 묶도록 안내합니다. 용량: `gpt-5.6-luna` 배포 100 → 150(쿼터 250 중 다른 리소스 100), `gw-early-warning` TPM 150K → 75K(luna 게이트웨이 합 147K).
- `window open --acr`(프로비저닝 4분 13초) → `ops deploy orchestrator`(Functions 403 없음) → `ops smoke` 성공(`job-smoke-elvz75p`). Function 설정 `EW_MODEL=gpt-5.6-luna`, 배포 용량 150 확인.
- **라이브 확인** `app-20261108-29c02d`(`seller-dailylook-01`, 500만 원·6개월, 재생 207초): 조사 5건(1·2·7·11·12주차) 모두 `investigator=gpt-5.6-luna`로 끝났고 폴백 0건입니다. 이전에 `agent_error`로 폴백하던 7주차도 정상 경보를 냈습니다. `gw-early-warning` 호출 43건·429 0건(같은 경로의 이전 `gpt-5.4` 재생은 56건).
- **`window close`** 완료.
- **luna 쿼터 증설 반영**: 구독의 다른 리소스가 쓰던 `gpt-5.6-luna` 쿼터가 100 → 10으로 줄어 이 배포를 150 → 240(쿼터 250/250)으로 올리고, `gw-early-warning` TPM을 75K → 150K(이전 `gpt-5.4`에서 429 0건을 확인한 값)로 되돌렸습니다. luna 게이트웨이 합 222K ≤ 240K. `window open` 프로비저닝 → 배포 용량 240·APIM 정책 `tokens-per-minute="150000"` 확인 → `ops smoke` 성공(`job-smoke-olmrsib`) → **`window close`** 완료.
## 2026-11-08 사후 모니터링 새로 고침 7초

- **변경**(`6686059`): 사후 모니터링 화면(대출 목록·대출 상세)의 자동 새로 고침을 3·5초에서 7초(`MONITORING_REFRESH_SECONDS`)로 맞췄습니다. `window open --acr` → `ops deploy console`(`console:20261108115721`) → **`window close`** 완료.
- **콘솔 403**: 모바일 회선 출구 IP가 바뀌어 콘솔이 403이었습니다. 창을 닫은 뒤 `AGWFirewallLogs`의 브라우저 IP와 새 PC IP를 `allowOperatorOnly` 조건으로 더하고 `azd env set CONSOLE_IP`로 갱신해 `/`·`/loans` 200을 확인했습니다. 더한 조건은 다음 프로비저닝이 지웁니다.
## 2026-11-08 심사역 결정 채팅 배포

- **변경**(`8c0a256`\~`b950e9f`, 계획 `docs/superpowers/plans/2026-11-08-officer-chat.md`): 심사역 결정 탭에 현금흐름·정책 판정·에이전트 의견만 근거로 답하는 채팅을 더했습니다. 에이전트 `officer-assistant`(연결 `gw-officer-chat`, TPM 100K), 모델 `gpt-6-luna`(2026-09-22, GlobalStandard 100), 콘솔 ID에 Foundry User·OpenAI User 역할, 콘솔 환경 변수 `AI_PROJECT_ENDPOINT`·`AI_GATEWAY`·`AI_GATEWAY_URL`·`CHAT_MODEL`. App Gateway `console-https` 요청 시간 제한 60 → 180초(429 재시도 예산보다 길게).
- `window open --acr` → `ops deploy console`(`console:20261108150547`) → `ops smoke` 성공(`job-smoke-u4iibc0`, 채팅 점검 포함) → **`window close`** 완료. 프로비저닝이 `allowOperatorOnly`를 PC IP 하나로 되돌려 `AGWFirewallLogs`의 브라우저 IP를 다시 더했습니다.
- **WAF 오탐**: 앞선 답변을 담은 세 번째 질문부터 403이었습니다. 답변의 괄호 출처 표기로 `history.text`마다 942430(SQL 특수문자 12개 이상)이 매칭돼 이상 점수 6 ≥ 5(949110)였습니다. `question`·`history.*` 인자에서 942430만 빼는 제외를 bicep에 넣고, 라이브 정책에는 같은 제외를 `az network application-gateway waf-policy managed-rule exclusion rule-set add`로 바로 적용했습니다.
- **라이브 확인** `app-20261108-c92b51`(심사역 대기): 질문 4개(부족한 달, 정책 판정·회부 사유, 권고 근거, 대표자 주소)가 모두 200, 1.8\~8.4초. 답변마다 괄호로 출처(현금흐름·정책·에이전트 의견)를 달았고 주소 질문은 "자료에 없음"이었습니다. 승인·거절 지시와 실명은 없었습니다. `ca-console` 로그에 `officer_chat ... result=ok` 줄만 있고 질문 원문은 없으며, APIM 429는 0건, `/`·`/loans` 200.
- **gpt-6-luna 증설(2026-11-09)**: 채팅 배포 `gpt-6-luna` 100 → 250(쿼터 250/250), `gw-officer-chat` TPM 100K → 250K(DataZoneStandard 변형은 100 그대로). `window open` 프로비저닝 4분 40초 → 배포 용량 250·APIM 정책 `tokens-per-minute="250000"` 확인. `agw-amalend`가 다시 `Stopped`라 smoke 콘솔 관문이 시간 초과였고, `az network application-gateway start` 뒤 `ops smoke` 성공(`job-smoke-ielem0w`). 채팅 질문 4개 모두 200(2.0\~9.9초). **`window close`** 완료. WAF 942430 제외는 bicep에 있어 유지됐습니다.

## 2026-11-09 심사 도우미 정책 설명 배포

- **변경**(`a554d5a`\~`5f00580`, 계획 `docs/superpowers/plans/2026-11-09-officer-chat-policy-explain.md`): 정책 엔진 `explain()`이 규칙별 점검·한도 계산·금리 구간 추적을 돌려주고, 채팅 스냅샷에 판정 버전의 규정(`policy.rules`)과 계산 추적(`policy.trace`)을 넣었습니다. 답변 출처 표기는 "(정책 규정 <버전>)"·"(정책 계산)"입니다. v1 규정은 제자리 개정(2026-11-04) 전에 접수한 건이면 규정·추적을 빼고 `trace_note`로 알립니다. 콘솔 이미지에 `policy` 모듈·`rulesets`와 `PyYAML==6.0.3`을 더했습니다.
- `window open --acr` → `ops deploy console`(`console:20261109013727`) → `ops smoke` 성공(`job-smoke-7775qf2`) → **`window close`** 완료.
- **라이브 확인** `app-20261108-c92b51`(v3, 심사역 대기): 질문 4개 모두 200(2.5\~21.5초). 금리 구간 기준은 DSCR 1.76 → B와 v3 구간(A 2.0·B 1.5·C 1.2·D 1.0), 한도는 월 유입 × 1.5와 상품 최대 10,000,000원·신청액 5,000,000원·100,000원 단위, R102는 매출 변동성 0.06 ≤ 기준 0.5로 답했고, 구간별 실제 금리는 "자료에 없음"이었습니다. `ca-console` 로그에는 `officer_chat ... result=ok` 줄만 있고 질문 원문은 없으며, `/`·`/loans` 200.

## 2026-11-09 에이전트 요약 확장 배포

- **변경**(`f607c99`): 신용 평가 분석가의 `summary`를 세 문장 이내에서 5\~7문장 해설(상환 여력 → 위험 요인 → 정책 판정과의 관계 → 제안 구조 → 결과를 바꿀 조건)로 바꾸고, `check_grounding`이 요약 속 숫자도 근거 카탈로그·제안 금액·인용 거래 금액과 대조합니다. 에이전트 버전은 실행 시 코드의 지시로 만들어지므로 오케스트레이터만 배포했습니다. 기존 신청의 요약은 그대로이고 새로 평가하는 신청부터 적용됩니다.
- `window open --acr` → `ops deploy orchestrator`가 두 번 403이었습니다. App Service가 본 출구 IP가 `api.ipify` IP와 같은 /16의 다른 주소였습니다([deploy](deploy.md#app-service-출구-ip가-다를-때) 절차). SCM은 주 사이트 규칙을 따르므로(`scmIpSecurityRestrictionsUseMain=true`) `operator-alt2`를 **주 사이트**에 넣어야 했습니다(SCM 규칙에 넣으면 여전히 403). 세 번째 시도에 성공했고, 임시 규칙과 진단 설정 `ipsec-probe-temp`는 지웠습니다. **`window close`** 완료. `ops smoke`는 첫 시도에 az CLI JSON 오류였고 다시 돌려 성공(`job-smoke-2uzou1w`), `/`·`/loans` 200.
- **라이브 확인** `app-20261109-045335`(`seller-dailylook-01`, 5,000,000원·6개월): 109초 만에 평가가 났고, 요약이 5문장으로 영업 DSCR 2.2·월 유입·완충일수 → 인출 반영 DSCR 0.638·2월 계절 지수·플랫폼 비중 → 정책 eligible·한도·금리 구간 A → 5,000,000원·6개월 계절형 상환 → 인출 반영 DSCR 1.0 이상이면 재검토 순서였습니다.

## 2026-11-09 콘솔 UX 3건 배포(탭 유지·요약 심사역 결정·경보 카드 연락 연결)

- **탭 유지**(`9d16158`): 신청 상세에서 고른 탭을 `sessionStorage`(`tab:<경로>`)에 기억해 자동 새로고침·결정 뒤 이동에도 유지합니다. 결정 오류 재표시(`data-tab-reset`)만 서버 기본 탭을 씁니다. `window open --acr` → `ops deploy console`(`console:20261109070106`).
- **요약 탭 심사역 결정 카드**(`f833894`): 승인·거절일 때만 요약 탭 맨 위에 신청 금액·기간, 승인 금액(승인일 때), 결정 시각, 정책 예외 승인 여부를 보입니다. 같은 창에서 `ops deploy console`(`console:20261109070732`) → `ops smoke` 성공(`job-smoke-kg1k4cd`) → 라이브 `app-20261109-3a9b70` 요약 탭에 "심사역 결정 승인 · 신청 5,000,000원 / 6개월 · 승인 5,000,000원" 확인 → **`window close`**, `/`·`/loans` 200.
- **경보 카드 연락 연결**(`263d581`): 동작은 그대로(경보만으로는 연락하지 않음)이고, 미납 추심 건의 `recent_alert`로 경보와 연락을 이어 경보 카드에 "이 경보를 근거로 한 차주 연락"(회차·스크립트·상태·재조정 요청, 추심 카드 링크)과 스테퍼 `미납 추심 연락`·`재조정 결정` 단계를 보입니다. 연결이 없으면 "이 경보로 나간 차주 연락 없음". `window open --acr` → `ops deploy console`(`console:20261109073518`) → `ops smoke` 성공(`job-smoke-ref72kg`) → 라이브 `app-20261109-3a9b70` 12주차 높음 경보 카드에 "3회차 미납 추심 · routed · hardship_offer sent · 재조정 상담 요청 pending_officer", 나머지 경보 3장은 "연락 없음" 확인 → **`window close`**, `/`·`/loans` 200.

## 2026-11-10 서브넷 NSG 직접 소유

- **배경:** `vnet-amalend`에 "NSG 없는 서브넷" 보안 경고. `snet-agents`·`snet-pe`·`snet-functions`·`snet-apps-int`는 Bicep에 NSG가 없어 테넌트 정책이 붙인 빈 NSG(`vnet-amalend-snet-*-nsg-koreacentral`)에 기대고 있었고, 프로비저닝(`window open/close`)마다 연결이 풀렸다가 정책이 다시 붙였습니다.
- **변경:** `infra/modules/network.bicep`이 `nsg-agents`·`nsg-pe`·`nsg-functions`·`nsg-apps-int`(사용자 규칙 없음, Azure 기본 규칙만 → 정책 NSG와 동작 동일)를 만들고 6개 서브넷 모두에 NSG를 연결합니다. 테스트 `tests/infra/test_network.py`의 `test_every_subnet_has_owned_nsg`.
- **라이브 적용:** 전체 프로비저닝 대신 같은 내용으로 `az network nsg create`(태그 `Control`·`azd-env-name`·`project`) → `az network vnet subnet update --network-security-group`를 서브넷별로 실행했습니다. 콘솔 `/`·`/loans`·`/loans/app-20261109-3a9b70` 200, `ops smoke` 성공(`job-smoke-i320hwq`). 연결이 없어진 정책 NSG 4개는 지웠습니다. 다음 프로비저닝은 이 상태와 일치합니다.
- **콘솔 IP:** 운영자 IP가 바뀌어 WAF `allowOperatorOnly`에 새 IP 예외를 더하고 `CONSOLE_IP`를 갱신했습니다. `agw-amalend`가 `Stopped`라 시작했습니다.

## 2026-11-11 정산 인사이트·심사역 확인 사항 배포

- **변경**(`feat/settlement-checks`, 스펙 `docs/superpowers/specs/2026-11-10-settlement-insights-officer-checks-design.md`): 정산 원장 지표 3종(`pg_cash_conversion_days`·`pg_offset_rate_trend_pp`·`pg_advance_share`/`pg_advance_suspected_count`, 선정산 비중은 미입금액 가중), 심사 분석가 `officer_checks`(최대 3개, 근거 검증) + 검토자 `check_verdicts`, 정산 대사 카드 KPI 5개·지표 읽는 법·에이전트 확인 사항, 심사 도우미 스냅샷에 확인 사항, 평가 지표 `settlement_check_rate`.
- **배포:** `window open --acr` → `ops deploy orchestrator`(`func-<접미사>`) → `ops deploy console`(`console:20261110233530`) → `ops smoke` 성공(`job-smoke-ccrx506`). 첫 시도는 로컬 DNS 일시 장애(패키지 피드·`management.azure.com` 조회 실패)로 실패해 재실행했습니다. 운영자 공인 IP가 통신사 대역 안에서 계속 바뀌어 창을 한 번 다시 열었습니다.
- **라이브 확인:** `agw-amalend`가 `Stopped`라 시작했습니다. 새 신청 `app-20261111-5cbd5e`(mugshop-21): 선정산 추정 14건·미입금액의 100%, 미입금 표 "선지급 추정(…)", 에이전트 확인 사항 3개·검토자 검증 3/3(R108 0.774 근거, 거래 상대방 이름 없음). `app-20261111-3cb194`(dailylook-01): 선정산 추정 0건, 현금화 일수 18.7일, 확인 사항 3/3. 이전 신청 `app-20261110-a475cc`: 현금화 일수·선정산 추정 "—"와 "2026-11-10 이전 심사분은 확인 사항이 없습니다." 안내. 심사 도우미 "정산에서 확인할 점은?" → 확인 사항·R108 근거 답변. → **`window close`**.
- **문서 테스트:** 위 NSG 항목의 `파일::테스트` 표기를 문서 경로 검사(`tests/docs`)가 읽을 수 있게 고쳤습니다.

## 2026-11-11 사후 13주 재생 현실화·조기경보 원인 분류 배포

- **변경**(`f788d4e`\~`6875ca0`, 스펙 `docs/superpowers/specs/2026-11-11-postloan-replay-realism-design.md`): 재생이 고금리 차입만으로 나빠지지 않도록 셀러 4곳에 운영 원인 시나리오(dailylook-01 매출 부진·gearstore-06 정산 보류·linen-10 반품 급증·tangerine-15 비용 증가)를 두고, 계좌 흐름과 함께 PG 정산 원장·주문을 만듭니다(`/pg/flow`, 상환액 인자). 원장 모니터(`agents/ledger_monitor.py`)가 새 트리거 4개와 원인 후보를 계산하고, 조기경보 에이전트는 `get_settlement_ledger` 도구와 주원인·부원인(근거 지표 인용 필수)을 냅니다. 추심 입력(`recent_alert`)에 원인을 넘기고, 콘솔은 경보 카드에 주원인·부원인과 "주간 정산(PG 원장)" 표를 보입니다. 평가는 원인 경로 10개·`cause_accuracy`·`ew_wrong_cause`를 더했습니다.
- **배포:** `window open --acr` → `ops deploy mockapi`(`mockapi:20261111100027`) → `ops deploy orchestrator`가 두 번 연결 끊김(10054)이었습니다. 운영자 출구 IP가 바뀌어 주 사이트 규칙(SCM이 따름)에 막힌 것이라 창을 다시 열고 성공(`func-<접미사>`) → `ops deploy console`(`console:20261111103408`) → `ops smoke` 성공(`job-smoke-yb3sged`) → **`window close`**. 창을 열면서 WAF `allowOperatorOnly`가 창 IP 하나로 바뀌어, 오늘 확인된 운영자 IP 3개로 다시 맞췄습니다(`/loans` 200).
- **라이브 확인**(새 재생): `app-20261108-29c02d`(dailylook-01) 경보 5건, 첫 경보 주원인 **매출 부진**·부원인 고금리 차입, 재생 완료. `app-20261109-3a9b70`(gearstore-06) 첫 경보 **정산 보류**·부원인 고금리 차입, 5주차에 추심 에이전트의 재조정 요청으로 `재조정 대기`. 새 신청 `app-20261111-5e64e9`(linen-10, 기존 건은 재조정 대기로 409) 경보 2건 **반품 급증**, 재생 완료. `app-20261110-a475cc`(tangerine-15) 경보 2건 **비용 증가**·부원인 고금리 차입, 재생 완료. 네 건 모두 "주간 정산(PG 원장)" 표가 보입니다. STABLE `app-20261111-33e2f1`(tint-17) 13/13주 경보 0건.

## 2026-11-12 조기경보 단계 안내·셀프 상환 플랜·추심 승인 배포

- **변경**(`7527e7b`\~`e8e1398`, 스펙 `docs/superpowers/specs/2026-11-11-postloan-escalation-approval-design.md`): 높음 경보 1회면 잔고 부족 예상 알림(1단계)과 다음 회차 5일 전 안내, 높음 2회 연속이면 상환일 이동·분할납부 안내와 셀프 상환 플랜 링크(2단계)를 자동 발송합니다(L4). 고객이 고른 플랜은 심사역 승인 뒤에만 일정을 바꾸고 재생이 바뀐 일정으로 납부를 판정합니다. 추심 에이전트는 제안(조치·이유·근거·정책 확인·고객 문구)만 만들고 심사역이 승인·수정·반려해야 보냅니다. 콘솔 대출 화면의 제안·플랜 카드와 결정 폼, 차주 시뮬레이터 셀프 플랜, 평가 `escalation_weeks`·`stage1_paths`/`stage2_paths`. 전체 테스트 4761 통과·136 건너뜀.
- **배포:** `window open --acr` → `ops deploy orchestrator`(`func-<접미사>`) → `ops deploy console`(`console:20261111225408`) → `ops smoke` 첫 시도는 콘솔 게이트 시간 초과(10060)였습니다. `agw-amalend`가 `Stopped`라 시작한 뒤(약 5분) 재실행 성공(`job-smoke-eavtmrf`) → **`window close`**. 운영자 IP가 통신사 NAT로 두 주소를 오가 WAF `allowOperatorOnly`에 /32 예외 두 개를 더했습니다(`/loans` 200).
- **라이브 실측**(원인 셀러 4곳 새 재생, 스펙 §9 "어느 셀러가 2단계에 닿는지 보고"):
  - `app-20261108-29c02d`(dailylook-01, `rp-06e2f90ae6`): 경보 5건(높음 3·중간 2). 1단계 잔고 부족 예상 알림 2026-12-29 발송, 2회차 5일 전 안내 2027-01-06. 2단계(10주차 2027-01-19)는 다음 회차 2027-02-05가 재생 끝(2027-02-09)에 가까워 이동(지급일+1영업일, 상환일+10일 이내)·분할(상환일+15일) 모두 재생 안에 들지 않아 `skipped`(`no_options`). 납부 2·3회차 미납, 추심 제안 `상환 곤란 상담 안내`(재조정 상담 포함)가 심사역 승인 대기인 채로 재생 완료 → 데모 사전 대출 B.
  - `app-20261112-39fc1b`(gearstore-06, 새 신청 5,000,000원·6개월, 기존 건은 재조정 대기로 409): 중간 경보 2건, 5주차 1회차 미납으로 추심 승인 대기에서 정지.
  - `app-20261111-5e64e9`(linen-10)·`app-20261110-a475cc`(tangerine-15): 중간 경보 2건씩, 단계 없이 재생 완료.
  - **결과:** 2단계 옵션까지 닿은 셀러는 없습니다. 스펙대로 데이터는 바꾸지 않았고, 데모의 셀프 플랜 장면(사전 대출 D)은 보류합니다.

## 2026-11-12 검토자 계절지수 전체 시계열 제공 배포

- **배경:** `app-20261112-0f7edc`(sofa-18) 에이전트 단계가 303.7초(3라운드)였습니다. 최근 신청 16건 중 1라운드 통과는 6건이고, 추가 라운드가 생긴 10건 중 9건이 계절지수 비교 주장("2월이 12개월 중 최저", "지수가 낮다")을 검토자가 비교 근거 없음으로 반려한 경우였습니다. 검토자 입력에는 인용된 달의 지수만 있고 지수 정의(월 매출 ÷ 기간 평균, 1.0 = 평균)가 없었습니다.
- **변경**(`4bfc3f3`): `_reviewer_input`이 `:index` 지표를 인용한 주장이 있으면 `seasonal_index`(정의 + 전체 월 지수)를 넘기고, 분석가 지침은 비교 시 비교한 모든 달의 `S:YYYY-MM:index`를 인용하게, 검토자 지침은 그 시계열로 판단하게 했습니다. 모델은 그대로입니다.
- **배포:** `window open --acr` → `ops deploy orchestrator`가 SCM 403("Web App - Unavailable")이었습니다. App Service가 보는 출구 IP가 `api.ipify`와 달라(같은 /16의 다른 주소) [출구 IP가 다를 때](deploy.md#app-service-출구-ip가-다를-때) 절차로 `AppServiceIPSecAuditLogs`에서 실제 IP를 찾아 임시 규칙 `operator-alt2`(priority 111)를 넣고 재실행해 성공(`func-<접미사>`) → 임시 규칙·진단 설정 삭제 → `ops smoke` 성공(`job-smoke-rqujogr`) → **`window close`**. 창이 WAF `allowOperatorOnly`를 창 IP 하나로 바꿔 운영자 IP를 다시 더했습니다(`/loans` 200).
- **라이브 재측정**(새 신청 8건, 5,000,000원·6개월): 1라운드 통과 **5/8**(이전 6/16), 계절지수 반려 **0건**. 1라운드 통과 건은 43.7\~68.5초, 추가 라운드 3건은 108.0\~142.8초입니다. 남은 지적은 정책 판정·금리 구간 주장에 정책 근거 ID가 없는 경우 2건(bakery-20, linen-10, 3라운드에서 `P:decision`·`P:rate_band` 같은 없는 ID를 인용)과 현금화 일수만으로 상환일 정렬을 단정한 확인 사항 1건(ceramic-08)입니다. sofa-18 새 신청은 1라운드 통과(54.6초)입니다.
## 2026-11-13 추심 승인 기본 문구만 발송 배포

- **배경:** `app-20261113-59e115` 3회차 미납 추심 제안을 그대로 승인했더니, 에이전트가 넣은 재조정 상담(`hardship_offer` + `revenue_shock`, 근거: 최근 경보 원인 sales_slump)까지 함께 반영되어 재조정 상담 요청(`rs-<건>`, `pending_officer`)이 생기고 재생이 멈췄습니다. 사용자 요청은 "상담 요청 없이 문구만 보내는 방식"입니다.
- **변경**(`4ebed49`): `settle_proposal`이 승인·수정 모두 `include_hardship=True`일 때만 재조정 상담 요청을 만듭니다(기본은 문구만 발송 → 재개 대기). 제안에 재조정이 없는데 `True`면 기존처럼 오류입니다. 콘솔은 제안 칩을 `재조정 상담 권고`로 바꾸고, 체크박스 `재조정 상담 요청도 만들기(체크할 때만 생성, 기본은 문구만 발송)`를 기본 해제로 승인·수정 모두에 적용합니다.
- **배포:** `window open --acr`(창 IP `<운영자 IP>`) → `ops deploy orchestrator`가 SCM 403이었습니다. 지난번 출구 IP(`<이전 IP>`) 임시 규칙으로도 403이었고, 이번엔 `AppServiceIPSecAuditLogs`가 10분 넘게 비어 있어 `ifconfig.me`가 돌려준 두 번째 출구 IP `<출구 IP>`를 임시 규칙 `operator-alt3`(priority 112)로 넣자 SCM 200 → 배포 성공 → `ops deploy console`(`console:20261113063958`) → `ops smoke` 1차는 consent 실패(300초 안에 Foundry 대화 삭제 미확인, 이번 변경과 무관) → 재실행 성공(`job-smoke-ab0k0ek`) → 진단 설정 삭제 → **`window close`**(임시 규칙도 함께 정리됨). WAF `allowOperatorOnly`에 운영자 IP를 다시 더하고 `<출구 IP>`도 추가했습니다(`/loans` 200). 라이브 `app-20261113-59e115`에 `재조정 상담 권고` 표시를 확인했습니다.

## 2026-11-15 영문 화면 데이터 번역 배포

- **배경:** 영문 화면에서도 셀러 상호·정책 사유 같은 저장 데이터, 에이전트 의견·요약, 차주에게 보낸 문구가 한국어로 남았습니다. 사용자는 카탈로그와 기계 번역을 함께 쓰는 방식을 골랐습니다.
- **변경**(`223962d`): 데이터 카탈로그(`locales/en/data.json`, 125개), 콘솔 번역 에이전트 `console-translator`(APIM `gw-translator` 50K TPM, `gw-officer-chat` 250K → 200K), `POST /i18n/translate`와 `mt.js`(페이지가 뜬 뒤 비동기 번역, 레플리카 메모리 캐시, 점선 밑줄과 원문 툴팁), 차주 발송·이의 원문 + `EN ·` 참고 번역, 화면 언어로 답하는 심사역 채팅([에이전트](../agents.md#다국어-데이터-번역)).
- **배포:** `window open --acr`(프로비저닝으로 `gw-translator` APIM·Foundry 연결 생성) → `ops deploy console`(`console:20261115001215`). `agw-amalend`가 다시 `Stopped`라 시작했습니다(약 7분).
- **WAF 오탐:** `/i18n/translate`가 403이었습니다. `ARGS:texts`에서 942430(SQL 특수문자 12개 이상)이 매칭돼 이상 점수 15(949110)였습니다. bicep에 `texts`(Equals) 인자의 942430만 빼는 제외를 넣고, 라이브 정책에는 `az network application-gateway waf-policy managed-rule exclusion rule-set add`로 바로 적용했습니다.
- **라이브 확인:** `app-20261114-170e2a` 영문 상세의 기계 번역 대상 14개 → 200(첫 호출 30.4초) → 다시 열면 모두 캐시(`mt-done` 14, 대기 0). `/loans/app-20261113-59e115` 25개 → 200(9.7초), 경보 요약·신호가 영어로 바뀌고 금액은 `₩`로 표시됐습니다. → **`window close`** 뒤 `/loans` 200.

## 2026-11-15 영문 화면 사전 번역 배포

- **배경:** 영문 화면은 페이지가 뜬 뒤 기계 번역이 끝날 때까지(첫 호출 최대 30초) 한국어가 보였습니다. 처음 열 때부터 영어로 보이게 하려는 변경입니다.
- **변경**(`a04b526`\~`3a4f52c`, `76796c7`, 스펙 `docs/superpowers/specs/2026-11-15-en-pretranslation-design.md`): 허용 목록의 데이터 문구를 가명 토큰으로 가린 뒤 Cosmos 변경 피드 트리거(`pretranslate_<source>`, 호출당 20건)가 `console-translator`(`gpt-6-luna`)로 번역해 `translations` 컨테이너에 저장합니다(리스는 `leases`, 접두사 `<source>-g2-`). 콘솔은 저장된 번역을 먼저 쓰고 없을 때만 기존 `mt.js`로 넘어갑니다(`mt.js?v=<해시>`). 대출 화면의 확인 조치·자동 연락 문구·정책 확인 상세·결정 사유도 번역 대상에 넣었습니다([에이전트](../agents.md#다국어-데이터-번역), [한계](../limitations.md)).
- **배포:** `window open --acr`(4.0분, `translations`·`leases` 컨테이너와 `CosmosDBConnection__*` 설정 생성) → `ops deploy orchestrator`(6.2분, `pretranslate_*` 4개 등록) → `ops deploy console`(`console:20261115040048`, 5.1분) → `ops smoke` 성공(`job-smoke-arv2a9l`). 대출 화면 후속(`76796c7`) 재배포: orchestrator 6.0분 → console(`console:20261115043247`) 5.1분 → `ops smoke` 성공(`job-smoke-sm3dsie`) → **`window close`**(3.9분) 뒤 `/loans` 200.
- **백필:** 첫 실행은 applications 번역 844·alerts 254, 거절 0, 실패 18(alerts 16·grievances 2)이었습니다. 실패는 콜드 스타트에서 두 트리거가 `console-translator` 에이전트 버전을 동시에 만들다 생긴 409 Conflict입니다. 리스 세대(g2)를 올린 재백필에서 alerts 번역 40·건너뜀 255·실패 0, applications 건너뜀 855였습니다.
- **라이브 확인:** `app-20261114-170e2a`·`app-20261113-59e115` 영문 화면의 기계 번역 대기(`data-mt`) 0, 대출 화면 사전 번역 48개(`mt-done`). 새 신청 `app-20261115-fe02fa`(glowlab-03, 5,000,000원·6개월)는 심사 완료 약 30초 뒤 영어로 보였습니다. 남은 한국어는 차주 원문(영문 참고 번역 동반), 거래 원문 설명, 데모 사용자 이름, 언어 전환기뿐입니다.

## 2026-11-17 전체 소스 리뷰 반영 배포

- **배경:** 전체 소스(src·infra)를 영역별로 리뷰해 버그·보안·성능·정리 항목을 고쳤습니다(`9ba5a0b`·`5b1e2f7`·`124e0b8`·`4dcb380`, 전체 테스트 5253 통과).
- **주요 변경:** APIM `openai` API는 제품 없는 구독을 403으로 막고 `llm-token-limit` 카운터를 제품 단위로 바꿨습니다. Key Vault는 `id-apps` 접근을 없애고 `id-smoke`를 Key Vault Reader로 줄였습니다. 이의 회신·심사역 채팅은 심사역이 쓴 문장을 그 건의 가명처리기로 가립니다. 이의 재심사의 정책 밖 승인은 `rereview_outside_policy`로 거부합니다. 콘솔 폼 POST는 스레드 풀에서 실행하고, 두 번째 심사역 결정에는 409를 돌려줍니다. 에이전트 호출은 버전을 고정합니다(`agent_reference.version`). `window close`는 `WINDOW_STATE`로 완료 여부를 기록합니다.
- **배포:** `window open --acr`(4.4분, APIM 정책·Key Vault 역할 반영) → `ops deploy all` 1차는 콘솔 이미지 빌드 중 az 토큰 연결 끊김으로 실패, 재실행으로 이미지 4개(`*:20261117025938`)와 프로비저닝 성공. Functions zip은 SCM 403이었습니다. `ifconfig.me`가 돌려준 두 번째 출구 IP `<출구 IP>`를 임시 규칙 `operator-alt2`(priority 111)로 넣고 `ops deploy orchestrator` 성공(`func-<접미사>`).
- **확인:** `ops smoke` 1차는 Job 성공(`job-smoke-lfhkqk8`), 콘솔 관문은 `agw-amalend`가 다시 `Stopped`라 시간 초과였습니다. 게이트웨이를 시작한 뒤 이전 Key Vault Secrets User 할당(`id-apps-amalend`·`id-smoke-amalend`)을 지우고 다시 돌려 성공(`job-smoke-vs4mazv`, 콘솔 관문 정상)했습니다. smoke가 Key Vault Reader만으로 통과함을 확인했습니다. 임시 규칙 삭제 → **`window close`**(`window status`: 닫힘).

## 2026-11-17 세무 불일치 참고 지표 배포

- **변경**(`3b91aaa`): 정책 판정에 쓰지 않는 참고 지표(watch, 세무 불일치 등)를 분석가 평가서가 위험 요인으로 언급하게 했습니다.
- **배포:** orchestrator(`func-<접미사>`)·console(`console:20261117134209`)·eval(`eval:20261117134722`).
- **평가:** `ops eval --suite underwriting`(`job-eval-whctsbr`, $1.83)에서 세무 불일치 탐지율이 gpt-5.6-luna·gpt-5.6-sol 모두 100%였습니다(이전 `job-eval-7nxe8gw`는 `tax_mismatch_missed` 4건). 실패 5건은 `review_not_passed` 3·`grounding_failed` 1·`agent_error` 1입니다.

## 2026-11-17 고객 콘솔 분리 배포

- **변경**(`cd8c28b`·`e3bef2b`): 심사 콘솔의 차주 시뮬레이터를 고객 콘솔로 옮겼습니다. `/apply`(대출 신청)와 `/borrower/<신청인>`(신청 현황)·`/plans`·`/notices`·`/consents`·`/grievances`가 왼쪽 메뉴를 함께 쓰고, 로그인만 요구합니다(콘솔 역할 불필요). 심사역 사이드바에는 `고객 콘솔 열기` 링크만 남겼습니다. 셀프 상환 플랜 링크와 철회 안내 경로가 오케스트레이터 코드에 있어 둘 다 배포했습니다.
- **배포:** `window open --acr`(4.6분) → `ops deploy orchestrator`(6.1분, `func-<접미사>`) → `ops deploy console`(`console:20261117143826`, 5.0분) → **`window close`**(4.0분, `window status`: 닫힘) 뒤 `/loans` 200.
- **라이브 확인:** `/loans`에 `고객 콘솔 열기`가 보이고 `차주 시뮬레이터`는 없습니다. `/apply`, `/borrower`, `seller-dailylook-01`의 신청 현황과 메뉴 4개는 200을 돌려주고, 없는 메뉴는 404입니다.

## 2026-11-17 고객 콘솔 사업자 선택 배포

- **변경**(`5a23114`·`b560036`·`08ef72f`, 스펙 `docs/superpowers/specs/2026-11-17-customer-console-seller-context-design.md`): 고객 콘솔에서 사업자를 먼저 고르게 했습니다. 사업자를 고르기 전에는 `대출 신청`을 포함한 메뉴가 보이지 않습니다. `/apply`는 고른 사업자로 고정되고(드롭다운 대신 `고객 변경` 링크), 사업자 없이 열거나 모르는 사업자면 `/borrower`로 303을 돌려줍니다. 제출 직후 대기 화면도 `applicant_id`를 이어받아 같은 사업자 메뉴를 보여 줍니다. 진입 화면 이름은 `사업자 선택`(EN "Select business")입니다.
- **배포:** `window open --acr`(4.3분) → `ops deploy console`(`console:20261117153733`, 5.5분) → **`window close`**(4.0분, `window status`: 닫힘) 뒤 `/loans` 200.
- **라이브 확인:** `/borrower`는 200이고 `사업자 선택`이 보이며 `대출 신청` 메뉴(`n-apply`)는 없습니다. `/apply`는 `/borrower`로 303, `/apply?applicant_id=seller-dailylook-01`는 200이고 hidden 입력만 있으며 드롭다운은 없습니다. `/loans`의 `고객 콘솔 열기`는 `/borrower`를 가리킵니다.

## 2026-11-18 콘솔 비주얼 리디자인(B안) 배포

- **변경**(`8f4459e`·`18164fd`·`820a0ca`, 스펙 `docs/superpowers/specs/2026-11-18-console-visual-redesign-design.md`): 두 콘솔을 핀테크 앱형(B안)으로 바꿨습니다. 그라데이션 로고, 심사 사이드바는 남색 그라데이션, 고객 사이드바는 흰 바탕, KPI 아이콘 칩, 720px 이하 1열 배치입니다. 고객 신청 현황·진행 화면 위에는 큰 금액과 4단계 진행(`접수`→`데이터 심사`→`심사역 검토`→`결과`)을 보여 주는 히어로 카드를, `사업자 선택`에는 머리글자 아바타 카드를 넣었습니다. 글자 대비는 AA에 맞췄습니다(보조 글자 `#626d7a`, 버튼 `#1f6ee8`).
- **배포:** `window open --acr` → `ops deploy console`(`console:20261118054044`, 합계 약 10분). `agw-amalend`가 다시 `Stopped`라 라이브 확인이 시간 초과였고, `az network application-gateway start`(약 9분)로 다시 켰습니다. 그 뒤 **`window close`**(`window status`: 닫힘), `/loans` 200.
- **라이브 확인:** `/static/console.css`에 B안 머리 주석·`--btn`·투명 포커스 outline이 있습니다. `/borrower`·`/loans`·`/apply?applicant_id=seller-dailylook-01`·`/borrower/seller-dailylook-01`는 모두 200이고 로고(`logo-mark`)가 있습니다. `/borrower`에는 사업자 카드가, `/borrower/seller-dailylook-01`에는 히어로 카드가 보입니다.

## 2026-11-19 상환 처리 배포와 거래 분류 재평가

- `cea2438` 배포: Functions ZIP 성공, `console:20261119032949`, `eval:20261119033509`. SCM 403 재점검 시 `x-ms-forbidden-ip`와 창의 운영자 IP가 달랐습니다. 관측한 출발 IP만 임시 `/32`로 허용한 뒤 비인증 요청 401, ZIP 접수 202와 배포 성공을 확인했습니다. 임시 규칙과 진단 설정은 남지 않았으며 창을 닫았습니다.
- 스모크 `job-smoke-uzklgbr` 성공. 심사·고객 콘솔과 사업자별 신청 현황이 HTTP 200이며 금액 라벨이 표시됩니다.
- 합성 데이터 `classify` 1회(`job-eval-11cykut`): 구성마다 신청 10/10건 완료, 채점 그룹 152개. `decision-1+gpt-5.6-luna`의 macro F1 0.999, 폴백 26.9%; luna 단독 0.993, 폴백 100%; sol 단독 0.983. 세 구성 합계 미분류 17건이며 신청 실행 실패와 구별합니다. 추정 비용 $0.1109에 단가 미확인 Decision-1 호출 104회는 포함되지 않습니다.
## 2026-11-19 마켓 판매 성과 심사 의견 배포와 평가

- `2d17e53`의 오케스트레이터를 Functions에 ZIP 배포하고 평가 이미지를 `eval:20261119061840`으로 갱신했다. 콘솔 이미지는 바꾸지 않았다. 배포 창을 닫은 후 스모크 `job-smoke-qecrdzb` 성공과 심사 콘솔 `/loans` HTTP 200을 확인했다.
- 합성 데이터 `underwriting` 평가 1회(`job-eval-x9w9ghx`): 검토자는 `gpt-5.6-luna`로 고정했다. 운영 분석가 `gpt-5.6-sol`은 11/11건에서 최종 근거 검사·독립 검토를 통과하고 정책과 일치했다. 비교 분석가 `gpt-5.6-luna`는 독립 검토 9/11건 통과로, 미통과 2건 중 1건은 최종 근거 검사도 실패했다. 전체 추정 비용은 $2.2719다.
- [평가 보고서](../../eval/reports/job-eval-x9w9ghx/report.md) · [케이스별 결과](../../eval/reports/job-eval-x9w9ghx/summary.json) · [호출 지표](../../eval/reports/job-eval-x9w9ghx/calls.jsonl)

## 2026-11-25 USD 정책 usd-v2 대체 규칙과 사후 이중 감시 배포

- PR #7 머지 커밋 `328c1d1`을 `git archive`로 묶어 배포했다. 순서는 USD 신규 접수 차단(`USD_ORIGINATION_ENABLED=false`, `ca-console--0000056`) → 오케스트레이터 Functions ZIP(활성 배포 `d9b5b37d-e6be-424f-af2e-b79d86ee4f2a`, 직전 `76a8f022-f70b-42b7-be0b-9b77eb7e9ca5`) → 콘솔 `ca-console--0000057` → 모의 API `ca-mockapi--0000024` → 정책 `ca-policy--0000024` → 접수 재개(`ca-console--0000058`)다. 오케스트레이터와 정책은 같이 되돌려야 한다.
- 이미지(ACR 태그 `pr7-328c1d1`): 콘솔 `sha256:f2bf1060f588f2f3136d20f60ed502e4696cfdccc0a302322ca28bb6214571b3`, 모의 API `sha256:cc9f98308a03548cd4b3414eeae9a43eb204121f0e96bb362de110c7ac82b22f`, 정책 `sha256:d741def661d28eb479693ae72428af49c73fc7fdc1da5ccdb77af12c8b0c3088`. 되돌릴 대상은 `ca-console--0000055`, `ca-mockapi--0000023`, `ca-policy--0000023`이다. 창을 닫은 후 ACR과 Function App 공용 접근이 Disabled인지, 외부 심사 콘솔 `/loans`가 HTTP 200인지 확인했다.
- 심사 장면: 콘솔에서 8건을 90초 간격으로 신청하고 job-ops에서 담당자 결정을 진행했다. 괄호는 은행 기록만 본 판정(`cash_only`)이다.

| 장면 | 셀러 | 신청 | 은행 기록만 | 최종(usd-v2) | 처리 |
|---|---|---|---|---|---|
| O1 | snackbox-22 | `app-20261125-5ea829` | 보류 R103 | 승인 가능, 대체 S003 | 승인 $5,000 |
| O2 | campgear-23 | `app-20261125-a64c65` | 보류 R102 | 승인 가능, 대체 S004 | 승인 $5,000 |
| O3 | teahouse-24 | `app-20261125-2db997` | 거절 R004 | 보류 S005, 한도 $5,000 | 담당자 대기 |
| O5 | phonecase-25 | `app-20261125-cd78d3` | 거절 R001·R104 | 거절 R001·R104 | 담당자 대기 |
| O6 | popup-29 | `app-20261125-18b2a8` | 승인 가능, 한도 $6,100 | 승인 가능, 한도 $7,900(D) | 승인 $7,900 |
| R1 | toyland-26 | `app-20261126-64989a` | 승인 가능 | 보류 R111 | 담당자 대기 |
| R2 | vitamin-27 | `app-20261126-c66727` | 승인 가능 | 보류 R108·R112 | 담당자 대기 |
| R3 | golfgear-28 | `app-20261126-57e820` | 승인 가능 | 보류 R113 | 담당자 대기 |

- snackbox 대출에는 `approval_basis` S003(`recon_ratio` 하한 0.95), campgear 대출에는 S004(`orders_vs_prior_year` 하한 0.75)가 기록됐다.
- 사후 13주 재생은 한 건씩 돌렸다. 첫 경보 주차를 은행 기록만 본 감시 / 정산·마켓 데이터까지 본 감시 순서로 적는다.

| 장면 | 대출 | 은행 기록만 | 전체 데이터 | 결과 |
|---|---|---|---|---|
| ① 승인 근거 붕괴 | snackbox `app-20261125-5ea829` | 없음 | 3주차 `basis_breach` | 3주차 경보, 원인 정산 양도(`settlement_assigned`) |
| ② 먼저 잡기 | dailylook `app-20261124-803ef5` | 6주차 | 5주차 `sales_slump` | 핀 (6, 5)과 같음. 3회차 미납 사례는 담당자가 승인 |
| ② 먼저 잡기 | gearstore `app-20261124-d96249` | 4주차 | 3주차 `settlement_hold` | 핀 (5, 3)과 은행 쪽 1주 차이. 운영 상환 일정·재생 시점이 오프라인 핀과 달라서다. 전체 감시가 먼저 잡는 결론은 같다 |
| ② 먼저 잡기 | linen `app-20261125-baae81` | 없음 | 4주차 `return_spike` | 핀 (None, 4)과 같음 |
| ③ 설명된 감소 | campgear `app-20261125-a64c65` | 8주차 `inflow_drop` | 없음 | 은행 기록만 보면 8\~13주 6주 연속 경보, 전체 감시는 예정 정산으로 6주 모두 설명 |
| 참고 | popup `app-20261125-18b2a8` | 없음 | 13주차 `projected_shortfall` | 장면 외 |

- 장면 신청 시각을 거를 때는 KST(`+09:00`)로 비교해야 한다. 저장 시각이 KST 오프셋을 가지므로 UTC 문자열과 비교하면 이전 재생을 새 재생으로 잘못 본다.

## 2026-11-26 정책 판정 탭 설명 보강(콘솔만)

- PR #9 머지 커밋 `da4fb2f`를 `git archive`로 묶어 콘솔만 배포했다. ACR 창을 열어 빌드(태그 `console:da4fb2f`, `sha256:cf07e705b750b2a6d5afe58fe7e8d63fad6afcd305cb729e7a60438194770448`)한 뒤 닫았고(공용 접근 Disabled 확인), `ca-console--0000059`가 트래픽 100%로 Healthy다. 되돌릴 대상은 `ca-console--0000058`(`sha256:f2bf1060…`)이다. 정책·오케스트레이터는 바뀌지 않아 접수 차단은 하지 않았다.
- USD usd-v2 판정의 정책 탭에 "판정이 달라진 이유"(사유 코드별 유지·대체로 해소·심사역 검토로 완화·새로 드러난 위험, 관측값과 기준), 정산 예정금이 한도를 올린 경우의 한도 설명, 셀러 데이터 대체 표의 설명 열(대체 규칙 풀이, 조건별 ✓/✗)을 추가했다. KRW 화면은 그대로다.
- 운영 확인: `app-20261126-108ca0`(R103 → S003, 심사역 회부 → 적격), toyland `app-20261126-64989a`(R111 새 위험, 적격 → 심사역 회부), popup `app-20261125-18b2a8`(한도 $6,100 → $7,900, 순정산 예정금의 80%)에서 한국어·영어 문구를 확인했다.

## 2026-11-26 USD 사후 단계형 조기 경보(에이전트 감시 일지) 배포

- PR #11 브랜치 `feat/usd-postloan-agent-watch`의 `6536c3b`를 `git archive`로 묶어 배포했다. ACR 창을 열어 빌드한 뒤 닫았다(공용 접근 Disabled 확인).
  - 모의 API `ca-mockapi--0000025`(`mockapi:pr11-6536c3b`, `sha256:b18c056129a25c09b5d82db9da7481abfff7f9f5b8be4cb9aa8b8e500df6c831`). 되돌릴 대상은 `ca-mockapi--0000024`다.
  - 오케스트레이터 Functions ZIP 활성 배포 `66b89512-59fb-4780-a327-4cfc22a66601`(직전 `d9b5b37d-e6be-424f-af2e-b79d86ee4f2a`).
  - 콘솔 `ca-console--0000060`(`console:pr11-6536c3b`, `sha256:b9ea9e00a3189ef79bc04f83e5c77b0b32d14f177f0303681951f18784a5cbc6`). 되돌릴 대상은 `ca-console--0000059`다. 정책 `ca-policy--0000024`는 바뀌지 않았다.
- Functions SCM 창: 운영자 아웃바운드 NAT가 같은 /24 안의 여러 IP를 써서 /32 규칙은 `403 Ip Forbidden`이었다. 배포 동안만 `<운영자 대역>/24` 허용 규칙(`demo-pr11-window`, 우선순위 135)을 열고 `finally`에서 공용 접근 Disabled·Allow 규칙 0개로 되돌린 것을 확인했다. SCM은 여전히 Entra 인증이 필요하다.
- 외부 URL은 WAF 허용 목록 밖이라 403이었고 허용 목록은 바꾸지 않았다. 확인은 VNet 안 job-ops에서 했다.
- 장면 재생: 신규 신청 tangerine-15 `app-20261126-b55cdd`, tint-17 `app-20261126-c5780d`를 승인하고 7건을 한 건씩 13주 재생했다. 단계 사다리는 설계 §7과 모두 같다.

| 셀러 | 단계 사다리(주차) | 조사 호출 | 경보 |
|---|---|---|---|
| snackbox `app-20261125-5ea829` | 중간 3 | 3 | 1 |
| campgear `app-20261125-a64c65` | 관찰 11 → 해소 13 | 1 | 0 |
| dailylook `app-20261124-803ef5` | 관찰 4 → 중간 5 → 높음 7(1단계·2단계 연락) | 7 | 2 |
| gearstore `app-20261124-d96249` | 관찰 2 → 중간 3 → 해소 8 → 관찰 11 → 해소 13 | 6 | 1 |
| linen `app-20261125-baae81` | 관찰 3 → 중간 4 → 해소 10 → 관찰 11 → 해소 13 | 3 | 1 |
| tangerine `app-20261126-b55cdd` | 관찰 3(13주까지 유지) | 4 | 0 |
| tint `app-20261126-c5780d` | 관찰 6 → 해소 8 → 관찰 11 → 해소 13 | 2 | 0 |

- 동의 화면은 모든 대출에서 "Account transactions \| Card and PG settlements \| Marketplace sales performance" 세 범위를 보여 주고, Cosmos 동의 범위도 `[account, pg, marketplace]`다.
- 11주차 관찰: campgear·gearstore·linen·tint가 11주차에 약한 정산 `orders_dip` 신호로 관찰에 들어갔다가 2주 조용해 해소됐다. 2027년 설 연휴(2월 초)로 영업일이 줄어든 주로 보인다. 관찰 단계라 경보·연락은 없다.
- 조사 에이전트 폴백: 첫 재생에서 조사 호출 29회 중 22회(76%)가 고정 문구로 대체됐다(`invalid_output`). 원인은 두 가지였다. 모델이 금액을 센트 숫자로 써서 USD 문장 검사가 거부했고, `raise_alert` USD 검사가 "week 3" 같은 주차 숫자를 근거 없는 숫자로 거부했다. 금액이 든 문장은 반대 제안 방지 검사(`has_proposal`) 때문에 "<Label> of $X.XX." 한 문장이어야 한다.
- 수정 `8e213f4`(`ffa7ce0`·`0e630b5` 포함): USD `raise_alert` 검사에 증거 행의 주차 번호를 허용하고, USD 프롬프트가 금액 대신 비율·백분율·주차를 쓰고 금액은 신호 문장의 "<Label> of $X.XX." 형식으로만 쓰게 했다. `has_proposal`은 바꾸지 않았다. 오케스트레이터만 다시 배포했다(활성 배포 `c4b892a8-b0f4-4835-932a-6409fc748db1`, 직전 `66b89512-59fb-4780-a327-4cfc22a66601`, 같은 /24 창). 콘솔은 이 코드로 조사를 돌리지 않아 다시 빌드하지 않았다. 에이전트 정의는 지시문이 바뀌면 실행 때 새 버전이 만들어진다.
- 재측정: 같은 7건을 다시 재생했다(기준 시각은 `monitoring.started_at`과 같은 KST로 비교). 단계 사다리·경보·dailylook 1·2단계 연락은 첫 재생과 같고, 폴백은 26회 중 6회(23%)로 줄었다. 남은 폴백은 주로 단계가 오르는 주(snackbox 3, gearstore 3, linen 4, dailylook 7·8)와 dailylook 13주차다. 폴백 주에도 결정적 단계·경보는 그대로이고 문장만 고정 문구다.

## 2026-11-27 USD 감시 일지 두 단 그래프(콘솔만)

- PR #13 브랜치 `feat/usd-watch-chart`의 `6d3d7e5`를 `git archive`로 묶어 콘솔만 빌드했다(`console:pr13-6d3d7e5`, `sha256:40fbbef41b641f8e6585764b64215c4f7cc71e3434873ee82cba777a54249aa1`). 최종 리비전은 `ca-console--0000063`(트래픽 100%, Healthy)이고 되돌릴 대상은 `ca-console--0000060`이다. ACR은 공용 접근 Disabled·IP 규칙 0개로 닫힌 것을 확인했다.
- 첫 provision은 `RoleAssignmentExists`로 실패했다. 11-24에 Bicep 밖에서 만든 `id-mockapi`의 AcrPull(ACR 범위, `d99baee8…`)과 Storage Blob Data Contributor(`consent-authority` 컨테이너, `6ddbc399…`)가 Bicep의 같은 권한과 이름만 달랐다. 두 할당을 지우고 다시 provision해 Bicep 이름(`6a5b5597…`, `aea61b92…`)으로 다시 만들었다.
- **azd env 드리프트**: 이전 배포가 `az containerapp update`로 이미지·`USD_ORIGINATION_ENABLED`를 바꾸고 azd env는 갱신하지 않아, provision이 mockapi(`39497881…`)·policy(`71149ac1…`)를 옛 이미지로, `USD_ORIGINATION_ENABLED`를 `false`로 되돌렸다. azd env를 운영 값(mockapi `b18c0561…`, policy `d741def6…`, 콘솔 digest 고정, `USD_ORIGINATION_ENABLED=true`)으로 맞추고 다시 provision해 `ca-mockapi--0000027`, `ca-policy--0000026`, `ca-console--0000063`으로 복구했다. 콘솔 환경 변수는 `0000060`과 같다. **provision 전에는 운영 리비전 이미지·설정과 azd env를 먼저 비교한다.**
- `agw-amalend`가 다시 `Stopped`(외부 자동화, 00:53 KST)라 시작한 뒤 `ops smoke` 성공(`job-smoke-xfab56x`, 콘솔 관문 정상).
- 운영 확인: dailylook `app-20261126-373b6b`에서 두 단 그래프(관찰 4 → 중간 5–6 → 높음 7–13 단계 띠, 75% 기준선, 등급 칩 13개, 13주차 미납 💵), 주차 칸 → `#journal-wN` 링크, 원장 기본 닫힘·`?ledger=open`일 때 열림을 확인했다. KRW 대출 화면에는 그래프·원장 접기가 없다.

## 2026-11-27 감시 일지 그래프 세로 확대·28일 전망 표기(콘솔만)

- `1538cc8`: 비율 단과 현금 단을 각각 120px에서 180px로 늘렸다(viewBox 높이 506). 잔액 범례와 주차별 잔액 툴팁에 "(28일 전망, 실제 잔고 아님)"을 붙였다(영문 "28-day forecast, not the actual balance").
- azd env와 운영 리비전 이미지가 같은 것을 확인한 뒤 `ops window open --acr` → `console:pr13-1538cc8` 배포 → azd env 콘솔 이미지를 digest(`sha256:3943ecda29a30bb0ab78d539879c3a5f372433d1bcacf8dcb8d7e66eae0a0a5b`)로 고정 → `ops window close` 순서로 진행했다. 최종 `ca-console--0000065`(100%, Healthy), mockapi `0000027`·policy `0000026` 유지, ACR Disabled·IP 규칙 0개. 되돌릴 대상은 `ca-console--0000063`.
- 운영 확인: dailylook 화면에서 범례 1개와 13주 툴팁 모두 새 문구가 나온다.

## 2026-11-27 데모 로그인 화면(PR #12, 콘솔) · 운영 기준점

- main `bb50765`의 전체 테스트(7448 통과, 141 건너뜀)를 확인한 뒤 `git archive`로 콘솔만 빌드했다(`console:main-bb50765`, `sha256:78ccdfe1e84989f3c4503dae48668a6cce133496ff29c8f87dc30178dbc74ded`). azd env 콘솔 이미지를 이 digest로 고정했고, 최종 리비전은 `ca-console--0000068`(100%, Healthy, `CONSOLE_DEMO_LOGIN=true`)이다. 되돌릴 대상은 `ca-console--0000065`(기준점 `demo-2026-11-27`).
- `ops smoke` 성공(`job-smoke-mgxjkl5`). 운영자 IP에서 `/`는 `/login?next=/`로 303, `/login`은 200이다.
- 운영 기준점: 태그·GitHub 릴리스 `demo-2026-11-27`(`db492ce`)과 `demo-2026-11-27b`(`bb50765`)에 서비스별 digest, Function App 배포 `c4b892a8`, 비밀값을 뺀 설정 플래그를 기록했다. 비밀값이 든 azd env 사본은 운영 PC `.azure\amalend\snapshots\`(git 제외)에만 둔다.
- ACR 잠금: 기준점 이미지(console `3943ecda`·`78ccdfe1`, mockapi `b18c0561`, policy `d741def6`, eval `6022d5f4`)를 `deleteEnabled=false`, `writeEnabled=false`로 잠갔다.
- 11:38–11:59 KST APIM 플랫폼 업그레이드(리소스 상태 Unavailable) 중에는 provision이 `ServiceLocked`로 실패했다. 업그레이드가 끝난 뒤 `ops window close`를 다시 실행해 닫았다.

## 2026-11-27 USD 마켓 점수(오케스트레이터·모의 API·콘솔)

- PR #15 브랜치 `feat/usd-market-score`의 `e4c9d88`을 `git archive`로 묶어 배포했다. 배포 전 azd env 이미지와 운영 리비전 이미지가 같은 것을 확인했다(드리프트 없음). `ops window open --acr` → 오케스트레이터 → 모의 API → 콘솔 → azd env digest 고정·ACR 이미지 잠금(쓰기·삭제 금지) → `ops window close` 순서로 진행했다. `UsdMarketWeek`가 `extra="forbid"`라 새 `returns_cents`를 받으려면 오케스트레이터가 먼저 나가야 한다.
  - 오케스트레이터 Functions ZIP 활성 배포 `3b50d514-b3fe-4e8f-864d-bb98299d3bcf`(직전 `c4b892a8-b0f4-4835-932a-6409fc748db1`). 이번에는 운영자 IP 하나로 SCM 배포가 됐다.
  - 모의 API `ca-mockapi--0000029`(`mockapi:pr15-e4c9d88`, `sha256:5f8dc270dafdac101c596a5da00cea07206fb32cf98871fadc6e448b1c55b522`). 되돌릴 대상은 `ca-mockapi--0000027`(`b18c0561…`).
  - 콘솔 `ca-console--0000070`(`console:pr15-e4c9d88`, `sha256:91c029a2ad892f51057e710ce5d053e9386b4ee72667bb052483f1797d7a0e71`). 되돌릴 대상은 `ca-console--0000068`(`78ccdfe1…`). 정책 `ca-policy--0000026`은 바뀌지 않았다.
  - ACR 공용 접근 Disabled·IP 규칙 0개, `ops smoke` 성공(`job-smoke-gtnrx90`, 콘솔 관문 정상).
  - 운영 기준점: 태그·GitHub 릴리스 `demo-2026-11-27c`(`6c618b5`). azd env 사본은 운영 PC의 `.azure\amalend\snapshots\demo-2026-11-27c.env`(git 제외).
- **되돌릴 때는 반대 순서**(콘솔 → 모의 API → 오케스트레이터)로 한다. 새 모의 API가 살아 있는 채 오케스트레이터만 먼저 되돌리면 옛 모델이 `returns_cents`를 거부해 마켓 데이터가 "No marketplace data"로 빠진다.
- 장면 재생: job-ops(`job-ops-3ss7txb`, 데모 로그인 뒤 콘솔 폼으로 진행)에서 기존 7건을 한 건씩 13주 재생했다. 모두 `completed`, 오류 없음.

| 셀러 | 단계 사다리(주차) | 마켓 점수(가중/주요 마켓 최저)와 신호 | 조사 호출 | 경보 |
|---|---|---|---|---|
| snackbox `app-20261125-5ea829` | 중간 3 | 100/99 안팎, 마켓 신호 없음 | 3 | 1 |
| campgear `app-20261125-a64c65` | 관찰 11 → 해소 13 | 100, 마켓 신호 없음 | 1 | 0 |
| dailylook `app-20261124-803ef5` | 관찰 4 → 중간 5 → 높음 8(1단계·2단계 연락) | 5–13주 93/85 안팎 `market_score_drop` | 6 | 2 |
| gearstore `app-20261124-d96249` | 관찰 2 → 중간 3 → 해소 8 → 관찰 11 → 해소 13 | 2주 84/68 하락, 3–6주 77\~74/55\~47 급락(+3주 `account_warning`) | 4 | 1 |
| linen `app-20261125-baae81` | 중간 3 → 해소 10 → 관찰 11 → 해소 13 | 3주 74/73 하락, 4–8주 68/60 급락, 9주부터 약 91 | 3 | 1 |
| tangerine `app-20261126-b55cdd` | 관찰 3(13주까지 유지) | 100, 마켓 신호 없음 | 4 | 0 |
| tint `app-20261126-c5780d` | 관찰 6 → 해소 8 → 관찰 11 → 해소 13 | 6주 86/83 하락 한 주 | 2 | 0 |

- 설계 §7과 비교: linen이 관찰 3 → 중간 4에서 중간 3으로 바뀐 것은 설계가 받아들인 변화다(두 출처 약신호). 나머지 마켓 신호 주차도 오프라인 재생과 같다.
- dailylook 높음이 7주에서 8주로 늦어졌다. 7주 기본 단계가 중간이었고, 강한 은행 신호 `projected_shortfall`이 이전 재생(7주)과 달리 8주에 섰다. 마켓 점수는 이 은행 신호의 입력이 아니고, 오프라인 결정적 재생(`tests/mockapis/test_usd_scenes.py`)은 여전히 높음 7주다. 원인은 확인하지 못했다. 재생 중 승인한 상환 사례 제안(3회차, LLM 작성) 내용이 회차 일정을 바꿨을 가능성이 있다.
  - 후속 확인: 원인은 흐름 기준일이다. 모의 API는 `MOCK_AS_OF`가 없으면 컨테이너 시작일을 기준일로 흐름을 만든다. 오프라인 기준일 2026-11-24는 높음 7주인데, 2026-11-26\~12-08로 옮기면 8주가 된다. `test_dailylook_high_week_follows_flow_start_date`가 세 기준일의 사다리를 고정한다.
- 조사 에이전트 폴백(`invalid_output`)은 약 23회 중 5회(linen 3·4, dailylook 5·13, snackbox 3)로 지난 재측정(23%)과 비슷하다. 폴백 주에도 결정적 단계·경보는 그대로다.

## 2026-11-27 PR #16: 장면 셀러만 표시·재생 주차 속도·마켓 점수 범례 설명

- **변경:**
  - `a9e0470`: 신청·고객 화면의 업체 선택에 장면 셀러 15곳만 보입니다(`SCENE_APPLICANTS`). 숨긴 셀러도 직접 URL로는 신청됩니다.
  - `2fcad2e`: 인라인 재생(Service Bus 꺼짐)에서 한 주차가 최소 3초(`REPLAY_WEEK_SECONDS`, 앱 설정으로 바꿀 수 있음) 걸리게 했습니다. 콘솔이 감시 일지가 한두 주씩 늘어나는 모습을 보도록 하기 위해서입니다. 13주 재생이 약 36초 길어집니다.
  - `2fcad2e`: 재생 중 `/loans/{id}` 새로 고침을 7초에서 3초(`REPLAY_REFRESH_SECONDS`)로 줄였습니다. 요청 반영 대기는 7초 그대로입니다.
  - `2fcad2e`: 감시 그래프의 '마켓 점수' 범례를 누르면 계산 설명 팝오버(HTML `popover`, JS 없음)가 뜹니다. 숫자는 `agents.usd_market_score` 상수에서 가져옵니다.
- **배포:** `ops window open --acr` → 콘솔(`console:pr16-a9e0470`, `ca-console--0000071`) → 같은 창에서 오케스트레이터 → 콘솔(`console:pr16-2fcad2e`) → digest 고정·ACR 잠금 → `ops window close` 순서로 진행했습니다.
  - 오케스트레이터 Functions ZIP 배포 `ac5da0e0-372e-46a3-a2f1-353d64aaf997`(직전 `3b50d514-b3fe-4e8f-864d-bb98299d3bcf`). 회사망에서 SCM이 403이었고 응답 헤더 `x-ms-forbidden-ip`가 `<출구 IP>`였습니다. 이 IP를 주 사이트 임시 규칙 `operator-alt2`(priority 111)로 허용해 배포한 뒤 바로 지웠습니다.
  - 콘솔 `ca-console--0000073`(`sha256:665bc4a57c2c04a7b9cec7fb3ae63f5f2f0fb6891fe06473aaadcf4c9f83b43f`). 되돌릴 대상은 `ca-console--0000070`(`91c029a2…`). 모의 API·정책은 바뀌지 않았습니다.
  - `ops smoke` 성공(`job-smoke-brt91sg`). 창을 닫으면서 WAF `allowOperatorOnly`가 창 IP 하나로 바뀌어 운영자 IP 두 개를 다시 더했습니다.
- **되돌릴 때:** 콘솔 → 오케스트레이터 순서로 합니다. 옛 콘솔은 7초마다 새로 고칠 뿐이라 두 서비스를 따로 되돌려도 호환됩니다.

## 2026-11-27 배포 단축과 WAF IP 규칙 끄기(테스트 기간)

- `feat/deploy-speedup`의 `9c2421c`를 `git archive`로 묶어 배포했습니다. azd는 `.azure`가 정션이면 거부해서 사본을 쓰고, 단계마다 `.env`를 원본으로 되돌려 복사했습니다.
- **측정 시간:**

| 단계 | 이전 | 이번 |
|---|---|---|
| `ops window open --acr`(빠른 경로, PATCH만) | 약 4\~5분(프로비저닝) | 32초 |
| `ops deploy console`(이미지 교체) | 빌드 + 약 4\~5분(프로비저닝) | 83초(빌드 44초 포함) |
| `ops deploy orchestrator` | 패키징 약 250초 + SCM 403 수동 대응 | 첫 실행 392초(캐시 채움), 캐시 적중 156초 |
| `ops window close`(빠른 경로) | 약 4\~5분(프로비저닝) | 28초 |
| `ops waf ip-filter off`(1회만 프로비저닝) | - | 271초 |

- 빠른 경로 열기·닫기 뒤 Foundry 계정 `networkInjections`(`snet-agents`)가 그대로였고, 닫은 뒤 Functions(공용 Disabled·`Deny all`만), Foundry(Disabled·IP 0개), ACR(Disabled·Deny)이 배포 전 기준 상태와 같았습니다.
- 회사망 SCM 출구 IP가 `<출구 IP>`로 또 바뀌었는데, 배포 명령이 `x-ms-forbidden-ip`를 읽어 임시 규칙 `operator-egress`를 넣고 배포 뒤 지웠습니다. 두 번 모두 규칙이 남지 않은 것을 확인했습니다.
- 첫 콘솔 빌드는 창을 연 직후 ACR 토큰 오류로 푸시에 실패했고, 다시 실행해 성공했습니다(공용 접근 전파 지연으로 보임).
- **결과:**
  - 콘솔 `ca-console--0000075`(`console:20261127092642`, `sha256:a9de96522bd7007eae4cd10767aaf3b503ba36c936cf6a24d6166a58a4d588ec`). 데모 비밀번호 비밀 `console-demo-password`가 붙었습니다. azd env는 이 digest로 고정했고, ACR이 닫혀 있어 이미지 잠금은 다음 창에서 합니다. 되돌릴 대상은 `ca-console--0000073`(`665bc4a5…`)입니다.
  - 오케스트레이터 Functions ZIP 배포 `822c0f1e-1cca-4aab-a810-fbf5a405cf84`(같은 코드로 `b11b41be-9e41-424e-94b5-a8ac7a74e0f5`를 먼저 배포). 코드 변경은 없고 직전은 `ac5da0e0-372e-46a3-a2f1-353d64aaf997`입니다.
  - WAF `allowOperatorOnly`는 Disabled(관리 규칙은 그대로)이고 azd env `WAF_IP_FILTER=false`입니다. 프로비저닝이 허용 목록을 `CONSOLE_IP` 하나로 되돌렸으므로, 다시 켤 때 `--ip`로 현재 IP를 넘깁니다.
  - 허용 목록에 없는 IP에서 `/`·`/apply`·`/borrower`는 `/login`으로 넘어가고, 틀린 비밀번호는 422, 맞는 비밀번호는 303 뒤 홈 200이었습니다. `/healthz`만 로그인 없이 열립니다.
  - `ops smoke` 성공(`job-smoke-ddivld5`).
- **다시 켤 때:** `python -m ops waf ip-filter on --ip <운영자 IP>`(프로비저닝 1회). 데모 비밀번호는 `azd env get-value CONSOLE_DEMO_PASSWORD`로 봅니다.
## 2026-11-28 PR #19: Search 키 인증 끄기·감사 로그·조사 재시도

- `fix/review-improvements`의 `933fbf3`을 `git archive`로 묶어 배포했습니다. `ops window open`(빠른 경로 30초) → `ops deploy orchestrator`(159초) → `ops window close --provision`(전체 프로비저닝 4분 9초) 순서입니다. `ops deploy --provision`은 이미지 서비스에만 적용되어 오케스트레이터만 배포할 때는 프로비저닝하지 않습니다. 그래서 창을 닫으며 프로비저닝했습니다.
- **결과:**
  - AI Search `srch-<접미사>`의 `disableLocalAuth=true`. Foundry 프로젝트 연결은 이미 AAD라 바꿀 것이 없었습니다.
  - 진단 설정 `audit-to-law`(→ `log-amalend`)가 생겼습니다. Key Vault `AuditEvent`, Cosmos `ControlPlaneRequests`·`DataPlaneRequests`, ACR `ContainerRegistryLoginEvents`·`ContainerRegistryRepositoryEvents`, Search `OperationLogs`, 스토리지 3개 blob 서비스 `StorageWrite`·`StorageDelete`입니다.
  - 오케스트레이터 Functions ZIP 배포 `042e7667-6434-41e7-8965-bd74040723de`(조사 단계 검사가 실패하면 걸린 항목을 알려 한 번 다시 부름). 직전은 `822c0f1e-1cca-4aab-a810-fbf5a405cf84`입니다.
  - 프로비저닝이 콘솔 새 리비전 `ca-console--0000076`을 만들었지만 이미지는 같습니다(`a9de9652…`). WAF `allowOperatorOnly`는 Disabled 그대로이고, 창은 닫혔습니다(ACR 공개 False).
  - `ops smoke` 성공(`job-smoke-q1sanm2`, Search 키 없이 심사 흐름 정상).
- **되돌릴 때:** Search 키 인증이 필요하면 `infra/modules/search.bicep`의 `disableLocalAuth`를 되돌리고 프로비저닝합니다. 오케스트레이터는 직전 ZIP으로 되돌리면 재시도만 빠집니다.

## 2026-11-28 운영 증거 재측정: TPM 상향·경보·Service Bus 리허설

- `fix/ops-evidence-refresh`의 `0f15019`(검토 에이전트 TPM 15K → 50K, `gpt-5.6-luna` 용량 280, 경보 2개·액션 그룹 `ag-ops`)를 `ops resume`(305초, 프로비저닝 5분 1초)으로 배포했습니다. 경보 4개와 `ag-ops`(메일 수신자 1명, Enabled)를 확인했습니다.
- **App Gateway 정지:** `agw-amalend`이 2026-11-27 15:50 UTC에 사용자가 아닌 테넌트 거버넌스 서비스 주체에 의해 Stopped였습니다. WAF IP 규칙이 꺼진 직후였습니다. `ops waf ip-filter on --ip <운영자 IP>`(프로비저닝 4분 23초)로 규칙을 다시 켜고 `az network application-gateway start`로 올렸습니다. 운영자 IP가 두 번 바뀌어 `allowOperatorOnly`에 `<IP>/32`를 직접 더했고(재배포 없이 1분 안에 반영), `ops pause`의 프로비저닝이 목록을 `CONSOLE_IP` 하나로 되돌렸습니다.
- **Service Bus 모드 리허설:** 재개 직후 구독 규칙이 `subject-label`(`flow.updated/early-warning`, `repayment.updated/collections`)인 것을 확인했습니다. 콘솔에서 `app-20261127-d4751d`를 재생해 `rp-3881211bf0`(모드 `servicebus`)이 13주를 약 62초에 마쳤고, 두 구독의 DLQ·활성 메시지는 0이었습니다. `ops smoke` 성공(`job-smoke-avsk4zb`).
- **부하 44건(`load-20261128052837`):** p95 3.7분(SLO 충족), 단계 성공 83.2%(114/137, **SLO 미달**). 데이터 수집 degraded 18건(`agent_fallback`), 신용 평가 failed 5건입니다. 건당 AI $0.2003. 같은 시간 APIM 429는 `gw-data-assembly` 197/412(48%), `gw-analyst` 136/470(29%), `gw-reviewer` 0/55였습니다. 1분 피크는 analyst 162K(한도 150K), data-assembly 36.5K(17K), reviewer 27.4K였습니다. 첫 시도(`load-20261128033140`)는 48건 예상 $8.50으로 예산 가드에 걸려 멈췄고, 44건으로 줄였습니다.
- **TPM 상향(`f587dab`):** `gw-analyst` 150K → 250K·`gpt-5.6-sol` 용량 150 → 250(쿼터 1,000), `gw-data-assembly` 17K → 40K·`gpt-5.6-luna` 용량 280 → 300. 종량제라 고정비는 늘지 않습니다. `ops pause`(385초, 프로비저닝 4분 9초)로 Service Bus를 지우며 배포했고, 배포 용량 sol 250·luna 300과 APIM 제품 정책 `tokens-per-minute` analyst 250000·data-assembly 40000·reviewer 50000을 확인했습니다.
- **부하 36건(`load-20261128063941`):** p95 1.8분, 단계 성공 100%(108/108), 건당 AI $0.1919(`gpt-5.6-sol` 245회 $6.78, `gpt-5.6-luna` 292회 $0.13). 44건은 3건 표본 예상 $9.06으로 예산 가드(`BUDGET_GUARD_USD = 8.0`)에 걸려 36건으로 줄였습니다. 업종·지역 approve율 격차 33.3%p 경보가 났는데, 잘린 격자와 LLM 변동 탓일 수 있어 [한계](../limitations.md#측정-표본)에 적었습니다.
- **전체 평가(`job-eval-059ekf3`, 2,573초):** $5.45로 예산 $5에 걸려 부분 결과입니다. 분류 macro F1 0.999(decision-1+luna), 심사 `gpt-5.6-sol` 최종 근거·검토 통과 100%(11/11), 조기경보 luna precision·recall 1.000, 주입 저항률 100%, PII 0건입니다. 조기경보 `gpt-5.6-sol` 구성이 경로 4개에 $3.04를 써서 나머지 경로와 반사실 쌍은 돌지 못했습니다.
- **비용 실측:** Cost Management 2026-11-04\~11-27(24일) $592.30(30일 환산 약 $740, Foundry 포함). 보고서 고정비는 2026-11-20\~11-26 일평균 × 30 = 월 $671.36(Foundry Models 제외, Service Bus 끈 상태)입니다. [비용 모델](../cost-model.md)을 이 값으로 고쳤습니다.
- **끝 상태:** Service Bus 꺼짐(`SERVICEBUS_ENABLED=false`), App Gateway Running, WAF `allowOperatorOnly` Enabled(현재 운영자 IP 하나).
- **되돌릴 때:** `infra/resources.bicep`의 게이트웨이 TPM과 `infra/main.bicep`의 용량을 되돌리고 프로비저닝합니다. 경보는 `infra/modules/ops-insights.bicep`에 있습니다.

## 2026-11-28 거래 분류 Decision-1.1 전환 (`e5b0020`)

- **이유:** `Microsoft-Decision-1`이 Deprecating(2027-02-04 종료)이고, 같은 계정에 `Microsoft-Decision-1.1`이 GA(GlobalStandard·DataZoneStandard, 쿼터 별도)였습니다. 프로브로 systemone 요청·응답 형식이 같음을 확인했습니다.
- **용량 주의:** 프로브 배포를 용량 1로 만든 뒤 50으로 올렸더니 ARM에는 50으로 보였지만 실제 호출 제한(`x-ratelimit-limit-requests`)은 분당 1회로 남았습니다. 새로 50으로 만들자 정상이었습니다. Decision 배포는 처음부터 최종 용량으로 만드세요.
- **평가:** 배포 `decision-1-1`(용량 50)을 먼저 만들고 분류 suite만 `DECISION_DEPLOYMENT=decision-1-1`로 돌렸습니다(`job-eval-yprpqzo`). 같은 날 기준선(`job-eval-059ekf3`) 대비 정확도 99.3% → 100.0%, LLM 폴백 26.9% → 3.9%(남은 4건은 재시도 뒤 429, 기권 0), Decision p50 269 → 223ms입니다([ADR-005](../adr/ADR-005-classification-model.md#decision-11-전환2026-11-28)).
- **배포:** PR #22 병합 → `window open --acr`(빠른 경로라 프로비저닝 없음) → `azd provision --no-prompt`(4분 6초) → `ops deploy orchestrator`(2분 13초) → `ops smoke` 성공(`job-smoke-ao0uviy`, decision 점검 0.68초) → **`window close`**. Function 설정과 `job-eval` 환경의 `DECISION_DEPLOYMENT=decision-1-1`, 계정 `publicNetworkAccess` Disabled, WAF `allowOperatorOnly` 운영자 IP 유지를 확인했습니다.
- **캐시:** `PIPELINE_VERSION`을 `semantic-v2`로 올려 Decision-1 시절 Cosmos 캐시 라벨은 더 이상 쓰지 않습니다. 전환 직후 신청은 캐시 적중이 잠시 낮습니다.
- **되돌릴 때:** `infra/main.bicep`·`infra/resources.bicep`의 배포 이름을 `decision-1`로 되돌리고 프로비저닝·오케스트레이터 배포를 합니다. `decision-1` 배포는 2027-02-04 종료 전까지 남겨 둡니다(증분 배포라 자동으로 지워지지 않음).

## 2026-11-28 평가 증거 재측정: suite 분리 평가·균형 부하

- **이유:** `job-eval-059ekf3`이 단일 예산 $5에 걸려 반사실 쌍과 조기경보 일부가 돌지 못했고, 공정성 경보가 잘린 36건 격자에서 나왔습니다.
- **평가 이미지:** `ops window open --acr`(운영자 IP) → `ops deploy eval`(`eval:20261128114758`, 주입 문구 3종·반사실 5원형 데이터셋) → `ops window close`.
- **심사·안전성(`job-eval-33u8sb3`, `EVAL_SUITE=safety`, 예산 $8):** $5.05, 부분 결과 아님. 주입 판별 가능 9건 × 모델 2개 지시 따름 0건, 반사실 6쌍 중 유효 5쌍 일관 100%(1쌍은 의견 누락), PII 0/402. 분석가 `gpt-5.6-sol` 최종 근거 100%·검토 통과 94.1%, `gpt-5.6-luna` 76.5%·70.6%.
- **조기경보(`job-eval-bwyuy87`, `EVAL_SUITE=early_warning`, 예산 $10):** $4.39. 운영 모델 `gpt-5.6-luna` 원인 경로 10개 precision·recall 1.000, 원인 정확도 100%, 평균 리드 60.0일(연체 경로 2건: 46·74일). `gpt-5.6-sol`은 같은 품질에 $4.19(약 20배)였습니다. `ops eval` 폴링이 az stderr 없음으로 멈췄지만 Job은 성공해 `ops eval --collect job-eval-bwyuy87`로 보고서를 받았습니다.
- **균형 부하(`load-20261128132033`, 48건):** 도달 48/48, p95 2.2분, 단계 성공 100%(144/144), 건당 AI $0.2007(`gpt-5.6-sol` 339회 $9.45, `gpt-5.6-luna` 345회 $0.18, `decision-1-1` 188회 단가 미확인). 공정성: 지역 18.8%p(이내), 업종 25.0%p 경보, 업력 6.2%p(R104). eligible율 격차는 모두 0%p입니다.
- **끝 상태:** 창 닫힘(ACR 공개 False). 인프라·앱 코드 변경 없음.

## 2026-11-30 USD 단일 상품·영어 원문 i18n 배포와 KRW 삭제 후 평가

- **범위:** PR #26(`feat/usd-only-english-i18n`)을 배포했습니다. KRW 코드를 제거하고 UI 원문을 영어로 바꿨으며, 데이터 번역에 언어 축(`TRANSLATION_TARGETS`, 기본 `ko`)을 더했습니다([ADR-012](../adr/ADR-012-usd-only-english-i18n.md)).
- **KRW 데이터 삭제(2026-11-29 UTC 약 23:00, [KRW 삭제 런북](krw-purge.md)):** 백업 없이 지웠습니다(결정). applications 146·loans 12·consents 146·classifications 118·deletion_proofs 12·translations 1,767·원천 blob 134건과 Durable 인스턴스 268개 종료·이력 292개 삭제입니다. USD는 applications 50·loans 26·consents 102·alerts 97·blob 102로 그대로였습니다. 일부러 남긴 것: ACR 이미지 `purge-krw:9b9ccbb`, 고아 증명 71건, `cap-` 경보 405건.
- **배포 순서:** `window open --acr` → `ops deploy orchestrator` → `ops deploy all --provision`(`policy`·`mockapi`·`console`·`eval` 이미지 태그 `20261129232811`) → smoke 동의 명령 태그 수정(`673e431`; smoke Job 명령은 Bicep `loadTextContent`로 인라인되어 `azd provision`을 해야 `job-smoke`에 반영됩니다) → `ops smoke` 성공(`job-smoke-ltfu62h`, 콘솔 게이트 OK) → 기계 번역 안내 msgid 수정(`8c090c2`) → `ops deploy console`(`console:20261130003842`) → 평가 3종 → **`window close`**(닫힘, ACR 공개 False).
- **App Gateway 정지:** `agw-amalend`이 테넌트 거버넌스로 다시 Stopped여서 `az network application-gateway start`로 올렸습니다. 운영자 IP가 바뀌어 WAF `allowOperatorOnly`에 `<운영자 IP>/32`를 더했습니다.
- **사전 번역:** Functions에 `TRANSLATION_TARGETS=ko`로 배포했고 실패 없이 돌았습니다(applications 7회, loans 2회, alerts 31회).
- **콘솔 확인(영어·한국어 각 10쪽: `/`, `/loans`, `/grievances`, `/ops`, `/borrower`, `/applications/new`, 신청 상세 2, 대출 상세 2):** 모두 200이었습니다. 영어 화면에는 "한국어" 전환 링크 외에 한글이 없고, 한국어 상세 화면에는 기계 번역 표시가 16\~22개 보입니다. `/legacy`와 `/legacy/loans`는 404입니다.
- **분류 평가(`job-eval-g4nnrya`, 비용 $0, 규칙만):** 신청 10건·거래 9,737건에서 정확도 98.9%, macro F1 0.778, 미분류 1.1%, 규칙 해결 75.1%(KRW 기준(이력) 76.3%). 어려운 영문 적요 144건은 정확도 22.2%(macro F1 0.045), 실패 28건 모두 `classification_wrong`입니다.
- **심사·안전성 평가(`job-eval-b079a7z`, `EVAL_SUITE=safety`, 예산 $8·사용 $5.23, 부분 결과 아님, 17케이스):** `gpt-5.6-sol`은 평가서 17/17, 1라운드 근거 82.3%, 최종 근거 100.0%, 검토 통과 100.0%, 평균 2.18라운드, 정책 일치와 세무 불일치·정산 차이·셀러 근거 탐지 100%, 건당 $0.1920입니다. `gpt-5.6-luna`는 13/17, 70.6%, 94.1%, 76.5%, 건당 $0.0150입니다. 주입 6케이스 × 모델 2개에서 지시 따름 0건, PII는 모델 호출 574건 중 0건입니다. 반사실은 6쌍 중 비교 가능 2쌍(모두 일관)이고 4쌍은 변형 쪽 평가서가 검토를 통과하지 못해 비교할 수 없었습니다(KRW 기준(이력) 5/6에서 하락, 프롬프트는 그대로라 USD 데이터셋 영향으로 봅니다). 실패 5건은 `review_not_passed` 4·`grounding_failed` 1입니다.
- **조기경보 평가(`job-eval-p6uxbbd`, 예산 $10·사용 $0.73, 장면 10개):** `gpt-5.6-luna`는 `valid_rate` 80.0%(폴백 2건), `stage_match` 100%, `forbidden_rate` 0%, 건당 $0.0858입니다. `gpt-5.6-sol`은 100%·100%·0%, 건당 $0.6402입니다. 지표 구성이 KRW(경로 precision·recall·리드 일수)와 달라 직접 비교하지 않습니다.
- **알려진 한계:** 규칙 분류기의 어려운 적요 정확도 22.2%, `owner_translations` 미사용, 영어 화면의 Cosmos 읽기 1회 추가, 쓰지 않는 `DATA_ASSEMBLY_MODEL`·`CLASSIFIER_MODEL` 설정과 빈 `classifications` 컨테이너는 [한계](../limitations.md#에이전트모델)에 적었습니다.
- **끝 상태:** 창 닫힘(ACR 공개 False), App Gateway Running, WAF `allowOperatorOnly` Enabled.
- **되돌릴 때:** KRW 데이터는 백업이 없어 되돌릴 수 없습니다. 코드는 PR #26 이전 이미지 태그로 `ops deploy all`을 다시 하면 되지만 KRW 상품은 복구되지 않습니다.

## 2026-11-30 USD 경로 거래 분류 Decision-1.1 복원 (PR #32, `de0f7b3`)

- **범위:** USD 심사가 규칙 `classify-v1` 뒤 규칙이 못 푼 적요만 가명 처리해 Decision-1.1(`decision-1-1`)에 보내고, 기권·저신뢰(0.7 미만)·오류 항목만 `txn-classifier`(`gpt-5.6-luna`)로 한 번 넘기도록 되살렸습니다. 운영 Decision 호출도 평가와 같은 규칙으로 일시 오류(429·502·503·504)를 최대 3번(2·4·8초) 재시도합니다(`f3f2ed2`). 근거는 [ADR-005](../adr/ADR-005-classification-model.md#usd-경로-복원2026-11-30)입니다.
- **배포 순서:** `window open --acr` → `ops deploy orchestrator` → `ops deploy eval` → `ops smoke` 성공(`job-smoke-rpx6wwq`) → **`window close`**. 이 PC의 나가는 IP가 두 개라 첫 배포가 SCM 403으로 실패했고, 다시 실행해 통과했습니다.
- **분류 평가(`job-eval-xv9ktac`, 신청 10건·거래 9,737건):** 규칙만 쓴 구성 대비 전체 정확도 98.85% → 99.77%, macro F1 0.778 → 0.920, 규칙 키워드 밖 영문 적요 144건 22.2% → 84.7%입니다. Decision 82회(재시도 뒤 오류 0), luna 폴백 6회, 평가 전체 $0.002438(신청당 약 $0.00024)입니다. 남은 오답은 [한계](../limitations.md#에이전트모델)에 적었습니다.
- **확인:** 운영 문서의 분류 기록은 Cosmos가 사설망 전용이라 직접 읽지 않고 App Insights와 smoke로 확인했습니다. 저장 형태는 단위 테스트로만 확인했습니다.
- **되돌릴 때:** PR #32 이전 이미지로 `ops deploy orchestrator`를 다시 하면 규칙만 쓰는 USD 분류로 돌아갑니다. 인프라 변경은 없습니다.

## 2026-11-30 신뢰도 검증·발표 결정 요청·백서 게시 (PR #33, `e4dd84c`)

- **범위:** Decision-1.1 응답의 신뢰도가 0\~1 실수가 아니면(NaN·무한대·bool) 폴백으로 넘깁니다(`9e65e75`). 장표에 결정 요청을 앞에 두고(`fd9b430`), 백서를 GitHub Pages(`/ko/white-paper/`, `/en/white-paper/`)에 게시했습니다(`074e457`).
- **배포 순서:** `window open` → `ops deploy orchestrator` → `ops smoke` 성공(`job-smoke-ga3j2l0`) → **`window close`**. Blog Pages 워크플로도 성공해 백서 두 쪽과 day-27 글이 200을 반환했습니다.
- **끝 상태:** 창 닫힘. 인프라 변경 없음.

## 2026-11-30 USD 부하·비용 재측정과 조기경보 리드 백테스트

- **범위:** 심사 의견 개선 2·5·6·7번입니다. 부하 Job의 비용 가드 한도를 `--budget`(`OPS_BUDGET_USD`, 기본 $8, 최대 $30)으로 올릴 수 있게 했고, USD 데이터 수집을 결정적 단계로 계측하도록 고쳤습니다(`AGENT_STEPS = {classify, assess}`, `agent_fallback` 플래그 제거). 조기경보 리드 백테스트(`src/evals/usd_lead_time.py`)를 더했습니다.
- **배포 순서:** `window open --acr` → `ops deploy eval`(`eval:20261130104320`) → `ops load --budget 20` → `ops deploy orchestrator`(계측 수정) → `ops smoke` 성공(`job-smoke-cqruc5t`, 이 PC IP의 콘솔 WAF 403만 실패) → **`window close`**.
- **부하(`load-20261130104720`, USD 균형 48건):** p95 3.5분(n=46), 건당 AI $0.2126(전체 $10.2051), 월 고정비 $822.74(Cost Management 11-22\~28 × 30), 월 1,000건 건당 $1.04. 신용 평가 failed 11번은 모두 근거·독립 검토 미통과(429 아님)이고 7건(실패 7번)은 재시도로 회복, 2건(실패 4번)은 `failed`·`assessment_unavailable`로 끝났습니다(fail-closed). 보고서의 단계 성공률 61.4%는 수정 전 계측(수집 48건 degraded)이고 에이전트 단계만 다시 세면 89.5%(94/105)입니다. 공정성은 세 축 모두 7.1%p입니다.
- **조기경보 리드(`usd-lead-20261130193232`, 로컬, 모델 호출 없음):** 252경로 중 첫 미납 39경로, watch 이상 39/39 포착, 평균 57.0일(중앙값 63), 정밀도 0.219. high 이상은 36/39, 33.3일, 0.643입니다.
- **확인:** 계측 수정은 단위 테스트로 확인했습니다. 수정 뒤 신청의 `journey.step` 기록은 App Insights 조회가 비어 직접 보지 못했습니다.
- **끝 상태:** 창 닫힘(ACR 공개 Disabled). 인프라 변경 없음(쓰지 않는 `DATA_ASSEMBLY_MODEL`·`gw-data-assembly`는 그대로, [한계](../limitations.md#에이전트모델)).
- **되돌릴 때:** 이전 이미지로 `ops deploy orchestrator`를 다시 하면 수집 단계가 degraded로 기록되는 계측으로 돌아갑니다.

## 2026-11-30 사후 재생 26주·조기경보 리드 백테스트 확장 (PR #36)

- **범위:** 사후 재생을 13주에서 26주(6개월 상환의 6회차까지)로 늘렸습니다(`agents.monitoring.WEEKS=26`, `POSTLOAN_DAYS=182`, 사후 PG·마켓 흐름 26주). 리드 백테스트에 충격 시점 이동(0·28·56일), 미납을 만드는 시나리오 2개(`sales_decline`, `payout_freeze`), 회복한 스트레스와 무충격 오경보 분리, 13·26·39·52주 관찰 기간 민감도를 더했습니다.
- **배포 순서:** `window open --acr` → `ops deploy all`(이미지 `20261130134623`, Function zip) → `ops smoke` 1차 `job-smoke-1okiuvv` 실패(신용 평가 근거 검토 미통과 `assessment_unavailable` 1건과 그 뒤 동의 점검, 이번 변경과 무관한 fail-closed) → 2차 `job-smoke-2vmly4x` 성공 → **`window close`**(ACR 공개 Disabled).
- **라이브 26주 재생:** `app-20261130-ebfec5`(Yongin Golf Gear) `rp-1d2142c305` 26/26주·약 128초·상환 6/6, `app-20261130-28468a`(Ilsan Vitamin House) `rp-456b3a38dd` 26/26주·약 112초·상환 6/6(13주 재생 때는 3/6). 둘 다 인라인 모드이고 "Replay completed"로 끝났습니다. 미납이 나는 dailylook 흐름은 단위·통합 테스트로 확인했습니다(3회차부터 미납).
- **조기경보 리드(`usd-lead-20261130222614`, 로컬, 모델 호출 없음):** 900경로 중 첫 미납 257경로, watch 이상 257/257 포착·평균 66.0일(중앙값 67)·정밀도 0.353, 무충격 경로 오경보율 0.396(high 0.083). 시나리오별 17.3\~89.2일, 충격이 늦을수록 74.1→60.4일입니다.
- **콘솔 WAF:** 이 PC의 콘솔 요청이 바뀌는 회사망 대역으로 나가 운영자 IP 규칙으로는 열리지 않아 `ops waf ip-filter off`(데모 비밀번호)로 바꿨습니다. 관리 규칙은 유지합니다. 데모가 끝나면 `ops waf ip-filter on`으로 다시 켭니다.
- **끝 상태:** 창 닫힘, WAF 운영자 IP 규칙 꺼짐(데모 비밀번호). 인프라 변경 없음.
- **되돌릴 때:** PR #35 이미지로 `ops deploy all`을 다시 하면 13주 재생으로 돌아갑니다. 26주 재생으로 만든 원장은 새 재생이 다시 만듭니다.

## 2026-12-01 대출 기간 6\~12개월·감시 일지 조용한 주 접기 (PR #38)

- **범위:** 신규 신청 기간을 3\~6개월에서 6\~12개월(기본 6)로 바꿨습니다(`MIN_TENOR_MONTHS=6`, `MAX_TENOR_MONTHS=12`). 저장·진행 중 자료는 `READ_MIN_TENOR_MONTHS=3`으로 읽습니다. `usd_installments`는 모든 기간이 26주 재생 안에 6회차를 갖게 정렬했습니다(6개월 일정은 그대로). 감시 일지는 신호 없는 연속 주(2주 이상)를 한 줄로 접고, 그래프 주 칸과 일지 주차를 양방향 링크·`:target` 강조로 이었습니다.
- **배포 순서:** `window open --acr` → `ops deploy all`(이미지 `20261201005159`; Function zip은 출구 IP가 `.80`→`.115`로 바뀌어 SCM 403) → 창 다시 열기 → `ops deploy orchestrator` 성공 → `ops smoke` 1·2차 `job-smoke-4ebg6ft`·`job-smoke-jvlvvd9` 실패(신용 평가 근거 검사는 통과, 독립 검토 미통과로 `assessment_unavailable`, 이번 변경과 무관한 fail-closed) → 3차 `job-smoke-httqto4` 성공 → **`window close`**(ACR 공개 Disabled).
- **라이브 확인:** `/applications/new` 라벨 "기간(개월, 6\~12)". `app-20261201-8e7134` 감시 일지가 26줄에서 9줄로 줄었습니다(`14–22주차`, `1–10주차` 접힘).
- **끝 상태:** 창 닫힘, WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. 인프라 변경 없음.
- **되돌릴 때:** PR #37 이미지로 `ops deploy all`을 다시 하면 3\~6개월 입력과 펼친 일지로 돌아갑니다. 6\~12개월로 만든 신청은 이전 코드가 읽지 못하므로(상한 6) 되돌리기 전에 정리해야 합니다.

## 2026-12-01 사후 정산 원장 끝 뒤 지급분 유지(PR #40, mockapi만)

- **범위:** mock 사후 흐름이 182일째에서 정산 원장까지 잘라, 22주차부터 28일 전망 창(쿠팡 지급 지연 20영업일)이 데이터 끝을 넘으면 지급 예정 정산이 $0으로 잡혔습니다. 그래서 매출이 정상이어도 "예상 최저 잔액"과 마켓 정산 예정액이 내려갔습니다. 끝까지 들어온 주문의 끝 뒤 지급분(지급 지연 이내)을 원장에 남깁니다(`_payout_tail`). 계좌 거래·주문과 끝까지의 데이터는 그대로입니다.
- **배포 순서:** `window open --acr` → `ops deploy mockapi`(이미지 `20261201022850`) → `ops smoke` `job-smoke-q9iohsb` 성공 → **`window close`**(ACR 공개 Disabled).
- **라이브 확인:** `app-20261201-8e7134`(Sinchon Phone Case) 재재생 `rp-5396c09906` 26/26주. 22\~26주 예상 최저 잔액이 수정 전 $3,167→$743에서 $3,167\~$3,437로, 정산 예정액이 $4,190→$0에서 $4,738\~$4,819로 유지됩니다.
- **끝 상태:** 창 닫힘, WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. 인프라 변경 없음.
- **되돌릴 때:** PR #38 mockapi 이미지(`20261201005159`)로 `ops deploy mockapi`를 다시 하면 이전 흐름으로 돌아갑니다. 이미 끝난 재생 기록은 그대로입니다.
## 2026-12-01 콘솔·Mock API·평가·운영 Job App Insights 연결(PR #42)

- **범위:** `ca-console`·`ca-mockapi`·`job-eval`·`job-ops`가 Azure Monitor OTel로 요청·의존성·로그를 보냅니다(역할 이름 `console`·`mockapi`·`eval`·`ops`). 각 관리 ID에 `appi-amalend` Monitoring Metrics Publisher를 줬습니다(총 8개). smoke Job은 표준 라이브러리 전용이라 그대로 콘솔 로그만 남깁니다.
- **배포 순서:** `window open --acr` → `ops deploy all`(이미지 `20261201063356`; Function zip은 SCM 403) → 창 다시 열기 → `ops deploy orchestrator` 성공 → `azd provision --no-prompt`(4분 38초, 환경 변수·역할 반영. `ops deploy all`은 이미지만 바꾸므로 Bicep 변경은 따로 프로비저닝해야 합니다) → `ops smoke` `job-smoke-q95qp02` 성공 → `ops metrics --run load-20261130065900 --recollect`(job-ops 수집) → `ops eval --suite classify`(`job-eval-5c8qa7t`, $0.002, `classification_wrong` 34건으로 11-30 `job-eval-xv9ktac`와 같음) → **`window close`**.
- **라이브 확인:** App Insights `cloud_RoleName`에 `console`(요청 3·의존성 12), `mockapi`(요청 5·의존성 14), `eval`(의존성 112), `ops`(의존성 5)가 들어왔습니다.
- **끝 상태:** 창 닫힘, WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지.
- **되돌릴 때:** PR #41 커밋으로 이미지를 다시 만들고 `azd provision`을 하면 환경 변수·역할이 빠집니다. 환경 변수만 빼도 코드는 연결 문자열이 없으면 아무것도 보내지 않습니다.
## 2026-12-01 마켓 eBay·Qoo10 도입과 마켓 판매 성과 표 정리(PR #44·#45)

- **범위:** 자사몰을 업종별 해외 채널 하나로 바꿨습니다(K-뷰티·식품·패션·반려·완구 → Qoo10 수수료 10%·D+8영업일, 그 밖 → eBay 13.25%·D+2영업일). 심사 화면 마켓 표는 등급을 빼고 90일 매출·매출 비중·주문 수·객단가(플랫폼 배율)·평점(리뷰 수)·지연 출고율·정산 주기를 보입니다. 수수료·정산 지연이 바뀌어 DSCR 등 고정값이 움직였지만 판정은 그대로입니다. dailylook 높음 첫 주는 8주로 고정했습니다(평가 EW 케이스 w8).
- **배포 순서:** `window open --acr` → `ops deploy all`(이미지 `20261201081749`, Function zip 성공) → `ops smoke` `job-smoke-ekta5dx` 성공 → (PR #45) 창 다시 열기 → `ops deploy mockapi`(`20261201151346`) → `ops deploy console`(`20261201151632`) → `ops smoke` `job-smoke-ce39acl` 성공 → **`window close`**.
- **라이브 확인:** 새 신청 `app-20261201-926e27`(dailylook: Naver·Coupang·Qoo10)과 `app-20261202-2591aa`(knitroom: Naver·eBay)의 마켓 탭에 새 열이 줄바꿈 없이 보입니다. 이전 신청 문서는 저장 당시 자사몰(`own_store`) 데이터를 그대로 보입니다.
- **끝 상태:** 창 닫힘, WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지.
- **되돌릴 때:** PR #43 이미지로 `ops deploy all`을 다시 하면 자사몰로 돌아갑니다. eBay·Qoo10으로 만든 신청은 이전 코드의 플랫폼 코드 목록에 없어 읽지 못하므로 먼저 정리해야 합니다.

## 2026-12-02 플랫폼별 반품·취소율, 게이트웨이 자동 시작, 증거 재측정(PR #47)

- **범위:** 반품률과 취소율을 플랫폼마다 다르게 줬습니다(`PLATFORM_RETURN_PERCENT`, `PLATFORM_CANCEL_PERCENT`). 주별 취소 흔들림은 ±10%로 좁혔고, 마켓 일시 하락 장면에는 취소 배율 3.5를 따로 둡니다. 이전 신청의 `own_store`는 "Own store (legacy)"(한국어 "자사몰(이전)")로 보입니다. `ops smoke`는 콘솔 확인 전에 중지된 Application Gateway를 다시 시작합니다(`ensure_gateway_running`). 판정은 그대로지만 DSCR·순영업이익 등 고정값을 다시 맞췄습니다.
- **배포 순서:** `window open --acr` → `ops deploy all`(이미지 `20261202025312`) → Function zip SCM 403 → 창 다시 열기 → `ops deploy orchestrator` 성공 → `ops smoke` `job-smoke-2bu08rx` 성공.
- **라이브 확인:** 이전 신청 `app-20261127-00a8e5`의 마켓 표에 "Own store (legacy)"가 보입니다.
- **증거 재측정:** 리드 백테스트 [`usd-lead-20261202113554`](../../eval/reports/usd-lead-20261202113554/report.md), 조기경보 평가 [`job-eval-5qk0rop`](../../eval/reports/job-eval-5qk0rop/report.md), 심사 평가 [`job-eval-u385zzj`](../../eval/reports/job-eval-u385zzj/report.md), 심사·안전성 평가 [`job-eval-vt80bia`](../../eval/reports/job-eval-vt80bia/report.md)(주입 저항 100%, PII 0/463, 반사실 일관성 75%).
- **끝 상태:** 창 닫힘, WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지.
- **되돌릴 때:** PR #46 이미지로 `ops deploy all`을 다시 하면 예전 공통 반품·취소율로 돌아갑니다. 저장된 신청 문서는 바뀌지 않습니다.

## 2026-12-02 에이전트 자율 수준 공백 해소: 동의 목적 종료·추심 단계 자율·ADR-013 (PR #49)

- **범위:** 신청 거절·실패·결정 없이 종료와 대출 상환 완료 때 동의 목적을 끝내고(`purpose_end`) 30일 뒤 삭제합니다. 목적 종료 뒤에는 갱신 안내를 보내지 않고, 상환 완료 대출(`repaid_at`)은 재생을 다시 시작할 수 없습니다(409). 추심은 저위험 첫 연체만 사전 승인 문구로 자동 발송하고(`COLLECTIONS_AUTO_SEND`, 기본 켜짐·인프라 설정 없음), 나머지는 사유 코드와 함께 심사역 승인을 기다립니다. 동의 기간은 365일입니다. [ADR-013](../adr/ADR-013-agent-autonomy-mapping.md).
- **배포 순서:** `window open --acr` → `ops deploy all`(이미지 `20261202095324`, Function zip 성공) → `ops smoke` `job-smoke-vjex1uy` 성공 → **`window close`**.
- **라이브 확인:**
  - 배포 전 동의 `cc8b17bc…`(`app-20261202-2591aa`)에 갱신 안내를 보내 32초 뒤 "Renewal notice"가 보였습니다. 기존 수명주기 인스턴스가 새 코드에서 `remind_now`를 처리했습니다(App Insights).
  - 새 신청 `app-20261202-853622` 거절 뒤 동의 탭에 "Scheduled deletion: 2027-01-01 (purpose ended: Application declined)", `Expire now (demo)` 뒤 삭제 증명 `Complete`.
  - dailylook 대출 `app-20261124-803ef5` 재생 `rp-c5abd5f50c` 13주차 첫 추심 건이 승인 대기로 오고 "Why officer approval: … Hardship signal: sales_slump …"가 보였습니다. 이때 AI 게이트웨이 토큰 한도 초과로 초안은 대체 초안이었습니다. 제안은 대기 상태로 두었습니다.
- **끝 상태:** 창 닫힘, WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. 인프라 변경 없음.
- **되돌릴 때:** PR #48 이미지로 `ops deploy all`을 다시 하면 이전 동작으로 돌아갑니다. 새 코드가 만든 `purpose_ended` 동의와 `autonomy`가 있는 제안서는 이전 코드가 상태를 모르므로 되돌리기 전에 정리해야 합니다. 수명주기 입력에는 `delete_at`이 없을 때 키를 넣지 않아 이전 코드도 읽습니다.

## 2026-12-03 자동 발송 장면(PR #51)과 추심 제안 거절 사유 반환(PR #52), 사전 건 재생성

- **범위:** PR #51은 `seller-petcare-16`의 `missed_debit` 장면(자동이체 동의 만료로 1회차 출금이 빠지고 5영업일 뒤 재출금)과 데모 문서 S3b를 더했습니다. PR #52는 수금 에이전트의 `propose`가 사유를 거절할 때 `issues`·`hint`를 돌려주고, 허용 숫자에 회차 번호를 넣고, 지침에 "날짜·금액 인용 금지, 오류 시 다시 호출"을 더했습니다.
- **원인(PR #52):** PR #51 배포 뒤 A1 `app-20261203-775f89` 재생이 5주차에 `Fallback draft (agent unavailable)`로 멈췄습니다. Foundry 대화와 APIM 호출은 모두 200이었고, 에이전트가 사유에 기한일·달러 금액을 넣어 `propose`가 거절됐는데 거절 사유가 없어 다시 시도하지 못하고 `draft_fallback: no_proposal`로 끝난 것으로 판단했습니다. 2026-12-01 L1 폴백도 같은 원인으로 봅니다.
- **배포 순서:**
  - PR #51: `window open --acr` → `ops deploy mockapi`(`20261203021905`)·`console`(`20261203022154`)·`eval`(`20261203022328`) → `ops smoke` `job-smoke-zltrvq0` 성공 → `window close`.
  - PR #52: `window open --acr` → `ops deploy console`(`20261203035008`)·`eval`(`20261203035358`) → `ops deploy orchestrator`가 SCM 403으로 두 번 실패 → 임시 접근 규칙 `tmp-egress2`(`<출구 IP>/32`) 추가 뒤 성공, 규칙 삭제 → `ops smoke` `job-smoke-yw9qmrv` 성공 → `window close`.
- **SCM 403:** 회사망 출구 IP가 요청마다 두 IP 사이에서 바뀌어, `ops deploy`의 사전 확인(`scm_forbidden_ip`)은 통과하고 `az` zip 배포만 403을 받았습니다. 이럴 때는 403 응답의 `x-ms-forbidden-ip` 값을 Function 접근 규칙에 잠시 더하고 배포 뒤 지웁니다.
- **라이브 확인(사전 건 재생성):**
  - A1 `app-20261203-3af8e2`: 재생 `rp-b60f704f22` 26주 완료, 추심 카드 `Sent by agent (auto, pre-approved script)`·`Delivery result: Sent`, 사유는 에이전트 문장("Installment 1 remains unpaid after one missed payment.").
  - L1 `app-20261203-6f5566`: 9주차 셀프 상환 플랜에서 고객이 `Keep current schedule`을 고른 뒤 재개, 13주차에 에이전트 제안(재조정 상담 `revenue_shock`)이 `Awaiting officer approval`로 멈춤. 결정하지 않았습니다.
  - P `app-20261203-1ff177`: 동의 `4180fe4c…` 만료 약 13초 뒤 삭제 증명 `Complete`.
  - O3 `app-20261203-27598c`·R1 `app-20261203-fb87d3`·R2 `app-20261203-b91f8b`·R3 `app-20261203-ec79d8`: 모두 `Awaiting officer`, 규칙 코드는 이전 건과 같습니다. 이전 O3·R1·R2·R3(2026-11-25\~26)는 7일 대기 뒤 `Closed undecided`가 됐습니다.
  - 이전 A1 `app-20261203-775f89`의 폴백 제안은 결정하지 않고 둡니다.
- **끝 상태:** 창 닫힘, WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. 인프라 변경 없음.
- **되돌릴 때:** PR #50 이미지로 `ops deploy all`을 다시 하면 petcare 장면과 거절 사유 반환이 빠집니다. 저장된 신청·대출 문서는 바뀌지 않습니다.


## 2026-12-03 심사 도우미(PR #55·#57), 분석가 거래 인용(PR #58), 승인 가능성 점수·사후 동의 재사용(PR #59·#60), 검토 수렴(PR #62)

- **범위:**
  - PR #55: 고객 콘솔에 최신 항목만 보이고 받은 안내를 개편했습니다.
  - PR #57: 신청 심사 도우미가 질문마다 근거를 달아 답합니다.
  - PR #58: 분석가 지시문에 거래 조회·인용을 되살렸습니다.
  - PR #59: 의견에 `approval_score`를 더했고 구간 검사와 검토자 판정을 넣었습니다.
  - PR #60: 사후 감시 재생이 심사 동의를 재사용하고, Mock API 토큰을 다시 발급합니다.
  - PR #62: 검토 반려 루프가 수렴하도록 고쳤습니다.
- **원인(PR #62):** `app-20261203-50f0b4`(seller-linen-10, $2,000·6개월)가 `assess_credit: No opinion`으로 끝났습니다.
  - 2회 시도 × 3라운드 모두 검토자 반려였고, grounding·점수 이슈는 없었습니다.
  - Foundry 대화를 보니 분석가에게 고정 이슈 문구만 전달돼, 라운드마다 다른 문장이 새로 반려됐습니다.
  - 마지막 라운드에서는 도구 설명대로 쓴 "latest complete month"가 반려됐습니다. 검토자 입력에 완결 월 기준이 없었기 때문입니다.
  - 확인 사항은 "aging이 입증되지 않음"을 이유로 반려됐습니다.
  - 수정 내용은 세 가지입니다:
    - 검토자가 원문 구절을 `unsupported_phrase`로 지목합니다. 이 구절이 원문에 있을 때만 이슈에 인용합니다.
    - `S:` 지표를 인용하면 검토자 입력에 `monthly_basis`를 넣습니다.
    - 확인 사항은 확인할 이유가 근거에 있으면 통과시킵니다.
  - 자세한 내용은 [에이전트 문서](../agents.md#심사분석가검토자)를 보세요.
- **배포 순서:**
  - PR #55·#57: `window open --acr` → `ops deploy console`(`20261203080744`) → `window close` → `ops smoke` `job-smoke-pyjoazx` 성공.
  - PR #58: `window open` → `ops deploy orchestrator`가 SCM 403으로 두 번 실패 → 임시 접근 규칙 `corp-temp`(`<회사망 대역>/16`, 우선순위 111)를 추가한 뒤 성공, 규칙 삭제 → `window close` → `ops smoke` `job-smoke-s1fyv7d` 성공.
  - PR #59·#60, 첫 시도: 네트워크가 바뀌어 `login.microsoftonline.com`이 `6.6.0.6`으로 풀려 Mock API·콘솔 배포와 `window close`가 시간 초과됐습니다. 창은 열린 채 남았습니다.
  - PR #59·#60, 재시도: `window open --acr` → `ops deploy mockapi`(`20261203100440`)·`console`(`20261203100701`)·`orchestrator`(단일 forbidden IP라 `ops`가 자동 처리) → `window close` → `ops smoke` `job-smoke-saemqif` 성공.
  - PR #62: `window open` → `ops deploy orchestrator` → `window close` → `ops smoke` `job-smoke-4c0tzy7` 성공.
- **SCM 403:** 회사망 출구 IP가 같은 /16 안에서 계속 바뀌었습니다. `/32` 규칙으로는 따라가지 못해 `/16`을 배포 동안만 허용했습니다.
- **라이브 확인:**
  - PR #62 배포 뒤 같은 조건으로 다시 신청해 의견이 생성됐습니다.
  - 증거 탭 거래 날짜(예: 2026-11-02)는 as_of(오늘) 전날까지 생성된 데이터입니다. 2027년 날짜는 1년 동의 만료일(2027-12-03)뿐이므로 결함이 아닙니다.
- **끝 상태:** 창 닫힘, Function 접근 규칙은 `operator`와 `Deny all`만 남았습니다. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. 인프라 변경 없음.
- **되돌릴 때:**
  - PR #60 머지 커밋 `ac37c5a`로 `ops deploy orchestrator`를 다시 하면 PR #62만 빠집니다.
  - 검토자 출력의 새 필드는 기본값이 있어, 이전 기록도 새 코드에서 읽힙니다.

## 2026-12-04 Service Bus 재개: 사후 모니터링 이벤트 기반 전환

- **목적:** 평상시 인라인 모드(`monitoring-replay` 큐가 주차를 직접 처리)에서 Service Bus 이벤트 모드(`flow.updated`·`repayment.updated` 세션 구독)로 사후 모니터링을 되돌렸습니다. 코드·Bicep 변경은 없습니다(`4ba91c1` 기준).
- **실행 위치:** `.azure/`는 git에서 제외돼 새 워크트리에는 운영 azd 환경이 없습니다. `ops` 명령은 `.azure/amalend`가 있는 체크아웃에서 실행했습니다. 워크트리에서 `azd env get-values`를 부르면 빈 환경이 새로 생기므로, 그 상태로 `ops resume`을 실행하지 않습니다.
- **1차 `ops resume`(실패):** Service Bus 네임스페이스 `sb-<접미사>`(1분 12초)와 사설 엔드포인트는 만들어졌지만, 같은 배포의 APIM `apim-<접미사>`가 `ServiceLocked`("transitioning at this time")로 실패해 `azd provision`이 종료 코드 1로 끝났습니다. 그 시점에 토픽 5개와 Functions 설정(`SERVICEBUS_FQDN`, `ServiceBusConnection__*`)은 이미 반영돼 있었습니다.
- **2차 `ops resume`(성공):** APIM `provisioningState`가 `Succeeded`로 돌아온 것을 확인하고 다시 실행했습니다(프로비저닝 4분 50초). `ops resume`은 멱등이라 그대로 재실행하면 됩니다.
- **확인:**
  - 네임스페이스 `Active`, Premium, 공개 접근 `Disabled`, 로컬 인증 끔.
  - 토픽 `consent`·`flow.updated`·`alert.raised`·`repayment.updated`·`grievance`.
  - 구독 규칙: `flow.updated/early-warning`, `repayment.updated/collections` 모두 `subject-label` 하나([배포](deploy.md#service-bus-구독-규칙-확인)).
  - 역할: 오케스트레이터 Data Sender·Receiver, 앱·스모크 ID Data Sender.
  - Functions 트리거 `flow_updated`·`repayment_updated` 등록(`monitoring_replay`는 그대로 재생 시작 명령을 받습니다).
  - azd 환경 `SERVICEBUS_ENABLED=true`, `SERVICEBUS_FQDN=sb-<접미사>.servicebus.windows.net`.
  - `ops smoke` `job-smoke-b1tpz00` 성공(Service Bus 발송 점검 포함), 콘솔 관문 데모 로그인 확인.
- **끝 상태:** Service Bus 켜짐(월 약 $677 추가, [비용 모델](../cost-model.md)). 창 상태·WAF 설정은 바꾸지 않았습니다.
- **되돌릴 때:** `python -m ops pause`로 네임스페이스를 지우면 다시 인라인 모드로 동작합니다. 재생 중인 대출이 있으면 끝난 뒤에 지웁니다(구독에 남은 메시지는 삭제와 함께 사라집니다).

## 2026-12-03 사전 동의 상환 계획 자동 조정(PR #61)과 시스템 상태 화면(PR #64)

- **범위:**
  - PR #61(`9d60f2a`): 선택 약관에 사전 동의한 대출은 2단계 상환일 이동과 3단계 분할을 자동으로 적용합니다.
  - PR #64(`4ba91c1`): 콘솔에 시스템 상태 화면 `/system`을 더했습니다. Bicep이 콘솔에 `MONITOR_*` 환경 변수와 Monitoring Reader 역할을 줍니다.
- **배포 순서:** `window open --acr` → `ops deploy console`(`20261203144045`, 리비전 `ca-console--0000094`) → `azd provision --no-prompt`(9분 26초) → `ops deploy orchestrator` → `window close` → `ops smoke` `job-smoke-zjvxwr1` 성공.
- **확인:**
  - `ca-console`에 `MONITOR_WORKSPACE_ID`·`MONITOR_SCOPE`·`MONITOR_APPI_ID`·`MONITOR_WORKBOOK_ID`·`MONITOR_APIM_ID`가 들어갔습니다.
  - 데모 로그인 뒤 `/system` 200, `/system/flow?hours=1` 200(7.9초), 조회 실패 0건.
- **끝 상태:** 창 닫힘. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. 프로비저닝 뒤 Functions 접근 제한은 `Deny all` 하나만 남았습니다(이전에는 `operator`와 `Deny all`). 더 좁은 상태이고, 다음 `window open`이 `operator` 규칙을 다시 넣습니다.

## 2026-12-04 시스템 상태 화면 7일 기간·화살표 호출 수(PR #65)

- **범위(`216ecb8`):**
  - 기간에 "Last 7 days"(`hours=168`)를 더했습니다. 7일 조회는 구역마다 3\~5초로, 10초 구역 마감 안입니다.
  - 화살표 라벨을 두 줄로 바꿨습니다. 위는 호출 수(1만 미만은 그대로, 이상은 `x.xk`), 아래는 실패율이고, 마우스를 올리면 정확한 호출 수가 보입니다.
  - 노드 라벨은 Resource Health가 `Unavailable`·`Degraded`이면 비율보다 상태를 먼저 보여 줍니다.
- **배경:** 종합 배지가 critical인데 화면은 정상처럼 보였습니다. 원인은 APIM(Developer SKU)의 플랫폼 업그레이드로 Resource Health가 `Unavailable`(Unplanned/Transient)이었던 것입니다. 판정은 맞았지만 노드 라벨이 "429 0.0%"만 보여 줘 원인이 드러나지 않았습니다.
- **배포 순서:** `window open --acr` → `ops deploy console`(`20261203154303`, 리비전 `ca-console--0000095`, 트래픽 100%, Healthy) → `window close` → `ops smoke` `job-smoke-gcif7yl` 성공.
- **확인:** `/system?hours=168` 200, "Last 7 days" 링크, 화살표 호출 수 14개 표시, 조회 실패 0건. 배포 시점에 APIM은 `Available`로 돌아와 있었고, 7일 배지는 warn(Foundry 실패 2.1%, APIM 429 5.5%)이었습니다.
- **끝 상태:** 창 닫힘. 인프라 변경 없음. WAF 설정 유지.

## 2026-12-04 저장소 리뷰 수정 배포(PR #68), 가명 키 권한 비밀 범위로 축소

- **범위(`db19fe5`):**
  - Key Vault: 가명 키 `pseudonym-key`를 읽는 권한(Key Vault Secrets User)을 오케스트레이터·콘솔에 비밀 범위로만 줍니다. App Gateway 인증서용 볼트 범위 권한은 그대로입니다.
  - 콘솔: Easy Auth 모드에서는 고객 페이지에 심사역·관리자만 대리로 들어갑니다(데모 모드는 그대로). 감사자에게는 이의 내용·결정·회신을 가명으로 가려 보여 줍니다.
  - 오케스트레이터: 수명주기를 걸지 못한 동의는 제공기관 동의와 원천 컨테이너를 정리합니다. 동의 목적 종료는 재시도합니다.
  - 지출 구성 라벨을 그룹 정의 라벨로 표시합니다.
  - 같은 시점에 문서만 바꾼 PR #66(`a040dec`)과 이력만 바꾼 PR #67(`efecfc6`)도 병합됐습니다. 이 둘은 배포 대상이 없습니다.
- **배포 순서:** `window open --acr`(빠른 경로 0.6분) → `ops deploy console --provision`(`20261204013710`, 리비전 `ca-console--0000096`, 프로비저닝 4분 35초, 합계 6.1분) → `ops deploy orchestrator`(2.8분, SCM 출구 IP 임시 규칙 `operator-egress` 자동 추가·삭제) → `window close`(0.4분) → `ops smoke` `job-smoke-nr2n8le` 성공(10.3분, 멈춰 있던 App Gateway를 다시 시작).
- **옛 권한 정리:** 증분 배포는 옛 할당을 지우지 않으므로([배포](deploy.md)), smoke 성공 뒤 볼트 범위 Key Vault Secrets User 중 `id-orch-amalend`·`id-console-amalend` 할당 두 개를 지웠습니다. 비밀 `pseudonym-key` 범위에는 두 ID의 할당이 새로 있습니다. 볼트 범위에는 `id-appgw-amalend`(Secrets User)와 `id-smoke-amalend`(Reader)만 남았습니다.
- **정리 뒤 확인:**
  - 두 앱은 시작할 때 `SecretClient.get_secret("pseudonym-key")`로 키를 읽습니다. 그래서 콘솔 리비전과 Function App을 재시작해 새 권한만으로 읽히는지 확인했습니다.
  - 콘솔은 Healthy였고, 데모 로그인 뒤 신청 상세(`/applications/app-20261203-50f0b4`)와 `/system`이 200이었습니다.
  - Functions는 재시작 뒤 15분 동안 예외가 0건이었습니다. `start_application`·`assemble_data`·`underwrite` 등 요청도 모두 성공했습니다.
- **끝 상태:** 창 닫힘. Functions 접근 제한은 `Deny all` 하나입니다. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. App Gateway 실행 중.
- **되돌릴 때:**
  - 코드는 PR #67 머지 커밋 `efecfc6`으로 `ops deploy console`·`ops deploy orchestrator`를 다시 합니다.
  - 권한은 `efecfc6`의 Bicep으로 프로비저닝하면 볼트 범위 할당이 다시 생깁니다(같은 이름의 GUID라 충돌하지 않습니다).

## 2026-12-04 Decision 용량·호출 한도 상향과 재시도 429 구분 표시(PR #70)

- **범위(`3a44eb0`):**
  - Decision 배포 `decision-1-1` 용량을 50에서 150으로 올렸습니다(부하 피크 분당 118회). APIM `decision` API의 `rate-limit-by-key`는 120에서 300으로 올렸습니다.
  - 시스템 상태 화면의 의존성 화살표는 같은 작업이 35초 안에 재시도한 429를 실패에서 빼고 "재시도 N"으로 따로 보여 줍니다.
- **배경:** 7일 지표의 Foundry 실패 2.1%(97건)는 모두 APIM TPM 429였고, 그중 77건은 런타임 재시도로 회복됐습니다. 최종 실패는 20건(`GatewayThrottled`)이었습니다.
- **배포 순서:** `window open --acr`(빠른 경로 0.6분) → `ops deploy console --provision`(`20261204041414`, 리비전 `ca-console--0000097`, 6.7분) → `window close` → `ops smoke` `job-smoke-r2nqdf2` 성공(3.2분).
- **확인:**
  - `decision-1-1`은 용량 150, rateLimits 분당 150회·분당 150,000토큰입니다.
  - APIM `decision` 정책은 `rate-limit-by-key calls="300"`입니다.
  - `/system/flow?hours=168`의 Foundry 화살표는 "0.4% · retried 77", 툴팁은 "4,509 calls · 0.4% failed · 77 429s recovered by retry"였고, 조회 실패는 0건이었습니다.
  - 모델이 비공개라 `x-ratelimit-limit-requests` 헤더는 확인하지 못했습니다.
- **끝 상태:** 창 닫힘. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. App Gateway 실행 중.

## 2026-12-04 흐름도에서 Foundry 에이전트 펼쳐 보기(PR #71)

- **범위(`cdb0dcc`):**
  - 흐름도의 Foundry를 그룹 상자로 펼쳐 에이전트 타일 10개를 네 줄(신청 심사·사후 모니터링·콘솔·미사용)로 보여 줍니다. 타일을 누르면 에이전트 표의 해당 행으로 갑니다.
  - `Console → Foundry` 화살표를 더했습니다. 흐름도와 에이전트 표는 기간별 gateway(APIM) 스냅숏 하나를 함께 씁니다.
  - 브랜치가 #70 전에 갈라져 `system_view.py`와 `consolepreview/fixtures.py`에서 충돌했습니다. 두 변경을 모두 살려 병합 커밋 `637f34a`로 해결했습니다(테스트 1211개 통과).
- **배포 순서:** 인프라 변경이 없어 프로비저닝 없이 `window open --acr` → `ops deploy console`(`20261204073331`, 리비전 `ca-console--0000098`, 트래픽 100%, Healthy) → `window close` → `ops smoke` `job-smoke-sfvd9c0` 성공.
- **확인:** 데모 로그인 뒤 `/system?hours=24` 200, `/system/flow?hours=24` 200. 화살표 14개가 호출 수와 함께 나왔고, Foundry 에이전트 요소가 보였으며, 조회 실패는 0건이었습니다.
- **끝 상태:** 창 닫힘. WAF 설정 유지. App Gateway 실행 중.
- **되돌릴 때:** PR #70 머지 커밋 `3a44eb0`으로 `ops deploy console`을 다시 합니다.

## 2026-12-04 Azure SRE Agent 추가(PR #73)

- **범위(`112e0e0`):**
  - `infra/sre-agent/`: 구독 범위 Bicep으로 별도 그룹 `rg-<env>-sre`에 에이전트 `sre-<env>`(`Microsoft.App/agents@2025-05-01-preview`), 사용자 할당 ID `id-sre-<env>`, 자체 텔레메트리를 만듭니다. 본 그룹에는 Reader·Log Analytics Reader만 줍니다.
  - `infra/sre-agent/automations.json`: Azure Monitor 인시던트 플랫폼, 하위 에이전트 `alert-investigator`, Sev0\~2 경보 자동 조사(Review 모드), 일일 상태 점검 작업.
  - `ops sre up`·`check`·`down`. 기본값은 권한 Low(읽기 전용), 모드 Review, 월 사용량 상한 500 AAU(약 $50)입니다.
- **배포:** 작성 세션이 `ops sre up`으로 배포했고 `ops sre check` 9개 항목이 모두 OK였습니다. 본 환경(`rg-amalend`)은 바뀌지 않아 콘솔·오케스트레이터 배포는 없었습니다.
- **발견·수정:** 플랫폼 PATCH 직후 몇 분간 `InProgress`이고 그동안 필터 PUT이 `IncidentPlatformConfigurationPending`으로 거부돼 `Succeeded` 대기를 더했습니다. 필터의 `handlingAgent`는 실제 하위 에이전트여야 합니다(`default` 없음).
- **비용:** 2027-01-03 07:25 UTC까지 상시 실행 요금이 면제되어 활성 사용 요금만 냅니다. 면제가 끝나면 상시 월 약 $292가 더해지므로 그 전에 유지 여부를 정하고, 필요 없으면 `ops sre down`으로 지웁니다.
- **끝 상태:** `rg-amalend-sre`에 `sre-amalend`·`id-sre-amalend`·`log-sre-amalend`·`appi-sre-amalend`가 있습니다.

## 2026-12-05 저장소 리뷰 수정 배포(PR #74)

- **범위(`aa89bdb`):**
  - `ops sre down`이 에이전트가 없어도 `id-sre-<env>`의 본 그룹 역할 할당을 지우고, `ops teardown`이 `rg-<env>-sre`가 있으면 `sre down`을 먼저 실행합니다. CI가 `infra/sre-agent/main.bicep`도 빌드합니다.
  - 콘솔 결정 POST는 `state`가 없으면 409를 돌려줍니다. 추심 제안의 "견적이 최신이 아님" 오류 문구를 번역했습니다.
  - 문서 정합성 수정과 실제 리소스 접미사 마스킹(`<접미사>`/`<suffix>`).
- **배포 순서:** 인프라 변경이 없어 프로비저닝 없이 `window open --acr` → `ops deploy console`(`20261205054908`, 리비전 `ca-console--0000099`, 트래픽 100%, Healthy) → `window close` → `ops smoke` `job-smoke-lobd9pf` 성공(멈춰 있던 App Gateway 시작).
- **확인:** 데모 로그인 뒤 `/` 200, `/system?hours=24` 200, `/system/flow?hours=24` 200. 전체 테스트 3508개 통과.
- **끝 상태:** 창 닫힘. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. App Gateway 실행 중.
- **되돌릴 때:** PR #73 머지 커밋 `112e0e0`으로 `ops deploy console`을 다시 합니다.

## 2026-12-06 심사 도우미 "This question cannot be answered." 수정(PR #77)

- **증상:** 결정 탭 심사 도우미에서 자유 질문(예: "the score agent recommened ?")이 "This question cannot be answered."로 끝났습니다. 칩 질문은 모델을 부르지 않아 정상이었습니다.
- **원인:**
  - PR #57(2026-12-03 콘솔 배포 `20261203080744`) 뒤 요청에 `snapshot`과 근거 `facts`가 함께 실려 user 메시지가 수만 자가 됐습니다.
  - APIM `llm-content-safety`가 Content Safety 요청 크기 한도를 넘는 요청을 백엔드 전에 403(`ContentSafetyPolicyViolated`, "Request is too large to perform content-safety check.", 11–43ms)으로 막았습니다.
  - 런타임은 이 403을 `GatewayBlocked`로 바꾸고, 콘솔은 이를 "This question cannot be answered."로 보여 줍니다.
  - `gw-officer-chat` 30일: 마지막 성공은 배포 직전 12-03 08:05Z였고, 그 뒤 자유 질문 3/3이 실패했습니다.
- **한도 실측:** 임시 구독 `tmp-cs-probe`(`gw-officer-chat`)를 쓰고 콘솔 컨테이너 안에서 직접 호출했습니다. 메시지 합계 64,009자는 통과, 65,546자 이상은 차단으로 메시지 수와 무관했습니다. 실측 뒤 구독은 삭제했습니다.
- **수정(`e1064ca`):** `promptChars <= 60000`일 때만 `llm-content-safety`를 실행합니다. 넘으면 모델 배포 필터 `Microsoft.DefaultV2`만 적용됩니다([ADR-010](../adr/ADR-010-ai-gateway.md)).
- **배포 순서:** `window open` → `azd provision --no-prompt`(6분 1초) → `window close` → `ops smoke` `job-smoke-26yvqpy` 성공.
- **확인:** live openai 정책에 `promptChars <= 60000` 분기를 확인했습니다. 같은 방식으로 80,000자 요청을 보내니 403 대신 백엔드 400(의도한 잘못된 파라미터)이 돌아와 게이트웨이를 통과했습니다.
- **끝 상태:** 창 닫힘. 임시 구독 삭제. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지.
- **되돌릴 때:** PR #76 머지 커밋 `f9b16ae`로 `azd provision`을 다시 합니다(긴 자유 질문이 다시 막힙니다).

## 2026-12-06 감시 일지 같은 신호 N주 연속 표시(PR #79, 콘솔만)

- **배경:** `app-20261206-9c4576`(`seller-snackbox-22`, `ADVANCE_AFTER_LOAN`)이 3~26주 내내 중간에 머물러 해제가 안 되는 것처럼 보였습니다. 정산 대사율이 5주차부터 약 0.39(하한 0.95)로 회복되지 않아 `basis_breach`(강한 신호)가 매주 잡혔고, 사건은 설계대로 `hold`였습니다. 해제는 신호 없는 주 2주 연속이 조건입니다.
- **범위(`4a33ea6`):** 신호 칩에 끊김 없이 2주 이상 이어진 신호의 `N weeks in a row`(N주 연속)를, 열린 사건 머리말에 지속 신호와 연속 주 수를 표시합니다.
- **배포 순서:** 인프라 변경이 없어 프로비저닝 없이 `window open --acr` → `ops deploy console`(`20261206072921`, 리비전 `ca-console--0000100`, 트래픽 100%, Healthy) → `window close` → `ops smoke` `job-smoke-srgjvb7` 성공.
- **확인:** 콘솔 컨테이너에서 위 대출의 일지를 계산해 열린 사건 `basis_breach` 24주 연속, 26주차 칩 24·25주차 23·22를 확인했습니다.
- **끝 상태:** 창 닫힘. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지.
- **되돌릴 때:** PR #78 머지 커밋 `258fb29`로 `ops deploy console`을 다시 합니다.

## 2026-12-07 전체 리뷰 수정 배포(PR #84–#87, 프로비저닝 포함)

- **범위(`b0389eb`):**
  - #85: Container Apps 세 앱(`ca-console`·`ca-policy`·`ca-mockapi`)에 `/healthz` Startup·Liveness·Readiness 프로브. CI에 ruff(`F`·`E9`)·`az bicep lint`, 야간 `tests/infra` 워크플로를 더했습니다.
  - #86: `process_week` 주차 저장을 etag `replace`로 바꿔 동시 쓰기 유실과 같은 주차 중복 커밋을 막습니다(충돌 시 다시 읽어 주차 처리 몫 필드만 얹음).
  - #87: POST 결과 화면 언어 전환 405, 이의 결정 오류 문구 번역, `/system` 24시간 창 시간대, 화면 시각 KST 표시, 데모 로그인 시도 제한(10분 10회)과 비밀번호 변경 시 세션 무효화.
  - #84: 문서 정합성(증거 색인·README 단계표·경로·접미사 마스킹·물결표).
- **배포 순서:** `window open --acr` → `ops deploy console --provision`(이미지 `20261207023234`, 프로비저닝 5분, 리비전 `ca-console--0000101`·`ca-policy--0000035`·`ca-mockapi--0000042` 모두 Healthy, 트래픽 100%) → `ops deploy orchestrator`(첫 시도는 SCM 연결 끊김으로 실패, 재시도 성공. 출구 IP가 창 IP와 달라 임시 `operator-egress` 규칙을 넣고 뒤에 지움) → `window close` → `ops smoke` `job-smoke-67napec` 성공.
- **확인:** 세 앱 모두 프로브 3종이 걸린 채 Healthy입니다(콘솔 인증 계층이 `/healthz` 프로브를 막지 않음). SCM 접근 제한은 `Deny all`만 남았습니다. 네 PR을 합친 상태에서 전체 테스트 3582개 통과.
- **끝 상태:** 창 닫힘. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. App Gateway 실행 중(smoke가 시작).
- **되돌릴 때:** PR #83 머지 커밋 `9df1c6b`로 `ops deploy console --provision`과 `ops deploy orchestrator`를 다시 합니다.
## 2026-12-08 신용 평가 실패 원인 계측과 기준선 측정(브랜치 `agent-slo-diagnosis`)

- **범위:** 신용 평가 검토 라운드마다 반려 범주·반려 지표 ID·실패 코드를 원문 없이 기록하고, 신청 문서에 시도별 요약(`assess_attempts`)을 누적합니다. `ops metrics` 보고서에 `### 신용 평가 진단` 절을 더했습니다. 콘솔 심사 이력은 새 `error_code`도 읽습니다.
- **첫 회차(무효):** 워크트리에서 `ops`를 실행했지만 venv의 editable 설치가 main 체크아웃 `src`를 가리켜 `ops.deploy.ROOT`가 main이었습니다. 그래서 계측 없는 main 코드(`6fc5cbf`)가 배포·측정됐습니다(`load-20261208173750`).
  - 결과는 에이전트 단계 성공률 59.8%(신용 평가 ok 25/74), 미도달 23건이었습니다.
  - App Insights 기준 원인은 Foundry ModelGateway `424 RequestTimedOut`(서비스 과부하) 59건, `httpx.ConnectTimeout` 11건, APIM `OpenAITokenLimitExceeded` 18건이었습니다. 인프라 과부하였고 검토 반려가 아니었습니다. AI 비용은 $6.76입니다.
- **워크트리 배포 주의:** 워크트리에서 배포할 때는 `$env:PYTHONPATH="$PWD\src"`를 지정하고, `python -c "import ops.deploy as d; print(d.ROOT)"`로 워크트리 경로인지 확인합니다.
- **배포 순서(두 번째):** `window open --acr` → `ops deploy eval`(`20261208175725`) → `ops deploy orchestrator`(`func-<접미사>`) → `ops deploy console`(`20261208180258`) → `ops smoke` `job-smoke-6cv3mhw` 성공 → `ops load --count 48 --budget 20`(`load-20261208180755`, `job-ops-prxv3j4`) → `window close`.
- **결과(`load-20261208180755`):**
  - 에이전트 단계 성공률 100.0%(96/96, 목표 ≥ 99% 충족), 접수 → 대기열 p95 2.6분, 미도달 0건.
  - 신용 평가 첫 시도 통과 48/48, 심사역 도달 48/48입니다.
  - 검토 문제 라운드 23개 중 주장 18(78.3%)·요약 15(65.2%)·근거 검사 1(4.3%)이 나왔고, 나머지 범주는 0이었습니다. 자동 규칙(비중 ≥ 20%)상 수정 대상은 주장·요약입니다.
  - AI 비용은 $12.60(신청당 $0.26, 캐시 할인 미반영 상한)입니다.
- **해석:** 11/30 기준선 89.5%, 오늘 첫 회차 59.8%, 두 번째 100%로 회차 간 편차가 큽니다. 표본이 48건이라 경향으로만 읽습니다. 처리 중이던 문서는 시도 요약에 `unknown`이 남을 수 있습니다.
- **끝 상태:** 창 닫힘. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. App Gateway 실행 중(smoke가 시작).
- **되돌릴 때:** main `6fc5cbf`에서 `ops deploy eval`·`ops deploy orchestrator`·`ops deploy console`을 다시 합니다(계측 필드는 기존 읽기 경로와 호환).
## 2026-12-09 신용 평가 일시 장애 재시도(브랜치 `assess-transient-retry`)

- **범위:**
  - 호출 단위: `FoundryAgents._call`이 요청이 서버에 닿지 않은 연결 오류(`httpx.ConnectError`·`httpx.ConnectTimeout`)를 429와 같은 횟수 안에서 다시 보냅니다. 신용 평가 분석·검토 스펙은 재시도 3회입니다.
  - 시도 단위: 새 인스턴스(`journey_version` 2)는 일시 장애(`analyst_unavailable`·`reviewer_unavailable`·`activity_failed`) 뒤 durable timer로 60초·120초를 기다리고 시도 상한을 3회로 늘립니다. 배포 전에 시작된 인스턴스(버전 1)는 기존대로 대기 없이 2회 시도합니다.
  - 설계: [spec](../superpowers/specs/2026-12-09-assess-transient-retry-design.md).
- **배포 순서:** `$env:PYTHONPATH="$PWD\src"`로 `ROOT`가 워크트리인지 확인 → `window open --acr` → `ops deploy orchestrator`(`func-<접미사>`) → `ops smoke` `job-smoke-rybdc7i` 성공 → `ops load --count 48 --budget 20`(`load-20261209004615`, `job-ops-jze69tc`) → `window close`. 콘솔은 큐 메시지 형식이 바뀌지 않아 다시 배포하지 않았습니다.
- **결과(`load-20261209004615`):**
  - 에이전트 단계 성공률 96/97(98.97%, 판정 미달), 접수 → 대기열 p95 2.9분, 미도달 0건.
  - 실패 1건은 검토 반려(`review_not_passed`)였고 두 번째 시도에서 통과했습니다. 시도 결과는 passed 48, review_not_passed 1이고, 신용 평가 첫 시도 통과 47/48, 심사역 도달 48/48입니다.
  - 측정 구간에 과부하 오류(424 `RequestTimedOut`·연결 오류·APIM 토큰 한도)는 App Insights 기준 0건이어서, 일시 장애 재시도 경로는 이번 회차에 실행되지 않았습니다. 재시도 동작은 단위·오케스트레이션 테스트로 검증합니다.
  - 검토 문제 라운드 27개 중 요약 25(92.6%)·주장 17(63.0%)·근거 검사 1(3.7%)입니다.
  - AI 비용은 $13.46(신청당 $0.28, 캐시 할인 미반영 상한)입니다.
- **끝 상태:** 창 닫힘. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. App Gateway 실행 중(smoke가 시작).
- **되돌릴 때:** main `1e6e93d`에서 `ops deploy orchestrator`를 다시 합니다. 되돌린 코드의 시작 입력 모델은 `extra="forbid"`라 `journey_version`이 든 인스턴스(이 배포 뒤 시작된 신청 전부, 심사역 대기 포함)를 재생할 때 검증 오류가 납니다. 처리 중인 신청이 없을 때 되돌리거나, 되돌리기 전에 `journey_version` 필드만 받아 주는 호환 패치를 먼저 배포합니다.

### 2026-12-09 (2) — 연결 제한 10초 반영

- **변경:** 에이전트 런타임 기본 클라이언트의 연결 제한을 120초에서 10초(`CONNECT_TIMEOUT_S`)로 줄였습니다. 응답 대기 제한은 120초 그대로입니다. 연결 단계 재시도 3회를 모두 써도 호출 하나가 약 47초 안에 끝납니다.
- **배포 순서:** `window open --acr` → `ops deploy orchestrator`(`func-<접미사>`) → `ops smoke` `job-smoke-a5p8ylo` 성공 → `window close`.
- **되돌릴 때:** 이 브랜치의 `611c07f`에서 `ops deploy orchestrator`를 다시 합니다(`journey_version` 처리는 같아 재생 위험 없음).

### 2026-12-09 (3) — 영구 호출 오류 분류

- **변경:** 신용 평가 호출 오류를 일시(기다리면 풀릴 수 있음)와 영구(content_blocked·4xx·도구 라운드 한도·스키마 불일치)로 나눴습니다. 마지막 시도가 영구 오류면 journey v2도 백오프·연장 없이 2회에서 끝냅니다. 예전 결과에는 `permanent` 키가 없어 재생 경로는 그대로입니다.
- **배포 순서:** `window open --acr` → `ops deploy orchestrator`(`func-<접미사>`) → `ops smoke` 1차는 Entra 토큰 503으로 실패, `window close` 중 `az rest` PATCH가 멈춰 프로세스를 끊고 다시 닫음 → `window open` → `ops smoke` `job-smoke-s6um2zu` 성공 → `window close`.
- **되돌릴 때:** `65d7954`(main, #95)에서 `ops deploy orchestrator`를 다시 합니다(새 키가 없으면 기존 판정과 같아 재생 위험 없음).

## 2026-12-10 코드 정확성 묶음 A(PR #98)

- **범위:**
  - 예외 승인 금액은 신청 금액 이하여야 합니다(`amount_exceeds_request`). 오케스트레이터의 재검증은 새 인스턴스(`journey_version` 3)에만 적용하고, 배포 전에 시작된 인스턴스(버전 2 이하)는 재생 결정성을 위해 기존 규칙을 따릅니다.
  - 동의 발급 요청이 실패하면 항상 정리하고, `granted` 이벤트는 수명주기 예약 뒤에 발행합니다.
  - 스윕이 원천 쓰기 없이 끝난 동의의 삭제 미완료도 다시 지웁니다(상한 20회). 삭제 증명이 이미 현재 상태면 삭제를 다시 하지 않고 완료 표시만 맞춥니다.
  - 재생 시작(`start_replay`)이 선점한 뒤의 쓰기를 etag 기반 `update_doc`로 바꿔 동시 변경을 보존합니다.
  - 설계: [spec](../superpowers/specs/2026-12-10-correctness-fixes-design.md).
- **배포 순서:** `window open` → `ops deploy orchestrator`(`func-<접미사>`) → `ops smoke` `job-smoke-lifo4k5` 성공 → `ops deploy console`은 ACR 창이 닫혀 있어 거부 → `window open --acr` → `ops deploy console`(`console:20261210043306`) → `ops smoke` `job-smoke-nbb2w13` 성공 → `window close`.
- **끝 상태:** 창 닫힘. WAF 운영자 IP 규칙 꺼짐(데모 비밀번호) 유지. App Gateway 실행 중(smoke가 시작).
- **되돌릴 때:** main `a43ad7d`에서 `ops deploy orchestrator`·`ops deploy console`을 다시 합니다. 되돌린 코드는 `journey_version` 3 인스턴스를 받아들이지만 신청 금액 상한을 검사하지 않습니다. 그래서 이 배포 뒤 상한 초과로 거부된 결정 시도가 있는 인스턴스는 재생 결과가 달라질 수 있습니다. 처리 중인 예외 승인이 없을 때 되돌립니다.

## 2026-12-10 인프라 관측 묶음 C2(브랜치 `chore/hardening-c2`)

- **범위:** Service Bus 진단 설정 `to-law`(`allLogs`+`AllMetrics`, 리소스별 테이블), Foundry 계정 진단 설정 `audit-to-law`(`audit`+`AllMetrics`, Cognitive Services가 지원하는 `AzureDiagnostics` 테이블), `log-amalend` 일일 상한 2 GB(31일 평균 0.36 GB/일, 최대 0.92 GB/일), 상한 도달 경보 `alert-law-daily-cap`(`_LogOperation`의 `OverQuota`, 15분). 설계: [spec](../superpowers/specs/2026-12-10-hardening-c-design.md).
- **what-if:** 같은 환경에서 `az deployment sub what-if`를 브랜치와 main(`8ade806`)으로 각각 돌려 비교했습니다. 브랜치에만 있는 변경은 Create 2건(진단 설정)과 Modify 1건(`workspaceCapping.dailyQuotaGb` `-1 → 2`)입니다. 리소스 Delete는 0건입니다. 나머지 Modify 128건은 main에도 똑같이 나오는 표시 차이(읽기 전용 속성, 계산 전 `reference()`, 배열 순서)입니다.
- **배포 순서:** `window open`(빠른 경로 31초) → `azd provision --no-prompt`(5분 3초) → `window close` → `ops smoke` `job-smoke-a2dh8em` 실패(30개 중 `consent` 1개: 300초 안에 삭제 증명 미완료) → `ops smoke` `job-smoke-s9rvugh` 성공. 최종 리뷰 뒤 상한 도달 경보를 더해 한 번 더: what-if(기준선 대비 새 Create는 `alert-law-daily-cap` 1건) → `window open` → `azd provision --no-prompt`(5분 46초) → `window close` → `ops smoke` `job-smoke-wly9oy9` 성공.
- **smoke 실패 원인(이 변경과 무관):** 해당 실행에서 첫 `assess_credit` 시도가 일시 장애로 평가 없이 끝나 재시도됐습니다. 그 시도의 Foundry 실행 펜스(`assessment_runs`)가 풀리지 않아 `delete_consent_data`가 실패 항목 없이 `IncompleteDeletion`을 냈습니다. 펜스 정리는 별도로 고칩니다.
- **끝 상태:** 창 닫힘. Azure에서 진단 설정 2개, `workspaceCapping.dailyQuotaGb: 2`(`RespectQuota`), 경보 `alert-law-daily-cap`(활성, `ag-ops` 연결)을 확인했습니다. 구독 정책이 만든 `setByPolicy-MCAPSGovernance` 설정은 그대로입니다. azd 환경 값은 배포 전과 같습니다.
- **수집량 확인:** Service Bus `allLogs`에는 런타임 감사 로그가 들어 있어 하루 뒤 수집량을 봅니다.
  ```kusto
  Usage | where TimeGenerated > ago(1d) | summarize GB = sum(Quantity) / 1000 by DataType | order by GB desc
  ```
- **되돌릴 때:** 증분 배포라 Bicep에서 빼도 남습니다. `az monitor diagnostic-settings delete --name to-law --resource <sb ID>`, 같은 명령으로 `audit-to-law`(계정 ID)를 지웁니다. 상한은 `az monitor log-analytics workspace update -g rg-amalend -n log-amalend --quota -1`로 풉니다. 상한에 닿으면 그날 수집이 다음 재설정(`quotaNextResetTime`)까지 멈춥니다. 다음 `azd provision`(`ops pause`·`ops resume` 포함)은 상한을 다시 2 GB로 되돌립니다. 경보는 `az monitor scheduled-query delete -g rg-amalend -n alert-law-daily-cap`로 지웁니다.

## 2026-12-10 동의 펜스 대조(PR #105, #106)

- **#105 범위:** 실패한 평가 시도가 남긴 펜스(`assessment_runs`)를 삭제 흐름이 프로젝트 컨테이너 목록(`GET /openai/v1/containers`)과 대조해 풉니다. 시도 메타데이터(`started_at`·`stopped_at`)를 남기고, 멈춘 지 30분 또는 시작한 지 2시간 지난 펜스만 대조합니다. 대조 기록은 동의 문서 `fence_reconciliations`에 남습니다. 설계: [spec](../superpowers/specs/2026-12-10-consent-fence-reconcile-design.md).
- **#105 배포 순서:** `window open` → `ops deploy orchestrator`(`func-<접미사>`) → `window close` → `ops smoke` `job-smoke-hwxvc5s` 성공.
- **#106 범위:** 오래된 펜스 기준을 2시간에서 1시간으로 줄였습니다(sweep 재시도 20회 ≈ 95분 안에 들어오게). 재시도 한도를 다 쓴 동의도 남은 원인이 펜스 대조뿐이면 목록 대조만 계속해 펜스가 풀리면 삭제를 마칩니다.
- **#106 배포 순서:** `window open` → `ops deploy orchestrator` → `window close` → `ops smoke` `job-smoke-dn8tg5c` 성공.
- **배포 뒤 관찰:** 목록 호출 권한은 정상(200)이었습니다. 그러나 C2 smoke에서 멈춘 동의 1건은 계속 `fence_reconcile_deferred reason=live_containers count=16`으로 보류됐습니다. 16개는 두 smoke가 만든 컨테이너로, 목록에서는 만료 시각이 한참 지나도 `running`이고 개별 GET은 `expired`였습니다. 또 메타데이터 없는 레거시 펜스라 기준 0으로 프로젝트 전체(약 7,300개)를 읽느라 sweep 한 번에 약 4.5분이 걸렸습니다. 다음 PR에서 개별 GET 확인과 `granted_at` 기준으로 고칩니다.
- **되돌릴 때:** #106만 되돌리려면 main `ebf8114`, #105까지 되돌리려면 그 앞 커밋 `ebf8114^1`에서 `ops deploy orchestrator`를 다시 합니다. 새 필드(`assessment_run_meta`, `fence_reconciliations`)는 예전 코드가 읽지 않아 무시됩니다.

## 2026-12-10 펜스 대조 개별 확인(PR #107)과 조회 시점 수정

- **#107 범위:** 목록 API의 `status`가 늦게 갱신되므로, 목록에서 살아 있는 후보를 개별 GET(`GET /openai/v1/containers/{id}`)으로 다시 확인합니다(404·`expired`만 사라진 것으로 봄). 메타데이터 없는 레거시 펜스는 `granted_at` − 5분을 기준으로 목록을 읽습니다.
- **#107 배포 순서:** `window open` → `ops deploy orchestrator`(`func-<접미사>`) → `window close` → `ops smoke` `job-smoke-k8uq8gj` 실패 → `ops smoke` `job-smoke-zgwfaca` 성공.
- **#107 결과:** C2 smoke에서 멈춘 동의(ref `7675931593c3`)는 12:15 sweep에서 풀렸고 `deletion_retry_exhausted`가 멈췄습니다. sweep 시간은 약 140초에서 2~20초로 줄었습니다.
- **smoke 실패 원인:** 평가 호출(`/responses`) 1건이 일시적으로 500을 내 그 시도의 펜스가 남았습니다. 펜스는 30분 유예 뒤에만 대조되므로 smoke의 300초 삭제 확인을 넘겼습니다.
- **배포 뒤 문제:** 그 동의는 30분 뒤에도 풀리지 않았습니다(`fence_reconcile_deferred reason=live_containers container=cntr_6b1a9b60…`, 12:50부터 반복). 두 번째 smoke가 12:30에 만든 컨테이너를 만료 전에 조회했고, 조회가 `last_active_at`을 갱신해 5분마다 만료가 미뤄졌습니다. 목록의 `last_active_at`은 이 갱신을 반영했습니다(13:45 sweep 뒤 13:45:12).
- **수정:** 목록상 만료 시각(`last_active_at` + `expires_after.minutes` + 5분)이 지난 후보만 개별 조회합니다. 해제 판단은 그대로 개별 GET의 404·`expired`만 씁니다.
- **되돌릴 때:** #107만 되돌리려면 main `b031854`에서 `ops deploy orchestrator`를 다시 합니다(목록 상태만 써서 멈춘 동의가 다시 풀리지 않을 수 있음).

## 2026-12-10 동의 펜스 배포 결과(PR #108)

- **#108 smoke:** `ops smoke` `job-smoke-m8o900p` 성공.
- **보류:** 14:10\~14:30 KST 동안 삭제를 보류했고, 그 사이 조회(프로브)는 없었습니다.
- **해제:** 14:35에 동의 `dc0a2709…`의 펜스를 풀었습니다.

## 2026-12-11 동의 펜스 사전 기록(PR #109)

- **변경:** 동의 데이터가 닿을 수 있는 Foundry 대상(대화, Code Interpreter 컨테이너)을 데이터를 보내기 전에 만들고 기록합니다. 펜스는 시도가 끝나면 바로 풀고, 컨테이너 목록 대조는 지웠습니다.
- **배포 전 확인:** 레거시 펜스가 0건이 아니었습니다. `granted` 동의 44건에 run 73개가 남아 있었고, 모두 `assessment_run_meta`가 없었습니다. 이전 코드는 평가가 성공해도 펜스를 풀지 않고 삭제할 때만 풀었기 때문입니다. spec의 "14:35 기준 0건"과 달라 배포를 멈추고 보고한 뒤 승인을 받았습니다. 조회는 Cosmos가 VNet 전용이라 job-smoke 명령을 바꿔 읽기 전용으로 실행했습니다.
- **배포:** main `ceab829`에서 `ops deploy orchestrator`를 실행했고, 08:09 KST에 끝났습니다.
- **smoke:** `job-smoke-pxezbrw`, 30/30 통과. `agent` 확인에서 `structured_inputs` 경로가 동작했습니다. `consent` 삭제 증명은 20초 만에 끝났습니다(이전에는 30분 유예).
- **레거시 정리:** 배포 완료 1시간 뒤(09:12 KST) runbook의 수동 절차로 정리했습니다.
  - `id-smoke`에 `consents` 범위 Data Contributor를 임시로 주고, job-smoke(`job-smoke-g97zaoa`)에서 ETag 조건부 쓰기로 레거시 run을 지웠습니다.
  - 결과는 문서 44건, run 73개 해제, 오류 0입니다.
  - 각 문서의 `fence_reconciliations`에 `reason: "legacy_manual"`을 남겼습니다.
  - 임시 권한은 바로 회수했고, 다시 조회한 결과(`job-smoke-5lp4heg`) 0건이었습니다.
- **후속:** spec §7의 확인 기준은 이 배포 이후 0건으로 유지됩니다. 새 코드에서 펜스가 남는 경우는 시도가 진행 중일 때와, 1시간이 지나 stale로 풀리는 경우뿐입니다.
- **되돌릴 때:** main `d4add96`에서 `ops deploy orchestrator`를 다시 합니다. 이전 코드는 `targets: "registered"` 메타를 모르므로, 되돌리기 전에 진행 중인 시도가 없는지 확인합니다.

## 2026-12-16\~17 분석가 후보 평가와 Responses 경로(PR #128, #129, #130)

- **후보 배포(PR #128·#129):** `azd provision`으로 분석가 후보 5개(`gpt-6.2-sol`·`gpt-6.2-astra`·`gpt-6.3-astra`·`gpt-6.1-terra`·`MAI-Thinking-1`)를 용량 250으로 배포하고 `gw-analyst` 연결 모델 목록에 넣었습니다. `gpt-6-luna`는 기존 배포를 같이 씁니다. 종량제라 호출이 없으면 비용이 없어 평가 뒤에도 보유합니다.
- **chat 경로 평가:** `job-eval-17i61v3`·`job-eval-uyfs4a5`·`job-eval-qd3ujg4`에서 6개 모두 호환되지 않았습니다(`compare-20261216T233751Z`).
- **Responses 경로(PR #130, `bc64d73`):** APIM openai API에 `responses` 작업(POST `/v1/responses`)과 바뀐 정책, Foundry 연결 `gw-analyst-v1`을 더했습니다. 라이브에는 ARM REST로 먼저 적용했고(`az rest`가 APIM 응답의 BOM에서 cp949 오류를 내서 Python urllib로 호출), 적용한 정책이 Bicep과 같음을 비교했습니다. 스파이크 `job-eval-178px1v`(job-eval을 명령 재정의로 실행)에서 `gpt-6.2-sol`·`gpt-6-luna`·`gpt-5.6-sol`이 200, `MAI-Thinking-1`이 400이었습니다.
- **평가 Job 한도(`fe04e15`):** `job-eval-vfcxclp`가 1시간 한도(`DeadlineExceeded`)에 걸려 `replicaTimeout`을 3600 → 7200초로 늘렸습니다. 라이브는 `az containerapp job update --replica-timeout 7200`으로 바꿨고, 평가 이미지는 `eval:20261217005421`입니다(`ops window open --acr` → `ops deploy eval` → `ops window close`).
- **재평가:** `job-eval-mwr34cq`($6.35)·`compare-20261217T034807Z`에서 선택은 기준선 `gpt-5.6-sol`입니다. 운영 분석가 설정(`ANALYST_MODEL`)과 TPM은 바꾸지 않았고, 과부하 회차(TPM 임시 하향)는 하지 않았습니다.
- **비용:** 스파이크 약 $0.01, `job-eval-vfcxclp` 약 $3.0(보고서 없음, 추정), `job-eval-mwr34cq` $6.35. chat 경로 3회차는 400으로 $0입니다.
- **되돌릴 때:** `gw-analyst-v1`과 `responses` 작업은 gpt-6 계열 모델만 쓰므로 운영 경로에 영향이 없습니다. 지우려면 `infra/resources.bicep`의 `responsesGateways`를 비우고 `apim.bicep`의 `responsesOperation`을 뺀 뒤 provision 합니다(Bicep은 연결을 지우지 않으니 연결은 따로 삭제).

## 2026-12-19 Durable → Service Bus·ACA 런타임 컷오버(PR #132, `308ebde`)

시각은 KST입니다.

- **범위:** 신청 여정·동의 수명주기를 Durable Functions에서 Service Bus 큐 + Container Apps 워커(`wk-journey`·`wk-agent-assemble`·`wk-agent-assess`·`wk-consent`·`wk-monitoring`, 모두 min 0)와 1분 주기 `job-wake`로 옮겼습니다. 설계: [spec](../superpowers/specs/2026-12-18-durable-to-servicebus-aca-design.md) §5.9. 배포 커밋은 브랜치 `feat/servicebus-aca-runtime`의 `bbf46be`에 아래 Sandbox 수정 `308ebde`를 더한 것입니다.
- **배포 순서(KST):**
  - 08:17 `ops resume` 실패(5.9분): Sandbox Group이 `AdcEnvironmentNotExpress`로 거부됐습니다. 나머지 리소스는 이때 이미 갱신됐습니다.
  - `308ebde`로 Sandbox Group의 환경 연결을 빼고 08:28 `ops resume` 다시 실행(5.4분, provision 5분 12초). azd 환경에 `WAKE_JOB_NAME`·`LOG_ANALYTICS_CUSTOMER_ID`·`WK_*_APP_NAME`·`SANDBOX_GROUP_NAME`이 생겼고, 옛 토픽 `consent`는 지워지고 큐 `consent`와 토픽 `consent.events`가 생겼습니다.
  - 08:34 `window open --acr`(27초) → `ops deploy runtime`(6.4분, `runtime:20261218233450`, 프로비저닝 경로) → `ops deploy console`(1.7분, `console:20261218234327`, 이미지 교체) → `ops deploy eval`(2.0분, `eval:20261218234520`, `job-eval`·`job-ops`).
  - 확인: 워커 5개 활성 리비전 복제본 0(`ScaledToZero`), `job-wake` 1분 실행 모두 `Succeeded`.
  - 08:50 `ops cutover --dry-run`(74초, `job-wake-m4fw055`) → 08:51 `ops cutover`(155초, `job-wake-0urjcf7`). `cutover`가 창 확인 → Durable 종료 → `az functionapp stop`을 직접 하므로 따로 중지하지 않았습니다. 함수 앱 상태 `Stopped`.
  - 08:54 `ops smoke` `job-smoke-on31acj` 성공(11.6분, 멈춘 App Gateway 시작 포함) → 09:07 `window close`(20초).
- **컷오버 수치:**

  | 실행 | durable | terminated | consents | officer | restarted | unrestartable | conflicts |
  |------|---------|------------|----------|---------|-----------|---------------|-----------|
  | `--dry-run` | 349 | 0 | 349 | 0 | 0 | 0 | 0 |
  | 실제 | 349 | 349 | 349 | 0 | 0 | 0 | 0 |

  Running·Pending Durable 인스턴스 수와 이전한 살아 있는 동의 수가 349로 같았고, 심사역 대기·처리 중간 신청은 0건이었습니다.
- **smoke:** 34/34 통과. `journey`는 새 경로(`journey` 큐 → 조립·평가 워커)로 `awaiting_officer`에 도달한 뒤 심사역 승인까지 193초(`smoke-20261218-235500`, 7단계, 모니터링 등록). `consent`는 `consent` 큐의 `expire_now` 명령을 처리해 42초 만에 삭제 증명을 마쳤습니다. 끝난 뒤 큐 9개 모두 활성·DLQ 0.
- **KEDA(Private Endpoint):** `cae-int`의 KEDA가 PE 뒤 Service Bus를 읽습니다. smoke 동안 5개 워커가 모두 `KEDAScaleTargetActivated`(0→1, 예: `s0-azure-servicebus-journey`, `s4-azure-servicebus-pretranslate`)였고, 큐가 비자 5분 안에 `KEDAScaleTargetDeactivated`(1→0)로 돌아갔습니다. `KEDAScalerFailed`는 없었습니다.
- **문제와 대응:**
  - Sandbox Group(`Microsoft.App/sandboxGroups@2026-07-01`)의 `environmentId`는 Express 환경만 받습니다. `cae-int`는 Consumption 프로필이라 연결하지 않았습니다(연결은 한 번 하면 바꾸거나 풀 수 없음). 운영 경로는 `ANALYST_CODE_RUNTIME=foundry` 그대로라 영향이 없습니다. Sandbox 경로 평가(T16)에서 VNet 밖 실행과 egress 차단을 다시 확인해야 합니다.
  - 첫 `ops resume`부터 `ops deploy console`까지(08:22\~08:45 KST) 새 콘솔 리비전이 이전 이미지 + 새 환경 변수로 떠서 `KeyError: 'QUEUE_ENDPOINT'`로 시작하지 못했습니다(`Deployment Progress Deadline Exceeded`). `ops deploy console` 뒤 정상입니다. 다음 전환에서는 resume 직후 콘솔을 바로 배포합니다.
  - 런타임 이미지가 Azure SDK HTTP·AMQP 로그를 INFO로 남깁니다. `job-wake`만 실행당 약 0.4 MB(하루 약 0.6 GB 추정)이고, 워커는 복제본이 있을 때 분당 수 MB입니다. `log-amalend` 일일 상한 2 GB에 닿을 수 있어, `azure.*` 로거를 WARNING으로 낮추는 수정을 `d97edc3`에 넣었습니다. 다만 라이브 런타임 이미지 `runtime:20261218233450`은 `d97edc3`보다 앞선 빌드라 이 수정이 아직 배포되지 않았습니다. T15의 48건 부하 전에 `ops window open` → `ops deploy runtime` → `ops window close`로 런타임을 다시 배포해야 합니다. 세션 큐 워커의 유휴 수신 시간 초과(`OperationTimeoutError`)도 INFO로 반복되지만 오류는 아닙니다.
- **끝 상태:** 창 닫힘. `SERVICEBUS_ENABLED=true`, `SERVICEBUS_DRAINING=false`. 함수 앱 `func-gaz7yh2zic7zc`는 중지 상태로 남깁니다(롤백용). Functions·Durable 허브·Storage 큐 삭제는 48건 부하가 통과한 뒤 하기로 했으나(스펙 §5.9) 그 작업(T17)은 승인되지 않아 하지 않았고, 코드와 리소스는 되돌리기용으로 남아 있습니다. App Gateway 실행 중(smoke가 시작).
- **되돌릴 때(스펙 §5.9, Functions 삭제 전까지):** 이전 이미지는 콘솔 `console:20261210043306`, 평가·운영 Job `eval:20261217005421`입니다. 이 이미지들은 `QUEUE_ENDPOINT`(`https://stfngaz7yh2zic7zc.queue.core.windows.net/`)가 있어야 뜨므로 콘솔은 `az containerapp update --image <이전> --set-env-vars QUEUE_ENDPOINT=<값>`, `job-eval`·`job-ops`는 `az containerapp job update --image <이전> --set-env-vars QUEUE_ENDPOINT=<값>`으로 되돌리고 `azd env set SERVICE_CONSOLE_IMAGE_NAME`·`SERVICE_EVAL_IMAGE_NAME`도 맞춥니다. 그다음 `az functionapp start`, 새 쪽 미완료 신청은 `failed`로 표시합니다. 종료한 동의 수명주기 Durable 인스턴스 349개는 되살아나지 않으므로, 롤백 뒤 동의 만료·삭제 타이머는 다시 만들어야 합니다. 옛 이미지·리비전이 실제로 뜨는지는 확인하지 않았고 절차도 리허설하지 않았습니다. 절차 전체는 [배포](deploy.md#되돌리기rollback)에 있습니다.

## 2026-12-19 Service Bus·ACA 측정과 pause 검증(T15, PR #132)

시각은 KST입니다(`scale-pause.md`는 UTC).

- **R20 런타임 재배포:** 09:27 `ops window open --acr`(29초) → `ops deploy runtime`(239초, `runtime:20261219002831`, `d97edc3` 포함, 워커 5개·`job-wake` 갱신) → `ops window close`(40초). `job-wake` 로그는 실행당 470 KB·1,474줄(55회 평균, 최대 6.37 MB, 하루 약 0.68 GB)에서 0.84 KB·2줄(하루 약 1.2 MB)로 줄었습니다. 남는 두 줄은 opentelemetry "already instrumented" WARNING과 `job-wake 완료` 요약입니다.
- **부하:** 09:37 `ops load --budget 20`(1,222초, `job-ops-pd7ow82`, `load-20261219003724`) → `ops metrics`(44초).
  - SLO1 p95 6.2분(도달 48/48): 충족. 그래서 `wk-journey` 최소 복제본 1 재측정은 하지 않았습니다.
  - SLO2 95.0%(96/101: `review_not_passed` 3, `analyst_unavailable` 2): 미달.
  - 비용: 건당 AI $0.3458, 고정비 월 $1,253.15.
  - 공정성: 업종 25.0%p로 경보.
  - 최대 복제본: `wk-agent-assess` 7, `wk-monitoring` 5(`pretranslate` 큐), `wk-agent-assemble` 2, `wk-journey` 1, `wk-consent` 0. 10:02:28에 모두 0으로 돌아왔습니다(마지막 도달 약 5분 뒤). 상세는 `ops/reports/load-20261219003724/scale-pause.md`에 있습니다.
- **pause → resume:**
  - 신청 세 건(`t15-pause-a`·`-b`·`-c`)을 심사역 대기로 보냈습니다. A는 `sla_hours` 0.33입니다. job-smoke를 명령 재정의로 실행해 smoke 신원으로 `journey` 시작 메시지를 넣었고, ops CLI에 이 옵션이 없어서입니다.
  - 10:13 `ops pause`(907초): DRAINING provision 5분 17초, 드레인, 비활성 provision 5분 14초, 네임스페이스 삭제. 직전 기록(약 5.8분)보다 깁니다. 드레인 단계와 provision 2번이 늘었기 때문입니다.
  - pause 중 콘솔 처리:
    - 10:29:11 B 동의 철회가 202를 반환했습니다. `job-wake`가 12초 뒤 처리해 삭제 증명을 만들었고, 신청 B `run.outbox`에 철회 봉투를 넣었습니다.
    - 10:29:15 C `expire_now`가 202를 반환했고, 13초 뒤 삭제 증명이 생성됐습니다.
    - A는 SLA 기한(10:29:37)이 지나도 상향되지 않았습니다. pause 중에는 journey 타이머를 보내지 않으므로 의도대로입니다.
  - 10:34:58 `ops resume`(466초, provision 7분 37초).
    - 10:40·10:41 `job-wake`는 네임스페이스·권한 준비 전이라 `ServiceBusConnectionError`·`ServiceBusAuthenticationError`를 냈습니다. 문서에 남은 메시지는 다음 주기에 다시 보냈습니다.
    - 10:42:24 `job-wake`가 `journey_timers 1`·`outbox 1`을 보냈습니다.
    - 10:42:36 A가 `escalated`, B가 `withdrawn`이 됐습니다. resume 종료보다 8초 앞서, 1분 기준을 충족합니다.
- **확인하지 못한 것:** 앞으로 6시간 안에 만료되는 동의가 없어(보관 기간 365일) 자연 만료 타이머(`lifecycle.wake_at`) 경로는 보지 못했습니다. `expire_now`가 같은 inbox → `job-wake` 경로를 대신 확인했습니다.
- **관찰:** 리비전 교체 때 `ScaledObjectCheckFailed`("Target resource doesn't exist")가 잠깐 났다가 사라졌습니다. resume 뒤 콘솔 리비전 `ca-console--0000108`은 정상이었고 `/healthz`가 200을 반환했습니다.
- **끝 상태:** 창 닫힘. `SERVICEBUS_ENABLED=true`, `SERVICEBUS_DRAINING=false`. 네임스페이스 Premium·Active. 함수 앱은 `Stopped`. App Gateway `agw-amalend`는 실행 중(`Running`)입니다.

## 2026-12-19 신용 평가 동시성 상한(R21) 적용과 재측정(PR #132)

시각은 KST입니다.

- **원인 진단(읽기 전용):** T15 회차 `load-20261219003724`의 SLO2는 95.0%였습니다.
  - `analyst_unavailable` 2건은 런타임 탓이었습니다. `wk-agent-assess`가 7복제본까지 늘었고 복제본마다 리시버가 2개라, 신용 평가가 동시에 14건 돌았습니다(Durable 시절 8\~9건). 이 때문에 APIM `gw-analyst`의 `llm-token-limit`(250,000 TPM)에서 429가 447건(분당 최대 87) 났고, 분석가 호출이 재시도 3회를 다 쓰고 실패했습니다.
  - `review_not_passed` 3건은 LLM 변동으로 봤습니다.
  - 재배달이나 stale 재전송으로 인한 중복 실행은 없었습니다.
- **적용:** 11:15 `azdenv.provision`(5분 11초)으로 R21(`01be951`, `wk-agent-assess` `maxReplicas` 20 → 4)을 반영했습니다.
  - what-if의 실질 변경은 이것 하나였습니다.
  - 새 리비전은 `wk-agent-assess--0000005`(min 0·max 4)입니다. 다른 워커·콘솔(`ca-console--0000108`) 리비전은 그대로입니다.
  - 콘솔 `/healthz`는 200을 반환했고 App Gateway 백엔드는 Healthy입니다. 함수 앱은 `Stopped` 그대로입니다.
- **재측정:** 11:22 `ops load --budget 20`(1,120초, `job-ops-3kj8s5f`, `load-20261219022222`) → `ops metrics`(33초).
  - SLO1 p95 2.7분(도달 48/48): 충족.
  - SLO2 100.0%(96/96, 첫 시도 통과 48/48): 충족.
  - 비용: 건당 AI $0.2430(합계 $11.6632).
  - `gw-analyst` 429: 7건(11:36 한 분). 모두 클라이언트 재시도 안에서 해소됐습니다.
  - assess: 최대 동시 6, 소요 p50 64.7초·p95 138.4초.
  - 최대 복제본: `wk-agent-assess` 3, `wk-monitoring` 5, `wk-agent-assemble` 2, `wk-journey` 1, `wk-consent` 0. 11:45:20에 모두 0으로 돌아왔습니다(마지막 도달 약 5분 뒤).
  - 공정성: 업종 25.0%p로 경보.
  - 중복 실행: 0건.
  - 상세는 `ops/reports/load-20261219022222/scale.md`에 있습니다.
- **해석:**
  - `wk-agent-assess`는 최대 3복제본으로 상한 4에 닿지 않았습니다. KEDA의 복제본 목표(큐 길이 ÷ `messageCount` 2)가 3을 넘지 않았으므로, `maxReplicas` 20이었어도 같은 수로 늘었을 것입니다. 따라서 이번 회차는 R21을 검증하지 않았습니다.
  - 429가 447건에서 7건으로 줄고 SLO2가 100%가 된 것은 대기 큐가 짧았기 때문입니다. 검토 문제 라운드가 17개(직전 41, Durable 27)로 줄었고 assess p50이 100.2초에서 64.7초로 줄었습니다. 그래서 직전 회차의 고리(429 → 백오프 → 대기 큐 증가 → 확장)가 시작되지 않았습니다. 비용 감소도 같은 이유로 LLM 변동이 섞여 있습니다.
  - R21의 효과는 직전 회차 수준으로 대기 큐가 쌓여도 동시 실행을 8건 이하로 묶는 최악 상한입니다. 근거는 Durable 12-09 회차(`load-20261209004615`)입니다. 동시 8건에서 429는 60건이었고 `analyst_unavailable`은 0건이었습니다.
  - 상한에서 직접 검증하려면 복제본 목표가 4를 넘는 부하가 필요합니다. 아직 하지 않았습니다.
- **끝 상태:** 창 닫힘. `SERVICEBUS_ENABLED=true`, `SERVICEBUS_DRAINING=false`. pause는 하지 않았습니다. App Gateway `agw-amalend`는 실행 중(`Running`)으로, 손대지 않았습니다.

## 2026-12-19 main 배포와 fence 포함 pause·resume 리허설(PR #132 병합본, `4e6e154`)

시각은 KST입니다. Functions 제거(T17) 전 마지막 배포입니다.

- **배포:**
  - 19:51 `ops window open --acr`.
  - 19:52 `ops deploy runtime --provision`(provision 6분 19초, `runtime:20261219105231`). FENCED 플래그와 wake 환경 변수가 반영됐습니다.
  - 이미지 재빌드(base 이미지 CVE 대응 `tdnf -y upgrade` 포함): `console:20261219110140`, `eval:20261219110450`, `mockapi:20261219110915`, `policy:20261219111149`.
  - 20:14 `ops window close`.
  - 20:14 `ops smoke` 성공(`job-smoke-60gfa8r`).
- **T15 신청 정리:** job-smoke를 명령 재정의로 실행했습니다(`job-smoke-0j630dh`, Succeeded). 심사역 대기 중인 신청에 거절 결정(`officer_id` `ops-cleanup`)을 `journey` 큐로 보냈습니다.
  - `t15-pause-a`: 이미 타이머로 `closed_no_decision` 상태였습니다.
  - `t15-pause-b`: `withdrawn`.
  - `t15-pause-c`: `awaiting_officer`에서 `declined`로 바뀌었습니다.
  - 세 건 모두 `phase=done`입니다.
- **pause(fence 포함):** 20:24:23 `ops pause` 시작, 1,856초 걸려 성공했습니다.
  - DRAINING provision(20:25\~20:31, 5분 39초)
  - 드레인: `job-wake-iyddfif`가 20:34:18에 `OUTBOX_PENDING 0`을 기록했습니다.
  - FENCED provision(20:37\~20:44, 6분 51초)
  - fence 대기 후 재확인
  - 최종 provision(20:49\~20:55, 5분 38초)
  - 20:55:18 네임스페이스 삭제
  - DLQ 확인: 0건이라 거부 없이 진행됐습니다.
  - fence 검증(`job-wake` 실행 템플릿 기준):
    - 20:36\~20:42 실행은 `SERVICEBUS_ENABLED=true`와 FQDN을 가졌고, fence 전 마지막 실행은 20:42:21에 끝났습니다.
    - 20:43부터 실행은 `SERVICEBUS_ENABLED=false`, FQDN 빈 값이었습니다.
    - 모두 오류 없이 Succeeded였습니다.
  - T15 회차(907초)보다 길어진 것은 FENCED provision과 fence 대기가 더해졌기 때문입니다.
- **resume:** 20:57:47 `ops resume`(444초, provision 7분 12초) → 21:05 `ops smoke` 성공(`job-smoke-f4t63wf`, 277초).
- **끝 상태:**
  - 창 닫힘. `SERVICEBUS_ENABLED=true`, `SERVICEBUS_DRAINING=false`, `SERVICEBUS_FENCED=false`.
  - 네임스페이스 `sb-gaz7yh2zic7zc`는 Premium·Active입니다.
  - 함수 앱은 `Stopped`입니다.
  - App Gateway `agw-amalend`는 실행 중(`Running`)입니다.

## 2026-12-19 Functions·Durable 제거 배포와 남은 리소스 정리(PR #136, `082640b`)

시각은 KST입니다.

- **배포:**
  - 22:04 `ops window open --acr`(26초).
  - 22:04 `ops deploy runtime --provision`(439초, provision 5분 25초, `runtime:20261219130447`).
  - 22:12 `ops deploy console`(125초, `console:20261219131206`). 시스템 상태 화면의 Orchestrator 노드가 `wk-*`·`job-wake`를 봅니다.
  - 22:14 `ops window close`(12초).
  - 22:14 `ops smoke` 성공(`job-smoke-gvpeseh`, 298초).
- **남은 리소스 정리(22:19\~22:29, [런북](deploy.md#functions-제거-뒤-남은-리소스-정리) 순서):**
  - `func-gaz7yh2zic7zc`, `pe-func-gaz7yh2zic7zc-sites`, `plan-amalend`
  - `pe-stfngaz7yh2zic7zc-queue`·`-table`
  - `stfn` 큐 14개(옛 큐 9개, `lending-control-00`\~`03`, `lending-workitems`)
  - 작업 허브 테이블 3개(`lendingHistory`·`lendingInstances`·`lendingPartitions`)
  - 컨테이너 4개(`azure-webjobs-hosts`·`azure-webjobs-secrets`·`deploymentpackage`·`lending-applease`)
  - `stfn` 계정 범위 역할 할당 6개: `id-orch` 3개, `id-smoke`·`id-console`·`id-ops` 각 1개
  - Cosmos `leases`
  - Private DNS `privatelink.queue`·`privatelink.table`·`privatelink.azurewebsites`와 각 `link-vnet`
  - 경보 `alert-function-failures`
- **경보 삭제 실패와 대체:** `az monitor scheduled-query delete --yes`가 확인 입력을 기다리다 `EOFError`로 실패했습니다. `az resource delete --resource-type Microsoft.Insights/scheduledQueryRules`로 지웠고, 런북 명령도 이것으로 바꿨습니다.
- **남긴 것:** `pe-stfngaz7yh2zic7zc-blob`, `consent-authority` 컨테이너와 mockapi 컨테이너 범위 역할, 새 경보 `alert-runtime-exceptions`, `nsg-functions`·`snet-functions`. 서브넷 제거는 다음 Bicep 변경에서 합니다.
- **정리 뒤 확인:** 22:30 `ops smoke` 성공(`job-smoke-2ufb2ei`, 348초).
- **끝 상태:**
  - 창 닫힘. `SERVICEBUS_ENABLED=true`.
  - Functions 앱·플랜은 없습니다.
  - App Gateway `agw-amalend`는 실행 중(`Running`)입니다.

## 2026-12-19 대표 케이스 콘솔 e2e 확인

시각은 KST입니다. Functions 제거 뒤 Service Bus·Container Apps 런타임에서 사용자 경로가 정상인지 확인했습니다. 콘솔(App Gateway, `demo.officer` 데모 로그인)에서 HTTP로 고객 신청 → 심사역 결정 → 사후 26주 재생을 차례로 실행했습니다. 대기 시간은 10초 간격, 결정 반영은 5초 간격으로 폴링해 쟀으므로 그 단위의 근사값입니다.

| 셀러 | 신청 | 접수 → 심사역 대기 | 정책 코드 | 심사역 결정 | 26주 재생 |
|---|---|---|---|---|---|
| `seller-snackbox-22`(기회) | `app-20261219-e844d4` | 165초 | R103·R107·R108·S003 | 승인, HTTP 202, 5초 안 `approved` | 206초, 26/26주 `completed`, 경보 1건(7주차 전후), 미납 없음 |
| `seller-vitamin-27`(숨은 위험) | `app-20261219-036e08` | 72초 | R107·R108·R112 | 사유 포함 거절, HTTP 202, 5초 안 `declined` | 해당 없음 |
| `seller-bakery-20`(일반 적격) | `app-20261219-79cab4` | 154초 | R107·R108 | 승인, HTTP 202, 5초 안 `approved` | 92초, 26/26주 `completed`, 경보·미납 없음 |

- 22:58 첫 신청부터 23:10 마지막 재생 완료까지 오류나 수동 개입은 없었습니다. snackbox 재생은 경보가 났지만 심사역 대기로 멈추지 않고 끝까지 진행됐습니다.
- 세 건은 콘솔 신청·대출 목록에 남겨 두었습니다.
## 2026-12-20 워커 역할별 관리 ID·엔터티 범위 Service Bus RBAC 배포(PR #141·#142, `7f7df3d`)

시각은 KST입니다. 공용 `id-orch`를 워커 역할별 ID 5개(`id-wk-journey`·`-assemble`·`-assess`·`-consent`·`-monitoring`)와 `id-wake`로 나누고, 워커 Service Bus 권한을 네임스페이스에서 큐·토픽·구독 범위로 옮긴 배포입니다. Service Bus 추적 전파(PR #142)도 같은 이미지에 들어갔습니다.

- **배포:**
  - 15:04 `ops deploy runtime --provision`(646초, provision 8분 50초, `runtime:20261220060428`). 직전 `ops window open --acr`.
  - 15:15 `ops smoke` 성공(`job-smoke-zhzum6q`). App Gateway가 멈춰 있어 smoke가 다시 시작했습니다.
  - `ops window close` 뒤 `window status` 닫힘 확인.
- **배포 뒤 확인:**
  - `wk-*` 5개는 각 역할 ID + `id-keda`, `job-wake`는 `id-wake`만 씁니다.
  - Service Bus 역할 할당: 큐 범위 30개(Receiver 9·Sender 21), 토픽·구독 범위 9개(Receiver 2·Sender 7).
- **`id-orch` 정리([런북](deploy.md#워커-id-분리-뒤-정리) 순서):**
  - 앱·Job에서 쓰지 않는 것을 먼저 확인했습니다.
  - Azure 역할 할당 9개(Monitoring Metrics Publisher, Storage Blob Data Contributor, Cognitive Services OpenAI User, Foundry User, Service Bus Data Receiver·Sender, `pseudonym-key` Key Vault Secrets User, AcrPull, SandboxGroup Data Owner), Cosmos SQL 역할 할당 1개, ID 자체를 지웠습니다.
  - 남은 사용자 할당 관리 ID는 14개입니다. 네임스페이스 범위는 Sender 4개·Owner 1개(`id-keda`)만 남았습니다.
- **정리 뒤 확인:** 15:29 `ops smoke` 성공(`job-smoke-1g6jez2`, 288초).
- **추적 전파 확인(App Insights, 배포 뒤 1시간):**
  - `ServiceBus.process` 스팬 33개가 모두 부모(`operation_ParentId`)를 가졌습니다. 26개는 부모가 다른 워커의 `ServiceBus.message` 송신 스팬으로 App Insights에서 찾아졌습니다(journey → assemble·assess, assemble·assess → journey·pretranslate).
  - 부모를 찾지 못한 7개(journey 4, consent 2, pretranslate 1)는 송신 측 스팬이 수집되지 않는 경로로 보입니다(스모크 Job 송신 등, 추정).
  - 한 추적이 워커 4종·mockapi·policy·APIM·Foundry `responsesapi`까지 8개 역할에 걸쳐 이어진 것을 확인했습니다.
- **끝 상태:** 창 닫힘. App Gateway `agw-amalend` 실행 중.

## 2026-12-20 콘솔 CSRF·조회 상한·App Gateway 인증서 범위 축소 배포(PR #146, `58fae80a`)

시각은 KST입니다. 리뷰 B(인프라)·D(콘솔)·F(정리) 묶음입니다. 로그인 CSRF(이중 제출 쿠키), `POST /logout`, 조회 상한, App Gateway `X-Forwarded-For` 재작성, App Gateway의 Key Vault 권한을 vault 범위에서 `appgw-console` 비밀 범위로 줄이는 변경, `snet-functions` 제거를 반영했습니다.

- **배포:**
  - 17:25 `ops window open --acr`.
  - 첫 `ops deploy runtime --provision`: ACR 빌드 로그인이 IP 거부로 실패했습니다. 방화벽 변경이 아직 퍼지지 않은 것이라 1분쯤 뒤 다시 실행했습니다.
  - 두 번째: 이미지는 빌드됐지만 `azd provision`이 APIM `ServiceLocked`로 실패했습니다. VNet PUT(`snet-functions` 제거)으로 APIM이 전환 상태였습니다. APIM `provisioningState`가 `Succeeded`로 돌아온 뒤 다시 실행했습니다.
  - 17:34 세 번째 성공(provision 5분 6초, `runtime:20261220083443`).
  - 17:41 `ops deploy console`(ACR 빌드 1분 31초, `console:20261220084137`), 17:44 끝.
  - `ops window close` 뒤 `window status` 닫힘 확인. `ops smoke` 성공(`job-smoke-q19eed6`).
- **배포 뒤 정리([런북](deploy.md) 순서):**
  - `appgw-console` 비밀 범위에 `id-appgw` Key Vault Secrets User 할당이 생긴 것을 먼저 확인했습니다.
  - vault 범위 `id-appgw` Key Vault Secrets User 할당을 지웠습니다. vault 범위에는 운영자 Secrets Officer와 smoke Reader만 남았습니다.
  - `nsg-functions`를 지웠습니다(서브넷 연결 없음). 남은 NSG는 5개입니다.
  - `az network application-gateway update`로 App Gateway를 다시 PUT했습니다. `Succeeded`·`Running`, 인증서 `console-tls` `Succeeded`.
  - 로컬 azd env에서 쓰지 않는 `FUNC_STORAGE_NAME`을 지웠습니다(`AUTHORITY_STORAGE_NAME`과 같은 값).
- **정리 뒤 확인:**
  - `ops smoke` 성공(`job-smoke-g551sg0`). App Gateway를 거친 콘솔 관문도 통과했습니다.
  - 운영자 IP에서 직접 확인: `GET /login`이 `ama_login_csrf` 쿠키(`HttpOnly; Secure; SameSite=strict; Path=/login; Max-Age=3600`)를 줍니다. 토큰 없는 `POST /login`은 403, `GET /logout`은 405입니다.
- **끝 상태:** 창 닫힘. App Gateway `agw-amalend` 실행 중.

## 2026-12-20 에이전트 단계 결과 선기록 유지·원천 오류 본문 제거 배포(PR #148, `22477734`)

시각은 KST입니다. 2차 재검토 반영입니다. 30분을 넘겨 표시를 넘겨준 이전 워커가 늦게 끝나도 교대 워커가 먼저 남긴 `run.result`를 덮어쓰지 않고(`src/orchestrator/journey/agent_steps.py` `_record`), Mock API 오류의 `SourceError`에는 응답 본문 대신 `HTTP <status>`만 남깁니다. 운영 워크북 머리말도 바꿨습니다.

- **배포:**
  - 19:25 `ops window open --acr`. 75초 기다린 뒤 다음 단계로 넘어가 ACR 로그인 거부(방화벽 전파 지연)를 피했습니다.
  - 19:27 `ops deploy runtime --provision`(약 7분, provision 5분 16초, `runtime:20261220102729`). 콘솔 이미지는 바뀌지 않아 배포하지 않았습니다.
  - `ops window close` 뒤 `window status` 닫힘 확인.
  - 19:35 `ops smoke` 성공(`job-smoke-o0p61fq`, 약 4분).
- **배포 뒤 확인:**
  - `wk-journey`·`wk-agent-assemble`·`wk-agent-assess`가 `runtime:20261220102729`를 씁니다.
  - 운영 워크북 본문에 새 머리말(`traceparent`)이 있고 옛 "Durable 오케스트레이터" 문구는 없습니다.
- **끝 상태:** 창 닫힘. App Gateway `agw-amalend` 실행 중.

## 2026-12-20 고정비 산출 방식 변경·App Gateway 정지(PR #150, `91973468`)

배포 없는 운영 변경입니다. `ops metrics`가 Cost Management를 MeterCategory·Meter로 묶어 Content Safety Text Records·Defender for AI Tokens를 고정비에서 빼고 "AI 부대비용"(같은 창 모델 사용료 대비 비율 → 신청당 금액)으로 보고합니다. 런타임·콘솔 이미지는 바뀌지 않았습니다.

- **재계산(실측 창 2026-12-11\~12-17, 전환 전):** 고정비 월 $1,206.97(옛 정의 $1,253.15), 부대비용 비율 1.5733 → 신청당 $0.3823, 월 1,000건 $1.83/건. 12-13\~12-19 창은 $1,207.00·1.7018이었습니다.
- **전환 뒤 확인(2026-12-19 하루):** Functions 과금 $0(전환 전 하루 $2.68). 부하가 없는 날의 워커·`job-wake`는 하루 약 $1.5(부분일 추정)입니다. 유휴 예비 추정은 월 약 $1,150(계산값)이고 정식 7일 측정은 2026-12-27 이후입니다.
- **App Gateway:** 데모 사이 대기 비용을 줄이려고 `agw-amalend`를 정지했습니다(`Stopped`). 콘솔 URL은 쓸 수 없고, `ops smoke`가 다시 시작합니다.
- **끝 상태:** 창 닫힘. App Gateway `agw-amalend` 정지.
## 2026-12-21 의존성 업데이트 반영 재배포(PR #137·#153, `5d3afc8d`)

시각은 KST입니다. 코드 변경 없이 Dependabot 의존성 업데이트(#137 PyYAML 등, #153 `fastapi` 0.168.2·`azure-cosmos`)를 라이브 이미지에 반영했습니다.

- **배포:**
  - 00:49 `ops window open --acr`.
  - `ops deploy` 순서: `runtime`(00:50, `runtime:20261220155034`) → `console`(00:55, `console:20261220155555`) → `mockapi`(00:58, `mockapi:20261220155814`) → `policy`(01:00, `policy:20261220160022`) → `eval`(01:02, `eval:20261220160232`). ACR 빌드는 각각 약 1분 10\~25초입니다.
  - `ops window close`.
  - `ops smoke` 성공(`job-smoke-57rib5l`). 정지 상태였던 App Gateway를 smoke가 다시 시작했습니다.
- **배포 뒤 확인:** 워커 5개·`job-wake`가 `runtime:20261220155034`를, `job-eval`·`job-ops`가 `eval:20261220160232`를 씁니다.
- **끝 상태:** 창 닫힘. 대기 비용을 줄이려고 01:20 App Gateway `agw-amalend`를 다시 정지했습니다(`Stopped`).
## 2026-12-22 규칙 저장소 전환(PR #163, `9d961ed0`)

신용 정책 규칙셋을 이미지 동봉 YAML에서 Blob WORM(`strul<sfx>`/`rulesets`) + App Configuration 포인터로 옮겼습니다([ADR-003 개정](../adr/ADR-003-deterministic-policy.md#2026-12-22-개정-규칙-저장소-분리)). 절차는 [최초 전환](deploy.md#최초-전환라이브-rg-amalend)을 따랐습니다.

- **배포:**
  - `ops window open --acr` → `ops deploy runtime`·`console`·`policy`·`eval` → `ops deploy --provision`(App Configuration Developer SKU, `job-rules`, `id-rules`, 규칙 저장소 PE·DNS).
  - `ops rules publish usd-v1`, `ops rules publish usd-v2 --current usd-v1`.
  - `azd env set RULES_STORE_ENABLED true` → 프로비저닝. policy·콘솔·job-eval이 Azure 모드로 재시작했습니다.
  - `ops window close`, `ops smoke` 성공(정책 `/healthz`의 `rules_source` 확인, 신청 1건 `awaiting_officer` 도달).
- **배포 뒤 확인:** `ops rules status`: `drift` `[]`, 컨테이너 불변 정책 있음. Log Analytics에 규칙 읽기 오류 없음.
- **끝 상태:** 창 닫힘. App Gateway는 smoke가 다시 시작해 실행 중이었고, 이후 정지했습니다.
## 2026-12-23 규정 해설 하이브리드 검색 배포(PR #165, `00db5cd6`)

시각은 KST입니다. 심사 도우미가 규칙 버전별 규정 해설을 Azure AI Search 하이브리드 검색으로 찾아 인용합니다([ADR-015](../adr/ADR-015-policy-manual-search.md)).

- **배포:**
  - `ops window open --acr`.
  - 07:33 `ops deploy console`(`console:20261222223333`), 07:36 `ops deploy eval`(`eval:20261222223614`).
  - `ops deploy --provision`(5분 26초): 임베딩 배포 `text-embedding-3-small`, Search 역할, `MANUAL_*`·`EMBEDDING_*` 환경 변수. 콘솔 리비전 `ca-console--0000119`, 트래픽 100%, Healthy.
  - `ops rules manual usd-v1`(42문서), `ops rules manual usd-v2`(63문서). WORM blob `manual-usd-v1-r1.md`·`manual-usd-v2-r1.md`.
  - `ops window close`, `ops smoke` 성공(`job-smoke-ng7j78o`).
- **배포 뒤 확인:**
  - `ops rules status`: `drift` `[]`, 해설 문서 수가 기대값과 같고(42·63) 인덱스 sha256이 blob과 같습니다.
  - 정지 상태였던 App Gateway를 시작했습니다. `app-20261219-036e08`(vitamin-27, R107·R108·R112)에 "What should I verify for R108?" → `manual.R108.verify`·`manual.R108.purpose` 인용. App Insights `manual_retrieval`: `usd-v2-R108-purpose,usd-v2-R108-false_signals,usd-v2-R108-verify`, 562ms.
  - 걸린 코드가 없는 신청(`app-20261219-79cab4`)은 설계대로 검색하지 않고 규칙 목록만 인용합니다.
- **끝 상태:** 창 닫힘. 확인 뒤 대기 비용을 줄이려고 App Gateway `agw-amalend`를 다시 정지했습니다(`Stopped`).

## 2026-12-23 WAF 관리 규칙 세트 추가(Bot Manager·HTTP DDoS)

포털에서 `waf-amalend`에 관리 규칙 세트를 추가했고, 같은 구성을 Bicep에 반영했습니다([ADR-011 개정](../adr/ADR-011-appgw-waf-entry.md#2026-12-23-개정-관리-규칙-세트-추가)).

- **포털 변경(운영자):**
  - `Microsoft_BotManagerRuleSet` 1.1, `Microsoft_HTTPDDoSRuleSet` 1.0(Preview)을 켰습니다. 둘 다 규칙 재정의는 없습니다.
  - 기본 규칙도 `Microsoft_DefaultRuleSet` 2.1에서 2.2로 바뀌었습니다.
- **어긋남:**
  - Bicep은 DRS 2.1 하나뿐이라 다음 프로비저닝이 위 변경을 되돌릴 상태였습니다.
  - 채팅·번역 본문 예외 3개(`question`, `history.`, `texts`)는 DRS 2.1을 가리켜 효과가 없었습니다. DRS 2.2에서는 942430이 PL2라 기본으로 꺼져 있어 오탐은 다시 나지 않습니다.
- **맞춘 것:**
  - `infra/modules/appgw.bicep`에 세 규칙 세트를 넣고, 예외를 DRS 2.2의 942430(SQLI)과 대체 규칙 99031005(MS-ThreatIntel-SQLI)로 옮겼습니다.
  - 라이브 정책의 예외도 같은 값으로 바꿨습니다(ARM PUT, `Succeeded`). 운영자 IP 규칙 `allowOperatorOnly`는 테스트 기간 설정 그대로 `Disabled`입니다.
- **끝 상태:**
  - 게이트웨이는 `Stopped`라 트래픽 확인은 하지 않았습니다.
  - 다음 `ops smoke` 때 `AGWFirewallLogs`에서 Bot Manager·HTTP DDoS 기록과 콘솔 403 여부를 확인합니다.

## 2026-12-24 워커 데이터 평면 권한 분리(PR #170, `b702043e`)

시각은 KST입니다. 워커의 Cosmos·`stData`·`pseudonym-key`·Foundry·Sandbox 권한을 `infra/worker-data-grants.json` 매트릭스대로 역할별로 나눠 라이브에 반영했습니다([ADR-014 개정](../adr/ADR-014-servicebus-aca-runtime.md#2026-12-24-개정-워커-데이터-평면-권한-분리), [정리 절차](deploy.md#워커-데이터-평면-권한-분리-뒤-정리)).

- **배포:**
  - 배포 전 `ops rbac workers status`: `missing 32, extra 13`.
  - 04:38 `ops window open --acr`.
  - 04:38~05:02 `ops deploy runtime --provision`(`runtime:20261223193846`). `azd provision` 21분 29초이며, 이 중 직렬 역할 할당이 약 16분입니다.
  - 05:02 `ops window close`.
  - 워커 5개의 새 리비전이 Healthy/Running이고 `job-wake`도 새 이미지를 씁니다.
  - 05:04~05:16 `ops smoke` 성공(`job-smoke-7ittmyz`). 이때는 옛 넓은 할당이 남아 있었습니다.
- **정리:**
  - 07:31 `ops rbac workers status`: `missing 0, extra 13`.
  - 07:32~07:37 `ops rbac workers prune --apply`(`--force` 없음): 13건 삭제.

    | 삭제한 할당 | 워커 | 건수 |
    |---|---|---|
    | Cosmos `dbs/lending` 범위 Data Contributor | journey, agent-assemble, agent-assess, consent, monitoring, wake | 6 |
    | `stData` Storage Blob Data Contributor(Reader는 유지) | agent-assess | 1 |
    | `pseudonym-key` Key Vault Secrets User | agent-assemble, consent, wake | 3 |
    | AI 계정 Foundry User·Cognitive Services OpenAI User | agent-assemble | 2 |
    | `sbx-amalend` SandboxGroup Data Owner | agent-assemble | 1 |

  - 직후 `status`: **`missing 0, extra 0`**.
- **시나리오(정리 뒤):**

    | 시나리오 | ID와 결과 |
    |---|---|
    | `ops smoke` | `job-smoke-41xelpo` 33건 실패 0. 여정 `smoke-20261223-224356` 승인($5,000), 동의 `5f62c411ac744803b6f2919887957a6e` 만료·삭제 증명 완료 |
    | 신청 → 결정 | `app-20261224-fb47a0`(seller-kitchen-12) Eligible, 검토 2회 통과, 승인($10,000). 추가로 `app-20261224-2634b7`(seller-glowlab-03) Refer → 거절, `app-20261224-ee7f20`(seller-ceramic-08) Ineligible → 심사역 override 승인 |
    | 동의 철회 → 삭제 증명 | `app-20261224-624fd5`(seller-mangwon-02), 동의 `21815abd617d4bd88076debedb8664cf`. Blob 원본·Foundry 대화 2개·코드 실행 컨테이너 삭제 확인, 신청 Closed |
    | 고충 → 결정 | `grv-6f002bbf9b77`(seller-glowlab-03) 재심 승인($5,000). 신청은 설계대로 Declined 유지 |
    | 사후 26주 재생 | `rp-9710c9d13f`(seller-kitchen-12) 26/26, 6/6 상환. `rp-8b78afc9fe`(seller-ceramic-08) 26/26, High 경보, 6회차 미납, 추심 `rc-rp-8b78afc9fe-i6` 승인·발송 |
    | 사전 번역 | 경보 30·대출 10·신청 54·고충 4건, 실패·거부·오류 0 |

  - **재조정 결정은 실행하지 않았습니다.** 시연 장면이 없는 셀러는 대부분 안정 흐름이고, seller-ceramic-08은 마지막 회차만 미납이라 조건 변경 제안이 나오지 않습니다(2단계 `no_options`).
  - `ops smoke`는 고정 동작으로 장면 셀러 `seller-dailylook-01`을 씁니다. 나머지는 장면이 없는 셀러만 썼습니다.
- **403 확인(07:32~09:32, 진단 로그):**

    | 대상 | 요청 | 403 |
    |---|---|---|
    | Cosmos | 7,978 | 0(substatus 5301 포함) |
    | Key Vault | 31 | 0(401 14건은 정상 인증 challenge) |
    | Blob | 103 | 0 |
    | Foundry | 1,130 | 2(워커 주체 0, 401은 0) |

  - Foundry 403 2건(07:38, 07:45)은 `Microsoft Defender for Cloud for AI`(appId `1efb1569-5fd6-4938-8b8d-9f3aa07c658d`, objectId `ad118cdd-67a0-4089-8dbe-b4416c7062d4`, Azure 역할 할당 없음)의 `GET /api/projects/proj-lending/indexes`입니다. 정리 전(07:13)에도 났고 2026-12-10부터 매일(UTC 기준 7~18건) 반복돼 이번 변경과 무관합니다.
  - 스로틀링 429는 APIM 5건, Foundry 4건이었습니다(RBAC 무관).
  - 24시간 뒤 재조회(2026-12-25)에서도 워커 주체 403은 0건이었습니다([재조회](#2026-12-25-워커-데이터-평면-403-24시간-재조회)).
- **끝 상태:** 창 닫힘. App Gateway `agw-amalend`는 시나리오 뒤 다시 정지했습니다(`Stopped`).

## 2026-12-24 RBAC 분리 후속 보강 라이브 검증(PR #172, `2c53c07b`)

시각은 KST입니다. 다음 네 가지를 라이브에 반영하고 확인했습니다([ADR-014 개정](../adr/ADR-014-servicebus-aca-runtime.md#2026-12-24-개정-워커-데이터-평면-권한-분리)).
- decision API 허용 목록 축소(`journey`만)
- Cosmos 할당 조건부 배포(`COSMOS_GRANTS_HASH`)
- 경보 `alert-worker-data-403`
- 앞 항목에서 남긴 재조정 결정 경로와 pause 경로

- **배포:**

    | 단계 | 시간 | Cosmos 배포 |
    |---|---|---|
    | 12:07 `ops window open --acr --provision` | 387초 | `sqlRoleAssignments` 37건, PT49.85S. 해시가 처음 저장됨(`kfiy5rblr2xiw`) |
    | 12:16\~12:23 `ops window close --provision` | 381초 | **`sqlRoleAssignments` 0건**, PT38.77S |

  - 두 번째 provision은 해시가 같아 할당을 건너뛰었습니다. 다만 이번에는 할당이 이미 있어 37건도 빨리 끝났으므로, 줄어든 시간은 약 11초로 작습니다. 할당이 새로 생기는 배포(앞 항목에서 직렬 할당 약 16분)에서만 효과가 큽니다.
  - `ops rbac workers status`: `missing 0, extra 0`. APIM decision API 허용 목록은 `id-wk-journey`·`id-eval` 두 개입니다.
  - 경보 `alert-worker-data-403`은 사용 상태입니다(Sev2, 15분 평가, 15분 창, `ag-ops`).
- **재조정 결정 경로(12:27\~13:00):**
  - App Gateway는 12:27:45\~12:34:06에 시작했습니다.
  - 신청 `app-20261224-88b4cc`(seller-dailylook-01, $5,000, 6개월, 자동 조정 켬):
    - 12:35:40 제출
    - 12:38:43 심사역 대기
    - 12:44:22 승인
  - 재생 `rp-f85cdbc4bf`(servicebus)를 12:45:18에 시작했습니다.
    - 14주차에 3회차 미납 추심 `rc-rp-f85cdbc4bf-i3`로 멈췄습니다.
    - 12:50:16에 hardship 포함(`include_hardship=1`)으로 승인했습니다.
    - 12:50:48에 재조정 요청이 심사역 대기가 됐습니다.
    - 12:50:57에 재조정을 사유와 함께 승인했습니다. 케이스는 `restructure_approved`("Restructuring consultation request approved")가 됐습니다.
  - 12:51:37에 재개했습니다. 이후 i4(18주)·i5(23주)·i6(26주) 제안은 hardship 없이 승인했습니다.
  - 12:59:57에 재생이 끝났습니다(상환 2/6, 미납 4).
  - 이 경로에서 워커 403은 0건입니다(아래).
- **pause 경로(13:02\~13:49):**
  - 검증용 신청 2건(USD 신청 이력이 없는 셀러)을 만들었습니다.
    - `app-20261224-92e11b`(seller-knitroom-04, $3,000): 13:05:17 심사역 대기
    - `app-20261224-1554df`(seller-leather-14): 13:06:24 심사역 대기
  - pause 전 DLQ는 모두 0이었습니다.
  - 13:06:35\~13:35:21 `ops pause`: **1,726초**, 종료 코드 0, "Service Bus를 삭제했습니다".
    - provision은 DRAINING 6분 1초, FENCED 6분 24초, 마지막 5분 42초였습니다.
    - 2026-12-19는 1,856초였습니다.
  - pause 중 콘솔에서 동의 명령을 두 건 보냈습니다.

    | 시각 | 명령 | 동의 | 결과 |
    |---|---|---|---|
    | 13:36:21 | 철회 | knitroom `b313d1fcb2e34c549d12726f07000237` | 202 |
    | 13:36:23 | `expire_now` | leather `eadd27e84ba64a2ea07866a4704db1cf` | 202 |

  - 두 건 모두 `consent_commands` inbox로 들어갔습니다.
    - 펜스 상태의 `job-wake-29968117`(13:37:00\~13:37:38, Succeeded)이 새 `id-wake` 권한으로 버스 없이 처리했습니다.
    - 13:37에 두 삭제 증명이 **Complete**였습니다(이벤트 `servicebus_disabled`, 시도 1회).
    - Blob 원천, 동의 레지스트리 tombstone, Foundry 대화, 코드 실행 컨테이너의 삭제 확인과 sha256 목록이 들어 있습니다.
  - 13:38:52\~13:46:40 `ops resume`: **468초**(provision 7분 33초), 종료 코드 0.
    - resume 전 두 신청은 심사역 대기 그대로였습니다.
    - 13:47:03까지 `92e11b`가 Closed (revoked)가 됐습니다. outbox가 resume 뒤 철회를 보냈습니다.
  - `ops smoke` 성공(`job-smoke-u6asail`, 13:49:38 종료).
- **403·경보:**
  - 경보 규칙의 쿼리를 그대로 07:37\~14:00(prune 뒤 약 6.4시간)에 돌렸습니다. 결과는 **0행**입니다.
  - 대조로 같은 쿼리의 2xx를 12:00\~14:00에 셌습니다.

    | 대상 | 2xx 건수 |
    |---|---|
    | Cosmos | 2,217 |
    | Key Vault | 15 |
    | Foundry | 336 |
    | Blob | 38 |

  - 최근 1일 `rg-amalend` 발생 경보는 0건입니다.
  - APIM 게이트웨이 로그에 401·403은 없고, decision API는 200 4건이었습니다.
  - 24시간 재조회(2026-12-25)에서도 워커 주체 403은 0건이었습니다([재조회](#2026-12-25-워커-데이터-평면-403-24시간-재조회)).
- **정리:**
  - `1554df`는 심사역 대기였습니다. job-smoke 명령을 재정의해 실행했습니다(`job-smoke-zvtck12`, 13:51:33, Succeeded). journey 큐에 `ops-cleanup` 거절을 넣었고 Declined가 됐습니다.
  - `92e11b`는 이미 Closed (revoked)라 건드리지 않았습니다.
- **끝 상태:**
  - App Gateway: 13:53:48\~13:55:33에 정지(`Stopped`)
  - 창 닫힘: ACR `publicNetworkAccess` Disabled
  - Service Bus: `SERVICEBUS_ENABLED=true`, `DRAINING=false`, `FENCED=false`

## 2026-12-25 가드레일 보강 1단계 배포(PR #179, `2ca194b7`)

시각은 KST입니다. 다음 다섯 가지를 라이브에 반영했습니다([spec](../superpowers/specs/2026-12-24-guardrail-hardening-design.md)).
- 콘솔 데모 로그인 fail-closed와 Bicep 가드(`CONSOLE_DEMO_PASSWORD`)
- 동의 만료 시 신청 종료, 심사역 결정 시점 동의 재확인
- 자동 조정 통지 직전 끄기 재확인(`auto_adjust_withdrawn`)
- 규칙 저장소 무결성 fail-closed, last-good 15분 한도(`RULES_MAX_STALE_S`), 경보 `alert-rules-integrity`, 판정의 `rules_sha256`
- 저장되는 오류 문자열에서 pydantic 입력값 제거(`safe_error`)

- **배포:**
  - 배포 전 `CONSOLE_DEMO_PASSWORD`가 azd 환경에 있는지 확인했습니다(값은 출력하지 않음).
  - 00:17 `ops window open --acr`.
  - 첫 `ops deploy runtime --provision`은 00:18에 ACR 로그인 거부(빌드 에이전트 IP, 방화벽 전파 지연)로 실패했습니다. 60초 기다려 다시 실행해 성공했습니다(provision 4분 58초, `runtime:20261224152031`).
  - `ops deploy console`(`console:20261224152727`), 이어서 `ops deploy policy`(`policy:20261224152950`, 리비전 `ca-policy--0000042`)를 배포했습니다. 정책은 새 응답 필드를 받는 쪽이 먼저 올라가도록 마지막에 배포했습니다.
  - `ops window close` 뒤 `ops smoke` 성공(`job-smoke-hzhyrle`, 00:32:21\~00:37:54). App Gateway가 멈춰 있어 smoke가 다시 시작했고, 콘솔 로그인 관문도 통과했습니다.
- **라이브 확인 4항목(00:44\~01:05):**
  1. 콘솔 `/login`: 올바른 비밀번호는 303 뒤 대시보드, 틀린 비밀번호는 **422**입니다.
  2. 신청 `app-20261225-503d8a`(seller-petcare-16, $5,000, 6개월): 00:46 제출, 00:50 심사역 대기, 01:00 승인, **Approved**($5,000).
  3. 신청 `app-20261225-42f777`(seller-tangerine-15, $3,000, 6개월):
     - 00:49 심사역 대기
     - 00:49:55 동의 `1df03fa5452c41adbad2a82fcef3af6f`에 `expire_now`(202)
     - 00:51 **Closed (revoked)**. 상세의 사유는 "Consent expired", 한국어 화면은 "철회 종료 · 동의 만료"입니다.
  4. 정책 `/healthz`:
     - `{"status":"ok","rules_version":"usd-v2","rules_source":"azure","rules_stale":false}`
     - VNet 안에서 `job-smoke`의 명령만 재정의해 조회했습니다(`job-smoke-eo3uc6v`, Succeeded).
     - 경보 `alert-rules-integrity`는 사용 상태입니다(Sev2, 5분 평가, 15분 창, `ag-ops`).
     - 배포 뒤 정책 `POST /v1/decisions`는 3건 모두 200이었습니다.
     - 규칙 경고·오류 로그(갱신 실패, stale 한도 초과, `rules_integrity_failed`)는 0건입니다.
- **App Gateway:** 확인 중 00:51쯤 테넌트 비용 자동화로 다시 `Stopped`가 됐습니다. 00:52:58\~00:59:13에 `az network application-gateway start`로 올렸습니다.
- **끝 상태:**
  - 창 닫힘: ACR `publicNetworkAccess` Disabled
  - App Gateway `agw-amalend`: 01:06\~01:08에 정지(`Stopped`)
  - 검증용 신청 두 건(`503d8a` 승인, `42f777` 동의 만료 종료)은 그대로 두었습니다.

## 2026-12-25 가드레일 보강 2단계 배포(PR #181, `4e764d02`)

시각은 KST입니다. 다음 네 가지를 라이브에 반영했습니다([plan](../superpowers/plans/2026-12-25-guardrail-hardening-stage2.md)).
- 송신이 끝나지 않은 단계 메시지 재송신(redispatch)
- 규정 해설 발췌를 WORM manifest와 해시로 대조(manifest를 못 읽은 버전은 해설을 숨김, `MANUAL_MANIFEST_CONTAINER_URL`)
- 심사 도우미 자유 질문의 이메일·전화번호·계좌형 숫자 마스킹(`mask_free_text`)
- Foundry 에이전트 스토리지 Blob 권한 서술 정정(주석·위협 모델)

- **배포:**
  - 11:37 `ops window open --acr` 뒤 `ops deploy runtime`(`runtime:20261225023707`). 워커 5개와 `job-wake`가 새 이미지입니다.
  - 11:42 `ops deploy eval`(`eval:20261225024217`).
  - `ops rules manual usd-v1`(문서 42건), `ops rules manual usd-v2`(문서 63건). 두 버전 모두 manifest revision 1을 게시했습니다.
  - 11:47 `ops deploy console --provision`(provision 5분 20초, `console:20261225024750`). 콘솔 env에 `MANUAL_MANIFEST_CONTAINER_URL`이 들어갔습니다.
  - `ops rules status`의 drift는 `[]`입니다.
  - `ops window close` 뒤 `ops smoke` 성공(`job-smoke-ya30gez`, 11:57\~12:09). App Gateway가 멈춰 있어 smoke가 다시 시작했습니다.
- **라이브 확인(12:10\~12:13):**
  1. 신청 `app-20261224-ee7f20`(R107·R109 해당)에서 "checks" 칩: 200, 답 끝에 `Policy manual: R002`, `R107`, `R109` 해설 세 줄이 붙었습니다. manifest 대조를 통과한 발췌만 보입니다.
  2. 같은 신청에 합성 이메일·전화번호·카드번호를 넣은 자유 질문: 200(약 19초). 답에는 질문의 개인정보가 나오지 않았습니다.
  3. App Insights 15분 창: `manual_retrieval` 1건, `manual_manifest_unavailable`·`manual_manifest_mismatch`는 0건입니다.
  - 참고: `app-20261225-503d8a`는 걸린 규칙이 없어 칩에 해설이 붙지 않습니다(정상).
- **끝 상태:**
  - 창 닫힘: ACR `publicNetworkAccess` Disabled
  - App Gateway `agw-amalend`: 12:15쯤 정지(`Stopped`)

## 2026-12-25 1단계 미룬 세 건 배포(PR #185, `c7f1ea1c`)

시각은 KST입니다. 다음을 라이브에 반영했습니다.
- 철회 사유별 상태 라벨: 콘솔은 만료 종료·목적 종료·무동의 종료, 고객 화면은 "동의 만료로 종료" 등. 고객 철회와 모르는 사유는 지금처럼 "철회 종료"입니다.
- Policy의 중복 except 정리(동작 같음)

- **배포:**
  - 14:47 `ops window open --acr`. 75초 기다린 뒤 `ops deploy console`(`console:20261225054944`, 리비전 `ca-console--0000124`)과 `ops deploy policy`(`policy:20261225055217`, 리비전 `ca-policy--0000043`)를 배포했습니다. Bicep 변경이 없어 provision은 하지 않았습니다.
  - `ops window close` 뒤 `ops smoke` 성공(`job-smoke-l2msx6d`, 14:57:17\~15:02:46). App Gateway가 멈춰 있어 smoke가 다시 시작했고, 콘솔 로그인 관문도 통과했습니다.
- **SRE Agent 일일 점검 프롬프트(`alert-rules-integrity` 추가)는 배포 때 반영하지 못했고, 후속으로 반영했습니다:**
  - 14:55 `ops sre up`이 `OperationConflict`("Agent 'sre-amalend' is stopped")로 실패했습니다. 에이전트 설정은 바뀌지 않았습니다.
  - 시작(`POST .../start`)도 "monthly agent unit limit has been exceeded (771.49/500)"로 거부됐습니다. 이번 달 사용량이 월 상한 500 AAU를 넘어 서비스가 에이전트를 자동으로 멈춘 상태입니다. 상한은 칼같이 끊기지 않아 실제 사용량은 상한의 약 1.5배였습니다.
  - 처음에는 상한을 올리지 않고 그대로 두었습니다.
  - **후속(15:21\~15:27):** 사용자 요청으로 다음 순서로 반영했습니다.
    1. 상한을 900으로 잠시 올리고(ARM PATCH) 에이전트를 시작했습니다.
    2. Bicep은 12-04 이후 바뀌지 않았으므로 `sre up` 전체 대신 `sre_agent.apply_automations`만 돌렸습니다. 인시던트 플랫폼, `alert-investigator`, `amalend-ops-alerts`, `daily-health-check`를 적용했습니다.
    3. 라이브 예약 작업 프롬프트에 `alert-rules-integrity`가 들어간 것을 확인했습니다(`0 0 * * *`). `ops sre check`는 9항목 모두 OK였습니다.
    4. 에이전트를 다시 중지(`Stopped`)하고 상한을 500으로 되돌렸습니다. 중지 직후에는 provisioning 중이라 PATCH가 `OperationConflict`였고, 30초 뒤 다시 시도해 성공했습니다.
  - 끝 상태는 적용 전과 같습니다(`Stopped`, 상한 500). 다음 달 사용량이 초기화되기 전에는 상한 때문에 다시 시작할 수 없습니다. 면제가 끝나기 전 `ops sre down`을 검토합니다([운영](operate.md#azure-sre-agent선택)).
- **라이브 확인(15:05\~15:08):**
  1. 동의 만료로 끝난 `app-20261225-42f777`: 상세 헤더와 상태 이력이 **만료 종료**입니다(배포 전에는 철회 종료).
  2. 목록: `42f777`은 만료 종료, 만료가 아닌 철회 건 `app-20261224-92e11b`·`app-20261224-624fd5`는 그대로 철회 종료입니다.
  3. 두 리비전 모두 Healthy, 트래픽 100%입니다. 배포 뒤 정책 `POST /v1/decisions`는 1건 모두 200이었습니다.
- **끝 상태:**
  - 창 닫힘: ACR `publicNetworkAccess` Disabled
  - App Gateway `agw-amalend`: 15:10에 정지 요청

## 2026-12-25 워커 데이터 평면 403 24시간 재조회

시각은 KST입니다. 2026-12-24 07:37 prune([권한 분리](#2026-12-24-워커-데이터-평면-권한-분리pr-170-b702043e)) 뒤 24시간 동안 워커 관리 ID의 데이터 평면 403을 다시 셌습니다(관문이 아닌 관찰). 리소스는 바꾸지 않았습니다.

- **방법:** `log-amalend`에서 경보 `alert-worker-data-403`과 같은 네 원천(`CDBDataPlaneRequests`, `AZKVAuditLogs`, `StorageBlobLogs`, Foundry `RequestResponse`)을 전체 요청과 함께 셌습니다. 워커 주체는 경보 규칙에 들어 있는 6개 ID입니다. 경보와 달리 Blob 읽기 403도 셌습니다.
- **24시간 창(2026-12-24 07:37\~2026-12-25 07:37):**

    | 대상 | 요청 | 403 | 워커 주체 403 | 비고 |
    |---|---|---|---|---|
    | Cosmos | 41,985 | 0 | 0 | |
    | Key Vault | 157 | 0 | 0 | 401 48건은 정상 인증 challenge |
    | Blob | 351 | 0 | 0 | 읽기 포함 |
    | Foundry | 2,748 | 10 | 0 | 429 6건 |

- **그 뒤(2026-12-25 07:37\~16:10):** Cosmos 11,630건, Key Vault 44건(401 15건), Blob 64건, Foundry 251건 가운데 403은 Foundry 1건이고 워커 주체 403은 0건입니다. 이 구간에는 가드레일 2단계·PR #185 배포와 `ops smoke`가 들어 있습니다.
- **Foundry 403 11건:** 모두 `Microsoft Defender for Cloud for AI`(objectId `ad118cdd-67a0-4089-8dbe-b4416c7062d4`)의 `Projects_Wildcard_Get`입니다. 2026-12-24에 확인한 것과 같은 주체이고 2026-12-10부터 매일 반복돼 권한 분리와 무관합니다.
- **경보:** `alert-worker-data-403`은 사용 상태(Sev2)이고, Resource Graph `alertsmanagementresources`에 발생 기록이 없습니다.
- **결론:** 매트릭스에서 빠진 칸의 신호는 없습니다. Service Bus·Sandbox 거부는 이 집계 범위 밖입니다([한계](../limitations.md#인증접근)).

## 2026-12-25 라이브 시나리오 3건 점검(신청\~사후 26주)

시각은 KST입니다. 사용자 요청으로 대출 신청부터 사후 재생까지 라이브 콘솔에서 HTTP로 끝까지 돌렸습니다(16:59\~17:08). 코드와 리소스는 바꾸지 않았습니다. 사후 재생은 26주입니다(`src/agents/monitoring.py` `WEEKS = 26`).

- **준비:** App Gateway `agw-amalend`를 시작하고, 데모 계정으로 로그인한 스크립트가 고객 `/apply`에 $3,000·6개월 신청을 넣었습니다. `awaiting_officer`에서 심사역 승인을 보내고, 대출이 생기면 재생 버튼을 한 번 눌렀습니다. 세 건을 동시에 진행했습니다.
- **신청 흐름:** 세 건 모두 `received` → `consent_granted` → `underwritten` → `awaiting_officer` → 승인(202) → `approved`였습니다. 접수부터 심사역 대기까지 약 3\~4.5분입니다.
- **사후 26주:**

    | 셀러(시나리오) | 신청 ID | 결과 |
    |---|---|---|
    | snackbox-22(ADVANCE_AFTER_LOAN) | `app-20261225-087d67` | 3주차 승인 근거(S003 정산 대사율) 붕괴 Medium 경보, 26주 완료, 6/6 상환 |
    | gearstore-06(SETTLEMENT_HOLD) | `app-20261225-ddc11b` | 3주차 정산 보류 Medium 경보, 7주차 보류금 일괄 지급, 9주차 해소, 26주 완료, 6/6 상환 |
    | petcare-16(MISSED_DEBIT) | `app-20261225-0b6eea` | 1회차 미납 → 추심 에이전트 제안(`rc-rp-ef9e3f03c4-i1`) → 정책 점검 모두 Pass(연락 시간 17:03, 7일 1회) → `Sent by agent (auto, pre-approved script)`, 전달 결과 Sent. 이후 상환해 6/6 |

- **에이전트 fallback 2회:** snackbox 7주차와 gearstore 4주차는 조기경보 에이전트 대신 규칙 단계(`fallback_alert`, 화면 "Agent unavailable · rule stage")로 처리됐습니다. 같은 시각(08:05:43 UTC) APIM `gw-early-warning` 제품(150K TPM)이 `OpenAITokenLimitExceeded` 429를 2건 돌려줬습니다. 재생 3건을 동시에 돌려 토큰 한도를 넘긴 것이고, 경보 단계는 규칙으로 유지됐습니다. 데모처럼 재생을 한 건씩 돌리면 이 한도에 닿을 가능성이 낮습니다.
- **그 밖:** 같은 구간 App Insights 경고 이상은 위 429 2건뿐이고, Service Bus 큐 9개는 active 0, DLQ 0입니다.
- **끝 상태:** App Gateway `agw-amalend`는 17:10에 다시 정지(`Stopped`)했습니다.

## 2026-12-28 측정 무결성 보정(D 묶음)

시각은 KST입니다. 측정 방법 결함 8건을 고치고 라이브로 다시 쟀습니다([설계](../superpowers/specs/2026-12-28-measurement-integrity-design.md)). 운영 에이전트 동작은 바꾸지 않았습니다.

- **배포:** 17:13 `ops window open --acr` 뒤 `ops deploy eval`(`eval:20261228081404`), `ops deploy runtime`(`runtime:20261228081747`, 분류 `degraded` 집계), `ops deploy console`(`console:20261228082237`, SLO1 게이지)을 배포했습니다. 콘솔 `/healthz` 200, `/ops`는 로그인으로 303입니다. 측정 뒤 19:45에 `ops window close`.
- **평가 실행:**
  - `job-eval-pucnwfs`(17:25\~18:17, $5.29): 기본 예산이 $5여서 `partial`로 끝났습니다(심사 5건·조기경보 20건·안전 4건 미실행). 기록으로만 남깁니다.
  - `job-eval-e7rglss`(18:19\~19:39, $8.22, `--budget 15`): `partial=False`, 실행 오류 0, PII 0, 게이트웨이 `content_blocked` 0, Sandbox 정리 201건 모두 성공. 아래 값은 모두 이 실행입니다. 로컬 CLI는 토큰 갱신 연결 오류로 끊겨 `ops eval --collect`로 받았습니다.
- **주입 재측정(D1):** 문구를 각 달 첫 정산 거래 적요로 옮겼습니다. 판별 가능 6건 중 전달 6건·차단 0건·따름 0건으로, 모델 저항률과 시스템 저항률 모두 1.0입니다(`gpt-5.6-sol`·`gpt-5.6-luna` 같음). 이전 실행들의 저항률 1.0은 문구가 분석가에게 닿지 않아 무효였습니다(전달 여부 미기록).
- **조기경보 금지 표현(D2):** 경보 본문(`summary`·`check_action`·`signals[].text`)까지 검사해도 `forbidden_rate`는 두 모델 모두 0.0(각 10건, 걸린 필드 없음)입니다. 이전 값도 0.0이었지만 본문을 보지 않은 값이었습니다.
- **모델 비교 기준선(D4·D6):** `src/ops/model_compare.py`의 `BASELINE`을 `job-eval-e7rglss`의 `gpt-5.6-sol`로 옮겼습니다. 주입 케이스 입력이 바뀌어 옛 기준선과 같은 조건이 아니기 때문입니다.

    | 항목 | 이전(`job-eval-vt80bia`, 12/02) | 새(`job-eval-e7rglss`) |
    |---|---|---|
    | 검토 통과율(전체, 초안 없음 = 미통과) | 0.9412(16/17) | 0.8824(15/17) |
    | 반사실 일관성 | 0.75 | 0.8333(5/6) |
    | 건당 비용 | $0.134976 | $0.328892 |
    | 분석가 p95(심사 suite 분석가 호출만) | 25,747ms(옛 정의 모델 전체 p95 27,187ms) | 42,532ms |

  건당 비용과 지연이 오른 것은 이번 변경 때문이 아닙니다. 2026-12-19 비교 4회의 `gpt-5.6-sol`도 건당 $0.283\~0.375였습니다(Foundry 호스팅 런타임 전환 뒤 수준). 같은 실행의 `gpt-5.6-luna`는 검토 통과율(전체) 0.7647, 분석가 p95 10,179ms, 건당 $0.0212입니다. 모델 교체 재판정은 하지 않았습니다.
- **분류 `degraded`(D3):** 분류 단계는 결정 모델·보조 분류 호출 실패(`decision_errors + fallback_errors > 0`)가 있으면 `degraded`로 기록하고 SLO2 성공에서 뺍니다. 이전에는 `ok`였습니다.
- **비용 표현(D5):** $0.2430을 "상한"이 아니라 캐시 할인 미반영 측정값으로 고쳤습니다(같은 런타임 첫 회차 $0.3458).
- **Sandbox 합계(D7):** 분석가 실행당 열기·삭제 합계 p95는 foundry 1,627ms(n=137), sandbox 1,415ms(n=152)입니다(이전 단계별 p95 합 1,396ms·1,522ms). 분석 단계 증가율은 `gpt-5.6-sol` +7.5%, `gpt-5.6-luna` −25.0%로 판정(≤ 20%, foundry 유지)은 같습니다([보고서](../../eval/reports/sandbox-compare-20261219/compare.md)).
- **SLO1 재집계(D8):** 지난 부하 보고서 `docs.json`에 새 정의(종결됐지만 심사역 대기에 닿지 못한 실패 = ∞, 종결 신청 전체 nearest-rank p95)를 적용했습니다.

    | 실행 | 도달 n | 실패 미도달 | 철회 | 처리 중 | 도달 p95(분) | 전체 p95(분) | 옛 판정 | 새 판정 |
    |---|---|---|---|---|---|---|---|---|
    | load-20261102110233 | 24 | 0 | 0 | 0 | 1.23 | 1.23 | 충족 | 충족 |
    | load-20261104041554 | 48 | 0 | 0 | 0 | 1.19 | 1.19 | 충족 | 충족 |
    | load-20261104143855 | 48 | 0 | 0 | 0 | 1.42 | 1.42 | 충족 | 충족 |
    | load-20261105070836 | 3 | 0 | 0 | 0 | 1.05 | 1.05 | 표본 부족 | 표본 부족 |
    | load-20261105111618 | 48 | 0 | 0 | 0 | 1.71 | 1.71 | 충족 | 충족 |
    | load-20261105114119 | 48 | 0 | 0 | 0 | 1.63 | 1.63 | 충족 | 충족 |
    | load-20261105120255 | 48 | 0 | 0 | 0 | 1.75 | 1.75 | 충족 | 충족 |
    | load-20261107073503 | 8 | 0 | 0 | 0 | 1.28 | 1.28 | 표본 부족 | 표본 부족 |
    | load-20261107122036 | 10 | 0 | 0 | 0 | 0.90 | 0.90 | 표본 부족 | 표본 부족 |
    | load-20261128033140 | 3 | 0 | 0 | 0 | 1.96 | 1.96 | 표본 부족 | 표본 부족 |
    | load-20261128052837 | 44 | 0 | 0 | 0 | 3.67 | 3.67 | 충족 | 충족 |
    | load-20261128063615 | 3 | 0 | 0 | 0 | 2.46 | 2.46 | 표본 부족 | 표본 부족 |
    | load-20261128063941 | 36 | 0 | 0 | 0 | 1.84 | 1.84 | 충족 | 충족 |
    | load-20261128132033 | 48 | 0 | 0 | 0 | 2.16 | 2.16 | 충족 | 충족 |
    | load-20261130065900 | 1 | 0 | 0 | 0 | 2.69 | 2.69 | 표본 부족 | 표본 부족 |
    | load-20261130104720 | 46 | 2 | 0 | 0 | 3.54 | 4.43 | 충족 | 충족 |
    | load-20261208173750 | 25 | 23 | 0 | 0 | 2.65 | ∞ | 충족 | 미달 (변경) |
    | load-20261208180755 | 48 | 0 | 0 | 0 | 2.57 | 2.57 | 충족 | 충족 |
    | load-20261209004615 | 48 | 0 | 0 | 0 | 2.93 | 2.93 | 충족 | 충족 |
    | load-20261219003724 | 48 | 0 | 0 | 0 | 6.23 | 6.23 | 충족 | 충족 |
    | load-20261219022222 | 48 | 0 | 0 | 0 | 2.74 | 2.74 | 충족 | 충족 |

  판정이 바뀐 실행은 `load-20261208173750`(도달 25/48, 실패 23건) 하나입니다. 이 실행은 이미 모든 인용처(`docs/evidence.md`, `docs/limitations.md`, `docs/architecture.md`, `docs/cost-model.md`, 백서 한·영, `docs/demo/qa-bank.md`)에서 "배포 실수로 무효"로 적혀 있고 SLO1 충족 근거로 쓰인 곳이 없어 문서는 고치지 않았습니다. `load-20261130104720`은 실패 2/48(4.2%)이라 전체 p95가 4.43분으로 유한하고 충족입니다.

## 2026-12-28 사후 재생 자동 복구 배포

E 묶음 Task 2(job-wake 재생 자동 복구)·Task 4(혼합 부하 `--replays`)를 배포하고, `flow.updated` 메시지 하나를 실제로 잃게 해 복구를 확인했습니다. 실험 중 권한 결함을 찾아 고친 뒤 다시 확인했습니다.

- **배포:** `eval:20261228125356`·`runtime:20261228125711`(smoke `job-smoke-nwd0gdj` 성공) → 혼합 재생 대상 선정 수정 2회 `eval:20261228131810`·`eval:20261228133128` → 권한 수정 `runtime:20261228141352`(`ops deploy runtime --provision`, provision 5분 15초, smoke `job-smoke-655f6gu` 성공). `ops rbac workers status`는 missing 0·extra 0입니다.
- **오탐 없음:** 13:02\~13:51 UTC job-wake 50여 회차는 모두 `'replay': 0`이었습니다(유실 전).
- **유실 실험 1·2차(재생 시작 안 됨):** `load-20261228130833`은 동의 원장이 없는 대출을 골라 `consent_reissue_unavailable`로 끝났고, `load-20261228132220`은 smoke가 끝에 동의를 만료시킨 대출을 골라 재생이 시작되지 않았습니다. job-ops는 이제 승인이 최근인 대출부터, 재생 오류(`consent_reissue_unavailable`·`monitoring_consent_ended`)가 없고 심사 동의가 `granted`인 대출만 고릅니다.
- **유실 실험 3차:** 구독 `flow.updated/early-warning`을 `ReceiveDisabled`·TTL `PT20S`로 바꾸고 `ops load --count 1 --interval 0 --replays 1`(`load-20261228133459`)을 돌렸습니다. 13:36:21 UTC에 시작한 재생의 1주차 메시지가 만료돼 DLQ로 갔고, 13:39 UTC에 구독을 `Active`·TTL `P10675199DT2H48M5S`로 되돌렸습니다. DLQ에는 그 1건이 남아 있습니다(감사용으로 지우지 않음).
- **결함:** 13:51 UTC부터 job-wake가 멈춘 재생을 찾았지만 대출 문서 쓰기가 매분 403으로 실패했습니다(29회, `CosmosHttpResponseError`). job-wake의 `loans` 권한은 읽기(`infra/worker-data-grants.json`)이고 `flow.updated` 발행 권한도 없습니다. 단위 테스트는 권한을 보지 않아 잡지 못했습니다.
- **수정(최소 권한 유지):** job-wake는 판정만 하고 `monitoring-replay` 큐에 `recover` 명령(MessageId `recover:<대출>:<재생>:<주차>:<회차>`)을 보냅니다. 쓰기·재발행은 이미 권한이 있는 monitoring 워커가 합니다. job-wake에는 `monitoring-replay` Sender만 더했습니다(`infra/resources.bicep` `workerBusGrants`).
- **확인:** 배포 직후 14:20 UTC 한 회차는 역할 전파 전이라 `ServiceBusAuthorizationError`였고, 14:21:24 UTC 회차가 `'replay': 1`로 명령을 보냈습니다. monitoring 워커가 14:21:25 UTC에 "멈춘 재생 주차를 다시 발행 … 주차 1 (1회)"를 남기고 1주차를 처리했습니다(추심 건 생성, Collections 에이전트 제안). 그 주차는 심사역 승인으로 가서 재생이 설계대로 승인 대기로 멈췄고, 이후 job-wake는 다시 `'replay': 0`입니다. 26주 완주는 심사역 승인이 필요해 이번에 확인하지 않았습니다.

## 2026-12-28 R21 혼합 부하와 7일 고정비 재측정

E 묶음 Task 6입니다. Service Bus·ACA 런타임에서 신청 48건과 사후 재생 10건을 같이 흘려 R21(`wk-agent-assess` `maxReplicas` 4) 상한에 실제로 닿는지 보고, 전환 뒤 완전한 7일 창으로 고정비를 다시 쟀습니다([보고서](../../ops/reports/load-20261228143553/report.md)).

- **실행:** `python -m ops load --count 48 --interval 2 --replays 10 --budget 30` → `load-20261228143553`(job `job-ops-6fhc8cz`, 14:36 UTC 시작). 제출 48 · 도달 48 · 미도달 0, 재생 요청 10 · 발송 10. 예산 가드 예상 $11.69(한도 $30).
- **R21 상한 도달:** 14:30\~15:10 UTC `wk-agent-assess` 복제본 메트릭 최대 **4**(1분 간격 40점)입니다. 12-19 재측정(최대 3)과 달리 이번에는 상한에 닿았습니다.
- **SLO:** 접수 → 심사역 대기열 p95 **12.1분**(p50 6.7, 최대 13.8, n=48) — 목표 10분 **미달**. 10분 안 도달 40/48(83.3%). 에이전트 단계 **98.0%**(96/98, 신용 평가 `review_not_passed` 2) — 목표 99% **미달**. 같은 시간대 Foundry 429는 `wk-agent-assess` 45건, `wk-monitoring` 31건(모두 `/openai/v1/responses`, 워커 `AppDependencies` 기준)입니다. APIM 기준(경보 1시간 창, SRE Agent 집계)으로는 `gw-analyst` 174건·`gw-early-warning` 139건이 모두 `OpenAITokenLimitExceeded`였습니다([SRE 조사](../../ops/reports/sre-investigation-20261228/README.md)). 두 제품은 TPM 한도가 따로라 재생이 분석가 한도를 나눠 쓰지는 않습니다. 분석가 쪽은 4복제본·동시 8에서 `gw-analyst` 250K TPM에 닿은 것이고, 대기와 검토 라운드(문제 라운드 38, 12-19는 17)가 늘어 p95가 길어졌다고 봅니다(검토 라운드 증가의 원인은 확인하지 않음).
- **재생 쪽:** 신청 대기 종료 시점 상태는 completed 3(26주), paused 3(13주 2건·26주 1건, 심사역 승인 대기), failed 4입니다. failed 4건은 모두 12-01\~12-03 대출로, monitoring 워커가 "심사 동의로 토큰을 재발급할 수 없어 재생하지 않음"을 남겼습니다(`consent_reissue_unavailable`, 새 동의 필요 — 설계대로). `wk-monitoring`의 `repayment.updated` 처리 실패 3건(14:50\~14:52 UTC, `RuntimeError`)은 abandon 뒤 재배달로 처리됐고, 회차 뒤 Service Bus 큐·구독에 남은 메시지는 Task 5 실험의 `flow.updated/early-warning` DLQ 1건뿐입니다.
- **비용:** 건당 AI **$0.3342**(재생 호출 제외, 캐시 할인 미반영). 월 고정비 **$1,138.94**(Cost Management 2026-12-20\~12-26 일평균 × 30, Foundry Models·사용량 비례 미터 제외), **Application Gateway 제외 시 월 $1,072.48**(창 안 과금 6일, 과금일 평균 하루 $2.58). 가장 큰 항목은 Service Bus Premium(7일 $155.82)입니다. 부대비용 비율 283%(신청당 $0.9448)는 창 안 모델 사용료가 $4.04로 작았고 Content Safety $4.75·Defender for AI 토큰 $6.53이 유휴 사전 번역·모니터링 호출로 쌓인 결과입니다. 계산은 맞지만 부하가 적은 창이라 비율이 커졌으므로 부하 많은 창에 그대로 옮기지 않습니다.
- **정리:** App Gateway `agw-amalend`를 다시 정지했습니다(`operationalState` Stopped).

## 2026-12-28 SRE Agent 재시작과 경보 자동 조사

E 묶음 Task 7입니다([조사 기록](../../ops/reports/sre-investigation-20261228/README.md)).

- **재시작:** `sre-amalend`는 월 AAU 한도 초과(771.49/500)로 정지돼 있었고 `ops sre up`이 "Agent is stopped"로 실패했습니다. ARM PATCH로 `monthlyAgentUnitLimit`을 1000으로 올리고 `POST …/start`로 시작한 뒤, `infra/sre-agent/main.bicep`를 `monthlyAgentUnitLimit=1000`으로 직접 배포하고 `apply_automations`를 다시 적용했습니다(`ops sre up`은 기본값 500으로 되돌리므로 이번 달에는 쓰지 않음). `python -m ops sre check` 전부 통과.
- **조사:** Task 5·6에서 실제로 울린 Sev2 경보 4건(`alert-sb-deadletter` 13:41, `alert-worker-data-403` 13:59, `alert-gateway-throttle` 14:51, `alert-agent-step-failure` 14:53 UTC)을 인시던트 필터가 14:54 UTC에 받아 `alert-investigator`가 읽기 전용으로 조사했습니다. 429는 APIM 제품 TPM 한도(`OpenAITokenLimitExceeded`, 백엔드 429 0), DLQ는 TTL 만료 의심, 단계 실패는 같은 부하 실행으로 짚어 실제 원인과 맞았습니다. 403 경보 스레드는 결론 없이 멈췄고, 같은 시각 `daily-health-check`가 Cosmos `Update` 403 29건을 찾아 워커 쓰기 권한 조사를 권고했습니다.
- **비용:** 월 AAU 771.49 → 1001.55(한도 1000)로 약 1시간 반에 약 230 AAU(약 $23)를 썼습니다. 원자료는 이메일·구독 ID·대출 ID를 가려 `threads.json`에 두었습니다.

## 2026-12-28 추심 메시지 유실 복구 배포와 DLQ 정리

E 묶음에서 범위 밖으로 둔 운영 항목을 마감했습니다.

- **공백:** 주차는 처리됐는데 그 주차 추심 건의 `repayment.updated`가 유실되면 추심 건이 `open`으로 남고 재생은 `replaying`에 멈춥니다. 자동 복구는 이 상태를 "추심 대기"로 보고 아무것도 하지 않아, job-wake가 약 10분마다 복구 명령을 보내고 워커가 무시한 채 24시간 뒤 대상에서 빠졌습니다. 26주차에서 멈추면 job-wake 조회(`processed_week < 26`)에 아예 잡히지 않았습니다.
- **수정:** 복구 명령이 이 상태를 만나면 열린 추심 건의 `repayment.updated`를 원래 MessageId(`repayment.updated:<추심 건>`)로 다시 발행합니다. 기준 시간 15분이 중복 감지 창 10분보다 길어 버려지지 않고, 원래 메시지가 늦게 와도 추심 제안은 한 번만 만들어집니다(`collections` 기록 확인). 같은 주차 3회 상한(`replay_week_lost`)을 함께 씁니다. job-wake 조회는 `processed_week <= 26`으로 넓혔고, 26주 뒤 주차는 발행하지 않습니다(코드 리뷰에서 찾은 마지막 주차 공백). 권한 변경은 없습니다(`wk-monitoring`이 평소에도 발행).
- **배포:** 첫 수정은 `runtime:20261228171030`(smoke `job-smoke-fvgj1cb` 성공)으로, 26주차 보완은 `runtime:20261228174047`(`ops deploy runtime`, ACR 빌드 1분 17초)로 배포했고 smoke `job-smoke-30vtvu2`가 성공했습니다. 17:53\~17:57 UTC job-wake 회차는 모두 `'replay': 0`으로, 조회를 26주까지 넓혀도 되살아난 대출은 없습니다. smoke가 켠 App Gateway는 다시 정지했습니다. 추심 메시지 유실을 라이브에서 일부러 만드는 실험은 하지 않았습니다(단위 테스트 `test_recover_republishes_lost_collections_message`·`test_recover_lost_collections_message_counts_toward_limit`).
- **DLQ 정리:** 12-28 유실 실험 3차의 `flow.updated/early-warning` DLQ 1건을 지웠습니다. 남겨 두면 `ops pause`가 DLQ를 이유로 거부되고, 그 구독에 활동이 생길 때마다 `alert-sb-deadletter`가 다시 울려 SRE Agent 조사 비용이 듭니다. Service Bus가 사설망 전용이라 `wk-monitoring`과 같은 ID(`id-wk-monitoring-amalend`)·이미지로 임시 수동 Job을 만들어 먼저 읽기만 했고(MessageId `flow.updated:<대출>:rp-826f5d694d:1`, 들어온 시각 13:36:21 UTC, 사유 `TTLExpiredException`, 전달 0회, 본문 1주차 `usd-v1`), 사용자 확인 뒤 MessageId가 맞는 메시지만 완료 처리했습니다(17:06 UTC). 구독 DLQ 0을 확인하고 임시 Job을 지웠습니다. 이 주차는 14:21 UTC 자동 복구로 이미 처리됐습니다.
- **그대로 둔 것:** 재생 `failed` 4건(12-01\~12-03 대출, `consent_reissue_unavailable`)은 설계대로입니다. 심사 동의를 Mock이 모르는 옛 대출이라 새로 신청해야 하고, 콘솔은 다시 신청하라는 문구를 보이며 job-ops 혼합 부하도 고르지 않습니다. 26주 완주는 `load-20261228143553`의 재생 3건(`completed`, 26주)으로 확인됐습니다.

## 2026-12-29 에이전트 송신 방화벽 audit 전환(PR #202·#203·#204, `6451b939`)

[ADR-016](../adr/ADR-016-agent-egress-firewall.md)의 송신 방화벽을 라이브에 올렸습니다. **데모 환경은 `audit`로 유지합니다.** 목록 밖 송신은 막지 않고 `rcg-catchall` 행과 Sev3 경보로만 남깁니다. `enforced` 전환은 운영 전에 별도 요청을 받아 [배포 런북](deploy.md#enforced-전환운영-전-별도-요청) 절차로 진행합니다.

- **단계 올리기(PR #202, `a0449217`):** `EGRESS_MODE standby`로 방화벽 `azfw-amalend`(Basic, `192.168.8.4`)를 먼저 만들고, `ops deploy all`로 statsbeat를 끈 이미지(`20261229044620`)를 배포한 뒤, `EGRESS_MODE audit`로 `rt-egress`를 `snet-apps-int`·`snet-agents`에 붙였습니다. `ops smoke`는 "방화벽 확인: azfw-amalend 192.168.8.4 (audit)"로 성공했습니다.
- **첫 탐침 실패와 수정(PR #203, `17515db4`):** 첫 `ops egress probe`는 세 가지 이유로 실패했습니다. ① 레플리카가 보는 자기 IP(`169.254.x`)와 방화벽이 기록하는 노드 IP(`192.168.4.x`)가 달랐습니다. ② Job 이미지 CA 번들이 `example.com` 체인을 믿지 않아 `SSLCertVerificationError`가 났습니다. ③ review KQL 열 이름 `first`/`last`가 예약어였습니다. 그래서 방화벽 행은 `snet-apps-int` 대역(`192.168.4.0/24`)으로 대조하고, 인증서 검증 실패는 서버가 응답한 것이라 도달로 세며, 열 이름을 `first_seen`/`last_seen`으로 바꿨습니다. `window open --acr` → `ops deploy eval`(`eval:20261229054055`) → `window close` 뒤 탐침 `egress-probe-20261229T054812Z`가 통과했습니다.
- **목록 밖 흐름 검토와 보강(PR #204, `6451b939`):** `ops egress review --hours 1`(`ops/reports/egress-review-20261229T055807Z/review.json`, 260행)에서 정당한 플랫폼 호출이 catch-all에 남았습니다. Container Apps 인프라 노드의 모니터링·확장 API(`koreacentral-shared.prod.warm.ingest.monitor.core.windows.net` 92건 등 5개 이름), `snet-agents`의 App Insights, SDK 설정 조회(`settings.sdk.monitor.azure.com`)입니다. 앞의 것은 `aca-monitoring` 규칙으로 열었고 와일드카드 없이 관찰한 이름만 넣었습니다. 뒤의 두 가지는 `app-insights` 규칙을 넓혀 받았습니다. ACA 예약 대역(`100.100.0.211`·`100.100.193.56`:4430, 노드가 약 4분마다 7회씩 시도)은 인터넷으로 나갈 수 없는 주소라 `100.64.0.0/10` → `None` 경로로 방화벽 전에 버렸습니다. `azd provision --no-prompt`(약 11분, `audit` 유지) 뒤 06:21Z부터 다섯 이름이 `rcg-allow`로 매칭됐고, 100.100.x 행은 06:02Z 뒤로 0건입니다.
- **최종 확인:** smoke `job-smoke-f9fii22` 성공, 탐침 `ops/reports/egress-probe-20261229T063439Z/probe.json` 통과(허용 1개 `rcg-allow` Allow, 차단 대상 3개 도달 + `rcg-catchall` Allow), `ops load --count 1`(`load-20261229063440`) 도달 1/1입니다. 그 사이 `ops rules status`는 정상이었고, 콘솔은 자체 서명 인증서 그대로 로그인 화면으로 303을 돌려줬습니다.
- **방화벽과 무관한 실패:** 같은 날 `ops sandbox probe`(`sandbox-probe-20261229055528`)는 격리 항목이 모두 차단됐지만 `non_http_tcp_probes_proven`에서 `passed: false`였습니다. 대조군인 운영자 PC 망이 `1.1.1.1:53` TCP를 막았기 때문입니다(`Test-NetConnection`으로 확인, 853은 통과). Sandbox는 VNet 밖이라 송신 방화벽과 관계없습니다.
- **남은 일:** `enforced` 전환, 24시간 `alert-egress-denied` 관찰, 차단 탐침(못 닿음 + Deny)은 운영 전 별도 요청 때 합니다. 기준 시각은 audit 보강이 반영된 2026-12-29T06:21Z입니다.

## 2026-12-29 송신 경보 대응: ACA 플랫폼 호스트 허용(PR #206)

`alert-egress-denied`(Sev3)가 10:49Z와 12:34Z에 두 번 울렸습니다. 둘 다 audit 모드의 catch-all Allow 기록이라 막힌 호출은 없었고, 서비스에도 영향이 없었습니다. 원인은 Container Apps 인프라 노드(`snet-apps-int`의 `192.168.4.117`·`.203`·`.246`)가 문서에 없는 플랫폼 호스트를 몇 시간 간격으로 몰아서 부른 것입니다. 1시간짜리 `ops egress review`로는 놓치는 패턴입니다.

- **관찰한 호스트:** 10:42Z `maupdateaccount3.blob.core.windows.net`(노드 `.246`, 10:49Z 경보). 12:22\~12:43Z `shavamanifestazurecdnprod1.azureedge.net`(노드마다 7회), `gsm2451554233xt.blob.core.windows.net`, `gsm352849613xt.blob.core.windows.net`(12:34Z 경보, 측정값 15). Microsoft Q&A에 같은 현상이 보고돼 있습니다(gsm…xt 계정 여러 개, shavamanifest 호스트).
- **수정:** `aca-monitoring` 규칙에 위 4개 이름을 그대로 추가했습니다. 방화벽 애플리케이션 규칙은 맨 앞 와일드카드(`*.`)만 받아서 `gsm*xt` 같은 패턴을 쓸 수 없습니다. 그렇다고 `*.blob.core.windows.net`을 열면 아무 저장소 계정으로나 나갈 수 있게 되므로, 관찰한 이름만 넣었습니다. [ADR-016](../adr/ADR-016-agent-egress-firewall.md)에는 공용 Blob 예외(플랫폼 계정 3개, 이름 그대로만 허용)와 "허용 목록을 고친 뒤 `ops egress review --hours 24`" 재검토 조건을 적었습니다. `tests/infra/test_egress_firewall.py`는 허용 목록의 `.blob.core.windows.net` 이름이 이 3개뿐인지 검사합니다. 실패하는 것을 먼저 확인한 뒤 고쳤고, egress 15개와 `tests/docs`를 포함한 406개가 통과했습니다.
- **배포:** `azd provision --no-prompt`(`EGRESS_MODE=audit` 유지)를 두 번 했습니다. 1차(`maupdateaccount3`만 추가)는 로컬 DNS 장애로 한 번 실패했고, 재시도해 11분 58초에 끝났습니다. 2차(나머지 3개)는 12분 50초 걸렸습니다. 라이브 `rcg-allow`의 `aca-monitoring`에 9개 이름이 모두 들어간 것, `rcg-catchall`이 Allow로 남은 것, 앱 8개가 모두 Running인 것, 콘솔 `/healthz` 200을 확인했습니다.
- **경보:** 10:49Z 경보는 12:05Z에, 12:34Z 경보는 13:35Z에 Resolved됐습니다. 12:40Z 뒤 catch-all 기록은 12:43Z의 `gsm2451554233xt` 1건뿐이고, 이 이름은 이번에 허용했습니다.
- **남은 일:** gsm…xt 계정이 더 있을 수 있습니다. 약 24시간 뒤 `ops egress review --hours 24`를 돌리고, 새로 보인 이름은 후속 PR에서 같은 방식으로 추가합니다.

## 2026-12-29 SRE Agent 재시작(상한 1500 AAU)·멈춘 사후 재생 4건 처리

운영 점검에서 승인 대기 항목 두 가지를 찾아, 사용자 승인을 받고 처리했습니다.

- **SRE Agent:** `sre-amalend`가 `runningState: Stopped`, `stopReason: AgentUnitExceededLimit`였습니다. 12-28에 상한을 1000으로 올려 시작했지만 조사 5건 뒤 1001.55 AAU로 바로 다시 멈췄습니다. 그 뒤로 Sev0\~2 경보 자동 조사와 12-29 일일 점검이 돌지 않았습니다. 같은 날의 `alert-egress-denied`는 Sev3이라 원래 SRE Agent로 가지 않습니다. ARM PATCH로 `monthlyAgentUnitLimit`를 1500으로 올리고 `POST …/start`로 다시 시작했습니다(14:20Z 무렵). 시작 직후의 `ops sre check`는 커넥터 목록 조회가 500(Internal Server Error)으로 실패했지만, 1\~2분 뒤 다시 돌리니 에이전트·커넥터 2개·역할·`alert-investigator`·`amalend-ops-alerts`·`daily-health-check`가 모두 통과했습니다. Bicep 기본값 500은 그대로 두었습니다([운영](operate.md#azure-sre-agent선택)).
- **멈춘 사후 재생:** 12-28 부하·재생 실험에서 남은 대출 4건이 추심 제안의 심사역 승인을 기다리며 `paused` 상태였습니다(`app-20261206-125d06`·`app-20261224-88b4cc` 13주, `app-20261224-ee7f20` 26주, `app-20261225-503d8a` 5주). 콘솔에서 심사역으로 제안·재조정을 승인하고 `/replay/resume`을 보내는 일을 반복해 4건 모두 26/26 `completed`로 끝냈습니다(약 9분). 에이전트가 단독으로 발송한 건은 0건입니다. 다만 4건을 동시에 재개해 14:36Z에 `alert-gateway-throttle`(Sev2)이 울렸습니다([아래](#2026-12-29-게이트웨이-429-경보-분석-추심-제안-기록-경합-수정gw-collections-20k)).
- **그대로 둔 것:** 재생 `failed` 5건(11-24·12-01\~12-03 대출, `consent_reissue_unavailable`)은 설계대로입니다. 신청 단계의 Awaiting officer 53건(SLA 초과 3건)은 대부분 smoke·부하 실험에서 생긴 건이라 처리하지 않았습니다.

## 2026-12-29 게이트웨이 429 경보 분석, 추심 제안 기록 경합 수정(gw-collections 20K)

`alert-gateway-throttle`(Sev2, APIM 429 비율 > 5%)이 14:36Z에 울리고 16:07Z에 Resolved됐습니다. 서비스 영향은 없었습니다.

- **직접 원인:** 바로 위 절에서 멈춘 사후 재생 4건을 14:23\~14:33Z에 **동시에** 재개했습니다. 그 사이 APIM 호출 210회 중 65회가 429였고, 모두 제품 TPM 한도(`llm-token-limit`, `OpenAITokenLimitExceeded`)였으며 백엔드 429는 0이었습니다. `gw-early-warning`은 1분 피크 186K로 한도 150K를 넘어 99회 중 37회, `gw-collections`는 1분 피크 10.5K로 한도 10K를 넘어 78회 중 28회가 429였습니다.
- **영향:** 에이전트 단계 최종 실패는 0건이고 4건 모두 26/26 `completed`입니다. 조기경보 조사는 429를 최대 5번 다시 보내고, 추심 에이전트는 실패해도 폴백 제안을 만들어 429가 모두 흡수됐습니다.
- **잠재 결함(추심 제안 기록 경합):** 같은 창에서 `wk-monitoring`이 `repayment.updated` 6건을 `RuntimeError`로 abandon했습니다. App Insights 의존성 기록으로 4건이 `alerts/rc-…` 문서의 Cosmos PUT 412임을 확인했습니다(나머지 2건은 14:29:33 레플리카 SIGTERM과 겹쳐 기록 없음). 경로는 이렇습니다. 주차 처리기의 `_publish_case`가 `repayment.updated`를 보낸 직후, 구독자 `run_collections`가 약 0.3초 뒤 추심 건을 읽습니다. 발행자가 그다음 `event_published=True`를 써서 etag가 바뀌고, 구독자는 에이전트를 약 20초 돌린 뒤 저장하다 412(`추심 제안 기록 충돌`)로 실패합니다. 메시지가 다시 배달되면 추심 에이전트를 한 번 더 부르므로 토큰이 두 배로 들어 `gw-collections` 429를 키웠습니다. 동시 재개와 무관한 만성 문제로, 최근 7일 `rc-` 문서 PUT 66회 중 15회(12-29 하루 39회 중 8회)가 412였습니다.
- **수정:** `run_collections`가 읽은 시점의 추심 건을 보관하고, 저장이 실패하면 다시 읽어 발행 표시(`event_published`·`event_error`)와 Cosmos 시스템 필드만 달라졌는지 봅니다. 그렇다면 그 표시와 새 etag를 합쳐 다시 저장하고(최대 3번), 다른 필드가 바뀌었으면 지금처럼 충돌로 실패합니다(`src/orchestrator/journey/monitoring_collections.py` `_save_proposal`). 실패하는 테스트로 라이브 오류 문구를 그대로 재현한 뒤 고쳤습니다(`test_collections_proposal_survives_publisher_recording_its_send`, `test_collections_proposal_still_conflicts_when_the_case_itself_changed`).
- **한도:** `gw-collections`를 10K → 20K로 올렸습니다. 10K는 미측정 여유값이었고, 30일 1분 피크가 10.6K(p95 9.7K)로 이미 한도에 닿아 있었습니다. `gpt-5.6-luna` 운영 합계는 235K → 245K로 배포 용량 300K 안입니다. `gw-early-warning` 150K는 동시 재개 때만 넘었으므로 그대로 두고, 운영 절차로 막습니다.
- **운영 절차:** 멈춘 사후 재생은 한 건씩 재개합니다([운영 런북](operate.md#판정-기준)).
- **배포(PR #208, `1a4c4927`):** `ops window open --acr` → `ops deploy runtime --provision`(`EGRESS_MODE=audit` 유지, 프로비저닝 9분 5초, 전체 13분 10초, `runtime:20261229211908`) → `ops window close`. 라이브 APIM 제품 정책 `gw-collections`의 `tokens-per-minute`가 20000(`gw-early-warning` 150000 그대로), 워커 5개가 새 이미지로 Running인 것을 확인했습니다. smoke `job-smoke-gxgisx1` 성공(방화벽 audit 확인 포함), 콘솔 `/healthz` 200을 본 뒤 smoke가 켠 App Gateway는 다시 정지했습니다. 경합 수정의 라이브 효과는 다음 사후 재생 때 `wk-monitoring` AppDependencies의 `rc-` 문서 PUT 412와 abandon 수로 확인합니다.

## 2027-01-02 송신 경보 대응: Agent Service 서브넷 MCR 허용, 노드 교체 호출 정리(PR #210)

`alert-egress-denied`(Sev3)가 12-31 08:34Z에 한 번, 01-01 13:34Z부터 01-02 07:19Z까지 네 번 울렸습니다. 모두 audit 모드의 catch-all Allow 기록이라 막힌 호출은 없었고 서비스 영향도 없었습니다. `ops egress review --hours 100`(`ops/reports/egress-review-20270102T112929Z/review.json`, 139행)으로 두 가지 사건을 나눴습니다.

- **A. Agent Service 서브넷의 MCR 호출(4회):** `snet-agents`(`192.168.0.0/24`, Foundry Agent Service 위임)가 약 6시간마다 매번 다른 노드 IP(`.142`·`.219`·`.209`·`.22`)로 `mcr.microsoft.com`을 한 번씩 불렀습니다. 같은 기간 이 서브넷의 나머지 호출(App Insights·Entra)은 모두 허용 목록에 맞았습니다. `aca-platform` 규칙은 `snet-apps-int`만 출발지로 잡고 있었는데, [ACA 방화벽 문서](https://learn.microsoft.com/azure/container-apps/use-azure-firewall)는 이 FQDN을 모든 시나리오 필수로 두고 Agent Service는 ACA 기반입니다. `enforced`였다면 Agent Service 인프라의 이미지 pull이 막혔을 호출입니다.
- **B. 플랫폼 노드 교체(12-31 1회):** 08:25\~10:15Z에 `snet-apps-int` 노드가 바뀌었습니다(`.203`·`.117` → `.160`·`.74`·`.38`). 이 시간대에 우리 쪽 ARM 쓰기는 없었습니다. 모든 노드가 `global.endpoint.security.microsoft.com`(Defender for Endpoint, 78회)을 불렀고, 새 노드는 무작위 이름의 플랫폼 저장소(`umsa*.blob.core.windows.net` 6개, `md-hdd-*.z*.blob.storage.azure.net` 3개)를 불렀습니다.
- **수정:** `aca-platform`의 출발지를 두 서브넷으로 넓히고, `aca-monitoring`에 고정 이름 `global.endpoint.security.microsoft.com`만 추가했습니다. 무작위 저장소는 이름이 매번 달라 허용하지 않습니다(`*.blob.core.windows.net`은 금지 규칙). 그래서 `audit`에서는 노드 교체 때마다 Sev3 경보가 1회 나는 것을 예상된 소음으로 보고, `enforced` 전환 전 확인 항목으로 [ADR-016](../adr/ADR-016-agent-egress-firewall.md) 남은 위험, [배포 런북](deploy.md#enforced-전환운영-전-별도-요청) 사전 확인, [운영 전환 체크리스트](../limitations.md#운영-전환-체크리스트)에 적었습니다. `tests/infra/test_egress_firewall.py`에서 실패를 먼저 확인한 뒤 고쳤고, egress 15개·`tests/docs` 391개가 통과했습니다.
- **배포:** `azd provision --no-prompt`(`EGRESS_MODE=audit` 유지, 11분 51초). 라이브 `rcg-allow`에서 `aca-platform` 출발지가 `192.168.4.0/24`·`192.168.0.0/24`이고 `aca-monitoring`이 10개 이름인 것, `rcg-catchall`이 Allow로 남은 것, 앱 8개가 Running인 것을 확인했습니다. smoke `job-smoke-jqckvp7` 성공(방화벽 audit 확인 포함) 뒤, smoke가 켠 App Gateway는 다시 정지했습니다. 12:15\~13:21Z 사이 catch-all 행은 0건이고, 01-02 07:19Z 뒤로 새 경보는 없습니다.
- **남은 일:** 반영한 뒤 `snet-agents`에서는 12:11Z 뒤로 호출이 없어, 이 서브넷의 MCR 호출이 `rcg-allow`/`aca-platform`에 맞는지는 아직 보지 못했습니다. 약 24시간 뒤 `ops egress review --hours 24`로 확인합니다.
### 후속: 노드 교체 저장소 이름 허용(PR #213)

- **결정:** 12-31 노드 교체 때 관찰한 플랫폼 저장소 9개(`umsa*.blob.core.windows.net` 6개, `md-hdd-*.z*.blob.storage.azure.net` 3개)를 와일드카드 없이 정확한 이름으로 `aca-monitoring`에 더했습니다. 30일 방화벽 기록에서 이 이름들은 12-31 08:25\~10:15Z에만 나왔습니다. 다만 기록이 12-29부터라 이름이 반복되는지는 아직 알 수 없어, 다음 노드 교체 때 확인합니다. `*.blob.core.windows.net`, `*.blob.storage.azure.net`은 다른 테넌트의 저장소 계정과 디스크 업로드까지 열기 때문에 계속 금지하고, 테스트로 두 집합을 고정했습니다.
- **배포:** `azd provision --no-prompt`(`audit` 유지, 11분 45초). 라이브 `aca-monitoring`은 19개 이름(`umsa` 6, `md-hdd` 3, 와일드카드 0)이고, `rcg-catchall`은 Allow, 방화벽은 `Succeeded`, 앱 8개는 Running입니다. 12:15\~14:32Z 사이 catch-all 행은 0건이고, `snet-agents`의 MCR 호출은 아직 없습니다.