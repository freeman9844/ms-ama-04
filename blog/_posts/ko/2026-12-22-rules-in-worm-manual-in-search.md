---
layout: post
title: "규칙은 WORM에, 해설은 검색에"
date: 2026-12-22 09:00:00 +0900
lang: ko
ref: day-48
days: "2026-12-22 – 2026-12-23"
permalink: /ko/day-48/
summary: "신용 규칙을 컨테이너 이미지에서 꺼내 WORM 보존을 건 Blob Storage에 두고, App Configuration에는 해시로 확인하는 현행 버전 포인터만 두어 새 규칙 버전에 재배포가 필요 없게 했습니다. 플랫폼 필수 리소스로만 있던 Azure AI Search는 규칙 버전별 규정 해설을 하이브리드로 검색해 심사 도우미가 인용하게 했고, 판정은 여전히 규칙이 내립니다(ADR-015). 기술 설계 가이드와 장표·백서·비용 모델을 두 변경에 맞췄고, 포털에서 켠 WAF 관리 규칙 세트를 다음 프로비저닝이 되돌리기 전에 Bicep에 옮겼습니다."
---
안녕하세요. [지난 글](../day-47/)은 평가표로 문서와 피치 장표를 채점해 빈 곳을 채우고 기술 장표를 더한 데서 끝났습니다. 그 장표에 여러 번 읽고도 따져 보지 않은 문장이 있어, 22일 오전에 물었습니다.

> '신용 판정은 LLM이 아니라, 기관이 버전 관리하는 규칙이 내립니다' 라고 되어있는데 규칙은 어디에 저장되어 있나요?

규칙은 리포지토리의 YAML(`src/policy/rulesets/usd-v2.yaml`, 옆에 `usd-v1`)이고, 정책 Dockerfile이 이 폴더를 이미지에 넣습니다. "기관이 버전 관리"는 실제로는 Git 이력과 PR 리뷰였습니다. 임계값 하나를 바꾸려 해도 PR, 이미지 빌드, 재배포를 거쳐야 했습니다.

> 전용 규칙 서비스로 분리한다는게 어떤 이야기 인가요?

> Azure 안에서 해야 한다면 어떤 것을 추천하나요?

추천은 Blob Storage(WORM)와 App Configuration 조합이었습니다. Python 엔진은 두고 규칙을 읽는 위치만 바꾸니 변경이 가장 작습니다.

> Blob Storage(WORM) + App Configuration 조합으로 개선해주세요

## 규칙을 이미지 밖으로

[WORM](https://learn.microsoft.com/azure/storage/blobs/immutable-storage-overview)(write once, read many)은 보존 정책이 걸린 동안 Blob을 쓸 수는 있어도 바꾸거나 지울 수 없게 하는 저장 방식입니다. [App Configuration](https://learn.microsoft.com/azure/azure-app-configuration/overview)은 앱이 실행 중에 설정을 읽어 가는 관리형 키-값 저장소입니다. [설계](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-22-rules-store-worm-appconfig-design.md)는 둘을 잘하는 일에만 썼습니다. 게시한 규칙 파일은 [시간 기반 보존](https://learn.microsoft.com/azure/storage/blobs/immutable-time-based-retention-policy-overview) 1,825일이 걸린 컨테이너에, App Configuration에는 작은 포인터만 둡니다.

```
policy:ruleset:usd-v2  = {"sha256": "<hex>", "published_at": "<UTC ISO>", "source_image": "<image>"}
policy:current:usd-v1  = {"rules_version": "usd-v2", "sha256": "<hex>"}
```

정책 서비스는 마지막 확인에서 60초가 지나면 포인터를 다시 읽고, 처음 보는 버전만 받아 SHA-256이 카탈로그와 다르면 거부합니다. 저장소가 멈추면 마지막 정상 규칙으로 판정하며 stale로 표시하고, 한 번도 못 읽었으면 503을 돌려 오케스트레이터가 신청을 심사역에게 보냅니다. 다른 버전으로 조용히 넘어가는 일은 없습니다([`store.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/policy/store.py)).

설계의 핵심은 "누가 쓸 수 있나"였습니다. 기존 데이터 계정에는 워커 ID들이 쓰기 권한을 갖고 있어 규칙용 스토리지 계정을 따로 만들었습니다. 게시는 전용 Job과 전용 관리 ID가 맡습니다. CLI가 YAML을 기존 운영 Job에 넘기는 첫 안은 ARM으로 Job을 직접 시작하면 아무 내용이나 게시할 수 있어 버렸습니다. 새 Job은 자기 이미지에 든 YAML만 게시하므로, 규칙을 바꾸는 권한은 코드를 배포하는 권한과 같습니다. 보존은 리소스 그룹을 지울 수 있게 unlocked로 둡니다.

설계하다 이미 틀려 있던 것도 찾았습니다. 콘솔 신호등 기준, 평가 대상 버전, 조기경보 하한이 코드에 상수로 박혀 있었고, 콘솔 사본은 판정이 `usd-v2`로 나는데도 `usd-v1` 값이었습니다. 이제 모두 판정에 적힌 `rules_version`을 따르고, 조기경보 하한은 판정의 새 필드 `monitor_basis`에 실려 옵니다.

#163은 14:51에 머지됐습니다(대상 테스트 3,186개, infra 테스트 203개 통과). 최종 리뷰는 머지 전에 버그 셋(teardown이 항상 멈춤, runtime 이미지의 PyYAML 누락, 빈 `monitor_basis`로 사라지는 조기경보 근거)을 잡았습니다.

라이브 전환은 PR에 적은 순서(이미지 → 프로비저닝 → `ops rules publish usd-v1`·`usd-v2 --current usd-v1` → `RULES_STORE_ENABLED=true` → 다시 프로비저닝)대로 했습니다. `ops rules status`는 `drift` `[]`였고, smoke에서 정책이 규칙 출처를 Azure로 보고했으며 신청 1건이 `awaiting_officer`에 도달했습니다. Private Endpoint는 11개, DNS 영역 12개, 관리 ID 15개가 됐습니다.

## AI Search는 무엇에 쓰나요

같은 날 오후, 구성도의 다른 상자를 물었습니다.

> 아키텍처에 AI Search 가 있는데 어떤 목적으로 사용되는 것인가요?

코드에서 부르는 곳은 없었습니다. [Foundry Agent Service의 Standard 구성](https://learn.microsoft.com/azure/ai-foundry/agents/concepts/standard-agent-setup)이 에이전트 데이터를 고객 소유 리소스 셋(스레드는 Cosmos DB, 파일은 Storage, 벡터 인덱스는 AI Search)에 나눠 두기 때문에 있었을 뿐, 사실상 비어 있었습니다.

> 활용하는 방식으로 개선해주세요

심사 도우미는 판정의 규칙 원문과 계산 과정은 알지만, 규칙의 취지나 확인 방법을 물으면 "자료에 없음"이었습니다. 그래서 규칙 버전마다 규정 해설을 썼습니다. 코드마다 `Purpose`·`What to verify`·`Common false signals` 세 절이고 숫자는 쓰지 않습니다(임계값의 근거는 판정 trace입니다). `usd-v2` [해설](https://github.com/freeman9844/ms-ama-04/blob/main/src/policy/manuals/usd-v2.md)의 한 대목입니다.

```
## R108 — Settlement deposits do not reconcile
### What to verify
Review the unmatched settlements, ask where those payouts went and check
for holds, another receiving account or an early-payout arrangement.
```

[ADR-015](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-015-policy-manual-search.md)가 경계를 정합니다. 게시 Job이 해설을 같은 WORM 컨테이너에 올리고, 그 Blob을 다시 읽어 해시를 확인한 뒤 색인합니다. 콘솔은 모델 호출 전에 [하이브리드 검색](https://learn.microsoft.com/azure/search/hybrid-search-overview)(키워드 BM25와 벡터 결과를 한 순위로 합침)을 판정의 `rules_version`과 실제로 걸린 코드로 걸러 상위 3단락을 찾습니다. 단락은 `manual.<code>.<section>` 근거로 생성·검토 모델에 같이 들어가고, `validate_draft`는 이번 답에 넣은 경로만 받습니다. 걸린 코드가 없으면 검색하지 않고, 검색·임베딩이 실패하거나 시간 초과(연결 3초·읽기 5초, 재시도 없음)면 해설 없이 답하며 `manual_unavailable`을 남깁니다.

Foundry `file_search`는 코드가 가장 적지만, 검색 여부를 모델이 정하고 결과가 주석으로 와서 `validate_draft`와 독립 검토가 확인하지 못해 버렸습니다. 임베딩은 APIM을 거치지 않고 Foundry를 직접 부르며, AI 게이트웨이 결정의 예외로 ADR에 남겼습니다.

#165는 CI에서 콘솔 infra 테스트 2개의 기대값을 고친 뒤 23:25에 머지됐습니다(로컬 대상 테스트 3,141개 통과).

## 라이브에서 R108을 묻다

배포는 다음 날 아침이었습니다. 07:33·07:36에 콘솔·eval 이미지가 나갔고, 프로비저닝(`text-embedding-3-small` 배포, Search 역할, 환경 변수)은 5분 26초 걸렸습니다. `ops rules manual usd-v1`이 42문서, `usd-v2`가 63문서를 색인했고 `ops rules status`는 `drift` `[]`, 문서 수 일치, 인덱스 해시와 Blob 일치였습니다.

확인은 질문으로 했습니다. R107·R108·R112가 걸린 신청에서 "What should I verify for R108?"라고 물으니 답이 `manual.R108.verify`와 `manual.R108.purpose`를 인용했고, App Insights에 R108 세 단락의 `manual_retrieval` 이벤트가 562ms로 남았습니다. 걸린 코드가 없는 신청은 설계대로 검색하지 않고 규칙 목록만 인용했습니다. 기록은 08:22 #166으로 들어갔고([배포 이력](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md)), 확인 뒤 App Gateway는 다시 멈췄습니다.

재지 않은 것도 있습니다. 평가는 리포지토리 원문을 읽는 결정적 검색기로 인용 동작만 재고, 하이브리드 검색 품질과 smoke의 Search 점검은 없습니다.

## 40쪽 가이드, 기준 커밋 하나

22일 저녁에는 다른 세션에서, 다른 프로젝트의 기술 설계 가이드 양식을 참고해 이 리포지토리 내용으로 Word 문서를 써 달라고 했습니다.

> 리뷰 및 개선해주세요

> 영문 버전도 하나 더 작성해주세요

37쪽 초안을 리뷰하니 최초 배포 순서와 ACR 네트워크 공개 범위 설명이 틀려 있었고, 로컬에서 돌려 확인한 정책 API PowerShell 실습을 넣었습니다. v1.1은 언어마다 40쪽, 표 81개, 그림 12개, 커밋에 고정한 출처 91개입니다.

> pr 확인 후 충돌이 없는지 체크하고 머지해주세요

#164는 새 파일 두 개뿐이라 충돌이 없었고 09:12에 머지됐습니다. 그런데 PR 본문대로 기준 커밋은 #163 이전입니다. 머지되는 순간 이미 규칙 저장소와 해설 검색, 두 기능만큼 뒤처져 있었습니다.

## 문서를 따라잡기

> 장표와 whtiepaper, 문서등도 최신 사항 반영해서 업데이트 해주세요

#167이 10:05에 머지됐습니다. 백서 v1.6(국/영)에 규칙 저장소와 해설 검색을 넣었고, 옛 40장 장표 대본은 약 85분으로 늘었고, v6 구성도를 PE 11·관리 ID 15·규칙 저장소·검색 경로로 다시 그렸습니다. 가이드는 v1.2가 되어 8.7절(규칙 저장소)과 10.6절(해설 검색)이 생겼는데, 고정된 목차 쪽 번호는 화면으로 확인하지 못했습니다. 배포 이력에는 22일 규칙 전환 기록이 아예 없어서 채웠고, 23일 끝 상태는 "App Gateway 정지"로 고쳤습니다. `tests/docs` 324개가 통과했습니다.

남은 빈칸은 비용 모델이었습니다.

> 진행

#168(10:50, [비용 모델](https://github.com/freeman9844/ms-ama-04/blob/main/docs/cost-model.md))은 App Configuration Developer를 하루 $0.12(Retail Prices API, Korea Central), 월 약 $3.6로 넣었습니다. 하루 3,000건이 포함됩니다. 설계는 복제본 3\~4개를 가정해 하루 4,300\~5,800건으로 잡았지만, 실제 구성(policy 복제본 1개의 헬스 프로브 최대 약 1,440건, 콘솔 포함 최대 약 2,880건)으로 세면 포함량 안입니다. 임베딩은 100만 토큰당 $0.02라 해설 전체 재색인 1번이 $0.001 미만입니다. 모두 계산값이고, 측정 고정비 $1,206.97은 도입 전 창이라 둘 다 빠져 있습니다. 정식 재측정은 27일 이후입니다.

## 포털에서 켠 WAF 규칙

오후에는 직접 한 일을 알렸습니다.

> waf 의 managed rulesets 에서 MS Bot Manager ruleset 1.1 과 MS HTTP DDoS Ruleset 1.0 을 enable 했습니다.

WAF 정책의 관리 규칙 세트 중 기본 규칙 세트(DRS)는 SQL 인젝션 같은 OWASP 유형 공격을 막고, [Bot Manager](https://learn.microsoft.com/azure/web-application-firewall/ag/bot-protection-overview)는 Microsoft 위협 인텔리전스로 봇을 가르고, HTTP DDoS(Preview)는 평소 트래픽을 학습해 갑작스러운 폭주를 제한합니다. 라이브 정책을 보니 변화가 하나 더 있었습니다. 포털 변경과 함께 DRS가 2.1에서 2.2로 올라가 있었습니다.

Bicep은 DRS 2.1 하나뿐이라 다음 프로비저닝이 이 모두를 조용히 되돌릴 상태였습니다. 게다가 채팅·번역 본문 예외 3개(`question`, `history.`, `texts`)는 DRS 2.1 규칙을 가리켜 2.2에서는 효과가 없었습니다. 오탐이 아직 안 난 것은 [DRS 2.2](https://learn.microsoft.com/azure/web-application-firewall/ag/application-gateway-crs-rulegroups-rules)에서 942430이 paranoia level 2라 기본으로 꺼져 있었기 때문일 뿐입니다.

#169는 15:05에 머지됐습니다. [`appgw.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/appgw.bicep)에 세 규칙 세트를 넣고, 예외를 DRS 2.2의 942430과 대체 규칙 99031005로 옮겨 라이브 정책에도 같은 값을 넣었습니다(`Succeeded`). [ADR-011](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-011-appgw-waf-entry.md) 개정에는 위험을 적었습니다. HTTP DDoS는 24시간 학습 뒤에야 동작하는데 데모 사이에 게이트웨이를 멈춰 두니 학습이 덜 될 수 있고, Preview 동안은 IP 예외가 없어 시연 중 요청이 몰리면 운영자도 15분 차단될 수 있습니다. 게이트웨이가 `Stopped`라 트래픽 확인은 다음 smoke 때 `AGWFirewallLogs`로 하기로 했습니다.

## 오늘의 교훈

판정하는 것과 설명하는 것을 섞지 않고, 각각에 맞는 저장소를 줍니다. 규칙은 판정하므로 바뀌지 않는 곳에 두고, 해시로 포인터와 내용을 묶고, 못 읽으면 막습니다. 해설은 설명만 하므로 멈출 수 있는 검색 인덱스에 두어도 됩니다. 멈추면 해설 없이 답할 뿐 판정은 그대로입니다. 그리고 변경은 기준이 되는 곳이 알아야 끝난 것입니다. 포털에서 켠 규칙은 다음 프로비저닝이 지웠을 것이고, 가이드는 머지되는 순간 두 기능만큼 낡아 있었고, 배포 이력에는 규칙을 옮긴 날의 기록이 없었습니다. 셋 다 라이브와 적힌 것을 맞대 보고서야 드러났습니다.
