// 콘솔 진입점: 공용 IP → Application Gateway WAF v2(Prevention, DRS 2.2·Bot Manager 1.1·HTTP DDoS 1.0, 운영자 IP만) → 내부 ACA 콘솔(HTTPS).
// 인증서 비밀 ID가 없으면(첫 프로비저닝) 공용 IP만 만듭니다. ops가 그 DNS 이름으로 인증서를 Key Vault에 쓴 뒤 다시 프로비저닝합니다.
param name string
param policyName string
param pipName string
param dnsLabel string
param location string
param tags object
param subnetId string
param identityId string
@description('Key Vault 비밀 ID(버전 없음, 4시간마다 새 버전을 가져감). 비면 WAF 정책·게이트웨이를 만들지 않습니다.')
#disable-next-line secure-secrets-in-params // 비밀 값이 아니라 Key Vault 비밀의 URI입니다.
param certSecretId string
param backendFqdn string
@description('운영자 공인 IPv4. 비면 TEST-NET 주소만 허용해 아무도 들어오지 못합니다(fail-closed).')
param allowedIp string
@description('false면 운영자 IP 규칙을 끕니다(테스트 기간 전용, 콘솔 데모 비밀번호와 함께). 관리 규칙은 그대로입니다.')
param ipFilter bool = true
param lawId string

var deployGateway = !empty(certSecretId)

resource pip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: pipName
  location: location
  tags: tags
  sku: { name: 'Standard', tier: 'Regional' }
  properties: {
    publicIPAllocationMethod: 'Static'
    publicIPAddressVersion: 'IPv4'
    dnsSettings: { domainNameLabel: dnsLabel }
  }
}

// 자연어 인자에서 뺄 DRS 2.2 규칙: SQL 특수문자 개수 942430과 그 대체 규칙 99031005.
var chatTextExclusion = [
  {
    ruleSetType: 'Microsoft_DefaultRuleSet'
    ruleSetVersion: '2.2'
    ruleGroups: [
      { ruleGroupName: 'SQLI', rules: [ { ruleId: '942430' } ] }
      { ruleGroupName: 'MS-ThreatIntel-SQLI', rules: [ { ruleId: '99031005' } ] }
    ]
  }
]

resource policy 'Microsoft.Network/ApplicationGatewayWebApplicationFirewallPolicies@2024-05-01' = if (deployGateway) {
  name: policyName
  location: location
  tags: tags
  properties: {
    policySettings: {
      state: 'Enabled'
      mode: 'Prevention'
      requestBodyCheck: true
    }
    customRules: [
      {
        // 운영자 IP가 아니면 차단합니다(관리 규칙보다 먼저 평가).
        name: 'allowOperatorOnly'
        priority: 10
        ruleType: 'MatchRule'
        action: 'Block'
        state: ipFilter ? 'Enabled' : 'Disabled'
        matchConditions: [
          {
            matchVariables: [ { variableName: 'RemoteAddr' } ]
            operator: 'IPMatch'
            negationConditon: true // API 철자 그대로(오타가 정식 이름)
            matchValues: [ empty(allowedIp) ? '192.0.2.0/32' : '${allowedIp}/32' ]
          }
        ]
      }
    ]
    managedRules: {
      // HTTP DDoS 1.0은 Preview입니다. 24시간 학습 뒤 동작하고 IP 예외를 둘 수 없습니다(2026-12-23 포털에서 켠 것을 반영).
      managedRuleSets: [
        { ruleSetType: 'Microsoft_DefaultRuleSet', ruleSetVersion: '2.2' }
        { ruleSetType: 'Microsoft_BotManagerRuleSet', ruleSetVersion: '1.1' }
        { ruleSetType: 'Microsoft_HTTPDDoSRuleSet', ruleSetVersion: '1.0' }
      ]
      // 심사역 채팅 본문(question, history.*)은 SQL에 쓰이지 않는 자연어·LLM 답변이라
      // 괄호 출처 표기만으로 942430(특수문자 개수)이 누적 매칭됩니다. 이 인자에서만 그 규칙을 뺍니다.
      // DRS 2.2에서는 942430과 대체 규칙 99031005가 PL2라 기본으로 꺼져 있지만, PL2를 켜도 오탐이 없도록 둘 다 뺍니다.
      exclusions: [
        {
          matchVariable: 'RequestArgNames'
          selectorMatchOperator: 'Equals'
          selector: 'question'
          exclusionManagedRuleSets: chatTextExclusion
        }
        {
          matchVariable: 'RequestArgNames'
          selectorMatchOperator: 'StartsWith'
          selector: 'history.'
          exclusionManagedRuleSets: chatTextExclusion
        }
        // 영문 화면 기계 번역 본문(texts)도 화면에 이미 보이는 자연어 문구라 같은 규칙만 뺍니다.
        {
          matchVariable: 'RequestArgNames'
          selectorMatchOperator: 'Equals'
          selector: 'texts'
          exclusionManagedRuleSets: chatTextExclusion
        }
      ]
    }
  }
}

var gatewayType = 'Microsoft.Network/applicationGateways'

resource gateway 'Microsoft.Network/applicationGateways@2024-05-01' = if (deployGateway) {
  name: name
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identityId}': {} }
  }
  properties: {
    sku: { name: 'WAF_v2', tier: 'WAF_v2' }
    autoscaleConfiguration: { minCapacity: 0, maxCapacity: 2 }
    firewallPolicy: { id: resourceId('Microsoft.Network/ApplicationGatewayWebApplicationFirewallPolicies', policyName) }
    sslPolicy: { policyType: 'Predefined', policyName: 'AppGwSslPolicy20220101' }
    gatewayIPConfigurations: [ { name: 'gateway-ip', properties: { subnet: { id: subnetId } } } ]
    frontendIPConfigurations: [ { name: 'public', properties: { publicIPAddress: { id: pip.id } } } ]
    frontendPorts: [
      { name: 'port-443', properties: { port: 443 } }
      { name: 'port-80', properties: { port: 80 } }
    ]
    sslCertificates: [ { name: 'console-tls', properties: { keyVaultSecretId: certSecretId } } ]
    backendAddressPools: [ { name: 'console', properties: { backendAddresses: [ { fqdn: backendFqdn } ] } } ]
    probes: [
      {
        name: 'console-health'
        properties: {
          protocol: 'Https'
          path: '/healthz'
          interval: 30
          timeout: 30
          unhealthyThreshold: 3
          pickHostNameFromBackendHttpSettings: true
          match: { statusCodes: [ '200-399' ] }
        }
      }
    ]
    backendHttpSettingsCollection: [
      {
        name: 'console-https'
        properties: {
          port: 443
          protocol: 'Https'
          cookieBasedAffinity: 'Disabled'
          pickHostNameFromBackendAddress: true
          // 심사역 채팅: 429 지수 백오프 5회 + Foundry 호출 시간(최대 3회 x 60초)을 담도록 180초로 둡니다.
          requestTimeout: 180
          probe: { id: resourceId('${gatewayType}/probes', name, 'console-health') }
        }
      }
    ]
    httpListeners: [
      {
        name: 'https'
        properties: {
          frontendIPConfiguration: { id: resourceId('${gatewayType}/frontendIPConfigurations', name, 'public') }
          frontendPort: { id: resourceId('${gatewayType}/frontendPorts', name, 'port-443') }
          protocol: 'Https'
          sslCertificate: { id: resourceId('${gatewayType}/sslCertificates', name, 'console-tls') }
        }
      }
      {
        name: 'http'
        properties: {
          frontendIPConfiguration: { id: resourceId('${gatewayType}/frontendIPConfigurations', name, 'public') }
          frontendPort: { id: resourceId('${gatewayType}/frontendPorts', name, 'port-80') }
          protocol: 'Http'
        }
      }
    ]
    // 클라이언트가 보낸 X-Forwarded-For를 게이트웨이가 본 주소로 덮어씁니다. 콘솔 로그인 시도 제한이 첫 주소를 쓰므로,
    // 덮어쓰지 않으면 클라이언트가 머리글을 바꿔 가며 제한을 피할 수 있습니다.
    rewriteRuleSets: [
      {
        name: 'client-ip'
        properties: {
          rewriteRules: [
            {
              name: 'set-x-forwarded-for'
              ruleSequence: 100
              conditions: []
              actionSet: {
                requestHeaderConfigurations: [ { headerName: 'X-Forwarded-For', headerValue: '{var_client_ip}' } ]
                responseHeaderConfigurations: []
              }
            }
          ]
        }
      }
    ]
    redirectConfigurations: [
      {
        name: 'http-to-https'
        properties: {
          redirectType: 'Permanent'
          targetListener: { id: resourceId('${gatewayType}/httpListeners', name, 'https') }
          includePath: true
          includeQueryString: true
        }
      }
    ]
    requestRoutingRules: [
      {
        name: 'https-console'
        properties: {
          ruleType: 'Basic'
          priority: 100
          httpListener: { id: resourceId('${gatewayType}/httpListeners', name, 'https') }
          backendAddressPool: { id: resourceId('${gatewayType}/backendAddressPools', name, 'console') }
          backendHttpSettings: { id: resourceId('${gatewayType}/backendHttpSettingsCollection', name, 'console-https') }
          rewriteRuleSet: { id: resourceId('${gatewayType}/rewriteRuleSets', name, 'client-ip') }
        }
      }
      {
        name: 'http-redirect'
        properties: {
          ruleType: 'Basic'
          priority: 200
          httpListener: { id: resourceId('${gatewayType}/httpListeners', name, 'http') }
          redirectConfiguration: { id: resourceId('${gatewayType}/redirectConfigurations', name, 'http-to-https') }
        }
      }
    ]
  }
  dependsOn: [ policy ]
}

resource toLaw 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (deployGateway) {
  name: 'to-law'
  scope: gateway
  properties: {
    workspaceId: lawId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      { category: 'ApplicationGatewayAccessLog', enabled: true }
      { category: 'ApplicationGatewayFirewallLog', enabled: true }
    ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}
