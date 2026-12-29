// azd 환경 변수를 파라미터로 옮깁니다. azd env set 은 빈 값을 다루기 어려우므로
// 배포 창이 닫힌 상태는 OPERATOR_IP=closed 로 표현합니다.
using 'main.bicep'

var operatorIpRaw = readEnvironmentVariable('OPERATOR_IP', 'closed')

param environmentName = readEnvironmentVariable('AZURE_ENV_NAME', 'amalend')
param location = readEnvironmentVariable('AZURE_LOCATION', 'koreacentral')
param operatorIp = operatorIpRaw == 'closed' ? '' : operatorIpRaw
param acrPublic = readEnvironmentVariable('ACR_PUBLIC', 'false') == 'true'
param operatorPrincipalId = readEnvironmentVariable('AZURE_PRINCIPAL_ID', '')
param serviceBusEnabled = readEnvironmentVariable('SERVICEBUS_ENABLED', 'true') == 'true'
param serviceBusDraining = readEnvironmentVariable('SERVICEBUS_DRAINING', 'false') == 'true'
param serviceBusFenced = readEnvironmentVariable('SERVICEBUS_FENCED', 'false') == 'true'
param deployCapabilityHost = readEnvironmentVariable('DEPLOY_CAPHOST', 'true') == 'true'
param chatModelSku = readEnvironmentVariable('CHAT_MODEL_SKU', 'GlobalStandard')
param decisionModelSku = readEnvironmentVariable('DECISION_MODEL_SKU', 'GlobalStandard')
param mockConsentSecret = readEnvironmentVariable('MOCK_CONSENT_SECRET', '')
param pseudonymKey = readEnvironmentVariable('PSEUDONYM_KEY', '')
param policyImage = readEnvironmentVariable('SERVICE_POLICY_IMAGE_NAME', '')
param mockapiImage = readEnvironmentVariable('SERVICE_MOCKAPI_IMAGE_NAME', '')
param consoleImage = readEnvironmentVariable('SERVICE_CONSOLE_IMAGE_NAME', '')
param evalImage = readEnvironmentVariable('SERVICE_EVAL_IMAGE_NAME', '')
param runtimeImage = readEnvironmentVariable('SERVICE_RUNTIME_IMAGE_NAME', '')
param sandboxDiskId = readEnvironmentVariable('SANDBOX_DISK_ID', '')
param appliedCosmosGrantsHash = readEnvironmentVariable('COSMOS_GRANTS_HASH', '')
param consoleIp = readEnvironmentVariable('CONSOLE_IP', '')
param consoleIpFilter = readEnvironmentVariable('WAF_IP_FILTER', 'true') != 'false'
param consoleDemoPassword = readEnvironmentVariable('CONSOLE_DEMO_PASSWORD', '')
param consoleAuthEnabled = readEnvironmentVariable('CONSOLE_AUTH_ENABLED', 'true') != 'false'
param consoleDemoRole = readEnvironmentVariable('CONSOLE_DEMO_ROLE', 'CreditOfficer')
param usdOriginationEnabled = readEnvironmentVariable('USD_ORIGINATION_ENABLED', 'false') == 'true'
param opsAlertEmail = readEnvironmentVariable('OPS_ALERT_EMAIL', '')
param aiGatewayRouting = readEnvironmentVariable('AI_GATEWAY_ROUTING', 'true') == 'true'
param appGwCertSecretId = readEnvironmentVariable('APPGW_CERT_SECRET_ID', '')
param rulesStoreEnabled = readEnvironmentVariable('RULES_STORE_ENABLED', 'false') == 'true'
// rulesRetentionDays는 main.bicep 기본값(1825일)을 씁니다.
// 보존 정책을 잠갔으면(az storage container immutability-policy lock) RULES_WORM_LOCKED=true로 두어 템플릿이 정책을 건드리지 않게 합니다.
param rulesWormLocked = readEnvironmentVariable('RULES_WORM_LOCKED', 'false') == 'true'
// 송신 방화벽 단계(ADR-016). 처음에는 standby로 방화벽을 만들고, 다음 provision에서 audit → enforced로 올립니다.
param egressMode = readEnvironmentVariable('EGRESS_MODE', 'standby')
