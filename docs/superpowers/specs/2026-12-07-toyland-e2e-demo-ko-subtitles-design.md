# Bucheon Toy Land E2E 데모 영상·한글 자막 설계 (Short Design)

## 1. 의도와 배경 (Intent & Why)

기존 `Mapo Snack Box` (`seller-snackbox-22`, `R103` → `S003`, "금융 데이터만 보면 보류될 우량 셀러를 마켓 데이터로 구제해 승인") E2E 데모 영상과 **정확히 대칭되는 반대 사례**를 제작한다.
대상은 **`Bucheon Toy Land` (`seller-toyland-26`)**이며, 대상 청중은 동일하게 **심사관(Loan Officers)**이다.

핵심 메시지는 **은행·세무 기록만 보면 매우 우량해 보여 바로 승인(`Eligible`)했을 업체를, 마켓플레이스 데이터(최근 90일 주문 취소율 급증 `13.06%`, 기준 `8%` 초과 → `R111`)로 숨은 운영 리스크를 포착해 심사관 검토(`Refer to officer`)로 끌어올리고 최종 거절(`Decline`)로 부실을 차단할 수 있다**는 점이다.
한글 자막은 `Mapo Snack Box`와 동일하게 추후 **영어 나레이션 대본(음성·영문 자막)**으로 그대로 재사용한다.

## 2. 목표 · 비목표 · 실패 기준 (Goals, Non-goals, Anti-goals)

- **목표 (Goals):**
  - `docs/demo/recording/snackbox-loan-e2e-recording.md` 구조를 기반으로 `Bucheon Toy Land` (`seller-toyland-26`) 전용 7단계 E2E 녹화 가이드(`docs/demo/recording/toyland-loan-e2e-recording.md`)를 작성한다. (숨은 위험의 직접 근거인 **`Marketplace` 탭**을 Step 4에 포함하고, Step 6 `Decline` → Step 7 고객 `4 Result` `Declined`로 완결)
  - 실제 라이브 콘솔에서 Playwright 자동화로 신규 신청(`$5,000`, `6개월`, 필수 동의 3개 + `auto_adjust` 체크) → 심사 대기(약 60초 구간 컷) → 대시보드 → `Summary` · `Cash flow` · `Marketplace` · `Policy decision`(`Eligible` → `Refer to officer`, `R111`) · `Agent opinion` → `Officer decision`(`Decline`) → 고객 `4 Result`(`Declined`)까지 `1440×900` 무자막 원본 MP4를 녹화한다.
  - 녹화된 영상의 실제 전환 시점을 프레임 단위로 실측해 UTF-8 `.srt` 자막 원본과 `1440×1010` 하단 전용 자막 바 번인 MP4를 생성하고(기존 `burn_subtitles.py` 재사용), 대본 문서 `docs/demo/recording/toyland-loan-e2e-subtitles.md` 및 `docs/demo/recording/README.md` 링크를 정리한다.
- **비목표 (Non-goals):**
  - 영어 TTS 음성 합성 및 영문 번역 본작업(이번 범위는 한글 우선 + 영문 재사용 표 확보).
  - 콘솔 애플리케이션(`src/console/`), 정책 규칙(`src/policy/`), 사전 준비 건 R1(`app-20261203-fb87d3`) 변경 또는 소모.
  - 영상(`.mp4`/`.webm`), `.srt`, 임시 PNG의 Git 커밋.
- **실패 기준 (Anti-goals):**
  - 로그인·비밀번호 화면이나 실제 Azure 리소스 접미사가 문서·영상에 노출되는 경우(문서는 `<접미사>` 마스킹).
  - `Marketplace` 탭의 `13.06%` 주문 취소율이나 `Policy decision`의 `Eligible → Refer to officer` (`R111`) 반전이 잘리거나 흐리게 찍히는 경우.
  - 자막이 콘솔 UI를 1px이라도 가리거나, 2줄 초과·화면 전환과 싱크 불일치가 발생하는 경우.
  - `pytest tests/docs/test_docs.py` 실패.

## 3. 제약 사항 (Constraints)

- **대상 셀러 실측 기준 (`usd-v2`, `seller-toyland-26`):**
  - **은행·세무 기록만 (`Bank and tax records only`):** `Eligible` · `$5,000` (사유 없음) — `DSCR 4.163`, 현금 여유 `28.1일`(기준 10일), 거래 이력 `12개월`, 세무 일치율 `100%`, 정산 대사율 `100%`, 평점 `4.69` / 리뷰 `667건` / 반품률 `1.74%`.
  - **마켓·정산 데이터 반영 (`With settlement and marketplace data`):** `Refer to officer` · `$5,000` — **`R111`** (*Order cancellations spiked in the last 90 days*, 최근 90일 주문 취소율 `13.06%` > 기준 `8%`).
- **출력 산출물:**
  - 세션 녹화 폴더(Git 미커밋): `toyland-loan-e2e-recording.mp4` (`1440×900` 원본), `toyland-loan-e2e-recording.ko.srt`, `toyland-loan-e2e-recording-ko-sub.mp4` (`1440×1010`).
  - 저장소 문서: `docs/demo/recording/toyland-loan-e2e-recording.md`, `docs/demo/recording/toyland-loan-e2e-subtitles.md`, `docs/demo/recording/README.md`(링크 추가).
- **하단 자막 바 규격 (`Mapo Snack Box`와 100% 통일):**
  - 폭 `1440px` × 높이 `110px` (최종 `1440×1010`), 배경 `#0F172A`, 상단 `1px` 구분선 `#334155`, `Malgun Gothic Bold` `27px`, `#FFFFFF`, 중앙 정렬, 최대 2줄, 좌우 여백 `60px` (`max_line_px <= 1320`), 줄간격 `10px`.

## 4. 검토한 접근법과 선택 (Approaches)

| 접근법 | 방식 | 트레이드오프 |
|---|---|---|
| **접근 A (선택)** | 신규 라이브 E2E 녹화(`seller-toyland-26`, `Decline`→`Declined`) + 기존 `burn_subtitles.py`로 하단 전용 자막 바(`1440×1010`) 번인 | `Mapo Snack Box` 영상과 완벽한 시리즈 대칭(해상도·자막 바·7단계 흐름)을 이루고 사전 건 R1을 보존하며 `Decline`→`Declined`까지 E2E 완결 가능. 라이브 신청 1건 생성 및 에이전트 심사(약 60초) 대기·컷 편집 필요. |
| 접근 B | 사전 준비 건 R1(`app-20261203-fb87d3`) 조회 녹화만 진행 | 신청·심사 대기 없이 빠르지만 신청(`/apply`)과 고객 결과(`Declined`)가 빠져 E2E 대칭 구조가 깨지고, 결정 시 사전 건이 소모됨. |
| 접근 C | 신규 라이브 E2E 녹화 + 영상 내부(`1440×900`) 반투명 오버레이 자막 | 해상도 증가는 없으나 콘솔 하단 표·버튼을 가릴 수 있고 `Mapo Snack Box`와 시각 통일성이 깨짐. |

**선택 이유:** 사용자가 선택한 "신규 라이브 E2E 녹화 + `Decline`→`Declined` 완결 + 하단 전용 자막 바" 요구와 `Mapo Snack Box`와의 시리즈 일관성을 모두 충족한다.

## 5. 확정된 설계 세부

### 사용자 결정 사항
- **결말 방식:** Step 6 `Officer decision`에서 `Decline`(거절) 제출 → Step 7 고객 `Application status`의 `4 Result` (`Declined`)까지 E2E 완결.
- **구현 방식:** 접근 A (신규 라이브 E2E 녹화 + `1440×1010` 하단 전용 자막 바 번인).

### 단계별 흐름 및 자막 메시지 아크 (7단계 · 약 15컷)
1. **Step 1 (`/apply?applicant_id=seller-toyland-26`):** `Bucheon Toy Land`가 은행·세무·PG/마켓 정산 데이터에 모두 동의하고 `$5,000` / `6개월` (`auto_adjust` 체크)으로 신청 제출.
2. **Step 2 (`/apply/<APP_ID>` · 10초 + 심사 대기 컷):** 접수 직후 금융·마켓 데이터가 함께 수집되고 AI 심사 에이전트가 검토를 시작.
3. **Step 3 (`/` 심사자 대시보드 · 5초):** 승인 대기 최상단에 접수된 `Bucheon Toy Land` 건을 확인하고 클릭.
4. **Step 4-1 (`Summary` · 5초):** 요약 화면에 `Refer to officer`가 표시됨 — 금융 지표는 훌륭해 보이는데 왜 보류되었는지 확인.
5. **Step 4-2 (`Cash flow` 상단 3초 · 하단 6초):** `Monthly cash flow`·`Settlement reconciliation`(`100%` 대사)·`Metric signals`(`DSCR 4.16`, 현금 여유 `28.1일`)만 보면 겉보기엔 매우 우량한 셀러로 보임.
6. **Step 4-3 (`Marketplace` 탭 · 6초 — 숨은 위험 증거):** `Marketplace` 탭을 열면 평점 `4.69`·반품률 `1.74%` 뒤에 숨어 있던 **최근 90일 주문 취소율 `13.06%`**(기준 `8%` 초과)와 플랫폼별 취소율 급증이 드러남.
7. **Step 5-1 (`Policy decision` · 6초 — 핵심 반전, 2컷 분할):**
   - 컷 A: `Bank and tax records only`에서는 `Eligible` · `$5,000`(금융 데이터만 봤다면 그대로 승인했을 우량 수치).
   - 컷 B: 하지만 마켓 데이터가 반영되자 `R111`(최근 90일 주문 취소율 `13.06%` > `8%`)이 발동해 **`Refer to officer`**로 즉시 하향 전환.
8. **Step 5-2 (`Agent opinion` · 5초):** AI 에이전트가 안정적인 금융 수치와 상반되는 주문 취소율 급증 위험 및 확인 사항을 정리해 심사관에게 전달.
9. **Step 6 (`Officer decision` · `Decline` 제출 + `Declined` 배지 확인):** 심사관이 숨은 위험 근거를 확인한 뒤 `Decline`과 사유(`Decline - Order cancellation rate spike (R111, 13.06% vs 8% threshold)`)를 입력해 거절 확정 — 데이터는 AI와 정책이 드러내고 최종 거절 결정은 심사관이 내림.
10. **Step 7 (`/apply/<APP_ID>?applicant_id=seller-toyland-26` · 5초):** 고객 신청 화면 `4 Result`에도 `Declined` 결과가 즉시 반영되며, 금융 데이터만으로 놓칠 뻔한 부실 위험을 사전에 차단했음을 마무리.

## 6. 구현 시 확정할 사항 (What's left to the builder)

- 실제 콘솔 로그인 정보(`azd env` 또는 기존 인증 방법) 및 라이브 URL 확인 후, `Mapo Snack Box` 때 검증된 Playwright 녹화 패턴(로그인 사전 완료·쿠키 주입 → 녹화 시작 → Step 2 이후 백그라운드 폴링으로 `Awaiting officer` 대기 → Step 3\~7 이어서 녹화·병합) 적용.
- 녹화된 `toyland-loan-e2e-recording.mp4`의 실제 화면 수치(소수점 표기·플랫폼별 취소율)와 0.1초 단위 전환 타임코드를 실측해 `.srt`와 `toyland-loan-e2e-subtitles.md`에 반영.
- 완성된 `toyland-loan-e2e-recording-ko-sub.mp4`에서 `Cash flow`, `Marketplace`, `Policy decision` (`Eligible`→`Refer`, `R111`), `Officer decision` (`Declined`), 고객 `4 Result` (`Declined`) 프레임을 추출해 시각 QA 수행.
