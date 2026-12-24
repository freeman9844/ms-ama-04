# 가드레일 보강 1단계("막기") 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 리뷰 #1\~#5(콘솔 진입, 동의 종료와 승인 경합, 자동 조정 철회 경합, 규칙 무결성, 저장 오류 문자열)를 코드로 막고 라이브에 반영한다.

**Architecture:** 각 결함을 그 동작을 가진 모듈 안에서 고친다. 콘솔은 로그인 관문, 신청 여정은 순수 전이(`graph.py`)에 드라이버가 읽은 동의 상태를 이벤트로 실어 주고, 모니터링은 통지 직전 재확인, 규칙 저장소는 무결성 오류와 통신 장애를 나눈다. 오류 문자열은 공용 함수 하나로 만든다.

**Tech Stack:** Python 3.12, FastAPI, pydantic v2, pytest, Bicep 0.49(PSRule 펼치기), Azure Container Apps.

**Spec:** `docs/superpowers/specs/2026-12-24-guardrail-hardening-design.md` (§4 1단계, §8 내가 정한 것)

## Global Constraints

- 장표(YAML/PPTX), 데모 문서(`docs/demo/**`), Q&A 은행은 건드리지 않는다.
- 저장소 파일은 CRLF다. UTF-8(BOM 없음)로 쓰고 `\r\n`으로 맞춘 뒤 `git -c core.autocrlf=false commit`으로 커밋한다.
- 커밋 메시지 끝에 `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`와 `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`을 붙인다.
- 테스트 실행: `python -m pytest <경로> -q`(pythonpath는 `pyproject.toml`에 있다). infra 테스트는 `$env:RUN_INFRA_TESTS="1"`이 필요하다.
- 전체 회귀: `python -m pytest -q --ignore=tests/runtime/test_bus.py`. 알려진 로컬 환경 실패(servicebus 런타임, `manual_search` 3건, `policy/test_app` 1건)는 제외하고 본다.
- 마크다운 표 안의 `|`는 `\|`, 범위 물결은 `\~`로 쓴다.
- 반목표(spec §2): 라이브 콘솔 로그인(IP 필터+비밀번호 설정됨), 대표 셀러 3건 e2e, 규칙 저장소 일시 통신 장애 한 번의 즉시 503, Foundry 권한 변경은 모두 실패로 본다.
- 문서는 바뀐 동작에 직접 걸린 줄만 고친다.

## Review Focus

1. **결정 경로의 동의 문서 없음:** 심사역 대기 신청인데 동의 문서가 지워졌거나 읽히지 않으면 결정을 반영하지 않아야 한다(fail-closed, `consent_missing`). 기존 드라이버 테스트 환경에 동의 문서가 없어 회귀가 날 수 있다 → Task 2 Step 6.
2. **대기 전(assemble·assess 중) 만료:** 보관된 철회(`run.pending_withdrawal`)가 사유를 잃으면 대기 진입 때 `consent_revoked`로 끝난다 → Task 2 `test_expiry_held_before_officer_keeps_reason`.
3. **사후 모니터링 동의 만료:** 승인된 대출의 동의 만료가 끝난 신청을 다시 건드리면 안 된다 → Task 2 `test_expiry_of_finished_journey_sends_nothing`.
4. **규칙 캐시 빠른 경로:** 통신 장애가 15분을 넘긴 뒤에도 `refresh_s` 안의 캐시 경로가 오래된 규칙을 돌려주면 안 된다 → Task 4 `test_stale_rules_expire_after_max_stale`.
5. **비밀번호 없는 콘솔의 고객 화면:** `/apply`·`/borrower`가 세션 없이 열리면 안 된다 → Task 1 `test_demo_login_without_password_is_closed`.

---

### Task 1: 콘솔 진입 fail-closed + 배포 차단

**Files:**
- Modify: `src/console/app.py:249-251, 318-326, 355-367, 375-416`
- Modify: `src/console/templates/login.html:17,20`
- Modify: `src/console/locales/ko/base.json`
- Modify: `infra/main.bicep:77-82, 186-187`, `infra/resources.bicep:875`
- Modify: `src/console/route_context.py:106` (주석)
- Test: `tests/console/test_app.py`, `tests/infra/test_console.py`
- Docs: `docs/adr/ADR-007-demo-auth-mode.md:12`, `docs/runbook/setup.md:99`, `docs/limitations.md:41`, `docs/security/threat-model.md`(S1, 77행 근처)

**Interfaces:**
- Produces: 콘솔 응답 규칙. 데모 로그인이 켜졌고(`login_on`) `deps.demo_password is None`이면 `/login` GET·POST와 세션이 필요한 모든 경로(viewer·decider·customer)가 503. `/healthz`는 그대로 200.

- [ ] **Step 1: 실패하는 콘솔 테스트를 쓴다**

`tests/console/test_app.py`:
- 모듈 상수 `DEMO_PW = secrets.token_urlsafe(16)`을 두고, `login_env` fixture의 `ConsoleDeps`에 `demo_password=DEMO_PW`를 넣는다. `login()` 헬퍼의 기본 비밀번호를 `"x"`에서 `DEMO_PW`로 바꾼다(467-581의 기존 테스트가 그대로 통과해야 한다).
- `test_demo_login_leaves_customer_and_health_open`을 `test_demo_login_guards_customer_and_leaves_health_open`으로 바꾼다: `/healthz` 200, 로그인 전 `/apply`는 `/login?next=` 리다이렉트, 로그인 뒤 `/apply` → `/borrower`.
- 새 테스트:

```python
def test_demo_login_without_password_is_closed(make_usd_doc, usd_raw, key):
    # 데모 로그인이 켜졌는데 비밀번호가 없으면 어떤 비밀번호로도 들어오지 못합니다.
    deps = ConsoleDeps(..., demo_principal=demo, demo_login=True)  # demo_password 없음
    client = TestClient(create_app(deps), follow_redirects=False, base_url="https://testserver",
                        cookies={"ama_locale_v2": "ko"})
    page = client.get("/login")
    assert page.status_code == 503 and "데모 비밀번호가 설정되지 않아" in page.text
    assert 'value="demo"' not in page.text
    assert client.post("/login", data={"username": "demo.officer", "password": "x", "next": "/"}).status_code == 503
    for path in ("/", "/apply", "/borrower", "/applications/app-1"):
        assert client.get(path).status_code == 503
    assert client.post("/apply", data={}).status_code == 503
    assert client.get("/healthz").status_code == 200
```

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/console/test_app.py -q -k "demo or login"`
Expected: `test_demo_login_without_password_is_closed`와 `test_demo_login_guards_customer...`가 FAIL(지금은 200·303).

- [ ] **Step 3: 콘솔을 고친다**

`app.py`:
- `login_closed = login_on and deps.demo_password is None`를 둔다.
- `require_demo_session`의 맨 앞: `login_closed`이면 `HTTPException(503, "demo password not configured")`.
- `customer()`: 조건을 `if login_on:`으로 바꿔 항상 `require_demo_session`을 부른다.
- `login_form`·`login_submit`: `login_closed`이면 `login_page(target, 503, error=_("Sign-in is unavailable because the demo password is not set."))`를 돌려주고 세션 쿠키를 심지 않는다(POST는 CSRF 확인보다 먼저).
- `login_submit`의 `password_ok = bool(password)` 분기를 지운다(비밀번호가 있을 때만 여기 온다).

`route_context.py:106` 주석을 "데모 로그인을 켜면 필수입니다. 없으면 콘솔이 로그인과 화면을 503으로 닫습니다"로 바꾼다. `login.html`: `password_required`가 거짓일 때의 `value="demo"` 미리 채우기와 `"A demo account is pre-filled."` 힌트를 지운다(이제 그 경우는 503 화면뿐이다). `base.json`에 `"Sign-in is unavailable because the demo password is not set.": "데모 비밀번호가 설정되지 않아 로그인할 수 없습니다. 운영자에게 문의하세요."`를 넣는다. 쓰지 않게 된 `"A demo account is pre-filled."` 번역은 `tests/console/test_i18n.py`가 미사용 키를 잡으면 함께 지운다.

- [ ] **Step 4: 콘솔 테스트 통과를 확인한다**

Run: `python -m pytest tests/console -q`
Expected: PASS(i18n·미리보기 테스트 포함). `consolepreview`는 `demo_login`을 켜지 않으므로 바뀌지 않는다.

- [ ] **Step 5: 실패하는 infra 테스트를 쓴다**

`tests/infra/test_console.py`:
- `test_console_easy_auth_can_be_switched_off_for_demo`와 `test_console_demo_role_reaches_the_container`의 데모 환경에 `"CONSOLE_DEMO_PASSWORD": secrets.token_hex(8)`를 더한다.
- `test_console_demo_password_is_container_secret`의 마지막 루프에서 `{"CONSOLE_AUTH_ENABLED": "false"}` 경우를 뺀다(이제 거부되는 조합이다).
- 새 테스트. conftest의 `_expand`는 실패 시 `pytest.fail`을 부르므로, `infra/tests/expand.ps1`을 직접 돌리는 작은 헬퍼로 종료 코드와 출력을 받는다.

```python
def test_demo_mode_without_password_is_rejected_at_deploy():
    proc = _expand_raw(INFRA / "main.bicepparam", {"CONSOLE_AUTH_ENABLED": "false", "OPERATOR_IP": "closed",
                                                     "CONSOLE_DEMO_PASSWORD": ""})
    assert proc.returncode != 0 and "CONSOLE_DEMO_PASSWORD" in proc.stdout + proc.stderr
```

- [ ] **Step 6: 실패를 확인한다**

Run: `$env:RUN_INFRA_TESTS="1"; python -m pytest tests/infra/test_console.py -q`
Expected: 새 테스트만 FAIL(지금은 펼치기가 성공한다).

- [ ] **Step 7: Bicep 가드를 넣는다**

`infra/main.bicep`:
```bicep
var consoleAuthChecked = (!consoleAuthEnabled && empty(consoleDemoPassword))
  ? fail('CONSOLE_AUTH_ENABLED=false requires CONSOLE_DEMO_PASSWORD (demo login without a password is not allowed).')
  : consoleAuthEnabled
```
모듈 인자 `consoleAuthEnabled: consoleAuthEnabled`(187행)를 `consoleAuthChecked`로 바꿔 가드가 반드시 평가되게 한다. azd 출력은 늘리지 않는다. `consoleDemoPassword` 설명과 `resources.bicep:875` 주석의 "비면 아무 비밀번호나 받습니다"를 "데모 모드(`consoleAuthEnabled=false`)에서는 필수입니다. 비면 배포가 실패합니다"로 고친다. (PSRule이 `fail()`을 평가해 이 조합에서 종료 코드 1, 비밀번호가 있으면 0을 내는 것을 2026-12-24에 임시 템플릿으로 확인했다.)

- [ ] **Step 8: infra 테스트와 lint를 확인한다**

Run: `$env:RUN_INFRA_TESTS="1"; python -m pytest tests/infra/test_console.py -q; az bicep lint --file infra/main.bicep`
Expected: PASS, lint 경고 없음(기존 경고 수 이하).

- [ ] **Step 9: 문서를 고친다**

ADR-007:12, `setup.md:99`, `limitations.md:41`, threat-model S1의 "값이 비면(비어 있으면) 아무 비밀번호나 통과/받는다"를 "데모 로그인을 켠 채 비밀번호가 비면 콘솔이 로그인과 모든 화면을 503으로 닫고, 배포도 실패한다(2026-12-24, 가드레일 보강 1단계)"로 바꾼다. ADR-007의 "값이 비어 있을 때만 로그인 화면을 거치지 않는다"도 함께 지운다.

- [ ] **Step 10: 커밋**

```powershell
git add src/console tests/console infra/main.bicep infra/resources.bicep tests/infra/test_console.py docs/adr/ADR-007-demo-auth-mode.md docs/runbook/setup.md docs/limitations.md docs/security/threat-model.md: close demo login when no password is set" -m "<trailers>"
```

---

### Task 2: 동의가 끝나면 심사역 대기 신청을 끝낸다

**Files:**
- Modify: `src/orchestrator/journey/consent_graph.py` (`_wait`, `_withdrawal`, 새 `consent_end_reason`)
- Modify: `src/orchestrator/journey/graph.py` (`Event`, `_withdraw`, `_hold_withdrawal`, `_on_officer`)
- Modify: `src/orchestrator/journey/driver.py` (`_apply`, `event_from_message`)
- Modify: `src/console/templates/detail.html:44`, `src/console/locales/ko/*.json`
- Test: `tests/orchestrator/test_consent_graph.py`, `tests/orchestrator/test_graph_officer.py`, `tests/orchestrator/test_driver.py`
- Docs: `docs/limitations.md:245`

**Interfaces:**
- Produces:
  - `WITHDRAWAL_REASONS = ("consent_revoked", "consent_expired", "consent_purpose_ended", "consent_missing")` (`graph.py`)
  - `Event.consent_ended: str | None = None` (`graph.py`, frozen dataclass에 필드 추가)
  - `consent_end_reason(consent: Mapping[str, Any] | None, now: datetime) -> str | None` (`consent_graph.py`)
  - 철회 봉투 본문: `{"kind": "withdrawn", "application_id", "consent_id", "requested_by", "reason"}`. MessageId는 그대로 `f"{application_id}:withdrawn:{consent_id}"`.
  - 신청 문서 `withdrawal = {"consent_id", "requested_by", "at", "reason"}`

- [ ] **Step 1: 만료 쪽 실패하는 테스트를 쓴다** (`test_consent_graph.py`)

- `test_expire_now_withdraws_running_journey_as_expired`: `Harness(bus=FakeBus())`, `application(h, "waiting", 1)`, `h.command("expire_now", requested_by="officer")`(페이로드에 `application_id` 없음) → 봉투 하나, `body == {"kind": "withdrawn", "application_id": "app-1", "consent_id": "c-1", "requested_by": "officer", "reason": "consent_expired"}`, MessageId `"app-1:withdrawn:c-1"`.
- `test_timer_expiry_withdraws_running_journey`: 대기 중 신청 + `expires_at`이 지난 시각의 `ConsentEvent("timer")` → 같은 본문, `requested_by == "system"`.
- `test_purpose_end_timer_does_not_withdraw`: `purposed=True` 수명주기의 기한 도래 → 철회 봉투 없음.
- `test_expiry_of_finished_journey_sends_nothing`: `application(h, "done", 1)` 뒤 `expire_now` → `bus.sent == []`, outbox 빔.
- 기존 철회 본문 단정(285-296, 486-500)에 `"reason": "consent_revoked"`를 더한다.

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/orchestrator/test_consent_graph.py -q`
Expected: 위 새 테스트와 수정한 단정 FAIL.

- [ ] **Step 3: `consent_graph.py`를 고친다**

`_withdrawal(doc, payload, by, reason: str = "consent_revoked")`. 신청 번호는 `payload.get("application_id")`, 없고 `reason == "consent_expired"`이면 `doc.get("application_id")`(동의 문서는 `consent.py:377`에서 신청 번호를 가진다). 철회의 기존 의미(페이로드에 신청 번호가 있어야 함)는 바꾸지 않는다. 본문에 `reason`을 넣는다. `_wait`에서 `action == "expire_now"`와 비목적 기한 도래(`"timer"` 분기)에 `_withdrawal(doc, payload, by, "consent_expired")`를 `_delete` 명령 앞에 넣는다. `purpose_end`에는 내지 않는다. 신청이 끝났으면 보내지 않는 기존 드라이버 규칙(`test_command_does_not_withdraw_finished_journey...`)을 그대로 따른다.

`consent_end_reason(consent, now)`:
- `None` → `"consent_missing"`
- `status in ENDED_CONSENT` → `f"consent_{status}"`
- `lifecycle.state in ("deleting", "deleted", "deletion_failed")` → `lifecycle.ended.action`을 `revoke→consent_revoked`, `purpose_end→consent_purpose_ended`, 그 밖(`expire_now`·`timer`·없음)→`consent_expired`로
- `expires_at <= now` → `"consent_expired"`
- 그 밖 → `None`

- [ ] **Step 4: 그래프·드라이버 쪽 실패하는 테스트를 쓴다**

`test_graph_officer.py`:
- `test_decision_after_consent_ended_withdraws_instead`: 심사역 대기 문서에 `Event("officer_decision", payload=<유효한 승인>, consent_ended="consent_revoked")` → `status == WITHDRAWN`, `officer_decision`이 없음, `decision_attempts[-1]["error"] == "consent_ended"`, `withdrawal["reason"] == "consent_revoked"`, `requested_by == "system"`, 명령 없음(목적 종료 명령 안 냄).
- `test_expiry_withdrawal_records_reason`: `Event("withdrawn", payload={"consent_id": <신청 동의>, "requested_by": "system", "reason": "consent_expired"})` → `withdrawal["reason"] == "consent_expired"`.
- `test_unknown_withdrawal_reason_defaults_to_revoked`: `reason: "bogus"` → `"consent_revoked"`.
- `test_expiry_held_before_officer_keeps_reason`: assess 단계에서 받은 만료 철회가 대기 진입 때 `reason == "consent_expired"`로 끝난다.
- 기존 철회 dict 단정(174-200)에 `"reason": "consent_revoked"`를 더한다.

`test_driver.py`:
- `test_decision_rejected_when_consent_revoked_but_event_not_arrived`: 대기 중 신청 + 동의 문서 `c-1`의 `status: "revoked"` → 콘솔 결정 메시지를 처리하면 신청이 `WITHDRAWN`, `withdrawal.reason == "consent_revoked"`.
- `test_decision_rejected_when_consent_expired`: 동의 `expires_at`이 드라이버 시계보다 이르면 `consent_expired`.
- `test_decision_applies_when_consent_active`: 살아 있는 동의면 기존처럼 승인된다(회귀).
- `test_withdrawn_message_carries_reason`: `event_from_message({"kind": "withdrawn", "application_id": "app-1", "consent_id": "c-1", "requested_by": "system", "reason": "consent_expired"})`의 페이로드에 `reason`이 있다.

- [ ] **Step 5: 그래프와 드라이버를 고친다**

- `graph.py`: `Event`에 `consent_ended`를 더한다. `_withdraw`는 `payload.get("reason")`이 `WITHDRAWAL_REASONS`에 있으면 그것을, 아니면 `"consent_revoked"`를 `withdrawal.reason`으로 남긴다. `_hold_withdrawal`은 페이로드의 `reason`을 함께 보관한다. `_on_officer`의 `officer_decision` 분기 맨 앞: `event.consent_ended`가 있으면 `_record_attempt(doc, payload, "consent_ended", now)` 뒤 `_withdraw(doc, {"consent_id": doc["consent"]["consent_id"], "requested_by": "system", "reason": event.consent_ended}, now)`.
- `driver.py`: `event_from_message`의 `withdrawn` 페이로드 키에 `"reason"`을 더한다. `_apply` 루프 안에서 `event.kind == "officer_decision"`이고 `base["run"]["phase"] == "officer"`이며 `base.get("consent")`가 있으면, `self.store.read(CONSENTS, cid, cid)`로 동의를 읽어 `consent_end_reason(consent, now)`를 계산하고 값이 있으면 `dataclasses.replace(event, consent_ended=...)`로 전이에 넘긴다. 저장 재시도마다 다시 읽는다.

- [ ] **Step 6: 테스트와 회귀를 확인한다**

Run: `python -m pytest tests/orchestrator -q`
Expected: PASS. 동의 문서 없이 결정을 보내던 기존 드라이버 테스트(예: `test_driver_logs_hide_consent_id_and_token`)가 `consent_missing`으로 바뀌어 실패하면, 그 테스트 환경에 살아 있는 동의 문서 `c-1`을 심는다. 판정을 느슨하게 바꾸지 않는다.

- [ ] **Step 7: 콘솔 표시와 한계 문서**

`detail.html:44`: `d.withdrawal.reason == "consent_expired"`이면 라벨을 `_("Consent expired")`, 아니면 기존 `_("Revoke consent")`. ko 번역 `"Consent expired": "동의 만료"`. `test_app.py`에 만료 철회 문서의 상세 화면이 "동의 만료"를 보이는 단정 하나를 더한다. `limitations.md:245`의 "만료는 신청을 끝내지 않는다" 서술을 고친 동작(만료도 `consent_expired`로 종료, 결정 시점 재확인)으로 바꾸고, 남는 틈(동의 확인과 신청 저장이 한 트랜잭션이 아니어서 확인 직후 수 밀리초 안에 끝난 동의는 승인이 저장될 수 있음)을 적는다.

Run: `python -m pytest tests/console/test_app.py tests/console/test_i18n.py -q` → PASS

- [ ] **Step 8: 커밋** (`fix(journey): end awaiting application on consent expiry and recheck consent at decision`)

---

### Task 3: 자동 조정 통지 직전에 끄기를 다시 본다

**Files:**
- Modify: `src/orchestrator/journey/monitoring_adjustments.py` (`_escalate` 20-90, `_auto_adjust` 104-160)
- Test: `tests/orchestrator/test_monitoring_handlers.py` (3790-3870 근처)
- Docs: `docs/limitations.md:106`

**Interfaces:**
- Produces: `_auto_adjust(...) -> bool`. 끄기가 확인돼 아무것도 하지 않았으면 `False`, 그 밖(적용·건너뜀 기록 포함)은 `True`.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
def test_withdraw_after_stage_two_decision_skips_auto_notice(mock_app, monkeypatch):
    real, done = monitoring_adjustments._stored_flow, []

    def flow(deps, consent_id):
        result = real(deps, consent_id)
        if not done:
            done.append(withdraw(deps))  # 자동 조정 계획 검증 중(단계 결정 뒤·통지 전)에 끄기가 저장된다
        return result

    monkeypatch.setattr(monitoring_adjustments, "_stored_flow", flow)
    deps, rid = high_replay(mock_app, auto_adjust=AA)
    doc = loan(deps); esc = doc["monitoring"]["escalation"]
    assert done == [True]
    assert f"ac-{rid}-s2" not in {h["change_id"] for h in doc["repayment"].get("plan_history") or ()}
    assert esc["stage2"]["status"] == "sent" and "auto" not in esc["stage2"]
    s2 = next(c for c in by_kind(deps, rid, "early_warning") if c["ref"] == f"{rid}-s2")
    assert s2["script_id"] == "self_plan_offer"
    assert doc["repayment"]["offer"]["offer_id"] == f"of-{rid}"
```
(`monitoring_adjustments._stored_flow`는 `_auto_adjust`의 계획 검증(149행)과 고객 플랜 선택(326행)에서만 불린다. 주차 판정은 `monitoring._stored_flow`를 따로 쓰므로 이 패치에 걸리지 않는다. 결과 단정은 기존 `test_withdraw_during_stage_two_week_investigation_is_honoured`와 같다.)

```python
def test_withdraw_before_stage_three_notice_records_skip(mock_app, monkeypatch):
    # test_auto_split_when_move_unavailable과 같은 준비(이동 옵션 없음 → 2단계 skipped, 3단계 자동 분할)
    ...  # 위와 같은 _stored_flow 래퍼. 2단계는 이동 옵션이 없어 계획 검증 전에 건너뛰므로 첫 호출이 3단계다
    assert (esc["stage3"]["status"], esc["stage3"]["reason"], esc["stage3"]["auto"], esc["stage3"]["change_id"]) == \
        ("skipped", "auto_adjust_withdrawn", True, None)
    assert f"{rid}-s3" not in {c["ref"] for c in by_kind(deps, rid, "early_warning")}
    assert not doc["repayment"].get("plan_history")
```

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/orchestrator/test_monitoring_handlers.py -q -k "withdraw"`
Expected: 두 새 테스트 FAIL(자동 통지가 나간다).

- [ ] **Step 3: 고친다**

`_auto_adjust`: `apply_plan` 검증이 끝난 뒤, `_stage_contact` 앞에서, 같은 ref(`f"{replay_id}-s{stage}"`, `by == "early_warning"`) 연락이 아직 없을 때만 `_keep_stored_auto_adjust(deps, loan_id, loan)`를 부르고 `auto_adjust_state(loan) != "on"`이면 기록 없이 `False`를 돌려준다. 이미 같은 ref 연락이 있으면(재시도) 다시 보지 않는다(고객이 받은 통지를 따른다). `_escalate`: `if _auto_adjust(...): return`. `False`일 때 3단계면 `escalation["stage3"] = {"alert_id": alert_id, "on": hi.isoformat(), "status": "skipped", "reason": "auto_adjust_withdrawn", "auto": True, "change_id": None}` 뒤 반환, 2단계면 아래 수동 경로(셀프 플랜 제안)로 이어진다.

- [ ] **Step 4: 통과와 회귀를 확인한다**

Run: `python -m pytest tests/orchestrator/test_monitoring_handlers.py tests/console -q`
Expected: PASS. 콘솔 알림 카드가 `skipped` 사유를 그대로 보이는지 기존 사유 표시 테스트가 있으면 `auto_adjust_withdrawn` 라벨(ko "자동 조정 철회")을 더한다. 없으면 템플릿은 건드리지 않는다.

- [ ] **Step 5: `limitations.md:106`에 규칙과 남는 틈을 적는다**

통지 직전 재확인, 통지가 나간 뒤의 끄기는 다음 단계부터, 남는 틈(재확인과 통지 발송 사이)을 적는다.

- [ ] **Step 6: 커밋** (`fix(monitoring): recheck auto-adjust withdrawal right before the notice`)

---

### Task 4: 규칙 저장소 무결성 fail-closed + 15분 마지막 정상값 + 경보

**Files:**
- Modify: `src/policy/store.py`, `src/policy/app.py`(`decide`), `src/policy/rules.py:183-184`(docstring), `src/policy/main.py:8`, `src/shared/contracts.py`(`UsdPolicyDecision`)
- Modify: `src/shared/ops_alerts.json`, `src/console/system_rules.py:128-133`, `src/console/locales/ko/system.json`
- Test: `tests/policy/test_store.py`, `tests/policy/test_app.py:186`, `tests/infra/test_ops_job.py:136`
- Docs: `docs/adr/ADR-003-deterministic-policy.md:65-67`, `docs/security/threat-model.md`(T6, 86행 근처), `docs/architecture.md:349` 근처 경보 표

**Interfaces:**
- Produces:
  - `class RulesIntegrityError(RulesUnavailable)`: 이미 있는 예외의 부모를 `RulesUnavailable`로 바꾼다. 콘솔(`RulesUnavailable`만 잡음)과 정책 앱 모두 503으로 이어진다.
  - `RuleStore.sha256_of(version: str) -> str | None`, `UsdPolicyDecision.rules_sha256: str | None`(Step 7).
  - `RuleStore(source, *, refresh_s: float = 60, max_stale_s: float = 900, clock=...)`. `store_from_env`가 `RULES_MAX_STALE_S`(기본 900)를 읽는다.
  - `_Current.ok_at: float`: 마지막으로 포인터·규칙을 정상으로 읽은 시각.
  - 로그: 이름 `policy.rules`, 메시지 정확히 `"rules_integrity_failed"`, extra `rules_version`·`expected`·`actual`.

- [ ] **Step 1: 실패하는 테스트를 쓴다** (`tests/policy/test_store.py`, 기존 `Clock`·`FakeSource` 사용)

- `test_pointer_to_tampered_version_is_rejected`(105)를 바꾼다: 캐시가 채워진 뒤 포인터가 본문 해시 불일치 버전을 가리키면 `current()`가 `RulesIntegrityError`를 낸다. 그다음 포인터를 정상 버전으로 되돌리면 다시 정상 규칙을 준다.
- `test_pointer_sha_mismatch_is_integrity_error`: 포인터의 `sha256` ≠ 카탈로그 → `RulesIntegrityError`. 이전 정상값을 돌려주지 않는다.
- `test_for_version_integrity_error_raises`: `for_version(<변조 버전>)` → `RulesIntegrityError`(이전에는 `None`). 모르는 버전은 여전히 `None`.
- `test_integrity_failure_logs_fixed_event(caplog)`: 레코드 하나의 `getMessage() == "rules_integrity_failed"`, `record.name == "policy.rules"`, `record.rules_version`·`record.expected`·`record.actual` 존재.
- `test_outage_keeps_last_good_for_fifteen_minutes`: 정상 로드 뒤 `source.fail = True`, 시계를 `refresh_s`씩 넘기며 899초까지 `current()`가 이전 규칙과 `status()["stale"] is True`.
- `test_stale_rules_expire_after_max_stale`: 같은 준비에서 마지막 정상 확인 뒤 901초면 `RulesUnavailable`. 바로 다음 호출(`refresh_s` 안)도 오래된 규칙을 주지 않는다. 통신이 돌아오면 다시 정상.
- `test_first_load_semantics_unchanged`: 포인터 없음 → `ValueError`, 첫 읽기 통신 실패 → `RulesUnavailable`(기존 동작 고정).
- `test_store_from_env_reads_max_stale`: `RULES_MAX_STALE_S=120` → `store.max_stale_s == 120`.

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/policy/test_store.py -q`
Expected: 새·수정 테스트 FAIL.

- [ ] **Step 3: `store.py`를 고친다**

- `_load`: 본문 해시 불일치면 `log.error("rules_integrity_failed", extra={"rules_version": version, "expected": expected, "actual": actual})` 뒤 `RulesIntegrityError`를 올린다.
- `_read_pointer`: `RulesIntegrityError`는 넓은 `except Exception`보다 먼저 다시 올린다. 포인터 sha 불일치도 같은 로그 뒤 `RulesIntegrityError`.
- `current`: `_read_pointer`가 `RulesIntegrityError`를 내면 잠금 안에서 `self._current.pop(product_version, None)` 뒤 다시 올린다.
- `_apply`: 성공하면 `ok_at=now`. 실패하고 이전 값이 있으면 `now - previous.ok_at > self.max_stale_s`일 때 `_current`에서 지우고 `RulesUnavailable`을 올린다. 아니면 지금처럼 `stale=True`, `ok_at`은 이전 값을 유지.
- `current`의 빠른 경로: `entry.stale`이고 `now - entry.ok_at > self.max_stale_s`면 캐시를 돌려주지 않고 갱신으로 간다(Review Focus 4).
- 모듈·`for_version` docstring과 `rules.py:183-184` docstring을 새 의미에 맞춘다.

- [ ] **Step 4: 저장소 테스트 통과와 소비자 회귀**

Run: `python -m pytest tests/policy tests/console -q`
Expected: PASS(알려진 `policy/test_app` 1건 제외). `src/agents/usd_monitoring.py:_monitor_specs`는 무결성 오류에서 `[]` 대신 예외로 주차 처리를 실패시킨다. 의도한 fail-closed이며 바꾸지 않는다.

- [ ] **Step 5: 경보를 더하는 실패 테스트를 고친다**

- `tests/infra/test_ops_job.py:136`의 `len(spec) == 4`를 `5`로.
- `tests/policy/test_app.py:186`의 `"policy.otel"`을 `"policy"`로. 정책 앱은 지금 `policy.otel` 로거만 내보내 `policy.rules` 로그가 App Insights에 가지 않는다. 경보가 동작하려면 `policy` 이름공간을 내보내야 한다.

Run: `python -m pytest tests/policy/test_app.py tests/console/test_system_rules.py tests/console/test_i18n.py -q`
Expected: FAIL(경보·로거 이름이 아직 없다).

- [ ] **Step 6: 경보를 더한다**

- `src/policy/main.py:8`: `otel.configure_monitor("policy", fastapi_auto=False)`.
- `ops_alerts.json`에 항목 추가: `name "alert-rules-integrity"`, `description "규칙 무결성 실패(해시 불일치) 이벤트 (15분)"`, `title "Rules integrity check failed (15 minutes)"`, `window "PT15M"`, `frequency "PT5M"`, `query "AppTraces | where Message == \"rules_integrity_failed\""`. 나머지 키는 `alert-policy-circuit-open`과 같게.
- `system_rules.ALERT_TARGET["alert-rules-integrity"] = "policy"`. `ko/system.json`에 `"Rules integrity check failed (15 minutes)": "규칙 무결성 실패(15분)"`.

Run: Step 5 명령 + `$env:RUN_INFRA_TESTS="1"; python -m pytest tests/infra/test_ops_job.py -q`
Expected: PASS.

- [ ] **Step 7: 판정 응답과 결정 기록에 규칙 해시를 싣는다** (spec §4.4 "결정 기록에 적용한 규칙 해시가 없으면 함께 남긴다". 지금은 `rules_version`만 남는다)

- `shared/contracts.UsdPolicyDecision`에 `rules_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")`를 더한다. 계약이 `extra="forbid"`라 선택 필드로 둬야 이전 결정 문서와 이전 정책 응답이 그대로 검증된다.
- `RuleStore.sha256_of(version: str) -> str | None`: `_loaded`에 있는 그 버전의 검증된 해시. 로드 전이면 `None`.
- `policy/app.py`의 `decide`: 응답에 `rules_sha256 = default_store().sha256_of(rules.version)`을 싣는다. 오케스트레이터 `adapters.py:166`이 응답을 계약으로 검증한 뒤 그대로 저장하므로 신청 문서의 판정 기록에 남는다.
- 테스트(`tests/policy/test_app.py`): `test_decision_carries_rules_sha256`. 판정 응답의 `rules_sha256 == rules_sha256(<동봉 usd-v2 yaml 바이트>)`. `tests/shared`(계약 테스트 파일): 해시 없는 이전 판정 dict가 그대로 검증되고, 64자리 hex가 아닌 값은 거부된다. 판정 dict 전체를 비교하는 기존 테스트가 깨지면 기대값에 필드를 더한다.

Run: `python -m pytest tests/policy tests/shared tests/orchestrator tests/console -q`
Expected: PASS.

- [ ] **Step 8: 문서**

- ADR-003:65-67, 위협 모델 T6: 무결성 오류 즉시 503(`rules_integrity_failed` 로그·`alert-rules-integrity` 경보), 통신 장애는 마지막 정상값 15분(`RULES_MAX_STALE_S`)이다. 판정 기록에 `rules_sha256`이 남는다.
- `architecture.md` 경보 표에 새 경보 행을 넣는다. (spec §4.4 문구는 계획서 커밋 때 이미 고쳤다.)

- [ ] **Step 9: 커밋** (`fix(policy): fail closed on rules integrity errors, cap stale rules at 15 minutes, record rules hash`)

---

### Task 5: 저장되는 오류 문자열에서 입력값을 뺀다

**Files:**
- Create: `src/shared/errors.py`
- Modify: `src/orchestrator/journey/activities.py:286,305,549`, `consent.py:47`, `driver.py:373-375`, `grievance.py:99`, `monitoring.py:324,494,839,851`, `src/agents/agent_session.py:79`
- Test: `tests/shared/test_errors.py`, `tests/orchestrator/test_driver.py`

**Interfaces:**
- Produces: `safe_error(e: BaseException, limit: int = 300) -> str` (`shared/errors.py`)
  - pydantic `ValidationError` → `f"ValidationError: {n}개 오류: " + ", ".join(f"{'.'.join(map(str, loc))}({type})")`를 `limit`로 자른다. `e.errors(include_input=False, include_url=False, include_context=False)`만 쓴다.
  - 그 밖 → `f"{type(e).__name__}: {e}"[:limit]`(지금 형식과 같아 `graph._STEP_ERROR` 파싱이 그대로 맞는다).

- [ ] **Step 1: 실패하는 테스트를 쓴다**

`tests/shared/test_errors.py`:
- `test_validation_error_omits_input_values`: `email: int` 같은 필드가 있는 작은 모델에 합성 값 `"kim.secret@example.com"`, `"010-1234-5678"`을 넣어 실패시킨 뒤 `safe_error(e)`에 두 값이 없고 `"ValidationError: 2개 오류: "`로 시작하며 `"email(int_parsing)"`을 담는다.
- `test_other_errors_keep_type_and_message`: `safe_error(ValueError("x" * 400)) == "ValueError: " + "x" * 288`.
- `test_limit_applies`: `safe_error(RuntimeError("abc"), limit=5) == "Runti"`.

`tests/orchestrator/test_driver.py`:
- `test_source_validation_failure_does_not_store_raw_values`: 원천 `profile.json`의 필드 하나에 형식이 틀린 합성 PII(`"kim.secret@example.com"`)를 넣어 `underwrite`가 검증에 실패하게 한 뒤, 저장된 신청 문서 JSON 전체(`json.dumps(doc)`)와 보낸 `step_failed` 메시지 본문에 그 값이 없다.

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/shared/test_errors.py tests/orchestrator/test_driver.py -q -k "error or raw_values"`
Expected: FAIL(모듈 없음, 원천 값이 저장됨).

- [ ] **Step 3: `safe_error`를 만들고 바꾼다**

나열한 자리의 `f"{type(e).__name__}: {e}"[:N]`를 `safe_error(e)`로 바꾼다(`consent.py:47`은 `limit=200`). `driver._failure`는 `safe_error(error)`를 돌려준다. 이미 걸러지는 `metering.py`(`safe_detail`), 단계 실패 문자열을 다시 쓰는 `graph.py`의 `str(error)`, 우리 도메인 예외 메시지인 `monitoring.py:578`·`monitoring_adjustments.py:329-331`·`consent_graph.py:310`은 바꾸지 않는다. 이미 저장된 문자열은 소급하지 않는다(spec §8-3).

- [ ] **Step 4: 통과와 회귀를 확인한다**

Run: `python -m pytest tests/shared tests/orchestrator tests/agents -q`
Expected: PASS.

- [ ] **Step 5: 커밋** (`fix(journey): strip input values from stored error strings`)

---

### Task 6: 전체 검증, PR, 라이브 배포

**Files:**
- Modify: `docs/runbook/deploy-history.md`

- [ ] **Step 1: 전체 회귀·lint**

Run:
```powershell
python -m pytest -q --ignore=tests/runtime/test_bus.py
$env:RUN_INFRA_TESTS="1"; python -m pytest tests/infra -q
python -m ruff check src tests
az bicep lint --file infra/main.bicep
```
Expected: 알려진 로컬 환경 실패 외 PASS, ruff 깨끗함.

- [ ] **Step 2: PR과 CI**

```powershell
$env:GH_TOKEN = gh auth token -u freeman9844
git -c credential.helper= -c "credential.helper=!gh auth git-credential" push -u origin guardrail-hardening-stage1
gh pr create -R freeman9844/ms-ama-04 --base main --title "가드레일 보강 1단계: 콘솔·동의 종료·자동 조정·규칙 무결성·오류 문자열" --body-file <본문>
gh pr checks <n> -R freeman9844/ms-ama-04 --watch --interval 30
gh pr merge <n> -R freeman9844/ms-ama-04 --squash --delete-branch
```
Expected: CI 통과 뒤 병합.

- [ ] **Step 3: 라이브 배포 전 사용자 확인**

공용 환경이므로 배포 직전에 사용자에게 확인받는다. 배포 전 `azd env get-value CONSOLE_DEMO_PASSWORD`가 비어 있지 않은지 본다(비면 새 Bicep 가드로 provision이 실패한다).

- [ ] **Step 4: 배포** (`docs/runbook/deploy.md` 공통 순서)

```powershell
python -m ops window open --acr
python -m ops deploy runtime --provision   # Bicep 가드·경보 규칙 반영, 워커(동의·여정) 함께 교체
python -m ops deploy console
python -m ops deploy policy                # 마지막: 새 응답 필드 rules_sha256을 받는 쪽(런타임·콘솔)이 먼저 올라가 있어야 한다
python -m ops window close
python -m ops smoke
```
Expected: provision 성공(가드 통과), smoke 전체 통과.

- [ ] **Step 5: 라이브 확인 4항목** (spec §4.6)

1. 콘솔 `/login`: 비밀번호로 로그인 성공, 틀린 비밀번호 422.
2. 대표 셀러 1건 신청 → `awaiting_officer` → 승인 → `approved`.
3. 다른 신청 1건을 `awaiting_officer`까지 보낸 뒤 그 동의에 `expire_now` → 신청 `withdrawn`, `withdrawal.reason == "consent_expired"`, 콘솔 상세 "동의 만료".
4. 정책 `/healthz`의 `rules_stale=false`, Azure Monitor에 `alert-rules-integrity` 규칙이 `Enabled`.

- [ ] **Step 6: 배포 기록**

`docs/runbook/deploy-history.md`에 PR 번호, 병합 커밋, 배포 대상, smoke 결과, 확인 4항목 결과를 기존 형식으로 적고 PR로 올려 병합한다(문서만이라 CI 통과 뒤 병합).
