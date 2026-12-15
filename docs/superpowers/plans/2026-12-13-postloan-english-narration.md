# 사후 모니터링 2건 대비 데모 영어 나래이션·영문 오버레이 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 기존 `postloan-two-case-demo.mp4` (`115.60s`)의 한국어 자막·단계 배지를 영문으로 깔끔히 교체하고 `en-US-AvaMultilingualNeural` 15구간 영어 나래이션을 정밀 싱크한 심사관용 발표 영상(`postloan-two-case-demo-en.mp4`)을 제작한 뒤, 절차를 `docs/demo/postloan-video-spec.md`와 PR #82에 반영한다.

**Architecture:** Python `edge-tts`로 15개 영어 대사를 개별 MP3로 합성하고 `ffprobe`로 길이를 검증해 `ffmpeg` `adelay` + `amix(normalize=0)` + `loudnorm(-16 LUFS)`로 단일 마스터 WAV(`48kHz`, stereo)를 조립한다. 이어서 기존 MP4의 우상단 단색(`#F6F7FC`) 여백과 하단 네이비 바를 `drawbox`로 마스킹하고 `Segoe UI` 영문 ASS 자막·3색 단계 배지를 번인하며 마스터 오디오를 AAC(`192k`)로 합성한다.

**Tech Stack:** Python 3, `edge-tts` (`en-US-AvaMultilingualNeural`), `ffmpeg` / `ffprobe` (`C:\Users\jungwoonlee\AppData\Local\Programs\ffmpeg\ffmpeg-master-latest-win64-gpl\bin`), ASS v4.00+, `git` / `gh` CLI (`freeman9844` 토큰).

**Spec:** `docs/superpowers/specs/2026-12-13-postloan-english-narration-design.md`

## Global Constraints

- 기존 한국어 무음 영상 `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo.mp4`는 절대 덮어쓰지 않고 보존한다.
- 출력 파일은 `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4` (`1920x1080`, `30fps`, `libx264`, `yuv420p`, `faststart`, `aac 48000Hz 2ch 192k`, 약 `115.60s`)로 생성한다.
- 모든 임시 작업 파일(MP3/WAV/ASS/스크립트/QA PNG)은 저장소 밖 `%TEMP%\ama-en-narration\`에만 두고 검증 완료 후 완전히 삭제한다. `.mp4` 바이너리는 커밋하지 않는다.
- 음성은 `en-US-AvaMultilingualNeural`, 세그먼트별 속도 보정은 최대 `atempo <= 1.08`을 넘기지 않는다.
- 마크다운 문서 수정 시 범위 물결표는 코드 스팬 밖에서 `\~`로 이스케이프한다.
- `freeman9844/ms-ama-04` 푸시·PR 작업은 `gh auth token -u freeman9844` 토큰을 명령 단위로만 전달하고 `gh auth switch`를 호출하지 않는다.

## Review Focus

1. **세그먼트 슬롯 초과·겹침:** 특정 대사의 실제 발화 길이가 `[start_i + 0.15, end_i - 0.35]`를 초과해 다음 장면과 겹치거나 `atempo > 1.08`이 요구되는 경우 → Task 1 검증 단계에서 전 구간 여유 시간과 `atempo` 상한을 자동 검사하고 초과 시 문구를 줄여 재생성한다.
2. **우상단 한국어 배지 잔상 또는 콘솔 버튼 침범:** `drawbox=x=1500:y=0:w=420:h=76`이 한국어 배지 외곽을 남기거나 상단 버튼(`Replay 26 post-loan weeks (again)`)을 가리는 경우 → Task 2에서 상단 버튼이 노출되는 `55s` 프레임을 포함한 6개 키프레임을 직접 시각 검수한다.
3. **영문 하단 자막 2줄 줄바꿈·잘림:** `Fontsize=27` 자막이 `1684px` 바 폭을 넘겨 2줄로 접히며 하단으로 잘리는 경우 → Task 2에서 최장 자막 구간(`qa2`/`qa4`/`qa5`) 프레임을 시각 검수해 1줄 중앙 정렬을 확인한다.
4. **오디오 저음량(`amix` 자동 감쇠) 또는 클리핑:** `amix` 기본 `normalize=1`로 볼륨이 `1/15`로 줄어들거나 피크가 `-1 dBTP`를 넘는 경우 → Task 1에서 `normalize=0` + `loudnorm=I=-16:TP=-1.5:LRA=11` 후 `volumedetect`로 `mean_volume`(`-22 ~ -14 dB`)과 `max_volume`(`<= -1.0 dB`)을 검증한다.
5. **마크다운 취소선 깨짐:** `docs/demo/postloan-video-spec.md` 섹션 8.4에 이스케이프되지 않은 `~` 2개가 한 문단에 들어가 취소선으로 렌더링되는 경우 → Task 3에서 Python 정규식 검사로 0건을 확인한다.

---

### Task 1: `edge-tts` 설치 및 15개 영어 나래이션 세그먼트 합성·마스터 오디오 생성

**Files:**
- Temp Create: `%TEMP%\ama-en-narration\make_audio.py`
- Temp Outputs: `%TEMP%\ama-en-narration\seg_01.mp3` .. `seg_15.mp3`, `%TEMP%\ama-en-narration\narration_master.wav`, `%TEMP%\ama-en-narration\audio_report.json`

**Interfaces:**
- Consumes: 스펙 섹션 4.1·4.3의 15개 `(start, end, spoken_text)` 구간 정의.
- Produces: `%TEMP%\ama-en-narration\narration_master.wav` (`48000 Hz`, `2ch`, `115.60s`, `-16 LUFS` 정규화 완료) 및 각 세그먼트별 실측 길이·`atempo`·종료 시각이 담긴 `audio_report.json`.

- [ ] **Step 1: `edge-tts` 설치 확인**

Run: `python -m pip install --quiet edge-tts && python -c "import edge_tts; print(edge_tts.__name__)"`
Expected: `edge_tts` 출력, exit code 0.

- [ ] **Step 2: 15개 세그먼트 합성·길이 검증·마스터 WAV 조립 스크립트 작성 및 실행**

`%TEMP%\ama-en-narration\make_audio.py`를 작성해 실행한다.
- 15개 대사(스펙 4.3 표 원문 그대로)를 `edge_tts.Communicate(text, "en-US-AvaMultilingualNeural")`로 비동기 합성.
- 각 MP3 길이를 `ffprobe`로 측정하고 허용 슬롯 `slot = (end - start) - 0.50`과 비교:
  - `dur <= slot` → `atempo = 1.0`, 배치 시각 `delay_ms = int((start + 0.15) * 1000)`
  - `slot < dur <= slot * 1.08` → `atempo = round(dur / slot, 3)`
  - `dur > slot * 1.08` → 즉시 에러로 중단(문구 단축 필요 세그먼트 출력)
- `ffmpeg` `filter_complex`로 각 세그먼트에 `atempo`(필요 시), `aresample=48000`, `aformat=channel_layouts=stereo`, `adelay={delay_ms}|{delay_ms}` 적용 후 `amix=inputs=15:duration=longest:normalize=0`, `apad=whole_dur=115.60`, `atrim=0:115.60`, `loudnorm=I=-16:TP=-1.5:LRA=11`을 거쳐 `narration_master.wav` 생성.

- [ ] **Step 3: 타이밍 겹침·음량 품질 검증**

Run:
1. `audio_report.json` 출력 확인: 모든 세그먼트 `atempo <= 1.08` 및 `actual_end <= next_start - 0.25`.
2. `ffmpeg -i "%TEMP%\ama-en-narration\narration_master.wav" -af volumedetect -f null -` 실행.
Expected: 15/15 세그먼트 겹침 0건, `max_volume <= -1.0 dB`, `mean_volume` 약 `-26 ~ -15 dB`(무음 간격 포함 발화 명료 범위), 총 길이 `115.60s`.

---

### Task 2: 기존 MP4 인플레이스 영문 자막·배지 교체, 나래이션 믹싱 및 6프레임 시각 QA

**Files:**
- Input (read-only): `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo.mp4`
- Output: `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4`
- Temp Outputs: `%TEMP%\ama-en-narration\overlay_en.ass`, `%TEMP%\ama-en-narration\qa_en\qa1..qa6.png`

**Interfaces:**
- Consumes: Task 1의 `%TEMP%\ama-en-narration\narration_master.wav` 및 스펙 4.2·4.3의 영문 배지/자막 정의.
- Produces: 검증 완료된 최종 `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4`.

- [ ] **Step 1: 영문 ASS 자막·3색 단계 배지 파일(`overlay_en.ass`) 생성 및 최종 MP4 인코딩**

`%TEMP%\ama-en-narration\render_en.py`를 실행해:
- `Segoe UI` 기반 `overlay_en.ass` 생성(`Caption` `Fontsize=27`, `StageReview`/`StageAuto`/`StageHuman` `Fontsize=20`, 스펙 4.2·4.3의 정확한 색상·문구 사용).
- `ffmpeg`로 입력 0(`postloan-two-case-demo.mp4`) + 입력 1(`narration_master.wav`) 합성:
  - `-vf`: `drawbox=x=1500:y=0:w=420:h=76:color=0xF6F7FC@1.0:t=fill,drawbox=x=236:y=1006:w=1684:h=74:color=0x0F172A@1.0:t=fill,drawbox=x=236:y=1006:w=1684:h=2:color=0x3B82F6@1.0:t=fill,ass='<ass_esc>'`
  - `-map 0:v:0 -map 1:a:0 -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -r 30 -c:a aac -b:a 192k -ar 48000 -ac 2 -shortest -movflags +faststart`
- 출력 경로: `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4`.

- [ ] **Step 2: `ffprobe` 메타데이터 및 원본 보존 검증**

Run: `ffprobe`로 비디오·오디오 스트림 조회 + `Get-Item`으로 `postloan-two-case-demo.mp4`와 `postloan-two-case-demo-en.mp4` 둘 다 존재 확인.
Expected: `h264`, `1920x1080`, `30/1`, `aac`, `48000 Hz`, `2ch`, `duration ≈ 115.6s`, 기존 한국어본 타임스탬프·크기(`14212414`) 변경 없음.

- [ ] **Step 3: 6개 핵심 시점 키프레임 추출 및 `view` 시각 검수**

`3s, 32s, 55s, 65s, 98s, 110s`에서 PNG 6장을 추출해 `view` 도구로 직접 확인한다.
Expected:
- 6장 모두 기존 한국어 자막/배지 잔상 0픽셀.
- `55s` 프레임에서 콘솔 상단 버튼(`Replay 26 post-loan weeks (again)`)이 우상단 마스킹/배지와 겹치지 않음.
- 하단 영문 자막이 1줄로 깔끔히 중앙 정렬되며 잘림 없음.

- [ ] **Step 4: 임시 디렉터리 정리**

Run: `Remove-Item -Path "$env:TEMP\ama-en-narration" -Recurse -Force` 및 `Test-Path "$env:TEMP\ama-en-narration"`
Expected: `False`.

---

### Task 3: `docs/demo/postloan-video-spec.md` 섹션 8.4 보완 및 PR #82 업데이트

**Files:**
- Modify: `docs/demo/postloan-video-spec.md` (섹션 8.4 추가)
- Commit: `docs/superpowers/specs/2026-12-13-postloan-english-narration-design.md`, `docs/superpowers/plans/2026-12-13-postloan-english-narration.md`, `docs/demo/postloan-video-spec.md`

**Interfaces:**
- Consumes: Task 2에서 확정된 실측 메타데이터(`postloan-two-case-demo-en.mp4` 길이·용량·음성·오디오 포맷).
- Produces: PR #82(`jungwoonlee_MSDEMO/record-002`)에 푸시된 최신 문서 커밋.

- [ ] **Step 1: `docs/demo/postloan-video-spec.md`에 섹션 8.4 추가**

모드 B(섹션 8) 아래에 `### 8.4 영문 심사관 발표본(영어 나래이션 + 영문 오버레이) 현지화` 섹션을 추가한다:
- `edge-tts` (`en-US-AvaMultilingualNeural`) 15구간 합성 및 슬롯 싱크(`atempo <= 1.08`, `normalize=0`, `-16 LUFS` AAC `48kHz` stereo) 규칙.
- 재녹화 없는 인플레이스 마스킹 좌표(우상단 `#F6F7FC` `x=1500:y=0:w=420:h=76`, 하단 네이비 바 `x=236:y=1006:w=1684:h=74`)와 `Segoe UI` 3색 영문 배지/자막 규약.
- `postloan-two-case-demo-en.mp4` 실측 검증 결과(해상도·길이·용량·오디오 규격·6프레임 검수 통과) 기록.

- [ ] **Step 2: 마크다운 물결표(`~`) 및 `git status` 검증**

Run: `docs/demo/postloan-video-spec.md`, `docs/superpowers/specs/2026-12-13-postloan-english-narration-design.md`, `docs/superpowers/plans/2026-12-13-postloan-english-narration.md`에 대해 코드 스팬 밖 미이스케이프 `~` 2개 이상 문단 검사 + `git status --short` 확인.
Expected: 미이스케이프 `~` 0건, 저장소 내 `.mp4`/임시 파일 0건.

- [ ] **Step 3: 커밋 및 PR #82 푸시**

`git add` 후 트레일러 포함 커밋 생성, `gh auth token -u freeman9844`로 `origin jungwoonlee_MSDEMO/record-002`에 푸시하고 `gh pr view 82`로 반영 확인.
Expected: PR #82에 새 커밋이 정상 반영됨.
