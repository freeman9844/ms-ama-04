// Service Bus 워커 Container App(인그레스 없음). 같은 런타임 이미지를 역할 인수(args)만 바꿔 띄웁니다.
// KEDA azure-servicebus 규칙으로 0에서 깨어나고, 큐가 비면 0으로 줄어듭니다.
// 스케일 규칙은 KEDA 전용 ID(Data Owner, 큐 런타임 지표 읽기)로 인증하고, 그 ID는 컨테이너에 토큰을 주지 않습니다.
// image가 비면 MCR Python 자리표시 이미지로 만들고(규칙 없음), ops deploy runtime이 ACR 이미지로 갱신합니다.
param name string
param location string
param tags object
param environmentId string
@description('역할별 워커 실행 ID. ACR pull, worker-data-grants.json의 데이터 권한, 역할이 쓰는 Service Bus 엔터티 권한만 가집니다.')
param identityId string
param identityClientId string
@description('KEDA 스케일러 전용 ID(Service Bus Data Owner). 스케일 규칙에만 씁니다.')
param kedaIdentityId string
param registryServer string
param image string = ''
@description('python -m runtime <role>')
param role string
@description('[{ name, value }] 일반 환경 변수')
param envVars array = []
param cpu string = '0.5'
param memory string = '1Gi'
param maxReplicas int
@description('false면 스케일 규칙을 두지 않습니다(Service Bus pause).')
param scaleEnabled bool
param serviceBusName string
@description('레플리카 하나가 맡을 대기 메시지 수(KEDA messageCount)')
param messageCount int
@description('[{ queue } | { topic, subscription }] 깨울 원천. 규칙 순서는 배열 순서와 같습니다.')
param sources array

var placeholder = empty(image)
var rules = [for s in sources: {
  name: toLower(replace(s.?queue ?? '${s.?topic}-${s.?subscription}', '.', '-'))
  custom: {
    type: 'azure-servicebus'
    metadata: union({ namespace: serviceBusName, messageCount: string(messageCount) }, contains(s, 'queue') ? { queueName: s.queue } : { topicName: s.?topic, subscriptionName: s.?subscription })
    identity: kedaIdentityId
  }
}]

resource app 'Microsoft.App/containerApps@2025-01-01' = {
  name: name
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identityId}': {}
      '${kedaIdentityId}': {}
    }
  }
  properties: {
    environmentId: environmentId
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      registries: placeholder ? [] : [ { server: registryServer, identity: identityId } ]
      // KEDA ID는 컨테이너 안에서 토큰을 얻을 수 없게 합니다(스케일러만 사용).
      identitySettings: [ { identity: kedaIdentityId, lifecycle: 'None' } ]
    }
    template: {
      // 처리 중 메시지를 마치고 잠금을 정리할 시간(축소·배포 시 SIGTERM 뒤 최대 5분).
      terminationGracePeriodSeconds: 300
      containers: [
        {
          name: role
          image: placeholder ? 'mcr.microsoft.com/azurelinux/base/python:3.12' : image
          command: placeholder ? [ 'python3', '-c', 'import time; time.sleep(10**9)' ] : [ '/opt/venv/bin/python', '-m', 'runtime' ]
          args: placeholder ? null : [ role ]
          env: concat([ { name: 'AZURE_CLIENT_ID', value: identityClientId } ], envVars)
          resources: {
            cpu: json(cpu)
            memory: memory
          }
        }
      ]
      scale: {
        minReplicas: 0
        maxReplicas: maxReplicas
        rules: scaleEnabled && !placeholder ? rules : []
      }
    }
  }
}

output name string = app.name
