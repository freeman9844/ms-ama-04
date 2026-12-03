# 사후 감시가 심사 동의를 재사용 — 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 사후 감시 재생이 새 동의를 만들지 않고, 심사 동의에 대해 Mock에서 범위를 좁힌 토큰을 다시 받아 쓰게 한다.

**Architecture:** Mock 동의 레지스트리가 동의 내용을 보관하고 `POST /consents/{id}/token`으로 같은 동의 ID·원래 만료·좁힌 범위의 토큰을 다시 서명한다. 오케스트레이터 `start_replay`는 `underwriting_consent_id`로 이 토큰을 받고 `monitoring.consent_id`에 심사 동의 ID를 넣는다. 사후 원천을 읽는 코드는 그대로다.

**Tech Stack:** Python 3, FastAPI(Mock), httpx(`HttpMockApi`), pydantic, Azure Blob SDK, pytest(`pythonpath = ["src", "src/orchestrator"]`).

**Spec:** `docs/superpowers/specs/2026-12-03-monitoring-reuses-underwriting-consent-design.md`

## Global Constraints

- 재발급 범위는 `USD_MONITORING_SCOPES = ("account", "pg", "marketplace")`(`src/orchestrator/journey/models.py:29`)다.
- 재발급 토큰은 원래 grant에서 `scopes`만 바꾼다. `consent_id`·`expires_at`·상품 메타는 원래 값을 그대로 쓴다.
- 오류 코드: 404 `unknown_consent`, 401 `revoked`, 401 `expired`, 403 `scope`, fault `unavailable`이면 503.
- 토큰을 Cosmos·Blob·Key Vault 어디에도 저장하지 않는다.
- 기존 `active`/`revoked` 블롭 형식과 `active()`·`revoke()` 동작은 바꾸지 않는다.
- 재생 오류 코드 `monitoring_consent_ended`는 그대로 쓰고, 새 코드는 `consent_reissue_unavailable`이다.
- 변경 전 대출을 위한 폴백(사후 감시 동의 새로 만들기)은 두지 않는다.
- `_settle_payoff`는 고치지 않는다(예전 대출의 `monitoring_consent_ids`도 계속 목적 종료).
- 이력 spec·plan 문서는 고치지 않는다.
- 테스트 실행: `python -m pytest <경로> -q`(저장소 루트).

## Review Focus

1. 재생을 여러 번 돌려도(멈춤 → 새 재생) `consents` 문서 수가 늘지 않아야 한다 → Task 3 `test_replay_reuses_underwriting_consent`.
2. 재발급 토큰으로 `tax` 원천을 읽으면 403이어야 한다(범위 축소가 실제로 적용됨) → Task 2 `test_reissued_token_cannot_read_tax`.
3. 우리 원장에서는 아직 `granted`인데 Mock에서 철회된 심사 동의로 재생하면 `stopped` + `monitoring_consent_ended` → Task 3 `test_replay_stops_when_provider_revoked_underwriting_consent`.
4. Mock이 일시적으로 503이면 재생은 `failed`로 남고 예외를 다시 던져 큐 재시도에 맡긴다(404와 달리) → Task 3 `test_replay_reissue_outage_is_retried`.
5. 형식이 틀린 동의 ID(예: `..%2Fx`, 대문자 hex)는 블롭을 읽지 않고 404 → Task 1 `test_blob_registry_get_rejects_malformed_id`, Task 2 `test_reissue_unknown_or_malformed_consent_404`.

---

### Task 1: Mock 레지스트리가 동의 내용을 보관

**Files:**
- Modify: `src/mockapis/consent.py:75-175`(`GrantAuthority`, `ConsentRegistry`, `BlobConsentRegistry`)
- Test: `tests/mockapis/test_consent.py`

**Interfaces:**
- Produces: `GrantAuthority.get(consent_id: str) -> ConsentGrant | None`(추상 메서드). `ConsentRegistry.get`은 이미 있다. `BlobConsentRegistry.get`은 형식이 틀린 ID와 없는 블롭이면 `None`, 그 밖의 읽기 실패면 `AuthorityUnavailable`.

- [ ] **Step 1: 실패하는 테스트 작성**

`tests/mockapis/test_consent.py`에 최소 가짜 컨테이너를 둔다: `upload_blob(name, data, overwrite)`(이미 있고 `overwrite=False`면 `azure.core.exceptions.ResourceExistsError`), `download_blob(name)`(없으면 `ResourceNotFoundError`, 있으면 `.readall()`가 bytes를 돌려주는 객체), `reads: list[str]`(읽은 이름 기록).

```python
def test_blob_registry_keeps_grant_for_get():
    c = FakeContainer()
    reg = BlobConsentRegistry(c)
    g = reg.grant("seller-x", [ConsentScope.ACCOUNT, ConsentScope.TAX], "p", timedelta(days=365), NOW, USD_V1)
    assert reg.get(g.consent_id) == g
    assert reg.active(g.consent_id) is True
    assert c.blobs[g.consent_id] == b"active"          # 상태 블롭 형식은 그대로
    assert set(c.blobs) == {g.consent_id, f"{g.consent_id}.grant"}

def test_blob_registry_get_unknown_returns_none():
    assert BlobConsentRegistry(FakeContainer()).get("0" * 32) is None

def test_blob_registry_get_rejects_malformed_id():
    c = FakeContainer()
    assert BlobConsentRegistry(c).get("../x") is None and BlobConsentRegistry(c).get("A" * 32) is None
    assert c.reads == []

def test_blob_registry_revoke_keeps_grant():
    reg = BlobConsentRegistry(FakeContainer())
    g = reg.grant("seller-x", [ConsentScope.ACCOUNT], "p", timedelta(days=30), NOW, USD_V1)
    assert reg.revoke(g.consent_id) is True
    assert reg.active(g.consent_id) is False and reg.get(g.consent_id) == g

def test_blob_registry_get_read_failure_is_unavailable():
    # download_blob이 RuntimeError를 내는 컨테이너
    with pytest.raises(AuthorityUnavailable):
        BlobConsentRegistry(BrokenContainer()).get("0" * 32)
```

`NOW`는 파일에 이미 있는 시각 상수를 쓰거나 KST aware datetime으로 둔다. `USD_V1`은 `shared.contracts`에서 가져온다.

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/mockapis/test_consent.py -q`
Expected: FAIL(`BlobConsentRegistry.get` 없음, `.grant` 블롭 없음)

- [ ] **Step 3: 구현**

- `GrantAuthority`에 `@abstractmethod def get(self, consent_id: str) -> ConsentGrant | None`.
- `BlobConsentRegistry.record`: 먼저 `f"{cid}.grant"`에 `grant.model_dump_json().encode()`를 `overwrite=False`로 쓰고, 그다음 기존대로 `cid`에 `b"active"`. 둘 다 `_write`를 거친다(실패하면 `AuthorityUnavailable`).
- `BlobConsentRegistry.get`: `_CONSENT_ID.fullmatch`가 아니면 `None`. `ResourceNotFoundError`면 `None`, 다른 예외면 `AuthorityUnavailable`. 내용은 `_GRANT.validate_json`으로 읽는다.
- 클래스 docstring을 "grant 내용(토큰 아님)과 상태 바이트를 저장한다"로 고친다.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/mockapis -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/mockapis/consent.py tests/mockapis/test_consent.py
git commit -m "feat(mockapis): keep consent grants for token reissue"
```

---

### Task 2: Mock 토큰 재발급 엔드포인트

**Files:**
- Modify: `src/mockapis/app.py`(모델 21-34행 근처, `create_consent` 107행 뒤)
- Modify: `docs/architecture.md:114`(Mock 엔드포인트 표), `docs/architecture.md:121`(제공기관 원장 설명)
- Test: `tests/mockapis/test_app.py`

**Interfaces:**
- Consumes: Task 1 `GrantAuthority.get`.
- Produces: `POST /consents/{consent_id}/token`, 본문 `{"scopes": [ConsentScope...]}`(extra 금지, 빈 목록 허용 → 403), 200 응답 `UsdConsentResponse`(`consent_id`, `token`, `expires_at`, USD_V1 메타).

- [ ] **Step 1: 실패하는 테스트 작성**

기존 헬퍼 `_consent(client, scopes, ttl_days)`와 `_auth`를 쓴다. 범위는 심사와 같게 `("account","tax","pg","marketplace")`, `ttl_days=365`.

```python
def _reissue(client, cid, scopes):
    return client.post(f"/consents/{cid}/token", json={"scopes": list(scopes)})

def test_reissue_narrows_scope_and_keeps_id_and_expiry(client):
    c = _consent(client, scopes=("account", "tax", "pg", "marketplace"), ttl_days=365)
    r = _reissue(client, c["consent_id"], ("account", "pg", "marketplace"))
    assert r.status_code == 200
    body = r.json()
    assert body["consent_id"] == c["consent_id"] and body["expires_at"] == c["expires_at"]
    assert body["token"] != c["token"]
    assert client.get("/mydata/profile", headers=_auth(body["token"])).status_code == 200

def test_reissued_token_cannot_read_tax(client):
    c = _consent(client, scopes=("account", "tax", "pg", "marketplace"), ttl_days=365)
    token = _reissue(client, c["consent_id"], ("account", "pg", "marketplace")).json()["token"]
    r = client.get("/tax/filings", headers=_auth(token))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "scope"

@pytest.mark.parametrize("scopes", [("account", "marketplace"), ()])
def test_reissue_wider_or_empty_scope_403(client, scopes):
    c = _consent(client, scopes=("account", "pg"))
    r = _reissue(client, c["consent_id"], scopes)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "scope"

def test_reissue_revoked_401(client):
    c = _consent(client)
    client.post(f"/consents/{c['consent_id']}/revoke")
    r = _reissue(client, c["consent_id"], ("account",))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "revoked"

def test_reissue_expired_401(client, clock):
    c = _consent(client, ttl_days=1)
    clock.now += timedelta(days=1)
    r = _reissue(client, c["consent_id"], ("account",))
    assert r.status_code == 401 and r.json()["detail"]["code"] == "expired"

@pytest.mark.parametrize("cid", ["0" * 32, "not-a-consent"])
def test_reissue_unknown_or_malformed_consent_404(client, cid):
    r = _reissue(client, cid, ("account",))
    assert r.status_code == 404 and r.json()["detail"]["code"] == "unknown_consent"

def test_reissue_unavailable_fault_503(clock, store):
    client = TestClient(create_app(store, SECRET, clock, fault="unavailable"))
    assert _reissue(client, "0" * 32, ("account",)).status_code == 503
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/mockapis/test_app.py -q -k reissue`
Expected: FAIL(404 Not Found — 경로 없음)

- [ ] **Step 3: 구현**

- `class UsdTokenRequest(BaseModel)`: `model_config = ConfigDict(extra="forbid")`, `scopes: list[ConsentScope]`.
- `@app.post("/consents/{consent_id}/token") def reissue_token(consent_id: str, req: UsdTokenRequest) -> UsdConsentResponse`. 검사 순서: `state["fault"] == "unavailable"` → 503 `unavailable`; `registry.get`이 `None`이거나 `UsdConsentGrant`가 아니면 → 404 `unknown_consent`; `not registry.active(...)` → 401 `revoked`; `clock() >= grant.expires_at` → 401 `expired`; 빈 범위이거나 `set(req.scopes) <= grant.scopes`가 아니면 → 403 `scope`. 통과하면 `grant.model_copy(update={"scopes": frozenset(req.scopes)})`에 `issue_token`으로 서명한다.
- `docs/architecture.md:114` 표 첫 칸에 `POST /consents/{id}/token`을 더하고 설명에 "같은 동의의 범위를 좁힌 토큰 재발급(사후 감시)"을 붙인다. 121행의 "동의 ID와 상태만 보관"을 "동의 ID별 상태와 동의 내용(범위·만료, 토큰 아님)을 보관한다. 동의 내용은 토큰 재발급에만 쓴다"로 고친다.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/mockapis -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/mockapis/app.py tests/mockapis/test_app.py docs/architecture.md
git commit -m "feat(mockapis): reissue narrowed tokens for an existing consent"
```

---

### Task 3: 재생이 심사 동의로 재발급한 토큰을 쓴다

**Files:**
- Modify: `src/orchestrator/journey/activities.py:88-95`(`MockApi` Protocol)
- Modify: `src/orchestrator/journey/adapters.py:58-95`(`HttpMockApi`)
- Modify: `src/orchestrator/journey/monitoring.py:205-322`(`start_replay`), import 블록(55-80행)
- Modify: `docs/AGENTS.md:186`, `docs/AGENTS.md:217`, `docs/adr/ADR-013-agent-autonomy-mapping.md:37`, `docs/architecture.md:228`
- Test: `tests/orchestrator/test_monitoring_handlers.py`

**Interfaces:**
- Consumes: Task 2 엔드포인트.
- Produces: `MockApi.reissue_token(self, consent_id: str, scopes: list[str]) -> dict[str, Any]`. `HttpMockApi` 구현은 `httpx.HTTPError` → `SourceError(None, 예외 이름)`, 상태 400 이상 → `SourceError(status, r.text[:200])`(`fetch`와 같은 규칙). 재생 오류 코드 `consent_reissue_unavailable`(Task 4가 라벨을 붙인다).

- [ ] **Step 1: 실패하는 테스트 작성**

`RecordingMock`(1181행 근처)의 `create_consent`·`consent_scopes`를 `reissue_token`·`token_scopes`로 바꾼다(호출을 기록하고 `inner.reissue_token`에 넘김). 2844행 단언은 `deps.mock.token_scopes[-1] == ["account", "pg", "marketplace"]`.

새 테스트(파일의 `approved_loan`, `replay`, `loan`, `settle_holds`, `raw_container`를 쓴다):

```python
def consent_ids(deps):
    return sorted(i for c, i in deps.store.docs if c == "consents")

def test_replay_reuses_underwriting_consent(mock_app):
    deps = make_deps(mock_app)          # dailylook: 8주차에 멈춘다
    uw = approved_loan(deps)["consent_id"]
    before = consent_ids(deps)
    first = replay(deps)["replay_id"]
    settle_holds(deps)
    replay(deps, action="stop", replay_id=first)
    replay(deps)
    doc = loan(deps)
    assert consent_ids(deps) == before
    assert doc["monitoring"]["consent_id"] == doc["underwriting_consent_id"] == uw
    assert "monitoring_consent_ids" not in doc
    assert deps.raw.get_json(raw_container(uw), "flow.json")

def test_replay_stops_when_provider_revoked_underwriting_consent(mock_app):
    deps = make_deps(mock_app)
    uw = approved_loan(deps, BAKERY)["consent_id"]
    assert deps.mock.revoke(uw) == "revoked"     # 우리 원장은 아직 granted
    assert replay(deps) is None
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["error"], mon["consent_id"]) == ("stopped", "monitoring_consent_ended", uw)

def test_replay_fails_without_retry_when_consent_cannot_be_reissued(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    before = consent_ids(deps)
    monkeypatch.setattr(deps.mock, "reissue_token",
                        lambda *a, **k: (_ for _ in ()).throw(SourceError(404, "unknown_consent")))
    assert replay(deps) is None
    mon = loan(deps)["monitoring"]
    assert (mon["status"], mon["error"]) == ("failed", "consent_reissue_unavailable")
    assert consent_ids(deps) == before

def test_replay_reissue_outage_is_retried(mock_app, monkeypatch):
    deps = make_deps(mock_app)
    approved_loan(deps, BAKERY)
    monkeypatch.setattr(deps.mock, "reissue_token",
                        lambda *a, **k: (_ for _ in ()).throw(SourceError(503, "unavailable")))
    with pytest.raises(SourceError):
        replay(deps)
    assert loan(deps)["monitoring"]["status"] == "failed"
```

`replay` 헬퍼는 `handle_replay`를 바로 부르므로 예외가 그대로 올라온다. `SourceError`는 `agents.data_assembly`에서 가져온다.

예전 대출(사후 감시 동의가 따로 있던 대출)을 흉내 내는 헬퍼를 둔다:

```python
def legacy_consent(deps, cid):
    """변경 전 재생이 만든 사후 감시 동의 문서를 흉내 낸다(심사 동의 문서를 복사)."""
```

심사 동의 문서를 읽어 `id`·`consent_id`·`raw_container`를 `cid` 기준으로 바꾸고 `purpose="Post-loan monitoring"`으로 upsert한다.

- [ ] **Step 2: 기존 테스트를 새 동작에 맞게 고친다**

| 위치 | 변경 |
|---|---|
| 1626 `test_repaid_replay_ends_both_consents_and_marks_loan` | 이름을 `test_repaid_replay_ends_underwriting_consent_and_marks_loan`으로. `{consent_id} == {uw}`, `len(sent) == 1`, `"monitoring_consent_ids" not in doc` |
| 1650 `test_settle_payoff_twice_sends_once` | `2` → `1`(두 곳) |
| 1665 `test_payoff_without_monitoring_consent_ids_uses_current` | 예전 대출로: `legacy_consent(deps, "legacy-mon")`, `doc["monitoring"]["consent_id"] = "legacy-mon"`, 목록 키 없음 → 보낸 ID가 `[uw, "legacy-mon"]` |
| 1678 `test_payoff_ends_earlier_replays_consents_and_survives_one_send_failure` | 재생 한 번 뒤 `legacy_consent`로 `legacy-1`·`legacy-2`를 만들고 `monitoring_consent_ids = ["legacy-1", "legacy-2"]`, `monitoring.consent_id = "legacy-2"`. `legacy-1` 전송이 실패하면 보낸 ID는 `[uw, "legacy-2"]` |
| 1705 `test_redelivered_final_week_settles_payoff_once` | `2` → `1`, `4` → `2` |
| 1737, 1748 | `len(purpose_ends(deps)) == 1` |
| 1757 `test_repaid_loan_rejects_new_replay` | `monitoring_consent_ids` 비교를 빼고 `"monitoring_consent_ids" not in after` |
| 1770 `test_new_replay_rebuilds_the_ledger` | 목록 단언을 `doc["monitoring"]["consent_id"] == doc["underwriting_consent_id"]`로 |
| 1905 `test_resume_after_monitoring_consent_ended_stops_with_reason` | 예전 대출로: `legacy_consent(deps, "legacy-mon")`(상태 `ended`)와 `monitoring.consent_id = "legacy-mon"`. "사후 동의가 끝나" 단언은 그대로 |

위 표에 없는 실패는 "사후 감시 동의가 심사 동의와 다른 ID"라는 전제에서 나온 단언만 고친다. 같은 ID면 의미가 없는 파라미터 케이스(예: 2350행 `change="monitoring"`)는 `legacy_consent`로 예전 대출을 만들어 유지한다. 제품 코드를 테스트에 맞춰 바꾸지 않는다.

- [ ] **Step 3: 실패 확인**

Run: `python -m pytest tests/orchestrator/test_monitoring_handlers.py -q`
Expected: 새 테스트와 고친 테스트가 FAIL(`reissue_token` 없음, 동의가 아직 2개)

- [ ] **Step 4: 구현**

- `MockApi` Protocol과 `HttpMockApi`에 `reissue_token`(Interfaces 참고). 경로는 `/consents/{consent_id}/token`, 본문 `{"scopes": scopes}`.
- `start_replay`:
  - `consent_id = loan["underwriting_consent_id"]`를 `try` **앞**에 둔다(`except ConsentEnded`가 늘 이 값을 쓴다).
  - `create_consent`, `monitoring_consent_ids` 추가, `schedule_lifecycle` 블록을 없애고 `grant = deps.mock.reissue_token(consent_id, list(USD_MONITORING_SCOPES))`로 바꾼다. `is_usd(grant)` 검사는 남긴다(메시지는 `"Reissued consent product mismatch"`).
  - `SourceError`를 잡아 `status == 401`이면 `ConsentEnded`로 바꿔 기존 `stopped` 경로를 타게 하고, `status == 404`이면 `status="failed"`, `error="consent_reissue_unavailable"`을 쓰고 `None`을 돌려준다(**다시 던지지 않는다** — 재시도해도 결과가 같다). 그 밖의 상태·네트워크 오류는 기존 `except Exception` 경로(실패 기록 후 재발생)로 둔다.
  - 더 이상 쓰지 않는 import(`CONSENT_TTL_DAYS`, `schedule_lifecycle`, `require_product` 결과 변수)를 정리한다. 상품 확인이 필요하면 `require_product(loan)` 호출만 남긴다.
  - 선점 주석의 "선점에 진 쪽은 동의를 만들지 않고"를 "토큰을 받지 않고"로 고친다. 모듈 docstring 3행의 "모니터링 동의·흐름 수집"을 "심사 동의 토큰 재발급·흐름 수집"으로 고친다.
- `_resume_blocker`·`_settle_payoff`는 고치지 않는다(새 대출은 같은 ID라 중복 검사일 뿐이고, 예전 대출에는 지금 동작이 필요하다).
- 문서:
  - `docs/AGENTS.md:186`: "심사·사후 감시 동의 기간은 365일" → "동의 기간은 365일", `loan_repaid` 대상은 "심사 동의(2026-12-03 이전 대출은 그 대출의 사후 감시 동의 전부도)". 사후 재생은 새 동의를 만들지 않고 심사 동의로 범위(`account`·`pg`·`marketplace`)를 좁힌 토큰을 Mock에서 다시 받는다는 한 문장과, 재발급 404면 `consent_reissue_unavailable`로 실패하고 새로 신청해야 한다는 한 문장을 더한다.
  - `docs/AGENTS.md:217`: "모니터링 동의의 사후 흐름" → "심사 동의 컨테이너의 사후 흐름(`flow.json`)".
  - `docs/adr/ADR-013-agent-autonomy-mapping.md:37`: 대상 칸을 "심사 동의(2026-12-03 이전 대출은 남은 사후 감시 동의도)".
  - `docs/architecture.md:228`: 동의 수명주기 설명 앞에 "사후 재생은 새 동의를 만들지 않고 심사 동의로 재발급한 좁은 범위 토큰을 쓰므로 사후 원천도 심사 동의 컨테이너에 저장되고 같은 수명주기로 지워진다(2026-12-03)"를 넣는다.

- [ ] **Step 5: 통과 확인**

Run: `python -m pytest tests/orchestrator -q`
Expected: PASS

- [ ] **Step 6: 커밋**

```bash
git add src/orchestrator/journey tests/orchestrator docs/AGENTS.md docs/adr/ADR-013-agent-autonomy-mapping.md docs/architecture.md
git commit -m "feat(monitoring): reuse the underwriting consent for post-loan replay"
```

---

### Task 4: 콘솔 재생 오류 라벨

**Files:**
- Modify: `src/console/monitoring.py`(라벨 딕셔너리 영역, `MONITORING_FILTERS`)
- Modify: `src/console/templates/loan.html:220`
- Modify: `src/console/locales/ko/monitoring.json`
- Test: `tests/console/test_monitoring.py`

**Interfaces:**
- Consumes: Task 3 오류 코드 `consent_reissue_unavailable`, 기존 `monitoring_consent_ended`.
- Produces: `REPLAY_ERROR_LABELS: dict[str, str]`와 템플릿 필터 `replay_error_label`(없는 값은 원문 그대로 — 예외 문자열 오류가 그대로 보인다).

- [ ] **Step 1: 실패하는 테스트 작성**

`held_loan(status)`(288행)로 만든 대출 문서를 `setup(loan=...)`으로 넣는다.

```python
@pytest.mark.parametrize("code, text", [
    ("consent_reissue_unavailable", "이 신청의 동의로는 재생할 수 없습니다. 새로 신청해 주세요."),
    ("monitoring_consent_ended", "동의가 끝나 재생을 멈췄습니다."),
])
def test_replay_error_code_shows_label(setup, code, text):
    doc = held_loan("failed" if code == "consent_reissue_unavailable" else "stopped")
    doc["monitoring"]["error"] = code
    client, *_ = setup(loan=doc)
    page = client.get("/loans/app-1", headers=OFFICER).text
    assert text in page and code not in page
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/console/test_monitoring.py -q -k replay_error_code`
Expected: FAIL(오류 코드가 그대로 보임)

- [ ] **Step 3: 구현**

- `REPLAY_ERROR_LABELS = {"monitoring_consent_ended": "Replay stopped because the consent ended.", "consent_reissue_unavailable": "This application's consent cannot be used for a replay. Please apply again."}`, `MONITORING_FILTERS["replay_error_label"] = REPLAY_ERROR_LABELS`.
- `loan.html:220`의 `{{ m.error }}` → `{{ m.error|replay_error_label }}`.
- `locales/ko/monitoring.json`에 두 영어 문구의 한국어(위 테스트의 문장)를 더한다. `test_every_label_has_korean`이 빠진 번역을 잡는다.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/console -q`
Expected: PASS(`test_i18n.py` 포함)

- [ ] **Step 5: 커밋**

```bash
git add src/console tests/console
git commit -m "feat(console): label replay consent errors"
```

---

### 마무리

- [ ] `python -m pytest -q` 전체 통과 확인.
- [ ] `git --no-pager diff 593c640 --stat`으로 범위 밖 변경이 없는지 확인.
