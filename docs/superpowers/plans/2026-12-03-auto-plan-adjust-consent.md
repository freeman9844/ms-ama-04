# 상환 일정 자동 조정(사전 동의) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**목표:** 신청 때 선택적으로 동의한 대출은 높음 경보 2단계에서 상환일 이동을, 3단계에서 다음 회차 분할을 고객 응답과 심사역 승인 없이 적용하고 통지합니다. 고객은 언제든 끌 수 있습니다.

**구조:**
- 동의 기록은 신청 문서와 대출 문서의 최상위 `auto_adjust`에 둡니다.
- 단계 판정(`agents.escalation.next_stage`)에 3단계와 동의 분기를 더합니다.
- 오케스트레이터 `_escalate`는 동의한 대출을 새 함수 `_auto_adjust`로 보냅니다. 이 함수는 옵션 계산 → 미리 검증 → 통지 → `sent`일 때만 적용 순서로 일정을 바꿉니다.
- 끄기는 `restructure-decisions` 큐의 새 메시지 `auto_adjust_withdraw`로 처리합니다.

**기술 스택:** Python 3, Pydantic v2, FastAPI + Jinja2 콘솔, pytest, `locales/ko/*.json` 카탈로그

**스펙:** `docs/superpowers/specs/2026-12-03-auto-plan-adjust-consent-design.md`

## 전역 제약

- 동의 문구 버전은 `AUTO_ADJUST_TERMS_VERSION = "aa-v1"`입니다.
- 계산식은 바꾸지 않습니다. 이동은 +10일 상한, 분할은 50:50이고 둘째 분할분은 15일 뒤 다음 영업일입니다(`src/agents/repayment_plan.py` 그대로).
- 메시지 모델은 `extra="forbid"`입니다. 새 필드는 기본값을 두고, 콘솔은 `auto_adjust_consent`가 `True`일 때만 신청 메시지에 싣습니다(옛 오케스트레이터 호환).
- 자동 통지는 `auto_contact`(시뮬레이션 10:00 KST, 7일 7회)를 씁니다. `deferred`면 적용하지 않고 재시도하지 않습니다.
- 자동 변경 `change_id`는 `ac-<replay_id>-s<stage>`, 연락 ref는 `<replay_id>-s<stage>`입니다.
- 비동의·옛 대출(`auto_adjust` 없음)과 평가 장면은 지금 동작을 그대로 유지합니다. `next_stage`의 `auto_adjust` 기본값은 `False`입니다.
- 되돌리기와 다시 켜기는 만들지 않습니다.
- 화면 문구는 영어 원문으로 쓰고 `src/console/locales/ko/*.json`에 번역을 더합니다(`tests/console/test_i18n.py`가 누락을 잡습니다).
- 테스트 실행: `.\.venv\Scripts\python -m pytest <경로> -q -p no:warnings`
- 커밋 트레일러:
  - `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`
  - `Copilot-Session: 821404b0-f621-4646-9a25-2e73ed4d43a0`

## 리뷰 초점

어느 태스크의 테스트도 직접 다루지 않아 실제 사용자를 가장 먼저 괴롭힐 만한 조건입니다. 각 줄의 테스트는 담당 태스크에 넣었습니다.

1. **같은 주차 재시도(큐 재전달):** 통지·적용이 한 번씩만 일어나야 합니다. 같은 `change_id`가 `plan_history`에 두 번 들어가면 안 됩니다. 테스트는 Task 3 Step 1의 `test_auto_adjust_week_retry_applies_once`입니다.
2. **주차 처리 도중의 끄기:** `withdrawn_at`이 사라지면 안 되고, 다음 단계는 비동의 흐름(셀프 플랜 제안)을 따라야 합니다. 테스트는 Task 4의 `test_withdraw_during_week_is_kept_and_stage_two_offers_plan`입니다.
3. **출금 구분 불가 흐름(`scheduled_item_key` 없는 옛 흐름):** 통지 없이 `skipped(ambiguous_scheduled_debit)`로 남아야 합니다. 테스트는 Task 3의 `test_auto_adjust_ambiguous_flow_skips_without_notice`입니다.
4. **같은 주차의 납부 판정:** 자동 적용 주차의 `_repayment_week`는 이미 바뀐 일정을 봅니다. 바뀐 회차는 모두 그 주 끝(`hi`) 뒤라서, 그 주의 납부·미납 판정과 공개된 주차의 행이 바뀌면 안 됩니다. 테스트는 Task 3의 `test_auto_move_applies_without_pausing`에서 공개 주차 행을 비교합니다.
5. **옛 대출 문서(`escalation`에 `stage3` 키 없음):** 오류 없이 `None`으로 봐야 합니다. 테스트는 Task 1의 `next_stage` 파라미터 `{"stage1": {}, "stage2": {}}`(키 없음) 케이스입니다.

---

### Task 1: 동의 상태 헬퍼와 단계 판정·통지 문구

**Files:**
- Create: `src/shared/auto_adjust.py`
- Modify: `src/agents/escalation.py`(모듈 설명, `next_stage`, 새 함수 `auto_adjust_message`)
- Test: `tests/agents/test_escalation.py`, `tests/shared/test_auto_adjust.py`(새 파일. `tests/shared`가 없으면 `tests/agents/test_escalation.py`에 둡니다)

**Interfaces:**
- Produces:
  - `shared.auto_adjust.AUTO_ADJUST_TERMS_VERSION: str = "aa-v1"`
  - `shared.auto_adjust.consent_record(at: str) -> dict[str, Any]`
    - 반환값: `{"consented": True, "terms_version": "aa-v1", "consented_at": at, "withdrawn_at": None}`
  - `shared.auto_adjust.auto_adjust_state(doc: Mapping[str, Any] | None) -> Literal["on", "off", "none"]`
    - `doc["auto_adjust"]`를 봅니다.
    - `consented is True`이고 `withdrawn_at`이 비면 `"on"`, `withdrawn_at`이 있으면 `"off"`, 그 밖은 `"none"`입니다.
  - `agents.escalation.next_stage(severities, escalation, *, auto_adjust: bool = False) -> int | None`
  - `agents.escalation.AUTO_OPTION: dict[int, str] = {2: "move", 3: "split"}`
  - `agents.escalation.auto_adjust_message(option: str, *, before: Sequence[Mapping[str, Any]], after: Sequence[Mapping[str, Any]], link: str) -> tuple[str, str]`
    - `before`·`after`는 `plan_history` 항목 형식 `{"key", "due_on", "amount_cents"}`입니다.
    - script_id는 `"auto_move_notice"` 또는 `"auto_split_notice"`이고, 그 밖의 option이면 `ValueError`를 냅니다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# tests/agents/test_escalation.py: 기존 파라미터는 그대로 두고 아래를 추가
H3 = ["high", "high", "high"]
USED = {"stage1": {"status": "sent"}, "stage2": {"status": "sent"}}

@pytest.mark.parametrize("sev, esc, on, expected", [
    (H3, USED, True, 3),
    (H3, USED, False, None),
    (["high", "medium", "high"], USED, True, None),
    (H3, {"stage1": {}, "stage2": {"status": "skipped", "reason": "no_options"}}, True, 3),
    (H3, {**USED, "stage3": {"status": "sent"}}, True, None),
    (H3, {"stage1": {}, "stage2": {}}, True, 3),          # 옛 문서: stage3 키 없음
    (["high", "high"], {"stage1": {}}, True, 2),          # 2단계는 동의와 무관하게 같은 조건
])
def test_next_stage_auto_adjust(sev, esc, on, expected):
    assert next_stage(sev, esc, auto_adjust=on) == expected


def test_auto_messages_pass_policy_and_name_dates():
    move_b = [{"key": "i2", "due_on": "2026-12-02", "amount_cents": 117_000},
              {"key": "i3", "due_on": "2027-01-02", "amount_cents": 117_000}]
    move_a = [{"key": "i2", "due_on": "2026-12-08", "amount_cents": 117_000},
              {"key": "i3", "due_on": "2027-01-08", "amount_cents": 117_000}]
    sid, text = auto_adjust_message("move", before=move_b, after=move_a, link="/borrower/s/plans")
    assert sid == "auto_move_notice" and message_issues(text) == []
    assert "2026-12-02" in text and "2026-12-08" in text and "$1,170.00" in text and "/borrower/s/plans" in text
    split_b = [{"key": "i3", "due_on": "2027-01-04", "amount_cents": 117_001}]
    split_a = [{"key": "i3p1", "due_on": "2027-01-04", "amount_cents": 58_500},
               {"key": "i3p2", "due_on": "2027-01-19", "amount_cents": 58_501}]
    sid, text = auto_adjust_message("split", before=split_b, after=split_a, link="/borrower/s/plans")
    assert sid == "auto_split_notice" and message_issues(text) == []
    for s in ("2027-01-04", "2027-01-19", "$585.00", "$585.01", "/borrower/s/plans"):
        assert s in text
    with pytest.raises(ValueError):
        auto_adjust_message("keep", before=[], after=[], link="x")


# tests/shared/test_auto_adjust.py
@pytest.mark.parametrize("doc, state", [
    (None, "none"), ({}, "none"), ({"auto_adjust": None}, "none"),
    ({"auto_adjust": {"consented": True, "withdrawn_at": None}}, "on"),
    ({"auto_adjust": {"consented": True, "withdrawn_at": "2026-12-03T00:00:00+00:00"}}, "off"),
    ({"auto_adjust": {"consented": False}}, "none"),
])
def test_auto_adjust_state(doc, state):
    assert auto_adjust_state(doc) == state


def test_consent_record():
    assert consent_record("t") == {"consented": True, "terms_version": "aa-v1", "consented_at": "t", "withdrawn_at": None}
```

- [ ] **Step 2: 실패 확인**

`.\.venv\Scripts\python -m pytest tests/agents/test_escalation.py tests/shared/test_auto_adjust.py -q -p no:warnings`를 실행합니다.

기대 결과: `auto_adjust` 인자와 `auto_adjust_message`, `shared.auto_adjust`가 없어 FAIL.

- [ ] **Step 3: 구현**

`next_stage`는 기존 1·2단계 판정 뒤에 3단계를 더합니다. 3단계 조건은 모두 만족해야 합니다.
- `auto_adjust`가 참
- `stage2`가 dict(적용·건너뜀·보류 모두)
- `stage3`가 dict가 아님(키가 없어도 됨)
- `severities[-3:]`가 모두 `"high"`이고 길이가 3 이상

`auto_adjust_message` 문구에 들어갈 내용은 아래와 같습니다. 정확한 영어 표현은 빌더가 정합니다.
- 공통: "신청 때 동의한 자동 조정"이라는 근거와 이후 조정을 끌 수 있는 `link`
- 이동: 첫 회차 금액, 원래 날짜 → 새 날짜, 나머지 회차 수("and N later installments"는 2개 이상일 때만)
- 분할: 원래 날짜와 금액, 두 분할분의 날짜와 금액
- 개인 식별 정보는 넣지 않습니다.

모듈 설명에 3단계와 동의 분기를 한 줄씩 더합니다.

- [ ] **Step 4: 통과 확인**

Step 2와 같은 명령을 실행합니다. 기대 결과: PASS(기존 `test_next_stage`도 통과)

- [ ] **Step 5: 커밋**

`git add src/shared/auto_adjust.py src/agents/escalation.py tests/agents/test_escalation.py tests/shared/test_auto_adjust.py`

`git commit -m "feat: add auto-adjust consent state and stage 3"`

---

### Task 2: 신청에서 대출까지 동의 기록 잇기

**Files:**
- Modify: `src/orchestrator/journey/models.py`(`UsdStartRequest`)
- Modify: `src/orchestrator/journey/orchestration.py`(`_new_document`)
- Modify: `src/orchestrator/journey/activities.py`(`register_monitoring`)
- Test: `tests/orchestrator/test_journey_steps.py`, `tests/orchestrator/test_monitoring_handlers.py`

**Interfaces:**
- Consumes: `consent_record` (Task 1)
- Produces:
  - `UsdStartRequest.auto_adjust_consent: bool = False`
  - 신청 문서 `auto_adjust`: 동의하면 `consent_record(received.isoformat())`, 아니면 `None`
  - 대출 문서 최상위 `auto_adjust`: 신청 문서 값을 그대로 복사합니다. 없으면 `None`입니다.
  - `approved_loan(deps, applicant_id=..., auto_adjust=None)`
    - `tests/orchestrator/test_monitoring_handlers.py`의 테스트 헬퍼입니다.
    - `auto_adjust`를 신청 문서에 넣습니다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# test_journey_steps.py
def test_auto_adjust_consent_is_recorded_on_application(run_journey):
    _, plain = run_journey(START, acts(), [("event", APPROVE)])
    assert plain.saved[-1]["auto_adjust"] is None
    _, opted = run_journey({**START, "auto_adjust_consent": True}, acts(), [("event", APPROVE)])
    aa = opted.saved[-1]["auto_adjust"]
    assert (aa["consented"], aa["terms_version"], aa["withdrawn_at"]) == (True, "aa-v1", None)
    assert aa["consented_at"] == opted.saved[-1]["received_at"]

# test_monitoring_handlers.py
def test_register_monitoring_copies_auto_adjust(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps, auto_adjust=consent_record("2026-11-01T00:00:00+00:00"))
    assert loan(deps)["auto_adjust"] == consent_record("2026-11-01T00:00:00+00:00")

def test_register_monitoring_without_consent_has_none(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps)
    assert loan(deps)["auto_adjust"] is None
```

- [ ] **Step 2: 실패 확인**

`.\.venv\Scripts\python -m pytest tests/orchestrator/test_journey_steps.py tests/orchestrator/test_monitoring_handlers.py -q -p no:warnings -k "auto_adjust"`를 실행합니다.

기대 결과: FAIL(`extra_forbidden` 또는 `KeyError: 'auto_adjust'`)

- [ ] **Step 3: 구현**

- **모델:** `UsdStartRequest`에 필드를 추가합니다.
- **신청 문서:** `_new_document`에 `"auto_adjust"`를 넣습니다. `received`는 오케스트레이터의 결정적 시각이므로 그대로 씁니다.
- **대출 문서:** `register_monitoring`은 이미 읽어 둔 `application`에서 `application.get("auto_adjust")`를 대출 문서에 넣습니다. 오케스트레이션 payload는 바꾸지 않습니다(실행 중인 인스턴스의 재생 결정성 유지).
- **테스트 헬퍼:** `approved_loan`은 `applications` 문서에 `"auto_adjust": auto_adjust`를 넣습니다.

- [ ] **Step 4: 통과 확인**

Step 2 명령을 `-k` 없이 두 파일 전체로 실행합니다. 기대 결과: PASS

- [ ] **Step 5: 커밋**

`git commit -m "feat: carry auto-adjust consent from application to loan"`

---

### Task 3: 동의한 대출의 2·3단계 자동 적용

**Files:**
- Modify: `src/orchestrator/journey/monitoring.py`
  - escalation 초기값 두 곳(재생 시작 약 251행, `_escalate` 약 825행)에 `"stage3": None`을 더합니다.
  - `_escalate`
  - `_decide_plan`의 이력 항목 조립은 새 헬퍼로 뺍니다.
- Test: `tests/orchestrator/test_monitoring_handlers.py`

**Interfaces:**
- Consumes: `auto_adjust_state`, `AUTO_ADJUST_TERMS_VERSION` (Task 1), `next_stage(..., auto_adjust=)`, `AUTO_OPTION`, `auto_adjust_message` (Task 1), `approved_loan(auto_adjust=)` (Task 2)
- Produces:
  - `_history_entry(led: dict, change: Mapping, applied_from: date, *, officer_id: str | None, decided_at: str, **extra) -> dict`
    - 지금 `_decide_plan`이 만드는 dict와 같은 키 순서를 쓰고, `extra`를 뒤에 덧붙입니다.
    - `_decide_plan`은 이 함수를 쓰도록 바꿉니다. 기존 `test_plan_choice_then_approval_changes_schedule_and_replay`의 정확 비교가 그대로 통과해야 합니다.
  - `_stage_contact(deps, loan_id, replay_id, stage: int, script_id: str, text: str, hi: date) -> dict`
    - 지금 `_escalate`의 "같은 ref면 재사용, 없으면 `auto_contact` + 예약 + 저장" 블록을 뺀 것입니다.
  - `_auto_adjust(deps, loan_id, replay_id, loan, alert_id, stage: int, upcoming: list[dict], hi: date, week: int, pg) -> None`
  - 자동 단계의 escalation 기록:
    - 기본 형식: `{"alert_id", "on", "status", "reason", "auto": True, "change_id": "ac-<rid>-s<n>" | None}`
    - `change_id`는 실제로 적용했을 때만 값이 있습니다.
    - 건너뛴 경우: `status="skipped"`이고 `reason`은 `no_options` \| `already_moved` \| `ambiguous_scheduled_debit` 중 하나입니다.
  - 자동 변경 `plan_history` 항목: `_history_entry(..., officer_id=None, decided_at=now, decided_by="auto", consent_terms_version="aa-v1")`
  - 테스트 헬퍼 `high_replay(mock_app, severities=(), applicant_id=..., auto_adjust=None, **fields)`
    - `auto_adjust`는 이름 있는 인자로 받아 `approved_loan`에 넘깁니다.
    - `**fields`(`replace(deps, ...)`용)에 섞이면 안 됩니다.

`_auto_adjust` 순서(스펙 §5.3, 이 순서를 지킵니다):

1. `change_id = f"ac-{replay_id}-s{stage}"`가 이미 `plan_history`에 있으면 escalation 기록만 `sent`로 맞추고 끝냅니다(재시도).
2. 3단계이고, 분할 대상(`upcoming[0]`)의 `item_key`가 이번 재생 `plan_history`의 `option == "move"` 항목 `after` 키에 있으면 `skipped(already_moved)`로 남깁니다. 통지는 없습니다.
3. `_plan_options`에서 `AUTO_OPTION[stage]` 옵션을 찾습니다. 없으면 `skipped(no_options)`입니다.
4. `applied_from = flow_start + 7*week`(= `hi` + 1일)로 항목을 만들고 `apply_plan(_stored_flow(...), history + [entry])`로 미리 검증합니다. `AmbiguousScheduledDebit`면 `skipped(ambiguous_scheduled_debit)`이고 통지는 없습니다.
5. `auto_adjust_message` → `_stage_contact`
6. `sent`면 `led["schedule"] = apply_change(...)`와 `led["plan_history"] = history`를 적용합니다. `deferred`면 일정은 그대로 두고 기록만 남깁니다.
7. `offer`는 열지 않습니다.

`_escalate`는 `auto = auto_adjust_state(loan) == "on"`으로 `next_stage(..., auto_adjust=auto)`를 부릅니다. `auto`이고 단계가 2·3이면 `upcoming` 계산 뒤 `_auto_adjust`로 넘기고 끝냅니다. 그 밖은 지금 코드 그대로입니다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
AA = consent_record("2026-11-01T00:00:00+00:00")

def stage_week(rec):
    return (date.fromisoformat(rec["on"]) - AS_OF).days // 7 + 1

def test_auto_move_applies_without_pausing(mock_app):
    deps, rid = high_replay(mock_app, auto_adjust=AA)
    resume_until_done(deps, rid)  # 미납 추심 등 다른 이유의 멈춤만 푼다
    doc = loan(deps)
    esc, led = doc["monitoring"]["escalation"], doc["repayment"]
    s2 = next(c for c in by_kind(deps, rid, "early_warning") if c["ref"] == f"{rid}-s2")
    assert (s2["script_id"], s2["status"]) == ("auto_move_notice", "sent")
    assert (esc["stage2"]["status"], esc["stage2"]["auto"], esc["stage2"]["change_id"]) == ("sent", True, f"ac-{rid}-s2")
    (hist,) = [h for h in led["plan_history"] if h["change_id"] == f"ac-{rid}-s2"]
    assert (hist["option"], hist["decided_by"], hist["officer_id"], hist["consent_terms_version"]) == ("move", "auto", None, "aa-v1")
    assert hist["applied_from"] == (date.fromisoformat(s2["on"]) + timedelta(days=1)).isoformat()
    assert led.get("offer") is None and "customer_response" not in doc["monitoring"]["holds"]
    assert (esc["stage3"]["status"], esc["stage3"]["reason"]) == ("skipped", "already_moved")
    assert f"{rid}-s3" not in {c["ref"] for c in by_kind(deps, rid, "early_warning")}
    assert doc["monitoring"]["status"] == "completed"

def test_auto_move_keeps_published_week_rows(mock_app):
    plain, _ = high_replay(mock_app)               # 비동의: 2단계에서 멈춤
    auto, rid = high_replay(mock_app, auto_adjust=AA)
    week = stage_week(loan(auto)["monitoring"]["escalation"]["stage2"])
    rows = lambda d: [w["row"] for w in loan(d)["monitoring"]["weeks"][:week]]
    assert rows(auto) == rows(plain)

def test_auto_split_when_move_unavailable(mock_app, monkeypatch):
    real = monitoring_module._plan_options
    monkeypatch.setattr(monitoring_module, "_plan_options",
                        lambda *a: [o for o in real(*a) if o["option"] != "move"])
    deps, rid = high_replay(mock_app, auto_adjust=AA)
    esc, led = loan(deps)["monitoring"]["escalation"], loan(deps)["repayment"]
    assert (esc["stage2"]["status"], esc["stage2"]["reason"]) == ("skipped", "no_options")
    s3 = next(c for c in by_kind(deps, rid, "early_warning") if c["ref"] == f"{rid}-s3")
    assert (s3["script_id"], s3["status"]) == ("auto_split_notice", "sent")
    (hist,) = led["plan_history"]
    assert (hist["change_id"], hist["option"], hist["decided_by"]) == (f"ac-{rid}-s3", "split", "auto")
    assert [a["key"][-2:] for a in hist["after"]] == ["p1", "p2"]

def test_auto_adjust_deferred_notice_changes_nothing(mock_app):
    # test_deferred_stage_two_opens_no_offer와 같은 방식(2단계 날짜에 연락 7건을 미리 넣음)
    ...
    assert esc["stage2"]["status"] == "deferred" and esc["stage2"]["change_id"] is None
    assert f"ac-{rid}-s2" not in {h["change_id"] for h in led.get("plan_history") or ()}
    assert led.get("offer") is None

def test_auto_adjust_ambiguous_flow_skips_without_notice(mock_app):
    # Outbox 모드: replay 뒤 flow.json의 scheduled_item_key를 지우고 pump
    ...
    assert (esc["stage2"]["status"], esc["stage2"]["reason"]) == ("skipped", "ambiguous_scheduled_debit")
    assert f"{rid}-s2" not in {c["ref"] for c in by_kind(deps, rid, "early_warning")}
    assert not led.get("plan_history")

def test_auto_adjust_week_retry_applies_once(mock_app, monkeypatch):
    # test_usd_high_week_retry_does_not_duplicate_alert_or_outreach처럼 2단계 주차 저장을 한 번 실패시킨 뒤 재전달
    ...
    assert [h["change_id"] for h in led["plan_history"]].count(f"ac-{rid}-s2") == 1
    assert [c["ref"] for c in by_kind(deps, rid, "early_warning")].count(f"{rid}-s2") == 1
```

`...` 부분은 기존 테스트의 준비 코드를 그대로 따릅니다. `test_deferred_stage_two_opens_no_offer`, `test_stored_legacy_plan_fails_replay_before_publishing_a_doubled_cashflow`, `test_usd_high_week_retry_does_not_duplicate_alert_or_outreach`가 그 대상입니다.

`test_usd_gearstore_resolves_without_escalation`의 기대값은 `{"stage1": None, "stage2": None, "stage3": None}`으로 고칩니다.

- [ ] **Step 2: 실패 확인**

`.\.venv\Scripts\python -m pytest tests/orchestrator/test_monitoring_handlers.py -q -p no:warnings -k "auto_ or gearstore"`를 실행합니다.

기대 결과: FAIL(`auto_move_notice` 대신 `self_plan_offer`, 재생이 `awaiting_customer`)

- [ ] **Step 3: 구현**

위 Interfaces 블록과 순서대로 구현합니다.

- [ ] **Step 4: 통과 확인**

`.\.venv\Scripts\python -m pytest tests/orchestrator -q -p no:warnings`를 실행합니다.

기대 결과: PASS(비동의 기존 테스트 포함)

- [ ] **Step 5: 커밋**

`git commit -m "feat: auto-apply move/split for pre-consented loans"`

---

### Task 4: 고객 끄기 메시지와 주차 저장 보존

**Files:**
- Modify: `src/orchestrator/journey/models.py`(새 모델, `OFFICER_MESSAGE`)
- Modify: `src/orchestrator/journey/monitoring.py`(`handle_restructure_decision`, 새 `_withdraw_auto_adjust`, `process_week` 저장 직전)
- Test: `tests/orchestrator/test_monitoring_handlers.py`

**Interfaces:**
- Consumes: `auto_adjust_state` (Task 1), `high_replay(auto_adjust=)` (Task 3)
- Produces:
  - `AutoAdjustWithdraw`:
    - `model_config = ConfigDict(extra="forbid")`
    - `kind: Literal["auto_adjust_withdraw"]`
    - `loan_id: str = Field(pattern=LOAN_ID_PATTERN)`
    - `requested_by: str = Field(min_length=1, max_length=64)`
    - `OFFICER_MESSAGE` 유니온에 `Tag("auto_adjust_withdraw")`로 더합니다.
  - `_withdraw_auto_adjust(deps, msg: AutoAdjustWithdraw) -> bool`
    - `_decide_on_loan(deps, msg.loan_id, decide)`의 결과를 그대로 돌려줍니다.
    - `decide(loan)`의 반환값:
      - 상태가 `"on"`이면 `withdrawn_at=now`, `withdrawn_by=requested_by`를 쓰고 True
      - `"off"`면 None(재전달). `_decide_on_loan`은 False를 냅니다.
      - `"none"`이면 False
  - `_keep_stored_auto_adjust(deps, loan_id: str, loan: dict) -> None`
    - `process_week`의 `deps.store.upsert(LOANS, loan)` 바로 앞에서 부릅니다.
    - 저장소의 현재 문서에 `auto_adjust`가 있으면 그 값으로 덮어씁니다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def withdraw(deps):
    return plan_message(deps, "auto_adjust_withdraw", requested_by="borrower:seller-dailylook-01")

def test_withdraw_auto_adjust(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps, auto_adjust=AA)
    assert withdraw(deps) is True
    aa = loan(deps)["auto_adjust"]
    assert (aa["withdrawn_at"], aa["withdrawn_by"]) == (NOW.isoformat(), "borrower:seller-dailylook-01")
    assert withdraw(deps) is False   # 재전달

def test_withdraw_without_consent_is_dropped(mock_app):
    deps = make_deps(mock_app)
    approved_loan(deps)
    assert withdraw(deps) is False and loan(deps)["auto_adjust"] is None

def test_withdraw_during_week_is_kept_and_stage_two_offers_plan(mock_app, monkeypatch):
    real, done = monitoring_module._repayment_week, []
    def wrapped(deps, *a, **k):
        if not done:
            done.append(withdraw(deps))  # 1주차 처리 도중(읽은 뒤·저장 전)에 끄기가 들어온다
        return real(deps, *a, **k)
    monkeypatch.setattr(monitoring_module, "_repayment_week", wrapped)
    deps, rid = high_replay(mock_app, auto_adjust=AA)
    assert done == [True]
    doc = loan(deps)
    assert doc["auto_adjust"]["withdrawn_at"] == NOW.isoformat()
    assert doc["repayment"]["offer"]["offer_id"] == f"of-{rid}"       # 비동의 흐름
    assert doc["monitoring"]["status"] == "awaiting_customer"
```

`test_plan_messages_without_matching_offer_are_dropped`의 파라미터에 `{"kind": "auto_adjust_withdraw", "loan_id": LOAN, "requested_by": "b"}`를 추가합니다. 대출 없이 보내면 False여야 합니다.

- [ ] **Step 2: 실패 확인**

`.\.venv\Scripts\python -m pytest tests/orchestrator/test_monitoring_handlers.py -q -p no:warnings -k "withdraw or without_matching"`를 실행합니다.

기대 결과: FAIL(형식 오류로 False, 또는 `withdrawn_at`이 덮어써짐)

- [ ] **Step 3: 구현**

Interfaces 블록대로 구현합니다.

- [ ] **Step 4: 통과 확인**

`.\.venv\Scripts\python -m pytest tests/orchestrator -q -p no:warnings`를 실행합니다. 기대 결과: PASS

- [ ] **Step 5: 커밋**

`git commit -m "feat: let borrowers turn off auto-adjust"`

---

### Task 5: 고객 콘솔(신청 동의, 상환 플랜 화면, 끄기)

**Files:**
- Modify: `src/console/templates/apply.html`("Loan terms" 카드에 선택 체크박스 `name="auto_adjust"`)
- Modify: `src/console/app.py`(`start`, `apply_form` 맥락, 새 엔드포인트)
- Modify: `src/console/monitoring.py`(`borrower_plan`)
- Modify: `src/console/templates/borrower_plans.html`(새 `<section id="auto-adjust">`)
- Modify: `src/console/locales/ko/customer.json`
- Test: `tests/console/test_apply.py`, `tests/console/test_privacy.py`

**Interfaces:**
- Consumes: `AUTO_ADJUST_TERMS_VERSION`, `auto_adjust_state` (Task 1), `AutoAdjustWithdraw` (Task 4)
- Produces:
  - `start(form, source)`:
    - `auto_adjust_consent = source == "customer" and form.get("auto_adjust") == "on"`
    - False면 큐 본문에서 `auto_adjust_consent`를 뺍니다.
  - `borrower_plan(...)` 반환값에 두 키를 더합니다.
    - `"auto_adjust": {"state", "terms_version", "consented_at", "withdrawn_at"}`
    - `"auto_changes"`: `decided_by == "auto"`인 `plan_history` 항목. `_plan_view`처럼 `before`·`after`에 `label`을 붙입니다.
  - `POST /borrower/{applicant_id}/auto-adjust/withdraw`(폼 `loan_id`):
    - 다른 차주이거나 없는 대출이면 404입니다.
    - 상태가 `"on"`이 아니면 409입니다.
    - 성공하면 `queue_servicing(RESTRUCTURE_QUEUE, loan, AutoAdjustWithdraw(kind=..., loan_id=..., requested_by=f"borrower:{applicant_id}"[:64]))`를 보내고 `customer_sent(..., "plans", ...)`를 202로 돌려줍니다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# test_apply.py
def test_apply_page_has_optional_auto_adjust_checkbox(env):
    client, _, _ = env
    html = client.get("/apply?applicant_id=seller-dailylook-01", headers=CUSTOMER).text
    box = re.search(r'<input[^>]*name="auto_adjust"[^>]*>', html).group(0)
    assert 'type="checkbox"' in box and "required" not in box and "aa-v1" in html

def test_auto_adjust_is_sent_only_when_checked(env):
    client, _, queue = env
    apply(client)
    apply(client, auto_adjust="on")
    (_, plain), (_, opted) = queue.sent
    assert "auto_adjust_consent" not in plain and opted["auto_adjust_consent"] is True

# test_privacy.py
WITHDRAW = f"{BORROWER}/auto-adjust/withdraw"

def auto_section(page):
    start = page.index('id="auto-adjust"')
    return page[start:page.index("</section>", start)]

def idle_loan(aa):
    return plan_loan(offer_status="expired", change_status=None, holds=(), status="awaiting_resume") | {"auto_adjust": aa}

ON = {"consented": True, "terms_version": "aa-v1", "consented_at": "2026-09-01T00:00:00+00:00", "withdrawn_at": None}

def test_borrower_sees_auto_adjust_and_auto_changes(plan_env):
    loan = idle_loan(ON)
    loan["repayment"]["plan_history"] = [{"change_id": "ac-rp-1-s2", "option": "move", "applied_from": "2026-11-26",
        "before": [{"key": "i3", "due_on": "2026-11-30", "amount_cents": 177900}],
        "after": [{"key": "i3", "due_on": "2026-12-04", "amount_cents": 177900}],
        "officer_id": None, "decided_at": "x", "decided_by": "auto", "consent_terms_version": "aa-v1"}]
    client, _ = plan_env(loan)
    section = auto_section(client.get(PLANS, headers=CUSTOMER).text)
    for s in ("aa-v1", "3회차", "2026-11-30", "2026-12-04", f'action="{WITHDRAW}"'):
        assert s in section, s

def test_borrower_withdraw_queues_message(plan_env):
    client, queue = plan_env(idle_loan(ON))
    resp = post(client, CUSTOMER, WITHDRAW, f"{BORROWER}/consents", loan_id="app-1")
    assert resp.status_code == 202
    assert queue.sent == [("restructure-decisions", {"kind": "auto_adjust_withdraw", "loan_id": "app-1",
                                                     "requested_by": "borrower:seller-dailylook-01", **USD})]

@pytest.mark.parametrize("aa", [None, ON | {"withdrawn_at": "2026-09-20T00:00:00+00:00"}])
def test_borrower_withdraw_when_not_on_is_409(plan_env, aa):
    client, queue = plan_env(idle_loan(aa))
    assert f'action="{WITHDRAW}"' not in client.get(PLANS, headers=CUSTOMER).text
    assert post(client, CUSTOMER, WITHDRAW, f"{BORROWER}/consents", loan_id="app-1").status_code == 409
    assert queue.sent == []

def test_borrower_cannot_withdraw_other_borrowers_loan(plan_env):
    client, queue = plan_env(idle_loan(ON) | {"applicant_id": "seller-knitroom-04"})
    assert post(client, CUSTOMER, WITHDRAW, f"{BORROWER}/consents", loan_id="app-1").status_code == 404
    assert queue.sent == []
```

- [ ] **Step 2: 실패 확인**

`.\.venv\Scripts\python -m pytest tests/console/test_apply.py tests/console/test_privacy.py -q -p no:warnings -k "auto_adjust or withdraw"`를 실행합니다. 기대 결과: FAIL

- [ ] **Step 3: 구현**

체크박스 문구에 넣을 내용은 스펙 §5.1을 따르고, 정확한 표현은 빌더가 정합니다.
- 조건: 높음 경보가 2주·3주 연속
- 할 일: 상환일을 최대 10일 미룸, 이미 미루지 않은 다음 회차를 반씩 15일 간격으로 나눔
- 매번 통지, 언제든 끄기(이후 단계부터), 선택 사항이라 신청과 무관함, 버전 `aa-v1`

화면 문구의 한국어 번역은 `customer.json`에 더합니다.

- [ ] **Step 4: 통과 확인**

`.\.venv\Scripts\python -m pytest tests/console -q -p no:warnings`를 실행합니다. 기대 결과: PASS(`test_i18n` 포함)

- [ ] **Step 5: 커밋**

`git commit -m "feat: customer console auto-adjust consent and turn-off"`

---

### Task 6: 심사역 콘솔 표시

**Files:**
- Modify: `src/console/monitoring.py`(`SCRIPT_LABELS`, `CONTACT_REASON_LABELS`, `_auto_contacts`, `loan_view` 반환)
- Modify: `src/console/templates/loan.html`(자동 안내 표, 변경 이력 마지막 열, 대출 요약)
- Modify: `src/console/locales/ko/monitoring.json`
- Test: `tests/console/test_monitoring_view.py`

**Interfaces:**
- Consumes: `auto_adjust_state` (Task 1). 자동 단계 기록 형식은 Task 3을 따릅니다.
- Produces:
  - `SCRIPT_LABELS`에 다음을 더합니다.
    - `"auto_move_notice": "Automatic due-date move notice"`
    - `"auto_split_notice": "Automatic installment split notice"`
  - `CONTACT_REASON_LABELS`에 다음을 더합니다.
    - `"already_moved": "Installment already moved"`
    - `"ambiguous_scheduled_debit": "Scheduled debit could not be identified"`
  - `_auto_contacts`:
    - `for stage in (1, 2, 3)`로 넓히고, 항목에 `"auto": bool(rec.get("auto"))`와 `"change_id"`를 더합니다.
    - 기본 script_id는 1단계 `balance_warning`, 2단계 `auto_move_notice`(auto) 또는 `self_plan_offer`, 3단계 `auto_split_notice`입니다.
  - `loan_view(...)["auto_adjust"] = auto_adjust_state(loan)`
  - `loan.html`:
    - 자동 적용 행에는 `_("Applied automatically (pre-consented, %(v)s)", v=...)`을 표시합니다.
    - 변경 이력 마지막 열은 `decided_by == "auto"`면 같은 문구, 아니면 `officer_id`입니다.
    - 요약에는 `_("Automatic schedule adjustment")`와 켜짐/꺼짐/없음을 표시합니다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_auto_contacts_include_stage_three_and_auto_flag(loan_with_ledger, alert_with_cause):
    mon = loan_with_ledger["monitoring"]
    aid = alert_with_cause["id"]
    mon["escalation"] = {
        "stage1": {"alert_id": aid, "on": "2026-09-20", "status": "sent", "reason": None},
        "stage2": {"alert_id": aid, "on": "2026-09-27", "status": "sent", "reason": None, "auto": True, "change_id": "ac-x-s2"},
        "stage3": {"alert_id": aid, "on": "2026-10-04", "status": "skipped", "reason": "already_moved", "auto": True, "change_id": None},
    }
    v = loan_view(loan_with_ledger, [alert_with_cause], None, KEY, restore=False, contacts=CONTACTS)
    stages = v["alerts"][0]["auto_contacts"]
    assert [(c["stage"], c["status"], c["auto"]) for c in stages] == [(1, "sent", False), (2, "sent", True), (3, "skipped", True)]
    assert (stages[1]["script_id"], stages[2]["script_id"]) == ("auto_move_notice", "auto_split_notice")

def test_loan_page_shows_auto_applied_history_and_consent(loan_with_ledger, alert_with_cause):
    aid = alert_with_cause["id"]
    loan_with_ledger["auto_adjust"] = {"consented": True, "terms_version": "aa-v1",
                                       "consented_at": "2026-09-01T00:00:00+00:00", "withdrawn_at": None}
    loan_with_ledger["monitoring"]["escalation"] = {
        "stage1": None,
        "stage2": {"alert_id": aid, "on": "2026-09-27", "status": "sent", "reason": None, "auto": True, "change_id": "ac-x-s2"},
        "stage3": {"alert_id": aid, "on": "2026-10-04", "status": "skipped", "reason": "already_moved", "auto": True, "change_id": None},
    }
    loan_with_ledger["repayment"]["plan_history"] = [{
        "change_id": "ac-x-s2", "option": "move", "applied_from": "2026-09-28",
        "before": [{"key": "i2", "due_on": "2026-10-01", "amount_cents": 100}],
        "after": [{"key": "i2", "due_on": "2026-10-05", "amount_cents": 100}],
        "officer_id": None, "decided_at": "2026-09-27T01:00:00+00:00", "decided_by": "auto", "consent_terms_version": "aa-v1"}]
    deps = ConsoleDeps(store=None, raw=FakeRaw(), queue=FakeQueue(), pseudonym_key=KEY, clock=lambda: NOW,
                       monitoring=FakeMonitoring([loan_with_ledger], [alert_with_cause], CONTACTS))
    client = TestClient(create_app(deps), follow_redirects=False, cookies={"ama_locale_v2": "ko"})
    html = client.get(f"/loans/{loan_with_ledger['id']}", headers=OFFICER).text
    for s in ("사전 동의에 따라 자동 적용", "aa-v1", "이미 미룬 회차", "상환일 자동 이동 안내", "자동 일정 조정"):
        assert s in html, s
```

확인할 한국어 문자열은 Step 3의 번역과 맞춥니다. 번역을 다르게 정했다면 테스트도 같이 고칩니다.
- "Applied automatically (pre-consented, %(v)s)" → "사전 동의에 따라 자동 적용(%(v)s)"
- "Installment already moved" → "이미 미룬 회차"
- "Automatic due-date move notice" → "상환일 자동 이동 안내"
- "Automatic schedule adjustment" → "자동 일정 조정"

`FakeMonitoring`이 세 번째 인자로 contacts를 받는지 확인하고, 받지 않으면 기존 `client` 픽스처 방식을 따릅니다.

- [ ] **Step 2: 실패 확인**

`.\.venv\Scripts\python -m pytest tests/console/test_monitoring_view.py -q -p no:warnings -k "auto"`를 실행합니다. 기대 결과: FAIL

- [ ] **Step 3: 구현**

Interfaces 블록대로 구현하고 `monitoring.json`에 번역을 더합니다.

- [ ] **Step 4: 통과 확인**

`.\.venv\Scripts\python -m pytest tests/console -q -p no:warnings`를 실행합니다. 기대 결과: PASS

- [ ] **Step 5: 커밋**

`git commit -m "feat: show auto-applied plan changes to officers"`

---

### Task 7: 문서 갱신과 전체 검증

**Files:**
- Modify: `docs/agents.md`
  - 147행 "1·2단계 자동 대응"
  - 154\~161행 "단계별 자동 대응" 표에 3단계 행과 동의 분기를 더합니다.
  - 162행 "L4 범위"
  - 163행 자동 발송 시각의 "1·2단계"는 "1\~3단계"로 고칩니다.
  - 179행에 "동의한 대출은 2단계에서 멈추지 않음"을 더합니다.
- Modify: `docs/adr/ADR-013-agent-autonomy-mapping.md`
  - 24행 Early-Warning 행: "사전 동의 대출은 자동, 그 밖의 일정 변경은 심사역 승인"
  - 2026-12-03 개정 절
- Modify: `docs/limitations.md`
  - 80·81행: 3단계, `already_moved`
  - 새 항목: 데모 체크박스 동의이며 실제 약정서가 아님, 다시 켜기 없음, 되돌리기 없음, 이동한 회차는 나누지 않으므로 2단계 이동이 적용된 대출은 3단계를 건너뜀
- Modify: `docs/superpowers/specs/2026-12-03-auto-plan-adjust-consent-design.md`
  - 상태를 "승인됨"으로 바꿉니다.

- [ ] **Step 1: 문서 수정**

markdown 범위의 물결표는 `\~`로, 표 안의 `|`는 `\|`로 씁니다.

- [ ] **Step 2: 전체 테스트**

`.\.venv\Scripts\python -m pytest -q -p no:warnings`를 실행합니다. 기대 결과: 모두 PASS

평가 장면이 `next_stage`를 기본값으로 쓰므로 `tests/evals`도 바뀌지 않아야 합니다.

- [ ] **Step 3: 커밋**

`git commit -m "docs: document pre-consented auto plan adjustment"`
