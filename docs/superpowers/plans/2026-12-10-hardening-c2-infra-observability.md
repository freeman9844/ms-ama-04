# 묶음 C2 인프라 관측 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Service Bus·Foundry 계정 진단 설정을 `log-amalend`로 더하고 Log Analytics 일일 상한 2 GB를 건 뒤, 라이브 환경에 배포하고 기록한다.

**Architecture:** 기존 모듈 안 `Microsoft.Insights/diagnosticSettings` 패턴(`keyvault.bicep`·`apim.bicep`)을 따른다. 각 모듈이 `lawId`를 받는다. 배포는 `azd provision`(전체) 한 번이며, 그 전에 `azd provision --preview`(what-if)로 확인한다.

**Tech Stack:** Bicep, azd 1.40.2, PSRule for Azure(오프라인 전개 테스트 `tests/infra`).

**Spec:** `docs/superpowers/specs/2026-12-10-hardening-c-design.md`(C2 절)

## Global Constraints

- 라이브는 추가 변경만 한다. 리소스를 지우거나 바꾸지 않는다. 예외는 spec이 정한 LAW `workspaceCapping`(속성 추가) 하나다.
- what-if에 위 예외 밖의 Modify·Delete가 하나라도 보이면 배포하지 않고 사용자에게 묻는다.
- 진단 대상: Service Bus `allLogs`+`AllMetrics`, Foundry 계정 `audit`+`AllMetrics`. 대상 작업 영역은 `log-amalend`.
- LAW 일일 상한 `dailyQuotaGb: 2`.
- Foundry(Cognitive Services) 로그는 `AzureDiagnostics`만 지원하므로 `logAnalyticsDestinationType`을 두지 않는다. Service Bus는 리소스별 테이블을 지원하므로 기존 패턴대로 `'Dedicated'`.
- `gpt-5.4-mini` 배포 삭제는 되돌릴 수 없어 배포 뒤 따로 묻는다(이 계획은 지우지 않는다).
- azd 환경(`.azure`)은 메인 체크아웃에만 있다. 워크트리에는 **디렉터리 정션**(`.azure` → 메인의 `.azure`)으로 연결해 같은 환경을 쓴다. 워크트리를 지우기 전에 정션을 먼저 `[IO.Directory]::Delete(<정션 경로>)`(비재귀)로 지운다.

## Review Focus

1. Service Bus가 꺼진 환경(`serviceBusEnabled=false`, `ops pause`)에서 진단 설정이 남거나 배포가 실패함 → 모듈 안에 두어 조건을 따른다. `variant` 전개 테스트로 진단 설정이 0개임을 확인(Task 2).
2. Foundry 진단 설정이 PE·모델 배포와 동시에 PUT 되어 계정 Accepted 상태에서 실패 → 진단 설정은 계정 하위 리소스가 아닌 확장 리소스라 계정 PUT 뒤에 걸린다. what-if·배포 로그로 확인(Task 4).
3. 일일 상한 도달 시 그날 수집이 멈춤 → 부하 시험일 최대 0.92 GB의 2배 넘는 여유. 배포 기록에 상한과 해제 방법을 남김(Task 4).
4. 전체 프로비저닝이 창 상태·WAF 규칙·용량 같은 운영 값을 되돌림 → what-if에서 확인하고 예외 밖 변경이면 멈춤(Task 4).
5. `allLogs`의 Service Bus 런타임 감사 로그 양이 상한을 위협 → 배포 다음 날 수집량(`Usage` 테이블)을 확인해 기록(Task 4 끝 상태에 확인 명령을 남김).

---

### Task 1: Log Analytics 일일 상한

**Files:**
- Modify: `infra/modules/monitoring.bicep`(`law.properties`), `tests/infra/test_platform.py`

- [ ] **Step 1: 실패하는 테스트** — `test_log_analytics_has_daily_cap(closed)`: `closed.one("Microsoft.OperationalInsights/workspaces", "log-")["properties"]["workspaceCapping"] == {"dailyQuotaGb": 2}`.
- [ ] **Step 2: 실패 확인** — `$env:RUN_INFRA_TESTS='1'; pytest tests/infra/test_platform.py -k daily_cap -q -p no:cacheprovider` → FAIL(KeyError `workspaceCapping`).
- [ ] **Step 3: 구현** — `workspaceCapping: { dailyQuotaGb: 2 }`. 주석 한 줄: 근거(31일 평균 0.36·최대 0.92 GB/일).
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS.
- [ ] **Step 5: 커밋** — `feat(infra): Log Analytics 일일 상한 2 GB`

### Task 2: Service Bus 진단 설정

**Files:**
- Modify: `infra/modules/servicebus.bicep`(`param lawId string`, 리소스 `toLaw`), `infra/resources.bicep`(`serviceBus` 모듈에 `lawId: monitoring.outputs.lawId`), `tests/infra/test_messaging.py`

- [ ] **Step 1: 실패하는 테스트**
  - `test_service_bus_logs_and_metrics_go_to_workspace(closed)`: 진단 설정 중 scope+name에 `sb-`가 든 것 1개. `workspaceId`가 `/workspaces/log-amatest`로 끝나고 `logAnalyticsDestinationType == "Dedicated"`, `logs == [{"categoryGroup": "allLogs", "enabled": True}]`, `metrics == [{"category": "AllMetrics", "enabled": True}]`.
  - `test_paused_environment_has_no_service_bus_diagnostics(variant)`: 같은 조건의 진단 설정 0개(기존 `test_paused_environment_has_no_service_bus`가 쓰는 `variant`).
- [ ] **Step 2: 실패 확인** — `pytest tests/infra/test_messaging.py -q -p no:cacheprovider`(RUN_INFRA_TESTS=1) → 첫 테스트 FAIL(0개).
- [ ] **Step 3: 구현** — 이름 `to-law`, `scope: sb`. `apim.bicep`의 `toLaw`와 같은 형태에 `metrics` 추가.
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS.
- [ ] **Step 5: 커밋** — `feat(infra): Service Bus 진단 설정을 Log Analytics로`

### Task 3: Foundry 계정 진단 설정

**Files:**
- Modify: `infra/modules/foundry/account.bicep`(`param lawId string`, 리소스 `auditToLaw`), `infra/resources.bicep`(`aiAccount` 모듈에 `lawId`), `tests/infra/test_foundry.py`

- [ ] **Step 1: 실패하는 테스트** — `test_account_audit_and_metrics_go_to_workspace(closed)`: scope+name에 `ais-`가 든 진단 설정 1개(`test_audit_logs.py`의 `_diag_for` 방식). `workspaceId`가 `/workspaces/log-amatest`로 끝나고 `"logAnalyticsDestinationType" not in props`, `logs == [{"categoryGroup": "audit", "enabled": True}]`, `metrics == [{"category": "AllMetrics", "enabled": True}]`.
- [ ] **Step 2: 실패 확인** — `pytest tests/infra/test_foundry.py -k audit_and_metrics -q -p no:cacheprovider` → FAIL.
- [ ] **Step 3: 구현** — 이름 `audit-to-law`, `scope: account`. 주석 한 줄: Cognitive Services는 AzureDiagnostics 테이블만 지원해 대상 유형을 두지 않는다. 요청 본문 로그(`RequestResponse`)는 PII 위험으로 넣지 않는다.
- [ ] **Step 4: 통과 확인** — `pytest tests/infra -q -p no:cacheprovider`(RUN_INFRA_TESTS=1) 전체 PASS, `az bicep build --file infra/main.bicep --stdout > $null` 성공.
- [ ] **Step 5: 커밋** — `feat(infra): Foundry 계정 감사 로그·메트릭을 Log Analytics로`

### Task 4: 라이브 배포와 기록

**Files:**
- Modify: `docs/runbook/deploy-history.md`(끝에 `## 2026-12-10 인프라 관측 묶음 C2` 절)

- [ ] **Step 1: 환경 연결** — 워크트리에 `.azure` 정션을 만든다. `azd env get-values`가 `AZURE_ENV_NAME="amalend"`·`WINDOW_STATE="closed"`를 보이는지 확인. 창이 열려 있으면 멈추고 묻는다.
- [ ] **Step 2: what-if** — 워크트리에서 `azd provision --preview --no-prompt`. 출력을 세션 파일에 저장하고 Create·Modify·Delete를 나눠 센다.
  Expected: Create = 진단 설정 2개(`sb-…/to-law`, `ais-…/audit-to-law`), Modify = `log-amalend`의 `workspaceCapping`뿐(배포 메타데이터 noise는 따로 표시), Delete 0.
- [ ] **Step 3: 멈춤** — what-if 요약을 사용자에게 보여 주고 배포 승인을 묻는다(라이브 변경). Expected 밖이면 그 항목을 함께 보이고 묻는다.
- [ ] **Step 4: 배포** — 승인 뒤 `azd provision --no-prompt`. 걸린 시간을 기록.
- [ ] **Step 5: 확인**
  - `az monitor diagnostic-settings list --resource <sb id>`·`<ais id>` → 각 1개, 범주가 계획과 같음.
  - `az monitor log-analytics workspace show -g rg-amalend -n log-amalend --query workspaceCapping` → `dailyQuotaGb: 2`.
  - 메인 체크아웃에서 `python -m ops smoke` 성공(Job 이름 기록).
- [ ] **Step 6: 기록** — `deploy-history.md`에 범위·배포 순서·끝 상태(창 닫힘 유지)·되돌릴 때(모듈에서 리소스를 빼면 증분 배포라 남으므로 `az monitor diagnostic-settings delete`로 지우고, 상한은 `workspaceCapping.dailyQuotaGb: -1`) 그리고 다음 날 수집량 확인 KQL(`Usage | where TimeGenerated > ago(1d) | summarize sum(Quantity)/1000 by DataType`)을 남긴다.
- [ ] **Step 7: 커밋** — `docs(runbook): 묶음 C2 배포 기록`
- [ ] **Step 8: `gpt-5.4-mini`** — 배포가 IaC에 없음을 다시 확인하고(현재 호출 여부 포함) 삭제 여부를 사용자에게 따로 묻는다. 지우지 않으면 기록만 한다.
