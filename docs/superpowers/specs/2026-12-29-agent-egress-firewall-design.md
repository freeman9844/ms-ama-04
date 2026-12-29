# 에이전트 송신(egress) 통제 설계

## 의도와 이유

에이전트가 이 시나리오에 필요한 목적지로만 나가고 나머지는 막히게 한다(보안). 참고 글은 Foundry 블로그 [Control where your hosted agent connects with network egress](https://devblogs.microsoft.com/foundry/egress-controls-hosted-agent/)다. 글의 요점은 세 가지다.

1. 목적지 판단을 에이전트 코드 밖에 두고, 이름 붙은 순서 있는 허용 목록으로 검토한다.
2. Audit로 실제 호출을 먼저 관찰한 뒤 Enforced로 바꾼다.
3. 허용 탐침과 일부러 막힐 탐침을 둘 다 돌리고, 차단은 정책 로그와 목적지 수신 여부로 확인한다. TLS·DNS 실패만으로 차단을 인정하지 않는다.

글의 메커니즘(RAI 정책 `egressPolicy`)은 그대로 쓸 수 없다. [Learn 문서](https://learn.microsoft.com/azure/foundry/agents/how-to/add-hosted-agent-guardrails#network-egress-controls)에 따르면 이 정책은 Hosted Agent(와 Copilot harness prompt agent)에만 적용되고 "다른 prompt agent와 모델 배포에는 적용되지 않는다". AMALend 에이전트는 `kind: prompt`(`src/agents/runtime.py:132`)이고, 도구 루프는 `cae-int`(`snet-apps-int`)의 Container Apps 워커 안에서 돈다. Agent Service는 `snet-agents`에 network injection 되어 있다(`infra/modules/foundry/account.bicep:38`).

지금은 두 서브넷 모두 인터넷 아웃바운드가 열려 있다. NSG는 Azure 기본 규칙만 쓰고 방화벽·UDR이 없다(`infra/modules/network.bicep:15`). [한계](../../limitations.md) 301행에 "운영 전환 시 Azure Firewall 송신 허용 목록"이 열린 과제로 남아 있다. 분석가 코드 실행 Sandbox만 egress Deny·Full·Enforced다(`src/agents/sandbox.py`).

그래서 글의 세 원칙을 **네트워크 계층에서** 재현한다. 에이전트 코드가 실행되는 두 서브넷의 기본 경로를 Azure Firewall로 보내고, FQDN 허용 목록 밖은 기본 거부한다.

막으려는 위협은 다음과 같다.

- 의존성 공급망 침해나 워커 코드 결함으로 프로세스가 임의 URL에 데이터를 보내는 경우. 공격자 소유 Storage 계정(`*.blob.core.windows.net`)도 여기에 포함된다.
- 프롬프트 주입이 미래에 추가될 HTTP 도구를 통해 외부로 데이터를 보내는 경우. 지금 에이전트에는 임의 URL 도구가 없지만, 도구 목록은 네트워크 경계가 아니다(글의 "A tool list is not a network boundary").

## 목표

1. `snet-apps-int`와 `snet-agents`의 인터넷 송신을 Azure Firewall Basic으로 보내고, 허용 목록 밖은 거부한다.
2. 허용 목록을 Bicep 한 곳에 이름 붙은 규칙으로 둔다. 각 규칙에 누가 왜 쓰는지 적고, 인프라 테스트로 고정한다.
3. `EGRESS_MODE`(`off`·`standby`·`audit`·`enforced`)로 글의 Audit→Enforce 절차를 따른다. Audit에서 "막혔을 호출"을 로그로 모으고, 검토한 뒤 Enforced로 바꾼다.
4. 라이브에서 허용 탐침과 차단 탐침으로 경계를 확인하고 보고서를 남긴다. 차단은 방화벽 Deny 로그로 확인한다.
5. Enforced에서 데모 경로 전체가 그대로 동작함을 확인한다.
6. 차단 발생을 경보로 알린다(`alert-egress-denied`).
7. ADR·한계·위협 모델·아키텍처·비용·배포 기록을 갱신한다.

## 비목표

- Hosted Agent로 전환해 RAI `egressPolicy`를 붙이는 일. 런타임을 재작성해야 하고 사설 데이터 접근 구조가 바뀐다. ADR의 재검토 조건으로 남긴다.
- `snet-apim`, `snet-appgw`, `snet-pe` 송신 통제.
  - APIM classic 내부 모드에 강제 터널링을 걸면 관리 평면 의존성이 많다.
  - App Gateway v2는 0.0.0.0/0을 NVA로 보내는 UDR을 지원하지 않는다.
  - PE 서브넷은 송신 주체가 아니다.
- TLS 검사·URL 경로 필터링(Firewall Premium 필요).
- 같은 서브넷 안의 앱별 허용 목록 구분. `cae-int`의 모든 앱(워커·콘솔·정책·Mock·Job)은 같은 서브넷이라 원본 IP로 구분할 수 없다.
- Foundry `code_interpreter` 컨테이너. Microsoft가 관리하는 실행 환경이라 우리 서브넷 밖이다. 대안 런타임인 Sandbox는 이미 Deny다.
- 구성도·피치 장표·백서·블로그 갱신. 이후 별도 요청으로 다룬다.

## 반목표 (돌아가도 실패인 경우)

- Entra 토큰 발급이 막혀 워커·콘솔이 모두 멈춘다. 관리 ID 토큰은 공용 Entra 엔드포인트로 나간다.
- Enforced라고 문서에 쓰지만 Audit용 전체 허용 규칙이 남아 실제로는 다 열려 있다.
- 넓은 와일드카드(`*`, `*.windows.net`, `*.blob.core.windows.net`, `*.azure.com`, `*.servicebus.windows.net`)를 허용한다. 공격자 소유 Azure 리소스로의 유출이 그대로 열린다.
- UDR이 VNet 내부 경로(PE·APIM·internal 환경)를 방화벽으로 돌려 사설 호출이 깨지거나 느려진다.
- DNS·TLS 오류를 "차단 성공"으로 기록한다.

## 제약

- **Container Apps:** UDR은 workload profile 환경에서만 지원된다. `cae-int`는 workload profile(Consumption)이다(`infra/modules/aca-env.bicep:23`). [필수 FQDN](https://learn.microsoft.com/azure/container-apps/use-azure-firewall#application-rules)은 다음과 같다.
  - MCR: `mcr.microsoft.com`, `*.data.mcr.microsoft.com`
  - AKS 바이너리: `packages.aks.azure.com`, `acs-mirror.azureedge.net`
  - 관리 ID: `*.identity.azure.net`, `login.microsoftonline.com`, `*.login.microsoftonline.com`, `*.login.microsoft.com`
- **Agent Service 서브넷:** [방화벽을 둘 수 있다](https://learn.microsoft.com/azure/foundry/agents/how-to/virtual-networks).
  - 필수 FQDN: `control-koreacentral.identity.azure.net`, `koreacentral.login.microsoft.com`, `login.microsoftonline.com`, 위의 관리 ID FQDN
  - TLS 검사를 하면 안 된다(Basic에는 없다).
  - 경로 테이블이 PE 경로를 덮으면 안 된다.
- **Firewall Basic**
  - FQDN 기반 애플리케이션 규칙을 지원한다. DNS 프록시가 없어 네트워크 규칙의 FQDN은 쓸 수 없다. 그래서 FQDN 허용은 애플리케이션 규칙으로만 한다.
  - `AzureFirewallSubnet`(/26 이상)과 `AzureFirewallManagementSubnet`(/26 이상)이 필요하고, 공용 IP가 각각 하나씩 필요하다.
  - 처리량 상한은 250Mbps다.
- **비용(2026-12-29 소매가, Korea Central):** Basic은 시간당 $0.40(월 약 $292)이고 처리량은 GB당 $0.07이다. 공용 IP 2개를 더하면 **월 약 $300**이다.
  - 측정 고정비 $1,072.48 대비 약 +28%다.
  - 방화벽을 할당 해제하면 송신이 모두 끊긴다(Entra 포함). App Gateway처럼 평소에 정지할 수 없고, 앱이 돌 때는 늘 켜 둬야 한다.
- **증분 배포:** 서브넷에 경로 테이블을 붙이는 변경은 `azd provision`으로 반영된다. `cae-int`와 Agent Service는 실행 중인 서브넷에서 경로 변경을 받는다. 다만 Audit 단계에서 실제로 확인해야 한다.
- **기존 공용 의존성(코드·라이브에서 확인)**
  - App Insights 수집: `koreacentral-0.in.applicationinsights.azure.com`, `koreacentral.livediagnostics.monitor.azure.com`(라이브 연결 문자열)
  - ARM `management.azure.com`: 콘솔 시스템 화면(`src/console/system_azure.py:18`)
  - Sandbox 데이터 평면 `management.koreacentral.azuredevcompute.io`(`src/agents/sandbox.py:50`)
  - 콘솔 Entra 로그인 `login.microsoftonline.com`
  - 나머지 데이터 서비스는 모두 PE다: Cosmos, Blob 4계정, Key Vault, Service Bus, App Configuration, AI Search, Foundry, ACR(Premium, PE).
- 모든 변경은 PR → CI 녹색 → squash merge로 한다. 인프라 테스트는 `RUN_INFRA_TESTS=1`일 때만 돈다. 데모 환경 `rg-amalend`를 깨면 안 된다.

## 접근 방식

| 안 | 내용 | 장단점 |
|---|---|---|
| **A. Azure Firewall Basic + UDR + FQDN 허용 목록 (선택)** | 두 서브넷 0.0.0.0/0 → 방화벽, 애플리케이션 규칙 허용 목록, 기본 거부, Audit→Enforced | 글의 방법(코드 밖 허용 목록, Audit→Enforce, 허용·차단 탐침, 로그 증거)을 그대로 재현한다. 운영 아키텍처와 같은 형태다. 월 약 $300이 늘고 서브넷 2개가 추가된다. |
| B. NSG 서비스 태그 | Internet 아웃바운드 거부, 필요한 서비스 태그만 허용 | 비용이 0이다. FQDN 단위 제어가 안 되고(예: `AzureActiveDirectory` 태그는 다른 테넌트 엔드포인트까지 포함), Audit 모드가 없다. 증거는 flow log뿐이다. |
| C. Hosted Agent 전환 + RAI egressPolicy | 글과 똑같은 방식 | 런타임 재작성과 사설 데이터 접근 재설계가 필요하다. 데모 일정상 범위가 크다. |

사용자 선택: **A** (2026-12-29).

## 결정된 설계

### 네트워크

- 새 서브넷(`network.bicep`의 `subnets` 배열, NSG 없음. 방화벽 서브넷은 NSG를 붙일 수 없다):
  - `AzureFirewallSubnet` `192.168.8.0/26`
  - `AzureFirewallManagementSubnet` `192.168.8.64/26`
- 경로 테이블 `rt-egress`
  - 경로 하나: `0.0.0.0/0` → `VirtualAppliance` `192.168.8.4`
  - 다음 홉은 `AzureFirewallSubnet`의 첫 사용 가능 주소로 고정한다(계획 단계 판단). 방화벽은 VNet 서브넷이 있어야 만들 수 있으므로, 같은 VNet PUT 안에서 방화벽 출력을 참조하면 순환이 생기기 때문이다. `ops smoke`가 실제 방화벽 사설 IP가 이 값과 같은지 확인한다.
  - `disableBgpRoutePropagation: true`
  - VNet 주소 공간(`192.168.0.0/16`) 경로는 시스템 경로(더 구체적)가 그대로 처리한다. 덮는 경로를 넣지 않는다.
- 연결 대상: `snet-apps-int`, `snet-agents`만. 다른 서브넷에는 붙이지 않는다.
- Firewall Basic(`azfw-<env>`), 정책 `afwp-<env>`(tier Basic, 위협 인텔리전스 Alert), 공용 IP 2개(Standard)
- 진단 설정은 LAW로 보내고 리소스별 테이블을 쓴다(`AZFWApplicationRule`, `AZFWNetworkRule`). 기존 진단 설정 모듈의 관례를 따른다.

### 허용 목록 (Enforced에서 유일하게 허용되는 송신)

모든 규칙은 애플리케이션 규칙, 프로토콜 `Https:443`이다. 원본은 각 서브넷 주소 범위다. 규칙 이름과 용도를 Bicep 주석·ADR 표에 같이 둔다.

| 규칙 컬렉션 | 원본 | 규칙 이름 | FQDN | 쓰는 주체 |
|---|---|---|---|---|
| `platform` | 두 서브넷 | `entra-identity` | `login.microsoftonline.com`, `*.login.microsoftonline.com`, `*.login.microsoft.com`, `*.identity.azure.net` | 관리 ID 토큰, Agent Service 필수, 콘솔 로그인 |
| `platform` | `snet-apps-int` | `aca-platform` | `mcr.microsoft.com`, `*.data.mcr.microsoft.com`, `packages.aks.azure.com`, `acs-mirror.azureedge.net` | Container Apps 플랫폼 필수 |
| `app` | `snet-apps-int` | `app-insights` | `koreacentral-0.in.applicationinsights.azure.com`, `koreacentral.livediagnostics.monitor.azure.com` | 모든 앱의 OpenTelemetry 수집 |
| `app` | `snet-apps-int` | `arm` | `management.azure.com` | 콘솔 시스템 화면(Resource Health), ops Job |
| `platform` | `snet-apps-int` | `law-ingest` | `<워크스페이스 ID>.ods.opinsights.azure.com`, `<워크스페이스 ID>.oms.opinsights.azure.com` | Container Apps 환경 로그(`appLogsConfiguration`) 수집. Job 결과 회수(`ContainerAppConsoleLogs_CL`)가 이 로그에 의존한다. 우리 워크스페이스 이름만 정확히 허용한다(계획 단계 판단) |
| `app` | `snet-apps-int` | `log-query` | `api.loganalytics.io` | 콘솔 시스템 화면의 `LogsQueryClient`(`src/console/system_azure.py:73`) |
| `app` | `snet-apps-int` | `sandbox-dataplane` | `management.koreacentral.azuredevcompute.io` | 분석가 `run_python` Sandbox 생성·실행 |

- Audit 단계에서 위 목록 밖의 호출이 보이면, 호출 주체와 이유를 확인해 표에 행을 추가하거나 호출하는 코드를 고친다. 이유를 댈 수 없는 목적지는 추가하지 않는다.
- 다음은 금지 목록이다. 인프라 테스트로 막는다.
  - `*`
  - 접미사가 `.windows.net`, `.azure.com`, `.azure.net`인 와일드카드. 단, 정확히 `*.identity.azure.net`과 `*.login.microsoft*`는 문서 필수라 예외다.
  - `*.blob.core.windows.net`, `*.servicebus.windows.net`, `*.vault.azure.net`, `*.documents.azure.com`
- 위 서비스들은 PE로 가므로 허용할 이유가 없다. 공용으로 나간다면 우리 리소스가 아니라는 뜻이다.

### 모드 (`EGRESS_MODE`, azd 환경 값)

| 값 | 방화벽·정책·공용 IP | 두 서브넷 경로 | catch-all `action` | 용도 |
|---|---|---|---|---|
| `off` | 없음 | 없음 | - | 방화벽을 두지 않는 환경 |
| `standby` (기본) | 있음 | **없음** | `Allow` | 첫 배포, 즉시 롤백 지점 |
| `audit` | 있음 | `rt-egress` | `Allow` | 관찰 |
| `enforced` | 있음 | `rt-egress` | `Deny` | 차단 |

- 방화벽 서브넷 두 개는 모드와 상관없이 늘 둔다(계획 단계 판단). 서브넷이 VNet 안에 인라인으로 정의돼 있어, `off`에서 서브넷을 빼면 VNet PUT이 사용 중인 서브넷을 지우려다 실패하기 때문이다. 빈 서브넷은 비용이 없다.
- 기본값이 `standby`인 이유(계획 단계 판단): 방화벽 생성은 10분 넘게 걸리고, VNet PUT은 방화벽보다 먼저 끝난다. 그래서 같은 provision에서 경로를 붙이면 방화벽이 생길 때까지 송신이 막힌다(Entra 포함). 새 환경의 Container Apps 환경 생성도 실패할 수 있다. 그래서 방화벽을 먼저 만들고(`standby`), 다음 provision에서 경로를 붙인다(`audit`).
- 롤백
  - 차단이 문제일 때: `audit`로 바꾼다.
  - 경로 자체가 문제일 때: `standby`로 바꾼다. 서브넷이 VNet 리소스 안에 인라인으로 정의돼 있으므로(`infra/modules/network.bicep`) VNet PUT이 경로 연결을 지운다. 송신은 바로 이전 상태(직접 인터넷)로 돌아가고, 방화벽은 남아 다시 붙일 수 있다.
  - `off`는 방화벽을 템플릿에서 뺀다. 증분 배포라 남은 리소스는 런북 절차대로 손으로 지운다.

Azure Firewall은 규칙 컬렉션 그룹 우선순위와 상관없이 **네트워크 규칙을 애플리케이션 규칙보다 먼저** 처리한다([규칙 처리](https://learn.microsoft.com/azure/firewall/rule-processing)). 그래서 모든 포트를 여는 네트워크 규칙을 두면 443 트래픽이 거기서 먼저 허용된다. 그러면 허용 목록 행도, FQDN이 붙은 would-deny 행도 남지 않는다. 이를 피하려고 다음처럼 짠다.

- 우선순위가 가장 낮은 규칙 컬렉션 그룹 `rcg-catchall`(65000)을 **두 모드 모두** 둔다. 모드에 따라 바뀌는 것은 규칙 컬렉션의 `action`뿐이다.
  - 증분 배포는 Bicep에서 빠진 리소스를 지우지 않는다. 그래서 조건부로 그룹을 빼는 방식은 Audit 허용이 남는 위험(반목표 2)이 있다. 이 방식은 그 위험을 없앤다.
- `rcg-catchall` 내용(원본은 두 서브넷)
  - 애플리케이션 규칙 컬렉션 `catchall-web`, 규칙 `any-web`: `*`, `Http:80`, `Https:443`
  - 네트워크 규칙 컬렉션 `catchall-net`, 목적지 `*`. 포트 집합이 달라 규칙을 둘로 나눈다(계획 단계 판단)
    - 규칙 `any-non-web-tcp`: TCP `1-79`, `81-442`, `444-65535`만 지정해 웹 포트를 뺀다. 웹 트래픽이 애플리케이션 규칙에서 FQDN과 함께 판정되게 하려는 것이다.
    - 규칙 `any-udp-icmp`: UDP 모든 포트, ICMP
- **audit:** 두 컬렉션의 `action`이 `Allow`다. 허용 목록에 안 걸린 호출은 `rcg-catchall` 행으로 남고, 이것이 글의 "would-deny" 증거다.
- **enforced:** 두 컬렉션의 `action`이 `Deny`다. 허용 목록 밖은 `rcg-catchall` 이름이 붙은 `Deny` 행으로 남는다. 기본 거부와 결과는 같지만, 어떤 규칙이 막았는지가 로그에 이름으로 남는다.
- 모드 전환은 `azd env set EGRESS_MODE <값>` 후 `azd provision`이다.

### 탐지

- 방화벽 모듈(`infra/modules/egress-firewall.bicep`)에 `alert-egress-denied`를 추가한다. 방화벽이 있을 때만 만들어야 하므로 방화벽과 같은 모듈에 두고, Action Group ID만 `ops-insights` 출력에서 받는다(계획 단계 판단). Sev2, 15분 창이며 `alert-worker-data-403`과 같은 방식이다.
  - 쿼리: `AZFWApplicationRule`과 `AZFWNetworkRule`에서 `RuleCollectionGroup == "rcg-catchall"`이거나 `Action == "Deny"`인 행이 1건 이상
  - 그래서 Audit에서는 "막혔을 호출"을, Enforced에서는 실제 차단을 알린다.
- 경보는 `off`가 아닐 때 만든다. 심각도는 모드를 따른다. `enforced`는 Sev2, 그 밖은 Sev3다(제 판단).
  - SRE Agent 자동 조사는 Sev0~2만 받는다(`infra/sre-agent/automations.json:27`). Audit 관찰 기간의 예상된 발화가 조사 비용과 소음을 만들지 않게 하려는 것이다.
- 경보 본문에 FQDN·원본 IP·규칙 이름이 보이도록 쿼리가 이 열들을 내보낸다.

### 경계 검증: 송신 탐침

글의 3단계를 재현한다.

- `python -m ops egress probe`로 실행한다. 탐침 코드는 반드시 `cae-int` 안에서, 운영 이미지와 운영 경로로 돌아야 한다. 워크스테이션 실행은 경계 검증이 아니다.
- 탐침 대상과 기대 결과:

| 탐침 | 대상 | Audit 기대 | Enforced 기대 |
|---|---|---|---|
| 허용 | `https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration` | 200, 방화벽 `platform` 규칙 Allow 행 | 200, 같은 Allow 행 |
| 차단(HTTPS) | `https://example.com/` | 200, `rcg-catchall`의 `any-web` Allow 행(would-deny, FQDN `example.com`) | 목적지 응답 없음, `any-web` Deny 행(`example.com`) |
| 차단(HTTP) | `http://example.com/` | 200, `any-web` Allow 행 | 방화벽 응답(470 등) 또는 연결 실패, `any-web` Deny 행 |
| 차단(비웹 TCP) | `1.1.1.1:53` DNS-over-TCP | 실제 DNS 응답, `any-non-web-tcp` Allow 행 | 연결 실패, `any-non-web-tcp` Deny 행 |

- 판정 규칙
  - 차단은 탐침 결과와 방화벽 로그의 Deny 행이 **둘 다** 있어야 인정한다. Audit 회차에서 같은 탐침이 목적지에 닿은 것이 양성 대조다.
  - `redirect`는 따라가지 않는다. TLS 검증은 끈 적이 없다.
  - 결과는 `ops/reports/egress-probe-<UTC>/probe.json`에 남긴다. 기존 `sandbox-probe` 보고서 형식을 따른다.
- `snet-agents`에서는 우리 코드를 실행할 수 없어 차단 탐침이 없다. 대신 에이전트 실행 성공과 그 서브넷 원본의 방화벽 로그(허용·would-deny 목록)로 확인한다. 이 차이는 한계에 적는다.

### 회귀 관문 (Enforced에서 모두 통과해야 완료)

- `ops smoke` 통과
- 합성 신청 1건이 assemble → assess(분석가·검토자) → 결정까지 진행
- 콘솔 로그인, 신청 상세, 시스템 화면(ARM 호출) 동작
- `job-wake` 정상 실행 1회 이상, `job-rules`(규칙 상태 조회) 1회
- 콘솔 `/system`에서 Log Analytics 조회(`api.loganalytics.io`)와 Resource Health 조회 결과가 표시됨
- 분석가 Sandbox 런타임: `ANALYST_CODE_RUNTIME=sandbox` 경로를 쓰는 평가 Job 또는 `sandbox probe`로 Sandbox 생성 1회
- Enforced 전환 뒤 24시간 동안 `alert-egress-denied` 발화를 검토한다. 발화가 있으면 원인을 기록한다(정당한 호출이면 허용 목록 PR, 아니면 차단 유지).
- 워커 주체 오류 증가가 없어야 한다(App Insights 예외·의존성 실패를 전환 전후로 비교).

### 방화벽 가용성

- 테넌트 비용 자동화(서비스 주체 `da847d8c…`)가 매일 밤 App Gateway를 정지한다(2026-12-02 Activity Log).
  - 같은 자동화가 방화벽도 할당 해제하는지는 아직 알 수 없다. 구독에 방화벽 선례가 없기 때문이다.
  - 방화벽이 할당 해제되면 두 서브넷의 송신이 Entra까지 모두 끊긴다.
- 대응(제 판단)
  - Audit 관찰 기간에 반드시 밤을 한 번 넘긴다. 다음 날 Activity Log와 방화벽 `ipConfigurations`를 확인한다.
  - `python -m ops smoke`가 방화벽 상태를 확인한다(`audit`·`enforced`일 때). `provisioningState`가 `Succeeded`이고 사설 IP가 `192.168.8.4`인지 본다. 아니면 무엇을 해야 하는지 안내하며 실패한다.
  - 방화벽 `FirewallHealth` 지표가 90% 미만이면 울리는 지표 경보 `alert-egress-firewall-health`를 Sev1로 둔다. Activity Log 경보에는 심각도가 없어 지표 경보로 정했다(계획 단계 판단).
  - 자동화가 방화벽을 건드린다고 확인되면 이 설계를 멈춘다. 그런 다음 예외 태그를 요청할지, 기능 플래그로 롤백할지 사용자에게 묻는다.
- 테넌트 자동화는 NSG 없는 서브넷에 `<vnet>-<subnet>-nsg-<region>` 이름의 NSG를 붙인다(다른 리소스 그룹의 2026-12 Activity Log).
  - 방화벽 서브넷 두 개는 NSG를 붙일 수 없는 서브넷이다. 그래서 provision 뒤와 다음 날, 이 두 서브넷에 NSG가 붙지 않았는지 확인한다.
  - 붙었다면 다음 provision이 VNet PUT으로 연결을 풀고, 이 사실을 배포 기록에 남긴다.

### 롤아웃 순서

별도 검증 환경 없이 `rg-amalend`에 바로 적용한다. 구현이 끝나는 대로 적용하며, 가까운 데모 일정은 없다(사용자 결정, 2026-12-29).

1. Bicep·테스트 PR을 병합한다.
2. `EGRESS_MODE=standby`로 provision해 방화벽을 만든다. 송신 경로는 아직 그대로다.
3. `EGRESS_MODE=audit`로 provision해 경로를 붙인다. smoke와 탐침(audit)을 돌린다.
4. 회귀 관문 시나리오를 audit에서 한 번 돌리고, `rcg-catchall` 행을 모은다. 관찰은 `job-wake` 주기와 밤 하나를 넘겨 최소 24시간 동안 한다.
5. would-deny 목록을 검토하고, 정당한 목적지만 허용 목록 PR로 추가한다.
6. `EGRESS_MODE=enforced`로 provision한다. 탐침(enforced)과 회귀 관문을 돌린다.
7. 문제가 있으면 즉시 `audit`로 되돌린다. 경로 자체가 문제면 `standby`로 되돌린다.
8. 문서와 배포 기록을 남긴다.

### 문서

- 새 ADR `ADR-016-agent-egress-firewall.md`
  - 맥락: 글과 prompt agent의 불일치
  - 결정, 허용 목록 표, 대안(B·C) 기각 이유
  - 재검토 조건: Hosted Agent 전환 시 RAI `egressPolicy`로 이전, 앱별 구분이 필요해질 때 서브넷 분리, TLS 검사 요건 시 Premium
  - `docs/adr/README.md` 목록에도 추가한다.
- `limitations.md` 301행: 송신 통제 항목을 갱신한다. 잔여 위험도 적는다.
  - ARM·Entra는 전역 엔드포인트라 다른 테넌트 리소스로 가는 경로를 FQDN으로는 막지 못한다.
  - 앱별 구분이 없다.
  - Agent 서브넷에는 차단 탐침이 없다.
- `security/threat-model.md`: 데이터 유출(정보 노출) 행에 송신 통제를 완화책으로 추가한다.
- `architecture.md`
  - 서브넷 표와 166행 NSG 설명(서브넷 7개, NSG 5개 유지, 방화벽 서브넷 2개)
  - 리소스 표에 방화벽을 추가한다.
- `cost-model.md`: 방화벽 추정 월 약 $300를 "측정 고정비 미포함 추정"으로 표시한다. 다음 7일 측정에서 실측으로 바꾼다.
- `runbook/deploy.md`: `EGRESS_MODE` 네 단계 전환, 롤백, 탐침·검토 명령, `off` 전환 뒤 남은 방화벽 리소스 정리 절차
- `runbook/deploy-history.md`: 날짜별 기록(Audit 결과, 추가한 FQDN, Enforced 탐침·회귀 결과)
- `evidence.md`: A3 행에 탐침 보고서 링크를 추가한다.

## 빌더에게 남긴 것

- 탐침을 `cae-int` 안에서 실행하는 방법. 기존 `job-smoke`·`opsjob` 패턴 중 맞는 것을 고른다(Job 실행 명령 재정의 또는 새 하위 명령).
- 방화벽 로그 상관 조회 쿼리의 구체 형태와 지연 처리. 진단 로그는 수 분 늦게 들어오므로 재시도한다.
- 인프라 테스트 배치. `tests/infra/test_network.py` 확장 또는 새 파일 중에서 고른다. 검사할 것:
  - 서브넷 주소
  - 경로 테이블 연결 대상
  - 기본 경로 다음 홉
  - 허용 목록 정확 일치
  - 금지 와일드카드 부재
  - Audit/Enforced 변형별 `rcg-catchall` 두 컬렉션의 `action`, 네트워크 catch-all에 TCP 80·443이 없음
  - `off`·`standby` 변형(방화벽 유무, 경로 미연결)
  - 경보 존재
- Bicep 모듈 경계(예: `modules/egress-firewall.bicep`)와 이름 규칙(`names` 사전)
