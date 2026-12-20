# Bucheon Toy Land E2E 데모 영상·한글 자막 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `Bucheon Toy Land` (`seller-toyland-26`, `$5,000`, `6개월`)의 "은행·세무 기록만 보면 우량(`Eligible`)하지만 마켓플레이스 데이터(`R111`, 90일 주문 취소율 `13.06%` > `8%`)가 숨은 위험을 드러내 `Refer to officer`로 하향 → 심사관 `Decline` → 고객 `4 Result` `Declined`" E2E 데모 녹화 가이드, 실제 라이브 녹화 무자막 MP4(`1440×900`), 그리고 `Mapo Snack Box`와 동일한 `1440×1010` 하단 전용 자막 바 한글 번인 MP4 및 영문 나레이션 재사용 대본 문서를 완성한다.

**Architecture:** 기존 `Mapo Snack Box` 파이프라인을 그대로 재사용하되, 숨은 위험의 직접 증거인 **`Marketplace` 탭**을 Step 4에 추가하고 Step 6~7을 `Decline`→`Declined`로 대칭 구성한다. Playwright로 사전 로그인 쿠키를 주입해 Part 1(신청·접수 10초)과 Part 2(심사·거절·결과)를 녹화하고 중간 60초 심사 대기를 컷 편집해 무자막 MP4를 만든 뒤, 프레임 실측 타임코드 기반 `.srt`와 기존 `burn_subtitles.py`로 `1440×1010` 한글 자막 번인 MP4를 합성하고 시각 QA한다.

**Tech Stack:** Python 3, Playwright (Chromium), Pillow (`PIL`), Windows `Malgun Gothic Bold` (`C:\Windows\Fonts\malgunbd.ttf`), 임시 `imageio-ffmpeg` (FFmpeg CLI), 기존 `burn_subtitles.py`, `pytest` (`tests/docs/test_docs.py`).

**Spec:** `docs/superpowers/specs/2026-12-07-toyland-e2e-demo-ko-subtitles-design.md`

## Global Constraints

- 모든 사용자 안내 및 문서·대본은 한국어로 작성하며, 제품명·UI 원문 라벨(`Bucheon Toy Land`, `Eligible`, `Refer to officer`, `R111`, `Summary`, `Cash flow`, `Settlement reconciliation`, `Metric signals`, `Marketplace`, `Policy decision`, `Agent opinion`, `Officer decision`, `Decline`, `Declined`, `4 Result`)은 원문 그대로 유지한다.
- 저장소 문서에는 실제 Azure 리소스 접미사를 절대 노출하지 않고 `https://amalend-<접미사>.koreacentral.cloudapp.azure.com`으로 마스킹한다.
- 영상(`.mp4`, `.webm`), `.srt`, 임시 PNG 및 임시 패키지는 Git 저장소에 커밋하지 않고 세션 녹화 폴더(`C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\`)에만 저장하거나 작업 후 정리한다.
- 원본 무자막 영상(`toyland-loan-e2e-recording.mp4`, `1440×900`)은 절대 덮어쓰지 않는다.
- 하단 전용 자막 바 규격(`Mapo Snack Box`와 100% 통일): 폭 `1440px` × 높이 `110px` (최종 `1440×1010`), 배경 `#0F172A`, 상단 `1px` 구분선 `#334155`, 폰트 `Malgun Gothic Bold` `27px`, `#FFFFFF`, 중앙 정렬, 최대 `2줄`, 좌우 여백 `60px` (`max_line_px <= 1320`), 줄간격 `10px`.
- 저장소 마크다운 문서에서는 코드 스팬/블록 밖의 범위 물결표 `~`를 반드시 `\~`로 이스케이프하고, `pytest tests/docs/test_docs.py`가 통과해야 한다.

## Review Focus

- **사전 준비 건 R1 오염 방지:** 기존 사전 건 R1(`app-20261203-fb87d3`)을 건드리지 않고 반드시 `/apply?applicant_id=seller-toyland-26`으로 신규 `<APP_ID>`를 발급받아 심사·`Decline` 처리한다 → Task 2에서 생성된 신규 `<APP_ID>`가 `app-20261203-fb87d3`과 다름을 확인한다.
- **`Decline` 제출 시 고객 화면 `4 Result` 반영 지연:** `Send decision` 클릭 직후 오케스트레이터가 큐를 처리하는 데 1\~5초가 걸릴 수 있다 → Task 2에서 상세 페이지 상단 배지가 `Declined`로 바뀐 뒤 고객 페이지로 이동하고, 고객 페이지에서도 `Declined`가 렌더링됨을 확인한다.
- **리소스 접미사 유출 및 마크다운 틸드 규칙 위반:** 문서 작성 중 실제 콘솔 URL 접미사나 이스케이프되지 않은 `~`가 들어갈 수 있다 → Task 1·Task 3에서 접미사 grep 0건과 `pytest tests/docs/test_docs.py` 전체 통과를 확인한다.
- **자막 타임코드 겹침·폭 초과·UI 가림:** 15컷 내외 한글 자막이 `1320px`을 넘거나 화면 전환과 어긋날 수 있다 → Task 3에서 `burn_subtitles.py`의 `validate_cues`를 실행하고 핵심 장면 PNG 프레임을 `view`로 직접 시각 QA한다.
- **원본 영상 손상 및 임시 파일 잔류:** 작업 중 임시 FFmpeg 패키지 디렉터리(`%TEMP%\ff_sub_tmp`)나 추출 프레임이 남을 수 있다 → Task 3 마지막 단계에서 임시 디렉터리 정리 및 `git status` 청결을 확인한다.

---

## File Structure

- **Create (저장소 문서):**
  - `docs/demo/recording/toyland-loan-e2e-recording.md` — `Bucheon Toy Land` (`seller-toyland-26`) 7단계 E2E 녹화 절차서 (`Marketplace` 탭 포함, `Decline`→`Declined`).
  - `docs/demo/recording/toyland-loan-e2e-subtitles.md` — 실측 타임코드 기반 한글 자막 및 추후 영어 나레이션 대본 표(약 15컷).
- **Modify (저장소 문서):**
  - `docs/demo/recording/README.md` — `확장 E2E 녹화·자막 세트`에 `Bucheon Toy Land` 가이드·자막 문서 링크 추가.
- **Create (세션 녹화 폴더, Git 미커밋):**
  - `toyland-loan-e2e-recording.mp4` — `1440×900` 무자막 원본 E2E 영상.
  - `toyland-loan-e2e-recording.ko.srt` — 실측 타임코드 UTF-8 한글 자막 원본(SSOT).
  - `toyland-loan-e2e-recording-ko-sub.mp4` — `1440×1010` 하단 전용 자막 바 번인 최종 영상.

---

### Task 1: `Bucheon Toy Land` 7단계 E2E 녹화 가이드 작성 및 인덱스 연결

**Files:**
- Create: `docs/demo/recording/toyland-loan-e2e-recording.md`
- Modify: `docs/demo/recording/README.md`
- Test: `tests/docs/test_docs.py`

**Interfaces:**
- Consumes: `docs/demo/recording/snackbox-loan-e2e-recording.md` 형식, `seller-toyland-26` 실측 지표(`DSCR 4.163`, 현금 여유 `28.1일`, 정산 대사 `100%`, 평점 `4.69`, 90일 주문 취소율 `13.06%`, `R111` 기준 `8%`)
- Produces: `docs/demo/recording/toyland-loan-e2e-recording.md` (Step 1\~7 절차, 체류 시간 표, 체크리스트)

- [ ] **Step 1: `docs/demo/recording/toyland-loan-e2e-recording.md` 작성**

  `snackbox-loan-e2e-recording.md`와 동일한 섹션 구조(1. 기본 정보 / 2. 사전 준비 / 3. 단계별 녹화 절차 / 4. 체류 시간 요약 / 5. 녹화 완료 체크리스트)로 작성한다.
  - 콘솔 URL은 반드시 `https://amalend-<접미사>.koreacentral.cloudapp.azure.com`으로 마스킹한다.
  - Step 1: `/apply?applicant_id=seller-toyland-26`, 필수 동의 3개 + `5000` + `6` + `auto_adjust` 체크 → `Apply`.
  - Step 2: `/apply/<APP_ID>?applicant_id=seller-toyland-26` `Application status` **10초** (이후 에이전트 심사 완료 대기 구간 컷).
  - Step 3: `/` 대시보드 **5초** → 최상단 `Bucheon Toy Land` 신규 `<APP_ID>` 클릭.
  - Step 4: `Summary` **5초** → `Cash flow` 상단 **3초** + 하단(`Settlement reconciliation`, `Metric signals`) **6초** → **`Marketplace` 탭**(`#tab-marketplace-tab`, 90일 주문 취소율 `13.06%`·플랫폼별 표) **6초**.
  - Step 5: `Policy decision` (`Bank and tax records only Eligible · $5000` → `With settlement and marketplace data Refer to officer · $5000`, `R111` 표) **6초** → `Agent opinion` **5초**.
  - Step 6: `Officer decision`에서 `Decline` 라디오 선택 + `Reason` 입력(`Decline - High 90-day order cancellation rate (R111)`) → `Send decision` → 상단 **`Declined`** 배지 확인(2\~3초).
  - Step 7: `/apply/<APP_ID>?applicant_id=seller-toyland-26` 고객 `Application status`의 `4 Result` (`Declined`) **5초** 후 종료.

- [ ] **Step 2: `docs/demo/recording/README.md`에 `Bucheon Toy Land` 녹화 가이드 링크 추가**

  `확장 E2E 녹화·자막 세트` 아래에 `Bucheon Toy Land E2E 녹화 가이드` 항목을 추가한다(자막 대본 링크는 Task 3에서 파일 생성 직후 연결).

- [ ] **Step 3: 문서 검증 테스트 및 접미사 마스킹 점검**

  Run: `pytest tests/docs/test_docs.py -q`
  Expected: 모든 테스트 PASS (0 failed), `docs/demo/recording/` 내 실제 접미사 문자열 0건.

---

### Task 2: `Bucheon Toy Land` (`seller-toyland-26`) 라이브 E2E 녹화 및 무자막 MP4 조립

**Files:**
- Create (세션 폴더): `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\toyland-loan-e2e-recording.mp4`

**Interfaces:**
- Consumes: `docs/demo/recording/toyland-loan-e2e-recording.md`, 라이브 콘솔 URL 및 `demo.officer` 세션
- Produces: `toyland-loan-e2e-recording.mp4` (`1440×900`, H.264, 로그인 화면 제외, 60초 대기 컷 편집 완료), 신규 `<APP_ID>` 및 실측 화면 수치

- [ ] **Step 1: 라이브 콘솔 URL·인증 확인 및 임시 FFmpeg 준비**

  기존 환경(또는 `azd env get-value CONSOLE_URL` / 콘솔 로그인 정보)으로 `/login` 사전 인증 가능 여부를 확인하고, 임시 디렉터리(`$env:TEMP\ff_sub_tmp`)에 `imageio-ffmpeg`를 준비한다.

- [ ] **Step 2: Playwright 녹화 스크립트 작성 및 실행 (Part 1 → 폴링 → Part 2)**

  세션 임시 스크립트로 아래 순서를 수행한다 (`viewport=1440×900`, `record_video_size=1440×900`, visible cursor 주입):
  - **사전 로그인(미녹화):** 별도 컨텍스트에서 `/login`에 `demo.officer` 로그인 후 `storage_state` 확보.
  - **Part 1 녹화 (`toyland-e2e-part1-<APP_ID>.webm`):** Step 1(`/apply?applicant_id=seller-toyland-26` 동의 3개 + `5000` + `6` + `auto_adjust` 체크 → `Apply`) → Step 2(`Application status` 10초 유지). 발급된 신규 `<APP_ID>`를 기록한다.
  - **백그라운드 심사 대기(미녹화):** `/applications/<APP_ID>`를 폴링해 `Awaiting officer` 상태가 될 때까지 최대 120초 대기한다.
  - **Part 2 녹화 (`toyland-e2e-part2-<APP_ID>.webm`):**
    - Step 3: `/` 대시보드 5초 → `Bucheon Toy Land` 신규 `<APP_ID>` 클릭
    - Step 4: `Summary`(5초) → `Cash flow` 상단(3초) → 하단 `Settlement reconciliation`·`Metric signals`(각 3초) → `Marketplace` 탭(6초, 필요 시 플랫폼별 표까지 부드럽게 스크롤)
    - Step 5: `Policy decision`(6초, `Eligible → Refer to officer` 및 `R111` 표가 한눈에 보이게 스크롤) → `Agent opinion`(5초)
    - Step 6: `Officer decision` → `Decline` 라디오 선택 → `Reason`에 `Decline - High 90-day order cancellation rate (R111)` 입력 → `Send decision` → `Declined` 배지 표시 확인 후 3초 대기
    - Step 7: `/apply/<APP_ID>?applicant_id=seller-toyland-26` 접속 → `4 Result` (`Declined`) 표시 확인 후 5초 대기

- [ ] **Step 3: Part 1 + Part 2 병합 및 H.264 MP4 인코딩 (`toyland-loan-e2e-recording.mp4`)**

  FFmpeg로 `part1.webm`과 `part2.webm`을 `1440×900` `yuv420p` H.264(`toyland-loan-e2e-recording.mp4`)로 매끄럽게 병합한다.
  검증: 출력 파일 해상도 `1440×900`, 재생 시간(> 80초), 핵심 구간(`Marketplace`, `Policy decision`, `Declined`, `4 Result`) 스냅샷 추출 후 `view`로 화면 정상 여부 확인.

---

### Task 3: 실측 타임코드 한글 `.srt` 작성, `1440×1010` 자막 번인 MP4 생성, 시각 QA 및 대본 문서 작성

**Files:**
- Create (세션 폴더): `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\toyland-loan-e2e-recording.ko.srt`
- Create (세션 폴더): `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\toyland-loan-e2e-recording-ko-sub.mp4`
- Create (저장소): `docs/demo/recording/toyland-loan-e2e-subtitles.md`
- Modify (저장소): `docs/demo/recording/README.md`
- Test: `tests/docs/test_docs.py`

**Interfaces:**
- Consumes: `toyland-loan-e2e-recording.mp4`, 기존 `burn_subtitles.py` (`parse_srt`, `validate_cues`, `burn_video`)
- Produces: `toyland-loan-e2e-recording.ko.srt`, `toyland-loan-e2e-recording-ko-sub.mp4` (`1440×1010`), `docs/demo/recording/toyland-loan-e2e-subtitles.md`

- [ ] **Step 1: `toyland-loan-e2e-recording.mp4` 프레임 샘플링 및 0.1초 단위 전환 타임코드 실측**

  `0.5초` 간격 프레임을 추출하고 프레임 간 MAE 변화점과 컨택트 시트를 `view`로 확인해 Step 1\~7(특히 `Cash flow`, `Marketplace`, `Policy decision` `Eligible`→`Refer(R111)`, `Officer decision` `Decline`, 고객 `4 Result` `Declined`)의 정확한 시작/종료 시점을 확정한다.

- [ ] **Step 2: 심사관 대상 15컷 한글 `.srt` 작성 및 `burn_subtitles.py` 자동 검증**

  스펙 섹션 5의 메시지 아크에 맞춰 `toyland-loan-e2e-recording.ko.srt`를 UTF-8로 작성한다.
  - 특히 **`Cash flow`**에서 "은행·세무 지표만 보면 현금 여유 28.1일·DSCR 4.16으로 매우 우량해 보임"을 짚고, **`Marketplace`**에서 "평점 4.69 뒤에 숨어 있던 최근 90일 주문 취소율 13.06%(기준 8% 초과)가 드러남"을 대비시키며, **`Policy decision`**을 2컷으로 나눠(컷 A: 은행·세무만이면 `Eligible`, 컷 B: 마켓 데이터 `R111` 반영 시 `Refer to officer`로 하향) 핵심 반전을 명확히 전달한다.
  - `burn_subtitles.py`의 `validate_cues`로 모든 컷의 `max_line_px <= 1320`, `len(lines) <= 2`, 단조 증가·간격 `>= 0.08초`, `end <= duration`을 통과시킨다.

- [ ] **Step 3: 하단 전용 자막 바(`1440×1010`) 번인 MP4 생성 및 프레임 시각 QA**

  `burn_subtitles.py`를 실행해 `toyland-loan-e2e-recording-ko-sub.mp4`를 생성한다(원본 `toyland-loan-e2e-recording.mp4` 미변경 확인).
  `Cash flow`, `Marketplace`, `Policy decision` (`Eligible` 컷 & `R111` 컷), `Agent opinion`, `Officer decision` (`Declined`), 고객 `4 Result` (`Declined`) 등 7개 이상 프레임을 PNG로 추출해 `view`로 직접 시각 QA한다(한글 선명도, 2줄 이내 정렬, UI 가림 0%, 화면-자막 싱크 확인).

- [ ] **Step 4: 대본 문서 작성, 인덱스 연결, 문서 테스트 및 임시 파일 정리**

  - `docs/demo/recording/toyland-loan-e2e-subtitles.md`를 `snackbox-loan-e2e-subtitles.md`와 동일한 포맷으로 작성한다(실제 `<APP_ID>`, 영상 길이, 자막 바 규격, 15컷 타임코드·한글 자막·영어 나레이션 예정 열, 영문 확장 방법).
  - `docs/demo/recording/README.md`에 `toyland-loan-e2e-subtitles.md` 링크를 추가한다.
  - 임시 디렉터리(`%TEMP%\ff_sub_tmp`, 추출 프레임 폴더)를 정리한다.
  - Run: `pytest tests/docs/test_docs.py -q`
  - Expected: 전체 테스트 PASS, 리소스 접미사 0건, 저장소 내 `.mp4`/`.srt`/임시 파일 0건.
