# 워커 권한 분리 후속 보강 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** decision API 허용 목록 축소, README 정정, Cosmos 역할 할당 조건부 배포, 워커 403 경보를 한 PR로 넣고, 라이브에서 재조정·pause 경로를 검증한다.

**Architecture:** 권한 단일 출처 `infra/worker-data-grants.json`을 고치고, `cosmos.bicep` 안에서 할당 목록 해시를 azd 환경의 직전 해시와 비교해 같으면 `sqlRa`를 건너뛴다. `ops-insights.bicep`이 워커 주체 ID로 거른 KQL 경보 하나를 만든다. 라이브 검증은 병합된 main으로 provision한 뒤 콘솔·`ops pause`/`resume`으로 한다.

**Tech Stack:** Bicep(azd), Python 3.12 ops CLI, pytest(`RUN_INFRA_TESTS=1` + PSRule 펼치기), Azure Monitor scheduledQueryRules, Log Analytics KQL.

**Spec:** `docs/superpowers/specs/2026-12-24-post-rbac-hardening-design.md`

## Global Constraints

- 모든 변경은 PR → CI 통과 → squash merge. 라이브 provision은 병합된 main 커밋에서만 한다.
- `infra/worker-data-grants.json`이 권한의 단일 출처다.
- 맨 `azd provision`을 쓰지 않는다. `ops window|deploy|pause|resume`(→ `ops.azdenv.provision`)을 쓴다.
- 경보 형식은 기존 경보와 같다: severity 2, `GreaterThan 0`, `failingPeriods 1/1`, `hasEmail`이면 `ag-ops`.
- 새 경보 이름 `alert-worker-data-403`, 창·주기 `PT15M`/`PT15M`.
- azd 환경 변수 이름 `COSMOS_GRANTS_HASH`, Bicep 파라미터 `appliedCosmosGrantsHash`(main·resources), `appliedGrantsHash`(cosmos 모듈), 모듈 출력 `grantsHash`.
- 문서는 한국어, 사실과 다른 "라이브 전환 전"·"후속" 문구를 남기지 않는다. GFM 표 안 `|`는 `\|`로, 범위 `~`는 `\~`로 쓴다.
- 커밋 메시지는 UTF-8(BOM 없음) 파일로 `-F`, 끝에 `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`와 `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`.
- 커밋하지 않을 파일: `ama-origin.md`, `ama-rubric-01.md`, `checklist01*.md`, `memory261105.md`, `docs/deck/capstone-pitch-1222.pptx`.

## Review Focus

- 해시가 같아 `sqlRa`를 건너뛴 provision 뒤에도 기존 할당이 그대로 남아야 한다(증분 배포). Task 5의 두 번째 provision 뒤 `ops rbac workers status`가 `missing 0`이어야 한다.
- 새 환경(해시 없음)·매트릭스 변경·실패한 provision 뒤에는 할당이 다시 배포돼야 한다. Task 2 테스트가 해시 불일치 시 할당이 펼쳐지는지 확인한다.
- 경보 쿼리가 아직 데이터가 없는 테이블에서도 규칙 생성에 실패하지 않아야 한다(`union isfuzzy=true`). Task 3이 문자열을 확인하고 라이브 LAW에서 한 번 실행한다.
- `agent-assess`의 Blob `DeleteBlob` 403(의도한 자가 복구)과 Defender의 Foundry 403은 경보를 울리지 않아야 한다. Task 3 테스트와 라이브 쿼리로 확인한다.
- 허용 목록에서 빠진 `agent-assess`·`monitoring`이 decision API를 부르는 경로가 없어야 한다. Task 5 시나리오에서 APIM 401/403과 워커 403 0건으로 확인한다.

---

### Task 1: decision API 허용 목록 축소와 README 정정

**Files:**
- Modify: `infra/worker-data-grants.json`(`agent-assess`·`monitoring`의 `gateway`)
- Modify: `tests/infra/test_workers.py`
- Modify: `README.md:28`, `README.md:154`
- Modify: `docs/adr/ADR-014-servicebus-aca-runtime.md`(2026-12-24 개정 절), `docs/limitations.md`, `docs/security/threat-model.md`, 그 밖에 "`allowedAppIds`… 더 좁힐 수 있다(후속)" 문구가 있는 문서(`grep -rn "allowedAppIds\|더 좁힐 수" docs`)

**Interfaces:**
- Produces: `GRANTS[role]["gateway"]`가 `journey`만 `true`. `resources.bicep:1134`는 바꾸지 않는다.

- [ ] **Step 1: 실패하는 테스트** — `tests/infra/test_workers.py`에 추가:

```python
def test_only_journey_calls_decision_api():
    # DecisionClient는 activities.underwrite → _semantic(journey 인라인 단계)만 쓴다.
    assert [r for r, g in GRANTS.items() if g["gateway"]] == ["journey"]
```

- [ ] **Step 2: 실패 확인** — `$env:RUN_INFRA_TESTS=1; python -m pytest tests/infra/test_workers.py::test_only_journey_calls_decision_api -q`. 기대: FAIL(`agent-assess`, `monitoring` 포함).
- [ ] **Step 3: JSON 수정** — 두 역할의 `"gateway": true` → `false`.
- [ ] **Step 4: README** — 28행의 `, 라이브 전환 전`을 지우고 2026-12-23 라이브 반영을 배포 기록 링크(`docs/runbook/deploy-history.md`의 2026-12-23 규정 해설 항목 앵커를 실제 제목에서 확인)로 적는다. 154행 `(라이브 전환 전)`도 같은 사실로 바꾼다.
- [ ] **Step 5: 문서** — 해당 문서의 "decision API 허용 목록에 `agent-assess`·`monitoring`이 남아 있다(후속)"를 "2026-12-24 후속 보강에서 `journey`만 남김(라이브 반영은 배포 기록 참조)"으로 바꾼다. 라이브 결과 문장은 Task 5에서 채운다.
- [ ] **Step 6: 통과 확인** — `$env:RUN_INFRA_TESTS=1; python -m pytest tests/infra/test_workers.py -q` 기대: 모두 PASS(`test_worker_role_counts_follow_matrix`의 `allowedAppIds` 개수는 JSON을 따라 자동으로 맞는다). `ruff check src tests`.
- [ ] **Step 7: 커밋** — `feat(infra): decision API 허용 목록을 journey로 좁힘` (README·문서 포함).

### Task 2: Cosmos 역할 할당 조건부 배포

**Files:**
- Modify: `infra/modules/cosmos.bicep:64-77`
- Modify: `infra/resources.bicep`(param, `cosmos` 모듈 params, output)
- Modify: `infra/main.bicep`(param, resources params, output), `infra/main.bicepparam`
- Modify: `tests/infra/test_workers.py`(또는 `tests/infra/test_data.py`, Cosmos 테스트가 있는 쪽)
- Modify: `docs/runbook/deploy.md`(워커 데이터 평면 권한 절에 하위 절), `docs/adr/ADR-014-servicebus-aca-runtime.md` 개정 절에 한 문단

**Interfaces:**
- Produces: `cosmos.bicep` `param appliedGrantsHash string = ''`, `output grantsHash string`; `resources.bicep` `param appliedCosmosGrantsHash string = ''`, `output COSMOS_GRANTS_HASH string = cosmos.outputs.grantsHash`; `main.bicep` 같은 이름 param·output; `main.bicepparam` `param appliedCosmosGrantsHash = readEnvironmentVariable('COSMOS_GRANTS_HASH', '')`.

- [ ] **Step 1: 실패하는 테스트** — 세 개:

```python
def test_cosmos_grants_skip_when_hash_matches():
    template = _compile(INFRA / "modules" / "cosmos.bicep")
    [ra] = [r for r in _resources(template) if r["type"] == COSMOS_RA]
    assert "appliedGrantsHash" in ra["condition"] and "uniqueString" in json.dumps(template)
    assert "grantsHash" in template["outputs"]


def test_cosmos_grants_hash_exposed_to_azd():
    assert "COSMOS_GRANTS_HASH" in _compile(INFRA / "main.bicep")["outputs"]
    assert "readEnvironmentVariable('COSMOS_GRANTS_HASH', '')" in (INFRA / "main.bicepparam").read_text(encoding="utf-8")


def test_cosmos_grants_deploy_when_hash_differs(expand_azd):
    # 펼친 결과는 같은 자리표시 principalId로 합쳐지므로 개수 비교 대신 존재와 전달값을 본다.
    stale = expand_azd({"AZURE_ENV_NAME": "amatest", "OPERATOR_IP": "closed", "COSMOS_GRANTS_HASH": "stale"})
    assert _deployment(stale, "cosmos")["appliedGrantsHash"] == "stale"
    assert stale.of_type(COSMOS_RA)
```

해시가 같은 경우는 오프라인 펼치기에서 실제 해시를 미리 알 수 없으므로 Task 5 Step 3에서 라이브로 확인한다.

- [ ] **Step 2: 실패 확인** — `$env:RUN_INFRA_TESTS=1; python -m pytest tests/infra -q -k "cosmos_grants"` 기대: FAIL.
- [ ] **Step 3: 구현** — `cosmos.bicep`: `var grantsHash = uniqueString(string(sqlRoleAssignments))`, `sqlRa` 루프를 `[for a in sqlRoleAssignments: if (grantsHash != appliedGrantsHash) { ... }]`로, 위 주석에 "목록이 직전 성공 provision과 같으면 다시 쓰지 않는다(건당 약 25초 × 37). 강제 재적용은 `azd env set COSMOS_GRANTS_HASH \"\"`" 한 줄. 이어서 resources·main·bicepparam 연결.
- [ ] **Step 4: 통과 확인** — `$env:RUN_INFRA_TESTS=1; python -m pytest tests/infra -q` 기대: 모두 PASS. `az bicep build --file infra/main.bicep` 경고 증가 없음.
- [ ] **Step 5: 런북** — `docs/runbook/deploy.md` 워커 데이터 평면 절 끝에 "Cosmos 할당 조건부 배포" 하위 절: 동작(해시 같으면 건너뜀, 새 환경·변경·실패 뒤 재배포), 드리프트는 감지 못함 → `ops rbac workers status`로 확인, 강제 재적용 `azd env set COSMOS_GRANTS_HASH ""` 뒤 `python -m ops window open --provision`. ADR-014 개정 절에 한 문단.
- [ ] **Step 6: 커밋** — `perf(infra): Cosmos 역할 할당을 바뀌었을 때만 배포`.

### Task 3: 워커 데이터 평면 403 경보

**Files:**
- Modify: `infra/modules/ops-insights.bicep`(param, var 쿼리, 리소스 1개)
- Modify: `infra/resources.bicep:1161`(`opsInsights` params에 `workerPrincipalIds: map(items(workerPrincipalByRole), p => p.value)`, `assessPrincipalId: workerPrincipalByRole['agent-assess']`)
- Modify: `tests/infra/test_ops_job.py`(`_shared_rules`가 새 경보도 제외, 새 테스트)
- Modify: `docs/runbook/deploy.md` 또는 운영 런북의 경보 목록, `docs/limitations.md`(경보가 보지 않는 거부: Service Bus·Sandbox, Blob 읽기), `docs/cost-model.md`(규칙 1개), `docs/security/threat-model.md` 잔여 위험의 탐지 문장

**Interfaces:**
- Consumes: `resources.bicep`의 `workerPrincipalByRole`(역할 6개 → principalId, `agent-assess` 키 포함).
- Produces: `ops-insights.bicep` `param workerPrincipalIds array = []`(스펙 그대로, 값 6개), `param assessPrincipalId string = ''`(자가 복구 403 제외용); 리소스 `alert-worker-data-403`. `workerPrincipalIds`가 비면 리소스를 만들지 않는다(`if (!empty(workerPrincipalIds))`).

- [ ] **Step 1: 실패하는 테스트** — `tests/infra/test_ops_job.py`:

```python
WORKER_403 = "alert-worker-data-403"

def test_worker_data_403_alert(variant):
    [rule] = [r for r in variant.of_type("Microsoft.Insights/scheduledQueryRules") if r["name"] == WORKER_403]
    p = rule["properties"]
    q = p["criteria"]["allOf"][0]["query"]
    for table in ("CDBDataPlaneRequests", "AZKVAuditLogs", "StorageBlobLogs", "MICROSOFT.COGNITIVESERVICES"):
        assert table in q
    assert "union isfuzzy=true" in q and "DeleteBlob" in q and "403" in q
    assert (p["windowSize"], p["evaluationFrequency"], p["severity"]) == ("PT15M", "PT15M", 2)
    assert p["actions"] == _shared_rules(variant)[0]["properties"]["actions"]
```

그리고 `_shared_rules`의 제외 조건을 `r["name"] not in (CAP_ALERT, WORKER_403)`로 바꾼다. 모듈 연결 확인: `resources.bicep`을 컴파일한 `opsInsights` 모듈 params에 `workerPrincipalIds`·`assessPrincipalId`가 있는지(`test_trace_connection_waits_for_capability_host`와 같은 방식).

- [ ] **Step 2: 실패 확인** — `$env:RUN_INFRA_TESTS=1; python -m pytest tests/infra/test_ops_job.py -q` 기대: 새 테스트 FAIL.
- [ ] **Step 3: 구현** — 쿼리(열 이름은 2026-12-24 라이브 LAW에서 확인한 값):

```kusto
let ids = dynamic(<string(workerPrincipalIds)>);
let assess = '<assessPrincipalId>';
union isfuzzy=true
 (CDBDataPlaneRequests | where StatusCode == 403 and AadPrincipalId in (ids) | project TimeGenerated, svc = 'cosmos', who = AadPrincipalId, op = OperationName),
 (AZKVAuditLogs | where HttpStatusCode == 403
   | extend who = tostring(coalesce(Identity.claim.oid, Identity.claim['http://schemas.microsoft.com/identity/claims/objectidentifier']))
   | where who in (ids) | project TimeGenerated, svc = 'keyvault', who, op = OperationName),
 (StorageBlobLogs | where StatusCode == '403' and RequesterObjectId in (ids)
   | where not(RequesterObjectId == assess and OperationName == 'DeleteBlob')
   | project TimeGenerated, svc = 'blob', who = RequesterObjectId, op = OperationName),
 (AzureDiagnostics | where ResourceProvider == 'MICROSOFT.COGNITIVESERVICES' and Category == 'RequestResponse' and resultSignature_d == 403
   | extend who = tostring(parse_json(properties_s).objectId)
   | where who in (ids) | project TimeGenerated, svc = 'foundry', who, op = OperationName)
```

Bicep에서는 `'''…'''` 여러 줄 문자열 대신 `format()` 또는 문자열 보간으로 조립한다(따옴표 이스케이프는 `\'`). 설명: "워커 관리 ID의 Cosmos·Key Vault·Blob 쓰기/삭제·Foundry 403(agent-assess Blob 삭제 403 제외). 권한 매트릭스 누락 신호".

- [ ] **Step 4: 통과 확인** — `$env:RUN_INFRA_TESTS=1; python -m pytest tests/infra -q` 기대: 모두 PASS.
- [ ] **Step 5: 라이브 쿼리 문법 확인(읽기 전용)** — 펼친 결과의 쿼리에서 자리표시 ID를 실제 워커 principalId(`az identity show -g rg-amalend -n <id-wk-…> --query principalId`)로 바꿔 `az monitor log-analytics query -w <LOG_ANALYTICS_CUSTOMER_ID> --analytics-query <query> --timespan P1D`. 기대: 오류 없음, 결과 0행(12-24 이후 워커 403 0건). 결과를 리포트에 붙인다. 쿼리는 한 줄로 넘긴다(PowerShell 여러 줄 인수는 깨진다).
- [ ] **Step 6: 문서** — 위 Files의 문서 갱신. 비용은 Azure Monitor 로그 경보 15분 주기 규칙 1개의 공개 가격을 확인해 적는다.
- [ ] **Step 7: 커밋** — `feat(infra): 워커 데이터 평면 403 경보`.

### Task 4: PR과 병합(컨트롤러)

- [ ] **Step 1:** 브랜치 `feat/post-rbac-hardening` push(freeman9844 토큰, `credential.helper=!gh auth git-credential`).
- [ ] **Step 2:** `gh pr create -R freeman9844/ms-ama-04 -B main -H feat/post-rbac-hardening`(본문 UTF-8 파일).
- [ ] **Step 3:** `gh pr checks <N>` 모두 통과 → `gh pr merge <N> --squash --delete-branch` → `git checkout main` + pull.

### Task 5: 라이브 반영과 검증

실행 위치: 병합된 main 커밋. 시각은 KST로 기록. 결과는 `task-5-report.md`에, 문서는 배포 기록 브랜치 `docs/deploy-history-post-rbac`에.

- [ ] **Step 1: 첫 provision** — `python -m ops window open --acr --provision`(시간 기록). 해시가 없어 Cosmos 할당을 모두 쓴다. 이어 `az deployment group show -g rg-amalend -n cosmos --query properties.duration`, `azd env get-value COSMOS_GRANTS_HASH`가 비어 있지 않은지.
- [ ] **Step 2: 권한 확인** — `python -m ops rbac workers status` 기대 `missing 0, extra 0`(종료 0). APIM decision API 정책의 `allowedAppIds`에 워커 client ID가 `journey` 하나뿐인지(`az apim api policy show` 또는 포털 정책 XML).
- [ ] **Step 3: 두 번째 provision(G5)** — `python -m ops window close --provision`(시간 기록). `az deployment operation group list -g rg-amalend -n cosmos`에 `sqlRoleAssignments` 작업이 없고 `cosmos` 모듈 시간이 2분 미만인지. 다시 `ops rbac workers status` → `missing 0, extra 0`. 경보 `alert-worker-data-403`이 존재·활성인지(`az monitor scheduled-query show`).
- [ ] **Step 4: 재조정 시나리오(G1)** — App Gateway 시작(`az network application-gateway start`, 약 6분) → 콘솔에서 재조정을 만들 장면 셀러로 새 신청(진행 중·재조정 대기 대출이 있는 셀러는 409라 제외, 시연용 사전 대출은 손대지 않음) → 승인 → 사후 재생 → 추심 제안 `pending_officer`에서 "재조정 상담 요청도 만들기" 체크 후 승인 → 재조정 `승인`(사유) → 상태 `restructure_approved`, 결정자 `demo-operator`, 재생 완료. 재조정이 안 나오면 다른 장면 셀러로 한 번 더, 그래도 없으면 그대로 기록. 신청·대출·추심 건 ID 기록.
- [ ] **Step 5: pause 준비** — 재생 중 대출 없음, DLQ 0 확인. 검증용 신청 2건을 심사역 대기까지(콘솔 `/apply`, 데모 대출과 무관한 셀러). 하나는 철회용, 하나는 `expire_now`용.
- [ ] **Step 6: pause(G2)** — `python -m ops pause`(시간 기록, provision 3회). 콘솔에서 1건 동의 철회, 1건 `expire_now` → `job-wake` 실행이 처리해 삭제 증명 생성(시각·Job 실행 이름·증명 ID).
- [ ] **Step 7: resume** — `python -m ops resume`(시간 기록) → 밀린 outbox로 철회 건 `withdrawn` → `python -m ops smoke` 성공.
- [ ] **Step 8: 403·경보 확인** — 시나리오 시작부터 지금까지 Task 3 쿼리 실행: 0행 기대. 경보 발화 기록 없음(`az monitor activity-log` 또는 경보 기록). APIM 401/403(워커 client ID) 0건.
- [ ] **Step 9: 정리** — 검증용 신청 2건을 `ops-cleanup` 거절로 정리(2026-12-19 방식), App Gateway 정지, 배포 창 닫힘 확인.
- [ ] **Step 10: 기록 PR** — `docs/runbook/deploy-history.md`에 2026-12-24(또는 실행일) 항목: provision 시간 전후, Cosmos 작업 수, 시나리오 ID·시각, pause/resume 시간, 403·경보 결과. `docs/limitations.md`·`threat-model.md`·ADR-014의 "재조정 경로 미실행", "pause 경로 미확인", "24시간 재조회 아직" 문구를 결과로 갱신. PR → CI → 병합.
