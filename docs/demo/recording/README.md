# 개별 영상 녹화 가이드 (Modular Demo Recording Guides)

2분 라이브 발표 제한 없이 **시나리오별로 하나씩 끊어서 별도 영상으로 녹화**하기 위한 화면 녹화·편집 절차 허브입니다. 이 가이드 세트는 화면 녹화와 컷 편집에 집중하며, 영어 내레이션 음성은 개별 영상 길이가 확정된 뒤 별도 단계에서 입힙니다. 2분 일체형 라이브 발표 대본은 [demo-script](../demo-script.md), 사전 준비 건 ID와 장애 대응표는 [fallback](../fallback.md)을 그대로 유지합니다.

- **콘솔 기준:** USD 전용·영어 기본([ADR-012](../../adr/ADR-012-usd-only-english-i18n.md)). 모든 화면·탭·버튼 이름은 콘솔 템플릿(`src/console/templates/`)의 영어 원문 기준입니다.
- **결정론적 판정 기준:** 모든 클립의 정책 판정은 `usd-v2`(`src/policy/rulesets/usd-v2.yaml`)와 `tests/mockapis/test_usd_scenes.py`로 고정돼 있어, 같은 셀러로 새로 신청해도 동일한 판정과 규칙 코드가 재현됩니다.
- **사용 방식:** 녹화하려는 클립 문서 1개만 열어 수동 녹화하거나 `ui-demo` 스킬의 입력으로 바로 사용합니다.

## 전체 클립 맵

| 클립 | 문서 | 대상 셀러 | 실행 방식 | 예상 녹화(대기 포함) / 편집 후 감각 | 상태 소모 여부 |
|---|---|---|---|---|---|
| Clip 01 | [첫 장면 + 라이브 신청·기회 대조·승인](clip-01-live-apply-opportunity.md) | `seller-snackbox-22` (Mapo Snack Box) | 라이브 신규 신청 → 대조(R103→S003) → 승인 | 약 2분(심사 60초 컷) / 45\~60초 | 신규 건 생성·승인 |
| Clip 02 | [숨은 위험 탐지](clip-02-hidden-risk.md) | `seller-vitamin-27` (Ilsan Vitamin House, R2) | 사전 건 조회(Eligible→Refer R108·R112 + 근거 거래) | 약 40초 / 30\~40초 | 소모 안 함 (조회 전용) |
| Clip 02b (선택) | [더 극적인 기회 장면 + 사람 결정 관문](clip-02b-dramatic-opportunity.md) | `seller-teahouse-24` (Boseong Tea House, O3) | 사전 건 O3 조회 + 빈 `Reason` 에러 시연 + 승인 | 약 1분 / 40\~50초 | **결정 1회 소모** |
| Clip 03 | [사후 감시(26주 재생)와 추심 승인](clip-03-postloan-collections-approval.md) | `seller-dailylook-01` (Seongsu Daily Look, L1 새로 생성) | 26주 재생 → 4·5·7주 경보 → 9주 `Keep current schedule` → 3회차 미납 추심 승인 | 약 4\~5분(대기 컷) / 70\~90초 | **결정 1회 소모** |
| Clip 04 | [에이전트 자동 발송](clip-04-agent-auto-send.md) | `seller-petcare-16` (Bundang Pet Care Shop, A1 기존 건) | 사전 완료 건 A1 조회(`Alerts` `0` + `Sent by agent (auto, pre-approved script)`) | 약 40초 / 30\~40초 | 소모 안 함 (조회 전용) |
| Clip 05 (보너스) | [동의 만료와 원천 데이터 삭제 증명](clip-05-consent-expiry-deletion.md) | Clip 01 라이브 건 또는 `seller-bakery-20` (대체 P) | `Expire now (demo)` → 약 13초 컷 → `Deletion proof` `Complete` 확인 | 약 1분(13초 컷) / 35\~45초 | **원천 삭제 (L1·A1 금지)** |

### 확장 E2E 녹화·자막 세트 (`Mapo Snack Box` · `Bucheon Toy Land`)

- [Mapo Snack Box E2E 녹화 가이드](snackbox-loan-e2e-recording.md) — 기회 구제(`R103`→`S003`, `Refer`→`Eligible` → `Approved`): 신청(`/apply`) → 대기 → 대시보드 → `Summary`·`Cash flow`·`Policy decision`·`Agent opinion` → `Officer decision` 승인 → 고객 `4 Result` 확인 7단계 절차서
- [Mapo Snack Box 한글·영문 자막 및 영어 나레이션 대본](snackbox-loan-e2e-subtitles.md) — 심사관 대상 14컷 타임코드·한글 자막·영어 나레이션 원고(`en-US-AvaMultilingualNeural`, `AAC 48kHz stereo`) 및 하단 전용 자막 바(`1440×1010`) 규격
- [Bucheon Toy Land E2E 녹화 가이드](toyland-loan-e2e-recording.md) — 숨은 위험 차단(`Eligible`→`Refer`, `R111` 주문 취소율 급증 → `Declined`): `Marketplace seller` 탭을 포함해 겉보기 우량 셀러의 마켓 리스크를 포착하고 거절하는 대칭 7단계 절차서
- [Bucheon Toy Land 한글·영문 자막 및 영어 나레이션 대본](toyland-loan-e2e-subtitles.md) — 심사관 대상 22컷 타임코드·한글 자막·영어 나레이션 원고(`Summary`·`Cash flow`·`Agent opinion` 하단 스크롤 포함, `en-US-AvaMultilingualNeural`) 및 하단 전용 자막 바(`1440×1010`) 규격

## 공통 사전 준비

녹화 세션을 시작하기 전에 아래 항목을 **1회** 점검합니다. 세부 Azure CLI 명령과 복구 절차는 [demo-script의 T-1일·T-30분 점검](../demo-script.md#사전-준비)을 따릅니다.

### 1. 인프라·플래그·네트워크 확인
1. **App Gateway 상태:** `agw-amalend`가 `Running`인지 확인합니다. 테넌트 비용 자동화가 밤마다 멈추고 2026-12-20부터는 데모 사이 일부러 멈춰 두므로, 보통 `python -m ops smoke`(4번)가 시작합니다(6\~10분; [T-1일 1번](../demo-script.md#t-1일-전날)). 녹화를 마치면 다시 멈춥니다([데모 뒤](../demo-script.md#데모-뒤)).
2. **신규 USD 접수 열림:** `USD_ORIGINATION_ENABLED`가 `true`인지 확인합니다. 닫혀 있으면 `/apply`의 `Apply` 버튼이 비활성화되고 신규 신청(Clip 01·03·재생성)이 불가합니다([T-1일 2번](../demo-script.md#t-1일-전날)).
3. **WAF 진입:** `python -m ops waf ip-filter status`로 IP 규칙 상태를 봅니다. `Disabled`(데모 비밀번호 모드)면 IP 작업이 필요 없고, `Enabled`면 녹화 PC의 공인 IP가 `allowOperatorOnly`에 포함돼 있는지 확인하고 필요 시 임시 추가합니다([T-1일 3번](../demo-script.md#t-1일-전날), [T-30분 2번](../demo-script.md#t-30분)).
4. **서비스·장애 주입 점검:** `python -m ops smoke`가 통과하고, `python -m ops fault status`가 `source: off`, `policy: off`인지 확인합니다(`source`가 `flaky`면 Clip 03 사후 재생이 실패합니다).

### 2. 콘솔 로그인 (녹화 시작 전 완료)
1. `azd env get-value CONSOLE_URL`로 콘솔 주소를 확인하고 `/login`을 엽니다.
2. `User ID`는 `demo.officer`, `Password`는 `azd env get-value CONSOLE_DEMO_PASSWORD` 값을 화면 밖에서 붙여 넣어 로그인합니다.
3. **비밀번호·로그인 화면은 녹화에 포함하지 않습니다.** 로그인 세션은 심사역 콘솔(`/`, `/applications`, `/loans`)과 고객 콘솔(`/apply`, `/borrower`)에서 공통으로 유지됩니다.
4. 화면 언어는 기본 **English** 상태를 유지합니다(`?lang=ko` 전환 금지).

### 3. 녹화 브라우저 권장 설정 (`ui-demo`·수동 공통)
- **해상도/뷰포트:** 16:9 비율(`1440×900` 또는 `1280×720`), 브라우저 확대 배율 `100%`.
- **화면 정리:** 북마크바·확장 프로그램 아이콘·개발자 도구·OS 알림 숨김.
- **포커스 및 정지 시간:** 나중에 영어 내레이션을 얹기 편하도록 핵심 표·배지·규칙 코드를 보여 줄 때는 스크롤을 멈추고 **2\~4초** 정지합니다. 클릭 전 커서를 대상 버튼 위에 0.3\~0.5초 머물게 하면 시청자가 시선을 따라가기 쉽습니다.

## 공통 안전·상태 관리 규칙

- **신규 신청 공통 입력 규칙:** 모든 신규 신청은 `/apply?applicant_id=<셀러 ID>`에서 `Consent to data use`의 **필수 체크박스 3개(`input.consent`)만 켜고**, `Loan terms` 아래 선택 체크박스 **`#auto-adjust-consent input[name="auto_adjust"]`("Optional: let us adjust my repayment schedule automatically")는 반드시 꺼 둔 채** `Requested amount` `5000`·`Loan term` `6`으로 `#apply-submit` (`Apply`)을 누릅니다(`src/console/templates/apply.html`). `auto_adjust`를 켜면 Clip 03의 9주차 고객 응답 멈춤 대신 자동 상환 조정이 발동해 시나리오가 달라집니다.
- **`L1`·`A1`에 `Expire now (demo)` 절대 금지:** 동의가 만료되면 원천 데이터가 삭제되어 사후 재생을 시작·재개할 수 없습니다. Clip 05는 Clip 01 라이브 건이나 별도 버리는 신청(`seller-bakery-20`)에만 실행합니다.
- **고객 콘솔 `Consent management` 동의 철회 사용 금지:** 고객 콘솔에서 철회하면 신청이 `Closed (revoked)`로 종료됩니다. 동의 만료 시연은 심사역 콘솔 `Consent & data` 탭의 `Expire now (demo)`만 사용합니다.
- **APIM 토큰 한도 경합 금지:** `L1`·`A1` 생성 및 26주 재생 전후에는 `ops eval`, `ops gateway probe` 등 같은 APIM 분당 토큰 한도를 쓰는 작업을 돌리지 않습니다(추심 에이전트가 폴백 초안으로 떨어지는 원인).
- **공정 추심 연락 시각(`08:00\~21:00 KST`):** 이 시각 밖에서는 승인한 추심 문구가 `Deferred (Outside contact hours)`로 기록되며, `A1` 재생성 시 자동 발송도 보류될 수 있습니다. Clip 03 추심 승인 확인과 `A1` 재생성은 가급적 `08:00\~21:00 KST` 안에 수행합니다.
- **미결 신청 7일 자동 종료:** `Awaiting officer` 상태로 7일(168시간)이 지난 사전 건(`O3`·`R1`·`R2`·`R3`)은 `Closed undecided`로 닫혀 결정할 수 없습니다. 7일이 지났으면 [fallback의 새로 만드는 방법](../fallback.md#새로-만드는-방법)대로 같은 셀러로 다시 생성합니다.

## 공통 편집 컷 원칙

- 각 클립 문서에서 **`[편집 컷]`** 으로 표시한 구간(예: Clip 01 라이브 심사 대기 약 60초, Clip 03 26주 재생 대기 구간, Clip 05 삭제 증명 생성 약 13초)은 녹화를 끄지 않고 연속 촬영한 뒤 편집에서 잘라내거나, 대기 시작 직전과 완료 직후로 나눠 찍어 이어 붙입니다.
- 컷 경계 앞뒤로는 **1\~2초 정지 여유**를 두어 영상이 급하게 끊기지 않고 영어 내레이션 전환 숨을 넣을 수 있게 합니다.
- 자동 새로고침 배너(`Auto-refresh`, `Replay in progress`)가 길게 반복되는 프레임은 최대 1\~2초만 남기고 결과 상태가 뜬 화면으로 넘깁니다.
