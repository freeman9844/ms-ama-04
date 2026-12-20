# 자막·나레이션 대본: Bucheon Toy Land E2E 데모 영상

`docs/demo/recording/toyland-loan-e2e-recording.md` 절차로 녹화한 `Bucheon Toy Land` (`seller-toyland-26`, `$5,000`, `app-20261207-d42f60`, `143.80초`, `1440×900`) 데모 영상의 한글 자막 및 영어 나레이션·영문 자막 원본 대본입니다.

- **대상:** 심사관(Loan Officers)
- **핵심 메시지:** `Mapo Snack Box`(기회 발굴)와 대칭되는 반대 시나리오로, 은행·세무·정산 대사 지표만 보면 매우 우량(`Eligible`, `DSCR 4.163`, 현금 버퍼 `28.1일`, 정산 대사율 `100%`, `Metric signals` 12개 올 `Passed`)해 보이는 셀러라도 마켓플레이스 운영 데이터에서 최근 90일 주문 취소율 급증(`13.1%` > 기준 `8.0%`, `R111`)이라는 숨은 위험을 포착해 심사관의 최종 거절(`Decline`)로 선제 차단할 수 있음을 보여 준다.
- **산출물 구성:** 무자막 원본(`toyland-loan-e2e-recording.mp4`)을 기준으로 **한글 자막 무음판**(`-sub.mp4`)과 **영어 나레이션·영문 자막판**(`-en.mp4`)을 별도 생성한다.

## 1. 자막 바 및 영어 나레이션 규격

- **배치 방식:** 기존 `1440×900` 영상 아래에 `110px` 전용 자막 바를 추가(최종 해상도 `1440×1010`, 콘솔 UI 가림 0%)
- **배경 및 구분선:** 배경 `#0F172A`, 상단 `1px` 구분선 `#334155`
- **타이포그래피:** 한글 `Malgun Gothic Bold` / 영문 `Segoe UI Semibold`, `27px`, 흰색(`#FFFFFF`), 중앙 정렬, 최대 `2줄`, 좌우 여백 각 `60px` (최대 줄 폭 `1320px`), 줄간격 `10px`
- **영어 나레이션 음성 (`-en.mp4`):** Microsoft Neural TTS `en-US-AvaMultilingualNeural` (`edge-tts`), `AAC 48kHz stereo` (`-16 LUFS`, true peak `-1.5 dBTP`), 컷별 최소 여유 `0.15초`·최대 템포 보정 `1.12x` (실측 최대 `1.102x`)

## 2. 장면별 타임코드 및 자막·나레이션 대본 (총 22컷)

| 컷 | 시작–종료 | 단계 / 화면 | 한글 자막 | 영어 나레이션 대본 (`en.srt`) |
|---|---|---|---|---|
| 1 | `00:00.3`–`00:07.2` | Step 1a · `/apply` 데이터 동의 3개 | 겉보기엔 우량하지만 마켓 데이터가 숨은 위험을 드러내는 / Bucheon Toy Land가 3종 데이터 수집에 동의하며 대출을 신청합니다. | Bucheon Toy Land looks strong on paper, yet hides marketplace risk. / It consents to apply. |
| 2 | `00:07.6`–`00:13.9` | Step 1b · `$5,000` / `6개월` · 자동 조정 제출 | 신청 금액 $5,000, 기간 6개월과 자동 상환 조정을 선택하고 / Apply 버튼으로 실시간 심사를 시작합니다. | Selecting $5,000, six months, and auto-adjust, / the seller clicks Apply. |
| 3 | `00:14.3`–`00:19.8` | Step 2a · `Application status` 접수 | 신청이 접수되면 에이전트가 계좌·세무·정산·마켓 데이터를 수집해 / 심사 지표 산출과 정책 판정을 자동으로 진행합니다. | Agents gather bank, tax, and market data / to run policy rules. |
| 4 | `00:20.2`–`00:25.5` | Step 2b · 심사역 콘솔 전환 예고 | 이제 심사역 콘솔로 이동해 금융 데이터와 마켓 데이터가 / 어떤 차이를 만들어 냈는지 직접 확인해 보겠습니다. | In the officer console, bank and market data / tell opposite stories. |
| 5 | `00:26.6`–`00:33.4` | Step 3 · `/` 심사자 대시보드 | 대시보드 최상단에 방금 접수된 Bucheon Toy Land가 / Awaiting officer와 Defer judgment(판단 유보) 상태로 올라왔습니다. | At the top of the dashboard, Bucheon Toy Land appears / as Awaiting officer with a Defer judgment recommendation. |
| 6 | `00:34.2`–`00:39.0` | Step 4-1a · `Summary` 상단 KPI | Summary 상단에서는 정책 판정 Refer to officer와 / 에이전트 권고 Defer judgment가 함께 표시됩니다. | Summary pairs Refer to officer / with Defer judgment. |
| 7 | `00:39.4`–`00:45.4` | Step 4-1b · `Summary` 하단 (`Strengths` / `Risks`) | 아래로 내려 보면 Strengths는 DSCR 4.163 등 10개나 되지만, / Risks에 R111 주문 취소율 급증이 핵심 위험으로 포착돼 있습니다. | Ten green Strengths stand out, / but R111 flags cancellation risk. |
| 8 | `00:47.2`–`00:51.4` | Step 4-2 · `Cash flow` 상단 | Cash flow 차트를 보면 월별 매출과 순현금흐름이 안정적이어서 / 재무 흐름만으로는 매우 우량한 사업자로 보입니다. | Monthly cash flow looks steady / and financially healthy. |
| 9 | `00:51.9`–`00:56.9` | Step 4-3a · `Settlement reconciliation` | Settlement reconciliation에서도 정산 대사율 100%, / 선정산 추정 0건으로 계좌와 정산 원장이 완벽히 일치합니다. | Settlement reconciliation hits 100%, / with zero advances. |
| 10 | `00:57.4`–`01:02.6` | Step 4-3b · `Metric signals` (12개 올 초록) | 하단 Metric signals 역시 현금 버퍼 28.1일·세무 일치율 100% 등 / 12개 지표가 모두 초록불(Passed)이라 위험을 찾기 어렵습니다. | All twelve Metric signals pass, / including 100% tax match. |
| 11 | `01:04.5`–`01:11.6` | Step 4-4 · `Marketplace seller` (핵심 단서) | 하지만 Marketplace seller 탭에서 숨은 위험이 드러납니다. / Coupang 10.9%, Naver 13.6%, Qoo10 17.7%로 취소율이 급증했습니다. | Marketplace seller reveals the risk: / cancellations jumped across Coupang, Naver, and Qoo10. |
| 12 | `01:13.4`–`01:18.7` | Step 5-1a · `Policy decision` (`Eligible` → `Refer`) | Policy decision은 금융·세무만 보면 Eligible($5,000)이지만 / 마켓 데이터를 합치면 Refer to officer로 판정이 엄격해집니다. | Bank records alone are Eligible, / but market data forces Refer. |
| 13 | `01:19.1`–`01:24.2` | Step 5-1b · `Policy decision` (`R111` 상세) | 최근 90일 평균 취소율이 13.1%로 기준(8.0%)을 넘어 R111이 발동해, / 금융 데이터만으로 놓칠 운영 위험을 마켓 데이터가 포착했습니다. | 13.1% cancellations breach / the 8% R111 limit. |
| 14 | `01:25.6`–`01:30.6` | Step 5-2a · `Agent opinion` 상단 (`Agent assessment`) | Agent opinion 상단에서는 정책 판정과 일치하는 / Defer judgment 권고와 검토 통과 결과를 먼저 보여 줍니다. | Agent opinion shows Defer judgment / and a passed review. |
| 15 | `01:31.1`–`01:36.9` | Step 5-2b · `Agent summary` · 체크 항목 (`3/3`) | 아래 Agent summary와 체크 항목(3/3 검증 통과)에서 / 취소율 급증 원인·지속성과 미정산 잔액 위험 확인을 권고합니다. | Three verified check items highlight / cancellation drivers and unsettled balances. |
| 16 | `01:37.4`–`01:42.7` | Step 5-2c · `Claims and evidence` (`45 cases`) | Claims and evidence에서는 에이전트의 모든 주장이 / 실제 계측 수치와 원천 거래 ID에 연결돼 검증된 것을 확인합니다. | All 45 claims trace directly / to metrics and transaction IDs. |
| 17 | `01:43.2`–`01:48.2` | Step 5-2d · `Improvement conditions` · `Reflection loop` | 하단 Improvement conditions는 취소율을 8% 이하로 낮추면 개선됨을, / Reflection loop는 2라운드 자체 검토를 거쳐 통과했음을 보여 줍니다. | Improvement needs 8% cancellations; / Reflection passed two rounds. |
| 18 | `01:49.8`–`01:57.8` | Step 6a · `Officer decision` (`Decline` 입력·제출) | Officer decision에서 심사역은 R111 취소율 급증 사유를 기록하고 / Decline을 선택해 최종 거절 결정을 전송합니다. | In Officer decision, the officer records the R111 / cancellation spike, selects Decline, and submits. |
| 19 | `01:58.5`–`02:04.5` | Step 6b · 큐 전달 및 정책 재검증 | 결정 요청이 오케스트레이터 큐로 전달되면 / 정책 한도와 상태를 재검증해 심사 이력에 기록합니다. | The orchestrator queue re-validates policy limits and state / before writing the decision to the audit log. |
| 20 | `02:04.9`–`02:10.6` | Step 6c · 사람 최종 관문 강조 | 재무 수치상 우량해 보여도 마켓 운영 이상 징후가 확인되면 / 사람이 최종 관문에서 선제적으로 리스크를 차단할 수 있습니다. | Even with strong financials, human officers / block hidden marketplace risk early. |
| 21 | `02:11.1`–`02:14.8` | Step 6d · `Declined` 배지 반영 | 심사 상태가 Declined로 확정되었고, / 입력한 R111 거절 사유가 감사 기록으로 남았습니다. | Status is Declined, / with R111 audited. |
| 22 | `02:15.3`–`02:23.5` | Step 7 · 고객 `4 Result` (`Declined`) | 고객 화면에서도 4 Result가 Declined로 즉시 반영되며, / 마켓 데이터가 숨은 위험을 걸러내는 E2E 흐름이 완료됩니다. | The borrower portal immediately shows 4 Result as Declined, / completing an end-to-end flow that catches hidden risk. |

*(표 안의 `/`는 영상 하단 자막 바의 줄바꿈 위치를 나타낸다.)*

## 3. 한글 자막판·영어 나레이션판 재생성 방법

1. **한글 자막 무음판 (`-sub.mp4`):** 무자막 원본(`toyland-loan-e2e-recording.mp4`)에 한글 `.srt`와 `Malgun Gothic Bold`를 지정해 `burn_subtitles.py`를 실행한다.
2. **영어 나레이션·영문 자막판 (`-en.mp4`):** 위 표의 **영어 나레이션 대본**을 `toyland-loan-e2e-recording.en.srt`로 저장한 뒤, 임시 환경에 `edge-tts`와 `imageio-ffmpeg`를 준비하고 `narrate_video.py --video toyland-loan-e2e-recording.mp4 --srt toyland-loan-e2e-recording.en.srt --out toyland-loan-e2e-recording-en.mp4 --voice en-US-AvaMultilingualNeural --font C:\Windows\Fonts\seguisb.ttf`를 실행한다.
3. 파이프라인은 컷별 TTS 음성을 합성한 뒤 슬롯 길이 대비 최소 `0.15초` 여유와 최대 `1.12x` 템포를 자동 검증하며, 초과 컷이 있으면 자막 합성 전에 실패시켜 대본 길이를 조정하도록 안내한다.
