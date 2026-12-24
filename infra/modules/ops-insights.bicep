// 운영 지표: Workbook, 경보 4개(에이전트 단계 실패율, Policy 서킷 open, 게이트웨이 429 비율, 런타임 예외), 일일 상한 도달 경보, 워커 데이터 평면 403 경보, Foundry 프로젝트 → App Insights 트레이스 연결.
param location string
param tags object
param lawId string
param appiName string
@secure()
param appiConnectionString string
param aiAccountName string
param projectName string
param projectPrincipalId string
@description('비우면 Action Group 없이 포털 경보만 남깁니다')
param alertEmail string = ''
@description('워커 관리 ID principalId 목록. 비우면 워커 403 경보를 만들지 않습니다')
param workerPrincipalIds array = []
@description('agent-assess 워커 principalId. 이 ID의 Blob 삭제 403은 job-wake가 다시 지우는 의도한 경로라 경보에서 뺍니다')
param assessPrincipalId string = ''

var metricsPublisher = '3913510d-42f4-4e42-8a64-420c390055eb'
var hasEmail = !empty(alertEmail)

resource appi 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appiName
}

resource account 'Microsoft.CognitiveServices/accounts@2025-04-01-preview' existing = {
  name: aiAccountName
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-04-01-preview' existing = {
  parent: account
  name: projectName
}

// 에이전트 서비스 트레이스(invoke_agent·chat·execute_tool)를 우리 App Insights로 보낸다(Probe P4).
resource traces 'Microsoft.CognitiveServices/accounts/projects/connections@2025-04-01-preview' = {
  parent: project
  name: appiName
  properties: {
    category: 'AppInsights'
    target: appi.id
    // Probe P4에서 실제 API가 받아들인 값이지만 Bicep 형식 정의에는 아직 없습니다.
    #disable-next-line BCP036
    authType: 'ProjectManagedIdentity'
    isSharedToAll: true
    metadata: {
      ApiType: 'Azure'
      ResourceId: appi.id
      ApplicationInsightsConnectionString: appiConnectionString
    }
  }
}

resource projectPublisher 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: appi
  name: guid(appi.id, projectPrincipalId, metricsPublisher)
  properties: {
    principalId: projectPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', metricsPublisher)
  }
}

resource group 'Microsoft.Insights/actionGroups@2023-01-01' = if (hasEmail) {
  name: 'ag-ops'
  location: 'global'
  tags: tags
  properties: {
    groupShortName: 'ops'
    enabled: true
    emailReceivers: [ { name: 'operator', emailAddress: alertEmail, useCommonAlertSchema: true } ]
  }
}

var alerts = loadJsonContent('../../src/shared/ops_alerts.json')

resource rules 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = [for a in alerts: {
  name: a.name
  location: location
  tags: tags
  properties: {
    description: a.description
    severity: 2
    enabled: true
    scopes: [ lawId ]
    windowSize: a.window
    evaluationFrequency: a.frequency
    criteria: {
      allOf: [
        {
          query: a.query
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
        }
      ]
    }
    actions: { actionGroups: hasEmail ? [ group.id ] : [] }
  }
}]

// 일일 상한(monitoring.bicep)에 닿으면 위 경보 쿼리도 빈 결과라 조용해진다. _LogOperation은 상한 뒤에도 기록되므로 따로 알린다.
resource capReached 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = {
  name: 'alert-law-daily-cap'
  location: location
  tags: tags
  properties: {
    description: 'Log Analytics 일일 상한 도달로 수집 중지. 다음 재설정까지 다른 경보가 울리지 않는다'
    severity: 2
    enabled: true
    scopes: [ lawId ]
    windowSize: 'PT15M'
    evaluationFrequency: 'PT15M'
    criteria: {
      allOf: [
        {
          query: '_LogOperation | where Category =~ "Ingestion" | where Detail contains "OverQuota"'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
        }
      ]
    }
    actions: { actionGroups: hasEmail ? [ group.id ] : [] }
  }
}

// 권한 매트릭스(worker-data-grants.json)에서 빠진 칸은 워커가 그 데이터에 처음 닿을 때만 403으로 드러난다.
// 테이블이 아직 없을 수 있어 union isfuzzy=true로 묶는다. Service Bus·Sandbox 거부와 Blob 읽기 로그는 보지 않는다.
var worker403Query = 'let ids = dynamic(${string(workerPrincipalIds)}); let assess = \'${assessPrincipalId}\'; union isfuzzy=true (CDBDataPlaneRequests | where StatusCode == 403 | extend who = tostring(AadPrincipalId) | where who in (ids) | project TimeGenerated, svc = \'cosmos\', who, op = OperationName), (AZKVAuditLogs | where HttpStatusCode == 403 | extend who = tostring(coalesce(Identity.claim.oid, Identity.claim[\'http://schemas.microsoft.com/identity/claims/objectidentifier\'])) | where who in (ids) | project TimeGenerated, svc = \'keyvault\', who, op = OperationName), (StorageBlobLogs | where StatusCode == \'403\' | extend who = tostring(RequesterObjectId) | where who in (ids) | where not(who == assess and OperationName == \'DeleteBlob\') | project TimeGenerated, svc = \'blob\', who, op = OperationName), (AzureDiagnostics | where ResourceProvider == \'MICROSOFT.COGNITIVESERVICES\' and Category == \'RequestResponse\' and resultSignature_d == 403 | extend who = tostring(parse_json(properties_s).objectId) | where who in (ids) | project TimeGenerated, svc = \'foundry\', who, op = OperationName)'

resource worker403 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = if (!empty(workerPrincipalIds)) {
  name: 'alert-worker-data-403'
  location: location
  tags: tags
  properties: {
    description: '워커 관리 ID의 Cosmos·Key Vault·Blob 쓰기/삭제·Foundry 403(agent-assess Blob 삭제 403 제외). 권한 매트릭스 누락 신호'
    severity: 2
    enabled: true
    scopes: [ lawId ]
    windowSize: 'PT15M'
    evaluationFrequency: 'PT15M'
    criteria: {
      allOf: [
        {
          query: worker403Query
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
        }
      ]
    }
    actions: { actionGroups: hasEmail ? [ group.id ] : [] }
  }
}

resource workbook 'Microsoft.Insights/workbooks@2023-06-01' = {
  name: guid(resourceGroup().id, 'ops-workbook')
  location: location
  tags: tags
  kind: 'shared'
  properties: {
    displayName: '대출 여정 운영 지표(합성 데이터 기준)'
    category: 'workbook'
    sourceId: lawId
    serializedData: loadTextContent('ops-workbook.json')
  }
}

output workbookId string = workbook.id
// Service Bus DLQ 경보가 같은 수신자에게 보냅니다. 이메일이 없으면 빈 값입니다.
output actionGroupId string = hasEmail ? group.id : ''
