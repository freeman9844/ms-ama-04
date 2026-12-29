---
layout: post
title: "워커마다 자기 열쇠만"
date: 2026-12-24 09:00:00 +0900
lang: ko
ref: day-49
days: "2026-12-24"
permalink: /ko/day-49/
summary: "앞서 워커 역할마다 ID를 나눴지만 데이터 권한은 여섯 ID가 똑같이 나눠 쓰고 있어, 어느 워커든 데이터베이스 전체에 쓸 수 있었습니다. PR #170–#173에서 여섯 ID에 Cosmos DB·Blob·Key Vault·Foundry 권한을 역할별로 따로 주고, provision이 남겨 두는 옛 넓은 할당을 지웠고, 순서 가드·조건부 배포·403 경보를 붙였습니다. 드물게 도는 재조정 결정과 pause 경로를 새 권한으로 실제로 돌려 워커 403 0건을 확인했습니다. 하루의 후반은 캡스톤 장표, 기술 아티클 네 편, 평가표 보강, 그리고 60% 절감 목표로는 대출 1건이 적자라는 것을 보여 준 건별 손익 계산기에 썼습니다."
---
안녕하세요. [지난 글](../day-48/)에서는 신용 규칙을 Blob WORM 저장소와 App Configuration으로 옮기고, 정책 매뉴얼을 AI Search 하이브리드 검색에 넣고, 포털에서 켠 WAF 규칙 세트를 Bicep에 옮겼습니다. 그 작업을 마치고 자정을 조금 넘겨 리뷰를 한 번 더 맡겼습니다.

> /superpowers:brainstorming 추가 개선사항 있을지 리뷰 및 분석해주세요

맨 위에 올라온 항목은 권한이었고, 읽기 편한 내용은 아니었습니다.

## ID는 하나씩, 열쇠는 하나로

[46일 차](../day-46/)에 워커 ID를 역할마다(journey, assemble, assess, consent, monitoring) 하나씩, 그리고 1분마다 도는 wake 잡에 하나, 모두 여섯 개로 나눴습니다. 하지만 그때 나눈 것은 Service Bus 권한뿐이라, 데이터 권한은 여섯 ID가 여전히 똑같았습니다.

- Cosmos DB: 데이터베이스 전체에 Data Contributor
- Storage: 데이터 계정 전체에 Blob Data Contributor
- Key Vault: 가명화 키 읽기
- Foundry: Foundry User와 OpenAI User, 샌드박스 그룹의 Data Owner

그래서 프롬프트 인젝션으로 assess 에이전트나 monitoring 워커가 장악되면, 피해 범위는 데이터베이스 전체였습니다. ID는 여섯 개인데 열쇠꾸러미마다 같은 마스터키가 달려 있던 셈입니다.

여섯 역할 모두 권한을 좁히기로 하고(비용 근거 갱신은 27일 이후로), 피해야 할 결과도 적었습니다. 드물게 도는 경로가 시연 중에 403으로 깨지는 것, 그리고 문서에는 "분리했다"고 써 놓고 옛 넓은 권한이 라이브에 남는 것입니다.

## 초안이 아니라 코드로 만든 매트릭스

권한은 이제 [`infra/worker-data-grants.json`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/worker-data-grants.json) 한 파일에 있고, Bicep과 운영 도구가 같이 읽습니다. Cosmos DB 권한은 데이터베이스 범위에서 컨테이너 범위로 좁혔습니다. Cosmos DB에는 Azure RBAC와 별개인 [데이터 평면 RBAC](https://learn.microsoft.com/azure/cosmos-db/nosql/security/how-to-grant-data-plane-role-based-access)가 있고, 컨테이너 단위로 할당할 수 있습니다.

매트릭스 초안은 설계 문서에서 나왔습니다. 그런데 코드가 실제로 읽고 쓰는 곳과 맞춰 보니 바뀐 칸이 꽤 많았습니다.

| 역할 | 초안 | 코드 기준 |
|---|---|---|
| journey | loans 읽기 | loans 쓰기, 동의 명령·삭제 증명도 씀 |
| assemble | classifications 쓰기 | classifications는 안 씀, 삭제 증명을 씀 |
| monitoring | applications 쓰기, Blob 읽기 | applications는 읽기만, consents 쓰기, Blob 쓰기(흐름 파일 저장) |
| wake | translations 쓰기 | translations는 필요 없음 |

초안대로였다면 monitoring은 흐름 파일을 처음 저장하는 순간 실패했을 겁니다.

코드도 한 군데 고쳤습니다. journey 계열 워커는 시작할 때 Key Vault에서 가명화 키를 읽었기 때문에, 키 권한이 없는 역할은 시작조차 못 합니다. 그래서 키를 처음 쓸 때 읽고 캐시하도록 바꿨습니다.

```python
def lazy_pseudonym_key(env, credential):
    return cache(lambda: load_pseudonym_key(env, credential))
```

함정도 있었습니다. LLM 거래 분류 단계는 `try` 안에서 무엇이든 실패하면 규칙 분류로 넘어갑니다. 키를 그 안에서 읽으면 Key Vault 오류가 정상 결과로 저장되고 재시도되지 않습니다. 그래서 키는 `try` 밖에서 읽어 실패하면 단계가 실패하게 했습니다.

## provision은 지우지 않는다

가장 어려운 것은 좁은 권한을 더하는 일이 아니라 넓은 권한을 없애는 일이었습니다. [증분 배포](https://learn.microsoft.com/azure/azure-resource-manager/templates/deployment-modes)는 템플릿에서 빠진 리소스를 지우지 않습니다. 게다가 Cosmos SQL 역할 할당의 이름은 계정·주체·역할·범위로 만든 해시라서, 컨테이너 범위의 새 할당은 다른 이름을 갖고 옛 데이터베이스 범위 할당은 그냥 남습니다.

그래서 #170에 `ops rbac workers status|prune`을 넣었습니다([`src/ops/worker_rbac.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/worker_rbac.py)). `status`는 라이브 할당을 매트릭스와 비교해 빠진 것(missing)과 남는 것(extra)을 보여 줍니다. `prune`은 기본이 dry-run이고, 매트릭스가 관리하는 (주체, 범위, 역할) 조합만 건드립니다.

병합 직전 마지막 리뷰에서 순서 문제가 나왔습니다. 좁은 할당이 생기기 전에 넓은 할당을 지우면 워커가 403을 받습니다. 그래서 `prune --apply`는 missing이 하나라도 있으면 삭제를 거부하고 `--force`로만 넘어가게 했습니다. 테스트 4,526개가 통과했습니다.

## 라이브 반영

반영 기록은 #171입니다. 배포 전 `status`는 `missing 32, extra 13`이었습니다.

`azd provision`은 21분 29초(그중 약 16분이 Cosmos 역할 할당)가 걸렸고, 옛 권한이 남은 상태에서 워커가 새 리비전으로 뜨고 smoke가 통과했습니다. 07:31 `status`는 `missing 0, extra 13`이었습니다. 그다음에야 `prune --apply`로 13건(Cosmos 데이터베이스 범위 6건, assess의 Blob, 세 역할의 키 읽기, assemble의 Foundry·샌드박스 3건)을 지웠고, `status`는 `missing 0, extra 0`이 됐습니다.

이어서 smoke, 신청→결정, 동의 철회→삭제 증명, 고충 처리, 26주 재생, 사전 번역을 돌렸습니다. Cosmos 컨테이너 클라이언트는 처음 쓸 때 열리므로, 빠진 권한은 그 경로가 컨테이너에 처음 닿을 때만 드러납니다. 경로를 직접 돌려 보는 것 말고는 확인할 방법이 없습니다.

prune 뒤 두 시간 동안의 403을 로그에서 셌습니다.

| 대상 | 요청 수 | 403 |
|---|---|---|
| Cosmos DB | 7,978 | 0 |
| Key Vault | 31 | 0(401 14건은 정상 인증 챌린지) |
| Blob | 103 | 0 |
| Foundry | 1,130 | 2 |

Foundry 403 2건은 워커가 아니라 Defender for Cloud의 AI 보호 기능이 인덱스를 조회한 것으로, 12월 10일부터 매일, prune 전에도 나오던 것이었습니다. 재조정 결정 경로는 상환 계획 제안이 나오지 않아 시작되지 않았고, 미검증으로 적어 두었습니다.

## 남은 틈 메우기

오전에 한 번 더 물었습니다.

> 고급 엔지니어 관점에서 추가 개선사항이 있을까요?

답은 #172의 세 항목이 됐습니다.

**허용 목록 줄이기.** AI 게이트웨이 뒤 decision API의 호출 허용 목록에서, 한 번도 부르지 않던 assess와 monitoring을 뺐습니다. journey 워커와 평가 잡만 남았습니다.

**바뀌지 않은 Cosmos 할당은 건너뛰기.** 오전 provision에서 약 16분이 Cosmos 할당에 들어갔습니다. Cosmos는 할당마다 계정 잠금을 잡아 37건을 하나씩 쓰는데, provision마다 다시 썼습니다. 이제 Bicep이 할당 목록의 해시를 만들고, 직전 성공 provision의 해시와 같으면 할당을 건너뜁니다([조건부 배포](https://learn.microsoft.com/azure/azure-resource-manager/bicep/conditional-resource-deployment)).

```bicep
var grantsHash = uniqueString(string(sqlRoleAssignments))

resource sqlRa '...sqlRoleAssignments@2024-11-15' = [for a in sqlRoleAssignments: if (grantsHash != appliedGrantsHash) {
  name: guid(cosmos.id, a.principalId, a.roleDefinitionGuid, a.scope)
  ...
}]
```

비교를 Bicep 안에서 하므로 `azd provision`을 직접 돌려도 똑같이 동작합니다. 약점도 적어 두었습니다. 누가 할당을 손으로 지우면 해시는 모르니, 그때는 해시를 비워 강제로 다시 적용합니다.

**403 경보.** 한 번 돌려 본 로그 쿼리는 모니터링이 아닙니다. `alert-worker-data-403`은 15분마다 도는 [로그 검색 경보](https://learn.microsoft.com/azure/azure-monitor/alerts/alerts-types)로, 워커 ID 여섯 개가 Cosmos·Key Vault·Blob 쓰기/삭제·Foundry에서 받은 403을 셉니다. 한 달 약 $0.50입니다. assess가 Blob을 지우다 받는 403은 wake 잡이 다시 지우는 의도된 경로라 뺐습니다. 정상 동작에 울리는 경보는 결국 무시되니까요. 지난 7일 쿼리는 0행이었고, 0이 "테이블을 잘못 봤다"는 뜻이 아님을 보려고 같은 쿼리를 2xx로 돌려 네 대상 모두에서 행을 확인했습니다.

## 드문 경로를 일부러 돌리기

#173은 라이브 확인 기록입니다. 해시를 넣은 첫 provision은 할당 37건을 49.85초에 썼고, 두 번째는 0건을 38.77초에 썼습니다. 줄어든 시간은 약 11초뿐인데, 할당이 이미 있었기 때문입니다. 큰 절약은 아침처럼 할당이 새로 생길 때만 나옵니다.

아침에 돌지 않은 재조정은 일부러 돌게 만들었습니다. $5,000, 6개월 신청을 새로 넣어 12:44에 승인받고, 재생이 14주 차 3회 차 미납에서 멈춘 뒤 어려움 사유 추심 제안을 승인했습니다. 재조정 요청은 12:50:48에 들어와 9초 뒤 승인됐습니다. 워커 403은 0건이었습니다.

다음은 pause입니다. [45일 차](../day-45/)의 `ops pause`는 시연이 없을 때 Service Bus Premium 네임스페이스를 지우고, 그동안 wake 잡이 좁힌 권한으로 동의 명령을 직접 처리해야 합니다. pause(1,726초) 중 콘솔에서 동의 철회와 "지금 만료"를 보냈더니 둘 다 202로 수신함에 들어갔고, wake 잡이 버스 없이 처리해 두 삭제 증명이 13:37에 Complete가 됐습니다. `ops resume`(468초) 뒤 outbox가 밀린 철회를 보내 13:47에 신청이 종료됐습니다.

prune 뒤 6.4시간 동안 경보 쿼리는 0행이었습니다. 남은 테스트 신청은 거절 처리하고, App Gateway를 다시 멈추고, ACR 공용 접근을 껐습니다.

남는 한계도 있습니다. 컨테이너가 동의마다 생겨 Blob은 아직 계정 범위이고(ABAC는 미룸), 유지보수 sweep과 outbox 대기 처리가 같은 ID를 쓰는 wake 잡은 넓은 권한을 유지하고, Foundry 계정은 공유합니다.

## 하루의 나머지 절반

그 사이 다른 작업 트리에서는 엔지니어 대상 기술 아티클 네 편을 쓰고 있었습니다. 오후에 초안들을 보고는 이렇게 답했습니다.

> 뭔가 Azure 기술적 인사이트가 있어보이지는 않아요. 다시한번 전체 프로젝트를 리뷰후에 고민해주세요…Linkedin blog 로 게시하고자…

그래서 나온 것이 Foundry 리소스 삭제 글입니다(Code Interpreter 컨테이너를 폴링하면 만료가 늘어나, 데이터를 보내기 전에 정리 대상 ID를 Cosmos에 등록). 나머지는 KEDA가 내부 재작성을 세지 못하는 토큰 기반 오토스케일링, AI 게이트웨이로 추적한 Responses API 400, 도구를 주기만 하고 실행하지 않은 AI 벤치마크입니다. #174로 병합했습니다.

17시쯤에는 메인 세션이 메모리 부족으로 다시 열리지 않았습니다(이벤트 로그 1.53 GiB, 남은 RAM 0.30 GiB). 세션이 돌아온 뒤 장표 개정이 #175로 병합됐습니다. 69장(본문 47, 부록 22)에 정상 대출, 아키텍처 확대, 모델 선택 근거, SRE Agent 장이 들어갔고, 62.7분이던 노트를 60분에 맞췄습니다.

> /superpowers:brainstorming 전반적으로 평가표 기준으로 개선할 사항이 있을지 검토해주세요

#176은 시장 규모($300M\~$500M, 사업계획 수치)와 신용 비용 수치(1%p 개선 시 연 $3M\~5M, 검증 안 된 산술)를 단서와 함께 넣었습니다. 리뷰어가 한 장에서 단서 없는 시장 수치를 찾았는데, 가드 테스트는 두 장의 텍스트를 합쳐 봐서 다른 장의 단서로 통과하고 있었습니다. 이제 장마다 따로 확인합니다.

> 데모는 별도로 넣을 예정이라 장표는 건드리지 마세요

그래서 #177은 README만 고쳤습니다. 발표 행을 빌드 결과(69장, 약 59분 53초)와 맞추고, 둘이 어긋나면 실패하는 테스트를 붙였습니다.

마지막 #178은 대출 건별 손익 계산기입니다([`src/opsmetrics/loan_pnl.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/opsmetrics/loan_pnl.py)). $6,000, 12개월, APR 22.99% 대출은 이자 $773에서 조달비 $244와 예상 손실 $155를 빼면 $375가 남고, 이것이 손익분기 취급 원가입니다. 원래의 60% 절감 목표(취급 원가 $1,400)면 건당 $1,025 적자입니다. 손익분기에는 89.3% 절감이 필요하고, 실행 1건당 심사역 시간으로 약 9.3시간입니다. 승인률 30%면 신청당 약 2.8시간입니다. [`docs/business-case.md`](https://github.com/freeman9844/ms-ama-04/blob/main/docs/business-case.md)의 파일럿 요청은 섀도 모드 3개월 뒤 제한 실행 6개월(300건, $1.8M)입니다.

## 오늘의 교훈

권한을 빼는 일은 코드에서 지웠다고 끝나지 않습니다. 증분 배포는 옛 권한을 라이브에 그대로 두기 때문에, 진짜 끝은 라이브에서 센 `missing 0, extra 0`입니다. 좁은 권한을 먼저 넣어 동작을 확인하고, 그다음에 넓은 권한을 지우되, 순서가 틀리면 거부하는 가드를 둡니다. 재조정이나 pause처럼 드물게 도는 경로는 실제로 돌려 봐야 확인했다고 말할 수 있습니다.
