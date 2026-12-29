// Spoke VNet 하나와 서브넷 7개(업무 5개 + 송신 방화벽 2개). Korea Central에서는 Foundry 샘플 안내대로 class B/C 대역을 씁니다.
// 192.168.2.0/26은 옛 Functions VNet 통합 서브넷(snet-functions) 자리였고 2026-12-20에 뺐습니다.
param name string
param location string
param tags object
@description('송신 방화벽 단계(ADR-016). audit·enforced일 때만 rt-egress를 snet-apps-int·snet-agents에 붙입니다.')
@allowed([ 'off', 'standby', 'audit', 'enforced' ])
param egressMode string
@description('방화벽 사설 IP(AzureFirewallSubnet 첫 사용 가능 주소). 기본 경로의 다음 홉입니다.')
param firewallPrivateIp string

var subnets = [
  { name: 'snet-agents', prefix: '192.168.0.0/24', delegation: 'Microsoft.App/environments', nsg: 'nsg-agents' }    // Foundry Agent Service 전용(위임, 단독)
  { name: 'snet-pe', prefix: '192.168.1.0/24', delegation: '', nsg: 'nsg-pe' }       // Private Endpoint
  { name: 'snet-apps-int', prefix: '192.168.4.0/24', delegation: 'Microsoft.App/environments', nsg: 'nsg-apps-int' }  // internal Container Apps 환경(Policy, Mock API, 콘솔, smoke)
  { name: 'snet-appgw', prefix: '192.168.7.0/24', delegation: 'Microsoft.Network/applicationGateways', nsg: 'nsg-appgw' }    // Application Gateway WAF v2(콘솔 진입점, 전용). 위임은 App Gateway 네트워크 격리가 요구
  { name: 'snet-apim', prefix: '192.168.6.0/27', delegation: '', nsg: 'nsg-apim' }      // API Management 내부 모드(AI 게이트웨이)
  // 송신 방화벽(ADR-016). 이름·크기는 Azure가 정하고 NSG를 붙일 수 없습니다. 모드와 상관없이 늘 둡니다
  // (인라인 서브넷이라 off에서 빼면 VNet PUT이 사용 중인 서브넷을 지우려다 실패합니다).
  { name: 'AzureFirewallSubnet', prefix: '192.168.8.0/26', delegation: '', nsg: '' }
  { name: 'AzureFirewallManagementSubnet', prefix: '192.168.8.64/26', delegation: '', nsg: '' }   // Basic SKU 관리 트래픽
]

// 인터넷 송신을 방화벽으로 보내는 서브넷. PE·APIM·App Gateway 경로는 바꾸지 않습니다.
var routedSubnets = [ 'snet-agents', 'snet-apps-int' ]
var routed = egressMode == 'audit' || egressMode == 'enforced'
var routeTableName = 'rt-egress'

// 기본 경로만 방화벽으로 보냅니다. VNet 대역(PE 포함)은 더 구체적인 시스템 경로가 처리합니다.
resource rtEgress 'Microsoft.Network/routeTables@2024-05-01' = if (egressMode != 'off') {
  name: routeTableName
  location: location
  tags: tags
  properties: {
    disableBgpRoutePropagation: true
    routes: [
      {
        name: 'default-to-firewall'
        properties: { addressPrefix: '0.0.0.0/0', nextHopType: 'VirtualAppliance', nextHopIpAddress: firewallPrivateIp }
      }
      {
        // ACA 예약 대역(100.100.x) 호출은 방화벽을 지나도 갈 곳이 없습니다. 방화벽 전처럼 버려 Deny 경보 소음을 막습니다.
        name: 'cgnat-drop'
        properties: { addressPrefix: '100.64.0.0/10', nextHopType: 'None' }
      }
    ]
  }
}

// 내부 서브넷 NSG. 테넌트 정책이 NSG 없는 서브넷에 빈 NSG를 붙이지만 Bicep이 소유하지 않으면 프로비저닝마다 연결이 풀려
// "NSG 없는 서브넷" 경고가 뜹니다. 그래서 직접 둡니다. 규칙은 Azure 기본 규칙(VNet·AzureLoadBalancer 인바운드 허용,
// 인터넷 인바운드 거부, 아웃바운드 허용)만 써서 정책 NSG와 동작이 같습니다. 인터넷 인바운드는 App Gateway 서브넷만 받습니다.
var internalNsgs = [ 'nsg-agents', 'nsg-pe', 'nsg-apps-int' ]

resource nsgInternal 'Microsoft.Network/networkSecurityGroups@2024-05-01' = [for n in internalNsgs: {
  name: n
  location: location
  tags: tags
  properties: { securityRules: [] }
}]

// APIM VNet 주입 필수 규칙만 둡니다. 인터넷 인바운드는 열지 않습니다(내부 모드).
resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-apim'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'allow-apim-management'
        properties: { priority: 100, direction: 'Inbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'ApiManagement', sourcePortRange: '*', destinationAddressPrefix: 'VirtualNetwork', destinationPortRange: '3443' }
      }
      {
        name: 'allow-lb-6390'
        properties: { priority: 110, direction: 'Inbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'AzureLoadBalancer', sourcePortRange: '*', destinationAddressPrefix: 'VirtualNetwork', destinationPortRange: '6390' }
      }
      {
        name: 'allow-vnet-https'
        properties: { priority: 120, direction: 'Inbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'VirtualNetwork', sourcePortRange: '*', destinationAddressPrefix: 'VirtualNetwork', destinationPortRange: '443' }
      }
      {
        name: 'allow-storage-out'
        properties: { priority: 100, direction: 'Outbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'VirtualNetwork', sourcePortRange: '*', destinationAddressPrefix: 'Storage', destinationPortRange: '443' }
      }
      {
        name: 'allow-sql-out'
        properties: { priority: 110, direction: 'Outbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'VirtualNetwork', sourcePortRange: '*', destinationAddressPrefix: 'Sql', destinationPortRange: '1433' }
      }
      {
        name: 'allow-keyvault-out'
        properties: { priority: 120, direction: 'Outbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'VirtualNetwork', sourcePortRange: '*', destinationAddressPrefix: 'AzureKeyVault', destinationPortRange: '443' }
      }
      {
        name: 'allow-monitor-out'
        properties: { priority: 130, direction: 'Outbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'VirtualNetwork', sourcePortRange: '*', destinationAddressPrefix: 'AzureMonitor', destinationPortRanges: [ '1886', '443' ] }
      }
    ]
  }
}

// 테넌트 정책이 NSG 없는 서브넷에 기본 거부 NSG를 붙이므로 직접 소유합니다. IP 허용 목록은 NSG가 아니라 WAF 사용자 지정 규칙이 적용합니다.
resource nsgAppGw 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-appgw'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'allow-gateway-manager'
        properties: { priority: 100, direction: 'Inbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'GatewayManager', sourcePortRange: '*', destinationAddressPrefix: '*', destinationPortRange: '65200-65535' }
      }
      {
        name: 'allow-azure-lb'
        properties: { priority: 110, direction: 'Inbound', access: 'Allow', protocol: '*', sourceAddressPrefix: 'AzureLoadBalancer', sourcePortRange: '*', destinationAddressPrefix: '*', destinationPortRange: '*' }
      }
      {
        name: 'allow-internet-web'
        properties: { priority: 120, direction: 'Inbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'Internet', sourcePortRange: '*', destinationAddressPrefix: '*', destinationPortRanges: [ '80', '443' ] }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: name
  location: location
  tags: tags
  dependsOn: [ nsg, nsgAppGw, nsgInternal, rtEgress ]
  properties: {
    addressSpace: { addressPrefixes: [ '192.168.0.0/16' ] }
    subnets: [for s in subnets: {
      name: s.name
      properties: union({
        addressPrefix: s.prefix
        privateEndpointNetworkPolicies: 'Disabled'
        delegations: empty(s.delegation) ? [] : [
          {
            name: replace(s.delegation, '/', '.')
            properties: { serviceName: s.delegation }
          }
        ]
      }, empty(s.nsg) ? {} : {
        networkSecurityGroup: { id: resourceId('Microsoft.Network/networkSecurityGroups', s.nsg) }
      }, routed && contains(routedSubnets, s.name) ? {
        routeTable: { id: resourceId('Microsoft.Network/routeTables', routeTableName) }
      } : {})
    }]
  }
}

output vnetId string = vnet.id
output vnetName string = vnet.name
output subnetIds object = toObject(subnets, s => s.name, s => resourceId('Microsoft.Network/virtualNetworks/subnets', name, s.name))
