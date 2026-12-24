# 워커 권한 분리 후속 보강 설계

- 날짜: 2026-12-24
- 선행: [워커 데이터 평면 권한 분리](2026-12-23-worker-data-plane-rbac-design.md)(PR #170·#171, 라이브 반영 완료)
- 범위: 사용자가 고른 다섯 항목(1·2·4·9·10). 3·5·6·7·8·11과 비용 근거 갱신(B, 2026-12-27 이후)은 범위 밖이다.

## 1. 의도

권한을 나눈 뒤에도 남은 위험을 발표 전에 닫고, 반복 비용이 큰 provision 시간을 줄인다.

- 미검증 경로 두 개(재조정 결정, `ops pause` 중 `job-wake` 직접 처리)를 라이브로 확인해 "권한 분리로 깨진 경로 없음"을 증거로 남긴다.
- 403 확인을 한 번 보는 조회에서 상시 경보로 바꾼다.
- 문서에 후속 과제로 적은 게이트웨이 허용 목록 과다 권한을 닫는다.
- provision 시간 대부분(19분 38초 중 `cosmos` 모듈 16분 48초)을 차지하는 Cosmos 역할 할당 재적용을 바뀌었을 때만 한다. `ops pause`는 provision을 3번, `resume`은 1번 하므로 항목 1의 라이브 검증 시간도 함께 줄어든다.

## 2. 목표·비목표·반목표

목표

- G1 재조정 결정 경로(추심 제안 승인 + 재조정 상담 요청 → 재조정 결정)가 새 권한으로 끝까지 돈다.
- G2 `ops pause` 중 콘솔의 동의 철회·`expire_now`를 `job-wake`가 처리하고, `ops resume` 뒤 밀린 타이머·outbox가 나간다.
- G3 워커 주체의 데이터 평면 403이 생기면 15분 안에 `OPS_ALERT_EMAIL`로 경보가 간다.
- G4 decision API `allowedAppIds`에서 `agent-assess`·`monitoring`이 빠진다.
- G5 Cosmos 역할 할당이 바뀌지 않은 provision에서 `cosmos` 모듈이 할당 37건을 다시 쓰지 않는다.
- G6 README의 규정 해설 검색 "라이브 전환 전" 문구가 사실(2026-12-23 라이브 반영)과 맞는다.

비목표

- 다른 서비스(Key Vault·Blob·Foundry·Sandbox) 할당의 조건부 배포. 이들은 일반 ARM 역할 할당이라 빠르다.
- Blob 읽기 로그(`StorageRead`) 추가. 비용 때문에 뺀 결정을 유지한다(쓰기·삭제 403만 경보 대상).
- 매트릭스 자체의 추가 축소(Blob ABAC 등).

반목표

- 할당을 건너뛰는 최적화 때문에 새 환경·매트릭스 변경·실패한 provision 뒤에 권한이 빠지는 것.
- 경보가 의도한 동작(Defender 조회, `agent-assess`의 Blob 삭제 403 자가 복구)으로 울려 무시하게 되는 것.
- 시연용 사전 대출(데모 B 등)의 상태를 바꾸는 것.

## 3. 제약

- 모든 변경은 PR → CI 통과 → squash merge. 라이브는 병합된 main 커밋으로만 provision한다.
- `infra/worker-data-grants.json`이 권한의 단일 출처다(Bicep·`ops rbac workers`가 같이 읽음).
- 증분 배포는 할당을 지우지 않는다. 범위를 줄이면 `ops rbac workers prune`이 필요하다(`docs/runbook/deploy.md`).
- Bicep 리소스 `if`·`for`는 배포 시작 시점에 계산 가능한 값만 쓸 수 있다. `cosmos.bicep`은 모듈이라 그 안에서는 받은 파라미터가 상수로 취급된다.
- `ops pause`는 Service Bus Premium을 삭제한다. 실행 전 재생 중인 대출·DLQ가 없어야 한다(`src/ops/lifecycle.py`가 DLQ·남은 메시지로 거부).
- 일정: 사용자가 "지금 실제 pause→resume"을 골랐으므로 피할 시간대는 없다고 보고 5.1 순서대로 진행한다(설계자 판단). 코드 PR 병합 뒤 라이브 단계 사이에서 사용자가 멈출 수 있다.

## 4. 접근(검토한 대안과 선택)

### 4.1 provision 시간(G5)

| 대안 | 내용 | 득실 |
|---|---|---|
| **a. 바뀌었을 때만 배포(선택)** | 원하는 할당 목록의 해시를 비교해 같으면 `sqlRa`를 건너뜀 | 약 15분 절약. 새 환경·변경 시 자동 배포. 수동 삭제 같은 드리프트는 자동 복구 안 됨 |
| b. `@batchSize` 상향 | 한 줄 수정 | Cosmos 계정 배타 잠금으로 충돌·실패 위험(지금 1인 이유) |
| c. 별도 명령으로 분리 | 할당을 provision 밖으로 | 가장 빠르나 매트릭스 변경 뒤 실행을 잊으면 권한 누락 |

사용자 선택: a. 비교는 ops가 아니라 Bicep 안에서 한다(아래 5.5, 설계자 판단). ops 쪽 비교는 Bicep의 할당 목록 조립을 Python에 다시 써야 해 어긋날 위험이 있고, `azd provision`을 직접 돌릴 때도 같은 동작을 얻기 위해서다.

### 4.2 403 경보(G3)

| 대안 | 내용 | 득실 |
|---|---|---|
| **a. 워커 주체 ID로 거르는 경보(선택)** | Bicep이 워커 6개 주체 ID를 KQL에 넣어 경보 1개 생성 | Defender·운영자·smoke 403은 울리지 않음 |
| b. 정적 `ops_alerts.json`에 Defender만 제외 | 기존 경보 목록에 한 줄 | 운영자·smoke 403으로 노이즈 |

사용자 선택: a.

### 4.3 pause 경로 검증(G2)

사용자 선택: 실제 `ops pause` → `ops resume` 1회(오프라인 테스트만 하는 안, 다음 계획된 pause로 미루는 안은 기각).

## 5. 설계

### 5.1 순서

1. 코드 변경(5.2\~5.6) 한 PR → CI → 병합.
2. 병합된 main으로 `azd provision`(배포 창). 이 첫 provision은 해시가 아직 없어 할당을 모두 쓴다(정상, 약 20분).
3. `ops rbac workers status` → `missing 0, extra 0`이어야 한다(G4로 할당은 줄지 않는다. APIM 허용 목록은 역할 할당이 아니다).
4. 두 번째 provision으로 G5 확인(할당 건너뜀, 시간 기록).
5. 재조정 시나리오(5.7) → pause 시나리오(5.8) → resume → `ops smoke`.
6. 403 조회 + 경보 미발화 확인 → 배포 기록 PR.

### 5.2 decision API 허용 목록(G4)

- `infra/worker-data-grants.json`에서 `agent-assess`·`monitoring`의 `gateway`를 `false`로 바꾼다. `resources.bicep:1134`의 `allowedAppIds`가 그대로 따라온다.
- 근거: `DecisionClient`(`deps.decider`)를 쓰는 곳은 `activities.underwrite` → `_semantic`뿐이고 `underwrite`는 `journey` 그래프의 인라인 단계다(`src/orchestrator/journey/graph.py:44`).
- 결과 허용 목록의 워커는 `journey` 하나다. 테스트(`tests/infra/test_workers.py`)의 기대값을 갱신한다.
- 문서: ADR-014 개정 절, `docs/limitations.md`, `docs/security/threat-model.md`의 "더 좁힐 수 있다(후속)" 문구를 해소로 바꾼다.

### 5.3 README(G6)

- `README.md:28`의 "(… , 라이브 전환 전)"과 `:154`의 "`ops rules manual\|index`(라이브 전환 전)"을 2026-12-23 라이브 반영 사실로 고친다. 근거 링크는 배포 기록의 해당 항목.

### 5.4 403 경보(G3)

- `infra/modules/ops-insights.bicep`에 `param workerPrincipalIds array`를 더하고 `scheduledQueryRules` 1개 `alert-worker-data-403`을 만든다. 기존 경보와 같은 형식(severity 2, `GreaterThan 0`, `PT15M`/`PT15M`, `hasEmail`이면 `ag-ops`).
- `resources.bicep`은 `workerPrincipalByRole`의 값 6개를 넘긴다.
- KQL은 아래 테이블의 403을 워커 주체로 거른 합집합이다. 대상은 2026-12-24 라이브 확인 때 403을 센 네 서비스와 같다.

| 서비스 | 테이블 | 403 조건 | 주체 열 |
|---|---|---|---|
| Cosmos | `CDBDataPlaneRequests`(Dedicated) | `StatusCode == 403` | `AadPrincipalId` |
| Key Vault | `AZKVAuditLogs`(Dedicated) | `HttpStatusCode == 403` | 호출자 objectId |
| Blob(`stData`, 쓰기·삭제만) | `StorageBlobLogs`(Dedicated) | `StatusCode == 403` | `RequesterObjectId` |
| Foundry | `AzureDiagnostics`(`audit` 범주, `foundry/account.bicep`은 Dedicated 아님) | 403 | 호출자 objectId 열 |

- Foundry: 12-24에 Defender 주체의 403 2건을 이 로그에서 호출자로 구분했으므로 호출자 열이 있다고 본다. 라이브 스키마에서 워커 주체로 거를 열이 없으면 Foundry는 쿼리에서 빼고 한계로 적는다. `RequestResponse` 범주는 추가하지 않는다(설계자 판단).
- Service Bus·Sandbox 거부는 대상에서 뺀다(설계자 판단). 12-24 확인 범위와 같게 두고, `docs/limitations.md`에 "경보가 보지 않는 거부"로 적는다.

- 제외: `agent-assess` 주체의 `StorageBlobLogs` `DeleteBlob` 403(동의 복구 경로의 의도한 동작, `sweep_raw_repairs`가 다시 지움, `docs/limitations.md`).
- 열 이름(Key Vault·Foundry 주체 열, Foundry 테이블)은 구현 때 라이브 LAW 스키마로 확정하고 쿼리를 라이브에서 한 번 실행해 문법을 확인한다.
- 비용: 로그 경보 규칙 1개(월 약 $1.5 수준). `docs/cost-model.md`에 한 줄.
- 일일 상한에 닿으면 이 경보도 조용해진다. 기존 `alert-law-daily-cap`이 그 상황을 알린다.

### 5.5 Cosmos 할당 조건부 배포(G5)

- `infra/modules/cosmos.bicep`
  - `param appliedGrantsHash string = ''` 추가.
  - `var grantsHash = uniqueString(string(sqlRoleAssignments))`.
  - `sqlRa` 루프에 `if (grantsHash != appliedGrantsHash)` 조건.
  - `output grantsHash string = grantsHash`.
- `resources.bicep` → `main.bicep`으로 출력을 올려 azd 환경에 `COSMOS_GRANTS_HASH`로 저장한다(azd는 성공한 provision의 출력만 저장).
- `main.bicepparam`: `param appliedCosmosGrantsHash = readEnvironmentVariable('COSMOS_GRANTS_HASH', '')` → `cosmos` 모듈로 전달.
- 동작:
  - 새 환경·해시 없음 → 다름 → 모두 배포.
  - 매트릭스·주체 ID·범위가 바뀜 → 해시가 바뀜 → 모두 배포(증분이라 같은 이름은 덮어쓰기).
  - provision 실패 → 출력이 저장되지 않아 다음 provision이 다시 배포.
  - 같음 → 건너뜀. 증분 배포라 기존 할당은 남는다.
- 드리프트(누가 할당을 지움)는 해시로 감지하지 못한다. 대응: `ops rbac workers status`가 워커 할당 누락을 잡고, 강제 재적용은 `azd env set COSMOS_GRANTS_HASH ""` 뒤 provision. 런북에 적는다.
- 테스트: Bicep 빌드 결과(ARM JSON)에서 `sqlRa`에 조건이 붙었는지, 출력 `COSMOS_GRANTS_HASH`가 있는지 기존 `tests/infra` 방식으로 확인.
- 확인 기준: 5.1의 두 번째 provision에서 `cosmos` 모듈 시간이 2분 미만, 전체 provision이 기록된다(목표 약 5분, 결과를 그대로 기록).

### 5.6 문서

- ADR-014 개정 절, `docs/runbook/deploy.md`(해시·강제 재적용, 경보), `docs/limitations.md`, `docs/security/threat-model.md`, `docs/cost-model.md`, `docs/architecture.md`의 해당 문장. 라이브 결과는 배포 기록 PR에서 반영한다.

### 5.7 재조정 경로 라이브 검증(G1)

- 장면 셀러 중 추심 제안에 재조정 상담이 나오는 셀러로 콘솔 `/apply`에서 새 신청 → 승인 → 사후 재생. 진행 중이거나 재조정 대기 대출이 있는 셀러는 409라 고르지 않는다. 시연용 사전 대출은 결정하지 않는다.
- 추심 제안 `pending_officer`에서 `재조정 상담 요청도 만들기`를 체크해 승인 → `restructure_pending` → 재조정 `승인`(사유 입력) → 상태 `restructure_approved`, 결정자 `demo-operator`, 재생 재개·완료.
- App Gateway를 시작해야 한다(약 6분). 끝나면 다시 정지한다.
- 증거: 신청 ID·대출 ID·추심 건 ID, `restructure-decisions` 처리 시각, 워커 주체 403 0건.
- 셀러가 재조정을 만들지 않으면(LLM 변동) 다른 장면 셀러로 한 번 더 시도하고, 그래도 안 되면 결과를 그대로 기록한다.

### 5.8 pause 경로 라이브 검증(G2)

- 사전 조건: 재생 중인 대출 없음, DLQ 0, 5.7 완료.
- 검증용 신청 두 건(데모 대출과 무관)을 동의까지 진행해 둔다. 하나는 철회, 하나는 `expire_now`에 쓴다. 신청이 심사역 대기에 있으면 철회 시 `withdrawn`까지 확인할 수 있다(12-19 리허설과 같은 형태).
- `ops pause`(시간 기록) → 콘솔에서 철회·`expire_now` → `job-wake`가 처리해 삭제 증명이 생기는지 → `ops resume`(시간 기록) → 밀린 outbox로 신청이 `withdrawn` → `ops smoke`.
- 증거: 각 단계 시각, `job-wake` 실행 이름·결과, 삭제 증명 ID, 워커 주체 403 0건.
- 검증용 신청은 끝나면 12-19와 같은 방식(`ops-cleanup` 거절)으로 정리한다.

## 6. 성공 기준

- PR CI 통과, `ops rbac workers status` `missing 0, extra 0`.
- APIM decision API 정책의 허용 목록에 워커는 `journey`뿐.
- 두 번째 provision에서 Cosmos 할당이 배포 작업에 나타나지 않음(배포 작업 목록으로 확인)과 시간 기록.
- G1·G2 시나리오 통과, 워커 주체 403 0건, 경보 미발화(경보 규칙 존재·활성 확인).
- 배포 기록·한계·위협 모델이 결과를 반영.

## 7. 빌더에게 남긴 것

- 경보 KQL의 정확한 열 이름과 Foundry 테이블(라이브 스키마로 확정).
- 재조정을 만드는 장면 셀러 선택.
- 검증용 신청을 만드는 방법(콘솔 `/apply` 또는 12-19의 job-smoke 명령 재정의).
- 테스트의 구체 형태(기존 `tests/infra`·`tests/ops` 관례를 따른다).
