# 사후 26주 데모 영상 라이브 주별 진행 재녹화 설계

## 1. 의도와 배경 (Intent & Why)

기존 영어 데모 영상(`postloan-two-case-demo-en.mp4`)은 `Bundang Pet Care Shop`(`seller-petcare-16`)이 이미 26주 재생과 상환(`Loan repaid`)이 끝난 결과 화면만 사후 조회하는 구조였다. 캡스톤 심사위원이 **에이전트가 매주 사후 모니터링을 실제로 수행하며 변화에 자율 대응하는 과정**을 눈으로 확인하려면, `Not started`(`0/26 weeks`) 상태에서 `Replay 26 post-loan weeks`를 직접 시작해 **주차가 한 주씩 올라가며 유입 차트·KPI·5주차 일시 미납 및 자동 복구·26주차 상환 완료까지 변화하는 라이브 흐름**을 담아야 한다.

## 2. 목표 · 비목표 · 실패 기준 (Goals, Non-goals, Anti-goals)

### 목표 (Goals)
- **Case 1 (`Bundang Pet Care Shop`, `seller-petcare-16`) 라이브 26주 진행 녹화:** `0/26 weeks`에서 `Replay 26 post-loan weeks`를 클릭해 `W1~W6` 실시간 진행(`W5` `Missed 1` 빨간 KPI 전환 → `W6` `Repaid 1/6` 자동 회복 포함) → `W7~W25` 3.5\~4배속 타임랩스 → `26/26` `Replay completed` · `Loan repaid` 전환 → 완료 직후 `Repayment ledger`와 `Collections proposal`(`Sent by agent (auto, pre-approved script)` · 공정 추심 5/5 `Pass` · `Delivery result: Sent`) 확인까지 연속 흐름으로 담는다.
- **Case 2 (`Seongsu Daily Look`, `seller-dailylook-01`) 2건 대비 일관성 유지:** 같은 라이브 콘솔 세션에서 새로 준비한 14주 일시정지 건(`Awaiting officer approval`)으로 이동해 고위험 경보·근거·추심 제안 확인 → 실시간 `Approve and send` 클릭 → `Delivery result: Sent` 및 `Continue replay` 전환까지 녹화한다.
- **영어 나래이션 + `toyland` 스타일 하단 2줄 영문 자막 바 적용:** `en-US-AvaMultilingualNeural` 영어 나래이션(`-16 LUFS`, `AAC 192k 48kHz`)과 1:1 verbatim 2줄 영문 자막 바(`1920x1126`, 전용 `#0F172A` 120px 바 + `1px #334155` 구분선, Pillow `seguisb.ttf` 32px) 및 동반 `.en.srt`를 생성한다.
- **인프라 원상 복원:** 녹화를 위해 기동한 `agw-amalend`는 녹화 완료·검증 즉시 다시 `Stopped` 상태로 복원한다(임시 WAF IP 규칙을 추가한 경우 함께 원복).

### 비목표 (Non-goals)
- 콘솔 UI·오케스트레이터 백엔드(`REPLAY_WEEK_SECONDS`, `loan.html` 등) 코드 변경.
- 한국어 자막 버전 재제작(기존 `postloan-two-case-demo.mp4`는 그대로 보존).
- Case 2(`Seongsu Daily Look`)의 1\~14주차 전체 재생 과정 녹화(기존처럼 14주차 `Replay paused` 상태에서 바로 심사역 검토·승인 흐름에 집중).

### 실패 기준 (Anti-goals)
- `<meta http-equiv="refresh" content="3">`로 인해 녹화 중 스크롤이 튀거나 화면이 어지럽게 흔들리는 결과물.
- 5주차 `Missed 1` 또는 6주차 `Repaid 1/6` 전환이 누락되거나 타임랩스 구간에 묻혀 보이지 않는 결과물.
- 연락 가능 시간(`08:00~21:00 KST`) 밖이거나 모델 폴백으로 인해 `Bundang Pet Care Shop`이 자동 발송 대신 `Awaiting officer approval`로 멈추는 상태 그대로 녹화하는 것.
- 작업 완료 후 `agw-amalend`가 `Running` 상태로 방치되는 것.

## 3. 제약 조건 (Constraints)

- **라이브 환경 조건:** `rg-amalend`의 Container Apps(`ca-console`, `ca-policy`, `ca-mockapi`)와 Service Bus(`sb-<접미사>`)는 실행 중이나 `agw-amalend`가 `Stopped`(기동 약 6\~10분). 신규 신청 접수(`USD_ORIGINATION_ENABLED`)와 `waf-amalend` 운영자 IP 허용 상태를 사전 확인해야 한다.
- **시간 조건:** 자동 발송 및 승인 발송의 `Delivery result: Sent` 확보를 위해 `08:00~21:00 KST` 창 내에서 녹화한다.
- **재생 불가 규칙:** 이미 `Loan repaid`인 대출은 재실행 불가(`409`)이므로 반드시 신규 `seller-petcare-16` 대출을 신청·승인해 `Not started`(`0/26 weeks`) 상태로 준비한다.
- **화면 갱신 특성:** `REPLAY_WEEK_SECONDS = 3.0`, `loan.html` 3초 메타 리프레시로 26주 전체 원본은 약 80\~90초 소요되며, 매 리프레시마다 스크롤이 최상단(`scrollY = 0`)으로 이동한다.
- **저장소·보안 규칙:** 커밋 문서에 실제 Azure 접미사 대신 `<접미사>`를 사용하고, 영상 바이너리(`.mp4`, `.srt`)는 `C:\Users\jungwoonlee\Downloads\`에 저장하며 Git 저장소에 커밋하지 않는다.

## 4. 검토한 접근안 (Approaches)

| 접근안 | 방식 요약 | 트레이드오프 | 채택 여부 |
|---|---|---|---|
| **안 A (채택)** | 상단 대시보드(KPI 4종 + `Agent watch journal` 주별 차트) 고정 1회 연속 녹화 → `W7~W25`만 3.5\~4배속 타임랩스 후처리 → `W26 Loan repaid` 직후 하단 `Repayment ledger`·`Collections proposal` 확인 → Case 2 라이브 승인 녹화 | 5주차 순간에는 상단 `Missed 1` 전환을 먼저 보고 하단 자동발송 카드는 26주 완료 직후 확인하지만, 3초 메타 리프레시와 스크롤 충돌이 전혀 없고 두 건 목록·ID가 완전히 일치 | **채택** |
| 안 B | `W5` `Missed 1` 시점에 하단 자동발송 카드로 즉시 스크롤해 보여준 뒤 상단 복귀 | 시간순 인과는 직접적이나, 3초 메타 리프레시와 충돌해 강제 스크롤 복원·화면 전환이 번잡함 | 미채택 |
| 안 C | Case 1만 라이브 재녹화하고 Case 2는 기존 영상 후반부를 재사용 | Case 2 사전 세팅 시간은 절약되나 `/loans` 목록 ID·날짜·순서가 앞뒤 불일치 | 미채택 |

**채택 이유:** `loan.html`의 3초 메타 리프레시 구조를 거스르지 않으면서도, 최상단 한 화면(`1920x1006`) 안에서 `0/26` → `W1~W4` 누적 → `W5 Missed 1` 빨간 KPI → `W6 Repaid 1/6` 자동 회복 → `W7~W25` 주별 타임랩스 → `26/26 Loan repaid`까지 가장 안정적이고 선명하게 보여줄 수 있으며, 같은 세션에서 준비한 Case 2와 목록 일관성까지 유지된다.

## 5. 확정된 구현 방향 (Decided How)

1. **사전 인프라 기동 및 점검:**
   - `az network application-gateway start -g rg-amalend -n agw-amalend`로 콘솔 접속 경로를 기동한다.
   - 공인 IP의 WAF 통과 여부와 `/apply` 신규 접수 가능 여부를 확인한다(필요 시 WAF 허용 목록 임시 추가 후 작업 종료 시 원복).
2. **2건 라이브 사전 스테이징:**
   - **Case 1 (`Bundang Pet Care Shop`, `seller-petcare-16`):** `/apply?applicant_id=seller-petcare-16` 신청(`$5,000`, `6 months`) → 승인(`Approve`) 완료 후 **재생 버튼을 누르지 않은 `Not started`(`0/26 weeks`)** 상태로 대기.
   - **Case 2 (`Seongsu Daily Look`, `seller-dailylook-01`):** 신청·승인 후 26주 재생 실행 → 9주차 고객 안내(`Keep current schedule`) 응답 및 `Continue replay` → 13\~14주차 `Replay paused` · `Collections proposal` `Awaiting officer approval` 상태 확인(결정하지 않고 대기).
3. **Playwright 연속 라이브 녹화 (`1920x1006`, 30fps, 영어 콘솔 `?lang=en`):**
   - **장면 1 (오프닝 · `/loans` 목록):** `Bundang Pet Care Shop`(`Not started`)과 `Seongsu Daily Look`(`Replay paused`) 두 건을 나란히 소개.
   - **장면 2 (Case 1 라이브 26주 시작 · `W0~W6` 실시간):** `Bundang Pet Care Shop` 진입 → `Replay 26 post-loan weeks` 클릭 → 상단 대시보드(KPI 4종 + `Agent watch journal` 주별 차트) 고정 촬영으로 `W1~W4` 유입·진행률 누적 → **`W5` `Loan` KPI 빨간 `Missed 1` 전환** → **`W6` `Repaid 1/6` 자동 해소**를 실시간 그대로 담음.
   - **장면 3 (Case 1 `W7~W25` 타임랩스 대상 구간 + `W26 Loan repaid`):** 상단 대시보드 고정 유지로 `26/26 weeks` · `Replay completed` · `Loan repaid` 도달까지 연속 녹화. Playwright 스크립트가 각 주차(`1/26`, `5/26`, `6/26`, `7/26`, `25/26`, `26/26`) 전환 시각을 `timestamps.json`에 정밀 기록한다.
   - **장면 4 (Case 1 완료 직후 하단 자동발송 검증):** 자동 새로고침이 종료된 뒤 부드럽게 스크롤해 `Repayment ledger`(1회차 납부 완료 + `col-...` 케이스 링크)와 `Collections proposal`(`Sent by agent (auto, pre-approved script)` · 5/5 `Pass` · `Delivery result: Sent`)을 확인.
   - **장면 5 (Case 2 고위험 경보 & 라이브 심사역 승인):** `/loans` → `Seongsu Daily Look` 진입 → `Replay paused` 배너·KPI(`High 1`, `Missed 1`, `Lowest cash buffer`)·`Agent watch journal`·`Why officer approval: Hardship signal` 확인 → `Approve and send` 클릭 → `Delivery result: Sent` 및 `Continue replay` 전환 확인.
4. **FFmpeg 타임랩스 + 영어 나래이션 + 하단 2줄 영문 자막 합성:**
   - `timestamps.json` 기준으로 `[t_w7_start, t_w25_end]` 구간만 `setpts` `3.5~4.0x` 배속 타임랩스 적용(전체 영상 길이 약 **2분 15초\~2분 30초** 목표).
   - 우측 상단 3색 단계 배지(타임랩스 구간에는 `4x Time-lapse · W7–W25` 표기) + 하단 전용 `1920x120` `#0F172A` 자막 바(`1920x1126` 최종 해상도) + `en-US-AvaMultilingualNeural` 영어 나래이션(`-16 LUFS`, `atempo <= 1.06`, 세그먼트 간격 `>= 0.35s`) + `.en.srt` 1:1 생성.
5. **시각·오디오 QA 및 인프라 원복:**
   - 핵심 키프레임(`0/26` 시작, `W5 Missed 1`, `W6` 복구, `W7~W25` 타임랩스, `W26 Loan repaid`, Case 1 하단 자동발송 카드, Case 2 라이브 승인 후) 및 오디오 볼륨(`mean`/`max`) 확인.
   - 확인 직후 `az network application-gateway stop -g rg-amalend -n agw-amalend` 실행(및 임시 WAF 규칙 원복) 후 `Stopped` 상태 검증.

## 6. 구현자에게 위임되는 세부 결정 (Left to the Builder)

아래 항목은 합리적 기본값으로 제안하며, 설계 승인 시 별도 수정 요청이 없으면 이대로 진행한다.

- **출력 파일 경로 (제안):** `C:\Users\jungwoonlee\Downloads\postloan-two-case-demo-en.mp4`와 `postloan-two-case-demo-en.en.srt`를 이번 라이브 26주 재녹화 버전으로 갱신한다(기존 한국어 원본 `postloan-two-case-demo.mp4`는 그대로 보존).
- **타임랩스 배속 계수 (제안):** `W7~W25` 실측 길이에 맞춰 `3.5x~4.0x` 범위에서 약 13\~15초 분량이 되도록 조정해, 주차 숫자와 파란 진행 막대가 매 0.7초 안팎으로 또렷하게 올라가는 리듬을 유지한다.
- **문서·PR 반영 (제안):** 현재 열려 있는 PR #119(`jungwoonlee_MSDEMO/record-002-en-narration`)에 본 설계서·구현 계획서와 `docs/demo/postloan-video-spec.md`의 라이브 26주 타임랩스 녹화 절차를 함께 업데이트한다.

## 7. 실행 중 확정 결정 (2026-12-13)

- **Case 1 셀러 전환 (`seller-petcare-16` → `seller-campgear-23`, 사용자 안 2 선택):** 라이브 녹화 중 `seller-petcare-16`이 동일 시뮬레이션 납기일(`2027-01-06`) 기준 기존 Cosmos DB 누적 이력 탓에 공정추심 7일 7회 한도(`weekly_limit`, 7/7)에 도달해 5주차에서 일시 정지됨을 확인했다. 운영 Cosmos DB를 변경하지 않기 위해 Case 1을 `STABLE` 시나리오 셀러인 `Gapyeong Camp Gear`(`seller-campgear-23`, `app-20261213-51d819`)로 전환해 `0/26 → 26/26 Loan repaid` (`Repaid 6/6`, W5 1회차 자동 상환, W6\~W7 무중단 `Medium 1` 감사 경보, `W8~W25` `2.9x` 타임랩스 + W20 매출 회복) 전 구간을 라이브로 촬영하고, Case 2(`Seongsu Daily Look`, `app-20261213-f0e11a`, `13/26`, `Hardship signal`)의 라이브 심사역 승인(`Approved` + `Delivery result: Sent`)과 대비했다.
- **배지 화살표 렌더링:** `seguisb.ttf`의 `▶`(`U+25B6`) 미지원 박스(`□`)를 해소하기 위해 Pillow `ImageDraw.polygon` 벡터 삼각형으로 교체했다.

