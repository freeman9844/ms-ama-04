# 녹화 가이드: Bucheon Toy Land 대출 신청 → 심사(Eligible→Refer · R111 숨은 위험) → 거절 → 결과 확인 (E2E)

`seller-toyland-26` (`Bucheon Toy Land`, `$5,000`)로 신규 대출을 신청하고, 심사자 콘솔에서 **`Summary` → `Cash flow`(`Settlement reconciliation` · `Metric signals`) → `Marketplace seller`(90일 주문 취소율 `13.06%`) → `Policy decision`(`Eligible`→`Refer to officer`, `R111`) → `Agent opinion`**을 확인한 뒤 `Officer decision`에서 거절(`Decline`)하고, 다시 고객 신청 상태 화면의 `4 Result` (`Declined`)까지 한 번에 녹화하기 위한 절차서입니다.

## 1. 기본 정보

- **콘솔 기본 URL:** `https://amalend-<접미사>.koreacentral.cloudapp.azure.com` (`azd env get-value CONSOLE_URL`로 확인)
- **대상 셀러:** `seller-toyland-26` (`Bucheon Toy Land`)
- **이 업체의 핵심 대비 효과 (`usd-v2`):**
  - **은행·세무 기록만 볼 때:** `Eligible` (`$5,000`, 사유 없음) — `DSCR 4.163`, 현금 여유 `28.1일`(기준 10일), 거래 이력 `12개월`, 세무 일치율 `100%`, 정산 대사율 `100%`, 평점 `4.69`로 겉보기에 매우 우량
  - **마켓·정산 데이터 반영 후:** `Refer to officer` (`$5,000`)로 하향 — **`R111`** (*Order cancellations spiked in the last 90 days*, 최근 90일 주문 취소율 `13.06%` > 기준 `8%`)
- **신청 조건:**
  - `Consent to data use`: 필수 동의 체크박스 **3개 모두 체크**
  - `Requested amount (USD, $100–$10,000)`: **`5000`**
  - `Loan term (months, 6–12)`: **`6`**
  - `Optional: let us adjust my repayment schedule automatically (terms aa-v1)`: **체크** (`auto_adjust` 동의 포함 — 선택 항목이며 심사 판정에는 영향 없음)
- **화면 언어:** English (기본값 유지)
- **권장 해상도:** `1440×900` (브라우저 확대 배율 `100%`)
- **Application ID 규칙:** 사전 준비 건 R1(`app-20261203-fb87d3`)을 건드리지 않고, 신청할 때마다 새로 발급되는 `<APP_ID>`(`app-YYYYMMDD-<6자리>`)를 Step 2에서 기록해 Step 3과 Step 7에서 사용합니다.

## 2. 사전 준비 (녹화 시작 전)

1. 브라우저에서 `/login`에 접속해 `demo.officer` 계정으로 **미리 로그인**합니다(로그인·비밀번호 화면은 녹화하지 않음).
2. `USD_ORIGINATION_ENABLED`가 열려 있어 `/apply?applicant_id=seller-toyland-26`에서 동의 3개 체크 시 `Apply` 버튼이 활성화되는지 확인합니다.
3. 북마크바·확장 프로그램·OS 알림을 숨겨 화면을 정리합니다.

## 3. 단계별 녹화 절차

### Step 1. 대출 신청 페이지 입력 및 신청 제출

- **URL:** `https://amalend-<접미사>.koreacentral.cloudapp.azure.com/apply?applicant_id=seller-toyland-26`
- **동작:**
  1. 페이지 로드 후 상단 `Working-capital loan application`과 `Applying business`의 **`Bucheon Toy Land`**를 2초 정도 보여 줍니다.
  2. `Consent to data use` 아래 필수 동의 체크박스 3개를 순서대로 모두 체크합니다.
     - `Consent to the use of bank account transaction history` (`input[name="consent_account"]`)
     - `Consent to the use of Hometax tax filing records` (`input[name="consent_tax"]`)
     - `Consent to the use of PG and marketplace settlement records` (`input[name="consent_pg"]`)
  3. `Loan terms` 섹션으로 부드럽게 스크롤합니다.
  4. `Requested amount (USD, $100–$10,000)` (`input[name="requested_amount_usd"]`) 값이 **`5000`**, `Loan term` (`input[name="requested_tenor_months"]`) 값이 **`6`**인지 확인합니다.
  5. `Optional: let us adjust my repayment schedule automatically (terms aa-v1)` (`#auto-adjust-consent input[name="auto_adjust"]`) 체크박스를 **체크**합니다.
  6. 모든 입력 상태(3개 동의 + `5000` + `6` + 자동 조정 동의 체크)를 1\~2초 보여 준 뒤 파란색 **`Apply`** 버튼(`#apply-submit`)을 클릭합니다.

### Step 2. 신청 상태(`Application status`) 확인 — 10초 대기

- **URL:** 자동 이동된 `/apply/<APP_ID>?applicant_id=seller-toyland-26` (또는 `?n=...` 쿼리 포함)
- **동작:**
  1. `Application status` 화면과 상단 `Bucheon Toy Land · Application no. <APP_ID>`, 4단계 스테퍼(`1 Received` → `2 Data review` → `3 Officer review` → `4 Result`)가 표시되는 것을 **약 10초** 동안 그대로 보여 줍니다.
  2. 현재 URL 또는 화면에 표시된 `<APP_ID>`를 기록해 둡니다.
- **참고 (심사 완료 대기):** 실제 에이전트 심사가 끝나 `Awaiting officer` 상태가 되기까지 약 50\~70초가 걸립니다. 자동 녹화 시에는 10초 촬영 후 백그라운드에서 `<APP_ID>`가 `Awaiting officer`가 될 때까지 기다린 뒤(이 대기 구간은 녹화 제외 또는 컷 편집) Step 3을 이어서 녹화합니다.

### Step 3. 심사자 대시보드 확인 및 신청 건 클릭 — 5초 대기

- **URL:** `https://amalend-<접미사>.koreacentral.cloudapp.azure.com/`
- **동작:**
  1. `Applications dashboard · USD` 상단 KPI 카드(`All applications`, `Awaiting officer`, `In progress`, `Approval rate`), `Status distribution`, `Agent recommendation` 차트를 포함해 전체 대시보드를 **약 5초** 동안 보여 줍니다.
  2. 하단 `Applications` 테이블 맨 첫 행의 **`Bucheon Toy Land` (`seller-toyland-26`)** 신규 신청 건(`Status`: `Awaiting officer`, `Requested amount`: `$5000`)을 확인합니다.
  3. 해당 행의 **`Application ID` 링크**(`a[href="/applications/<APP_ID>"]`)를 클릭해 상세 화면으로 이동합니다.

### Step 4. `Summary`(상·하단), `Cash flow`(겉보기 우량), `Marketplace seller`(숨은 위험) 확인

- **URL:** `/applications/<APP_ID>`
- **동작:**
  1. **`Summary` 탭**(`#tab-summary-tab`)을 클릭하고 상단 핵심 KPI(`Policy decision: Refer to officer`, `Agent recommendation`, `Review agent`, `Limit ÷ requested`)를 **약 3.5초** 보여 준 뒤, 아래로 부드럽게 스크롤하여 **`Strengths`(초록 10개) / `Risks`(`R111` 1개) / `Limit calculation`**을 **약 5.5초** 동안 보여 줍니다.
  2. **`Cash flow` 탭**(`#tab-cashflow-tab`)을 클릭하고 상단 `Monthly cash flow` 차트를 **약 3.5초** 동안 보여 줍니다.
  3. 같은 탭 안에서 아래로 부드럽게 스크롤하여 **`Settlement reconciliation`** (`100%` 대사율·선정산 추정 `0`)을 **약 4.5초**, 더 아래 **`Metric signals`** (현금 여유 `28.1일`, 세무 일치율 `100%` 등 12개 올 초록 `Passed`)을 **약 5초** 동안 보여 줍니다.
  4. 상단 탭 영역으로 돌아와 **`Marketplace seller` 탭**(`#tab-marketplace-tab`)을 클릭하고, 평점(`4.69`)·반품률(`1.74%`)은 양호하지만 **최근 90일 주문 취소율이 `13.06%`(Coupang `10.9%`, Naver Smart Store `13.6%`, Qoo10 `17.7%`, 기준 `8%` 초과)**로 급증한 플랫폼별 판매 성과 표를 **약 6.5초** 동안 보여 줍니다.

### Step 5. `Policy decision` (핵심 반전) 및 `Agent opinion`(상·중·하단) 확인

- **동작:**
  1. **`Policy decision` 탭**(`#tab-policy-tab`)을 클릭하고 살짝 스크롤해 **`Bank and tax records only Eligible · $5000 → With settlement and marketplace data Refer to officer · $5000`** 대비 문구, `Why the decision changed`, `R111` 프로그레스 바(`13.1% / 8.0%`) 및 하단 사유 코드 표 전체를 **약 10초** 동안 보여 줍니다.
  2. **`Agent opinion` 탭**(`#tab-opinion-tab`)을 클릭하고 아래 4개 구간을 순서대로 부드럽게 스크롤하며 확인합니다.
     - 상단 `Agent assessment` (`Defer judgment` 권고·검토 통과): **약 4.5초**
     - 중단 1 `Agent summary` 전문 및 `Agent check items (Verified by reviewer 3/3)`: **약 5.5초**
     - 중단 2 `Claims and evidence` (근거 계측 수치·원천 거래 ID·검증 도넛 차트): **약 5초**
     - 하단 `Improvement conditions (counterfactuals)` (`0.1306 → 0.08`) 및 `Reflection loop` (자체 검토 라운드): **약 4.5초**

### Step 6. `Officer decision` 거절(`Decline`) 처리

- **동작:**
  1. **`Officer decision` 탭**(`#tab-decision-tab`)을 클릭합니다.
  2. 결정 폼(`form[data-decision-form]`)에서 아래 항목을 확인·입력합니다.
     - `Decision`: **`Decline`** 라디오 버튼(`input[name="decision"][value="decline"]`) 선택
     - `Reason` (`textarea[name="reason"]`): **`Decline - High 90-day order cancellation rate (R111)`** 입력
  3. **`Send decision`** 버튼(`form[data-decision-form] button[type="submit"]`)을 클릭합니다.
  4. 제출 완료 후 상세 화면 상단 상태 배지가 **`Declined`**로 바뀌는 것을 2\~3초 확인합니다.

### Step 7. 고객 신청 상태 페이지에서 `Result` (`Declined`) 확인

- **URL:** `https://amalend-<접미사>.koreacentral.cloudapp.azure.com/apply/<APP_ID>?applicant_id=seller-toyland-26`
- **동작:**
  1. `Application status` 페이지가 열리면 4단계 스테퍼의 마지막 **`4 Result`** 단계에 **`Declined`** 결과가 표시되는지 확인합니다.
  2. 최종 결과 화면을 **약 5초** 유지한 뒤 녹화를 종료합니다.

## 4. 체류 시간 요약

| 단계 | 화면 / 탭 | 주요 동작 | 체류 시간 |
|---|---|---|---|
| Step 1 | `/apply?applicant_id=seller-toyland-26` | 동의 3개 + `5000`/`6` + 자동 조정 동의 체크 → `Apply` | 입력 완료 후 1\~2초 |
| Step 2 | `/apply/<APP_ID>?applicant_id=seller-toyland-26` | `Application status` 진행 표시 확인 | **10초** (이후 심사 완료 대기 컷) |
| Step 3 | `/` (`Applications dashboard · USD`) | 대시보드 확인 → 최상단 `Bucheon Toy Land` `<APP_ID>` 클릭 | **5초** |
| Step 4-1 | `/applications/<APP_ID>` → `Summary` (상·하단) | 요약 KPI(3.5초) → 하단 `Strengths`/`Risks`(`R111`)/`Limit calculation`(5.5초) | **9초** |
| Step 4-2 | `/applications/<APP_ID>` → `Cash flow` (상단) | `Monthly cash flow` 차트 확인 | **3.5초** |
| Step 4-3 | `/applications/<APP_ID>` → `Cash flow` (중·하단) | `Settlement reconciliation`(`100%`, 4.5초) → `Metric signals`(12개 올 초록, 5초) | **9.5초** |
| Step 4-4 | `/applications/<APP_ID>` → `Marketplace seller` | 90일 주문 취소율 `13.06%`(Coupang·Naver·Qoo10) 표 확인 | **6.5초** |
| Step 5-1 | `/applications/<APP_ID>` → `Policy decision` | `Eligible → Refer to officer`, `R111` 바 및 사유 표 전체 확인 | **10초** |
| Step 5-2 | `/applications/<APP_ID>` → `Agent opinion` (상·중·하단) | `Agent assessment`(4.5초) → `Agent summary`·체크 항목(5.5초) → `Claims and evidence`(5초) → `Improvement conditions`·`Reflection loop`(4.5초) | **19.5초** |
| Step 6 | `/applications/<APP_ID>` → `Officer decision` | `Decline` 선택 + 사유 입력 → `Send decision` | `Declined` 배지 확인 2\~3초 |
| Step 7 | `/apply/<APP_ID>?applicant_id=seller-toyland-26` | `Application status`의 `4 Result` (`Declined`) 확인 | **5초** 후 종료 |

## 5. 녹화 완료 체크리스트

- [ ] 로그인·비밀번호 입력 프레임이 영상에 포함되지 않았는가?
- [ ] 사전 준비 건 R1(`app-20261203-fb87d3`)을 건드리지 않고 신규 `<APP_ID>`를 생성해 진행했는가?
- [ ] Step 1에서 `Bucheon Toy Land`, 필수 동의 3개, `Requested amount` `5000`, `Loan term` `6`, `Optional: let us adjust my repayment schedule automatically (terms aa-v1)` 체크가 모두 보이는가?
- [ ] Step 2에서 `Application status` 화면이 약 10초 동안 안정적으로 보이는가?
- [ ] Step 3에서 `Applications` 테이블 맨 위의 `Bucheon Toy Land` 신규 `<APP_ID>`를 클릭했는가?
- [ ] Step 4에서 `Summary`(5초) → `Cash flow` 상단(3초) → 하단 `Settlement reconciliation`·`Metric signals`(각 3초) → `Marketplace seller` 탭(6초, 취소율 `13.06%`)이 잘리지 않고 보이는가?
- [ ] Step 5에서 `Policy decision`의 `Eligible → Refer to officer` · `R111` 사유 표(6초)와 `Agent opinion`(5초)이 선명하게 보이는가?
- [ ] Step 6에서 `Officer decision`의 `Decline` 선택·사유 입력 및 `Send decision` 클릭 후 **`Declined`** 배지가 반영되었는가?
- [ ] Step 7에서 `/apply/<APP_ID>?applicant_id=seller-toyland-26`의 `Application status`에 `4 Result` (`Declined`)가 정상 표시되었는가?
