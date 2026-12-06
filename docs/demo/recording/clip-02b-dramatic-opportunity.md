# Clip 02b (선택) · 더 극적인 기회 장면과 사람 결정 관문 (`Reason` 필수 검증)

공통 환경 점검·로그인·브라우저 설정은 [공통 사전 준비](README.md#공통-사전-준비)를 먼저 마칩니다.

## 1. 클립 개요

| 항목 | 내용 |
|---|---|
| 클립 ID | `clip-02b` (선택 클립) |
| 대상 셀러 | `seller-teahouse-24` (Boseong Tea House, 사전 건 **O3** `app-20261203-27598c`) |
| 정책·규칙 근거 | `usd-v2` (`src/policy/rulesets/usd-v2.yaml`), `tests/mockapis/test_usd_scenes.py` |
| 판정 변화 | 은행·세무만: **Ineligible** (`R004`, `tax_bank_match_ratio < 0.5`) → 마켓·정산 반영: **Refer to officer** (`S005` 정산 원장이 신고 누락 매출 확인, 한도 `$5,000`) |
| 실행 방식 | 사전 준비 건 O3 조회 + 빈 `Reason` 에러 시연 + 사유 입력 후 승인 |
| 상태 소모 여부 | **결정 1회 소모** (승인 완료 후 재촬영이 필요하면 같은 셀러로 새로 신청) |

## 2. 사전 조건 체크리스트

- [ ] 콘솔 `/login` 로그인 완료 및 기본 **English** 화면 유지.
- [ ] `/applications/app-20261203-27598c`가 아직 **`Awaiting officer`** 상태이고 `Officer decision` 폼이 활성인지 확인.
- [ ] 이미 결정되었거나 7일 자동 종료(`Closed undecided`) 상태라면 `/apply?applicant_id=seller-teahouse-24`에서 필수 체크박스 3개(`input.consent`)만 켜고(**`#auto-adjust-consent input[name="auto_adjust"]`는 반드시 끄기**), `5000`·`6`으로 새로 신청해 `Awaiting officer` 상태가 될 때까지 준비.

## 3. 녹화 시작 상태

- **시작 URL:** `/applications/app-20261203-27598c` (또는 새로 생성한 `seller-teahouse-24` 신청 URL)
- **초기 화면:** 상단 배지 `Awaiting officer`, `Applicant` **Boseong Tea House**가 보이는 화면.

## 4. 단계별 녹화 절차

| 단계 | 동작 및 대상 UI (영어 원문 · 셀렉터) | 화면 포커스 (카메라에 잡을 내용) | 정지 / 컷 |
|---|---|---|---|
| 1 | `#tab-policy-tab` (`Policy decision`) 탭 클릭 | `Bank and tax records only` **Ineligible** → `With settlement and marketplace data` **Refer to officer** · 한도 **$5,000** 전환 강조 | 3\~4초 정지 |
| 2 | `Why the decision changed`와 `Seller data substitutions` 표로 스크롤 | **R004** (세무 신고 매출이 은행 매출의 절반 미만)를 **S005** (정산 원장이 신고 누락 매출을 확인)가 완화하여 거절 대신 심사역 검토로 올리고 한도를 `$5,000`으로 제한한 설명 | 3\~4초 정지 |
| 3 | `#tab-decision-tab` (`Officer decision`) 탭 클릭 | `Decision` 라디오 `Approve` 선택, `Approved amount (USD)`(`input[name="amount_usd"]`)에 `5000` 확인, `Reason`(`textarea[name="reason"]`)은 **비워 둠** | 2초 정지 |
| 4 | **`Reason` 필수 검증 시연 (실패 에러 노출):** 빈 사유 그대로 `Send decision` 버튼 1회 클릭 | 콘솔 에러 배너(`p.error[role="alert"]`, `Enter a reason. (reason_required)`)가 화면에 표시됨을 확인 (빈 사유 제출은 1회용 결정을 소모하지 않음) | 2\~3초 정지 |
| 5 | `textarea[name="reason"]` 클릭 후 사유 한 줄 입력 | 예: `Settlement ledger verifies under-reported tax revenue (S005); approving within $5,000 cap.` | 1\~2초 정지 |
| 6 | `Send decision` 버튼 재클릭 | 큐 접수 안내 후 상세 화면으로 돌아와 상태가 **Approved** (`$5,000`)로 반영되고, 입력한 사유가 `Officer decision` 기록에 남은 모습 확인 | 3초 정지 후 녹화 종료 |

## 5. 화면 검증 체크포인트

- [ ] `Policy decision` 탭에서 `Ineligible` (`R004`) → `Refer to officer` (`S005`, 한도 `$5,000`) 극적 전환이 잡힘.
- [ ] `Officer decision`에서 `Reason`을 비우고 제출했을 때 `p.error[role="alert"]` (`Enter a reason.`) 검증 에러가 선명히 노출됨.
- [ ] 사유 입력 후 재제출 시 정상 승인 접수되어 **Approved** 상태와 입력 사유가 화면에 표시됨.

## 6. 녹화 후 정리 및 주의사항

- 이 클립은 **O3의 1회용 결정 기회를 소모**합니다. 녹화를 다시 찍어야 하면 `/apply?applicant_id=seller-teahouse-24`에서 필수 체크박스 3개만 켜고(`auto_adjust` 체크박스는 **꺼 둔 채**) `5000`·`6`으로 새 건을 만든 뒤, `Policy decision` 탭에서 `R004` → `S005`를 확인하고 촬영합니다.
- 2분 라이브 대본([demo-script](../demo-script.md))을 추후 함께 쓸 예정이라면, O3를 소모한 뒤 새 ID를 [fallback](../fallback.md#사전-준비-건-usd) 표에 갱신해 둡니다.

## 7. 막힐 때 대체 경로

- **O3가 이미 결정되었거나 409("application is not awaiting an officer decision")가 뜰 때:**
  - `seller-teahouse-24`로 신규 신청해 60초 뒤 같은 판정 건을 받아 촬영합니다(결정론적 판정 보장).
  - 신규 접수가 닫혀 있어 새로 만들 수 없다면, 사람 결정 관문(`Reason` 필수) 시연만 별도로 보여 줄 때 **R3** (`app-20261203-ec79d8`, `seller-golfgear-28`)에서 `Decline` + `Reason` 입력으로 대체할 수 있습니다([fallback](../fallback.md#사전-준비-건-usd)).
