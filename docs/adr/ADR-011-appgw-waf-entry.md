# ADR-011: 콘솔 진입점을 Application Gateway WAF v2로

## 상태
채택(2026-11-06) · as-built. [ADR-006](ADR-006-two-container-apps-environments.md)의 "외부 환경에 콘솔" 부분을 대체한다.

## 맥락
심사역 콘솔은 외부 Container Apps 환경(`cae-web`)의 ingress IP 허용 목록과 Entra 로그인으로만 막혀 있었다. 인터넷 진입점에 L7 방어(OWASP 규칙, 요청 본문 검사)와 진입 로그가 없었고, 운영 아키텍처 문서에는 App Gateway WAF v2를 "운영 전환 시 구축"으로만 적어 두었다. 이번에 데모에서도 실제로 구축한다(스펙 `docs/superpowers/specs/2026-11-06-appgw-waf-design.md`).

## 결정
- 공용 IP(`pip-agw-*`, DNS 레이블) → Application Gateway WAF_v2(`agw-*`, `snet-appgw` 192.168.7.0/24, 자동 확장 0–2) → HTTPS → 내부 환경 `cae-int`의 `ca-console`. `cae-web`과 `snet-apps-web`은 지운다.
- WAF 정책(`waf-*`): Prevention, OWASP DRS 2.1(2026-12-23부터 DRS 2.2·Bot Manager 1.1·HTTP DDoS 1.0, 아래 개정), 사용자 지정 규칙 `allowOperatorOnly`(운영자 IP가 아니면 차단, 비면 TEST-NET만 허용해 fail-closed). 운영자 IP는 `CONSOLE_IP`(`window open`이 설정)에서 온다.
- TLS: 자체 서명 인증서. MCAPS 정책이 Key Vault 공용 접근을 막으므로 ops가 PFX를 메모리에서 만들어 제어면 ARM PUT으로 Key Vault 비밀 `appgw-console`에 쓰고(`src/ops/appgw_cert.py`), 게이트웨이는 사용자 할당 ID `id-appgw-*`(그 비밀 범위의 Key Vault Secrets User, 2026-12-20부터 볼트 범위 아님)로 Private Endpoint를 거쳐 읽는다.
- 인증서 비밀 ID(`APPGW_CERT_SECRET_ID`)가 없으면 공용 IP만 만든다. 첫 `window open`은 프로비저닝 → 인증서 → 두 번째 프로비저닝으로 게이트웨이를 만든다.
- Easy Auth는 리디렉션 URI를 게이트웨이 이름으로 두고, `forwardProxy`(Custom, `X-Original-Host`)로 원래 호스트를 읽는다. HTTP는 HTTPS로 영구 리디렉션한다. 진입·WAF 로그는 Log Analytics(`AGWAccessLogs`, `AGWFirewallLogs`)로 보낸다.

## 검토한 대안
| 대안 | 장점 | 기각 이유 |
|---|---|---|
| 기존 ingress IP 허용 목록 유지 | 비용 0 | L7 방어·진입 로그 없음. 과제의 "앞단 WAF" 요구 미충족 |
| Front Door Premium + WAF | 전역 엣지, 관리형 인증서 | Private Link 원본에 Premium 필요(월 고정비가 더 큼), 내부 ACA 원본 구성 복잡 |
| Key Vault 인증서 개체(`az keyvault certificate create`) | 갱신 자동화 | 데이터 평면이라 공용 접근이 막힌 Key Vault에 운영자 PC에서 닿지 않음 |
| 인증서를 Bicep 파라미터로 직접 전달 | 단계 하나 | PFX가 배포 기록에 남음. 비밀 노출 |
| 운영 시간에만 게이트웨이 생성 | 비용 절감 | 생성에 수십 분, 상시 진입점이라는 요구와 충돌 |

## 결과
- 인터넷에서 콘솔에 닿는 길은 게이트웨이 하나뿐이고, 운영자 IP 밖 요청은 WAF가 403으로 막는다. 콘솔 컨테이너는 VNet 밖에서 직접 닿지 않는다.
- 월 고정비가 약 $370 늘어난다([비용 모델](../cost-model.md)).
- 자체 서명이라 브라우저 경고가 뜬다. 운영 전환 시 공인 CA 인증서와 사용자 도메인으로 바꾼다.
- 첫 `window open`이 두 번 프로비저닝해 더 오래 걸린다. 인증서 갱신(만료 30일 전)은 `window open`이 처리하고, 게이트웨이는 버전 없는 비밀 ID를 주기적으로 다시 읽는다.
- 테넌트 정책이 NSG 없는 서브넷에 기본 거부 NSG를 붙여 80/443이 시간 초과되므로, `nsg-appgw`를 직접 소유한다(GatewayManager·AzureLoadBalancer·Internet 80/443 허용). IP 제한은 NSG가 아니라 WAF 사용자 지정 규칙이 맡아 비운영자는 시간 초과가 아닌 403을 받는다. 게이트웨이 서브넷은 `Microsoft.Network/applicationGateways`로 위임해야 한다(네트워크 격리).
- 2026-12-01 확인: 테넌트 비용 자동화가 매일 밤 게이트웨이를 멈춘다. `ops smoke`는 시작 전에 `Stopped`면 다시 켠다(`src/ops/console_access.py:102` `ensure_gateway_running`, 약 6분).
- 2026-12-20(PR #146): 게이트웨이가 재작성 규칙 `client-ip`(`set-x-forwarded-for`)로 클라이언트가 보낸 `X-Forwarded-For`를 자기가 본 주소로 덮어쓴다(`infra/modules/appgw.bicep:164-181`·`:202`). 콘솔 로그인 시도 제한이 첫 주소를 쓰기 때문이다. `id-appgw`의 Key Vault 권한은 볼트 범위에서 `appgw-console` 비밀 범위로 줄였다(`infra/resources.bicep:247`). 같은 배포 뒤 `nsg-functions`를 지워 NSG는 5개가 됐다([배포 기록](../runbook/deploy-history.md#2026-12-20-콘솔-csrf조회-상한app-gateway-인증서-범위-축소-배포pr-146-58fae80a)).
- 2026-12-20(PR #150): 데모 사이 대기 비용을 줄이려고 게이트웨이를 일부러 정지해 두었다. 그동안 콘솔 URL은 쓸 수 없고, `ops smoke`가 다시 켠다. "상시 진입점"이라는 결정은 그대로이고, 정지는 데모 운영 선택이다([배포 기록](../runbook/deploy-history.md#2026-12-20-고정비-산출-방식-변경app-gateway-정지pr-150-91973468)).

## 테스트 기간 예외(2026-11-27)
- 운영자 출구 IP가 연결마다 바뀌어 테스트 중 WAF 예외를 반복해야 했다. 테스트 기간에는 `python -m ops waf ip-filter off`로 사용자 지정 규칙 `allowOperatorOnly`만 `Disabled`로 두고(azd 환경 `WAF_IP_FILTER=false`, `infra/modules/appgw.bicep`의 `ipFilter`), 관리 규칙(Prevention)은 그대로 둔다.
- 그동안 진입은 데모 로그인 비밀번호(`CONSOLE_DEMO_PASSWORD`, 컨테이너 비밀)로 막는다. 비밀번호가 콘솔에 들어간 뒤에만 규칙을 끈다(`src/ops/console_access.py`). 데모 모드는 원래 "인증이 아니며 차단은 WAF IP 규칙"이었으므로(ADR-007), 이 기간에는 비밀번호가 유일한 앱 진입 통제다.
- 구축이 끝나면 `python -m ops waf ip-filter on`으로 되돌린다. 비밀번호는 남아 이중 통제가 된다.

## 2026-12-23 개정: 관리 규칙 세트 추가
- 포털에서 켠 관리 규칙 세트를 Bicep(`infra/modules/appgw.bicep`의 `managedRuleSets`)에 반영했다. 다음 프로비저닝이 되돌리지 않게 하기 위해서다.
  - 기본 규칙: DRS 2.1 → **DRS 2.2**(OWASP CRS 3.3.4 기반, 이상 점수 방식, 기본 PL1).
  - **Bot Manager 1.1**: 위협 인텔리전스 기반 악성 봇 차단, 정상 봇 허용, 미확인 봇 기록.
  - **HTTP DDoS 1.0**(Preview): 게이트웨이 전체 기준선과 IP별 기준선을 학습한다. 전체 임계를 넘을 때 기준을 넘은 IP를 15분 차단(penalty box)한다. 사용자 지정 규칙보다 먼저 평가되고, Preview 동안 IP 예외를 둘 수 없다.
- 채팅·번역 본문 인자(`question`, `history.*`, `texts`)의 예외는 DRS 2.2로 옮겼다. 942430과 2.2의 대체 규칙 99031005를 함께 뺀다. 둘 다 PL2라 2.2 기본값에서는 꺼져 있지만, PL2를 켜도 오탐이 다시 나지 않게 하려는 것이다.
- 남는 위험: 게이트웨이를 데모 사이에 정지해 두어 HTTP DDoS가 24시간 학습을 다 못 할 수 있다. 학습이 덜 된 상태에서 시연 중 요청이 몰리면 운영자 IP가 15분 차단될 수 있다. 시연 전 penalty box 지표와 `AGWFirewallLogs`의 `Microsoft_HTTPDDoSRuleSet` 기록을 확인한다([한계](../limitations.md#인증접근)).

## 재검토 조건
- 사용자 도메인·공인 인증서가 생기면 자체 서명과 브라우저 경고를 없앤다.
- 관리 규칙(DRS 2.2·Bot Manager·HTTP DDoS) 오탐이 콘솔 업무를 막으면 해당 규칙만 정책 제외로 둔다.
- HTTP DDoS 규칙 세트가 정식 출시되면(IP 예외 지원 포함) 운영자 IP 예외와 민감도를 다시 본다.
- 여러 지역·전역 사용자가 생기면 Front Door를 다시 검토한다.

## 근거
- 스펙: `docs/superpowers/specs/2026-11-06-appgw-waf-design.md`
- IaC: `infra/modules/appgw.bicep`, `infra/resources.bicep`
- 인증서: `src/ops/appgw_cert.py`, `src/ops/window.py`
- IP 규칙 토글·게이트웨이 재시작: `src/ops/console_access.py`(`ensure_gateway_running`)
- 테스트: `tests/infra/test_appgw.py`, `tests/ops/test_appgw_cert.py`, `tests/ops/test_console_access.py`
- 배포 기록: [deploy-history](../runbook/deploy-history.md)
