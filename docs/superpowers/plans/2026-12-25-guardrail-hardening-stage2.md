# 가드레일 보강 2단계("복구·검증") 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 리뷰 #6\~#9(원격 단계 미수신 복구, 규정 해설 manifest 검증, 자유 질문 PII 마스킹, Foundry Blob 권한 서술)를 코드와 문서로 고치고 라이브에 반영한다.

**Architecture:** 미수신 복구는 드라이버가 원격 단계를 보낸 시각에 수신 기한(`run.dispatch`)을 남기고 `job-wake`가 그 기한을 질의해 다시 보낸다. 해설 검증은 게시 Job이 WORM에 manifest를 남기고 콘솔의 검색기 래퍼가 표시 전에 대조한다. PII는 전역 패턴을 건드리지 않고 자유 질문 전용 마스킹 메서드를 더한다. #9는 주석과 문서만 고친다.

**Tech Stack:** Python 3.12, FastAPI, pytest, Azure Service Bus, Cosmos DB, Azure Blob(WORM), Azure AI Search, Bicep 0.49.

**Spec:** `docs/superpowers/specs/2026-12-24-guardrail-hardening-design.md` (§5 2단계, §6 빌더 재량, §8 내가 정한 것 4\~6)

## Global Constraints

- 장표(YAML/PPTX), 데모 문서(`docs/demo/**`), Q&A 은행은 건드리지 않는다.
- 저장소 파일은 CRLF다. UTF-8(BOM 없음)로 쓰고 `\r\n`으로 맞춘 뒤 `git -c core.autocrlf=false commit`으로 커밋한다.
- 커밋 메시지 끝에 `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`와 `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`을 붙인다.
- 테스트 실행: `python -m pytest <경로> -q`. infra 테스트는 `$env:RUN_INFRA_TESTS="1"`이 필요하다.
- 전체 회귀: `python -m pytest -q --ignore=tests/runtime/test_bus.py`. 알려진 로컬 환경 실패 7건(`test_manual_search` 3, `policy/test_app.py::test_instrumented_app_emits_no_asgi_send_receive_spans` 1, `test_worker` servicebus 3)은 제외하고 본다.
- 수신 기한은 `STALE_RUNNING`(30분)과 같고, 재전송은 최대 3회, 그 뒤 `dispatch_unclaimed`로 실패 종료한다(spec §5.1, §8-4).
- manifest가 없거나 읽지 못한 해설 버전은 발췌를 보이지 않는다(fail-closed, spec §5.2, §8-5).
- 라이브 Foundry 권한과 `tests/infra/test_foundry.py`가 검사하는 ABAC condition 문자열은 바꾸지 않는다(spec §5.4).
- 마크다운 표 안의 `|`는 `\|`, 범위 물결은 `\~`로 쓴다. 문서는 바뀐 동작에 직접 걸린 줄만 고친다.

## Review Focus

1. **assess 백오프 재발행:** `assess_backoff` 타이머가 같은 token의 봉투를 다시 내보낼 때 `run.dispatch.resends`가 0으로 돌아가면 재전송이 끝나지 않는다 → Task 1 `test_flush_keeps_resends_for_same_token`.
2. **늦게 도착한 원래 명령:** 재전송 뒤 원래 메시지와 재전송 메시지가 모두 도착하면 활동은 한 번만 돌고 두 번째는 기록된 결과만 다시 보내야 한다 → Task 1 `test_duplicate_dispatch_runs_activity_once`.
3. **3회 뒤 실패 종료 후 늦은 step_done:** 워커가 실패 종료 뒤에 결과를 내도 신청이 되살아나면 안 된다(같은 `<token>:done` MessageId, 끝난 run) → Task 1 `test_unclaimed_after_three_resends_fails_journey`, `test_assess_dispatch_unclaimed_does_not_retry`.
4. **이전 버전 신청의 칩:** `usd-v1`로 결정된 신청의 채팅이 v1 manifest가 없어서 해설을 잃는 일은 배포 때 전 버전 재게시로 막는다. 래퍼는 버전마다 따로 판정해야 한다 → Task 2 `test_manifest_missing_hides_only_that_version`.
5. **마스킹 과잉:** 금액·날짜·규칙 코드·버전 문자열이 가려지면 심사역 질문의 뜻이 바뀐다 → Task 3 `test_mask_free_text_keeps_business_values`.

---

### Task 1: 원격 단계 미수신 복구 (#6)

**Files:**
- Modify: `src/orchestrator/journey/driver.py:123-146`(`flush_outbox`)
- Modify: `src/orchestrator/journey/graph.py:189-195`(`_command`), `504-547`(`_on_assess`)
- Modify: `src/orchestrator/journey/agent_steps.py:93-120`(`_claim`)
- Modify: `src/orchestrator/journey/wake.py`(`run_wake`, `_resend_stale` 원격 분기 추출, 새 `_redispatch`)
- Modify: `src/orchestrator/journey/activities.py`(Store Protocol), `src/orchestrator/journey/adapters.py:204` 근처(`CosmosStore`)
- Modify: `docs/runbook/troubleshooting.md`
- Test: `tests/orchestrator/test_driver.py`, `tests/orchestrator/test_wake.py`, `tests/orchestrator/test_agent_steps.py`, `tests/orchestrator/test_graph_pipeline.py`, `tests/orchestrator/test_cosmos_store.py`

**Interfaces:**
- Produces: `run["dispatch"] = {"token": str, "due": str(ISO), "resends": int}` — 원격 봉투를 보낸 뒤에만 있다. 워커가 잡거나 다음 단계로 넘어가면 키가 없다.
- Produces: `Store.unclaimed_dispatches(now_iso: str) -> list[str]`(신청 ID 목록)
- Produces: `wake.REDISPATCH_LIMIT = 3`, `run_wake` 결과에 `"redispatch"` 카운트
- Produces: step_failed 페이로드 `"DispatchUnclaimed: dispatch_unclaimed after 3 resends"`

- [ ] **Step 1: 드라이버 dispatch 기록 테스트** (`test_driver.py`)

```python
def test_flush_records_dispatch_due_for_remote_step(): ...
    # 원격(assemble) 봉투를 보낸 뒤 run["dispatch"] == {"token": run["token"], "due": (now + 30분).isoformat(), "resends": 0}
def test_flush_dispatch_due_starts_at_not_before(): ...
    # not_before = now + 60초인 assess 봉투 → due == (now + 60초 + 30분).isoformat()
def test_flush_keeps_resends_for_same_token(): ...
    # run["dispatch"] = {"token": t, "due": ..., "resends": 2}에서 같은 token 봉투를 다시 flush → resends == 2
def test_flush_inline_or_timer_envelope_records_no_dispatch(): ...
    # journey 큐 봉투만 보낸 경우 "dispatch" 키 없음
```

- [ ] **Step 2: RED 확인** — `python -m pytest tests/orchestrator/test_driver.py -q -k dispatch` → 4건 FAIL(KeyError/assert).

- [ ] **Step 3: `flush_outbox`의 `clear` mutation에서 dispatch 기록**

보낸 봉투 중 `queue in REMOTE_STEPS.values()`이고 `body["token"] == r["token"]`인 것이 있으면 `due = max(self.clock(), not_before) + STALE_RUNNING`. 기존 dispatch의 token이 같으면 `resends`를 유지, 다르면 0. 봉투가 outbox에서 이미 빠져 있어도(다른 복제본이 먼저 비움) dispatch가 없을 때만 기록한다.

- [ ] **Step 4: dispatch 비우기 테스트**

```python
# test_graph_pipeline.py
def test_next_command_clears_previous_dispatch(): ...
    # run["dispatch"]가 있는 문서에서 assemble step_done → 새 run에 "dispatch" 키 없음
# test_agent_steps.py
def test_claim_clears_dispatch(): ...
    # dispatch가 있는 문서를 워커가 잡으면 run["running"]이 생기고 "dispatch" 키 없음
```

- [ ] **Step 5: `_command`에서 `run.pop("dispatch", None)`, `_claim`의 `"run"` 분기에서 `run.pop("dispatch", None)`** — `update(dispatch=None)`은 쓰지 않는다(run 전체를 비교하는 기존 테스트 보호). RED→GREEN 확인.

- [ ] **Step 6: Store 질의 테스트**

```python
# test_cosmos_store.py
def test_unclaimed_dispatches_queries_due_and_filters(): ...
    # Mock 컨테이너 query_items 인자에 "c.run.dispatch.due <= @bound"와 "c.run.phase != 'done'" 포함,
    # 결과 [{"id": "a", "at": 과거}, {"id": "b", "at": 미래}] → ["a"]
```

`tests/orchestrator/test_wake.py`의 `WakeStore`에 같은 메서드(문서를 훑어 phase≠done, due ≤ now)를 더한다.

- [ ] **Step 7: `CosmosStore.unclaimed_dispatches` 구현** — SQL `SELECT c.id, c.run.dispatch.due AS at FROM c WHERE c.run.phase != 'done' AND IS_STRING(c.run.dispatch.due) AND c.run.dispatch.due <= @bound`, 결과는 `_ids_at_or_before(rows, now_iso, invalid=False)`. Protocol에도 선언.

- [ ] **Step 8: wake 재전송 테스트** (`test_wake.py`)

```python
def test_redispatch_resends_unclaimed_remote_step(): ...
    # assemble dispatch due 지남, running 없음 → agent-assemble 봉투 1건,
    # message_id == run_message_id(doc, token, "redispatch", "1"), 동의 토큰 재발급됨,
    # 문서 dispatch == {"token": token, "resends": 1, "due": (now + 30분).isoformat()}, counts["redispatch"] == 1
def test_redispatch_skips_claimed_or_recorded_or_moved(): ...
    # running.token == token / result.token == token / dispatch.token != run.token / due 미래 → 보내지 않음
def test_redispatch_permanent_source_error_fails_step(): ...
    # reissue_token이 SourceError(401) → journey 큐 step_failed(_result_envelope), 재전송 없음
def test_unclaimed_after_three_resends_fails_journey(): ...
    # resends == 3, due 지남 → journey 큐 step_failed, payload == "DispatchUnclaimed: dispatch_unclaimed after 3 resends",
    # message_id == run_message_id(doc, token, "done"); 이 봉투를 드라이버에 넣으면 status failed
```

- [ ] **Step 9: `wake.py` 구현**
  - `_resend_stale`의 원격 명령 분기(페이로드 생성 + 영구 SourceError → step_failed)를 `_remote_envelope(deps, doc, step, token, message_id) -> Envelope`로 빼고 `_resend_stale`이 그대로 쓰게 한다(기존 stale 테스트로 무회귀 확인).
  - `_redispatch(deps, bus, app, now) -> bool`: 조건 확인 → `resends < REDISPATCH_LIMIT`면 `_remote_envelope(..., run_message_id(doc, token, "redispatch", str(resends + 1)))`를 **먼저 보내고**, `update_doc`으로 token이 같을 때만 `resends + 1`, `due = (now + STALE_RUNNING).isoformat()`을 기록한다. 한도면 `_result_envelope`로 위 페이로드의 step_failed를 보낸다.
  - `run_wake`에 `counts["redispatch"] = _each("redispatch", lambda: store.unclaimed_dispatches(now.isoformat()), ...)`(버스가 있을 때만).

- [ ] **Step 10: assess는 재시도하지 않고 끝나는지 테스트** (`test_graph_pipeline.py`)

```python
def test_assess_dispatch_unclaimed_does_not_retry(): ...
    # assess attempt 1에 step_failed("DispatchUnclaimed: ...") → status FAILED, error.stage == "assess_credit",
    # 다음 assess 명령 없음, steps[-1]에 실패 기록
```

- [ ] **Step 11: `_on_assess`에서 `_step_error(event.payload)`의 타입 이름이 `DispatchUnclaimed`면 `failed_record` 뒤 `_fail(doc, "assess_credit", "Assess command was not claimed after 3 resends.", now)`.** 새 오류라 기존 문서 재생에 영향이 없어 `JOURNEY_VERSION`은 올리지 않는다. assemble은 기존 step_failed 처리(`_fail`)로 끝나는지만 Step 8의 마지막 테스트로 확인한다.

- [ ] **Step 12: 중복 실행 방지 테스트** (`test_agent_steps.py`, spec이 빌더에게 확인을 요구한 항목)

```python
def test_duplicate_dispatch_runs_activity_once(): ...
    # 같은 token·generation의 원래 명령과 redispatch 명령을 차례로 처리 → 활동 호출 1회,
    # 두 번째는 "recorded" 경로로 같은 결과의 step_done을 같은 "<token>:done" MessageId로 다시 보냄
```

이 테스트는 기존 동작을 확인하는 것이라 바로 PASS할 수 있다. FAIL이면 `_claim`을 고친다.

- [ ] **Step 13: 런북** — `docs/runbook/troubleshooting.md`에 "원격 단계가 잡히지 않음" 절: 증상(`run.dispatch`가 있고 `running` 없음), 확인 질의, `job-wake` 로그의 `redispatch` 카운트, 3회 뒤 `DispatchUnclaimed` 실패, DLQ 확인과 수동 재시작 절차(기존 재시작 명령 참조).

- [ ] **Step 14: 회귀와 커밋**

Run: `python -m pytest tests/orchestrator -q` → PASS
```powershell
git add src/orchestrator tests/orchestrator docs/runbook/troubleshooting.md
git -c core.autocrlf=false commit -m "fix(journey): 잡히지 않은 원격 단계를 job-wake가 다시 보내고 3회 뒤 실패 종료"
```

---

### Task 2: 규정 해설 manifest 검증 (#7)

**Files:**
- Modify: `src/policy/manual.py`(manifest 이름·해시 함수)
- Modify: `src/opsjob/manual_index.py:70`(`publish_manual`), `105`(`manual_status`)
- Modify: `src/agents/manual_search.py`(`VerifiedManualRetriever`, `build_retriever`)
- Modify: `docs/security/threat-model.md`(48·49행 다이어그램은 그대로, AI10 119행, 잔여 위험 199행), `docs/limitations.md:264-270`, `docs/adr/ADR-015-policy-manual-search.md:14`
- Test: `tests/opsjob/test_manual_index.py`, `tests/agents/test_manual_search.py`, `tests/policy/` 중 manual 테스트 파일(없으면 `test_manual_index.py`에 둔다)

**Interfaces:**
- Produces: `policy.manual.manual_manifest_name(version: str, revision: int) -> str` → `"manual-{version}-r{revision}.manifest.json"`
- Produces: `policy.manual.passage_sha256(title: str, content: str) -> str` → `sha256(f"{title}\n{content}")` hex
- Produces: `policy.manual.manual_manifest(version: str) -> bytes` → `json.dumps({"version", "revision", "sha256", "passages": {passage.id: passage_sha256}}, sort_keys=True, separators=(",", ":"))`
- Produces: `agents.manual_search.VerifiedManualRetriever(inner: ManualRetriever, manifests: Callable[[str], dict[str, str] | None])` — `ManualRetriever`와 같은 `retrieve`·`lookup`
- Consumes: 색인 문서의 `title`·`content`가 passage와 같은 값이라는 기존 `index_manual` 규약

- [ ] **Step 1: manifest 생성·게시 테스트** (`test_manual_index.py`)

```python
def test_manual_manifest_is_deterministic_and_covers_passages(): ...
    # 두 번 만든 bytes가 같고, passages 키 집합 == 그 버전 passage id 집합, revision·sha256 == published.json
def test_publish_manual_uploads_manifest_after_body(): ...
    # 가짜 blob 클라이언트에 manual-<v>-r<N>.md 다음 manual-<v>-r<N>.manifest.json 업로드, 재게시 결과 "exists"
def test_manual_status_reports_missing_manifest(): ...
    # manifest blob 없음 → drift에 {"version": v, "issue": "manifest"}; 바이트 다름 → 같은 drift
```

- [ ] **Step 2: RED 확인** → ImportError/assert FAIL.

- [ ] **Step 3: `policy/manual.py` 함수 3개, `publish_manual`의 `_ensure_blob(manifest_name, manual_manifest(version))` 호출, `manual_status`의 manifest 대조 구현.** GREEN 확인.

- [ ] **Step 4: 검증 래퍼 테스트** (`test_manual_search.py`, 가짜 inner 검색기 사용)

```python
def test_verified_retriever_drops_tampered_passage(caplog): ...
    # content가 바뀐 문서 1건 + 정상 1건 → 정상 1건만, 로그 "manual_manifest_mismatch"(rules_version·doc_id·reason="sha256", 본문 없음)
def test_verified_lookup_rejects_wrong_version_code_or_section(): ...
    # lookup("usd-v2", "R108", "purpose")에 inner가 다른 버전/코드/절 문서를 주면 빈 결과, reason="identity"
def test_manifest_missing_hides_only_that_version(caplog): ...
    # manifests("usd-v1") → None, manifests("usd-v2") → 정상: v1 요청 () + "manual_manifest_unavailable", v2 요청은 통과
def test_build_retriever_without_container_url_is_fail_closed(monkeypatch): ...
    # MANUAL_SEARCH_ENDPOINT는 있고 RULES_BLOB_CONTAINER_URL 없음 → 모든 요청 ()
```

- [ ] **Step 5: `VerifiedManualRetriever` 구현과 `build_retriever` 연결**
  - 반환 문서마다 `rules_version`·`code`(lookup은 `section`까지)를 요청과 비교하고, `passage_sha256(title, content)`를 manifest의 해당 id와 비교한다. 불일치는 빼고 `manual_manifest_mismatch` 구조화 로그.
  - manifest 로더: `RULES_BLOB_CONTAINER_URL` ContainerClient(관리 ID)로 `manual_manifest_name(version, manual_published()[version]["revision"])`을 읽어 `passages`를 돌려준다. 성공한 것만 프로세스 안에서 캐시하고, 실패는 `None`(캐시 안 함).
  - `build_retriever`는 검색기가 있으면 늘 래퍼로 감싼다. URL이 없으면 로더가 늘 `None`.

- [ ] **Step 6: 기존 경로 회귀** — `python -m pytest tests/agents tests/opsjob tests/console -q` → 알려진 3건 외 PASS. 칩 경로(`officer_chat.topic_manual`)와 자유 질문 경로가 같은 래퍼를 지나는지 `build_retriever` 호출부에서 확인한다.

- [ ] **Step 7: 문서** — threat-model AI10의 "콘솔은 검색 결과의 내용 해시를 확인하지 않는다(잔여 위험)"와 199행 잔여 위험을 "콘솔이 WORM manifest와 대조해 다른 발췌를 버린다, 남는 위험은 manifest와 원문을 함께 바꿀 수 있는 WORM 쓰기 권한(`id-rules`)"으로, 상태를 유지 또는 상향 판단해 적는다. `limitations.md` 규정 해설 절과 ADR-015 14행에 manifest를 한 줄 더한다. 테스트 경로 열에 `tests/agents/test_manual_search.py`를 더한다.

- [ ] **Step 8: 커밋**

```powershell
git add src/policy/manual.py src/opsjob/manual_index.py src/agents/manual_search.py tests docs/security/threat-model.md docs/limitations.md docs/adr/ADR-015-policy-manual-search.md
git -c core.autocrlf=false commit -m "fix(manual): 해설 manifest를 WORM에 남기고 칩·자유 질문 발췌를 대조"
```

---

### Task 3: 자유 질문 PII 마스킹 (#8)

**Files:**
- Modify: `src/shared/pseudonymize.py`(`Pseudonymizer.mask_free_text`)
- Modify: `src/console/application_routes.py:240`
- Modify: `src/agents/officer_chat.py`(`ask`가 마스킹을 retrieve 전에 적용하는지 확인, 필요 시 순서 수정)
- Modify: `docs/security/threat-model.md`(AI4 113행), `docs/limitations.md`
- Test: `tests/shared/test_pseudonymize.py`(없으면 기존 가명처리 테스트 파일), `tests/agents/test_officer_chat.py`, `tests/console/test_officer_chat_route.py`

**Interfaces:**
- Produces: `Pseudonymizer.mask_free_text(text: str) -> str` — `mask()` 뒤 추가 패턴을 `self._token`으로 바꾼다(restore 가능). 전역 `_PATTERNS`는 바꾸지 않는다.

- [ ] **Step 1: 패턴 테스트**

```python
@pytest.mark.parametrize("raw", ["a.b@x.com", "010 1234 5678", "+82 10 1234 5678", "02 123 4567",
                                 "4111 1111 1111 1111", "4111111111111111", "110-123-456789"])
def test_mask_free_text_hides_contact_and_account_values(raw): ...
    # 결과에 raw 없음, restore(결과) == 원문
@pytest.mark.parametrize("kept", ["$5,000", "2026-12-25", "R108", "usd-v2", "36 months", "1.25", "5000000"])
def test_mask_free_text_keeps_business_values(kept): ...
def test_mask_keeps_existing_behavior(): ...
    # 공백 전화번호가 든 문장에 mask()의 결과는 바뀌지 않음(번역 캐시 ID 보호)
```

- [ ] **Step 2: RED 확인** → AttributeError FAIL.

- [ ] **Step 3: 구현** — 추가 패턴: EMAIL, 공백·점·`+82` 구분 전화번호, 구분자(공백·점·하이픈) 유무와 관계없는 10\~19자리 숫자열(ISO 날짜로 시작하는 것 제외). 7자리 숫자(`5000000`)는 남는다. GREEN 확인.

- [ ] **Step 4: 나가는 경로 테스트**

```python
# test_officer_chat.py
def test_ask_masks_pii_before_retrieval_and_models(): ...
    # 질문·history에 "a.b@x.com", "4111 1111 1111 1111" → 가짜 retriever의 retrieve 인자(임베딩·Search 질의),
    # generator·reviewer payload(question·history) 어디에도 원문 없음
# test_officer_chat_route.py
def test_free_question_route_uses_free_text_mask(): ...
    # 라우트에 합성 PII 질문 POST → OfficerChat에 넘어간 mask가 mask_free_text 결과와 같고 원문이 모델 가짜에 닿지 않음
```

- [ ] **Step 5: `application_routes.py:240`의 `mask=masker.mask`를 `mask=masker.mask_free_text`로, `OfficerChat.ask`가 마스킹 전 문자열을 retrieve에 넘기면 순서를 고친다.** GREEN 확인.

- [ ] **Step 6: 문서** — threat-model AI4와 `limitations.md`에 "자유 질문은 이메일·전화·카드/계좌형 숫자를 가리지만 임의의 사람 이름은 패턴으로 막지 못한다. 실데이터 파일럿 전 조건"을 적는다.

- [ ] **Step 7: 커밋**

```powershell
git add src/shared/pseudonymize.py src/console/application_routes.py src/agents/officer_chat.py tests docs/security/threat-model.md docs/limitations.md
git -c core.autocrlf=false commit -m "fix(chat): 심사역 자유 질문의 이메일·전화·카드/계좌 숫자를 임베딩·검색·모델 전에 가림"
```

---

### Task 4: Foundry Blob 권한 서술 정정 (#9)

**Files:**
- Modify: `infra/modules/foundry/roles-post.bicep:2`(주석만)
- Modify: `docs/security/threat-model.md`(잔여 위험 절에 한 줄, 필요할 때만)

- [ ] **Step 1: 주석 수정** — "에이전트 컨테이너로 한정"을 "에이전트 전용 BYO 스토리지 계정 전체의 Storage Blob Data Owner. ABAC 조건은 태그 읽기·쓰기와 filter 동작만 `<workspaceId>*-azureml-agent` 컨테이너로 제한한다"로 바꾼다. condition 식은 건드리지 않는다.
- [ ] **Step 2: 같은 서술 검색** — `grep "에이전트 컨테이너|agent container|azureml-agent"`로 `docs/security`, `docs/adr`, `docs/limitations.md`, `README.md`를 다시 본다(과거 plans/specs는 이력이라 제외). 있으면 같은 뜻으로 고치고, 없으면 threat-model 잔여 위험에 위 경계를 한 줄 더한다.
- [ ] **Step 3: 확인** — `$env:RUN_INFRA_TESTS="1"; python -m pytest tests/infra/test_foundry.py -q` PASS, `az bicep lint --file infra/main.bicep` 깨끗함.
- [ ] **Step 4: 커밋**

```powershell
git add infra/modules/foundry/roles-post.bicep docs/security/threat-model.md
git -c core.autocrlf=false commit -m "docs(foundry): 에이전트 스토리지 Blob 권한 경계를 실제(계정 단위)에 맞게 정정"
```

---

### Task 5: 전체 검증, PR, 라이브 배포

**Files:**
- Modify: `docs/runbook/deploy-history.md`

- [ ] **Step 1: 전체 회귀·lint**

```powershell
python -m pytest -q --ignore=tests/runtime/test_bus.py
$env:RUN_INFRA_TESTS="1"; python -m pytest tests/infra -q
python -m ruff check src tests
az bicep lint --file infra/main.bicep
```
Expected: 알려진 7건 외 PASS, ruff 깨끗함.

- [ ] **Step 2: 브랜치 리뷰** — code-review 에이전트로 `main...guardrail-hardening-stage2`를 리뷰하고, 받은 지적은 receiving-code-review 방식으로 판단해 고친다.

- [ ] **Step 3: PR과 CI**

```powershell
$env:GH_TOKEN = gh auth token -u freeman9844
git -c credential.helper= -c "credential.helper=!gh auth git-credential" push -u origin guardrail-hardening-stage2
gh pr create -R freeman9844/ms-ama-04 --base main --title "가드레일 보강 2단계: 미수신 복구·해설 manifest·자유 질문 PII·Foundry 서술" --body-file <본문>
gh pr checks <n> -R freeman9844/ms-ama-04 --watch --interval 30
gh pr merge <n> -R freeman9844/ms-ama-04 --squash --delete-branch
```

- [ ] **Step 4: 배포 전 사용자 확인** — 공용 환경이므로 `ask_user`로 승인받는다. 콘솔 컨테이너 앱 env에 `RULES_BLOB_CONTAINER_URL`이 있는지 먼저 확인한다(없으면 해설이 전부 숨겨진다. 그때는 배포를 멈추고 보고한다).

- [ ] **Step 5: 배포** (`docs/runbook/deploy.md` 공통 순서, Bicep 변경은 주석뿐이라 provision 없음)

```powershell
python -m ops window open --acr      # 60~75초 기다린 뒤 진행
python -m ops deploy runtime         # job-wake·journey·agent 워커
python -m ops deploy console
python -m ops deploy eval            # job-rules 이미지(manifest 게시 코드)
python -m ops rules manual usd-v1
python -m ops rules manual usd-v2    # published.json의 모든 버전
python -m ops rules status           # drift == []
python -m ops window close
python -m ops smoke
```

- [ ] **Step 6: 라이브 확인** (spec §5.5) — App Gateway가 멈춰 있으면 시작하고 확인 뒤 다시 정지한다.
  1. smoke 전체 통과, `job-wake` 로그에 `redispatch` 카운트가 나오고 오류 없음.
  2. 심사역 채팅 해설 칩 1회: 발췌가 보이고 `manual_manifest_mismatch`·`manual_manifest_unavailable` 로그 없음.
  3. 자유 질문 1회: 합성 이메일·카드 번호를 넣은 질문에 답이 오고, 콘솔 로그·트레이스에 원문이 없음.

- [ ] **Step 7: 배포 기록** — `docs/runbook/deploy-history.md`에 PR, 병합 커밋, 이미지 태그, 재게시 결과, smoke, 확인 3항목을 기존 형식으로 적고 PR로 올려 병합한다.
