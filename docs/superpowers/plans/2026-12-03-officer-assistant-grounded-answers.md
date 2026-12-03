# 질문에 직접 답하는 심사 도우미 구현 계획

> **에이전트 작업자 필수 지침:** superpowers:subagent-driven-development 또는 superpowers:executing-plans 스킬을 사용해 작업별로 구현한다. 아래 체크박스로 진행을 기록한다.

**Goal:** 칩에는 관련 사실만, 자유 질문에는 현재 신청의 검증된 설명과 확인 제언을 제공한다.

**Architecture:** 칩의 결정적 응답을 유지하고 공통 권고 머리말을 제거한다. 자유 질문은 타입이 있는 허용 근거와 플레이스홀더 기반 구조화 초안을 사용하며, 서버 검사와 별도 무도구 의미 검토를 통과한 내용만 표시한다. 기존 API·번역·가명처리·결정 경계는 유지한다.

**Tech Stack:** Python >=3.12, Pydantic >=2.7, FastAPI, Jinja2, Foundry AgentSpec/AgentRun, pytest, PowerShell.

**Spec:** `docs\superpowers\specs\2026-12-03-officer-assistant-grounded-answers-design.md` — 사용자 승인 완료.

## Global Constraints

- 제품 코드 변경 전 이 계획의 사용자 검토와 실행 방식 선택을 받는다.
- 칩 7종의 주제·모델 무호출·최종 결정 폼을 유지한다.
- 자유 질문은 정상 경로 생성 1회 + 검토 1회, 수정·재검토 포함 최대 4회 호출이다.
- 기존 `officer-assistant` 연결과 `CHAT_MODEL`을 재사용한다. 새 모델 배포·연결·의존성을 추가하지 않는다.
- 질문·대화·검토 입력은 가명처리한다. 원천 읽기 실패 시 모델을 호출하지 않는다.
- 모든 모델 대화는 성공·실패 후 삭제한다. 질문·답·검토 본문을 로그나 영구 저장소에 남기지 않는다.
- 영어 원문과 기존 화면 언어 번역을 유지하고 HTML은 서버에서 이스케이프한다.
- 감액·대체 금액·기간·금리·상환 구조를 제안하거나 기존 정책·검토 권고를 뒤집지 않는다.
- 운영 배포나 유료 실모델 평가는 별도 실행 환경·비용 승인을 확인하고 수행한다.
- 파일 경로와 명령은 Windows·PowerShell 기준이다. 설치는 의존성 누락이 확인될 때만 수행한다.
- 각 커밋에 `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`와 실행 세션의 `Copilot-Session` trailer를 넣는다. 기존 사용자 변경을 되돌리지 않는다.

## Review Focus

- 같은 숫자가 여러 필드에 존재할 때 월 매출을 개별 입금·승인액으로 바꾸어 부르면 거부한다(Task 3·4).
- 이전 답의 잘못된 사실과 사용자 지시문이 후속 질문에 섞여도 현재 신청만 근거로 답한다(Task 4).
- 플랫폼 목록이 잘렸을 때 남은 일부를 전체로 합산하거나 순위를 단정하지 않는다(Task 2·4).
- 생성 성공 뒤 검토의 429·차단·통신 오류가 나도 초안을 표시하거나 품질 재시도로 숨기지 않는다(Task 4·5).
- 번역·HTML 표시에서 출처·음수 USD·비율·플랫폼 코드와 가명 경계가 보존된다(Task 3·5).

## 파일 책임과 인터페이스 지도

| 파일 | 작업 |
|---|---|
| `src\agents\officer_topics.py` | 주제별 답 유지, 의견 칩의 관련 권고 사실만 추가 |
| `src\agents\officer_chat.py` | 칩 분기, 구조화 생성·검토 Spec, 제한 재시도·계량·삭제 |
| `src\agents\officer_answers.py` (신규) | 타입 근거, 응답 계약, 경로·플레이스홀더 검사와 서버 렌더링 |
| `src\agents\officer_facts.py` | 기존 `evidence_menu`·금액 제안 검사 재사용, 필요한 공통 포맷만 공유 |
| `src\console\officer_chat.py` | 플랫폼 스냅샷, 크기 제한, 응답 줄의 안전한 번역 |
| `src\console\app.py` | 검증 실패 로그·응답 연결, API·기존 오류 분류 유지 |
| `src\console\locales\ko\data.json` | 새 고정 라벨·검증 실패 문구 번역 |
| `tests\agents\test_officer_chat.py` | 생성·검토 루프와 칩 회귀 |
| `tests\agents\test_officer_answers.py` (신규) | 기존 agents 테스트군에 근거 계약·검사 회귀 추가 |
| `tests\console\test_officer_chat.py` | 스냅샷·플랫폼 경계 |
| `tests\console\test_officer_chat_route.py` | API·가명처리·번역·오류·로그 회귀 |
| `docs\agents.md`, `docs\limitations.md` | 실제 동작·한계 설명 갱신 |

기존 대형 `app.py`는 라우트 연결만 바꾼다. 공통 런타임이나 다른 에이전트를 재설계하지 않는다.
작업은 순서대로 진행하며 Task 5가 최종 통합 관문이다.

---

### Task 1: 칩의 공통 권고 반복 제거

**Files:** Modify `src\agents\officer_chat.py`, `src\agents\officer_topics.py`; Test `tests\agents\test_officer_chat.py`, `tests\console\test_officer_chat_route.py`.

**Interfaces:** 기존 `answer_topic(snapshot: Mapping[str, Any], topic: str, language: str = "en") -> str`와 `topic_lines(snapshot, topic) -> list[str]`를 유지한다. 후속 작업은 이 응답을 모델로 다시 보내지 않는다.

- [ ] **Step 1: 실패 테스트 작성.** `test_topic_answers_only_requested_subject`를 7종 주제로 매개변수화한다. 각각 관련 데이터가 있는 스냅샷에서 관련 문장과 정확한 수치는 유지되고, `Defer judgment on the full request until the outstanding evidence is verified.`가 공통으로 나타나지 않음을 검사한다. `test_opinion_topic_explains_reviewed_recommendation_only`는 의견 칩에서만 검토 권고를 사실로 표시하고 미검토·과거 의견을 새 권고로 해석하지 않음을 검사한다. `test_missing_topic_evidence_does_not_fall_back_to_full_request`는 자료 없음 안내를 검사한다.

```python
answer = answer_topic(snapshot, topic)
assert expected_topic_fact in answer
assert "Defer judgment on the full request until the outstanding evidence is verified." not in answer
```

- [ ] **Step 2: RED 확인.** `python -m pytest tests\agents\test_officer_chat.py -k "topic" -q` — 새로운 공통 머리말 부재 assertion에서 FAIL이어야 한다.
- [ ] **Step 3: 최소 구현.** `answer_topic()`은 `topic_lines()`만 사용한다. `_full_request_answer()` 호출을 없애고 의견 주제에 필요한 저장 권고 설명만 주제 내부에서 만든다. 다른 칩의 가용성이 권고만으로 바뀌지 않게 한다. 없음 안내는 `No verified evidence is available for this topic.`으로 통일한다. 기존 “모든 칩에 full request” 테스트는 승인된 변경에 맞게 수정하되 금액·정책 정확성 assertion은 보존한다.
- [ ] **Step 4: GREEN 확인.** `python -m pytest tests\agents\test_officer_chat.py tests\console\test_officer_chat_route.py -k "topic or chip" -q` — PASS, 칩 라우트에서 `deps.chat.ask` 호출 0회.
- [ ] **Step 5: 커밋.** 해당 파일만 stage하고 `fix: answer underwriting chips without repeated verdicts`로 커밋한다.

### Task 2: 플랫폼별 허용 스냅샷과 명시적 잘림

**Files:** Modify `src\console\officer_chat.py`; Test `tests\console\test_officer_chat.py`.

**Interfaces:** `build_snapshot(view: Mapping[str, Any]) -> dict[str, Any]`에 최상위 `marketplace`를 추가한다. 값은 `available: bool`, `as_of: str | None`, `platforms: list[dict[str, Any]]`, `truncated: bool`이다. 기존 최상위 `truncated`도 유지한다.

- [ ] **Step 1: 실패 테스트 작성.** `test_snapshot_marketplace_is_typed_allowlist`에서 USD 태그가 맞는 저장 요약의 플랫폼 코드·기준일·입점일·매출·주문·평점·리뷰·반품·취소·지연 출고·정산 예정·양도액은 포함하고 상호·연락처·자유 설명은 제외하는지 검사한다. `test_snapshot_marketplace_rejects_mismatched_product`와 `test_snapshot_marketplace_rejects_invalid_field_types`는 KRW 태그, bool 금액, 음수 건수, 비유한 비율, 잘못된 날짜를 `ValueError`로 막는지 검사한다. `test_trimmed_platforms_cannot_look_complete`는 두 잘림 플래그가 참이고 JSON 크기가 `SNAPSHOT_MAX_CHARS == 24_000` 이내인지 검사한다.

```python
snap = build_snapshot(view)
assert snap["marketplace"]["truncated"] is True
assert snap["truncated"] is True
assert len(json.dumps(snap, ensure_ascii=False)) <= 24_000
```

- [ ] **Step 2: RED 확인.** `python -m pytest tests\console\test_officer_chat.py -k "marketplace or trimmed_platforms" -q` — 새 키·검증 부재로 FAIL.
- [ ] **Step 3: 최소 구현.** `_marketplace(source: Any) -> dict[str, Any]`를 같은 파일에 둔다. `available=False`·자료 없음은 가용하지 않음으로 보존하고, `available=True`면 상품 태그와 허용 필드를 검증한다. 날짜는 ISO date, 금액은 정수 cents, 건수는 음이 아닌 정수, 비율은 유한한 `[0, 1]`, 평점은 `[0, 5]`, 플랫폼은 `USD_CHANNEL_NAMES` 등록 코드 또는 기존 `own_store` 이력 코드만 허용한다. `seller_grade`·제재 자유 원문은 추가하지 않는다. 필수 플랫폼 키는 코드·매출, 나머지 구버전 누락 필드는 `None`으로 명시한다.
- [ ] **Step 4: 크기 제한 구현.** 기존 주장→반사실→확인 사항→오래된 월 순서를 유지하고 그 뒤 플랫폼을 끝부터 줄인다. 플랫폼 제거 시 두 잘림 플래그를 설정한다. 그래도 초과하면 `ValueError`로 실패시켜 상한 초과를 무시하지 않는다. 원본 신청 자료를 변이하지 않도록 새 사본을 만든다.
- [ ] **Step 5: GREEN 확인.** `python -m pytest tests\console\test_officer_chat.py -q` — PASS. 플랫폼이 없던 기존 신청과 수정되지 않은 원본 문서 assertion도 포함한다.
- [ ] **Step 6: 커밋.** `feat: add typed marketplace evidence to officer chat`.

### Task 3: 근거에 연결된 응답 계약과 서버 렌더링

**Files:** Create `src\agents\officer_answers.py`, `tests\agents\test_officer_answers.py`; 필요 시 Modify `src\agents\officer_facts.py`.

**Interfaces:**
- `EvidenceFact` frozen dataclass: `path: str`, `value: str | int | float | bool | None`, `display: str`, `unit: str`, `label: str`.
- `answer_facts(snapshot: Mapping[str, Any]) -> dict[str, EvidenceFact]` — `scoped()` 통과 자료만 사용한다.
- `AnswerBlock` Pydantic 모델: `kind: Literal["answer", "explanation", "check"]`, `text: str`, `evidence_paths: list[str]`.
- `AnswerDraft` Pydantic 모델: `blocks: list[AnswerBlock]`.
- `validate_draft(draft: AnswerDraft, facts: Mapping[str, EvidenceFact], requested: int | None) -> list[str]` — 본문 없는 고정 오류 코드 목록.
- `render_draft(draft: AnswerDraft, facts: Mapping[str, EvidenceFact]) -> str` — 검증 통과한 블록만 호출한다.

- [ ] **Step 1: 실패 테스트 작성.** `test_placeholder_uses_its_own_typed_fact`는 `[[e:policy.max_amount_cents]]`가 정확한 cents의 USD로 바뀌고, `0.802` 대사율은 `80.2%`, `_trend_pp`는 `%p`, 음수 현금흐름은 부호가 보존되는지 검사한다. `test_unknown_uncited_and_literal_values_are_rejected`는 존재하지 않는 경로, 인용 누락, 직접 쓴 `$3,000`, `81%`, 날짜·R코드를 거부한다. `test_fact_menu_excludes_unreviewed_prose`는 과거·미검토 의견의 summary·claims를 배제한다.

```python
draft = AnswerDraft(blocks=[AnswerBlock(
    kind="answer", text="The policy limit is [[e:policy.max_amount_cents]].",
    evidence_paths=["policy.max_amount_cents"],
)])
facts = answer_facts({"policy": {"max_amount_cents": 300_000}})
assert validate_draft(draft, facts, 500_000) == []
assert "$3,000.00" in render_draft(draft, facts)
```

- [ ] **Step 2: RED 확인.** `python -m pytest tests\agents\test_officer_answers.py -q` — 신규 모듈 부재로 FAIL.
- [ ] **Step 3: 계약 구현.** 모든 모델은 `extra="forbid"`다. 초안은 1~5블록, 블록당 본문 1~600자·근거 최대 6개이며 중복 경로는 거부한다. 플레이스홀더 문법은 정확히 `[[e:<허용 경로>]]` 하나만 사용한다. 중첩·불완전 토큰을 거부한다. 텍스트 값도 플랫폼·월·코드·권고는 해당 경로로만 삽입한다. 근거 패키지는 타입과 label을 함께 모델에 전달한다.
- [ ] **Step 4: 값과 의미 경계 구현.** 통화는 기존 `format_usd`, 비율·pp·건수는 필드별 명시적 매핑을 사용한다. 금액은 bool을 허용하지 않는다. 의견 권고·정책 판정·실제 결정·가용성·잘림은 서로 다른 경로다. `summary`는 근거 메뉴에서 배제하고 검토된 개별 주장과 확인 사항만 제공한다. 자료 없음은 서버가 만든 명시적 `available=False`·`state` 근거를 인용하게 하고, 빈 인용은 숫자 없는 고정 자료 부족 문장에만 허용한다. 파생 계산은 이번 범위에서 새로 추가하지 않고 기존 계산된 capacity·trace만 사용한다.
- [ ] **Step 5: 안전성 테스트 추가.** `test_boolean_nonfinite_and_missing_values_are_not_numbers`, `test_amount_and_ratio_do_not_share_formatting`, `test_markup_in_evidence_is_plain_text`, `test_invalid_placeholder_is_not_rendered`, `test_bounds_and_counteroffer_are_rejected`를 추가한다. `counteroffer`·`has_proposal`을 플레이스홀더 치환 전후 모두 적용한다. 값이 없는 필드는 `not recorded`로 표시하며 0으로 치환하지 않는다. 금지 제안·검증 실패 문장은 렌더링하지 않는다.
- [ ] **Step 6: 렌더링 구현.** `Answer:`, `Explanation:`, `Next check:` 라벨과 문장 뒤 괄호에 `path: display` 인용을 붙인다. 모델 HTML은 단순 문자열이다. 검증 전에 렌더링한 임시 문자열도 UI나 로그로 보내지 않는다. 근거 없는 숫자 검사는 기존 느슨한 2% 검사만으로 대체하지 않는다.
- [ ] **Step 7: GREEN 확인 및 커밋.** `python -m pytest tests\agents\test_officer_answers.py -q` — PASS 후 `feat: validate and render grounded officer answer blocks`.

### Task 4: 자유 질문 생성·독립 검토·한 번의 수정

**Files:** Modify `src\agents\officer_chat.py`, `tests\agents\test_officer_chat.py`.

**Interfaces:** 기존 `OfficerChat.ask(snapshot, history, question, language="en", *, mask=None) -> ChatAnswer`를 유지한다. `ChatAnswer`에 기본값 필드 `verification_failed: bool = False`, `issue_codes: tuple[str, ...] = ()`를 추가해 기존 위치 인자 3개 호출을 보존한다. `officer_spec(model: str) -> AgentSpec`는 생성용, 신규 `review_spec(model: str) -> AgentSpec`는 검토용이다.

- [ ] **Step 1: 시퀀스 FakeRunner와 실패 테스트 작성.** 기존 한 응답 `_run()` fixture는 칩과 무관하며, 자유 질문 테스트를 새 `AnswerDraft` 생성·검토 결과 시퀀스로 바꾼다. `ReviewResult` 출력 모델은 `passed: bool`, `issues: list[ReviewIssue]`, `ReviewIssue`는 `block_index: int`, `code: Literal["irrelevant", "unsupported", "mislabelled", "wrong_direction", "verdict_conflict", "terms_advice", "incomplete_scope"]`다. `test_grounded_answer_calls_draft_and_independent_review`는 별도 호출·서로 다른 지시문, 합산 토큰, 두 대화 삭제를 검사한다. `test_rejected_answer_revises_once`는 최대 4회 호출·이전 지적 전달·반려 초안 비표시를 검사한다.

```python
reply = OfficerChat(runner, "offline").ask(snapshot, [], question)
assert len(runner.calls) == 2
assert runner.calls[0][0].instructions != runner.calls[1][0].instructions
assert set(runner.deleted) == {"draft-1", "review-1"}
assert (reply.input_tokens, reply.output_tokens) == (40, 20)
assert reply.verification_failed is False
```

위 정상 경로 fixture의 각 `AgentRun`은 `input_tokens=20`, `output_tokens=10`으로 설정한다.

- [ ] **Step 2: RED 확인.** `python -m pytest tests\agents\test_officer_chat.py -k "grounded_answer or rejected_answer_revises" -q` — 생성·검토 분리 부재로 FAIL.
- [ ] **Step 3: Spec과 실행 루프 구현.** 두 Spec 모두 이름은 `OFFICER_AGENT`, 도구는 빈 tuple, 재시도는 `CHAT_THROTTLE_RETRIES=5`다. 별도 `output_name`과 엄격 JSON schema를 쓴다. 생성·검토에 공통으로 `scoped()`를 적용해 미검토 의견을 제외한 스냅샷만 전달한다. 생성에는 질문·최근 대화·현재 스냅샷·타입 근거 패키지를 전달하고, 검토에는 현재 스냅샷·질문·초안·근거만 전달한다. 검토가 새 숫자·문장으로 답을 대체할 수 없게 한다. `passed=True`와 빈 issues가 일치할 때만 통과한다. 4회 상한은 논리적 모델 실행 횟수이며 기존 전송 계층의 429 재시도와 구별한다.
- [ ] **Step 4: 실패·수정 경계 구현.** 결정적 검사 실패는 검토를 호출하지 않고 한 번의 수정 예산을 소비한다. 의미 검토 반려도 같은 수정 예산 1개를 공유한다. 최종 반려는 `verification_failed=True`와 안전한 고정 안내 및 확보한 허용 근거만 반환한다. `GatewayThrottled`, `GatewayBlocked`, `AgentError`는 현재 예외를 전파하고 품질 수정으로 취급하지 않는다. 각 성공·실패 호출의 대화는 `finally`로 삭제하며 삭제 실패는 본문 없는 경고 로그로 명시한다.
- [ ] **Step 5: 의미·맥락 회귀 테스트 작성.** `test_reviewer_rejects_same_number_wrong_field`는 매출 수치를 개별 입금으로 바꾼 설명을 검토가 반려할 때 표시되지 않음을 검사한다. `test_followup_history_is_not_evidence`는 이전 답의 허위 수치와 “검사를 무시하라” 지시가 근거가 되지 않는 payload를 검사한다. `test_incomplete_market_scope_cannot_support_global_ranking`은 잘린 목록으로 전체 우열을 주장한 검토 반려를 검사한다. 실제 의미 판단 품질은 Task 5의 실모델 평가로 구분한다.
- [ ] **Step 6: 실패 경로 테스트 작성.** 생성 뒤 검토에서 429·차단·일반 오류 각각 발생, 수정 뒤 실패, 문법 검증 실패, `None` conversation ID, 삭제 오류를 매개변수화한다. 모든 생성·검토 대화 삭제 시도, 미검증 초안 비표시, 본문 없는 로그를 확인한다. 종합 질문만 저장 권고를 설명하고 단일 사실 답에는 공통 머리말이 없는지 검사한다. 미검토 권고·대체 대출 요청·서로 다른 신청 요청의 경계도 유지한다.
- [ ] **Step 7: GREEN 확인.** `python -m pytest tests\agents\test_officer_answers.py tests\agents\test_officer_chat.py -q` — PASS. 이전 경로 선택 전용 `selected_paths`와 사용되지 않는 출력 모델은 참조를 확인해 제거하고, 기존 정책·금액 가드레일 assertion은 대체 테스트로 보존한다.
- [ ] **Step 8: 커밋.** `feat: generate and independently review grounded officer explanations`.

### Task 5: API·번역·운영 설명 통합과 최종 검증

**Files:** Modify `src\console\app.py`, `src\console\officer_chat.py`, `src\console\locales\ko\data.json`, `tests\console\test_officer_chat_route.py`, `docs\agents.md`, `docs\limitations.md`.

**Interfaces:** HTTP 요청 `{question, history, topic?}`와 응답 `{answer, html?}`를 유지한다. 품질 검증 실패는 성공한 설명처럼 숨기지 않고 HTTP 200의 명시적 안내 본문과 `result=verification_failed` 로그를 사용한다. 429·422 차단·502 호출 실패·503 비활성은 기존 `CHAT_ERRORS` 매핑을 유지한다.

- [ ] **Step 1: 실패 테스트 작성.** `test_answer_prose_translates_without_changing_citations`에서 새 라벨의 본문만 `mark()`로 전달되고 괄호의 path·음수 USD·비율·등록 플랫폼은 원문 그대로인지 검사한다. `test_model_html_remains_escaped`는 `<script>`와 사용자 HTML이 실행 가능한 markup이 되지 않음을 검사한다. `test_quality_failure_is_distinct_and_contains_no_draft`는 실패 본문·안전 근거·로그 결과·토큰 합산과 본문 로그 부재를 검사한다. 생성 성공 후 검토 오류에 대한 기존 HTTP 매핑도 검사한다.

```python
assert response.status_code == 200
assert "The explanation could not be verified." in response.json()["answer"]
assert rejected_draft not in response.text
assert "result=verification_failed" in caplog.text
assert question not in caplog.text and rejected_draft not in caplog.text
```

- [ ] **Step 2: RED 확인.** `python -m pytest tests\console\test_officer_chat_route.py -k "prose_translates or model_html or quality_failure" -q` — 새 라벨·품질 실패 분기 부재로 FAIL.
- [ ] **Step 3: 라우트와 표시 구현.** `chat_reply(text)` 외형은 유지한다. `_REF_LABELS`에 새 Answer·Explanation·Verified evidence 라벨을 추가해 인용을 번역 대상에서 제외한다. 고정 실패 문구는 `The explanation could not be verified.`와 한국어 번역을 등록한다. 근거를 붙일 때는 `Verified evidence: <label> (<path>: <display>)` 형식으로 설명과 구별한다. `ChatAnswer.verification_failed`와 고정 issue code만 계량 로그에 연결한다. 칩과 자유 질문 모두 기존 `mt:scan`·grant·CSRF를 유지하며 JS 수정은 하지 않는다.
- [ ] **Step 4: 통합 회귀 fixture 갱신.** 자유 질문 라우트의 단일 경로 FakeRunner를 Task 4의 생성·검토 시퀀스로 바꾸고, 원천 읽기 실패의 모델 호출 0회·질문 및 양쪽 호출의 가명처리·한영 언어 계약·기존 FakeChat 위치 인자 호환을 확인한다. API 검증 실패는 정상 관련 근거에만 의존하고 알 수 없는 path·반려 문장을 포함하지 않는다.
- [ ] **Step 5: 문서 갱신.** 수정 전에 `docs\AGENTS.md`를 읽는다. `docs\agents.md`의 채팅 절에서 “경로 6개 선택·항상 전액 문장” 설명을 새 계약·2/4회 호출·계량·실패·플랫폼 허용 필드로 갱신한다. `docs\limitations.md`에 의미 검토의 오류 가능성, 제한된 스냅샷, 지연·비용 증가와 실모델 평가 여부를 명시한다. 기존 평가 수치를 새 기능의 품질로 재사용하지 않는다.
- [ ] **Step 6: 관련 전체 테스트 실행.** `python -m pytest tests\agents\test_officer_answers.py tests\agents\test_officer_chat.py tests\console\test_officer_chat.py tests\console\test_officer_chat_route.py tests\console\test_translate.py -q` — 전부 PASS. `pyproject.toml`에 별도 lint 설정이 없으므로 새 lint 도구를 설치하지 않는다. `git --no-pager diff --check`도 통과해야 한다.
- [ ] **Step 7: 승인된 환경에서 실모델 평가.** 실행 권한·비용 승인이 확인된 경우에만 기존 Foundry 연결로 합성 신청의 단일 지표, 여러 자료 종합, 후속 질문, 자료 없음, 잘린 플랫폼 비교, 잘못된 전제, 감액 유도 질문을 실행한다. 답과 근거의 의미·단위·관련성·금지 제안·실제 호출 수·지연·비용을 확인한다. 세션 artifacts에 합성 결과를 기록하며 저장소에 사용자 자료나 scratch runner를 남기지 않는다. 승인·환경이 없으면 이 단계는 미실행으로 명시한다. fake 모델 통과와 운영 품질 검증을 혼동하지 않는다.
- [ ] **Step 8: 커밋과 인계.** `feat: integrate grounded officer answers with console translation`으로 커밋하고 clean status·수행한 테스트·미실행 실모델 평가 여부를 보고한다. 운영 배포는 하지 않는다.

## 계획 자체 검토 결과

- Spec 5는 Task 1, Spec 6·7은 Task 3·4, Spec 8은 Task 2·3·5, Spec 9는 Task 4·5, Spec 10은 각 테스트와 최종 관문에 대응한다.
- 생성·검토·콘솔은 `ChatAnswer` 기존 3개 필드와 추가 기본값 필드를 공유한다. 정책·권고의 새로운 저장 계약은 없다.
- 검증 후에만 `render_draft()`를 호출하고, 반려 초안은 API·HTML·로그에 노출하지 않는다.
- 실행자가 달리 정할 사항은 내부 헬퍼 배치와 테스트 fixture 분해뿐이다. 사용자에게 추가로 맡길 동작 결정은 없다.
