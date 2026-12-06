# Clip 03 · 사후 감시(26주 재생)와 추심 승인

공통 환경 점검·로그인·브라우저 설정은 [공통 사전 준비](README.md#공통-사전-준비)를 먼저 마칩니다.

## 1. 클립 개요

| 항목 | 내용 |
|---|---|
| 클립 ID | `clip-03` (메인 3) |
| 대상 셀러 | `seller-dailylook-01` (Seongsu Daily Look, `L1` 새로 생성) |
| 정책·시나리오 근거 | `usd-v2` (`src/policy/rulesets/usd-v2.yaml`), `tests/mockapis/test_usd_scenes.py`, `src/mockapis/postloan.py` |
| 핵심 흐름 | `/loans/<새 ID>` 26주 재생 → 경보 상승(4주차 `Watch` → 5주차 `Medium` → 7주차(실행일에 따라 8주차) `High`) → 8\~9주차 고객 응답 멈춤·`Keep current schedule` 선택 → `Continue replay` → 3회차 미납 → `Collections proposal` (`Awaiting officer approval`, 상환 곤란 신호) 승인 |
| 실행 방식 | 신청·승인은 녹화 전 사전 준비로 완료하고, `/loans/<새 ID>` 26주 재생부터 추심 승인까지 촬영 |
| 상태 소모 여부 | **결정 1회 소모** (추심 제안 승인 완료 후 같은 건 재승인 불가) |

## 2. 사전 조건 체크리스트

아래 준비를 **카메라를 켜기 전에** 모두 완료합니다.

- [ ] `agw-amalend`가 `Running`이고 `USD_ORIGINATION_ENABLED=true`, `python -m ops fault status`가 `source: off`, `policy: off`임.
- [ ] `ops eval`, `ops gateway probe` 등 같은 APIM 분당 토큰 한도를 쓰는 작업을 실행하지 않고 있음.
- [ ] 가급적 공정 추심 연락 가능 시각(`08:00\~21:00 KST`) 내에 촬영을 준비함.
- [ ] `/apply?applicant_id=seller-dailylook-01`에서 **필수 체크박스 3개(`input.consent`)만 켜고**, 선택 체크박스 **`#auto-adjust-consent input[name="auto_adjust"]`는 반드시 꺼 둔 채** `5000`·`6`으로 `Apply`함(`auto_adjust`를 켜면 9주차 고객 응답 멈춤 대신 자동 조정이 발동해 시나리오가 달라짐).
- [ ] 심사가 `Awaiting officer`에 도달하면 `/applications/<새 ID>`의 `Officer decision` 탭에서 `Approve` (`5000`, `Refer to officer`이면 `Reason` 입력) → 상태가 `Approved`로 바뀌고 `Post-loan monitoring` 버튼이 생긴 것을 확인함.
- [ ] `/loans/<새 ID>`를 열어 `Automatic schedule adjustment`가 `Not consented`이고 `Replay 26 post-loan weeks` 버튼이 활성 상태인지 확인함.
- [ ] **안전 확인:** 이 대출(`L1`)에서는 어떤 시점에도 `Expire now (demo)`를 실행하지 않으며, 고객 콘솔 `Consent management`의 동의 철회도 사용하지 않음.

## 3. 녹화 시작 상태

- **시작 URL:** `/loans/<새 ID>` (26주 사후 재생 시작 직전 상태)
- **초기 화면:** 상단 제목 `<새 ID>`와 `Post-loan monitoring`, KPI 4개(`Replay progress` `0/26 weeks`, `Alerts` `0`), 요약 정보의 `Automatic schedule adjustment: Not consented`, 우측 상단 `Replay 26 post-loan weeks` 버튼이 활성으로 보이는 상태.

## 4. 단계별 녹화 절차

| 단계 | 동작 및 대상 UI (영어 원문 · 셀렉터) | 화면 포커스 (카메라에 잡을 내용) | 정지 / 컷 |
|---|---|---|---|
| 1 | `/loans/<새 ID>` 최상단 유지 | `seller-dailylook-01` (Seongsu Daily Look) 대출 정보, `Replay progress` `0/26 weeks`, `Replay 26 post-loan weeks` 버튼 | 2\~3초 정지 |
| 2 | `form[action$="/replay"] button[type="submit"]` (`Replay 26 post-loan weeks`) 클릭 | 재생 시작 배너(`Replay in progress`) 표시 확인 | 2초 정지 |
| 3 | 주간 재생이 8\~9주차 멈춤까지 진행되는 동안 대기 (자동 새로고침) | 경보 사다리 상승 포착: `#watch-journal` (`Agent watch journal`)과 주간 차트에서 **4주차 `Watch`**, **5주차 `Medium`**, **7주차(실행일에 따라 8주차) `High`** 단계가 보이는 프레임 확보 | **`[편집 컷/배속 구간]`** (대기 중 불필요한 반복 새로고침은 컷, 4·5·7(또는 8)주차 경보 프레임은 각 2\~3초 유지) |
| 4 | 8\~9주차 무렵 재생 일시 정지 확인 (`section.resume-card`) | `Awaiting customer response` 배지와 `Replay paused after processing week N. Pending items:` 안내 카드(최종 영상에 유지) | 2\~3초 정지 |
| 5 | 고객 콘솔 `/borrower/seller-dailylook-01/plans`로 이동 (최종 영상에 유지) | `Repayment plan offer` (`#self-plan`) 섹션의 제안 표와 선택 옵션 전체 | 2\~3초 정지 |
| 6 | `form[action$="/plan"] button[name="option"][value="keep"]` (`Choose: Keep current schedule`) 클릭 → 접수 화면에서 `Back to repayment plan` 클릭 | 접수 확인("Plan (Keep current schedule) selected...") 후 `/borrower/seller-dailylook-01/plans`로 돌아와(반영 대기 1\~2초, 필요 시 새로고침) 안내 문구 `Your current schedule stays in place.` 확인 | 2초 정지 |
| 7 | `/loans/<새 ID>`로 복귀해 `section.resume-card` 확인 후 `form[action$="/replay/resume"] button[type="submit"]` (`Continue replay`) 클릭 | `Continue the replay?` · `All pending decisions are done.` 카드에서 `Continue replay` 클릭 | 2초 정지 |
| 8 | 재생 재개 후 3회차 미납 발생·일시 정지(약 13주차)까지 대기 | `Replay in progress` 진행 구간 대기 | **`[편집 컷]`** (대기 구간 삭제, 전후 1\~2초 여유) |
| 9 | 3회차 미납 케이스의 `Collections proposal` 카드로 스크롤 | `Collections proposal` 옆 **`Awaiting officer approval`** 상태, `Why officer approval: Hardship signal: …`, `Basis`, `Policy check results`, `Message to send to the customer` 블록을 차례로 비춤 | 각 항목 3초 정지 |
| 10 | `Collections proposal decision` 폼에서 `Approve (send the proposed message as is)` 선택 확인 | **`input[name="include_hardship"]` 체크박스는 체크하지 않은 상태** 유지, `Send decision` (`form[action$="/proposal"] button[type="submit"]`) 클릭 | 2초 정지 |
| 11 | 결정 반영 후 `Collections proposal` 카드 재확인 | 승인 결과와 `Delivery result` 확인 (`08:00\~21:00 KST` 밖이면 `Deferred (Outside contact hours)`가 정상 기록됨) | 3초 정지 후 녹화 종료 |

## 5. 화면 검증 체크포인트

녹화 직후 영상을 재생해 아래 항목이 또렷하게 잡혔는지 확인합니다.

- [ ] `/loans/<새 ID>`에서 `Replay 26 post-loan weeks` 클릭부터 재생이 시작되는 장면이 보임.
- [ ] 경보 상승 사다리(**4주차 `Watch` → 5주차 `Medium` → 7주차(실행일에 따라 8주차) `High`**)가 `Agent watch journal` 또는 경보 카드에 또렷함.
- [ ] 8\~9주차 고객 안내 멈춤(`section.resume-card`) → `/borrower/seller-dailylook-01/plans`에서 `Choose: Keep current schedule` 선택(`Your current schedule stays in place.`) → `Continue replay` 흐름이 끊김 없이 최종 영상에 포함됨.
- [ ] 3회차 미납 후 `Collections proposal` 카드에 `Awaiting officer approval`과 `Why officer approval: Hardship signal: …`, `Basis`, `Policy check results`, `Message to send to the customer`가 선명함.
- [ ] `Approve (send the proposed message as is)` 선택(`include_hardship` 미체크) 및 `Send decision` 제출 후 결정·`Delivery result` 반영이 보임.

## 6. 녹화 후 정리 및 주의사항

- 이 대출 건은 추심 제안을 승인했으므로 같은 건에서 추심 결정을 다시 시연할 수 없습니다. 재촬영이 필요하면 `seller-dailylook-01`로 `L1`을 새로 신청·승인해 만듭니다([fallback 새로 만드는 방법](../fallback.md#새로-만드는-방법)).
- **절대 금지:** 이 대출(`L1`)과 `A1`에서는 `Expire now (demo)`를 실행하지 않습니다(원천 데이터 삭제로 사후 재생 불가). 고객 콘솔 `Consent management`의 동의 철회도 사용하지 않습니다.
- `08:00\~21:00 KST` 밖에서 승인해 `Delivery result`가 `Deferred (Outside contact hours)`로 남아도 공정 추심 시간 제한이 정상 작동한 결과입니다.

## 7. 막힐 때 대체 경로

- **`Why officer approval`에 `Fallback draft (agent unavailable)`가 뜰 때:** APIM 토큰 한도 경합이나 모델 지연으로 기본 규칙 초안이 올라온 상태입니다. 결정하지 말고 `ops eval`·`ops gateway probe`가 멈춰 있는지 확인한 뒤 `seller-dailylook-01`로 `L1`을 새로 생성합니다.
- **26주 재생 중 `Replay in progress`에서 멈추거나 9주차 멈춤이 뜨지 않을 때:** `Automatic schedule adjustment`가 `Turned on`으로 잘못 신청됐는지 확인합니다(`auto_adjust` 미체크로 재신청). 서비스 장애가 의심되면 `python -m ops smoke`와 `python -m ops fault status`를 점검합니다.
- **라이브 재생 시간이 부족하거나 장애로 당장 촬영이 어려울 때:** 이미 3회차 미납 `Awaiting officer approval` 상태까지 준비된 사전 건 **L1** (`/loans/app-20261203-6f5566`, 결정 1회 소모) 또는 조회 전용 참고 대출 `app-20261124-803ef5`(승인 완료) · `app-20261126-373b6b`를 활용합니다([fallback 사전 준비 건](../fallback.md#사전-준비-건-usd)).
