# 사후 26주 대출 모니터링 데모 영상 녹화 명세(`.md`) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AI 에이전트(Playwright + `ffmpeg`)가 참고 영상(`비디오 프로젝트.mp4`)과 같은 형태로 `/loans`에서 시작하는 `seller-dailylook-01`(사전 동의 `Turned on`) 사후 26주 데모 영상을 자동 녹화·편집·검수할 수 있도록 단일 실행형 플레이북 `docs/demo/postloan-video-spec.md`를 작성한다.

**Architecture:** 단일 문서 `docs/demo/postloan-video-spec.md`를 두 단계로 구축한다. Task 1에서는 콘솔 연동 계약(개요·규격, 사전 조건·인증 분리·대상 대출 가드, Playwright 뷰포트·3초/7초 `<meta http-equiv="refresh">` 대응, 실시간 상태 머신)을 실제 템플릿·라벨과 일치하게 작성하고, Task 2에서는 연출·편집·검수 계약(S0\~S7 씬별 카메라/체류/한국어 자막 표, `ffmpeg` 컷/배속/자막 번인 규칙, 완료 체크리스트)을 완성한다.

**Tech Stack:** Markdown (GFM), Playwright (브라우저 자동화·WebM 녹화 지침), `ffmpeg` / `ffprobe` (후처리 편집·자막 번인·키프레임 검수 지침), AMA Lending Console (`src/console/templates/`, `src/console/monitoring.py` 기준 DOM·라벨).

**Spec:** `docs/superpowers/specs/2026-12-06-postloan-video-spec-design.md`

## Global Constraints

- 첫 녹화 프레임은 반드시 `https://amalend-gaz7yh2zic7zc.koreacentral.cloudapp.azure.com/loans`여야 하며 `/login` 화면, 비밀번호, 브라우저 주소창·탭바·북마크바가 영상에 노출되면 안 된다.
- 대상 시나리오는 `Seongsu Daily Look (seller-dailylook-01)` 1건이며, 반드시 `Monitoring = Not started`이고 상세 화면 `Automatic schedule adjustment = Turned on`인 대출만 사용한다(`smoke-*` 등 `Not consented`나 `Loan repaid` 대출 금지).
- 최종 영상 규격: 1920×1080, 30fps, H.264/MP4(`yuv420p`), 총 길이 2\~3분(무변화·대기 구간 컷/배속), 콘솔 UI는 영어 원문 유지 + 핵심 전환 구간 한국어 자막/배너 오버레이(음성 내레이션 없음).
- 비밀번호(`CONSOLE_DEMO_PASSWORD`)를 문서·스크립트·로그·화면에 평문으로 남기지 않는다(`azd env get-value CONSOLE_DEMO_PASSWORD` 또는 환경 변수에서 실행 시점에만 조회).
- 문서는 한국어로 작성하되 제품명, 명령어, CSS 셀렉터, 콘솔 UI 영어 라벨은 원문 그대로 유지한다.
- GFM 안전 규칙: 본문·목록의 범위 물결표는 `\~`로 이스케이프하고, 마크다운 표 셀 안의 리터럴 파이프(`|`)는 백틱 내부라도 `\|`로 이스케이프한다.

## Review Focus

- **인증·비밀 정보 분리**: 비인증 상태에서 `/loans` 접근 시 `/login`으로 리다이렉트되므로, 녹화 전 비녹화 컨텍스트 로그인 → 임시 경로 `storageState` 저장 → 녹화 종료 후 상태 파일 삭제 절차가 빠지면 로그인 화면이나 자격 증명이 유출된다. (Task 1 검증에서 확인)
- **`smoke-*` (`Not consented`) 및 `Loan repaid` (409) 오선택**: `/loans` 목록에 `seller-dailylook-01` 행이 여러 개일 때 `Monitoring`이 `Not started`가 아니거나 상세 페이지 `Automatic schedule adjustment`가 `Turned on`이 아닌 건을 고르면 2단계 자동 일정 이동이 발생하지 않거나 재생 버튼이 비활성화된다. (Task 1 검증에서 확인)
- **3초/7초 `<meta http-equiv="refresh">` 리로드 중 스크롤 튐·클릭 유실**: `loan_sent.html`(1초), `watch_url`(7초), `replay_blocked`(3초) 리로드 때문에 스크롤이 상단으로 초기화되거나 클릭 직전 페이지가 갱신되어 작업이 끊길 수 있다. (Task 1 검증에서 확인)
- **연락 시간(08:00\~21:00 KST) 외 `Deferred` 및 13주차 이후 반복 일시정지**: 야간 실행 시 `Delivery result: Deferred (Outside contact hours)`를 오류로 오판하거나, 13주차 `Approve` → `Continue replay` 이후 4\~6회차 추가 미납마다 반복 정지해 영상이 과도하게 길어질 수 있다. (Task 1 상태 머신 및 Task 2 S6\~S7 검증에서 확인)
- **Windows `ffmpeg` 경로·한글 폰트 및 마크다운 렌더링 깨짐**: `ffmpeg`가 기본 `PATH`에 없을 수 있고, 한글 폰트(`malgun.ttf` 등)를 지정하지 않으면 `drawtext`/ASS 자막이 깨진다(`□□□`). 또한 GFM 표 `|` 미이스케이프나 `~` 취소선 오렌더링이 문서를 손상시킨다. (Task 1·Task 2 검증에서 확인)

---

### Task 1: 플레이북 전반부 작성 — 개요·사전 가드·녹화 엔진·상태 머신 (`docs/demo/postloan-video-spec.md` 섹션 1\~4)

**Files:**
- Create: `docs/demo/postloan-video-spec.md`
- Reference (read-only): `src/console/templates/loans.html`, `src/console/templates/loan.html`, `src/console/templates/loan_sent.html`, `src/console/templates/login.html`, `src/console/templates/apply.html`, `src/console/monitoring.py`, `docs/demo/fallback.md`

**Interfaces:**
- Consumes: `docs/superpowers/specs/2026-12-06-postloan-video-spec-design.md`의 섹션 1\~5.4 요구사항 및 콘솔 실제 DOM/라벨.
- Produces: `docs/demo/postloan-video-spec.md`의 섹션 1\~4 (Task 2가 참조할 상태 코드 `LIST`, `DETAIL_READY`, `QUEUED`, `REPLAYING`, `PAUSED_COLLECTIONS`, `RESUMED_AND_END`, 대상 앵커 규약 `#watch-journal`, `#journal-w{N}`, `#<alert_id>`, `#<case_id>`, `Repayment schedule change history`, `Repayment ledger`, 임시 산출물 경로 규약).

- [ ] **Step 1: `docs/demo/postloan-video-spec.md`에 섹션 1\~4 작성**

  아래 4개 섹션을 구체적이고 실행 가능하게 작성한다(임시 문구·TBD 금지).

  1. **섹션 1 — 개요 및 최종 영상 규격**
     - 문서 용도: AI 에이전트가 읽고 Playwright + `ffmpeg`로 심사관 데모 영상을 자동 녹화·편집·검수하는 단일 실행 플레이북.
     - 참고 영상 대비 차이점: `Mapo Snack Box`(Medium 1건, 4m22s, 사람 음성) 대신 `Seongsu Daily Look (seller-dailylook-01)`(사전 동의 `Turned on`, 감지 → L4 자율 조치 → L3 사람 승인)을 2\~3분 무음+한국어 자막 영상으로 제작.
     - 출력 규격 표: 해상도 `1920x1080`, FPS `30`, 컨테이너/코덱 `MP4 (H.264, yuv420p)`, 길이 `120\~180초` (2\~3분), UI 언어 영어 원문 유지, 자막/배너 한국어, 브라우저 UI 크롬 없음(순수 웹 뷰포트 녹화).
     - 작업 디렉터리 규약: 임시 파일(`storageState.json`, 원본 `.webm`, 자막 `.srt`/`.ass`, 검수 프레임)은 저장소 밖 임시 폴더 또는 git 미추적 작업 경로에 두고 완료 후 `storageState.json`은 반드시 삭제.

  2. **섹션 2 — 사전 조건 · 인증 분리 · 대상 대출 선택 가드**
     - 진입 URL: `https://amalend-gaz7yh2zic7zc.koreacentral.cloudapp.azure.com/loans`
     - 사전 환경 점검: WAF IP 허용 확인(403 응답 시 즉시 중단하고 운영자 IP 등록 요청), `ops fault status` 등 장애 주입 없음 확인(`docs/demo/fallback.md` 참고).
     - **비녹화 인증 절차**:
       - 녹화 옵션(`record_video_dir`)을 켜지 않은 별도 Playwright 컨텍스트에서 `/login` 접속.
       - 셀렉터: `form.login-form[action="/login"]`, `input[name="username"]` (`demo.officer`), `input[name="password"]` (환경 변수 또는 `azd env get-value CONSOLE_DEMO_PASSWORD`에서 읽어 주입 — 평문 기록·출력 금지), `button[type="submit"]` (`Sign in`).
       - `/loans` 진입 확인 후 `context.storage_state(path=...)` 저장 및 인증 컨텍스트 종료.
       - 이후 녹화용 컨텍스트는 `storage_state`를 로드해 곧바로 `/loans`로 진입한다(`/login` 리다이렉트 발생 시 즉시 중단).
     - **대상 대출 2중 선택 가드**:
       - 1차(`/loans` 테이블): `table tbody tr` 중 `Applicant` 셀에 `Seongsu Daily Look` 또는 `seller-dailylook-01`이 포함되고, `Monitoring` 셀이 `span.status.m-none` (`Not started`)이며, `Loan ID`가 `smoke-`로 시작하지 않는 최신 행을 우선 후보로 선택.
       - 2차(`/loans/{id}` 상세 페이지 진입 전 사전 검증 컨텍스트에서 확인): `dl.facts`에서 `<dt>Automatic schedule adjustment</dt>` 바로 뒤 `<dd>` 텍스트가 정확히 `Turned on`이고, `form[action$="/replay"] button[type="submit"]`가 `disabled`가 아니며(`Loan repaid` 미표시) 상태임을 확인.
       - 조건을 만족하는 대출이 없을 때의 사전 준비 절차(녹화 시작 전 비녹화 컨텍스트에서 수행): `/apply?applicant_id=seller-dailylook-01`에서 `.consent` 체크박스 3개 + `#auto-adjust-consent input[name="auto_adjust"]` 체크 후 `#apply-submit` (`Apply`) 제출(`USD_ORIGINATION_ENABLED=true` 필요, `#apply-submit[data-closed]`이면 즉시 중단 및 운영자 안내) → 심사역 콘솔에서 해당 신청 승인 → `/loans`에 `Not started` 행 생성 확인.

  3. **섹션 3 — Playwright 녹화 엔진 및 3초/7초 리로드 대응 규칙**
     - 브라우저 설정: `viewport={"width": 1920, "height": 1080}`, `record_video_size={"width": 1920, "height": 1080}`, `device_scale_factor=1`, `ignore_https_errors=True`, 헤드리스 Chromium/Edge 사용.
     - 시각 연출: 가시 커서 오버레이(클릭 시 짧은 리플 표시), 요소 클릭 전 자연스러운 마우스 이동(300\~500ms) 및 클릭 후 짧은 정지, 부드러운 스크롤(`behavior: "smooth"`).
     - **자동 새로고침 3종 및 스크롤 복원 규칙** (`src/console/templates/loan_sent.html`, `loan.html` 기준):
       - `loan_sent.html`: `<meta http-equiv="refresh" content="1;url=/loans/{id}?since=...">` → 1초 자동 이동. 버튼 클릭 후 `wait_for_url(re.compile(r"/loans/[^/]+"))`로 상세 페이지 복귀를 대기한다.
       - 요청 반영 대기(`watch_url` 활성): `<meta http-equiv="refresh" content="7;url=...">` + 안내 문구 `Waiting for the request to apply. Checking again every 7 seconds.` → 이 구간은 무변화 대기이므로 후처리에서 컷/압축 대상으로 타임스탬프(`wait_start`, `wait_end`)를 기록한다.
       - 재생 진행 중(`replay_blocked` 활성): `<meta http-equiv="refresh" content="3">` + 안내 문구 `Replay in progress. Refreshing every 3 seconds.` → 매 리로드(`domcontentloaded` / `load`) 직후 현재 씬의 목표 앵커(`#watch-journal`, `section.card.alert-card`, `Repayment schedule change history`, `Repayment ledger` 등)로 즉시 `scrollIntoView({block: "start"})`를 재실행해 스크롤 튐을 억제하고, 상태 폴링은 리로드 완료 이벤트 단위로 수행한다.
     - 타임라인 로그 출력 규약: 녹화 스크립트는 각 씬 전환(`scene_id`, `start_sec`, `end_sec`, `segment_type: normal|wait_compress`, `note`)을 JSON 파일(`timeline.json`)로 함께 기록해 Task 2의 `ffmpeg` 후처리가 정확한 초 단위로 자막과 배속을 적용할 수 있게 한다.

  4. **섹션 4 — 실시간 상태 머신 (`seller-dailylook-01`, `Turned on`)**
     - 6개 상태와 전이 조건을 표와 단계 규칙으로 명시:
       - `LIST`: `/loans` — KPI 카드 + `Loans` 표 확인 → 대상 대출 링크 `a[href="/loans/{id}"]` 클릭 → `DETAIL_READY`
       - `DETAIL_READY`: `/loans/{id}` — `span.status.m-none` (`Not started`) 및 `Automatic schedule adjustment: Turned on` 확인 → `form[action$="/replay"] button[type="submit"]` (`Replay 26 post-loan weeks`) 클릭 → `QUEUED`
       - `QUEUED`: `loan_sent.html` 1초 경유 후 `Waiting for the request to apply` 대기 → `h1 span.status`가 `m-replaying` (`Replaying`)이 되거나 `Replay progress`가 `1/26 weeks` 이상이 되면 → `REPLAYING`
       - `REPLAYING`: 매 3초 리로드마다 `Replay progress` (`N/26 weeks`), `#watch-journal` 항목(`#journal-w4` `Watch`, `#journal-w5` `Medium`, 첫 `High` 알림 `#journal-w8`, 연속 `High` 알림 `#journal-w9` 및 `Applied automatically (pre-consented, aa-v1)`), `section.card.alert-card` 생성 여부를 감지해 S2\~S5 카메라 포커스를 이동. `h1 span.status`가 `m-paused` (`Awaiting officer decision`)이고 `section.card.resume-card`에 `Awaiting collections approval` 링크(`a[href^="#"]`)가 뜨면 → `PAUSED_COLLECTIONS`. (만약 `m-failed` `Replay failed`가 뜨면 즉시 중단하고 에러 텍스트 기록.)
       - `PAUSED_COLLECTIONS`: 13주차 전후 3회차 미납(`Installment 3 missed`) 케이스 카드(`section#<case_id>.card.alert-card`)로 스크롤 → `Collections proposal` (`Awaiting officer approval`), `Why officer approval` (`Hardship signal: sales_slump`), `Policy check results`, `Message to send to the customer`를 충분히 보여 준 뒤 `form[action$="/proposal"]`에서 `input[name="decision"][value="approve"]` 확인 → `button[type="submit"]` (`Send decision`) 클릭 → `watch_url` 반영 대기 → `h1 span.status.m-awaiting_resume` (`Awaiting resume confirmation`) 및 `section.card.resume-card` (`Continue the replay?`) 표시 확인(이때 `Delivery result`가 `Sent`이거나 08:00\~21:00 KST 외 실행으로 `Deferred (Outside contact hours)`여도 정상으로 판정) → `RESUMED_AND_END`
       - `RESUMED_AND_END`: `form[action$="/replay/resume"] button[type="submit"]` (`Continue replay`) 클릭 → 재생 재개(`m-replaying`) 및 후속 1\~2주 진행을 보여 준다. 4회차 이후 추가 미납으로 두 번째 `m-paused`가 발생하면 추가 추심 승인을 반복하지 않고 `form[action$="/replay/stop"] button[type="submit"]`가 가능한 상태(`awaiting_resume`)거나 재생 중 종료 시점(재개 후 2주 이상 경과 또는 `m-paused` 재진입 확인 직후)에서 깔끔히 녹화를 마무리(또는 두 번째 정지 전 `Continue replay` 확인 뒤 마무리)하는 명확한 종료 규칙을 명시한다. *(참고: `loan.html`상 `Stop here` 버튼은 `m.status == "awaiting_resume"`일 때만 노출되므로, 두 번째 `paused`에서 녹화를 끝낼 때는 `Stop here`가 아니라 "재개 후 후속 진행 확인 완료 시 녹화 종료" 또는 "13주차 승인 직후 `Continue replay` → 후속 주차 진행 확인 후 녹화 종료"로 템플릿 실제 동작과 모순 없게 명시한다!)*

- [ ] **Step 2: 섹션 1\~4 콘솔 템플릿·보안·GFM 문법 검증**

  Run (PowerShell):
  ```powershell
  @'
  from pathlib import Path
  import re

  doc = Path("docs/demo/postloan-video-spec.md").read_text(encoding="utf-8")
  required_tokens = [
      "https://amalend-gaz7yh2zic7zc.koreacentral.cloudapp.azure.com/loans",
      "seller-dailylook-01",
      "Turned on",
      "Not started",
      "storage_state",
      "CONSOLE_DEMO_PASSWORD",
      "Replay 26 post-loan weeks",
      "Waiting for the request to apply",
      "Replay in progress",
      "Applied automatically (pre-consented, aa-v1)",
      "Awaiting collections approval",
      "Why officer approval",
      "Hardship signal",
      "Send decision",
      "Continue replay",
      "Outside contact hours",
      "LIST", "DETAIL_READY", "QUEUED", "REPLAYING", "PAUSED_COLLECTIONS", "RESUMED_AND_END",
      "timeline.json",
  ]
  missing = [t for t in required_tokens if t not in doc]
  assert not missing, f"Missing tokens: {missing}"

  # 1) 비-코드 영역의 미이스케이프 ~ 2개 이상(취소선 오렌더링) 검사
  in_code = False
  for i, line in enumerate(doc.splitlines(), 1):
      if line.strip().startswith("```"):
          in_code = not in_code
          continue
      if in_code:
          continue
      stripped = re.sub(r"`[^`]*`", "", line)
      unescaped = re.findall(r"(?<!\\)~", stripped)
      assert len(unescaped) < 2, f"Line {i} has >=2 unescaped tildes: {line}"

  # 2) GFM 표 셀 내부 백틱 안의 미이스케이프 | 검사
  for i, line in enumerate(doc.splitlines(), 1):
      if line.strip().startswith("|") and line.strip().endswith("|"):
          for m in re.finditer(r"`([^`]*)`", line):
              assert re.search(r"(?<!\\)\|", m.group(1)) is None, f"Line {i} has unescaped pipe in table backticks: {line}"

  print("Task 1 checks PASSED")
  '@ | python -
  ```
  Expected: `Task 1 checks PASSED`

- [ ] **Step 3: Task 1 커밋**

  ```powershell
  git add docs\demo\postloan-video-spec.md
  git commit -m "docs: add post-loan video playbook sections 1-4" -m "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>" -m "Copilot-Session: 64d24ecf-4274-4441-8676-a7320063bbc6"
  ```

---

### Task 2: 플레이북 후반부 작성 — S0\~S7 씬 표 · `ffmpeg` 후처리 · 완료 검수 체크리스트 (`docs/demo/postloan-video-spec.md` 섹션 5\~7)

**Files:**
- Modify: `docs/demo/postloan-video-spec.md` (섹션 5\~7 추가)
- Reference (read-only): `docs/superpowers/specs/2026-12-06-postloan-video-spec-design.md`, `src/console/templates/loan.html`, `src/console/monitoring.py`

**Interfaces:**
- Consumes: Task 1에서 정의한 상태 코드(`LIST` \~ `RESUMED_AND_END`), DOM 앵커 규약, `timeline.json` 포맷.
- Produces: 완전한 단일 실행형 플레이북 `docs/demo/postloan-video-spec.md` (섹션 1\~7 완결).

- [ ] **Step 1: `docs/demo/postloan-video-spec.md`에 섹션 5\~7 추가**

  1. **섹션 5 — 씬별 카메라 · 체류 · 한국어 자막 표 (`S0`\~`S7`)**
     - 각 씬마다 `씬 ID`, `상태`, `화면 포커스(DOM 셀렉터/스크롤 위치)`, `수행 동작`, `편집 후 목표 길이(초)`, `상단 단계 배지(한국어)`, `하단 핵심 자막(한국어, 1\~2줄)`을 표와 세부 지침으로 명시한다.
     - 포함해야 할 8개 씬과 핵심 포착 화면:
       - `S0` (`LIST`, \~8초): `/loans` 목록 상단 KPI + `Loans` 표, `Seongsu Daily Look` (`Not started`) 행 강조 후 클릭.
       - `S1` (`DETAIL_READY` → `QUEUED`, \~12초): 상세 상단 KPI + `dl.facts`의 `Automatic schedule adjustment: Turned on` 확인 → `Replay 26 post-loan weeks` 클릭 → `Waiting for the request to apply` 대기(후처리에서 2\~3초로 압축).
       - `S2` (`REPLAYING` W1\~W4, \~18초): `#watch-journal` 그래프 및 일지 확인 — `Weeks 1–3 · Normal` → `Week 4 · Watch` 매출 하락 최초 포착.
       - `S3` (`REPLAYING` W5, \~20초): `Week 5 · Medium` 경보 카드(`section.card.alert-card`, `Primary cause: Sales slump`) 및 `Actual vs expected inflow` / `4-week balance forecast` 차트로 위험 근거 확인.
       - `S4` (`REPLAYING` W8, \~20초): 첫 `High` 경보 카드(`Alert · week 8`)의 `Notices sent automatically for this alert` 표 — `Stage 1` · `Low-balance warning` · `Sent` (L4 자율 알림, 5일 전 조기 리마인더 활성화).
       - `S5` (`REPLAYING` W9, \~25초): 연속 `High` 경보 카드(`Alert · week 9`)의 `Stage 2` · `Automatic due-date move notice` · `Applied automatically (pre-consented, aa-v1)` 확인 후 `Repayment schedule change history`와 `Repayment ledger`의 `originally YYYY-MM-DD` 변경 반영 화면 포착.
       - `S6` (`PAUSED_COLLECTIONS` W13 전후, \~35초): 상단 `section.card.resume-card` (`Awaiting officer decision`, `Awaiting collections approval`) → `#<case_id>` `Installment 3 missed` 카드 스크롤 → `Collections proposal`, `Why officer approval: Hardship signal: sales_slump`, `Policy check results`, `Message to send to the customer` 체류 → `Approve (send the proposed message as is)` 확인 및 `Send decision` 클릭 → 반영 후 `Approved` 및 `Delivery result` 표시. *(연락 시간 외 `Deferred (Outside contact hours)`일 때 사용할 대체 한국어 자막 문구도 함께 명시: "승인 완료 — 연락 가능 시간(08\~21시 KST) 가드레일에 따라 발송 예약(Deferred)")*
       - `S7` (`RESUMED_AND_END`, \~18초): `Continue the replay?` 카드에서 `Continue replay` 클릭 → 재개(`Replaying`) 및 후속 주차 진행 화면 확인 → 마무리 요약 배너("감지 → L4 자율 조치 → L3 사람 승인 완료") 표시 후 페이드아웃 종료.
     - 합계 목표 길이: 약 `156초` (2분 36초, 제약 범위 2\~3분 충족).

  2. **섹션 6 — `ffmpeg` 후처리 편집 규칙**
     - Windows 환경 `ffmpeg`/`ffprobe` 탐색 규칙: `PATH` 우선, 없으면 로컬 설치 경로(`%LOCALAPPDATA%\Programs\ffmpeg\...\bin`) 자동 탐색.
     - 구간별 속도/컷 처리: `timeline.json`의 `wait_compress` 구간(`loan_sent.html`, `Waiting for the request to apply`, 3초 리로드 중 변화 없는 대기 구간)은 `setpts`로 3\~4x 배속하거나 최대 2\~3초로 트림. `normal` 구간(S0\~S7 핵심 화면)은 1.0x 유지.
     - 한국어 오버레이/자막 번인 규칙:
       - ASS(`.ass`) 또는 `subtitles`/`drawtext` 필터 사용, Windows 한글 폰트 명시(`Malgun Gothic` / `C\:/Windows/Fonts/malgun.ttf`, Linux 환경 폴백 `Noto Sans CJK KR`).
       - 상단 좌/우측 단계 배지(예: `[1/4 위험 감지]`, `[2/4 L4 자율 조치]`, `[3/4 L3 심사역 승인]`, `[4/4 재개 및 마무리]`)와 하단 반투명 검정 바 위의 흰색 굵은 한글 자막(콘솔 본문·버튼을 가리지 않는 안전 여백 `MarginV=36`, 글자 크기 36\~42px 수준).
     - 최종 인코딩 커맨드 템플릿: `-vf "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=30,..." -c:v libx264 -pix_fmt yuv420p -crf 20 -movflags +faststart -an` (무음 명세에 따라 오디오 트랙 제외 또는 필요 시 무음 트랙 옵션 안내).

  3. **섹션 7 — 완료 검증 체크리스트 (에이전트 자가 검수)**
     - `ffprobe` 메타데이터 확인: `1920x1080`, `30fps`, `h264`/`yuv420p`, `duration` `120\~180초` 범위.
     - 키프레임 추출 검수: `ffmpeg`로 S0\~S7 각 씬 대표 시점의 PNG 프레임(8장 이상)을 추출해 시각 확인.
     - 시각·내용 합격 기준 체크리스트(8항목):
       - 첫 프레임(0초)이 `/loans`이며 `/login`·비밀번호·브라우저 탭바/주소창이 전혀 보이지 않는다.
       - `Automatic schedule adjustment: Turned on`이 S1 화면에 식별 가능하게 보인다.
       - W4 `Watch`, W5 `Medium`(`Sales slump`), W8 Stage 1 `Low-balance warning`, W9 Stage 2 `Applied automatically (pre-consented, aa-v1)` 및 `Repayment schedule change history`가 각 씬 키프레임에 선명히 보인다.
       - W13 전후 `Awaiting officer decision` 배너와 `Collections proposal` (`Why officer approval`, `Policy check results`, `Approve` → `Send decision`) 및 `Continue replay` 이후 진행이 확인된다.
       - 모든 한국어 자막·단계 배지가 깨짐(`□□□`)·잘림·주요 UI 가림 없이 읽힌다.
       - 임시 `storageState.json` 파일이 삭제되었고 저장소에 임시 산출물이나 비밀 정보가 남지 않았다.

- [ ] **Step 2: 전체 플레이북 완결성·Review Focus·GFM 문법 검증**

  Run (PowerShell):
  ```powershell
  @'
  from pathlib import Path
  import re

  doc = Path("docs/demo/postloan-video-spec.md").read_text(encoding="utf-8")
  for sid in ["S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7"]:
      assert sid in doc, f"Missing scene {sid}"

  required_tokens = [
      "Low-balance warning",
      "Automatic due-date move notice",
      "Repayment schedule change history",
      "Repayment ledger",
      "Collections proposal",
      "Policy check results",
      "Message to send to the customer",
      "Deferred",
      "malgun",
      "yuv420p",
      "ffprobe",
      "storageState",
  ]
  missing = [t for t in required_tokens if t not in doc]
  assert not missing, f"Missing tokens: {missing}"

  # GFM 안전성 재검증 (전체 파일)
  in_code = False
  for i, line in enumerate(doc.splitlines(), 1):
      if line.strip().startswith("```"):
          in_code = not in_code
          continue
      if in_code:
          continue
      stripped = re.sub(r"`[^`]*`", "", line)
      unescaped = re.findall(r"(?<!\\)~", stripped)
      assert len(unescaped) < 2, f"Line {i} has >=2 unescaped tildes: {line}"
      if line.strip().startswith("|") and line.strip().endswith("|"):
          for m in re.finditer(r"`([^`]*)`", line):
              assert re.search(r"(?<!\\)\|", m.group(1)) is None, f"Line {i} has unescaped pipe in table backticks: {line}"

  # 평문 비밀번호 패턴 금지 확인
  assert "PASSWORD=" not in doc.upper() or "CONSOLE_DEMO_PASSWORD" in doc
  print("Task 2 & full playbook checks PASSED")
  '@ | python -
  ```
  Expected: `Task 2 & full playbook checks PASSED`

- [ ] **Step 3: Task 2 커밋 및 `git status` 확인**

  ```powershell
  git add docs\demo\postloan-video-spec.md
  git commit -m "docs: complete post-loan demo video recording playbook" -m "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>" -m "Copilot-Session: 64d24ecf-4274-4441-8676-a7320063bbc6"
  git status --short
  ```
  Expected: 작업 트리 깨끗함(또는 계획 파일 외 미추적 임시 파일 없음).
