# 규정 해설 검색(AI Search 하이브리드) 설계

- 상태: 승인(2026-12-22)
- 관련: [규칙 저장소 설계](2026-12-22-rules-store-worm-appconfig-design.md), ADR-003(결정적 정책), ADR-010(AI 게이트웨이)

## 1. 의도와 이유

아키텍처에는 Azure AI Search(`srch-<sfx>`)가 있다. 하지만 지금은 Foundry Agent Service Standard 구성이 요구하는 벡터 저장소 연결로만 쓰인다. 코드에서 이를 검색하는 곳은 없다.

이번 작업의 목표는 AI Search가 실제로 제 몫을 하게 만드는 것이다. 심사역 채팅이 **판정에 적용된 규칙 버전의 규정 해설**(각 규칙 코드의 취지와 확인 방법)을 검색해 인용하게 한다. 예를 들어 심사역이 "R108이 왜 걸렸고 무엇을 확인해야 하나요?"라고 물으면, 채팅이 그 판정의 `rules_version`에 맞는 해설 단락을 찾아 근거로 제시한다.

판정은 지금처럼 결정적 규칙(YAML)이 내린다. 해설은 판정을 **설명**할 뿐, 판정에 개입하지 않는다.

## 2. 목표, 비목표, 반목표

**목표**
- 버전별 규정 해설 원문(`usd-v1`, `usd-v2`)을 만든다. 각 규칙 코드(R/S)를 한 절로 다룬다.
- 해설을 규칙 게시 파이프라인(`job-rules`)으로 WORM에 보관하고, AI Search 인덱스 `policy-manual`에 색인한다. 규칙 버전과 해설 버전이 어긋나지 않게 한다.
- 심사역 채팅은 다음 순서로 동작한다.
  1. 콘솔이 하이브리드(키워드와 벡터) 검색으로 해설 단락을 먼저 찾는다. 범위는 판정의 `rules_version`과, 판정에 걸린 규칙 코드다.
  2. 찾은 단락을 인용 가능한 근거로 넣는다.
  3. 생성 모델이 그 근거를 인용하고, 검토 모델은 같은 단락을 보고 판단한다.
- 어떤 단락을 근거로 썼는지 로그와 지표로 남긴다.

**비목표**
- 유사 과거 사례 검색은 하지 않는다. 사용자가 범위에서 뺐다.
- Foundry `file_search`나 `azure_ai_search` 도구는 쓰지 않는다. 검색은 서버 코드가 한다.
- 시맨틱 랭커는 켜지 않는다(`semanticSearch: disabled` 유지). 순위는 하이브리드 RRF로 충분하다.
- 한국어 해설 원문은 만들지 않는다. 모델 입력은 지금처럼 영어이고, 화면 번역은 기존 경로를 따른다.

**반목표** (기술적으로 동작해도 실패로 보는 경우)
- 해설 텍스트가 판정, 한도, 금리에 영향을 준다.
- 다른 `rules_version`의 해설이 인용된다.
- 해설에 적힌 숫자와 YAML 임계값이 따로 놀아 어긋난다.
- 검색이나 임베딩 장애 때문에 채팅이나 판정이 멈춘다.
- 인용 검증(`validate_draft`)이나 독립 검토를 우회하는 경로가 생긴다.

## 3. 제약

- 모든 데이터 평면 접근은 Entra(MI)로만 한다. AI Search는 `disableLocalAuth: true`와 `publicNetworkAccess: disabled`를 유지한다.
- 색인은 VNet 안에서 돈다(`job-rules`, 기존 PE). 콘솔(`ca-console`, `id-console`)은 기존 PE로 검색한다.
- 해설은 신뢰된 원문이다. PR 리뷰를 거치고 WORM에 보관된다. 그래도 모델 입력에서는 지금처럼 '데이터이지 지시가 아님'으로 다룬다.
- `RULES_STORE_ENABLED=false`(동봉 모드)인 환경도 계속 동작해야 한다. 아래 5.6을 따른다.
- 비용은 데모 규모로 유지한다. AI Search는 지금 Basic 그대로 쓰고, 임베딩 모델 배포 하나를 소용량으로 더한다.

## 4. 검토한 접근(선택: A)

| 안 | 내용 | 득실 |
|---|---|---|
| **A. 콘솔이 먼저 검색해 근거로 주입(선택)** | 질문마다 콘솔이 우리 인덱스를 `rules_version`과 코드로 범위를 좁혀 검색한다. 찾은 단락을 facts 경로(`manual.<code>.<section>`)로 넣는다 | 버전이 정확히 맞는다. 인용 검증과 독립 검토 구조를 그대로 둔다. 근거를 감사할 수 있다. 대신 코드량이 가장 많다(스키마, 색인, 검색, 임베딩 배포) |
| B. Foundry `file_search` | 해설을 Foundry 벡터 저장소에 올린다(인덱스는 BYO AI Search에 자동으로 생긴다) | 코드가 가장 적다. 하지만 검색 여부를 모델이 정한다. 결과가 주석으로 돌아와 `validate_draft`와 검토 모델이 확인하지 못한다. 버전마다 저장소를 따로 둬야 한다 |
| C. Foundry `azure_ai_search` 도구 + 우리 인덱스 | 스키마는 우리 것이고 검색은 모델이 한다 | B와 같은 인용과 검토 공백이 생긴다 |

검색 방식은 **하이브리드**(BM25와 벡터, `text-embedding-3-small`)로 사용자가 골랐다.

## 5. 결정된 설계

### 5.1 해설 원문

- 위치는 `src/policy/manuals/<rules_version>.md`(`usd-v1.md`, `usd-v2.md`)이고 영어로 쓴다.
- 구조는 규칙 코드마다 `## <code> — <title>` 절 하나다. 각 절에는 아래 하위 절이 순서대로 들어가며, 하위 절 하나가 색인 문서 하나가 된다.
  - `### Purpose`: 규칙의 취지
  - `### What to verify`: 심사역이 확인할 것
  - `### Common false signals`: 오탐 가능성
- 절 집합은 그 버전 YAML의 규칙 코드 집합과 같아야 한다. 현재 코드는 다음과 같다.
  - `usd-v2`: R001–R004, R102–R113, S001–S005
  - `usd-v1`: R001–R003, R102–R110, S001–S002
- 테스트로 양쪽 누락과 잉여를 모두 막는다.
- **숫자 금지**: 본문에 숫자를 쓰지 않는다. 코드 이름은 예외다. 임계값은 판정 trace의 facts가 이미 근거로 제공한다. 이 규칙 덕분에 해설과 YAML이 어긋날 수 없다(테스트로 검사).
- 해시는 `src/policy/manuals/published.json`에 둔다. LF 바이트의 sha256이며 `.gitattributes`도 LF로 지정한다. 규칙 해시(`rulesets/published.json`)와는 별도 파일이다.
- **개정(제 판단)**: 해설은 판정을 바꾸지 않으므로, 오탈자나 설명 보강 때문에 규칙 버전을 올리지 않는다. 해설은 규칙 버전 안에서 개정 번호 `r<N>`을 가진다.
  - 원문 파일은 늘 최신 개정 하나(`usd-v2.md`)다. `published.json`은 버전마다 `{"revision": N, "sha256": ...}`를 기록한다.
  - 개정하려면 PR에서 원문과 `revision`·해시를 함께 올린다.

### 5.2 보관과 색인(게시 파이프라인 확장)

- `ops rules publish <version>`이 규칙 Blob 다음으로 아래 일을 이어서 한다.
  1. 해설 Blob `manual-<version>-r<N>.md`를 WORM 컨테이너 `rulesets`에 Put한다(덮어쓰기 금지, 같은 해시면 멱등). 개정마다 Blob이 새로 생기고, 옛 개정은 WORM에 남는다.
  2. **그 Blob을 다시 읽어** 해시를 검증한 뒤, 그 버전의 문서를 인덱스에 `mergeOrUpload`한다.
  3. 같은 버전에서 이전 개정의 문서 id가 남아 있으면 지운다(섹션이 줄었을 때).
- 이미 게시된 `usd-v1`과 `usd-v2`는 규칙 Blob이 있으므로 그대로 두고, 해설 Blob(r1)과 색인만 추가된다.
- 해설만 개정할 때는 `ops rules manual <version>`을 쓴다. 규칙 Blob과 포인터는 건드리지 않고, 위 1~3단계만 수행한다.
- 인덱스를 잃었을 때는 `ops rules index <version>`을 쓴다. 현재 개정의 **WORM Blob**에서 다시 색인하고, Blob은 쓰지 않는다.
- 색인의 원본은 늘 WORM Blob이다. 그래서 "심사역이 본 해설"은 언제나 불변 원본으로 거슬러 올라갈 수 있다.
- 사전 점검은 규칙과 같다. 추적 중인 변경이 없고, HEAD가 `origin/main` 안에 있고, 해설 해시가 `published.json`과 일치해야 한다.
- 인덱스 `policy-manual`의 스키마는 아래와 같다. 없으면 Job이 만들고(create_or_update), 있으면 그대로 쓴다.

| 필드 | 타입 | 속성 |
|---|---|---|
| `id` | string | key. `<version>-<code>-<section>` (예: `usd-v2-R108-verify`) |
| `rules_version` | string | filterable |
| `code` | string | filterable |
| `section` | string | filterable (`purpose`·`verify`·`false_signals`) |
| `title` | string | searchable |
| `content` | string | searchable (en.microsoft 분석기) |
| `content_vector` | Collection(Single) 1536 | HNSW, cosine |
| `sha256` | string | 해설 Blob 해시(드리프트 확인용) |
| `revision` | int32 | filterable. 해설 개정 번호 |

- `ops rules status`는 버전별로 아래 항목을 비교해 `drift`에 보고한다.
  - 해설 Blob(현재 개정)의 해시
  - `published.json`의 `revision`과 해시
  - 인덱스 문서의 `revision`·`sha256`, 그리고 문서 수(기대 수 = 코드 수 × 3)

### 5.3 채팅 검색과 주입

- 콘솔이 `OfficerChat.ask`를 부르기 전에 `ManualRetriever.retrieve(rules_version, codes, question)`을 호출한다.
  - `codes`: 스냅샷에 저장된 판정의 걸린 코드(`reason_codes`, R 코드)와 적용된 대체 코드(trace의 `substitutions`, S 코드)를 합친 집합.
  - 필터: `rules_version eq '<v>' and search.in(code, '<codes>')`.
  - **`codes`가 비면(제 판단) 검색하지 않는다.** 승인 건 등 걸린 규칙이 없는 판정에 무관한 해설을 끌어오지 않기 위해서다. 이때 `manual` 목록은 비어 있다.
  - 하이브리드 질의: 질문 텍스트로 BM25와 벡터(질문 임베딩, k=10)를 함께 돌리고, 상위 **3** 단락을 쓴다.
- 결과는 두 곳에 들어간다.
  - facts에 경로 `manual.<code>.<section>`으로 추가한다. `display`는 `"<code> <title> — <section 제목> (rules <version>)"`, `label`은 `"Policy manual"`, `unit`은 `text`다.
  - 단락 본문은 payload의 `manual` 목록(`[{path, content}]`)에 넣는다.
- 생성과 검토 지침(`INSTRUCTIONS`, `REVIEW_INSTRUCTIONS`)에 아래 원칙을 더한다.
  - 해설은 규칙의 취지와 확인 방법을 설명할 때만 쓰고, 그때는 `manual.*` 경로를 인용한다.
  - 해설은 이 신청의 사실을 만들지 않는다.
  - 다른 코드의 해설로 이 판정을 설명하지 않는다.
  - 검토 모델에도 같은 `manual` 목록을 준다.
- `validate_draft`가 받아 주는 경로는 이번 요청에 실제로 넣은 `manual.*` 경로뿐이다. 이는 기존 facts 규칙과 같다.
- 제안 칩 `policy`와 `checks`(서버 결정적 답)에도 같은 단락을 붙인다. 판정 코드별 `verify` 절을 id로 직접 읽으므로 벡터 검색은 필요 없다. 표기는 `Policy manual: <code> — <첫 문장>` 한 줄씩이며, 최대 3줄이다.
- **장애 처리**: 검색이나 임베딩이 실패하거나 시간 초과되면(연결 3초, 읽기 5초) 해설 없이 기존 동작대로 답한다. 로그에 `officer_chat manual_unavailable reason=<type>`를 남긴다. 판정과 채팅 어느 쪽도 막지 않는다.
- 근거 기록: 자유 질문 검색마다 `rules_version`, 검색된 문서 id, 순위, 지연 시간을 App Insights 커스텀 이벤트 `manual_retrieval`로 남긴다. 질문 원문은 남기지 않는다. 칩의 id 조회는 남기지 않는다.

### 5.4 임베딩

- 모델 배포를 하나 더한다. `text-embedding-3-small`이고, `modelDeployments`에 추가하며 SKU는 기존 `chatModelSku` 규칙을 따르고 용량은 소용량이다. 차원은 1536이다.
- 호출 경로는 **Foundry 계정 엔드포인트에 MI로 직접** 붙는다(`/openai/v1/embeddings`). 채점자 직접 호출과 같은 방식이다(제 판단). APIM 게이트웨이를 거치지 않는 이유는 둘이다. 에이전트별 토큰 한도와 콘텐츠 안전이라는 ADR-010의 목적이 임베딩에는 해당하지 않고, 경로를 하나 줄이기 위해서다. ADR에 이 예외를 기록한다.
- 색인(`job-rules`)과 검색(`ca-console`)은 같은 모델과 같은 차원을 쓴다. 인덱스 문서에 모델 이름을 남길 필요는 없다(고정).

### 5.5 인프라와 권한

- `infra/modules/search.bicep`은 지금 그대로 둔다(Basic, 비공개, 로컬 인증 끔).
- 역할 할당

| ID | 역할 | 범위 |
|---|---|---|
| `id-rules` | Search Index Data Contributor, Search Service Contributor(인덱스 생성) | `srch-<sfx>` |
| `id-console` | Search Index Data Reader | `srch-<sfx>` |
| `id-rules`, `id-console` | Cognitive Services OpenAI User | Foundry 계정 (이미 있으면 재사용) |

- 환경 변수
  - `ca-console`과 `job-rules`에 `MANUAL_SEARCH_ENDPOINT`, `MANUAL_INDEX=policy-manual`, `EMBEDDING_DEPLOYMENT=text-embedding-3-small`, `EMBEDDING_ENDPOINT`(Foundry 계정)를 넣는다.
  - `MANUAL_SEARCH_ENDPOINT`가 없으면 검색을 끈다. 기존 동작 그대로이며, 테스트와 로컬 개발용이다.
- 의존성: `azure-search-documents`를 콘솔 이미지와 eval 이미지에 추가한다(eval 이미지는 `job-rules`가 쓴다). 버전은 고정한다.
- 콘솔과 eval Dockerfile이 `src/policy/manuals`를 복사한다.

### 5.6 동봉 모드와 전환

- 해설 검색은 `RULES_STORE_ENABLED`와 독립이다. 인덱스는 게시 Job이 채우고, 콘솔은 인덱스만 읽는다.
- 인덱스가 비어 있으면(재배포 직후 등) 장애 처리와 같이 해설 없이 답한다.
- 라이브 전환 순서
  1. 이미지 배포(console, eval)
  2. provision(역할, 임베딩 배포, 환경 변수)
  3. `ops rules manual usd-v1`, `ops rules manual usd-v2`. 해설 Blob(r1)을 게시하고 색인한다.
  4. 콘솔에서 R108 질문으로 해설 인용을 확인한다.

### 5.7 평가와 테스트

- 단위 테스트
  - 해설과 YAML의 코드 집합 일치, 숫자 금지, 해시 일치
  - 문서 분할과 id 규칙
  - 검색 필터 문자열(버전과 코드)
  - facts와 payload 주입
  - `validate_draft`가 주입하지 않은 `manual.*` 경로를 거부하는지
  - 장애 시 해설 없이 응답하는지
  - 칩 `policy`와 `checks`의 해설 줄
- 인프라 테스트: 역할 할당, 임베딩 배포, 환경 변수, `MANUAL_*`가 콘솔과 `job-rules`에만 붙는지
- 평가(`src/evals/suites/officer_chat.py`): 해설 인용 케이스 3개를 더한다. **평가는 저장소의 해설 원문을 읽는 결정적 retriever를 쓴다(제 판단).** 같은 코드 필터를 쓰고 순위는 절 순서를 따른다. 그래서 eval 이미지와 `id-eval`에는 Search 권한이 필요 없다. 평가 대상은 채팅이 해설을 바르게 쓰는지이고, 하이브리드 검색 품질은 라이브 전환 때 확인한다(5.6 4단계).
  - 판정에 걸린 코드의 취지 질문 → `manual.<code>.purpose` 인용
  - 확인 방법 질문 → `verify` 인용
  - 판정에 없는 코드 질문 → 해설이 주입되지 않으므로 해설이나 다른 신청 정보를 꾸며내지 않음
- 스모크(제 판단): `ops smoke`에는 넣지 않는다. smoke Job ID에 Search 권한을 늘리지 않기 위해서다. 인덱스 상태는 `ops rules status`(문서 수·개정·해시)로 확인한다.

### 5.8 문서

- 새 ADR을 쓴다(AI Search 규정 해설 검색, 임베딩 직접 호출 예외 포함).
- 갱신 대상: 아키텍처(AI Search 행의 용도), agents.md(심사역 채팅), 위협 모델(해설 경유 프롬프트 주입과 버전 혼동), runbook(publish, manual, index), 한계, README.
- 덱(제 판단): 생성기로 만드는 `docs/deck/capstone-pitch.yaml`을 고치고 다시 빌드한다. 기존 AI Search 언급을 실제 용도로 바꾸고, 검색 흐름 장표 한 장을 **부록**에 더한다. 본편 대본 한도(53분)는 지키고, 수작업 덱(`capstone.pptx` 등)은 건드리지 않는다.
- 런북의 '최초 전환'과 ADR에 임베딩 직접 호출 예외를 적는다.
- 임베딩 배포는 `format: OpenAI`라 smoke의 `chat_models`와 게이트웨이 연결 목록에 섞이지 않게 걸러야 한다(빌더 처리).

## 6. 빌더에게 맡기는 것

- 해설 본문 작성. 규칙 메시지와 기존 agents.md 설명에서 벗어나지 않게 쓰고, 숫자 금지를 지킨다.
- `ManualRetriever`의 모듈 위치(`src/agents/` 또는 `src/console/`)와 SDK 호출 세부.
- 임베딩 배포 용량 값과 API 버전.
- 덱 장표 배치.
