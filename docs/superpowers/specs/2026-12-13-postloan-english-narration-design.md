# 사후 모니터링 2건 대비 데모 영상 영어 나래이션·영문 오버레이 설계

- **작성일:** 2026-12-13
- **작업 규모:** 소규모 변경 (기존 115.6초 MP4 후처리 파이프라인 + 플레이북 섹션 8.4 보완)
- **대상 파일:**
  - 입력 영상: `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo.mp4` (`1920x1080`, `30fps`, `115.60s`, 무음, 한국어 자막/배지 번인)
  - 출력 영상: `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4` (기존 한국어본 보존)
  - 문서 갱신: `docs/demo/postloan-video-spec.md` (섹션 8.4 영어 나래이션·영문 오버레이 현지화 절차 추가, PR #82 브랜치 반영)

---

## 1. 목적 및 배경 (Why)

캡스톤 심사관에게 AMA Lending 사후 관리 아키텍처의 핵심 이점을 2분 안에 설득력 있게 전달하기 위해, 기존 한국어 무음 영상(`postloan-two-case-demo.mp4`)의 화면 구성과 타이밍은 그대로 살리면서 **콘솔 UI·음성 나래이션·하단 자막·우상단 단계 배지를 모두 영어로 통일**한 심사관용 발표 영상을 제작한다.

핵심 전달 메시지:
1. **저위험 무개입 자동 처리(단계 자율):** 상환 곤란 신호가 없는 첫 일시 미납은 결정론적 공정추심 규칙 5종을 통과하면 심사역 개입 없이 자동 발송·완납까지 종결 (`Bundang Pet Care Shop`).
2. **사전 동의 기반 L4 선제 조치:** 매출 급락·연속 High 경보 시 사전 동의(`aa-v1`)에 따라 잔여 상환일을 자동 이동해 선제 대응 (`Seongsu Daily Look`).
3. **결정론적 사람 승인 관문(L3):** 상환 곤란 신호(`Hardship signal`)가 있는 미납은 자동 발송을 차단하고 심사역이 근거·정책 6종·문구를 검토해 직접 승인, 발송 시점 규칙을 재검사한 뒤 전달.

---

## 2. 목표 · 비목표 · 실패 기준

- **목표 (Goals):**
  - `en-US-AvaMultilingualNeural` 음성으로 15개 씬 대사를 구간별 합성하고, 기존 `115.60s` 영상의 각 화면 전환 시점에 자연스럽게 동기화한다.
  - 기존 한국어 하단 자막 바(`x=236:y=1006:w=1684:h=74`)와 우상단 배지 영역(`x=1510:y=0:w=410:h=72`, 전 구간 단색 `#F6F7FC` 검증 완료)을 시각적 흔적 없이 덮고 영문 자막·영문 3색 단계 배지를 새로 번인한다.
  - 오디오를 AAC 스테레오(`48kHz`, `192kbps`, `-16 LUFS` 라우드니스 정규화)로 인코딩해 발표장·웹 브라우저 어디서나 안정적으로 재생되게 한다.
  - `docs/demo/postloan-video-spec.md`에 영어 나래이션·영문 오버레이 제작 절차를 문서화해 PR #82에 반영한다.
- **비목표 (Non-Goals):**
  - 라이브 콘솔 재스테이징·재녹화(모드 B 기존 원테이크 유지).
  - 배경음악(BGM)이나 효과음 추가(심사관 청취 명료도 우선).
  - 대용량 `.mp4` 바이너리의 Git 커밋.
- **실패 기준 (Anti-Goals):**
  - 기존 한국어 자막이나 배지의 테두리·잔상이 1픽셀이라도 비쳐 보임.
  - 나래이션이 다음 씬 화면 전환을 침범하거나, `1.12x` 이상의 과도한 배속으로 부자연스럽게 들림.
  - 오디오 클리핑(피크 `> -1 dBTP`) 또는 구간 간 음량 들쭉날쭉함.

---

## 3. 검토한 구현 방안 (Approaches)

1. **방안 1 — `edge-tts` Microsoft Neural 음성 + 기존 MP4 인플레이스 영문 자막·배지 교체 (채택)**
   - Python `edge-tts`(`en-US-AvaMultilingualNeural`)로 15개 세그먼트를 개별 생성하고 `ffprobe` 길이 측정 후 타임라인에 정밀 배치, `ffmpeg` 단색 마스킹 + 영문 ASS 번인 + AAC 오디오 믹싱.
   - **채택 이유:** 기존 `rg-amalend`의 `ais-<접미사>`는 사설망 전용(`publicNetworkAccess: Disabled`)이라 로컬 직접 호출이 불가하고, 우상단 배경이 전 구간 `#F6F7FC` 단색으로 검증되어 추가 Azure 리소스나 재녹화 없이 가장 빠르고 안정적으로 고품질 영문 발표본을 만들 수 있음.
2. **방안 2 — 별도 공개 Azure AI Speech 엔드포인트 + 기존 MP4 인플레이스 교체 (미채택)**
   - 공식 Azure SLA와 세부 SSML 제어가 가능하나, 공개 Speech 리소스 준비가 추가로 필요.
3. **방안 3 — 라이브 콘솔 2건 재스테이징·재녹화 + 영문 자막·나래이션 합성 (미채택)**
   - 마스킹이 불필요하고 대사 길이에 맞춰 화면 체류 시간을 자유롭게 늘릴 수 있으나, 라이브 신청·26주 재생·승인을 다시 준비해야 해 작업 시간과 외부 변수(APIM 한도·연락 시간대)가 큼.
   - *(Windows 기본 오프라인 SAPI5 TTS는 기계적 억양이 심사관 발표 목적에 반해 사전 제외)*

---

## 4. 결정된 설계 상세

### 4.1 음성 및 오디오 규격
- **음성:** `en-US-AvaMultilingualNeural` (`edge-tts`, 기본 속도 `+0%`, 명료한 발표 톤)
- **싱크 규칙:** 각 세그먼트 `i`의 허용 슬롯 `[start_i, end_i - 0.35s]` 내에 실제 발화 길이가 들어가도록 측정한다.
  - 여유가 있으면 `start_i + 0.15s` 지점에 배치해 자연스러운 호흡 유지.
  - 슬롯을 초과하면 최대 `atempo <= 1.08`로만 미세 보정하고, 그래도 초과하면 문구를 단축해 재생성한다.
- **최종 오디오 포맷:** `aac`, `48000 Hz`, `2ch` (stereo), `192k`, `loudnorm=I=-16:TP=-1.5:LRA=11`.

### 4.2 화면 오버레이 교체 규격 (`ffmpeg`)
- **기존 한국어 요소 마스킹:**
  - 우상단 배지 덮기: `drawbox=x=1500:y=0:w=420:h=76:color=0xF6F7FC@1.0:t=fill`
  - 하단 자막 바 덮기: `drawbox=x=236:y=1006:w=1684:h=74:color=0x0F172A@1.0:t=fill`, 상단 `2px` 악센트 라인 `0x3B82F6`
- **영문 ASS 스타일 (`Segoe UI`, `PlayResX=1920`, `PlayResY=1080`):**
  - 우상단 3색 단계 배지 (`Alignment=9`, `MarginR=24`, `MarginV=18`, `Fontsize=20`):
    - `StageReview` (네이비): `▶ Officer Monitoring · Portfolio Overview`, `▶ Case 2 · Officer Alert Review`, `▶ Final Audit · Approved & Sent`
    - `StageAuto` (청록 `#0F766E`): `▶ Case 1 · Agent Auto-Handled`, `▶ Case 2 · Agent Proactive Action`
    - `StageHuman` (크림슨 `#991B1B`): `▶ Case 2 · Officer Approval`
  - 하단 자막 (`Alignment=2`, `MarginL=256`, `MarginR=28`, `MarginV=21`, `Fontsize=27`):
    - 역할 태그 3색 유지: `[Officer Monitoring]`/`[Officer Review]`/`[Final Audit]` (`#93C5FD`), `[Agent Auto]` (`#5EEAD4`), `[Officer Action]` (`#FCA5A5`).

### 4.3 15개 구간 영어 나래이션 대본 & 하단 자막 타임라인

| # | 구간(초) | 배지 | 영어 나래이션 대본 (Spoken) | 하단 영문 자막 (1줄 요약) |
|---:|---|---|---|---|
| 1 | `0.00~5.20` | Review | In AMA Lending, officers track autonomous cases and pending approvals together. | `[Officer Monitoring]` Track autonomous cases and pending officer approvals side by side. |
| 2 | `5.20~11.60` | Review | First, let's inspect Bundang Pet Care Shop, resolved automatically with zero risk alerts. | `[Officer Monitoring]` First, open Bundang Pet Care Shop — auto-resolved with zero alerts. |
| 3 | `11.60~18.70` | Auto | Across all twenty-six weeks, cash flow stayed healthy—zero alerts, and the loan is fully repaid. | `[Agent Auto]` 26-week replay completed · 0 alerts · Loan fully repaid with healthy cash flow. |
| 4 | `18.70~27.75` | Auto | Only installment one missed due to an expired debit, so a case opened and cleared automatically five business days later. | `[Agent Auto]` Installment 1 missed once, retried in 5 business days, and cleared automatically. |
| 5 | `27.75~36.20` | Auto | Because no hardship signal appeared on this first miss, the agent sent a pre-approved notice without pausing for officer approval. | `[Agent Auto]` No hardship signal on the first miss — agent auto-sent a pre-approved notice. |
| 6 | `36.20~44.55` | Auto | Deterministic code verified all five fair-collections rules—hours, seven-day cap, and banned phrases—before delivering the message. | `[Agent Auto]` Passed all 5 deterministic fair-collections checks (Pass) and delivered (Sent). |
| 7 | `44.55~51.00` | Review | Now compare Seongsu Daily Look, where the agent detected hardship and paused for human review. | `[Officer Review]` Now inspect Seongsu Daily Look — paused for officer approval on hardship. |
| 8 | `51.00~59.75` | Review | A week-four revenue drop triggered medium and high alerts, pausing the replay at week fourteen when installment three missed. | `[Officer Review]` Week-4 revenue drop raised 2 alerts; replay paused at week 14 on missed payment. |
| 9 | `59.75~70.40` | Auto | Before that miss, pre-consented L4 autonomy proactively shifted installments three through five—marked aa-v1—easing cash pressure without manual rework. | `[Agent Auto]` Pre-consented L4 autonomy shifted installments 3–5 automatically (aa-v1). |
| 10 | `70.40~82.05` | Auto | Officers audit every step in one view: the week-eight high alert's root cause, inflow charts, and Stage One and Two automated notices. | `[Officer Review]` Audit week-8 High alert causes, inflow charts, and Stage 1–2 auto notices. |
| 11 | `82.05~89.50` | Human | When installment three still missed, hardship signals blocked auto-send and escalated the proposal to an officer. | `[Officer Action]` Hardship signals blocked auto-send and escalated installment 3 for approval. |
| 12 | `89.50~96.50` | Human | The officer reviews the escalation reason, six deterministic policy checks, and the exact customer message. | `[Officer Action]` Review escalation basis, 6 deterministic policy checks (Pass), and message. |
| 13 | `96.50~104.30` | Human | Everything checks out—so the officer selects Approve and clicks Send decision to authorize delivery. | `[Officer Action]` Select Approve and click Send decision to authorize customer delivery. |
| 14 | `104.30~110.20` | Review | The approval lands, send-time rules re-verify automatically, and the notice is delivered. | `[Final Audit]` Officer decision Approved · send-time rules re-verified · Delivery result: Sent. |
| 15 | `110.20~115.60` | Review | Routine cases scale autonomously; hardship cases stay under accountable human control. | `[Final Audit]` Routine cases scale autonomously; hardship cases stay under human control. |

### 4.4 검증 기준 및 빌더 위임 항목
- **검증:** `ffprobe`로 비디오(`1920x1080`, `30fps`, `h264`, `yuv420p`) + 오디오(`aac`, `48kHz`, `2ch`, 길이 `115.6s`) 확인, 각 세그먼트 종료 시각과 다음 슬롯 시작 간 겹침 0건 확인, 6개 키프레임 PNG 시각 검수(한국어 잔상 0건·영문 자막/배지 잘림 0건), 임시 작업 폴더(`%TEMP%\ama-en-narration`) 삭제.
- **빌더 재량:** 세부 `ffmpeg` `adelay`/`amix` 필터 구성, `edge-tts` 임시 파일 정리, `docs/demo/postloan-video-spec.md` 섹션 8.4 문안 정리 및 PR #82 푸시.
