# 데모 리허설 체크리스트 (rehearsal-checklist)

[2분 데모 대본](demo-script.md)을 USD·영어 화면으로 시간을 재며 리허설할 때 쓰는 체크리스트와 기록표입니다. 장애 때의 전환은 [fallback](fallback.md)을 따릅니다. 지금까지의 리허설은 원화 시절 1회(2026-11-03, 탐색 위주 약 6분 20초, 2분 측정 못 함, [rehearsal](rehearsal.md))뿐이므로 아래 기록표는 비어 있습니다.

## 목표 시간

덱 11장 계획값입니다. 장면 시간은 장면 첫 클릭부터 다음 장면 첫 클릭까지로 잽니다.

| 장면 | 목표 | 허용 상한 |
|---|---|---|
| S1 고객 신청 | 0:15 | 0:20 |
| S2 양방향 대조와 심사역 결정 | 0:40 | 0:45 |
| S3 사후 감시와 추심 제안 승인 | 0:30 | 0:35 |
| S3b 에이전트 자동 발송 | 0:15 | 0:18 |
| S4 동의 만료와 삭제 증명 | 0:20 | 0:25 |
| 합계 | 2:00 | 2:15 |

## 리허설 전 (각 회차)

- [ ] App Gateway `agw-amalend`가 `Running`. 테넌트 비용 자동화가 매일 00:50 KST 전후로 게이트웨이를 멈추고(2026-11-30·12-01 활동 로그), 2026-12-20부터는 데모 사이 대기 비용을 줄이려고 일부러 멈춰 둡니다(`docs/runbook/deploy-history.md`). 발표·리허설 30분 전에 `python -m ops smoke`를 돌리면 멈춘 게이트웨이를 다시 시작합니다(약 6분).
- [ ] 신규 USD 접수 열림: `ca-console` 실행 리비전의 `USD_ORIGINATION_ENABLED`가 `true`, `/apply`의 `Apply` 버튼 활성([대본 T-1일 2번](demo-script.md#t-1일-전날)).
- [ ] WAF 진입 확인: `python -m ops waf ip-filter status`가 IP 규칙 `Disabled`(데모 비밀번호 모드)이거나, `Enabled`면 리허설 PC 공인 IP가 `allowOperatorOnly`에 있음([대본 T-1일 3번](demo-script.md#t-1일-전날)).
- [ ] `demo.officer`로 로그인됨(비밀번호는 화면에 띄우지 않음, 자체 서명 인증서 경고는 넘김). "The sign-in form expired."(403)면 `/login`을 새로 열어 다시 넣습니다.
- [ ] Service Bus가 있음(pause 상태면 `python -m ops resume`, 2026-12-19 실측 444초. pause 중에는 신청·결정·재생이 503(Paused)), `python -m ops smoke` 통과, `python -m ops fault status`가 `source: off`·`policy: off`.
- [ ] 발표 언어 결정(영어 기본, 한국어면 `?lang=ko`), 본 발표와 같은 언어로 진행.
- [ ] 브라우저 탭 1\~8을 대본 순서로 열어 둠.
- [ ] 사전 건 확인: O3·R2 `Awaiting officer`, L1 추심 제안 `Awaiting officer approval`, A1 추심 제안 `Sent by agent (auto, pre-approved script)`, P `Complete`([fallback 표](fallback.md#사전-준비-건-usd)).
- [ ] 화면 녹화 시작(녹화본 겸용).
- [ ] 스톱워치와 이 표를 준비.

## 리허설 중 규칙

- 결정은 **이 회차에 만든 라이브 건에만** 합니다. S2에서 라이브 건이 늦으면 O3를 열고 `Send decision` 직전까지만 진행한 뒤 "여기서 보낸다"고 말하고 멈춥니다(O3는 본 발표용). S3의 L1도 `Send decision` 직전까지만 진행합니다.
- S4의 `Expire now (demo)`는 이 회차의 라이브 건에만 누릅니다.
- 전환이 일어나면 시각과 이유를 적습니다. 전환도 연습 대상입니다.

## 리허설 후

- [ ] 장면별 시간과 문제를 아래 기록표에 적음.
- [ ] 라이브 건 ID, 제출부터 `Awaiting officer`까지 걸린 시간, `Expire now (demo)`부터 `Deletion proof` `Complete`까지 걸린 시간을 적음.
- [ ] 소모한 사전 건이 있으면 [fallback](fallback.md#새로-만드는-방법)대로 다시 만들고 표의 ID를 갱신.
- [ ] 녹화본이 전체 동선을 담았는지 재생해 확인.
- [ ] 대사를 줄이거나 장면 순서를 바꿨으면 [대본](demo-script.md)에 반영.
- [ ] 같은 날 데모·녹화가 더 없으면 App Gateway를 다시 멈춤: `az network application-gateway stop -g rg-amalend -n agw-amalend`([대본 데모 뒤](demo-script.md#데모-뒤)).

## 기록표

| 날짜 | 회차 | 총 시간 | S1 | S2 | S3 | S3b | S4 | 라이브 건 ID | 제출→`Awaiting officer` | 만료→증명 `Complete` | 전환한 장면 | 문제·조치 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| | 1 | | | | | | | | | | | |
| | 2 | | | | | | | | | | | |
| | 3 | | | | | | | | | | | |

## 진행 여부(Go/No-Go) 기준

T-30분 점검과 마지막 리허설 결과로 판단합니다.

**라이브 진행(Go)** — 모두 만족할 때:

- [ ] 최근 리허설 1회 이상이 총 2:15 이내였고, 각 장면이 허용 상한 이내.
- [ ] 발표 PC·네트워크에서 로그인과 탭 1\~8 열기가 성공(403·시간 초과 없음).
- [ ] `Apply`가 활성(신규 접수 열림).
- [ ] 1회용 사전 건(O3, L1)이 아직 결정 전이고 P가 `Complete`.
- [ ] `python -m ops smoke` 통과, 장애 주입 모두 `off`.
- [ ] 녹화본이 발표 PC에서 바로 재생됨.

**부분 라이브(사전 건 위주)** — 콘솔은 열리지만 다음 중 하나일 때: 신규 접수가 닫혀 있음, 리허설에서 라이브 건이 S2 시작까지 `Awaiting officer`가 된 적이 없음, 모델 429·지연이 반복됨. S1은 화면 설명으로 바꾸고 S2\~S4는 사전 건(O1·R2·O3·L1·A1·P)으로 진행합니다.

**녹화본 전환(No-Go)** — 다음 중 하나일 때: 발표 PC에서 콘솔 접속 불가(WAF 403이 1분 안에 안 풀림, App Gateway가 멈춰 있고 다시 켤 시간(6\~10분)이 없음, 로그인 실패), 사전 건 O3와 L1을 모두 쓸 수 없음, 리허설이 한 번도 2:15 안에 끝나지 않음. [fallback의 전체 장애 시](fallback.md#전체-장애-시) 절차로 녹화본을 재생하며 대본의 "말"을 읽습니다.

## 이력

- 2026-12-21: App Gateway를 데모 사이 일부러 멈춰 두는 운영(2026-12-20부터)과 리허설 뒤 정지, WAF 모드 확인(`ip-filter status`, 데모 비밀번호 모드면 IP 작업 없음), 로그인 폼 만료(403), Service Bus pause 확인을 더했습니다. 탭 수를 대본(8개)에 맞췄습니다.
