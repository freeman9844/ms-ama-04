---
layout: post
title: "리뷰 하나, 묶음 다섯"
date: 2026-12-10 09:00:00 +0900
lang: ko
ref: day-38
days: "2026-12-10"
permalink: /ko/day-38/
summary: "저장소 전체 리뷰가 네 묶음으로 돌아왔고, 저는 전부 골랐습니다. 저녁까지 PR 다섯 개가 머지됐습니다. 돈 버그, 문서, 공급망, 정리, 관측입니다. 에이전트는 두 번 자기 스펙과 다르게 갔고, 한 번은 최종 리뷰가 경보를 꺼 버릴 수정을 잡아냈습니다."
---
안녕하세요. 공정성 경보는 [지난 글](../day-37/)에서 있는 그대로 먼저 기록하고, 그 뒤에 측정했습니다. 10일 아침, 하나만 빼고 전부 다시 봐 달라고 했습니다.

> /superpowers:brainstorming 전체 리포지토리를 점검해주고 개선할 점이 있을지 분석해주세요(데모와 같은 작업은 향후 진행예정이라 제외해주세요)

그리고 또 점수 리뷰가 되지 않도록 한 줄을 더했습니다.

> 다시 전반적으로 점검 및 개선점이 있을지 확인하는 작업입니다.

에이전트는 [main이 lint에서 실패한 날의 리뷰](../day-35/)처럼 다시 읽기 전용 리뷰어 네 명을 보냈습니다. 코드와 테스트, 인프라와 CI, 루브릭, 문서입니다. 돌아온 결과는 묶음으로 정리했습니다. A는 코드 정확성, B는 문서 일관성, C는 보강, D는 비용이 드는 재측정입니다. 에이전트는 A와 B를 추천했고, 저는 넷 다 골랐습니다. 묶음마다 같은 순서로 갔습니다. 짧은 설계, 계획, 작업, PR, 그리고 머지마다 묻기입니다.

## A와 B: 돈과 말

A에서 가장 나쁜 지적은 돈에 관한 것이었습니다. 일반 승인 경로는 이미 금액을 셀러가 요청한 만큼으로 막고 있었습니다(`min(requested, …)`). 그런데 예외 승인 경로는 상품 최대치인 $10,000까지 허용했습니다. 예외 승인이 요청보다 많이 승인할 수 있었던 것입니다. 수정은 상한을 걸었고, 최종 리뷰는 전날과 같은 점을 다시 짚었습니다. 재생입니다. 예전 규칙으로 시작한 여정은 예전 규칙으로 재생돼야 하니, 오케스트레이터는 `journey_version` 3부터만 상한을 적용합니다. 콘솔은 버전과 관계없이 모든 신청을 검사합니다. A는 동의 발급이 실패하는 모든 경로에서 정리하게 하고, 스윕이 끝나지 않은 삭제를 다시 시도하게도 했습니다. 테스트 3,681개가 통과했고, PR 98은 머지와 배포를 마쳤고, smoke도 통과했습니다.

[설계 문서](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-10-correctness-fixes-design.md)는 네 가지를 짧게 적었습니다. 예외 승인 금액이 신청 금액을 넘으면 심사역 결정을 `amount_exceeds_request`로 거절합니다. 동의 발급은 상품 불일치, 원천 저장소 실패, 큐 전송 실패 중 무엇으로 끝나든 동의를 무효로 돌리고 만들다 만 것을 거둡니다. `consent.granted` 이벤트는 수명 주기 예약이 성공한 다음에만 냅니다. 그래야 액티비티가 재시도돼도 주인 없는 동의나 중복 이벤트가 남지 않습니다. 스윕은 원천 데이터를 쓴 적 없이 끝난 동의도 잡아 삭제를 다시 시도하되, 20번에서 멈추고 사람에게 넘깁니다. 마지막으로 재생을 시작한 뒤의 쓰기는 문서 전체를 덮어쓰지 않고 ETag 조건부 갱신으로 바꿨습니다. 그 사이 다른 곳에서 바꾼 필드를 지우지 않기 위해서입니다.

B는 문서만 바꿨습니다. 한 문서는 동의 범위를 세 개로 적었는데, 코드는 마켓플레이스 데이터를 포함해 네 개입니다. 소트 리더십 글은 v1.3으로 발행됐는데 v1.2로 적혀 있었습니다. 서로 다른 "세 번의 실행" 두 묶음이 어떤 실행인지 밝히지 않은 채 설명돼 있었습니다. 한국어판과 영어판도 서로 어긋나 있었습니다. PR 99는 실행마다 ID로 이름을 붙이고 두 언어를 다시 맞췄습니다.

## C: PR 세 개, 스펙과 다르게 간 두 번

C는 셋으로 나눠 C1, C3, C2 순서로 했습니다. [C 설계 문서](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-10-hardening-c-design.md)는 범위를 세 가지로 견줬습니다. C1과 C3만 하는 안, C1·C3에 C2의 추가 작업까지 하는 안, 그리고 쓰지 않는 `gpt-5.4-mini` 배포 삭제까지 포함하는 안입니다. 두 번째를 골랐습니다. 삭제는 되돌릴 수 없어서입니다. 하지 않을 일도 적었습니다. 테스트 병렬화(pytest-xdist)는 전체 묶음이 6.5분이라 급하지 않았습니다. CI에서 what-if를 돌리려면 GitHub에 Azure 자격 증명을 넣어야 해서 뺐습니다. Function App 진단 설정은 이미 Application Insights로 보고 있었습니다.

C1은 공급망입니다. GitHub Actions 일곱 개를 커밋 SHA로, 베이스 이미지를 digest로 고정하고, 고정되지 않은 새 항목이 나타나면 실패하는 테스트를 넣었습니다. Dependabot은 pip, Docker, Actions의 주간 업데이트 PR을 엽니다. 새 워크플로는 이미지 다섯 개를 빌드해 Trivy로 스캔하고, 수정이 나온 CRITICAL이나 HIGH 문제가 있을 때만 실패합니다. 다섯 개 모두 첫 스캔을 통과했습니다. 계획에는 올해 초 Trivy 액션 자체의 태그가 악성 커밋으로 옮겨진 일이 있었다고 적혀 있었고, 그래서 태그를 믿지 않고 릴리스를 SHA로 고정했습니다. 리뷰어는 빈틈 하나를 Minor로 봤습니다. 고정 검사가 `.yaml` 워크플로 파일을 읽지 않았던 것입니다. 에이전트는 그 빈틈이 검사가 파일을 조용히 건너뛰게 만든다며 Important로 올리고 고쳤습니다. PR 100입니다.

태그 대신 SHA로 고정하는 이유는 GitHub의 [Actions 보안 강화 가이드](https://docs.github.com/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions)에도 있습니다. 태그는 저장소 주인이 언제든 다른 커밋으로 옮길 수 있지만, 전체 길이의 커밋 SHA는 바꿀 수 없습니다. 대신 고정한 버전은 저절로 오르지 않으니 누군가 올려 줘야 합니다. 그 일을 Dependabot에 맡겼습니다. 설정은 생태계마다 같은 모양입니다.

```yaml
- package-ecosystem: pip
  directories: [/, /src/orchestrator]
  schedule:
    interval: weekly
    day: monday
    timezone: Asia/Seoul
  groups:
    pip:
      patterns: ["*"]
  open-pull-requests-limit: 5
```

`groups`로 업데이트를 생태계별 PR 하나로 묶어, 매주 월요일 PR이 쏟아지지 않게 했습니다. Docker는 이미지 다섯 개의 디렉터리를, Actions는 저장소 루트를 봅니다. 옵션은 [Dependabot 설정 문서](https://docs.github.com/code-security/dependabot/dependabot-version-updates/configuration-options-for-the-dependabot.yml-file)에 있습니다. 목록에서 빠진 디렉터리가 생기면 [공급망 테스트](https://github.com/freeman9844/ms-ama-04/blob/main/tests/ci/test_supply_chain.py)가 실패합니다. 베이스 이미지는 다섯 개 모두 Azure Linux의 Python 3.12 이미지이고, 태그 뒤에 digest를 붙여 고정했습니다. Trivy는 아직 수정판이 없는 취약점은 무시(`ignore-unfixed`)하게 했습니다. 고칠 방법이 없는 문제로 빌드를 막으면, 사람들은 결국 스캔을 끄게 되기 때문입니다.

C3은 정리였고, 여기서 에이전트는 스펙과 다르게 갔습니다. 스펙은 평가 하네스에 연결 재시도를 넣으라고 했습니다. 그런데 평가는 이미 운영과 같은 함수를 부르고, 그 함수가 재시도합니다. 한 겹을 더 넣으면 평가가 운영과 같아지는 게 아니라 달라집니다. 그래서 코드는 그대로 두고, 재시도가 한 겹이라는 것을 테스트로 고정했습니다. `sleep`에 기대던 테스트는 이벤트 대기로 바꿨습니다. 가격 로더 두 개는 하나가 됐고, 파일럿의 비용 단위는 KRW에서 USD로 옮겼습니다. PR 103입니다.

C2는 라이브 인프라를 바꾸는 일이라, 에이전트는 추가만 하도록 범위를 좁혔습니다. Service Bus와 Foundry 진단 로그를 Log Analytics로 보내고, 하루 상한을 2 GB로 걸었습니다. 최근 31일 동안 하루 평균은 0.36 GB, 최대는 0.92 GB였습니다. 배포 전에 브랜치와 main 양쪽에서 what-if를 돌렸습니다. 새로 생긴 것은 생성 두 개와 수정 하나뿐이었고, 삭제는 없었습니다. 의미 없는 수정 128건은 main에서도 똑같이 나왔습니다. 그리고 최종 리뷰가 진짜 문제를 찾았습니다. 상한에 닿으면 수집이 멈추고, 기존 경보 네 개와 콘솔 차트는 그냥 조용해집니다. 그래서 상한 도달 경보를 추가했습니다. PR 104입니다.

## 상한에 닿는 날을 미리 보기

C2에서 바뀐 것을 조금 더 풀어 보면 이렇습니다. [진단 설정](https://learn.microsoft.com/azure/azure-monitor/essentials/diagnostic-settings)은 리소스의 플랫폼 로그와 메트릭을 어디로 보낼지 정하는 리소스 단위 설정입니다. Service Bus는 모든 로그(`allLogs`)와 메트릭을, Foundry 계정은 감사 로그(`audit`)와 메트릭을 Log Analytics로 보냅니다. Foundry 로그는 `AzureDiagnostics` 테이블에 쌓입니다. 하루 상한은 Bicep의 `workspaceCapping.dailyQuotaGb`를 무제한(-1)에서 2로 바꾼 한 줄입니다. 2 GB는 최근 최대치 0.92 GB의 두 배가 넘습니다. 테이블별 사용량은 이렇게 봤습니다.

```kusto
Usage
| where TimeGenerated > ago(1d)
| summarize GB = sum(Quantity) / 1000 by DataType
| order by GB desc
```

[일일 상한 문서](https://learn.microsoft.com/azure/azure-monitor/logs/daily-cap)대로라면, 상한에 닿은 뒤에는 다음 초기화 시각까지 대부분의 데이터가 수집되지 않습니다. 메트릭 기반이 아니라 로그 쿼리 기반인 경보는 볼 데이터가 없으니 울리지 않습니다. 장애처럼 보이지 않고, 그냥 조용한 날처럼 보입니다. 그래서 추가한 경보는 수집이 멈췄다는 사실 자체를 봅니다. 작업 영역이 남기는 `_LogOperation` 기록에서 수집 범주의 `OverQuota`를 15분마다 찾고, 심각도 2로 알립니다. Bicep은 [ops-insights 모듈](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/ops-insights.bicep)에 있습니다.

```kusto
_LogOperation
| where Category =~ "Ingestion"
| where Detail contains "OverQuota"
```

what-if의 "의미 없는 수정 128건"도 이유가 있었습니다. [what-if](https://learn.microsoft.com/azure/azure-resource-manager/bicep/deploy-what-if)는 템플릿과 지금 리소스 상태를 비교하는데, 읽기 전용 속성, 배포 전에 미리 계산되는 `reference()` 값, 배열 순서 차이를 모두 수정으로 표시합니다. 그래서 브랜치의 결과만 보면 무엇이 새 변경인지 알 수 없습니다. main에서도 같은 명령을 돌려 두 결과의 차이만 읽었고, 그 차이가 생성 두 개와 수정 하나였습니다. 프로비저닝은 두 번 돌렸고 각각 5분 3초, 5분 46초가 걸렸습니다.

C2 뒤의 smoke는 한 번 실패했습니다. 동의 삭제에서였습니다. 에이전트는 C2가 아니라 앱의 버그라고 했습니다. 그 일이 남은 하루를 다 썼고, 다음 글의 이야기입니다. 비용이 드는 재측정인 묶음 D는 미뤘습니다.

## 오늘의 교훈

스펙은 코드를 읽기 전에 한 추측입니다. "재시도를 넣어라"가 실은 재시도 두 겹을 뜻했던 것처럼 코드가 다르게 말하면, 그렇다고 말하고 실제 동작을 테스트로 고정하는 것이 맞습니다. 그리고 한도를 하나 넣을 때마다, 그 한도에 닿는 날 무슨 일이 생기는지 물어 보세요. 비용을 막아 주는 상한이, 상한에 닿았다고 알려 줄 경보까지 꺼 버릴 수 있습니다.
