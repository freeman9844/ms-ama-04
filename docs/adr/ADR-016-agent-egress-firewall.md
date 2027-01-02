# ADR-016: 에이전트 송신(egress) 통제 — Azure Firewall Basic 허용 목록

## 상태
채택(2026-12-29). 코드·인프라·테스트를 반영했고, 라이브 `rg-amalend`는 2026-12-29에 `standby` → `audit`로 전환해 허용·차단 탐침을 통과했다([배포 기록](../runbook/deploy-history.md#2026-12-29-에이전트-송신-방화벽-audit-전환pr-202203204-6451b939)·[증거](../evidence.md) A3). **데모 기간에는 `audit`로 유지한다.** 목록 밖 송신은 막지 않고 `rcg-catchall` 행과 Sev3 경보로만 남긴다. `enforced` 전환은 운영 전에 별도 요청을 받아 진행하며, 조건과 절차는 [배포 런북](../runbook/deploy.md#enforced-전환운영-전-별도-요청)과 [운영 전환 체크리스트](../limitations.md#운영-전환-체크리스트)에 있다.

## 맥락
- 참고 글 [Control where your hosted agent connects with network egress](https://devblogs.microsoft.com/foundry/egress-controls-hosted-agent/)의 요점은 세 가지다. ① 목적지 판단을 에이전트 코드 밖의 이름 붙은 허용 목록에 둔다. ② Audit로 실제 호출을 관찰한 뒤 Enforce로 바꾼다. ③ 허용 탐침과 일부러 막힐 탐침을 함께 돌리고, 차단은 정책 로그와 목적지 수신 여부로 확인한다(TLS·DNS 실패만으로 차단을 인정하지 않는다).
- 글의 메커니즘(RAI 정책 `egressPolicy`)은 [Hosted Agent와 Copilot harness prompt agent에만 적용](https://learn.microsoft.com/azure/foundry/agents/how-to/add-hosted-agent-guardrails#network-egress-controls)되고 다른 prompt agent와 모델 배포에는 적용되지 않는다. AMALend 에이전트는 `kind: prompt`(`src/agents/runtime.py`)이고, 도구 루프는 `cae-int`(`snet-apps-int`)의 Container Apps 워커 안에서, Agent Service는 network injection된 `snet-agents`에서 돈다.
- 두 서브넷은 NSG 기본 규칙만 있어 인터넷 송신이 열려 있었다([한계](../limitations.md#운영-전환-체크리스트)의 열린 과제). 분석가 코드 실행 Sandbox만 egress Deny였다.
- 막으려는 위협: 의존성 공급망 침해·워커 결함으로 프로세스가 임의 URL(공격자 소유 `*.blob.core.windows.net` 포함)로 데이터를 보내는 경우, 프롬프트 주입이 미래의 HTTP 도구로 데이터를 내보내는 경우("A tool list is not a network boundary").
- 스펙: `docs/superpowers/specs/2026-12-29-agent-egress-firewall-design.md`.

## 결정
글의 세 원칙을 **네트워크 계층**에서 재현한다(A안).

- **경로:** `snet-apps-int`·`snet-agents`에만 경로 테이블 `rt-egress`(`0.0.0.0/0` → `VirtualAppliance` `192.168.8.4`, `100.64.0.0/10` → `None`, BGP 전파 끔)를 붙인다. `100.64.0.0/10` 경로는 2026-12-29 audit 관찰에서 추가했다. 노드가 ACA 예약 대역(`100.100.0.211`·`100.100.193.56`, 포트 4430)으로 약 4분마다 7회씩 몰아서 시도했는데, 방화벽을 지나도 인터넷으로 나갈 수 없는 주소다. 그래서 방화벽 전처럼 버려 enforced의 Deny 경보 소음을 막는다. VNet 주소 공간은 시스템 경로가 그대로 처리해 PE·APIM·내부 환경 호출은 방화벽을 지나지 않는다. 다음 홉은 `AzureFirewallSubnet`(`192.168.8.0/26`)의 첫 사용 가능 IP로 고정하고(방화벽 출력 참조는 VNet과 순환), `ops smoke`가 실제 방화벽 사설 IP와 같은지 확인한다.
- **방화벽:** Azure Firewall Basic `azfw-<env>`, 정책 `afwp-<env>`(위협 인텔리전스 Alert), 관리 서브넷 `AzureFirewallManagementSubnet`(`192.168.8.64/26`)과 공용 IP 2개. 진단은 리소스별 테이블(`AZFWApplicationRule`·`AZFWNetworkRule`·`AZFWThreatIntel`)로 LAW에 보낸다. 코드는 `infra/modules/egress-firewall.bicep`.
- **허용 목록(`rcg-allow`, 우선순위 200):** 모두 애플리케이션 규칙 `Https:443`이다. Enforced에서 허용되는 송신은 이것뿐이다.

  | 규칙 컬렉션 | 원본 | 규칙 | FQDN | 쓰는 주체 |
  |---|---|---|---|---|
  | `platform` | 두 서브넷 | `entra-identity` | `login.microsoftonline.com`, `*.login.microsoftonline.com`, `*.login.microsoft.com`, `*.identity.azure.net` | 관리 ID 토큰, Agent Service 필수, 콘솔 로그인 |
  | `platform` | 두 서브넷 | `aca-platform` | `mcr.microsoft.com`, `*.data.mcr.microsoft.com`, `packages.aks.azure.com`, `acs-mirror.azureedge.net` | Container Apps 플랫폼 필수([ACA 방화벽 문서](https://learn.microsoft.com/azure/container-apps/use-azure-firewall)의 All scenarios). `snet-agents`(ACA 기반 Agent Service)는 2027-01-02에 추가했다. 약 6시간마다 다른 노드 IP에서 `mcr.microsoft.com`을 불러 `alert-egress-denied`(Sev3, 01-01 13:34Z\~01-02 07:19Z 4회)가 났다 |
  | `platform` | `snet-apps-int` | `law-ingest` | `<워크스페이스 ID>.ods.opinsights.azure.com`, `<워크스페이스 ID>.oms.opinsights.azure.com` | Container Apps 환경 로그. Job 결과 회수(`ContainerAppConsoleLogs_CL`)가 의존. 우리 워크스페이스만 |
  | `platform` | `snet-apps-int` | `aca-monitoring` | `koreacentral-shared.prod.warm.ingest.monitor.core.windows.net`, `qos.prod.warm.ingest.monitor.core.windows.net`, `gcs.prod.monitoring.core.windows.net`, `dc.services.visualstudio.com`, `koreacentral.ext.azurecontainerapps.dev`, `shavamanifestazurecdnprod1.azureedge.net`, `global.endpoint.security.microsoft.com`, `maupdateaccount3.blob.core.windows.net`, `gsm2451554233xt.blob.core.windows.net`, `gsm352849613xt.blob.core.windows.net`, `umsawbmnfl5f5fmcghvn.blob.core.windows.net`, `umsaml2mmglzwl4c0zk5.blob.core.windows.net`, `umsap1szlsbtpnmdglvb.blob.core.windows.net`, `umsa5cdsdzhbw0301dqx.blob.core.windows.net`, `umsatnsqctcnlmtrf1jn.blob.core.windows.net`, `umsaqttgkxpfsmkd5h4b.blob.core.windows.net`, `md-hdd-wf0t5zdz1sqs.z38.blob.storage.azure.net`, `md-hdd-cvb4nzw31hd2.z42.blob.storage.azure.net`, `md-hdd-gxwvttgb2bt4.z19.blob.storage.azure.net` | Container Apps 인프라 노드의 플랫폼 진단·제어부. 2026-12-29 audit review에서 추가했고, 와일드카드 대신 관찰한 이름만 연다. 뒤의 네 이름은 노드 에이전트가 수 시간 주기로 모든 노드에서 몰아서 부르는 확장 매니페스트·업데이트·진단 저장소로, 1시간 review에는 잡히지 않고 같은 날 `alert-egress-denied`(Sev3, 10:49Z·12:34Z)로 드러났다. 문서에 없는 플랫폼 호스트다([Microsoft Q&A](https://learn.microsoft.com/answers/questions/6097140/azure-container-apps-workload-profiles-behind-a-ud)). `global.endpoint.security.microsoft.com`(Defender for Endpoint)은 2026-12-31 노드 교체 때 모든 노드가 부른 고정 이름이라 2027-01-02에 추가했다. 같은 교체 때 새 노드가 부른 `umsa*`(6개)·`md-hdd-*`(관리 디스크 Blob 엔드포인트 3개)도 관찰한 이름 그대로 2027-01-02에 추가했다 |
  | `app` | 두 서브넷 | `app-insights` | `koreacentral-0.in.applicationinsights.azure.com`, `koreacentral.livediagnostics.monitor.azure.com`, `settings.sdk.monitor.azure.com` | 앱과 호스티드 에이전트의 OpenTelemetry 수집, SDK 설정 조회(`snet-agents`와 설정 조회는 2026-12-29 audit review에서 추가) |
  | `app` | `snet-apps-int` | `arm` | `management.azure.com` | 콘솔 시스템 화면(Resource Health), ops Job |
  | `app` | `snet-apps-int` | `log-query` | `api.loganalytics.io` | 콘솔 시스템 화면 `LogsQueryClient` |
  | `app` | `snet-apps-int` | `sandbox-dataplane` | `management.koreacentral.azuredevcompute.io` | 분석가 `run_python` Sandbox |

  금지: `*`, 접미사 `.windows.net`·`.azure.com`·`.azure.net` 와일드카드(문서 필수인 `*.identity.azure.net`·`*.login.microsoft*`만 예외), `*.blob.core.windows.net`·`*.blob.storage.azure.net`(다른 테넌트의 관리 디스크 업로드)·`*.servicebus.windows.net`·`*.vault.azure.net`·`*.documents.azure.com`. 이 서비스들은 PE로 가므로 공용으로 나간다면 우리 리소스가 아니다. 공용 Blob의 예외는 `aca-monitoring`의 플랫폼 소유 계정 9개와 관리 디스크 엔드포인트 3개(모두 정확한 이름)뿐이다. 방화벽 애플리케이션 규칙은 앞자리 와일드카드(`*.`)만 받아 `gsm*xt` 같은 패턴을 쓸 수 없으므로, 새 이름이 관찰되면 같은 방식으로 하나씩 더한다. `tests/infra/test_egress_firewall.py`가 목록과 금지 규칙을 고정한다.
- **catch-all(`rcg-catchall`, 65000):** 네트워크 규칙이 애플리케이션 규칙보다 먼저 처리되므로, 네트워크 컬렉션 `catchall-net`은 웹 포트를 뺀 TCP(`1-79`, `81-442`, `444-65535`)와 UDP·ICMP만, 애플리케이션 컬렉션 `catchall-web`은 `*`의 `Http:80`·`Https:443`을 잡는다. 그래서 웹 송신은 FQDN이 붙은 행으로 남는다. 모드에 따라 바뀌는 것은 두 컬렉션의 `action`뿐이고 그룹은 늘 존재한다(증분 배포가 빠진 리소스를 지우지 않아 Audit 허용이 남는 위험을 없앤다).
- **모드(`EGRESS_MODE`, azd 환경 값, 기본 `standby`):**

  | 값 | 방화벽 | 두 서브넷 경로 | catch-all | 용도 |
  |---|---|---|---|---|
  | `off` | 없음 | 없음 | — | 방화벽 없는 환경 |
  | `standby` | 있음 | 없음 | `Allow` | 첫 배포(방화벽 생성 10분+), 경로 롤백 지점 |
  | `audit` | 있음 | `rt-egress` | `Allow` | 관찰. 목록 밖 호출이 `rcg-catchall` Allow 행(would-deny)으로 남음. **데모 환경 유지 모드**(2026-12-29\~) |
  | `enforced` | 있음 | `rt-egress` | `Deny` | 차단. 목록 밖 호출이 `rcg-catchall` Deny 행으로 남음. 운영 전 별도 요청으로 전환 |

  방화벽 서브넷 두 개는 모드와 상관없이 둔다(서브넷이 VNet에 인라인이라 빼면 VNet PUT이 실패). 롤백은 차단 문제면 `audit`, 경로 문제면 `standby`다.
- **탐지:** `alert-egress-denied`(LAW 예약 쿼리, 15분, `rcg-catchall` 또는 Deny 행 1건 이상, `enforced`는 Sev2·그 밖은 Sev3 — SRE Agent 자동 조사는 Sev0\~2만 받아 Audit 관찰의 예상 발화가 조사를 부르지 않는다)와 `alert-egress-firewall-health`(`FirewallHealth` < 90%, Sev1). 둘 다 `ag-ops`로 보낸다.
- **경계 검증:** `python -m ops egress probe`가 `job-ops`(운영 이미지, `snet-apps-int`)에서 `OPS_TASK=egress-probe`로 허용 1개(`login.microsoftonline.com` OIDC 문서)와 차단 3개(`https://example.com/`, `http://example.com/`, `1.1.1.1:53` DNS-over-TCP)를 두드린다. 리디렉션은 따르지 않고 TLS 검증은 끄지 않는다. 인증서 검증 실패는 서버가 TLS로 응답한 것이라 도달로 센다(Basic은 TLS를 가로채지 않는다. 2026-12-29 audit 회차에서 Job 이미지 CA 번들이 `example.com` 체인을 믿지 않았다). 운영자 PC가 같은 시간대 `snet-apps-int`(`192.168.4.0/24`) 원본의 방화벽 행과 대조해(ACA 레플리카는 자기 IP를 링크 로컬 `169.254.x`로 보고 방화벽은 노드 IP를 기록하므로 레플리카 IP로는 맞출 수 없다. 탐침 목적지는 다른 앱이 쓰지 않는 주소라 서브넷 단위로도 구분된다), 도달 여부·`Action`·규칙 그룹이 모드의 기대와 **모두** 맞아야 통과로 본다(Audit 회차의 도달이 양성 대조). 결과는 `ops/reports/egress-probe-<UTC>/probe.json`. `python -m ops egress review --hours N`은 catch-all·Deny 흐름을 서브넷·목적지·포트별로 모아 허용 목록 보강의 근거로 남긴다(`egress-review-<UTC>/review.json`).
- **가용성:** 방화벽이 없거나 할당 해제되면 두 서브넷 송신이 Entra까지 끊긴다. `ops smoke`가 `audit`·`enforced`에서 smoke Job을 띄우기 전에 운영자 PC에서 ARM으로 방화벽 `provisioningState`=`Succeeded`와 사설 IP `192.168.8.4`를 확인하고, 아니면 `standby` 롤백을 안내하며 실패한다(Job은 송신이 끊긴 상태라 원인을 알려 주지 못한다).
- **텔레메트리:** Azure Monitor 내보내기의 statsbeat(SDK 자체 사용량 보고)는 리전과 무관한 수집 호스트(`westus-0.in.applicationinsights.azure.com` 등)로 나가 허용 목록에 넣지 않고 끈다(`APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL=true`, `src/shared/otel.py`). 앱 텔레메트리는 연결 문자열의 수집 엔드포인트로 그대로 간다.

## 검토한 대안
| 대안 | 장점 | 기각 이유 |
|---|---|---|
| B. NSG 서비스 태그(Internet 거부 + 필요한 태그만 허용) | 비용 0 | FQDN 단위 제어가 안 된다(`AzureActiveDirectory` 태그는 다른 테넌트 엔드포인트도 포함). Audit 모드가 없고 증거는 flow log뿐이다 |
| C. Hosted Agent 전환 + RAI `egressPolicy` | 글과 같은 방식 | 런타임 재작성과 사설 데이터 접근 재설계가 필요하다. 워커 코드·Agent Service 서브넷 송신은 여전히 남는다 |

## 결과
- 두 서브넷의 인터넷 송신이 이름 붙은 허용 목록 8규칙으로 좁혀지고, 목록 밖 호출은 규칙 그룹 이름이 붙은 로그 행과 경보로 드러난다.
- 데모(`rg-amalend`)는 `audit`라 지금 효과는 탐지까지다. 목록 밖 송신은 실제로 나가고 `rcg-catchall` 행과 Sev3 경보로만 드러난다. 차단은 운영 전 `enforced` 전환 뒤에 생기며, 그때 `ops egress probe`의 차단 기대(못 닿음 + Deny)를 다시 확인한다.
- 비용: Firewall Basic 시간당 $0.40 + 처리 GB당 $0.07 + 공용 IP 2개 ≈ **월 약 $300**(측정 고정비 대비 약 +28%, [비용 모델](../cost-model.md)). App Gateway처럼 평소에 정지할 수 없다.
- 남은 위험([한계](../limitations.md#운영-전환-체크리스트)): ARM·Entra는 전역 엔드포인트라 다른 테넌트 리소스로 가는 경로를 FQDN으로 막지 못한다. 같은 서브넷의 앱(워커·콘솔·정책·Mock·Job)을 구분하지 못한다. `snet-agents`에서는 우리 코드를 실행할 수 없어 차단 탐침이 없다(에이전트 실행 성공과 그 서브넷 원본의 방화벽 행으로 확인). Basic에는 TLS 검사·IDPS가 없다. `snet-apim`·`snet-appgw`·`snet-pe`와 Foundry `code_interpreter`는 범위 밖이다. **플랫폼 노드 교체:** 2026-12-31 08:25\~10:15Z에 `snet-apps-int` 노드가 바뀌면서(우리 ARM 변경 없음) 새 노드가 무작위로 보이는 이름의 플랫폼 저장소(`umsa*.blob.core.windows.net` 6개, `md-hdd-*.z*.blob.storage.azure.net` 3개)를 불렀다. 관찰한 이름은 그대로 허용했지만(와일드카드는 금지 규칙), 교체마다 이름이 바뀐다면 다음 교체 때 새 이름이 Sev3 경보 1회로 드러난다. 같은 시간대에 여러 노드 IP가 바뀌고 목적지가 이 두 패턴뿐이면 이 경우로 보고, 새 이름을 같은 방식으로 더한다. 이름이 반복되는지는 다음 교체에서 확인한다. `enforced`에서는 새 이름이면 노드 프로비저닝이 막힐 수 있어 전환 전 확인 항목이다.

## 재검토 조건
- 플랫폼 노드 호출은 수 시간 주기라 1시간 review로는 다 보이지 않는다. 허용 목록을 고친 뒤에는 `ops egress review --hours 24`로 한 주기 이상을 다시 본다.
- 운영 전환(실데이터 투입) 전: 별도 요청을 받으면 `ops egress review --hours 24` 이상에서 정당한 호출이 `rcg-catchall`에 남지 않았는지 확인하고 `enforced`로 올린다.
- Hosted Agent로 전환하면 RAI `egressPolicy`로 에이전트별 허용 목록을 옮긴다.
- 앱별 허용 목록 구분이 필요해지면 서브넷을 나눈다.
- TLS 검사·URL 경로 필터링 요건이 생기면 Firewall Premium으로 올린다.
- 테넌트 자동화가 방화벽을 할당 해제하거나 방화벽 서브넷에 NSG를 붙이면 예외 태그를 요청하거나 `standby`로 롤백한다.

## 근거
- 스펙·계획: `docs/superpowers/specs/2026-12-29-agent-egress-firewall-design.md`, `docs/superpowers/plans/2026-12-29-agent-egress-firewall.md`
- 인프라: `infra/modules/egress-firewall.bicep`, `infra/modules/network.bicep`, `infra/resources.bicep`, `infra/main.bicep`
- 코드: `src/opsjob/egress.py`, `src/ops/egress.py`, `src/ops/cli.py`
- 테스트: `tests/infra/test_egress_firewall.py`, `tests/infra/test_network.py`, `tests/opsjob/test_egress_job.py`, `tests/ops/test_egress.py`
