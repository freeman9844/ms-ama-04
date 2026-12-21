---
layout: post
title: "더한 것에는 빠져나갈 길도 있어야 한다"
date: 2026-12-04 09:00:00 +0900
lang: ko
ref: day-33
days: "2026-12-04 – 2026-12-06"
permalink: /ko/day-33/
summary: "시스템 옆에 Azure SRE Agent를 별도 리소스 그룹과 코드로 붙였습니다. 잘 동작했고 무료 기간 덕분에 남겨 두기로 했습니다. 다음 리뷰에서 teardown이 그 존재를 모른다는 게 드러났고, 정리 절차도 시스템과 함께 자라야 했습니다."
---
안녕하세요. [지난 글](../day-32/)에서 쿼터를 늘리는 것도 방안이겠다는 제 말에 로그는 아니라고 답했죠. 어떤 한도가 실제로 문제였는지 로그가 보여 줬습니다. 다음 질문도 운영 이야기였습니다. 4일 오후에는 비용부터 물었습니다.

> 지금 구성 환경에 Azure SRE Agent 를 추가하면 비용은 어느정도 증가하고 실제 시스템 운영 관점에서 이점이 있을까요?

에이전트는 아직 상시로 켜 두지 말라고 했습니다. 과금 단위는 에이전트 유닛이고 1유닛에 $0.10입니다. 상시 실행분만 시간당 4유닛, 월 약 $292로 현재 고정비의 약 35%인데, 이 환경은 경보가 거의 나지 않습니다. 사용량은 모델과 조사 건수에 따라 월 $45\~$240 정도가 더해집니다. 실제 측정이 아니라 공개 가격으로 계산한 추정이라는 점도 분명히 했습니다. 실제 운영 전환을 앞둔 시점이라면 이야기가 달라진다고도 했습니다.

처음 보는 분을 위해 덧붙이면, [Azure SRE Agent](https://learn.microsoft.com/azure/sre-agent/overview)는 Azure 리소스와 로그를 읽고 경보가 울리면 원인을 먼저 조사해 주는 운영용 에이전트입니다. 새벽 경보를 사람보다 먼저 들여다보는 당번에 가깝습니다. [과금](https://learn.microsoft.com/azure/sre-agent/pricing-billing)은 Azure Agent Unit(AAU) 단위로 두 갈래입니다. 에이전트가 존재하는 동안 시간당 4 AAU씩 나가는 상시 실행분(always-on), 그리고 실제로 조사하며 쓴 모델 토큰만큼 나가는 활성 사용분(active flow)입니다. [WAF를 앞에 두기 전에 월 비용부터 물었던 날](../day-11/)처럼, 이번에도 무엇을 더하기 전에 숫자부터 들었습니다.

구성해 두고 중지할 수 있는지 물었습니다. 가능하지만 중지는 사용량 과금만 멈춥니다. 상시 실행 요금은 에이전트를 지울 때까지 계속 나갑니다. 그래서 현실적인 선택은 코드로 남겨 두고, 필요할 때 만들고 끝나면 지우는 것이었습니다.

> 우선 Azure SRE agent 를 구성해주세요. 구성에 문제 없는지 점검후 삭제 할 예정입니다. IaC 구조로 해서 향후 쉽게 다시 구성할 수 있게 해주세요

## 시스템 안이 아니라 옆에

에이전트는 이걸 본 배포 밖에 두었습니다. SRE Agent는 별도 리소스 그룹에, 독립된 구독 범위 Bicep 템플릿으로, 자체 관리 ID와 자체 텔레메트리와 함께 만들어집니다. 본 그룹에는 Reader와 Log Analytics Reader만 받습니다. 템플릿으로 표현할 수 없는 설정, 즉 인시던트 플랫폼, 경보를 조사하는 하위 에이전트, 경보 필터, 일일 상태 점검은 JSON 파일에 둡니다. 운영 CLI에는 `sre up`, `sre check`, `sre down` 세 명령이 생겼습니다. 기본값은 읽기 전용 권한, 검토(Review) 모드, 월 사용량 상한 500유닛(약 $50)입니다.

별도 그룹으로 둔 이유는 지우는 단위를 하나로 만들기 위해서입니다. 리소스 그룹 하나를 지우면 그 안의 에이전트, 관리 ID, 로그 작업 영역, Application Insights가 한꺼번에 사라집니다. 템플릿은 [구독 범위 Bicep 배포](https://learn.microsoft.com/azure/azure-resource-manager/bicep/deploy-to-subscription)라서 그룹을 만드는 일부터 코드에 들어 있습니다. 파일은 다섯 개입니다.

| 파일 | 내용 |
|---|---|
| [`infra/sre-agent/main.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/sre-agent/main.bicep) | 구독 범위. `rg-<env>-sre` 그룹과 모듈 호출 |
| `modules/identity.bicep` | 에이전트용 사용자 할당 관리 ID |
| `modules/agent.bicep` | 에이전트 본체, 자체 텔레메트리, 본 환경 로그 커넥터 |
| `modules/target-roles.bicep` | 본 그룹에 [Reader와 Log Analytics Reader](https://learn.microsoft.com/azure/role-based-access-control/built-in-roles) |
| [`infra/sre-agent/automations.json`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/sre-agent/automations.json) | 인시던트 플랫폼, 하위 에이전트, 경보 필터, 일일 점검 |

JSON 쪽 내용도 구체적이었습니다. 하위 에이전트 `alert-investigator`는 경보 규칙과 KQL을 읽고, 경보 시간대의 App Insights와 Log Analytics를 조회하고, 최근 배포와 대조해 가장 그럴듯한 원인과 근거를 한국어로 보고하도록 지시받습니다. 리소스는 바꾸지 말라는 문장도 들어 있습니다. 경보 필터는 Sev0\~2 경보를 이 하위 에이전트에 넘기고, 자동 조사는 최대 3번입니다. 일일 점검은 `0 0 * * *`로 등록됐고, 포털에 UTC로 보여 한국 시간 오전 9시에 돕니다. 사용법은 [운영 문서](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/operate.md)에 세 줄로 정리됐습니다.

```powershell
python -m ops sre up                            # Bicep 배포(약 4~8분) → 자동화 적용
python -m ops sre check                         # 9개 항목 점검, 실패하면 종료 코드 2
python -m ops sre down --confirm rg-<env>-sre   # 본 그룹 역할 할당 제거 → 그룹 삭제
```

첫 `up`에서 문서에 없던 일을 만났습니다. 인시던트 플랫폼 설정을 바꾸면 에이전트가 몇 분 동안 `InProgress`에 머물고, 그동안 경보 필터 등록이 거부됩니다. 그래서 `up`은 이제 `Succeeded`를 기다린 뒤 다음으로 넘어갑니다. 필터는 실제 하위 에이전트 이름을 가리켜야 한다는 것도 알았습니다. 기본값은 없습니다. 기다리는 동안 필터 등록은 `IncidentPlatformConfigurationPending`으로 거절됐는데, 오류 이름이 원인을 그대로 말해 준 덕분에 오래 헤매지는 않았습니다. 그래서 하위 에이전트를 먼저 만들고, 플랫폼이 `Succeeded`가 된 뒤 필터를 올리는 순서가 코드에 들어갔습니다. 같은 설정이면 플랫폼 변경은 건너뛰므로 `up`을 다시 실행해도 됩니다.

`sre check`는 9개 항목을 모두 통과했습니다. 에이전트 실행, 커넥터 두 개, 본 그룹의 역할 두 개, 하위 에이전트, 필터, 일일 작업. 에이전트는 점검이 다루지 않은 것도 말했습니다. 실제 경보를 조사하는 모습은 아직 아무도 보지 못했다는 점입니다.

그리고 포털을 열었더니 배너가 있었습니다. 상시 실행 요금이 2027년 1월 초까지 면제된다는 내용이었습니다. 그러면 월 비용은 상한 $50 안의 사용량뿐입니다. 동작을 확인한 뒤 당분간 남겨 두기로 했습니다. 이게 PR 73이고, 면제 종료일을 PR과 운영 문서에 적어 두었습니다. [배포 기록](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md)에는 면제가 2027년 1월 3일에 끝나며, 그 뒤에는 상시 월 약 $292가 더해지니 그 전에 유지 여부를 정하라고 적혀 있습니다. 남길지 지울지 정할 날짜가 생긴 셈입니다.

## 출구를 찾아낸 리뷰

5일에는 전반적으로 다시 리뷰해 달라고 했습니다. 에이전트는 읽기 전용 리뷰어 넷을 동시에 돌렸습니다. 지난 리뷰 이후 바뀐 변경, 문서, 애플리케이션 코드, 인프라·운영 코드를 하나씩 맡았습니다. 리뷰어 넷을 동시에 돌리는 방식은 [이 블로그를 시작한 날의 전체 리뷰](../day-16/)와 같았습니다. 대부분은 작은 지적이었습니다. 두 개가 방금 더한 것에 관한 것이었습니다.

환경 전체를 지우는 `teardown`이 SRE 그룹의 존재를 몰랐습니다. teardown 뒤에도 에이전트는 혼자 돌고, 면제가 끝나면 계속 과금됩니다.

`sre down`은 본 그룹에 준 관리 ID의 역할 할당을 에이전트를 통해 찾아 지웠습니다. `up`이 에이전트를 만들기 전에 실패했다면 `down`은 아무것도 찾지 못하고 그 할당을 남겨 둡니다. 역할 할당은 권한을 받는 쪽(본 그룹)에 붙어 있어서, SRE 그룹을 통째로 지워도 따라 지워지지 않습니다. 주인 없는 할당이 본 그룹에 남는 것입니다. 관리 ID는 에이전트보다 먼저 만들어져 역할을 받기 때문에, 중간에 실패하면 정확히 이 상태가 됩니다.

다른 하나는 저장소 자체의 문제였습니다. 공개 저장소인데 문서 여러 곳에 실제 리소스 접미사가 남아 있었습니다. 마스킹은 전에 한 번 했지만 문서는 계속 새로 쓰입니다.

관련 없는 버그도 하나 나왔습니다. 상태 필드가 없는 콘솔 결정 요청을 거절하지 않고 받아 주고 있었습니다. 이제는 409를 돌려줍니다.

수정은 짧았습니다. `teardown`은 SRE 그룹이 있으면 `sre down`을 먼저 실행합니다. [`src/ops/lifecycle.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/lifecycle.py)에 들어간 함수는 이 정도입니다.

```python
def _remove_sre(runner, az, env, sleep) -> None:
    """SRE Agent(rg-<env>-sre)는 본 그룹 밖에 있어 함께 지워지지 않고 상시 과금되므로 먼저 지웁니다."""
    name = env.get("AZURE_ENV_NAME", "").strip()
    if not name:
        return
    group = f"rg-{name}-sre"
    if az(["az", "group", "exists", "-n", group]).strip().lower() == "true":
        sre_agent.down(runner, group, sleep=sleep)
```

`sre down`은 에이전트가 없어도 관리 ID를 직접 조회해 그 역할 할당을 지웁니다([`src/ops/sre_agent.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/sre_agent.py)). CI는 본 템플릿 옆에서 `az bicep build --file infra/sre-agent/main.bicep`도 실행합니다. 따로 사는 템플릿은 따로 빌드하지 않으면 깨져도 아무도 모르기 때문입니다. 실제 접미사는 테스트 데이터까지 모두 자리표시자로 바꿨습니다. 테스트 3,508개가 통과했고, PR 74를 병합·배포하고 smoke까지 확인했습니다.

## 돌아올 기준점

6일에는 테스트를 위해 애플리케이션 게이트웨이를 다시 켜 달라고 했습니다. 밤이면 스스로 멈추기 때문입니다. 그리고 오늘 날짜로 운영 기준점 태그를 만들어 달라고 했습니다.

관례는 이미 있었습니다. 11월 27일에 `demo-2026-11-27`이라는 이름으로 기준점 태그를 만든 적이 있고, 이번 태그 이름은 `demo-2026-12-06`입니다. 컨테이너 레지스트리는 평소 사설 네트워크로만 열려 있어서([배포 창 ADR](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-004-private-network-deploy-window.md)), 운영자 PC에서 이미지를 읽으려면 잠깐 창을 열어야 합니다. 에이전트는 레지스트리 임시 접근 창을 열고, 이미지 네 개의 digest를 읽고, 덮어쓰기와 삭제를 잠갔습니다. 창을 닫고, 배포 설정 스냅숏을 저장소 밖에 저장하고, 주석 태그와 릴리스 노트를 올렸습니다. 노트에는 서비스별 이미지 digest, Function 코드 커밋, 비밀이 아닌 설정이 들어 있고 접미사는 가려 두었습니다. 태그 한 줄 설명은 콘솔 이미지가 PR 74 리뷰 수정을 담은 버전이라는 것, 그리고 정책·모의 API·평가 이미지와 Function 코드가 각각 어느 버전인지입니다.

digest를 적는 것과 [이미지를 잠그는 것](https://learn.microsoft.com/azure/container-registry/container-registry-image-lock)은 짝입니다. 태그 이름은 나중에 다른 이미지를 가리키도록 덮어쓸 수 있지만 digest는 내용의 해시라서 바뀌지 않습니다. 그런데 그 이미지가 레지스트리에서 지워지면 digest만 남고 되돌아갈 곳이 없습니다. 그래서 덮어쓰기와 삭제를 둘 다 막았습니다. git 쪽은 [주석 태그](https://git-scm.com/book/en/v2/Git-Basics-Tagging)라서 만든 시각과 설명이 태그 자체에 남습니다. 앞으로 몇 주 안에 데모가 어긋나도, 이름이 붙은 정상 상태가 하나 있습니다.

## 오늘의 교훈

시스템 옆에 무언가를 더하면 그것만의 출구가 있어야 하고, 정리 절차는 같은 날 그 존재를 알아야 합니다. SRE Agent는 자체 `down`까지 갖춰 공들여 만들었는데도 본 `teardown`은 그걸 남겨 둘 뻔했습니다. "중지"와 "삭제"의 과금도 다릅니다. 값싼 출구가 가장 눈에 띄는 출구가 되게 하고, 무료 기간이 끝나는 날짜는 적어 두세요. 그리고 다른 그룹에 남기는 흔적, 이번에는 역할 할당을 먼저 세어 보세요. 그룹을 지운다고 그 흔적까지 지워지지는 않습니다.
