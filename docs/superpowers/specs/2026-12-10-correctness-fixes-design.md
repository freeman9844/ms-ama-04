# 코드 정확성 수정(묶음 A) 설계

2026-12-10. 전체 리포지토리 점검(코드·테스트 리뷰)에서 나온 정확성 결함을 고친다. 작은 변경이라 짧은 설계로 둔다.

## 의도

동의 삭제, 동의 발급 재시도, 예외 승인 금액, 재생 시작 쓰기를 데이터 보존 원칙과 정책 엔진 규칙에 맞춘다. 브리프의 핵심(동의 만료 시 삭제, 심사역 승인과 정책 한도)이 코드에서 새지 않게 하는 것이 목적이다.

## 목표

1. **동의 삭제 재시도 빈틈 메우기.** 원천 쓰기(`raw_write_count > 0`)가 있던 동의는 sweep이 이미 다시 지운다(`adapters.py:154-155`). 원천 쓰기 없이 끝난 동의가 registry 철회나 Foundry 대화 삭제에 실패하면(`deletion_complete = false`, `deletion_request` 없음) 운영자 명령 말고는 재시도 경로가 없다. sweep 쿼리와 처리기가 이 동의도 잡는다. 같은 동의를 sweep이 무한히 돌지 않게 증명의 `attempts`가 상한(20)에 닿으면 건너뛰고 경고 로그(`deletion_retry_exhausted`)를 남긴다. 운영자 명령(`handle_consent_command`의 `retried`)은 그대로 쓸 수 있다.
2. **`request_consent` 실패 정리.** 제공기관 동의를 만든 뒤 어떤 실패든(상품 불일치, 원천 컨테이너 열기·저장 실패, 큐 전송 실패) 동의를 `void`로 두고 `_discard_unscheduled`로 제공기관 동의와 빈 컨테이너를 거둔다(이미 거둔 경우 다시 하지 않는다). `consent.granted` 이벤트는 수명주기 예약이 성공한 뒤에만 발행한다. 그래서 활동 재시도가 고아 동의나 중복 granted 이벤트를 남기지 않는다.
3. **예외 승인 금액을 신청 금액 이하로.** 정상 정책 경로는 이미 `min(requested, …)`로 한도를 잡는다(`src/policy/engine.py:131`). 예외 승인(정책 없음·ineligible) 경로만 상품 최대 금액까지 허용했다. `validate_officer_decision`이 신청 금액을 받아, 예외 승인 금액이 신청 금액을 넘으면 `amount_exceeds_request`로 거절한다. 콘솔(`src/console/app.py:792`)과 오케스트레이터(`orchestration.py:347`) 두 호출 지점이 모두 신청 금액을 넘긴다.
4. **`start_replay` 선점 뒤 쓰기를 etag 기반으로.** 선점(`replace`) 뒤 성공·동의 종료·실패 경로가 모두 `upsert`로 문서 전체를 덮어써, 그 사이 들어온 다른 필드 변경을 지울 수 있다(`auto_adjust`만 `_keep_stored_auto_adjust`로 보호). 세 경로를 `update_doc`로 바꾸고, 저장된 문서의 `monitoring.replay_id`가 이 재생과 같을 때만 `monitoring`·`repayment`·`updated_at`을 쓴다. `_keep_stored_auto_adjust`는 재생 시작 경로에서 더 필요 없다(주차 처리 쪽 사용은 그대로).

## 비목표

- `underwrite` 활동 재시도 비용(리뷰 항목). `_semantic`은 자기 예외를 삼켜 재시도는 원천 읽기·계산 실패에서만 일어나고, 재시도당 LLM 비용은 약 $0.0002다. 결과를 캐시하려면 원천 쓰기가 늘어 삭제 추적이 복잡해진다. **제외(설계 승인 뒤 코드 확인에서 내린 판단).**
- 평가 환경과 운영의 재시도 정책 통일, 타이밍 의존 테스트 정리 → 묶음 C.
- 데모·영상·장표.

## 반목표

- 삭제 증명(`consent_deletions`) 형식이나 기존 sweep 분기의 동작이 바뀌면 실패다. 기존 테스트가 그대로 통과해야 한다.
- 예외 승인을 막는 변경이 정상 정책 경로(eligible·refer)의 판정을 바꾸면 실패다.

## 접근

항목별로 고른 방식과 버린 대안:

| 항목 | 고른 방식 | 버린 대안 |
|---|---|---|
| 1 | sweep 조건 확장 + 시도 상한 | 수명주기 오케스트레이터에서 무한 재시도(오케스트레이션 기록이 길어지고 이미 끝난 인스턴스는 못 잡음) |
| 2 | `request_consent`에서 생성 뒤 전 구간을 정리로 감쌈, 이벤트는 예약 뒤 | 활동 재시도를 끔(일시 오류에도 신청 전체가 실패) |
| 3 | 신청 금액 상한(정책 엔진과 일치) | 상품 범위 유지 + 한계 문서화(정책 엔진과 규칙이 갈림) |
| 4 | `update_doc` + `replay_id` 확인 | 필드별 `_keep_stored_*` 보호 추가(빠진 필드가 계속 생김) |

## 결정된 것

- 시도 상한은 20(sweep 주기 기준 수 시간), 상한 도달 시 경고 로그만 남기고 사람 명령으로 넘긴다.
- 새 오류 코드는 `amount_exceeds_request`, 콘솔 문구는 "The approved amount exceeds the requested amount."(콘솔 오류 문구는 영문 원문 + i18n 사전 규칙을 따른다).
- 항목마다 수정 전 실패하는 테스트를 먼저 쓴다(TDD).
- 머지 전에 사용자에게 묻는다. 머지 뒤 오케스트레이터와 콘솔을 다시 배포하고 smoke로 확인한다.
- `docs/limitations.md`·`docs/security/threat-model.md`에 해당 서술이 있으면 함께 고친다.

## 빌더에게 남긴 것

- sweep 처리기에서 삭제 요청 재구성은 `repair_foundry`의 방식(동의 상태·증명의 trigger·requested_by)을 따른다.
- `update_doc` 충돌(`Conflict`)은 기존 예외 경로(실패 기록 뒤 재던짐)에 맡긴다.
