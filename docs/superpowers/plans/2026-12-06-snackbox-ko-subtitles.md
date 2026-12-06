# Mapo Snack Box E2E 데모 영상 한글 자막 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 완성된 `Mapo Snack Box` E2E 데모 영상(`snackbox-loan-e2e-recording.mp4`, `1440×900`, `110.36초`)의 실제 전환 타임코드를 실측해 심사관 대상 한글 `.srt` 자막 원본과 영문 나레이션 재사용 대본 문서를 만들고, 콘솔 UI를 1px도 가리지 않는 하단 전용 자막 바(`110px`, 최종 `1440×1010`) 번인 MP4를 생성한다.

**Architecture:** 기존 무자막 MP4를 재녹화하지 않고 프레임 샘플링으로 장면별 전환 시점을 실측해 표준 UTF-8 `.srt`를 단일 원본(SSOT)으로 작성한다. 그다음 Python `Pillow` + Windows `Malgun Gothic Bold`로 각 컷의 `1440×110` 자막 바 PNG를 결정론적으로 렌더링하고, 임시 `imageio-ffmpeg`의 `pad` + `drawbox` + `overlay` 필터 체인으로 원본 하단에 합성한 뒤 핵심 7장면을 시각 QA한다.

**Tech Stack:** Python 3, Pillow (`PIL`), Windows `Malgun Gothic Bold` (`C:\Windows\Fonts\malgunbd.ttf`), 임시 `imageio-ffmpeg` (FFmpeg CLI), `pytest` (`tests/docs/test_docs.py`).

**Spec:** `docs/superpowers/specs/2026-12-06-snackbox-ko-subtitles-design.md`

## Global Constraints

- 모든 사용자 안내 및 Superpowers 문서·대본은 한국어로 작성하며, 제품명·UI 원문 라벨(`Eligible`, `Refer to officer`, `R103`, `S003`, `Settlement reconciliation`, `Metric signals`, `Policy decision`, `Agent opinion`, `Officer decision`, `Approve`, `Approved`)은 원문 그대로 유지한다.
- 원본 입력 영상은 세션 녹화 폴더(`C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\snackbox-loan-e2e-recording.mp4`, `1440×900`, `110.36초`)이며 절대 덮어쓰지 않는다.
- 영상(`.mp4`, `.webm`)과 `.srt`, 임시 PNG 및 임시 패키지는 Git 저장소에 커밋하지 않고 세션 녹화 폴더에 저장하거나 작업 후 정리한다.
- 하단 전용 자막 바 규격: 폭 `1440px` × 높이 `110px` (최종 `1440×1010`), 배경 `#0F172A`, 상단 `1px` 구분선 `#334155`, 폰트 `Malgun Gothic Bold` `27px`, 색상 `#FFFFFF`, 중앙 정렬, 최대 `2줄`, 좌우 여백 각 `60px` (텍스트 최대 폭 `1320px`), 줄간격 `10px`.
- 저장소 마크다운 문서(`docs/demo/recording/*.md`, `docs/superpowers/**/*.md`)에서는 코드 블록 밖의 쌍 `~`를 반드시 `\~`로 이스케이프하고, `pytest tests/docs/test_docs.py`가 통과해야 한다.

## Review Focus

- **타임코드 겹침·초과:** `.srt`의 컷 구간이 겹치거나(`prev.end > curr.start`) 영상 총 길이(`110.36초`)를 넘기면 오버레이 충돌·잘림이 발생한다 → Task 1 검증 단계에서 모든 컷의 단조 증가, 최소 `0.08초` 간격, `end <= 110.36`을 검증한다.
- **한글·영문 혼용 줄 폭 초과 및 3줄 넘침:** UI 원문 라벨이 포함된 한글 자막이 `1320px`을 넘기면 바 좌우 여백을 침범하거나 3줄로 넘친다 → Task 1 검증 단계에서 `malgunbd.ttf 27px` 실측 `getbbox` 폭 `<= 1320px` 및 `len(lines) <= 2`를 단언한다.
- **오버레이 전환 경계 깜빡임:** FFmpeg `overlay` 구간 사이에서 하단 바 배경·구분선이 깜빡일 수 있다 → Task 2에서 베이스 스트림에 `pad=1440:1010:0:0:color=0x0F172A`와 `drawbox=x=0:y=900:w=1440:h=1:color=0x334155:t=fill`을 상시 깔고 자막 PNG만 구간별로 얹는다.
- **원본 무자막 MP4 손상 또는 저장소 오염:** 출력 파일이 원본을 덮어쓰거나 저장소 안에 `.mp4`/`.srt`가 남을 수 있다 → Task 2·Task 3에서 원본 크기·해상도(`1440×900`) 유지와 `git status` 청결을 확인한다.
- **문서 테스트 회귀:** `docs/demo/recording/snackbox-loan-e2e-subtitles.md`의 틸드·링크·백틱 경로 규칙 위반으로 `tests/docs/test_docs.py`가 실패할 수 있다 → Task 1·Task 3에서 `pytest tests/docs/test_docs.py`를 실행한다.

---

## File Structure

- **Create (세션 녹화 폴더, Git 미커밋):**
  - `snackbox-loan-e2e-recording.ko.srt` — 실측 타임코드 기반 한글 자막 단일 원본(UTF-8).
  - `snackbox-loan-e2e-recording-ko-sub.mp4` — 하단 `110px` 전용 자막 바가 번인된 최종 영상(`1440×1010`, H.264).
  - `burn_subtitles.py` — `.srt` 파싱·폭/타임코드 검증 + Pillow 자막 바 PNG 렌더링 + FFmpeg 합성 유틸리티(세션 폴더 보관, 추후 영문 `.en.srt` 번인에도 그대로 재사용 가능).
- **Create (저장소 문서):**
  - `docs/demo/recording/snackbox-loan-e2e-subtitles.md` — 장면별 타임코드, 한글 자막, 추후 영어 나레이션 대본 작성 칸 및 `burn_subtitles.py` 재사용 안내.

---

### Task 1: 실제 영상 타임코드 실측, 한글 `.srt` 원본 및 대본 문서 작성

**Files:**
- Create (세션 폴더): `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\snackbox-loan-e2e-recording.ko.srt`
- Create (세션 폴더): `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\burn_subtitles.py` (검증/파싱 함수 먼저 작성)
- Create (저장소): `docs/demo/recording/snackbox-loan-e2e-subtitles.md`

**Interfaces:**
- Consumes: `snackbox-loan-e2e-recording.mp4` (`1440×900`, `110.36초`), `docs/demo/recording/snackbox-loan-e2e-recording.md`
- Produces:
  - `SubtitleCue(index: int, start: float, end: float, lines: list[str])`
  - `parse_srt(path: Path) -> list[SubtitleCue]`
  - `validate_cues(cues: list[SubtitleCue], duration_sec: float, font_path: Path, font_size: int = 27, max_width: int = 1320, max_lines: int = 2, min_gap: float = 0.08) -> None`
  - `snackbox-loan-e2e-recording.ko.srt` 및 `docs/demo/recording/snackbox-loan-e2e-subtitles.md`

- [ ] **Step 1: 임시 `imageio-ffmpeg` 준비 및 `snackbox-loan-e2e-recording.mp4` 장면 전환 타임코드 실측**

  세션 임시 디렉터리(`$env:TEMP\ff_sub_tmp`)에 `imageio-ffmpeg`를 `--target` 설치해 FFmpeg 바이너리를 확보하고, `snackbox-loan-e2e-recording.mp4`의 정확한 길이와 `1초` 간격 프레임(필요 시 전환 구간 `0.2초` 간격)을 추출해 아래 10개 주요 전환 시점을 `0.1초` 단위로 실측한다:
  - Step 1 시작 / 동의 체크 & 금액 확인 / `Apply` 클릭 직후
  - Step 2 `Application status` 표시 시작 ~ Part 1 종료(`~25.88초`)
  - Step 3 `/` 대시보드 표시 시작 ~ `<APP_ID>` 클릭
  - Step 4-1 `Summary` 탭 표시
  - Step 4-2 `Cash flow` 상단 (`Monthly cash flow`) 표시
  - Step 4-3 `Cash flow` 하단 스크롤 (`Settlement reconciliation` `100%` / `8.6 days` → `Metric signals` `Cash buffer 8.1 days`)
  - Step 5-1 `Policy decision` 탭 (`Refer to officer → Eligible`, `R103` → `S003` 표)
  - Step 5-2 `Agent opinion` 탭
  - Step 6 `Officer decision` 탭 (`Approve` 입력 → `Send decision` → `Approved` 배지)
  - Step 7 `/apply/<APP_ID>` 고객 `4 Result` (`Approved` `$5000`)

  검증: 추출한 핵심 전환 프레임들을 `view`로 확인해 각 컷의 시작/종료 시점이 화면 전환과 `0.3초` 이내로 일치함을 확인한다.

- [ ] **Step 2: `burn_subtitles.py`에 `parse_srt`와 `validate_cues` 구현 및 검증 실행**

  `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\burn_subtitles.py`에 아래 시그니처를 구현한다:
  - `parse_srt(path: Path) -> list[SubtitleCue]`
  - `validate_cues(cues: list[SubtitleCue], duration_sec: float, font_path: Path, font_size: int = 27, max_width: int = 1320, max_lines: int = 2, min_gap: float = 0.08) -> None`
  - 검증 규칙(실패 시 명확한 `ValueError` 발생):
    - `cues`가 비어 있지 않음
    - 각 컷의 `0.0 <= start < end <= duration_sec`
    - 인접 컷 간 `curr.start - prev.end >= min_gap` (오버레이 겹침 방지)
    - 각 컷 `1 <= len(lines) <= max_lines`
    - `ImageFont.truetype(str(font_path), font_size).getbbox(line)` 기준 모든 줄 폭 `<= max_width`

- [ ] **Step 3: 실측 타임코드 기반 한글 `.srt` (`snackbox-loan-e2e-recording.ko.srt`) 작성 및 자동 검증**

  스펙 섹션 5의 10단계 메시지 아크에 따라 심사관 대상 구어체 설명형 한글 자막(11\~13컷, 컷당 1\~2줄, 약 20\~48자, 영어 TTS 번역 시에도 여유 있는 길이)을 `snackbox-loan-e2e-recording.ko.srt`에 UTF-8(BOM 없음)로 저장한다.
  특히 아래 두 핵심 포인트를 가장 선명하게 강조한다:
  - `Cash flow` 하단: 현금 여유는 `8.1일`로 기준 미만이지만, 마켓플레이스 정산은 `100%` 대사되고 `8.6일` 만에 빠르게 현금화됨.
  - `Policy decision`: 금융 데이터만 보면 `R103`으로 보류(`Refer to officer`)될 업체가, 마켓플레이스 정산 데이터(`S003`) 반영으로 즉시 승인 가능(`Eligible`)으로 전환됨.

  실행: `python <recordings>\burn_subtitles.py --validate-only --srt <recordings>\snackbox-loan-e2e-recording.ko.srt --video <recordings>\snackbox-loan-e2e-recording.mp4`
  기대 결과: `VALID: <N> cues, max_line_px=<W> <= 1320, max_end=<T> <= 110.36` 출력 및 종료 코드 `0`.

- [ ] **Step 4: 저장소 대본 문서 `docs/demo/recording/snackbox-loan-e2e-subtitles.md` 작성 및 문서 테스트 통과**

  `docs/demo/recording/snackbox-loan-e2e-subtitles.md`에 다음을 정리한다:
  - 대상 영상·하단 바 규격 요약(`1440×900` → `1440×1010`, `110px` 바, `Malgun Gothic Bold 27px`)
  - 전체 컷 표: `컷 번호 | 시작–종료 | 화면/단계 | 한글 자막 | 영어 나레이션 대본 (추후 작성)` (쌍 `~` 대신 `–` 또는 `\~` 사용, 셀 내 리터럴 파이프 없음)
  - 추후 영어 `.en.srt`로 동일한 하단 바 영상을 다시 생성하는 절차 요약

  실행: `pytest tests/docs/test_docs.py -q`
  기대 결과: 모든 테스트 PASS (`0 failed`).

---

### Task 2: 하단 전용 자막 바(`110px`, `1440×1010`) 번인 MP4 생성 및 시각 QA

**Files:**
- Modify (세션 폴더): `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\burn_subtitles.py`
- Create (세션 폴더): `C:\Users\jungwoonlee\.copilot\session-state\11113382-9e3c-461d-9e36-778baeb6ce9a\files\recordings\snackbox-loan-e2e-recording-ko-sub.mp4`

**Interfaces:**
- Consumes: Task 1의 `parse_srt`, `validate_cues`, `snackbox-loan-e2e-recording.ko.srt`, 원본 `snackbox-loan-e2e-recording.mp4`
- Produces:
  - `render_cue_png(cue: SubtitleCue, out_path: Path, font_path: Path, width: int = 1440, bar_height: int = 110, font_size: int = 27) -> Path`
  - `burn_video(video_path: Path, srt_path: Path, out_path: Path, ffmpeg_exe: Path, font_path: Path) -> None`
  - 완성 영상 `snackbox-loan-e2e-recording-ko-sub.mp4` (`1440×1010`, `110.36초`, H.264)

- [ ] **Step 1: `burn_subtitles.py`에 Pillow 자막 바 렌더러 및 FFmpeg 합성 함수 구현**

  - `render_cue_png(...)`: `1440×110` RGB PNG 생성 — 배경 `#0F172A`, `y=0`에 `1px` 가로선 `#334155`, `Malgun Gothic Bold 27px` 흰색(`#FFFFFF`) 텍스트를 수평·수직 중앙 정렬(2줄일 때 줄간격 `10px`)해 저장.
  - `burn_video(...)`:
    1. `video_path.resolve() == out_path.resolve()`이면 즉시 `ValueError`로 원본 덮어쓰기 차단.
    2. `validate_cues(...)` 선행 실행.
    3. 임시 디렉터리에 컷별 `cue_XX.png` 생성.
    4. FFmpeg `filter_complex_script` 파일 생성:
       - `[0:v]pad=1440:1010:0:0:color=0x0F172A,drawbox=x=0:y=900:w=1440:h=1:color=0x334155:t=fill[v0]`
       - 각 컷 `i`마다 `[v{i}][{i+1}:v]overlay=0:900:enable='between(t,{start:.3f},{end:.3f})'[v{i+1}]`
    5. `-c:v libx264 -pix_fmt yuv420p -crf 18 -preset medium -movflags +faststart -an`으로 `out_path` 인코딩.

- [ ] **Step 2: `snackbox-loan-e2e-recording-ko-sub.mp4` 빌드 및 메타데이터 검증**

  실행: `python <recordings>\burn_subtitles.py --video <recordings>\snackbox-loan-e2e-recording.mp4 --srt <recordings>\snackbox-loan-e2e-recording.ko.srt --out <recordings>\snackbox-loan-e2e-recording-ko-sub.mp4`
  검증 (FFmpeg 프로브):
  - 출력 파일 해상도 `1440x1010`, 길이 `110.36초` (±0.2초), 스트림 `h264 (yuv420p)` 확인.
  - 원본 `snackbox-loan-e2e-recording.mp4`가 여전히 `1440x900` · `5,260,957 bytes` 그대로인지 확인.

- [ ] **Step 3: 핵심 7장면 프레임 추출 및 `view` 시각 QA**

  `snackbox-loan-e2e-recording-ko-sub.mp4`에서 아래 7장면의 대표 시점 PNG를 임시 폴더로 추출하고 `view`로 직접 확인한다:
  1. Step 1 (대출 신청 3개 동의 + `$5000`)
  2. Step 3 (심사자 대시보드)
  3. Step 4-3 (`Cash flow` 하단 `Settlement reconciliation` `100%` / `Metric signals` `8.1 days`)
  4. Step 5-1 (`Policy decision` `Refer to officer → Eligible`, `R103` → `S003` 표)
  5. Step 5-2 (`Agent opinion`)
  6. Step 6 (`Officer decision` 승인)
  7. Step 7 (고객 `4 Result` `Approved`)

  체크 항목:
  - 모든 한글 글자가 선명하고 깨짐·겹침이 없는가?
  - 콘솔 UI(`R103`→`S003` 표, `Send decision` 버튼, 하단 행)가 단 1px도 가려지지 않았는가?
  - 각 화면의 내용과 하단 자막 설명이 정확히 일치하는가?
  - 문제가 있으면 `.srt` 문구·타임코드 또는 폰트 크기를 수정하고 Step 2\~3을 재실행한다.

- [ ] **Step 4: 임시 파일 및 임시 `imageio-ffmpeg` 디렉터리 정리**

  `$env:TEMP\ff_sub_tmp`와 QA용 임시 PNG 폴더를 삭제해 디스크를 정리한다(완성된 `.ko.srt`, `-ko-sub.mp4`, 원본 `.mp4`, `burn_subtitles.py`는 세션 녹화 폴더에 보존).

---

### Task 3: 최종 검증 및 저장소 상태 확인

**Files:**
- Verify: `docs/superpowers/specs/2026-12-06-snackbox-ko-subtitles-design.md`
- Verify: `docs/superpowers/plans/2026-12-06-snackbox-ko-subtitles.md`
- Verify: `docs/demo/recording/snackbox-loan-e2e-subtitles.md`

- [ ] **Step 1: 문서 테스트 전체 실행**

  실행: `pytest tests/docs/test_docs.py -v`
  기대 결과: 전체 PASS (`0 failed`).

- [ ] **Step 2: 저장소 청결 확인 및 최종 산출물 경로 보고**

  실행: `git status --short`
  기대 결과: 저장소 안에 `.mp4`, `.webm`, `.srt`, `.png` 등 바이너리/임시 파일이 전혀 없고, 문서 파일만 깔끔하게 존재함을 확인한다.
