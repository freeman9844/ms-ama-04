# 사후 26주 라이브 주별 진행 데모 재녹화 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 라이브 AMA Lending 콘솔에서 `Bundang Pet Care Shop`의 `0/26` → `26/26` 주별 진행(`W1~W6` 실시간 + `W7~W25` 4x 타임랩스 + 완료 직후 자동발송 카드 확인)과 `Seongsu Daily Look` 14주차 라이브 심사역 승인을 원테이크로 재녹화해 영어 나래이션 + 1:1 2줄 영문 자막 바 영상(`postloan-two-case-demo-en.mp4` + `.en.srt`)을 생성하고, 완료 즉시 `agw-amalend`를 `Stopped`로 복원한다.

**Architecture:** 임시 작업 폴더(`%TEMP%\ama-rerecord`)에 3개의 단일 책임 Python 스크립트(`stage_loans.py`, `record_live.py`, `build_video.py`)를 두고 `state.json`과 `timestamps.json`으로 단계 간 정확한 대출 ID·주차별 전환 시각을 넘긴다. 녹화 중 3초 메타 리프레시와 충돌하지 않도록 Case 1은 최상단 대시보드에 고정 촬영한 뒤 FFmpeg `setpts`로 `[t_w7_start, t_w25_end]` 구간만 정밀 배속하고, 단일 SRT 큐를 `edge-tts` 음성과 Pillow 2줄 하단 바 렌더링에 공용한다.

**Tech Stack:** Azure CLI (`az`), Playwright (Python, Chromium `1920x1006`), FFmpeg / FFprobe (`H.264 crf 18`, `AAC 192k 48kHz`), `edge-tts` (`en-US-AvaMultilingualNeural`), Pillow (`C:\Windows\Fonts\seguisb.ttf`).

**Spec:** `docs/superpowers/specs/2026-12-13-postloan-live-weekly-rerecord-design.md`

> **실행 중 확정 결정 (2026-12-13, 아래 원계획의 petcare 전용 항목 대체):**
> - **Case 1 셀러 전환 (안 2):** `seller-petcare-16`은 동일 시뮬레이션 납기일(`2027-01-06`) 기준 기존 Cosmos DB 7일 연락 한도(`weekly_limit`, 7/7) 누적으로 5주차에서 일시 정지됨 → 운영 DB 변경 없이 무중단 `0/26 → 26/26` 완주를 촬영하기 위해 **`seller-campgear-23` (`Gapyeong Camp Gear`, `STABLE`, `app-20261213-51d819`)**로 전환. 따라서 아래 Task 2·3 및 Review Focus #2·#3의 `seller-petcare-16` 전용 단언(`w5_missed_seen == True`, `Sent by agent (auto, pre-approved script)`)은 대체되었으며, 실측 검증 단언은 `26/26 Loan repaid` · `Repaid 6/6` · `High 0` · `Alert · week 6 · Medium` (`For officer review · no borrower contact made for this alert`, KPI상 `Medium 1` 표시 및 W20 `Watch` 자동 복구)으로 적용됨.
> - **타임랩스 및 배지 실측:** `W8~W25` 실측 구간(`36.40초`)에 **`2.9x`** 배속(`12.55초`)을 적용해 아래 Task 4의 `3.0x~4.2x` 범위와 `4x Time-lapse (W7–W25)` 배지 문구를 대체했으며, 우상단 배지 삼각형은 `seguisb.ttf`의 `▶`(`U+25B6`) 미지원 글리프를 피해 Pillow `ImageDraw.polygon` 벡터로 렌더링함.
> - **Case 2 실측 정지 지점:** `Seongsu Daily Look` (`seller-dailylook-01`, `app-20261213-f0e11a`)은 **`13/26 weeks`** (`Alert · week 5 · Medium`, `Alert · week 7 · High`, `Installment 3 missed · $833`, `Hardship signal`)에서 정지해 라이브 `Approve` + `Send decision` → `Approved` · `Delivery result: Sent`로 검증됨(아래 `14/26` · `week 8 High` 표기 대체).

## Global Constraints

- 출력 영상 경로: `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4` (`1920x1126`, `30fps`, `H.264 yuv420p crf 18`, `AAC 48000Hz 2ch 192k`, `faststart`) + `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.en.srt` (기존 `postloan-two-case-demo.mp4` 무변경 보존).
- 녹화 시간 창: `08:00~21:00 KST` 연락 가능 시간 내 실행하여 Case 1·Case 2 모두 `Delivery result: Sent` 확보.
- 오디오 품질: `en-US-AvaMultilingualNeural` (`rate="+0%"`), 앞뒤 `-45dB` `silenceremove`, `atempo <= 1.06`, 세그먼트 간격 `>= 0.35s`, `amix=...:normalize=0`, `loudnorm=I=-16:TP=-1.5:LRA=11`, `max_volume <= -1.0 dB`.
- 자막 바 규격: 상단 콘솔 `1920x1006` + 하단 전용 `1920x120` `#0F172A` 바(상단 `1px #334155` 구분선), Pillow `seguisb.ttf` `32px` 흰색 중앙 정렬, 최대 `2`줄, `max_line_px <= 1760`, 우상단 3색 영문 단계 배지(타임랩스 구간은 `4x Time-lapse · W7–W25` 표기).
- 인프라 원복: 녹화 검증 완료 즉시 `agw-amalend`를 `Stopped`로 복원(임시 WAF 규칙 추가 시 함께 삭제).
- 저장소 규칙: 커밋 문서에는 실제 Azure 접미사를 `<접미사>`로 마스킹하고, 영상·SRT 바이너리는 Git에 커밋하지 않으며, PR #119 푸시는 `gh auth token -u freeman9844`로 수행한다.

## Review Focus

1. **WAF IP 차단(403) 또는 신규 접수 비활성화:** `agw-amalend` 기동 직후 공인 IP가 `waf-amalend`에 없으면 403이 뜨고, `USD_ORIGINATION_ENABLED`가 꺼져 있으면 `/apply`가 503을 반환한다 → Task 1에서 둘 다 즉시 검증하고 임시 WAF 허용 규칙을 추가했다면 `state.json`에 기록해 Task 5에서 반드시 원복한다.
2. **Case 1 모델 폴백 또는 시간 외 보류로 자동 발송 실패:** 드물게 5주차 추심 에이전트 폴백 시 `Sent by agent (auto, pre-approved script)` 대신 `Awaiting officer approval`로 일시 정지될 수 있다 → Task 3에서 `W26` 완료 후 `Sent by agent (auto, pre-approved script)`와 `Delivery result: Sent` 텍스트를 강제 단언해 실패 시 즉시 재시도한다.
3. **3초 메타 리프레시 중 주차 스킵 또는 타임스탬프 누락:** 리프레시 주기와 서버 처리가 겹쳐 `5/26`이나 `7/26` 라벨이 한 번에 2주씩 뛸 수 있다 → Task 3 폴링 루프가 `processed_week >= 5`, `>= 6`, `>= 7`, `>= 25`, `== 26`의 최초 관측 시각을 모두 기록하고, `W5 Missed 1` 미관측 시 영상에 반영되지 않은 채 넘어가지 않도록 검증한다.
4. **타임랩스 구간 배속 후 나래이션 슬롯 오버플로:** `W7~W25` 실측 길이가 예상보다 짧으면 4x 배속 후 타임랩스 구간이 10초 미만으로 줄어 영어 대사가 겹칠 수 있다 → Task 4에서 실측 `(t_w25_end - t_w7_start)`에 맞춰 목표 길이(`13~15초`)가 되도록 배속 계수를 `3.0x~4.2x` 범위에서 동적 산출하고 전 구간 `atempo <= 1.06`·`gap >= 0.35s`를 단언한다.
5. **녹화 실패·중단 시 `agw-amalend` 실행 방치:** 어떤 Task가 중간에 중단되더라도 과금·상태 불일치가 남지 않도록 Task 5에서 `operationalState == "Stopped"`와 WAF 원복을 최종 검증한다.

---

### Task 1: Azure 콘솔(`agw-amalend`) 기동 및 사전 점검

**Files:**
- Create: `%TEMP%\ama-rerecord\state.json`

**Interfaces:**
- Produces: `%TEMP%\ama-rerecord\state.json` (`{"base_url": str, "public_ip": str, "waf_added": bool}`) 및 프로세스 환경 변수 `CONSOLE_DEMO_PASSWORD` (디스크·터미널 출력 금지)

- [ ] **Step 1: 작업 폴더 준비 및 현재 KST 시각·공인 IP·콘솔 비밀번호 환경 변수 적재**

Run:
```powershell
New-Item -ItemType Directory -Force "$env:TEMP\ama-rerecord" | Out-Null
Get-Date -Format "yyyy-MM-dd HH:mm:ss K"
curl.exe -s https://api.ipify.org
$env:CONSOLE_DEMO_PASSWORD = (azd env get-value CONSOLE_DEMO_PASSWORD).Trim()
if ($env:CONSOLE_DEMO_PASSWORD) { "CONSOLE_DEMO_PASSWORD loaded (length: $($env:CONSOLE_DEMO_PASSWORD.Length))" }
```
Expected: KST 시각이 `08:00~21:00` 범위 내이며 공인 IP가 확인되고, `CONSOLE_DEMO_PASSWORD`는 화면 출력이나 `state.json` 저장 없이 현재 프로세스 환경 변수에만 적재됨.

- [ ] **Step 2: `agw-amalend` 기동 (`Running` 대기, 약 6\~10분)**

Run:
```powershell
az network application-gateway start -g rg-amalend -n agw-amalend
az network application-gateway show -g rg-amalend -n agw-amalend --query operationalState -o tsv
```
Expected: `Running`

- [ ] **Step 3: 콘솔 접속(WAF 403 여부) 및 신규 접수 플래그 점검**

Run:
```powershell
curl.exe -sSo NUL -w "%{http_code}\n" --max-time 15 https://amalend-<접미사>.koreacentral.cloudapp.azure.com/login
az containerapp show -g rg-amalend -n ca-console --query "properties.template.containers[0].env[?name=='USD_ORIGINATION_ENABLED'].value" -o tsv
```
Expected: `/login`이 `200`이고 `USD_ORIGINATION_ENABLED`가 `true`(또는 `/apply` 접근 가능). 만약 `/login`이 `403`이면 현재 공인 IP를 `waf-amalend` `allowOperatorOnly`에 임시 추가하고 `waf_added: true`로 기록한 뒤 1분 내 `200` 확인.

- [ ] **Step 4: `%TEMP%\ama-rerecord\state.json` 초기화**

`base_url`, `public_ip`, `waf_added`를 `state.json`에 저장(비밀번호는 환경 변수 또는 `azd env get-value`로 스크립트 실행 시 직접 주입).

---

### Task 2: Case 1(`0/26` 대기) 및 Case 2(14주 정지) 라이브 사전 스테이징

**Files:**
- Create: `%TEMP%\ama-rerecord\stage_loans.py`
- Modify: `%TEMP%\ama-rerecord\state.json`

**Interfaces:**
- Consumes: `state.json` (`base_url`), `CONSOLE_DEMO_PASSWORD`
- Produces: `state.json` 확장 (`case1_id`, `case2_id`, `case1_seller="seller-petcare-16"`, `case2_seller="seller-dailylook-01"`)

- [ ] **Step 1: `stage_loans.py` 작성**

비녹화 Playwright(headless Chromium)로 다음 순서 수행:
1. `/login`에서 `demo.officer`로 로그인.
2. **Case 2 먼저 생성 (`seller-dailylook-01`):** `/apply?applicant_id=seller-dailylook-01`에서 `auto_adjust` 포함 4개 체크박스 모두 선택, `$5,000` / `6 months`로 `Apply` → `Awaiting officer` 도달 시 `Officer decision` 탭에서 `Approve` (`Reason`: `"Approved for post-loan monitoring demo."`) → `/loans/{case2_id}`에서 `Replay 26 post-loan weeks` 실행 → **`Replay paused` (`14/26 weeks`, `Collections proposal` `Awaiting officer approval`, `Hardship signal`)** 도달 확인(결정하지 않음!).
3. **Case 1 나중에 생성 (`seller-petcare-16`):** `/apply?applicant_id=seller-petcare-16`에서 체크박스 3개 선택, `$5,000` / `6 months`로 `Apply` → `Approve` 완료 후 `/loans/{case1_id}`가 **`Not started` · `0/26 weeks`** 상태임을 확인(**재생 버튼 클릭 금지!**).
4. `/loans` 목록 최상단 2행에 `case1_id`(`Bundang Pet Care Shop`, `Not started`)와 `case2_id`(`Seongsu Daily Look`, `Replay paused` / `Awaiting officer decision`)가 나란히 노출됨을 확인하고 `state.json`에 저장.

- [ ] **Step 2: `stage_loans.py` 실행 및 스테이징 합격 검증**

Run: `python "$env:TEMP\ama-rerecord\stage_loans.py"`
Expected: `case1_id` (`Not started`, `0/26 weeks`) 및 `case2_id` (`14/26 weeks`, `Awaiting officer approval`, `Hardship signal`) 출력 및 `state.json` 갱신.

---

### Task 3: Playwright 원테이크 라이브 녹화 및 주차별 타임스탬프 계측

**Files:**
- Create: `%TEMP%\ama-rerecord\record_live.py`
- Output: `%TEMP%\ama-rerecord\raw.webm`, `%TEMP%\ama-rerecord\timestamps.json`

**Interfaces:**
- Consumes: `state.json` (`base_url`, `case1_id`, `case2_id`), `CONSOLE_DEMO_PASSWORD`
- Produces:
  - `%TEMP%\ama-rerecord\raw.webm` (`1920x1006`, Playwright Chromium 녹화)
  - `%TEMP%\ama-rerecord\timestamps.json` (`{"s1_start", "case1_click", "case1_replay_click", "weeks": {"1": t, ..., "5": t, "6": t, "7": t, ..., "25": t, "26": t}, "w5_missed_seen": bool, "case1_scroll_ledger", "case1_scroll_proposal", "case2_enter", "case2_scroll_journal", "case2_scroll_alert", "case2_scroll_proposal", "case2_submit", "case2_done", "end"}`)

- [ ] **Step 1: `record_live.py` 작성**

`1920x1006` 뷰포트, 가시 커서(부드러운 이동)로 영어 콘솔(`?lang=en`) 로그인 후 녹화 컨텍스트 시작:
1. **`S1` (`/loans` 오프닝, ~8초):** 최상단 2행(Case 1 `Not started` + Case 2 `Awaiting officer decision`)을 보여주고 Case 1 클릭.
2. **`S2` (Case 1 `0/26` → `26/26` 상단 대시보드 고정 라이브 촬영):**
   - `0/26 weeks` 상태 3초 노출 후 `Replay 26 post-loan weeks` 클릭(`case1_replay_click` 기록).
   - `scrollY = 0` 고정 상태에서 매 0.5초마다 `Replay progress` (`N/26 weeks`)와 `Loan` KPI(`Missed 1` / `Repaid k/6`) 텍스트를 폴링해 `weeks[str(N)]` 최초 관측 시각과 `w5_missed_seen`을 기록.
   - `26/26 weeks` 및 `Loan repaid` 도달 후 4초 유지(`Replay completed` 확인).
3. **`S3` (Case 1 완료 직후 하단 자동발송 검증, ~22초):**
   - 메타 리프레시가 종료된 상태에서 부드럽게 스크롤해 `Repayment ledger`(1회차 납부 + `col-...` 케이스 링크) 6초 노출 → `Collections proposal` (`Sent by agent (auto, pre-approved script)`, 5/5 `Pass`, `Delivery result: Sent`) 12초 노출.
   - **강제 단언:** `Sent by agent (auto, pre-approved script)`와 `Delivery result` `Sent`가 DOM에 존재해야 통과.
4. **`S4` (Case 2 고위험 경보 & 라이브 승인, ~45초):**
   - 좌측 사이드바 `Post-loan monitoring` 클릭 → Case 2 클릭.
   - 상단 `Replay paused` 배너·KPI(`14/26 weeks`, `Alerts: 2`, `Automatic schedule adjustment: Turned on`) → `Agent watch journal` → `Repayment schedule change history` (`Applied automatically (pre-consented, aa-v1)`) + `Alert · week 8 · High` → `Collections proposal` (`Why officer approval: Hardship signal`, 정책 `Pass`) 순으로 단방향 스크롤.
   - `Approve` 라디오 선택 → `Send decision` 클릭(`case2_submit` 기록) → 반영 완료(`Collections proposal` `Approved`, `Delivery result: Sent`, `Continue replay`) 감지(`case2_done` 기록) 후 7초 유지하고 녹화 종료.

- [ ] **Step 2: `record_live.py` 실행 및 타임스탬프 무결성 검증**

Run: `python "$env:TEMP\ama-rerecord\record_live.py"`
Expected: `raw.webm` 생성, `timestamps.json`에 `weeks["5"]`, `weeks["6"]`, `weeks["7"]`, `weeks["25"]`, `weeks["26"]` 존재, `w5_missed_seen == True`, Case 1 `Sent by agent` 및 Case 2 `Delivery result: Sent` 모두 PASS.

---

### Task 4: FFmpeg 타임랩스(`W7~W25`) · 영어 나래이션(`edge-tts`) · 하단 2줄 영문 자막 바 합성

**Files:**
- Create: `%TEMP%\ama-rerecord\build_video.py`
- Output:
  - `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4`
  - `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.en.srt`

**Interfaces:**
- Consumes: `%TEMP%\ama-rerecord\raw.webm`, `%TEMP%\ama-rerecord\timestamps.json`
- Produces: 최종 `1920x1126` 30fps MP4 + 동반 `.en.srt`

- [ ] **Step 1: `build_video.py` 작성**

다음 파이프라인을 결정론적으로 실행:
1. **타임라인 편집 매핑 (`timestamps.json` 기반):**
   - `seg1` (`1.0x`): `[0, t_w7_start]` — 오프닝 + Case 1 `0/26` 클릭 + `W1~W6` 실시간(`W5 Missed 1`, `W6 Repaid 1/6`).
   - `seg2` (`speed = clamp((t_w25_end - t_w7_start) / 14.0, 3.0, 4.2)`): `[t_w7_start, t_w25_end]` — `W7~W25` 타임랩스(목표 약 14초).
   - `seg3` (`1.0x`): `[t_w25_end, t_case2_submit + 1.5]` — `W26 Loan repaid` + Case 1 하단 원장·자동발송 카드 + Case 2 경보·근거·승인 클릭.
   - `seg4` (`1.0x`): `[max(t_case2_submit + 1.5, t_case2_done - 0.5), end]` — Service Bus 대기 구간만 트리밍하고 `Approved` + `Delivery result: Sent` + `Continue replay` 최종 검증 유지.
   - `raw.webm`을 `30fps`로 정규화·이어붙인 무음 편집본 `edited_1920x1006.mp4` 생성 및 편집 후 시각 매핑 함수 `map_t(raw_t)` 계산.
2. **1:1 영문 대본·SRT 생성 (`postloan-two-case-demo-en.en.srt`):**
   - `map_t(...)`로 산출된 편집 후 시각 슬롯에 맞춰 심사관 관점 영어 큐(~17\~19개, 각 최대 2줄, `<= 1760px`)를 생성:
     - `S1` 포트폴리오 대비(`Not started` vs `Replay paused`)
     - `S2a` `Replay 26 post-loan weeks` 실시간 시작 & `W1~W4` 주별 유입·진행률·`Agent watch journal` 성장
     - `S2b` `W5` 1회차 일시 미납(`Missed 1` 빨간 KPI) → 에이전트 멈춤 없이 자동 대응 → `W6` 5영업일 재출금 자동 회복(`Repaid 1/6`)
     - `S2c` `W7~W25` 4x 타임랩스 — 건전 현금흐름, 경보 0건, 2\~6회차 순차 상환
     - `S2d` `26/26` `Replay completed` · `Loan repaid` 도달
     - `S3` 하단 `Repayment ledger` + `Collections proposal` (`Sent by agent (auto, pre-approved script)`, 5/5 policy checks `Pass`, `Delivery result: Sent`)
     - `S4a` Case 2(`Seongsu Daily Look`) 14주 일시 정지 · `Alerts: 2` · `Agent watch journal`
     - `S4b` 사전 동의 `aa-v1` 자동 상환일 이동 + Week 8 High 경보 및 Stage 1·2 통지
     - `S4c` 3회차 미납 `Hardship signal` → 에이전트 자율 발송 중단 & 심사역 승인 대기 → 라이브 `Approve` + `Send decision`
     - `S4d` `Approved` · `Delivery result: Sent` · `Continue replay` 최종 확인 및 요약
3. **음성 합성 (`edge-tts`) 및 마스터 믹싱:**
   - `en-US-AvaMultilingualNeural` (`rate="+0%"`) 합성 → `-45dB` `silenceremove` → 각 큐 `atempo <= 1.06` 및 인접 간격 `>= 0.35s` 강제 단언 → `adelay` + `amix=...:normalize=0` + `apad`/`atrim` + `loudnorm=I=-16:TP=-1.5:LRA=11` → `AAC 192k 48000Hz 2ch`.
4. **전용 하단 2줄 영문 자막 바 + 우상단 단계 배지 합성:**
   - `pad=1920:1126:0:0:color=#0F172A` + `drawbox=x=0:y=1006:w=1920:h=1:color=#334155:t=fill`
   - Pillow `seguisb.ttf` `32px` 2줄 PNG 렌더링(`max_line_px <= 1760` 단언) + `overlay=0:1006:enable='between(t,start,end)'`
   - 우상단 3색 단계 배지(네이비/청록/크림슨, 타임랩스 구간에는 `▶ Case 1 · 4x Time-lapse (W7–W25)` 청록 배지) 번인.

- [ ] **Step 2: `build_video.py` 실행 및 산출물 정량 검증**

Run: `python "$env:TEMP\ama-rerecord\build_video.py"`
Expected: `postloan-two-case-demo-en.mp4` (`1920x1126`, `30fps`, 약 `135~150s`) 및 `postloan-two-case-demo-en.en.srt` 생성, 모든 `atempo <= 1.06`, `gap >= 0.35s`, `max_line_px <= 1760` 단언 통과.

---

### Task 5: 시각·오디오 QA, 인프라 원복(`agw-amalend` 중지) 및 임시 파일 정리

**Files:**
- Inspect: `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4`
- Cleanup: `%TEMP%\ama-rerecord`

**Interfaces:**
- Consumes: 최종 MP4/SRT, `state.json` (`waf_added`, `public_ip`)

- [ ] **Step 1: `ffprobe` 및 `volumedetect` 정량 검증**

Run:
```powershell
$ff = "C:\Users\jungwoonlee\AppData\Local\Programs\ffmpeg\ffmpeg-master-latest-win64-gpl\bin"
& "$ff\ffprobe.exe" -v error -show_entries format=duration,size:stream=codec_name,width,height,r_frame_rate,sample_rate,channels -of json "C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4"
& "$ff\ffmpeg.exe" -i "C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4" -af volumedetect -f null NUL 2>&1 | Select-String "mean_volume|max_volume"
```
Expected: `1920x1126`, `30/1`, `h264`, `aac 48000 2ch`, `max_volume <= -1.0 dB`.

- [ ] **Step 2: 대표 키프레임 1장 콘택트 시트 생성 및 시각 검수**

`0/26` 시작, `W5 Missed 1`, `W6 Repaid 1/6`, `W7~W25` 타임랩스 배지, `W26 Loan repaid`, Case 1 하단 자동발송 카드, Case 2 승인 완료 6\~8컷을 2x4 콘택트 시트 PNG 1장으로 묶어 `view`로 1회 시각 검수(자막 2줄 잘림·겹침·배지 겹침·`Missed 1`/`Loan repaid`/`Sent` 가독성 확인).

- [ ] **Step 3: `agw-amalend` 중지 및 임시 WAF 규칙 원복**

Run:
```powershell
az network application-gateway stop -g rg-amalend -n agw-amalend
az network application-gateway show -g rg-amalend -n agw-amalend --query operationalState -o tsv
```
(`state.json`의 `waf_added == true`이면 `allowOperatorOnly`에서 임시 추가한 `<public_ip>/32` 조건을 함께 제거하고 상태 검증)
Expected: `Stopped`

- [ ] **Step 4: 임시 디렉터리 정리**

Run: `Remove-Item -Recurse -Force "$env:TEMP\ama-rerecord"`
Expected: `%TEMP%\ama-rerecord` 제거 확인.

---

### Task 6: 문서 갱신(`docs/demo/postloan-video-spec.md`) 및 PR #119 커밋·푸시

**Files:**
- Modify: `docs/demo/postloan-video-spec.md:360-385` (Section `8.5` 추가)
- Commit:
  - `docs/superpowers/specs/2026-12-13-postloan-live-weekly-rerecord-design.md`
  - `docs/superpowers/plans/2026-12-13-postloan-live-weekly-rerecord.md`
  - `docs/demo/postloan-video-spec.md`

- [ ] **Step 1: `docs/demo/postloan-video-spec.md`에 Section `8.5` 추가**

라이브 26주 주별 진행 재녹화(상단 대시보드 고정 `W0~W6` 실시간 + `W7~W25` 4x 타임랩스 + `W26 Loan repaid` 직후 하단 자동발송 검증 + Case 2 라이브 승인) 절차와 실측 검증 수치(해상도, 길이, 파일 크기, 케이스 ID, 오디오 볼륨, `agw-amalend` 기동/중지 체크)를 추가한다. 실제 Azure 접미사는 `<접미사>`로 마스킹하고 범위 물결표는 `\~`로 이스케이프한다.

- [ ] **Step 2: `git status` / `git diff` 점검 및 커밋·푸시 (PR #119 업데이트)**

Run:
```powershell
git status --short
git add docs/superpowers/specs/2026-12-13-postloan-live-weekly-rerecord-design.md docs/superpowers/plans/2026-12-13-postloan-live-weekly-rerecord.md docs/demo/postloan-video-spec.md
git commit -m "docs(demo): document live 26-week progression rerecording workflow" -m "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>" -m "Copilot-Session: 64d24ecf-4274-4441-8676-a7320063bbc6"
```
이어서 `gh auth token -u freeman9844`로 `origin jungwoonlee_MSDEMO/record-002-en-narration`에 푸시하고 PR #119 업데이트를 확인한다.
