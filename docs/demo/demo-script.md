# 2분 데모 대본 (demo-script)

발표 덱 11장(`docs/deck/capstone.script.md`의 "11. 심사역 콘솔 ① · Summary · 2분 데모 (B3)")에서 라이브 데모로 넘어갈 때 발표자가 읽고 클릭하는 순서입니다. 지금 콘솔(USD 전용·영어 기본, [ADR-012](../adr/ADR-012-usd-only-english-i18n.md)) 기준입니다. 화면·버튼 이름은 콘솔 템플릿(`src/console/templates/`)의 **영어 원문**을 그대로 적고, 괄호 안에 한국어 화면(`?lang=ko`)의 번역(`src/console/locales/ko/`)을 붙였습니다. 장애·지연 때의 전환은 [fallback](fallback.md), 시간 측정은 [rehearsal-checklist](rehearsal-checklist.md), 지난 리허설(원화 시절)은 [rehearsal](rehearsal.md)에 있습니다. 2분 제한 없이 시나리오별로 따로 녹화할 때는 [개별 영상 녹화 가이드](recording/README.md)를 씁니다.

> **합성 데이터 · 계획값.** 신청인·거래·대출은 모두 합성 데이터입니다. 아래 장면 시간은 덱 11장의 계획값이며 USD 화면으로는 아직 한 번도 재지 않았습니다. 사전 준비 건의 상태는 `docs/runbook/deploy-history.md`의 2026-11-25\~27 기록 기준이고, 발표 전날 콘솔에서 다시 확인합니다([사전 준비](#t-1일-전날)).

## 한눈에 보기

| 시간(계획) | 장면 | 화면 | 대상 | 보여 주는 것(평가 기준) |
|---|---|---|---|---|
| 0:00\~0:15 (15초) | S1 고객 신청 | 고객 콘솔 `/apply?applicant_id=seller-snackbox-22` → `/apply/<ID>` | 라이브 1건 | 서류 없이 동의만으로 접수, 동의 범위 4종(A3·A4·B3) |
| 0:15\~0:55 (40초) | S2 양방향 대조와 심사역 결정 | `/applications/<ID>`의 `Policy decision`·`Evidence transactions`·`Officer decision` 탭 | 사전 건 O1·R2 + 라이브 건(지연 시 사전 건 O3) | 마켓 데이터가 판정을 올리고(기회) 내림(위험), 결정은 사람·코드(A2·A3·A7·B7) |
| 0:55\~1:25 (30초) | S3 사후 감시와 추심 제안 승인 | `/loans/<대출 ID>`의 `Agent watch journal`·`Collections proposal` | 사전 대출 L1 | 상환 곤란 신호가 있으면 심사역 승인(`Why officer approval` 줄)·연락 규칙 재검사(A3·A4·A7) |
| 1:25\~1:40 (15초) | S3b 에이전트 자동 발송 | `/loans/<대출 ID>`의 `Collections proposal` | 사전 대출 A1 | 위험 신호 없는 첫 연체는 추심 에이전트가 스스로 보냄(`Sent by agent (auto, pre-approved script)`, A7) |
| 1:40\~2:00 (20초) | S4 동의 만료와 삭제 증명 | `Consent & data` 탭 `Expire now (demo)` → `/consents/<ID>/proof` | 라이브 건 + 사전 증명 P | 동의가 끝나면 원천 데이터를 지우고 항목별 검증 증명을 남김(A3·A4) |
| 합계 2:00 | | | | |

장면 사이 전환 기준은 각 장면의 **전환 지점**에 적었습니다. 전환 대사와 대체 화면은 [fallback](fallback.md#장애-유형별-감지와-대응)과 같습니다.

## 준비물과 원칙

- **라이브 실행은 1건**(S1)입니다. 나머지는 사전 준비 건을 브라우저 탭으로 열어 둡니다. 건 목록·ID·재생성 방법은 [fallback](fallback.md#사전-준비-건-usd)에 있습니다.
- **화면 언어**: 영어가 기본입니다. 한국어로 보이려면 사이드바 아래 `English · 한국어`에서 `한국어`를 누르거나 주소에 `?lang=ko`를 붙입니다. 선택은 쿠키 `ama_locale_v2`에 1년 남고(`src/console/i18n.py`), 금액은 언어와 상관없이 항상 USD입니다. 데이터 문장(에이전트 의견 등)은 기계 번역이며 점선 밑줄로 표시되고 마우스를 올리면 원문이 보입니다. 발표 언어를 T-30분에 정하고 리허설과 같은 언어로 진행합니다.
- **결정은 한 번만** 할 수 있습니다. `Awaiting officer`(심사역 대기) 사전 건(O3·R1·R2·R3 등)과 사전 대출 L1의 추심 제안은 한 번 결정하면 다시 쓸 수 없습니다. 리허설에서는 리허설 때 만든 라이브 건에만 결정하고, 사전 건은 열어 보기만 합니다(2026-11-03 리허설에서 다른 건을 승인한 일이 있었습니다).
- **사전 대출 L1의 동의는 만료시키지 않습니다.** 동의가 끝나면 원천 데이터가 지워져 그 대출의 사후 재생을 시작·재개할 수 없습니다. `Expire now (demo)`는 라이브 건(또는 사전 증명 P를 만든 건)에만 씁니다.
- **고객 콘솔의 동의 철회(`Consent management` 메뉴)는 쓰지 않습니다.** 철회하면 신청이 `Closed (revoked)`로 끝납니다. S4는 심사역 콘솔의 `Expire now (demo)`입니다.
- 비밀번호는 화면·녹화에 노출하지 않습니다.

## 사전 준비

### T-1일 (전날)

1. **App Gateway 시작.** `agw-amalend`는 평소 `Stopped`입니다. 테넌트 비용 자동화가 밤마다 멈추고(`src/ops/console_access.py`의 `ensure_gateway_running` 주석), 2026-12-20부터는 데모 사이 대기 비용을 줄이려고 일부러 멈춰 둡니다(PR #150, 2026-12-21 01:20 다시 정지, `docs/runbook/deploy-history.md`). 그래서 콘솔 주소는 시작하기 전에는 열리지 않습니다. `python -m ops smoke`가 멈춘 게이트웨이를 시작하고(약 6분) App Gateway를 거친 콘솔 관문까지 확인합니다. 수동으로는 읽기 확인 `az network application-gateway show -g rg-amalend -n agw-amalend --query operationalState -o tsv`가 `Running`이 아니면 `az network application-gateway start -g rg-amalend -n agw-amalend`(6\~10분)로 켭니다. 밤을 넘기면 다시 멈출 수 있으니 T-30분에 다시 확인합니다.
2. **신규 USD 접수 열기.** 접수는 기본으로 닫혀 있습니다: `infra/main.bicepparam:27`이 azd 환경 변수 `USD_ORIGINATION_ENABLED`가 정확히 `true`일 때만 켜고, `infra/resources.bicep:663`이 이를 `ca-console` 컨테이너 환경 변수로 넣고, 콘솔은 시작할 때 `src/console/adapters.py:368`에서 한 번 읽습니다. 닫혀 있으면 `/apply`에 "New USD applications are not open yet."이 보이고 `Apply` 버튼이 비활성이며, POST는 503입니다(`src/console/app.py`). 이미 접수된 건의 결정·사후 감시·동의 만료·삭제는 열림 여부와 상관없이 동작합니다.
   1. 현재 값 확인(읽기 전용):
      ```powershell
      azd env get-value USD_ORIGINATION_ENABLED
      az containerapp show -g rg-amalend -n ca-console --query "{rev:properties.latestRevisionName, env:properties.template.containers[0].env[?name=='USD_ORIGINATION_ENABLED']}" -o json
      ```
      둘 다 `true`면 열려 있으므로 2번을 건너뜁니다. 이 문서 개정 때(2026-11-30) 읽은 값은 azd 환경·실행 중 리비전(`ca-console--0000079`) 모두 `true`였습니다. 그 뒤 누가 프로비저닝했을 수 있으니 전날 다시 확인합니다.
   2. 닫혀 있으면 열기: 변수만 바꾸면 실행 중인 리비전은 그대로이므로 프로비저닝으로 새 리비전을 만들어야 합니다.
      ```powershell
      azd env set USD_ORIGINATION_ENABLED true
      azd provision --no-prompt   # 또는 python -m ops deploy console --provision
      ```
      프로비저닝 전에 azd 환경의 이미지 값과 실행 중 리비전 이미지가 같은지 확인합니다. `az containerapp update`로만 바꾼 값은 프로비저닝이 되돌립니다(2026-11-27 드리프트 기록, `docs/runbook/deploy-history.md`). 프로비저닝은 WAF 허용 IP를 `CONSOLE_IP`로 되돌리므로(azd 환경 `WAF_IP_FILTER=false`면 규칙을 끈 채로 둠) IP 규칙을 쓸 때는 3번(IP 허용)을 **마지막 프로비저닝 뒤**에 합니다.
   3. 1번 명령으로 새 리비전 값이 `true`인지, 로그인 뒤 `/apply?applicant_id=seller-snackbox-22`의 `Apply` 버튼이 활성인지 확인합니다.
   4. 데모가 끝나고 닫아야 하면 `azd env set USD_ORIGINATION_ENABLED false` 뒤 같은 방법으로 프로비저닝합니다.
   - 접수 개시 승인 절차를 적은 [USD cutover runbook](../runbook/usd-cutover.md)은 2026-11-29부터 이력 문서입니다(원화 보관본 삭제). 합성 데이터 데모 환경에서는 위 플래그 열기·닫기만 씁니다.
3. **WAF 진입 방식 확인.** WAF 정책 `waf-amalend`의 사용자 규칙 `allowOperatorOnly`는 켜져 있으면 허용 IP 밖의 요청을 403으로 막습니다([ADR-011](../adr/ADR-011-appgw-waf-entry.md)). 2026-11 말부터 운영 기록은 이 IP 규칙을 끄고(`Disabled`) 데모 비밀번호 로그인으로 막는 모드를 유지했다고 적습니다(`docs/runbook/deploy-history.md`). 2026-12-20·21 기록에는 WAF 언급이 없으니 `python -m ops waf ip-filter status`로 지금 모드를 확인합니다(azd 환경 값은 `azd env get-value WAF_IP_FILTER`, `false`면 꺼짐). 이 모드는 [ADR-011](../adr/ADR-011-appgw-waf-entry.md)의 "테스트 기간 예외"이고, 구축이 끝나면 `ip-filter on`으로 되돌리는 것이 원칙입니다([배포](../runbook/deploy.md#콘솔-테스트-기간에-ip-규칙-끄기)).
   - **IP 규칙 꺼짐(데모 비밀번호 모드):** 발표 장소 IP와 상관없이 들어옵니다. IP 작업은 필요 없고 T-30분 2번을 건너뜁니다.
   - **IP 규칙 켜짐:** 발표 장소의 공인 IP를 미리 알면 `python -m ops waf ip-filter on --ip <IP>`로 영구 반영합니다(프로비저닝, 실측 약 4분 23초). 당일에 알게 되면 T-30분의 임시 추가를 씁니다. 회사 NAT처럼 출구 IP가 바뀌는 곳이면 `python -m ops waf ip-filter off`(데모 비밀번호 모드 전환, Entra 로그인 모드에서는 거부)를 씁니다.
   - 절차 원문은 [배포 — 운영자 IP가 바뀔 때](../runbook/deploy.md#운영자-ip가-바뀔-때)입니다.
4. **사전 준비 건 확인·생성.** [fallback의 사전 준비 건](fallback.md#사전-준비-건-usd) 표의 각 건을 콘솔에서 열어 "기대 상태"와 같은지 확인합니다. 특히:
   - O3(`app-20261203-27598c`)·R2(`app-20261203-b91f8b`)가 아직 `Awaiting officer`인지. 결정 없이 대기한 신청은 **7일(`close_hours` 168시간) 뒤 `Closed undecided`(미결 종료)**로 닫혀 결정할 수 없으니, 발표일 7일 안에 만든 건이 아니면 fallback의 방법으로 O3·R1·R2·R3를 다시 만들고 ID를 바꿉니다(2026-11-25\~26 건은 2026-12-03에 닫혔습니다).
   - 사전 대출 L1을 만들고, 재생을 돌려 **추심 제안이 `Awaiting officer approval`(심사역 승인 대기)인 채로 재생이 멈춘** 상태로 둡니다(만드는 법은 fallback 표). 26주 재생은 주마다 최소 3초(`REPLAY_WEEK_SECONDS`)에 에이전트 시간이 더해져 2분 안에 라이브로 보일 수 없습니다. 제안 이유가 "(기본 규칙)" 계열(`Why officer approval`에 `Fallback draft`)이면 모델 한도에 걸린 것이니 L1을 다시 만듭니다.
   - 사전 대출 A1을 만들고(`seller-petcare-16`, 만드는 법은 fallback 표) 26주 재생을 끝까지 돌려 `Collections proposal` 카드에 `Sent by agent (auto, pre-approved script)`가 보이는지 확인합니다. 재생을 **08:00\~21:00(KST) 안에** 돌립니다(에이전트 자동 발송도 실제 시각으로 연락 시간을 재검사합니다). 카드가 `Awaiting officer approval`이고 `Why officer approval`에 `Fallback draft (agent unavailable)`·`Blocked by the send-time check`가 보이면 결정하지 말고 A1을 다시 만듭니다.
   - **L1·A1을 만들기 전 2시간과 만든 뒤 데모까지는** 다른 재생·평가(`ops eval`, `ops gateway probe`)를 돌리지 않습니다. 같은 APIM 분당 토큰 한도를 나눠 쓰면 추심 에이전트가 폴백 제안으로 떨어질 수 있습니다. (2026-12-01 L1·2026-12-03 A1 폴백의 실제 원인은 `propose`가 날짜·금액이 든 사유를 거절한 것이었고 PR #52에서 고쳤습니다.)
   - 사전 증명 P: 버리는 신청 1건의 동의를 만료시켜 `Deletion proof`가 `Complete`인 증명 주소를 적어 둡니다.
5. **녹화본.** 리허설 때 대본대로 화면을 녹화해 발표 PC에 둡니다(저장소에 넣지 않음, 합성 데이터 화면만).
6. **리허설.** [rehearsal-checklist](rehearsal-checklist.md)로 최소 2회 시간을 잽니다.

### T-30분

1. App Gateway `Running` 재확인(위 1번 명령). 밤사이 다시 멈췄으면 3번의 `python -m ops smoke`가 켭니다. 켜는 6\~10분 동안 [fallback](fallback.md#전체-장애-시)의 녹화본 경로를 준비합니다.
2. (WAF IP 규칙이 켜져 있을 때만) 발표 PC의 공인 IP를 WAF에 임시 추가합니다(1분 안에 반영, 다음 프로비저닝 때 사라짐). 데모 비밀번호 모드면 건너뜁니다:
   ```powershell
   az network application-gateway waf-policy custom-rule match-condition add -g rg-amalend --policy-name waf-amalend -n allowOperatorOnly --match-variables RemoteAddr --operator IPMatch --values <발표 PC 공인 IP>/32 --negate true
   ```
   회사 NAT처럼 출구 IP가 바뀌면 403이 반복되니 IP마다 `/32`를 더합니다.
3. `python -m ops resume`(Service Bus를 지워 둔 경우만, 약 8분, 2026-12-19 실측 444초. 2026-12-19 Service Bus·ACA 워커 전환([ADR-014](../adr/ADR-014-servicebus-aca-runtime.md)) 뒤에는 pause 상태면 신청·결정·재생이 503(Paused)이고 smoke의 신청·동의 점검도 실패하므로 반드시 먼저 합니다. resume 뒤 콘솔이 응답하지 않으면 `python -m ops deploy console`), `python -m ops smoke` 통과(멈춘 App Gateway도 여기서 켜짐), `python -m ops fault status`가 `source: off`, `policy: off`인지 확인합니다. (`source`가 `flaky`면 사후 재생이 실패합니다.)
4. 로그인: `azd env get-value CONSOLE_URL`(App Gateway 주소, `https://<APPGW_FQDN>`)로 콘솔 주소를 확인해 `/login`을 엽니다. 인증서가 자체 서명이라 브라우저 경고가 뜨면 넘깁니다. `User ID`는 `demo.officer`, `Password`는 `azd env get-value CONSOLE_DEMO_PASSWORD`(컨테이너 앱 `ca-console` 비밀 `console-demo-password`와 같은 값)로 화면 밖에서 붙여 넣습니다. 고객 콘솔(`/apply`, `/borrower`)도 같은 로그인 세션을 씁니다(8시간 유지). 2026-12-20(PR #146)부터 로그인 화면은 열 때마다 일회용 토큰을 심으므로, 로그인 화면을 1시간 넘게 열어 두었거나 다른 탭에서 다시 열었으면 "The sign-in form expired."(403)가 납니다. 이때는 `/login`을 새로 열어 다시 넣습니다. 비밀번호를 10분 안에 10번 틀리면 429로 잠시 막힙니다. 로그아웃은 사이드바의 `Sign out` 버튼(`POST /logout`)만 동작합니다.
5. 발표 언어를 정합니다(기본 영어, 한국어면 `한국어` 클릭 한 번).
6. 브라우저 탭을 이 순서로 엽니다:

   | 탭 | 주소 | 용도 |
   |---|---|---|
   | 1 | `/apply?applicant_id=seller-snackbox-22` | S1 라이브 신청(Mapo Snack Box) |
   | 2 | `/` | `Applications` 목록, 라이브 건을 여기서 엶 |
   | 3 | `/applications/app-20261125-5ea829` | S2 기회 장면 O1(승인 완료) |
   | 4 | `/applications/app-20261203-b91f8b` | S2 위험 장면 R2(Ilsan Vitamin House) |
   | 5 | `/applications/app-20261203-27598c` | S2 결정 대체 건 O3(Boseong Tea House) |
   | 6 | `/loans/app-20261203-6f5566` | S3 사전 대출 L1 |
   | 7 | `/loans/app-20261203-3af8e2` | S3b 사전 대출 A1(Bundang Pet Care Shop) |
   | 8 | `/consents/4180fe4c2cb54a95817681ec38072a2d/proof` | S4 대체 증명 P |

7. 탭 5의 O3가 아직 `Awaiting officer`, 탭 6의 추심 제안이 아직 `Awaiting officer approval`, 탭 7에 `Sent by agent (auto, pre-approved script)`, 탭 8이 `Complete`인지 봅니다.
8. 현재 시각이 08:00\~21:00(KST) 밖이면 S3의 발송 결과가 `Deferred`(`Outside contact hours`)로 끝난다는 것을 알고 대사를 준비합니다.
9. 라이브 신청 ID를 적을 메모를 준비합니다.

### 데모 뒤

1. 같은 날 데모·녹화가 더 없으면 App Gateway를 다시 멈춥니다: `az network application-gateway stop -g rg-amalend -n agw-amalend`(30일 실측 약 $195로 `rg-amalend`에서 가장 큰 항목, [운영](../runbook/operate.md)). 콘솔 주소가 닫히고, 다음에는 `python -m ops smoke`가 다시 켭니다.
2. WAF IP 규칙에 임시 IP를 더했다면 다음 프로비저닝이 `CONSOLE_IP`로 되돌립니다. 장애 주입을 켰다면 `python -m ops fault status`가 `source: off`, `policy: off`인지 확인합니다.

## S1 · 0:00\~0:15 고객 신청 (15초, 라이브)

- **클릭:** 탭 1(`Working-capital loan application`, 신청 사업자 Mapo Snack Box). `Consent to data use`(데이터 이용 동의)의 체크박스 3개(bank account transaction history · Hometax tax filing records · PG and marketplace settlement records)를 모두 켜고, `Requested amount (USD, $100–$10,000)`는 기본값 `5000`, `Loan term (months, 6–12)`는 `6` 그대로 `Apply`(신청하기). `Application status`(신청 현황) 화면의 신청 ID를 메모합니다.
- **말:** "온라인 마켓 셀러가 서류 없이 신청합니다. 은행 계좌, 홈택스, 그리고 PG·마켓 정산 기록 이용에 동의하면 접수됩니다. 이 동의가 은행만 보는 심사와 다른 판정을 가능하게 합니다."
- **보여 주는 것:** 체크박스 3개가 동의 범위 4종(`account`·`tax`·`pg`·`marketplace`, `src/orchestrator/journey/models.py`)으로 기록됩니다. 덱의 "4종 동의"는 이 범위 수이고 화면 체크박스는 3개입니다. 금액·기간 검증은 `src/shared/money.py`(10,000\~1,000,000 cents)와 `src/console/customer.py`. 기준: A3(동의 범위 안 데이터 사용), A4(접수부터 동작), B3.
- **전환 지점:** `Apply`가 503 또는 "New USD applications are not open yet."이면 접수가 닫힌 것입니다 → 바로 S2로 넘어가고 결정은 사전 건 O3로 합니다([fallback](fallback.md#장애-유형별-감지와-대응) "신규 접수 닫힘").

## S2 · 0:15\~0:55 양방향 대조와 심사역 결정 (40초)

**(1) 기회 장면 O1 — 13초.** 탭 3(`app-20261125-5ea829`, Mapo Snack Box, 기록상 `Approved` $5,000).

- **클릭:** `Policy decision`(정책 판정) 탭. 버전 `usd-v2`와 비교 줄 "`Bank and tax records only`(은행·세무 기록만 볼 때) **Refer to officer** → `With settlement and marketplace data`(정산·마켓 데이터 반영) **Eligible**", 그 아래 `Why the decision changed`(판정이 달라진 이유)에서 R103(현금 여유 부족)을 S003("Fast, fully reconciled settlements offset a thin cash buffer")이 대체한 것을 가리킵니다.
- **말:** "은행 잔고만 보면 현금 여유가 얇아 사람 검토로 넘어갈 셀러입니다. 정산이 빠르고 은행 입금과 완전히 맞는다는 마켓 데이터가 그 약점을 상쇄해, 같은 규칙에서 적격이 됩니다. 판정은 LLM이 아니라 버전 있는 YAML 규칙입니다."

**(2) 위험 장면 R2 — 13초.** 탭 4(`app-20261203-b91f8b`, Ilsan Vitamin House).

- **클릭:** `Policy decision` 탭에서 "`Bank and tax records only` **Eligible** → `With settlement and marketplace data` **Refer to officer**"와 R108("Settlement deposits do not reconcile")·R112("Settlements appear sold to an early-payout lender"). 이어서 `Evidence transactions`(근거 거래) 탭에서 근거 거래 ID를 짚습니다.
- **말:** "반대로 은행만 보면 적격인데, 정산 원장을 대사해 보니 정산 채권이 선정산업체에 넘어간 흔적이 있습니다. 숨은 위험이 드러나 사람 검토로 올라갑니다. 의견의 숫자마다 근거 거래 ID가 붙어 있고, 코드가 먼저 검증합니다."
- 시간이 남거나 질문이 있으면 R1(`app-20261203-fb87d3`, Bucheon Toy Land, R111 주문 취소 급증)도 같은 방식입니다.

**(3) 심사역 결정 — 14초.** 탭 2(`/`)에서 메모한 라이브 건을 엽니다.

- **라이브 건이 `Awaiting officer`이면:** `Policy decision` 탭에서 O1과 같은 대조가 나온 것을 한 번 보이고, `Officer decision`(심사역 결정) 탭 → `Approve` 선택, `Approved amount` `5000`, `Reason`에 한 줄(예: "Reconciled settlements offset thin buffer") → `Send decision`(결정 보내기). "Decision (approve) sent to the queue. The orchestrator re-checks the policy limit before changing the status."가 뜨고 1초 뒤 상세로 돌아가면 끝입니다.
- **아니면(기본 경로로 예상):** 탭 5의 O3(`app-20261203-27598c`, Boseong Tea House, 은행만 볼 때 R004 → 반영 후 S005로 `Refer to officer`, 한도 $5,000) → `Officer decision` 탭 → `Approve`, 금액 `5000`, `Reason` 입력 → `Send decision`.
- **말:** "에이전트는 추천만 합니다. 결정은 심사역이 하고, 사람 검토 판정을 승인할 때는 사유가 없으면 코드가 받지 않습니다. 정책 한도를 넘는 금액도 막습니다. 결정은 큐로 오케스트레이터에 전달됩니다."
- **보여 주는 것:** 양방향 8장면은 `tests/mockapis/test_usd_scenes.py`로 고정(덱 27장). 결정 규칙은 `src/orchestrator/journey/validation.py`(`Refer to officer` 승인은 `Reason` 필수, 금액은 정책 한도 이하, `Ineligible` 승인은 override 확인과 사유 필요). 기준: A2(결정론 정책), A3·A7(사람 결정 관문), B7(같은 셀러의 판정 차이를 숫자로).
- **전환 지점:** S2 시작(0:15) 때 라이브 건이 `Awaiting officer`가 아니면 기다리지 않고 O3로 결정합니다. 2026-11-03 리허설에서 제출부터 심사역 대기까지 62초였으므로(원화 시절), O3 경로가 사실상 기본입니다. `Send decision` 뒤 10초 넘게 `Waiting for the decision to apply`면 "결정은 큐를 거쳐 반영됩니다"라고 말하고 S3로 넘어갑니다.

## S3 · 0:55\~1:25 사후 감시와 추심 제안 승인 (30초)

탭 6(`/loans/app-20261203-6f5566`). 재생이 멈춰 "Replay paused after processing week N. Pending items:"가 보이는 상태입니다.

- **클릭(8초):** KPI 줄(`Loan`, `Replay progress`, `Alerts`, `Lowest cash buffer`)과 `Agent watch journal`(에이전트 감시 일지)에서 경보가 처음 뜬 주와 `Why now` 한 줄을 짚습니다. 신호 없는 연속 주는 한 줄(`Weeks 1–3`)로 접혀 있고, 2주 이상 이어진 신호는 칩과 열린 사건 머리말에 `N weeks in a row`(N주 연속)로 표시됩니다. 그래프의 주 칸과 일지의 주차 링크를 누르면 서로의 같은 주로 이동해 강조됩니다.
- **클릭(14초):** 아래 `Collections proposal`(추심 제안, 상태 `Awaiting officer approval`) 카드의 `Why officer approval: Hardship signal: …`(심사역 승인이 필요한 이유) 줄, `Basis`(미납 회차·최근 경보·7일 연락 횟수)와 `Policy check results`, `Message to send to the customer`를 보여 줍니다.
- **클릭(8초):** `Collections proposal decision`에서 `Approve (send the proposed message as is)`(승인(제안 문구 그대로 발송)) → `Send decision`. 재조정 상담 권고가 있으면 체크박스(`Also create a restructuring consultation request…`)는 켜지 않습니다(시간 밖).
- **말:** "대출 이후에도 에이전트가 매주 입금·정산·마켓 신호를 보고 연체보다 먼저 경보를 냅니다. 이 셀러는 매출이 꺾인 뒤 미납이 났고, 상환 곤란 신호가 있어 카드에 적힌 이유로 심사역 승인으로 왔습니다. 승인된 문구도 실제 발송 시점에 연락 가능 시간과 7일 7회 한도를 다시 검사합니다."
- **보여 주는 것:** 단계 자율 추심([ADR-013](../adr/ADR-013-agent-autonomy-mapping.md)): 자동 발송 여부는 LLM 밖 코드(`autonomy_for`)가 정하고, 승인으로 온 이유가 카드에 보입니다. 심사역 승인은 `approve`/`modify`/`reject`(거절은 사유 필수). 연락 규칙 문구는 화면 하단 "Approved or edited messages are rechecked at the actual send time…". 기준: A7(가드레일 안의 자율), A3(공정 추심), A4(사후 감시까지 동작).
- **전환 지점:** 탭 6이 안 열리거나 제안이 이미 결정돼 있으면 참고 대출(`app-20261126-373b6b`)의 감시 일지·원장만 보여 주고 승인은 말로 설명합니다. 발송 결과가 `Deferred`(`Outside contact hours`)여도 오류가 아닙니다.

## S3b · 1:25\~1:40 에이전트 자동 발송 (15초)

탭 7(`/loans/app-20261203-3af8e2`, Bundang Pet Care Shop). 26주 재생이 끝난 대출입니다.

- **클릭(5초):** `Repayment ledger`의 1회차 행에서 `Collections case`가 열렸고 `Outstanding balance`가 $0(5영업일 뒤 재출금으로 정리)인 것, KPI의 `Alerts`가 0인 것을 짚습니다. 표 위 안내문 "The agent sends a pre-approved reminder on its own only for a first missed installment without hardship signals."가 규칙입니다.
- **클릭(10초):** `Collections proposal` 카드의 `Sent by agent (auto, pre-approved script)` 칩, 모두 ✔인 `Policy check results`, `Delivery result: Sent`와 보낸 문구를 보여 줍니다. 결정 폼이 없습니다.
- **말:** "이 셀러는 자동이체 동의가 만료돼 1회차가 빠졌을 뿐 매출과 잔고는 건전합니다. 첫 연체이고 위험 신호가 없으며 사전 승인 문구라서, 추심 에이전트가 사람을 기다리지 않고 직접 안내를 보냈습니다. 일주일 뒤 재출금으로 정리됐습니다. 사람은 상환 곤란 차주에게 집중합니다."
- **보여 주는 것:** 같은 코드 규칙이 L1은 사람에게, A1은 에이전트에게 보냄(자율 범위를 코드가 정함). 장면 데이터는 `src/mockapis/postloan.py`의 `missed_debit` 시나리오, 판정은 `tests/orchestrator/test_monitoring_handlers.py`의 petcare 장면 테스트로 고정. 기준: A7(L3 자율), A3(자율에도 연락 규칙 검사), B7(사람 부담 감소).
- **전환 지점:** 카드가 `Awaiting officer approval`(폴백 초안 등)이면 결정하지 않고 `Why officer approval` 줄을 짚어 "에이전트 초안이 아니면 자동 발송하지 않는다"로 말을 바꿉니다([fallback](fallback.md#장애-유형별-감지와-대응) "추심 제안이 기본 규칙").

## S4 · 1:40\~2:00 동의 만료와 삭제 증명 (20초)

- **클릭(8초):** 라이브 건 상세(탭 2에서 연 화면)의 `Consent & data`(동의·데이터) 탭 → `Consent` 표에서 상태 `Active` 행의 `Expire now (demo)`(지금 만료(데모)). 접수 화면이 뜹니다.
- **클릭(12초):** 탭 8(사전 증명 P, `/consents/<ID>/proof`)의 `Deletion proof <ID>` **Complete**, `Deleted items` 표(`Source data (Blob)` 등 항목마다 `Verified`), 삭제 전 원천 파일의 sha256 목록, `Retained items`(심사 판단 기록: 파생 지표와 근거 ID)를 보여 줍니다. 라이브 건의 `Deletion proof` 링크가 이미 생겼으면 그쪽을 엽니다.
- **보조(질문이 나오면):** 이 변경 배포 뒤 거절로 결정한 건(예: R3을 `Decline` + `Reason`으로 결정한 건)의 `Consent & data` 탭에는 `Scheduled deletion: <날짜> (purpose ended: Application declined)`가 보입니다. 목적이 끝난 동의는 1년 만료를 기다리지 않고 30일 유예 뒤 같은 경로로 지웁니다.
- **말:** "동의가 끝나면 원천 데이터는 항목마다 지우고 지운 것을 다시 확인해 증명으로 남깁니다. 설명 책임을 위해 판단 근거 ID와 파생 지표만 남깁니다. 거절되거나 상환이 끝나 목적이 끝난 동의도 30일 유예 뒤 지웁니다."
- **보여 주는 것:** 동의 수명주기와 항목별 삭제 검증([ADR-009](../adr/ADR-009-deletion-vs-explainability.md), 덱 23장). `Expire now (demo)`는 신청 상태를 바꾸지 않습니다. 기준: A3, A4.
- **전환 지점:** 라이브 건이 없거나(S1 실패) 동의 행에 버튼이 없으면 클릭은 건너뛰고 탭 8만 보여 줍니다.

## 마무리

"마켓 데이터로 은행만으로는 막히던 셀러의 대출을 열고, 숨은 위험은 거르고, 위험 없는 연락은 에이전트가 직접, 신용 결정과 상환 곤란 차주 연락은 사람이 하고, 동의가 끝나면 지운 증거까지 남깁니다." 한 문장으로 2:00 안에 닫고 덱 12장으로 돌아갑니다.

## 먼저 밝힐 한계 (질문이 나오기 전에 한 줄씩)

심사위원이 묻기 전에 짧게 말하면 신뢰가 오릅니다. 시간이 없으면 마무리 문장 뒤 한 줄만 고릅니다.

- **합성 데이터:** 모든 셀러·거래는 합성이고, 판정 조건은 실제 연체·민원으로 보정하지 않았습니다([limitations](../limitations.md)).
- **자동 발송 장면:** A1은 자율을 보이려고 만든 운영 오류 시나리오(`missed_debit`)입니다. 다른 미납 시나리오는 모두 상환 곤란 원인이라 승인으로 갑니다.
- **재생은 압축 시간:** 26주를 주 단위로 재생하고, 연락은 실제로 보내지 않고 기록만 합니다.
- **모델 한도:** 재생·평가가 같은 APIM 분당 토큰 한도를 나눠 써서 몰리면 폴백 제안으로 떨어집니다. 폴백은 늘 사람 승인으로 갑니다.

## 부록: 질문이 나올 때 쓰는 보조 장면 (2분 밖)

- **채팅 제안 칩:** 신청 상세의 채팅 입력창 위 제안 칩 7종은 모델을 부르지 않고 저장된 근거로 서버가 바로 답합니다(덱 11장).
- **한도 상향 장면:** O6(`app-20261125-18b2a8`, popup-29)은 판정은 같고 한도만 $6,100 → $7,900으로 오른 장면입니다(`Why the decision changed`의 limit 문장).
- **AI 게이트웨이**([ADR-010](../adr/ADR-010-ai-gateway.md)): "모든 에이전트의 모델 호출은 API Management 게이트웨이를 지납니다. 에이전트마다 분당 토큰 한도가 있고, 프롬프트 인젝션은 콘텐츠 안전 검사가 막습니다."
  - 에이전트별 토큰: Log Analytics AppMetrics의 `Total Tokens`를 `Properties.agent`로 나눠 1분 합계를 봅니다.
  - 429·403 재현: `python -m ops gateway probe --mode throttle`(토큰 한도 429)와 `--mode unsafe`(콘텐츠 차단 403)를 미리 돌려 `eval/reports/<실행>/probe.json`을 보여 줍니다. 기존 실행은 `eval/reports/job-eval-5zu5jnw`(`ok → rate_limited`)와 `eval/reports/job-eval-aw9qy70`(APIM 403)입니다.
  - 신청 상세의 `AI gateway` 줄에 `Content blocked · <단계>` 배지가 있으면 그 단계 호출이 콘텐츠 안전(403)에 막힌 것입니다. 429는 배지가 없고 게이트웨이 로그(`ApiManagementGatewayLogs`)에서 봅니다. 데모를 계속해야 하면 `azd env set AI_GATEWAY_ROUTING false` → `azd provision --no-prompt`로 게이트웨이를 우회합니다([배포](../runbook/deploy.md#ai-게이트웨이-켜기끄기)). 프로비저닝 뒤에는 WAF IP 규칙이 켜져 있으면 임시 IP를 다시 넣습니다.
- **규정 해설 인용**([ADR-015](../adr/ADR-015-policy-manual-search.md)): 심사역 채팅에서 `app-20261219-036e08`(vitamin-27, R107·R108·R112)에 "What should I verify for R108?"를 물으면 답에 `Policy manual` 근거 `manual.R108.verify`가 인용됩니다(2026-12-23 라이브 확인). "해설은 이 신청에 걸린 규칙만, 판정과 같은 규칙 버전에서 찾습니다. 판정에는 쓰지 않습니다."
  - 걸린 사유 코드가 있는 신청에서만 검색합니다. 걸린 코드가 없는 신청(예: `app-20261219-79cab4`)은 검색하지 않고 규칙 목록만 인용하므로 이 장면에 쓰지 않습니다. 사전 건 ID는 발표 전날 다시 확인합니다.
  - 인용이 안 나오면 검색이 실패해 해설 없이 답한 것입니다(fail-open). 장면을 건너뛰고 [문제 대응](../runbook/troubleshooting.md#규칙-저장소규정-해설)을 봅니다.

## 이력

- 2026-11-03: 원화 시절 대본(셀러 `seller-dailylook-01` 한 곳, 한국어 화면, 규칙 `2026.11-v3`)으로 실제 환경 리허설 1회(탐색 위주 약 6분 20초, 2분 측정 못 함) — [rehearsal](rehearsal.md).
- 2026-11-29: 원화 데이터 정리와 USD 전용·영어 기본 전환([ADR-012](../adr/ADR-012-usd-only-english-i18n.md)). 원화 사전 건은 지워졌고 `/legacy`는 404입니다.
- 2026-11-30: 이 대본을 USD·영어 화면과 덱 10장(당시 번호, 현 11장) 동선(양방향 대조·추심 제안·삭제 증명)으로 다시 썼습니다. USD 화면 리허설은 아직 없습니다.
- 2026-12-02: 추심 단계 자율과 동의 목적 종료([ADR-013](../adr/ADR-013-agent-autonomy-mapping.md)). S3 카드에 `Why officer approval` 줄, S4에 거절 건 예정 삭제일(보조)을 더했습니다.
- 2026-12-02: 자동 발송 장면 S3b(사전 대출 A1, `seller-petcare-16` `missed_debit` 시나리오)를 더하고 S1·S2·S3를 줄였습니다. 먼저 밝힐 한계, L1·A1 준비 전후 재생·평가 금지를 더했습니다.
- 2026-12-03: 사전 건을 다시 만들었습니다(O3·R1·R2·R3, L1·A1·P). 미결 신청 7일 자동 종료, L1 준비 중 9주차 고객 응답 대기(셀프 상환 플랜)를 적었습니다.
- 2026-12-21: 콘솔 접속 절차를 현행화했습니다. App Gateway는 데모 사이 멈춰 두고(`ops smoke`가 켬, 데모 뒤 다시 정지), WAF는 `ip-filter status`로 모드를 확인해 데모 비밀번호 모드면 IP 작업을 건너뜁니다. 로그인 CSRF·시도 제한·`POST /logout`(PR #146)과 Service Bus·ACA 워커 런타임의 pause 영향을 적었습니다. 사전 건 ID는 2026-12-03 그대로이며 발표 전날 다시 확인합니다.
- 2026-12-23: 부록에 규정 해설 인용 보조 장면(R108, PR #165)을 더했습니다.
