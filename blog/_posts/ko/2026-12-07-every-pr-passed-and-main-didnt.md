---
layout: post
title: "PR은 모두 통과했고, main은 실패했다"
date: 2026-12-07 09:00:00 +0900
lang: ko
ref: day-35
days: "2026-12-07"
permalink: /ko/day-35/
summary: "아침 리뷰가 PR 네 개가 됐습니다. 상태 프로브, 더 안전한 주차 저장, 콘솔 수정, 문서. 각자 CI를 통과했는데 함께 머지하자 main이 lint에서 실패했습니다. 리뷰는 제가 고르지 않은 시급 항목 두 개도 남겼고, 에이전트는 그 항목을 계속 짚었습니다."
---
안녕하세요. [지난 글](../day-34/)에서는 친절한 오류 문구 뒤에 크기 제한이 숨어 있었습니다. 7일 오전에 다시 리뷰를 부탁했습니다.

> 전반적으로 개선할 점이 있는지 리뷰해주세요

에이전트는 [지난 전체 리뷰](../day-33/) 뒤로 코드 변경이 적다며 바뀐 부분만 리뷰어에게 맡겼습니다. 1분 뒤 범위를 넓혔습니다.

> 리뷰 이후 코드만이 아니라 전체적으로 다시 리뷰해주세요

그래서 저장소를 넷으로 나눠 읽기 전용 리뷰어 네 명을 동시에 돌렸습니다. 문서와 루브릭 증거, 콘솔, 인프라와 운영, 에이전트와 오케스트레이터입니다. 그동안 에이전트는 라이브 Azure 상태를 직접 점검했습니다.

## 돌아온 것

시급 항목은 세 개였습니다. 미리 만들어 둔 데모 심사 건은 심사역 대기 7일 뒤 스스로 닫히게 돼 있어서(`close_hours=168`) 10일쯤 닫힙니다. 이미지 빌드용 임시 레지스트리 접근 창은 `--default-action Allow`라서 운영자가 아니라 인터넷 전체에 열리고, 저절로 닫히지도 않습니다. 발표 시간 근거도 약했습니다. 대본은 40장에 약 64분인데, 2분 데모를 시간을 재며 해 본 리허설 기록이 없었습니다.

레지스트리 항목은 설명이 조금 필요합니다. 이 환경은 레지스트리를 평소 사설 네트워크로만 열어 두고, 이미지를 빌드할 때만 [배포 창](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-004-private-network-deploy-window.md)을 잠깐 엽니다. 그런데 창을 여는 명령이 공용 접근을 켜면서 [네트워크 규칙의 기본 동작](https://learn.microsoft.com/azure/container-registry/container-registry-access-selected-networks)까지 `Allow`로 바꾸고 있었습니다. 레지스트리 쪽에는 운영자 IP로 좁히는 규칙이 없으니, 기본 동작이 허용이면 인터넷 어디서나 닿을 수 있습니다.

```python
registry = ["az", "acr", "update", "-n", env["ACR_NAME"],
            "--public-network-enabled", "true" if acr else "false",
            "--default-action", "Allow" if acr else "Deny", "-o", "none"]
```

나머지는 코드 지적이었습니다. POST로 그린 화면에서 언어를 바꾸면 405가 났습니다. 일부 오류 문구에는 한국어가 없었습니다. `/system` 화면의 "최근 24시간"은 UTC 시각을 한국 시간으로 저장된 시각과 비교해서, 실제로는 약 33시간 창이었습니다. 데모 로그인 시도에는 아무 제한이 없었습니다. 영향이 가장 큰 세 건, 사전 준비 건 만료와 레지스트리 창과 405는 에이전트가 코드로 직접 확인했고, 나머지는 리뷰어 결과이며 따로 검증하지 않았다고 밝혔습니다.

저는 네 묶음을 골랐습니다. 문서, 모니터링 저장, 콘솔, 인프라 보강입니다. 에이전트는 worktree 네 개에서 동시에 진행했습니다.

- PR 85는 컨테이너 앱 세 개에 `/healthz` 기반 startup·liveness·readiness 프로브를 달고, CI에 ruff와 `az bicep lint`, 야간 인프라 테스트를 넣었습니다.
- PR 86은 주간 모니터링 단계가 etag로 저장하게 했습니다. 충돌하면 다시 읽고, 다른 인스턴스가 그 주를 이미 기록했으면 자기 결과를 버립니다. 아니면 자기가 맡은 필드만 다시 적용합니다.
- PR 87은 405, 빠진 한국어 문구, 24시간 창, 한국 시간대 없이 찍히던 시각을 고쳤습니다. 로그인은 10분에 실패 10회로 제한하고, 데모 비밀번호를 바꾸면 기존 세션이 끝나게 했습니다.
- PR 84는 문서를 다시 맞췄습니다.

## 네 PR 들여다보기

[상태 프로브](https://learn.microsoft.com/azure/container-apps/health-probes)는 Container Apps가 컨테이너에 주기적으로 "살아 있니?"를 묻는 장치입니다. startup은 처음 뜰 때까지 기다려 주고, liveness는 멈춘 컨테이너를 다시 시작하고, readiness는 준비 안 된 복제본에 트래픽을 보내지 않습니다. 그전까지 세 앱에는 이게 없었습니다. [`infra/modules/container-app.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/container-app.bicep)에 들어간 값은 이렇습니다.

```bicep
var probes = placeholder || empty(healthPath) ? null : [
  { type: 'Startup',   httpGet: healthGet, initialDelaySeconds: 10, periodSeconds: 10, timeoutSeconds: 5, failureThreshold: 10 }
  { type: 'Liveness',  httpGet: healthGet, initialDelaySeconds: 10, periodSeconds: 30, timeoutSeconds: 5, failureThreshold: 3 }
  { type: 'Readiness', httpGet: healthGet, initialDelaySeconds: 10, periodSeconds: 10, timeoutSeconds: 5, failureThreshold: 3 }
]
```

startup이 최대 약 110초(10초 + 10초 × 10회)를 기다리는 건 OpenTelemetry와 SDK 초기화로 콜드 스타트가 느리기 때문입니다. 아직 실제 이미지가 없는 자리표시 컨테이너에는 `/healthz`가 없으니 프로브를 걸지 않습니다. ruff는 스타일 규칙 없이 실제 버그를 잡는 `F`(pyflakes)와 구문 오류 `E9`만 켰고, Bicep 쪽은 [`az bicep lint`](https://learn.microsoft.com/azure/azure-resource-manager/bicep/linter)가 붙었습니다. 야간 인프라 테스트는 매일 18:00 UTC, 한국 시간 새벽 3시에 돕니다.

etag 저장은 [12월 3일 리뷰가 짚은 문제](../day-31/)의 연장선입니다. 그때는 끄기 필드 하나를 지켰고, 이번에는 주차 저장 전체를 지킵니다. 주간 처리는 대출 문서를 읽은 뒤 조사(LLM)와 연락에 수 초에서 수십 초를 쓰고, 그 뒤 etag 없이 통째로 덮어썼습니다. 그 사이에 들어온 끄기나 결정, 같은 주차의 재전달이 조용히 사라질 수 있었습니다. Cosmos DB의 [낙관적 동시성](https://learn.microsoft.com/azure/cosmos-db/nosql/database-transactions-optimistic-concurrency)은 "내가 읽은 버전(etag)이 아직 그대로일 때만 쓴다"는 규칙입니다. 이제 충돌하면 다시 읽고, 주차 처리가 맡은 필드만 새 문서에 얹어 다시 시도합니다.

로그인 제한은 클라이언트별로 10분 안에 10번 실패하면 429를 돌려줍니다. 배포는 프로비저닝 5분을 포함했고, 세 앱 모두 프로브 세 종류가 걸린 채 Healthy였습니다. 콘솔의 인증 계층이 `/healthz` 프로브를 막지 않는다는 것도 이때 확인됐습니다. 프로브는 복제본을 직접 부르고, 인증은 인그레스 경로에만 있기 때문입니다.

테스트 3,582개가 통과했습니다. 오케스트레이터 배포는 세 번째에 성공했습니다. 도중에 사무실의 외부 IP가 바뀌어 임시 접근 규칙이 맞지 않게 됐기 때문입니다. 그 규칙은 마지막에 지웠습니다.

## 다섯 번째 PR

배포 기록을 PR 88로 올렸는데 lint 검사가 실패했습니다. Actions 링크를 붙여 이유를 물었습니다. 실패는 PR 88에 있지 않았습니다. main에 있었습니다. 중첩 함수가 `except` 변수를 참조하는 ruff F821이었습니다. 네 PR은 각자 자기 브랜치에서 CI를 통과했지만, 네 개를 합친 상태로는 한 번도 CI가 돌지 않았습니다.

정확히는 두 PR이 처음 만난 자리였습니다. PR 85가 ruff 검사를 CI에 넣었고, PR 86이 주간 처리에 새 코드를 넣었습니다. PR 86의 브랜치에는 ruff 검사가 없었고, PR 85의 브랜치에는 그 코드가 없었습니다. 둘 다 초록불이었지만, 합쳐진 main에서 처음으로 새 검사가 새 코드를 읽은 것입니다. 걸린 규칙은 [F821(정의되지 않은 이름)](https://docs.astral.sh/ruff/rules/undefined-name/)이었습니다. Python은 [`except ... as e` 블록이 끝나면 `e`를 지웁니다](https://docs.python.org/3/reference/compound_stmts.html#the-try-statement). 그래서 블록 안에서 정의한 중첩 함수가 나중에 `e`를 읽으면 이름이 없을 수 있습니다. 수정은 두 줄이었습니다.

```python
    except Exception as exc:  # noqa: BLE001
        e = exc  # 중첩 함수 mark가 참조할 일반 지역 변수(except 대상 이름은 블록 끝에서 지워진다)
        outcome = None

        def mark(loan: dict[str, Any]) -> bool | None:
            ...  # e를 읽는다
```

GitHub에는 이런 경우를 위해 합친 결과로 검사를 다시 돌리는 [머지 큐](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue) 같은 장치가 있습니다. 이날 우리는 그런 장치 없이 네 개를 1분 남짓 사이에 차례로 머지했고, 그 틈을 main의 lint가 잡았습니다. 에이전트는 PR 89로 main을 먼저 고친 뒤 PR 88을 갱신해 머지했습니다. 동작이 바뀌지 않는 수정이라 재배포는 필요 없었습니다.

남은 이슈가 있는지 묻자 답은 짧았습니다. 제가 고르지 않은 시급 항목 두 개가 그대로 있었습니다. 데모 건은 10일쯤 닫히고, 레지스트리 창은 여전히 모두에게 열립니다. 로그인 제한은 클라이언트가 보내는 헤더를 믿어서 우회될 수 있습니다. 방화벽의 운영자 IP 필터는 꺼져 있습니다. 제가 고르지 않았다고 에이전트가 이 항목들을 빼지는 않았습니다.

지금 구조로 한 달에 얼마나 드는지도 물었습니다. 실제 청구 기준으로 최근 30일은 약 $896이었습니다. 숫자는 Azure의 [Cost Management 비용 분석](https://learn.microsoft.com/azure/cost-management-billing/costs/quick-acm-cost-analysis)이 보여 주는 실제 청구액이고, 문서의 추정치가 아닙니다. 그런데 하루 비용이 11월 $15\~30에서 12월 초 평균 $40.5로 올라, 이 속도면 한 달 약 $1,200입니다. 가장 큰 항목은 밤마다 멈추는데도 $195인 애플리케이션 게이트웨이였습니다. [WAF를 앞에 두기 전에 비용부터 물었던 날](../day-11/) 들어온 바로 그 리소스입니다.

## 오늘의 교훈

"PR마다 통과했다"는 합친 결과가 통과했다는 뜻이 아닙니다. 여러 브랜치를 한 번에 머지했다면, 합친 결과에서 검사를 한 번 더 돌리세요. 특히 한 PR이 검사 규칙을 바꾸고 다른 PR이 코드를 바꿨다면, 둘이 처음 만나는 곳은 main입니다. 그리고 리뷰는 고치지 않기로 한 항목이 어딘가에 계속 적혀 있을 때 끝난 것입니다. 고르지 않았다고 사라지지는 않습니다.
