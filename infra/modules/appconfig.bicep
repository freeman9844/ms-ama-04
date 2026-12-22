// 규칙 카탈로그·현행 포인터용 App Configuration. Entra 인증만 쓰고 Private Endpoint로만 닿습니다.
// Developer 등급: Private Link 지원, soft delete 없음(그래서 purge 보호·보존 일수를 두지 않습니다), PE 최대 1개.
param name string
param location string
param tags object
param subnetId string
@description('privatelink.azconfig.io 영역 ID')
param dnsZoneId string
@description('감사 로그를 보낼 Log Analytics 작업 영역 ID')
param workspaceId string
@description('App Configuration Data Reader를 받을 서비스 주체 ID')
param readerPrincipalIds array = []
@description('App Configuration Data Owner를 받을 서비스 주체 ID')
param ownerPrincipalIds array = []

// 기본 제공 역할 정의 GUID(App Configuration Data Reader / Data Owner)
var dataReader = '516239f1-63e1-4d78-a4de-a74fb236a071'
var dataOwner = '5ae67dd6-50cb-40e7-96ff-dc2bfa4b606b'

resource store 'Microsoft.AppConfiguration/configurationStores@2024-06-01' = {
  name: name
  location: location
  tags: tags
  // ARM SKU 이름은 대소문자를 가리지 않으며 az appconfig create --sku 허용값(Developer·Free·Premium·Standard)과 같습니다.
  sku: { name: 'developer' }
  properties: {
    disableLocalAuth: true
    publicNetworkAccess: 'Disabled'
  }
}

module pe 'pe.bicep' = {
  name: 'pe-${name}'
  params: {
    name: 'pe-${name}-configurationStores'
    location: location
    tags: tags
    subnetId: subnetId
    targetId: store.id
    groupId: 'configurationStores'
    zoneIds: [ dnsZoneId ]
  }
}

resource readers 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for p in readerPrincipalIds: {
  scope: store
  name: guid(store.id, p, dataReader)
  properties: {
    principalId: p
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', dataReader)
  }
}]

resource owners 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for p in ownerPrincipalIds: {
  scope: store
  name: guid(store.id, p, dataOwner)
  properties: {
    principalId: p
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', dataOwner)
  }
}]

// 키 쓰기·삭제 같은 변경 감사(Audit)만 보냅니다. 요청 로그(HttpRequest)는 앱 새로고침 주기마다 쌓여 뺍니다.
resource auditToLaw 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'audit-to-law'
  scope: store
  properties: {
    workspaceId: workspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      { category: 'Audit', enabled: true }
    ]
  }
}

output id string = store.id
output name string = store.name
output endpoint string = store.properties.endpoint
