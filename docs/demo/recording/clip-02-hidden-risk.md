# Clip 02 · 숨은 위험 탐지 (은행 적격 → 마켓 반영 시 심사역 검토)

공통 환경 점검·로그인·브라우저 설정은 [공통 사전 준비](README.md#공통-사전-준비)를 먼저 마칩니다.

## 1. 클립 개요

| 항목 | 내용 |
|---|---|
| 클립 ID | `clip-02` (메인 2) |
| 대상 셀러 | `seller-vitamin-27` (Ilsan Vitamin House, 사전 건 **R2** `app-20261203-b91f8b`) |
| 정책·규칙 근거 | `usd-v2` (`src/policy/rulesets/usd-v2.yaml`), `tests/mockapis/test_usd_scenes.py` |
| 판정 변화 | 은행·세무만: **Eligible** → 마켓·정산 반영: **Refer to officer** (`R108` 정산 대사율 `< 0.9`, `R112` 선정산 양도 의심 건수 `> 0`) |
| 실행 방식 | 사전 준비 건 조회 전용 (필요 시 `/apply?applicant_id=seller-vitamin-27`으로 동일 판정 신규 생성 가능) |
| 상태 소모 여부 | **소모 안 함** (`Officer decision`에서 결정하지 않고 보기만 함) |

## 2. 사전 조건 체크리스트

- [ ] 콘솔 `/login` 로그인 완료 및 기본 **English** 화면 유지.
- [ ] `/applications/app-20261203-b91f8b`가 열리고 `Policy decision` 탭에 `R108`·`R112`가 표시되는지 사전 확인(7일 자동 종료로 닫혔더라도 조회는 가능하며, 최신 건이 필요하면 새로 신청).
- [ ] `#tab-evidence-tab` (`Evidence transactions`)에 근거 거래 행이 들어 있는지 미리 확인(비어 있을 경우 아래 단계 4의 보조 동선 사용).

## 3. 녹화 시작 상태

- **시작 URL:** `/applications/app-20261203-b91f8b`
- **초기 화면:** 신청 상세 상단(`Ilsan Vitamin House`, 신청 ID)이 보이고, 기본 탭이 `Officer decision`으로 열려 있다면 녹화 시작 직전 `#tab-policy-tab` (`Policy decision`)으로 맞추거나 탭 클릭 동작부터 촬영.

## 4. 단계별 녹화 절차

| 단계 | 동작 및 대상 UI (영어 원문 · 셀렉터) | 화면 포커스 (카메라에 잡을 내용) | 정지 / 컷 |
|---|---|---|---|
| 1 | `/applications/app-20261203-b91f8b` 상단 확인 후 `#tab-policy-tab` (`Policy decision`) 탭 클릭 | `Applicant`에 **Ilsan Vitamin House**, `Policy decision` 탭 제목 및 `usd-v2` 버전 표시 | 2초 정지 |
| 2 | 비교 줄과 `Why the decision changed` 영역 포커스 | `Bank and tax records only` **Eligible** → `With settlement and marketplace data` **Refer to officer** 반전 문구 강조 | 3\~4초 정지 |
| 3 | 사유 코드 표(`Code`, `Description`, `Observed`, `Threshold`)로 스크롤 | **R108** ("Settlement deposits do not reconcile", 대사율 0.9 미만)과 **R112** ("Settlements appear sold to an early-payout lender", 선정산 양도 흔적) 관측값·기준값 비교 | 3\~4초 정지 |
| 4 | `#tab-evidence-tab` (`Evidence transactions`) 탭 클릭 | 근거 거래 표(`Transaction ID`, `Date`, `Amount`, `Description`)에서 에이전트·정책이 인용한 근거 거래 ID 행을 천천히 스크롤해 비춤 | 3\~4초 정지 |
| 5 | *(선택 보조 동선)* `#tab-opinion-tab` (`Agent opinion`) 탭 → `Claims and evidence` 표 확인 후 클릭 가능한 `txn_id` 칩 클릭 | 주장·지표·거래 ID가 연결된 `Claims and evidence` 표에서 거래 ID 칩을 눌러 `Evidence transactions`로 점프하는 연결 구조 확인 (`Evidence transactions`가 비어 있으면 이 탭 또는 `#tab-cashflow-tab`의 `Settlement reconciliation` 카드로 대체) | 3초 정지 후 녹화 종료 |

## 5. 화면 검증 체크포인트

- [ ] 셀러명 **Ilsan Vitamin House**와 `Policy decision`의 `usd-v2` 버전이 보임.
- [ ] `Bank and tax records only` **Eligible** → `With settlement and marketplace data` **Refer to officer** 방향 반전이 명확히 잡힘.
- [ ] `R108`(정산 미대사)과 `R112`(선정산 양도 흔적) 사유 코드 및 관측값·기준값이 읽힘.
- [ ] `Evidence transactions` 탭의 근거 거래 ID(또는 보조 동선의 `Claims and evidence` · `Settlement reconciliation` 카드)가 선명히 잡힘.
- [ ] 심사역 결정을 제출하지 않아 R2 건이 소모되지 않았음.

## 6. 녹화 후 정리 및 주의사항

- **결정 금지:** 이 클립은 조회 전용입니다. `Officer decision` 탭에서 `Approve`나 `Decline`을 누르지 않습니다.
- **재생성 시 주의:** 같은 셀러로 새 건을 만들어 찍을 때도 `/apply?applicant_id=seller-vitamin-27`에서 필수 체크박스 3개만 켜고(`auto_adjust` 미체크) `5000`·`6`으로 신청합니다.

## 7. 막힐 때 대체 경로

- **R2 건에 문제가 있을 때 사용할 대체 위험 셀러** ([fallback 사전 준비 건](../fallback.md#사전-준비-건-usd)):
  - **R1** (`app-20261203-fb87d3`, `seller-toyland-26` Bucheon Toy Land): 은행만 `Eligible` → 마켓 반영 시 `Refer to officer` (**R111**, 주문 취소율 `mkt_cancel_rate_90d > 0.08` 8% 초과).
  - **R3** (`app-20261203-ec79d8`, `seller-golfgear-28` Yongin Golf Gear): 은행만 `Eligible` → 마켓 반영 시 `Refer to officer` (**R113**, 광고비 상계 추세 `pg_offset_rate_trend_pp > 3.0` 3%p 이상 증가).
- **`Evidence transactions` 표가 비어 있을 때:** 에이전트 그라운딩 정책상 거래 인용이 강제되지 않아 표가 비어 있을 수 있습니다. 이 경우 `#tab-opinion-tab` (`Agent opinion`)의 `Claims and evidence`와 `#tab-cashflow-tab` (`Cash flow`)의 `Settlement reconciliation` 카드(미대사 입금 내역 `Unmatched`)를 대신 비춥니다.
