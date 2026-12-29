// 리소스 그룹 범위의 전체 인프라. main.bicep이 호출합니다.
// 섹션은 P2 계획의 태스크 순서대로 추가됩니다(Bicep 선언 순서는 배포 순서와 무관).

param environmentName string
param location string
param tags object
param operatorIp string
param acrPublic bool
param operatorPrincipalId string
param serviceBusEnabled bool
@description('pause 1단계(R16): true면 생산자(콘솔·운영·smoke Job)만 버스를 끄고, 워커·job-wake는 남은 메시지를 처리합니다.')
param serviceBusDraining bool = false
@description('pause 펜스(R22): true면 job-wake도 버스를 끕니다. 워커는 남은 메시지를 계속 처리합니다.')
param serviceBusFenced bool = false
param deployCapabilityHost bool
param modelDeployments array
@secure()
param mockConsentSecret string
@secure()
param pseudonymKey string
param policyImage string
param mockapiImage string
param consoleImage string
@description('평가 Job 이미지. 비면 자리표시 이미지(ops deploy eval 전).')
param evalImage string
@description('Service Bus 워커·job-wake 런타임 이미지. 비면 자리표시 이미지(ops deploy runtime 전).')
param runtimeImage string = ''
@description('분석 코드 실행 Sandbox 디스크(python3가 있는 이미지) 리소스 ID. 비면 sandbox 기본 디스크를 씁니다.')
param sandboxDiskId string = ''
@description('직전 성공 provision의 Cosmos 역할 할당 해시(azd env COSMOS_GRANTS_HASH). 같으면 할당을 건너뜁니다.')
param appliedCosmosGrantsHash string = ''
@description('콘솔에 접속할 운영자 공인 IPv4(App Gateway WAF 사용자 지정 규칙). 비면 TEST-NET 주소만 허용해 사실상 막습니다(fail-closed).')
param consoleIp string
@description('false면 WAF 운영자 IP 사용자 지정 규칙을 끕니다(테스트 기간 전용). 관리 규칙은 그대로입니다.')
param consoleIpFilter bool = true
@description('데모 모드 로그인 비밀번호. IP 규칙을 끈 동안 콘솔 진입을 막습니다.')
@secure()
param consoleDemoPassword string = ''
@description('false면 콘솔 Easy Auth를 끄고 앱이 고정 데모 주체로 동작합니다(WAF 운영자 IP 규칙만 남음, 데모 전용).')
param consoleAuthEnabled bool
@description('데모 모드의 고정 사용자 역할(CreditOfficer·CreditManager·Auditor).')
param consoleDemoRole string
param usdOriginationEnabled bool = false
@description('운영 경보 수신 이메일. 비면 Action Group 없이 포털 경보만 남깁니다.')
param opsAlertEmail string = ''
@description('true면 운영 LLM 호출을 APIM AI 게이트웨이로 보냅니다(AI_GATEWAY=apim). false면 직접 호출(롤백).')
param aiGatewayRouting bool
@description('콘솔 TLS 인증서의 Key Vault 비밀 ID(ops window open이 설정). 비면 App Gateway 공용 IP만 만듭니다.')
#disable-next-line secure-secrets-in-params // 비밀 값이 아니라 Key Vault 비밀의 URI입니다.
param appGwCertSecretId string
@description('true면 정책·콘솔·평가가 규칙을 App Configuration + WORM Blob에서 읽습니다(RULES_* env). 리소스·권한·job-rules는 늘 만듭니다.')
param rulesStoreEnabled bool = false
@description('규칙 Blob 컨테이너(rulesets)의 시간 기반 보존 일수(unlocked WORM).')
param rulesRetentionDays int = 1825
@description('true면 rulesets 보존 정책이 이미 잠겨 있어 템플릿이 immutabilityPolicies를 배포하지 않습니다.')
param rulesWormLocked bool = false
@description('송신 방화벽 단계(ADR-016): off·standby·audit·enforced.')
@allowed([ 'off', 'standby', 'audit', 'enforced' ])
param egressMode string = 'standby'

var sfx = uniqueString(subscription().id, resourceGroup().id, environmentName)

var names = {
  vnet: 'vnet-${environmentName}'
  law: 'log-${environmentName}'
  appi: 'appi-${environmentName}'
  kv: 'kv${sfx}'
  stAgents: 'stagt${sfx}'
  stData: 'stdat${sfx}'
  stAuthority: 'stfn${sfx}' // 옛 Functions 계정 이름 유지(스토리지 계정 이름은 바꿀 수 없음)
  stRules: 'strul${sfx}'
  appcs: 'appcs-${sfx}'
  cosmos: 'cosmos-${sfx}'
  search: 'srch-${sfx}'
  ais: 'ais-${sfx}'
  project: 'proj-lending'
  projectCapHost: 'caphost-lending'
  sb: 'sb-${sfx}'
  acr: 'acr${sfx}'
  caeInt: 'cae-int-${environmentName}'
  idWkJourney: 'id-wk-journey-${environmentName}'
  idWkAssemble: 'id-wk-assemble-${environmentName}'
  idWkAssess: 'id-wk-assess-${environmentName}'
  idWkConsent: 'id-wk-consent-${environmentName}'
  idWkMonitoring: 'id-wk-monitoring-${environmentName}'
  idWake: 'id-wake-${environmentName}'
  idApps: 'id-apps-${environmentName}'
  idSmoke: 'id-smoke-${environmentName}'
  idConsole: 'id-console-${environmentName}'
  idEval: 'id-eval-${environmentName}'
  idOps: 'id-ops-${environmentName}'
  idRules: 'id-rules-${environmentName}'
  idAppgw: 'id-appgw-${environmentName}'
  idKeda: 'id-keda-${environmentName}'
  smokeJob: 'job-smoke'
  evalJob: 'job-eval'
  opsJob: 'job-ops'
  rulesJob: 'job-rules'
  wakeJob: 'job-wake'
  wkJourney: 'wk-journey'
  wkAssemble: 'wk-agent-assemble'
  wkAssess: 'wk-agent-assess'
  wkConsent: 'wk-consent'
  wkMonitoring: 'wk-monitoring'
  sandboxGroup: 'sbx-${environmentName}'
  caPolicy: 'ca-policy'
  caMockapi: 'ca-mockapi'
  caConsole: 'ca-console'
  consoleApp: 'amalend-console-${environmentName}-${sfx}'
  apim: 'apim-${sfx}'
  agw: 'agw-${environmentName}'
  waf: 'waf-${environmentName}'
  pipAgw: 'pip-agw-${environmentName}'
  azfw: 'azfw-${environmentName}'
  afwp: 'afwp-${environmentName}'
  pipAzfw: 'pip-azfw-${environmentName}'
  pipAzfwMgmt: 'pip-azfw-mgmt-${environmentName}'
}

var storageSuffix = environment().suffixes.storage
var aiProjectEndpoint = 'https://${names.ais}.services.ai.azure.com/api/projects/${names.project}'
var blobZone = 'privatelink.blob.${storageSuffix}'
var dnsZoneNames = [
  'privatelink.services.ai.azure.com'
  'privatelink.openai.azure.com'
  'privatelink.cognitiveservices.azure.com'
  'privatelink.search.windows.net'
  blobZone
  'privatelink.documents.azure.com'
  'privatelink.vaultcore.azure.net'
  'privatelink.servicebus.windows.net'
  'privatelink.azurecr.io'
  'privatelink.azconfig.io'
  'azure-api.net'
]

// 기본 제공 역할 정의 GUID (az role definition list로 확인, 2026-10-31)
// kvValueReader = Key Vault Secrets User, kvValueAdmin = Key Vault Secrets Officer,
// kvReader = Key Vault Reader(비밀 목록·메타데이터만, 값 읽기 없음)
var role = {
  blobContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  blobReader: '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'
  kvValueReader: '4633458b-17de-408a-b874-0445c86b69e6'
  kvValueAdmin: 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
  kvReader: '21090545-7ca7-4776-b22c-e363652d74d2'
  foundryUser: '53ca6127-db72-4b80-b1b0-d745d6d5456d'
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  sbSender: '69a216fc-b8fb-44d8-bc22-1f3c2cd27a39'
  sbReceiver: '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0'
  // Azure Service Bus Data Owner. KEDA 스케일러가 큐·구독 런타임 지표(활성 메시지 수)를 읽으려면 필요합니다.
  sbOwner: '090c5cfd-751d-490a-894a-3ce6f1109419'
  // Container Apps SandboxGroup Data Owner. sandbox 생성·실행·삭제.
  sandboxDataOwner: 'c24cf47c-5077-412d-a19c-45202126392c'
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  acrPush: '8311e382-0749-4cb8-b61a-304f252e45ec'
  metricsPublisher: '3913510d-42f4-4e42-8a64-420c390055eb'
  monitoringReader: '43d0d8ad-25c7-4714-9337-8ba259a9fe05'
  searchIndexReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
  searchIndexContributor: '8ebe5a00-799e-43f5-93ac-243d3dce84a7'
  searchServiceContributor: '7ca78c08-252a-4471-8644-bb5ff32d4ba0'
}
var sp = 'ServicePrincipal'
var hasOperator = !empty(operatorPrincipalId)
var evalReportsContainer = 'eval-reports'
// 분석 에이전트 모델. 운영(ANALYST_MODEL)과 평가 full 구성(EVAL_FULL_MODEL)이 같은 값을 써야 기준선이 맞으므로 한 곳에서 바꿉니다.
var analystModel = 'gpt-5.6-sol'
// 정책 해설 검색(agents.manual_search). 콘솔(읽기)과 job-rules(색인)만 받습니다.
// manifest 주소는 규칙 저장소 전환(rulesEnv)과 관계없이 넣습니다. 계정과 콘솔 읽기 권한은 늘 있습니다.
var manualEnv = [
  { name: 'MANUAL_SEARCH_ENDPOINT', value: 'https://${names.search}.search.windows.net' }
  { name: 'MANUAL_INDEX', value: 'policy-manual' }
  { name: 'MANUAL_MANIFEST_CONTAINER_URL', value: rulesBlobContainerUrl }
  { name: 'EMBEDDING_DEPLOYMENT', value: 'text-embedding-3-small' }
  { name: 'EMBEDDING_ENDPOINT', value: 'https://${names.ais}.openai.azure.com' }
]

// ── 네트워크와 Private DNS (T1) ─────────────────────────────────────────
// 방화벽 사설 IP는 AzureFirewallSubnet(192.168.8.0/26)의 첫 사용 가능 주소입니다. 경로 테이블이 방화벽 출력을 참조하면
// VNet → 방화벽 → VNet 순환이 생기므로 상수로 두고, ops smoke가 실제 IP와 같은지 확인합니다.
var firewallPrivateIp = '192.168.8.4'

module network 'modules/network.bicep' = {
  name: 'network'
  params: {
    name: names.vnet
    location: location
    tags: tags
    egressMode: egressMode
    firewallPrivateIp: firewallPrivateIp
  }
}

module dns 'modules/dns.bicep' = {
  name: 'dns'
  params: {
    zoneNames: dnsZoneNames
    vnetId: network.outputs.vnetId
    tags: tags
  }
}

var zoneId = toObject(dns.outputs.zones, z => z.name, z => z.id)
var subnetId = network.outputs.subnetIds

output VNET_NAME string = network.outputs.vnetName

// ── 모니터링, 관리 ID, Key Vault (T2) ───────────────────────────────────
module identities 'modules/identities.bicep' = {
  name: 'identities'
  params: {
    names: {
      wkJourney: names.idWkJourney
      wkAssemble: names.idWkAssemble
      wkAssess: names.idWkAssess
      wkConsent: names.idWkConsent
      wkMonitoring: names.idWkMonitoring
      wake: names.idWake
      apps: names.idApps
      mockapi: 'id-mockapi-${environmentName}'
      smoke: names.idSmoke
      console: names.idConsole
      eval: names.idEval
      ops: names.idOps
      rules: names.idRules
      appgw: names.idAppgw
      keda: names.idKeda
    }
    location: location
    tags: tags
  }
}

// Service Bus 워커·job-wake 실행 ID. 데이터 권한은 `worker-data-grants.json` 매트릭스, Service Bus는 `workerBusGrants`로
// 역할마다 다릅니다. Metrics Publisher·AcrPull은 모두 같습니다.
var workerDataGrants = loadJsonContent('worker-data-grants.json')
var workerPrincipalIds = [
  identities.outputs.wkJourneyPrincipalId
  identities.outputs.wkAssemblePrincipalId
  identities.outputs.wkAssessPrincipalId
  identities.outputs.wkConsentPrincipalId
  identities.outputs.wkMonitoringPrincipalId
  identities.outputs.wakePrincipalId
]
var workerPrincipalByRole = {
  journey: identities.outputs.wkJourneyPrincipalId
  'agent-assemble': identities.outputs.wkAssemblePrincipalId
  'agent-assess': identities.outputs.wkAssessPrincipalId
  consent: identities.outputs.wkConsentPrincipalId
  monitoring: identities.outputs.wkMonitoringPrincipalId
  wake: identities.outputs.wakePrincipalId
}
var workerClientByRole = {
  journey: identities.outputs.wkJourneyClientId
  'agent-assemble': identities.outputs.wkAssembleClientId
  'agent-assess': identities.outputs.wkAssessClientId
  consent: identities.outputs.wkConsentClientId
  monitoring: identities.outputs.wkMonitoringClientId
  wake: identities.outputs.wakeClientId
}

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: {
    lawName: names.law
    appiName: names.appi
    location: location
    tags: tags
    roleAssignments: concat(map(workerPrincipalIds, p => { principalId: p, roleId: role.metricsPublisher, principalType: sp }), [
      { principalId: identities.outputs.appsPrincipalId, roleId: role.metricsPublisher, principalType: sp }
      // 콘솔·Mock API·평가·운영 Job도 OTel로 보냅니다(로컬 인증 끔 → Entra 토큰 + 이 역할).
      { principalId: identities.outputs.consolePrincipalId, roleId: role.metricsPublisher, principalType: sp }
      { principalId: identities.outputs.mockapiPrincipalId, roleId: role.metricsPublisher, principalType: sp }
      { principalId: identities.outputs.evalPrincipalId, roleId: role.metricsPublisher, principalType: sp }
      { principalId: identities.outputs.opsPrincipalId, roleId: role.metricsPublisher, principalType: sp }
      { principalId: identities.outputs.rulesPrincipalId, roleId: role.metricsPublisher, principalType: sp }
    ])
  }
}

module keyVault 'modules/keyvault.bicep' = {
  name: 'keyvault'
  params: {
    lawId: monitoring.outputs.lawId
    name: names.kv
    location: location
    tags: tags
    peSubnetId: subnetId['snet-pe']
    zoneId: zoneId['privatelink.vaultcore.azure.net']
    secrets: { 'pseudonym-key': pseudonymKey }
    // 가명 키는 일부 워커 역할·콘솔만 읽으므로 그 비밀 하나로 범위를 좁힙니다(ops provision이 PSEUDONYM_KEY를 늘 채웁니다).
    secretRoleAssignments: concat(flatten(map(items(workerDataGrants), g => g.value.pseudonymKey ? [ { secretName: 'pseudonym-key', principalId: workerPrincipalByRole[g.key], roleId: role.kvValueReader, principalType: sp } ] : [])), [
      { secretName: 'pseudonym-key', principalId: identities.outputs.consolePrincipalId, roleId: role.kvValueReader, principalType: sp }
    ], empty(appGwCertSecretId) ? [] : [
      // App Gateway는 TLS 인증서 비밀 하나만 읽습니다. 비밀은 첫 provision 뒤 ops가 만들고 그때 ID가 채워지므로,
      // ID가 비어 있는 첫 provision(게이트웨이 없이 공용 IP만)에서는 할당하지 않습니다.
      { secretName: split(appGwCertSecretId, '/')[4], principalId: identities.outputs.appgwPrincipalId, roleId: role.kvValueReader, principalType: sp }
    ])
    roleAssignments: concat([
      // smoke는 목록(메타데이터)만 확인합니다.
      { principalId: identities.outputs.smokePrincipalId, roleId: role.kvReader, principalType: sp }
    ], hasOperator ? [
      { principalId: operatorPrincipalId, roleId: role.kvValueAdmin, principalType: 'User' }
    ] : [])
  }
}

output KEYVAULT_NAME string = keyVault.outputs.name
output KEYVAULT_URI string = keyVault.outputs.uri
output LOG_ANALYTICS_CUSTOMER_ID string = monitoring.outputs.lawCustomerId
output APPLICATIONINSIGHTS_CONNECTION_STRING string = monitoring.outputs.appiConnectionString
output APPLICATIONINSIGHTS_RESOURCE_ID string = monitoring.outputs.appiId
output APPS_IDENTITY_ID string = identities.outputs.appsId
output APPS_IDENTITY_CLIENT_ID string = identities.outputs.appsClientId

// ── 데이터 저장소 (T3) ───────────────────────────────────────────────────
module stAgents 'modules/storage.bicep' = {
  name: 'storage-agents'
  params: {
    lawId: monitoring.outputs.lawId
    name: names.stAgents
    location: location
    tags: tags
    bypass: 'AzureServices'
    peSubnetId: subnetId['snet-pe']
    endpoints: [ { groupId: 'blob', zoneId: zoneId[blobZone] } ]
  }
}

module stData 'modules/storage.bicep' = {
  name: 'storage-data'
  params: {
    lawId: monitoring.outputs.lawId
    name: names.stData
    location: location
    tags: tags
    peSubnetId: subnetId['snet-pe']
    endpoints: [ { groupId: 'blob', zoneId: zoneId[blobZone] } ]
    softDeleteDays: 0
    containers: [ evalReportsContainer ]
    roleAssignments: concat(map(items(workerDataGrants), g => { principalId: workerPrincipalByRole[g.key], roleId: g.value.blob == 'reader' ? role.blobReader : role.blobContributor, principalType: sp }), [
      { principalId: identities.outputs.appsPrincipalId, roleId: role.blobContributor, principalType: sp }
      { principalId: identities.outputs.smokePrincipalId, roleId: role.blobReader, principalType: sp }
      { principalId: identities.outputs.consolePrincipalId, roleId: role.blobReader, principalType: sp }
    ], hasOperator ? [
      { principalId: operatorPrincipalId, roleId: role.blobContributor, principalType: 'User' }
    ] : [])
  }
}

// 옛 Functions 스토리지 계정(이름 stfn* 유지). 지금은 목업 동의 기관 blob(consent-authority)만 씁니다.
module stAuthority 'modules/storage.bicep' = {
  name: 'storage-authority'
  params: {
    lawId: monitoring.outputs.lawId
    name: names.stAuthority
    location: location
    tags: tags
    peSubnetId: subnetId['snet-pe']
    endpoints: [
      { groupId: 'blob', zoneId: zoneId[blobZone] }
    ]
    containers: [ 'consent-authority' ]
  }
}

// ── 규칙 저장소: WORM Blob + App Configuration ─────────────────────────
// 규칙 원문은 전용 계정(strul*)의 rulesets 컨테이너에 unlocked 시간 기반 보존으로 쌓습니다. stdat*는 워커·앱이
// 계정 범위 쓰기 권한을 가지므로 분리합니다. 쓰기는 id-rules(job-rules)만, 읽기는 정책(id-apps)·콘솔·평가만 합니다.
// rulesStoreEnabled와 관계없이 리소스·권한·job-rules를 만들어 두고, 앱 RULES_* env만 켜고 끕니다.
var rulesContainer = 'rulesets'
var rulesBlobContainerUrl = 'https://${names.stRules}.blob.${storageSuffix}/${rulesContainer}'
var appConfigEndpoint = 'https://${names.appcs}.azconfig.io'
// 둘 중 하나만 있으면 앱이 시작을 거부하므로(src/policy/store.py) 늘 함께 넣거나 함께 뺍니다.
var rulesEnv = rulesStoreEnabled ? [
  { name: 'RULES_APPCONFIG_ENDPOINT', value: appConfigEndpoint }
  { name: 'RULES_BLOB_CONTAINER_URL', value: rulesBlobContainerUrl }
] : []

module stRules 'modules/storage.bicep' = {
  name: 'storage-rules'
  params: {
    lawId: monitoring.outputs.lawId
    name: names.stRules
    location: location
    tags: tags
    peSubnetId: subnetId['snet-pe']
    endpoints: [ { groupId: 'blob', zoneId: zoneId[blobZone] } ]
    wormContainers: [ { name: rulesContainer, retentionDays: rulesRetentionDays } ]
    wormPolicyManaged: !rulesWormLocked
    roleAssignments: [
      { principalId: identities.outputs.appsPrincipalId, roleId: role.blobReader, principalType: sp }
      { principalId: identities.outputs.consolePrincipalId, roleId: role.blobReader, principalType: sp }
      { principalId: identities.outputs.evalPrincipalId, roleId: role.blobReader, principalType: sp }
      { principalId: identities.outputs.rulesPrincipalId, roleId: role.blobContributor, principalType: sp }
    ]
  }
}

module appConfig 'modules/appconfig.bicep' = {
  name: 'appconfig'
  params: {
    name: names.appcs
    location: location
    tags: tags
    subnetId: subnetId['snet-pe']
    dnsZoneId: zoneId['privatelink.azconfig.io']
    workspaceId: monitoring.outputs.lawId
    readerPrincipalIds: [
      identities.outputs.appsPrincipalId
      identities.outputs.consolePrincipalId
      identities.outputs.evalPrincipalId
    ]
    ownerPrincipalIds: [ identities.outputs.rulesPrincipalId ]
  }
}

output RULES_STORE_NAME string = stRules.outputs.name
output APPCONFIG_NAME string = appConfig.outputs.name
output APPCONFIG_ENDPOINT string = appConfig.outputs.endpoint

module cosmos 'modules/cosmos.bicep' = {
  name: 'cosmos'
  params: {
    lawId: monitoring.outputs.lawId
    name: names.cosmos
    appliedGrantsHash: appliedCosmosGrantsHash
    location: location
    tags: tags
    peSubnetId: subnetId['snet-pe']
    zoneId: zoneId['privatelink.documents.azure.com']
    containers: [
      { name: 'applications', partitionKey: '/application_id' }
      { name: 'consents', partitionKey: '/consent_id' }
      { name: 'classifications', partitionKey: '/id' }
      { name: 'loans', partitionKey: '/loan_id' }
      { name: 'alerts', partitionKey: '/loan_id' }
      { name: 'deletion_proofs', partitionKey: '/consent_id' }
      { name: 'grievances', partitionKey: '/application_id' }
      // 영문 화면 사전 번역 저장소.
      { name: 'translations', partitionKey: '/owner_id' }
      // 콘솔이 남기는 동의 명령(철회 등). job-wake가 처리합니다. 콘솔의 유일한 Cosmos 쓰기 권한입니다.
      { name: 'consent_commands', partitionKey: '/consent_id' }
    ]
    // 워커는 매트릭스의 컨테이너 범위만 받습니다(read → Data Reader, write → Data Contributor).
    sqlRoleAssignments: concat(flatten(map(items(workerDataGrants), g => map(items(g.value.cosmos), c => { principalId: workerPrincipalByRole[g.key], roleDefinitionGuid: c.value == 'read' ? '00000000-0000-0000-0000-000000000001' : '00000000-0000-0000-0000-000000000002', scope: 'container:${c.key}' }))), [
      { principalId: identities.outputs.appsPrincipalId, roleDefinitionGuid: '00000000-0000-0000-0000-000000000002', scope: 'database' }
      { principalId: identities.outputs.smokePrincipalId, roleDefinitionGuid: '00000000-0000-0000-0000-000000000001', scope: 'account' }
      { principalId: identities.outputs.consolePrincipalId, roleDefinitionGuid: '00000000-0000-0000-0000-000000000001', scope: 'database' }
      { principalId: identities.outputs.consolePrincipalId, roleDefinitionGuid: '00000000-0000-0000-0000-000000000002', scope: 'container:consent_commands' }
      { principalId: identities.outputs.opsPrincipalId, roleDefinitionGuid: '00000000-0000-0000-0000-000000000001', scope: 'database' }
    ], hasOperator ? [
      { principalId: operatorPrincipalId, roleDefinitionGuid: '00000000-0000-0000-0000-000000000002', scope: 'account' }
    ] : [])
  }
}

module search 'modules/search.bicep' = {
  name: 'search'
  params: {
    lawId: monitoring.outputs.lawId
    name: names.search
    location: location
    tags: tags
    peSubnetId: subnetId['snet-pe']
    zoneId: zoneId['privatelink.search.windows.net']
    // 해설 인덱스: 앱 ID 중에서는 id-rules만 만들고 쓰며 콘솔은 읽기만. Foundry 프로젝트 MI도 쓰기 가능(modules/foundry/roles-pre.bicep).
    roleAssignments: [
      { principalId: identities.outputs.rulesPrincipalId, roleId: role.searchIndexContributor, principalType: sp }
      { principalId: identities.outputs.rulesPrincipalId, roleId: role.searchServiceContributor, principalType: sp }
      { principalId: identities.outputs.consolePrincipalId, roleId: role.searchIndexReader, principalType: sp }
    ]
  }
}

output DATA_STORAGE_NAME string = stData.outputs.name
output AUTHORITY_STORAGE_NAME string = stAuthority.outputs.name
output COSMOS_ENDPOINT string = cosmos.outputs.endpoint
output COSMOS_DATABASE string = cosmos.outputs.databaseName
output COSMOS_GRANTS_HASH string = cosmos.outputs.grantsHash
output SEARCH_NAME string = search.outputs.name

// ── Foundry (T4) ────────────────────────────────────────────────────────
module aiAccount 'modules/foundry/account.bicep' = {
  name: 'foundry-account'
  params: {
    name: names.ais
    location: location
    tags: tags
    operatorIp: operatorIp
    agentSubnetId: subnetId['snet-agents']
    peSubnetId: subnetId['snet-pe']
    zoneIds: [
      zoneId['privatelink.services.ai.azure.com']
      zoneId['privatelink.openai.azure.com']
      zoneId['privatelink.cognitiveservices.azure.com']
    ]
    modelDeployments: modelDeployments
    roleAssignments: concat(flatten(map(items(workerDataGrants), g => g.value.foundry ? [
      { principalId: workerPrincipalByRole[g.key], roleId: role.foundryUser, principalType: sp }
      { principalId: workerPrincipalByRole[g.key], roleId: role.openAiUser, principalType: sp }
    ] : [])), [
      { principalId: identities.outputs.smokePrincipalId, roleId: role.foundryUser, principalType: sp }
      { principalId: identities.outputs.smokePrincipalId, roleId: role.openAiUser, principalType: sp }
      { principalId: identities.outputs.evalPrincipalId, roleId: role.foundryUser, principalType: sp }
      { principalId: identities.outputs.evalPrincipalId, roleId: role.openAiUser, principalType: sp }
      { principalId: identities.outputs.consolePrincipalId, roleId: role.foundryUser, principalType: sp }
      { principalId: identities.outputs.consolePrincipalId, roleId: role.openAiUser, principalType: sp }
      // 해설 색인의 임베딩 호출
      { principalId: identities.outputs.rulesPrincipalId, roleId: role.openAiUser, principalType: sp }
    ], hasOperator ? [
      { principalId: operatorPrincipalId, roleId: role.foundryUser, principalType: 'User' }
      { principalId: operatorPrincipalId, roleId: role.openAiUser, principalType: 'User' }
    ] : [])
    lawId: monitoring.outputs.lawId
  }
}

// cosmos/stAgents/search 출력을 쓰므로 각 모듈(PE 포함)이 끝난 뒤 프로젝트가 만들어집니다.
module aiProject 'modules/foundry/project.bicep' = {
  name: 'foundry-project'
  params: {
    accountName: aiAccount.outputs.name
    name: names.project
    location: location
    tags: tags
    cosmosName: cosmos.outputs.name
    storageName: stAgents.outputs.name
    searchName: search.outputs.name
  }
}

module aiRolesPre 'modules/foundry/roles-pre.bicep' = {
  name: 'foundry-roles-pre'
  params: {
    projectPrincipalId: aiProject.outputs.principalId
    cosmosName: cosmos.outputs.name
    storageName: stAgents.outputs.name
    searchName: search.outputs.name
  }
}

module aiCapHost 'modules/foundry/caphost.bicep' = if (deployCapabilityHost) {
  name: 'foundry-caphost'
  params: {
    accountName: aiAccount.outputs.name
    projectName: aiProject.outputs.name
    name: names.projectCapHost
    cosmosConnection: aiProject.outputs.cosmosConnection
    storageConnection: aiProject.outputs.storageConnection
    searchConnection: aiProject.outputs.searchConnection
  }
  dependsOn: [ aiRolesPre ]
}

module aiRolesPost 'modules/foundry/roles-post.bicep' = if (deployCapabilityHost) {
  name: 'foundry-roles-post'
  params: {
    projectPrincipalId: aiProject.outputs.principalId
    workspaceId: aiProject.outputs.workspaceId
    cosmosName: cosmos.outputs.name
    storageName: stAgents.outputs.name
  }
  dependsOn: [ aiCapHost ]
}

output AI_ACCOUNT_NAME string = aiAccount.outputs.name
output AI_PROJECT_NAME string = aiProject.outputs.name
output AI_PROJECT_ENDPOINT string = aiProjectEndpoint
output AI_OPENAI_ENDPOINT string = 'https://${names.ais}.openai.azure.com/'
output FOUNDRY_PROJECT_CAPHOST string = names.projectCapHost

// ── Service Bus (T5) ────────────────────────────────────────────────────
// 워커·job-wake의 Service Bus 권한(엔터티 범위). receive는 src/runtime/worker.py ROLES 원천과 같아야 합니다(테스트가 교차 확인).
// send는 코드의 발행 지점에서 정했습니다. pretranslate는 번역 대상 문서를 쓰는 모든 역할이 보냅니다(PublishingStore).
var workerBusGrants = [
  { role: 'journey', right: 'receive', queue: 'journey' }
  { role: 'journey', right: 'send', queue: 'journey' }
  { role: 'journey', right: 'send', queue: 'agent-assemble' }
  { role: 'journey', right: 'send', queue: 'agent-assess' }
  { role: 'journey', right: 'send', queue: 'consent' }
  { role: 'journey', right: 'send', queue: 'pretranslate' }
  { role: 'journey', right: 'send', topic: 'consent.events' }
  { role: 'agent-assemble', right: 'receive', queue: 'agent-assemble' }
  { role: 'agent-assemble', right: 'send', queue: 'journey' }
  { role: 'agent-assemble', right: 'send', queue: 'pretranslate' }
  { role: 'agent-assess', right: 'receive', queue: 'agent-assess' }
  { role: 'agent-assess', right: 'send', queue: 'journey' }
  { role: 'agent-assess', right: 'send', queue: 'pretranslate' }
  { role: 'consent', right: 'receive', queue: 'consent' }
  // 철회는 신청 outbox를 통째로 비우므로(JourneyDriver.flush_outbox) 여정 outbox의 모든 대상 큐에 보낼 수 있어야 합니다.
  { role: 'consent', right: 'send', queue: 'journey' }
  { role: 'consent', right: 'send', queue: 'agent-assemble' }
  { role: 'consent', right: 'send', queue: 'agent-assess' }
  { role: 'consent', right: 'send', queue: 'consent' }
  { role: 'consent', right: 'send', queue: 'pretranslate' }
  { role: 'consent', right: 'send', topic: 'consent.events' }
  { role: 'monitoring', right: 'receive', queue: 'grievances' }
  { role: 'monitoring', right: 'receive', queue: 'grievance-decisions' }
  { role: 'monitoring', right: 'receive', queue: 'monitoring-replay' }
  { role: 'monitoring', right: 'receive', queue: 'restructure-decisions' }
  { role: 'monitoring', right: 'receive', queue: 'pretranslate' }
  { role: 'monitoring', right: 'receive', topic: 'flow.updated', subscription: 'early-warning' }
  { role: 'monitoring', right: 'receive', topic: 'repayment.updated', subscription: 'collections' }
  { role: 'monitoring', right: 'send', queue: 'consent' }
  { role: 'monitoring', right: 'send', queue: 'pretranslate' }
  { role: 'monitoring', right: 'send', topic: 'grievance' }
  { role: 'monitoring', right: 'send', topic: 'alert.raised' }
  { role: 'monitoring', right: 'send', topic: 'flow.updated' }
  { role: 'monitoring', right: 'send', topic: 'repayment.updated' }
  // job-wake: 여정 타이머·낡은 단계 재전송·outbox·번역 재발행, 동의 inbox·타이머 직접 처리(ConsentDriver).
  { role: 'wake', right: 'send', queue: 'journey' }
  { role: 'wake', right: 'send', queue: 'agent-assemble' }
  { role: 'wake', right: 'send', queue: 'agent-assess' }
  { role: 'wake', right: 'send', queue: 'consent' }
  { role: 'wake', right: 'send', queue: 'pretranslate' }
  { role: 'wake', right: 'send', topic: 'consent.events' }
  // 멈춘 사후 재생은 감지만 하고 monitoring 워커에 recover 명령을 보냅니다(job-wake의 loans 권한은 읽기).
  { role: 'wake', right: 'send', queue: 'monitoring-replay' }
]

module serviceBus 'modules/servicebus.bicep' = if (serviceBusEnabled) {
  name: 'servicebus'
  params: {
    name: names.sb
    location: location
    tags: tags
    peSubnetId: subnetId['snet-pe']
    zoneId: zoneId['privatelink.servicebus.windows.net']
    // 큐와 토픽은 이름 공간을 공유하므로 동의 이벤트 토픽은 consent.events입니다(consent는 워커 큐).
    topics: [ 'consent.events', 'flow.updated', 'alert.raised', 'repayment.updated', 'grievance' ]
    // 워커 큐. journey·consent는 세션 큐(신청·동의별 순서). 분석 결과·자료 묶음이 실리는 큐는 최대 4MB입니다.
    queues: [
      { name: 'journey', sessions: true, maxKb: 4096 }
      { name: 'agent-assemble', sessions: false, maxKb: 4096 }
      { name: 'agent-assess', sessions: false, maxKb: 4096 }
      { name: 'consent', sessions: true }
      { name: 'grievances', sessions: false }
      { name: 'grievance-decisions', sessions: false }
      { name: 'monitoring-replay', sessions: false }
      { name: 'restructure-decisions', sessions: false }
      { name: 'pretranslate', sessions: false }
    ]
    // 대출별 세션으로 주차 순서를 지키고, subject(label) 필터로 스모크 메시지를 거릅니다.
    subscriptions: [
      { topic: 'flow.updated', name: 'early-warning' }
      { topic: 'repayment.updated', name: 'collections' }
    ]
    // 워커는 네임스페이스 범위 권한이 없고, 역할이 쓰는 큐·토픽·구독 범위로만 받습니다(workerBusGrants).
    entityRoleAssignments: map(workerBusGrants, g => union(g, {
      principalId: workerPrincipalByRole[g.role]
      roleId: g.right == 'receive' ? role.sbReceiver : role.sbSender
      principalType: sp
    }))
    roleAssignments: [
      { principalId: identities.outputs.appsPrincipalId, roleId: role.sbSender, principalType: sp }
      { principalId: identities.outputs.smokePrincipalId, roleId: role.sbSender, principalType: sp }
      // 콘솔(결정·동의 명령)과 운영 지표 Job(합성 신청)은 생산자입니다.
      { principalId: identities.outputs.consolePrincipalId, roleId: role.sbSender, principalType: sp }
      { principalId: identities.outputs.opsPrincipalId, roleId: role.sbSender, principalType: sp }
      { principalId: identities.outputs.kedaPrincipalId, roleId: role.sbOwner, principalType: sp }
    ]
    lawId: monitoring.outputs.lawId
    actionGroupId: opsInsights.outputs.actionGroupId
  }
}

// 조건부 모듈의 출력을 참조하지 않도록 이름으로 계산합니다.
var serviceBusFqdn = '${names.sb}.servicebus.windows.net'
// 생산자(콘솔·운영·smoke Job)는 드레인(R16) 중 버스에 새 메시지를 넣지 않습니다. 워커는 serviceBusEnabled만 봅니다.
var producerBus = serviceBusEnabled && !serviceBusDraining
// job-wake는 펜스(R22) 뒤 버스 없이 돕니다. 마지막 큐 확인과 네임스페이스 삭제 사이에 보낸 메시지가 사라지지 않게,
// 철회·동의 타이머를 신청 outbox(Cosmos)에만 남깁니다.
var wakeBus = serviceBusEnabled && !serviceBusFenced
output SERVICEBUS_NAME string = names.sb
output SERVICEBUS_FQDN string = serviceBusEnabled ? '${names.sb}.servicebus.windows.net' : ''

// ── ACR, Container Apps 환경 (T6) ──────────────────────────────────────
module acr 'modules/acr.bicep' = {
  name: 'acr'
  params: {
    lawId: monitoring.outputs.lawId
    name: names.acr
    location: location
    tags: tags
    publicAccess: acrPublic
    peSubnetId: subnetId['snet-pe']
    zoneId: zoneId['privatelink.azurecr.io']
    roleAssignments: concat([
      { principalId: identities.outputs.appsPrincipalId, roleId: role.acrPull, principalType: sp }
      { principalId: identities.outputs.mockapiPrincipalId, roleId: role.acrPull, principalType: sp }
      { principalId: identities.outputs.consolePrincipalId, roleId: role.acrPull, principalType: sp }
      { principalId: identities.outputs.evalPrincipalId, roleId: role.acrPull, principalType: sp }
      { principalId: identities.outputs.opsPrincipalId, roleId: role.acrPull, principalType: sp }
      { principalId: identities.outputs.rulesPrincipalId, roleId: role.acrPull, principalType: sp }
    // 워커 앱·job-wake는 각자의 실행 ID로 런타임 이미지를 받습니다.
    ], map(workerPrincipalIds, p => { principalId: p, roleId: role.acrPull, principalType: sp }), hasOperator ? [
      { principalId: operatorPrincipalId, roleId: role.acrPush, principalType: 'User' }
    ] : [])
  }
}

module acaInt 'modules/aca-env.bicep' = {
  name: 'aca-int'
  params: {
    name: names.caeInt
    location: location
    tags: tags
    subnetId: subnetId['snet-apps-int']
    internal: true
    lawName: monitoring.outputs.lawName
  }
}

module acaIntDns 'modules/aca-dns.bicep' = {
  name: 'aca-int-dns'
  params: {
    domain: acaInt.outputs.defaultDomain
    staticIp: acaInt.outputs.staticIp
    vnetId: network.outputs.vnetId
    tags: tags
  }
}

output AZURE_CONTAINER_REGISTRY_ENDPOINT string = acr.outputs.loginServer
output ACR_NAME string = acr.outputs.name
output CONTAINER_APPS_INT_ENVIRONMENT_ID string = acaInt.outputs.id
output CONTAINER_APPS_INT_ENVIRONMENT_NAME string = acaInt.outputs.name
output CONTAINER_APPS_INT_DOMAIN string = acaInt.outputs.defaultDomain

// ── 앱 런타임: 정책 엔진·Mock API (P3) ──────────────────────────────────
var acaIntDomain = acaInt.outputs.defaultDomain
var policyUrl = 'https://${names.caPolicy}.${acaIntDomain}'
var mockapiUrl = 'https://${names.caMockapi}.${acaIntDomain}'

module caPolicy 'modules/container-app.bicep' = {
  name: 'ca-policy'
  params: {
    name: names.caPolicy
    location: location
    tags: tags
    serviceName: 'policy'
    environmentId: acaInt.outputs.id
    identityId: identities.outputs.appsId
    identityClientId: identities.outputs.appsClientId
    registryServer: acr.outputs.loginServer
    image: policyImage
    healthPath: '/healthz'
    envVars: [
      { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: monitoring.outputs.appiConnectionString }
      { name: 'OTEL_SERVICE_NAME', value: 'policy' }
      { name: 'OTEL_PYTHON_FASTAPI_EXCLUDED_URLS', value: 'healthz' }
    ]
    optionalEnvVars: rulesEnv
  }
  // RULES_* env를 켜면 시작 때 규칙 저장소를 읽으므로 저장소·읽기 권한이 먼저 있어야 합니다.
  dependsOn: [ stRules, appConfig ]
}

// 실제 이미지(ops deploy 이후)인데 동의 서명 비밀이 비면 배포를 멈춥니다. 그대로 PUT하면
// Container App의 비밀 배열이 통째로 바뀌어 MOCK_CONSENT_SECRET이 사라지고 mockapi가 시작하지 못합니다.
// 자리표시 이미지(최초 azd provision)는 비밀 없이 만듭니다. ops provision은 비밀을 자동 생성합니다.
module mockSecretGuard 'modules/require-secret.bicep' = if (!empty(mockapiImage)) {
  name: 'require-mock-consent-secret'
  params: { value: mockConsentSecret }
}

module mockAuthorityAccess 'modules/blob-container-role.bicep' = {
  name: 'mock-authority-access'
  params: {
    storageName: stAuthority.outputs.name
    containerName: 'consent-authority'
    roleAssignments: [ { principalId: identities.outputs.mockapiPrincipalId, roleId: role.blobContributor, principalType: sp } ]
  }
}

module caMockapi 'modules/container-app.bicep' = {
  name: 'ca-mockapi'
  params: {
    name: names.caMockapi
    location: location
    tags: tags
    serviceName: 'mockapi'
    environmentId: acaInt.outputs.id
    identityId: identities.outputs.mockapiId
    identityClientId: identities.outputs.mockapiClientId
    registryServer: acr.outputs.loginServer
    image: mockapiImage
    healthPath: '/healthz'
    envVars: [
      { name: 'MOCK_AUTHORITY_URL', value: 'https://${names.stAuthority}.blob.${storageSuffix}/consent-authority' }
      { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: monitoring.outputs.appiConnectionString }
      { name: 'OTEL_SERVICE_NAME', value: 'mockapi' }
      { name: 'OTEL_PYTHON_FASTAPI_EXCLUDED_URLS', value: 'healthz' }
    ]
    secretEnv: { MOCK_CONSENT_SECRET: mockConsentSecret }
  }
  dependsOn: [ mockSecretGuard, mockAuthorityAccess ]
}

output POLICY_APP_NAME string = caPolicy.outputs.name
output MOCKAPI_APP_NAME string = caMockapi.outputs.name
output POLICY_URL string = policyUrl
output MOCKAPI_URL string = mockapiUrl

// ── 런타임 공통 설정 ────────────────────────────────────────────────────
// Service Bus 워커와 job-wake가 같은 도메인 코드를 돌리므로 설정을 한 곳에 둡니다.
var runtimeSettings = {
  COSMOS_ENDPOINT: cosmos.outputs.endpoint
  COSMOS_DATABASE: cosmos.outputs.databaseName
  DATA_BLOB_ENDPOINT: stData.outputs.blobEndpoint
  AI_PROJECT_ENDPOINT: aiProjectEndpoint
  AI_ACCOUNT_ENDPOINT: 'https://${names.ais}.services.ai.azure.com'
  DECISION_DEPLOYMENT: 'decision-1-1'
  ANALYST_MODEL: analystModel
  REVIEWER_MODEL: 'gpt-5.6-luna'
  CLASSIFIER_MODEL: 'gpt-5.6-luna'
  EW_MODEL: 'gpt-5.6-luna'
  COLLECTIONS_MODEL: 'gpt-5.6-luna'
  NOTICE_MODEL: 'gpt-5.6-luna'
  TRANSLATE_MODEL: 'gpt-6-luna'
  // 사전 번역 대상 언어(쉼표 구분). 영어 레코드를 이 언어들로 미리 번역해 translations에 쌓는다.
  TRANSLATION_TARGETS: 'ko'
  POLICY_URL: policyUrl
  MOCKAPI_URL: mockapiUrl
  SERVICEBUS_FQDN: serviceBusEnabled ? serviceBusFqdn : ''
  KEYVAULT_URI: keyVault.outputs.uri
  AI_GATEWAY: gatewaySettings.AI_GATEWAY
  AI_GATEWAY_URL: gatewaySettings.AI_GATEWAY_URL
}

// ── 심사역 콘솔 (P4b) ──────────────────────────────────────────────────
// 내부 Container Apps 환경(cae-int)에서 돌고, 인터넷 진입은 App Gateway WAF v2 하나뿐입니다.
// 진입은 WAF 운영자 IP 규칙 + Entra 로그인(앱 역할)으로 막습니다.
var consoleFqdn = '${names.caConsole}.${acaIntDomain}'

module consoleAuth 'modules/console-auth.bicep' = {
  name: 'console-auth'
  params: {
    uniqueName: names.consoleApp
    displayName: 'AMA Lending 심사 콘솔 (${environmentName})'
    redirectUri: 'https://${appGwFqdn}/.auth/login/aad/callback'
    operatorPrincipalId: operatorPrincipalId
  }
}

module caConsole 'modules/container-app.bicep' = {
  name: 'ca-console'
  params: {
    name: names.caConsole
    location: location
    tags: tags
    serviceName: 'console'
    environmentId: acaInt.outputs.id
    identityId: identities.outputs.consoleId
    identityClientId: identities.outputs.consoleClientId
    registryServer: acr.outputs.loginServer
    image: consoleImage
    // /healthz는 인증 의존성·IP 필터 없이 200을 줍니다(src/console/app.py).
    healthPath: '/healthz'
    authClientId: consoleAuth.outputs.clientId
    authEnabled: consoleAuthEnabled
    envVars: concat([
      { name: 'COSMOS_ENDPOINT', value: cosmos.outputs.endpoint }
      { name: 'COSMOS_DATABASE', value: cosmos.outputs.databaseName }
      { name: 'DATA_BLOB_ENDPOINT', value: stData.outputs.blobEndpoint }
      // 결정·동의 명령을 Service Bus로 보냅니다. 드레인(R16) 중에는 끕니다.
      { name: 'SERVICEBUS_FQDN', value: producerBus ? serviceBusFqdn : '' }
      { name: 'SERVICEBUS_ENABLED', value: producerBus ? 'true' : 'false' }
      { name: 'KEYVAULT_URI', value: keyVault.outputs.uri }
      // 심사역 결정 채팅(src/console/adapters.py build_chat). 게이트웨이 설정은 오케스트레이터와 같습니다.
      { name: 'AI_PROJECT_ENDPOINT', value: aiProjectEndpoint }
      { name: 'AI_GATEWAY', value: gatewaySettings.AI_GATEWAY }
      { name: 'AI_GATEWAY_URL', value: gatewaySettings.AI_GATEWAY_URL }
      { name: 'CHAT_MODEL', value: 'gpt-6-luna' }
      { name: 'USD_ORIGINATION_ENABLED', value: usdOriginationEnabled ? 'true' : 'false' }
      { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: monitoring.outputs.appiConnectionString }
      { name: 'OTEL_SERVICE_NAME', value: 'console' }
      { name: 'OTEL_PYTHON_FASTAPI_EXCLUDED_URLS', value: 'healthz' }
      // 시스템 상태 화면(src/console/system_azure.py build_system). 로그 쿼리는 workspace customer ID, 딥링크는 ARM ID를 씁니다.
      { name: 'MONITOR_WORKSPACE_ID', value: monitoring.outputs.lawCustomerId }
      { name: 'MONITOR_SCOPE', value: resourceGroup().id }
      { name: 'MONITOR_APPI_ID', value: monitoring.outputs.appiId }
      { name: 'MONITOR_WORKBOOK_ID', value: opsInsights.outputs.workbookId }
      { name: 'MONITOR_APIM_ID', value: resourceId('Microsoft.ApiManagement/service', names.apim) }
    ], manualEnv, consoleAuthEnabled ? [] : [
      { name: 'CONSOLE_AUTH_MODE', value: 'demo' }
      { name: 'CONSOLE_DEMO_ROLE', value: consoleDemoRole }
      // 데모 장면용 로그인 화면(/login). CONSOLE_DEMO_PASSWORD가 필수이며, 없으면 main.bicep이 배포를 막습니다(ADR-007).
      { name: 'CONSOLE_DEMO_LOGIN', value: 'true' }
    ])
    optionalEnvVars: rulesEnv
    // 데모 로그인 비밀번호. 데모 모드에서는 필수이며 main.bicep이 빈 값을 거부합니다.
    secretEnv: consoleAuthEnabled ? {} : { CONSOLE_DEMO_PASSWORD: consoleDemoPassword }
  }
  dependsOn: [ stRules, appConfig ]
}

// 시스템 상태 화면은 로그 쿼리와 Resource Health를 리소스 그룹 전체에서 읽습니다(읽기 전용).
module consoleRgRoles 'modules/rg-roles.bicep' = {
  name: 'console-rg-roles'
  params: {
    roleAssignments: [
      { principalId: identities.outputs.consolePrincipalId, roleId: role.monitoringReader, principalType: sp }
    ]
  }
}

output CONSOLE_APP_NAME string = caConsole.outputs.name
output CONSOLE_URL string = 'https://${appGwFqdn}'
output CONSOLE_CLIENT_ID string = consoleAuth.outputs.clientId

// ── 콘솔 진입점: Application Gateway WAF v2 ─────────────────────────────
// FQDN은 공용 IP 출력 대신 계산합니다. 첫 프로비저닝 직후 ops가 이 이름으로 인증서를 만들고, 펼침 테스트도 결정적입니다.
var appGwDnsLabel = '${environmentName}-${sfx}'
var appGwFqdn = '${appGwDnsLabel}.${location}.cloudapp.azure.com'

module appGateway 'modules/appgw.bicep' = {
  name: 'appgw'
  params: {
    name: names.agw
    policyName: names.waf
    pipName: names.pipAgw
    dnsLabel: appGwDnsLabel
    location: location
    tags: tags
    subnetId: subnetId['snet-appgw']
    identityId: identities.outputs.appgwId
    certSecretId: appGwCertSecretId
    backendFqdn: consoleFqdn
    allowedIp: consoleIp
    ipFilter: consoleIpFilter
    lawId: monitoring.outputs.lawId
  }
  // 인증서 읽기 역할, 내부 도메인 DNS, 백엔드 앱이 먼저 있어야 게이트웨이가 정상 기동합니다.
  dependsOn: [ keyVault, acaIntDns, caConsole ]
}

output APPGW_NAME string = names.agw
output APPGW_FQDN string = appGwFqdn

// ── VNet 안 smoke Job (T8) ─────────────────────────────────────────────
// Private Endpoint가 있는 모든 호스트. VNet 안에서 사설 IP로 해석되어야 합니다.
var smokePrivateHosts = concat([
  '${names.ais}.openai.azure.com'
  '${names.ais}.services.ai.azure.com'
  '${names.ais}.cognitiveservices.azure.com'
  '${names.search}.search.windows.net'
  '${names.stAgents}.blob.${storageSuffix}'
  '${names.stData}.blob.${storageSuffix}'
  '${names.stAuthority}.blob.${storageSuffix}'
  '${names.stRules}.blob.${storageSuffix}'
  '${names.appcs}.azconfig.io'
  '${names.cosmos}.documents.azure.com'
  '${names.kv}${environment().suffixes.keyvaultDns}'
  '${names.acr}${environment().suffixes.acrLoginServer}'
  '${names.apim}.azure-api.net'
], serviceBusEnabled ? [ serviceBusFqdn ] : [])

module smokeJob 'modules/smoke-job.bicep' = {
  name: 'smoke-job'
  params: {
    name: names.smokeJob
    location: location
    tags: tags
    environmentId: acaInt.outputs.id
    identityId: identities.outputs.smokeId
    identityClientId: identities.outputs.smokeClientId
    config: {
      openai_host: '${names.ais}.openai.azure.com'
      project_endpoint: aiProjectEndpoint
      blob_host: '${names.stData}.blob.${storageSuffix}'
      cosmos_host: '${names.cosmos}.documents.azure.com'
      keyvault_host: '${names.kv}${environment().suffixes.keyvaultDns}'
      // 드레인(R16) 중에는 smoke도 생산자이므로 버스 송신 검사를 건너뜁니다.
      servicebus_host: producerBus ? serviceBusFqdn : ''
      servicebus_topic: 'flow.updated'
      chat_models: map(filter(modelDeployments, m => m.format == 'OpenAI' && !(m.?embedding ?? false)), m => m.name)
      agent_model: 'gpt-5.6-luna'
      private_hosts: smokePrivateHosts
      cosmos_database: cosmos.outputs.databaseName
      policy_url: policyUrl
      mockapi_url: mockapiUrl
      e2e_applicant: 'seller-dailylook-01'
      ai_account_endpoint: 'https://${names.ais}.services.ai.azure.com'
      decision_deployment: 'decision-1-1'
      // ca-policy /healthz가 알리는 규칙 출처. RULES_* env를 켰으면 azure, 아니면 이미지에 구운 bundled.
      rules_source: rulesStoreEnabled ? 'azure' : 'bundled'
    }
  }
}

output SMOKE_JOB_NAME string = smokeJob.outputs.name

// ── 평가 하네스 Job (P6a) ──────────────────────────────────────────────
// 분석 에이전트 코드 실행(ANALYST_CODE_RUNTIME). 평가 Job과 워커가 같은 Sandbox Group을 씁니다.
var sandboxEnv = concat([
  { name: 'ANALYST_CODE_RUNTIME', value: 'foundry' }
  { name: 'SANDBOX_GROUP', value: names.sandboxGroup }
  { name: 'SANDBOX_REGION', value: location }
  { name: 'AZURE_SUBSCRIPTION_ID', value: subscription().subscriptionId }
  { name: 'AZURE_RESOURCE_GROUP', value: resourceGroup().name }
], empty(sandboxDiskId) ? [] : [ { name: 'SANDBOX_DISK_ID', value: sandboxDiskId } ])

// 모델 배포 이름은 오케스트레이터 설정과 같게 둡니다(평가가 운영 구성을 잰다).
module evalReportsRole 'modules/blob-container-role.bicep' = {
  name: 'eval-reports-role'
  params: {
    storageName: stData.outputs.name
    containerName: evalReportsContainer
    roleAssignments: [
      { principalId: identities.outputs.evalPrincipalId, roleId: role.blobContributor, principalType: sp }
    ]
  }
}

module evalJob 'modules/eval-job.bicep' = {
  name: 'eval-job'
  params: {
    name: names.evalJob
    location: location
    tags: tags
    // gpt-6 계열 후보는 건당 호출이 많아 두 구성 순차 실행이 1시간을 넘습니다(job-eval-vfcxclp, 2026-12-17).
    replicaTimeout: 7200
    environmentId: acaInt.outputs.id
    identityId: identities.outputs.evalId
    identityClientId: identities.outputs.evalClientId
    registryServer: acr.outputs.loginServer
    image: evalImage
    envVars: concat([
      { name: 'AI_PROJECT_ENDPOINT', value: aiProjectEndpoint }
      { name: 'AI_ACCOUNT_ENDPOINT', value: 'https://${names.ais}.services.ai.azure.com' }
      { name: 'DECISION_DEPLOYMENT', value: 'decision-1-1' }
      { name: 'EVAL_FULL_MODEL', value: analystModel }
      { name: 'EVAL_MINI_MODEL', value: 'gpt-5.6-luna' }
      { name: 'REVIEWER_MODEL', value: 'gpt-5.6-luna' }
      { name: 'EVAL_JUDGE_MODEL', value: 'gpt-5.4' }
      { name: 'EVAL_BUDGET_USD', value: '5' }
      { name: 'EVAL_EMIT_LOGS', value: '1' }
      { name: 'EVAL_BLOB_ACCOUNT_URL', value: stData.outputs.blobEndpoint }
      { name: 'EVAL_BLOB_CONTAINER', value: evalReportsContainer }
      { name: 'AI_GATEWAY', value: gatewaySettings.AI_GATEWAY }
      { name: 'AI_GATEWAY_URL', value: gatewaySettings.AI_GATEWAY_URL }
      { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: monitoring.outputs.appiConnectionString }
      { name: 'OTEL_SERVICE_NAME', value: 'eval' }
    ], sandboxEnv, rulesEnv)
  }
  dependsOn: [ stRules, appConfig ]
}

output EVAL_JOB_NAME string = evalJob.outputs.name
output EVAL_REPORTS_CONTAINER string = evalReportsContainer

// ── 운영 지표 (P6b) ────────────────────────────────────────────────────
// 같은 eval 이미지로 VNet 안에서 합성 신청을 제출하고 Cosmos 결과를 모읍니다.
module opsJob 'modules/eval-job.bicep' = {
  name: 'ops-job'
  params: {
    name: names.opsJob
    location: location
    tags: tags
    environmentId: acaInt.outputs.id
    identityId: identities.outputs.opsId
    identityClientId: identities.outputs.opsClientId
    registryServer: acr.outputs.loginServer
    image: evalImage
    containerName: 'ops'
    command: [ '/opt/venv/bin/python', '-m', 'opsjob' ]
    replicaTimeout: 5400
    envVars: [
      { name: 'COSMOS_ENDPOINT', value: cosmos.outputs.endpoint }
      { name: 'COSMOS_DATABASE', value: cosmos.outputs.databaseName }
      // 합성 신청을 Service Bus로 보냅니다. 드레인(R16) 중에는 끕니다.
      { name: 'SERVICEBUS_FQDN', value: producerBus ? serviceBusFqdn : '' }
      { name: 'SERVICEBUS_ENABLED', value: producerBus ? 'true' : 'false' }
      { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: monitoring.outputs.appiConnectionString }
      { name: 'OTEL_SERVICE_NAME', value: 'ops' }
    ]
  }
}

// ── 규칙 게시 Job ──────────────────────────────────────────────────────
// 운영자 PC는 데이터 평면(Private Endpoint)에 닿지 않으므로, 게시·상태 확인은 VNet 안의 이 Job이 합니다.
// 같은 eval 이미지의 opsjob을 쓰고, ops rules가 실행마다 OPS_TASK·RULES_VERSION·RULES_CURRENT_PRODUCT를 덮어씁니다.
module rulesJob 'modules/eval-job.bicep' = {
  name: 'rules-job'
  params: {
    name: names.rulesJob
    location: location
    tags: tags
    environmentId: acaInt.outputs.id
    identityId: identities.outputs.rulesId
    identityClientId: identities.outputs.rulesClientId
    registryServer: acr.outputs.loginServer
    image: evalImage
    containerName: 'rules'
    command: [ '/opt/venv/bin/python', '-m', 'opsjob' ]
    replicaTimeout: 600
    envVars: concat([
      { name: 'OPS_TASK', value: 'rules-status' }
      { name: 'RULES_APPCONFIG_ENDPOINT', value: appConfigEndpoint }
      { name: 'RULES_BLOB_CONTAINER_URL', value: rulesBlobContainerUrl }
      // 카탈로그에 남기는 게시 이미지. 자리표시 이미지(evalImage 빈 값)에서는 비고, 그때 job은 게시를 하지 않습니다.
      { name: 'RULES_SOURCE_IMAGE', value: evalImage }
      { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: monitoring.outputs.appiConnectionString }
      { name: 'OTEL_SERVICE_NAME', value: 'rules' }
    ], manualEnv)
  }
  dependsOn: [ stRules, appConfig ]
}

output RULES_JOB_NAME string = rulesJob.outputs.name

// ── AI 게이트웨이(APIM) ────────────────────────────────────────────────
// 에이전트마다 제품·구독·Foundry 연결 하나. TPM은 Task 11 실측(운영 부하+평가) 피크 기준입니다.
// gw-analyst 250K는 GlobalStandard 분석 모델(analystModel) 배포 용량(250K, 평가 Job과 공유), gw-early-warning 150K는 gpt-5.6-luna 배포 용량 300K(main.bicep) 안에 듭니다.
// gpt-5.6-luna 운영 한도 합계: 조기경보 150K + 검토·분류 폴백·추심·동의 안내 95K = 245K ≤ 300K.
// gw-collections 20K: 10K에서 30일 1분 피크 10.6K(p95 9.7K)이고 2026-12-29 사후 재생 동시 재개 때 호출의 36%가 429였습니다.
// 데이터 수집·이의 회신은 모델을 호출하지 않습니다. 과거 지표 비교를 위해 두 연결은 유지합니다.
// gw-reviewer 50K: 15K에서 7일간 호출의 27%가 429였고 성공 호출의 1분 피크가 25.4K였습니다(2026-11-28 App Insights).
// gw-analyst 250K·gw-data-assembly 40K: 2026-11-28 44건 부하(4건/분)에서 150K·17K 한도에 호출의 29%·48%가 429였고
// 1분 피크가 162K·36.5K였습니다(ops/reports/load-20261128052837).
// 인라인 재생은 13주(2026-11-30부터 26주) 조사를 몇 분 안에 연달아 돌려 429가 나기 쉽습니다(2026-11-08, gpt-5.4 1분 피크 85.9K).
// 조기경보 조사는 429를 지수 백오프로 최대 5번 다시 보냅니다(src/agents/early_warning.py EW_THROTTLE_RETRIES).
// gw-officer-chat 200K + gw-translator 50K(콘솔 즉시 번역·워커 사전 번역 공유) = gpt-6-luna 배포 용량 250K(main.bicep).
// DataZoneStandard는 배포 용량이 100K라 APIM TPM보다 배포 한도가 먼저 걸립니다.
// src/agents/gateway.py CONNECTIONS와 이름이 같아야 합니다(테스트가 교차 확인).
var gateways = [
  { name: 'gw-analyst', tpm: 250000 }
  { name: 'gw-early-warning', tpm: 150000 }
  { name: 'gw-reviewer', tpm: 50000 }
  { name: 'gw-data-assembly', tpm: 40000 }
  { name: 'gw-txn-classifier', tpm: 20000 }
  { name: 'gw-collections', tpm: 20000 }
  { name: 'gw-consent-notice', tpm: 5000 }
  { name: 'gw-grievance', tpm: 5000 }
  { name: 'gw-officer-chat', tpm: 200000 }
  { name: 'gw-translator', tpm: 50000 }
  { name: 'gw-probe', tpm: 1000 }
]
// Responses API 연결(<이름>-v1)을 추가로 만들 게이트웨이. gpt-6 계열 분석 후보가 함수 도구+추론을 쓰려면 필요합니다.
// src/agents/gateway.py RESPONSES_CONNECTIONS와 같아야 합니다(테스트가 교차 확인).
var responsesGateways = [ 'gw-analyst' ]

module apim 'modules/apim.bicep' = {
  name: 'apim'
  params: {
    name: names.apim
    location: location
    tags: tags
    subnetId: subnetId['snet-apim']
    aiAccountName: aiAccount.outputs.name
    appiName: monitoring.outputs.appiName
    appiConnectionString: monitoring.outputs.appiConnectionString
    lawId: monitoring.outputs.lawId
    // PSRule 펼치기(테스트)가 filter()를 빈 배열로 계산해서 flatten + 조건식으로 고릅니다.
    allowedAppIds: concat(flatten(map(items(workerDataGrants), g => g.value.gateway ? [ workerClientByRole[g.key] ] : [])), [
      identities.outputs.evalClientId
    ])
    gateways: gateways
  }
  // azure-api.net 영역(dns 모듈)은 aiAccount 출력 참조를 거쳐 먼저 만들어집니다.
}

module gatewayConnections 'modules/foundry/gateway-connections.bicep' = {
  name: 'gateway-connections'
  params: {
    accountName: aiAccount.outputs.name
    projectName: aiProject.outputs.name
    apimName: apim.outputs.name
    connections: map(gateways, g => g.name)
    responsesConnections: responsesGateways
    modelDeployments: modelDeployments
  }
  // caphost 프로비저닝 중이거나 다른 연결 PUT과 겹치면 409가 나므로 뒤에 둡니다.
  dependsOn: [ aiCapHost, opsInsights ]
}

var gatewaySettings = {
  AI_GATEWAY: aiGatewayRouting ? 'apim' : 'off'
  AI_GATEWAY_URL: 'https://${names.apim}.azure-api.net'
}

module opsInsights 'modules/ops-insights.bicep' = {
  name: 'ops-insights'
  params: {
    location: location
    tags: tags
    lawId: monitoring.outputs.lawId
    appiName: monitoring.outputs.appiName
    appiConnectionString: monitoring.outputs.appiConnectionString
    aiAccountName: aiAccount.outputs.name
    projectName: aiProject.outputs.name
    projectPrincipalId: aiProject.outputs.principalId
    alertEmail: opsAlertEmail
    workerPrincipalIds: workerPrincipalIds
    assessPrincipalId: workerPrincipalByRole['agent-assess']
  }
  // caphost 프로비저닝 중 프로젝트 연결 PUT은 409가 나므로 뒤에 둡니다.
  dependsOn: [ aiCapHost ]
}

output OPS_JOB_NAME string = opsJob.outputs.name

// ── 송신 방화벽(ADR-016) ────────────────────────────────────────────────
// off가 아니면 방화벽을 둔다. 두 서브넷 경로 연결(audit·enforced)은 network 모듈이 정한다.
module egressFirewall 'modules/egress-firewall.bicep' = if (egressMode != 'off') {
  name: 'egress-firewall'
  params: {
    name: names.azfw
    policyName: names.afwp
    pipName: names.pipAzfw
    mgmtPipName: names.pipAzfwMgmt
    location: location
    tags: tags
    mode: egressMode
    firewallSubnetId: subnetId.AzureFirewallSubnet
    managementSubnetId: subnetId.AzureFirewallManagementSubnet
    appsIntPrefix: '192.168.4.0/24'
    agentsPrefix: '192.168.0.0/24'
    lawId: monitoring.outputs.lawId
    lawCustomerId: monitoring.outputs.lawCustomerId
    actionGroupId: opsInsights.outputs.actionGroupId
  }
}

output FIREWALL_NAME string = egressMode == 'off' ? '' : names.azfw
output EGRESS_MODE string = egressMode

// ── Service Bus 워커 런타임 ─────────────────────────────────────────────
// 같은 런타임 이미지를 역할별 앱으로 띄웁니다(python -m runtime <role>). 실행 ID는 역할마다 따로 둡니다
// (데이터 권한은 worker-data-grants.json 매트릭스, Service Bus는 workerBusGrants 범위만).
var workerEnv = concat(map(items(runtimeSettings), s => { name: s.key, value: s.value }), [
  { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: monitoring.outputs.appiConnectionString }
  { name: 'SERVICEBUS_ENABLED', value: serviceBusEnabled ? 'true' : 'false' }
], sandboxEnv)
var wakeEnv = concat(map(items(union(runtimeSettings, { SERVICEBUS_FQDN: wakeBus ? serviceBusFqdn : '' })), s => { name: s.key, value: s.value }), [
  { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: monitoring.outputs.appiConnectionString }
  { name: 'SERVICEBUS_ENABLED', value: wakeBus ? 'true' : 'false' }
], sandboxEnv)
// (앱, 역할, messageCount, maxReplicas, cpu, memory, 원천). 원천 순서가 KEDA 규칙 순서입니다.
var workers = [
  { name: names.wkJourney, role: 'journey', identity: 'wkJourney', messageCount: 20, maxReplicas: 10, cpu: '0.5', memory: '1Gi', sources: [ { queue: 'journey' } ] }
  { name: names.wkAssemble, role: 'agent-assemble', identity: 'wkAssemble', messageCount: 2, maxReplicas: 10, cpu: '1', memory: '2Gi', sources: [ { queue: 'agent-assemble' } ] }
  { name: names.wkAssess, role: 'agent-assess', identity: 'wkAssess', messageCount: 2, maxReplicas: 4, cpu: '1', memory: '2Gi', sources: [ { queue: 'agent-assess' } ] }
  { name: names.wkConsent, role: 'consent', identity: 'wkConsent', messageCount: 10, maxReplicas: 3, cpu: '0.5', memory: '1Gi', sources: [ { queue: 'consent' } ] }
  { name: names.wkMonitoring, role: 'monitoring', identity: 'wkMonitoring', messageCount: 5, maxReplicas: 5, cpu: '1', memory: '2Gi', sources: [
    { queue: 'grievances' }
    { queue: 'grievance-decisions' }
    { queue: 'monitoring-replay' }
    { queue: 'restructure-decisions' }
    { queue: 'pretranslate' }
    { topic: 'flow.updated', subscription: 'early-warning' }
    { topic: 'repayment.updated', subscription: 'collections' }
  ] }
]

var workerIdentity = {
  wkJourney: { id: identities.outputs.wkJourneyId, clientId: identities.outputs.wkJourneyClientId }
  wkAssemble: { id: identities.outputs.wkAssembleId, clientId: identities.outputs.wkAssembleClientId }
  wkAssess: { id: identities.outputs.wkAssessId, clientId: identities.outputs.wkAssessClientId }
  wkConsent: { id: identities.outputs.wkConsentId, clientId: identities.outputs.wkConsentClientId }
  wkMonitoring: { id: identities.outputs.wkMonitoringId, clientId: identities.outputs.wkMonitoringClientId }
}

module workerApps 'modules/worker-app.bicep' = [for w in workers: {
  name: w.name
  params: {
    name: w.name
    location: location
    tags: tags
    environmentId: acaInt.outputs.id
    identityId: workerIdentity[w.identity].id
    identityClientId: workerIdentity[w.identity].clientId
    kedaIdentityId: identities.outputs.kedaId
    registryServer: acr.outputs.loginServer
    image: runtimeImage
    role: w.role
    envVars: concat(workerEnv, [ { name: 'OTEL_SERVICE_NAME', value: w.name } ])
    cpu: w.cpu
    memory: w.memory
    maxReplicas: w.maxReplicas
    // 드레인(R16) 중에도 남은 메시지를 처리하도록 serviceBusEnabled만 봅니다.
    scaleEnabled: serviceBusEnabled
    serviceBusName: names.sb
    messageCount: w.messageCount
    sources: w.sources
  }
  // 이미지 pull 권한(ACR)·KEDA 지표 권한(Service Bus)이 먼저 있어야 첫 리비전이 뜹니다.
  dependsOn: [ serviceBus ]
}]

module wakeJob 'modules/wake-job.bicep' = {
  name: 'wake-job'
  params: {
    name: names.wakeJob
    location: location
    tags: tags
    environmentId: acaInt.outputs.id
    identityId: identities.outputs.wakeId
    identityClientId: identities.outputs.wakeClientId
    registryServer: acr.outputs.loginServer
    image: runtimeImage
    envVars: concat(wakeEnv, [ { name: 'OTEL_SERVICE_NAME', value: names.wakeJob } ])
  }
}

// Sandbox Group은 환경에 묶지 않습니다(Express 환경만 연결 가능, 모듈 주석). egress 차단·유휴 정리는 sandbox마다 데이터 평면에서 정합니다.
module sandboxGroup 'modules/sandbox-group.bicep' = {
  name: 'sandbox-group'
  params: {
    name: names.sandboxGroup
    location: location
    tags: tags
    roleAssignments: concat(flatten(map(items(workerDataGrants), g => g.value.sandbox ? [ { principalId: workerPrincipalByRole[g.key], roleId: role.sandboxDataOwner, principalType: sp } ] : [])), [
      { principalId: identities.outputs.evalPrincipalId, roleId: role.sandboxDataOwner, principalType: sp }
    ])
  }
}

output WK_JOURNEY_APP_NAME string = workerApps[0].outputs.name
output WK_ASSEMBLE_APP_NAME string = workerApps[1].outputs.name
output WK_ASSESS_APP_NAME string = workerApps[2].outputs.name
output WK_CONSENT_APP_NAME string = workerApps[3].outputs.name
output WK_MONITORING_APP_NAME string = workerApps[4].outputs.name
output WAKE_JOB_NAME string = wakeJob.outputs.name
output SANDBOX_GROUP_NAME string = sandboxGroup.outputs.name
