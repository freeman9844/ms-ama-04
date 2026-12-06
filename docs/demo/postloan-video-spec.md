# AMA Lending 사후 26주 대출 모니터링 데모 영상 녹화 플레이북

> **문서 목적:** AI 에이전트가 Playwright(화면 녹화)와 `ffmpeg`(편집·자막 번인·검수)를 사용해 심사관용 사후 26주 모니터링 데모 영상을 처음부터 끝까지 재현성 있게 자동 제작하기 위한 단일 실행 명세다.

---

## 1. 개요 및 최종 영상 규격

### 1.1 데모 핵심 스토리

이 영상은 참고 영상(`비디오 프로젝트.mp4`, `/loans` 목록 진입 → 26주 실시간 재생 화면 녹화)의 화면 흐름을 바탕으로, **에이전트가 사후 위험을 조기에 감지하고 자율 조치(L4)와 심사역 승인(L3)을 구분해 실행하는 전 과정**을 심사관에게 2\~3분 안에 보여 준다.

- **대상 시나리오:** `Seongsu Daily Look` (`seller-dailylook-01`, `SALES_SLUMP`, 사전 동의 `Automatic schedule adjustment: Turned on`)
- **핵심 전환 흐름:**
  1. **정상 → 조기 감지:** W1\~W3 `Normal` → W4 매출 하락(`Watch`) → W5 `Medium` 경보(`Primary cause: Sales slump`)
  2. **L4 자율 조치 (사전 승인·사전 동의):** W8 첫 `High` 경보 → 1단계 `Low-balance warning` 자동 발송 + 5일 전 조기 리마인더 활성화 → W9 연속 `High` 경보 → 2단계 `Automatic due-date move notice`로 잔여 상환일 **자동 이동** (`Applied automatically (pre-consented, aa-v1)`)
  3. **L3 심사역 승인 (사람 개입 가드레일):** W13 전후 3회차 미납(`Installment 3 missed`) → 추심 에이전트 제안서 작성 → `Why officer approval: Hardship signal: sales_slump`로 자동 발송 차단·재생 자동 정지(`Awaiting officer decision`) → 심사역 `Approve` → `Continue replay`로 모니터링 재개

### 1.2 최종 산출물 규격

| 항목 | 필수 규격 | 비고 |
|---|---|---|
| 시작 화면 (0초 프레임) | `https://amalend-gaz7yh2zic7zc.koreacentral.cloudapp.azure.com/loans` | `/login`·비밀번호·브라우저 주소창/탭바 노출 금지 |
| 해상도 / 프레임레이트 | `1920x1080` / `30 fps` | `device_scale_factor=1`, 크롭·여백 왜곡 없음 |
| 컨테이너 / 비디오 코덱 | `MP4` / `H.264` (`libx264`, `yuv420p`, `faststart`) | Windows/macOS/브라우저 공통 재생 보장 |
| 오디오 | 무음 (`-an`) | 음성 내레이션 없음; 자막·배너만으로 이해 가능해야 함 |
| 목표 길이 | `120\~180초` (2분\~3분) | `0/26` 대기·무변화 리로드 구간은 후처리에서 컷/배속 |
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

1. **진입 URL 도달성 및 WAF 확인:** `https://amalend-gaz7yh2zic7zc.koreacentral.cloudapp.azure.com/loans` 요청 시 HTTP `403`이 반환되면 현재 공인 IP가 App Gateway WAF 허용 목록에 없는 상태다. 즉시 중단하고 운영자에게 IP 등록을 요청한다(`docs/demo/fallback.md` 참고).
2. **장애 주입 해제 확인:** 사전 데모나 테스트에서 장애 주입(`ops fault`)이 켜져 있으면 에이전트가 fallback으로 떨어지거나 오류가 발생할 수 있다. 가능하면 실행 전 정상 상태임을 확인한다.

### 2.2 비녹화 인증 절차 (`storageState.json` 생성)

`/loans`는 비인증 상태에서 `/login`으로 리다이렉트된다. 로그인 과정이 영상에 찍히지 않도록 인증은 반드시 **별도 비녹화 컨텍스트**에서 완료한다.

1. 비밀번호는 실행 시점에만 환경 변수 `CONSOLE_DEMO_PASSWORD` 또는 `azd env get-value CONSOLE_DEMO_PASSWORD` 출력에서 메모리 변수로 읽는다.
2. `record_video_dir`를 지정하지 않은 Playwright 컨텍스트를 열고 `/login`으로 이동한다.
3. 로그인 폼(`src/console/templates/login.html` 기준)을 제출한다.
   - 폼: `form.login-form[action="/login"]`
   - 아이디: `input[name="username"]` → `demo.officer`
   - 비밀번호: `input[name="password"]` → 조회한 비밀번호 값
   - 제출: `button[type="submit"]` (`Sign in`)
4. 리다이렉트 후 `/loans` 페이지에 `h1` 텍스트 `Post-loan monitoring`이 표시되는지 확인한다.
5. `context.storage_state(path="<workdir>/storageState.json")`으로 세션을 저장하고 비녹화 컨텍스트를 닫는다.
6. 이후 녹화 컨텍스트는 `storage_state="<workdir>/storageState.json"`으로 열어 첫 `page.goto("https://amalend-gaz7yh2zic7zc.koreacentral.cloudapp.azure.com/loans")`가 곧바로 `/loans`를 렌더링하게 한다. 만약 `/login`으로 리다이렉트되면 세션이 만료된 것이므로 즉시 중단한다.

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
  - `storage_state="<workdir>/storageState.json"`
  - `locale="en-US"` (콘솔 UI를 영어 원문으로 고정)

### 3.2 시각 연출(커서·클릭·스크롤)

- **가시 커서 오버레이:** `page.add_init_script(...)`로 18\~22px 반투명 원형 커서 포인터와 클릭 시 짧은 확장 링(ripple)을 주입해, 심사관이 어느 버튼·행을 누르는지 명확히 따라갈 수 있게 한다. (`add_init_script`로 등록해야 3초/7초 전체 리로드 후에도 커서 오버레이가 유지된다.)
- **자연스러운 이동과 체류:** 클릭 전 대상 요소 중심 좌표로 `mouse.move(x, y, steps=18)`으로 300\~500ms 이동 → 250ms 멈춤 → 클릭.
- **부드러운 스크롤:** 카드 전환 시 `element.scrollIntoView({behavior: "smooth", block: "start"})`을 사용하고, 리로드 직후 위치 복원(3.3)에만 `behavior: "instant"`를 써서 상단 점프를 감춘다.

### 3.3 `<meta http-equiv="refresh">` 3종 대응 및 스크롤 고정 규칙

AMA Lending 콘솔 상세 페이지는 HTMX/웹소켓이 아니라 `<meta http-equiv="refresh">` 전체 페이지 리로드를 사용한다(`src/console/templates/loan_sent.html`, `loan.html`).

| 화면 상태 | HTML 메타 태그 / 표식 | 주기 | 에이전트 대응 규칙 |
|---|---|---|---|
| 요청 접수 직후 (`loan_sent.html`) | `<meta http-equiv="refresh" content="1;url=/loans/{id}?since=...">` | 1초 | `Replay 26 post-loan weeks`, `Send decision`, `Continue replay` 클릭 직후 `page.wait_for_url(re.compile(r"/loans/[^/?]+"))`로 상세 복귀 대기. `wait_compress`로 기록. |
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
  ──(Replaying 감지)──▶ REPLAYING (W1→W4→W5→W8→W9)
  ──(W13 전후 paused 감지)──▶ PAUSED_COLLECTIONS ──(Approve → awaiting_resume)──▶ RESUMED_AND_END
```

| 상태 코드 | 진입 판정 (DOM / 텍스트) | 목표 앵커(스크롤 대상) | 수행 동작 및 다음 상태 전이 |
|---|---|---|---|
| `LIST` | URL `/loans`, `h1`에 `Post-loan monitoring` 포함 | 페이지 최상단 (`window.scrollTo(0, 0)`) | KPI 카드와 `Loans` 표 체류 후 2.3에서 확정한 `a[href="/loans/{loan_id}"]` 클릭 → `DETAIL_READY` |
| `DETAIL_READY` | URL `/loans/{loan_id}`, `h1 span.status.m-none` (`Not started`), `dl.facts`에 `Automatic schedule adjustment` = `Turned on` | 최상단 KPI + `dl.facts` | `Turned on` 확인 체류 후 `form[action$="/replay"] button[type="submit"]` (`Replay 26 post-loan weeks`) 클릭 → `QUEUED` |
| `QUEUED` | `loan_sent.html` 경유 또는 본문에 `Waiting for the request to apply` 표시 | 페이지 최상단 (`wait_compress` 기록) | `h1 span.status.m-replaying` (`Replaying`)이 나타나거나 KPI `Replay progress`가 `1/26 weeks` 이상이 되면 → `REPLAYING` |
| `REPLAYING` | `h1 span.status.m-replaying` (`Replaying`) 및 `Replay in progress` 표시 | 주차·이벤트에 따라 동적 전환:<br>• W1\~W4: `#watch-journal` (`#journal-w4`)<br>• W5: `Medium` 경보 카드(`section.card.alert-card.alert-medium`) 및 유입/잔고 차트<br>• W8: 첫 `High` 경보 카드(`section.card.alert-card.alert-high`, `Stage 1` · `Low-balance warning`)<br>• W9: 연속 `High` 경보 카드(`Stage 2` · `Applied automatically (pre-consented, aa-v1)`) → `Repayment schedule change history` → `Repayment ledger` | 매 3초 리로드마다 주차·일지·경보 카드를 추적해 S2\~S5 씬을 녹화. `h1 span.status.m-paused` (`Awaiting officer decision`) 및 `section.card.resume-card`에 `Awaiting collections approval`이 나타나면 → `PAUSED_COLLECTIONS`. (`m-failed` `Replay failed` 발생 시 즉시 중단·에러 기록) |
| `PAUSED_COLLECTIONS` | `h1 span.status.m-paused`, `section.card.resume-card` 내 `Awaiting collections approval` 링크(`a[href^="#"]`) 표시 | 1) `section.card.resume-card`<br>2) 링크 대상 `section#<case_id>.card.alert-card` (`Installment 3 missed`) | `Collections proposal` (`Awaiting officer approval`), `Why officer approval` (`Hardship signal: sales_slump`), `Policy check results`, `Message to send to the customer`를 충분히 체류해 보여 준 뒤, `form[action$="/proposal"]`에서 `input[name="decision"][value="approve"]` 선택 확인 → `button[type="submit"]` (`Send decision`) 클릭 → `watch_url` 대기(`wait_compress`) → `h1 span.status.m-awaiting_resume` (`Awaiting resume confirmation`) 확인 → `RESUMED_AND_END` |
| `RESUMED_AND_END` | `h1 span.status.m-awaiting_resume`, `section.card.resume-card` (`Continue the replay?`) 표시 | 1) 승인 완료된 `#<case_id>`의 `Approved` + `Delivery result` 잠시 확인<br>2) `section.card.resume-card`<br>3) 재개 후 `#watch-journal` | `form[action$="/replay/resume"] button[type="submit"]` (`Continue replay`) 클릭 → `watch_url` 대기(`wait_compress`) → `m-replaying` 재개 및 후속 1\~2주 진행(또는 `Replay completed` / 후속 4회차 미납으로 두 번째 `m-paused` 진입 직후) 확인 후 깔끔히 녹화 종료. |

### 4.1 예외 및 경계 조건 처리 규칙

- **연락 가능 시간 외(`08:00\~21:00 KST` 밖) 실행 시 `Deferred` 판정:**
  - `PAUSED_COLLECTIONS`에서 `Approve` 제출 후 `#<case_id>`의 `Delivery result`가 `Sent` 대신 `Deferred (Outside contact hours)`로 표시될 수 있다. 이는 시스템 오류가 아니라 정상 가드레일 동작이므로 실패로 처리하지 말고 정상 진행하며, `timeline.json`의 `S6` 항목 `note`에 `deferred_contact_hours` 플래그를 남겨 섹션 5의 대체 한국어 자막이 적용되도록 한다.
- **13주차 이후 추가 미납 반복 정지 방지:**
  - `seller-dailylook-01`은 4주차 이후 매출이 1/4 수준으로 지속되므로 4\~6회차 상환일에도 추가 미납과 `m-paused`가 발생할 수 있다.
  - `src/console/templates/loan.html` 구조상 `Stop here` 버튼(`form[action$="/replay/stop"]`)은 `m.status == "awaiting_resume"` 상태에서만 표시되고 `m.status == "paused"` 상태에서는 표시되지 않는다.
  - 따라서 `RESUMED_AND_END`에서는 **13주차 승인 → `Continue replay` → 후속 1\~2주 재개 진행 확인**까지만 녹화하고(두 번째 `m-paused`에 진입하면 추가 추심 승인을 반복하지 않고 즉시 종료), 영상이 3분을 초과해 늘어지는 것을 방지한다.
- **재생 오류(`Replay failed`) 및 타임아웃 가드:**
  - `h1 span.status.m-failed` 또는 `.error` 경고가 뜨면 녹화를 중단하고 `dl.facts`의 `Error` 텍스트를 보고한다.
  - `QUEUED` 상태가 90초 이상 지속되거나 `REPLAYING`에서 주차(`processed_week`)가 90초 이상 증가하지 않으면 백엔드 워커 정체로 간주하고 중단한다.
