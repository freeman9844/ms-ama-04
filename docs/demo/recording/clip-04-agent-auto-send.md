# Clip 04 · 에이전트 자동 발송 (상환 곤란 신호 없음)

공통 환경 점검·로그인·브라우저 설정은 [공통 사전 준비](README.md#공통-사전-준비)를 먼저 마칩니다.

## 1. 클립 개요

| 항목 | 내용 |
|---|---|
| 클립 ID | `clip-04` (메인 4) |
| 대상 셀러 | `seller-petcare-16` (Bundang Pet Care Shop, 사전 건 **A1** `app-20261203-3af8e2` 그대로 사용) |
| 시나리오 근거 | `src/mockapis/postloan.py` (`missed_debit`: 자동이체 동의 만료로 1회차만 미납, 5영업일 뒤 재출금, 위험·상환 곤란 신호 없음) |
| 핵심 대조 포인트 | `Alerts` `0` + 첫 미납 1건만 발생 → 심사역 대기 없이 에이전트가 **`Sent by agent (auto, pre-approved script)`** 로 직접 발송 (`Delivery result: Sent`, 결정 폼 없음) |
| 실행 방식 | 기존 완료 건 **A1** 조회 전용 촬영 |
| 상태 소모 여부 | **소모 안 함 (조회 전용, 반복 촬영 가능)** |

## 2. 사전 조건 체크리스트

- [ ] 콘솔 `/login`에 `demo.officer`로 로그인 완료 및 기본 **English** 화면 유지.
- [ ] `/loans/app-20261203-3af8e2` 접속 시 상단에 `Loan repaid` 배지와 `Alerts` `0`이 보이는지 확인함.
- [ ] 아래로 스크롤해 `Collections proposal` 카드에 `Sent by agent (auto, pre-approved script)` 배지와 `Delivery result: Sent`가 정상 표시되는지 확인함.
- [ ] **안전 확인:** 이 건(**A1**)에서는 절대 `Expire now (demo)`를 누르지 않으며, 조회만 수행함.

## 3. 녹화 시작 상태

- **시작 URL:** `/loans/app-20261203-3af8e2`
- **초기 화면:** `app-20261203-3af8e2` 제목, `Loan repaid` 배지, 상단 KPI 4개(`Replay progress` `26/26 weeks`, `Alerts` `0`)와 신청인 **Bundang Pet Care Shop** 정보가 보이는 최상단 상태.

## 4. 단계별 녹화 절차

| 단계 | 동작 및 대상 UI (영어 원문 · 셀렉터) | 화면 포커스 (카메라에 잡을 내용) | 정지 / 컷 |
|---|---|---|---|
| 1 | `/loans/app-20261203-3af8e2` 최상단 유지 | `app-20261203-3af8e2`, `Loan repaid` 배지, KPI 카드 중 **`Alerts` `0`** 과 `Replay progress` `26/26 weeks`, 신청인 `Bundang Pet Care Shop` | 2\~3초 정지 |
| 2 | `Repayment ledger` 섹션으로 스크롤 | 표 상단 안내문("The agent sends a pre-approved reminder on its own only for a first missed installment without hardship signals. Every other message waits for officer approval.") | 3초 정지 |
| 3 | `Repayment ledger` 표의 1회차 행 포커스 | 1회차에 `Collections case` 링크가 열렸다가 이후 납부되어 `Outstanding balance`가 `$0`인 점(자동이체 동의 만료로 1회차만 빠진 흐름) | 2\~3초 정지 |
| 4 | 1회차 케이스의 `Collections proposal` 카드로 스크롤 (또는 `Collections case` 링크 클릭) | **`Sent by agent (auto, pre-approved script)`** 초록 배지, `Policy check results` 항목이 모두 ✔인 상태, **`Delivery result: Sent`** | 3\~4초 정지 |
| 5 | `Collections proposal` 카드 하단까지 천천히 스크롤 | 실제 발송된 사전 승인 안내 문구와 **심사역 결정 폼(`Collections proposal decision`)이 존재하지 않음**을 보여 줌 (Clip 03의 `Awaiting officer approval`과 대조) | 3초 정지 후 녹화 종료 |

## 5. 화면 검증 체크포인트

녹화 직후 영상을 재생해 아래 항목이 또렷하게 잡혔는지 확인합니다.

- [ ] 상단 KPI에서 `Alerts`가 `0`이고 `Loan repaid` 상태인 점이 보임.
- [ ] `Repayment ledger` 상단 정책 안내문과 1회차 `Collections case` 열림·`$0` 잔액이 보임.
- [ ] `Collections proposal` 카드에 `Sent by agent (auto, pre-approved script)` 배지가 또렷함.
- [ ] `Policy check results`의 모든 항목이 ✔이고 `Delivery result: Sent` 및 발송 문구가 화면에 잡힘.
- [ ] 카드 하단에 심사역 결정 폼이 없다는 점이 확인됨.

## 6. 녹화 후 정리 및 주의사항

- **A1** (`app-20261203-3af8e2`)은 조회 전용이므로 녹화 후 별도 정리 없이 반복 촬영할 수 있습니다.
- **절대 금지:** `A1`과 연결된 신청 상세에서 `Expire now (demo)`를 실행하지 않습니다.
- `Loan repaid` 상태 대출은 새 재생을 시작할 수 없으므로(`Replay 26 post-loan weeks` 비활성), 재생 버튼 클릭을 시도하지 않습니다.

## 7. 막힐 때 대체 경로

- **`app-20261203-3af8e2`를 열 수 없거나 `Sent by agent (auto, pre-approved script)` 상태가 아닐 때:**
  - `08:00\~21:00 KST` 안에 `/apply?applicant_id=seller-petcare-16`에서 필수 체크박스 3개(`auto_adjust` 미체크), `5000`·`6`으로 새로 신청 → 승인 → `/loans/<새 ID>`에서 `Replay 26 post-loan weeks`를 끝까지 실행해 새 `A1`을 만듭니다([fallback 새로 만드는 방법](../fallback.md#새로-만드는-방법)).
  - 새로 만든 건에 `Awaiting officer approval`과 `Fallback draft (agent unavailable)` 또는 `Blocked by the send-time check`가 떴다면 결정하지 말고 APIM 부하·연락 가능 시각(`08:00\~21:00 KST`)을 확인한 뒤 다시 생성합니다.
- **세부 장애 코드별 대응:** [fallback 장애 유형별 감지와 대응](../fallback.md#장애-유형별-감지와-대응)을 따릅니다.
