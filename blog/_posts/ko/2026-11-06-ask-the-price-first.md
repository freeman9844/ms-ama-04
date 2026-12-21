---
layout: post
title: "켜 두면 한 달에 얼마예요?"
date: 2026-11-06 09:00:00 +0900
lang: ko
ref: day-11
days: "2026-11-06 – 2026-11-07"
permalink: /ko/day-11/
summary: "맨 앞에 웹 방화벽(WAF)을 넣어 달라고 하기 전에 한 달 비용부터 물었더니, 그 숫자가 설계 선택지 하나가 됐습니다. 실제 배포에서는 계획이 놓친 두 가지를 고쳐야 했고, 월 고정비와 신청 한 건당 AI 비용은 따로 재야 하는 가격이었어요."
---
안녕하세요. [지난 글](../day-10/)을 끝으로 다른 시도들의 기록은 더 없고, 이제 본선 하나만 남았습니다. 그 글에서 에이전트는 API 게이트웨이를 붙인 뒤 신청 한 건당 비용이 얼마나 늘었는지 숫자로 알려 줬는데요, 이번 이틀은 아예 돈 이야기로 시작했습니다. 아키텍처 맨 앞에 웹 방화벽(WAF)을 넣어 달라고 하기 전에, 켜 두면 얼마인지부터 물었거든요. 해 보니 WAF를 단 Application Gateway를 켜 두는 월 고정비와 신청 한 건이 모델을 부르며 쓰는 비용은 단위가 다른 가격이었습니다. 앞의 것은 넣을지 말지 고르는 데 쓰였고, 뒤의 것은 실제 호출 경로에서 다시 재 봐야 했습니다.

## 만들어 달라고 하기 전에

심사역 콘솔은 외부 Container Apps 환경에서 제 IP만 허용한 채 돌아가고 있었습니다. 다음으로 하고 싶었던 건 아키텍처 맨 앞에 Application Gateway WAF v2를 두는 것이었습니다.

그런데 만들어 달라고 하기 전에, 먼저 다른 걸 물었습니다.

## 가격부터 묻고, 선택지 옆에 놓인 비용

> "appgw v2 와 waf 를 제일 앞에 넣으면 비용이 얼마나 증가될까요? 그리고 테스트 환경을 안지우고 나두면 매달 얼마정도의 비용이 나올까요?"

2분 뒤 답이 왔습니다. WAF 게이트웨이를 넣으면 월 약 **$370**이 늘고, 테스트 환경을 지금 상태로 두면 월 약 **$410**이 나온다는 것. 두 값 모두 Korea Central 공시 단가와 Cost Management의 실제 청구 내역(10/31~11/05)으로 계산했다고 밝혔습니다. 대부분은 WAF v2 고정비(시간당 $0.486, 월 약 $355)였고, 이 고정비는 트래픽이 없어도 나간다고 덧붙였습니다. WAF 없는 Standard v2라면 월 약 $210이라는 비교도 같이 왔고요.

1분 뒤에 진짜 요청을 했습니다.

> "아키텍처 제일 앞에  App Gateway WAF v2 를 추가해주세요"

그럼 에이전트가 바로 만들기 시작했을까요? 아니었습니다. 브레인스토밍으로 넘어가 선택지가 달린 질문을 네 개 던졌습니다. 먼저, 누가 들어올 수 있어야 하나. 데모는 로그인이 꺼져 있어서(고정 심사역 역할) 인터넷 전체에 열면 누구나 승인 버튼을 누를 수 있다고 했습니다. 저는 제 IP만 골랐습니다. 다음으로 HTTPS는 자체 서명, 콘솔은 내부 환경에 두기로 했습니다. 마지막 질문은 WAF 모드, 그리고 또 비용이었습니다. "켜져 있는 동안 월 약 $370가 고정으로 나옵니다." 저는 Prevention 모드로 가되 SQLi/XSS 차단을 데모에서 보여 줄 필요는 없다고 답했고, 비용은 늘 켜 두는 쪽을 골랐습니다.

아마 이 두 번째 가격 안내가 핵심이었던 것 같습니다. 숫자가 나중에 청구서로 놀라게 하는 게 아니라, 보안 선택지 옆에 나란히 놓인 설계 선택지 하나가 됐으니까요.

spec은 새벽 1시 13분에 커밋됐습니다. 이어서 plan을 쓰던 에이전트가 자기 spec과 부딪히는 점을 찾아 멈췄습니다. 테넌트 정책이 Key Vault 공용 접근을 강제로 꺼 버려서, 설계대로라면 인증서 단계가 동작하지 않는다는 것. 개인 키를 디스크에 남기지 않는 대안을 내밀었고, 저는 그걸 골랐습니다.

plan은 오전 7시 53분에 Task 7개로 완성됐고, 실행은 서브에이전트 방식으로 골랐습니다. Task마다 새 구현 에이전트가 만들고, 또 다른 새 리뷰어가 검토하는 식입니다. 7시 54분부터 9시 2분까지 Task 1–6이 이 고리를 돌았습니다. 리뷰어가 찾은 Important는 딱 하나. 문서의 빠른 시작 순서가 게이트웨이가 생기기 전에 smoke 점검을 돌린다는 것이었고, 한 번에 고쳐졌습니다. 이때 통과한 테스트는 1,949개였습니다.

## 맨 앞에 선 게이트웨이의 모양

[spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-06-appgw-waf-design.md)과 [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-06-appgw-waf.md), 그리고 오전에 커밋된 [ADR-011](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-011-appgw-waf-entry.md)을 모아 보면 구성은 이렇습니다. 공용 IP → Application Gateway WAF v2 → VNet 안쪽 internal Container Apps 환경의 콘솔. WAF는 Prevention 모드에 Microsoft 기본 규칙 집합(DRS) 2.1을 걸어, 탐지만 하지 않고 실제로 막습니다([Application Gateway의 WAF](https://learn.microsoft.com/azure/web-application-firewall/ag/ag-overview)).

제 IP만 들어오게 하는 일은 WAF 사용자 지정 규칙이 맡았습니다([사용자 지정 규칙 만들기](https://learn.microsoft.com/azure/web-application-firewall/ag/create-custom-waf-rules), [`infra/modules/appgw.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/appgw.bicep)).

```bicep
name: 'allowOperatorOnly'
priority: 10
ruleType: 'MatchRule'
action: 'Block'
matchConditions: [ {
  matchVariables: [ { variableName: 'RemoteAddr' } ]
  operator: 'IPMatch'
  negationConditon: true // API 철자 그대로(오타가 정식 이름)
  matchValues: [ empty(allowedIp) ? '192.0.2.0/32' : '${allowedIp}/32' ]
} ]
```

"운영자 IP가 *아니면* 차단"이고, 관리 규칙보다 먼저 평가됩니다. 허용 IP가 비어 있으면 TEST-NET 주소만 남아 아무도 못 들어옵니다(fail-closed). 이 제한을 NSG가 아니라 WAF에 둔 이유도 ADR에 적혀 있습니다. 허용되지 않은 사람은 시간 초과가 아니라 403을 받아서, 막힌 건지 고장 난 건지 바로 구분된다는 것.

## 계획이 놓친 두 가지, 밤사이 꺼진 게이트웨이, 비어 있던 평가

Task 7은 실제 배포였습니다. 기존 콘솔과 외부 환경을 지우는 데서 시작하는데, 그 앞에서 에이전트가 다시 물었습니다. 콘솔이 30~60분쯤 멈추고, 게이트웨이가 월 약 $370 고정비를 더한다고요. 승인했습니다.

**먼저, 계획에 잘못된 가정이 있었습니다.** 첫 배포 실행이 632초 만에 `ApplicationGatewayNetworkIsolationRequiresSubnetDelegation`으로 실패했습니다. 이 구독은 App Gateway 네트워크 격리 기능이 켜져 있어서 게이트웨이 서브넷을 위임해야 했던 거죠. 에이전트는 "계획이 서브넷에 위임이 필요 없다고 잘못 가정했다"고 그대로 말했습니다. plan 결함으로 기록하고, 작은 수정을 새 서브에이전트에게 넘겼습니다. 네트워크 격리를 쓰는 Application Gateway는 게이트웨이 서브넷을 `Microsoft.Network/applicationGateways`에 위임해야 하는데([프라이빗 배포](https://learn.microsoft.com/azure/application-gateway/application-gateway-private-deployment)), 9시 54분 수정이 Bicep의 서브넷 정의에 그 위임 한 줄을 넣은 것이었습니다.

**다음으로, 인터넷에서 들어오지를 못했습니다.** 두 번째 실행은 1,468초. 게이트웨이는 Running, 백엔드도 Healthy인데 밖에서 80/443이 시간 초과였습니다. NSG 없는 서브넷에 테넌트 정책이 자기 NSG를 붙였고, 그 NSG가 게이트웨이 관리 트래픽만 허용하고 있었습니다. 임시 허용 규칙으로 원인을 확인한 뒤에도 에이전트는 거기서 멈추지 않았습니다. "IaC로 남기지 않으면 정책 NSG가 이 수정을 되돌릴 것"이라며 두 번째 수정 서브에이전트가 서브넷 NSG를 Bicep에 넣었습니다. 10시 36분에 들어간 `nsg-appgw`의 인바운드 허용은 세 줄입니다. 게이트웨이 관리용 `GatewayManager`의 TCP 65200–65535, 상태 프로브용 `AzureLoadBalancer`, 그리고 인터넷의 80/443([인프라 구성](https://learn.microsoft.com/azure/application-gateway/configuration-infrastructure)). IP 제한은 여기 두지 않고 앞서 본 WAF 규칙에 맡겼습니다. 세 번째 실행은 479초였습니다.

그다음엔 제 IP가 바뀌어서 저도 WAF에 막혔고, 허용 IP를 고치고 나서야 들어갔습니다. 그 덕에 설계가 의도한 동작도 확인됐습니다. [배포 기록](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md)에 따르면 WAF 로그에는 `allowOperatorOnly` 차단 5건이 403으로 남았고, 같은 기간 DRS 관리 규칙의 탐지는 0건이었습니다. 정상 요청을 관리 규칙이 잘못 막은 흔적은 없었다는 뜻입니다. 다음 날 낮 12시 47분, 콘솔이 또 열리지 않았습니다.

> "테스트를 위해 콘솔에 접속했는데 안되요. ip 확인후 콘솔 접근가능하게 해주세요"

원인은 두 가지였습니다. IP가 또 바뀌었고, 게이트웨이가 새벽 00:52에 우리 리소스 그룹 밖의 ID에 의해 멈춰 있었습니다. 에이전트는 테넌트의 비용 절감 자동화로 추정했는데, 제 기록으로는 확인할 수 없습니다. 늘 켜 두겠다고 고른 게이트웨이가 밤사이 꺼져 있었던 셈입니다.

**싼 모델은 동작하지 않았습니다.** 같은 날 이렇게 부탁했습니다. "분석 에이전트는 gpt-6.1 sol 로 변경해주세요." 에이전트는 GlobalStandard 쿼터가 같은 구독의 다른 리소스 때문에 이미 소진됐다고 알렸고, 백만 토큰당 단가도 확인해 줬습니다. gpt-6.1-sol은 입력 $2·출력 $10, gpt-5.6-sol은 $4·$20. 그러다 콘솔에서 이상한 걸 봤습니다.

> "최근 2건에 대해서 심사역 대기 단계인데 '에이전트 평가가 아직 없습니다.' 그 원인을 밝혀주세요. 심사역이 평가하기 전에 에이전트 평가가 있어야 그걸 근거로 심사가 가능합니다."

원인은 이랬습니다. API Management 게이트웨이의 chat completions 경로에서 gpt-6.1-sol이 함수 도구와 추론을 함께 쓰는 호출을 400 오류로 거부했고, 예전 설계는 평가가 없어도 플래그만 남기고 심사역에게 넘겼습니다. 기록에 남은 오류 문구는 "Function tools with reasoning_effort are not supported for gpt-6.1-sol in /v1/chat/completions"였습니다. 추론 모델은 모델마다 지원하는 매개변수와 API가 조금씩 다른데([추론 모델](https://learn.microsoft.com/azure/ai-foundry/openai/how-to/reasoning)), 실측해 보니 같은 gpt-6.1-sol도 게이트웨이 없이 `/responses`로 직접 부르면 성공했습니다. 문제는 모델 하나가 아니라 모델과 호출 경로의 조합이었던 거죠. 제가 처음 고른 수정안은 모델이 지원하지 않았고, 다음 질문은 영어로 왔습니다. 그래서 답 칸에 "한글로 설명해주셍"이라고 썼습니다(오타 그대로입니다). 한글로 정리된 실측 결과를 보고 저는 gpt-5.6-sol을 골랐습니다. 단가가 두 배인 쪽입니다.

## 코드로 남긴 수정, 평가 관문, 건당 비용 재 보기

**이제 배포 쪽입니다. 현장에서 고친 것은 코드로 남겼습니다.** 두 수정 모두 테스트가 같이 들어갔습니다. 브랜치 전체 최종 리뷰는 Critical·Important 없이 승인, 선택 사항인 Minor 두 개였고, 테스트 1,950개가 통과했습니다. push 전에는 역시 물어봤고요. 그다음 제가 정리 두 가지를 부탁했습니다. "서브넷에 붙어있지 않은 NSG 는 지워주세요"(5개 삭제, 사용 중인 3개는 남김), 그리고 "현재까지 내용중 필요한 부분은 spec 을 업데이트 해주세요". spec에는 이제 계획과 달라진 점이 남아 있습니다.

**평가 누락에는 관문을 세웠습니다.** 평가가 없으면 한 번 더 시도하고, 그래도 없으면 신청을 심사역에게 넘기지 않고 실패로 끝냅니다. 오후 2시 31분 커밋의 핵심은 이 몇 줄입니다.

```python
ASSESS_ATTEMPTS = 2
...
error = yield from _assess(ctx, retry, doc, consent["consent_id"], underwriting, tags)
if error is not None:
    # 심사역은 에이전트 평가를 근거로 결정한다. 평가 없이 심사역 대기로 넘기지 않는다.
    return (yield from _fail(ctx, retry, doc, "assess_credit", RuntimeError(error)))
```

배포에서 한 번 더 걸린 건 쿼터였습니다. 같은 구독의 다른 리소스가 gpt-5.6-sol GlobalStandard 쿼터 250 중 100을 쓰고 있어, 첫 배포 창 열기가 `InsufficientQuota`로 실패했고 배포 용량을 150으로 낮춘 뒤에 성공했습니다([쿼터와 한도](https://learn.microsoft.com/azure/ai-foundry/openai/quotas-limits)). smoke 테스트에서는 28.5초 만에 실제 평가가 생성됐고, 그 뒤 20분 동안 예외 로그는 0건이었습니다.

**나머지는 과제 원문에 대 보게 했습니다.** 오후 4시, 과제 원문과 채점 기준을 참고해 지금 시스템에서 개선할 점을 검토해 달라고 했고, 두 항목을 골랐습니다. 첫째는 거의 모든 신청에 붙던 불일치 플래그(한 측정에서 24건 중 24건)였습니다. 이틀치 트레이스 161건 중 데이터 수집 에이전트가 `complete`로 보고한 건 17건뿐이었는데, 입력에 동의 범위와 원천 이름이 따로 들어가 모델이 원천 두 개를 범위 밖으로 보고 건너뛴 게 원인이었습니다. 원천별 동의로 표기를 바꾸자(`profile(account 동의), transactions(account 동의), …`) 새 신청 9건 모두 플래그가 없었습니다. 에이전트는 표본이 작다는 말도 붙였습니다. 둘째는 과장 표현 바로잡기. 비즈니스 케이스 문서를 새로 쓰고, 문서에서 과하게 주장하던 표현을 낮췄습니다.

저녁에는 이렇게 물었습니다. "다음으로 변화가 적게 효과를 줄수 있는 업데이트는 무엇인가요?" 재측정을 골랐고, 하나를 더 부탁했습니다.

> "load 테스트 개수가 너무 많은거 같습니다. 기존 데이터를 밀어내서 화면에 표시가 안됩니다. 10개 정도로 load 테스트는 줄여주실래요?"

결과는 또 다른 종류의 가격을 보여 줬습니다. 이전 gpt-5.4 기준선과 비교하면 gpt-5.6-sol은 단가가 더 높은데도, 신청 한 건당 AI 비용은 $0.0939에서 $0.0738로 내려갔습니다. 분석가 호출이 신청당 8.4회에서 4.3회로 줄었기 때문입니다. 에이전트는 부하 10건, 평가 8케이스 1회라 경향으로만 봐야 한다고 선을 그었습니다.

돌아보면 이틀 내내 가격이 따라다녔습니다. 처음엔 제 질문으로, 다음엔 설계 질문 안에서, 삭제 직전에 다시 한 번, 그리고 마지막엔 측정값으로요. 먼저 물었기 때문에 그 숫자는 청구서가 아니라 제가 고를 수 있는 선택지로 왔습니다. 그리고 월 비용, 토큰 단가, 건당 비용은 서로 다른 가격이었고, 이번에 어느 쪽이 중요한지는 재 보고 나서야 알 수 있었습니다.

## 오늘의 교훈

"추가해 줘"보다 "켜 두면 한 달에 얼마예요?"를 먼저 묻자. 그리고 돌리기 시작하면 단가가 아니라 건당 비용을 재 보자.
