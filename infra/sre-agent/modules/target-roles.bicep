// 조사 대상 리소스 그룹 역할: Reader + Log Analytics Reader(항상), Contributor(High일 때만).
// rg-<env>-sre를 지워도 이 할당은 남으므로 `ops sre down`이 먼저 지웁니다.
param principalId string
@allowed([ 'Low', 'High' ])
param accessLevel string

var roles = union([
  'acdd72a7-3385-48ef-bd42-f606fba81ae7' // Reader
  '73c42c96-874c-492b-b04d-ab87d138a893' // Log Analytics Reader
], accessLevel == 'High' ? [ 'b24988ac-6180-42a0-ab88-20f7382dd24c' ] : []) // Contributor

resource assignments 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for roleId in roles: {
  name: guid(resourceGroup().id, principalId, roleId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}]
