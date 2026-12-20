# E2E 데모 영상 2편 영어 나레이션 및 영문 자막 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 기존 무자막 원본 MP4 두 편(`Mapo Snack Box` 14컷, `Bucheon Toy Land` 22컷)에 `en-US-AvaMultilingualNeural` 영어 나레이션과 `1440×1010` 하단 영문 자막 바를 컷별 정밀 동기화해 최종 MP4 두 편을 생성하고, 저장소 대본 문서 3종을 갱신한다.

**Architecture:** 기존 세션 워크스페이스의 `burn_subtitles.py`를 그대로 재사용해 `Segoe UI Semibold 27px` 영문 자막 바(`1440×1010`)를 번인하고, 새 스크립트 `narrate_video.py`가 `.en.srt` 컷별로 `edge-tts` 음성을 합성·실측한 뒤 `plan_cue_timing()`으로 여유 시간(`>= 0.15s`)과 속도 상한(`atempo <= 1.12`)을 검증하고 FFmpeg 필터그래프(`adelay` + `amix(normalize=0)` + `loudnorm`)로 48kHz 스테레오 AAC `192kbps` 오디오를 무손실 비디오 복사(`-c:v copy`)로 결합한다.

**Tech Stack:** Python 3, `edge-tts` (`%TEMP%\en_tts_tmp`), `imageio-ffmpeg` (`%TEMP%\en_tts_tmp`), Pillow, FFmpeg (`libx264` + `aac`), `pytest`

**Spec:** `docs/superpowers/specs/2026-12-13-e2e-demo-en-narration-design.md`

## Global Constraints

- 대상 영상 2편: `Mapo Snack Box` (`110.36초`, 14컷) 및 `Bucheon Toy Land` (`143.80초`, 22컷)
- 보이스: `en-US-AvaMultilingualNeural`, 기본 속도 `+0%`, 전문 심사관 대상 간결한 영어 구어체
- 컷별 동기화: 모든 컷 오디오는 `(cue.end - cue.start)` 창 안에서 최소 `0.15초` 여유를 두고 종료하며, 미세 초과 시 `atempo <= 1.12` 상한까지만 보정하고 그 이상 초과 시 대본을 축약해 재생성
- 자막 바 규격: `1440×1010`(영상 `900px` + 하단 `110px`), 배경 `#0F172A`, 구분선 `#334155`, 흰색 `#FFFFFF`, `C:\Windows\Fonts\seguisb.ttf` `27px`, 중앙 정렬, 최대 `2줄`, 최대 폭 `1320px`
- 기존 무자막 원본 MP4 및 한글 자막 MP4 보존(덮어쓰기 금지)
- 미디어 파일(`.mp4`, `.srt`, `.mp3`, `.wav`, 테스트용 `.png`) 및 실 환경 접미사는 Git에 커밋하지 않음; 임시 패키지·프레임은 `%TEMP%`에만 두고 완료 시 삭제
- Markdown 표 안 `|`는 `\|`, 문단 내 쌍 `~`는 `\~`로 이스케이프; 저장소 문서 변경 후 `pytest tests/docs/test_docs.py -q` 통과 필수

## Review Focus

1. **컷 오디오가 `atempo <= 1.12` 상한을 초과하는 경우:** `plan_cue_timing`이 묵시적으로 과배속하거나 잘라내지 않고, 초과 컷 번호·실측 길이·허용 상한을 담은 `ValueError`를 발생시켜 대본 축약을 강제해야 한다.
2. **컷 오디오가 슬롯보다 미세하게 길어(`0.15s` 여유 미만) 보정이 필요한 경우:** `1.0 < atempo <= 1.12` 범위에서 정확한 보정 배율을 계산해 `effective_duration_sec <= slot_sec - 0.15`를 만족시키고 다음 컷과 겹치지 않아야 한다.
3. **마지막 컷 오디오가 전체 영상 길이(`video_duration_sec`)를 넘길 위험:** `cue.end` 또는 `cue.start + effective_duration_sec`가 `video_duration_sec`를 넘으면 실패하고, 통과 시 전체 오디오 트랙을 정확히 `video_duration_sec` 길이로 패딩/고정(`apad` + `atrim`)해야 한다.
4. **2줄 SRT 텍스트 결합 및 공백·빈 문자열 입력:** 줄바꿈이 있는 자막은 공백 1칸으로 자연스럽게 이어 TTS에 전달하고, 공백뿐인 컷은 즉시 `ValueError`로 거부해야 한다.
5. **원본 영상 덮어쓰기 방지 및 다중 컷 볼륨 감쇠 방지:** `out_path == video_path`이면 즉시 거부하며, `amix`는 반드시 `normalize=0` 옵션을 사용해 컷 수가 늘어나도 음량이 1/N로 줄어들지 않아야 한다.

## File Structure

- `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\narrate_video.py` — SRT 파싱 연계, `edge-tts` 컷별 합성, 오디오 길이 실측, 타이밍 검증(`plan_cue_timing`), FFmpeg 오디오 타임라인 조립·정규화·먹싱 담당
- `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\test_narrate_video.py` — `narrate_video.py` 순수 로직 및 Review Focus 5종 단위 테스트
- `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\snackbox-loan-e2e-recording.en.srt` & `snackbox-loan-e2e-recording-en.mp4` — `Mapo Snack Box` 영문 자막·나레이션 완성본
- `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\toyland-loan-e2e-recording.en.srt` & `toyland-loan-e2e-recording-en.mp4` — `Bucheon Toy Land` 영문 자막·나레이션 완성본
- `docs/demo/recording/snackbox-loan-e2e-subtitles.md` — 14컷 `영어 나레이션 대본` 열 채우기 및 영문 자막·음성 규격 반영
- `docs/demo/recording/toyland-loan-e2e-subtitles.md` — 22컷 `영어 나레이션 대본` 열 채우기 및 영문 자막·음성 규격 반영
- `docs/demo/recording/README.md` — 두 편 한·영 자막 및 영어 나레이션 대본 완료 상태 반영

---

### Task 1: 영어 TTS 나레이션 합성·동기화 스크립트(`narrate_video.py`) 구현 및 단위 테스트

**Files:**
- Create: `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\narrate_video.py`
- Test: `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\test_narrate_video.py`

**Interfaces:**
- Consumes: `burn_subtitles.SubtitleCue`, `burn_subtitles.parse_srt(path: Path) -> list[SubtitleCue]`, `burn_subtitles.probe_video_info(video_path: Path, ffmpeg_exe: Path) -> tuple[int, int, float]`, `burn_subtitles.burn_video(video_path: Path, srt_path: Path, out_path: Path, ffmpeg_exe: Path, font_path: Path) -> dict[str, float | int]`
- Produces:
  - `CuePlan(cue_index: int, start: float, end: float, slot_sec: float, raw_duration_sec: float, tempo: float, effective_duration_sec: float, headroom_sec: float)`
  - `cue_spoken_text(cue: SubtitleCue) -> str`
  - `plan_cue_timing(cues: list[SubtitleCue], raw_durations: list[float], video_duration_sec: float, min_headroom: float = 0.15, max_tempo: float = 1.12) -> list[CuePlan]`
  - `build_audio_filtergraph(plans: list[CuePlan], video_duration_sec: float) -> str`
  - `probe_audio_duration(audio_path: Path, ffmpeg_exe: Path) -> float`
  - `synthesize_cues(cues: list[SubtitleCue], out_dir: Path, voice: str = "en-US-AvaMultilingualNeural", rate: str = "+0%") -> list[Path]`
  - `produce_english_video(video_path: Path, srt_path: Path, out_path: Path, ffmpeg_exe: Path, voice: str = "en-US-AvaMultilingualNeural", font_path: Path = Path(r"C:\Windows\Fonts\seguisb.ttf"), min_headroom: float = 0.15, max_tempo: float = 1.12) -> list[CuePlan]`

- [ ] **Step 1: 실패하는 단위 테스트 작성 (`test_narrate_video.py`)**

`files\recordings\test_narrate_video.py`에 Review Focus 5개 케이스를 검증하는 테스트를 작성한다:
- `test_cue_spoken_text_joins_lines_and_rejects_blank`
- `test_plan_cue_timing_fits_without_tempo_and_computes_headroom`
- `test_plan_cue_timing_applies_gentle_tempo_within_ceiling`
- `test_plan_cue_timing_rejects_overflow_above_max_tempo`
- `test_plan_cue_timing_rejects_audio_exceeding_video_duration`
- `test_build_audio_filtergraph_uses_non_normalizing_amix_adelay_loudnorm_and_trim`
- `test_produce_english_video_refuses_in_place_overwrite`

- [ ] **Step 2: 테스트 실패 확인**

Run: `pytest "C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\test_narrate_video.py" -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'narrate_video'`)

- [ ] **Step 3: `narrate_video.py` 구현**

`files\recordings\narrate_video.py`에 위 `Produces` 시그니처와 CLI(`--video`, `--srt`, `--out`, `--ffmpeg`, `--voice`, `--font`, `--timing-only`)를 구현한다:
- `cue_spoken_text`: `cue.lines`를 공백 1칸으로 결합·정규화하고 빈 문자열이면 `ValueError`.
- `plan_cue_timing`: `len(cues) == len(raw_durations)` 검사, 각 컷의 `available = max(0.0, slot - min_headroom)`(단, `cue.end > video_duration_sec`이면 거부) 대비 `raw_duration_sec` 비교. `raw_duration_sec <= available`이면 `tempo = 1.0`, 초과 시 `needed = raw_duration_sec / available`가 `<= max_tempo`면 `tempo = round(min(max_tempo, needed + 0.005), 3)`(단 `max_tempo` 미만/이하), `needed > max_tempo`이면 초과 컷 목록을 모아 `ValueError`로 한 번에 보고(어느 컷을 몇 초 줄여야 하는지 출력).
- `build_audio_filtergraph`: 각 입력 `[i:a]`에 `aresample=48000`, `aformat=channel_layouts=stereo`, 필요 시 `atempo={plan.tempo:.3f}`, `adelay={delay_ms}|{delay_ms}`를 적용한 뒤 `amix=inputs=N:duration=longest:dropout_transition=0:normalize=0`, `apad`, `atrim=0:{video_duration_sec:.3f}`, `loudnorm=I=-16:TP=-1.5:LRA=11`로 단일 `[aout]` 출력 생성.
- `synthesize_cues`: `asyncio.run(...)`으로 `edge_tts.Communicate(text, voice=voice, rate=rate).save(...)` 실행(일시 네트워크 오류 대비 최대 3회 재시도).
- `produce_english_video`: `video_path.resolve() == out_path.resolve()` 거부 → 임시 디렉터리에서 `burn_subtitles.burn_video(..., font_path=font_path)`로 영문 자막 무음 영상 생성 → `synthesize_cues` + `probe_audio_duration` + `plan_cue_timing` 검증 → FFmpeg로 오디오 타임라인을 생성하며 자막 영상과 `-c:v copy -c:a aac -b:a 192k -ar 48000 -ac 2 -movflags +faststart`로 최종 `out_path` 출력.

- [ ] **Step 4: 단위 테스트 통과 확인**

Run: `pytest "C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\test_narrate_video.py" -v`
Expected: `7 passed`

---

### Task 2: `Mapo Snack Box` (14컷, `110.36초`) 영어 대본·음성·영문 자막 영상 제작 및 QA

**Files:**
- Create: `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\snackbox-loan-e2e-recording.en.srt`
- Output: `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\snackbox-loan-e2e-recording-en.mp4`

**Interfaces:**
- Consumes: `burn_subtitles.py`, `narrate_video.py`

- [ ] **Step 1: `%TEMP%\en_tts_tmp`에 임시 의존성 설치 (`edge-tts`, `imageio-ffmpeg`)**

Run: `pip install --quiet --target "$env:TEMP\en_tts_tmp" edge-tts imageio-ffmpeg`
Expected: exit code `0`, `edge_tts` 및 `imageio_ffmpeg` import 성공

- [ ] **Step 2: 14컷 `snackbox-loan-e2e-recording.en.srt` 작성 및 자막 규격 검증**

`snackbox-loan-e2e-recording.ko.srt`와 동일한 14개 타임코드(`00:00.8`–`01:50.1`)로 전문 심사관 대상 영어 대본 작성(기회 발굴 메시지: 은행 `R103` 8.1일 현금 버퍼 부족으로 `Refer` → 마켓 정산 `S003` 100% 대사·8.6일 현금화로 `Eligible` 전환 → 심사관 `Approve $5,000`).
Run: `python "...\burn_subtitles.py" --video "...\snackbox-loan-e2e-recording.mp4" --srt "...\snackbox-loan-e2e-recording.en.srt" --font "C:\Windows\Fonts\seguisb.ttf" --validate-only`
Expected: `VALID: 14 cues, max_line_px=... <= 1320, max_end=... <= 110.36`

- [ ] **Step 3: 영어 나레이션 합성 + 영문 자막 번인 실행 (`snackbox-loan-e2e-recording-en.mp4`)**

Run: `python "...\narrate_video.py" --video "...\snackbox-loan-e2e-recording.mp4" --srt "...\snackbox-loan-e2e-recording.en.srt" --out "...\snackbox-loan-e2e-recording-en.mp4" --voice "en-US-AvaMultilingualNeural" --font "C:\Windows\Fonts\seguisb.ttf"`
초과 컷이 보고되면 해당 컷 영어 문장을 더 간결하게 다듬고 Step 2–3을 재실행해 전 컷 `atempo <= 1.12`·`headroom >= 0.15s`로 통과시킨다.
Expected: exit code `0`, 14개 컷 타이밍 리포트 전원 PASS

- [ ] **Step 4: 스트림 검증 및 4프레임 시각 QA**

FFmpeg로 `snackbox-loan-e2e-recording-en.mp4`의 해상도(`1440×1010`), 오디오 스트림(`aac, 48000 Hz, stereo`), 재생 시간(`~110.36s`)을 확인하고, 핵심 4개 시점(Step 1 `/apply`, Step 4-3 `Settlement reconciliation`, Step 5-1 `Policy decision R103/S003`, Step 7 `Approved`) PNG를 `%TEMP%\en_qa_snackbox`에 추출해 `view`로 영문 자막 가독성·줄바꿈·정렬을 직접 확인한다.

---

### Task 3: `Bucheon Toy Land` (22컷, `143.80초`) 영어 대본·음성·영문 자막 영상 제작 및 QA

**Files:**
- Create: `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\toyland-loan-e2e-recording.en.srt`
- Output: `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\toyland-loan-e2e-recording-en.mp4`

**Interfaces:**
- Consumes: `burn_subtitles.py`, `narrate_video.py`

- [ ] **Step 1: 22컷 `toyland-loan-e2e-recording.en.srt` 작성 및 자막 규격 검증**

`toyland-loan-e2e-recording.ko.srt`와 동일한 22개 타임코드(`00:00.3`–`02:23.5`)로 `Mapo Snack Box`와 대칭되는 반대 메시지(은행·세무·정산 대사 `100%`·`Metric signals` 12개 올 `Passed`로 `Eligible`이지만 `Marketplace seller` 90일 취소율 `13.1% > 8.0%` `R111` 포착 → `Refer to officer` → `Agent opinion` 3/3·45 cases·2라운드 자체 검토 → 심사관 `Decline`) 작성.
Run: `python "...\burn_subtitles.py" --video "...\toyland-loan-e2e-recording.mp4" --srt "...\toyland-loan-e2e-recording.en.srt" --font "C:\Windows\Fonts\seguisb.ttf" --validate-only`
Expected: `VALID: 22 cues, max_line_px=... <= 1320, max_end=... <= 143.80`

- [ ] **Step 2: 영어 나레이션 합성 + 영문 자막 번인 실행 (`toyland-loan-e2e-recording-en.mp4`)**

Run: `python "...\narrate_video.py" --video "...\toyland-loan-e2e-recording.mp4" --srt "...\toyland-loan-e2e-recording.en.srt" --out "...\toyland-loan-e2e-recording-en.mp4" --voice "en-US-AvaMultilingualNeural" --font "C:\Windows\Fonts\seguisb.ttf"`
초과 컷이 보고되면 해당 컷 영어 문장을 축약해 전 컷 `atempo <= 1.12`·`headroom >= 0.15s`로 통과시킨다.
Expected: exit code `0`, 22개 컷 타이밍 리포트 전원 PASS

- [ ] **Step 3: 스트림 검증 및 4프레임 시각 QA**

FFmpeg로 `toyland-loan-e2e-recording-en.mp4`의 해상도(`1440×1010`), 오디오 스트림(`aac, 48000 Hz, stereo`), 재생 시간(`~143.80s`)을 확인하고, 핵심 4개 시점(`Summary` 하단 `Strengths`/`Risks`, `Marketplace seller`, `Policy decision R111`, `Agent opinion` 하단 `Improvement conditions`) PNG를 `%TEMP%\en_qa_toyland`에 추출해 `view`로 시각 QA를 수행한다.

---

### Task 4: 저장소 대본 문서 3종 업데이트, 임시 파일 정리 및 최종 검증

**Files:**
- Modify: `docs/demo/recording/snackbox-loan-e2e-subtitles.md`
- Modify: `docs/demo/recording/toyland-loan-e2e-subtitles.md`
- Modify: `docs/demo/recording/README.md`

- [ ] **Step 1: `snackbox-loan-e2e-subtitles.md`의 14컷 영어 나레이션 대본 열 및 제작 규격 갱신**

표의 `영어 나레이션 대본` 열에 최종 검증된 14컷 영어 문장(줄바꿈은 `/` 표기)을 채우고, Section 1에 영문 폰트(`Segoe UI Semibold 27px`)·음성(`en-US-AvaMultilingualNeural`)·오디오 규격(48kHz 스테레오 AAC `192kbps`, EBU R128)을 명시하며 Section 3을 재생성 명령으로 갱신한다.

- [ ] **Step 2: `toyland-loan-e2e-subtitles.md`의 22컷 영어 나레이션 대본 열 및 제작 규격 갱신**

표의 `영어 나레이션 대본` 열에 최종 검증된 22컷 영어 문장(줄바꿈은 `/` 표기)을 채우고, Section 1·Section 3을 동일 규격으로 갱신한다.

- [ ] **Step 3: `docs/demo/recording/README.md` 링크 설명 갱신**

`확장 E2E 녹화·자막 세트`의 두 대본 문서 설명을 한·영 자막 및 영어 나레이션 대본 완성 상태로 갱신한다.

- [ ] **Step 4: `%TEMP%` 임시 폴더 정리 및 최종 검증 실행**

`%TEMP%\en_tts_tmp`, `%TEMP%\en_qa_snackbox`, `%TEMP%\en_qa_toyland` 삭제 후 아래 3개 검증을 fresh 실행한다:
- Run: `pytest tests/docs/test_docs.py -q` → Expected: `253 passed`
- Run: `grep` 실제 Azure 환경 접미사(`<real-env-suffix>`) in `docs/` → Expected: `No matches found.`
- Run: 최종 MP4/SRT 파일 존재·크기 확인 및 `git status --short` 확인(미디어 파일 추적 0건)
