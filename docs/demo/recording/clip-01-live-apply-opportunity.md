# Clip 01 · 첫 장면과 라이브 신청 · 기회 대조 · 승인

공통 환경 점검·로그인·브라우저 설정은 [공통 사전 준비](README.md#공통-사전-준비)를 먼저 마칩니다.

## 1. 클립 개요

| 항목 | 내용 |
|---|---|
| 클립 ID | `clip-01` (메인 1) |
| 대상 셀러 | `seller-snackbox-22` (Mapo Snack Box) |
| 정책·규칙 근거 | `usd-v2` (`src/policy/rulesets/usd-v2.yaml`), `tests/mockapis/test_usd_scenes.py` |
| 판정 변화 | 은행·세무만: **Refer to officer** (`R103`, `cash_buffer_days < 10`) → 마켓·정산 반영: **Eligible** (`S003`, `pg_cash_conversion_days <= 10`) |
| 실행 방식 | 라이브 신규 신청 1건으로 신청 → 대조 → 승인(`Approve $5,000`)까지 연속 촬영 |
| 상태 소모 여부 | 신규 건 생성 및 승인 완료 (생성한 건은 이후 동의 만료 시연에 재사용 가능) |

## 2. 사전 조건 체크리스트

- [ ] `agw-amalend`가 `Running`이고 `USD_ORIGINATION_ENABLED=true`로 신규 USD 접수가 열려 있음.
- [ ] 콘솔 `/login`에 `demo.officer`로 로그인 완료(비밀번호·로그인 화면은 녹화에 포함하지 않음).
- [ ] 콘솔 화면 언어가 기본 **English** 상태임.
- [ ] `/apply?applicant_id=seller-snackbox-22` 접속 시 `"New USD applications are not open yet."` 안내문이 없고(`#apply-submit`에 `data-closed` 속성 없음), 필수 체크박스 3개를 모두 체크하면 `Apply` 버튼(`#apply-submit`)이 활성화됨.
- [ ] 만일의 지연에 대비해 대체 건 **O1**(`app-20261125-5ea829`) 접속 가능 여부를 확인함.

## 3. 녹화 시작 상태

- **시작 URL:** `/apply?applicant_id=seller-snackbox-22`
- **초기 화면:** `Working-capital loan application` 제목과 `Applying business` 카드의 **Mapo Snack Box**가 보이는 최상단 상태.
- **체크박스·입력 초기값:** `Consent to data use` 체크박스 3개 모두 미체크, `Requested amount (USD, $100–$10,000)` = `5000`, `Loan term (months, 6–12)` = `6`, 선택 체크박스 `auto_adjust` 미체크.

## 4. 단계별 녹화 절차

| 단계 | 동작 및 대상 UI (영어 원문 · 셀렉터) | 화면 포커스 (카메라에 잡을 내용) | 정지 / 컷 |
|---|---|---|---|
| 1 | `/apply?applicant_id=seller-snackbox-22` 최상단 유지 | `Working-capital loan application`, `Applying business`의 **Mapo Snack Box**, 서류 없이 동의만으로 신청한다는 상단 안내문 | 2\~3초 정지 |
| 2 | `Consent to data use` 카드에서 필수 체크박스 3개(`input.consent`)를 순서대로 클릭 | 은행 계좌·홈택스·PG/마켓 정산 기록 3개 체크박스가 모두 체크됨 (동의 범위 4종 생성) | 각 0.5초 간격 |
| 3 | `Loan terms` 카드로 스크롤해 `input[name="requested_amount_usd"]`=`5000`, `input[name="requested_tenor_months"]`=`6` 확인 | 금액 `$5,000`·기간 `6`개월 확인. **`#auto-adjust-consent input[name="auto_adjust"]` 선택 체크박스는 절대 체크하지 않음** | 2초 정지 |
| 4 | `#apply-submit` (`Apply`) 버튼 클릭 | `/apply/<새 ID>` 접수 현황(`Application status`) 화면으로 전환, 새로 발급된 신청 ID 노출(별도 메모) | 2\~3초 정지 |
| 5 | 고객 접수 화면(`/apply/<새 ID>`)에서 심사 완료까지 대기 (약 60초) | `Application status` 스테퍼가 `Received` → `Data review` → `Officer review`로 진행해 **`Under officer review`**("A credit officer is reviewing your application.")가 될 때까지 대기 | **`[편집 컷]`** (약 60초 대기 구간 삭제) |
| 6 | 심사역 콘솔 `/applications/<새 ID>` 열기(`Awaiting officer` 상태 확인) → `#tab-policy-tab` (`Policy decision`) 탭 클릭 | 상단 버전 `usd-v2`, 비교 줄 `Bank and tax records only` **Refer to officer** → `With settlement and marketplace data` **Eligible** | 3\~4초 정지 |
| 7 | `Policy decision` 탭 아래 `Why the decision changed`와 `Seller data substitutions` 표로 스크롤 | `R103` ("Insufficient cash buffer")을 `S003` ("Fast, fully reconciled settlements offset a thin cash buffer")이 대체한 내용과 충족 조건(✓) | 3\~4초 정지 |
| 8 | `#tab-decision-tab` (`Officer decision`) 탭 클릭 | `Decision` 라디오 `Approve` 선택, `Approved amount (USD)`(`input[name="amount_usd"]`)에 `5000` 확인 (적격 판정이므로 `Reason`은 선택 입력) | 2초 정지 |
| 9 | `form[data-decision-form] button[type="submit"]` (`Send decision`) 클릭 | 큐 접수 안내("Decision (approve) sent to the queue...") 후 상세 화면으로 돌아와 상단 상태 배지가 **Approved**로 바뀐 모습 확인 | 3초 정지 후 녹화 종료 |

## 5. 화면 검증 체크포인트

녹화 직후 영상을 재생해 아래 항목이 또렷하게 잡혔는지 확인합니다.

- [ ] `/apply`에서 Mapo Snack Box, 필수 체크박스 3개 체크, `5000`·`6` 입력, `auto_adjust` 미체크 상태가 보임.
- [ ] `Policy decision` 탭에 `usd-v2` 버전과 `Bank and tax records only` **Refer to officer** → `With settlement and marketplace data` **Eligible** 대조 줄이 보임.
- [ ] `R103`("Insufficient cash buffer")과 이를 대체한 `S003`("Fast, fully reconciled settlements offset a thin cash buffer")이 화면에 선명함.
- [ ] `Officer decision` 탭에서 `Approve` · `$5,000` 제출 후 상태가 **Approved**로 반영됨.
- [ ] 약 60초 처리 대기 구간에 편집 컷 경계(전후 1\~2초 정지)가 확보됨.

## 6. 녹화 후 정리 및 주의사항

- 새로 생성된 신청 ID(`/applications/<새 ID>`)를 메모해 둡니다. 이 건은 [Clip 05](clip-05-consent-expiry-deletion.md)(동의 만료·삭제 증명)의 대상으로 이어 쓸 수 있습니다([공통 안전·상태 관리 규칙](README.md#공통-안전상태-관리-규칙)).
- 이 건에 동의 만료를 아직 실행하지 않을 경우, 별도 정리 작업은 필요 없습니다.

## 7. 막힐 때 대체 경로

- **신규 접수가 닫혀 있거나(503 / "New USD applications are not open yet.") 60초 이상 심사가 지연될 때:**
  - 같은 판정의 사전 준비 건 **O1** (`/applications/app-20261125-5ea829`, `seller-snackbox-22`, 기록상 `Approved $5,000`, 조회 전용)의 `Policy decision` 탭으로 대조 장면을 촬영합니다([fallback](../fallback.md#사전-준비-건-usd)).
  - O1 대체 후보로 **O2** (`/applications/app-20261125-a64c65`, `seller-campgear-23`, `R102` → `S004`)도 사용할 수 있습니다.
- **세부 장애 코드별 대응:** WAF 403·모델 429·오케스트레이션 지연 대응은 [fallback 장애 유형별 감지와 대응](../fallback.md#장애-유형별-감지와-대응)을 따릅니다.
