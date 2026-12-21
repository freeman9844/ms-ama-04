---
layout: post
title: "펜스를 세우고, 지우고, 대출 세 건"
date: 2026-12-19 09:00:00 +0900
lang: ko
ref: day-45
days: "2026-12-19"
permalink: /ko/day-45/
summary: "머지 직전 리뷰가 pause의 마지막 확인과 네임스페이스 삭제 사이에 철회나 타이머가 빠질 수 있다는 틈을 찾았고, 펜스로 막았습니다. 펜스를 실환경에서 31분 동안 세워 본 뒤 Durable Functions와 남은 리소스를 지웠습니다. 되돌아갈 길이 없다는 사실도 그대로 적었습니다. 마지막으로 대표 셀러 세 명이 신청, 승인 또는 거절, 26주 재생을 실제 경로로 다시 지나갔습니다."
---
안녕하세요. [지난 글](../day-44/)은 자동 확장이 게이트웨이 한도를 먼저 찾아내고, 분석 워커에 상한을 건 데서 끝났습니다. 같은 날 오후부터 밤까지는 이 브랜치를 마무리하는 시간이었습니다.

## 머지 전 마지막 리뷰

머지 전에 브랜치 전체를 한 번 더 리뷰하게 했고, 리뷰가 pause에서 틈 하나를 찾았습니다. pause는 큐와 outbox가 비었는지 마지막으로 확인한 뒤 네임스페이스를 지웁니다. 그런데 1분 job은 그동안에도 돌고 있습니다. 확인과 삭제 사이 몇 분 안에 job이 철회 명령이나 기한 타이머를 버스로 보내면, 그 메시지는 네임스페이스와 함께 사라집니다. 동의 철회가 조용히 사라지는 건 이 프로젝트에서 가장 피해야 할 일입니다.

그래서 펜스를 세웠습니다. pause는 이제 두 단계로 나뉩니다.

1. DRAINING: 콘솔 쓰기와 워커 같은 생산자를 끄고 큐와 outbox를 비운다.
2. FENCED: 1분 job이 버스에 보내지 않게 하고, 펜스 전에 시작된 실행이 끝나길 기다린다. 다시 확인한 뒤 지운다.

펜스 뒤에 생긴 메시지는 Cosmos outbox에 남았다가 resume 뒤에 보내집니다. 데드레터 큐에 메시지가 하나라도 있으면 pause를 거부합니다. 심사역 결정이 거기 들어 있을 수 있으니까요.

데드레터 큐(DLQ)는 정해진 횟수만큼 배달에 실패한 메시지가 따로 쌓이는 큐입니다([Service Bus DLQ](https://learn.microsoft.com/en-us/azure/service-bus-messaging/service-bus-dead-letter-queues)). 이 시스템은 10번 실패하면 DLQ로 보냅니다. 네임스페이스를 지우면 DLQ도 함께 사라지므로, 버려도 된다는 걸 사람이 확인했을 때만 `--discard-dlq`로 넘어가게 했습니다. 펜스는 환경 플래그 두 개로 움직입니다. 먼저 `SERVICEBUS_DRAINING=true`로 생산자를 끄고, 큐가 비면 `SERVICEBUS_FENCED=true`로 1분 job의 버스 연결을 뺍니다. 삭제 전에 실패하거나 시간이 다 되거나 Ctrl+C로 멈추면 두 플래그를 모두 `false`로 되돌립니다. 반쯤 닫힌 상태로 남지 않게 하려는 겁니다.

같은 커밋에서 outbox 확인도 엄격해졌습니다. 1분 job을 `outbox-pending`으로 돌려 남은 outbox 수를 세는데, 예전에는 Succeeded면 0건으로 쳤습니다. 아무것도 찍지 않고 Succeeded로 끝나는 이미지라면 거짓 "0건"이 됩니다. 이제 [`src/ops/lifecycle.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/lifecycle.py)는 로그의 `OUTBOX_PENDING n` 줄을 반드시 읽고, 상태와 숫자가 맞는지까지 봅니다.

```python
left, dead = _scan(az, group, namespace)   # 활성·예약 남은 것, DLQ
if dead and not discard_dlq:
    raise OpsError(f"pause 거부: 배달 못 한 메시지(DLQ) {', '.join(dead)}. ...")

pending = int(result_line(..., OUTBOX_PENDING, ...))  # 줄이 없으면 OpsError
if (status == "Succeeded") != (pending == 0) or pending < 0:
    raise OpsError(f"outbox 확인 job {execution}이 {status}인데 {OUTBOX_PENDING} {pending}입니다.")
```

보낼 메시지를 먼저 Cosmos outbox에 적고 나중에 보내는 [트랜잭션 outbox 패턴](https://learn.microsoft.com/en-us/azure/architecture/databases/guide/transactional-outbox-cosmos) 덕분에, 펜스 뒤에 생긴 철회도 사라지지 않고 기다립니다.

PR CI에서는 두 가지가 걸렸습니다. 개발용 의존성에 `azure-servicebus`가 빠져 있었고, 베이스 이미지는 이미 최신 태그인데도 HIGH CVE가 9개 나왔습니다. Dockerfile 6개에 `tdnf upgrade`를 넣어 해결했습니다. 19시 38분에 PR이 머지됐습니다. 163개 파일, +32,596/−904 줄이었습니다.

## 펜스를 실제로 세워 보기

상태를 묻고 나서 이렇게 말했습니다.

> 이후 단계 진행

에이전트가 내놓은 선택지 중 배포, pause 리허설, 시험 신청 정리, 그리고 Functions 제거(T17)를 골랐습니다. 19시 51분부터 배포하고 smoke를 통과했습니다. 부하 측정 때 남겨 둔 시험 신청 세 건도 닫았습니다. 하나는 기한 타이머로 결정 없이 종료됐고, 하나는 철회, 하나는 거절이었습니다.

20시 24분, 펜스를 넣은 pause를 실환경에서 처음 돌렸습니다.

| 단계 | 시각 | 걸린 시간 / 비고 |
|---|---|---|
| DRAINING 프로비전 | 20:25–20:31 | 5분 39초 |
| 비우기 | \~20:37 | outbox 0 (20:34:18) |
| FENCED 프로비전 | 20:37–20:44 | 6분 51초 |
| 마지막 프로비전 | 20:49–20:55 | 5분 38초 |
| 네임스페이스 삭제 | 20:55 | 데드레터 0 |

모두 1,856초, 약 31분이었습니다. 1분 job은 20시 42분 실행까지 버스를 썼고, 20시 43분부터는 버스 없이 돌았습니다. 실패한 실행은 없었습니다.

펜스가 정말 섰는지는 1분 job의 실행 기록으로 확인했습니다. Container Apps Job은 실행마다 그때의 템플릿(환경 변수 포함)을 남깁니다. 20시 36분부터 42분까지의 실행은 `SERVICEBUS_ENABLED=true`와 Service Bus 주소를 갖고 있었고, 펜스 전 마지막 실행은 20시 42분 21초에 끝났습니다. 20시 43분부터의 실행은 `SERVICEBUS_ENABLED=false`에 주소가 빈 값이었습니다. pause는 이 마지막 실행이 끝나길 기다린 뒤에야 큐를 다시 보고 지웠습니다. 아침의 907초보다 두 배쯤 길어진 건 프로비전이 한 번 더 들기 때문입니다. 펜스는 공짜가 아니지만, 데모가 없는 저녁에 한 번 쓰는 시간이니 감당할 만합니다. resume(20:57:47)은 444초가 걸렸고, 21시 5분에 smoke를 통과했습니다.

## 되돌아갈 길을 지우기

이제 Functions를 지울 차례였습니다. 설계에서 정한 대로 부하 측정을 통과하기 전에는 지우지 않았고, 롤백도 지우기 전까지만 가능하다고 적어 두었습니다. T17 PR은 95개 파일, +602/−3,949 줄입니다. `function_app.py`와 오케스트레이션, Functions Bicep, 전환 명령, 큐·테이블용 Private Endpoint, Cosmos leases 컨테이너와 Private DNS 정의를 지웠습니다.

여기서도 코드 리뷰가 하나를 잡았습니다. 콘솔의 시스템 상태 화면과 경보 하나가 여전히 지운 Functions 앱을 보고 있었습니다. 그대로 뒀다면 상태 배지는 영원히 회색이었을 겁니다. 둘 다 워커와 1분 job을 보도록 바꾸고 22시 3분에 머지했습니다.

배포가 끝나고 22시 14분에 smoke를 통과했지만, Bicep 증분 배포는 템플릿에서 빠진 리소스를 지우지 않습니다. 22시 19분부터 29분까지 직접 지웠습니다.

- Function 앱과 그 Private Endpoint, 플랜
- 스토리지 큐 14개, task hub 테이블 3개와 컨테이너 4개
- 역할 할당 6개, Cosmos leases 컨테이너, Private DNS 영역 3개
- 옛 경보 하나

경보는 `scheduled-query delete --yes`가 EOFError로 실패해서 `az resource delete`로 지웠습니다. 정리 뒤 smoke도 22시 30분에 통과했습니다.

Bicep의 기본 [배포 모드](https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/deployment-modes)는 증분(incremental)이라, 템플릿에 없는 리소스는 건드리지 않습니다. 템플릿에 없는 것을 모두 지우는 완전(complete) 모드는 너무 위험해서, 지울 목록을 [배포 런북](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy.md)에 순서대로 적고 손으로 지웠습니다.

목록이 이렇게 긴 건 Durable Functions가 상태를 Azure Storage에 두기 때문입니다. [작업 허브](https://learn.microsoft.com/en-us/azure/azure-functions/durable/durable-functions-task-hubs)라는 이름 아래 제어 큐 4개(`lending-control-00`\~`03`)와 작업 큐 1개(`lending-workitems`), 기록·인스턴스·파티션 테이블 3개, 리스용 컨테이너가 생깁니다. 여기에 옛 큐 9개, Functions 배포 패키지와 비밀을 담던 컨테이너, 큐·테이블·Functions용 Private DNS 영역이 더해졌습니다. 반대로 남긴 것도 있습니다. 아직 쓰는 곳이 있는 blob Private Endpoint, 런타임 예외를 보는 새 경보, 그리고 Functions용 서브넷입니다. 서브넷은 다음 Bicep 변경에서 지우기로 했습니다.

이제 Durable로 돌아가는 롤백은 없습니다. 되돌린다면 머지 전 커밋으로 다시 배포해야 하는데, 이 경로는 리허설하지 않았습니다. 그 사실을 운영 문서에 그대로 적었습니다.

## 대표 셀러 세 명으로 끝까지

smoke는 통과했지만, 사용자가 실제로 지나가는 길은 아직 확인하지 않았습니다.

> 대표 케이스로 테스트 해서 정상적으로 신청, 거부, 사후 26주 재생등이 정상 동작하는지 확인해주세요

에이전트가 영어로 답하길래 한 줄을 더 보냈습니다.

> 답변은 반드시 한글로 해주세요

22시 58분부터 23시 10분까지, App Gateway를 거쳐 콘솔 데모 로그인으로 [엿새 전 한 건을 끝까지 따라갔던](../day-41/) 그 경로를 세 셀러가 지나갔습니다.

| 셀러 | 접수 → 심사역 대기 | 정책 코드 | 결정 | 26주 재생 |
|---|---|---|---|---|
| 간식 박스 셀러(기회 발굴) | 165초 | R103, R107, R108, S003 | 승인 | 206초, 26/26주, 7주차 무렵 경보 1, 정지·미납 없음 |
| 비타민 셀러(숨은 위험) | 72초 | R107, R108, R112 | 사유를 남기고 거절 | — |
| 베이커리 셀러(평범한 적격) | 154초 | R107, R108 | 승인 | 92초, 26/26주, 경보·미납 없음 |

간식 박스 셀러의 승인과 비타민 셀러의 거절은 결정 뒤 5초 안에 화면에 반영됐습니다. 오류도, 손으로 고친 단계도 없었습니다. 세 건은 콘솔 목록에 그대로 남겨 두었습니다.

표의 시간은 상태를 10초, 결정 반영을 5초 간격으로 폴링해서 잰 값이라 그 단위만큼의 근사입니다. 정책 코드도 셀러마다 갈렸습니다. 세 건 모두 공통 코드 두 개를 받았고, 기회 발굴 셀러에는 R103과 S003이, 숨은 위험 셀러에는 R112가 더 붙었습니다. 런타임을 통째로 바꾼 뒤에도 세 갈래가 각자 의도한 결론에 닿았습니다. 기록은 [배포 이력](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md)에 남겼습니다.

그날 마지막으로 README를 바뀐 구조에 맞게 고쳐 달라고 했고, 23시 50분에 머지됐습니다.

## 오늘의 교훈

지우는 일은 되돌릴 수 없으니 순서가 전부입니다. 부하를 통과하기 전에는 지우지 않았고, 지운 뒤에는 되돌아갈 길이 없다는 사실을 숨기지 않고 적었습니다. 펜스는 마지막 확인과 삭제 사이의 몇 분에 무엇이 끼어들 수 있는지를 묻는 장치입니다. 그 질문은 리뷰가 던졌고, 실환경에서 31분을 들여 답했습니다. 그리고 구조를 통째로 바꾼 뒤에 가장 확실한 확인은 smoke 34개가 아니라, 진짜 대출 세 건이 사용자가 다니는 길로 처음부터 끝까지 지나가는 것이었습니다.
