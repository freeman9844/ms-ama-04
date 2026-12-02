# 에이전트 자율성 공백 보완 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 동의가 목적이 끝나면 30일 뒤 삭제되고, 추심 에이전트가 저위험 첫 연체에는 승인 없이 보내며, 5개 에이전트 자율 수준을 ADR-013으로 기록한다.

**Architecture:** 동의 수명주기(Durable `consent_lifecycle`)에 새 명령 `purpose_end`를 더해 만료를 앞당긴다. 신청 여정의 종료 지점과 사후 재생의 상환 완료 지점이 이 명령을 `consent-commands` 큐로 보낸다. 추심 자동 발송은 `run_collections`가 결정론 규칙(`autonomy_for`)으로 판정하고, 심사역 승인과 같은 `settle_proposal` 경로를 `by="agent"`로 탄다.

**Tech Stack:** Python 3.12, Azure Functions Durable(Python), Pydantic v2, FastAPI + Jinja2 콘솔, pytest.

**Spec:** `docs/superpowers/specs/2026-12-02-agent-autonomy-gaps-design.md`

## Global Constraints

- 환경: `.venv\Scripts\python.exe`, `$env:PYTHONPATH='src;src/orchestrator;tests'`, `$env:PYTHONIOENCODING='utf-8'`, pytest는 `-q -p no:cacheprovider`.
- 유예 기간 `PURPOSE_END_GRACE_DAYS = 30` (`src/orchestrator/journey/models.py`, `CONSENT_TTL_DAYS` 옆).
- 목적 코드: `declined` \| `closed_no_decision` \| `failed` \| `loan_repaid`. 삭제 사유·동의 상태: `purpose_ended`. 트리거: `purpose_end`.
- 자동 발송 스크립트: `check_in`, `payment_reminder`, `missed_payment`. 스위치 환경변수 `COLLECTIONS_AUTO_SEND`(기본 켜짐, 값이 `false`일 때만 끔).
- Durable 결정성: 기존 `yield` 순서는 바꾸지 않고, 새 단계는 기존 단계 뒤에만 붙인다.
- 콘솔 화면 문구는 영어. 새 `_()` 문구는 `src/console/locales/ko/*.json`에 한국어 번역을 넣는다(`tests/console/test_i18n.py`가 검사).
- 동의 문서의 기존 `purpose` 필드는 건드리지 않는다. 목적 종료 기록은 `purpose_end` 필드에 둔다.
- 마크다운: 범위 물결은 `\~`, 표 안 `|`는 `\|`. README는 200줄 이하.
- 커밋 트레일러: `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`, `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`. 절대 스테이징하지 않음: `docs/deck/capstone_render/*`, `docs/deck/capstone.build.json`, `.worktrees/`, `ama-origin.md`, `ama-rubric-01.md`, `checklist01*`, `ops/reports/*`.

## Review Focus

1. **배포 시점에 이미 돌고 있는 동의 수명주기 인스턴스**(기존 동의 전부)가 `COMMANDS`에 `purpose_end`가 더해진 코드로 재실행돼도 멈추지 않아야 한다 → Task 9 라이브 확인.
2. **이미 삭제가 끝난 동의에 `purpose_end`가 옴**(늦은 큐 메시지): 무시하고 동의 문서를 고치지 않아야 한다 → Task 1 테스트.
3. **`delete_at`이 이미 지난 명령**(큐 지연): 타이머 없이 바로 삭제해야 한다 → Task 1 테스트.
4. **마지막 주차 메시지 재전달로 상환 완료 처리가 두 번 돎**: 두 번째는 명령을 보내지 않아야 한다 → Task 3 테스트.
5. **배포 전에 만든 대출**(`monitoring_consent_ids` 없음): 현재 재생의 사후 동의와 심사 동의만으로 처리돼야 한다 → Task 3 테스트.

---

### Task 1: 동의 명령 `purpose_end`와 수명주기

**Files:**
- Modify: `src/orchestrator/journey/models.py` (`LifecycleStart`, `ConsentCommand` ~292–316, 상수)
- Modify: `src/orchestrator/journey/consent.py` (`COMMANDS` 37, `_END` 40, `_EVENTS` 41, `consent_lifecycle` 387, `handle_consent_command` 464)
- Modify: `src/orchestrator/journey/activities.py:38` (`ENDED_CONSENT`)
- Modify: `src/agents/notices.py:35,100` (`REASON_LABELS`, `consent_facts` 사유 문구)
- Test: `tests/orchestrator/test_consent_models.py`, `tests/orchestrator/test_consent_lifecycle.py`

**Interfaces:**
- Produces:
  - `PURPOSE_END_GRACE_DAYS: int = 30`, `PurposeEnd = Literal["declined", "closed_no_decision", "failed", "loan_repaid"]` (models.py)
  - `ConsentCommand.action`에 `"purpose_end"`, 새 필드 `purpose: PurposeEnd | None = None`, `delete_at: AwareDatetime | None = None`. `purpose_end`이면 둘 다 필수, 아니면 둘 다 `None`(model_validator).
  - `LifecycleStart.initial`에 `"purpose_end"`, 새 필드 `delete_at: AwareDatetime | None = None`.
  - `ENDED_CONSENT = ("expired", "revoked", "purpose_ended")`
  - 동의 문서 필드 `purpose_end: {"purpose": str, "at": iso str, "delete_at": iso str}` (`at`은 처리기가 기록한 시각)
  - 서비스 버스 이벤트 `consent.purpose_ended`

- [ ] **Step 1: 실패하는 테스트 작성**

`test_consent_models.py`:
```python
def test_purpose_end_command_requires_purpose_and_delete_at():
    base = {**USD, "consent_id": CID, "requested_by": "system:journey"}
    ok = UsdConsentCommand.model_validate({**base, "action": "purpose_end", "purpose": "declined",
                                           "delete_at": "2026-12-31T00:00:00+09:00"})
    assert ok.purpose == "declined"
    with pytest.raises(ValidationError):
        UsdConsentCommand.model_validate({**base, "action": "purpose_end", "purpose": "declined"})
    with pytest.raises(ValidationError):
        UsdConsentCommand.model_validate({**base, "action": "expire_now", "purpose": "declined"})
```

`test_consent_lifecycle.py` (기존 `run_lifecycle`·`names` 사용, `EXPIRES = START + 20일`):
```python
def end_payload(days, purpose="declined"):
    return {"requested_by": "system:journey", "purpose": purpose,
            "delete_at": (START + timedelta(days=days)).isoformat()}

def test_purpose_end_moves_expiry_and_skips_renewal(run_lifecycle):
    result, ctx = run_lifecycle([("purpose_end", end_payload(3)), ("timer",)])
    assert result == {"consent_id": "c-1", "status": "deleted", "reason": "purpose_ended", "notice": "sent"}
    assert names(ctx) == [("delete_consent_data", "purpose_end"), ("send_consent_notice", "deletion")]
    assert ctx.timers[-1].input == START + timedelta(days=3)

def test_earlier_purpose_end_wins(run_lifecycle):
    _, ctx = run_lifecycle([("purpose_end", end_payload(3)), ("purpose_end", end_payload(9)), ("timer",)])
    assert ctx.timers[-1].input == START + timedelta(days=3)

def test_revoke_during_purpose_grace_deletes_as_revoked(run_lifecycle):
    result, _ = run_lifecycle([("purpose_end", end_payload(3)), ("revoke", {"requested_by": "borrower:x"})])
    assert result["reason"] == "revoked"

def test_past_delete_at_deletes_without_timer(run_lifecycle):
    result, ctx = run_lifecycle([("purpose_end", end_payload(-1))])
    assert result["reason"] == "purpose_ended" and len(ctx.timers) == 1  # 첫 대기 타이머만

def test_initial_purpose_end_waits_for_grace(run_lifecycle):
    result, ctx = run_lifecycle([("timer",)], initial="purpose_end",
                                delete_at=(START + timedelta(days=2)).isoformat())
    assert result["reason"] == "purpose_ended" and ctx.timers[0].input == START + timedelta(days=2)
```

처리기(기존 `FakeClient` 사용):
```python
def test_purpose_end_command_records_schedule_and_raises_event(...):
    # 수명주기 Running인 granted 동의 → "raised", 동의 문서에 purpose_end 기록, 이벤트 payload에 delete_at·purpose
def test_purpose_end_keeps_earlier_recorded_delete_at(...):
    # 문서에 더 이른 delete_at이 있으면 그대로 둔다(이벤트는 올린다)
def test_purpose_end_for_deleted_consent_is_ignored_and_doc_untouched(...):
    # status="purpose_ended"·deletion_complete=True, 수명주기 Completed → "ignored", 문서 그대로
```
알림 사유 문구: `test_deletion_notice_names_purpose_end_reason` — `consent_facts`가 `reason="purpose_ended"` 증명에서 `"end of the purpose (application closed or loan repaid)"`를 낸다.

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/orchestrator/test_consent_models.py tests/orchestrator/test_consent_lifecycle.py -q -p no:cacheprovider -k "purpose"`
Expected: FAIL (`purpose_end` 미정의)

- [ ] **Step 3: 구현**

- `consent_lifecycle`: `purpose_end` 이벤트(또는 `initial`)를 받으면 `expires = min(expires, delete_at)`, `reminded = True`, `purposed = True`, `ctx.set_custom_status("purpose_ended")`, 같은 이름의 이벤트 태스크를 새로 만들어(`remind_now`처럼) 두 번째 명령도 받는다. `now >= expires`에서 `action = "purpose_end" if purposed else "timer"`, `by`는 마지막 `purpose_end`의 `requested_by`.
- `_END["purpose_end"] = ("purpose_ended", "purpose_end")`, `_EVENTS["purpose_ended"] = "consent.purpose_ended"`.
- `handle_consent_command`: `purpose_end`이면 이벤트를 올리기 전에 `update_doc`으로 `purpose_end`를 기록(이미 더 이른 `delete_at`이면 그대로). 이벤트 payload는 `{**tags, "requested_by", "purpose", "delete_at"}`. 수명주기가 없던 동의 시작(`should_start`)에도 `delete_at`을 싣는다. 끝난 수명주기(`ignored`/`retried` 분기)에서는 문서를 고치지 않는다 — `retried` 분기의 `initial`은 `status == "purpose_ended"`면 `"expire_now"`가 아니라 기존 사유를 유지하도록 `purpose_end` + 기록된 `delete_at`으로 다시 시작한다.
- `REASON_LABELS["purpose_ended"] = "Purpose ended"`, `consent_facts` 사유 사전에 `"purpose_ended": "end of the purpose (application closed or loan repaid)"`.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/orchestrator/test_consent_models.py tests/orchestrator/test_consent_lifecycle.py tests/agents -q -p no:cacheprovider`
Expected: PASS

- [ ] **Step 5: 커밋** — `feat: 동의 목적 종료 명령(purpose_end)과 유예 뒤 삭제`

---

### Task 2: 신청 여정 종료 시 목적 종료 명령

**Files:**
- Modify: `src/orchestrator/journey/activities.py` (`send_purpose_end`, `end_consent_purpose`, `ACTIVITIES` 559)
- Modify: `src/orchestrator/function_app.py` (activity 등록, `register_monitoring` 옆)
- Modify: `src/orchestrator/journey/orchestration.py` (`_fail` 69, `_await_officer` 결정·미결 종료 분기)
- Test: `tests/orchestrator/test_journey.py`, `tests/orchestrator/test_journey_steps.py`

**Interfaces:**
- Consumes: Task 1의 `UsdConsentCommand`, `PURPOSE_END_GRACE_DAYS`, `ENDED_CONSENT`
- Produces:
  - `COMMAND_QUEUE = "consent-commands"` (activities.py)
  - `send_purpose_end(deps: Deps, consent_id: str, purpose: str, requested_by: str) -> str | None` — 동의 문서를 읽어 product tags를 싣고 `delete_at = deps.clock() + PURPOSE_END_GRACE_DAYS일`로 명령을 큐에 넣는다. 동의 없음·이미 끝남·`deps.queue is None`이면 `None`, 보냈으면 `delete_at` iso.
  - activity `end_consent_purpose(deps, payload: {"consent_id", "purpose", "application_id"}) -> {"consent_id", "delete_at": str | None}` (`requested_by="system:journey"`, 명령의 `application_id`는 넣지 않는다 — 철회 이벤트 경로와 섞이지 않게)

- [ ] **Step 1: 실패하는 테스트 작성**

`test_journey.py` — 기본 `acts()`에 `"end_consent_purpose": lambda p: {"consent_id": p["consent_id"], "delete_at": None}`를 더한 뒤:
```python
def test_decline_ends_underwriting_consent_purpose(run_journey):
    result, ctx = run_journey(START, acts(), [("event", DECLINE)])
    assert result["status"] == "declined"
    assert [c.input for c in ctx.called("end_consent_purpose")] == [
        {"consent_id": "c-1", "purpose": "declined", "application_id": "app-1"}]

def test_closed_without_decision_ends_purpose(run_journey): ...  # 타이머 두 번 → purpose "closed_no_decision"
def test_failure_after_consent_ends_purpose(run_journey): ...    # underwrite 실패 → purpose "failed"
def test_failure_before_consent_sends_nothing(run_journey): ...  # request_consent 실패 → 호출 없음
def test_approve_and_withdraw_do_not_end_purpose(run_journey): ...
def test_purpose_end_failure_keeps_final_status(run_journey):
    result, ctx = run_journey(START, acts(end_consent_purpose=boom), [("event", DECLINE)])
    assert result["status"] == "declined" and ctx.saved[-1]["status"] == "declined"
```
`test_journey_steps.py`:
```python
def test_end_consent_purpose_queues_command_after_grace(...):
    # granted 동의 + 기록 큐 → 메시지 1건, UsdConsentCommand로 검증되고 action="purpose_end",
    # delete_at == clock() + 30일, requested_by == "system:journey"
def test_send_purpose_end_skips_ended_consent(...):  # status "expired" → None, 큐 비어 있음
```

- [ ] **Step 2: 실패 확인** — `pytest tests/orchestrator/test_journey.py tests/orchestrator/test_journey_steps.py -k "purpose" -q -p no:cacheprovider` → FAIL

- [ ] **Step 3: 구현** — `orchestration.py`에 `_end_purpose(ctx, doc, purpose) -> Generator`: `doc["consent"]`가 있을 때만 `ctx.call_activity("end_consent_purpose", ...)`(재시도 없음), 예외는 삼킨다. 호출 위치는 각 종료 `_advance` **뒤**: `_fail`, `decline` 결정, `CLOSED_NO_DECISION`. 승인 분기와 철회 분기는 그대로.

- [ ] **Step 4: 통과 확인** — `pytest tests/orchestrator -q -p no:cacheprovider` → PASS

- [ ] **Step 5: 커밋** — `feat: 거절·미결·실패 신청의 동의 목적 종료`

---

### Task 3: 상환 완료 대출의 목적 종료와 재생 차단

**Files:**
- Modify: `src/orchestrator/journey/monitoring.py` (`start_replay` ~200–290, `resume_replay` ~382, `_after_week` ~487, `process_week` ~591)
- Test: `tests/orchestrator/test_monitoring_handlers.py`

**Interfaces:**
- Consumes: Task 2의 `send_purpose_end`
- Produces:
  - 대출 문서 `monitoring_consent_ids: list[str]`(재생 시작 때 새 사후 동의 ID를 덧붙임), `repaid_at: iso str | None`
  - `_settle_payoff(deps: Deps, loan_id: str) -> bool` — `monitoring.status == "completed"`이고 `repayment.schedule` 전 항목 `status == "paid"`이고 `repaid_at`이 없을 때만: 심사 동의(`underwriting_consent_id`) + `monitoring_consent_ids` + 현재 `monitoring.consent_id`(중복 제거)에 `send_purpose_end(..., "loan_repaid", "system:monitoring")`를 보내고(개별 실패는 경고 로그), 그 **뒤** `update_doc`으로 `repaid_at`을 기록. 처리했으면 `True`.

- [ ] **Step 1: 실패하는 테스트 작성**
```python
def test_repaid_replay_ends_both_consents_and_marks_loan(...):
    # STABLE 셀러, 6개월 대출, 기록 큐 → 26주 재생 완료
    # 큐의 consent-commands 메시지: purpose="loan_repaid", consent_id 집합 == {심사 동의, 사후 동의}
    # loan["repaid_at"] 있음
def test_completed_with_missed_installment_keeps_consents(...):  # dailylook → 명령 없음, repaid_at 없음
def test_settle_payoff_twice_sends_once(...):                   # 두 번째 호출 False, 큐 메시지 수 그대로
def test_payoff_without_monitoring_consent_ids_uses_current(...):  # 키를 지운 대출 → 심사·현재 사후 동의 2건
def test_repaid_loan_rejects_new_replay(...):                   # repaid_at 있는 대출 → start_replay None, 새 동의 없음
```

- [ ] **Step 2: 실패 확인** — `pytest tests/orchestrator/test_monitoring_handlers.py -k "repaid or payoff" -q -p no:cacheprovider` → FAIL

- [ ] **Step 3: 구현** — `start_replay`는 동의 종료 확인 옆에서 `repaid_at`이면 경고 로그 후 `None`. 사후 동의를 만든 뒤 `monitoring_consent_ids`에 덧붙인다. 세 완료 지점에서 상태를 `completed`로 쓴 것이 성공한 뒤 `_settle_payoff(deps, loan_id)`를 부른다.

- [ ] **Step 4: 통과 확인** — `pytest tests/orchestrator -q -p no:cacheprovider` → PASS. 기존 테스트 중 "다 갚은 대출을 다시 재생"하는 것이 깨지면, 그 테스트가 재생 차단을 기대하도록 고치거나 연체 시나리오로 바꾼다(차단은 의도한 동작).

- [ ] **Step 5: 커밋** — `feat: 상환 완료 대출의 동의 목적 종료와 새 재생 차단`

---

### Task 4: 콘솔 — 예정 삭제일과 상환 완료 표시

**Files:**
- Modify: `src/console/privacy.py` (`CONSENT_STATUS_LABELS`, 새 `PURPOSE_END_LABELS`, `LABEL_FILTERS`)
- Modify: `src/console/templates/_consents.html:12`, `src/console/templates/borrower_consents.html:9`, `src/console/templates/loan.html:166`
- Modify: `src/console/app.py` (`replay` POST ~912)
- Modify: `src/console/static/console.css:132` (`.c-purpose_ended`는 `.c-expired`와 같은 색)
- Modify: `src/console/locales/ko/*.json` (새 문구)
- Test: `tests/console/test_privacy.py`, `tests/console/test_monitoring.py`

**Interfaces:**
- Consumes: Task 1의 동의 문서 `purpose_end`, Task 3의 `repaid_at`
- Produces: 필터 `purpose_end_label`; `PURPOSE_END_LABELS = {"declined": "Application declined", "closed_no_decision": "Closed without decision", "failed": "Processing failed", "loan_repaid": "Loan repaid"}`; `CONSENT_STATUS_LABELS["purpose_ended"] = "Purpose ended"`

- [ ] **Step 1: 실패하는 테스트 작성**
```python
def test_granted_consent_with_purpose_end_shows_scheduled_deletion(...):
    # 동의 탭과 고객 동의 화면 모두 "Scheduled deletion: 2027-01-01 (purpose ended: Application declined)"
def test_purpose_ended_consent_shows_label(...):  # status "purpose_ended" → "Purpose ended"
def test_repaid_loan_shows_disabled_replay_and_rejects_post(...):
    # 화면: 버튼 disabled + "Loan repaid"; POST /loans/<id>/replay → 409 "This loan is repaid. A new replay cannot start."
```

- [ ] **Step 2: 실패 확인** — `pytest tests/console/test_privacy.py tests/console/test_monitoring.py -k "purpose or repaid" -q -p no:cacheprovider` → FAIL
- [ ] **Step 3: 구현** — 날짜는 `delete_at`의 날짜 부분만 보인다.
- [ ] **Step 4: 통과 확인** — `pytest tests/console -q -p no:cacheprovider` → PASS (i18n 검사 포함)
- [ ] **Step 5: 커밋** — `feat(console): 동의 예정 삭제일과 상환 완료 표시`

---

### Task 5: 추심 단계 자율 판정과 자동 발송

**Files:**
- Modify: `src/agents/collections.py` (`AUTO_SEND_SCRIPTS`, `autonomy_for`, `settle_proposal`의 `by`)
- Modify: `src/orchestrator/journey/monitoring.py` (`run_collections` ~1177)
- Modify: `src/orchestrator/journey/activities.py` (`Deps.collections_auto_send: bool = True`)
- Modify: `src/orchestrator/journey/adapters.py` (`build_deps`: `collections_auto_send=env.get("COLLECTIONS_AUTO_SEND", "true").lower() != "false"`)
- Test: `tests/agents/test_collections.py`, `tests/orchestrator/test_monitoring_handlers.py`

**Interfaces:**
- Produces:
  - `AUTO_SEND_SCRIPTS = ("check_in", "payment_reminder", "missed_payment")`
  - `autonomy_for(case: RepaymentCase, proposal: Mapping[str, Any], *, enabled: bool) -> dict[str, Any]` → `{"mode": "auto" | "officer", "reasons": list[str]}`. `reasons`는 승인으로 보내는 사유 코드이고 `auto`면 빈 목록. 사유 코드(이 순서로 모두 모음): `auto_send_disabled`, `not_first_miss`(`case.missed_count != 1`), `script_needs_officer`, `hardship_signal:<cause>`(제안 `hardship`이 있으면 그 `category`; `case.recent_alert`의 `primary_cause`·`secondary_causes` 중 `HARDSHIP_CAUSES`에 든 것마다 그 원인; `case.recent_alert.severity == "high"`면 `severity_high`. 제안서 `evidence.recent_alert`에는 `secondary_causes`가 없으므로 경보는 반드시 `case`에서 읽는다), `fallback_draft`(`proposal["by"] == "fallback"`), `check_failed:<id>`(실패한 검사마다).
  - `settle_proposal(..., by: Literal["officer", "agent"] = "officer")` — `remind(by=by)`. `by="agent"`면 결과 제안에 `decided_by="agent"`, `officer_id=None`, 연락에 `officer_id` 없음. 심사역이면 `decided_by="officer"`.
  - 추심 건 제안서 필드 `autonomy`(항상 기록), 자동 발송 시 `status="approved"`, 건 `status="contacted"`, 승인 대기(hold) 없음.
  - 발송 시점 재검사 사유 코드 `send_time_check:<reason>`(`fair_check`가 낸 사유, 또는 `remind` 결과가 `sent`가 아님).

- [ ] **Step 1: 실패하는 테스트 작성**

`test_collections.py`:
```python
def test_autonomy_auto_for_first_miss_with_pre_approved_script():
    assert autonomy_for(case(missed_count=1), proposal(script_id="missed_payment"), enabled=True) == {"mode": "auto", "reasons": []}

@pytest.mark.parametrize("change, reason", [
    ({"enabled": False}, "auto_send_disabled"),
    ({"missed_count": 2}, "not_first_miss"),
    ({"script_id": "hardship_offer"}, "script_needs_officer"),
    ({"hardship": {"category": "sales_slump", "note": ""}}, "hardship_signal:sales_slump"),
    ({"recent_alert": {"severity": "medium", "primary_cause": "sales_slump"}}, "hardship_signal:sales_slump"),
    ({"recent_alert": {"severity": "medium", "primary_cause": None, "secondary_causes": ["settlement_hold"]}}, "hardship_signal:settlement_hold"),
    ({"recent_alert": {"severity": "high", "primary_cause": None}}, "hardship_signal:severity_high"),
    ({"by": "fallback"}, "fallback_draft"),
    ({"failed_check": "contact_hours"}, "check_failed:contact_hours"),
])
def test_autonomy_goes_to_officer(change, reason): ...  # missed_count·recent_alert는 case에, 나머지는 proposal에 적용 → mode "officer", reason in reasons

def test_settle_by_agent_records_agent_not_officer():
    s = settle_proposal(p, "approve", text=None, include_hardship=None, reason="auto", contacts=[], now=NOW,
                        officer_id="", case=c, by="agent")
    assert s.proposal["decided_by"] == "agent" and s.proposal["officer_id"] is None
    assert s.contact["by"] == "agent" and "officer_id" not in s.contact
```
`test_monitoring_handlers.py` (에이전트가 `missed_payment`를 제안하는 가짜 runner, 경보 없음, 첫 연체):
```python
def test_first_miss_auto_sends_without_hold(...):
    # 건 status "contacted", proposal status "approved", decided_by "agent", autonomy mode "auto"
    # 연락 기록에 by "agent" 1건, 대출 monitoring.status가 paused가 아님(holds 없음)
def test_auto_send_blocked_at_send_time_goes_to_officer(...):
    # 7일 연락 7회가 이미 있음 → proposal status "pending_officer",
    # autonomy reasons에 "send_time_check:" 또는 "check_failed:weekly_limit", 재생 paused
def test_auto_send_disabled_keeps_officer_hold(...):  # Deps(collections_auto_send=False) → pending_officer
def test_fallback_draft_never_auto_sends(...):        # agents None → pending_officer, reasons에 "fallback_draft"
```

- [ ] **Step 2: 실패 확인** — `pytest tests/agents/test_collections.py tests/orchestrator/test_monitoring_handlers.py -k "autonomy or auto_send or settle_by_agent or fallback_draft" -q -p no:cacheprovider` → FAIL

- [ ] **Step 3: 구현** — `run_collections`: `build_proposal` 뒤 `autonomy_for`. `auto`이면 `fair_check(contacts, case.contact_on, now)`로 미리 확인하고, 통과하면 `settle_proposal(..., "approve", reason="Auto-sent: first missed installment with a pre-approved script", by="agent")`. 연락이 `sent`면 제안·건 상태를 자동 발송으로 쓰고, 아니면 `officer` + `send_time_check:<reason>`로 바꿔 지금처럼 `proposal_pending`. 문서 `replace`가 성공한 뒤 자동 발송이면 `_append_contact(deps, loan_id, case_id)`. 그 뒤 `_append_contact`의 교차 대출 한도로 미뤄지면 기존 `deferred` 동작을 그대로 따른다(심사역 승인 건과 같음). 판정에 LLM을 쓰지 않는다.

- [ ] **Step 4: 통과 확인** — `pytest tests/agents tests/orchestrator -q -p no:cacheprovider` → PASS. 기존 테스트 중 첫 연체·비어려움·에이전트 제안 경로로 승인 대기를 기대하던 것은 `collections_auto_send=False`로 의도를 밝히거나 자동 발송 기대로 바꾼다.

- [ ] **Step 5: 커밋** — `feat: 추심 에이전트 단계 자율(저위험 첫 연체 자동 발송)`

---

### Task 6: 콘솔 — 추심 카드의 자동 발송·승인 사유

**Files:**
- Modify: `src/console/templates/loan.html` (추심 카드 ~97–130, 안내문 271)
- Modify: `src/console/monitoring.py` (새 `AUTONOMY_REASON_LABELS`와 필터)
- Modify: `src/console/locales/ko/monitoring.json`
- Test: `tests/console/test_monitoring.py` 또는 `tests/console/test_monitoring_view.py`

**Interfaces:**
- Consumes: Task 5의 `proposal.autonomy`, `decided_by`
- Produces: `AUTONOMY_REASON_LABELS = {"auto_send_disabled": "Auto-send is turned off", "not_first_miss": "Not the first missed installment", "script_needs_officer": "Script needs officer approval", "hardship_signal": "Hardship signal", "fallback_draft": "Fallback draft (agent unavailable)", "check_failed": "Check failed", "send_time_check": "Blocked by the send-time check"}` (콜론 뒤 세부는 그대로 붙임)

- [ ] **Step 1: 실패하는 테스트 작성**
```python
def test_auto_sent_proposal_shows_agent_badge(...):
    # "Sent by agent (auto, pre-approved script)" 보이고 결정 폼 없음, 6개 검사 결과 보임
def test_pending_proposal_shows_why_officer_approval(...):
    # autonomy reasons ["hardship_signal:sales_slump"] → "Why officer approval: Hardship signal: sales_slump"
def test_collections_note_describes_tiered_autonomy(...):
    # 안내문: "The agent sends a pre-approved reminder on its own only for a first missed installment without hardship signals. Every other message waits for officer approval."
```
- [ ] **Step 2: 실패 확인** — `pytest tests/console -k "auto_sent or why_officer or tiered" -q -p no:cacheprovider` → FAIL
- [ ] **Step 3: 구현** — 옛 제안서(`autonomy` 없음)는 사유 줄을 생략한다.
- [ ] **Step 4: 통과 확인** — `pytest tests/console -q -p no:cacheprovider` → PASS
- [ ] **Step 5: 커밋** — `feat(console): 추심 카드에 자동 발송·승인 사유 표시`

---

### Task 7: ADR-013과 문서

**Files:**
- Create: `docs/adr/ADR-013-agent-autonomy-mapping.md` (형식은 ADR-009를 따른다)
- Modify: `docs/adr/README.md`, `docs/agents.md`(표 15행 Collections, 170행 목적 문단, 데이터 수집 절 25–31, Consent 관련 행), `docs/architecture.md:200`(`collections-agent (L3, 단계 자율)`), `docs/limitations.md`(122행 근처에 목적 종료 유예 30일·이의 제기 중 삭제·6개월 초과 대출은 상환 완료에 이르지 않음·재생 차단, 추심 보수 해석 문단 갱신)
- Modify: `docs/superpowers/specs/2026-11-11-postloan-escalation-approval-design.md:42` 아래 "2026-12-02 설계가 이 반목표를 대체함" 한 줄(원문 유지)
- Modify: `docs/demo/demo-script.md`(S3: 승인 대기 카드의 "Why officer approval" 줄로 단계 자율 설명, S4: 거절 건 예정 삭제일), `docs/demo/fallback.md`(상환 완료 대출은 다시 재생할 수 없음)
- Modify: `README.md`(이력 한 줄, 200줄 이하 유지)

ADR-013 내용은 설계 문서 5.3을 따른다: 정의(소유 업무와 자율 수준), 에이전트별 대응 표(업무·수준·결정론 코드·LLM·사람 개입), Data Assembly(결정론 L3 + `txn-classifier` 정제, `d632262` 161건 중 17건 불일치로 KRW LLM 수집 에이전트 제거), Consent(결정론 L4 + 안내문 LLM + 목적 종료), Collections(단계 자율 L3, 사유 코드), 고려한 대안.

- [ ] **Step 1: 작성** 
- [ ] **Step 2: 확인** — `rg -n "제안만|승인 뒤에만|propose-only" docs README.md` 결과가 이력·대체 표시 말고 남지 않음. `(Get-Content README.md).Count` ≤ 200.
- [ ] **Step 3: 커밋** — `docs: ADR-013 에이전트 자율 수준, 동의 목적 종료·추심 단계 자율 반영`

---

### Task 8: 덱과 발표 대본

**Files:**
- Modify: `docs/deck/capstone.pptx`, `docs/deck/capstone.script.md`

- [ ] **Step 1:** `capstone.script.md`와 pptx에서 "추심 발송은 심사역 승인 뒤", "에이전트는 추천과 제안만", 에이전트 표의 Collections·Consent 행을 찾아 단계 자율·목적 종료로 고친다(38·48행 근처 장). 새 장은 만들지 않는다. pptx는 텍스트 프레임 안 문구만 바꾸고 레이아웃은 그대로 둔다(msdeck `edit`의 `text` 연산 또는 python-pptx 런 단위 치환).
- [ ] **Step 2:** msdeck `render`로 바꾼 장을 렌더해 글이 넘치지 않는지 본다. 렌더 산출물은 스테이징하지 않는다.
- [ ] **Step 3: 커밋** — `docs(deck): 에이전트 단계 자율·동의 목적 종료 반영`

---

### Task 9: 전체 검증, PR, 배포, 라이브 확인

- [ ] **Step 1:** `.venv\Scripts\python.exe -m pytest tests/orchestrator tests/mockapis tests/console tests/agents -q -p no:cacheprovider` → 전부 PASS(기준 1611 + 새 테스트)
- [ ] **Step 2:** 브랜치 `feat/agent-autonomy-gaps` 푸시, `gh pr create -R freeman9844/ms-ama-04`, `gh pr checks --watch` 통과 뒤 `gh pr merge --merge --delete-branch`
- [ ] **Step 3:** `python -m ops window open --acr` → `python -m ops deploy all` → `python -m ops smoke` → `python -m ops window close`
- [ ] **Step 4 (Review Focus 1):** 배포 전부터 있던 활성 동의 하나(데모 L1 대출 동의 말고)에 콘솔 `Send renewal notice (demo)`를 보내 수명주기 상태가 `reminded`가 되는지 확인
- [ ] **Step 5:** 새 신청 하나를 `Decline` → `Consent & data` 탭에 "Scheduled deletion: <30일 뒤>" 확인 → `Expire now (demo)`로 즉시 삭제와 증명 `Complete` 확인
- [ ] **Step 6:** `dailylook` 재생 하나 → 첫 추심 건이 승인 대기로 오고 카드에 "Why officer approval: Hardship signal: sales_slump"가 보이는지 확인(데모 S3 장면 유지)
- [ ] **Step 7:** `docs/runbook/deploy-history.md`에 2026-12-02 항목 추가, 커밋·푸시(main 직접이 아니라 작은 PR)
