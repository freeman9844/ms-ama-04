# AMA Lending 사후 26주 대출 모니터링 데모 영상 녹화 플레이북

> **문서 목적:** AI 에이전트가 Playwright(화면 녹화)와 `ffmpeg`(편집·자막 번인·검수)를 사용해 심사관용 사후 26주 모니터링 데모 영상을 처음부터 끝까지 재현성 있게 자동 제작하기 위한 단일 실행 명세다.
>
> **상태(2026-12-21):** 2.1의 접속 전제는 작성 당시 기준이다. 지금은 App Gateway를 데모 사이 멈춰 두므로 연결 시간 초과면 먼저 `python -m ops smoke`로 켜고, WAF IP 규칙은 꺼진(데모 비밀번호) 상태일 수 있어 403의 원인을 `python -m ops waf ip-filter status`로 먼저 본다. 2.2의 로그인 폼은 2026-12-20(PR #146)부터 숨은 `login_csrf` 필드와 `ama_login_csrf` 쿠키를 함께 보내야 하므로, 같은 Playwright 컨텍스트에서 `/login`을 연 뒤 폼을 제출해야 한다(직접 POST는 403). 접속 절차는 [데모 대본](demo-script.md#사전-준비)을 따른다.

---

## 1. 개요 및 최종 영상 규격

### 1.1 데모 핵심 스토리 (2가지 촬영 모드)

이 플레이북은 목적에 따라 **모드 B(권장: 2건 대비 원테이크)**와 **모드 A(단일 대출 26주 실시간 재생)** 두 가지 구성을 지원한다.

- **모드 B — 2건 대비 원테이크 심사자 관점 데모 (권장, 90\~120초, 섹션 8 상세):**
  - 반복적인 왕복 스크롤과 4회 연속 미납 승인 루프를 없애고, 심사자 시점에서 **에이전트 자동 처리 건**과 **심사자 개입 승인 건**을 위→아래 단일 흐름으로 선명하게 대조한다.
  - **Case 1 (`Bundang Pet Care Shop` / `seller-petcare-16`, `MISSED_DEBIT`):** 경보 `0건`, 1회차 일시 미납 시 상환 곤란 신호가 없어 심사자 개입 없이 사전 승인 안내문 자동 발송(`Sent by agent (auto, pre-approved script)`, 정책 5/5 Pass, `Delivery result: Sent`) 후 5영업일 내 재출금·전액 완납(`Loan repaid`).
  - **Case 2 (`Seongsu Daily Look` / `seller-dailylook-01`, `SALES_SLUMP`, `Automatic schedule adjustment: Turned on`):** 4주차 매출 급락(`Medium`·`High` 경보 2건) → 사전 동의 기반 3\~5회차 상환일 자동 이동(`aa-v1`) 및 Stage 1·2 자동 통지 → 14주차 3회차 미납에서 `Hardship signal` 감지로 자동 발송 차단 → 심사자 **1회 라이브 `Approve` + `Send decision`** → `Approved · Delivery result: Sent` 최종 검증.
- **모드 A — 단일 대출 26주 실시간 재생 (참고 영상 `비디오 프로젝트.mp4` 형식, 120\~180초, 섹션 2\~7 상세):**
  - **대상 시나리오:** `Seongsu Daily Look` (`seller-dailylook-01`, `SALES_SLUMP`, 사전 동의 `Automatic schedule adjustment: Turned on`)
  - **핵심 전환 흐름:**
    1. **정상 → 조기 감지:** 초기 정상(`Normal`) → 매출 하락(`Watch`, 보통 W4) → `Medium` 경보(`Primary cause: Sales slump`, 보통 W5)
    2. **L4 자율 조치 (사전 승인·사전 동의):** 첫 `High` 경보(보통 W7\~W8) → 1단계 `Low-balance warning` 자동 발송 + 5일 전 조기 리마인더 활성화 → 연속 `High` 경보(보통 W8\~W9) → 같은 High 경보 카드에 2단계 `Automatic due-date move notice`가 추가되며 잔여 상환일 **자동 이동** (`Applied automatically (pre-consented, aa-v1)`)
    3. **L3 심사역 승인 (사람 개입 가드레일):** 3회차 미납(`Installment 3 missed`, 보통 W13\~W14) → 추심 에이전트 제안서 작성 → `Why officer approval: Hardship signal: sales_slump`로 자동 발송 차단·재생 자동 정지(`Awaiting officer decision`) → 심사역 `Approve` → `Continue replay`로 모니터링 재개

### 1.2 최종 산출물 규격

| 항목 | 필수 규격 | 비고 |
|---|---|---|
| 시작 화면 (0초 프레임) | `https://amalend-<접미사>.koreacentral.cloudapp.azure.com/loans` | `/login`·비밀번호·브라우저 주소창/탭바 노출 금지 |
| 해상도 / 프레임레이트 | `1920x1080` / `30 fps` | `device_scale_factor=1`, 크롭·여백 왜곡 없음 |
| 컨테이너 / 비디오 코덱 | `MP4` / `H.264` (`libx264`, `yuv420p`, `faststart`) | Windows/macOS/브라우저 공통 재생 보장 |
| 오디오 | 무음 (`-an`) | 음성 내레이션 없음; 자막·배너만으로 이해 가능해야 함 |
| 목표 길이 | `120~180초` (2분\~3분) | `0/26` 대기·무변화 리로드 구간은 후처리에서 컷/배속 |
| 화면 UI / 자막 언어 | 콘솔 UI 영어 원문 유지 + 한국어 오버레이(상단 단계 배지 + 하단 자막) | 심사관이 소리 없이 봐도 L4/L3 구분이 즉시 보이도록 구성 |

### 1.3 임시 작업 디렉터리 및 보안 규약

- 녹화 중 생성되는 임시 산출물은 저장소 밖 임시 폴더(예: `%TEMP%\ama-postloan-demo\` 또는 git 미추적 디렉터리)에 둔다.
  - `storageState.json` — 비녹화 로그인 세션 상태(녹화 완료 즉시 **반드시 삭제**)
  - `raw.webm` — Playwright 원본 녹화 파일
  - `timeline.json` — 씬·대기 구간 타임스탬프 로그(섹션 3.4 스키마)
  - `captions.ass` — 한국어 단계 배지 + 하단 자막 파일
  - `qa_frames\S0.png` \~ `S7.png` — 검수용 키프레임 PNG
  - `postloan-demo-dailylook.mp4` — 최종 완성 영상
- 어떠한 경우에도 `CONSOLE_DEMO_PASSWORD` 값이나 쿠키 토큰을 문서·스크립트·콘솔 로그·커밋에 평문으로 기록하지 않는다.

---

## 2. 사전 조건 · 인증 분리 · 대상 대출 선택 가드

녹화 컨텍스트를 열기 전에 아래 3단계 가드를 **비녹화(pre-flight) 컨텍스트**에서 먼저 통과해야 한다. 하나라도 실패하면 녹화를 시작하지 말고 원인을 보고한 뒤 중단한다.

### 2.1 환경·네트워크 사전 확인

1. **진입 URL 도달성 및 WAF 확인:** `https://amalend-<접미사>.koreacentral.cloudapp.azure.com/loans` 요청 시 HTTP `403`이 반환되면 현재 공인 IP가 App Gateway WAF 허용 목록에 없는 상태다. 즉시 중단하고 운영자에게 IP 등록을 요청한다(`docs/demo/fallback.md` 참고).
2. **장애 주입 해제 확인:** 사전 데모나 테스트에서 장애 주입(`ops fault`)이 켜져 있으면 에이전트가 fallback으로 떨어지거나 오류가 발생할 수 있다. 가능하면 실행 전 정상 상태임을 확인한다.

### 2.2 비녹화 인증 절차 (`storageState.json` 생성)

`/loans`는 비인증 상태에서 `/login`으로 리다이렉트된다. 로그인 과정이 영상에 찍히지 않도록 인증은 반드시 **별도 비녹화 컨텍스트**에서 완료한다.

1. 비밀번호는 실행 시점에만 환경 변수 `CONSOLE_DEMO_PASSWORD` 또는 `azd env get-value CONSOLE_DEMO_PASSWORD` 출력에서 메모리 변수로 읽는다.
2. `record_video_dir`를 지정하지 않은 Playwright 컨텍스트를 열고 `/login?next=/loans`로 이동한다. (쿼리 없이 `/login`만 열면 로그인 후 `/` `Applications dashboard · USD`로 이동하므로 반드시 `?next=/loans`를 붙이거나 `/loans` 접속 후 자동 리다이렉트된 `/login?next=/loans`에서 로그인한다.)
3. 로그인 폼(`src/console/templates/login.html` 기준)을 제출한다.
   - 폼: `form.login-form[action="/login"]`
   - 아이디: `input[name="username"]` → `demo.officer`
   - 비밀번호: `input[name="password"]` → 조회한 비밀번호 값
   - 제출: `button[type="submit"]` (`Sign in`)
4. 리다이렉트 후 `/loans` 페이지에 `h1` 텍스트 `Post-loan monitoring`이 표시되는지 확인한다.
5. `context.storage_state(path="<workdir>/storageState.json")`으로 세션을 저장하고 비녹화 컨텍스트를 닫는다.
6. 이후 녹화 컨텍스트는 `storage_state="<workdir>/storageState.json"`으로 열어 첫 `page.goto("https://amalend-<접미사>.koreacentral.cloudapp.azure.com/loans")`가 곧바로 `/loans`를 렌더링하게 한다. 만약 `/login`으로 리다이렉트되면 세션이 만료된 것이므로 즉시 중단한다.

### 2.3 대상 대출 2중 선택 가드 (`Not started` + `Turned on`)

`smoke-*`처럼 고객 콘솔 밖 경로로 생성된 `seller-dailylook-01` 대출은 `Automatic schedule adjustment`가 `Not consented`이며, 이미 `Loan repaid` 상태인 대출은 재재생이 차단(`409`, 버튼 `disabled`)된다. 따라서 비녹화 컨텍스트에서 대상 `loan_id`를 아래 2단계로 확정한다.

1. **1차 필터 (`/loans` 목록 표, `src/console/templates/loans.html` 기준):**
   - `table tbody tr` 행을 순회하며 아래 조건을 모두 만족하는 **가장 최신 행**을 후보로 고른다.
     - 1열 `Loan ID` 링크 텍스트(`td:nth-child(1) a`)가 `smoke-`로 시작하지 않을 것.
     - 2열 `Applicant`(`td:nth-child(2)`)에 `Seongsu Daily Look` 또는 `seller-dailylook-01`이 포함될 것.
     - 5열 `Monitoring`(`td:nth-child(5)`)에 `span.status.m-none` (`Not started`)이 있을 것.
2. **2차 검증 (`/loans/{loan_id}` 상세 화면, `src/console/templates/loan.html` 기준):**
   - 후보 행의 `/loans/{loan_id}`를 비녹화 컨텍스트에서 열어 아래 3가지를 모두 확인한다.
     - `dl.facts` 내 `<dt>Automatic schedule adjustment</dt>` 바로 다음 `<dd>` 텍스트가 정확히 `Turned on`일 것.
     - `form[action$="/replay"] button[type="submit"]`가 존재하고 `disabled` 속성이 없을 것.
     - 상단 `.actions` 영역에 `Loan repaid` 배지가 없을 것.
3. **후보가 없을 때의 사전 생성 절차 (비녹화 컨텍스트 전용):**
   - 고객 콘솔 `/apply?applicant_id=seller-dailylook-01` (`src/console/templates/apply.html`)로 이동한다.
   - `#apply-submit[data-closed]`가 존재하면(`USD_ORIGINATION_ENABLED` 비활성화) 신규 신청이 닫혀 있으므로 즉시 중단하고 운영자에게 `USD_ORIGINATION_ENABLED=true` 활성화를 요청한다.
   - 열려 있으면 `.consent` 체크박스 3개를 모두 체크하고, `#auto-adjust-consent input[name="auto_adjust"]`를 체크한 뒤 `#apply-submit` (`Apply`)을 클릭한다.
   - 심사역 콘솔에서 방금 생성된 신청의 심사가 완료되면 승인 처리해 `/loans`에 `Not started` + `Turned on` 대출이 생성된 것을 확인한 뒤 2.3의 1\~2차 검증을 다시 통과한다.

---

## 3. Playwright 녹화 엔진 및 3초/7초 리로드 대응 규칙

### 3.1 브라우저 및 뷰포트 설정

- 헤드리스 Chromium 또는 Edge 사용(주소창·탭바·북마크바가 없는 순수 웹 뷰포트 녹화).
- 필수 컨텍스트 옵션:
  - `viewport={"width": 1920, "height": 1080}`
  - `record_video_size={"width": 1920, "height": 1080}`
  - `device_scale_factor=1`
  - `ignore_https_errors=True`
  - `bypass_csp=True` (콘솔 응답의 엄격한 `Content-Security-Policy: ... style-src 'self'` 때문에 커서 오버레이용 `<style>`/`setAttribute("style", ...)`가 차단되는 현상 방지)
  - `storage_state="<workdir>/storageState.json"`
  - `locale="en-US"` (콘솔 UI를 영어 원문으로 고정)

### 3.2 시각 연출(커서·클릭·스크롤)

- **가시 커서 오버레이:** `page.add_init_script(...)`로 18\~22px 반투명 원형 커서 포인터와 클릭 시 짧은 확장 링(ripple)을 주입해, 심사관이 어느 버튼·행을 누르는지 명확히 따라갈 수 있게 한다. (`add_init_script`로 등록해야 3초/7초 전체 리로드 후에도 커서 오버레이가 유지되며, `bypass_csp=True` 또는 `<style>` 태그 없는 CSSOM `el.style.*` + `el.animate(...)` 방식을 사용해 CSP 차단을 피한다.)
- **자연스러운 이동과 체류:** 클릭 전 대상 요소 중심 좌표로 `mouse.move(x, y, steps=18)`으로 300\~500ms 이동 → 250ms 멈춤 → 클릭.
- **부드러운 스크롤:** 카드 전환 시 `element.scrollIntoView({behavior: "smooth", block: "start"})`을 사용하고, 리로드 직후 위치 복원(3.3)에만 `behavior: "instant"`를 써서 상단 점프를 감춘다.

### 3.3 `<meta http-equiv="refresh">` 3종 대응 및 스크롤 고정 규칙

AMA Lending 콘솔 상세 페이지는 HTMX/웹소켓이 아니라 `<meta http-equiv="refresh">` 전체 페이지 리로드를 사용한다(`src/console/templates/loan_sent.html`, `loan.html`).

| 화면 상태 | HTML 메타 태그 / 표식 | 주기 | 에이전트 대응 규칙 |
|---|---|---|---|
| 요청 접수 직후 (`loan_sent.html`) | `<meta http-equiv="refresh" content="1;url=/loans/{id}?since=...">` | 1초 | `Replay 26 post-loan weeks`, `Send decision`, `Continue replay`의 POST 응답은 HTTP `202`로 POST URL(`/loans/{id}/replay` 등) 그대로 `loan_sent.html`을 렌더링한다. 클릭 직후 `page.wait_for_url(re.compile(r"/loans/[^/?#]+\?since="))`처럼 `?since=`까지 앵커링된 정규식으로 상세 복귀를 대기한다. `wait_compress`로 기록. |
| 요청 반영 대기 (`watch_url`) | `<meta http-equiv="refresh" content="7;url=...">` + `Waiting for the request to apply. Checking again every 7 seconds.` | 7초 | 버튼이 `disabled` 잠금 상태이므로 클릭 금지. `timeline.json`에 `wait_compress` 구간으로 기록하고 `watch_url` 안내가 사라질 때까지 대기. |
| 재생 진행 중 (`replay_blocked`) | `<meta http-equiv="refresh" content="3">` + `Replay in progress. Refreshing every 3 seconds.` | 3초 | 매 `load` 이벤트 직후 현재 씬의 목표 앵커(`target_selector`)로 즉시 `scrollIntoView({behavior: "instant", block: "start"})`를 재실행해 스크롤 튐을 차단. 상태 판독도 `load` 완료 직후 1회씩 수행. |

- **클릭 유실 방지:** `replay_blocked` 중에는 재생 진행만 관찰하며 폼 제출을 하지 않는다. 폼 제출(`Replay 26 post-loan weeks`, `Send decision`, `Continue replay`)은 리로드 메타 태그가 없는 안정 상태(`DETAIL_READY`, `PAUSED_COLLECTIONS`, `awaiting_resume`)에서만 실행한다.

### 3.4 타임라인 로그(`timeline.json`) 출력 규약

녹화 스크립트는 영상 시작 시점(`t0 = monotonic()`) 기준으로 각 씬 및 대기 구간의 시작·종료 시각(초)을 `<workdir>/timeline.json`에 JSON 배열로 기록한다. 섹션 6의 `ffmpeg` 후처리는 이 파일을 입력으로 삼아 대기 구간 압축과 자막 타이밍을 자동 계산한다.

```json
[
  {
    "scene_id": "S0",
    "state": "LIST",
    "start_sec": 0.0,
    "end_sec": 8.2,
    "segment_type": "normal",
    "note": "Loans list and select Seongsu Daily Look"
  },
  {
    "scene_id": "S1_WAIT",
    "state": "QUEUED",
    "start_sec": 14.5,
    "end_sec": 31.8,
    "segment_type": "wait_compress",
    "note": "loan_sent.html and Waiting for the request to apply"
  }
]
```

- `segment_type`은 `normal`(1.0x 유지) 또는 `wait_compress`(3\~4x 배속 또는 최대 2\~3초 트림) 두 값만 사용한다.

---

## 4. 실시간 상태 머신 (`seller-dailylook-01`, `Turned on`)

녹화 컨텍스트는 아래 6개 상태를 순서대로 통과하며, 각 상태의 DOM 판정 조건과 예외 종료 조건을 따른다.

```text
LIST ──(대상 행 클릭)──▶ DETAIL_READY ──(Replay 클릭)──▶ QUEUED
  ──(Replaying 감지)──▶ REPLAYING (Normal → Watch → Medium → High Stage 1 → High Stage 2)
  ──(3회차 미납 paused 감지)──▶ PAUSED_COLLECTIONS ──(Approve → awaiting_resume)──▶ RESUMED_AND_END
```

| 상태 코드 | 진입 판정 (DOM / 텍스트) | 목표 앵커(스크롤 대상) | 수행 동작 및 다음 상태 전이 |
|---|---|---|---|
| `LIST` | URL `/loans`, `h1`에 `Post-loan monitoring` 포함 | 페이지 최상단 (`window.scrollTo(0, 0)`) | KPI 카드와 `Loans` 표 체류 후 2.3에서 확정한 `a[href="/loans/{loan_id}"]` 클릭 → `DETAIL_READY` |
| `DETAIL_READY` | URL `/loans/{loan_id}`, `h1 span.status.m-none` (`Not started`), `dl.facts`에 `Automatic schedule adjustment` = `Turned on` | 최상단 KPI + `dl.facts` | `Turned on` 확인 체류 후 `form[action$="/replay"] button[type="submit"]` (`Replay 26 post-loan weeks`) 클릭 → `QUEUED` |
| `QUEUED` | `loan_sent.html` 경유 또는 본문에 `Waiting for the request to apply` 표시 | 페이지 최상단 (`wait_compress` 기록) | `h1 span.status.m-replaying` (`Replaying`)이 나타나거나 KPI `Replay progress`가 `1/26 weeks` 이상이 되면 → `REPLAYING` |
| `REPLAYING` | `h1 span.status.m-replaying` (`Replaying`) 및 `Replay in progress` 표시 | 이벤트·단계에 따라 동적 전환(특정 주차 번호 하드코딩 금지):<br>• 정상→초기 감지: `#watch-journal` (`Watch` 배지 등장)<br>• `Medium` 경보: `section.card.alert-card.alert-medium` 및 유입/잔고 차트<br>• `High` Stage 1: 단일 `section.card.alert-card.alert-high` 내 `Stage 1` · `Low-balance warning` 행<br>• `High` Stage 2: **같은 `section.card.alert-card.alert-high` 카드**에 `Stage 2` · `Applied automatically (pre-consented, aa-v1)` 행 추가 감지 → `Repayment schedule change history` → `Repayment ledger` | 매 3초 리로드마다 일지·경보 카드·자동 발송 표를 추적해 S2\~S5 씬을 녹화. 연속 `High` 주차에도 새 High 카드는 생성되지 않고 첫 High 카드의 `Notices sent automatically for this alert` 표에 `Stage 2` 행이 추가된다. `h1 span.status.m-paused` (`Awaiting officer decision`) 및 `section.card.resume-card`에 `Awaiting collections approval`이 나타나면 → `PAUSED_COLLECTIONS`. (`m-failed` `Replay failed` 발생 시 즉시 중단·에러 기록) |
| `PAUSED_COLLECTIONS` | `h1 span.status.m-paused`, `section.card.resume-card` 내 `Awaiting collections approval` 링크(`a[href^="#"]`) 표시 | 1) `section.card.resume-card`<br>2) 링크 대상 `section#<case_id>.card.alert-card` (`Installment 3 missed`) | `Collections proposal` (`Awaiting officer approval`), `Why officer approval` (`Hardship signal: sales_slump`), `Policy check results`, `Message to send to the customer`를 충분히 체류해 보여 준 뒤, `form[action$="/proposal"]`에서 `input[name="decision"][value="approve"]` 선택 확인 → `button[type="submit"]` (`Send decision`) 클릭 → `watch_url` 대기(`wait_compress`) → `h1 span.status.m-awaiting_resume` (`Awaiting resume confirmation`) 확인 → `RESUMED_AND_END` |
| `RESUMED_AND_END` | `h1 span.status.m-awaiting_resume`, `section.card.resume-card` (`Continue the replay?`) 표시 | 1) 승인 완료된 `#<case_id>`의 `Approved` + `Delivery result` 잠시 확인<br>2) `section.card.resume-card`<br>3) 재개 후 `#watch-journal` | `form[action$="/replay/resume"] button[type="submit"]` (`Continue replay`) 클릭 → `watch_url` 대기(`wait_compress`) → `m-replaying` 재개 및 후속 1\~2주 진행(또는 `Replay completed` / 후속 4회차 미납으로 두 번째 `m-paused` 진입 직후) 확인 후 깔끔히 녹화 종료. |

### 4.1 예외 및 경계 조건 처리 규칙

- **연락 가능 시간 외(`08:00~21:00 KST` 밖) 실행 시 `Deferred` 판정:**
  - `PAUSED_COLLECTIONS`에서 `Approve` 제출 후 `#<case_id>`의 `Delivery result`가 `Sent` 대신 `Deferred (Outside contact hours)`로 표시될 수 있다. 이는 시스템 오류가 아니라 정상 가드레일 동작이므로 실패로 처리하지 말고 정상 진행하며, `timeline.json`의 `S6` 항목 `note`에 `deferred_contact_hours` 플래그를 남겨 섹션 5의 대체 한국어 자막이 적용되도록 한다.
- **13주차 이후 추가 미납 반복 정지 방지:**
  - `seller-dailylook-01`은 4주차 이후 매출이 1/4 수준으로 지속되므로 4\~6회차 상환일에도 추가 미납과 `m-paused`가 발생할 수 있다.
  - `src/console/templates/loan.html` 구조상 `Stop here` 버튼(`form[action$="/replay/stop"]`)은 `m.status == "awaiting_resume"` 상태에서만 표시되고 `m.status == "paused"` 상태에서는 표시되지 않는다.
  - 따라서 `RESUMED_AND_END`에서는 **13주차 승인 → `Continue replay` → 후속 1\~2주 재개 진행 확인**까지만 녹화하고(두 번째 `m-paused`에 진입하면 추가 추심 승인을 반복하지 않고 즉시 종료), 영상이 3분을 초과해 늘어지는 것을 방지한다.
- **재생 오류(`Replay failed`) 및 타임아웃 가드:**
  - `h1 span.status.m-failed` 또는 `.error` 경고가 뜨면 녹화를 중단하고 `dl.facts`의 `Error` 텍스트를 보고한다.
  - `QUEUED` 상태가 90초 이상 지속되거나 `REPLAYING`에서 주차(`processed_week`)가 90초 이상 증가하지 않으면 백엔드 워커 정체로 간주하고 중단한다.

---

## 5. 씬별 카메라 · 체류 · 한국어 자막 표 (`S0`\~`S7`)

편집 완료 기준 총 목표 길이는 약 **156초(2분 36초)**로, 2\~3분 제약 안에 모든 핵심 증거(감지 → L4 자율 조치 → L3 사람 승인 → 재개)를 담는다. 콘솔 UI는 영어 원문을 유지하고, 상단 단계 배지와 하단 자막만 한국어로 오버레이한다.

| 씬 ID | 상태 | 화면 포커스 (DOM 셀렉터 / 스크롤 위치) | 수행 동작 | 편집 후 목표 길이 | 상단 단계 배지 (한국어) | 하단 핵심 자막 (한국어, 1\~2줄) |
|---|---|---|---|---:|---|---|
| `S0` | `LIST` | `/loans` 최상단 KPI 4종 + `Loans` 표 (`table tbody tr`) | 목록 전체를 3초 체류한 뒤 `Seongsu Daily Look` (`Not started`) 행으로 커서 이동 → 1초 정지 → `Loan ID` 링크 클릭 | 8초 | `[1/4 사후 모니터링 시작]` | `승인된 대출 목록에서 Seongsu Daily Look 건을 열어 사후 26주 시뮬레이션을 시작합니다.` |
| `S1` | `DETAIL_READY` → `QUEUED` | `/loans/{loan_id}` 상단 KPI + `dl.facts` (`Automatic schedule adjustment: Turned on`) → `Replay 26 post-loan weeks` 버튼 | `Automatic schedule adjustment: Turned on` 항목 근처로 커서를 잠시 훑어 사전 동의 상태를 보여 준 뒤 `Replay 26 post-loan weeks` 클릭 (`loan_sent.html`·`Waiting for the request to apply` 대기 구간은 후처리에서 2\~3초로 압축) | 12초 | `[1/4 사후 모니터링 시작]` | `자동 상환 일정 조정에 사전 동의(Turned on)된 대출입니다. 26주 사후 거래 재생을 시작합니다.` |
| `S2` | `REPLAYING` (`Normal` → `Watch`) | `#watch-journal` 그래프 및 일지 (`Watch` 배지가 뜬 주차 행, 보통 W4) | 초기 `Normal` 구간 진행을 확인한 뒤 `Watch` 배지와 매출 하락 초기 신호가 뜨는 순간 5초 이상 체류 | 18초 | `[1/4 위험 조기 감지]` | `초기 주차는 정상 흐름을 보였지만, 매출 하락 신호가 처음 포착되며 Watch 단계로 전환됩니다.` |
| `S3` | `REPLAYING` (`Medium` 경보) | `section.card.alert-card.alert-medium` (`Primary cause: Sales slump`) → `Actual vs expected inflow` 및 `4-week balance forecast` 섹션 | `Medium` 경보 카드의 원인과 근거 신호를 8초 체류한 뒤, 유입 실적 대비 차트와 4주 잔고 예측 차트로 부드럽게 스크롤해 현금 흐름 악화를 확인 | 20초 | `[1/4 위험 조기 감지]` | `Medium 경보가 발생했습니다. 정산·은행·마켓 데이터를 교차 검증해 매출 하락(Sales slump)을 주원인으로 특정합니다.` |
| `S4` | `REPLAYING` (`High` · `Stage 1`) | 단일 `section.card.alert-card.alert-high` 카드의 `Notices sent automatically for this alert` 표 (`Stage 1` · `Low-balance warning`) | `Stage 1` · `Low-balance warning` · `Sent` 행을 화면 중앙에 두고 8초 체류(상환일 잔고 부족 예측 → 심사역 개입 없이 자동 경고 발송 + 5일 전 조기 리마인더 활성화) | 20초 | `[2/4 L4 자율 조치]` | `첫 High 경보입니다. L4 자율 정책에 따라 잔고 부족 경고 알림과 5일 전 조기 리마인더가 자동 발송됩니다.` |
| `S5` | `REPLAYING` (`High` · `Stage 2`) | **같은 `section.card.alert-card.alert-high` 카드**의 `Notices sent automatically for this alert` 표에 추가된 `Stage 2` 행 (`Automatic due-date move notice` · `Applied automatically (pre-consented, aa-v1)`) → `Repayment schedule change history` → `Repayment ledger` | 같은 High 카드 표에 새로 추가된 `Stage 2` 사전 동의 자동 적용 행을 8초 체류한 뒤, `Repayment schedule change history` 표와 `Repayment ledger`의 `originally YYYY-MM-DD` 변경 표시를 순차 확인 | 25초 | `[2/4 L4 자율 조치]` | `연속 High 경보로 사전 동의된 2단계 자동 조치가 실행되어 잔여 상환일이 자동 이동되었고, 상환 원장에 즉시 반영됩니다.` |
| `S6` | `PAUSED_COLLECTIONS` (3회차 미납) | 1) `section.card.resume-card` (`Awaiting officer decision`, `Awaiting collections approval`)<br>2) `section#<case_id>.card.alert-card` (`Installment 3 missed`, `Collections proposal`, `Why officer approval`, `Policy check results`, `Message to send to the customer`)<br>3) `form[action$="/proposal"]` | 재생 자동 정지 배너를 4초 보여 준 뒤 `Awaiting collections approval` 링크로 3회차 미납 케이스 카드 이동 → `Why officer approval: Hardship signal: sales_slump`, `Policy check results`, 고객 발송 예정 문구를 충분히 체류 → `Approve (send the proposed message as is)` 확인 후 `Send decision` 클릭 → 반영 후 `Approved` 및 `Delivery result` 확인 | 35초 | `[3/4 L3 심사역 승인]` | **기본(1부, 0\~22초):** `3회차 미납이 발생했지만 매출 하락(Hardship signal)이 있어 자동 발송을 멈추고 심사역 승인을 요청합니다.`<br>**기본(2부, 22\~35초):** `정책 검증 결과와 발송 문구를 검토한 뒤 심사역이 승인(Approve)하면 추심 안내가 실행됩니다.` |
| `S7` | `RESUMED_AND_END` | 1) `section.card.resume-card` (`Continue the replay?`, `Continue replay` 버튼)<br>2) 재개 후 `#watch-journal` 및 상단 KPI | `Continue replay` 클릭 → `watch_url` 대기 압축 → `Replaying` 상태 복귀 및 후속 1\~2주 진행 화면을 6초 보여 준 뒤 마무리 요약 배너 오버레이 + 1초 페이드아웃으로 종료 | 18초 | `[4/4 모니터링 재개]` | `심사역 승인 후 사후 모니터링이 즉시 재개됩니다. AMA Lending 에이전트는 위험 감지·자율 조치·사람 승인 가드레일을 통합 실행합니다.` |

### 5.1 씬별 세부 촬영 및 자막 예외 규칙

- **S4·S5에서 단일 High 카드와 3초 리로드 처리:** 백엔드(`src/agents/incident.py`, `src/orchestrator/journey/monitoring.py`)는 같은 사건의 연속 `High` 주차에 새 High 카드를 만들지 않고 첫 `section.card.alert-card.alert-high`의 `Notices sent automatically for this alert` 표에 `Stage 2` 행을 덧붙인다. 따라서 S4는 해당 표에 `Stage 1` 행이 등장했을 때, S5는 같은 표에 `Stage 2` + `Applied automatically (pre-consented, aa-v1)` 행이 추가됐을 때를 기준으로 촬영한다. 만약 재생 속도가 빨라 S4를 포착하기 전에 `Stage 1`과 `Stage 2`가 함께 나타났다면, 해당 표에서 `Stage 1` 행(S4) → `Stage 2` 행(S5) → `Repayment schedule change history` → `Repayment ledger` 순으로 순서대로 스크롤해 모든 증거를 포착한다.
- **S6 연락 가능 시간 외(`08:00~21:00 KST` 밖) `Deferred` 대체 자막:**
  - `timeline.json`의 `S6` 항목 `note`에 `deferred_contact_hours`가 기록된 경우, S6 2부 자막을 아래 문구로 교체한다.
  - 대체 자막: `심사역 승인이 완료되었습니다. 연락 가능 시간(08~21시 KST) 가드레일에 따라 발송이 예약(Deferred) 처리됩니다.`
- **S7 마무리 배너:** 마지막 4초 동안 화면 하단 자막과 함께 반투명 요약 배너(`위험 감지(Watch·Medium) → L4 자율 알림·자동 일정 이동(High Stage 1·2) → L3 심사역 승인·재개(3회차 미납)`)를 표시하고 1초 페이드아웃한다.

---

## 6. `ffmpeg` 후처리 편집 규칙

### 6.1 Windows `ffmpeg` / `ffprobe` 탐색 규칙

Windows 환경에서는 `ffmpeg`가 기본 `PATH`에 없을 수 있다. 후처리 스크립트는 아래 순서로 실행 파일을 탐색한다.

1. `shutil.which("ffmpeg")` 및 `shutil.which("ffprobe")`
2. 미발견 시 `%LOCALAPPDATA%\Programs\ffmpeg\*\bin\ffmpeg.exe` (및 같은 폴더의 `ffprobe.exe`) 글롭 검색
3. 여전히 없으면 `ffmpeg` 미설치 오류를 출력하고 중단한다.

### 6.2 `timeline.json` 기반 구간 압축 (2\~3분 목표)

원본 `raw.webm`에는 `loan_sent.html`, `Waiting for the request to apply`(7초 주기), 변화 없는 3초 리로드 대기 시간이 포함되어 3\~5분 이상 길어질 수 있다. `timeline.json`의 각 구간을 아래 규칙으로 잘라 이어 붙인다(`trim` + `setpts` + `concat`).

- `segment_type == "normal"`: 배속 `1.0x` 유지 (`setpts=PTS-STARTPTS`). 단, 한 씬의 무변화 구간이 섹션 5 목표 길이의 1.5배를 넘으면 앞뒤 전환부를 남기고 중간 무변화 구간을 트리밍한다.
- `segment_type == "wait_compress"`: `setpts=(PTS-STARTPTS)/4.0` (4배속)을 적용하되, 압축 후 길이가 `3.0초`를 넘으면 앞 1.5초 + 뒤 1.5초만 남겨 총 `3.0초` 이내로 상한을 건다.
- 전체 결합 길이가 `180초`를 초과하면 `S2`\~`S5` 사이의 주차 증가 대기(`REPLAYING` 중 새 경보 없는 리로드 구간)를 우선 `2.5x~3.0x`로 추가 압축해 `120~180초` 범위에 맞춘다.

### 6.3 한국어 단계 배지 및 하단 자막 번인 (ASS 규격)

Windows에서 폰트를 생략하면 한글이 `□□□`로 깨지므로, 반드시 **ASS(`.ass`) 자막 파일**에 명시적 한글 폰트(`Malgun Gothic`, Windows 기본 경로 `C:\Windows\Fonts\malgun.ttf`, Linux 폴백 `Noto Sans CJK KR`)를 지정해 `ass=` 필터로 번인한다. (`drawtext` 필터를 쓸 경우에도 `fontfile='C\:/Windows/Fonts/malgun.ttf'`를 명시한다.)

```ini
[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: StageBadge,Malgun Gothic,30,&H00FFFFFF,&H000000FF,&H3037291F,&H00000000,-1,0,0,0,100,100,0,0,3,12,0,9,36,40,28,1
Style: Caption,Malgun Gothic,38,&H00FFFFFF,&H000000FF,&H40000000,&H00000000,-1,0,0,0,100,100,0,0,3,14,0,2,80,80,36,1
```

- `StageBadge` (`Alignment=9`, 우상단): 콘솔 좌상단 브레드크럼(`Home › Post-loan monitoring`)과 겹치지 않도록 우상단 여백(`MarginR=40, MarginV=28`)에 배치한다. ASS `BorderStyle=3`에서는 `OutlineColour`가 박스 채우기 색이며 `&HAABBGGRR` 순서(다크 슬레이트 `#1F2937` → `&H3037291F`)로 지정한다.
- `Caption` (`Alignment=2`, 하단 중앙): `BorderStyle=3`과 `OutlineColour=&H40000000`(약 75% 불투명 검정 박스) 위의 흰색 굵은 한글(`38px`, `MarginV=36`), 한 줄 최대 42자 내외(최대 2줄)로 줄바꿈해 하단 버튼과 겹치지 않게 한다.
- Windows `ffmpeg` 필터 경로 주의: `ass='C\:/Users/.../captions.ass'`처럼 드라이브 콜론을 `\:`로 이스케이프하고 슬래시(`/`)를 사용한다.

### 6.4 최종 인코딩 커맨드 템플릿

구간 압축이 완료된 중간 파일 `edited.mp4`에 한국어 자막과 종료 페이드아웃을 적용해 최종 `postloan-demo-dailylook.mp4`를 생성한다. (`<TOTAL_MINUS_1>`은 총 길이에서 1초를 뺀 시작 시각)

```powershell
& $ffmpeg -y -i "$workdir\edited.mp4" `
  -vf "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=30,ass='$assEscaped',fade=t=out:st=$fadeStart:d=1" `
  -c:v libx264 -pix_fmt yuv420p -crf 20 -preset medium -movflags +faststart -an `
  "$workdir\postloan-demo-dailylook.mp4"
```

---

## 7. 완료 검증 체크리스트 (에이전트 자가 검수)

최종 영상 파일이 생성되었다고 바로 완료 보고하지 말고, 아래 메타데이터·키프레임·보안 3단계 검증을 모두 통과해야 작업을 마친다.

### 7.1 `ffprobe` 메타데이터 검증

```powershell
& $ffprobe -v error -select_streams v:0 `
  -show_entries stream=codec_name,pix_fmt,width,height,r_frame_rate `
  -show_entries format=duration -of json "$workdir\postloan-demo-dailylook.mp4"
```

- 합격 조건: `codec_name == "h264"`, `pix_fmt == "yuv420p"`, `width == 1920`, `height == 1080`, `r_frame_rate == "30/1"`, `120.0 <= float(duration) <= 180.0`.

### 7.2 씬별 키프레임 PNG 추출 및 시각 검수

편집 후 각 씬(`S0`\~`S7`)의 대표 중앙 시점(`t_sec`)과 영상 첫 프레임(`0.5초`)에서 PNG 이미지를 추출해 직접 열어 확인한다.

```powershell
# 예: S0~S7 대표 시점 배열($stamps)에 대해 프레임 추출
foreach ($item in $stamps) {
  & $ffmpeg -y -ss $item.sec -i "$workdir\postloan-demo-dailylook.mp4" -frames:v 1 "$workdir\qa_frames\$($item.id).png"
}
```

### 7.3 최종 합격 체크리스트 (8항목 모두 충족 필수)

- [ ] **첫 프레임 검증 (`0.5초` / `S0.png`):** `/loans` 목록 화면이 즉시 보이며 `/login`, 비밀번호 입력창, 브라우저 주소창·탭바·북마크바가 전혀 노출되지 않았다.
- [ ] **사전 동의 확인 (`S1.png`):** `Seongsu Daily Look` 상세 화면에 `Automatic schedule adjustment` = `Turned on`이 선명히 보인다.
- [ ] **조기 감지 확인 (`S2.png`, `S3.png`):** `Watch` 및 `Medium` 경보(`Primary cause: Sales slump`)와 유입/잔고 차트가 식별 가능하다.
- [ ] **L4 자율 조치 확인 (`S4.png`, `S5.png`):** 단일 High 경보 카드의 `Notices sent automatically for this alert` 표에서 `Stage 1` `Low-balance warning` 자동 알림과 `Stage 2` `Automatic due-date move notice` (`Applied automatically (pre-consented, aa-v1)`), 그리고 `Repayment schedule change history` 및 `Repayment ledger`의 `originally YYYY-MM-DD` 변경이 확인된다.
- [ ] **L3 심사역 승인 확인 (`S6.png`):** `Awaiting officer decision` 배너와 `Installment 3 missed` 케이스 카드의 `Collections proposal`, `Why officer approval` (`Hardship signal`), `Policy check results`, `Approve` 승인 후 결과(`Approved` + `Sent` 또는 `Deferred`)가 확인된다.
- [ ] **재개 및 종료 확인 (`S7.png`):** `Continue replay` 실행 후 `Replaying` 진행 화면과 마무리 요약 배너가 정상 표시된 뒤 페이드아웃으로 끝난다.
- [ ] **한국어 오버레이 품질:** 모든 추출 프레임에서 상단 단계 배지와 하단 자막이 한글 깨짐(`□□□`), 좌우 잘림, 콘솔 핵심 버튼 가림 없이 또렷하게 읽힌다.
- [ ] **보안 및 임시 파일 정리:** `<workdir>/storageState.json`이 삭제되었고, 저장소(`git status`)에 임시 녹화 파일·프레임·비밀번호가 전혀 남아 있지 않다.

---

## 8. 모드 B: 2건 대비 원테이크 심사자 관점 데모 (권장, 90\~120초)

단일 대출의 26주 실시간 재생(모드 A)은 3초 리로드 대기와 4회 연속 미납 승인 루프로 화면이 위아래로 반복 이동하기 쉽다. 고객·심사관 발표용으로는 **사전 준비된 2건의 대출을 `/loans` 상단에 나란히 두고 위→아래 단일 스크롤 + 라이브 승인 1회로 촬영하는 모드 B**를 권장한다.

### 8.1 사전 스테이징 조건 (비녹화 컨텍스트)

- **실행 시간대:** 가능하면 `08:00~21:00 KST` 연락 가능 시간 내에 준비·녹화해 두 건 모두 `Delivery result: Sent`가 표시되도록 한다.
- **Case 1 (`Bundang Pet Care Shop` / `seller-petcare-16`):**
  1. 고객 콘솔 `/apply?applicant_id=seller-petcare-16`에서 신청 후 심사 승인.
  2. `/loans/{case1_id}`에서 26주 재생을 끝까지 완료한다.
  3. 합격 상태: `Replay completed`, `26/26 weeks`, `Alerts: 0`, `Loan repaid`, 1회차 추심 카드에 `Sent by agent (auto, pre-approved script)`, `Policy check results` 5/5 Pass, `Delivery result: Sent` (심사자 결정 폼 없음).
- **Case 2 (`Seongsu Daily Look` / `seller-dailylook-01`):**
  1. 고객 콘솔 `/apply?applicant_id=seller-dailylook-01`에서 `auto_adjust` 포함 4개 체크박스를 모두 체크해 신청 후 심사 승인 (`Automatic schedule adjustment: Turned on`).
  2. `/loans/{case2_id}`에서 26주 재생을 시작하고 **14주차 첫 미납 일시 정지(`Awaiting officer decision`) 상태까지**만 진행해 둔다.
  3. 합격 상태: `/loans` 최상단 1행에 Case 2(`Awaiting officer decision`, `Alerts: 2`), 2행에 Case 1(`Replay completed`, `Alerts: 0`)이 나란히 배치되고, Case 2에는 Stage 2 `aa-v1` 자동 상환일 이동과 3회차 미납 `Collections proposal: Awaiting officer approval` (`Hardship signal: revenue_shock · sales_slump · severity_high`)가 준비되어 있어야 한다.

### 8.2 원테이크 촬영 동선 및 자막·배지 규격

한 번의 연속 녹화에서 스크롤을 항상 **위→아래 단방향**으로만 이동하며, `Send decision` 제출 후 Service Bus 반영 폴링 구간만 `ffmpeg`에서 1회 트리밍해 총 길이를 **90\~120초(기준 115초)**로 맞춘다.

| 구간 | 편집 후 시각 | 우상단 단계 배지 (색상) | 화면 포커스 및 핵심 메시지 |
|---|---|---|---|
| `S1` | `0:00~0:11` | `▶ 심사자 모니터링 · 포트폴리오 대비` (네이비) | `/loans` 1\~2행에서 자동 종결 건(Alerts 0)과 승인 대기 건(Alerts 2)을 나란히 대비한 뒤 Case 1 클릭 |
| `S2~S3` | `0:11~0:44` | `▶ Case 1 · 에이전트 자동 처리` (청록) | Case 1 상단 KPI(`Loan repaid`) → `Repayment ledger`(5영업일 내 재출금 완납) → `Sent by agent (auto, pre-approved script)` · 정책 5/5 Pass · `Delivery result: Sent` |
| `S4~S5a` | `0:44~0:59` | `▶ Case 2 · 심사자 경보 확인` (네이비) | 사이드바 `Post-loan monitoring` → Case 2 진입 · `14/26 weeks` 일시 정지 · `Alerts: 2` · `Automatic schedule adjustment: Turned on` · `Agent watch journal` |
| `S5b~S5c` | `0:59~1:22` | `▶ Case 2 · 에이전트 자동 선제조치` (청록) | `Repayment schedule change history` (`Applied automatically (pre-consented, aa-v1)`) + 매출 급락 그래프 → `Alert · week 8 · High` 및 Stage 1·2 자동 통지 이력 |
| `S6` | `1:22~1:44` | `▶ Case 2 · 심사자 개입 승인` (크림슨) | 3회차 미납 `Collections proposal` (`Why officer approval: Hardship signal`) · 정책 6/6 Pass · 발송 문구 검토 → `Approve` 라디오 선택 및 `Send decision` 라이브 클릭 |
| `S7` | `1:44~1:55` | `▶ 심사자 최종 검증 · 발송 완료` (네이비) | 반영 완료 카드에서 `Collections proposal Approved` · `Officer decision: Approved` · `Delivery result: Sent` 최종 확인 |

### 8.3 하단 자막 바 및 역할별 색상 규약

- **하단 자막 바 (`ffmpeg drawbox`):** 좌측 다크 사이드바(`x=0..236`)를 가리지 않도록 본문 영역 하단(`x=236:y=1006:w=1684:h=74`, 상단 `2px` 블루 악센트 라인 `#3B82F6`)에만 반투명 네이비 바(`0x0F172A@0.92`)를 배치한다.
- **우상단 단계 배지 (`Alignment=9`, `MarginR=24, MarginV=18`):** 콘솔 우측 여백에 배치해 상단 버튼과 겹치지 않게 하며, 역할에 따라 3색으로 구분한다.
  - 심사자 모니터링/확인/최종 검증 (`StageReview`): 네이비 배경 + 본문 태그 `[심사자 모니터링]`/`[심사자 확인]`/`[심사자 최종 검증]` 하늘색(`#93C5FD`)
  - 에이전트 자동 처리/선제조치 (`StageAuto`): 청록 배경(`#0F766E`) + 본문 태그 `[에이전트 자동 진행]` 민트색(`#5EEAD4`)
  - 심사자 개입 승인 (`StageHuman`): 크림슨 배경(`#991B1B`) + 본문 태그 `[심사자 개입]` 코럴색(`#FCA5A5`)
- **글리프 주의:** `Malgun Gothic` ASS 렌더링에서 `✔`(`U+2714`) 대신 `(Pass)` 또는 `통과`를 사용하고, 단계 배지 화살표는 `▶`(`U+25B6`)를 사용한다.
- **실측 검증 기준 (2026-12-06):** `postloan-two-case-demo.mp4` (`1920x1080`, `30fps`, `115.6초`, `14.2 MB`, `H.264 yuv420p`, `faststart`), Case 1 `app-20261206-b6160b` · Case 2 `app-20261206-1413e9` 기준 6개 키프레임 시각 검수 통과.

### 8.4 영문 심사관 발표본(영어 나래이션 + 1:1 영문 자막 바) 현지화

한국어 무음 원본(`postloan-two-case-demo.mp4`)을 보존한 상태에서 라이브 콘솔을 재녹화하지 않고 캡스톤 심사관용 영문 발표본(`postloan-two-case-demo-en.mp4` + `postloan-two-case-demo-en.en.srt`)을 제작하는 후처리 절차다.

- **단일 SRT 기반 1:1 대사·자막 정합:** 먼저 15개 영어 큐가 2줄 이하로 정리된 `postloan-two-case-demo-en.en.srt`를 작성하고, 같은 큐 텍스트를 `edge-tts` 발화와 하단 자막 렌더링에 그대로 사용해 음성과 화면 자막이 문장 단위로 1:1 일치하게 맞춘다.
- **음성 합성 (`edge-tts`) 및 슬롯 싱크:** Python `edge-tts`의 `en-US-AvaMultilingualNeural` 음성(`rate="+0%"`)으로 15개 큐를 합성하고 앞뒤 TTS 무음 패딩(`-45dB`)을 `silenceremove`로 제거한다. (`rg-amalend`의 `ais-<접미사>`는 사설망 전용이라 로컬 직접 호출 불가) 각 큐의 여유 시간(`headroom >= 0.15초`)을 확보하며 초과 시 최대 `atempo <= 1.08`까지만 보정한다.
- **마스터 오디오 믹싱:** `ffmpeg` `adelay` + `amix=inputs=15:duration=longest:dropout_transition=0:normalize=0` (`normalize=0` 필수: 기본값 `1`은 15입력 평균 감쇠 유발) + `apad=whole_dur=115.60,atrim=0:115.60` + `loudnorm=I=-16:TP=-1.5:LRA=11`을 적용해 `AAC 192k 48000 Hz 2ch`로 인코딩하고 `volumedetect`로 클리핑 없음(`max_volume <= -1.0 dB`)을 검증한다.
- **전용 하단 자막 바(Pillow 2줄 렌더링) 및 우상단 영문 배지:**
  - 기존 한국어 하단 바(`y=1006..1080`)를 `crop=1920:1006:0:0`으로 제거한 뒤 전체 폭 `#0F172A` 전용 자막 바(`1920x120`, 상단 `1px #334155` 구분선)를 하단에 붙여 최종 해상도를 `1920x1126`으로 구성한다.
  - 각 SRT 큐를 Pillow(`C:\Windows\Fonts\seguisb.ttf`, `32px`, 최대 폭 `1760px`, 최대 2줄, 줄 간격 `12px`, 흰색 `#FFFFFF` 중앙 정렬) PNG로 렌더링해 `overlay=0:1006:enable='between(t,start,end)'`로 번인한다.
  - 우상단 한국어 배지 여백은 전 구간 `#F6F7FC` 단색이므로 `drawbox=x=1500:y=0:w=420:h=76:color=0xF6F7FC@1.0:t=fill`로 가리고 `Segoe UI` 3색 영문 단계 배지(`StageReview`/`StageAuto`/`StageHuman`)를 번인한다.
- **실측 검증 기준 (2026-12-13):** `postloan-two-case-demo-en.mp4` (`1920x1126`, `30fps`, `115.60초`, `17.0 MB` / `17,805,601 bytes`, `H.264 yuv420p crf 18`, `AAC 48000 Hz 2ch 192k`, `faststart`) + `postloan-two-case-demo-en.en.srt` (`15 cues`, `max_line_px 1183 <= 1760`), 전 구간 `atempo` `1.000`\~`1.034` · 최소 여유 `0.15초` · `mean_volume -19.8 dB` / `max_volume -2.2 dB`, 대표 키프레임 시각 검수 통과.

### 8.5 라이브 26주 주별 진행 재녹화 (`Agent watch journal` 메인 포커스 + `Medium` 경보 라이브 확인 + 하단 섹션 워크스루 + Case 2 라이브 승인)

8.4절의 완료본 후처리 대신 **라이브 콘솔에서 `0/26` → `26/26` 주별 변화를 직접 녹화**해야 할 때는 아래 절차로 진행한다.

- **전제 조건 (인프라 일시 기동·원복):** 녹화 직전 `rg-amalend`의 `agw-amalend`를 기동(`az network application-gateway start`)하고 로컬 공인 IP의 `waf-amalend` 허용을 확인한다. 콘솔이 사설 인증서를 쓰므로 Playwright 컨텍스트에 `ignore_https_errors=True`를 지정하고, 녹화가 끝나는 즉시 `agw-amalend`를 다시 `Stopped` 상태로 원복한다.
- **Case 1 셀러 선택 시 7일 연락 한도 주의:** `seller-petcare-16`(`MISSED_DEBIT`)은 시뮬레이션 1회차 납기일이 고정(`2027-01-06`)되어 있어 같은 Cosmos DB 환경에서 반복 녹화 시 공정추심 7일 7회 한도(`weekly_limit`, 7/7)에 걸려 5주차에 `Awaiting officer approval`로 일시 정지될 수 있다. DB를 변경하지 않고 무중단 `0/26 → 26/26` 완주를 촬영할 때는 `STABLE` 시나리오 셀러인 **`Gapyeong Camp Gear`(`seller-campgear-23`)**를 사용한다.
- **`Agent watch journal` 메인 포커스 유지 & `Medium` 경보 라이브 확인:**
  - Case 1 재생 중에는 `<meta http-equiv="refresh" content="3">`로 3초마다 화면 상단(`scrollY=0`)으로 리로드되므로, Playwright `add_init_script`에 `MutationObserver`와 `sessionStorage` 기반 스크롤 핀(`#watch-journal` 상단 `-14px` 고정)을 적용해 `Weekly signals and cash headroom` SVG 차트와 최신 주차가 맨 위에 쌓이는 저널 로그(`ul.claims.journal`)가 리로드 중에도 메인 뷰포트에 유지되도록 한다.
  - `W1`\~`W6` 실시간 진행 중 6주차 `Medium` 경보가 차트와 저널에 기록되면, 상단 `Alert card` 링크를 라이브로 클릭해 `Alert · week 6 · Medium`(`Primary cause: Sales slump`, `For officer review · no borrower contact made for this alert`) 카드를 화면에서 직접 확인한다.
  - 이후 `W9`\~`W26` 후반 진행은 `Agent watch journal`에 포커스를 고정한 채 `2.0x` 타임랩스로 압축해 주간 차트와 저널 로그가 `Medium → Watch`(W20)로 회복하며 26주차까지 진행되는 과정을 보여주고, 3초 리로드 직후 순간적으로 발생하는 `scrollY=0` 깜빡임 프레임은 `ffmpeg` 편집 시 제거한다.
- **완료 후 하단 섹션별 단방향 워크스루:** `26/26 Loan repaid` 도달 후 상단 KPI(`Repaid 6/6`, `Alerts: 1 · High 0 · Medium 1`) → `Agent watch journal` 26주 전체 곡선(`W20` `Medium → Watch` 자동 회복) → `Approval basis` & `Full ledger` → `Repayment ledger`(1\~6회차 전액 `$833` `Paid`, 미납 `0`) → `Actual vs expected inflow`(주간 유입 막대 vs 심사 기준선) → `4-week balance forecast`(최소 예상 잔고 `$7,018`, 부족액 `None`) 순서로 하단 각 항목을 위→아래로 매끄럽게 설명한다.
- **Case 2 라이브 승인 대비:** `Seongsu Daily Look`(`seller-dailylook-01`, `Automatic schedule adjustment: Turned on`)이 `13/26 weeks` `Awaiting officer decision`(`Alerts: 2`, `High 1 · Medium 1`, `Repaid 2/6 · Missed 1`)에서 대기 중인 화면으로 전환해 `Agent watch journal` → `Actual vs expected inflow` & `4-week balance forecast` → `Alert · week 5 Medium / week 7 High` → `Installment 3 missed` 추심 제안(`Why officer approval: Hardship signal: revenue_shock · sales_slump · severity_high`, 정책 6/6 `Pass`)을 검토한 뒤 `Approve` + `Send decision`을 라이브 클릭해 `Officer decision: Approved` · `Delivery result: Sent`와 상단 `Awaiting resume confirmation` / `Continue replay` 배너를 확인한다.
- **배지 글리프 주의:** Pillow(`seguisb.ttf`)로 우상단 영문 단계 배지를 렌더링할 때 유니코드 `▶`(`U+25B6`)는 글리프 미지원(`□`)이 발생할 수 있으므로 `ImageDraw.polygon` 벡터 삼각형으로 직접 그린다. (`Medium` 경보 구간에는 앰버 배지 추가)
- **실측 검증 기준 (2026-12-14 라이브 재녹화 v3.1):**
  - 산출물: `postloan-two-case-demo-en.mp4` (`1920x1126`, `30fps`, `170.90초` / `2분 50.9초`, `29.69 MiB` / `31,131,251 bytes`, `H.264 yuv420p crf 17`, `AAC 48000 Hz 2ch 192k`, `faststart`) + `postloan-two-case-demo-en.en.srt` (`21 cues`, `max_line_px 1730.0 <= 1760`)
  - 실측 케이스: Case 1 `app-20261213-7dabc4` + `W9`\~`W26` `Agent watch journal` 타임랩스 `app-20261214-a2ae78` (`Gapyeong Camp Gear` / `seller-campgear-23`, `0/26 → 26/26 Loan repaid`, `#watch-journal` 메인 포커스 고정 · `W6 Medium` 경보 라이브 클릭 확인 · `W9`\~`W26` `2.0x` 저널 타임랩스 · 하단 전 섹션 워크스루) · Case 2 `app-20261213-f0e11a` (`Seongsu Daily Look` / `seller-dailylook-01`, `13/26` `Hardship signal` 라이브 승인 `Approved` + `Delivery result: Sent`)
  - 음성·자막 지표: `en-US-AvaMultilingualNeural`, Case 1 전 구간 `atempo` `1.000`\~`1.046` (`<= 1.06`, Cue 7 무보정 `1.000`), 전체 최소 큐 간격 `0.360초` (`>= 0.35초`), `mean_volume -19.9 dB` / `max_volume -1.9 dB`, 전후 접합 8프레임 시각 QA 통과, `agw-amalend` `Stopped` 원복 확인.




