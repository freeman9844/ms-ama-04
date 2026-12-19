// job-wake: 매분 python -m runtime wake(만료 타이머·outbox 재발행·동의 명령)를 1회 실행하는 예약 Job.
// ops는 ARM jobs/<job>/start로 args만 바꿔(outbox-pending, cutover [--dry-run]) 1회 실행합니다.
// Service Bus가 꺼져도(pause) 동의 타이머·명령은 직접 처리하므로 Job은 늘 둡니다. pause 펜스(R22) 동안에도
// 버스 없이 돌아 철회·동의 타이머를 신청 outbox에만 남깁니다(envVars SERVICEBUS_ENABLED=false).
// image가 비면 MCR Python 자리표시 이미지로 만들고, ops deploy runtime이 ACR 이미지로 갱신합니다.
param name string
param location string
param tags object
param environmentId string
param identityId string
param identityClientId string
param registryServer string
param image string = ''
@description('[{ name, value }] 일반 환경 변수')
param envVars array = []

var placeholder = empty(image)

resource job 'Microsoft.App/jobs@2025-01-01' = {
  name: name
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identityId}': {} }
  }
  properties: {
    environmentId: environmentId
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Schedule'
      // 실패한 실행은 다시 돌리지 않고 다음 분 실행이 이어받습니다.
      replicaTimeout: 300
      replicaRetryLimit: 0
      scheduleTriggerConfig: {
        cronExpression: '* * * * *'
        parallelism: 1
        replicaCompletionCount: 1
      }
      registries: placeholder ? [] : [ { server: registryServer, identity: identityId } ]
    }
    template: {
      containers: [
        {
          name: 'wake'
          image: placeholder ? 'mcr.microsoft.com/azurelinux/base/python:3.12' : image
          // 이미지 CMD만 있고 PATH의 python은 venv가 아니므로 venv 인터프리터를 직접 부릅니다(src/runtime/Dockerfile).
          command: placeholder ? [ 'python3', '-c', 'print("runtime image not deployed: python -m ops deploy runtime")' ] : [ '/opt/venv/bin/python', '-m', 'runtime' ]
          args: placeholder ? null : [ 'wake' ]
          env: concat([
            { name: 'AZURE_CLIENT_ID', value: identityClientId }
            { name: 'PYTHONUNBUFFERED', value: '1' }
          ], envVars)
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
        }
      ]
    }
  }
}

output name string = job.name
