# 코드 정확성 수정(묶음 A) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 예외 승인 상한, 동의 발급 실패 정리, 동의 삭제 sweep 빈틈, 재생 시작 쓰기 경합을 고친다.

**Architecture:** 각 항목은 오케스트레이터 `src/orchestrator/journey/`의 한 함수(와 그 호출 지점)에 국한된다. 기존 패턴(`update_doc` 읽기-수정-조건부 교체, `_discard_unscheduled` 정리, sweep 분기)을 재사용하고 새 모듈은 만들지 않는다.

**Tech Stack:** Python 3.12, pytest, Azure Durable Functions(오케스트레이터), FastAPI(콘솔), Cosmos SQL 쿼리.

**Spec:** `docs/superpowers/specs/2026-12-10-correctness-fixes-design.md`

## Global Constraints

- 테스트 실행: `$env:PYTHONPATH="<worktree>\src"; $env:PYTHONIOENCODING='utf-8'; & C:\Users\jungwoonlee\orca\projects\ama-agent-04\.venv\Scripts\python.exe -m pytest <대상> -q`
- 린트: `ruff`가 venv에 없다. CI(F·E9)가 잡으므로 로컬은 `python -m pyflakes`가 없으면 생략하고 전체 테스트로 대신한다.
- 새 오류 코드 `amount_exceeds_request`, 콘솔 문구 원문 `"The approved amount exceeds the requested amount."`, 한국어 `"승인 금액이 신청 금액을 넘습니다."`.
- sweep 삭제 재시도 상한 `MAX_SWEEP_DELETION_ATTEMPTS = 20`(증명 `attempts` 기준), 상한 도달 로그 키 `deletion_retry_exhausted`.
- 기존 테스트는 바꾸지 않고 통과해야 한다(헬퍼 `repair_scan`의 열 추가만 예외).
- 커밋 메시지는 한국어, 트레일러 `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`와 `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`.
- 문서에 범위 `~`는 `\~`, 표 칸 안 `|`는 `\|`로 쓴다.

## Review Focus

1. 신청 금액이 없는 과거 신청 문서(`requested_amount_cents` 없음)에 예외 승인 → 상한 검사를 건너뛰고 기존처럼 처리(크래시 없음). Task 1 테스트로 고정.
2. 큐 전송 실패로 `schedule_lifecycle`이 이미 정리한 동의 → 제공기관 철회를 두 번 하지 않고 `void_cleanup`을 덮어쓰지 않는다. Task 2 테스트로 고정.
3. 수명주기 예약 성공 뒤 이벤트 발행 실패 → 동의는 유효하고 `event_error`만 남는다(기존 `test_consent_event_failure_is_recorded_not_fatal`). Task 2에서 그대로 통과 확인.
4. `deletion_complete = false`이면서 `raw_repair_pending`인 동의 → 기존 원천 복구 분기가 먼저 처리(새 분기가 가로채지 않음). Task 3 테스트로 고정.
5. 재생 도중 다른 재생이 문서를 다시 선점(`monitoring.replay_id` 변경) → 이 재생은 문서를 쓰지 않는다. Task 4 테스트로 고정.

---

### Task 1: 예외 승인 금액을 신청 금액 이하로

**Files:**
- Modify: `src/orchestrator/journey/validation.py` (모듈 docstring, `validate_officer_decision`)
- Modify: `src/orchestrator/journey/orchestration.py:347` (호출에 신청 금액 전달)
- Modify: `src/console/app.py:205` (`DECISION_ERRORS`에 문구 추가), `src/console/app.py:792` (호출에 신청 금액 전달)
- Modify: `src/console/locales/ko/home.json` (`amount_exceeds_policy` 문구 옆에 번역 추가)
- Modify: `docs/security/threat-model.md:74` (T2: 예외 승인 금액은 상품 범위 안이면서 신청 금액 이하, `amount_exceeds_request`)
- Test: `tests/orchestrator/test_validation.py`

**Interfaces:**
- Produces: `validate_officer_decision(raw: Any, policy: dict[str, Any] | None, requested_amount_cents: int | None = None) -> tuple[UsdOfficerDecision | None, str | None]`. `requested_amount_cents`가 `None`이면 상한 검사를 하지 않는다. 상한은 예외 승인 경로(정책 없음·ineligible)에만 적용한다.

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/orchestrator/test_validation.py`)

```python
def test_override_amount_cannot_exceed_requested_amount():
    raw = d(decision="approve", amount_cents=500_001, policy_override=True, reason="소명")
    assert validate_officer_decision(raw, INELIGIBLE, requested_amount_cents=500_000) == (None, "amount_exceeds_request")
    assert validate_officer_decision(raw, None, requested_amount_cents=500_000) == (None, "amount_exceeds_request")
    ok = d(decision="approve", amount_cents=500_000, policy_override=True, reason="소명")
    decision, error = validate_officer_decision(ok, INELIGIBLE, requested_amount_cents=500_000)
    assert error is None and decision.amount_cents == 500_000


def test_override_without_requested_amount_keeps_product_range_only():
    raw = d(decision="approve", amount_cents=900_000, policy_override=True, reason="소명")
    decision, error = validate_officer_decision(raw, INELIGIBLE)
    assert error is None and decision.amount_cents == 900_000


def test_requested_amount_does_not_change_policy_path():
    raw = d(decision="approve", amount_cents=800_001)
    assert validate_officer_decision(raw, ELIGIBLE, requested_amount_cents=900_000) == (None, "amount_exceeds_policy")
```

- [ ] **Step 2: 실패 확인** — `pytest tests/orchestrator/test_validation.py -q` → 첫 테스트가 `TypeError`(unexpected keyword) 또는 단언 실패.

- [ ] **Step 3: 구현** — 예외 승인 분기에서 사유·금액 검사 뒤 `requested_amount_cents is not None and d.amount_cents > requested_amount_cents`이면 `(None, "amount_exceeds_request")`. 오케스트레이터는 `doc.get("requested_amount_cents")`, 콘솔은 `doc.get("requested_amount_cents")`를 넘긴다. 콘솔 `DECISION_ERRORS`와 `ko/home.json`에 Global Constraints의 문구를 넣는다. 모듈 docstring 첫 항목에 "신청 금액 이하" 추가, T2 행 갱신.

- [ ] **Step 4: 통과 확인** — `pytest tests/orchestrator/test_validation.py tests/console -q` → 모두 PASS(콘솔 i18n 사전 검사 포함).

- [ ] **Step 5: 커밋** — `fix(decision): 예외 승인 금액을 신청 금액 이하로 제한`

---

### Task 2: `request_consent` 실패 정리와 이벤트 순서

**Files:**
- Modify: `src/orchestrator/journey/activities.py:244-286` (`request_consent`), 필요하면 `:218-236` (`_discard_unscheduled`)
- Test: `tests/orchestrator/test_activities.py` (기존 `test_request_consent_*` 옆)

**Interfaces:**
- Consumes: 기존 `schedule_lifecycle(deps, doc) -> None`, `_discard_unscheduled(deps, doc) -> None`.
- Produces: `request_consent` 계약 불변(반환 dict 형태 그대로). 새 동작: 제공기관 동의 생성 뒤 예외가 나면 (a) 상품 불일치는 문서를 만들지 않고 `deps.mock.revoke(grant["consent_id"])`만 시도(실패는 삼킴)한 뒤 원래 예외, (b) 문서 dict 구성 뒤의 실패(`schedule_lifecycle` 안의 `open_container`·`upsert`·`send` 포함)는 `void_cleanup`이 이미 있으면 그대로 다시 던지고, 없으면 `status="void"`·`lifecycle_error` 설정 뒤 `_discard_unscheduled(deps, doc)`(이 함수가 문서를 저장한다)를 부르고 원래 예외. `consent.granted` 발행은 `schedule_lifecycle` 성공 뒤로 옮기고, 발행 결과(`event_published`/`event_error`)는 `deps.store.upsert("consents", doc)`로 다시 저장한다. `servicebus_disabled` 기록은 그대로.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_request_consent_does_not_publish_when_lifecycle_fails(deps):
    d = with_deps(deps, queue=MemoryQueue(fail=True))
    with pytest.raises(RuntimeError, match="queue down"):
        consent_for(d)
    assert not d.events.sent


def test_request_consent_cleans_up_when_raw_container_fails(deps, monkeypatch):
    def broken(container):
        raise RuntimeError("blob down")
    monkeypatch.setattr(deps.raw, "open_container", broken)
    with pytest.raises(RuntimeError, match="blob down"):
        consent_for(deps)
    ((_, doc),) = [(k, v) for k, v in deps.store.docs.items() if k[0] == "consents"]
    assert doc["status"] == "void" and "blob down" in doc["lifecycle_error"]
    assert doc["void_cleanup"]["provider"] == "revoked"
    assert not deps.events.sent


def test_request_consent_revokes_once_when_queue_fails(deps, monkeypatch):
    d = with_deps(deps, queue=MemoryQueue(fail=True))
    calls = []
    revoke = d.mock.revoke
    monkeypatch.setattr(d.mock, "revoke", lambda cid: calls.append(cid) or revoke(cid))
    with pytest.raises(RuntimeError):
        consent_for(d)
    assert len(calls) == 1
```

그리고 `tests/orchestrator/test_consent_lifecycle.py`의 `test_origination_does_not_use_wrong_product_grant`와 같은 설정으로 새 테스트 `test_wrong_product_grant_is_revoked_at_provider`: `deps.mock.revoke`를 감싸 호출된 `consent_id`를 기록하고, `ValueError("product mismatch")` 뒤 호출이 1회이며 `deps.store.docs`가 비어 있음을 단언한다.

(`with_deps`·`consent_for`·`MemoryQueue`·`MemoryRaw`는 `test_activities.py`의 기존 헬퍼다. `deps.mock`은 `HttpMockApi`라 `monkeypatch.setattr`로 인스턴스 메서드를 바꿀 수 있다.)

- [ ] **Step 2: 실패 확인** — `pytest tests/orchestrator/test_activities.py tests/orchestrator/test_consent_lifecycle.py -q -k "request_consent or wrong_product"` → 새 테스트 4개 FAIL.

- [ ] **Step 3: 구현** — Interfaces의 동작대로 `request_consent`를 고친다. 정리 실패가 원래 예외를 가리지 않게 기존 `_discard_unscheduled`의 방식(정리 예외는 기록만)을 따른다.

- [ ] **Step 4: 통과 확인** — 같은 명령 → 전부 PASS, 기존 `test_consent_event_failure_is_recorded_not_fatal`, `test_request_consent_stores_doc_without_token_and_publishes`, `test_request_consent_fails_closed_when_lifecycle_cannot_be_scheduled` 포함.

- [ ] **Step 5: 커밋** — `fix(consent): 동의 발급 실패 시 항상 정리하고 granted 이벤트는 수명주기 예약 뒤 발행`

---

### Task 3: 원천 쓰기 없이 끝난 동의의 삭제 재시도

**Files:**
- Modify: `src/orchestrator/journey/adapters.py:152-156` (`CosmosStore.pending_raw_repairs` 쿼리)
- Modify: `src/orchestrator/journey/consent.py:166-184` (`sweep_raw_repairs` 분기 추가, 상수 `MAX_SWEEP_DELETION_ATTEMPTS = 20`)
- Modify: `docs/limitations.md` "동의·삭제·이의제기" 절 — 삭제 미완료 동의를 sweep이 상한 20회까지 다시 지우고, 이후는 운영자 명령이라는 한 줄
- Test: `tests/orchestrator/test_consent_lifecycle.py` (헬퍼 `repair_scan`에 `deletion_complete` 열 추가)

**Interfaces:**
- Produces: 쿼리에 `OR (c.deletion_complete = false AND c.status IN ({_ENDED_SQL}))` 추가. `sweep_raw_repairs`의 새 분기는 기존 `raw_repair_pending` 분기 **뒤**, `deletion_notice_pending` 분기 **앞**: `elif consent.get("deletion_complete") is False:` → 증명 `attempts >= MAX_SWEEP_DELETION_ATTEMPTS`이면 `log.warning("deletion_retry_exhausted ref=%s", ref)` 후 건너뜀, 아니면 `delete_consent_data(deps, request)`(요청은 `consent.get("deletion_request")` 또는 `repair_foundry`와 같은 방식으로 재구성). `IncompleteDeletion`은 기존 바깥 `except`가 받는다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_sweep_retries_deletion_of_consent_without_raw_writes(mock_client, monkeypatch):
    deps = make_deps(mock_client, FoundryRunner(exists=True))  # 대화 삭제 확인 실패
    cid = consent_for(deps)["consent_id"]  # 수집 전이라 원천 쓰기 없음
    _remember_foundry(deps, cid, ["conv_a"], [])
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(deps, end(cid))
    doc = deps.store.read("consents", cid, cid)
    assert doc["deletion_complete"] is False and not doc.get("deletion_request") and not doc.get("raw_write_count")
    cosmos = repair_scan(deps.store, cid)
    monkeypatch.setattr(deps.store, "pending_raw_repairs", cosmos.pending_raw_repairs, raising=False)
    assert cosmos.pending_raw_repairs() == [cid]
    fixed = replace(deps, agents=FoundryRunner())
    sweep_raw_repairs(fixed)
    assert deps.store.read(PROOFS_CONTAINER, cid, cid)["complete"] is True
    assert cosmos.pending_raw_repairs() == []


def test_sweep_stops_retrying_deletion_after_attempt_cap(mock_client, monkeypatch, caplog):
    deps = make_deps(mock_client, FoundryRunner(exists=True))
    cid = consent_for(deps)["consent_id"]
    _remember_foundry(deps, cid, ["conv_a"], [])
    with pytest.raises(IncompleteDeletion):
        delete_consent_data(deps, end(cid))
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    deps.store.upsert(PROOFS_CONTAINER, {k: v for k, v in proof.items() if k != "_etag"} | {"attempts": 20})
    monkeypatch.setattr(deps.store, "pending_raw_repairs", repair_scan(deps.store, cid).pending_raw_repairs, raising=False)
    calls = []
    monkeypatch.setattr(consent_module, "delete_consent_data", lambda *a: calls.append(a))
    sweep_raw_repairs(deps)
    assert not calls and "deletion_retry_exhausted" in caplog.text


def test_sweep_prefers_raw_repair_branch_over_deletion_retry(mock_client, monkeypatch):
    # deletion_complete=false 이면서 raw_repair_pending=true → _repair_raw가 불리고 delete_consent_data는 안 불린다.
    ...
```

세 번째 테스트는 첫 테스트의 준비 뒤 동의 문서에 `raw_repair_pending=True`를 넣고, `consent_module._repair_raw`와 `consent_module.delete_consent_data`를 각각 호출 기록 스텁으로 바꿔 `_repair_raw`만 1회 불렸음을 단언한다.

- [ ] **Step 2: 실패 확인** — `pytest tests/orchestrator/test_consent_lifecycle.py -q -k sweep` → 새 테스트 FAIL(쿼리가 동의를 찾지 못함).

- [ ] **Step 3: 구현** — Interfaces대로 쿼리·분기·상수를 넣고 `repair_scan`의 sqlite 테이블·INSERT에 `deletion_complete` 열을 추가한다(sqlite는 Python `False`를 0으로 저장하고 `false` 리터럴과 같게 비교하며, 값이 없으면 NULL이라 걸리지 않는다). `docs/limitations.md`에 한 줄을 넣는다.

- [ ] **Step 4: 통과 확인** — `pytest tests/orchestrator/test_consent_lifecycle.py tests/orchestrator/test_adapters*.py -q` → 전부 PASS(기존 sweep 테스트 포함).

- [ ] **Step 5: 커밋** — `fix(consent): 원천 쓰기 없이 끝난 동의의 삭제 미완료도 sweep이 다시 지움(상한 20회)`

---

### Task 4: `start_replay` 선점 뒤 쓰기를 `update_doc`로

**Files:**
- Modify: `src/orchestrator/journey/monitoring.py:279-328` (`start_replay`의 성공·`ConsentEnded`·실패 경로, `:283-285`의 재발급 불가 경로 포함)
- Test: `tests/orchestrator/test_monitoring_handlers.py` (기존 재생 테스트 옆)

**Interfaces:**
- Consumes: `update_doc(store, container, item_id, partition_key, mutate, attempts=5) -> dict | None`(`journey.activities`).
- Produces: 선점 뒤 모든 쓰기는 `update_doc(deps.store, LOANS, loan_id, loan_id, mutate)`. `mutate`는 저장 문서의 `monitoring.replay_id != replay_id`이면 `False`(쓰지 않음)를 돌려주고, 아니면 저장 문서에 이 재생의 `monitoring`·`updated_at`(성공 경로는 `repayment`도)만 넣는다. 성공 경로에서 선점을 잃었으면(`update_doc`가 `None`) `start_replay`는 경고 로그 뒤 `None`을 돌려준다. 재생 시작 경로의 `_keep_stored_auto_adjust` 호출 3곳은 지운다(함수 자체와 주차 처리 쪽 사용은 그대로).

- [ ] **Step 1: 실패하는 테스트 작성** — `start_replay`를 직접 불러 inline 주차 처리와 분리한다.

```python
def test_replay_start_keeps_fields_written_during_start(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps)
    fetch = monitoring_module._fetch_account_flow

    def concurrent_write(*args, **kwargs):
        stored = deps.store.read(LOANS, LOAN, LOAN)
        deps.store.upsert(LOANS, {k: v for k, v in stored.items() if k != "_etag"} | {"officer_note": "kept"})
        return fetch(*args, **kwargs)

    monkeypatch.setattr(monitoring_module, "_fetch_account_flow", concurrent_write)
    started = monitoring_module.start_replay(deps, LOAN)
    assert started is not None and loan(deps)["officer_note"] == "kept"
    assert loan(deps)["monitoring"]["replay_id"] == started["replay_id"] and loan(deps)["repayment"]


def test_replay_start_failure_keeps_fields_written_during_start(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps)

    def write_then_fail(*args, **kwargs):
        stored = deps.store.read(LOANS, LOAN, LOAN)
        deps.store.upsert(LOANS, {k: v for k, v in stored.items() if k != "_etag"} | {"officer_note": "kept"})
        raise RuntimeError("flow down")

    monkeypatch.setattr(monitoring_module, "_fetch_account_flow", write_then_fail)
    with pytest.raises(RuntimeError, match="flow down"):
        monitoring_module.start_replay(deps, LOAN)
    assert loan(deps)["officer_note"] == "kept" and loan(deps)["monitoring"]["status"] == "failed"


def test_replay_start_does_not_overwrite_newer_replay(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps)
    fetch = monitoring_module._fetch_account_flow

    def taken_over(*args, **kwargs):
        stored = deps.store.read(LOANS, LOAN, LOAN)
        stored["monitoring"] = {**stored["monitoring"], "replay_id": "rp-newer"}
        deps.store.upsert(LOANS, {k: v for k, v in stored.items() if k != "_etag"})
        return fetch(*args, **kwargs)

    monkeypatch.setattr(monitoring_module, "_fetch_account_flow", taken_over)
    assert monitoring_module.start_replay(deps, LOAN) is None
    assert loan(deps)["monitoring"]["replay_id"] == "rp-newer" and loan(deps)["monitoring"]["consent_id"] is None
```

(`LOANS`·`LOAN`·`loan`·`approved_loan`·`make_deps(mock_app)`는 이 파일의 기존 상수·헬퍼다.)

- [ ] **Step 2: 실패 확인** — `pytest tests/orchestrator/test_monitoring_handlers.py -q -k "replay_start"` → 두 테스트 FAIL(upsert가 덮어씀).

- [ ] **Step 3: 구현** — Interfaces대로 바꾼다. 실패 경로는 기록 뒤 원래 예외를 다시 던지는 동작을 유지한다.

- [ ] **Step 4: 통과 확인** — `pytest tests/orchestrator/test_monitoring_handlers.py -q` → 전부 PASS.

- [ ] **Step 5: 커밋** — `fix(monitoring): 재생 시작의 선점 뒤 쓰기를 etag 기반으로 바꿔 동시 변경 보존`

---

### Task 5: 전체 검증과 PR

- [ ] **Step 1:** 전체 테스트 `pytest -q` → 실패 0(기준 3,665 passed, 160 skipped에 새 테스트 수만큼 증가).
- [ ] **Step 2:** `git fetch origin` 후 `origin/main`과 충돌 확인, 필요하면 rebase.
- [ ] **Step 3:** 푸시(`$env:GH_TOKEN = gh auth token -u freeman9844`; `git -c credential.helper= -c "credential.helper=!gh auth git-credential" push -u origin fix/correctness-a`)와 PR 생성(`gh pr create -R freeman9844/ms-ama-04`, 한국어 본문: 항목별 변경·제외한 `underwrite` 항목과 이유·테스트 결과).
- [ ] **Step 4:** CI 통과 확인. 머지는 사용자에게 묻는다. 머지 뒤 오케스트레이터·콘솔 재배포와 smoke는 사용자 승인 뒤 별도로 한다.
