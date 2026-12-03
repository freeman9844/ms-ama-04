// 리소스 그룹 범위 역할 부여(리소스 하나가 아니라 그룹 전체를 읽어야 하는 경우, 예: 시스템 상태 화면).
@description('[{ principalId, roleId, principalType }]')
param roleAssignments array

resource ra 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for a in roleAssignments: {
  name: guid(resourceGroup().id, a.principalId, a.roleId)
  properties: {
    principalId: a.principalId
    principalType: a.principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', a.roleId)
  }
}]
