# 데모 대비책 (fallback)

[2분 데모 대본](demo-script.md)이 라이브에서 막힐 때 쓰는 사전 준비 건, 장애 유형별 감지·대응, 전체 장애 시 절차입니다. 지금 콘솔(USD 전용·영어 기본, [ADR-012](../adr/ADR-012-usd-only-english-i18n.md)) 기준이며 화면 이름은 영어 원문(괄호 안은 `?lang=ko` 번역)입니다. 시작 전 점검 순서는 대본의 [사전 준비](demo-script.md#사전-준비), 시간 측정은 [rehearsal-checklist](rehearsal-checklist.md)에 있습니다.

> **상태 기준.** 아래 "기록상 상태"는 `docs/runbook/deploy-history.md`의 2026-11-25\~27 USD 실행 기록입니다. 원화 정리(2026-11-29) 뒤 USD 신청 50건·대출 26건이 남았고([limitations](../limitations.md)), 아래 건은 그 USD 기록에 있던 ID입니다. 발표 전날 콘솔에서 각 건을 열어 지금 상태를 다시 확인합니다. 결정이 끝난 건은 한 번 더 결정할 수 없습니다. O3·R1·R2·R3·L1·A1·P는 2026-12-03에 다시 만든 ID입니다. `Awaiting officer`로 결정 없이 7일(`close_hours` 168시간, `src/orchestrator/journey/graph.py`의 `_await_officer`)이 지나면 `Closed undecided`(미결 종료)가 되어 결정할 수 없으므로, 결정에 쓰는 건(O3·R1·R2·R3)은 발표일 7일 안에 만들어야 합니다.

## 사전 준비 건 (USD)

정책은 `usd-v2`(`src/policy/rulesets/usd-v2.yaml`), 양방향 장면은 `tests/mockapis/test_usd_scenes.py`와 덱 27장 기준입니다. "은행만"은 `Policy decision` 탭의 `Bank and tax records only` 판정, "반영 후"는 `With settlement and marketplace data` 판정입니다.

| 표시 | 신청 ID | 셀러 | 은행만 → 반영 후 | 기록상 상태 | 대본에서 쓰는 곳 | 소모 여부 |
|---|---|---|---|---|---|---|
| O1 | `app-20261125-5ea829` | `seller-snackbox-22` Mapo Snack Box | Refer to officer(R103) → Eligible(S003) | Approved $5,000 | S2 기회 장면 | 보기만, 반복 사용 |
| O2 | `app-20261125-a64c65` | `seller-campgear-23` Gapyeong Camp Gear | Refer to officer(R102) → Eligible(S004) | Approved $5,000 | O1 대체 | 보기만 |
| O3 | `app-20261203-27598c` | `seller-teahouse-24` Boseong Tea House | Ineligible(R004) → Refer to officer(S005, 한도 $5,000) | Awaiting officer | S2 결정 대체 | **결정 1회** |
| O5 | `app-20261125-cd78d3` | `seller-phonecase-25` Sinchon Phone Case | Ineligible(R001·R104) → 변화 없음 | Awaiting officer | 쓰지 않음(승인은 override 필요) | — |
| O6 | `app-20261125-18b2a8` | `seller-popup-29` | 한도 $6,100 → $7,900 | Approved $7,900 | 부록 한도 상향 | 보기만 |
| R1 | `app-20261203-fb87d3` | `seller-toyland-26` Bucheon Toy Land | Eligible → Refer to officer(R111) | Awaiting officer | S2 위험 장면 대체 | 보기만(결정하면 소모) |
| R2 | `app-20261203-b91f8b` | `seller-vitamin-27` Ilsan Vitamin House | Eligible → Refer to officer(R108·R112) | Awaiting officer | S2 위험 장면 | 보기만(결정하면 소모) |
| R3 | `app-20261203-ec79d8` | `seller-golfgear-28` Yongin Golf Gear | Eligible → Refer to officer(R113) | Awaiting officer | O3 소모 뒤 결정 대체(`Decline` + `Reason`) | **결정 1회** |
| L1 | `app-20261203-6f5566` | `seller-dailylook-01` Seongsu Daily Look | — | 추심 제안 `Awaiting officer approval` | S3 | **결정 1회** |
| A1 | `app-20261203-3af8e2` | `seller-petcare-16` Bundang Pet Care Shop | — | 추심 제안 `Sent by agent (auto, pre-approved script)`, 재생 완료 | S3b | 보기만(결정 폼 없음) |
| 참고 대출 | `app-20261126-373b6b` | `seller-dailylook-01` | — | 13주차 미납 기록(13주 재생 시절) | S3 대체(보기만) | 보기만 |
| 참고 대출 | `app-20261124-803ef5` | `seller-dailylook-01` | — | 3회차 미납, 추심 제안 승인됨 | S3 대체(보기만) | 보기만 |
| 참고 대출 | `app-20261127-d4751d` | Seongsu Leather Studio | — | Service Bus 재생 `rp-3881211bf0`, 13주 약 62초 | 재생 속도 근거 | 보기만 |
| P | `app-20261203-1ff177` | `seller-bakery-20` Daejeon Bakery | — | `Deletion proof` `Complete`(`/consents/4180fe4c2cb54a95817681ec38072a2d/proof`) | S4 | 보기만 |

### 새로 만드는 방법

모든 신청은 로그인 뒤 고객 콘솔 `/apply?applicant_id=<셀러 ID>`에서 체크박스 3개를 켜고 `5000`·`6`으로 `Apply`합니다. 신규 접수가 열려 있어야 합니다([대본의 T-1일 2번](demo-script.md#t-1일-전날)). `/borrower` 업체 목록에는 장면 셀러 16곳만 보이지만, 목록에 없는 셀러(`seller-bakery-20` 등)도 직접 주소로 신청할 수 있습니다(`src/console/app.py`의 `SCENE_APPLICANTS`).

- **L1(사전 대출):** `seller-dailylook-01`로 신청 → `/applications/<ID>`가 `Awaiting officer`가 되면 `Officer decision` 탭에서 `Approve`(정책 한도 이하 금액, `Refer to officer`면 `Reason` 필수) → 상태가 `Approved`가 되고 `Post-loan monitoring` 버튼이 생기면 `/loans/<ID>`에서 `Replay 26 post-loan weeks`(사후 26주 재생). 9주차쯤 단계 2 고객 안내(셀프 상환 플랜)로 재생이 `Awaiting customer response`에서 멈추면, 고객 콘솔 `/borrower/seller-dailylook-01/plans`에서 `Keep current schedule`을 골라 보내고 `/loans/<ID>`의 `Continue replay`를 누릅니다. 이어서 재생이 멈추거나 끝난 뒤(2026-12-03 실측: 13주차에 멈춤) `Collections proposal` 카드가 `Awaiting officer approval`이면 준비 끝입니다. 결정하지 말고 ID만 적습니다. 미납이 생기지 않았거나 제안이 없으면 `Repayment ledger`의 `Collections case` 열을 보고 한 번 더 만듭니다(26주 재생에서 이 셀러는 3회차부터 남은 회차가 미납입니다). 미납 원인이 상환 곤란(매출 부진 등)이라 추심은 자동 발송되지 않고 카드에 `Why officer approval: Hardship signal: …` 줄과 함께 승인 대기로 옵니다. 모든 회차를 낸 대출은 재생이 끝날 때 상환 완료(`Loan repaid`)가 되어 다시 재생할 수 없으므로(409 "This loan is repaid. A new replay cannot start."), L1은 미납이 생기는 이 셀러로만 만듭니다.
- **A1(자동 발송 대출):** `seller-petcare-16`으로 신청 → L1과 같은 방법으로 승인 → `/loans/<ID>`에서 `Replay 26 post-loan weeks`를 **08:00\~21:00(KST)에** 누릅니다. 시나리오 `missed_debit`(`src/mockapis/postloan.py`)은 자동이체 동의 만료로 1회차 출금이 빠지고 5영업일 뒤 재출금되며 잔고는 건전해 경보가 없습니다. 5주차쯤 첫 연체로 추심 건이 열리고 에이전트가 직접 보내므로 재생은 멈추지 않고 26주를 끝까지 돕니다(모든 회차가 결국 납부돼 `Loan repaid`, 다시 재생할 수 없음). `Collections proposal` 카드에 `Sent by agent (auto, pre-approved script)`와 `Delivery result: Sent`가 보이면 준비 끝입니다. 카드가 `Awaiting officer approval`이고 `Why officer approval`에 `Fallback draft (agent unavailable)`(모델 한도·지연) 또는 `Blocked by the send-time check`(연락 시간 밖 등)가 보이면 결정하지 말고 시간·부하를 피해 새로 만듭니다.
- **P(사전 삭제 증명):** `seller-bakery-20`으로 신청 → 상세 `Consent & data` 탭의 `Active` 동의에서 `Expire now (demo)` → `Deletion proof` 링크가 생기고 증명이 `Complete`가 되면 `/consents/<ID>/proof` 주소를 적습니다. 만료에서 증명 완료까지 약 13초 걸렸습니다(2026-12-03 실측).
- **O3·R 계열을 다시 만들 때:** 같은 셀러(`seller-teahouse-24`, `seller-vitamin-27`, `seller-toyland-26`, `seller-golfgear-28`)로 새로 신청하면 같은 합성 데이터에 같은 `usd-v2` 규칙이 적용되므로 같은 판정이 **기대**됩니다. 실제로 같은지 새 건의 `Policy decision` 탭에서 확인하고 ID를 표에 적습니다.

## 장애 유형별 감지와 대응

말을 멈추지 않고 전환 대사로 이어 갑니다. 장면별 전환 기준 시간은 대본의 "전환 지점"과 같습니다.

| 장애 | 감지(화면) | 확인 명령(발표 PC 밖에서) | 대응 | 전환 대사 |
|---|---|---|---|---|
| WAF 403 | 모든 페이지가 App Gateway 403 | `python -m ops waf ip-filter status`로 IP 규칙 상태(`Enabled`/`Disabled`)와 허용 IP 확인, Log Analytics `AGWFirewallLogs`에서 차단된 `RemoteAddr` | IP 규칙이 `Enabled`면 발표 PC 공인 IP를 임시 추가(`az network application-gateway waf-policy custom-rule match-condition add -g rg-amalend --policy-name waf-amalend -n allowOperatorOnly --match-variables RemoteAddr --operator IPMatch --values <IP>/32 --negate true`, 1분 안 반영). 안 되면 허용된 IP의 핫스폿으로 바꾸거나 녹화본. `python -m ops waf ip-filter off`는 데모 비밀번호만 남기는 테스트 기간 예외([ADR-011](../adr/ADR-011-appgw-waf-entry.md), [배포](../runbook/deploy.md#콘솔-테스트-기간에-ip-규칙-끄기))이고 2026-11 말부터 운영 기록은 이 모드를 유지했다고 적습니다. 규칙이 이미 `Disabled`인데 403이면 IP 규칙이 아니라 관리 규칙(OWASP) 차단이니 `AGWFirewallLogs`의 규칙 ID를 보고 녹화본으로 | "접속 경로는 WAF 뒤에 있습니다. 지금 이 네트워크에서 WAF가 요청을 막아, 같은 화면을 녹화본으로 보겠습니다." |
| App Gateway 멈춤 | 연결 시간 초과(응답 없음) | `az network application-gateway show -g rg-amalend -n agw-amalend --query operationalState -o tsv`가 `Stopped`. 2026-12-20부터 데모 사이에는 일부러 멈춰 두고 테넌트 비용 자동화도 밤마다 멈추므로, T-30분에 켜 두지 않았으면 이 상태입니다 | `python -m ops smoke`(멈춘 게이트웨이를 시작하고 콘솔 관문까지 확인) 또는 `az network application-gateway start -g rg-amalend -n agw-amalend`(6\~10분). 발표 중이면 기다리지 않고 녹화본·정적 증거로 전환 | 위와 같음 |
| 신규 접수 닫힘 | `/apply`에 "New USD applications are not open yet.", `Apply` 비활성, POST 503 | `az containerapp show -g rg-amalend -n ca-console --query "properties.template.containers[0].env[?name=='USD_ORIGINATION_ENABLED']"` | 여는 데 프로비저닝이 필요해 발표 중에는 열지 않습니다. S1은 화면 설명만 하고 S2 결정은 O3, S4는 P로 | "신규 접수는 운영 플래그로 닫아 두는 것이 기본입니다. 접수된 뒤 흐름을 같은 단계까지 끝낸 건으로 보겠습니다." |
| 모델 429·지연 | 라이브 건이 `Agent assessment` 단계에 오래 머묾, `Flags`에 `Agent fallback path used`·`No agent assessment`, `AI gateway` 줄에 `Content blocked · <단계>` | 게이트웨이 로그(`ApiManagementGatewayLogs`), `python -m ops gateway probe --mode throttle` | 기다리지 않고 O1·O3로. 폴백은 설계된 동작이라 설명 소재로 씁니다. 계속되면 발표 뒤 `AI_GATEWAY_ROUTING` 우회([대본 부록](demo-script.md#부록-질문이-나올-때-쓰는-보조-장면-2분-밖)) | "모델 호출이 한도에 걸리면 정해진 폴백으로 넘어가고, 그 사실이 화면 플래그로 남습니다. 같은 단계까지 끝난 건을 보겠습니다." |
| 오케스트레이션 멈춤 | `/apply/<ID>`가 2분 넘게 대기("Auto-refresh has stopped…"), `/applications/<ID>`가 대기 화면(404), `Send decision` 뒤 10초 넘게 `Waiting for the decision to apply`, 재생이 `Replay in progress`에서 안 늘어남 | `python -m ops smoke`, Service Bus를 지워 둔 상태면 `python -m ops resume`(약 8분, 2026-12-19 실측 444초. pause 중에는 콘솔 쓰기가 503(Paused)이고 동의 철회·만료만 처리), `python -m ops fault status`(둘 다 `off`여야 함). 워커는 `wk-journey` 등 5개와 1분 주기 `job-wake`(Container Apps) | 사전 건으로 전환. 결정 표시는 5분 뒤 풀리므로(`DECISION_MARK_SECONDS`) 같은 건에 다시 누르지 않습니다 | "결정과 재생은 큐를 거쳐 비동기로 반영됩니다. 미리 끝까지 돌려 둔 건에서 결과를 보겠습니다." |
| 로그인 실패 | `/login`에서 422 "Incorrect user ID or password.", 403 "The sign-in form expired. Try again.", 429 "Too many sign-in attempts. Try again in a few minutes." | `azd env get-value CONSOLE_DEMO_PASSWORD`(화면 밖에서), `User ID`가 `demo.officer`인지 | 422면 다시 붙여 넣기. 403이면 로그인 화면이 오래됐거나(1시간) 다른 탭에서 다시 열린 것이라 `/login`을 새로 열어 다시 넣습니다(로그인 CSRF 토큰, 2026-12-20 PR #146). 429는 10분 안에 10번 틀린 것이라 몇 분 기다려야 하니 녹화본. azd 값과 컨테이너 비밀 `console-demo-password`가 다르면 맞추는 데 프로비저닝이 필요하므로([배포](../runbook/deploy.md)) 발표 중에는 녹화본 | 위 WAF 대사와 같음 |
| 이미 결정된 건 | 409 "application is not awaiting an officer decision" 또는 결정 폼이 없음 | — | 다음 1회용 건으로: O3 → R3(`Decline` + `Reason`) | "이 건은 이미 결정이 기록돼 있습니다. 결정은 한 번만 받습니다." |
| 추심 발송 보류 | `Delivery result`가 `Deferred`(`Outside contact hours`) | — | 오류 아님. 그대로 진행 | "연락 가능 시간(08\~21시) 밖이라 승인한 문구도 보내지 않고 보류로 남깁니다. 결정은 기록됐습니다." |
| 추심 제안이 기본 규칙 | 제안 이유가 "(기본 규칙)" 계열, 추심 에이전트 폴백 | — | 같은 방법으로 승인. 폴백 제안은 자동 발송하지 않고 늘 사람 승인으로 온다는 점을 말함(`Why officer approval`에 `Fallback draft`) | "추심 에이전트가 응답하지 않아 기본 규칙 제안이 올라왔습니다. 이것도 심사역이 승인해야 나갑니다." |
| 삭제 증명 늦음 | `Expire now (demo)` 뒤 `Deletion proof` 링크가 없거나 `Incomplete` | — | 탭 8(사전 증명 P) | "삭제는 항목마다 검증하고, 검증이 안 되면 재시도합니다. 이미 완료된 증명을 보겠습니다." |

공통 규칙:

- 사전 대출 L1·A1과 참고 대출에서는 `Expire now (demo)`를 누르지 않습니다(사후 재생 불가).
- 화면에 `Loan repaid`가 보이는 대출은 재생 버튼이 꺼져 있고 새 재생을 시작할 수 없습니다(동의 목적 종료, 30일 유예 뒤 원천 삭제). S3 대체로 쓰지 않습니다.
- 메모한 라이브 신청과 표의 "결정 1회" 건 말고는 `Awaiting officer` 건을 결정하지 않습니다.
- 고객 콘솔 `Consent management`의 철회는 쓰지 않습니다(신청이 `Closed (revoked)`로 끝남).
- 사전 건으로 넘어가도 라이브 건은 뒤에서 계속 진행되므로, 시간이 남으면 마지막에 `Applications` 목록에서 상태를 보여 줍니다.

## 전체 장애 시

콘솔 접속 불가(WAF·App Gateway·로그인), 큐·워커 전체 장애로 사전 건도 열 수 없을 때입니다.

- **판단 기준:** T-30분 점검이 통과하지 않거나 S1에서 콘솔이 열리지 않으면 바로 전환합니다. 도중에 장애가 나면 현재 장면을 끝내지 않고 넘어갑니다.
- **전환 대사:** "지금 환경에 일시적인 문제가 있어, 같은 순서로 미리 녹화한 화면으로 보겠습니다. 화면은 오늘 데모와 같은 콘솔입니다."
- **1순위 녹화본:** USD 화면 리허설 때 발표자가 대본대로 녹화한 파일. 저장소에 넣지 않고 발표 PC에 둡니다(합성 데이터 화면만). 재생에 맞춰 대본의 "말"을 읽습니다.
- **저장소 영상(사후 감시 장면):** `docs/demo/postloan-two-case-demo-en.mp4`(2026-12-14 라이브 재녹화, 2분 51초, 영문 나레이션·자막 `docs/demo/postloan-two-case-demo-en.en.srt`, 합성 데이터). 정상 대출 Gapyeong Camp Gear의 26주 자율 완주와 상환 곤란 신호 건 Seongsu Daily Look의 심사역 승인·발송을 보여 주므로 1순위 녹화본이 없을 때 17·30장 장면을 대신합니다.
- **2순위 렌더 슬라이드:** 덱 렌더 `docs/deck/capstone_render/contact_sheet.png`와 같은 폴더의 `slide_NN.png`(없으면 덱 PPTX `docs/deck/capstone.pptx`를 직접 넘김). 장면별로 11장(콘솔 구성), 12\~16장(경계 사례 Boseong Tea House의 탭별 화면 — 현금흐름·마켓·정책 판정·에이전트 의견·근거·동의·결정), 27장(양방향 8장면), 17·30장(사후 감시), 23장(동의·삭제·증거)을 차례로 보여 줍니다.
- **3순위 정적 증거:** 평가 리포트 `eval/reports/job-eval-xv9ktac/report.md`(거래 분류), `eval/reports/job-eval-vt80bia/report.md`, `eval/reports/job-eval-5qk0rop/report.md`와 운영 부하 리포트 `ops/reports/load-20261219022222/report.md`(최신 회차, Service Bus·ACA 런타임 p95 2.7분·단계 성공률 100%(96/96)·AI $0.2430/건, 덱의 처리 시간·성공률 출처)·`ops/reports/load-20261209004615/report.md`(이력, Durable 런타임 마지막 회차 p95 2.9분·98.97%)·`ops/reports/load-20261130104720/report.md`(이력), 건당 기술 비용 월 1,000건 $1.83(AI $0.2430 + 부대비용 $0.3823 + 월 고정비 $1,206.97 ÷ 1,000, [비용 모델](../cost-model.md)), 조기경보 리드 `eval/reports/usd-lead-20261202113554/report.md`. 숫자를 말로 짚습니다(덱 10·33장).
- 장애 원인 확인은 데모 뒤에 [troubleshooting](../runbook/troubleshooting.md)으로 합니다.

## 이력

원화 시절 대비책(사전 건 A/B/B′/C/D, 셀러 `seller-dailylook-01`, 한국어 화면)은 2026-11-29 원화 정리로 대상 데이터가 지워져 이 문서에서 뺐습니다. 당시 기록은 [rehearsal](rehearsal.md)과 `docs/runbook/deploy-history.md`에 남아 있습니다.

- 2026-12-21: App Gateway를 데모 사이 일부러 멈춰 두는 운영(`ops smoke`로 켬), WAF 데모 비밀번호 모드, 로그인 403(폼 만료)·429(시도 제한), Service Bus·ACA 워커 런타임을 장애 표에 반영했습니다. 정적 증거의 덱 출처를 최신 부하 회차(p95 2.7분, 96/96)와 건당 $1.83(새 정의)으로 바꾸고 Durable 회차는 이력으로 남겼습니다.
