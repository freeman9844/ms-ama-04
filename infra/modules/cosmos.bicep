// Cosmos DB for NoSQL(serverless). Foundry 스레드 저장소(enterprise_memory, caphost가 생성)와 앱 DB(lending)를 함께 둡니다.
param name string
param location string
param tags object
param peSubnetId string
param zoneId string
param appDatabaseName string = 'lending'
@description('[{ name, partitionKey }] — 앱 DB 컨테이너')
param containers array = []
@description('[{ principalId, roleDefinitionGuid, scope: account|database|container:<이름> }] — Cosmos 데이터 평면 SQL 역할')
param sqlRoleAssignments array = []
@description('감사 로그를 보낼 Log Analytics 작업 영역 ID')
param lawId string
@description('직전 성공 provision의 grantsHash(azd 환경 COSMOS_GRANTS_HASH). 같으면 역할 할당을 다시 쓰지 않습니다.')
param appliedGrantsHash string = ''

var grantsHash = uniqueString(string(sqlRoleAssignments))


resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' = {
  name: name
  location: location
  tags: tags
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    consistencyPolicy: { defaultConsistencyLevel: 'Session' }
    locations: [ { locationName: location, failoverPriority: 0, isZoneRedundant: false } ]
    capabilities: [ { name: 'EnableServerless' } ]
    disableLocalAuth: true
    disableKeyBasedMetadataWriteAccess: true
    publicNetworkAccess: 'Disabled'
    ipRules: []
    networkAclBypass: 'None'
  }
}

resource appDb 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-11-15' = {
  parent: cosmos
  name: appDatabaseName
  properties: { resource: { id: appDatabaseName } }
}

resource appContainers 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-11-15' = [for c in containers: {
  parent: appDb
  name: c.name
  properties: {
    resource: {
      id: c.name
      partitionKey: { paths: [ c.partitionKey ], kind: 'Hash', version: 2 }
    }
  }
}]

module pe 'pe.bicep' = {
  name: 'pe-${name}'
  params: {
    name: 'pe-${name}-sql'
    location: location
    tags: tags
    subnetId: peSubnetId
    targetId: cosmos.id
    groupId: 'Sql'
    zoneIds: [ zoneId ]
  }
}

// Cosmos는 역할 할당마다 계정 단위 배타 잠금을 잡으므로 하나씩, PE 승인이 끝난 뒤에 씁니다.
// 건당 약 25초라, 목록이 직전 성공 provision과 같으면 건너뜁니다. 강제 재적용은 azd env set COSMOS_GRANTS_HASH "".
@batchSize(1)
resource sqlRa 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-11-15' = [for a in sqlRoleAssignments: if (grantsHash != appliedGrantsHash) {
  parent: cosmos
  name: guid(cosmos.id, a.principalId, a.roleDefinitionGuid, a.scope)
  properties: {
    principalId: a.principalId
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/${a.roleDefinitionGuid}'
    scope: startsWith(a.scope, 'container:') ? '${cosmos.id}/dbs/${appDatabaseName}/colls/${substring(a.scope, 10)}' : (a.scope == 'database' ? '${cosmos.id}/dbs/${appDatabaseName}' : cosmos.id)
  }
  dependsOn: [ appDb, appContainers, pe ]
}]

// 감사 로그(쓰기·삭제·접근)만 보냅니다. 대량 읽기 로그는 비용 때문에 뺍니다.
resource auditToLaw 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'audit-to-law'
  scope: cosmos
  properties: {
    workspaceId: lawId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      { category: 'ControlPlaneRequests', enabled: true }
      { category: 'DataPlaneRequests', enabled: true }
    ]
  }
}

output name string = cosmos.name
output endpoint string = cosmos.properties.documentEndpoint
output databaseName string = appDb.name
output grantsHash string = grantsHash
