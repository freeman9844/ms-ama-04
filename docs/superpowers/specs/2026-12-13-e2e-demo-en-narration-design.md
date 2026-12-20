# 설계: E2E 데모 영상 2편 영어 나레이션 및 영문 자막 제작

## 1. 의도와 목적

해외·영문 발표에서 `Mapo Snack Box`(기회 발굴: `R103 → S003 → Approved`)와 `Bucheon Toy Land`(숨은 위험 차단: `Eligible → R111 → Declined`) 두 편의 E2E 데모 영상을 즉시 재생할 수 있도록, 기존 무자막 원본 MP4에 **영어 Neural TTS 나레이션**과 **하단 전용 영문 자막 바**를 일관된 규격으로 입힌다.

## 2. 목표 · 비목표 · 실패 기준(Anti-goals)

- **목표**
  - 두 편 모두 동일한 발표자 보이스(`en-US-AvaMultilingualNeural`)와 동일한 자막 바 규격(`1440×1010`, 하단 `110px` 전용 바, UI 가림 0%)으로 완성된 MP4를 생성한다.
  - 각 컷의 영어 나레이션과 화면 영문 자막을 1:1로 일치시키고, 모든 컷 음성이 해당 타임코드 창 안에 여유 있게 끝나도록 정밀 동기화한다.
  - 저장소의 두 대본 문서(`docs/demo/recording/snackbox-loan-e2e-subtitles.md`, `docs/demo/recording/toyland-loan-e2e-subtitles.md`)의 빈 `영어 나레이션 대본` 열을 완성하고 `docs/demo/recording/README.md`를 갱신한다.
- **비목표**
  - 영상 재녹화, 배경음악(BGM) 추가, 한글 자막 영상 재제작, 신규 Azure 리소스 프로비저닝은 범위 밖이다.
- **실패 기준(Anti-goals)**
  - 컷 음성이 다음 컷과 겹치거나 문장 끝이 잘리는 현상.
  - `1.15x`를 넘는 과도한 배속으로 음성이 부자연스럽게 빨라지는 현상.
  - 자막 줄 폭 초과(`> 1320px`)·3줄 넘침·콘솔 UI 가림, 또는 미디어 파일(`.mp4`/`.srt`/`.mp3`)·실 환경 접미사의 Git 커밋.

## 3. 제약 조건

- 기존 `ais-<접미사>`(`rg-amalend`)는 사설망 전용(`publicNetworkAccess: Disabled`)이므로 로컬 워크스테이션에서 호출하지 않는다.
- 기존 무자막 원본 MP4(`snackbox-loan-e2e-recording.mp4`, `toyland-loan-e2e-recording.mp4`)와 한글 자막 MP4는 덮어쓰지 않고 보존한다.
- 임시 패키지(`edge-tts`, `imageio-ffmpeg`)와 중간 오디오 파일은 `%TEMP%`에만 설치·생성하고 작업 종료 시 삭제한다.
- 완성 미디어 산출물은 세션 워크스페이스(`files\recordings\`)에만 저장하고 Git에는 문서만 반영한다.

## 4. 검토한 방식과 선택 근거

1. **방식 A (선택): `edge-tts` Microsoft Neural TTS + 컷별 타임코드 동기화 + 영문 자막 번인**
   - 추가 Azure 리소스·과금 없이 자연스러운 Neural 발표자 음질(`en-US-AvaMultilingualNeural`)을 확보하고, 기존 `burn_subtitles.py` 파이프라인과 완전 자동화로 결합할 수 있다.
2. **방식 B (미선택): 별도 공개 Azure AI Speech 리소스 생성 후 공식 Neural TTS 호출**
   - 공식 SLA·SSML 제어는 가능하지만 별도 유료·공개 리소스 생성 및 정리 부담이 크다.
3. **방식 C (미선택): Windows 내장 로컬 TTS (`System.Speech`)**
   - 오프라인 동작은 가능하지만 구형 SAPI 합성음 품질이 영문 발표 기준에 못 미친다.

## 5. 확정된 세부 설계

- **대상 영상 및 산출물 (`files\recordings\`):**
  - `Mapo Snack Box` (`110.36초`, 14컷): `snackbox-loan-e2e-recording.en.srt`, `snackbox-loan-e2e-recording-en.mp4`
  - `Bucheon Toy Land` (`143.80초`, 22컷): `toyland-loan-e2e-recording.en.srt`, `toyland-loan-e2e-recording-en.mp4`
- **보이스 및 나레이션 규칙:**
  - 보이스: `en-US-AvaMultilingualNeural` (명료한 여성 발표자 톤, 기본 속도 `+0%`, 전문 심사관 대상 간결한 구어체 영어)
  - 컷별 음성은 실제 재생 길이를 측정해 `(cue.end - cue.start)` 창 안에 최소 `0.15초` 여유를 두고 끝나도록 대본을 다듬는다. 미세 초과 시에만 FFmpeg `atempo`(최대 `1.12` 상한)를 적용하고, 그 이상 초과하는 컷은 대본 자체를 축약해 재생성한다.
  - 오디오 타임라인은 48kHz 스테레오 기준으로 각 컷 시작 시각(`cue.start`)에 무겹침 배치하고, EBU R128 라우드니스 정규화(`loudnorm`) 후 AAC `192kbps`로 영상에 무손실 비디오 복사(`-c:v copy`)로 합친다.
- **영문 자막 바 규격:**
  - 기존 `burn_subtitles.py` 규격 유지: `1440×1010`(영상 `900px` + 하단 `110px`), 배경 `#0F172A`, 상단 `1px` 구분선 `#334155`, 흰색 `#FFFFFF`, 중앙 정렬, 최대 2줄, 최대 폭 `1320px`.
  - 폰트(구현 측 결정): 영문 가독성을 위해 Windows 내장 `Segoe UI Semibold`(`seguisb.ttf`, 없을 시 `segoeuib.ttf`) `27px` 사용.
- **검증 기준:**
  - 컷별 오디오 길이 vs 슬롯 길이 리포트에서 **오버랩 0건·절단 0건·`atempo <= 1.12`** 확인.
  - 최종 MP4 두 편의 `ffprobe`/`ffmpeg` 스트림 확인(`1440×1010` H.264 + AAC 48kHz 오디오 트랙, 원본과 동일한 재생 시간).
  - 각 편 핵심 장면 3\~4프레임 시각 QA(영문 자막 가독성·줄바꿈·정렬) 및 `pytest tests/docs/test_docs.py -q` 통과.

## 6. 구현 단계에 남긴 항목

- 재사용 가능한 Python 합성 스크립트(`narrate_video.py`, 세션 `files\recordings\` 보관) 구현 및 단위 테스트(타임코드 배치·오버랩 검증·`atempo` 상한 검사).
- 두 편 총 36컷의 자연스러운 영어 대본 작성 및 실제 TTS 합성 길이 기반 문장 다듬기.
- 문서 업데이트(`snackbox-loan-e2e-subtitles.md`, `toyland-loan-e2e-subtitles.md`, `README.md`) 및 임시 디렉터리 정리.
