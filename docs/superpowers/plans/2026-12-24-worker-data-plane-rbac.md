# 워커 데이터 평면 권한 분리 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 워커 6개 ID(`wk-journey`·`wk-assemble`·`wk-assess`·`wk-consent`·`wk-monitoring`·`wake`)의 Cosmos·Blob·`pseudonym-key`·Foundry·Sandbox·AI 게이트웨이 권한을 역할별 매트릭스로 줄이고, 라이브에서 옛 할당을 지워 실제로 줄었음을 확인한다.

**Architecture:** 매트릭스는 `infra/worker-data-grants.json` 한 곳에 둔다. Bicep은 `loadJsonContent()`로, 운영 도구 `ops rbac workers`는 같은 파일을 읽어 기대 할당을 만든다. 증분 배포가 남기는 옛 할당은 `prune`으로 지우고 `status`로 차이가 0인지 확인한다. 가명 키는 지연 로드로 바꿔 키 권한이 없는 역할도 시작할 수 있게 한다.

**Tech Stack:** Bicep, Python 3.12, pytest, ruff, `az` CLI(`ops.azcli.Runner`), Azure Container Apps.

**Spec:** `docs/superpowers/specs/2026-12-23-worker-data-plane-rbac-design.md`

## Global Constraints

- Cosmos 내장 역할: 읽기 `00000000-0000-0000-0000-000000000001`, 읽기·쓰기 `00000000-0000-0000-0000-000000000002`. 범위는 `container:<이름>`(`infra/modules/cosmos.bicep:72`).
- Azure 역할 ID는 `infra/resources.bicep:131-144`의 `role` 값을 쓴다(blobContributor·blobReader·kvValueReader·foundryUser·openAiUser·sandboxDataOwner).
- Metrics Publisher·AcrPull·Service Bus 권한은 바꾸지 않는다. 워커가 아닌 ID(apps·console·eval·ops·smoke·rules·appgw·keda)의 권한도 바꾸지 않는다.
- `prune`은 워커 6개 principal의 관리 대상 (자원, 역할) 할당만 지운다. 기본은 dry-run이고 `--apply`일 때만 지운다.
- 라이브 검증은 시연 장면이 없는 셀러(`SCENE_APPLICANTS`에 없는 신청자)만 쓰고, 만든 기록은 남긴다. 쓴 ID는 배포 기록에 적는다.
- 순서: 머지 → main 커밋을 `rg-amalend`에 배포 → 라이브 시나리오. 403 원인이 한두 칸이면 후속 PR, 넓으면 revert → provision.
- 인프라 테스트는 `$env:RUN_INFRA_TESTS='1'`일 때만 돈다(없으면 조용히 skip).
- 문서·스펙은 한국어. 표 안 `|`는 `\|`, 범위 `~`는 `\~`.
- 커밋 메시지는 UTF-8(BOM 없음) 파일로 `git commit -F`, 트레일러 `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`, `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`.
- 커밋하면 안 되는 추적 안 된 파일: `ama-origin.md`, `ama-rubric-01.md`, `checklist01*.md`, `memory261105.md`, `docs/deck/capstone-pitch-1222.pptx`, `docs/deck/~$capstone-pitch-1222.pptx`.

## Review Focus

1. **드문 경로의 첫 접근 403**: 동의 철회 삭제(`deletion_proofs`·Foundry 대화·Sandbox 대상 정리), 고충, 26주 재생, 사전 번역은 처음 접근할 때만 실패한다. Task 5 시나리오가 모두 덮어야 한다.
2. **키 없는 역할의 시작**: `agent-assemble`·`consent`·`wake`는 Key Vault 권한 없이 시작해야 하고, 키를 쓰는 순간에만 실패해야 한다. Task 1 테스트로 고정한다.
3. **prune의 과잉 삭제**: 워커가 아닌 ID나 Metrics Publisher·AcrPull·Service Bus 할당을 지우면 다른 앱이 깨진다. Task 3 테스트로 고정한다.
4. **옛 범위 할당 잔존**: Cosmos 데이터베이스 범위, `stData` 계정 범위 Contributor는 provision 뒤에도 남는다. `status`가 이를 extra로 보고해야 한다(Task 3 테스트).
5. **역할 목록 불일치**: 런타임에 역할이 생기거나 이름이 바뀌었는데 매트릭스에 반영되지 않으면 권한이 0이 된다. Task 2에서 `ROLES` + `wake`와 매트릭스 키를 교차 검사한다.

---

## 파일 구조

| 파일 | 책임 |
|---|---|
| `infra/worker-data-grants.json` (새) | 역할 → 권한 매트릭스(단일 원천) |
| `infra/resources.bicep` | 매트릭스에서 각 모듈 할당과 APIM `allowedAppIds` 생성 |
| `src/orchestrator/journey/activities.py` · `adapters.py` | 가명 키 지연 로드(`Deps.key()`) |
| `src/orchestrator/journey/monitoring.py` · `monitoring_collections.py` · `pretranslate.py` | `deps.key()` 사용 |
| `src/ops/worker_rbac.py` (새) | 기대 할당 계산, 라이브 조회, 차이, 삭제 |
| `src/ops/cli.py` | `rbac workers status\|prune [--apply]` |
| `tests/orchestrator/…`(기존 위치), `tests/infra/test_workers.py`·`test_platform.py`·`test_console.py`, `tests/ops/test_worker_rbac.py` (새) | 테스트 |
| 문서: `docs/limitations.md`, `docs/security/threat-model.md`, `docs/adr/ADR-014-servicebus-aca-runtime.md`, `docs/runbook/deploy.md`, `docs/architecture.md`, `docs/evidence.md`, `docs/runbook/deploy-history.md` | 갱신 |

---

### Task 1: 가명 키 지연 로드

**Files:**
- Modify: `src/orchestrator/journey/activities.py:127-160`(Deps), `:536`, `:624`
- Modify: `src/orchestrator/journey/adapters.py:398-404`, `:440`
- Modify: `src/orchestrator/journey/monitoring.py:136`, `monitoring_collections.py:133`, `pretranslate.py:76`
- Test: 기존 adapters/Deps 테스트 파일(`tests` 아래 `build_deps` 또는 `load_pseudonym_key`를 테스트하는 파일, 없으면 `tests/orchestrator/test_pseudonym_key.py` 새로)

**Interfaces:**
- Produces: `Deps.pseudonym_key: bytes | Callable[[], bytes]`(필드 이름 유지, 기존 `bytes` 생성자 호환), `Deps.key(self) -> bytes`(callable이면 호출 결과, 아니면 그대로).
- Produces: `adapters.lazy_pseudonym_key(env: Mapping[str, str], credential: Any) -> Callable[[], bytes]`. 처음 호출할 때 한 번만 `load_pseudonym_key`를 부르고 결과를 캐시한다(`functools.cache` 등).

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_build_deps_does_not_read_key_vault_at_startup(monkeypatch):
    calls = []
    monkeypatch.setattr(adapters, "load_pseudonym_key", lambda env, cred: calls.append(1) or b"k")
    key = adapters.lazy_pseudonym_key({}, object())
    assert calls == []
    assert key() == b"k" and key() == b"k"
    assert calls == [1]

def test_deps_key_accepts_bytes_or_loader():
    assert make_deps(pseudonym_key=b"x").key() == b"x"
    assert make_deps(pseudonym_key=lambda: b"y").key() == b"y"
```
(`make_deps`는 그 테스트 파일이 이미 쓰는 Deps 생성 헬퍼, 없으면 필수 필드를 채우는 작은 헬퍼)

- [ ] **Step 2: 실패 확인** — `.venv\Scripts\python.exe -m pytest <테스트 파일> -q -p no:warnings` → `lazy_pseudonym_key`·`key` 없음으로 FAIL.

- [ ] **Step 3: 구현** — `Deps.key()`, `lazy_pseudonym_key` 추가. `_assemble`은 `pseudonym_key=lazy_pseudonym_key(env, credential)`. 다섯 호출 지점(`activities.py:536·624`, `monitoring.py:136`, `monitoring_collections.py:133`, `pretranslate.py:76`)을 `deps.key()`로 바꾼다. 콘솔(`src/console`)은 바꾸지 않는다.

- [ ] **Step 4: 통과 확인** — `.venv\Scripts\python.exe -m pytest tests -q -p no:warnings -x --ignore=tests/infra` → 모두 PASS. `.venv\Scripts\python.exe -m ruff check src tests` → 문제 없음.

- [ ] **Step 5: 커밋** — `refactor(runtime): 가명 키를 처음 쓸 때 읽기`

---

### Task 2: 권한 매트릭스와 Bicep 배선

**Files:**
- Create: `infra/worker-data-grants.json`
- Modify: `infra/resources.bicep:216-234`(주석·변수), `:265`, `:314`, `:417`, `:469-470`, `:1119-1127`(APIM), `:1258`
- Modify: `tests/infra/test_console.py:35-43`(`_fold_workers`), `tests/infra/test_platform.py:30-43`, `tests/infra/test_workers.py:237-243`
- Test: `tests/infra/test_workers.py`

**Interfaces:**
- Produces: `infra/worker-data-grants.json` 모양(Task 3이 읽는다):
- 참고: 아래 예시와 테스트 코드의 값은 코드 근거로 고치기 전 것이다. 실제 값은 `infra/worker-data-grants.json`이 기준이다.

```json
{
  "journey": {
    "cosmos": {"applications": "write", "consents": "write", "classifications": "write", "loans": "read", "alerts": "read"},
    "blob": "contributor", "pseudonymKey": true, "foundry": true, "sandbox": true, "gateway": true
  }
}
```

  - 키는 `journey`, `agent-assemble`, `agent-assess`, `consent`, `monitoring`, `wake` 6개.
  - `cosmos` 값은 `"read"|"write"`, `blob`은 `"reader"|"contributor"`, 나머지는 bool.
  - 초기 값은 스펙 매트릭스 표를 그대로 옮긴다(wake에 `deletion_proofs: write` 포함).
  - `gateway`는 journey·agent-assess·monitoring만 true다. consent·wake는 삭제 정리만 하므로 false, agent-assemble은 false다.
  - 코드에서 다른 사실을 찾으면 값을 고치고, 그 근거(파일:줄)를 PR 설명에 적는다.
- Produces: Bicep 변수 `workerDataGrants`(`loadJsonContent('worker-data-grants.json')`)와 `workerClientByRole`(역할 → clientId, `workerPrincipalByRole` 옆).

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/infra/test_workers.py`)

```python
GRANTS = json.loads((INFRA / "worker-data-grants.json").read_text(encoding="utf-8"))

def test_worker_data_grants_cover_runtime_roles():
    assert set(GRANTS) == set(ROLES)  # ROLES에 "wake"가 있다
    for role, g in GRANTS.items():
        assert set(g) == {"cosmos", "blob", "pseudonymKey", "foundry", "sandbox", "gateway"}, role
        assert set(g["cosmos"].values()) <= {"read", "write"} and g["blob"] in {"reader", "contributor"}, role

def test_llm_free_assemble_role_gets_no_model_or_key():
    a = GRANTS["agent-assemble"]
    assert (a["pseudonymKey"], a["foundry"], a["sandbox"], a["gateway"]) == (False, False, False, False)
    assert set(a["cosmos"]) == {"applications", "consents", "classifications"}

def test_worker_cosmos_grants_are_container_scoped(closed):
    worker_scopes = {a["properties"]["scope"].rsplit("/", 1)[-1] for a in closed.of_type(COSMOS_RA)
                     if "/colls/" in a["properties"]["scope"]}
    expected = {c for g in GRANTS.values() for c in g["cosmos"]} | {"consent_commands"}
    assert worker_scopes == expected

def test_worker_data_modules_no_longer_map_all_workers():
    modules = {m.get("name"): m for m in _resources(_compile(INFRA / "resources.bicep"))}
    for module in ("cosmos", "storage-data", "keyvault", "foundry-account", "sandbox-group", "apim"):
        params = json.dumps(modules[module]["properties"]["parameters"])
        assert "workerDataGrants" in params, module
```

`test_sandbox_grants_are_limited_to_workers_and_eval`(`:237`)은 `workerDataGrants`의 `sandbox` 필터를 확인하도록 바꾼다. `test_platform.py:37`의 `("workers", "kvValueReader")` 기대도 매트릭스 기반 할당을 보도록 바꾼다. `_fold_workers`는 Metrics Publisher·AcrPull처럼 여전히 6개 모두에 주는 권한에만 쓴다.

- [ ] **Step 2: 실패 확인** — `$env:PATH="$HOME\.azure\bin;$env:PATH"; $env:RUN_INFRA_TESTS='1'; $env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe -m pytest tests/infra/test_workers.py tests/infra/test_platform.py -q -p no:warnings` → 새 테스트 FAIL.

- [ ] **Step 3: 구현** — JSON 작성. `resources.bicep`에서 각 모듈 할당을 `workerDataGrants`로 만든다.
  - Cosmos: 역할마다 컨테이너별 `{ principalId, roleDefinitionGuid: read→…0001 / write→…0002, scope: 'container:<이름>' }`. `flatten(map(items(workerDataGrants), r => map(items(r.value.cosmos), c => …)))` 형태.
  - `stData`: `blob`에 따라 blobReader 또는 blobContributor.
  - Key Vault: `pseudonymKey`가 true인 역할에만 `pseudonym-key` kvValueReader.
  - Foundry 계정: `foundry`가 true인 역할에만 foundryUser + openAiUser.
  - Sandbox Group: `sandbox`가 true인 역할에만 sandboxDataOwner.
  - APIM `allowedAppIds`: `gateway`가 true인 역할의 clientId + eval.
  - `:216` 주석을 "데이터 권한은 `worker-data-grants.json` 매트릭스, Service Bus는 `workerBusGrants`"로 고친다.

- [ ] **Step 4: 통과 확인** — Step 2 명령과 `tests/infra/test_console.py tests/infra/test_foundry.py tests/infra/test_gateway.py tests/infra/test_data.py` 전체 → PASS(약 3분 이상).

- [ ] **Step 5: 커밋** — `feat(infra): 워커 데이터 평면 권한을 역할별 매트릭스로 분리`

---

### Task 3: `ops rbac workers status|prune`

**Files:**
- Create: `src/ops/worker_rbac.py`
- Modify: `src/ops/cli.py`(파서 + `main` 분기)
- Test: `tests/ops/test_worker_rbac.py`

**Interfaces:**
- Consumes: `infra/worker-data-grants.json`(Task 2). `ops.azdenv.get_env(runner)`의 `AZURE_ENV_NAME`·`AZURE_RESOURCE_GROUP`·`DATA_STORAGE_NAME`·`KEYVAULT_NAME`·`COSMOS_ENDPOINT`(계정 이름은 호스트 첫 레이블)·`COSMOS_DATABASE`·`AI_ACCOUNT_NAME`·`SANDBOX_GROUP_NAME`. `ops.azcli.subscription_runner`.
- Produces:
  - `@dataclass(frozen=True) class Grant: principal_id: str; scope: str; role: str; cosmos: bool` (`scope`는 소문자 정규화한 전체 리소스 ID, `role`은 역할 정의 GUID).
  - `@dataclass(frozen=True) class Live: grant: Grant; assignment_id: str`
  - `expected_grants(grants: dict, principals: dict[str, str], ids: ResourceIds) -> set[Grant]`
  - `live_grants(az: Runner, principals: dict[str, str], ids: ResourceIds) -> list[Live]`. 관리 대상 범위·역할만 돌려준다.
  - `diff(expected: set[Grant], live: list[Live]) -> tuple[set[Grant], list[Live]]` → (missing, extra)
  - `status(runner: Runner) -> tuple[set[Grant], list[Live]]`, `prune(runner: Runner, *, apply: bool) -> list[Live]`(지운 또는 지울 목록)
- 워커 principal: 역할 → `id-wk-journey|wk-assemble|wk-assess|wk-consent|wk-monitoring-<env>`, `wake` → `id-wake-<env>`. `az identity show -g <rg> -n <이름> --query principalId -o tsv`로 조회한다.
- 관리 대상:
  - Cosmos SQL 할당: 계정 안 모든 범위.
  - `stData` 계정: blobContributor·blobReader.
  - `<kv>/secrets/pseudonym-key`: kvValueReader.
  - Foundry 계정: foundryUser·openAiUser.
  - Sandbox Group: sandboxDataOwner.
  - 이 밖의 (범위, 역할)은 보지도 지우지도 않는다.
- az 호출:
  - Azure RBAC 조회: `az role assignment list --assignee <pid> --all -o json`
  - Cosmos 조회: `az cosmosdb sql role assignment list -a <acct> -g <rg> -o json`
  - Azure RBAC 삭제: `az role assignment delete --ids <id>`
  - Cosmos 삭제: `az cosmosdb sql role assignment delete -a <acct> -g <rg> --role-assignment-id <name> --yes`
- CLI 출력:
  - `status`: `missing N, extra M`과 항목별 한 줄(역할 이름, 범위 끝 두 단계, 역할 GUID). 차이가 있으면 종료 코드 2.
  - `prune`: dry-run이면 "지울 할당 M건(--apply로 실행)", `--apply`면 "지운 할당 M건". 끝나고 missing이 있으면 `azd provision` 안내와 함께 종료 코드 2. (최종 리뷰에서 변경: missing이 있으면 `--apply`는 삭제를 거부하고 `--force`로만 지운다.)

- [ ] **Step 1: 실패하는 테스트 작성** — 가짜 `Runner`(명령 인자 → JSON 문자열 사전, 호출 기록)로:
  - `test_status_reports_old_database_scope_cosmos_as_extra`: Cosmos 목록에 `…/dbs/lending` 범위 `…0002` 할당이 있고 매트릭스엔 컨테이너 범위만 → extra 1건, 범위가 `/dbs/lending`.
  - `test_status_reports_account_blob_contributor_for_reader_role_as_extra`: agent-assess에 `stData` blobContributor + blobReader → extra는 blobContributor 1건.
  - `test_prune_ignores_unmanaged_roles_and_principals`: 워커의 Metrics Publisher·AcrPull·Service Bus 할당, 콘솔 principal의 Cosmos 할당이 있어도 extra 0, 삭제 호출 0.
  - `test_prune_dry_run_deletes_nothing_and_apply_deletes_extras`: dry-run → `delete` 호출 0. `apply=True` → extra 수만큼 `az role assignment delete --ids …`·`az cosmosdb sql role assignment delete …` 호출.
  - `test_missing_grant_is_reported`: 매트릭스의 journey `loans` read 할당이 라이브에 없으면 missing 1건.
  - `test_cli_status_exit_code_2_on_diff`: `cli.main(["rbac", "workers", "status"], runner=fake)` → 2.

- [ ] **Step 2: 실패 확인** — `.venv\Scripts\python.exe -m pytest tests/ops/test_worker_rbac.py -q -p no:warnings` → import 오류로 FAIL.

- [ ] **Step 3: 구현** — 위 인터페이스대로 작성. 범위는 비교 전에 소문자로 만든다. Cosmos 역할 정의 ID는 끝 GUID만 비교한다.

- [ ] **Step 4: 통과 확인** — 같은 명령 PASS. `.venv\Scripts\python.exe -m pytest tests/ops -q -p no:warnings` 전체 PASS. `ruff check src/ops tests/ops` 통과.

- [ ] **Step 5: 커밋** — `feat(ops): 워커 데이터 평면 할당 status·prune`

---

### Task 4: 문서와 PR

**Files:**
- Modify:
  - `docs/limitations.md`: 16·45·289행. 289행 체크박스는 Task 5 뒤에 체크하지 말고, 해소한 부분과 남는 한계로 나눠 쓴다.
  - `docs/security/threat-model.md:179`
  - `docs/adr/ADR-014-servicebus-aca-runtime.md`: 새 절 "2026-12-24 개정: 워커 데이터 평면 권한 분리"
  - `docs/adr/README.md`(개정 표기가 있으면)
  - `docs/runbook/deploy.md`: provision 뒤 `ops rbac workers prune --apply` → `status` 차이 0 절차
  - `docs/architecture.md`(ID·권한 설명)
  - `docs/evidence.md`(보안 근거 행)
  - `README.md`(ops 명령 표가 있으면)
- Add: `docs/superpowers/specs/2026-12-23-worker-data-plane-rbac-design.md`, 이 계획 파일

남는 한계로 적을 것:
- `stData`는 계정 범위다(동적 컨테이너, ABAC 미적용). eval-reports 컨테이너도 Blob 권한이 있는 워커가 볼 수 있다.
- `wake`는 유지보수 sweep이라 권한이 넓다.
- Foundry 계정은 공유한다.
- `ops pause` 상태의 `job-wake` 직접 처리 경로는 검증하지 않았다.

- [ ] **Step 1: 문서 갱신** 후 `$env:PYTHONIOENCODING='utf-8'; .venv\Scripts\python.exe -m pytest tests/docs -q -p no:warnings` → PASS.
- [ ] **Step 2: 전체 테스트** — `.venv\Scripts\python.exe -m pytest tests -q -p no:warnings` + 인프라 테스트(Task 2 Step 4 명령) → PASS.
- [ ] **Step 3: 커밋·PR** — 브랜치 `feat/worker-data-plane-rbac`.
  1. `$env:GH_TOKEN = gh auth token -u freeman9844`
  2. `git -c credential.helper= -c "credential.helper=!gh auth git-credential" push -u origin feat/worker-data-plane-rbac`
  3. `gh pr create -R freeman9844/ms-ama-04 -F <본문 파일>`. 본문에 매트릭스 변경 근거를 적는다.
  4. `gh pr checks <N> --watch`가 모두 녹색이면 `gh pr merge <N> --squash --delete-branch`.
  5. main을 pull하고 로컬 브랜치를 지운다.

---

### Task 5: 라이브 롤아웃과 검증

**Files:**
- Modify: `docs/runbook/deploy-history.md`(새 항목), 필요하면 `docs/limitations.md`(관찰 결과)

- [ ] **Step 1: 배포** — main에서 기존 런북 순서로 진행한다: 배포 창 열기 → `azd provision` → `python -m ops deploy runtime`(지연 로드 이미지) → 창 닫기. 성공을 확인한다.
- 참고: 아래 예상 목록보다 `infra/worker-data-grants.json`과 실제 dry-run 결과가 우선한다.
- [ ] **Step 2: 정리** — `python -m ops rbac workers prune`(dry-run) 목록을 확인한다. 옛 데이터베이스 범위 Cosmos 할당, `stData` Contributor(assess), assemble의 Foundry·Sandbox 할당, assemble·consent·wake의 키 할당이 보여야 한다. 그다음 `--apply`를 실행하고, `python -m ops rbac workers status`가 `missing 0, extra 0`인지 확인한다.
- [ ] **Step 3: 시나리오** — 시연 장면이 없는 셀러만 쓴다. 각 시나리오의 ID와 결과를 기록한다.
  1. `python -m ops smoke`
  2. 신청 1건을 처음부터 결정까지(assemble·assess·policy 포함)
  3. 동의 철회 → 원본 삭제와 삭제 증명
  4. 고충 접수 → 결정
  5. 사후 26주 재생(early-warning·collections·재조정 결정)
  6. 사전 번역 1건
- [ ] **Step 4: 403 확인** — 시나리오 직후 App Insights·진단 로그에서 Cosmos 403(substatus 5301), Key Vault 403, Blob 403, Foundry 401·403 건수를 KQL로 센다(기존 `ops.kql` 재사용). 0이 아니면 원인 칸을 특정해 후속 PR을 내거나, 원인이 넓으면 revert → provision한다. 24시간 뒤 같은 쿼리로 다시 센다(관문 아님).
- [ ] **Step 5: 기록 PR** — `deploy-history.md`에 "2026-12-24 워커 데이터 평면 권한 분리(PR #N, `<커밋>`)" 항목을 쓴다. 내용: prune 건수, status 결과, 시나리오 ID·결과, 403 건수. 같은 PR 흐름으로 머지한다.
