# Clip 05 · 동의 만료와 원천 데이터 삭제 증명

공통 환경 점검·로그인·브라우저 설정은 [공통 사전 준비](README.md#공통-사전-준비)를 먼저 마칩니다.

## 1. 클립 개요

| 항목 | 내용 |
|---|---|
| 클립 ID | `clip-05` (보너스 · 거버넌스) |
| 대상 건 | Clip 01에서 생성한 `seller-snackbox-22` 라이브 건 **또는** 별도 버리는 신청 건(`seller-bakery-20` 권장) / 대체 사전 증명 **P** (`app-20261203-1ff177`, `/consents/4180fe4c2cb54a95817681ec38072a2d/proof`) |
| 설계 근거 | [ADR-009: 원천 데이터 삭제 + 판단 기록 보존](../../adr/ADR-009-deletion-vs-explainability.md) |
| 핵심 흐름 | `#tab-consent-tab` (`Consent & data`) → `Active` 행 `Expire now (demo)` 클릭 → 약 13초 대기(`[편집 컷]`) → `Deletion proof` 링크 → `/consents/<ID>/proof`의 `Complete`, `Deleted items` (`Verified`), `sha256` 인벤토리, `Retained items` 확인 |
| 실행 방식 | 라이브 동의 만료 트리거 후 삭제 증명 확인 (또는 사전 증명 **P** 조회) |
| 상태 소모 여부 | **대상 건의 원천 데이터 영구 삭제** (반드시 버리는 신청 건이나 Clip 01 라이브 건에만 사용) |

## 2. 사전 조건 체크리스트

- [ ] 콘솔 `/login`에 `demo.officer`로 로그인 완료 및 기본 **English** 화면 유지.
- [ ] 동의 만료를 실행할 **안전한 대상 ID**를 확정함(Clip 01에서 새로 만든 `seller-snackbox-22` 건 또는 별도로 새로 신청한 `seller-bakery-20` 건).
- [ ] 대상 `/applications/<대상 ID>`의 `#tab-consent-tab` (`Consent & data`) 탭에 상태 `Active` 동의와 `Expire now (demo)` 버튼이 있는지 확인함.
- [ ] **절대 금지 1:** **`L1`·`A1` 대출 건에서는 `Expire now (demo)`를 절대 실행하지 않음** (원천 데이터가 삭제되어 사후 재생 불가).
- [ ] **절대 금지 2:** **고객 콘솔 `Consent management` 메뉴의 동의 철회는 사용하지 않음** (신청이 `Closed (revoked)`로 종료됨).
- [ ] 지연·미완료 시 대체할 사전 증명 **P** (`/consents/4180fe4c2cb54a95817681ec38072a2d/proof`) 접속 가능 여부를 확인함.

## 3. 녹화 시작 상태

- **시작 URL:** `/applications/<대상 ID>` 접속 후 `#tab-consent-tab` (`Consent & data`) 탭을 열어 둔 상태.
- **초기 화면:** `Consent` 표에 `Active` 상태 동의 행과 우측 `Expire now (demo)` 버튼이 보이는 상태.

## 4. 단계별 녹화 절차

| 단계 | 동작 및 대상 UI (영어 원문 · 셀렉터) | 화면 포커스 (카메라에 잡을 내용) | 정지 / 컷 |
|---|---|---|---|
| 1 | `/applications/<대상 ID>`의 `#tab-consent-tab` (`Consent & data`) 탭 유지 | `Consent` 표의 `Consent ID`, `Scopes` 4종, `Status` (`Active`), `Expire now (demo)` 버튼 | 2\~3초 정지 |
| 2 | `Active` 행의 `Expire now (demo)` 버튼(`form[action$="/expire_now"] button[type="submit"]`) 클릭 | 만료 요청 접수 화면(`Back to application details` 링크 포함, 자동 리다이렉트 없음) 확인 | 2초 정지 |
| 3 | `Back to application details` 클릭(또는 `/applications/<대상 ID>`의 `#tab-consent-tab` 복귀) 후 삭제 증명 완료까지 대기 (약 13초, 2026-12-03 실측) | `Consent & data` 탭을 새로고침해 `Deletion proof` 링크(`a[href^="/consents/"]`)가 생성되고 `(incomplete)`가 사라질 때까지 대기 | **`[편집 컷]`** (약 13초 대기 구간 삭제, 전후 1\~2초 여유) |
| 4 | `Consent` 표에서 `Deletion proof` 링크(`a[href^="/consents/"]`) 클릭 | `/consents/<ID>/proof` 화면 진입: 상단 `Deletion proof <ID>` 제목과 초록색 **`Complete`** 배지, 메타 정보(`Reason`, `Deleted at`, `Event: Published`) | 3초 정지 |
| 5 | `Deleted items` 표로 스크롤 | 원천 Blob 컨테이너·동의 레지스트리·Foundry 리소스 등 항목별 삭제 결과와 **`Verified`** 검증 열 | 3초 정지 |
| 6 | `Source data inventory before deletion` 표로 스크롤 | 삭제 직전 원천 파일 목록, 바이트 크기, 전체 및 파일별 **`sha256`** 해시 목록 | 3초 정지 |
| 7 | `Retained items` 섹션으로 스크롤 | 원천 파일은 지웠지만 설명 요구권·감사를 위해 보존된 파생 지표·근거 ID(`application_record` 등) 목록 | 3초 정지 후 녹화 종료 |

## 5. 화면 검증 체크포인트

녹화 직후 영상을 재생해 아래 항목이 또렷하게 잡혔는지 확인합니다.

- [ ] `Consent & data` 탭에서 `Active` 동의의 `Expire now (demo)` 버튼을 누르는 장면이 보임.
- [ ] 약 13초 대기 구간에 편집 컷 경계(전후 1\~2초 정지)가 확보됨.
- [ ] `/consents/<ID>/proof` 상단에 `Deletion proof <ID>`와 **`Complete`** 배지가 선명함.
- [ ] `Deleted items` 표의 **`Verified`** 상태, `Source data inventory before deletion`의 **`sha256`** 해시, `Retained items` 목록이 모두 또렷함.

## 6. 녹화 후 정리 및 주의사항

- `Expire now (demo)`를 실행한 신청 건은 원천 데이터가 삭제되므로 이후 사후 재생이나 원천 데이터 복원 시연에 쓸 수 없습니다.
- **절대 금지 재확인:** **`L1`·`A1` 대출 건에서는 `Expire now (demo)`를 절대 실행하지 않습니다.** 또한 **고객 콘솔 `Consent management`의 동의 철회는 사용하지 않습니다.**
- Clip 01에서 만든 건을 이 클립에 썼다면, Clip 01 자체의 녹화가 완전히 끝난 뒤 실행했는지 확인합니다.

## 7. 막힐 때 대체 경로

- **`Expire now (demo)` 후 `Deletion proof` 링크가 늦게 뜨거나 `Incomplete` 상태로 남을 때:**
  - 검증 실패 항목은 백그라운드 타이머(`repair_consent_deletions`)가 5분 주기로 재시도합니다. 기다리지 않고 사전 삭제 증명 **P** (`/consents/4180fe4c2cb54a95817681ec38072a2d/proof`, `app-20261203-1ff177`, `seller-bakery-20`)를 열어 4\~7단계를 촬영합니다([fallback 사전 준비 건](../fallback.md#사전-준비-건-usd)).
- **새 버리는 신청 건이 필요할 때:** `/apply?applicant_id=seller-bakery-20`에서 필수 체크박스 3개(`auto_adjust` 미체크), `5000`·`6`으로 새 신청을 만들어 사용합니다([fallback 새로 만드는 방법](../fallback.md#새로-만드는-방법)).
