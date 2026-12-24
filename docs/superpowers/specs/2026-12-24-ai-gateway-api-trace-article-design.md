# AI Gateway의 API 호출 경로를 추적하는 기술 기고문 설계

**제목 제안:** We Were Already Using the Responses API. Why Did the Model Ask Us to Switch?

**독자와 목적.** Microsoft Foundry와 Azure API Management(APIM)를 사용하는 아키텍트가 모델 교체 과정에서 받은 오류를 어느 구간에서 조사해야 하는지 판단하도록 돕는다. 앱이 에이전트를 호출하는 API와 에이전트가 모델을 호출하는 API는 별개다. 모델 호환성은 실제 연결과 도구 조합으로 확인한다.

**선택한 접근.** 오류 전달·도구 라운드·비용을 두루 다루는 체크리스트는 활용 범위가 넓지만 각 실패를 깊게 설명하기 어렵다. 사용자가 고른 경로 추적 방식으로 한 가지 400 오류의 원인과 변경 전후를 보여 준다. 첫 글의 자동 확장이나 일반적인 게이트웨이 기능 설명은 반복하지 않는다.

**내용과 근거.**

1. [앱 코드](../../../src/agents/runtime.py)에서는 `/openai/v1/responses`를 호출하는데 일부 후보 모델에서 함수 도구와 추론을 함께 요청하면 Responses API를 사용하라는 오류가 발생한 상황으로 시작한다.
2. 앱 → Foundry Agent Service 호출은 그대로 두고 Foundry → APIM → 모델 경로를 변경 전후로 비교한다. [연결 정의](../../../infra/modules/foundry/gateway-connections.bicep)의 `target`, `deploymentInPath`, `upstreamSurface`와 [APIM 작업](../../../infra/modules/apim.bicep)을 짧게 발췌한다. 연결 선택은 [라우팅 코드](../../../src/agents/gateway.py)가 담당한다. APIM이 임의로 요청을 변환했다고 쓰지 않는다.
3. [기존 경로 평가](../../../eval/reports/compare-20261216T233751Z/compare.md), [탐침과 배포 기록](../../runbook/deploy-history.md), [새 경로 재평가](../../../eval/reports/compare-20261217T034807Z/compare.md)를 구분한다. 최초 후보 6개 모두 평가 결과를 내지 못했지만 원인이 모두 같지는 않았다. 새 경로에서 재평가한 후보는 2개이고 운영 모델은 유지했다. 합성 평가의 관측치를 API 자체의 품질 차이나 전체 모델군의 제약으로 일반화하지 않는다.
4. 독자가 다른 업무에서 쓸 점검 순서로 끝낸다. 실제 송신 경로 확인 → 필요한 도구와 추론을 포함한 최소 요청 → 업무 결과의 품질·지연·비용 평가.

**전달 방식 제안.** 첫 글처럼 영문 원고 `docs/ai-gateway-api-trace.en.md`와 한글 검토본 `docs/ai-gateway-api-trace.md`를 작성한다. 영문 1,500~2,000단어 내외로, 두 호출 구간을 보여 주는 간단한 경로도와 비교표를 포함한다. 제목과 세부 표현은 집필 단계에서 다듬는다. 기존 원고와 서비스 설정은 변경하지 않고 외부에 게시하지 않는다.
