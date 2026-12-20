# 자막·나레이션 대본: Mapo Snack Box E2E 데모 영상

`docs/demo/recording/snackbox-loan-e2e-recording.md` 절차로 녹화한 `Mapo Snack Box` (`seller-snackbox-22`, `$5,000`, `app-20261206-9c4576`, `110.36초`, `1440×900`) 데모 영상의 한글 자막 및 영어 나레이션·영문 자막 원본 대본입니다.

- **대상:** 심사관(Loan Officers)
- **핵심 메시지:** 은행·세무 같은 금융 데이터만으로 업체를 판단하지 말고, 마켓플레이스·정산 데이터를 함께 참고할 때 놓칠 뻔한 우량 셀러를 객관적으로 선별할 수 있음을 보여 준다.
- **산출물 구성:** 무자막 원본(`snackbox-loan-e2e-recording.mp4`)을 기준으로 **한글 자막 무음판**(`-sub.mp4`)과 **영어 나레이션·영문 자막판**(`-en.mp4`)을 별도 생성한다.

## 1. 자막 바 및 영어 나레이션 규격

- **배치 방식:** 기존 `1440×900` 영상 아래에 `110px` 전용 자막 바를 추가(최종 해상도 `1440×1010`, 콘솔 UI 가림 0%)
- **배경 및 구분선:** 배경 `#0F172A`, 상단 `1px` 구분선 `#334155`
- **타이포그래피:** 한글 `Malgun Gothic Bold` / 영문 `Segoe UI Semibold`, `27px`, 흰색(`#FFFFFF`), 중앙 정렬, 최대 `2줄`, 좌우 여백 각 `60px` (최대 줄 폭 `1320px`), 줄간격 `10px`
- **영어 나레이션 음성 (`-en.mp4`):** Microsoft Neural TTS `en-US-AvaMultilingualNeural` (`edge-tts`), `AAC 48kHz stereo` (`-16 LUFS`, true peak `-1.5 dBTP`), 컷별 최소 여유 `0.15초`·최대 템포 보정 `1.12x` (실측 최대 `1.104x`)

## 2. 장면별 타임코드 및 자막·나레이션 대본 (총 14컷)

| 컷 | 시작–종료 | 단계 / 화면 | 한글 자막 | 영어 나레이션 대본 (`en.srt`) |
|---|---|---|---|---|
| 1 | `00:00.8`–`00:07.2` | Step 1a · `/apply` 데이터 동의 3개 | Mapo Snack Box가 은행·세무 기록뿐 아니라, / PG·마켓플레이스 정산 데이터까지 함께 동의하며 대출을 신청합니다. | Mapo Snack Box applies for a loan, consenting to bank, tax, / and marketplace settlement data. |
| 2 | `00:07.4`–`00:13.7` | Step 1b · `$5,000` / `6개월` 제출 | 희망 한도 $5,000와 6개월 상환 조건을 확인한 뒤 / 신청서를 제출합니다. | After confirming a $5,000 request and 6-month term, / the seller submits the application. |
| 3 | `00:14.0`–`00:25.6` | Step 2 · `Application status` | 신청 즉시 금융 기록과 마켓플레이스 데이터가 함께 수집되고, / AI 심사 에이전트가 입체적으로 검토해 심사관에게 전달합니다. | Financial records and marketplace data are assembled right away, / and AI underwriting agents review both before handing the case to an officer. |
| 4 | `00:28.0`–`00:35.2` | Step 3 · `/` 심사자 대시보드 | 이제 심사관 화면입니다. 방금 접수된 Mapo Snack Box 건이 / 승인 대기 목록 최상단에 바로 표시됩니다. | Now in the officer console, Mapo Snack Box appears / at the top of the awaiting-officer queue. |
| 5 | `00:35.6`–`00:46.2` | Step 4-1 · 상세 진입 및 `Summary` | 요약 화면에서는 이미 Eligible과 $5,000 한도가 제시됩니다. / 금융 데이터만으로 놓쳤을 부분을 마켓 데이터가 어떻게 보충했는지 보겠습니다. | Summary already shows Eligible with a $5,000 limit. / Let's see how marketplace data filled in what bank records missed. |
| 6 | `00:46.5`–`00:50.8` | Step 4-2 · `Cash flow` 상단 | 먼저 은행·세무 기준 현금흐름만 보면 / 현금 여유가 얇아 리스크가 커 보입니다. | Bank and tax cash flow alone looks risky / with a thin cash buffer. |
| 7 | `00:51.1`–`01:00.2` | Step 4-3a · `Settlement reconciliation` | 하지만 마켓플레이스 정산 데이터로 빈틈을 채워 보면 / 100% 정확히 대사되고 평균 8.6일 만에 빠르게 현금화됩니다. | Marketplace settlement data closes that gap: payouts reconcile / at 100% and convert to cash in 8.6 days. |
| 8 | `01:00.5`–`01:06.2` | Step 4-3b · `Metric signals` | 은행 계좌의 현금 여유는 8.1일로 기준(10일) 미만이지만, / 마켓플레이스의 매출·정산·평점 지표는 모두 탄탄합니다. | Bank buffer is 8.1 days, under 10, / yet marketplace metrics stay strong. |
| 9 | `01:06.6`–`01:11.3` | Step 5-1a · `Policy decision` (`R103`) | Policy decision을 보면, 은행·세무 기록만으로는 현금 여유가 / 10일 미만(R103)이라 심사 보류(Refer to officer) 판정이 나옵니다. | Bank data alone triggers R103: / Refer to officer. |
| 10 | `01:11.5`–`01:16.2` | Step 5-1b · `Policy decision` (`S003`) | 하지만 마켓플레이스 정산 데이터(S003)가 이 한계를 보충하면서, / 즉시 승인 가능(Eligible) 판정으로 전환됩니다. | Marketplace rule S003 / upgrades it to Eligible. |
| 11 | `01:16.5`–`01:23.2` | Step 5-2 · `Agent opinion` | Agent opinion은 금융과 마켓플레이스 근거를 하나로 요약해 / 심사관이 놓치는 부분 없이 빠르게 판단하도록 돕습니다. | Agent opinion unifies financial and marketplace evidence / so the officer can decide with confidence. |
| 12 | `01:23.5`–`01:31.0` | Step 6a · `Officer decision` 입력·제출 | 충분한 근거를 확인한 심사관이 Approve와 사유를 입력해 승인합니다. / 데이터 분석은 AI가 보충하고, 최종 결정은 심사관이 내립니다. | With clear evidence, the officer enters Approve. / AI enriches the data; humans make the final call. |
| 13 | `01:31.4`–`01:44.0` | Step 6b · `Approved` 배지 반영 | 금융 데이터만 봤다면 보류하거나 놓쳤을 우량 셀러를 / 마켓플레이스 데이터로 객관적으로 입증해 최종 승인(Approved)했습니다. | A strong seller that bank data alone would have held back / is now objectively verified by marketplace data and Approved. |
| 14 | `01:44.4`–`01:50.1` | Step 7 · 고객 `4 Result` (`Approved`) | 승인 직후 고객 신청 화면에도 / Approved · $5,000 결과가 즉시 반영됩니다. | Immediately after approval, the borrower portal reflects / Approved for $5,000. |

*(표 안의 `/`는 영상 하단 자막 바의 줄바꿈 위치를 나타낸다.)*

## 3. 한글 자막판·영어 나레이션판 재생성 방법

1. **한글 자막 무음판 (`-sub.mp4`):** 무자막 원본(`snackbox-loan-e2e-recording.mp4`)에 한글 `.srt`와 `Malgun Gothic Bold`를 지정해 `burn_subtitles.py`를 실행한다.
2. **영어 나레이션·영문 자막판 (`-en.mp4`):** 위 표의 **영어 나레이션 대본**을 `snackbox-loan-e2e-recording.en.srt`로 저장한 뒤, 임시 환경에 `edge-tts`와 `imageio-ffmpeg`를 준비하고 `narrate_video.py --video snackbox-loan-e2e-recording.mp4 --srt snackbox-loan-e2e-recording.en.srt --out snackbox-loan-e2e-recording-en.mp4 --voice en-US-AvaMultilingualNeural --font C:\Windows\Fonts\seguisb.ttf`를 실행한다.
3. 파이프라인은 컷별 TTS 음성을 합성한 뒤 슬롯 길이 대비 최소 `0.15초` 여유와 최대 `1.12x` 템포를 자동 검증하며, 초과 컷이 있으면 자막 합성 전에 실패시켜 대본 길이를 조정하도록 안내한다.
