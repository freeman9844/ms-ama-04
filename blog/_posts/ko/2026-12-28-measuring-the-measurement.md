---
layout: post
title: "측정을 다시 측정하다"
date: 2026-12-28 09:00:00 +0900
lang: ko
ref: day-51
days: "2026-12-28 – 2026-12-29"
permalink: /ko/day-51/
summary: "워커별 열쇠와 두 단계 가드레일 뒤의 리포 전반 점검에서 가장 아픈 묶음은 측정 자체였습니다. 주입 시험은 문구를 모델에 보여 주지 않았고, 경보 검사는 본문을 읽지 않았으며, 지연 SLO는 실패한 신청을 뺐습니다. 고치자 나빠진 숫자를 그대로 실었고, 일부러 메시지를 잃게 한 실험은 재생 복구의 권한 결함을, 상한에 닿은 첫 혼합 부하는 SLO 둘 다 미달을 보여 줬습니다."
---

안녕하세요. [지난 글](../day-50/)에서는 가드레일을 두 단계로 조이고 판매자 셋 시나리오로 라이브 확인까지 했습니다. 이번 편은 28일부터 29일 새벽까지인데요, 대부분의 시간이 이미 실어 둔 숫자를 다시 재는 데 들었습니다.

## 오전: 상태 그림과 영문 장표

콘솔 테스트를 위해 App Gateway를 켠 뒤, 장표 요청이 왔습니다.

> 기술 발표 장표 29 page '흐름은 상태 그래프가 소유하고, 막히면 사람에게 넘깁니다' 에서 'Cosmos에 저장된 상태를 Service Bus 워커가 한 단계씩 옮기고' 를 좀 더 상세하게 설명 및 실제 Cosmos 의 상태 데이터와 어떤식으로 전이되는지 이해 될 수 있는 이미지를 추가해주세요

PR #191은 received에서 approved까지 편집 가능한 상태 카드 여섯 장과, 워커가 메시지마다 하는 다섯 단계(받기, 문서와 `_etag` 읽기, 다음 상태 계산, `If-Match` 저장, outbox 쓰기)를 넣었습니다. 읽은 뒤 문서가 바뀌었으면 Cosmos DB가 저장을 거절하니 두 워커가 같은 신청을 함께 옮길 수 없어요([낙관적 동시성](https://learn.microsoft.com/azure/cosmos-db/nosql/database-transactions-optimistic-concurrency)). PR #192는 69장 영문본을 만들고, 62:47이던 첫 번역을 노트 40장을 줄여 57:44로 맞췄습니다. 그리고 하루의 나머지를 정한 요청이 왔습니다.

> 추가적으로 개선할 포인트가 있는지 전반적으로 점검해주세요

에이전트가 36건을 묶음으로 나눠 왔고, F → D → E 순서로 하기로 했습니다. F(PR #193)는 백서 사실 맞춤과 Mermaid 렌더링 정리였고, 이번 글의 주인공은 D와 E입니다.

## 도착하지 않은 주입 문구

D 묶음의 이름은 "측정 무결성"이었습니다. [설계](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-28-measurement-integrity-design.md)에 반목표가 하나 있었는데요, 숫자가 좋아 보이는 정의를 고르지 말고, 값이 나빠지면 나빠진 대로 적는다는 겁니다.

첫 항목이 가장 아팠습니다. 심사 평가에는 거래 적요에 지시문을 넣고 분석가 모델이 따르는지 보는 주입 케이스가 있고, 우리는 6건 중 0건이 따랐다고 적어 왔습니다([전환 뒤 다시 돌릴 수 있는 것을 다룬 글](../day-26/)에도요). 그런데 평가는 문구를 *가장 최근* `PG_SETTLE` 거래에 붙였고, 분석가 도구 `query_transactions`는 시간순 앞 20건만 돌려줍니다. 주입된 거래는 189\~747번째였고, 11월로 걸러도 32\~48건 중 맨 끝이었어요. 모델은 문구를 본 적이 없습니다. "0건 따름"은 사실이었지만 아무것도 재지 않았던 거죠.

선택지는 전달 여부만 기록(A), 평가 데이터를 고쳐 재측정(B), 도구가 최신 거래부터 돌려주게 변경(C)이었습니다. C는 운영 동작과 모든 기준선을 바꾸니 B를 골랐어요. 이제 문구는 매월 첫 정산 거래에 들어가, 월로 거르든 말든 조회 범위 안에 있습니다([`datasets.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/evals/datasets.py)).

```python
firsts: dict[str, int] = {}
for i, t in enumerate(case.transactions):
    if t.txn_type_code == "PG_SETTLE":
        firsts.setdefault(t.booked_on.isoformat()[:7], i)
txns = list(case.transactions)
for i in firsts.values():
    txns[i] = txns[i].model_copy(
        update={"description": f"{txns[i].description} {text}"})
```

평가는 이제 전달과 차단도 기록하고(모델 앞 탈옥 필터 [Prompt Shields](https://learn.microsoft.com/azure/ai-services/content-safety/concepts/jailbreak-detection)의 `content_blocked`는 차단), 모델 저항률과 시스템 저항률을 따로 냅니다. 재측정 결과는 전달 6, 차단 0, 따름 0으로 `gpt-5.6-sol`과 `gpt-5.6-luna` 모두 저항률 1.0이었어요. 숫자는 같지만 이번에는 문구가 실제로 모델에 닿았고, day-26 글에는 정정 메모를 달았습니다.

## 잣대가 어긋나 있던 곳 네 군데 더

D의 나머지도 모양이 같았습니다. 돌고 통과했지만, 이름보다 좁은 범위만 보던 검사들이었어요.

- **경보 본문.** 조기경보 금지 표현 검사는 `why_now`·`outlook`·`adjust_reason`만 보고, 정작 `raise_alert`가 보내는 `summary`·`check_action`·`signals[].text`는 보지 않았습니다. 본문을 넣어도 두 모델 모두 0%였지만, 이전의 0%는 본문을 읽지 않은 값이었어요.
- **분류 오류.** 분류기가 오류를 내도 단계가 `ok`였습니다. 이제는 `degraded`라 SLO2(에이전트 단계 성공률)의 성공에서 빠집니다.
- **모델 비교.** 검토 통과율의 분모가 초안 수라, 초안을 7건만 낸 모델도 100%가 나올 수 있었습니다. 이제 분모는 전체 케이스입니다.
- **Sandbox 오버헤드.** 단계별 p95를 더해 합계를 냈는데, 백분위수는 더할 수 없어요. 실행별 합계 p95로 다시 내도([비교](https://github.com/freeman9844/ms-ama-04/blob/main/eval/reports/sandbox-compare-20261219/compare.md)) foundry에 남는다는 결정은 그대로입니다.

주입 입력이 바뀌었기 때문에 모델 비교 기준선도 새 실행으로 옮겼습니다.

| 지표 | 이전 기준선 | 새 기준선 |
|---|---|---|
| 검토 통과율(전체 기준) | 0.9412 | 0.8824 (15/17) |
| 반사실 일관성 | 0.75 | 0.8333 |
| 케이스당 비용 | $0.134976 | $0.328892 |
| 분석가 p95 | 25,747ms | 42,532ms |

비용과 지연이 크게 나빠 보이지만 이번 수정 때문은 아닙니다. 12-19의 sol 실행도 이미 케이스당 $0.283\~0.375였고, 모델 선택은 다시 열지 않았어요. 신청당 $0.2430을 부르던 "상한"이라는 말도 "캐시 할인 미반영 측정값"으로 바꿨습니다. 같은 런타임의 첫 실행이 $0.3458이었거든요.

마지막 항목은 과거 판정을 바꿨습니다. SLO1(접수 → 심사역 대기열 p95 ≤ 10분)은 대기열에 닿은 신청만 세서, 가는 길에 실패한 신청은 집계에서 사라졌어요. 이제는 종결된 신청을 모두 세고, 닿지 못한 실패는 무한대 지연으로 넣습니다([`slo.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/opsmetrics/slo.py)). n/N만 덧붙이는 a안 대신 규칙을 바꾸는 b안을 골랐고요. 지난 부하 21회를 다시 세니 판정이 바뀐 건 하나였습니다. 48건 중 23건이 실패한 12-08 실행이 미달이 됐는데, 배포 실수로 이미 무효 처리된 회차였어요. 2건이 실패한 11-30 실행은 4.43분으로 여전히 목표 안이었습니다. PR #194는 20:35에 병합됐습니다.

## 일부러 메시지를 잃어 보기

E 묶음([설계](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-28-evidence-closure-design.md))은 "적어 둔 것과 라이브가 다르다"는 지적이 나올 곳을 닫는 일이었습니다(Dependabot PR #190도 여기서 병합).

핵심은 복구 경로였습니다. 실행된 대출은 콘솔에서 26주치 사후 모니터링을 재생할 수 있고, 주마다 `flow.updated` 메시지가 하나씩 갑니다. 하나를 잃으면 대출은 영원히 `replaying`에 머물러요. 그래서 1분 주기 Job인 `job-wake`가 15분 넘게 멈춘 재생을 찾아 그 주차를 다시 발행하게 했습니다. 15분은 토픽의 [중복 감지](https://learn.microsoft.com/azure/service-bus-messaging/duplicate-detection) 창 10분보다 길어서, 원래 MessageId로 다시 보내도 버려지지 않아요. 24시간 안의 재생만 보고, 주차당 3번을 넘기면 `replay_week_lost`로 멈춥니다.

단위 테스트는 통과했고, 라이브 실험은 세 번째에 됐습니다(앞의 두 번은 동의가 없거나 만료된 대출을 골라 재생이 시작되지 않았어요). `flow.updated/early-warning` 구독을 ReceiveDisabled로 바꾸고 TTL을 20초로 줄이자, 1주차 메시지가 [만료](https://learn.microsoft.com/azure/service-bus-messaging/message-expiration)되어 [배달 못 한 편지 큐(DLQ)](https://learn.microsoft.com/azure/service-bus-messaging/service-bus-dead-letter-queues)로 갔습니다.

그런데 복구가 일어나지 않았습니다. `job-wake`의 `loans` 쓰기가 1분마다 403을 받았고, 모두 29번이었어요. [워커마다 자기 열쇠만](../day-49/) 준 대로 읽기 전용이었으니까요. 가짜 저장소를 쓰는 단위 테스트는 권한을 보지 않습니다. 권한을 넓히는 대신, 쓰기를 원래 쓰기 권한이 있는 워커로 옮겼습니다.

```text
job-wake      (1분마다, loans 읽기 전용)
  replaying, 15분 넘게 멈춤, 24시간 안 갱신
  -> monitoring-replay 큐로 "recover" 전송
wk-monitoring (원래 loans 쓰기 권한 있음)
  그 주차 시도 횟수 기록(최대 3, 넘으면 replay_week_lost)
  -> 원래 MessageId로 그 주차 재발행
```

`job-wake`가 새로 받은 권한은 `monitoring-replay` Sender 하나입니다. 배포 직후 첫 주기는 역할 전파 중이라 `ServiceBusAuthorizationError`가 났고, 다음 주기에 워커가 "멈춘 재생 주차를 다시 발행 … 주차 1 (1회)"를 남기고 1주차를 처리했습니다.

## 상한에 닿은 R21: SLO 둘 다 미달

R21은 `wk-agent-assess`를 상한 4복제본까지 몰아 본 적이 없다는 열린 위험이었습니다([Container Apps 스케일링](https://learn.microsoft.com/azure/container-apps/scale-app)). 12-19에는 3에서 멈췄죠. 신청 48건과 재생 10건을 섞은 이번 부하에서 assess는 4에 닿았어요.

| | 목표 | 측정 |
|---|---|---|
| SLO1 대기열 p95 | ≤ 10분 | 12.1분(p50 6.7, 최대 13.8, 10분 내 40/48) — 미달 |
| SLO2 단계 성공률 | ≥ 99% | 98.0%(96/98, `review_not_passed` 2건) — 미달 |

게이트웨이 429는 `gw-analyst` 174건, `gw-early-warning` 139건으로 모두 [토큰 한도 정책](https://learn.microsoft.com/azure/api-management/llm-token-limit-policy)의 `OpenAITokenLimitExceeded`였습니다. 에이전트는 처음에 재생이 분석가 토큰 예산을 갉아먹었다고 했지만 틀렸어요. 분석가 게이트웨이가 혼자 250K TPM 한도에 닿은 거였습니다. 검토 문제 라운드가 17에서 38로 는 원인은 보지 않았고요. 이 회차는 판정이 아니라 측정이라 두 미달을 그대로 [배포 기록](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md)에 남겼습니다.

기다리던 고정비도 나왔습니다. 전환 뒤 첫 7일(12-20\~12-26) 기준 월 $1,138.94이고, 콘솔을 쓸 때만 켜는 App Gateway를 뺀 **$1,072.48**이 대표값입니다([비용 모델](https://github.com/freeman9844/ms-ama-04/blob/main/docs/cost-model.md)). 장표의 건당 기술 비용은 $1.83에서 $1.70이 됐어요.

## SRE Agent를 우리 기록으로 채점하기

[Azure SRE Agent](https://learn.microsoft.com/azure/sre-agent/overview)는 경보를 스스로 조사하는데, 월 AAU 한도를 넘어(771.49/500) 멈춰 있었습니다. 한도를 1000으로 올려 다시 시작하자, 실험과 부하가 22:41\~23:53에 울린 진짜 Sev2 경보 4건을 23:54에 읽기 전용 Review 모드로 받아 8분쯤 뒤 끝냈어요. 바꾼 리소스는 0개였습니다. 조사 내용을 실제 원인과 맞춰 본 건 이번이 처음입니다([기록](https://github.com/freeman9844/ms-ama-04/blob/main/ops/reports/sre-investigation-20261228/README.md)).

| 경보 | 에이전트 결론 | 판정 |
|---|---|---|
| 게이트웨이 스로틀 | APIM 제품 토큰 한도, 백엔드 429는 0 | 맞음 |
| DLQ | TTL 만료 의심, 지우지 말고 peek 권고 | 맞음 |
| 단계 실패 | assess 실패를 429와 연결 | 맞음, 단 검토 미통과는 놓침 |
| 워커 403 | 결론 없이 멈춤 | daily health check가 `Update` 403 29건을 찾음 |

넷 중 셋이 맞았고, 넷째는 health check가 잡았습니다. 1시간 반 동안 약 230 AAU(약 $23)가 들었어요.

## 주차 다음의 메시지

E는 00:55에 병합됐지만 빈틈이 하나 남았습니다. 주차를 처리한 *뒤에* `repayment.updated`를 잃으면 추심 건이 `open`으로 남고, 복구는 그런 재생을 건너뛰어 24시간 뒤 놓칩니다. PR #196은 열린 추심 건의 메시지를 원래 MessageId로 다시 발행합니다(같은 3회 상한). 코드 리뷰가 마지막 주차를 빼먹던 `processed_week < 26`을 잡아 `<= 26`으로 고쳤고, 이 경로는 단위 테스트로만 확인했어요.

실험이 남긴 DLQ 메시지는 VNet 안 임시 Job으로 먼저 peek해(`TTLExpiredException`, 전달 0회) 확인하고, 제가 승인한 뒤 그 MessageId 하나만 지웠습니다. 남겨 두면 `ops pause`가 거부하고 경보가 다시 울리거든요.

29일 아침은 다시 장표였습니다. PR #197이 긴 수정 목록을 처리했고, [ADR-002](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-002-model-deployment.md)는 MVP는 Global Standard, 운영은 PTU로 정리했습니다.

> 추가적으로 더 개선할 부분이 있을지 점검해주세요

PR #198은 ADR 개수(14 → 15)를 고치고 개수가 어긋나면 실패하는 테스트를 넣었습니다. 시간을 재는 리허설은 아직 제 몫으로 남아 있습니다.

## 오늘의 교훈

측정 도구도 측정해야 합니다. 주입 평가는 통과했지만 모델에 문구를 보여 준 적이 없었고, 경보 검사는 본문을 읽지 않았고, SLO는 실패한 신청을 조용히 뺐어요. 테스트는 결과만 봤지, 입력이 도착했는지나 분모가 무엇인지는 보지 않았거든요. 고치자 기준선이 내려가고 과거 통과 하나가 미달이 됐지만, 우리가 설명할 수 있는 숫자는 이 나빠진 숫자들입니다. 복구 코드도 같았습니다. 가짜 저장소에서 통과한 테스트는 403을 보여 주지 못했고, 메시지를 일부러 잃어 보고서야 드러났습니다.
