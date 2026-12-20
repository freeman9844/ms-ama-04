// 운영 지표: Workbook, 경보 4개(에이전트 단계 실패율, Policy 서킷 open, 게이트웨이 429 비율, 함수 실패)와 일일 상한 도달 경보, Foundry 프로젝트 → App Insights 트레이스 연결.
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
