// 범용 Storage 계정. 공유 키를 끄고 항상 비공개(Private Endpoint 전용)입니다.
param name string
param location string
param tags object
@description('신뢰할 수 있는 Azure 서비스 우회. Foundry BYO Storage는 샘플대로 AzureServices.')
param bypass string = 'None'
param peSubnetId string
@description('[{ groupId: blob|queue|table, zoneId }]')
param endpoints array
param containers array = []
@description('[{ name, retentionDays }] 시간 기반 보존(unlocked WORM)을 거는 컨테이너. 잠금은 운영자가 따로 합니다.')
param wormContainers array = []
@description('false면 wormContainers의 보존 정책을 배포하지 않습니다(이미 잠긴 정책은 ARM PUT으로 바꿀 수 없음). 컨테이너는 그대로 둡니다.')
param wormPolicyManaged bool = true
@description('blob soft delete 보존 일수. 0이면 끕니다(원천 데이터 삭제 증명용).')
param softDeleteDays int = 7
@description('[{ principalId, roleId, principalType }]')
param roleAssignments array = []
@description('감사 로그를 보낼 Log Analytics 작업 영역 ID')
param lawId string


resource st 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: name
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    defaultToOAuthAuthentication: true
    publicNetworkAccess: 'Disabled'
    networkAcls: {
      defaultAction: 'Deny'
      bypass: bypass
      ipRules: []
      virtualNetworkRules: []
    }
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: st
  name: 'default'
  properties: {
    deleteRetentionPolicy: softDeleteDays > 0 ? { enabled: true, days: softDeleteDays } : { enabled: false }
  }
}

resource blobContainers 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = [for c in containers: {
  parent: blobService
  name: c
  properties: { publicAccess: 'None' }
}]

// unlocked 정책의 PUT은 If-Match(ETag)를 요구하지 않으므로 재프로비저닝에서도 그대로 다시 적용됩니다.
// 잠긴(Locked) 정책은 기간 연장만 되므로 템플릿에서 잠그지 않고, 운영자가 잠근 뒤에는 wormPolicyManaged=false로 정책 관리를 멈춥니다.
resource wormBlobContainers 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = [for c in wormContainers: {
  parent: blobService
  name: c.name
  properties: { publicAccess: 'None' }
}]

resource wormPolicies 'Microsoft.Storage/storageAccounts/blobServices/containers/immutabilityPolicies@2023-05-01' = [for (c, i) in wormContainers: if (wormPolicyManaged) {
  parent: wormBlobContainers[i]
  name: 'default'
  properties: {
    immutabilityPeriodSinceCreationInDays: c.retentionDays
    allowProtectedAppendWrites: false
  }
}]

module pes 'pe.bicep' = [for e in endpoints: {
  name: 'pe-${name}-${e.groupId}'
  params: {
    name: 'pe-${name}-${e.groupId}'
    location: location
    tags: tags
    subnetId: peSubnetId
    targetId: st.id
    groupId: e.groupId
    zoneIds: [ e.zoneId ]
  }
}]

resource ra 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for a in roleAssignments: {
  scope: st
  name: guid(st.id, a.principalId, a.roleId)
  properties: {
    principalId: a.principalId
    principalType: a.principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', a.roleId)
  }
}]

// 감사 로그(쓰기·삭제·접근)만 보냅니다. 대량 읽기 로그는 비용 때문에 뺍니다.
resource auditToLaw 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'audit-to-law'
  scope: blobService
  properties: {
    workspaceId: lawId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      { category: 'StorageWrite', enabled: true }
      { category: 'StorageDelete', enabled: true }
    ]
  }
}

output name string = st.name
output blobEndpoint string = st.properties.primaryEndpoints.blob
