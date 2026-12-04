// SRE Agent 본체: 에이전트 자체 텔레메트리(LAW·App Insights), 에이전트, 본 환경 커넥터, 관리자 역할.
// 리소스 형식과 속성은 공식 템플릿(microsoft/sre-agent sreagent-templates/bicep)을 따릅니다.
param agentName string
param location string
param tags object
param identityId string
param identityPrincipalId string
param operatorPrincipalId string
param targetResourceGroupName string
param appInsightsName string
param logAnalyticsName string
param accessLevel string
param actionMode string
param monthlyAgentUnitLimit int

var monitoringReaderRoleId = '43d0d8ad-25c7-4714-9337-8ba259a9fe05'
var sreAgentAdminRoleId = 'e79298df-d852-4c6d-84f9-5d13249d1e55'

// 에이전트 자체 텔레메트리. 본 환경 App Insights는 로컬 인증을 꺼 두어(DisableLocalAuth) 따로 만듭니다.
resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-${agentName}'
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

resource agentAppi 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-${agentName}'
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    Request_Source: 'SreAgent'
    WorkspaceResourceId: law.id
  }
}

resource targetAppi 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appInsightsName
  scope: resourceGroup(targetResourceGroupName)
}

resource targetLaw 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: logAnalyticsName
  scope: resourceGroup(targetResourceGroupName)
}

resource monitoringReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(resourceGroup().id, identityPrincipalId, monitoringReaderRoleId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', monitoringReaderRoleId)
    principalId: identityPrincipalId
    principalType: 'ServicePrincipal'
  }
}

#disable-next-line BCP081
resource agent 'Microsoft.App/agents@2025-05-01-preview' = {
  name: agentName
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned, UserAssigned'
    userAssignedIdentities: { '${identityId}': {} }
  }
  properties: {
    knowledgeGraphConfiguration: {
      identity: identityId
      managedResources: [ subscriptionResourceId('Microsoft.Resources/resourceGroups', targetResourceGroupName) ]
    }
    actionConfiguration: {
      accessLevel: accessLevel
      identity: identityId
      mode: actionMode
    }
    logConfiguration: {
      applicationInsightsConfiguration: {
        appId: agentAppi.properties.AppId
        connectionString: agentAppi.properties.ConnectionString
        applicationInsightsResourceId: agentAppi.id
      }
    }
    upgradeChannel: 'Preview'
    monthlyAgentUnitLimit: monthlyAgentUnitLimit
    defaultModel: {
      provider: 'MicrosoftFoundry'
      name: 'Automatic'
    }
    experimentalSettings: {
      EnableWorkspaceTools: true
      EnableHttpTriggers: true
      EnableV2AgentLoop: true
    }
  }
  dependsOn: [ monitoringReader ]
}

// 커넥터는 동시에 쓰면 충돌하므로 하나씩 만듭니다.
#disable-next-line BCP081
resource appInsightsConnector 'Microsoft.App/agents/connectors@2025-05-01-preview' = {
  parent: agent
  name: 'appinsights-${appInsightsName}'
  properties: {
    dataConnectorType: 'AppInsights'
    dataSource: targetAppi.id
    extendedProperties: {
      armResourceId: targetAppi.id
      resource: { name: appInsightsName }
      appId: targetAppi.properties.AppId
    }
    identity: 'system'
  }
}

#disable-next-line BCP081
resource logAnalyticsConnector 'Microsoft.App/agents/connectors@2025-05-01-preview' = {
  parent: agent
  name: 'loganalytics-${logAnalyticsName}'
  properties: {
    dataConnectorType: 'LogAnalytics'
    dataSource: targetLaw.id
    extendedProperties: {
      armResourceId: targetLaw.id
      resource: { name: logAnalyticsName }
    }
    identity: 'system'
  }
  dependsOn: [ appInsightsConnector ]
}

resource operatorAdmin 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(agent.id, operatorPrincipalId, sreAgentAdminRoleId)
  scope: agent
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', sreAgentAdminRoleId)
    principalId: operatorPrincipalId
    principalType: 'User'
  }
}

output name string = agent.name
output id string = agent.id
#disable-next-line BCP053
output endpoint string = agent.properties.agentEndpoint
output systemPrincipalId string = agent.identity.principalId
