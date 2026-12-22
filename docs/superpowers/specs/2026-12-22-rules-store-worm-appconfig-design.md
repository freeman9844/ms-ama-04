# 신용 규칙 저장소 분리: Blob WORM + App Configuration 설계

작성 2026-12-22 · 상태: 승인(2026-12-22)

## 1. 의도

ADR-003이 말하는 "기관이 버전 관리하는 규칙"은 지금 Git에 있는 YAML(`src/policy/rulesets/usd-v*.yaml`)입니다. 이 YAML은 정책·콘솔·런타임 이미지에 그대로 구워져 들어갑니다. 그래서 두 가지 문제가 있습니다.

- 임계값 하나만 바꿔도 판정 서비스 이미지를 다시 빌드하고 배포해야 합니다.
- "게시된 규칙이 그 뒤로 바뀌지 않았다"는 근거가 Git 이력밖에 없습니다.

게다가 같은 임계값의 사본이 코드 곳곳에 상수로 박혀 있습니다. 규칙만 바꾸면 이 사본들은 따라오지 않습니다.

- 콘솔 신호등 기준: `console/assessment.py`의 `SIGNAL_RULES`. 지금도 `usd-v1` 값으로 고정돼 있어, `usd-v2` 판정과 어긋납니다.
- 평가 스위트: `RULES_VERSION="usd-v2"`.
- 조기경보 승인 근거 하한: `agents/usd_monitoring.py`의 `BASIS_METRICS`(0.95, 0.90, 0.75).

이번 작업은 두 가지를 합니다.

1. 규칙을 판정 서비스 배포와 분리된 데이터로 옮깁니다.
2. 규칙에서 파생되는 값은 모두 판정에 적힌 `rules_version`의 규칙에서 읽도록 바꿉니다.

이 과정에서 지킬 것과 바뀌는 것은 다음과 같습니다.

- 게시된 규칙은 Blob 컨테이너 수준 WORM(시간 기반 보존)으로 덮어쓰기와 삭제를 막습니다.
- 상품별 현행 규칙 버전은 App Configuration 포인터가 가리킵니다. 정책·콘솔·평가는 재배포나 재시작 없이 60초 안에 바뀐 포인터를 반영합니다.
- 그대로 두는 원칙이 세 가지 있습니다. 판정은 LLM 밖의 결정적 엔진이 내립니다. 판정마다 `rules_version`을 남깁니다. 규칙을 읽지 못하면 fail-closed로 막습니다.

## 2. 목표 / 비목표 / 반목표

**목표**
- 새 규칙 버전(`usd-v3` 등)을 게시하고 현행으로 전환할 때, 판정 서비스(정책·콘솔·런타임) 이미지를 다시 배포하지 않습니다. 단, 게시 Job 이미지는 바뀝니다(5.4).
- 게시된 버전 파일은 보존 기간(기본 1825일) 동안 WORM으로 보호되어, 바뀌거나 지워지지 않습니다.
- 포인터가 가리키는 해시와 실제 Blob 내용을 sha256으로 묶어 위·변조를 감지합니다.
- 저장소에 장애가 나면 마지막으로 정상 로드한 규칙으로 계속 판정합니다. 한 번도 읽지 못했으면 503을 돌려주고, 오케스트레이터는 이를 fail-closed로 처리해 `awaiting_officer`로 보냅니다.
- 콘솔 신호등 기준, 평가 대상 버전, 조기경보 승인 근거 하한은 해당 판정(또는 현행 포인터)의 규칙을 따릅니다. 코드에 남는 정책 임계값 사본은 없습니다.
- 로컬 개발, 테스트, CI는 지금처럼 Azure 없이 동봉 YAML로 돕니다.

**비목표**
- 리스크팀용 규칙 편집 GUI, DMN이나 Rules Engine 도입, 효력 발생일 예약, 백테스트 화면.
- 새 규칙 *종류*(필드·연산자)를 데이터만으로 추가하는 것. 이는 여전히 코드 변경이 필요합니다.
- locked WORM을 자동화하는 것. 이번에는 unlocked로 두고, locked 전환은 runbook 명령으로만 안내합니다(5.5).
- 규칙이 아닌 운영 휴리스틱을 규칙으로 옮기는 것. 대상 예: 대시보드 `RECONCILIATION_WARN`·`SHORT_OF_EXPECTED`, 감시 차트 `THRESHOLD`, `usd_monitoring`의 `EXPLAIN_*`·`ORDERS_DIP_RATIO`. 이 값들은 판정 규칙의 사본이 아니라 감시 화면과 탐지 감도입니다.

**반목표(이러면 실패입니다)**
- 판정 서비스를 배포하지 않고 규칙을 바꿀 수 있게 되면서, 승인 없는 변경 경로가 새로 생기는 것.
  - 게시 Job은 자기 이미지에 동봉된 YAML만 게시합니다. 임의 내용을 받는 입력은 없습니다.
  - 따라서 게시된 규칙을 바꾸는 권한은 코드를 배포하는 권한(ACR push와 Container Apps 갱신)과 같습니다.
- 저장소의 일시 장애가 자동 승인이나, 다른 규칙으로 조용히 내린 판정으로 이어지는 것.
- 같은 버전 이름이 환경마다 서로 다른 내용으로 존재하는 것. 예: 운영 Blob과 Git·이미지의 YAML이 다른 경우.
- 평가가 다른 버전의 기대값으로 새 버전 판정을 채점하는 것.

## 3. 제약

- **네트워크·인증**: 모든 데이터 리소스는 Private Endpoint 전용(public access 끔)이고, 공유 키를 끄고 Entra 인증만 씁니다. 운영자 PC는 데이터 평면에 닿지 않으므로, 게시는 VNet 안의 Container Apps Job에서 돕니다.
- **teardown**: 계속 리소스 그룹을 지울 수 있어야 합니다(사용자 결정: unlocked).
- **App Configuration Developer 등급**(2026-12-22 가격 페이지 확인):
  - 스토어당 하루 고정 요금에 하루 3,000건 요청이 포함되고, 넘으면 10,000건당 초과 요금이 붙습니다.
  - 요청 한도는 시간당 6,000건이고, Private Endpoint는 최대 1개입니다.
  - soft delete와 SLA는 없습니다.
  - 요청량 추산: 60초 확인 × 복제본 3~4개 ≈ 하루 4,300~5,800건입니다. 한도 안이지만 소액 초과 요금이 붙습니다. 그래서 확인 주기를 환경 변수로 둡니다.
- **응답 계약**: 오케스트레이터와 콘솔이 `UsdPolicyDecision.rules_version`을 Literal(`usd-v1`·`usd-v2`)로 검증합니다. 계약을 패턴으로 풀고 응답 필드를 하나 추가하므로(5.3), 런타임·콘솔·정책·eval 이미지를 한 번 다시 배포해야 합니다. 이번 작업에 포함합니다.

## 4. 접근 비교 (사용자 선택: A)

| 접근 | 내용 | 장단점 |
|---|---|---|
| **A. 실행 중 반영(선택)** | 요청이 들어왔을 때 포인터 확인 주기(기본 60초)가 지났으면 App Configuration을 다시 읽습니다. 바뀐 버전만 Blob에서 받아 sha256을 대조한 뒤 캐시합니다. | 재배포와 재시작이 필요 없습니다. 마지막 정상 규칙을 유지해 가용성을 지킵니다. 대신 코드가 가장 복잡합니다. |
| B. 시작 시 1회 | 컨테이너가 시작할 때만 읽습니다. | 단순하지만, 전환할 때마다 리비전을 재시작해야 합니다. |
| C. init 컨테이너 동기화 | 시작 전에 파일로 내려받습니다. | 효과는 B와 같고 Bicep만 복잡해집니다. |

게시 경로(사용자 선택): **전용 `job-rules`와 전용 ID `id-rules`를 두고, 이미지에 동봉된 YAML만 게시합니다.** 처음 안은 CLI가 YAML을 base64로 `job-ops`에 넘기는 방식이었습니다. 이 안은 ARM으로 Job을 직접 시작하면 CLI 검사를 건너뛰고 임의 내용을 게시할 수 있어 버렸습니다.

하드코딩 사본(사용자 선택): **`rules_version`을 따르도록 옮깁니다.** 한계로 문서화만 하는 안은 버렸습니다.

## 5. 설계

### 5.1 저장 형태

**Blob**
- 새 스토리지 계정 `strul${sfx}`를 만듭니다. 기존 `storage.bicep`을 재사용하므로 PE와 감사 로그 구성이 같습니다.
- 컨테이너는 `rulesets`이고, 컨테이너 수준 시간 기반 보존 `rulesRetentionDays`(기본 1825일, unlocked)를 겁니다.
- 블롭 이름은 `<version>.yaml`(예: `usd-v2.yaml`)이고, 내용은 저장소 YAML의 바이트 그대로입니다.
- 별도 계정을 쓰는 이유: `stdat*` 계정에서는 워커와 앱 ID가 계정 범위 Blob Data Contributor 권한을 가집니다. 같은 계정에 두면 이들이 규칙 컨테이너에 새 버전을 쓸 수 있습니다. 쓰기 주체를 `id-rules` 하나로 좁히려고 분리합니다.

**App Configuration**
- 이름 `appcs-${sfx}`, SKU Developer입니다. ARM SKU 값은 구현할 때 확인합니다.
- `disableLocalAuth: true`, `publicNetworkAccess: Disabled`로 설정합니다.
- PE(groupId `configurationStores`) 1개와 Private DNS 영역 `privatelink.azconfig.io`를 둡니다.
- 감사 로그(Audit)를 Log Analytics로 보냅니다.
- Developer 등급에는 soft delete가 없으므로 purge 단계도 없습니다.

App Configuration 키는 두 종류입니다. content type은 `application/json`이고 라벨은 쓰지 않습니다.

- `policy:ruleset:<version>` = `{"sha256": "<hex>", "published_at": "<UTC ISO>", "source_image": "<이미지 참조>"}` — 게시된 버전의 카탈로그입니다.
- `policy:current:<product_version>` = `{"rules_version": "usd-v2", "sha256": "<hex>"}` — 상품별 현행 포인터입니다. 지금 상품은 `usd-v1` 하나입니다.

**게시 해시 목록(제 판단)**
- 새 파일 `src/policy/rulesets/published.json` = `{"usd-v1": "<sha256>", "usd-v2": "<sha256>"}`.
- 테스트가 동봉 YAML마다 해시가 목록과 같은지, 목록에 빠진 YAML이 없는지 고정합니다.
- 그래서 게시된 버전의 YAML을 고치면 같은 PR에서 이 목록도 바뀌어야 합니다. 리뷰에서 눈에 띄고, `ops rules status`가 운영 카탈로그와 어긋남(drift)을 보고합니다.
- 이것으로 "같은 이름, 다른 내용"을 막습니다.

### 5.2 권한

| 주체 | Blob(`rulesets` 컨테이너) | App Configuration |
|---|---|---|
| ca-policy(id-apps) | Storage Blob Data Reader | App Configuration Data Reader |
| ca-console(id-console) | Storage Blob Data Reader | App Configuration Data Reader |
| job-eval(id-eval) | Storage Blob Data Reader | App Configuration Data Reader |
| **job-rules(id-rules, 신규)** | Storage Blob Data Contributor(덮어쓰기와 삭제는 WORM이 막습니다) | App Configuration Data Owner |
| job-ops(id-ops), 워커, 운영자 | 없음 | 없음 |

런타임 워커에는 저장소 권한을 주지 않습니다. 워커가 필요한 규칙 파생 값은 정책 응답에 실려 옵니다(5.3).

### 5.3 정책 패키지와 규칙 파생 값

**계약(`shared/contracts.py`)**
- `UsdRulesVersion`을 `Annotated[str, StringConstraints(pattern=r"^usd-v\d+$")]`로 바꿉니다. `is_usd_rules`는 패턴으로 검사합니다.
- `UsdPolicyDecision`에 `monitor_basis: tuple[MonitorBasis, ...] = ()`를 추가합니다.
  - `MonitorBasis`는 `{code, metric, feature | None, floor}`입니다.
  - 적용된 대체 규칙마다 조기경보가 계속 볼 지표와 하한을 담습니다.
  - 기본값이 있으므로 이 필드가 없는 옛 판정도 검증을 통과합니다.

**규칙 스키마(`rules.py`)**
- `Substitution`에 선택 필드 `monitor: {metric, feature, floor}`를 추가합니다. `metric`은 주간 행 지표 Literal이고(`recon_ratio`·`orders_vs_prior_year`), `feature`는 승인 당시 값을 담은 특성이며 없을 수 있습니다.
- `usd-v2.yaml`의 S003·S004·S005에 지금 `BASIS_METRICS` 값을 그대로 옮깁니다.
  - 이 수정은 아직 아무것도 게시하기 전이라 허용합니다. 판정 결과는 바뀌지 않습니다.
  - `published.json`은 수정 뒤의 해시로 시작합니다.
- `load_rules`(동봉 파일)는 그대로 둡니다. `parse_rules(data: bytes)`를 추가합니다.
- 공개 API `rules_for_version`, `current_usd_rules`, `is_usd_rules`는 이름과 의미를 유지하되, 내부에서 `store.default_store()`에 위임합니다. `USD_CURRENT_RULES`는 동봉 모드의 매핑으로 남깁니다.

**새 `store.py`**
- `BundledSource`: 동봉 파일과 `USD_CURRENT_RULES`를 씁니다. 환경 변수가 없으면 이 모드입니다(로컬·테스트·CI).
- `AzureSource`: App Configuration(`azure-appconfiguration`, `ManagedIdentityCredential`)과 Blob(`azure-storage-blob`)을 읽습니다.
- `RuleStore(source, refresh_s, clock)`:
  - 버전별 파싱 결과를 캐시합니다. 게시된 버전은 불변이므로 만료가 없습니다.
  - 로드할 때 카탈로그 sha256과 내용 해시가 다르면 거부하고(`RulesIntegrityError`) 캐시하지 않습니다.
  - `current(product_version)`:
    - 마지막 확인 뒤 `refresh_s`가 지났으면 포인터를 다시 읽습니다.
    - 읽기에 실패하면 마지막 정상 포인터를 쓰고 경고를 남깁니다(`policy.rules` 이벤트, `stale=true`).
    - 한 번도 성공하지 못했으면 `RulesUnavailable`을 냅니다.
  - 포인터가 바뀌면 `policy.rules` 트레이스를 남깁니다(`product_version`, `rules_version`, `sha256`, `previous`).
  - `for_version(version)`: 캐시를 먼저 보고 없으면 소스에서 가져옵니다. 모르는 버전이나 형식 오류는 None입니다(기존 `rules_for_version`과 같은 의미).
  - 스레드 안전하게 만듭니다(lock). FastAPI 동기 엔드포인트가 스레드 풀에서 돌기 때문입니다.
- 설정:
  - `RULES_APPCONFIG_ENDPOINT`, `RULES_BLOB_CONTAINER_URL`, `RULES_REFRESH_S`(기본 60), `AZURE_CLIENT_ID`.
  - 두 엔드포인트가 모두 있어야 Azure 모드입니다.
  - 하나만 있으면 시작할 때 오류를 냅니다. 설정 실수가 조용히 동봉 모드로 넘어가지 않게 하려는 것입니다.

**정책 API(`app.py`)**
- `/v1/decisions`:
  - `RulesUnavailable`이나 `RulesIntegrityError`면 503 `{"code": "rules_unavailable"}`을 돌려줍니다. 오케스트레이터 `HttpPolicyApi`가 5xx를 `PolicyUnavailable`과 서킷 실패로 처리하므로, 기존 fail-closed 경로를 탑니다.
  - 상품 버전 확인을 스토어의 포인터 조회로 바꿉니다. 포인터가 없는 상품 버전은 지금처럼 400입니다.
  - 판정 응답에 `monitor_basis`를 채웁니다(적용된 대체 규칙 중 `monitor`가 있는 것).
- `/healthz`:
  - 항상 200입니다. 본문은 `{"status": "ok", "rules_version": ..., "rules_source": "bundled"|"azure", "rules_stale": bool}`입니다.
  - 규칙을 못 읽으면 `rules_version: null`입니다.
  - 프로브 실패로 재시작이 반복되지 않도록, 상태는 본문으로만 알립니다.

**조기경보 승인 근거(`agents/usd_monitoring.py`, `orchestrator/journey/activities.py`)**
- `BASIS_METRICS` 상수를 지웁니다.
- `approval_basis`가 저장된 정책 판정의 `monitor_basis`를 씁니다.
- 이 필드가 없는 옛 판정(`usd-v1`·`usd-v2`)은 `rules_for_version(rules_version)`의 `monitor`에서 만듭니다. 동봉된 해당 버전이 `published.json`으로 고정돼 있으므로 운영 내용과 같습니다.
- 대출 등록 시 `terms.approval_basis`에 하한이 저장되는 구조는 그대로입니다.
- 증거 참조 경로(`usd_monitoring.py:294`)는 행의 `basis_breached` 코드와 저장된 근거에서 지표 이름을 찾습니다.

**콘솔 신호등(`console/assessment.py`)**
- `SIGNAL_RULES` 상수를 지웁니다.
- 신청의 정책 판정 `rules_version`으로 `rules_for_version`을 불러 기준을 만듭니다. 각 지표는 다음 중 하나가 됩니다.
  - 탈락 규칙 → `knockout`
  - 회부 규칙 → `refer`
  - 규칙에 없는 참고 지표(`WATCH_METRICS`) → `watch`
- 결과적으로 `usd-v2` 판정은 R004(`tax_bank_match_ratio < 0.5` 탈락)를 신호등에 그대로 보입니다. 지금은 `usd-v1` 값으로 고정돼 `watch`로 보입니다.
- 규칙을 못 읽거나 판정이 없으면 신호등의 기준 칸을 비웁니다(`unknown`).
- `SIGNALS`의 방향(`min`/`max`)과 규칙의 연산자가 어긋나면 테스트가 잡습니다.

**평가(`evals/`)**
- `suites/underwriting.py`의 `RULES_VERSION` 상수를 지우고, 실행할 때 `current_usd_rules("usd-v1").version`으로 정합니다. `underwriting_extended`도 같은 값을 보고서에 씁니다.
- `datasets.py`의 기대값을 버전 키로 묶습니다: `{"usd-v2": ...}`.
  - 현행 버전의 기대값이 없으면 underwriting suite는 `missing_expectations` 실패로 끝납니다.
  - 다른 버전 기대값으로 채점하지 않습니다(반목표).
- `usd_scenes`와 `usd_lead_time`은 승인 대출을 만들 때 현행 규칙을 씁니다.
- job-eval은 `rulesStoreEnabled`일 때 `RULES_*` 환경 변수를 받습니다.
- `consolepreview`의 고정 예시와 `evals/suites/officer_chat.py` 예시 문자열의 `usd-v2`는 표본 데이터이므로 그대로 둡니다.

### 5.4 게시(`python -m ops rules ...`, 전용 Job)

**`job-rules`**
- eval 이미지를 쓰고, 명령은 `python -m opsjob`, ID는 `id-rules`, 수동 트리거입니다.
- 기본 환경 변수는 `OPS_TASK=rules-status`입니다. App Configuration 엔드포인트와 Blob 컨테이너 URL은 Bicep에서 고정합니다.
- 이미지는 eval 서비스 배포와 함께 갱신됩니다(job-ops·job-eval과 같은 경로).

**`ops rules publish <version> [--current <product_version>]`**
1. 운영자 PC에서 확인합니다.
   - 작업 트리가 깨끗하고 HEAD가 `origin/main`에 있어야 합니다.
   - 로컬 `<version>.yaml`의 해시가 `published.json`과 같아야 합니다.
   - 실수를 일찍 잡기 위한 편의 검사이고, 신뢰 경계는 2단계입니다.
2. `job-rules`를 `OPS_TASK=rules-publish`, `RULES_VERSION`, `RULES_CURRENT_PRODUCT`(선택)로 시작합니다.
   - 규칙 내용이나 해시는 넘기지 않습니다.
   - `--current`만 쓰면(이미 게시된 버전으로 전환) 같은 Job이 포인터만 바꿉니다.
3. Job(`opsjob/rules.py`)이 처리합니다.
   - 자기 이미지의 `/app/policy/rulesets/<version>.yaml`을 읽어 `UsdRuleSet`으로 검증하고, 해시가 이미지 안 `published.json`과 같은지 봅니다. 다르면 실패합니다.
   - Blob `<version>.yaml`이 없으면 `If-None-Match: *`로 올립니다(메타데이터 `sha256`, `source_image`). 이미 있으면 내용 해시를 비교해, 같으면 통과(멱등)하고 다르면 실패합니다.
   - `policy:ruleset:<version>` 카탈로그를 씁니다. 이미 있는데 해시가 다르면 실패합니다.
   - `--current`가 있으면 카탈로그에 있는 버전인지 확인한 뒤 `policy:current:<product>`를 바꿉니다.
   - 결과 한 줄 `RULESRESULT {json}`을 로그에 남깁니다.
4. CLI는 `ops.jobs.wait_job`과 `result_line`으로 결과를 받아 출력합니다.

**`ops rules status`**
- 같은 Job을 `OPS_TASK=rules-status`로 돌립니다.
- 포인터, 카탈로그, Blob 목록, 보존 정책 상태를 보여 주고, 이미지 `published.json`과 카탈로그의 해시 어긋남(drift)을 출력합니다.

**`opsjob/__main__.py`**
- 맨 앞에서 `OPS_TASK`로 분기합니다. 값이 없으면 지금처럼 부하 실행입니다.

새 버전 하나(예: `usd-v3`)를 내는 흐름은 다음과 같습니다.

1. PR(YAML, `published.json`, 평가 기대값) → 리뷰 → main 머지
2. eval 서비스 배포
3. `ops rules publish usd-v3 --current usd-v1`

이 흐름에서 정책·콘솔·런타임은 재배포하지 않습니다.

### 5.5 인프라(`infra/`)

**`modules/storage.bicep`**
- `wormContainers` 파라미터(`[{ name, retentionDays }]`)를 추가해, 컨테이너와 `immutabilityPolicies/default`(unlocked, `allowProtectedAppendWrites: false`)를 만듭니다.
- 재배포할 때 etag 충돌이 나는지는 프로비저닝에서 확인합니다.

**새 `modules/appconfig.bicep`**
- 스토어, PE, 진단 설정, 역할 할당을 만듭니다.

**`resources.bicep`**
- 이름: `names.stRules = 'strul${sfx}'`, `names.appcs = 'appcs-${sfx}'`, `names.rulesJob`.
- 새 ID `id-rules`를 추가하고, DNS 영역 목록에 `privatelink.azconfig.io`를 넣습니다.
- 파라미터: `rulesRetentionDays`(기본 1825), `rulesStoreEnabled`(기본 false, azd env `RULES_STORE_ENABLED`).
- `rulesStoreEnabled`가 true일 때만 ca-policy, ca-console, job-eval에 `RULES_APPCONFIG_ENDPOINT`와 `RULES_BLOB_CONTAINER_URL`을 넣습니다.
- 리소스, 권한, `job-rules`는 항상 만듭니다. 전환 전에 첫 게시를 할 수 있어야 하기 때문입니다.
- smoke `private_hosts`에 두 호스트를 추가합니다.
- 출력: `RULES_STORE_NAME`, `APPCONFIG_NAME`, `APPCONFIG_ENDPOINT`, `RULES_JOB_NAME`.

**teardown(`ops/lifecycle.py`, 제 판단)**
- 리소스 그룹을 지우기 전에 `rulesets` 컨테이너의 unlocked 보존 정책을 지웁니다(없으면 무시).
- `DEPLOY_CAPHOST`처럼 `RULES_STORE_ENABLED`를 false로 되돌립니다. 다시 구축하면 빈 저장소를 Azure 모드로 읽어 모든 신청이 막히기 때문입니다.
- 재구축 뒤 Azure 모드는 5.6의 3~4단계를 다시 밟아 켭니다.

**locked 전환(제 판단)**
- Bicep으로는 잠글 수 없습니다. 잠금은 ARM `lock` 액션이고 If-Match가 필요합니다.
- 그래서 runbook에 `az storage container immutability-policy lock` 명령과 결과만 적습니다. 결과란, 잠근 뒤에는 보존 기간 동안 teardown(리소스 그룹 삭제)이 실패한다는 것입니다.
- 자동화나 파라미터는 만들지 않습니다.

### 5.6 전환 순서(라이브 `rg-amalend`)

1. 계약 변경이 들어간 이미지를 배포합니다. 순서는 runtime(워커·job-wake) → console → policy → eval입니다. 이 시점에는 아직 동봉 모드입니다.
2. `ops deploy --provision`(또는 `azd provision`)으로 새 리소스, 권한, `job-rules`를 만듭니다(`rulesStoreEnabled=false`).
3. `ops rules publish usd-v1`을 실행한 다음, `ops rules publish usd-v2 --current usd-v1`을 실행합니다.
4. `azd env set RULES_STORE_ENABLED true` 후 프로비저닝합니다. 정책·콘솔·job-eval이 Azure 모드로 재시작합니다.
5. 확인합니다.
   - `/healthz`가 `rules_source=azure`인지 봅니다. smoke 정책 검사에 이 항목을 추가합니다.
   - 콘솔 신호등과 판정 설명을 봅니다.
   - `ops smoke`를 돌리고, 테스트 신청 1건이 `awaiting_officer`까지 가는지 봅니다.
   - `ops rules status`에서 drift가 없는지 봅니다.
6. 시연용 확인(선택): 같은 이름의 덮어쓰기가 WORM으로 거부되는지 확인합니다.

### 5.7 테스트

- `tests/policy/test_store.py`(가짜 소스):
  - 동봉 모드가 기본값인지, 포인터 갱신 주기를 지키는지 봅니다.
  - 마지막 정상 규칙 유지와 `stale`, 최초 실패 시 `RulesUnavailable`을 봅니다.
  - sha256 불일치 거부, 버전 캐시 불변, 설정이 반쪽이면 오류인지 봅니다.
- `tests/policy/test_app.py`: 규칙을 못 읽으면 503 `rules_unavailable`인지, healthz 필드, `monitor_basis` 응답을 봅니다.
- `tests/policy`: `published.json`과 동봉 YAML 해시가 같은지, `monitor` 스키마를 봅니다.
- 계약: `rules_version` 패턴이 `usd-v3`는 받고 `v4`·`2026.11-v4`는 거부하는지, `monitor_basis`가 없는 옛 판정도 통과하는지 봅니다.
- `tests/agents`·`tests/orchestrator`: `approval_basis`가 판정의 `monitor_basis`를 쓰는지, 필드가 없으면 버전 규칙에서 만드는지, 기존 하한 값(0.95, 0.90, 0.75)이 그대로인지 봅니다.
- `tests/console`: 신호등이 `usd-v1`·`usd-v2` 판정마다 그 규칙의 기준을 쓰는지, 규칙이 없으면 `unknown`인지 봅니다. `SIGNAL_RULES`를 고정하던 기존 테스트는 대체합니다.
- `tests/evals`: 현행 버전을 따르는지, 기대값이 없는 버전이면 `missing_expectations`인지 봅니다.
- `tests/opsjob/`: 게시 멱등, 해시 목록 불일치 거부, 충돌, 포인터 갱신, `OPS_TASK` 분기를 봅니다(가짜 Blob·App Configuration 클라이언트).
- `tests/ops/`: CLI 인자, 더러운 작업 트리 거부, `job-rules` 환경 변수 구성, teardown의 `RULES_STORE_ENABLED` 초기화를 봅니다.
- `infra/tests`: 펼친 템플릿에 PE, DNS 영역, 역할, WORM 정책, 조건부 환경 변수, `job-rules`가 있는지 봅니다(기존 bicep 테스트 패턴).

### 5.8 문서

- ADR-003: 2026-12-22 개정 절을 추가합니다.
- `docs/architecture.md`: 데이터 저장소, PE·DNS 수, 권한 표를 고칩니다.
- `docs/runbook/deploy.md`: 규칙 게시와 locked 전환 절을 추가합니다.
- `docs/security/threat-model.md`: 규칙 위·변조 위협 행과 게시 신뢰 경계를 추가합니다.
- README, `docs/evidence.md`, 장표: PE·DNS 수를 고칩니다.
- `docs/limitations.md`: unlocked WORM, 편집 GUI 없음, 새 버전 게시에는 eval 이미지 배포가 필요하다는 점을 적습니다.

## 6. 구현자에게 맡기는 것

- `RuleStore` 내부 자료 구조, 로그 문구, 테스트용 가짜 객체의 모양.
- `MonitorBasis`와 `monitor` 필드의 정확한 이름, 그리고 콘솔 신호등의 규칙 → 지표 매핑 함수 위치.
- App Configuration 요청량이 등급 포함량을 크게 넘으면 `RULES_REFRESH_S` 기본값을 조정하는 것.
- Bicep 리소스 API 버전(기존 모듈과 같은 세대)과 App Configuration Developer의 ARM SKU 값 확인.
