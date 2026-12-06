# 사후 26주 대출 모니터링 데모 영상 녹화 명세(`.md`) 설계

- 작성일: 2026-12-06
- 대상 산출물(제안): `docs/demo/postloan-video-spec.md`
- 참고 자료: `C:\Users\jungwoonlee\Downloads\비디오 프로젝트.mp4` (4분 22초, 1920×1080, `/loans` 진입 → 26주 실시간 재생 화면 녹화)
- 작업 규모: **소규모 작업** (단일 실행형 `.md` 문서 작성, 프로덕션 코드 변경 없음)

## 1. 의도와 배경

심사관에게 AMA Lending의 사후 26주 대출 시뮬레이션을 통해 **에이전트가 위험을 어떻게 감지하고 자율·승인 조치로 이어 가는지** 보여 주는 데모 영상이 필요하다. 참고 영상은 사람이 Clipchamp로 `Mapo Snack Box`(`Medium` 경보 1건)의 26주 재생을 녹화한 형태였으나, 이번 문서는 **AI 에이전트(Playwright + `ffmpeg`)가 직접 녹화·편집을 수행할 때 입력으로 사용하는 실행형 `.md` 플레이북**으로 만든다.

## 2. 목표 · 비목표 · 안티목표

- **목표**
  - 첫 화면 `https://amalend-gaz7yh2zic7zc.koreacentral.cloudapp.azure.com/loans`에서 시작해 `Seongsu Daily Look (seller-dailylook-01)`의 **사전 동의(`Automatic schedule adjustment: Turned on`)** 대출 1건을 26주 재생한다.
  - 위험 감지와 조치의 단계적 흐름을 영상에 모두 담는다: 정상(W1\~3) → 매출 하락 감지(`Watch`, W4) → `Medium` 경보(`Primary cause: Sales slump`, W5) → 첫 `High` 경보·1단계 잔고 부족 자동 알림(L4, W8) → 연속 `High` 경보·2단계 **사전 동의 자동 상환일 이동**(L4, `Applied automatically (pre-consented, aa-v1)`, W9) → 3회차 미납 발생·추심 에이전트 제안·`Why officer approval: Hardship signal: sales_slump`로 재생 정지(L3, W13 전후) → 심사역 `Approve` 결정 및 `Continue replay`.
  - 1920×1080 해상도, 2\~3분 분량(대기·무변화 구간 컷/배속), **콘솔 UI 영어 원문 유지 + 핵심 전환 구간 한국어 자막/배너 오버레이**(제안)를 갖춘 단독 시청 가능 MP4를 생성할 수 있게 명세한다.
- **비목표**
  - 실제 Playwright/`ffmpeg` 실행 코드 작성 및 영상 생성 실행(이번 요청 범위는 `.md` 작성까지).
  - TTS 음성 내레이션 합성.
  - 미동의(`Not consented`) 대출의 고객 콘솔(`/borrower/.../plans`) 전환 흐름.
  - 타 셀러 시나리오(`seller-snackbox-22`, `seller-petcare-16` 등)별 개별 스토리보드 작성.
- **안티목표 (기술적으로 동작해도 실패로 보는 것)**
  - 녹화 화면에 `/login` 화면, 비밀번호, 브라우저 주소창·탭바·북마크바가 노출되는 것.
  - `Not consented`인 `smoke-*` 대출이나 이미 `Loan repaid`(재재생 불가 409)인 대출을 잘못 선택해 2단계 자동 이동이 나오지 않거나 실패하는 것.
  - `/loans/{id}`의 3초 `<meta http-equiv="refresh">` 때마다 스크롤이 맨 위로 튀거나 빈 대기 화면이 수십 초 이어지는 것.
  - 소리 없이 영상을 볼 때 에이전트의 자율 조치(L4)와 사람 승인(L3)의 구분이 한눈에 안 들어오는 것.

## 3. 제약 사항 (코드베이스 확인 결과)

- **인증 및 보안**: `/loans`는 비인증 시 `/login`으로 리다이렉트된다. 비밀번호(`CONSOLE_DEMO_PASSWORD`)는 문서·로그·화면에 평문으로 남기지 않고, 녹화 시작 전 별도 컨텍스트로 로그인해 `storageState`를 저장한 뒤 `/loans`부터 녹화를 시작해야 한다.
- **대상 대출 조건**: `smoke-*` 등 콘솔 밖 경로로 만든 `seller-dailylook-01` 대출은 `Automatic schedule adjustment`가 `Not consented`다. 반드시 고객 콘솔(`/apply?applicant_id=seller-dailylook-01`)에서 자동 조정 체크박스를 켜고 승인한 `Not started` 상태의 대출을 선택(또는 사전 준비 가드로 생성)해야 한다.
- **자동 새로고침**: `src/console/templates/loan.html`은 요청 반영 대기 중 7초(`MONITORING_REFRESH_SECONDS=7`), 재생 진행 중 3초(`REPLAY_REFRESH_SECONDS=3`)마다 `<meta http-equiv="refresh">`로 페이지 전체를 다시 불러온다. Playwright 녹화 루프는 리로드 후 목표 섹션으로 스크롤을 재정렬하고, 리로드 순간의 깜빡임을 후처리에서 다듬거나 최소화해야 한다.
- **WAF 및 연락 시간**: 운영자 IP가 WAF 허용 목록 밖이면 403이 발생하므로 사전 확인이 필요하다. 또한 추심 승인 발송 시점이 08:00\~21:00 KST 밖이면 `Deferred (Outside contact hours)`로 기록되며 이는 정상 가드레일 동작이다.

## 4. 접근법 비교

| 접근법 | 설명 | 트레이드오프 |
|---|---|---|
| **A. 상태 머신 + 씬별 카메라·편집 완결 단일 플레이북 (선택)** | 단일 `.md` 파일에 사전 조건·인증 분리, 3초 리로드·`paused` 상태 머신, 실제 `loan.html` 섹션 기준 씬별 카메라·체류·한국어 자막, `ffmpeg` 후처리·검수 체크리스트를 모두 담는다. | 에이전트에게 파일 1개만 넘겨 재현성 높게 끝낼 수 있다. 문서 밀도가 높고 콘솔 DOM 변경 시 셀렉터 표 갱신이 필요하다. |
| **B. 자연어 스토리보드 중심 경량 가이드** | 장면 흐름, 강조 포인트, 자막 문구만 자연어로 적고 기술 구현은 녹화 에이전트 재량에 맡긴다. | 짧고 관리가 쉽지만 3초 리로드 스크롤 튐, `smoke-*` 오선택, 로그인 노출 등 실행 실패 위험이 크다. |
| **C. 스토리보드 + 기술 실행 가이드 2파일 분리형** | 시나리오·자막 문서와 Playwright/`ffmpeg` 실행 규칙 문서를 분리한다. | 다수 시나리오 확장 시 재사용성은 높으나, 단일 도구로 에이전트에 넘기기 번거롭다. |

**선택**: **접근법 A** — 에이전트 실행 도구로서의 재현성과 단일 파일 완결성이 최우선이다.

## 5. 확정된 문서 구조 (`docs/demo/postloan-video-spec.md`)

1. **개요 및 최종 영상 규격**: 목적, 심사관 핵심 메시지(감지 → L4 자율 조치 → L3 사람 승인), 1920×1080, 2\~3분, 영어 UI + 한국어 자막 오버레이, 브라우저 크롬 없는 깨끗한 뷰포트.
2. **사전 조건·인증·대상 대출 가드**: WAF/App Gateway 확인, 녹화 전 비녹화 컨텍스트 `/login` → `storageState` 저장, `/loans`에서 `seller-dailylook-01` + `Not started` + 상세 화면 `Automatic schedule adjustment: Turned on` 검증(미충족 시 고객 콘솔 신청·승인 사전 절차 안내).
3. **녹화 엔진 및 3초 리로드 대응 규칙**: Playwright 뷰포트(1920×1080), `ignoreHTTPSErrors`, 부드러운 커서/스크롤 이동, `<meta http-equiv="refresh">` 리로드 감지 및 앵커(`#watch-journal`, `#<alert_id>`, `#<case_id>`, 상환 일정 변경 이력 섹션) 재정렬 규칙.
4. **실시간 상태 머신**:
   - `LIST` (`/loans`) → `DETAIL_READY` (`Not started`, `Turned on` 확인) → `QUEUED` (`loan_sent.html` / `Waiting for the request to apply`) → `REPLAYING` (`Replay in progress`, 주차 진행 추적) → `PAUSED_COLLECTIONS` (13주차 전후 `Collections proposal` `Awaiting officer approval`) → `RESUMED_AND_END` (`Approve` → `Send decision` → `Continue replay` 후 후속 1\~2주 진행 확인; 이후 4회차 미납 등으로 다시 `paused`되면 `Stop here`로 깔끔히 종료 — *제안*).
5. **씬별 카메라·체류·한국어 자막 표 (S0\~S7)**:
   - S0: `/loans` 목록 진입 및 `Seongsu Daily Look` 선택
   - S1: 대출 상세 확인(`Automatic schedule adjustment: Turned on`) 및 `Replay 26 post-loan weeks` 클릭
   - S2: 재생 시작 및 정상 구간(W1\~3) → W4 매출 하락(`Watch`) 감지
   - S3: W5 `Medium` 경보(`Primary cause: Sales slump`) 및 `Agent watch journal` 근거 확인
   - S4: W8 첫 `High` 경보 → 1단계 잔고 부족 자동 알림(L4) 확인 (`Notices sent automatically for this alert`)
   - S5: W9 연속 `High` 경보 → 2단계 사전 동의 자동 상환일 이동(L4, `Applied automatically (pre-consented, aa-v1)`) 및 `Repayment schedule change history`·`Repayment ledger` 확인
   - S6: W13 전후 3회차 미납 발생 → 재생 자동 정지(`paused`) → `Collections proposal` 카드(`Why officer approval: Hardship signal: sales_slump`, `Policy check results`, 발송 예정 문구) 확인 후 심사역 `Approve` → `Send decision`
   - S7: `Continue replay` 실행 후 진행 재개(및 `Stop here` 또는 완료 화면) 확인하며 마무리 배너로 종료
6. **`ffmpeg` 후처리 편집 규칙**: `0/26` 대기·무변화 구간 컷/배속(2\~4x)으로 목표 길이 2\~3분 맞춤, 씬 타임스탬프 기반 한국어 하단 자막/상단 단계 배지 번인, H.264/MP4(`yuv420p`) 인코딩.
7. **완료 검증 체크리스트**: 주요 씬(S0\~S7) 키프레임 추출 시각 검수, 비밀번호/로그인 화면 미노출 확인, 자막 잘림·겹침 없음 확인, 총 길이 2\~3분 범위 확인.

## 6. 작성 단계(빌더)에 맡길 세부 사항

- `src/console/templates/loans.html`, `loan.html`, `loan_sent.html`, `login.html`을 직접 대조해 확정할 구체적 CSS/텍스트 셀렉터와 폴백 조건.
- 씬별 권장 체류 시간(초)과 `ffmpeg` 자막 스타일(한글 폰트 경로, 박스 배경 투명도, 여백).
- 13주차 추심 승인 시 연락 시간(08\~21시 KST) 외 `Deferred`가 나올 경우의 자막 대체 문구.
