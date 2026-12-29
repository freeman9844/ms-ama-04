// 구독 범위 진입점. 리소스 그룹을 만들고 resources.bicep을 호출합니다.
// azd는 이 파일의 출력을 .azure/<env>/.env 환경 변수로 저장합니다.
targetScope = 'subscription'

@minLength(3)
@maxLength(12)
@description('azd 환경 이름. 리소스 그룹 이름과 리소스 이름 접미사에 쓰입니다.')
param environmentName string

@description('배포 리전. Foundry Agents + Private VNet을 지원해야 합니다.')
param location string = 'koreacentral'

@description('배포 창의 운영자 공인 IPv4. 비어 있으면 모든 PaaS의 public access를 끕니다.')
param operatorIp string = ''

@description('true면 az acr build를 위해 ACR public access를 전체 허용합니다(빌드 창).')
param acrPublic bool = false

@description('운영자(배포자) Entra 객체 ID. 비어 있으면 운영자 데이터 평면 역할을 만들지 않습니다.')
param operatorPrincipalId string = ''

@description('false면 Service Bus를 배포하지 않습니다(pause 상태).')
param serviceBusEnabled bool = true

@description('pause 1단계(azd env SERVICEBUS_DRAINING=true): 생산자(콘솔·운영·smoke Job)만 버스를 끄고 워커·job-wake가 남은 메시지를 처리합니다. 네임스페이스는 남습니다.')
param serviceBusDraining bool = false

@description('pause 펜스(azd env SERVICEBUS_FENCED=true, 판정 R22): job-wake도 버스를 끕니다. 철회·동의 타이머는 신청 outbox(Cosmos)에만 남고 resume 뒤 첫 job-wake가 보냅니다. 워커는 버스를 유지합니다.')
param serviceBusFenced bool = false

@description('false면 Foundry 프로젝트 capability host 배포를 건너뜁니다(최초 배포 이후).')
param deployCapabilityHost bool = true

@allowed([ 'GlobalStandard', 'DataZoneStandard' ])
@description('OpenAI 채팅 모델(gpt-5.4 계열·gpt-6.1-sol·gpt-5.6-sol) 배포 SKU (ADR-002).')
param chatModelSku string = 'GlobalStandard'

@allowed([ 'GlobalStandard', 'DataZoneStandard' ])
@description('Microsoft-Decision-1.1 배포 SKU. APAC Global Standard 지원이 문서와 CLI에서 엇갈리므로 실패 시 DataZoneStandard로 전환합니다.')
param decisionModelSku string = 'GlobalStandard'

@secure()
@description('Mock API 동의 토큰 서명 비밀(32자 이상). ops가 azd 환경에 생성합니다. mockapiImage가 있으면 필수입니다.')
param mockConsentSecret string = ''

@secure()
@description('가명처리 HMAC 키(32자 이상). Key Vault 비밀 pseudonym-key로 저장합니다.')
param pseudonymKey string = ''

@description('정책 엔진 이미지. 비면 자리표시 이미지(ops deploy 전).')
param policyImage string = ''

@description('Mock API 이미지. 비면 자리표시 이미지(ops deploy 전).')
param mockapiImage string = ''

@description('심사역 콘솔 이미지. 비면 자리표시 이미지(ops deploy 전).')
param consoleImage string = ''

@description('평가 Job 이미지. 비면 자리표시 이미지(ops deploy eval 전).')
param evalImage string = ''

@description('Service Bus 워커·job-wake 런타임 이미지. 비면 자리표시 이미지(ops deploy runtime 전).')
param runtimeImage string = ''

@description('분석 코드 실행 Sandbox 디스크 리소스 ID(azd env SANDBOX_DISK_ID). python3가 있는 이미지여야 합니다. 비면 sandbox 기본 디스크를 씁니다.')
param sandboxDiskId string = ''

@description('직전 성공 provision의 Cosmos 역할 할당 해시(azd env COSMOS_GRANTS_HASH, 출력에서 자동 저장). 같으면 할당을 건너뜁니다. 비우면 다시 씁니다.')
param appliedCosmosGrantsHash string = ''

@description('심사역 콘솔 접속 허용 IPv4(App Gateway WAF 규칙, ops window open이 설정, close 후에도 유지). 비면 콘솔 진입을 막습니다.')
param consoleIp string = ''

@description('false면 WAF 운영자 IP 사용자 지정 규칙을 끕니다(azd env WAF_IP_FILTER=false, 테스트 기간 전용). 관리 규칙(DRS 2.2·Bot Manager·HTTP DDoS)은 그대로입니다.')
param consoleIpFilter bool = true

@description('데모 모드 로그인 비밀번호(azd env CONSOLE_DEMO_PASSWORD). 데모 모드(CONSOLE_AUTH_ENABLED=false)에서는 필수이며, 비면 배포가 실패합니다.')
@secure()
param consoleDemoPassword string = ''

@description('false면 콘솔 Easy Auth를 끄는 데모 모드(azd env CONSOLE_AUTH_ENABLED=false). WAF 운영자 IP 규칙은 그대로입니다.')
param consoleAuthEnabled bool = true

// 데모 모드를 비밀번호 없이 배포하면 로그인이 열리지 않으므로(콘솔 503) 배포 단계에서 막는다.
var consoleAuthChecked = (!consoleAuthEnabled && empty(consoleDemoPassword))
  ? fail('CONSOLE_AUTH_ENABLED=false requires CONSOLE_DEMO_PASSWORD (demo login without a password is not allowed).')
  : consoleAuthEnabled

@description('데모 모드의 고정 사용자 역할(azd env CONSOLE_DEMO_ROLE). Auditor면 가명 읽기 전용 데모입니다.')
@allowed([ 'CreditOfficer', 'CreditManager', 'Auditor' ])
param consoleDemoRole string = 'CreditOfficer'

@description('Enable new USD submissions on the console only; existing cases continue in either state.')
param usdOriginationEnabled bool = false

@description('운영 경보 수신 이메일. 비면 Action Group 없이 포털 경보만 남깁니다.')
param opsAlertEmail string = ''

@description('true면 운영 LLM 호출을 APIM AI 게이트웨이로 보냅니다. 롤백은 false로 다시 프로비저닝.')
param aiGatewayRouting bool = true
@description('콘솔 TLS 인증서의 Key Vault 비밀 ID(azd env APPGW_CERT_SECRET_ID, ops window open이 설정). 비면 App Gateway 공용 IP만 만듭니다.')
#disable-next-line secure-secrets-in-params // 비밀 값이 아니라 Key Vault 비밀의 URI입니다.
param appGwCertSecretId string = ''

@description('true면 정책·콘솔·평가가 규칙을 App Configuration + WORM Blob에서 읽습니다(azd env RULES_STORE_ENABLED). 저장소·job-rules는 늘 만듭니다.')
param rulesStoreEnabled bool = false

@description('규칙 Blob 컨테이너(rulesets)의 시간 기반 보존 일수(unlocked WORM, 기본 5년).')
param rulesRetentionDays int = 1825

@description('true면 rulesets 보존 정책이 이미 잠겨(Locked) 있다는 뜻으로, 템플릿이 정책을 더는 PUT하지 않습니다(azd env RULES_WORM_LOCKED). 잠긴 정책은 연장만 되므로 재프로비저닝 실패를 막습니다.')
param rulesWormLocked bool = false

@description('에이전트·앱 송신 통제(ADR-016, azd env EGRESS_MODE). off: 방화벽 없음, standby: 방화벽만(경로 없음), audit: 경로 연결·목록 밖 허용(기록), enforced: 경로 연결·목록 밖 거부.')
@allowed([ 'off', 'standby', 'audit', 'enforced' ])
param egressMode string = 'standby'

var tags = {
  'azd-env-name': environmentName
  project: 'ama-cashflow-lending'
  Control: 'Yes'
}

// capacity 단위는 1K TPM. 구독 쿼터(GlobalStandard): gpt-5.4 250, gpt-5.6-luna 1000, gpt-6.1-sol 250, gpt-5.6-sol 1000(둘 다 2026-11-28 확인), gpt-6-luna 250.
// gpt-5.6-luna 300: 운영 한도는 검토·분류 폴백·추심·동의 안내 95K + 조기경보 조사 150K = 245K(미사용 연결 제외).
// 2026-11-28 검토 에이전트(gw-reviewer)가 15K 한도에서 호출의 27%가 429였고 1분 피크가 25.4K라 50K로 올렸고,
// 같은 날 44건 부하에서 데이터 수집(gw-data-assembly 17K)이 호출의 48%가 429(1분 피크 36.5K)라 40K로 올리며 240 → 300으로 늘렸습니다.
// 종량제라 용량을 늘려도 고정비는 없습니다.
// gpt-5.6-sol 250 = 분석 에이전트(gw-analyst 250K). 평가 Job의 full 구성(EVAL_FULL_MODEL)도 같은 배포를 나눠 씁니다.
// 2026-11-28 44건 부하에서 150K 한도에 호출의 29%가 429(1분 피크 162K)라 150 → 250으로 늘렸습니다(쿼터가 1000으로 늘어 이전 최대치 150 제약이 없어졌습니다).
// gpt-5.4 200 = 평가 판정(EVAL_JUDGE_MODEL)·이전 분석 용량(쿼터 보유만).
// gpt-6.1-sol 50 = 보유만. 게이트웨이 연결(chat completions)에서 함수 도구 + 추론을 거부해(400) 분석가로 쓰지 않습니다.
// gpt-6-luna 250 = 심사역 채팅(gw-officer-chat 200K) + 콘솔 즉시 번역·워커 사전 번역(gw-translator 50K 공유, 2026-11-09 쿼터 100/250에서 전량으로 증설).
// 2026-12-17 분석 모델 후보(spec 2026-12-17-model-upgrade-resilience): gpt-6.2-sol·gpt-6.2-astra·gpt-6.3-astra·gpt-6.1-terra·MAI-Thinking-1을
// 평가 비교용으로 250K로 배포합니다(용량을 나중에 올리면 반영이 늦으므로 처음부터 250). 선정 뒤 탈락 후보는 정리합니다.
// MAI-Thinking-1(Preview)은 GlobalStandard만 지원해 DataZone 변형에서는 뺍니다. gateway: true로 분석 게이트웨이 연결 목록에 넣습니다.
// DataZoneStandard 쿼터는 100이라 100으로 낮추며, 이때는 APIM TPM보다 배포 한도(100K)가 먼저 걸립니다.
// ARM은 리소스 이름에 예약어 MICROSOFT를 허용하지 않으므로 Decision 모델은 배포 이름을 따로 둡니다.
// Decision-1(배포 decision-1)은 2027-02-04 종료 예정이라 2026-11-28 GA인 Decision-1.1로 바꿨습니다(ADR-005).
// 기존 decision-1 배포는 증분 배포라 지워지지 않으며 되돌리기용으로 남겨 둡니다.
// 용량을 기존 배포에서 올리면 실제 제한이 늦게 반영되므로(2026-11-28 확인) 새 배포를 처음부터 50으로 만들었습니다.
// 2026-12-03 7일 분석: 부하 중 decision 호출이 분당 최대 118회였고 백엔드(용량 50) 429가 111건(1분 최대 36건)이라
// 제자리에서 150으로 올립니다(쿼터 4,500, 종량제라 고정비 없음). 배포 뒤 응답 헤더 x-ratelimit-limit-requests로
// 실제 한도가 바뀌었는지 확인합니다(runbook/deploy-history.md).
// text-embedding-3-small 50 = 정책 해설 색인·검색. SKU는 chatModelSku를 따릅니다.
// embedding: true는 채팅 호출을 하는 smoke와 게이트웨이 연결 목록에서 뺍니다.
var modelDeployments = concat([
  { name: 'gpt-5.4', format: 'OpenAI', version: '2026-03-05', sku: chatModelSku, capacity: chatModelSku == 'GlobalStandard' ? 200 : 100 }
  { name: 'gpt-5.6-luna', format: 'OpenAI', version: '2026-07-09',   sku: chatModelSku, capacity: chatModelSku == 'GlobalStandard' ? 300 : 100 }
  { name: 'gpt-6.1-sol', format: 'OpenAI', version: '2026-09-29', sku: chatModelSku, capacity: 50 }
  { name: 'gpt-5.6-sol', format: 'OpenAI', version: '2026-07-09', sku: chatModelSku, capacity: chatModelSku == 'GlobalStandard' ? 250 : 100 }
  { name: 'gpt-6-luna', format: 'OpenAI', version: '2026-09-22', sku: chatModelSku, capacity: chatModelSku == 'GlobalStandard' ? 250 : 100 }
  { name: 'gpt-6.2-sol', format: 'OpenAI', version: '2026-11-17', sku: chatModelSku, capacity: chatModelSku == 'GlobalStandard' ? 250 : 100 }
  { name: 'gpt-6.2-astra', format: 'OpenAI', version: '2026-11-17', sku: chatModelSku, capacity: chatModelSku == 'GlobalStandard' ? 250 : 100 }
  { name: 'gpt-6.3-astra', format: 'OpenAI', version: '2026-12-11', sku: chatModelSku, capacity: chatModelSku == 'GlobalStandard' ? 250 : 100 }
  { name: 'gpt-6.1-terra', format: 'OpenAI', version: '2026-10-26', sku: chatModelSku, capacity: chatModelSku == 'GlobalStandard' ? 250 : 100 }
  { name: 'Microsoft-Decision-1.1', deploymentName: 'decision-1-1', format: 'Microsoft', version: '1', sku: decisionModelSku, capacity: 150 }
  { name: 'text-embedding-3-small', format: 'OpenAI', version: '1', sku: chatModelSku, capacity: 50, embedding: true }
], chatModelSku == 'GlobalStandard' ? [
  { name: 'MAI-Thinking-1', format: 'Microsoft', version: '2026-06-01', sku: 'GlobalStandard', capacity: 250, gateway: true }
] : [])

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: 'rg-${environmentName}'
  location: location
  tags: tags
}

module resources 'resources.bicep' = {
  name: 'resources-${environmentName}'
  scope: rg
  params: {
    environmentName: environmentName
    location: location
    tags: tags
    operatorIp: operatorIp
    acrPublic: acrPublic
    operatorPrincipalId: operatorPrincipalId
    serviceBusEnabled: serviceBusEnabled
    serviceBusDraining: serviceBusDraining
    serviceBusFenced: serviceBusFenced
    deployCapabilityHost: deployCapabilityHost
    modelDeployments: modelDeployments
    mockConsentSecret: mockConsentSecret
    pseudonymKey: pseudonymKey
    policyImage: policyImage
    mockapiImage: mockapiImage
    consoleImage: consoleImage
    evalImage: evalImage
    runtimeImage: runtimeImage
    sandboxDiskId: sandboxDiskId
    appliedCosmosGrantsHash: appliedCosmosGrantsHash
    consoleIp: consoleIp
    consoleIpFilter: consoleIpFilter
    consoleDemoPassword: consoleDemoPassword
    consoleAuthEnabled: consoleAuthChecked
    consoleDemoRole: consoleDemoRole
    usdOriginationEnabled: usdOriginationEnabled
    opsAlertEmail: opsAlertEmail
    aiGatewayRouting: aiGatewayRouting
    appGwCertSecretId: appGwCertSecretId
    rulesStoreEnabled: rulesStoreEnabled
    rulesRetentionDays: rulesRetentionDays
    rulesWormLocked: rulesWormLocked
    egressMode: egressMode
  }
}

output AZURE_RESOURCE_GROUP string = rg.name
output AZURE_LOCATION string = location
output VNET_NAME string = resources.outputs.VNET_NAME
output KEYVAULT_NAME string = resources.outputs.KEYVAULT_NAME
output KEYVAULT_URI string = resources.outputs.KEYVAULT_URI
output LOG_ANALYTICS_CUSTOMER_ID string = resources.outputs.LOG_ANALYTICS_CUSTOMER_ID
output APPLICATIONINSIGHTS_CONNECTION_STRING string = resources.outputs.APPLICATIONINSIGHTS_CONNECTION_STRING
output APPS_IDENTITY_ID string = resources.outputs.APPS_IDENTITY_ID
output APPS_IDENTITY_CLIENT_ID string = resources.outputs.APPS_IDENTITY_CLIENT_ID
output DATA_STORAGE_NAME string = resources.outputs.DATA_STORAGE_NAME
output AUTHORITY_STORAGE_NAME string = resources.outputs.AUTHORITY_STORAGE_NAME
output COSMOS_ENDPOINT string = resources.outputs.COSMOS_ENDPOINT
output COSMOS_DATABASE string = resources.outputs.COSMOS_DATABASE
output COSMOS_GRANTS_HASH string = resources.outputs.COSMOS_GRANTS_HASH
output SEARCH_NAME string = resources.outputs.SEARCH_NAME

output AI_ACCOUNT_NAME string = resources.outputs.AI_ACCOUNT_NAME
output AI_PROJECT_NAME string = resources.outputs.AI_PROJECT_NAME
output AI_PROJECT_ENDPOINT string = resources.outputs.AI_PROJECT_ENDPOINT
output AI_OPENAI_ENDPOINT string = resources.outputs.AI_OPENAI_ENDPOINT
output FOUNDRY_PROJECT_CAPHOST string = resources.outputs.FOUNDRY_PROJECT_CAPHOST

output SERVICEBUS_NAME string = resources.outputs.SERVICEBUS_NAME
output SERVICEBUS_FQDN string = resources.outputs.SERVICEBUS_FQDN

output AZURE_CONTAINER_REGISTRY_ENDPOINT string = resources.outputs.AZURE_CONTAINER_REGISTRY_ENDPOINT
output ACR_NAME string = resources.outputs.ACR_NAME
output CONTAINER_APPS_INT_ENVIRONMENT_ID string = resources.outputs.CONTAINER_APPS_INT_ENVIRONMENT_ID
output CONTAINER_APPS_INT_ENVIRONMENT_NAME string = resources.outputs.CONTAINER_APPS_INT_ENVIRONMENT_NAME
output CONTAINER_APPS_INT_DOMAIN string = resources.outputs.CONTAINER_APPS_INT_DOMAIN

output POLICY_APP_NAME string = resources.outputs.POLICY_APP_NAME
output MOCKAPI_APP_NAME string = resources.outputs.MOCKAPI_APP_NAME
output POLICY_URL string = resources.outputs.POLICY_URL
output MOCKAPI_URL string = resources.outputs.MOCKAPI_URL

output SMOKE_JOB_NAME string = resources.outputs.SMOKE_JOB_NAME
output EVAL_JOB_NAME string = resources.outputs.EVAL_JOB_NAME
output OPS_JOB_NAME string = resources.outputs.OPS_JOB_NAME
output RULES_JOB_NAME string = resources.outputs.RULES_JOB_NAME
output RULES_STORE_NAME string = resources.outputs.RULES_STORE_NAME
output APPCONFIG_NAME string = resources.outputs.APPCONFIG_NAME
output APPCONFIG_ENDPOINT string = resources.outputs.APPCONFIG_ENDPOINT
output WK_JOURNEY_APP_NAME string = resources.outputs.WK_JOURNEY_APP_NAME
output WK_ASSEMBLE_APP_NAME string = resources.outputs.WK_ASSEMBLE_APP_NAME
output WK_ASSESS_APP_NAME string = resources.outputs.WK_ASSESS_APP_NAME
output WK_CONSENT_APP_NAME string = resources.outputs.WK_CONSENT_APP_NAME
output WK_MONITORING_APP_NAME string = resources.outputs.WK_MONITORING_APP_NAME
output WAKE_JOB_NAME string = resources.outputs.WAKE_JOB_NAME
output SANDBOX_GROUP_NAME string = resources.outputs.SANDBOX_GROUP_NAME
output APPLICATIONINSIGHTS_RESOURCE_ID string = resources.outputs.APPLICATIONINSIGHTS_RESOURCE_ID
output EVAL_REPORTS_CONTAINER string = resources.outputs.EVAL_REPORTS_CONTAINER

output CONSOLE_APP_NAME string = resources.outputs.CONSOLE_APP_NAME
output CONSOLE_URL string = resources.outputs.CONSOLE_URL
output CONSOLE_CLIENT_ID string = resources.outputs.CONSOLE_CLIENT_ID
output APPGW_NAME string = resources.outputs.APPGW_NAME
output APPGW_FQDN string = resources.outputs.APPGW_FQDN
output FIREWALL_NAME string = resources.outputs.FIREWALL_NAME
output EGRESS_MODE string = resources.outputs.EGRESS_MODE
