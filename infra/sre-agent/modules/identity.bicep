// SRE Agent 사용자 할당 관리 ID. 지식 그래프 스캔과 조치(action)에 씁니다.
param name string
param location string
param tags object

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: name
  location: location
  tags: tags
}

output id string = identity.id
output principalId string = identity.properties.principalId
