# 기술 문서 정합(묶음 3) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 심사자가 읽는 기술 문서 9곳을 현재 Bicep·실측·배포 기록과 맞추고, 다시 낡기 쉬운 4곳은 원천 대조 문서 테스트로 CI가 잡게 한다.

**Architecture:** 제품·인프라 코드는 바꾸지 않는다. 문서 문장을 리포 안 원천(Bicep, `ops/reports`, ADR, 배포 기록)에 근거해 고치고, `tests/docs/test_docs.py`에 원천 파일을 읽어 문서와 대조하는 테스트 4개를 더한다. 테스트가 있는 항목은 RED → 문서 수정 → GREEN 순서로 간다.

**Tech Stack:** Markdown(한국어), pytest(`tests/docs/test_docs.py`), Bicep 파일은 읽기만 한다.

**Spec:** `docs/superpowers/specs/2026-12-25-tech-docs-accuracy-design.md`

## Global Constraints

- 문서는 한국어, CRLF, UTF-8(BOM 없음). 편집 뒤 CRLF를 유지한다.
- 범위 물결은 `\~`, 표 셀 안 리터럴 파이프는 `\|`(백틱 안에서도).
- 수정 금지: `docs/deck/**`, `docs/demo/**`, Q&A 은행, `docs/thought-leadership*.md`, `blog/**`, `docs/runbook/deploy-history.md`의 과거 기록, `eval/reports/**`, `ops/reports/**`.
- 수치·상태는 리포 안 원천을 링크하거나 경로로 인용한다. 새 수치를 만들지 않는다.
- macro F1 0.778·0.920은 값을 바꾸지 않고 "옛 정의" 표시만 붙인다.
- README는 200행 이하(`test_readme_is_an_entry_page`).
- 커밋: `git -c core.autocrlf=false commit`, trailer `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`, `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`.
- push·PR은 freeman9844 토큰(`$env:GH_TOKEN = gh auth token -u freeman9844`)으로 하고 `gh auth switch`는 쓰지 않는다.
- 테스트 실행: `.\.venv\Scripts\python.exe -m pytest`.

## Review Focus

- 문서에 새 앵커 링크를 넣을 때 한글 제목 슬러그가 틀리면 `test_anchor_links_resolve`가 잡는다. 배포 기록 앵커는 아래 확인값을 그대로 쓴다.
- 백틱 안 리포 경로(`docs/...`, `infra/...`)는 `test_repo_paths_exist`가 존재를 검사한다. 오타 경로를 넣지 않는다.
- 비용 기준값 테스트는 "비용 기준값은 … ($x)" 형태만 센다. 71행을 이력 문장으로 바꿀 때 이 형태가 남으면 실패한다.
- 장애 도메인 행 추가 시 표 열 수(5열)를 맞춘다. 셀 안 `|`는 escape한다.
- macro F1 표시를 붙일 때 장표와 같은 숫자(0.778·0.920)가 그대로 남아 있는지 diff로 확인한다.

## 확인된 원천 값(빌더 확인 완료)

- `infra/modules/appgw.bicep` `var chatTextExclusion`: `SQLI` 942430, `MS-ThreatIntel-SQLI` 99031005 (DRS 2.2).
- `infra/modules/aca-env.bicep:33` `zoneRedundant: false`, `infra/modules/cosmos.bicep:28` 단일 `locations`·`isZoneRedundant: false`.
- Cosmos 공유: `infra/resources.bicep:513,523`이 앱 Cosmos 계정(`cosmos.outputs.name`)을 Foundry 프로젝트 연결에 넘기고, `infra/modules/foundry/caphost.bicep:25`가 이를 `threadStorageConnections`로 쓴다. 즉 앱 상태와 Foundry 에이전트 스레드가 한 계정을 공유한다(사실, 행에 적는다).
- APIM: `infra/modules/apim.bicep:37,42` Developer·classic `virtualNetworkType: 'Internal'`. Microsoft Learn [API Management virtual network concepts](https://learn.microsoft.com/azure/api-management/virtual-network-concepts): classic VNet 주입(internal)은 Developer·Premium만, v2에서 게이트웨이 VNet 주입은 Premium v2만이고 생성 시에만 설정, Standard v2는 아웃바운드 통합만(게이트웨이 공개).
- business-case:248 "판정 불변"은 섀도 비교 표의 "판정이 바뀌지 않은 쌍 16개"라는 뜻이다. 규칙 저장소 불변성과 무관하므로 고치지 않는다.
- 배포 기록 앵커: `runbook/deploy-history.md#2026-12-22-규칙-저장소-전환pr-163-9d961ed0`, `runbook/deploy-history.md#2026-12-24-rbac-분리-후속-보강-라이브-검증pr-172-2c53c07b`(README에서는 `docs/` 접두).
- README:26의 원천 파일: `docs/diagrams/architecture-v4-en/spec.md`·`facts.json`, `docs/diagrams/architecture-v4-en-agents/spec.md`·`facts.json`.

---

### Task 1: 위협 모델 D3 ↔ WAF 제외

**Files:**
- Modify: `docs/security/threat-model.md:98`
- Test: `tests/docs/test_docs.py`(파일 끝)

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_threat_model_d3_names_every_waf_exclusion():
    bicep = (ROOT / "infra" / "modules" / "appgw.bicep").read_text(encoding="utf-8")
    block = bicep.split("var chatTextExclusion", 1)[1].split("\n]\n", 1)[0]
    ids = re.findall(r"ruleId: '(\d+)'", block)
    groups = re.findall(r"ruleGroupName: '([^']+)'", block)
    assert ids and groups
    threat = _text(ROOT / "docs" / "security" / "threat-model.md")
    row = next(l for l in threat.splitlines() if l.startswith("| D3 |"))
    for token in ids + groups:
        assert token in row, token
    assert "오탐 조정을 하지 않았다" not in row
```

- [ ] **Step 2: RED 확인** — `.\.venv\Scripts\python.exe -m pytest tests/docs/test_docs.py::test_threat_model_d3_names_every_waf_exclusion -q` → `942430` AssertionError로 FAIL.
- [ ] **Step 3: D3 대응 셀 수정** — "현재는 오탐 조정을 하지 않았다"를 #169(`cfa9a6a3`)에서 채팅 본문(`chatTextExclusion`, DRS 2.2)에 대해 `SQLI` 942430·`MS-ThreatIntel-SQLI` 99031005만 제외했고 다른 규칙은 조정 전이라는 문장으로 바꾼다. ADR-011 링크와 상태 "부분 완화"는 유지.
- [ ] **Step 4: GREEN 확인** — 같은 명령 PASS.
- [ ] **Step 5: 커밋** — `docs: 위협 모델 D3에 채팅 본문 WAF 제외 반영`

### Task 2: 장애 도메인·확장 경로(17·18)

**Files:**
- Modify: `docs/architecture.md` 장애 도메인 표(361\~368행), 확장 경로 처리량 행(375행)
- Test: `tests/docs/test_docs.py`

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_failure_domains_list_non_zone_redundant_platforms():
    modules = ROOT / "infra" / "modules"
    arch = _text(ROOT / "docs" / "architecture.md")
    section = arch.split("## 장애 도메인", 1)[1].split("\n## ", 1)[0]
    rows = {l.split("|")[1].strip(): l for l in section.splitlines() if l.startswith("| ")}
    expected = {
        "Container Apps 환경": ("aca-env.bicep", "zoneRedundant: false"),
        "Cosmos DB": ("cosmos.bicep", "isZoneRedundant: false"),
    }
    for label, (bicep, marker) in expected.items():
        if marker in (modules / bicep).read_text(encoding="utf-8"):
            assert label in rows, label
            assert f"infra/modules/{bicep}" in rows[label], label
```

- [ ] **Step 2: RED 확인** — `...::test_failure_domains_list_non_zone_redundant_platforms` → `Container Apps 환경` AssertionError로 FAIL.
- [ ] **Step 3: 표에 두 행 추가**(Service Bus 행 앞, 5열)
  - `Container Apps 환경`: 영향 = 영역 장애 시 워커·콘솔·job 전체 중단. 격리 = 단일 환경, `zoneRedundant: false`(`infra/modules/aca-env.bicep`), 영역 중복은 환경 재생성이 필요한 운영 전환 과제. 실측 = 없음(영역 장애 미재현).
  - `Cosmos DB`: 영향 = 진실의 원천(신청·실행·outbox)과 Foundry 에이전트 스레드 저장(`threadStorageConnections`)이 한 계정이라 리전·영역 장애 시 심사 전체 중단. 격리 = 단일 리전·`isZoneRedundant: false`(`infra/modules/cosmos.bicep`), Foundry 연결은 `infra/modules/foundry/caphost.bicep`. 실측 = 없음.
- [ ] **Step 4: 확장 경로 처리량 행의 "확장" 셀 수정** — "먼저 모델·게이트웨이 TPM 쿼터(`gw-analyst` 250k TPM) 상향, 그다음 복제본 상한·동시성 상향" 순서로 쓰고, 근거로 `ops/reports/load-20261219003724/report.md`(assess 동시 14 → 429 447건)와 R21 상한(`wk-agent-assess` 4)을 든다.
- [ ] **Step 5: GREEN 확인** — 테스트 PASS.
- [ ] **Step 6: 커밋** — `docs: 장애 도메인에 ACA 환경·Cosmos 행, 확장 순서 정정`

### Task 3: 비용 기준값 하나(23)

**Files:**
- Modify: `docs/cost-model.md:71`
- Test: `tests/docs/test_docs.py`

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_cost_model_declares_one_baseline_matching_summary():
    text = _text(ROOT / "docs" / "cost-model.md")
    declared = re.findall(r"비용 기준값은 [^\n$]*?\(\$(\d+\.\d+)\)", text)
    summary = re.search(r"^\| 건당 AI 비용 \| \*\*\$(\d+\.\d+)\*\*", text, re.M).group(1)
    assert declared == [summary]
```

- [ ] **Step 2: RED 확인** — `declared == ['0.2804', '0.2430']`로 FAIL.
- [ ] **Step 3: 71행 수정** — "이 문서의 비용 기준값은 12/09 값($0.2804)이다"를 "12/09 값($0.2804)은 12/19 재측정 전까지의 기준값(이력)이다" 꼴로 바꾼다. "비용 기준값은"이라는 선언 표현을 쓰지 않는다. 11/30 $0.2126 이력 문구와 분해 링크는 유지.
- [ ] **Step 4: GREEN 확인** — PASS.
- [ ] **Step 5: 커밋** — `docs: 비용 모델 현행 기준값을 12/19 하나로 정리`

### Task 4: README 심사자 경로·규칙 저장소(16·24)와 business-case 불변 표현

**Files:**
- Modify: `README.md:26`, `README.md:101`, README에 "심사자 읽는 순서" 절 추가(`## 비즈니스 케이스` 앞 또는 `## 문서 지도` 앞 — 빌더 판단)
- Modify: `docs/business-case.md:35`, `docs/business-case.md:163`(248행은 그대로)
- Test: `tests/docs/test_docs.py`

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_readme_fact_sources_are_repo_paths():
    readme = _text(ROOT / "README.md")
    mentions = re.findall(r"`([^`\s]*(?:spec\.md|facts\.json))`", readme)
    assert mentions
    for m in mentions:
        assert "/" in m and (ROOT / m).is_file(), m
```

- [ ] **Step 2: RED 확인** — `spec.md` AssertionError로 FAIL.
- [ ] **Step 3: README:26 수정** — 마지막 문장을 "구성도 사실 원천은 `docs/diagrams/architecture-v4-en/spec.md`·`docs/diagrams/architecture-v4-en/facts.json`(as-built)과 `docs/diagrams/architecture-v4-en-agents/spec.md`·`docs/diagrams/architecture-v4-en-agents/facts.json`(에이전트)이고, 현행 사실의 기준은 [architecture.md](docs/architecture.md)다" 꼴로 바꾼다.
- [ ] **Step 4: README:101 수정** — "라이브 전환·실측은 아직 없다"를 2026-12-22 라이브 전환 완료·drift 없음으로 바꾸고 `docs/runbook/deploy-history.md#2026-12-22-규칙-저장소-전환pr-163-9d961ed0`에 링크. WORM unlocked·App Configuration Developer SKU 한계 문구는 유지.
- [ ] **Step 5: "심사자 읽는 순서" 절 추가** — 6줄 이내 번호 목록: ① [근거 색인](docs/evidence.md)(루브릭 항목별 근거) ② [아키텍처](docs/architecture.md) ③ [한계](docs/limitations.md) ④ [위협 모델](docs/security/threat-model.md) ⑤ [비용 모델](docs/cost-model.md) ⑥ [ADR 색인](docs/adr/README.md). 각 줄에 무엇을 확인하는지 한 구.
- [ ] **Step 6: business-case:35·163 수정** — "불변"을 "버전별 보존(Blob 시간 기반 WORM 1825일, 지금은 unlocked라 잠그기 전까지는 삭제 가능)" 수준의 실제 보장으로 바꾸고 [한계](limitations.md#규칙-저장소)를 링크한다(앵커 존재 확인).
- [ ] **Step 7: GREEN 확인** — 새 테스트와 `test_readme_is_an_entry_page`·`test_anchor_links_resolve`·`test_repo_paths_exist` PASS.
- [ ] **Step 8: 커밋** — `docs: README 심사자 경로·규칙 저장소 상태 정정`

### Task 5: 표시·서술 항목(19·20·22) — 테스트 없음

**Files:**
- Modify: `docs/limitations.md:122,247,305`, `docs/evidence.md:47-48`, `docs/agents.md:51-55`, `docs/adr/ADR-005-classification-model.md:117`

- [ ] **Step 1: macro F1 표시(20)** — 0.778·0.920이 나오는 각 위치에 "(옛 정의: 2026-12-20 `c5f3db8f` 이전, 예측에만 나온 라벨 제외, 새 정의로 재계산 안 함)"를 붙인다. evidence.md에는 재계산하지 않은 이유(gold에 `unclassified_in` 없음, 예측별 원자료 없음)를 한 문장으로 둔다. 숫자는 바꾸지 않는다.
- [ ] **Step 2: pause 실측(22)** — limitations.md:247을 펜스 추가 뒤 라이브 실측 `ops pause` 1,726초·`ops resume` 468초, 펜스 상태에서 job-wake가 동의 명령 처리 확인으로 바꾸고 [ADR-014](adr/ADR-014-servicebus-aca-runtime.md)와 `runbook/deploy-history.md#2026-12-24-rbac-분리-후속-보강-라이브-검증pr-172-2c53c07b`를 링크한다. 907·466초는 "펜스 전 이력"으로 남긴다. 값은 ADR-014:127-130과 대조한다.
- [ ] **Step 3: APIM 전환(19)** — limitations.md:305에 "지금은 Developer·classic 내부 VNet 주입(`infra/modules/apim.bicep`)이라 v2 전환은 SKU 변경이 아니라 새 인스턴스 이전이다. 같은 내부 게이트웨이를 원하면 Premium v2 VNet 주입(생성 시에만 설정), Standard v2는 아웃바운드 통합만 되고 게이트웨이가 공개된다(인바운드 private endpoint로 보완). 서브넷 위임·DNS·App Gateway 백엔드 변경이 따른다"를 Microsoft Learn 링크와 함께 덧붙인다.
- [ ] **Step 4: 확인** — `git diff` 로 0.778·0.920 숫자가 그대로인지, `.\.venv\Scripts\python.exe -m pytest tests/docs -q` PASS.
- [ ] **Step 5: 커밋** — `docs: macro F1 옛 정의 표시, pause 라이브 실측, APIM v2 이전 범위`

### Task 6: 전체 검증과 병합

- [ ] **Step 1:** `.\.venv\Scripts\python.exe -m pytest -q` 전체 PASS.
- [ ] **Step 2:** `git diff main --stat`으로 금지 경로(Global Constraints) 변경이 없는지 확인, CRLF 유지 확인.
- [ ] **Step 3:** 최종 리뷰(code-review 에이전트, 브랜치 전체) 후 지적 반영.
- [ ] **Step 4:** push → `gh pr create -R freeman9844/ms-ama-04` → `gh pr checks <N> --watch` → `gh pr merge <N> -R freeman9844/ms-ama-04 --squash --delete-branch`. 배포는 필요 없다(문서·테스트만 변경).
