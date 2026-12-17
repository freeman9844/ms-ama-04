// AI 게이트웨이: VNet 내부 모드 API Management(Developer). 공인 IP·인터넷 인바운드 없음.
// LLM 요청·응답 본문은 로그에 남기지 않습니다(진단 body bytes 0).
param name string
param location string
param tags object
param subnetId string
param aiAccountName string
param appiName string
@secure()
param appiConnectionString string
param lawId string
param dnsZoneName string = 'azure-api.net'
@description('decision API를 부를 수 있는 관리 ID의 클라이언트 ID(appid 클레임).')
param allowedAppIds array
@description('에이전트별 제품·구독. [{ name, tpm }]')
param gateways array

var cognitiveUser = 'a97b65f3-24c7-4388-baec-2e87135dc908'
var metricsPublisher = '3913510d-42f4-4e42-8a64-420c390055eb'

resource account 'Microsoft.CognitiveServices/accounts@2025-04-01-preview' existing = {
  name: aiAccountName
}

resource appi 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appiName
}

resource zone 'Microsoft.Network/privateDnsZones@2024-06-01' existing = {
  name: dnsZoneName
}

resource apim 'Microsoft.ApiManagement/service@2024-05-01' = {
  name: name
  location: location
  tags: tags
  sku: { name: 'Developer', capacity: 1 }
  identity: { type: 'SystemAssigned' }
  properties: {
    publisherEmail: 'noreply@example.com'
    publisherName: 'AMA Lending Demo'
    virtualNetworkType: 'Internal'
    virtualNetworkConfiguration: { subnetResourceId: subnetId }
  }
}

// 백엔드 호출은 APIM 관리 ID(Entra)로만 합니다. 계정 키는 쓰지 않습니다.
resource aiRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(account.id, apim.id, cognitiveUser)
  scope: account
  properties: {
    principalId: apim.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', cognitiveUser)
  }
}

resource appiRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(appi.id, apim.id, metricsPublisher)
  scope: appi
  properties: {
    principalId: apim.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', metricsPublisher)
  }
}

resource logger 'Microsoft.ApiManagement/service/loggers@2024-05-01' = {
  parent: apim
  name: 'appi'
  properties: {
    loggerType: 'applicationInsights'
    resourceId: appi.id
    credentials: {
      connectionString: appiConnectionString
      identityClientId: 'SystemAssigned'
    }
  }
  dependsOn: [ appiRole ]
}

// llm-emit-token-metric·emit-metric은 metrics=true여야 Application Insights로 갑니다.
resource diagnostic 'Microsoft.ApiManagement/service/diagnostics@2024-05-01' = {
  parent: apim
  name: 'applicationinsights'
  properties: {
    loggerId: logger.id
    alwaysLog: 'allErrors'
    metrics: true
    sampling: { samplingType: 'fixed', percentage: 100 }
    frontend: {
      request: { body: { bytes: 0 } }
      response: { body: { bytes: 0 } }
    }
    backend: {
      request: { body: { bytes: 0 } }
      response: { body: { bytes: 0 } }
    }
  }
}

// ApiManagementGatewayLogs는 azuremonitor 진단이 있어야 채워집니다. 헤더·본문은 남기지 않습니다.
resource azmonLogger 'Microsoft.ApiManagement/service/loggers@2024-05-01' = {
  parent: apim
  name: 'azuremonitor'
  properties: {
    loggerType: 'azureMonitor'
    isBuffered: true
  }
}

resource azmonDiagnostic 'Microsoft.ApiManagement/service/diagnostics@2024-05-01' = {
  parent: apim
  name: 'azuremonitor'
  properties: {
    loggerId: azmonLogger.id
    logClientIp: false
    verbosity: 'information'
    sampling: { samplingType: 'fixed', percentage: 100 }
    frontend: {
      request: { headers: [], body: { bytes: 0 } }
      response: { headers: [], body: { bytes: 0 } }
    }
    backend: {
      request: { headers: [], body: { bytes: 0 } }
      response: { headers: [], body: { bytes: 0 } }
    }
  }
  dependsOn: [ toLaw ]
}

resource toLaw 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-law'
  scope: apim
  properties: {
    workspaceId: lawId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [ { categoryGroup: 'allLogs', enabled: true } ]
  }
}

// 내부 모드는 DNS를 만들어 주지 않습니다. 게이트웨이 호스트만 사설 IP로 등록합니다.
resource gatewayRecord 'Microsoft.Network/privateDnsZones/A@2024-06-01' = {
  parent: zone
  name: name
  properties: {
    ttl: 300
    aRecords: [ { ipv4Address: apim.properties.privateIPAddresses[0] } ]
  }
}

// ── 백엔드 ──────────────────────────────────────────────────────────────
resource openaiBackend 'Microsoft.ApiManagement/service/backends@2024-05-01' = {
  parent: apim
  name: 'foundry-openai'
  properties: {
    protocol: 'http'
    url: 'https://${aiAccountName}.openai.azure.com/openai'
  }
}

resource decisionBackend 'Microsoft.ApiManagement/service/backends@2024-05-01' = {
  parent: apim
  name: 'foundry-decision'
  properties: {
    protocol: 'http'
    url: 'https://${aiAccountName}.services.ai.azure.com'
  }
}

// llm-content-safety가 부르는 Content Safety. 백엔드 자격 증명의 managedIdentity는 타입 정의에 아직 없습니다.
resource safetyBackend 'Microsoft.ApiManagement/service/backends@2024-05-01' = {
  parent: apim
  name: 'content-safety'
  properties: {
    protocol: 'http'
    url: 'https://${aiAccountName}.cognitiveservices.azure.com'
    credentials: {
      #disable-next-line BCP037
      managedIdentity: { resource: 'https://cognitiveservices.azure.com' }
    }
  }
}

// ── 정책 ────────────────────────────────────────────────────────────────
// 순서: 제품 확인 → 프롬프트 길이 계산 → 콘텐츠 안전(프롬프트 차단) → 제품 정책(<base/>: 에이전트별 TPM) → MI 인증 → 토큰 지표.
// 제품 없는 구독(기본 master·전체 API 범위 구독)은 제품 TPM 정책을 거치지 않으므로 403으로 막습니다.
// Prompt Shields 10,000자 한도 — 넘는 프롬프트는 범주 검사만(모델 배포 기본 콘텐츠 필터 DefaultV2가 탈옥 검사를 이어서 함).
// 길이는 모든 역할(system 포함)의 messages[*].content 합계로, Prompt Shields가 받는 길이의 상한입니다.
// Responses 요청(/v1/responses)은 instructions + input(문자열 또는 항목 배열의 content, 도구 결과는 output)으로 셉니다.
// 정책 식은 XML 속성 안에 있으므로 &&를 쓰지 않습니다(?. 연산자로 대신함).
// 범주 검사도 요청 전체 길이 한도가 있어 넘으면 403 "Request is too large to perform content-safety check."로 막습니다
// (2026-12-06 실측: 합계 64,009자 통과, 65,546자 차단). 그래서 60,000자를 넘으면 APIM 검사를 건너뛰고 DefaultV2에 맡깁니다.
// 연결이 보내는 구독 키(api-key)는 백엔드로 넘기지 않습니다.
var openaiPolicy = '''
<policies>
  <inbound>
    <choose>
      <when condition="@(context.Product == null)">
        <return-response>
          <set-status code="403" reason="Forbidden" />
          <set-header name="Content-Type" exists-action="override">
            <value>application/json</value>
          </set-header>
          <set-body>{"error":{"code":"ProductSubscriptionRequired","message":"Use a gw-* product subscription key."}}</set-body>
        </return-response>
      </when>
    </choose>
    <set-variable name="promptChars" value='@{
      try {
        var body = context.Request.Body.As<JObject>(preserveContent: true);
        var total = 0;
        var instructions = body["instructions"];
        if (instructions?.Type == JTokenType.String) { total += ((string)instructions).Length; }
        var input = body["input"];
        if (input?.Type == JTokenType.String) { total += ((string)input).Length; }
        var messages = (body["messages"] as JArray) ?? (input as JArray);
        if (messages == null) { return total; }
        foreach (var message in messages) {
          var content = (message as JObject)?["content"] ?? (message as JObject)?["output"];
          if (content == null) { continue; }
          if (content.Type == JTokenType.String) {
            total += ((string)content).Length;
          } else if (content.Type == JTokenType.Array) {
            foreach (var part in content) {
              var text = (part as JObject)?["text"];
              if (text != null) {
                if (text.Type == JTokenType.String) { total += ((string)text).Length; }
              }
            }
          }
        }
        return total;
      } catch {
        return 0;
      }
    }' />
    <choose>
      <when condition='@((int)context.Variables["promptChars"] <= 60000)'>
        <llm-content-safety backend-id="content-safety" shield-prompt='@((int)context.Variables["promptChars"] <= 10000)'>
          <categories output-type="EightSeverityLevels">
            <category name="Hate" threshold="4" />
            <category name="Sexual" threshold="4" />
            <category name="SelfHarm" threshold="4" />
            <category name="Violence" threshold="4" />
          </categories>
        </llm-content-safety>
      </when>
    </choose>
    <base />
    <set-header name="api-key" exists-action="delete" />
    <authentication-managed-identity resource="https://cognitiveservices.azure.com" />
    <set-backend-service backend-id="foundry-openai" />
    <llm-emit-token-metric namespace="ama-llm">
      <dimension name="agent" value="@(context.Subscription.Name)" />
      <dimension name="model" value='@(context.Request.MatchedParameters.ContainsKey("deployment-id") ? context.Request.MatchedParameters["deployment-id"] : (string)context.Request.Body.As<JObject>(preserveContent: true)["model"])' />
      <dimension name="api" value="@(context.Api.Name)" />
    </llm-emit-token-metric>
  </inbound>
  <backend>
    <base />
  </backend>
  <outbound>
    <base />
  </outbound>
  <on-error>
    <base />
  </on-error>
</policies>
'''

// Decision-1: 구독 키 대신 호출자 관리 ID 토큰을 검증하고 호출 수를 제한합니다.
var decisionPolicy = '''
<policies>
  <inbound>
    <base />
    <validate-azure-ad-token tenant-id="__TENANT__" output-token-variable-name="jwt">
      <audiences>
        <audience>https://cognitiveservices.azure.com</audience>
      </audiences>
      <required-claims>
        <claim name="appid" match="any">__APPIDS__</claim>
      </required-claims>
    </validate-azure-ad-token>
    <rate-limit-by-key calls="300" renewal-period="60" counter-key='@(((Jwt)context.Variables["jwt"]).Claims.GetValueOrDefault("appid", "unknown"))' />
    <emit-metric name="decision-calls" namespace="ama-llm" value="1">
      <dimension name="caller" value='@(((Jwt)context.Variables["jwt"]).Claims.GetValueOrDefault("appid", "unknown"))' />
      <dimension name="api" value="@(context.Api.Name)" />
    </emit-metric>
    <authentication-managed-identity resource="https://cognitiveservices.azure.com" />
    <set-backend-service backend-id="foundry-decision" />
  </inbound>
  <backend>
    <base />
  </backend>
  <outbound>
    <base />
  </outbound>
  <on-error>
    <base />
  </on-error>
</policies>
'''

// 에이전트(제품)별 분당 토큰 한도. 카운터는 제품 단위라 제품마다 자동으로 생기는 관리자 구독도 같은 한도를 나눠 씁니다.
var productPolicy = '''
<policies>
  <inbound>
    <base />
    <llm-token-limit counter-key="@(context.Product.Id)" tokens-per-minute="__TPM__" estimate-prompt-tokens="false" remaining-tokens-header-name="x-ratelimit-remaining-tokens" />
  </inbound>
  <backend>
    <base />
  </backend>
  <outbound>
    <base />
  </outbound>
  <on-error>
    <base />
  </on-error>
</policies>
'''

var appIdValues = join(map(allowedAppIds, id => '<value>${id}</value>'), '')

// ── API ─────────────────────────────────────────────────────────────────
resource openaiApi 'Microsoft.ApiManagement/service/apis@2024-05-01' = {
  parent: apim
  name: 'openai'
  properties: {
    displayName: 'Foundry OpenAI'
    path: 'openai'
    protocols: [ 'https' ]
    subscriptionRequired: true
    subscriptionKeyParameterNames: { header: 'api-key', query: 'subscription-key' }
  }
}

resource chatOperation 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = {
  parent: openaiApi
  name: 'chat-completions'
  properties: {
    displayName: 'Chat Completions'
    method: 'POST'
    urlTemplate: '/deployments/{deployment-id}/chat/completions'
    templateParameters: [ { name: 'deployment-id', type: 'string', required: true } ]
  }
}

// gpt-6 계열 분석 후보용 Responses API(모델은 본문 model). 백엔드 foundry-openai(…/openai)에 붙어 /openai/v1/responses로 갑니다.
resource responsesOperation 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = {
  parent: openaiApi
  name: 'responses'
  properties: {
    displayName: 'Responses'
    method: 'POST'
    urlTemplate: '/v1/responses'
  }
}

resource openaiApiPolicy 'Microsoft.ApiManagement/service/apis/policies@2024-05-01' = {
  parent: openaiApi
  name: 'policy'
  properties: { format: 'rawxml', value: openaiPolicy }
  dependsOn: [ openaiBackend, safetyBackend ]
}

resource decisionApi 'Microsoft.ApiManagement/service/apis@2024-05-01' = {
  parent: apim
  name: 'decision'
  properties: {
    displayName: 'Foundry Decision-1'
    path: 'decision'
    protocols: [ 'https' ]
    subscriptionRequired: false
  }
}

resource systemoneOperation 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = {
  parent: decisionApi
  name: 'systemone'
  properties: {
    displayName: 'systemone'
    method: 'POST'
    urlTemplate: '/providers/microsoft/v1/systemone'
  }
}

resource decisionApiPolicy 'Microsoft.ApiManagement/service/apis/policies@2024-05-01' = {
  parent: decisionApi
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: replace(replace(decisionPolicy, '__TENANT__', tenant().tenantId), '__APPIDS__', appIdValues)
  }
  dependsOn: [ decisionBackend ]
}

// ── 에이전트별 제품·구독 ────────────────────────────────────────────────
resource products 'Microsoft.ApiManagement/service/products@2024-05-01' = [for g in gateways: {
  parent: apim
  name: g.name
  properties: {
    displayName: g.name
    subscriptionRequired: true
    approvalRequired: false
    state: 'published'
  }
}]

resource productApis 'Microsoft.ApiManagement/service/products/apis@2024-05-01' = [for (g, i) in gateways: {
  parent: products[i]
  name: openaiApi.name
}]

resource productPolicies 'Microsoft.ApiManagement/service/products/policies@2024-05-01' = [for (g, i) in gateways: {
  parent: products[i]
  name: 'policy'
  properties: { format: 'rawxml', value: replace(productPolicy, '__TPM__', string(g.tpm)) }
}]

resource subscriptions 'Microsoft.ApiManagement/service/subscriptions@2024-05-01' = [for (g, i) in gateways: {
  parent: apim
  name: g.name
  properties: {
    displayName: g.name
    scope: products[i].id
    state: 'active'
    allowTracing: false
  }
}]

output name string = apim.name
