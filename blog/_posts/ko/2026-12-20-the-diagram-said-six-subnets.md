---
layout: post
title: "구성도는 아직 서브넷 6개였다"
date: 2026-12-20 09:00:00 +0900
lang: ko
ref: day-46
days: "2026-12-20 – 2026-12-21"
permalink: /ko/day-46/
summary: "리포지토리 전체 리뷰를 세 번 돌려 PR #141–#151로 고쳤습니다. 워커 역할마다 ID를 따로 두고 Service Bus 권한을 쓰는 큐로 줄였고, 로그인 CSRF를 막았고, 늦게 끝난 워커가 기록된 결과를 덮어쓰지 못하게 했고, 사용량에 비례하는 미터를 고정비에서 빼 신청당 부대비용으로 옮겼습니다. 열린 PR 다섯 개는 지금 main에 하나씩 맞춰 보고 정리했습니다. 문서·장표를 현행에 맞추다 보니 구성도에는 그날 오후 지운 서브넷이 아직 남아 있었습니다. 마지막으로 의존성 업데이트를 라이브에 다시 배포하고 App Gateway를 다시 멈췄습니다."
---
안녕하세요. [지난 글](../day-45/)은 Durable Functions를 지운 뒤 대표 판매자 셋이 실제 경로를 끝까지 지나가고, README까지 새 구조로 바꾼 데서 끝났습니다. 구조는 바뀌었습니다. 이어진 이틀은 그 주변이 따라왔는지 확인하는 데 썼습니다.

20일에는 비슷한 질문을 세 번 했습니다.

> 전반적으로 개선할 점이 있을지 체크해주세요

> 전반적으로 리포지토리를 하나하나 검토해서 개선할 부분이 있을지 분석해주세요

> 전반적으로 분석을 다시 해주시고 개선할 점이 있을지 리뷰해주세요

매번 발견 목록이 오고, "진행"이라고 하면 PR이 됐습니다. 저녁까지 #141부터 #151까지 나왔습니다.

## 첫 번째: 역할마다 ID 하나

그때까지 워커 다섯과 1분마다 도는 Job은 사용자 할당 [관리 ID](https://learn.microsoft.com/entra/identity/managed-identities-azure-resources/overview) 하나를 같이 썼습니다. 편하지만, 큐 하나만 필요한 워커도 모든 큐를 읽고 보낼 수 있다는 뜻입니다.

#142는 이것을 여섯 개(워커 역할 5개와 깨우기 Job)로 나누고, Service Bus 권한을 네임스페이스 전체에서 각 역할이 실제로 쓰는 큐·토픽·구독으로 내렸습니다([엔터티 범위 RBAC](https://learn.microsoft.com/azure/service-bus-messaging/service-bus-managed-service-identity), [`servicebus.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/servicebus.bicep)). 15:04 배포 뒤 라이브에는 큐 범위 할당 30개(Receiver 9·Sender 21), 토픽·구독 범위 9개(Receiver 2·Sender 7)가 생겼습니다. 옛 공용 ID는 앱·Job이 더 쓰지 않는 것을 확인하고 역할 할당 9개, Cosmos SQL 할당 1개와 함께 지웠습니다. 남은 관리 ID는 14개, 네임스페이스 범위에는 Sender 4개와 자동 확장용 Owner 하나만 남았습니다.

같은 PR로 워커가 메시지에서 보낸 쪽 추적을 이어받게 했습니다([Service Bus 추적](https://learn.microsoft.com/azure/service-bus-messaging/service-bus-end-to-end-tracing)). 배포 뒤 1시간 동안 `ServiceBus.process` 스팬 33개가 모두 부모를 가졌고, 26개는 부모가 다른 워커의 송신 스팬으로 찾아졌습니다. 나머지 7개는 스모크 Job처럼 송신 쪽이 수집되지 않는 경로로 보입니다. 추정이라 기록에도 추정이라고 적었습니다. 한 추적이 워커 4종, mock API, 정책 엔진, APIM, Foundry까지 8개 역할에 걸쳐 이어졌습니다.

요약이 영어로 와서, 이번 파트에서 세 번째로 보냈습니다.

> 답변은 반드시 한글로 주세요

> 그럼 모든 작업이 다 진행된건가요?

맡은 일은 끝났지만 선택 항목 둘이 남았다고 했습니다. 구성도에 관리 ID가 아직 9개로 적혀 있었고, 추적 전파는 코드와 테스트로만 봤지 라이브에서는 보지 않았습니다. 둘 다 진행했고, #144에서 구성도를 "×14"로 고쳤습니다. 위 추적 숫자가 그 라이브 확인 결과입니다.

## 두 번째: 로그인 문, 그리고 세 번 만에 된 배포

#145는 견고성입니다. `step`이 문자열이 아닌 메시지는 TypeError 대신 잘못된 메시지로 처리하고, macro-F1은 정답에 없는 예측 라벨도 세고, 실행 이름은 KQL에 넣기 전에 형식을 확인합니다. #146은 인프라·콘솔·정리였습니다.

- 로그인 CSRF: 이중 제출 쿠키와 폼 토큰([OWASP 정리](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)), 로그아웃은 `POST`만.
- 콘솔 조회 상한: 홈 5,000행(넘으면 "최근 N건" 표시), 신청인별 100행.
- App Gateway가 `X-Forwarded-For`를 클라이언트 주소로 덮어씁니다. [나흘 전 보안 리뷰](../day-43/)에서 나온, 헤더만 바꾸면 로그인 제한을 피하던 약점입니다.
- App Gateway의 Key Vault 권한을 볼트 전체에서 인증서 비밀 하나로 줄였습니다.
- 빈 Functions 서브넷과 NSG를 Bicep에서 지웠습니다.

배포는 세 번째에 됐습니다. 첫 번째는 방화벽 변경이 아직 퍼지지 않아 ACR 로그인이 IP로 거부됐습니다. 두 번째는 서브넷을 지우는 VNet 변경 때문에 APIM이 전환 중이라 `ServiceLocked`로 실패했습니다. APIM이 `Succeeded`로 돌아온 뒤 17:34에 통과했습니다. 운영자 IP에서 토큰 없는 `POST /login`은 403, `GET /logout`은 405였습니다.

## 세 번째: 결과는 누가 적나

30분을 넘긴 에이전트 단계는 다른 워커에게 넘어갈 수 있습니다. 원래 워커가 늦게라도 끝나면, 대신 맡은 워커가 이미 적은 결과를 덮어썼습니다. #148은 늦은 워커가 기록된 결과를 다시 보내게 했고([`agent_steps.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/orchestrator/journey/agent_steps.py)), 재현 테스트는 수정 전에 실패했습니다. mock API 오류는 응답 본문 없이 `HTTP <status>`만 남깁니다. 리뷰가 낸 "헬스 프로브는 200만 허용"은 일부러 두었습니다. Entra 모드에서는 Easy Auth가 `/healthz`에 302를 주기 때문입니다.

## 고정비가 아니었던 고정비

`ops metrics`는 모델 호출 말고는 모두 월 고정비로 봤습니다. 그런데 그 안의 Content Safety 텍스트 레코드와 Defender for AI 토큰은 호출 수에 따라 늘어납니다. 부하 시험을 한 19일 하루에 둘이 $54.70로, 같은 날 모델 비용 $31.23보다 컸습니다. 그대로 두면 7일 창의 고정비가 월 약 $234 부풀어 오릅니다. #150은 미터별로 묶어([비용 분석](https://learn.microsoft.com/azure/cost-management-billing/costs/quick-acm-cost-analysis)) 둘을 신청당 "AI 부대비용"으로 옮겼습니다([비용 모델](https://github.com/freeman9844/ms-ama-04/blob/main/docs/cost-model.md)).

| 정의 | 월 고정비 | 신청당(월 1,000건) |
|---|---|---|
| 옛 정의 | $1,253.15 | $1.50 |
| 새 정의 | $1,206.97 | $1.83 |

고정비는 줄었는데 신청당 비용은 늘었습니다. 나빠진 게 아니라, 옛 정의가 쓰는 만큼 늘어나는 비용을 고정비 안에 숨기고 있었던 것입니다. 다만 이 창(12월 11–17일)은 전환 전입니다. 전환 뒤 Functions 과금은 $0이고 대기 비용은 월 약 $1,150로 계산되지만, 정식 7일 측정은 27일 뒤에야 됩니다. 데모 사이에는 App Gateway를 멈춰 두고, `ops smoke`가 다시 켭니다.

## PR 다섯 개를 지금 main에 맞춰 보기

> pr 을 확인해주고 충돌없이 머지 가능한지 확인해주세요

| PR | 결과 |
|---|---|
| #134 Actions 버전 | 충돌 없음, CI 통과, 머지 |
| #126 데모 안내·영어 내레이션 | main과 합친 상태로 테스트 통과, 머지 |
| #137 pip 업데이트 | PyYAML 고정 테스트가 상수와 비교해 올릴 때마다 깨짐. 테스트를 고친 뒤 머지 |
| #133 피치 장표 | 테스트가 #148에서 지운 옛 장표를 읽음. 파일을 되살린 뒤 머지 |
| #135 | #137의 옛 버전. Functions와 함께 지운 파일에서 충돌, 닫음 |

#137에는 사연이 있습니다. [일주일 전](../day-41/)에도 같은 테스트가 같은 이유로 깨졌고, 그 글의 교훈은 "상수가 아니라 서로 비교하라"였습니다. 그런데 그때는 상수만 새 버전으로 바꿨습니다. 이번에야 테스트가 바뀌었습니다([`test_dockerfile.py`](https://github.com/freeman9844/ms-ama-04/blob/main/tests/console/test_dockerfile.py)).

```python
-    assert pin("requirements-console.txt") == pin("requirements-api.txt") == ["PyYAML==6.0.4"]
+    console = pin("requirements-console.txt")
+    assert len(console) == 1 and console == pin("requirements-api.txt")
```

## 모든 문서를 현행으로

> 리포지토리 리뷰 및 readme, 문서들, 장표 전부다 현재 버전에 맞추어서 업데이트 해주세요

에이전트는 40장 장표, 피치 장표, 문서, 낡은 코드 찾기를 네 갈래로 나눠 돌렸습니다. 찾은 것은 이렇습니다.

- 구성도에는 "6 subnets", "NSGs ×6"이 적혀 있었지만 라이브와 Bicep은 5개였습니다. 구성도는 20일 새벽 1시쯤 그릴 때는 맞았습니다. 17:34 #146이 빈 서브넷을 지우면서 그날 오후부터 틀렸습니다. 고쳐서 다시 그렸습니다.
- README의 "약 64분"은 [대본](https://github.com/freeman9844/ms-ama-04/blob/main/docs/deck/capstone.script.md) 기준 본편 64분 02초, 부록 18분 54초, 합계 82분 56초였습니다.
- 몇 시간 전 되살린 옛 장표는 다시 지웠습니다. 피치 수치 테스트가 이제 원천 문서와 최신 부하 보고서를 읽기 때문입니다.

옛 값이 돌아오면 실패하는 테스트도 넣었습니다([`test_capstone_pitch.py`](https://github.com/freeman9844/ms-ama-04/blob/main/tests/docs/test_capstone_pitch.py)).

```python
STALE_MAIN = ("$1.48", "$0.2804", "$1,195", "2.9분", "98.97%", "Durable", "Functions")
```

전체 테스트 4,325개가 통과했고 #152는 23:06에 머지됐습니다. 추세로 남긴 옛 값과 블로그의 날짜별 기록은 그대로 두었습니다.

## 하나 더 올리고, 하나 더 배포

> 개선할 점이 더 있을까요?

자정을 넘겨 물었고, 고른 것은 새 Dependabot PR을 머지하고 라이브에 다시 배포하는 것이었습니다. #153(fastapi 0.168.2, azure-cosmos 4.17.2)이 00:49에 머지됐고, runtime·console·mock API·policy·eval 이미지가 01:02까지 차례로 나갔습니다. smoke가 멈춰 있던 App Gateway를 다시 켰고, 01:20에 다시 멈췄습니다. 기록은 #154입니다([배포 이력](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md)).

남은 것은 둘입니다. 27일 뒤 정식 7일 고정비 측정, 그리고 아직 없는 시간 잰 리허설입니다.

## 오늘의 교훈

문서 어긋남은 아직 안 쓴 테스트입니다. 구성도는 그릴 때 맞았고, 그날 오후 다른 변경이 서브넷을 지우면서 틀렸습니다. 둘을 잇는 테스트가 없었을 뿐입니다. 그림 말고 라이브에서 세고, 낡은 값을 찾으면 그 값이 돌아올 때 실패하는 검사를 하나 넣습니다. PR도 같습니다. 열릴 때 main에서는 멀쩡했어도 오늘 main에서는 깨질 수 있으니, 지금 main에 맞춰 테스트를 돌려 보고 머지 가능하다고 말합니다. 그리고 교훈은 글로 적었다고 적용된 게 아닙니다. PyYAML 테스트는 한 번 더 깨지고 나서야 바뀌었습니다.
