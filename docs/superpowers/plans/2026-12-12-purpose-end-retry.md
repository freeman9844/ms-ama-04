# 동의 목적 종료 큐 전송 복구 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 신청 종료와 상환 완료 시 최초에 정한 30일 기한으로 동의 종료 명령의 큐 전송을 복구한다.

**Architecture:** 기존 동의 문서의 대기 항목을 ETag로 변경하고 기존 5분 주기 스캔에서 재전송한다. 상환 상태와 명령 발송은 독립적이며 기존 수신자의 이른 기한 우선 동작을 재사용한다.

**Tech Stack:** Python 3.12, Cosmos DB, Storage Queue, Durable Functions, pytest.

**Spec:** `docs\superpowers\specs\2026-12-12-purpose-end-retry-design.md`

## Global Constraints

- 신규 인프라, 배포, 과거 자료 소급 및 명령 형식 변경 없음.
- `loan_repaid`, `declined`, `closed_no_decision`, `failed`에 공통 적용한다. 최초 요청 기준 30일을 늦추지 않는다.

## Review Focus

- 최초 기록 실패 시 상환 완료 표시만 남지 않는다.
- 중복 시도와 동시 수정 시 새 대기 항목이나 이른 기한을 덮어쓰지 않는다.
- 중간 철회 시 재전송 없이 종료된 동의의 기존 삭제 복구를 계속한다.
- 일부 큐 전송 실패가 다른 동의의 처리를 막지 않는다.
- 타이머 재실행 시 성공한 명령을 새로 만들지 않는다.

---

### Task 1: 공통 발송과 타이머 복구

**Files:** `src\orchestrator\journey`의 `activities.py`, `monitoring.py`, `consent.py`, `adapters.py`; `tests\orchestrator`의 `test_journey_steps.py`, `test_monitoring_handlers.py`, `test_consent_lifecycle.py`, `test_cosmos_store.py`; `docs\limitations.md`.

**Interfaces:** 기존 `send_purpose_end(deps, consent_id, purpose, requested_by) -> str | None` 및 `sweep_raw_repairs(deps) -> None` 유지. `activities.py`의 `retry_purpose_end(deps: Deps, consent_id: str) -> str | None`은 이미 저장된 `purpose_end_pending`만 전송한다.

- [ ] `_Store`에 독립 복사와 조건부 교체를 지원하고 `test_purpose_end_retry_keeps_deadline`, `test_payoff_requires_pending_checkpoint`, `test_sweep_clears_revoked_pending` 및 복수 동의·동시 변경·기한 보존 사례를 추가한다.

```python
assert pending["delete_at"] == (NOW + timedelta(days=30)).isoformat()
assert retry_message["delete_at"] == pending["delete_at"]
assert not consent_after_retry.get("purpose_end_pending")
assert len(queue.sent) == 1  # 성공 뒤 추가 스캔
assert not loan_after_checkpoint_failure.get("repaid_at")
assert not revoked_queue.sent
```

- [ ] `.\.venv\Scripts\python -m pytest tests\orchestrator -k "purpose_end or payoff or pending or sweep" -q`에서 누락 사례 실패를 확인한다.
- [ ] `activities.py`에서 기존 `update_doc`과 검증된 명령으로 `purpose`, `requested_by`, `delete_at`을 기록한다. 저장 전 실패와 기록 후 전송 장애를 구분한다. 큐 호출은 ETag 반복문 밖에서 하고, 전송한 대기 내용과 같은 경우만 지운다.
- [ ] `monitoring.py`에서 여러 동의를 처리한 후 기록 자체에 실패했다면 예외로 재시도를 유도한다. 전송 실패만 있으면 상환 완료를 유지한다. 로그에는 원문을 남기지 않는다.
- [ ] `adapters.py`의 `pending_raw_repairs`에 대기 항목 조회를 추가한다. `consent.py`에서 활성 동의의 저장된 항목만 재전송한다. 이미 종료된 동의는 대기 해제와 기존 삭제 복구를 둘 다 수행한다. `docs\limitations.md`에 전송과 수신의 보장 범위를 반영한다.
- [ ] `.\.venv\Scripts\python -m pytest tests\orchestrator tests\docs -q`와 `.\.venv\Scripts\ruff check src tests` 통과를 확인한다.
- [ ] 대상 경로만 `git commit -m "fix: 동의 종료 명령을 최초 기한으로 재전송"`으로 기록한다.
