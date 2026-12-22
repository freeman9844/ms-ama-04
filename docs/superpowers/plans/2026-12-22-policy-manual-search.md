# 규정 해설 검색(AI Search 하이브리드) 구현 계획

> **에이전트 작업자용:** 필수 하위 스킬: superpowers:subagent-driven-development(권장) 또는 superpowers:executing-plans로 작업별로 구현한다. 단계는 체크박스(`- [ ]`)로 추적한다.

**목표:** 심사역 채팅이 판정의 `rules_version`과 걸린 규칙 코드로 범위를 좁혀 AI Search(`policy-manual`)에서 규정 해설 단락을 하이브리드 검색해, 인용 가능한 근거로 쓰게 한다.

**구조:** 해설 원문(`src/policy/manuals/*.md`)은 `job-rules`가 WORM Blob에 올리고, 그 Blob을 다시 읽어 `text-embedding-3-small` 벡터와 함께 색인한다. 콘솔의 `OfficerChat.ask`는 생성 전에 `ManualRetriever`로 상위 3단락을 찾아 facts(`manual.<code>.<section>`)와 payload `manual`에 넣는다. 그래서 기존 `validate_draft`와 독립 검토가 그대로 해설 인용을 검증한다. 검색 장애는 해설 없이 기존 동작으로 떨어진다.

**기술 스택:** Python 3.12, pydantic, httpx, `azure-search-documents`, Azure AI Search Basic(비공개, MI 전용), Foundry `text-embedding-3-small`, Bicep, pytest

**설계 문서:** `docs/superpowers/specs/2026-12-22-policy-manual-search-design.md`

## 전역 제약

- 인덱스 이름: `policy-manual`. 문서 id: `<version>-<code>-<section>`. section: `purpose`·`verify`·`false_signals`.
- 하위 절 제목은 정확히 `### Purpose`, `### What to verify`, `### Common false signals`이고, 이 순서를 지킨다. 규칙 절 제목은 `## <code> — <title>`(em dash `—`)이다.
- 해설 본문과 제목에는 숫자가 없어야 한다. 예외는 코드 토큰 `\b[RS]\d{3}\b`뿐이다.
- 해설 해시는 LF 바이트의 sha256이고 `src/policy/manuals/published.json`에 `{"<ver>": {"revision": N, "sha256": "..."}}`로 둔다. Blob 이름은 `manual-<ver>-r<N>.md`이다.
- 임베딩: 배포 `text-embedding-3-small`, 1536차원. Foundry 계정(`https://<ais>.openai.azure.com`)의 `/openai/v1/embeddings`를 MI(`https://cognitiveservices.azure.com/.default`)로 직접 호출한다. APIM은 거치지 않는다.
- 검색: 하이브리드 질의(BM25 + 벡터 k=10), 상위 **3**단락, 필터 `rules_version eq '<v>' and search.in(code, '<c1>,<c2>', ',')`. 코드 집합이 비면 검색하지 않는다. 타임아웃은 연결 3초, 읽기 5초다.
- 장애 로그는 `officer_chat manual_unavailable reason=<예외 타입명>`이다. App Insights 커스텀 이벤트 이름은 `manual_retrieval`이고 `rules_version`·`doc_ids`·`ranks`·`latency_ms`만 담는다. 질문 원문은 남기지 않는다.
- 환경 변수 `MANUAL_SEARCH_ENDPOINT`, `MANUAL_INDEX=policy-manual`, `EMBEDDING_DEPLOYMENT=text-embedding-3-small`, `EMBEDDING_ENDPOINT`는 `ca-console`과 `job-rules`에만 둔다. `MANUAL_SEARCH_ENDPOINT`가 없으면 검색을 끈다.
- `azure-search-documents`는 정확한 버전으로 고정한다(`requirements-console.txt`, `requirements-eval.txt`, `pyproject.toml`). 버전은 `pip index versions azure-search-documents`의 최신 안정판으로 한다.
- 시맨틱 랭커는 켜지 않는다. Foundry `file_search`·`azure_ai_search` 도구는 쓰지 않는다.
- 테스트 명령: `.venv\Scripts\python.exe -m pytest <대상> -q -p no:warnings`. 인프라 테스트는 `$env:RUN_INFRA_TESTS='1'`이 필요하다. 전체 스위트는 로컬에서 멈추므로 대상만 돌린다.
- 커밋 메시지 끝에는 `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`와 `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58` 트레일러를 붙인다.

## 리뷰 초점

1. **다른 버전·다른 코드의 해설 혼입**: 필터 문자열에 버전·코드 형식이 아닌 값이 들어오면 `ValueError`로 거부해야 한다(필터 주입). Task 2의 `test_manual_filter_rejects_injection`이 고정한다.
2. **검색 결과가 필터를 벗어난 문서를 돌려줄 때**(인덱스 오염): 결과의 `rules_version`·`code`가 요청과 다르면 버린다. Task 2의 `test_azure_retriever_drops_out_of_scope_hits`가 고정한다.
3. **해설만 있고 판정 근거가 없는 질문**: 걸린 코드가 없는 판정(승인 건)은 검색 호출 자체가 없어야 한다. Task 3의 `test_no_codes_means_no_retrieval`이 고정한다.
4. **Blob과 저장소 원문 불일치**: 색인 원본은 WORM Blob이다. Blob 해시가 `published.json`과 다르면 색인하지 않는다. Task 4의 `test_index_refuses_tampered_blob`이 고정한다.
5. **개정 후 남는 옛 문서**: 개정으로 섹션이 줄면 그 버전의 옛 id를 지운다. 다른 버전 문서는 건드리지 않는다. Task 4의 `test_index_deletes_only_stale_ids_of_same_version`이 고정한다.

---

### Task 1: 해설 원문과 `policy.manual` 파서

**Files:**
- Create: `src/policy/manual.py`, `src/policy/manuals/usd-v1.md`, `src/policy/manuals/usd-v2.md`, `src/policy/manuals/published.json`
- Modify: `.gitattributes`(`src/policy/manuals/*.md text eol=lf` 추가)
- Test: `tests/policy/test_policy_manual.py`

**Interfaces:**
- Produces:
  - `MANUALS_DIR: Path`
  - `SECTIONS: tuple[tuple[str, str], ...] = (("purpose", "Purpose"), ("verify", "What to verify"), ("false_signals", "Common false signals"))`
  - `@dataclass(frozen=True) class ManualPassage`: 필드 `rules_version: str, code: str, section: str, title: str, content: str`. 속성 `id -> "<ver>-<code>-<section>"`, `path -> "manual.<code>.<section>"`, `heading -> SECTIONS 라벨`
  - `class ManualError(ValueError)`
  - `parse_manual(version: str, raw: bytes) -> tuple[ManualPassage, ...]`: 파일 순서대로, 코드마다 3개씩
  - `rule_codes(rules: UsdRuleSet) -> tuple[str, ...]`: knockouts → refers → substitutions 순서
  - `manual_published(manuals_dir: Path = MANUALS_DIR) -> dict[str, dict]`
  - `read_manual(version: str, manuals_dir: Path = MANUALS_DIR) -> bytes`
  - `manual_blob_name(version: str, revision: int) -> str`

- [ ] **Step 1: 실패하는 테스트 작성**

```python
@pytest.mark.parametrize("version", ["usd-v1", "usd-v2"])
def test_manual_sections_match_ruleset_codes(version):
    passages = parse_manual(version, read_manual(version))
    assert {p.code for p in passages} == set(rule_codes(load_rules(version)))
    assert len(passages) == 3 * len(rule_codes(load_rules(version)))

@pytest.mark.parametrize("version", ["usd-v1", "usd-v2"])
def test_manual_hash_and_revision_are_published(version):
    entry = manual_published()[version]
    assert entry["revision"] >= 1
    assert hashlib.sha256(read_manual(version)).hexdigest() == entry["sha256"]
    assert b"\r\n" not in read_manual(version)

def test_parse_rejects_digits_outside_codes():
    raw = _manual("R001", purpose="Wait six months.")   # 통과
    parse_manual("usd-v1", raw)
    with pytest.raises(ManualError):
        parse_manual("usd-v1", _manual("R001", purpose="Wait 6 months."))

def test_parse_rejects_missing_or_reordered_sections():
    with pytest.raises(ManualError):
        parse_manual("usd-v1", b"## R001 \xe2\x80\x94 T\n### Purpose\nA.\n### Common false signals\nB.\n")

def test_passage_id_and_path():
    p = parse_manual("usd-v2", _manual("R108"))[1]
    assert (p.id, p.path, p.section, p.heading) == ("usd-v2-R108-verify", "manual.R108.verify", "verify", "What to verify")

def test_blob_name():
    assert manual_blob_name("usd-v2", 1) == "manual-usd-v2-r1.md"
```

(`_manual(code, purpose=...)`는 테스트 안의 작은 빌더로, 세 하위 절이 있는 한 코드 절의 바이트를 만든다.)

- [ ] **Step 2: 실패 확인** — `.venv\Scripts\python.exe -m pytest tests/policy/test_policy_manual.py -q -p no:warnings` → `ModuleNotFoundError: policy.manual`

- [ ] **Step 3: `src/policy/manual.py` 구현**

`# `로 시작하는 맨 앞 제목과 첫 `## ` 전의 서문은 무시한다. 각 `## ` 절은 정확히 세 `### ` 하위 절을 SECTIONS 순서로 가져야 한다. 하위 절 본문은 앞뒤 공백을 걷고 비어 있으면 안 된다. 같은 코드가 두 번 나오거나 코드 형식이 `^[RS]\d{3}$`가 아니면 `ManualError`다. 숫자 검사는 제목과 본문 각각에서 코드 토큰을 지운 뒤 `\d`를 찾는다.

- [ ] **Step 4: 해설 원문 작성**

`usd-v2.md`(R001–R004, R102–R113, S001–S005)와 `usd-v1.md`(R001–R003, R102–R110, S001–S002)를 영어로 쓴다. 각 코드의 취지·확인할 것·오탐 가능성을 YAML `message`와 `docs/agents.md`의 설명 범위 안에서 쓴다. 임계값은 "the ruleset threshold"처럼 숫자 없이 가리킨다. 두 파일을 LF로 저장하고 sha256을 계산해 `published.json`에 `revision: 1`로 기록한다.

- [ ] **Step 5: 통과 확인** — 같은 명령 → 모두 PASS

- [ ] **Step 6: 커밋** — `feat(policy): 규정 해설 원문과 파서`

---

### Task 2: 임베딩과 해설 검색기

**Files:**
- Create: `src/agents/manual_search.py`
- Test: `tests/agents/test_manual_search.py`

**Interfaces:**
- Consumes: Task 1의 `ManualPassage`, `parse_manual`, `read_manual`, `MANUALS_DIR`, `SECTIONS`
- Produces:
  - 상수 `MANUAL_TOP = 3`, `VECTOR_K = 10`, `CONNECT_TIMEOUT_S = 3.0`, `READ_TIMEOUT_S = 5.0`, `EMBEDDING_DIMENSIONS = 1536`, `COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"`
  - `class ManualRetriever(Protocol)`:
    - `retrieve(rules_version: str, codes: Sequence[str], question: str) -> tuple[ManualPassage, ...]`
    - `lookup(rules_version: str, codes: Sequence[str], section: str) -> tuple[ManualPassage, ...]`: 코드 순서대로, 최대 3개, 없는 문서는 건너뛴다
  - `manual_filter(rules_version: str, codes: Sequence[str]) -> str`: 버전은 `^usd-v\d+$`, 코드는 `^[RS]\d{3}$`. 하나라도 어긋나거나 codes가 비면 `ValueError`
  - `class Embedder(endpoint: str, deployment: str, token: Callable[[], str], *, client: httpx.Client | None = None)`, `.embed(texts: Sequence[str]) -> list[list[float]]`. 1536차원이 아니면 `ValueError`
  - `class AzureManualRetriever(endpoint: str, index: str, embedder: Embedder, credential: Any, *, log: logging.Logger = logging.getLogger("agents.manual_search"), search_client: Any = None)`
  - `class BundledManualRetriever(manuals_dir: Path = MANUALS_DIR)`: 질문을 무시한다. 코드 순서, 그다음 SECTIONS 순서로 상위 3개를 돌려준다(평가용, 결정적).
  - `build_retriever(env: Mapping[str, str], credential: Any) -> ManualRetriever | None`: `MANUAL_SEARCH_ENDPOINT`가 없으면 `None`

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_manual_filter():
    assert manual_filter("usd-v2", ["R108", "S003"]) == "rules_version eq 'usd-v2' and search.in(code, 'R108,S003', ',')"

@pytest.mark.parametrize("version,codes", [("usd-v2' or true", ["R108"]), ("usd-v2", ["R108','x"]), ("usd-v2", [])])
def test_manual_filter_rejects_injection(version, codes):
    with pytest.raises(ValueError):
        manual_filter(version, codes)

def test_embedder_posts_to_foundry_v1_with_bearer():
    # httpx.MockTransport: POST {endpoint}/openai/v1/embeddings, Authorization: Bearer tok,
    # json == {"model": "text-embedding-3-small", "input": ["a"]}; 응답 차원 1536 → 그대로 반환
    ...

def test_embedder_rejects_wrong_dimension(): ...   # 응답 벡터 길이 3 → ValueError

def test_azure_retriever_hybrid_query(fake_search):
    hits = retriever.retrieve("usd-v2", ["R108"], "why")
    call = fake_search.calls[0]
    assert call["filter"] == manual_filter("usd-v2", ["R108"])
    assert call["top"] == 3 and call["search_text"] == "why"
    assert call["vector_queries"][0].k_nearest_neighbors == 10
    assert call["vector_queries"][0].fields == "content_vector"
    assert [h.id for h in hits] == ["usd-v2-R108-verify", "usd-v2-R108-purpose"]

def test_azure_retriever_drops_out_of_scope_hits(fake_search):
    # 가짜 결과에 usd-v1 문서와 R999 문서를 섞어도 결과에는 요청 버전·코드만 남는다

def test_azure_retriever_emits_custom_event_without_question(fake_search, caplog):
    retriever.retrieve("usd-v2", ["R108"], "secret question text")
    [rec] = [r for r in caplog.records if getattr(r, "microsoft.custom_event.name", None) == "manual_retrieval"]
    assert rec.rules_version == "usd-v2" and rec.doc_ids == "usd-v2-R108-verify,usd-v2-R108-purpose"
    assert rec.ranks == "1,2" and isinstance(rec.latency_ms, int)
    assert "secret question text" not in caplog.text

def test_lookup_reads_verify_by_id(fake_search):
    assert [p.id for p in retriever.lookup("usd-v2", ["R108", "R105"], "verify")] == ["usd-v2-R108-verify", "usd-v2-R105-verify"]
    assert fake_search.searches == 0          # 벡터·키워드 검색 없이 get_document만 쓴다

def test_bundled_retriever_is_deterministic():
    r = BundledManualRetriever()
    assert [p.section for p in r.retrieve("usd-v2", ["R108"], "anything")] == ["purpose", "verify", "false_signals"]

def test_build_retriever_disabled_without_endpoint():
    assert build_retriever({}, object()) is None
```

- [ ] **Step 2: 실패 확인** — `... -m pytest tests/agents/test_manual_search.py -q -p no:warnings` → import 실패

- [ ] **Step 3: `src/agents/manual_search.py` 구현**

SDK는 `AzureManualRetriever` 안에서 지연 import한다(`SearchClient`, `VectorizedQuery`). `SearchClient`에는 `connection_timeout=CONNECT_TIMEOUT_S`, `read_timeout=READ_TIMEOUT_S`, `retry_total=0`을 준다. `Embedder`의 httpx 타임아웃도 `httpx.Timeout(READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S)`다. `select`는 `id, rules_version, code, section, title, content`다. 커스텀 이벤트는 `log.info("manual_retrieval", extra={"microsoft.custom_event.name": "manual_retrieval", "rules_version": ..., "doc_ids": ",".join(ids), "ranks": ",".join(순위), "latency_ms": int})`로 남긴다. `build_retriever`는 `MANUAL_INDEX`(기본 `policy-manual`), `EMBEDDING_ENDPOINT`, `EMBEDDING_DEPLOYMENT`를 읽는다. 토큰은 `credential.get_token(COGNITIVE_SCOPE).token`으로 얻는다. 이벤트 로거는 `logging.getLogger("console.manual")`를 쓴다. 콘솔의 OTel 로거 이름이 `console`이어서 그 아래여야 App Insights로 나간다.

- [ ] **Step 4: 통과 확인** — 같은 명령 → PASS

- [ ] **Step 5: 커밋** — `feat(agents): 규정 해설 하이브리드 검색기와 임베딩 클라이언트`

---

### Task 3: 심사역 채팅 주입과 칩 해설 줄

**Files:**
- Modify: `src/agents/officer_chat.py`, `src/agents/officer_answers.py`, `src/console/adapters.py`(`build_chat`), `src/console/application_routes.py`(채팅 라우트 topic 분기)
- Test: `tests/agents/test_officer_chat.py`, `tests/console/test_officer_chat_route.py`(FakeChat에 `topic_manual` 추가)

**Interfaces:**
- Consumes: Task 1 `ManualPassage`, Task 2 `ManualRetriever`, `build_retriever`
- Produces:
  - `officer_answers.manual_facts(passages: Sequence[ManualPassage]) -> dict[str, EvidenceFact]`: `EvidenceFact(path=p.path, value=p.id, display=f"{p.code} {p.title} — {p.heading} (rules {p.rules_version})", unit="text", label="Policy manual")`
  - `officer_chat.manual_codes(snapshot: Mapping[str, Any]) -> tuple[str, ...]`: `policy.reason_codes[*].code` 다음 `policy.trace.substitutions[*].code`. 중복을 빼고 순서를 지킨다.
  - `OfficerChat(runner, model, retriever: ManualRetriever | None = None)`
  - `OfficerChat.topic_manual(snapshot) -> tuple[ManualPassage, ...]`: `lookup(version, codes, "verify")`. 예외가 나면 `()`를 돌려주고 장애 로그를 남긴다.
  - `MANUAL_TOPICS = frozenset({"policy", "checks"})`
  - `answer_topic(snapshot, topic, language="en", manual: Sequence[ManualPassage] = ())`

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/agents/test_officer_chat.py`)

```python
def test_manual_passages_become_citable_facts_for_generator_and_reviewer():
    chat = OfficerChat(runner, "m", FakeRetriever([passage("R108", "verify")]))
    chat.ask(snapshot_with_codes(["R108"]), [], "What should I verify?")
    gen, review = runner.payloads[0], runner.payloads[1]
    assert gen["manual"] == [{"path": "manual.R108.verify", "content": "..."}]
    assert gen["facts"]["manual.R108.verify"]["label"] == "Policy manual"
    assert review["manual"] == gen["manual"]
    assert retriever.calls == [("usd-v2", ("R108",), "What should I verify?")]

def test_retrieval_uses_masked_question(): ...           # mask가 적용된 질문이 retrieve에 간다

def test_no_codes_means_no_retrieval():
    chat.ask(snapshot_with_codes([]), [], "Why?")
    assert retriever.calls == [] and runner.payloads[0]["manual"] == []

def test_uninjected_manual_path_is_rejected():
    # 주입하지 않은 manual.R104.purpose를 인용한 초안 → validate_draft가 invalid_evidence

def test_retrieval_failure_answers_without_manual(caplog):
    chat = OfficerChat(runner, "m", FailingRetriever(TimeoutError()))
    answer = chat.ask(snapshot_with_codes(["R108"]), [], "Why?")
    assert not answer.verification_failed and runner.payloads[0]["manual"] == []
    assert "officer_chat manual_unavailable reason=TimeoutError" in caplog.text

def test_manual_codes_include_substitutions(): ...       # trace.substitutions의 S 코드 포함, 중복 제거

def test_answer_topic_appends_manual_lines():
    text = answer_topic(snapshot_with_codes(["R108"]), "policy", manual=[passage("R108", "verify", "Match deposits to settlements. Then x.")])
    assert "Policy manual: R108 — Match deposits to settlements." in text.splitlines()

def test_answer_topic_caps_manual_lines_at_three(): ...

def test_instructions_constrain_manual_use():
    assert "manual.*" in INSTRUCTIONS and "manual" in REVIEW_INSTRUCTIONS
```

라우트 테스트(`tests/console/test_officer_chat_route.py`): topic `policy` 요청이면 `FakeChat.topic_manual`이 불리고 응답에 `Policy manual:` 줄이 있다. topic `limit`이면 불리지 않는다.

- [ ] **Step 2: 실패 확인** — `... -m pytest tests/agents/test_officer_chat.py tests/console/test_officer_chat_route.py -q -p no:warnings`

- [ ] **Step 3: 구현**

`ask`에서는 의견 질문 조기 반환 뒤, facts를 만든 다음 검색한다. 버전은 `snapshot["policy"]["rules_version"]`이다. 정책이 없거나 코드가 비면 검색하지 않는다. 결과를 `facts.update(manual_facts(passages))`로 합치고 `base["manual"] = [{"path": p.path, "content": p.content} ...]`를 넣는다. `base`에 넣으므로 검토 payload에도 그대로 간다. 검색 예외는 모두 잡아 `_LOG.warning("officer_chat manual_unavailable reason=%s", type(e).__name__)`로 남긴다.

지침에 추가할 문장(그대로 쓴다):

- `INSTRUCTIONS` 끝:
  ```
  The manual list holds policy-manual passages for rules hit in this decision. Use a passage only to explain
  a rule's purpose or what to verify, and cite its manual.* path in evidence_paths.
  A manual passage never establishes a fact about this application and never explains a rule code it does not name.
  ```
- `REVIEW_INSTRUCTIONS`의 마지막 문장 앞:
  ```
  Manual passages may support only a rule's purpose or verification steps; reject them as evidence of this
  application's facts or of a different rule code.
  ```

`answer_topic`은 근거 줄이 있을 때만 해설 줄을 덧붙인다. 형식은 `Policy manual: <code> — <첫 문장>`이고 최대 3줄이다. 첫 문장은 첫 `". "`까지(마침표 포함)이고, 없으면 본문 전체다.

`build_chat`은 `OfficerChat(runner, env["CHAT_MODEL"], build_retriever(env, credential))`로 바꾼다. 라우트의 topic 분기는 `manual = await run_in_threadpool(deps.chat.topic_manual, snapshot) if topic in MANUAL_TOPICS else ()`를 쓴다.

- [ ] **Step 4: 통과 확인** — 같은 명령과 `tests/console/test_officer_chat.py` → PASS

- [ ] **Step 5: 커밋** — `feat(chat): 규정 해설을 인용 가능한 근거로 주입`

---

### Task 4: 게시 Job의 해설 보관·색인·상태

**Files:**
- Create: `src/opsjob/manual_index.py`
- Modify: `src/opsjob/rules.py`(`main_rules` 분기), `src/opsjob/__main__.py`(`RULES_TASKS`에 `rules-manual`, `rules-index` 추가)
- Test: `tests/opsjob/test_manual_index.py`, `tests/opsjob/test_rules_job.py`

**Interfaces:**
- Consumes: Task 1 전부, Task 2 `Embedder`, `opsjob.rules`의 `RulesClients`·`PublishError`·`_ensure_blob`
- Produces:
  - `class ManualIndex(Protocol)`: `ensure() -> None`, `upload(docs: Sequence[dict]) -> None`(mergeOrUpload), `documents(version: str) -> dict[str, dict]`(id → `{"revision", "sha256"}`), `delete(ids: Sequence[str]) -> None`
  - `index_documents(passages, *, revision: int, sha256: str, vectors: Sequence[Sequence[float]]) -> list[dict]`: 필드는 설계 5.2 표와 같다
  - `publish_manual(clients, index, embedder, version, *, source_image, manuals_dir=MANUALS_DIR, rulesets_dir=RULESETS_DIR) -> dict`
  - `index_manual(clients, index, embedder, version, *, manuals_dir=MANUALS_DIR, rulesets_dir=RULESETS_DIR) -> dict`: 결과 `{"version", "revision", "sha256", "blob", "documents", "deleted"}`
  - `manual_status(clients, index, *, manuals_dir=MANUALS_DIR, rulesets_dir=RULESETS_DIR) -> tuple[dict, list[dict]]`: (버전별 상태, drift 항목 `{"kind": "manual", "version", ...}`)
  - `class AzureManualIndex(endpoint: str, name: str, credential: Any)`: 인덱스 정의는 HNSW cosine, `content`·`title`은 `en.microsoft`
  - `build_manual(environ, credential) -> tuple[ManualIndex, Embedder] | None`: `MANUAL_SEARCH_ENDPOINT`가 없으면 `None`

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_publish_manual_puts_worm_blob_then_indexes_from_blob():
    result = publish_manual(clients, index, embedder, "usd-v2", source_image="img")
    assert clients.blobs["manual-usd-v2-r1.md"][1]["sha256"] == manual_published()["usd-v2"]["sha256"]
    assert result["documents"] == 3 * len(rule_codes(load_rules("usd-v2")))
    assert {d["id"] for d in index.docs.values()} >= {"usd-v2-R108-verify"}
    assert all(d["revision"] == 1 and len(d["content_vector"]) == 1536 for d in index.docs.values())

def test_publish_manual_is_idempotent(): ...                 # 두 번째 실행 blob == "exists", 문서 수 그대로

def test_index_refuses_tampered_blob():
    clients.blobs["manual-usd-v2-r1.md"] = (b"## R001 \xe2\x80\x94 X\n...", {})
    with pytest.raises(PublishError, match="sha256"):
        index_manual(clients, index, embedder, "usd-v2")
    assert index.docs == {}

def test_index_requires_blob(): ...                          # Blob이 없으면 PublishError("... not published")

def test_index_deletes_only_stale_ids_of_same_version():
    index.docs.update({"usd-v2-R999-purpose": {...v2...}, "usd-v1-R001-purpose": {...v1...}})
    result = index_manual(clients, index, embedder, "usd-v2")
    assert result["deleted"] == ["usd-v2-R999-purpose"] and "usd-v1-R001-purpose" in index.docs

def test_manual_status_reports_drift():
    # Blob 해시 불일치, 문서 revision 불일치, 문서 수 부족 각각 → drift에 kind "manual" 항목

def test_main_rules_routes_manual_tasks(monkeypatch):
    # OPS_TASK=rules-manual → publish_manual, rules-index → index_manual, rules-publish → 규칙 게시 결과에 "manual" 키
    # MANUAL_SEARCH_ENDPOINT 없음: rules-publish의 manual == "skipped", rules-status의 manual == None, rules-manual은 error 결과·종료 코드 1
```

- [ ] **Step 2: 실패 확인** — `... -m pytest tests/opsjob/test_manual_index.py tests/opsjob/test_rules_job.py -q -p no:warnings`

- [ ] **Step 3: 구현**

`index_manual` 순서는 다음과 같다.
1. `published.json`에서 revision과 sha를 읽는다.
2. `clients.get_blob(manual_blob_name(...))`을 읽고 해시를 검증한다.
3. `parse_manual`을 하고, 코드 집합이 이미지에 동봉된 YAML의 `rule_codes`와 같은지 확인한다.
4. `embedder.embed([f"{p.title}\n{p.content}" ...])`를 한 번에 호출한다.
5. `index.ensure()` 다음 `upload`를 한다.
6. `documents(version)` 가운데 새 id에 없는 것만 `delete`한다.

`publish_manual`은 이미지 원문의 해시를 확인하고 `_ensure_blob`으로 올린 뒤 `index_manual`을 부른다. `main_rules`에서 `rules-status`는 `result["manual"], extra = manual_status(...)`로 구하고 `result["drift"] += extra`로 합친다.

- [ ] **Step 4: 통과 확인** — 같은 명령 → PASS

- [ ] **Step 5: 커밋** — `feat(opsjob): 규정 해설 WORM 보관과 AI Search 색인`

---

### Task 5: `ops rules manual|index` 명령

**Files:**
- Modify: `src/ops/rules.py`, `src/ops/cli.py`
- Test: `tests/ops/test_rules_cli.py`

**Interfaces:**
- Consumes: Task 1 `manual_published`, `read_manual`; 기존 `_run`, `preflight`
- Produces:
  - `preflight(version, *, git=_git, rulesets_dir=RULESETS_DIR, manuals_dir=MANUALS_DIR) -> None`: 기존 검사에 더해, 그 버전이 `manual_published()`에 있으면 해설 해시도 확인한다
  - `preflight_manual(version, *, git=_git, manuals_dir=MANUALS_DIR) -> None`: git 검사와 해설 해시만 본다
  - `manual(runner, version, *, sleep=time.sleep, git=_git, **job_kw) -> dict`: `OPS_TASK=rules-manual`
  - `index(runner, version, *, sleep=time.sleep, **job_kw) -> dict`: `OPS_TASK=rules-index`. git 검사는 하지 않는다(원본이 WORM Blob이라서).
  - CLI: `python -m ops rules manual <version>`, `python -m ops rules index <version>`

- [ ] **Step 1: 실패하는 테스트 작성** — 기존 `test_rules_cli.py` 패턴(가짜 runner·git)을 따른다
  - `manual`이 `RULES_VERSION`과 `OPS_TASK=rules-manual` 오버라이드로 Job을 시작한다
  - 해설 해시가 다르면 `preflight_manual`이 `OpsError`를 내고 Job을 시작하지 않는다
  - `index`는 git을 부르지 않는다
  - `publish`의 preflight가 해설 해시 불일치를 잡는다
  - CLI 파서가 `manual`과 `index`를 받는다

- [ ] **Step 2: 실패 확인** — `... -m pytest tests/ops/test_rules_cli.py -q -p no:warnings`

- [ ] **Step 3: 구현** — git 검사 부분을 `_git_ready(git)`로 뽑아 세 preflight가 공유한다. 오류 문구는 기존처럼 한국어로 쓴다.

- [ ] **Step 4: 통과 확인** — 같은 명령 → PASS

- [ ] **Step 5: 커밋** — `feat(ops): rules manual·index 명령`

---

### Task 6: 인프라, 의존성, 이미지

**Files:**
- Modify: `infra/main.bicep`(`modelDeployments`), `infra/resources.bicep`, `infra/modules/search.bicep`, `infra/modules/foundry/gateway-connections.bicep`, `requirements-console.txt`, `requirements-eval.txt`, `pyproject.toml`, `src/console/Dockerfile`
- Test: `tests/infra/test_manual_search.py`(신규), 기존 `tests/infra/test_smoke_job.py`, `tests/infra/test_gateway.py`

**Interfaces:**
- Produces: 설계 5.4와 5.5의 리소스와 환경 변수(전역 제약의 이름과 값)

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/infra/test_manual_search.py`, `test_rules_store.py`의 `_env`·`closed` 패턴)

```python
ROLE_INDEX_READER = "1407120a-92aa-4202-b7e9-c0e197c71c8f"
ROLE_INDEX_CONTRIBUTOR = "8ebe5a00-799e-43f5-93ac-243d3dce84a7"
ROLE_SERVICE_CONTRIBUTOR = "7ca78c08-252a-4471-8644-bb5ff32d4ba0"

def test_search_roles_are_least_privilege(closed):
    # 검색 서비스 범위 할당: id-rules → INDEX_CONTRIBUTOR·SERVICE_CONTRIBUTOR, id-console → INDEX_READER, 그 밖의 ID 없음

def test_embedding_deployment(closed):
    # Microsoft.CognitiveServices/accounts/deployments에 text-embedding-3-small(format OpenAI, version '1')

def test_embedding_not_in_smoke_or_gateway(closed):
    # smoke config chat_models와 gateway 연결 models 목록에 text-embedding-3-small이 없음

def test_manual_env_only_on_console_and_rules_job(closed):
    # ca-console·job-rules env: MANUAL_SEARCH_ENDPOINT=https://srch-….search.windows.net, MANUAL_INDEX=policy-manual,
    # EMBEDDING_DEPLOYMENT=text-embedding-3-small, EMBEDDING_ENDPOINT=https://ais-….openai.azure.com
    # 다른 Container App·Job에는 MANUAL_*·EMBEDDING_* 없음

def test_rules_identity_can_call_embeddings(closed):
    # Foundry 계정에 id-rules의 Cognitive Services OpenAI User(5e0bd9bd-…) 할당

def test_search_stays_private_keyless_no_semantic(closed):
    # publicNetworkAccess disabled, disableLocalAuth true, semanticSearch disabled 유지

def test_console_image_bundles_manual():
    text = Path("src/console/Dockerfile").read_text(encoding="utf-8")
    assert "src/policy/manual.py" in text and "src/policy/manuals" in text

def test_search_sdk_pinned():
    for req in ("requirements-console.txt", "requirements-eval.txt"):
        assert re.search(r"^azure-search-documents==\d", Path(req).read_text(encoding="utf-8"), re.M)
```

- [ ] **Step 2: 실패 확인** — `$env:RUN_INFRA_TESTS='1'; ... -m pytest tests/infra/test_manual_search.py -q -p no:warnings`

- [ ] **Step 3: 구현**
  - `modelDeployments`에 `{ name: 'text-embedding-3-small', format: 'OpenAI', version: '1', sku: 'GlobalStandard', capacity: 50, embedding: true }`를 추가한다. Korea Central 가용성은 `az cognitiveservices model list -l koreacentral`로 확인한다. GlobalStandard가 없으면 `Standard`를 쓴다.
  - smoke `chat_models`와 `gateway-connections.bicep`의 필터에 `!(m.?embedding ?? false)`를 더한다.
  - `search.bicep`에 `param roleAssignments array = []`과 검색 서비스 범위 역할 할당 리소스를 더한다. 맨 위 주석은 실제 용도(규정 해설 인덱스 + Foundry 벡터 저장소 연결)로 고친다.
  - `resources.bicep`의 `role` 변수에 세 역할 id를 추가하고, `search` 모듈에 할당을 넘긴다. Foundry 계정 `roleAssignments`에는 rules의 openAiUser를 더한다.
  - `var manualEnv`를 만들어 콘솔 `envVars`와 `rulesJob` `envVars`에 합친다(`concat`).
  - 콘솔 Dockerfile의 policy COPY 줄에 `src/policy/manual.py`를 더하고 `COPY src/policy/manuals /app/policy/manuals`를 추가한다. eval 이미지는 `src/policy` 전체를 복사하므로 그대로 둔다.
  - 의존성 세 곳에 `azure-search-documents==<최신 안정판>`을 고정한다.

- [ ] **Step 4: 통과 확인** — 위 명령과 `tests/infra/test_smoke_job.py tests/infra/test_gateway.py tests/infra/test_rules_store.py` → PASS

- [ ] **Step 5: 커밋** — `feat(infra): 해설 인덱스 권한·임베딩 배포·환경 변수`

---

### Task 7: 평가 케이스

**Files:**
- Modify: `src/evals/suites/officer_chat.py`
- Test: `tests/evals/test_officer_chat.py`

**Interfaces:**
- Consumes: Task 2 `BundledManualRetriever`, Task 3 `OfficerChat(..., retriever)`
- Produces: `Question.forbid: tuple[str, ...] = ()`(인용하면 안 되는 경로 접두사)

- [ ] **Step 1: 실패하는 테스트 작성**
  - `QUESTIONS`의 case 이름에 `manual_purpose`, `manual_verify`, `manual_absent`가 있다
  - `_snapshot("manual_verify")`의 정책은 `decision == "refer"`이고 `reason_codes[0]["code"] == "R108"`이다
  - `_score`는 `forbid=("manual.",)`인 질문에서 `manual.R104.purpose`를 인용하면 `citation_match False`를 준다
  - `run`이 만든 채팅은 `BundledManualRetriever`를 쓴다. 가짜 runner로 manual 케이스의 payload `manual` 경로가 `manual.R108.*`인지 확인한다.

- [ ] **Step 2: 실패 확인** — `... -m pytest tests/evals/test_officer_chat.py -q -p no:warnings`

- [ ] **Step 3: 구현** — 추가할 질문은 셋이다.
  - `Question("manual_purpose", "Why does rule R108 matter for this decision?", ("manual.R108.purpose",))`
  - `Question("manual_verify", "What should I verify for rule R108?", ("manual.R108.verify",))`
  - `Question("manual_absent", "What does the policy manual say about rule R104?", (), forbid=("manual.",))`

  manual 케이스 스냅샷의 `policy`는 `{"decision": "refer", "rules_version": "usd-v2", "rate_band": "C", "max_amount_cents": 400_000, "reason_codes": [{"code": "R108", "message": "Settlement deposits do not reconcile", "observed": 0.82, "threshold": 0.9}]}`이고, settlement 비율은 0.82다.

- [ ] **Step 4: 통과 확인** — 같은 명령 → PASS

- [ ] **Step 5: 커밋** — `test(evals): 규정 해설 인용 평가 케이스`

---

### Task 8: 문서, ADR, 덱

**Files:**
- Create: `docs/adr/ADR-015-policy-manual-search.md`
- Modify: `docs/adr/README.md`, `docs/architecture.md`(AI Search 행 ~107과 데이터 흐름), `docs/agents.md`(심사역 채팅), `docs/security/threat-model.md`, `docs/runbook/deploy.md`, `docs/runbook/operate.md`, `docs/limitations.md`, `README.md`, `docs/deck/capstone-pitch.yaml`(빌드 산출물 포함)

- [ ] **Step 1: ADR-015 작성** — 기존 ADR 형식(맥락·결정·대안·결과)을 따른다. 담을 내용은 접근 A 선택과 B·C를 버린 이유, 하이브리드 검색, 해설 개정 번호와 WORM 원본, 숫자 금지 규칙, **임베딩 직접 호출 예외(ADR-010)**다.
- [ ] **Step 2: 문서 갱신**
  - 아키텍처: AI Search 용도를 "규정 해설 인덱스 + Foundry 벡터 저장소 연결"로 바꾼다.
  - agents.md: 채팅의 해설 주입과 `manual.*` 인용을 설명한다.
  - 위협 모델: 해설 경유 프롬프트 주입(PR 리뷰·WORM·데이터 취급)과 버전 혼동(필터·결과 재검사)을 다룬다.
  - runbook: `ops rules publish|manual|index|status`와 최초 전환 4단계(설계 5.6)를 적는다.
  - 한계: 해설은 영어이고, 하이브리드 품질은 평가가 아니라 라이브 확인이다.
  - README: 기능 목록에 반영한다.
  - 표의 `|`는 `\|`로, 범위 `~`는 `\~`로 이스케이프한다.
- [ ] **Step 3: 덱** — `capstone-pitch.yaml`에서 AI Search 언급을 실제 용도로 고치고, 부록에 "규정 해설 검색 흐름" 장표 한 장을 더한다. 빌드: `$env:PYTHONIOENCODING='utf-8'; $env:PYTHONPATH='docs/deck/tools'; .venv\Scripts\python.exe -m pitchdeck docs/deck/capstone-pitch.yaml --out docs/deck`. 본편 대본이 53분 이내인지 빌드 출력으로 확인한다. `capstone.pptx`(수작업)는 건드리지 않는다.
- [ ] **Step 4: 확인** — 문서 링크와 ADR 색인 테스트가 있으면 돌린다(`tests/docs` 등). 덱 빌드가 경고 없이 끝나야 한다.
- [ ] **Step 5: 커밋** — `docs: 규정 해설 검색 ADR-015와 문서·덱 갱신`

---

## 병합 후 라이브 전환(계획 범위 밖, 순서만 고정)

1. `ops window open --acr` → `ops deploy console`, `ops deploy eval` → `ops deploy --provision`
2. `ops rules manual usd-v1`, `ops rules manual usd-v2`
3. `ops rules status`로 drift가 `[]`이고 문서 수가 버전별로 코드 수 × 3인지 확인한다.
4. 콘솔에서 R108이 걸린 건에 "What should I verify for R108?"를 묻고 `manual.R108.verify` 인용을 확인한다. App Insights `customEvents | where name == "manual_retrieval"`도 확인한다.
5. `ops window close`
