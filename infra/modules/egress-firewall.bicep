// 에이전트·앱 송신 통제(ADR-016): Azure Firewall Basic + FQDN 허용 목록.
// 허용 목록 밖은 우선순위가 가장 낮은 rcg-catchall에 걸린다. audit은 Allow(would-deny 관찰), enforced는 Deny다.
// 경로 연결(rt-egress)은 network.bicep이 모드에 따라 정한다. 이 모듈은 off가 아닐 때만 배포된다.
param name string
param policyName string
param pipName string
param mgmtPipName string
param location string
param tags object
@description('standby·audit·enforced. resources.bicep이 off가 아닐 때만 이 모듈을 부른다.')
param mode string
param firewallSubnetId string
param managementSubnetId string
@description('snet-apps-int 주소(Container Apps 내부 환경: 앱·Job·워커)')
param appsIntPrefix string
@description('snet-agents 주소(Foundry Agent Service 위임 서브넷)')
param agentsPrefix string
param lawId string
@description('Log Analytics 워크스페이스 ID(GUID). Container Apps 환경 로그 수집 FQDN에 쓴다.')
param lawCustomerId string
@description('ops-insights Action Group. 비면 포털 경보만 남는다.')
param actionGroupId string

var bothSubnets = [ appsIntPrefix, agentsPrefix ]
var https = [ { protocolType: 'Https', port: 443 } ]
var catchallAction = mode == 'enforced' ? 'Deny' : 'Allow'

// 설계 문서 허용 목록 표와 같은 순서. 행을 늘릴 때는 호출 주체와 이유를 ADR-016에 남긴다.
// 데이터 서비스(Blob·Service Bus·Key Vault·Cosmos 등)는 PE로 가므로 여기에 넣지 않는다.
var allowRules = [
  {
    // 관리 ID 토큰, Agent Service 필수, 콘솔 로그인
    collection: 'platform'
    name: 'entra-identity'
    sources: bothSubnets
    #disable-next-line no-hardcoded-env-urls // 방화벽이 허용할 퍼블릭 클라우드 FQDN 그 자체다.
    fqdns: [ 'login.microsoftonline.com', '*.login.microsoftonline.com', '*.login.microsoft.com', '*.identity.azure.net' ]
  }
  {
    // Container Apps 플랫폼 필수. ACA 방화벽 문서상 "All scenarios"라 Agent Service 위임 서브넷(ACA 기반)도 연다.
    // snet-agents가 약 6시간마다 mcr.microsoft.com을 불렀다(2027-01-01~02 alert-egress-denied).
    collection: 'platform'
    name: 'aca-platform'
    sources: bothSubnets
    fqdns: [ 'mcr.microsoft.com', '*.data.mcr.microsoft.com', 'packages.aks.azure.com', 'acs-mirror.azureedge.net' ]
  }
  {
    // Container Apps 인프라 노드의 플랫폼 진단·제어부(2026-12-29 audit review). 와일드카드 대신 관찰한 이름만 연다.
    // shavamanifest·maupdateaccount·gsm*xt는 노드 에이전트가 수 시간 주기로 몰아서 부른다(2026-12-29 alert-egress-denied).
    // 공용 Blob의 유일한 예외다. 방화벽은 앞자리 와일드카드만 받아 gsm*xt 패턴을 쓸 수 없으므로 관찰한 이름을 하나씩 연다.
    // global.endpoint.security.microsoft.com은 노드 교체 때 모든 노드가 부르는 Defender 엔드포인트다(2026-12-31 alert-egress-denied).
    // 같은 때 새 노드가 부른 umsa*·md-hdd-* 플랫폼 저장소도 관찰한 이름 그대로 연다(와일드카드는 모든 저장소 계정·디스크를 연다).
    // 노드 교체마다 이름이 바뀔 수 있어 새 이름은 경보로 드러나고, 같은 방식으로 더한다(ADR-016 남은 위험).
    collection: 'platform'
    name: 'aca-monitoring'
    sources: [ appsIntPrefix ]
    #disable-next-line no-hardcoded-env-urls // 방화벽이 허용할 퍼블릭 클라우드 FQDN 그 자체다.
    fqdns: [ 'koreacentral-shared.prod.warm.ingest.monitor.core.windows.net', 'qos.prod.warm.ingest.monitor.core.windows.net', 'gcs.prod.monitoring.core.windows.net', 'dc.services.visualstudio.com', 'koreacentral.ext.azurecontainerapps.dev', 'shavamanifestazurecdnprod1.azureedge.net', 'global.endpoint.security.microsoft.com', 'maupdateaccount3.blob.core.windows.net', 'gsm2451554233xt.blob.core.windows.net', 'gsm352849613xt.blob.core.windows.net', 'umsawbmnfl5f5fmcghvn.blob.core.windows.net', 'umsaml2mmglzwl4c0zk5.blob.core.windows.net', 'umsap1szlsbtpnmdglvb.blob.core.windows.net', 'umsa5cdsdzhbw0301dqx.blob.core.windows.net', 'umsatnsqctcnlmtrf1jn.blob.core.windows.net', 'umsaqttgkxpfsmkd5h4b.blob.core.windows.net', 'md-hdd-wf0t5zdz1sqs.z38.blob.storage.azure.net', 'md-hdd-cvb4nzw31hd2.z42.blob.storage.azure.net', 'md-hdd-gxwvttgb2bt4.z19.blob.storage.azure.net' ]
  }
  {
    // 앱·호스티드 에이전트의 OpenTelemetry 수집과 SDK 설정 조회
    collection: 'app'
    name: 'app-insights'
    sources: bothSubnets
    fqdns: [ 'koreacentral-0.in.applicationinsights.azure.com', 'koreacentral.livediagnostics.monitor.azure.com', 'settings.sdk.monitor.azure.com' ]
  }
  {
    // 콘솔 시스템 화면(Resource Health), ops Job
    collection: 'app'
    name: 'arm'
    sources: [ appsIntPrefix ]
    #disable-next-line no-hardcoded-env-urls // 방화벽이 허용할 퍼블릭 클라우드 FQDN 그 자체다.
    fqdns: [ 'management.azure.com' ]
  }
  {
    // Container Apps 환경 로그. Job 결과 회수(ContainerAppConsoleLogs_CL)가 의존한다. 우리 워크스페이스만 연다.
    collection: 'platform'
    name: 'law-ingest'
    sources: [ appsIntPrefix ]
    fqdns: [ '${lawCustomerId}.ods.opinsights.azure.com', '${lawCustomerId}.oms.opinsights.azure.com' ]
  }
  {
    // 콘솔 시스템 화면의 LogsQueryClient
    collection: 'app'
    name: 'log-query'
    sources: [ appsIntPrefix ]
    fqdns: [ 'api.loganalytics.io' ]
  }
  {
    // 분석가 run_python Sandbox 생성·실행
    collection: 'app'
    name: 'sandbox-dataplane'
    sources: [ appsIntPrefix ]
    fqdns: [ 'management.koreacentral.azuredevcompute.io' ]
  }
]

var allowCollections = [
  { name: 'platform', priority: 100 }
  { name: 'app', priority: 200 }
]

resource pip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: pipName
  location: location
  tags: tags
  sku: { name: 'Standard', tier: 'Regional' }
  properties: {
    publicIPAllocationMethod: 'Static'
    publicIPAddressVersion: 'IPv4'
  }
}

// Basic SKU는 플랫폼 관리 트래픽용 관리 IP 구성이 필수다.
resource mgmtPip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: mgmtPipName
  location: location
  tags: tags
  sku: { name: 'Standard', tier: 'Regional' }
  properties: {
    publicIPAllocationMethod: 'Static'
    publicIPAddressVersion: 'IPv4'
  }
}

resource policy 'Microsoft.Network/firewallPolicies@2024-05-01' = {
  name: policyName
  location: location
  tags: tags
  properties: {
    sku: { tier: 'Basic' }
    threatIntelMode: 'Alert'
  }
}

resource rcgAllow 'Microsoft.Network/firewallPolicies/ruleCollectionGroups@2024-05-01' = {
  parent: policy
  name: 'rcg-allow'
  properties: {
    priority: 200
    ruleCollections: [for c in allowCollections: {
      ruleCollectionType: 'FirewallPolicyFilterRuleCollection'
      name: c.name
      priority: c.priority
      action: { type: 'Allow' }
      rules: map(filter(allowRules, r => r.collection == c.name), r => {
        ruleType: 'ApplicationRule'
        name: r.name
        sourceAddresses: r.sources
        protocols: https
        targetFqdns: r.fqdns
      })
    }]
  }
}

// 모드와 상관없이 늘 둔다. 증분 배포는 지우지 않으므로 그룹을 빼는 대신 action만 바꾼다(Audit 허용 잔존 방지).
// 네트워크 규칙은 애플리케이션 규칙보다 먼저 처리되므로 TCP 80·443은 네트워크 규칙에서 뺀다(FQDN 판정·로그 유지).
resource rcgCatchall 'Microsoft.Network/firewallPolicies/ruleCollectionGroups@2024-05-01' = {
  parent: policy
  name: 'rcg-catchall'
  properties: {
    priority: 65000
    ruleCollections: [
      {
        ruleCollectionType: 'FirewallPolicyFilterRuleCollection'
        name: 'catchall-net'
        priority: 100
        action: { type: catchallAction }
        rules: [
          {
            ruleType: 'NetworkRule'
            name: 'any-non-web-tcp'
            ipProtocols: [ 'TCP' ]
            sourceAddresses: bothSubnets
            destinationAddresses: [ '*' ]
            destinationPorts: [ '1-79', '81-442', '444-65535' ]
          }
          {
            ruleType: 'NetworkRule'
            name: 'any-udp-icmp'
            ipProtocols: [ 'UDP', 'ICMP' ]
            sourceAddresses: bothSubnets
            destinationAddresses: [ '*' ]
            destinationPorts: [ '*' ]
          }
        ]
      }
      {
        ruleCollectionType: 'FirewallPolicyFilterRuleCollection'
        name: 'catchall-web'
        priority: 200
        action: { type: catchallAction }
        rules: [
          {
            ruleType: 'ApplicationRule'
            name: 'any-web'
            sourceAddresses: bothSubnets
            protocols: [ { protocolType: 'Http', port: 80 }, { protocolType: 'Https', port: 443 } ]
            targetFqdns: [ '*' ]
          }
        ]
      }
    ]
  }
  // 같은 정책의 규칙 컬렉션 그룹 PUT이 겹치면 실패한다.
  dependsOn: [ rcgAllow ]
}

// 사설 IP는 Azure가 AzureFirewallSubnet의 첫 사용 가능 주소(192.168.8.4)를 준다. rt-egress 다음 홉과 같아야 한다.
resource fw 'Microsoft.Network/azureFirewalls@2024-05-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    sku: { name: 'AZFW_VNet', tier: 'Basic' }
    firewallPolicy: { id: policy.id }
    ipConfigurations: [
      {
        name: 'ipconfig'
        properties: {
          subnet: { id: firewallSubnetId }
          publicIPAddress: { id: pip.id }
        }
      }
    ]
    managementIpConfiguration: {
      name: 'mgmt-ipconfig'
      properties: {
        subnet: { id: managementSubnetId }
        publicIPAddress: { id: mgmtPip.id }
      }
    }
  }
  // 규칙 갱신 중에 방화벽을 갱신하면 충돌하므로 규칙을 먼저 끝낸다.
  dependsOn: [ rcgCatchall ]
}

resource toLaw 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-law'
  scope: fw
  properties: {
    workspaceId: lawId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      { category: 'AZFWApplicationRule', enabled: true }
      { category: 'AZFWNetworkRule', enabled: true }
      { category: 'AZFWThreatIntel', enabled: true }
    ]
  }
}

// audit에서는 would-deny(catch-all 허용)를, enforced에서는 실제 차단을 알린다.
// SRE Agent 자동 조사는 Sev0~2만 받으므로 audit의 예상된 발화는 Sev3로 둔다.
var deniedQuery = 'union isfuzzy=true AZFWApplicationRule, AZFWNetworkRule | where RuleCollectionGroup == "rcg-catchall" or Action == "Deny" | project TimeGenerated, SourceIp, Fqdn, DestinationIp, DestinationPort, Action, RuleCollectionGroup, Rule'

resource deniedAlert 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = {
  name: 'alert-egress-denied'
  location: location
  tags: tags
  properties: {
    description: mode == 'enforced'
      ? '허용 목록 밖 송신이 방화벽에서 차단됐다. 정당한 호출이면 허용 목록 PR, 아니면 호출 주체를 조사한다'
      : '허용 목록 밖 송신이 관찰됐다(audit: 차단 전환 시 막힐 호출). 허용 목록 검토 대상'
    severity: mode == 'enforced' ? 2 : 3
    enabled: true
    scopes: [ lawId ]
    windowSize: 'PT15M'
    evaluationFrequency: 'PT15M'
    criteria: {
      allOf: [
        {
          query: deniedQuery
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
        }
      ]
    }
    actions: { actionGroups: empty(actionGroupId) ? [] : [ actionGroupId ] }
  }
}

// 방화벽이 비정상이면 audit·enforced에서 두 서브넷 송신(Entra 토큰 포함)이 모두 끊긴다.
resource healthAlert 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: 'alert-egress-firewall-health'
  location: 'global'
  tags: tags
  properties: {
    description: '송신 방화벽 상태가 90% 미만이다. 경로가 붙어 있으면 앱 송신이 끊긴다. 급하면 EGRESS_MODE=standby로 경로를 뗀다'
    severity: 1
    enabled: true
    scopes: [ fw.id ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'health'
          metricNamespace: 'Microsoft.Network/azureFirewalls'
          metricName: 'FirewallHealth'
          operator: 'LessThan'
          threshold: 90
          timeAggregation: 'Average'
        }
      ]
    }
    autoMitigate: true
    actions: empty(actionGroupId) ? [] : [ { actionGroupId: actionGroupId } ]
  }
}

output name string = fw.name
output id string = fw.id
output privateIp string = fw.properties.ipConfigurations[0].properties.privateIPAddress
