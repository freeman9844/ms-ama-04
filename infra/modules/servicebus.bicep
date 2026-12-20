// Service Bus Premium(Private Endpoint는 Premium만 지원). 월 약 $677이므로 쓰지 않을 때는 pause(삭제)합니다.
param name string
param location string
param tags object
param peSubnetId string
param zoneId string
param topics array
@description('[{ name, sessions, maxKb? }] 워커 큐. sessions는 세션 큐(같은 키 순서 처리), maxKb는 최대 메시지 크기(KB).')
param queues array = []
@description('[{ topic, name }] 세션 구독. subject(label)가 토픽 이름과 같은 메시지만 받습니다.')
param subscriptions array = []
@description('[{ principalId, roleId, principalType }] 네임스페이스 범위')
param roleAssignments array = []
@description('[{ principalId, roleId, principalType, queue } | { ..., topic } | { ..., topic, subscription }] 엔터티 범위')
param entityRoleAssignments array = []
param lawId string
@description('DLQ 경보를 보낼 Action Group ID. 비면 포털 경보만 남깁니다.')
param actionGroupId string = ''

resource sb 'Microsoft.ServiceBus/namespaces@2024-01-01' = {
  name: name
  location: location
  tags: tags
  sku: { name: 'Premium', tier: 'Premium', capacity: 1 }
  properties: {
    disableLocalAuth: true
    publicNetworkAccess: 'Disabled'
    minimumTlsVersion: '1.2'
  }
}

resource networkRules 'Microsoft.ServiceBus/namespaces/networkRuleSets@2024-01-01' = {
  parent: sb
  name: 'default'
  properties: {
    publicNetworkAccess: 'Disabled'
    defaultAction: 'Deny'
    trustedServiceAccessEnabled: false
    ipRules: []
    virtualNetworkRules: []
  }
}

// 중복 감지: 같은 MessageId 재발행(재시도)을 10분 동안 무시해 이벤트 소비를 멱등하게 돕습니다.
resource topicResources 'Microsoft.ServiceBus/namespaces/topics@2024-01-01' = [for t in topics: {
  parent: sb
  name: t
  properties: {
    defaultMessageTimeToLive: 'P14D'
    requiresDuplicateDetection: true
    duplicateDetectionHistoryTimeWindow: 'PT10M'
  }
}]

// 워커 큐. 중복 감지 1시간: outbox 재발행·재시도로 같은 MessageId가 다시 와도 한 번만 처리합니다.
// 잠금 5분은 워커 처리 시간을 덮고, 10번 실패하면 DLQ로 갑니다(아래 경보).
// Premium 기본 최대 메시지는 1MB입니다. 분석 결과(step_done)·자료 묶음이 실리는 큐는 maxKb로 늘립니다.
resource queueResources 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' = [for q in queues: {
  parent: sb
  name: q.name
  properties: union({
    requiresSession: q.sessions
    lockDuration: 'PT5M'
    maxDeliveryCount: 10
    defaultMessageTimeToLive: 'P14D'
    requiresDuplicateDetection: true
    duplicateDetectionHistoryTimeWindow: 'PT1H'
    deadLetteringOnMessageExpiration: true
  }, contains(q, 'maxKb') ? { maxMessageSizeInKilobytes: q.maxKb } : {})
}]

resource subscriptionResources 'Microsoft.ServiceBus/namespaces/topics/subscriptions@2024-01-01' = [for s in subscriptions: {
  name: '${name}/${s.topic}/${s.name}'
  properties: {
    requiresSession: true
    lockDuration: 'PT5M'
    maxDeliveryCount: 5
    deadLetteringOnMessageExpiration: true
  }
  dependsOn: [ topicResources ]
}]

// $Default PUT은 구독 생성 시 자동 생기는 1=1(전체 수신) 규칙을 없애는 용도입니다(실측: 200이지만 규칙은 남지 않음).
// 실제 필터는 이름이 다른 subject-label 규칙이며, 그것만 남아 subject(label) 없는 메시지(스모크)는 받지 않습니다.
resource defaultRules 'Microsoft.ServiceBus/namespaces/topics/subscriptions/rules@2024-01-01' = [for (s, i) in subscriptions: {
  parent: subscriptionResources[i]
  name: '$Default'
  properties: {
    filterType: 'CorrelationFilter'
    correlationFilter: { label: s.topic }
  }
}]

resource subscriptionRules 'Microsoft.ServiceBus/namespaces/topics/subscriptions/rules@2024-01-01' = [for (s, i) in subscriptions: {
  parent: subscriptionResources[i]
  name: 'subject-label'
  properties: {
    filterType: 'CorrelationFilter'
    correlationFilter: { label: s.topic }
  }
  dependsOn: [ defaultRules ]
}]

resource toLaw 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-law'
  scope: sb
  properties: {
    workspaceId: lawId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [ { categoryGroup: 'allLogs', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

module pe 'pe.bicep' = {
  name: 'pe-${name}'
  params: {
    name: 'pe-${name}-namespace'
    location: location
    tags: tags
    subnetId: peSubnetId
    targetId: sb.id
    groupId: 'namespace'
    zoneIds: [ zoneId ]
  }
}

resource ra 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for a in roleAssignments: {
  scope: sb
  name: guid(sb.id, a.principalId, a.roleId)
  properties: {
    principalId: a.principalId
    principalType: a.principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', a.roleId)
  }
}]

// 엔터티 범위 권한. 워커 역할이 쓰는 큐·토픽·구독에만 줍니다.
var queueGrants = filter(entityRoleAssignments, a => contains(a, 'queue'))
var topicGrants = filter(entityRoleAssignments, a => contains(a, 'topic') && !contains(a, 'subscription'))
var subscriptionGrants = filter(entityRoleAssignments, a => contains(a, 'subscription'))

resource grantQueues 'Microsoft.ServiceBus/namespaces/queues@2024-01-01' existing = [for a in queueGrants: {
  parent: sb
  name: a.queue
}]

resource queueRa 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in queueGrants: {
  scope: grantQueues[i]
  name: guid(sb.id, 'queues', a.queue, a.principalId, a.roleId)
  properties: {
    principalId: a.principalId
    principalType: a.principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', a.roleId)
  }
  dependsOn: [ queueResources ]
}]

resource grantTopics 'Microsoft.ServiceBus/namespaces/topics@2024-01-01' existing = [for a in topicGrants: {
  parent: sb
  name: a.topic
}]

resource topicRa 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in topicGrants: {
  scope: grantTopics[i]
  name: guid(sb.id, 'topics', a.topic, a.principalId, a.roleId)
  properties: {
    principalId: a.principalId
    principalType: a.principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', a.roleId)
  }
  dependsOn: [ topicResources ]
}]

resource grantSubscriptions 'Microsoft.ServiceBus/namespaces/topics/subscriptions@2024-01-01' existing = [for a in subscriptionGrants: {
  name: '${name}/${a.topic}/${a.subscription}'
}]

resource subscriptionRa 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in subscriptionGrants: {
  scope: grantSubscriptions[i]
  name: guid(sb.id, 'subscriptions', a.topic, a.subscription, a.principalId, a.roleId)
  properties: {
    principalId: a.principalId
    principalType: a.principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', a.roleId)
  }
  dependsOn: [ subscriptionResources ]
}]

// DLQ에 메시지가 하나라도 쌓이면 경보합니다(네임스페이스 전체 최대값). pause가 네임스페이스와 함께 지웁니다.
resource deadLetterAlert 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-sb-deadletter'
  location: 'global'
  tags: tags
  properties: {
    description: 'Service Bus 배달 못 한 메시지(DLQ)가 생겼습니다. 큐별 DLQ를 확인하세요.'
    severity: 2
    enabled: true
    scopes: [ sb.id ]
    evaluationFrequency: 'PT1M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'deadlettered'
          metricNamespace: 'Microsoft.ServiceBus/namespaces'
          metricName: 'DeadletteredMessages'
          operator: 'GreaterThan'
          threshold: 0
          timeAggregation: 'Maximum'
        }
      ]
    }
    autoMitigate: true
    actions: empty(actionGroupId) ? [] : [ { actionGroupId: actionGroupId } ]
  }
}