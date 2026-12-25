# ADR-015: 규정 해설 검색(AI Search 하이브리드)

## 상태
채택(2026-12-22). 코드·인프라·평가는 반영했다. 라이브 `rg-amalend` 색인과 인용 확인은 [배포 런북](../runbook/deploy.md#규정-해설-최초-전환)의 절차로 한다.

## 맥락
- Azure AI Search(`srch-<sfx>`)는 Foundry Agent Service standard setup이 요구하는 벡터 저장소 연결로만 쓰였고, 코드에서 검색하는 곳이 없었다.
- 심사역 채팅은 판정의 규칙 원문(`policy.rules`)과 계산 과정(`policy.trace`)은 알지만, 규칙의 **취지**와 **확인 방법**은 "자료에 없음"이었다.
- 판정은 결정적 규칙(YAML)이 내린다([ADR-003](ADR-003-deterministic-policy.md)). 해설은 판정을 설명할 뿐 판정·한도·금리에 관여하지 않아야 하고, 다른 `rules_version`의 해설이 인용되면 안 된다.
- 스펙: `docs/superpowers/specs/2026-12-22-policy-manual-search-design.md`.

## 결정
- **원문:** `src/policy/manuals/usd-v1.md`·`usd-v2.md`(영어). 규칙 코드마다 `Purpose`·`What to verify`·`Common false signals` 세 절이고, 절 하나가 색인 문서 하나다. 코드 집합은 그 버전 YAML과 같아야 하며 본문에는 코드 이름 말고 **숫자를 쓰지 않는다**(임계값은 판정 trace가 근거다). `src/policy/manuals/published.json`이 버전별 개정 번호 `r<N>`과 sha256을 고정한다. 해설 개정은 규칙 버전을 올리지 않는다.
- **보관·색인:** 게시 Job `job-rules`가 해설을 WORM 컨테이너 `rulesets`에 `manual-<version>-r<N>.md`로 올리고, **그 Blob을 다시 읽어** 해시를 확인한 뒤 인덱스 `policy-manual`에 `mergeOrUpload`한다. 같은 버전의 옛 문서 id는 지운다. 이어 단락 id별 `sha256(title\ncontent)`를 담은 manifest `manual-<version>-r<N>.manifest.json`도 같은 WORM 컨테이너에 올리고, 콘솔은 표시 전에 검색 결과를 그 manifest와 대조해 다른 발췌를 버린다(manifest가 없으면 그 버전 해설을 보이지 않음, 2026-12-25). `ops rules publish`는 규칙에 이어 해설도 게시하고, `ops rules manual`(해설만)·`ops rules index`(WORM에서 다시 색인)·`ops rules status`(Blob·manifest·개정·문서 수 drift)를 둔다.
- **검색(A안):** 콘솔이 모델 호출 전에 가명 처리한 질문으로 하이브리드 검색(BM25 + `text-embedding-3-small` 벡터 1536차원, 시맨틱 랭커 없음)을 한다. 필터는 판정의 `rules_version`과 걸린 코드(`reason_codes`)·적용된 대체 코드(trace `substitutions`)이고 상위 3단락을 쓴다. 코드가 없으면 검색하지 않는다. 단락은 `manual.<code>.<section>` 근거로 생성·검토 모델에 같이 주며, `validate_draft`는 이번에 넣은 경로만 받는다. 정책·확인 칩은 `verify` 절을 id로 읽어 `Policy manual: <code> — <첫 문장>` 줄을 최대 3개 붙인다.
- **장애 처리:** 검색·임베딩이 실패하거나 시간 초과(연결 3초·읽기 5초, 재시도 없음)되면 해설 없이 답하고 `officer_chat manual_unavailable reason=<type>`를 남긴다. 자유 질문 검색의 사용 근거는 App Insights 커스텀 이벤트 `manual_retrieval`(`rules_version`·문서 id·순위·지연)로만 남기고 질문 원문은 남기지 않는다. 칩의 id 조회는 이 이벤트를 남기지 않는다.
- **권한:** `id-console`은 Search Index Data Reader, `id-rules`는 Search Index Data Contributor·Search Service Contributor(인덱스 생성)와 Foundry 계정의 Cognitive Services OpenAI User. 다만 Foundry 프로젝트 관리 ID도 capability host용 Search Index Data Contributor·Search Service Contributor를 가져 이 인덱스에 쓸 수 있다(`infra/modules/foundry/roles-pre.bicep`, [위협 모델](../security/threat-model.md) AI10 부분 완화). `MANUAL_SEARCH_ENDPOINT` 등은 `ca-console`과 `job-rules`에만 넣고, 값이 없으면 검색을 끈다.
- **임베딩 직접 호출([ADR-010](ADR-010-ai-gateway.md) 예외):** 임베딩은 APIM 게이트웨이를 거치지 않고 Foundry 계정 `/openai/v1/embeddings`를 관리 ID로 직접 부른다. 에이전트별 토큰 한도와 콘텐츠 안전이라는 게이트웨이의 목적이 임베딩에는 해당하지 않고, 경로를 하나 줄이기 위해서다.

## 검토한 대안
| 대안 | 장점 | 기각 이유 |
|---|---|---|
| B. Foundry `file_search` | 코드가 가장 적다(인덱스는 BYO AI Search에 자동 생성) | 검색 여부를 모델이 정하고, 결과가 주석으로 돌아와 `validate_draft`와 독립 검토가 확인하지 못한다. 버전마다 저장소를 따로 둬야 한다 |
| C. Foundry `azure_ai_search` 도구 + 자체 인덱스 | 스키마를 우리가 정한다 | 검색을 모델이 하므로 B와 같은 인용·검토 공백이 생긴다 |
| 키워드(BM25)만 | 임베딩 배포가 필요 없다 | 질문 표현이 해설 문구와 다를 때 놓칠 수 있어 하이브리드를 택했다(품질은 라이브에서 확인) |
| 해설을 스냅샷에 통째로 넣기 | 검색 인프라가 필요 없다 | 24,000자 스냅샷 예산을 차지하고 어떤 단락을 근거로 썼는지 남지 않는다 |

## 결과
- AI Search가 벡터 저장소 연결에 더해 규정 해설 검색이라는 업무를 갖는다. 검색 범위가 버전과 코드로 좁혀지고 결과도 다시 거른다.
- 색인 문서마다 `rules_version`·`revision`·`sha256`을 담지만, 채팅 인용과 `manual_retrieval`로 추적되는 것은 `rules_version`과 코드·절(문서 id)까지이고 그때의 개정 번호는 남기지 않는다. 인덱스를 잃어도 `ops rules index`로 원본에서 다시 만든다.
- 배포물이 늘었다: 임베딩 모델 배포, 역할 할당, 콘솔·eval 이미지의 `azure-search-documents`, 해설 원문.
- 평가(`src/evals/suites/officer_chat.py`)는 저장소 원문을 읽는 결정적 retriever를 써 인용 동작(`purpose`·`verify`·판정에 없는 코드)만 잰다. 하이브리드 검색 품질과 `ops smoke`의 Search 점검은 없다([한계](../limitations.md#규정-해설-검색)).

## 재검토 조건
- 해설이 커지거나 자유 질문에서 엉뚱한 절이 자주 뽑히면 검색 품질 평가와 시맨틱 랭커를 검토한다.
- 한국어 질문을 바로 받게 되면 다국어 분석기·해설 원문을 검토한다(지금은 영어만).
- 임베딩 호출에 토큰 한도·감사가 필요해지면 APIM 경유로 옮긴다.

## 근거
- 스펙: `docs/superpowers/specs/2026-12-22-policy-manual-search-design.md`
- 코드: `src/policy/manual.py`, `src/agents/manual_search.py`, `src/agents/officer_chat.py`, `src/opsjob/manual_index.py`, `src/opsjob/rules.py`, `src/ops/rules.py`, `src/ops/cli.py`
- 인프라: `infra/resources.bicep`, `infra/main.bicep`, `infra/modules/search.bicep`
- 테스트: `tests/policy/test_policy_manual.py`, `tests/agents/test_manual_search.py`, `tests/opsjob/test_manual_index.py`, `tests/infra/test_manual_search.py`
