// Foundry 프로젝트 → APIM 게이트웨이 연결(에이전트마다 하나). 키는 APIM 구독 키를 배포 시점에 읽어 연결에만 넣습니다.
// 에이전트 정의의 모델을 '<연결>/<배포>'로 쓰면 Agent Service가 이 연결로 APIM을 부릅니다.
param accountName string
param projectName string
@description('APIM 이름. 모듈 출력으로 넘겨 APIM 구독 생성 뒤에 실행되게 합니다.')
param apimName string
param connections array
@description('Responses API 연결(<이름>-v1)을 추가로 만들 게이트웨이. 원래 연결과 같은 APIM 구독 키(같은 TPM)를 씁니다.')
param responsesConnections array = []
@description('ApiManagement(기본). Task 4 관문 1이 실패하면 ModelGateway로 바꿉니다.')
param category string = 'ApiManagement'
param modelDeployments array

// OpenAI 채팅 배포 전부와 gateway: true로 표시한 비 OpenAI 배포(분석 후보 MAI)를 연결에 노출합니다.
// Decision 모델과 임베딩(embedding: true)은 게이트웨이를 거치지 않습니다.
var models = string(map(filter(modelDeployments, d => (d.format == 'OpenAI' || (d.?gateway ?? false)) && !(d.?embedding ?? false)), d => {
  name: d.name
  properties: { model: { name: d.name, version: d.version, format: d.format } }
}))

resource account 'Microsoft.CognitiveServices/accounts@2025-04-01-preview' existing = {
  name: accountName
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-04-01-preview' existing = {
  parent: account
  name: projectName
}

// 같은 프로젝트에 연결 PUT을 동시에 보내면 409가 나므로 하나씩 만듭니다.
@batchSize(1)
resource connection 'Microsoft.CognitiveServices/accounts/projects/connections@2025-04-01-preview' = [for c in connections: {
  parent: project
  name: c
  properties: {
    category: category
    target: 'https://${apimName}.azure-api.net/openai'
    authType: 'ApiKey'
    isSharedToAll: true
    credentials: {
      key: listSecrets(resourceId('Microsoft.ApiManagement/service/subscriptions', apimName, c), '2024-05-01').primaryKey
    }
    metadata: {
      deploymentInPath: 'true'
      inferenceAPIVersion: '2025-04-01-preview'
      models: models
    }
  }
}]

// Responses 연결: Agent Service가 {target}/responses로 부르고 모델 이름은 본문 model에 넣습니다(APIM /openai/v1/responses).
@batchSize(1)
resource responsesConnection 'Microsoft.CognitiveServices/accounts/projects/connections@2025-04-01-preview' = [for c in responsesConnections: {
  parent: project
  name: '${c}-v1'
  properties: {
    category: category
    target: 'https://${apimName}.azure-api.net/openai/v1'
    authType: 'ApiKey'
    isSharedToAll: true
    credentials: {
      key: listSecrets(resourceId('Microsoft.ApiManagement/service/subscriptions', apimName, c), '2024-05-01').primaryKey
    }
    metadata: {
      deploymentInPath: 'false'
      upstreamSurface: 'responses'
      models: models
    }
  }
  dependsOn: [ connection ]
}]
