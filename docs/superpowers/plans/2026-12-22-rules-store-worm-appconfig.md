# 신용 규칙 저장소 분리(Blob WORM + App Configuration) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 정책 규칙을 이미지에서 꺼내 Blob(WORM)에 게시하고, App Configuration 포인터로 현행 버전을 바꾸며, 규칙 파생 값(콘솔 신호등·평가 버전·조기경보 하한)이 모두 판정의 `rules_version`을 따르게 한다.

**Architecture:** `policy/store.py`의 `RuleStore`가 동봉(YAML) 또는 Azure(App Configuration 포인터 + Blob 본문, sha256 대조) 소스를 감싸 60초 주기 갱신·마지막 정상값 유지·최초 실패 시 `RulesUnavailable`을 제공한다. 기존 `policy.rules` 공개 API는 이름을 유지한 채 스토어에 위임한다. 게시는 전용 `job-rules`(ID `id-rules`)가 자기 이미지에 동봉된 YAML만 올린다.

**Tech Stack:** Python 3.12, FastAPI, pydantic v2, `azure-storage-blob==12.31.1`, `azure-appconfiguration==1.10.1`, `azure-identity`, Bicep(azd), pytest, PSRule 전개 테스트.

**Spec:** `docs/superpowers/specs/2026-12-22-rules-store-worm-appconfig-design.md`

## Global Constraints

- 환경 변수: `RULES_APPCONFIG_ENDPOINT`, `RULES_BLOB_CONTAINER_URL`, `RULES_REFRESH_S`(기본 `60`), `AZURE_CLIENT_ID`. 둘 다 없으면 동봉 모드, 하나만 있으면 시작 시 `ValueError`.
- App Configuration 키(라벨 없음, content type `application/json`): `policy:ruleset:<version>` = `{"sha256","published_at","source_image"}`, `policy:current:<product_version>` = `{"rules_version","sha256"}`.
- Blob: 계정 `strul${sfx}`, 컨테이너 `rulesets`, 블롭 이름 `<version>.yaml`, 내용은 저장소 YAML 바이트 그대로, 메타데이터 `sha256`·`source_image`.
- WORM: 컨테이너 수준 시간 기반 보존 unlocked, `rulesRetentionDays` 기본 `1825`, `allowProtectedAppendWrites: false`. locked 전환은 runbook 명령만.
- App Configuration: `appcs-${sfx}`, Developer SKU, `disableLocalAuth: true`, `publicNetworkAccess: 'Disabled'`, PE groupId `configurationStores`, DNS `privatelink.azconfig.io`, Audit 진단 → Log Analytics, soft delete/purge 없음.
- 역할 GUID: Blob Reader `2a2b9908-6ea1-4ae2-8e65-a410df84e7d1`, Blob Contributor `ba92f5b4-2d11-453d-a403-e96b0029c9fe`, App Config Data Reader `516239f1-63e1-4d78-a4de-a74fb236a071`, App Config Data Owner `5ae67dd6-50cb-40e7-96ff-dc2bfa4b606b`.
- 읽기: `id-apps`(ca-policy), `id-console`, `id-eval`. 쓰기: `id-rules`만. `id-ops`·워커·운영자 권한 없음(기존 `id-ops` 최소 권한 테스트 불변).
- 정책 API: 규칙 못 읽음 → 503 `{"code":"rules_unavailable"}`; 포인터 없는 상품 → 400 `unsupported_product_version`(기존); `/healthz`는 항상 200 `{"status":"ok","rules_version":str|None,"rules_source":"bundled"|"azure","rules_stale":bool}`.
- 계약: `UsdRulesVersion` 패턴 `^usd-v\d+$`. `monitor_basis` 기본값 `()`라 옛 판정도 검증 통과.
- `monitor` 값(그대로 이동): S003 `recon_ratio`/`pg_reconciliation_ratio`/0.95, S005 `recon_ratio`/`pg_reconciliation_ratio`/0.90, S004 `orders_vs_prior_year`/None/0.75. usd-v1에는 추가하지 않는다.
- 게시 Job 결과 로그 접두사 `RULESRESULT `. `OPS_TASK` 값: `rules-publish`, `rules-status`(없으면 기존 부하 실행).
- teardown 후 `RULES_STORE_ENABLED=false`. azd env 기본값 `false`.
- 그대로 둘 것: `evals/suites/officer_chat.py`·`consolepreview`의 `usd-v2` 예시 문자열, 운영 휴리스틱(`RECONCILIATION_WARN`, `THRESHOLD`, `EXPLAIN_*`, `ORDERS_DIP_RATIO`).
- 문서·커밋·사용자 응답은 한국어. 커밋은 파일 + `git commit -F`, 트레일러 2줄 포함. `ama-origin.md`, `ama-rubric-01.md`, `checklist01*.md`, `memory261105.md`는 커밋 금지.
- 테스트는 대상 지정 실행: `.venv\Scripts\python.exe -m pytest <targets> -q -p no:warnings`(전체 스위트는 로컬에서 멈춤, CI에 맡김).

## Review Focus

1. **갱신 중 저장소 장애**: 포인터를 이미 한 번 읽은 뒤 App Configuration·Blob이 실패하면 판정은 마지막 정상 규칙으로 계속되고 `rules_stale=true`가 된다 → Task 3 `test_refresh_failure_keeps_last_good_and_marks_stale`.
2. **포인터가 카탈로그에 없거나 해시가 다른 버전을 가리킴**: 새 포인터를 채택하지 않고 이전 정상 포인터를 유지(최초면 `RulesUnavailable`) → Task 3 `test_pointer_to_tampered_version_is_rejected`.
3. **환경 변수 반쪽 설정**: 엔드포인트 하나만 있으면 동봉 모드로 조용히 넘어가지 않고 `ValueError` → Task 3 `test_half_configured_env_raises`.
4. **`monitor_basis`가 없는 옛 판정**: 조기경보 등록 시 `rules_for_version(rules_version)`의 `monitor`로 같은 하한(0.95/0.90/0.75)을 만든다 → Task 5 `test_approval_basis_falls_back_to_rules_version`.
5. **이미 게시된 버전의 다른 내용 재게시**: 같은 이름 Blob이 다른 해시면 Job이 실패하고 포인터를 바꾸지 않는다 → Task 8 `test_publish_conflicting_blob_fails_without_pointer_change`.

---

### Task 1: 계약 — 규칙 버전 패턴과 `monitor_basis`

**Files:**
- Modify: `src/shared/contracts.py:31,185-197`
- Modify: `src/policy/rules.py:127-150`(`get_args(UsdRulesVersion)` 사용처 — 패턴화로 바로 깨지므로 여기서 고친다)
- Test: `tests/shared/test_contracts.py`, `tests/policy/test_usd_rules.py:30`

**Interfaces:**
- Produces: `UsdRulesVersion = Annotated[str, StringConstraints(pattern=r"^usd-v\d+$")]`; `MonitorMetric = Literal["recon_ratio", "orders_vs_prior_year"]`; `class MonitorBasis(BaseModel)`(frozen) 필드 `code: str`, `metric: MonitorMetric`, `feature: str | None = None`, `floor: float`; `UsdPolicyDecision.monitor_basis: tuple[MonitorBasis, ...] = ()`; `rules.bundled_versions() -> tuple[str, ...]`(rulesets 디렉터리 `usd-v*.yaml` 정렬, `_rulesets()`가 순회); `rules.is_usd_rules(v)`는 패턴 매치; `load_rules(v)`는 패턴 불일치 `ValueError`, 파일 없음 `FileNotFoundError`.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_usd_rules_version_is_a_pattern(usd_decision_payload):
    for ok in ("usd-v1", "usd-v2", "usd-v3", "usd-v12"):
        assert UsdPolicyDecision.model_validate({**usd_decision_payload, "rules_version": ok}).rules_version == ok
    for bad in ("v4", "2026.11-v4", "usd-v", "USD-v3"):
        with pytest.raises(ValidationError):
            UsdPolicyDecision.model_validate({**usd_decision_payload, "rules_version": bad})

def test_monitor_basis_defaults_empty_and_round_trips(usd_decision_payload):
    assert UsdPolicyDecision.model_validate(usd_decision_payload).monitor_basis == ()
    basis = {"code": "S003", "metric": "recon_ratio", "feature": "pg_reconciliation_ratio", "floor": 0.95}
    d = UsdPolicyDecision.model_validate({**usd_decision_payload, "monitor_basis": [basis]})
    assert d.model_dump(mode="json")["monitor_basis"] == [basis]
```

`usd_decision_payload`는 같은 파일의 기존 판정 예시가 있으면 그것을, 없으면 `evaluate(features, load_rules("usd-v2"))`의 `model_dump(mode="json")`로 만든 로컬 fixture다. `tests/policy/test_usd_rules.py`에 `assert is_usd_rules("usd-v9") and not is_usd_rules("2026.11-v4") and not is_usd_rules(None)`를 더하고, `:30`(glob = 버전 집합)은 `bundled_versions()` 기준으로 바꾼다.

- [ ] **Step 2: 실패 확인** — `.venv\Scripts\python.exe -m pytest tests/shared/test_contracts.py tests/policy/test_usd_rules.py -q` → `usd-v3` 거부 / `monitor_basis`·`bundled_versions` 없음으로 FAIL

- [ ] **Step 3: 구현** — 위 Interfaces 그대로. `StringConstraints`는 pydantic에서 import.
- [ ] **Step 4: 통과 확인** — `pytest tests/shared/test_contracts.py tests/policy tests/orchestrator -q` PASS(`:132`의 `monkeypatch.setitem(USD_CURRENT_RULES, ...)` 테스트 포함).
- [ ] **Step 5: 커밋** — `feat(contracts): 규칙 버전 패턴화와 monitor_basis 추가`

### Task 2: 규칙 스키마 `monitor`, 게시 해시 목록, `parse_rules`

**Files:**
- Modify: `src/policy/rules.py:59-` (`Substitution`), `:127-157`
- Modify: `src/policy/rulesets/usd-v2.yaml` (S003·S004·S005에 `monitor`)
- Create: `src/policy/rulesets/published.json`
- Test: `tests/policy/test_usd_rules.py`

**Interfaces:**
- Consumes: Task 1 `MonitorMetric`, `bundled_versions()`.
- Produces: `class Monitor(_Model)`: `metric: MonitorMetric`, `feature: FeatureName | None = None`, `floor: float`; `Substitution.monitor: Monitor | None = None`; `parse_rules(data: bytes) -> UsdRuleSet`; `rules_sha256(data: bytes) -> str`(소문자 hex); `published_hashes() -> dict[str, str]`(`published.json`).

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_published_hashes_pin_every_bundled_yaml():
    assert set(published_hashes()) == set(bundled_versions())
    for v in bundled_versions():
        assert published_hashes()[v] == rules_sha256((RULESETS_DIR / f"{v}.yaml").read_bytes()), v

def test_usd_v2_monitor_values_match_former_basis_metrics():
    subs = {s.code: s.monitor for s in load_rules("usd-v2").substitutions}
    assert (subs["S003"].metric, subs["S003"].feature, subs["S003"].floor) == ("recon_ratio", "pg_reconciliation_ratio", 0.95)
    assert (subs["S005"].metric, subs["S005"].feature, subs["S005"].floor) == ("recon_ratio", "pg_reconciliation_ratio", 0.90)
    assert (subs["S004"].metric, subs["S004"].feature, subs["S004"].floor) == ("orders_vs_prior_year", None, 0.75)
    assert all(s.monitor is None for s in load_rules("usd-v1").substitutions)

def test_parse_rules_matches_load_rules_and_rejects_bad_metric():
    raw = (RULESETS_DIR / "usd-v2.yaml").read_bytes()
    assert parse_rules(raw) == load_rules("usd-v2")
    with pytest.raises(ValidationError):
        parse_rules(raw.replace(b"recon_ratio", b"mystery_ratio", 1))
```

- [ ] **Step 2: 실패 확인** — `pytest tests/policy/test_usd_rules.py -q` → import 오류로 FAIL
- [ ] **Step 3: 구현** — Interfaces대로. `usd-v2.yaml`에 Global Constraints의 `monitor` 값을 블록 형식으로 추가하고, `published.json`(`{"usd-v1": "...", "usd-v2": "..."}`, 키 정렬, 끝 줄바꿈)을 수정 후 해시로 생성한다.
- [ ] **Step 4: 통과 확인** — `pytest tests/policy tests/shared/test_contracts.py -q` PASS. 판정 결과 불변 확인: `pytest tests/evals/test_datasets.py -q` PASS.
- [ ] **Step 5: 커밋** — `feat(policy): 대체 규칙 monitor 스키마와 게시 해시 목록`

### Task 3: `RuleStore`와 `policy.rules` 위임

**Files:**
- Create: `src/policy/store.py`
- Modify: `src/policy/rules.py` (`rules_for_version`, `current_usd_rules` 위임)
- Test: `tests/policy/test_store.py`

**Interfaces:**
- Consumes: Task 2 `parse_rules`, `rules_sha256`, `load_rules`, `bundled_versions`, `USD_CURRENT_RULES`.
- Produces:
  - `class RulesUnavailable(RuntimeError)`, `class RulesIntegrityError(RuntimeError)`.
  - `@dataclass(frozen=True) class Pointer: rules_version: str; sha256: str | None`.
  - 소스 프로토콜: `name: Literal["bundled","azure"]`; `pointer(product_version: str) -> Pointer | None`(없으면 None, 통신 실패는 예외); `catalog_sha(version: str) -> str | None`; `fetch(version: str) -> bytes | None`.
  - `BundledSource`: `USD_CURRENT_RULES`를 호출 시점에 읽고(monkeypatch 호환), `catalog_sha`는 `published_hashes()`, `fetch`는 동봉 파일.
  - `AzureSource(appconfig_endpoint: str, container_url: str, credential)`: `AzureAppConfigurationClient(base_url=..., credential=...)`의 `get_configuration_setting(key=...)`(없으면 `ResourceNotFoundError` → None), `ContainerClient.from_container_url(..., credential=...)`의 `download_blob(f"{v}.yaml").readall()`(없으면 None).
  - `class RuleStore(source, *, refresh_s: float = 60, clock: Callable[[], float] = time.monotonic)`: `current(product_version: str) -> UsdRuleSet`(모르는 상품 `ValueError`, 최초 실패 `RulesUnavailable`); `for_version(version: object) -> UsdRuleSet | None`; `status() -> dict`(`{"source": name, "stale": bool}`); 내부 `threading.Lock`.
  - `default_store() -> RuleStore`(`@cache`, `os.environ`에서 생성) / `store_from_env(environ: Mapping[str, str]) -> RuleStore` / `reset_default_store()`(테스트용 `cache_clear`).
  - `rules.rules_for_version(v)` = `default_store().for_version(v)`; `rules.current_usd_rules(p)` = `default_store().current(p)`(기존 `ValueError` 의미 유지, 추가로 `RulesUnavailable`·`RulesIntegrityError`가 날 수 있음).

동작 규칙(테스트가 고정하지 않는 선택을 막기 위해 적는다):
- `for_version`: 캐시 → 없으면 `catalog_sha`·`fetch` → `rules_sha256(body) != catalog_sha`면 `RulesIntegrityError`를 내부에서 기록하고 None 반환(캐시 안 함). 카탈로그에 없거나 형식 오류도 None. 동봉 소스는 카탈로그 = `published.json`이라 같은 검사를 탄다.
- `current`: 마지막 확인 뒤 `refresh_s`가 지났거나 이 상품을 처음 볼 때 `pointer()`를 읽는다. 포인터의 `sha256`이 있으면 카탈로그 값과 같아야 하고, 규칙이 `for_version`으로 로드돼야 채택한다. 하나라도 실패하면 이전 정상 포인터 유지 + `stale=True` + 경고 로그(`policy.rules`). 이전 정상값이 없고 포인터가 None이면 `ValueError`(모르는 상품), 그 밖의 실패면 `RulesUnavailable`. 채택 포인터가 바뀌면 `logging.getLogger("policy.rules").info(...)`에 `product_version`, `rules_version`, `sha256`, `previous`를 남긴다. 정상 갱신이면 `stale=False`.

- [ ] **Step 1: 실패 테스트 작성** — 가짜 소스(`FakeSource`: dict 포인터·카탈로그·본문, `fail` 플래그, 호출 횟수 기록)와 가짜 시계로:

```python
def test_bundled_is_default_without_env():
    assert store_from_env({}).status()["source"] == "bundled"
    assert store_from_env({}).current("usd-v1").version == "usd-v2"

def test_half_configured_env_raises():
    with pytest.raises(ValueError):
        store_from_env({"RULES_APPCONFIG_ENDPOINT": "https://x.azconfig.io"})
    with pytest.raises(ValueError):
        store_from_env({"RULES_BLOB_CONTAINER_URL": "https://x.blob.core.windows.net/rulesets"})

def test_pointer_is_reread_only_after_refresh_interval(fake, clock):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    store.current("usd-v1"); clock.advance(59); store.current("usd-v1")
    assert fake.pointer_calls == 1
    fake.point("usd-v1", "usd-v1"); clock.advance(2)
    assert store.current("usd-v1").version == "usd-v1" and fake.pointer_calls == 2

def test_refresh_failure_keeps_last_good_and_marks_stale(fake, clock):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    assert store.current("usd-v1").version == "usd-v2"
    fake.fail = True; clock.advance(61)
    assert store.current("usd-v1").version == "usd-v2" and store.status()["stale"] is True
    fake.fail = False; clock.advance(61); store.current("usd-v1")
    assert store.status()["stale"] is False

def test_first_failure_raises_unavailable(fake, clock):
    fake.fail = True
    with pytest.raises(RulesUnavailable):
        RuleStore(fake, refresh_s=60, clock=clock).current("usd-v1")

def test_unknown_product_raises_value_error(fake, clock):
    with pytest.raises(ValueError):
        RuleStore(fake, clock=clock).current("usd-v9")

def test_pointer_to_tampered_version_is_rejected(fake, clock):
    store = RuleStore(fake, refresh_s=60, clock=clock)
    store.current("usd-v1")
    fake.bodies["usd-v1"] = fake.bodies["usd-v1"] + b"\n# tampered\n"
    fake.point("usd-v1", "usd-v1"); clock.advance(61)
    assert store.current("usd-v1").version == "usd-v2" and store.status()["stale"] is True
    assert store.for_version("usd-v1") is None

def test_loaded_versions_are_cached_forever(fake, clock):
    store = RuleStore(fake, clock=clock)
    store.for_version("usd-v2"); store.for_version("usd-v2")
    assert fake.fetch_calls == {"usd-v2": 1}
```

`fake` 기본값: 포인터 `usd-v1 → usd-v2`(해시 = `published_hashes()["usd-v2"]`), 카탈로그 = `published_hashes()`, 본문 = 동봉 파일 바이트. `tests/policy/conftest.py`에 autouse로 `reset_default_store()`를 둔다.

- [ ] **Step 2: 실패 확인** — `pytest tests/policy/test_store.py -q` → ModuleNotFoundError
- [ ] **Step 3: 구현** — Interfaces·동작 규칙대로. Azure SDK import는 `AzureSource` 생성 시점에 지연 import(동봉 모드에서 패키지 불필요). `RULES_REFRESH_S`는 `float`.
- [ ] **Step 4: 통과 확인** — `pytest tests/policy -q` PASS
- [ ] **Step 5: 커밋** — `feat(policy): RuleStore — App Configuration 포인터와 Blob 규칙 로드`

### Task 4: 정책 API·엔진 — 503, healthz, `monitor_basis`

**Files:**
- Modify: `src/policy/engine.py:161-168`(`explain`의 `UsdPolicyDecision` 생성)
- Modify: `src/policy/app.py`
- Modify: `src/ops/smoke_checks.py:196-210,348`(`check_health`)
- Test: `tests/policy/test_app.py`, `tests/policy/test_usd_rules.py`(엔진), `tests/ops/test_smoke_checks.py`(기존 smoke 테스트 파일; 없으면 smoke 테스트가 있는 파일)

**Interfaces:**
- Consumes: Task 1 `MonitorBasis`; Task 3 `default_store()`, `RulesUnavailable`, `RulesIntegrityError`.
- Produces: 판정 응답의 `monitor_basis`(적용된 대체 규칙 중 `monitor`가 있는 것, `applied_substitutions` 순서); `check_health(url, http, expect_source: str | None = None) -> str`.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_decision_carries_monitor_basis_for_applied_substitutions(client, snackbox_features):
    body = client.post("/v1/decisions", json=snackbox_features).json()   # S003 적용 사례
    assert body["applied_substitutions"] == ["S003"]
    assert body["monitor_basis"] == [{"code": "S003", "metric": "recon_ratio",
                                      "feature": "pg_reconciliation_ratio", "floor": 0.95}]

def test_rules_unavailable_returns_503(client, monkeypatch, features):
    monkeypatch.setattr(store_mod.RuleStore, "current", _raise(RulesUnavailable("down")))
    r = client.post("/v1/decisions", json=features)
    assert (r.status_code, r.json()) == (503, {"code": "rules_unavailable"})

def test_unknown_product_stays_400(client, features):
    r = client.post("/v1/decisions", json={**features, "product_version": "usd-v9"})
    assert r.status_code == 400 and r.json()["code"] == "unsupported_product_version"

def test_healthz_reports_source_and_stale(client):
    assert client.get("/healthz").json() == {"status": "ok", "rules_version": "usd-v2",
                                             "rules_source": "bundled", "rules_stale": False}

def test_healthz_is_200_with_null_version_when_rules_unavailable(client, monkeypatch):
    monkeypatch.setattr(store_mod.RuleStore, "current", _raise(RulesUnavailable("down")))
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json()["rules_version"] is None
```

smoke: `check_health(..., expect_source="azure")`가 본문 `rules_source="bundled"`이면 `CheckFailed`, `rules_version`이 null이면 `CheckFailed("규칙을 읽지 못함")`, 정상이면 `"usd-v2 (azure)"`를 돌려준다.

`snackbox_features`는 `tests/evals/test_datasets.py`처럼 `seller-snackbox-22` 사례의 특성을 만든다(`UW_EXPECTED`에서 S003 적용).

- [ ] **Step 2: 실패 확인** — `pytest tests/policy/test_app.py tests/ops -k "health or decision" -q` → FAIL
- [ ] **Step 3: 구현**
  - `engine.explain`: `monitor_basis=tuple(MonitorBasis(code=s.code, **s.monitor.model_dump()) for s in applied if s.monitor)`.
  - `app.decide`: 상품 확인을 `current_usd_rules(version)` 호출로 대체(`ValueError` → 400, `RulesUnavailable`/`RulesIntegrityError` → 503). 특성 검증(422)은 지금처럼 유지하되, 400 판정을 422보다 먼저 한다(기존 순서).
  - `app.healthz`: `default_store().status()`와 `current_usd_rules(USD_V1.product_version).version`(예외면 None).
  - `smoke_checks.check_health`: 위 동작. 호출부(`:348`)는 `expect_source=cfg.get("rules_source")`.
- [ ] **Step 4: 통과 확인** — `pytest tests/policy tests/ops -q` PASS
- [ ] **Step 5: 커밋** — `feat(policy): 규칙 장애 503·healthz 규칙 출처·monitor_basis 응답`

### Task 5: 조기경보 승인 근거가 판정 규칙을 따름

**Files:**
- Modify: `src/agents/usd_monitoring.py:35-39,117-126,288-296,325,359`
- Modify: `src/orchestrator/journey/activities.py:668`
- Modify: `src/evals/usd_scenes.py:74,83`
- Modify: `src/console/monitoring.py:85,91`(주석의 `BASIS_METRICS` 언급만)
- Test: `tests/agents/test_monitoring.py`, `tests/mockapis/test_usd_scenes.py:458`, `tests/orchestrator/test_monitoring_handlers.py:841`

**Interfaces:**
- Consumes: Task 1 `monitor_basis`; Task 3 `rules_for_version`.
- Produces: `approval_basis(policy: Mapping[str, Any], features: Mapping[str, Any]) -> list[dict]` — 항목 `{"code","metric","approved","floor"}`(기존 모양 유지). `policy["monitor_basis"]`가 있으면 그것을, 키가 없으면 `rules_for_version(policy.get("rules_version"))`의 적용 대체 규칙 `monitor`로 만든다. 규칙도 없으면 `[]`. `signal_list(codes, row, week, basis: Sequence[Mapping] = ())` — `basis_breach` 참조는 `basis`에서 `row["basis_breached"][0]` 코드의 `metric`.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_approval_basis_uses_policy_monitor_basis():
    policy = {"rules_version": "usd-v9", "applied_substitutions": ["S003"],
              "monitor_basis": [{"code": "S003", "metric": "recon_ratio", "feature": "pg_reconciliation_ratio", "floor": 0.97}]}
    assert approval_basis(policy, {"pg_reconciliation_ratio": .99}) == [
        {"code": "S003", "metric": "recon_ratio", "approved": .99, "floor": 0.97}]

def test_approval_basis_falls_back_to_rules_version():
    old = {"rules_version": "usd-v2", "applied_substitutions": ["S003", "S004", "S005"]}
    assert [(b["code"], b["metric"], b["floor"]) for b in approval_basis(old, {"pg_reconciliation_ratio": .99})] == [
        ("S003", "recon_ratio", 0.95), ("S004", "orders_vs_prior_year", 0.75), ("S005", "recon_ratio", 0.90)]
    assert approval_basis({"rules_version": "usd-v1", "applied_substitutions": ["S001"]}, {}) == []

def test_basis_breach_signal_cites_stored_metric():
    basis = [{"code": "S004", "metric": "orders_vs_prior_year"}]
    out = signal_list({"basis_breach"}, {"basis_breached": ["S004"]}, 3, basis)
    assert out[0]["metric_ids"] == ["W:3:orders_vs_prior_year"]
```

`test_usd_scenes.py:458`은 `approval_basis({"applied_substitutions": []}, {...}) == []`로 바꾸고, `test_register_usd_loan_stores_approval_basis`는 저장된 하한이 기존 값과 같은지 그대로 통과해야 한다.

- [ ] **Step 2: 실패 확인** — `pytest tests/agents/test_monitoring.py tests/mockapis/test_usd_scenes.py tests/orchestrator/test_monitoring_handlers.py -q` → FAIL
- [ ] **Step 3: 구현** — `BASIS_METRICS` 삭제. `observe_usd`의 두 `signal_list` 호출에 계산된 `basis`(pg 없음 경로는 `()`)를 넘긴다. `activities.py:668`은 `application.get("policy") or {}`를 통째로 넘긴다. `usd_scenes.py`는 `decision.model_dump(mode="json")`을 넘기고, 판정 규칙은 `current_usd_rules("usd-v1")`(74행). `_SETTLEMENT_BASIS`·`_basis_causes`(코드 → 경보 원인 매핑)는 임계값 사본이 아니므로 그대로 둔다.
- [ ] **Step 4: 통과 확인** — 같은 명령 + `pytest tests/agents tests/orchestrator tests/mockapis -q` PASS
- [ ] **Step 5: 커밋** — `refactor(monitoring): 승인 근거 하한을 판정 규칙에서 읽음`

### Task 6: 콘솔 신호등 기준을 판정 규칙에서 생성

**Files:**
- Modify: `src/console/assessment.py:1-35,81-97,238-262`
- Modify: `src/console/Dockerfile`(`policy/store.py` 복사 추가)
- Test: `tests/console/test_assessment.py:28-38`

**Interfaces:**
- Consumes: Task 3 `rules_for_version`.
- Produces: `signal_rules(rules_version: object) -> dict[str, tuple[str, float]]` — 탈락 규칙 → `("knockout", t)`, 회부 규칙 → `("refer", t)`(탈락이 이미 있는 지표는 탈락 우선), `SIGNALS`에 있고 규칙에 없으며 `WATCH_METRICS`에 있는 지표 → `("watch", WATCH_METRICS[f])`. 규칙을 못 읽으면 `{}`. `_signal(..., features, rules)`: 지표가 `rules`에 없으면 `state="unknown"`, `threshold=None`, `bar=None`.

- [ ] **Step 1: 실패 테스트 작성**(기존 `test_signal_thresholds_match_policy_rules` 대체)

```python
@pytest.mark.parametrize("version", ["usd-v1", "usd-v2"])
def test_signal_thresholds_follow_decision_rules(version):
    rules = load_rules(version)
    got = signal_rules(version)
    signal_fields = {s[0] for s in SIGNALS}
    for c in rules.knockouts:
        if c.field in signal_fields:
            assert got[c.field] == ("knockout", c.threshold)
    for c in rules.refers:
        if c.field in signal_fields and c.field not in {k.field for k in rules.knockouts}:
            assert got[c.field] == ("refer", c.threshold)
    ops = {c.field: c.op for c in (*rules.knockouts, *rules.refers)}
    for field, _, direction, _, _ in SIGNALS:
        if field in ops:
            assert direction == ("min" if ops[field] in ("lt", "le") else "max"), field

def test_usd_v2_shows_tax_match_as_knockout_v1_as_watch():
    assert signal_rules("usd-v2")["tax_bank_match_ratio"] == ("knockout", 0.5)
    assert signal_rules("usd-v1")["tax_bank_match_ratio"] == ("watch", 0.7)

def test_missing_rules_leave_signals_unknown(make_doc):
    s = by_field(assessment_panels(view(make_doc, STRONG, policy={"rules_version": "usd-v99"})))
    assert {x["state"] for x in s.values()} == {"unknown"} and all(x["threshold"] is None for x in s.values())
```

기존 신호등 테스트(`test_traffic_lights_colour_strength_and_plain_text` 등)는 `make_doc`의 판정 `rules_version`으로 계속 통과해야 한다. 기대값이 `usd-v1` 고정값에 기대던 곳이 `usd-v2` 판정에서 달라지면(예: `tax_bank_match_ratio`) 새 규칙의 값으로 기대값을 고친다.

- [ ] **Step 2: 실패 확인** — `pytest tests/console/test_assessment.py -q` → ImportError(`signal_rules`)
- [ ] **Step 3: 구현** — `SIGNAL_RULES` 삭제, 모듈 docstring의 "상수로 두고…" 문장을 "판정의 rules_version 규칙에서 만든다"로 고친다. `assessment_panels`가 `policy.get("rules_version")`으로 `signal_rules`를 한 번 만들어 `_signals(doc, features, rules)`로 넘긴다. `Dockerfile`에 `COPY src/policy/store.py`를 기존 `rules.py` 복사 줄 옆에 추가.
- [ ] **Step 4: 통과 확인** — `pytest tests/console -q` PASS
- [ ] **Step 5: 커밋** — `refactor(console): 신호등 기준을 판정 규칙 버전에서 생성`

### Task 7: 평가가 현행 규칙 버전을 따름

**Files:**
- Modify: `src/evals/suites/underwriting.py:29,46-48,268`, `src/evals/suites/underwriting_extended.py:60`, `src/evals/fairness_mediation.py:66`(import 경로만 확인)
- Modify: `src/evals/datasets.py:34-50,240-249`
- Modify: `src/evals/usd_lead_time.py:63`
- Test: `tests/evals/test_datasets.py`, `tests/evals/test_eval_run.py`

**Interfaces:**
- Consumes: Task 3 `current_usd_rules`.
- Produces: `underwriting.rules_version() -> str`(= `current_usd_rules("usd-v1").version`), `underwriting._rules()`는 `current_usd_rules("usd-v1")`(캐시 없음 — 스토어가 캐시); `datasets.UW_EXPECTED: dict[str, dict[str, tuple[str, tuple[str, ...]]]]` = `{"usd-v2": {...기존...}}`; `datasets.underwriting_cases(version: str | None = None) -> list[UwCase]`(None이면 현행 버전), 기대값 없는 버전이면 `MissingExpectations(version)`(`ValueError` 하위) 예외. `underwriting.run`과 `extended.run`은 결과 `rules_version`에 `rules_version()`을 쓴다. `evals/__main__.py`는 `MissingExpectations`를 잡아 suite 결과 `failures`에 `{"kind": "missing_expectations", "rules_version": v}`를 넣고 실패 종료한다.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_underwriting_follows_current_pointer(monkeypatch):
    monkeypatch.setitem(USD_CURRENT_RULES, "usd-v1", "usd-v1")
    assert underwriting.rules_version() == "usd-v1"

def test_missing_expectations_for_unscored_version(monkeypatch):
    monkeypatch.setitem(USD_CURRENT_RULES, "usd-v1", "usd-v1")
    with pytest.raises(datasets.MissingExpectations):
        datasets.underwriting_cases()
```

`tests/evals/test_eval_run.py`에 `__main__` 경로가 `missing_expectations` 실패를 기록하는 테스트 1개(기존 CLI 실행 테스트 패턴 사용). 기존 `test_datasets.py:96-104`는 `UW_EXPECTED["usd-v2"]`로 고친다.

- [ ] **Step 2: 실패 확인** — `pytest tests/evals/test_datasets.py tests/evals/test_eval_run.py -q` → FAIL
- [ ] **Step 3: 구현** — Interfaces대로. `RULES_VERSION` 상수 삭제, 모듈 docstring의 "정책은 usd-v2다"를 "정책은 현행 포인터 버전이다"로 고친다. `usd_lead_time.py:63`은 `current_usd_rules("usd-v1")`.
- [ ] **Step 4: 통과 확인** — `pytest tests/evals -q` PASS
- [ ] **Step 5: 커밋** — `refactor(evals): 현행 규칙 버전과 버전별 기대값으로 채점`

### Task 8: 게시 Job(`opsjob` `OPS_TASK` 분기)

**Files:**
- Create: `src/opsjob/rules.py`
- Modify: `src/opsjob/__main__.py`
- Modify: `requirements-eval.txt`(`azure-storage-blob==12.31.1`, `azure-appconfiguration==1.10.1`), `requirements-api.txt`·`requirements-console.txt`(`azure-appconfiguration==1.10.1`)
- Test: `tests/opsjob/test_rules_job.py`

**Interfaces:**
- Consumes: Task 2 `parse_rules`, `rules_sha256`, `published_hashes`, `RULESETS_DIR`.
- Produces:
  - `class RulesClients(Protocol)`: `get_blob(name) -> tuple[bytes, dict] | None`, `put_blob_if_absent(name, data, metadata) -> bool`(If-None-Match `*`; 이미 있으면 False), `list_blobs() -> list[str]`, `immutability() -> dict`, `get_key(key) -> dict | None`, `set_key(key, value: dict) -> None`, `list_keys(prefix) -> dict[str, dict]`.
  - `publish(clients, version: str, current_product: str | None, *, source_image: str, now: datetime, rulesets_dir: Path = RULESETS_DIR) -> dict` — 결과 `{"version","sha256","blob":"uploaded"|"exists","catalog":"written"|"exists","pointer":{"product","previous","rules_version"}|None}`. 실패는 `PublishError(str)`.
  - `status(clients, *, rulesets_dir: Path = RULESETS_DIR) -> dict` — `{"pointers":{product:{...}},"catalog":{v:sha},"blobs":[...],"immutability":{...},"drift":[{"version","image_sha","catalog_sha"}...]}`.
  - `main_rules(environ) -> int` — `RULES_APPCONFIG_ENDPOINT`·`RULES_BLOB_CONTAINER_URL`·`AZURE_CLIENT_ID`·`OPS_TASK`·`RULES_VERSION`·`RULES_CURRENT_PRODUCT`·`RULES_SOURCE_IMAGE`로 실제 클라이언트를 만들어 실행하고 `print("RULESRESULT " + json.dumps(result))`, 성공 0 / `PublishError` 1(`{"error": ...}`도 같은 접두사로 출력).
  - `opsjob.__main__.main()`: `OPS_TASK`가 `rules-publish`·`rules-status`면 `main_rules(os.environ)`를 반환하고, 그 밖의 비어 있지 않은 값은 오류 1, 없으면 기존 경로.

publish 순서(테스트가 고정): ① 파일 없음/패턴 불일치/`parse_rules` 실패 → 오류 ② 이미지 해시 ≠ `published.json` → 오류 ③ Blob 없으면 업로드, 있으면 해시 비교(다르면 오류) ④ 카탈로그 없으면 기록, 있으면 해시 비교(다르면 오류) ⑤ `current_product`가 있으면 카탈로그 확인 후 포인터 기록. `version`이 비어 있고 `current_product`만 있으면 사용 불가(CLI가 막음) — Job은 `RULES_VERSION` 필수.

- [ ] **Step 1: 실패 테스트 작성**(가짜 `RulesClients`, 임시 rulesets 디렉터리)

```python
def test_publish_uploads_catalogs_and_points(fake_clients):
    r = publish(fake_clients, "usd-v2", "usd-v1", source_image="acr/eval:t1", now=NOW)
    assert (r["blob"], r["catalog"], r["pointer"]["rules_version"]) == ("uploaded", "written", "usd-v2")
    assert fake_clients.keys["policy:current:usd-v1"] == {"rules_version": "usd-v2", "sha256": published_hashes()["usd-v2"]}

def test_publish_is_idempotent(fake_clients):
    publish(fake_clients, "usd-v2", None, source_image="i", now=NOW)
    r = publish(fake_clients, "usd-v2", None, source_image="i", now=NOW)
    assert (r["blob"], r["catalog"]) == ("exists", "exists")

def test_publish_rejects_image_yaml_not_matching_published_json(tmp_rulesets):
    (tmp_rulesets / "usd-v2.yaml").write_bytes(b"# edited\n" + (tmp_rulesets / "usd-v2.yaml").read_bytes())
    with pytest.raises(PublishError):
        publish(FakeClients(), "usd-v2", None, source_image="i", now=NOW, rulesets_dir=tmp_rulesets)

def test_publish_conflicting_blob_fails_without_pointer_change(fake_clients):
    fake_clients.blobs["usd-v2.yaml"] = (b"other", {})
    with pytest.raises(PublishError):
        publish(fake_clients, "usd-v2", "usd-v1", source_image="i", now=NOW)
    assert "policy:current:usd-v1" not in fake_clients.keys

def test_status_reports_drift(fake_clients):
    fake_clients.keys["policy:ruleset:usd-v1"] = {"sha256": "0" * 64}
    assert status(fake_clients)["drift"] == [{"version": "usd-v1", "image_sha": published_hashes()["usd-v1"],
                                             "catalog_sha": "0" * 64}]

def test_main_dispatches_ops_task(monkeypatch):
    called = {}
    monkeypatch.setattr(opsjob_rules, "main_rules", lambda env: called.setdefault("t", env["OPS_TASK"]) and 0)
    monkeypatch.setenv("OPS_TASK", "rules-status")
    assert opsjob_main.main() == 0 and called["t"] == "rules-status"
```

- [ ] **Step 2: 실패 확인** — `pytest tests/opsjob -q` → ModuleNotFoundError
- [ ] **Step 3: 구현** — Interfaces대로. 실제 클라이언트는 `ManagedIdentityCredential(client_id=...)`, `ContainerClient.upload_blob(name, data, metadata=..., overwrite=False)`(`ResourceExistsError` → False; SDK가 If-None-Match `*`를 보낸다), App Configuration `set_configuration_setting(ConfigurationSetting(key=..., value=json.dumps(...), content_type="application/json"))`. 보존 정책 상태는 `ContainerClient.get_container_properties()`의 `immutable_storage_with_versioning_enabled`/`has_immutability_policy`로 충분하다. `RULES_SOURCE_IMAGE`가 없으면 `"unknown"`.
- [ ] **Step 4: 통과 확인** — `pytest tests/opsjob -q` PASS
- [ ] **Step 5: 커밋** — `feat(opsjob): 동봉 규칙 게시·상태 Job 작업`

### Task 9: `ops rules` CLI, 배포 대상, teardown

**Files:**
- Create: `src/ops/rules.py`
- Modify: `src/ops/cli.py`(파서 + `main()` 분기)
- Modify: `src/ops/deploy.py:31-32`(eval 대상에 `("job", "RULES_JOB_NAME")`)
- Modify: `src/ops/lifecycle.py:315-356`
- Test: `tests/ops/test_rules_cli.py`, `tests/ops/test_lifecycle.py`, `tests/ops/test_deploy.py`

**Interfaces:**
- Consumes: Task 8 Job 계약(`OPS_TASK`, `RULES_VERSION`, `RULES_CURRENT_PRODUCT`, `RULESRESULT ` 접두사); `ops.jobs.start_job`, `wait_job`, `result_line`; `ops.azdenv.get_env`/`set_env`.
- Produces:
  - `ops.rules.preflight(version: str, *, git: Callable[[list[str]], str], rulesets_dir: Path = RULESETS_DIR) -> None` — `git status --porcelain` 비어 있음, `git merge-base --is-ancestor HEAD origin/main` 성공, 로컬 해시 = `published_hashes()[version]`. 실패 시 `OpsError`(한국어 메시지).
  - `ops.rules.publish(runner, version: str, current: str | None, *, sleep=time.sleep, git=...) -> dict` / `ops.rules.status(runner, *, sleep=time.sleep) -> dict` — `RULES_JOB_NAME`이 env에 없으면 `OpsError("azd 환경에 RULES_JOB_NAME이 없습니다…")`. overrides: publish `{"OPS_TASK":"rules-publish","RULES_VERSION":v}` + `current`면 `"RULES_CURRENT_PRODUCT"`; status `{"OPS_TASK":"rules-status"}`. `RULESRESULT` 줄의 JSON을 반환, `error` 키가 있으면 `OpsError`.
  - CLI: `python -m ops rules publish <version> [--current <product_version>]`, `python -m ops rules status` — 결과 JSON을 들여쓰기 출력.
  - `teardown`: RG 삭제 전 `RULES_STORE_NAME`이 있으면 `az storage container immutability-policy show --account-name <n> --container-name rulesets -g <AZURE_RESOURCE_GROUP>`으로 etag를 얻어 `... delete --if-match <etag>`(not-found 무시). 끝에서 `set_env(runner, "RULES_STORE_ENABLED", "false")`.

- [ ] **Step 1: 실패 테스트 작성**

```python
def test_publish_rejects_dirty_tree():
    with pytest.raises(OpsError, match="작업 트리"):
        rules.preflight("usd-v2", git=fake_git(status=" M src/policy/rulesets/usd-v2.yaml"))

def test_publish_rejects_head_not_on_main():
    with pytest.raises(OpsError, match="origin/main"):
        rules.preflight("usd-v2", git=fake_git(on_main=False))

def test_publish_starts_rules_job_without_content(fake_az):
    out = rules.publish(fake_az.runner, "usd-v2", "usd-v1", sleep=lambda s: None, git=fake_git())
    assert fake_az.started == ("job-rules", {"OPS_TASK": "rules-publish", "RULES_VERSION": "usd-v2",
                                             "RULES_CURRENT_PRODUCT": "usd-v1"})
    assert out["version"] == "usd-v2"

def test_cli_parses_rules_commands():
    assert cli.build_parser().parse_args(["rules", "publish", "usd-v3", "--current", "usd-v1"]).current == "usd-v1"

def test_teardown_resets_rules_store_flag_and_drops_unlocked_policy(...):
    ...  # 기존 teardown 테스트 패턴: 호출 목록에 immutability-policy delete --if-match <etag>가 group delete 전에 있고, set_env 호출에 ("RULES_STORE_ENABLED","false")
```

`test_deploy.py`: eval 서비스 갱신 대상에 `RULES_JOB_NAME`이 포함됐는지. `fake_az`는 `tests/ops/test_jobs.py`의 기존 가짜 runner 패턴을 따른다(`start_job` 응답, `wait_job` 성공 상태, `result_line`이 `RULESRESULT {...}` 반환). 파서 생성 함수 이름이 다르면 기존 `test_cli.py`가 쓰는 이름을 쓴다.

- [ ] **Step 2: 실패 확인** — `pytest tests/ops/test_rules_cli.py tests/ops/test_lifecycle.py tests/ops/test_deploy.py -q` → FAIL
- [ ] **Step 3: 구현** — Interfaces대로. 진행 메시지는 `opsrun.run_job`처럼 한국어.
- [ ] **Step 4: 통과 확인** — `pytest tests/ops -q` PASS
- [ ] **Step 5: 커밋** — `feat(ops): rules publish/status 명령과 teardown 정리`

### Task 10: 인프라 — WORM 스토리지, App Configuration, `id-rules`, `job-rules`

**Files:**
- Modify: `infra/modules/storage.bicep`(`wormContainers` 파라미터)
- Create: `infra/modules/appconfig.bicep`
- Modify: `infra/modules/identities.bicep`(`rules` ID와 출력 `rulesId`·`rulesClientId`·`rulesPrincipalId`)
- Modify: `infra/resources.bicep`(names `:50-100`, DNS 목록 `~:90`, 새 모듈, ACR pull `~:574`, ca-policy `~:615`, ca-console `~:723`, smoke `~:788,832`, job-eval `~:887`, job-rules는 `opsJob`(`:925`) 옆, 출력)
- Modify: `infra/main.bicep`(파라미터·전달·출력), `infra/main.bicepparam`(`rulesStoreEnabled = readEnvironmentVariable('RULES_STORE_ENABLED', 'false') == 'true'`, `rulesRetentionDays` 기본)
- Test: `tests/infra/test_rules_store.py`(새), 기존 `tests/infra/test_ops_job.py` 불변 통과

**Interfaces:**
- Consumes: Task 8 Job 계약, Task 4 smoke `rules_source`.
- Produces(azd 출력): `RULES_STORE_NAME`, `APPCONFIG_NAME`, `APPCONFIG_ENDPOINT`, `RULES_JOB_NAME`. names: `stRules: 'strul${sfx}'`, `appcs: 'appcs-${sfx}'`, `idRules: 'id-rules'`(기존 ID 이름 규칙을 따름), `rulesJob: 'job-rules'`.
  - `storage.bicep` `wormContainers: array = []`(항목 `{name, retentionDays}`) → `blobServices/containers` + `containers/immutabilityPolicies` `'default'`(`immutabilityPeriodSinceCreationInDays`, `allowProtectedAppendWrites: false`).
  - `appconfig.bicep` params: `name, location, tags, subnetId, dnsZoneId, workspaceId, readerPrincipalIds: array, ownerPrincipalIds: array`; 출력 `id, name, endpoint`. SKU 이름은 ARM 문서로 확인(Developer).
  - `RULES_*` env(`RULES_APPCONFIG_ENDPOINT`, `RULES_BLOB_CONTAINER_URL` = `https://<stRules>.blob.core.windows.net/rulesets`)는 `rulesStoreEnabled`일 때만 ca-policy·ca-console·job-eval에. job-rules는 항상(+ `OPS_TASK=rules-status`, `AZURE_CLIENT_ID`, `RULES_SOURCE_IMAGE=evalImage`).
  - smoke 설정 JSON: `private_hosts`에 `<stRules>.blob.core.windows.net`·`<appcs>.azconfig.io` 추가, `rules_source: rulesStoreEnabled ? 'azure' : 'bundled'`.

- [ ] **Step 1: 실패 테스트 작성**(`RUN_INFRA_TESTS=1`, 기존 `Expanded` 헬퍼)

```python
def test_rules_container_has_unlocked_worm(closed):
    pol = closed.one("Microsoft.Storage/storageAccounts/blobServices/containers/immutabilityPolicies", "strul")
    assert pol["properties"]["immutabilityPeriodSinceCreationInDays"] == 1825
    assert pol["properties"]["allowProtectedAppendWrites"] is False

def test_appconfig_is_private_entra_only(closed):
    store = closed.one("Microsoft.AppConfiguration/configurationStores", "appcs-")
    assert store["properties"]["disableLocalAuth"] is True
    assert store["properties"]["publicNetworkAccess"] == "Disabled"
    assert any(pe for pe in closed.private_endpoints() if "configurationStores" in str(pe))

def test_rules_roles_are_least_privilege(closed):
    # Blob Reader+AppConfig Reader: id-apps, id-console, id-eval / Contributor+Owner: id-rules만
    ...

def test_rules_env_only_when_enabled(closed, variant):
    # rulesStoreEnabled=false(기본) → ca-policy env에 RULES_APPCONFIG_ENDPOINT 없음; true 변형 → 있음
    ...

def test_rules_job_runs_status_by_default(closed):
    job = closed.one("Microsoft.App/jobs", "job-rules")
    env = {e["name"]: e.get("value") for e in job["properties"]["template"]["containers"][0]["env"]}
    assert env["OPS_TASK"] == "rules-status" and job["properties"]["configuration"]["triggerType"] == "Manual"
```

`...`인 두 테스트는 `tests/infra/test_ops_job.py`의 `roles_on`/`role_assignments_on` 패턴으로 Global Constraints의 GUID·주체 표를 그대로 단언한다. `rulesStoreEnabled=true` 변형은 기존 `variant` fixture의 bicepparam에 `param rulesStoreEnabled = true`를 추가해 만든다(`closed`는 기본 false). DNS 영역 목록에 `privatelink.azconfig.io`가 있는지도 단언한다.

- [ ] **Step 2: 실패 확인** — `$env:RUN_INFRA_TESTS='1'; .venv\Scripts\python.exe -m pytest tests/infra/test_rules_store.py -q` → FAIL
- [ ] **Step 3: 구현** — Interfaces대로. 역할은 `storage.bicep` `roleAssignments`(계정 범위 — 이 계정은 규칙 전용)와 `appconfig.bicep` 안 할당으로. `id-rules`에 ACR pull과 `monitoring` 지표 게시 권한을 기존 ID와 같은 방식으로 준다. `az bicep build --file infra/main.bicep` 경고 없음.
- [ ] **Step 4: 통과 확인** — `$env:RUN_INFRA_TESTS='1'; .venv\Scripts\python.exe -m pytest tests/infra -q` PASS(특히 `test_ops_job.py::test_ops_identity_is_least_privilege`)
- [ ] **Step 5: 커밋** — `feat(infra): 규칙 WORM 스토리지·App Configuration·job-rules`

### Task 11: 문서·장표

**Files:**
- Modify: `docs/adr/ADR-003*.md`(2026-12-22 개정 절), `docs/architecture.md`, `docs/runbook/deploy.md`(규칙 게시·전환·locked 명령과 teardown 영향), `docs/security/threat-model.md`(규칙 위·변조 행, 게시 신뢰 경계), `docs/limitations.md`, `README.md`, `docs/evidence.md`, `docs/deck/capstone-pitch.yaml` 및 PE·DNS 수가 적힌 스크립트
- Modify: spec 상태 줄 `상태: 설계 승인 대기` → `상태: 승인(2026-12-22)`
- Test: `tests/docs`, 장표 테스트

- [ ] **Step 1: 수 갱신 범위 확인** — `grep "PE 9|DNS 11|Private Endpoint 9|사설 DNS 영역 11"`로 모든 위치를 찾는다(장표 yaml 7곳 포함). 새 값은 PE +2(Blob `strul`, App Configuration), DNS +1(`privatelink.azconfig.io`; Blob 영역은 기존 것을 공유). 실제 수는 Task 10 전개 결과(`private_endpoints()` 개수, DNS 영역 목록 길이)로 확정한다.
- [ ] **Step 2: 문서 수정** — 스펙 5.8 목록대로. 규칙 저장 위치 설명은 "Git YAML → 게시 Job → Blob WORM + App Configuration 포인터"로 통일.
- [ ] **Step 3: 장표 재빌드** — `$env:PYTHONIOENCODING='utf-8'; $env:PYTHONPATH='docs/deck/tools'; .venv\Scripts\python.exe -m pitchdeck docs/deck/capstone-pitch.yaml --out docs/deck`
- [ ] **Step 4: 확인** — `pytest tests/docs tests/deck -q`(장표 테스트 위치가 다르면 그 디렉터리) PASS
- [ ] **Step 5: 커밋** — `docs: 규칙 저장소 분리 반영(ADR-003 개정·런북·위협 모델·수치)`

### Task 12: PR, CI, 라이브 전환

- [ ] **Step 1: PR** — freeman9844 토큰으로 push, `gh pr create -R freeman9844/ms-ama-04`(한국어 본문: 목표, 변경 요약, 전환 순서), `gh pr checks <N> --watch`가 tests·infra-tests·images 모두 성공할 때까지 고친다. 성공 후 `gh pr merge <N> --squash --delete-branch`, main 갱신.
- [ ] **Step 2: 이미지 배포** — runtime → console → policy → eval 순서(`python -m ops deploy`의 서비스 선택 옵션). 아직 동봉 모드: `/healthz`가 `rules_source=bundled`.
- [ ] **Step 3: 프로비저닝** — `python -m ops deploy --provision`. `azd env get-values`에 `RULES_JOB_NAME`·`APPCONFIG_ENDPOINT` 존재 확인. WORM 정책 재배포 etag 충돌이 나면 기록하고 `storage.bicep`에서 해결(별도 PR).
- [ ] **Step 4: 게시** — `python -m ops rules publish usd-v1` → `python -m ops rules publish usd-v2 --current usd-v1` → `python -m ops rules status`에서 `drift: []`, 포인터 `usd-v1 → usd-v2`.
- [ ] **Step 5: 전환** — `azd env set RULES_STORE_ENABLED true` 후 프로비저닝. 확인: `python -m ops smoke`(health:policy가 `usd-v2 (azure)`), 콘솔 신호등에서 usd-v2 판정의 `tax_bank_match_ratio`가 탈락 기준 0.5로 보임, 테스트 신청 1건 `awaiting_officer` 도달, App Configuration 요청량(시간당 6,000 미만).
- [ ] **Step 6: 시연 확인(선택)** — job-rules로 같은 이름 다른 내용 업로드 시 WORM/충돌로 거부되는 로그 1건 확보.
- [ ] **Step 7: 보고** — 사용자에게 한국어로 결과·남은 일(locked 전환은 runbook) 보고.
