// 분석 에이전트 코드 실행용 Container Apps Sandbox Group(프리뷰). 환경에 묶지 않습니다: 환경 연결은 Express 환경만
// 받으므로(cae-int는 Consumption 워크로드 프로필이라 AdcEnvironmentNotExpress) 한 번 묶으면 바꾸거나 풀 수 없습니다.
// ARM 리소스(2026-07-01)에는 환경 ID만 있고(관리 ID·서브넷·egress 속성 없음), egress 정책·유휴 일시정지·자동 삭제는 sandbox마다 데이터 평면
// (api-version 2026-09-01-preview, src/agents/sandbox.py)에서 정합니다. 생성 요청에 egress 전면 차단(Deny·Full·Enforced)과
// autoDeletePolicy를 싣고, 돌려받은 정책이 차단이 아니면 sandbox를 지우고 코드를 실행하지 않습니다(fail closed).
// 워커·job-wake(역할별 ID)와 평가 Job만 sandbox를 만들고 실행할 수 있습니다(SandboxGroup Data Owner).
param name string
param location string
param tags object
@description('[{ principalId, roleId, principalType }] 그룹 범위 역할')
param roleAssignments array = []

resource group 'Microsoft.App/sandboxGroups@2026-07-01' = {
  name: name
  location: location
  tags: tags
  properties: {}
}

resource ra 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for a in roleAssignments: {
  scope: group
  name: guid(group.id, a.principalId, a.roleId)
  properties: {
    principalId: a.principalId
    principalType: a.principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', a.roleId)
  }
}]

output name string = group.name
