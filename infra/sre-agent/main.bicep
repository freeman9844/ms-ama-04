// Azure SRE Agent 진입점(구독 범위). 본 환경(rg-<env>)과 분리된 rg-<env>-sre에 에이전트를 만들고,
// 본 환경 리소스 그룹에는 읽기 역할만 줍니다. `python -m ops sre up|check|down`이 이 파일을 배포·점검·삭제합니다.
// azd 증분 배포는 끈 리소스를 지우지 않으므로 별도 리소스 그룹으로 두어 그룹 삭제 한 번으로 과금을 멈춥니다.
targetScope = 'subscription'

@minLength(3)
@maxLength(12)
@description('azd 환경 이름(본 환경과 같은 값).')
param environmentName string

@description('에이전트 리전. SRE Agent 지원 리전이어야 합니다.')
param location string = 'koreacentral'

@description('조사 대상(본 환경) 리소스 그룹.')
param targetResourceGroupName string = 'rg-${environmentName}'

@description('연결할 본 환경 App Insights 이름.')
param appInsightsName string = 'appi-${environmentName}'

@description('연결할 본 환경 Log Analytics 작업 영역 이름.')
param logAnalyticsName string = 'log-${environmentName}'

@description('SRE Agent Administrator 역할을 받을 운영자(배포자) Entra 객체 ID.')
param operatorPrincipalId string

@allowed([ 'Low', 'High' ])
@description('Low = 읽기 전용(Reader + Log Analytics Reader). High면 대상 그룹에 Contributor를 줍니다.')
param accessLevel string = 'Low'

@allowed([ 'Review', 'Autonomous' ])
@description('Review = 조치 전에 사람 승인.')
param actionMode string = 'Review'

@minValue(500)
@description('월 사용량(active flow) 상한, AAU. 최솟값 500 = $50. 상시 비용(시간당 4 AAU)과는 별개입니다.')
param monthlyAgentUnitLimit int = 500

var tags = {
  'azd-env-name': environmentName
  project: 'ama-cashflow-lending'
  component: 'sre-agent'
  Control: 'Yes'
}
var agentName = 'sre-${environmentName}'

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: 'rg-${environmentName}-sre'
  location: location
  tags: tags
}

module identity 'modules/identity.bicep' = {
  name: 'sre-identity-${environmentName}'
  scope: rg
  params: {
    name: 'id-${agentName}'
    location: location
    tags: tags
  }
}

// 에이전트가 처음 뜰 때 대상 그룹을 스캔하므로 UAMI 역할을 먼저 줍니다.
module identityTargetRoles 'modules/target-roles.bicep' = {
  name: 'sre-roles-uami-${environmentName}'
  scope: resourceGroup(targetResourceGroupName)
  params: {
    principalId: identity.outputs.principalId
    accessLevel: accessLevel
  }
}

module agent 'modules/agent.bicep' = {
  name: 'sre-agent-${environmentName}'
  scope: rg
  params: {
    agentName: agentName
    location: location
    tags: tags
    identityId: identity.outputs.id
    identityPrincipalId: identity.outputs.principalId
    operatorPrincipalId: operatorPrincipalId
    targetResourceGroupName: targetResourceGroupName
    appInsightsName: appInsightsName
    logAnalyticsName: logAnalyticsName
    accessLevel: accessLevel
    actionMode: actionMode
    monthlyAgentUnitLimit: monthlyAgentUnitLimit
  }
  dependsOn: [ identityTargetRoles ]
}

// 커넥터(App Insights·Log Analytics) 질의는 시스템 할당 ID로 나갑니다.
module systemTargetRoles 'modules/target-roles.bicep' = {
  name: 'sre-roles-smi-${environmentName}'
  scope: resourceGroup(targetResourceGroupName)
  params: {
    principalId: agent.outputs.systemPrincipalId
    accessLevel: accessLevel
  }
}

output SRE_AGENT_RESOURCE_GROUP string = rg.name
output SRE_AGENT_NAME string = agent.outputs.name
output SRE_AGENT_ID string = agent.outputs.id
output SRE_AGENT_ENDPOINT string = agent.outputs.endpoint
output SRE_AGENT_PORTAL_URL string = 'https://sre.azure.com/#/agent/${subscription().subscriptionId}/${rg.name}/${agent.outputs.name}'
output SRE_AGENT_PRINCIPAL_IDS array = [ identity.outputs.principalId, agent.outputs.systemPrincipalId ]
