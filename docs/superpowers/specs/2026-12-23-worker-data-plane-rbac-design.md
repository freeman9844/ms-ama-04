# 워커 데이터 평면 권한 분리 설계

## 의도와 이유

패널 전에 구현 쪽(보안·비용)을 보강한다. 이번 범위는 보안이다. 비용 근거 갱신(B)은 고정비 7일 측정이 가능한 2026-12-27 뒤에 따로 다룬다.

워커 ID는 2026-12-20(PR #142)에 역할별로 나눴고 Service Bus 권한도 역할별 엔터티 범위로 줄였다. 그러나 데이터 평면 권한은 여섯 ID(`wk-journey`·`wk-assemble`·`wk-assess`·`wk-consent`·`wk-monitoring`·`wake`)가 같은 목록(`infra/resources.bicep:218`의 `workerPrincipalIds`)으로 받는다.

- Cosmos: 데이터베이스 범위 Data Contributor(`resources.bicep:417`)
- `stData`: 계정 범위 Blob Data Contributor(`:314`)
- Key Vault: `pseudonym-key` 비밀 읽기(`:265`)
- Foundry: Foundry User + OpenAI User(`:469-470`)
- Sandbox Group: Data Owner(`:1258`)

그래서 워커 하나가 탈취되면 다른 역할의 저장 데이터까지 읽고 쓸 수 있다. 특히 외부 데이터를 LLM에 넣는 `agent-assess`·`monitoring`가 프롬프트 주입에 노출되는 반경이 데이터베이스 전체다. 이 항목은 [한계](../../limitations.md) 45행·289행, [위협 모델](../../security/threat-model.md) 179행에 열린 과제로 남아 있다.

## 목표

1. 역할마다 실제로 쓰는 데이터만 접근하게 한다(아래 매트릭스).
2. 권한 매트릭스를 Bicep 한 곳(`workerDataGrants`)에 두고, 인프라 테스트로 고정한다.
3. **라이브에서 실제로 줄었는지** 확인한다. Bicep에서 빼는 것만으로는 기존 할당이 남는다(아래 제약).
4. 데모 경로가 그대로 동작함을 라이브 시나리오로 확인한다.
5. 한계·위협 모델·ADR·배포 기록을 갱신한다.

## 비목표

- Blob ABAC 조건(컨테이너 이름 패턴별 접근). 동의마다 컨테이너가 동적으로 생겨 역할 할당만으로는 컨테이너 범위를 줄 수 없다. 남는 한계로 문서화한다.
- `wake` ID 쪼개기(유지보수 sweep과 `outbox-pending` 작업이 같은 ID). 넓은 권한이 필요한 역할로 남기고 문서화한다.
- Service Bus 권한(이미 PR #142에서 분리), Metrics Publisher·AcrPull(모든 워커에 필요).
- 콘솔·eval·ops·smoke·rules ID 권한 재검토.
- 비용 근거 갱신(B), Entra 로그인·공인 인증서(C).

## 반목표 (기술적으로 돌아가도 실패인 경우)

- 드물게 타는 경로(동의 철회 뒤 삭제, 고충 처리, 26주 재생, 사전 번역)가 패널 데모 중 403으로 깨진다.
- Bicep만 바꾸고 옛 데이터베이스·계정 범위 할당이 Azure에 남아, 문서에는 "분리했다"고 쓰지만 실제 권한은 그대로다.

## 제약

- **증분 배포:** `azd provision`은 Bicep에서 빠진 역할 할당을 지우지 않는다. Cosmos SQL 역할 할당 이름은 `guid(cosmos.id, principalId, roleDefinitionGuid, scope)`(`infra/modules/cosmos.bicep:68`)라, 컨테이너 범위를 새로 만들어도 데이터베이스 범위 할당은 그대로 남는다. 옛 할당을 지우는 단계가 꼭 필요하다.
- Cosmos 컨테이너 범위(`container:<이름>`)는 모듈이 이미 지원한다(`cosmos.bicep:72`, 콘솔의 `consent_commands` 선례). 읽기는 내장 Data Reader(`…0001`), 읽기·쓰기는 Data Contributor(`…0002`)로 충분하고 사용자 정의 역할은 필요 없다.
- `build_deps`(`src/orchestrator/journey/adapters.py:451`)는 모든 역할에서 시작할 때 `load_pseudonym_key`를 호출한다(`:440`). 키 권한을 줄이려면 지연 로드가 먼저다.
- Cosmos 컨테이너 클라이언트는 저장소 메서드에서 지연 생성되므로, 권한 없는 컨테이너는 시작 때가 아니라 처음 접근할 때 403이 난다. 그래서 드문 경로까지 라이브로 돌려 봐야 한다.
- 모든 변경은 PR → CI 녹색 → squash merge. 인프라 테스트는 `RUN_INFRA_TESTS=1`일 때만 돈다.
- 패널 전이라 데모 환경(`rg-amalend`)을 깨면 안 된다. App Gateway는 평소 정지 상태다.

## 접근 방식

| 안 | 내용 | 장단점 |
|---|---|---|
| A. 워커 데이터 평면 분리 **(선택)** | 역할별 Cosmos 컨테이너·Blob 읽기/쓰기·키·Foundry·Sandbox 권한 축소 | 위협 모델의 가장 큰 열린 항목, 외부 승인 불필요. 드문 경로 403 위험 → 라이브 시나리오로 상쇄 |
| B. 비용 근거 갱신 | 12-27 뒤 고정비 재측정, SRE Agent·DDoS 학습 대 야간 정지 정리 | 작지만 12-27 전에는 측정 불가 → A 뒤에 진행 |
| C. 접근 경로 정상화 | Entra 로그인 복원, 공인 CA·도메인 | 테넌트 관리자 동의·도메인 등 외부 의존, ADR-007에서 의도적으로 미룸 |

사용자 선택: **A 먼저, 12-27 뒤 B.**

A 안에서 범위를 둘로 놓고 내 판단으로 넓은 쪽을 택했다.

- A-좁게: LLM을 쓰는 역할만 줄이기. 효과가 작고, 문서에 "부분 분리"라고 써야 한다.
- **A-전체(내 판단):** 모든 워커 역할에 매트릭스 적용. 대신 라이브 시나리오 목록을 검증 관문으로 둔다.

## 설계

### 권한 매트릭스 (초안, 빌더가 코드로 확정)

탐색으로 만든 초안이다. R = 읽기, W = 읽기·쓰기, — = 권한 없음.

> **정정(2026-12-24 구현).** 아래 표 일부는 코드 근거에 따라 고쳤다. 정본은 `infra/worker-data-grants.json`이다.

| 역할 | Cosmos 컨테이너 | `stData` Blob | `pseudonym-key` | Foundry·OpenAI | Sandbox |
|---|---|---|---|---|---|
| journey | applications W, consents W, classifications W, loans R, alerts R | Contributor | 예 | 예 | 예 |
| agent-assemble | applications W, consents W, classifications W | Contributor | — | — | — |
| agent-assess | applications W, consents W, classifications W | Reader | 예 | 예 | 예 |
| consent | consents W, deletion_proofs W, applications W, consent_commands W | Contributor | — | 예(삭제 정리) | 예(삭제 정리) |
| monitoring | applications W, grievances W, loans W, alerts W, translations W, consents R | Reader | 예 | 예 | 예 |
| wake | applications W, consents W, consent_commands W, deletion_proofs W, loans R, alerts R, grievances R, translations W | Contributor | — | 예(삭제 정리) | 예(삭제 정리) |

AI 게이트웨이(APIM)의 `allowedAppIds`(`resources.bicep:1121`, 지금은 워커 6개 + eval)도 데이터 권한으로 보고 매트릭스에 넣는다(내 판단). 모델 추론을 게이트웨이로 보내는 역할만 남긴다(초안: Foundry 권한이 있는 역할 중 삭제 정리만 하는 consent·wake 제외).

빌더가 확인할 점:

- `PublishingStore`는 Service Bus로 사전 번역 요청만 보내고 `translations`를 쓰지 않는다(`src/orchestrator/journey/publishing.py:27-57` 확인). `translations` 쓰기는 사전 번역 처리기(monitoring)와 재발행(wake)만 필요하다.
- `StoreCache`가 `classifications`를 쓰는 경로가 어느 역할에서 실제로 타는지 확인한다.
- 매트릭스가 코드와 다르면 **코드 사실이 우선**이다. 바꾼 칸과 근거(파일:줄)를 PR 설명에 적는다.

### Bicep

- `workerPrincipalIds` 대신 `workerDataGrants`(역할 → `{ cosmos: [{container, access}], blob: 'reader'|'contributor', pseudonymKey: bool, foundry: bool, sandbox: bool }`) 객체를 `workerBusGrants` 옆에 둔다. 각 모듈의 할당은 이 객체에서 만든다.
- Metrics Publisher·AcrPull은 지금처럼 모든 워커에 준다(`workerPrincipalIds`를 그 용도로만 남겨도 된다).

### 코드

- `load_pseudonym_key`를 지연 로드로 바꾼다(처음 쓸 때 한 번 읽고 캐시). 키가 없는 역할은 키를 쓰는 순간에만 실패해야 하고, 시작 때 실패하면 안 된다. 단위 테스트로 고정한다.
- Foundry·Sandbox 클라이언트도 시작 때 토큰을 받는다면 같은 방식으로 지연시킨다(빌더가 확인).

### 옛 할당 정리와 드리프트 확인

- 운영 도구(`python -m ops`)에 워커 데이터 평면 할당을 매트릭스와 비교하는 명령을 둔다. 예: `ops rbac workers status`(차이 출력), `ops rbac workers prune`(매트릭스에 없는 워커 할당 삭제, 기본은 dry-run).
- 대상은 Cosmos SQL 역할 할당, `stData`·Key Vault 비밀·Foundry 계정·Sandbox Group의 Azure 역할 할당이다. 워커 6개 principal에만 적용하고 다른 ID는 건드리지 않는다.
- 런북(`docs/runbook/deploy.md`)에 provision 뒤 `prune` → `status`의 차이 0 확인 순서를 넣는다.

### 롤아웃과 검증

기존 관례대로 **머지 → main 커밋을 `rg-amalend`에 배포** 순서를 따른다(내 판단, PR #142의 `7f7df3d` 선례). 머지 관문은 로컬·CI·인프라 테스트이고, 라이브 시나리오는 배포 뒤 확인이다.

1. 로컬: 단위 테스트, `ruff`, 인프라 테스트(`RUN_INFRA_TESTS=1`, 역할별 할당 단언).
2. 라이브: `azd provision` → 이미지 배포(지연 로드) → `ops rbac workers prune` → `status` 차이 0.
3. 라이브 시나리오(모두 통과해야 작업 완료로 본다). 시연 장면이 없는 셀러(`SCENE_APPLICANTS`에 없는 신청자)만 쓰고, 만든 기록은 지우지 않고 남긴다(사용자 결정). 쓴 신청·동의·대출 ID는 배포 기록에 적는다.
   - `ops smoke`
   - 신청 1건 처음부터 결정까지(assemble·assess·policy 포함)
   - 동의 철회 → 원본 삭제·삭제 증명
   - 고충 접수 → 결정
   - 사후 26주 재생(early-warning·collections·재조정 결정)
   - 사전 번역 1건
   - Service Bus `ops pause` 상태에서 `job-wake`가 직접 처리하는 경로는 이번 검증에 넣지 않는다(내 판단, 패널 데모는 버스 정상 상태). 남는 한계로 적는다.
4. 재생 뒤 24시간 동안 App Insights·진단 로그에서 Cosmos 403(substatus 5301), Key Vault 403, Blob 403, Foundry 401·403이 0건인지 확인한다. 관문이 아니라 사후 관찰이며 결과는 배포 기록에 적는다.
5. 403이 나오면(내 판단): 빠진 권한 한두 칸이 원인으로 특정되면 그 칸을 더하는 후속 PR로 고친다. 원인이 넓거나 불분명하면 PR revert → provision으로 옛 범위 할당을 다시 만든다(이름이 결정적이므로 그대로 복원된다).

### 문서

- `docs/limitations.md` 16·45·289행: 해소한 부분, 남는 한계(Blob 계정 범위, `wake`의 넓은 권한, 공유 Foundry 계정)를 정리한다.
- `docs/security/threat-model.md` 179행.
- ADR-014 개정 절(워커 ID 분리의 후속).
- `docs/runbook/deploy.md`(정리·드리프트 확인 절차), `docs/runbook/deploy-history.md` 새 항목, `docs/evidence.md`(보안 근거), `docs/architecture.md`의 ID·권한 설명.

## 빌더에게 맡기는 것

- 매트릭스 칸의 최종 확정(코드 근거 우선)과 PR 설명의 변경 근거.
- `workerDataGrants`의 정확한 모양과 모듈 인자.
- `ops` 명령 이름·출력 형식, Azure SDK와 `az` 호출 중 무엇을 쓸지.
- 시나리오를 돌리는 구체적인 명령(기존 `ops` 하위 명령 재사용 우선).
