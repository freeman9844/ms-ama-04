# 개별 영상 녹화용 데모 가이드 재설계 (Modular Demo Recording Guides)

## 1. 의도와 배경 (Intent & Why)

기존 `docs/demo/demo-script.md`는 발표 덱 11장용 **2분 통합 라이브 대본**으로 설계되어 있어, 모든 장면을 120초 안에 압축해야 했다. 그 결과 라이브 신청 처리(~60초)나 26주 사후 재생처럼 시간이 걸리는 실제 동작을 끝까지 보여 주기 어렵고, 장면마다 브라우저 탭을 오가며 한 번에 이어 찍어야 하는 제약이 있었다.

이번 개편의 목적은 **2분 시간 제한을 없애고**, 각 핵심 시나리오를 **독립된 영상 클립으로 하나씩 끊어 녹화**할 수 있는 전용 가이드를 마련하는 것이다. 화면 녹화를 먼저 깔끔하게 완성한 뒤(예: `ui-demo` 스킬 기반 브라우저 녹화 또는 수동 녹화), 영어 내레이션 음성은 녹화 결과물 길이에 맞춰 별도 단계에서 입힌다.

## 2. 목표 · 비목표 · 실패 기준 (Goals, Non-goals, Anti-goals)

### 목표 (Goals)
- **클립 단위 독립성:** 6개 시나리오(메인 4 + 선택 1 + 동의 만료·삭제 증명 1)를 각각 독립 파일로 분리해, 원하는 클립 하나만 골라 바로 녹화·재녹화할 수 있게 한다.
- **2분 제한 제거 및 편집 친화적 절차:** 라이브 신청(~60초)이나 26주 사후 재생처럼 대기 시간이 긴 구간은 숨기지 않고 절차에 포함하되, **편집 시 잘라낼 구간(컷 포인트)**과 **최종 영상에 남길 화면 포인트**를 명시한다.
- **결정론적 업체·규칙 기준 고정:** 모든 클립은 `usd-v2`(`src/policy/rulesets/usd-v2.yaml`)와 `tests/mockapis/test_usd_scenes.py`로 판정이 고정된 USD 합성 셀러를 사용하며, 화면 라벨은 콘솔 기본 언어인 **영어 원문**(ADR-012)을 기준으로 적는다.
- **녹화 도구(`ui-demo`) 및 수동 녹화 양용:** URL, 클릭·입력 대상(영어 UI 원문 라벨 및 핵심 CSS ID/속성), 대기 완료 신호, 체류 권장 시간, 상태 오염 방지 규칙, 실패 시 대체 건(`fallback.md` 연동)을 빠짐없이 제공한다.
- **기존 라이브 대본 및 문서 테스트 호환:** 기존 `docs/demo/demo-script.md`와 `fallback.md`·`rehearsal-checklist.md`·`rehearsal.md`의 링크·앵커를 깨뜨리지 않고, `pytest tests/docs`를 통과한다.

### 비목표 (Non-goals)
- 영어 내레이션 대본·음성(TTS) 스크립트 작성 (녹화 영상 길이가 확정된 뒤 별도 작업으로 진행).
- 콘솔 코드(`src/console/`), 정책 규칙(`src/policy/`), 인프라(`infra/`) 변경.
- 추가 부가 기능(심사역 AI 채팅, 사전 동의 자동 상환 조정 `aa-v1` 시연, 시스템 대시보드 `/system` 등)용 클립 추가.
- 실제 녹화 파일(`.webm`/`.mp4`) 생성 및 저장소 커밋.

### 실패 기준 (Anti-goals)
- 한 클립을 녹화하려는데 다른 클립 문서를 뒤져야 URL·로그인·주의사항을 알 수 있는 구조.
- `/apply`의 선택 체크박스(`auto_adjust`)를 실수로 켜서 Clip 03(`seller-dailylook-01`)의 9주차 고객 응답 멈춤 시나리오가 깨지는데 가이드가 이를 막지 못하는 경우.
- Clip 05(`Expire now (demo)`)를 사전 대출 `L1`·`A1`에 잘못 실행해 다른 클립 데이터를 망가뜨리는 위험을 경고하지 않는 경우.
- `tests/docs/test_docs.py`의 상대 링크, 앵커, 저장소 경로 존재 여부, 슬래시 표기, `README.md` 200줄 제한 검사를 깨뜨리는 경우.

## 3. 제약 사항 (Constraints)

- **콘솔 환경 기준:** USD 전용·영어 기본([ADR-012](../../adr/ADR-012-usd-only-english-i18n.md)). 모든 신규 신청은 `/apply?applicant_id=<셀러 ID>`에서 **필수 동의 체크박스 3개(`input.consent`)만 켜고**, 선택 체크박스(`auto_adjust`)는 **꺼 둔 채**, 금액 `5000`·기간 `6`으로 `Apply`한다(`src/console/templates/apply.html`).
- **인증·네트워크:** `/login`에서 `demo.officer`와 `CONSOLE_DEMO_PASSWORD`로 로그인한다(비밀번호는 화면·녹화에 노출 금지). WAF `allowOperatorOnly`에 녹화 PC 공인 IP가 허용돼 있어야 하며, `agw-amalend`가 `Running`이고 `USD_ORIGINATION_ENABLED=true`여야 신규 신청이 열린다.
- **시간·상태 제약:**
  - `Awaiting officer` 상태의 신청은 7일(168시간) 후 `Closed undecided`로 자동 종료된다.
  - 결정(`Approve`/`Decline`)과 추심 제안 승인은 건당 **1회성**이다.
  - 08:00\~21:00(KST) 외 시각에는 추심 발송 결과가 `Deferred (Outside contact hours)`로 기록된다(에이전트 자동 발송 `A1` 재생성 시에는 반드시 08:00\~21:00 KST 내 실행).
  - `L1`·`A1` 생성/녹화 전후에는 `ops eval`·`ops gateway probe` 등 APIM 토큰 한도를 공유하는 작업을 돌리지 않는다(추심 에이전트 폴백 방지).
- **문서 허브 테스트(`tests/docs/test_docs.py`):**
  - `REQUIRED_DOCS`에 `docs/demo/demo-script.md`, `docs/demo/fallback.md`, `docs/demo/rehearsal.md`, `docs/demo/rehearsal-checklist.md`가 등록되어 있다.
  - `test_readme_links_every_hub_doc()`는 `docs/` 아래 모든 허브 `.md`가 `README.md`에 링크되어 있는지 검사하며(현재 예외: `capstone.script.md`, `demo-script.md`, `fallback.md`, `rehearsal.md`, `rehearsal-checklist.md`), `README.md`는 200줄 이하를 유지해야 한다.
  - 문서 내 백틱 저장소 경로는 `/` 구분자를 쓰고 실존하는 경로여야 한다.

## 4. 검토한 접근안과 선택 (Approaches)

| 접근안 | 구조 | 장점 | 단점 |
|---|---|---|---|
| **접근안 1 (선택)** | `docs/demo/recording/` 폴더에 공통 `README.md` + 클립별 파일 6개 신설, 기존 `demo-script.md` 보존 | 클립당 파일 1개로 완전 독립(`ui-demo` 입력·재녹화에 최적), 기존 2분 대본과 `fallback.md`·`rehearsal-checklist.md` 링크 100% 보존 | 파일 7개 추가 및 `tests/docs/test_docs.py` 인덱스 검사 추가 필요 |
| 접근안 2 | `docs/demo/recording-guide.md` 단일 파일에 6개 섹션 분리, 기존 `demo-script.md` 보존 | 파일 1개로 전체 스크롤 용이, 테스트 변경 최소 | 6개 클립의 상세 조작·컷·확인 표가 한 파일에 몰려 길어지고 개별 클립 실행 시 섹션 지정 필요 |
| 접근안 3 | 기존 `docs/demo/demo-script.md`를 직접 개편해 6개 독립 클립으로 교체 | 문서 이원화 없음 | 덱 11장용 2분 라이브 대본 상실 및 `rehearsal-checklist.md`와 불일치 발생 |

**선택 결과:** 사용자가 **접근안 1**을 선택했다. 개별 영상을 하나씩 끊어 녹화하는 작업 방식에 가장 잘 맞고, 기존 라이브 대비 문서와 충돌하지 않는다.

## 5. 디렉터리 및 파일 설계

```text
docs/demo/
├── demo-script.md                                # 기존 2분 라이브 대본 유지 (상단에 개별 녹화 가이드 링크 1줄 추가 가능)
├── fallback.md                                   # 기존 유지 (사전 준비 건 ID·장애 대응 원본 참조)
├── rehearsal.md                                  # 기존 유지
├── rehearsal-checklist.md                        # 기존 유지
└── recording/
    ├── README.md                                 # 공통 사전 준비, 녹화 환경 규칙, 전체 6개 클립 인덱스, 공통 편집·안전 규칙
    ├── clip-01-live-apply-opportunity.md         # Clip 01: 첫 장면 + 라이브 신청·기회 대조·승인 (seller-snackbox-22)
    ├── clip-02-hidden-risk.md                    # Clip 02: 숨은 위험 탐지 (seller-vitamin-27 R2 + R1/R3 대체)
    ├── clip-02b-dramatic-opportunity.md          # Clip 02b (선택): 더 극적인 기회 장면 + 사람 결정 관문 (seller-teahouse-24 O3)
    ├── clip-03-postloan-collections-approval.md  # Clip 03: 사후 감시와 추심 승인 (seller-dailylook-01 L1 사전 생성 후 /loans/<ID>부터 녹화)
    ├── clip-04-agent-auto-send.md                # Clip 04: 에이전트 자동 발송 (seller-petcare-16 A1 기존 건)
    └── clip-05-consent-expiry-deletion.md        # Clip 05: 동의 만료와 삭제 증명 (Expire now + Deletion proof / 사전 증명 P)
```

### 문서 테스트(`tests/docs/test_docs.py`) 연동 설계
- `docs/demo/recording/` 하위 문서가 `test_relative_links_resolve`, `test_anchor_links_resolve`, `test_repo_paths_exist`, `test_repo_paths_use_forward_slashes` 검사는 **모두 그대로 적용**받도록 유지한다.
- `test_readme_links_every_hub_doc()`에서 `docs/demo/recording/*.md`는 기존 `docs/demo/*.md`와 동일하게 루트 `README.md` 직접 링크 대상에서 제외하고(발표·녹화 내부 자료), 대신 `test_adr_index_links_every_adr()`와 같은 패턴의 **`test_recording_index_links_every_clip()`** 을 추가해 `docs/demo/recording/README.md`가 모든 `clip-*.md`를 빠짐없이 링크하도록 강제한다.
- `docs/demo/demo-script.md`의 상단 도입부에 `[개별 영상 녹화 가이드](recording/README.md)` 교차 링크를 1줄 추가해 탐색 경로를 연결한다(기존 앵커·구조는 변경하지 않는다).

## 6. 공통 문서(`docs/demo/recording/README.md`) 구성

1. **목적과 사용법:** 2분 제한 없이 클립별로 따로 녹화하고, 영어 내레이션은 녹화 후 별도 작업한다는 원칙 명시.
2. **전체 클립 맵 표:** Clip 01 \~ Clip 05(02b 선택 포함)의 파일 링크, 대상 셀러, 실행 방식(라이브 신규 / 기존 건 조회 / 신규 생성 후 전 과정), 예상 녹화 소요 시간(대기 포함)과 편집 후 목표 감각, 상태 소모 여부.
3. **공통 사전 준비(녹화 시작 전 1회):**
   - 인프라·플래그 점검: `agw-amalend` `Running`, `USD_ORIGINATION_ENABLED=true`, WAF 허용 IP, `python -m ops smoke`, `python -m ops fault status`(`source: off`, `policy: off`).
   - 콘솔 로그인 절차: `/login` (`demo.officer` + `CONSOLE_DEMO_PASSWORD`, **로그인 화면은 녹화 전에 완료해 비밀번호 노출 방지**), 언어는 영어 기본 유지.
   - 녹화 브라우저 권장 설정(`ui-demo` 및 수동 녹화 공통): 16:9 뷰포트(예: `1440×900` 또는 `1280×720`), 확대 100%, 불필요한 브라우저 툴바/북마크바 숨김, 자연스러운 마우스 이동 및 강조 화면 2\~4초 정지(나중 영어 내레이션 싱크 확보용).
4. **공통 안전·상태 관리 규칙:**
   - `/apply`에서 필수 체크박스 3개만 켜고 `auto_adjust`(선택)는 **끄기**.
   - `L1`·`A1`에 `Expire now (demo)` 절대 금지.
   - 고객 콘솔 `Consent management` 동의 철회 사용 금지(`Closed (revoked)` 방지).
   - `L1`·`A1` 재생 전후 APIM 토큰 경쟁 작업(`ops eval`, `ops gateway probe`) 금지.
   - `A1` 재생성 및 `L1` 추심 승인 발송 확인은 가능하면 08:00\~21:00(KST) 안에 수행.
5. **공통 편집 컷 원칙:** 대기 스피너/자동 새로고침 구간(라이브 심사 ~60초, 26주 재생 구간)은 녹화를 끊지 않고 이어 찍은 뒤 편집 시 잘라내거나, 가이드에 표시된 컷 경계에서 클립을 나눠 합치는 기준 설명.

## 7. 클립별 상세 설계 (표준 템플릿 + 6개 클립 명세)

### 7.1 클립 문서 표준 섹션 템플릿
모든 `clip-*.md` 파일은 동일한 7개 섹션을 따른다.

1. **클립 개요 표:** 클립 ID, 대상 셀러(`applicant_id`·상호), 규칙·판정 근거(`usd-v2` 및 `tests/mockapis/test_usd_scenes.py`), 실행 유형(라이브 / 기존 건 / 선택), 상태 소모 여부.
2. **사전 조건 체크리스트:** 이 클립을 찍기 직전에 확인해야 할 상태(URL 접속, 로그인, 사전 건 존재 여부, 시각 조건 등).
3. **녹화 시작 상태:** 브라우저 시작 URL, 탭/스크롤 초기 위치, 로그인 완료 여부.
4. **단계별 녹화 절차 (Step-by-Step):** 번호가 붙은 스텝 목록. 각 스텝에 `동작(클릭/입력/스크롤)` · `정확한 영어 UI 라벨/URL` · `화면에 잡아야 할 핵심 요소(카메라 포커스)` · `권장 정지 시간(초)` · **`[편집 컷]` 표시(해당 시)** 를 명시한다.
5. **화면에 반드시 잡혀야 하는 검증 체크포인트:** 녹화 직후 영상을 다시 보며 확인하는 필수 시각 증거 목록(규칙 코드, 배지, 금액, 상태 등).
6. **녹화 후 정리 / 주의사항:** 생성된 신청 ID 기록(예: Clip 01에서 만든 건을 Clip 05에 이어 쓸 수 있는지 여부), 소모된 1회용 건 복구 링크(`../fallback.md`).
7. **막힐 때 대체 경로 (Fallback):** 장애/지연/이미 결정됨 상황에서 쓸 대체 건과 전환 절차(`../fallback.md` 참조).

### 7.2 6개 클립별 핵심 내용

#### Clip 01: `clip-01-live-apply-opportunity.md` — 첫 장면 + 라이브 신청·기회 대조·승인
- **대상:** `seller-snackbox-22` (Mapo Snack Box)
- **규칙 근거:** 은행·세무만 보면 `Refer to officer` (`R103`: "Insufficient cash buffer", 현금 여유 10일 미만) → 마켓·정산 데이터 반영 시 `Eligible` (`S003`: "Fast, fully reconciled settlements offset a thin cash buffer"가 `R103` 대체).
- **핵심 흐름:**
  1. `/apply?applicant_id=seller-snackbox-22`에서 시작 (`Applying business`에 Mapo Snack Box 확인).
  2. `Consent to data use`의 필수 체크박스 3개(`input.consent`) 모두 체크, `Requested amount` `5000`, `Loan term` `6` 확인(`auto_adjust` 체크박스는 **체크하지 않음**), `Apply` 클릭.
  3. `/apply/<새 ID>` 접수 상태 화면 확인 및 신청 ID 메모.
  4. **`[편집 컷 구간]`** 심사 처리 대기 약 60초(상태가 `Awaiting officer`가 될 때까지 대기; 이 구간은 편집에서 잘라냄).
  5. `/applications/<새 ID>`의 `Policy decision` 탭에서 `usd-v2`, `Bank and tax records only: Refer to officer` → `With settlement and marketplace data: Eligible`, `Why the decision changed`의 `R103` → `S003` 대조 화면을 충분히 비춤.
  6. `Officer decision` 탭으로 이동 → `Approve` 선택, `Approved amount` `5000` 입력 → `Send decision` 클릭 → 큐 접수 안내 및 상태 `Approved` 반영 확인.
- **대체 경로:** 신규 신청·심사 대기가 막히면 같은 판정의 사전 건 **O1**(`app-20261125-5ea829`, 조회 전용)으로 대조 장면을 촬영.
- **후속 연계 메모:** 이 라이브 신청 건은 Clip 05(동의 만료)의 대상으로 재사용하거나, 별도 버리는 신청을 써도 됨을 안내.

#### Clip 02: `clip-02-hidden-risk.md` — 숨은 위험 탐지
- **대상:** `seller-vitamin-27` (Ilsan Vitamin House, `R2`, 현재 기록 ID `app-20261203-b91f8b` 또는 신규 신청)
- **규칙 근거:** 은행·세무만 보면 `Eligible` → 마켓·정산 데이터 반영 시 `Refer to officer` (`R108`: 정산 입금 미대사 — 대사율 0.9 미만, `R112`: 정산 채권 선정산업체 양도 흔적).
- **핵심 흐름:**
  1. `/applications/<R2 ID>` 진입(또는 라이브로 `/apply?applicant_id=seller-vitamin-27` 생성 후 컷 편집). 기본은 조회 전용으로 결정하지 않음.
  2. `Policy decision` 탭에서 `Bank and tax records only: Eligible` → `With settlement and marketplace data: Refer to officer` 반전 강조.
  3. `R108`("Settlement deposits do not reconcile")·`R112`("Settlements appear sold to an early-payout lender") 사유 강조.
  4. `Evidence transactions` 탭(`#tab-evidence`)으로 전환해 근거 거래 ID 목록(`Transaction ID`, `Date`, `Amount`, `Description`)을 비춤.
  5. *(설계자 결정 — 보조 동선 및 빈 표 대비)* 실제 콘솔 템플릿(`src/console/templates/detail.html`)에서는 주장·지표·거래 ID 연결(`Claims and evidence` 표와 클릭 가능한 `txn_id` 칩)이 `Agent opinion` 탭(`#tab-opinion`)에 있으므로, `Agent opinion`에서 `txn_id` 칩을 눌러 `Evidence transactions`로 이동하는 선택 동선과 `Evidence transactions`가 비어 있을 때의 대체 확인 위치(`Agent opinion` 또는 `Cash flow` 탭의 `Settlement reconciliation` 카드)를 가이드에 함께 기재한다.
- **대체 후보:**
  - `seller-toyland-26` (`R1`, `app-20261203-fb87d3`): `R111` 주문 취소율 8% 초과.
  - `seller-golfgear-28` (`R3`, `app-20261203-ec79d8`): `R113` 광고비 상계 3%p 이상 증가.

#### Clip 02b (선택): `clip-02b-dramatic-opportunity.md` — 더 극적인 기회 장면과 사람 결정 관문
- **대상:** `seller-teahouse-24` (Boseong Tea House, `O3`, 현재 기록 ID `app-20261203-27598c`, 1회성 결정 또는 새로 신청)
- **규칙 근거:** 은행·세무만 보면 `Ineligible` (`R004`: 세무 신고 매출이 은행 매출의 절반 미만) → 마켓·정산 데이터 반영 시 `Refer to officer` (`S005`: 정산 원장이 신고 누락 매출을 확인, 한도 `$5,000`).
- **핵심 흐름:**
  1. `/applications/<O3 ID>`의 `Policy decision` 탭에서 `Ineligible (R004)` → `Refer to officer (S005, max $5,000)` 극적인 전환 강조.
  2. `Officer decision` 탭으로 이동 → `Approve`, `Approved amount` `5000` 선택.
  3. **`Reason` 필수 검증 시연 (실패 에러 노출 포함):** `Reason` 입력란을 비운 채 `Send decision`을 1회 클릭해 콘솔 검증 에러(`p.error[role="alert"]`, `Enter a reason.`)가 화면에 표시되는 것을 녹화한다(빈 사유 제출은 1회용 결정을 소모하지 않음).
  4. 이어서 `Reason`에 사유 한 줄을 입력하고 다시 `Send decision`을 클릭해 정상 승인 접수됨을 보여 주어 사람이 최종 결정 관문임을 증명한다.
- **상태 주의:** O3는 1회성 결정이므로 소모 후 재촬영이 필요하면 `/apply?applicant_id=seller-teahouse-24`(체크박스 3개, `5000`·`6`, `auto_adjust` 끄기)로 동일 판정 건을 새로 생성.

#### Clip 03: `clip-03-postloan-collections-approval.md` — 사후 감시와 추심 승인 (L1 신규 생성)
- **대상:** `seller-dailylook-01` (Seongsu Daily Look, `L1` 새로 생성)
- **규칙·시나리오 근거:** `tests/mockapis/test_usd_scenes.py` 기준 사후 경보 사다리 **4주차 `watch` → 5주차 `medium` → 7주차 `high`**. 9주차쯤 2단계 고객 안내(셀프 상환 플랜)로 재생이 `Awaiting customer response`에서 일시 정지하며, 3회차 미납 발생 시 상환 곤란(Hardship) 신호가 있어 자동 발송 대신 `Collections proposal`이 `Awaiting officer approval`로 올라온다.
- **녹화 전 사전 준비 (카메라 켜기 전 완료):**
  - `/apply?applicant_id=seller-dailylook-01`에서 필수 체크박스 3개만 켜고(**`auto_adjust` 체크박스 절대 끄기**), `5000`·`6`으로 `Apply` → 심사 완료 후 `/applications/<새 ID>`의 `Officer decision`에서 `Approve` (`5000`) → `Approved` 전환 후 `Post-loan monitoring` 버튼으로 `/loans/<새 ID>`가 열리는 상태까지 미리 준비한다.
- **핵심 녹화 흐름 (시작 화면: `/loans/<새 ID>`, 재생 전 상태):**
  1. **26주 재생 시작 및 경보 상승:** `/loans/<새 ID>`에서 `Replay 26 post-loan weeks` 클릭 → **`[편집 컷/배속 구간]`** 주 단위 진행 대기 구간은 잘라내거나 압축하되, **4주차 `watch`**, **5주차 `medium`**, **7주차 `high`** 경보 상승과 `Agent watch journal`·그래프를 선명히 포착.
  2. **9주차 고객 안내 멈춤 및 셀프 상환 플랜 응답 (최종 영상에 유지):** 재생이 9주차쯤 `Awaiting customer response`로 멈춘 배너를 비춘 뒤, 고객 콘솔 `/borrower/seller-dailylook-01/plans`로 이동 → 상환 플랜 제안 카드와 옵션을 비추고 `Choose: Keep current schedule` 클릭 → 상태 반영 확인 후 `/loans/<새 ID>`로 돌아와 `Continue replay` 클릭.
  3. **3회차 미납 및 추심 제안 승인:** **`[편집 컷]`** 재생 대기 구간(약 13주차 멈춤까지)을 잘라내고, 3회차 미납과 함께 `Collections proposal` 카드가 `Awaiting officer approval`로 나타나면:
     - `Why officer approval: Hardship signal: …`, `Basis`, `Policy check results`, `Message to send to the customer`를 천천히 비춤.
     - `Collections proposal decision`에서 `Approve (send the proposed message as is)` 선택(재조정 상담 체크박스는 끄기) → `Send decision` → 발송 결과 확인(`08:00\~21:00 KST` 밖이면 `Deferred` 안내).
- **폴백·주의:** 만약 `Why officer approval`에 `Fallback draft`가 뜬 경우(APIM 한도 경합) 결정하지 말고 부하를 피해 새로 생성. 절대 `Expire now (demo)` 실행 금지.

#### Clip 04: `clip-04-agent-auto-send.md` — 에이전트 자동 발송 (기존 건 조회)
- **대상:** `seller-petcare-16` (Bundang Pet Care Shop, `A1` 기존 건 `app-20261203-3af8e2` 그대로 사용 — 조회 전용이라 반복 촬영 가능)
- **규칙·시나리오 근거:** `src/mockapis/postloan.py`의 `missed_debit` 시나리오. 자동이체 동의 만료로 1회차만 빠지고 5영업일 뒤 재출금되며, 매출·잔고가 건전해 경보(`Alerts`)가 0이다. 위험 신호 없는 첫 연체이므로 코드(`autonomy_for`)가 L3 자율 발송을 허용한다.
- **핵심 흐름:**
  1. `/loans/app-20261203-3af8e2` 진입(26주 재생 완료, `Loan repaid` 상태).
  2. KPI 줄에서 `Alerts: 0` 확인.
  3. `Repayment ledger`에서 1회차 행의 `Collections case` 오픈 및 `Outstanding balance` `$0`(재출금 정리) 확인, 표 상단 안내문("The agent sends a pre-approved reminder on its own only for a first missed installment without hardship signals.") 비춤.
  4. `Collections proposal` 카드로 스크롤해 `Sent by agent (auto, pre-approved script)` 칩, 모두 ✔인 `Policy check results`, `Delivery result: Sent`, 보낸 문구, 그리고 **심사역 결정 폼이 없음**을 명확히 비춤.
- **주의 및 재생성 조건:** 기존 건은 보기만 하므로 반복 사용 가능(`Expire now (demo)` 절대 금지). 혹시 건을 새로 만들어야 하면 반드시 **08:00\~21:00 KST** 안에 `seller-petcare-16` 신청·승인·26주 재생 수행(`../fallback.md` 참조).

#### Clip 05: `clip-05-consent-expiry-deletion.md` — 동의 만료와 삭제 증명
- **대상:** Clip 01에서 만든 `seller-snackbox-22` 라이브 신청 건 또는 별도 버리는 신청 건(`seller-bakery-20` 권장) + 사전 삭제 증명 **P** (`app-20261203-1ff177`, `/consents/4180fe4c2cb54a95817681ec38072a2d/proof`)
- **규칙 근거:** [ADR-009](../../adr/ADR-009-deletion-vs-explainability.md) 동의 수명주기와 항목별 삭제 검증. 원천 데이터는 삭제·검증하고, 설명 책임을 위해 파생 지표·근거 ID만 보존한다.
- **핵심 흐름:**
  1. 대상 신청 상세 `/applications/<대상 ID>`의 `Consent & data` 탭 진입(**`L1`·`A1` 대출 건에서는 절대 실행 금지**).
  2. `Consent` 표의 `Active` 행에서 `Expire now (demo)` 클릭 → 접수 확인 화면 노출.
  3. **`[편집 컷]`** 만료 처리 후 삭제 증명 완료까지 약 13초 대기(2026-12-03 실측) → `Deletion proof` 링크 생성 확인 후 클릭해 `/consents/<동의 ID>/proof` 이동(지연 시 사전 증명 `P` 주소로 대체).
  4. 증명 페이지에서 `Deletion proof <ID>` **Complete**, `Deleted items` 표(항목별 `Verified`), 삭제 전 원천 파일 `sha256` 목록, `Retained items`(파생 지표·근거 ID)을 순서대로 비춤.
- **주의:** 고객 콘솔 `Consent management`의 동의 철회 버튼은 사용하지 않음(신청이 `Closed (revoked)`로 종료됨).

## 8. 구현자(Builder)에게 맡기는 사항

- 각 클립 파일 내 Markdown 표·콜아웃 서식 및 세밀한 대기 초 수(예: 강조 구간 2\~4초) 조정.
- `src/console/templates/`의 실제 HTML 태그/라벨(예: `_consents.html`, `detail.html`, `loan.html`, `proof.html`)을 최종 대조하여 모든 영어 버튼명·탭명·배지명을 100% 원문 일치시키는 작업.
- `tests/docs/test_docs.py`의 `test_recording_index_links_every_clip()` 구현 세부 코드 및 `pytest tests/docs` 통과 검증.
- GitHub Markdown 렌더링 안전 규칙 준수(한 문단 내 범위 물결표 `\~` 이스케이프, 표 셀 내 파이프 `\|` 이스케이프, 백틱 저장소 경로 슬래시 통일).
