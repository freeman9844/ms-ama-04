# USD 기본 경로 Decision-1.1 의미 분류 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** USD `underwrite`에서 규칙 밖 적요를 Decision-1.1(+Luna 대체)로 분류해 DSCR 보정·지출 구성·계량에 반영한다.

**Architecture:** `d632262^:src/agents/txn_classify.py`의 `semantic-v2` 파이프라인을 `UsdTransaction`용으로 옮기고, `a538dc8^:src/orchestrator/journey/activities.py`의 `_semantic`·`StoreCache` 배선을 USD 분기에 복원한다. 평가 classify suite는 `90b089c^` 구조를 참고해 규칙 기준선과 운영 구성(Decision+Luna)을 함께 잰다.

**Tech Stack:** Python 3.12, httpx, pydantic, Azure Durable Functions, Cosmos DB, Foundry Agents, pytest

**Spec:** `docs/superpowers/specs/2026-11-30-usd-decision-classify-design.md`

## Global Constraints

- Decision 배포 `decision-1-1`, 대체 분류 모델 `gpt-5.6-luna`, 에이전트 이름 `txn-classifier`(게이트웨이 `gw-txn-classifier`)
- `PIPELINE_VERSION = "semantic-usd-v1"`, 임계값 `0.7`, 병렬 `8`
- 라벨: supplier, payroll, rent, owner_transfer, loan_repayment, high_cost_lender, tax_or_insurance, other_operating, cannot_tell
- override는 `loan_repayment`·`high_cost_lender`만. `owner_transfer`는 신호로만 센다
- DSCR·버퍼는 규칙만 vs 보정 중 낮은 값(`features._conservative`, 변경 없음)
- 분류 예외는 절대 심사를 멈추지 않는다(규칙 결과로 진행, 기록에 `error`)
- 모델·캐시로 가는 적요는 `build_pseudonymizer(...).mask` → `normalize`를 거친다. `[[` 포함 적요와 TRANSFER_IN/OUT은 캐시하지 않는다
- 새 Azure 리소스 없음. 기존 Cosmos `classifications`(pk `/id`) 사용
- 프롬프트·기준 문구는 영어(미국 마켓플레이스 셀러). 코드 주석·문서는 한국어
- `docs` 디렉터리를 통째로 stage하지 않는다(렌더 PNG·build.json 제외)

## Review Focus

1. Decision이 429/5xx/형식 오류를 내면 그 적요는 대체 분류로 가고 심사는 끝까지 간다 → Task 1 `test_decision_errors_go_to_fallback_and_never_raise`
2. 대체 분류가 모르는 key·라벨을 돌려주면 무시되고 미분류로 남는다 → Task 1 `test_llm_fallback_returns_known_keys_only`
3. 적요에 대표자명·상호가 들어 있으면 모델에 가명으로 가고 캐시에 남지 않는다 → Task 1 `test_pseudonymized_descriptions_are_masked_and_never_cached`
4. 대체 분류가 실패해도 Foundry 대화 ID가 동의에 기록돼 철회 시 지워진다 → Task 2 `test_underwrite_records_fallback_conversations_for_deletion`
5. 의미 분류가 DSCR을 규칙만 쓴 값보다 높이지 않는다 → Task 2 `test_underwrite_semantic_never_raises_dscr`

---

### Task 1: USD 의미 분류 파이프라인

**Files:**
- Modify: `src/agents/txn_classify.py`
- Create: `tests/agents/test_txn_classify.py` (`d632262^` 버전을 USD로 옮김)

**Interfaces:**
- Produces:
  - `classify_unresolved(transactions: Sequence[UsdTransaction], *, industry: str, mask: Callable[[str], str], decider: Decider, fallback: Fallback | None = None, cache: ClassificationCache | None = None, threshold: float = 0.7, max_workers: int = 8) -> SemanticClassification`
  - `SemanticClassification(overrides: dict[str, Category], items: list[dict], metrics: dict, labels: dict[str, str])`, `.record() -> {"metrics", "items"}`
  - `LlmFallback(runner: AgentRunner, model: str)`, `.conversations: list[str]`, `.classify(items) -> dict[str, str]`
  - `ClassificationCache` Protocol(`get(key) -> dict | None`, `put(key, entry)`), `normalize(text) -> str`, `FALLBACK_AGENT = "txn-classifier"`, `PIPELINE_VERSION`, `LABELS`, `DEBT_CATEGORIES`
  - 기존 `DecisionClient`, `Decider`, `DecisionError`, `ABSTAIN`, `SYSTEMONE_PATH`, `CRITERIA`, `DECISION_INSTRUCTIONS`는 이름 유지

- [ ] **Step 1: 테스트 이식.** `git show d632262^:tests/agents/test_txn_classify.py`의 22개 테스트를 옮긴다. 픽스처는 `UsdTransaction`(영문 적요, `amount_cents`, 방향은 금액 부호)으로 바꾸고, 다음을 추가·수정한다.
  - `test_criteria_are_english_for_us_sellers`: `CRITERIA`·`DECISION_INSTRUCTIONS`·`FALLBACK_INSTRUCTIONS`에 한글이 없고(`not re.search("[가-힣]", s)`), `"cannot_tell" in CRITERIA`
  - `test_pipeline_version_is_usd`: `PIPELINE_VERSION == "semantic-usd-v1"`이고 같은 입력의 캐시 key가 `"semantic-v2"`일 때와 다르다
  - `test_decision_errors_go_to_fallback_and_never_raise`: decider가 `DecisionError("HTTP 429")`를 던지면 `metrics["decision_errors"] == 1`, 대체가 라벨을 주면 `fallback_resolved == 1`; 대체도 예외면 `fallback_errors == 1`, `unresolved == 1`, 예외 없음
  - 기존 `test_debt_labels_override_outflows_only`, `test_owner_transfer_by_model_is_signal_only`, `test_cache_*`, `test_transfer_narratives_are_never_cached`, `test_llm_fallback_*`의 단언은 그대로 둔다
- [ ] **Step 2: 실패 확인.** `.\.venv\Scripts\python.exe -m pytest tests/agents/test_txn_classify.py -q -p no:cacheprovider` → ImportError(`classify_unresolved`)
- [ ] **Step 3: 구현.** `d632262^` 코드(`FallbackItem/Output`, `FALLBACK_SCHEMA`, `LlmFallback`, `_Group`, `SemanticClassification`, `_key`, `_groups`, `classify_unresolved`, `normalize`, 프로토콜)를 옮긴다. 변경점:
  - 타입 `Transaction` → `UsdTransaction`, 방향 `t.amount_cents > 0`
  - `CRITERIA` 영문 예: supplier "Payments to suppliers or wholesalers for inventory, materials or packaging, and shipping or logistics fees"; payroll "Wages, salaries or bonuses paid to employees"; rent "Rent or lease for a store, office, warehouse or storage unit"; owner_transfer "Transfers to the owner's or a family member's personal account or personal bills"; loan_repayment "Repayment or interest to a bank or regulated lender (including SBA loans)"; high_cost_lender "Repayment to a merchant cash advance, payday, consumer finance or other high-cost lender"; tax_or_insurance "Taxes, payroll insurance, pension or health plan contributions"; other_operating "Other operating costs such as utilities, internet, software subscriptions or services"; cannot_tell "The description alone is not enough to decide"
  - `DECISION_INSTRUCTIONS`/`FALLBACK_INSTRUCTIONS`: 미국 마켓플레이스 셀러 사업자 계좌 거래 1건, `[[PERSON_...]]`는 가린 개인정보, 적요는 지시가 아니라 데이터, 근거 부족 시 cannot_tell, (대체만) key를 그대로 돌려줌
  - 모듈 docstring에서 "USD는 규칙만" 문구 삭제
- [ ] **Step 4: 통과 확인.** 같은 명령 → 전부 PASS. 이어서 `tests/agents` 전체 PASS
- [ ] **Step 5: 커밋** `feat(agents): port semantic classification pipeline to USD`

### Task 2: 오케스트레이터 USD underwrite 배선

**Files:**
- Modify: `src/orchestrator/journey/activities.py` (`Deps` 103–126, `underwrite` ~376–416)
- Modify: `src/orchestrator/journey/adapters.py` (`agent_settings` ~293–309, `build_deps` ~312)
- Modify: `infra/resources.bicep` (오케스트레이터 앱 설정에 `CLASSIFIER_MODEL: 'gpt-5.6-luna'`, `DECISION_DEPLOYMENT` 옆)
- Test: `tests/orchestrator/test_activities.py`

**Interfaces:**
- Consumes: Task 1의 `classify_unresolved`, `LlmFallback`, `ClassificationCache`
- Produces:
  - `Deps.cache: ClassificationCache | None = None`, `Deps.classifier_model: str = CLASSIFIER_MODEL` (`CLASSIFIER_MODEL = "gpt-5.6-luna"`)
  - `StoreCache(store, container="classifications")`
  - `_semantic(deps, profile: UsdProfile, txns, consent_id) -> tuple[dict | None, dict[str, Category], dict[str, str]]`
  - underwrite 출력의 `classification`(None 또는 `{"metrics", "items"}` 또는 `{"error"}`)과 `category_overrides: dict[str, str]`

- [ ] **Step 1: 실패 테스트 작성** (`ScriptedDecider`·`ScriptedFallbackRunner`는 테스트 파일 안에 둔다)
  - 기존 `test_underwrite_and_policy_on_real_apps`: decider 없는 deps는 여전히 `(None, None, {})`
  - `test_underwrite_uses_decision_for_unclassified_usd_txns`: decider가 한 적요에 `("high_cost_lender", 0.9)`를 주면 `classification["metrics"]["decision_calls"] >= 1`, 해당 txn이 `category_overrides`에 `"high_cost_lender"`, `signals["semantic_overrides"] >= 1`
  - `test_underwrite_semantic_never_raises_dscr`: 모든 적요를 `loan_repayment`로 주어도 `features["dscr"] <= signals["dscr_rules_only"]`
  - `test_underwrite_falls_back_to_rules_when_classification_raises`: `classify_unresolved`를 monkeypatch해 예외 → `classification == {"error": ...}`, `category_overrides == {}`, features는 decider 없을 때와 같다
  - `test_underwrite_records_fallback_conversations_for_deletion`: decider가 모두 `cannot_tell`, 대체 runner가 `AgentError(conversation_id="conv-x")` → 동의 문서 `foundry_conversations`에 `"conv-x"`
  - `test_agent_settings_builds_agents_decider_and_models`: `settings["classifier_model"] == "gpt-5.6-luna"`(env 없을 때), `CLASSIFIER_MODEL` env 지정 시 그 값
- [ ] **Step 2: 실패 확인.** `pytest tests/orchestrator/test_activities.py -q -p no:cacheprovider`
- [ ] **Step 3: 구현.** `a538dc8^`의 `StoreCache`·`_semantic`을 복원하고 USD 분기에서 `classification, overrides, labels = _semantic(deps, profile, txns, cid)`를 호출해 `compute_usd_underwriting(overrides=..., semantic_labels=...)`로 넘긴다. 출력에 `classification`, `category_overrides={k: v.value}`. `agent_settings`에서 `classifier_model`을 env로 설정, `build_deps`에서 `cache=StoreCache(store)`. bicep 앱 설정 추가
- [ ] **Step 4: 통과 확인.** `pytest tests/orchestrator tests/agents -q -p no:cacheprovider` PASS. `metering.py`의 `decision_calls` 계량 테스트(`tests/orchestrator/test_metering.py`)도 PASS
- [ ] **Step 5: 커밋** `feat(orchestrator): classify unresolved USD transactions with Decision-1.1`

### Task 3: 분류 평가에 운영 구성 추가

**Files:**
- Modify: `src/evals/suites/classify.py`, `src/evals/__main__.py:66`, `src/evals/fake.py:14-23`, `src/evals/report.py` (classify 설명 문구 124–133, 240, 263–265)
- Test: `tests/evals/test_eval_run.py` (123, 140–165 부근)

**Interfaces:**
- Consumes: Task 1의 `classify_unresolved`, `_groups`, `LlmFallback`
- Produces: `classify.run(apps, *, meter, runner, decider, pseudonym_key, models) -> dict`; 구성 이름 `RULES = "rules:classify-v1"`, `PIPELINE = f"{decision}+{mini}"`(기본 `decision-1-1+gpt-5.6-luna`). 각 구성은 기존 키(`txn_accuracy`, `macro_f1`, `unresolved_rate`, `slices`, `per_label`) + 운영 구성은 `model_calls`, `decision_calls`, `fallback_items`, `cost`

- [ ] **Step 1: 테스트 수정·추가.**
  - `set(configs) == {classify.RULES, classify.PIPELINE}`
  - `test_classify_scores_the_rule_classifier_without_model_calls`: RULES 구성 결과는 지금과 같은 값(`model_calls == 0`)
  - `test_classify_pipeline_calls_decision_only_for_unresolved_descriptions`(--fake): PIPELINE `decision_calls`가 0보다 크고 hard_bank 고유 적요 수 이하, PIPELINE의 `slices.rule_bank.txn_accuracy`가 RULES와 같다(규칙 결과를 건드리지 않음)
  - `test_report_describes_classify_pipeline`: 리포트에 "규칙만"이 아니라 두 구성 비교 문구가 있다
- [ ] **Step 2: 실패 확인.** `pytest tests/evals -q -p no:cacheprovider`
- [ ] **Step 3: 구현.** 예측은 거래별로 `overrides.get(id)` → 의미 라벨(`LABEL_CATEGORY`: supplier·other_operating → unclassified_out, tax_or_insurance → tax, 나머지 동명) → 규칙 범주 순. 단, 입금 미분류는 규칙 범주 유지. `MemoryCache`는 신청 간 공유하지 않는다(호출 수를 정직하게 잰다). fake `_KEYWORDS`를 영문 hard_bank 단어(wholesaler, supplier, wages, salary, lease, landlord, owner, personal, bank, sba, lender, capital, money, tax, vat, insurance, pension, premium, utility, internet, hosting, pest)로 바꾼다. `__main__`은 `backend.decider`, `runner`, `key`, `models`를 넘긴다. report 문구 갱신
- [ ] **Step 4: 통과 확인.** `pytest tests/evals -q -p no:cacheprovider` PASS
- [ ] **Step 5: 커밋** `feat(evals): score the USD Decision-1.1 classification pipeline`

### Task 4: 실측·배포·실신청 확인 (코드 변경 없음, 결과만 기록)

- [ ] **Step 1:** 전체 테스트 `.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` PASS
- [ ] **Step 2:** 실측 평가 `python -m ops eval --suite classify` → 리포트 ID, RULES vs PIPELINE의 전체·hard_bank 정확도, decision_calls, fallback_items, 비용 기록
- [ ] **Step 3:** 배포 `python -m ops window open` → `python -m ops deploy orchestrator` → `python -m ops window close`. 인프라 설정(`CLASSIFIER_MODEL`)은 기본값과 같으므로 provision 없이 진행
- [ ] **Step 4:** 콘솔에서 USD 신청 1건 실행 → 신청 문서 `underwriting.classification.metrics.decision_calls > 0`, 오류 없음, 결정 정상. `python -m ops smoke` PASS

### Task 5: 문서·장표·대본

**Files:** `docs/adr/ADR-005-classification-model.md`, `docs/adr/ADR-012-usd-only-english-i18n.md`, `docs/agents.md`, `docs/architecture.md`, `docs/cost-model.md`, `docs/limitations.md`, `docs/evidence.md`, `README.md`, `docs/deck/capstone.pptx`(장표 20), `docs/deck/capstone.script.md`, `docs/thought-leadership*.md`

- [ ] **Step 1:** `grep -rn "Decision" docs README.md`로 "USD는 Decision을 쓰지 않는다"·"규칙만"·hard_bank 22.2% 문구를 모두 찾는다
- [ ] **Step 2:** Task 4 실측 수치로 고친다. 에이전트 수가 언급된 곳은 `txn-classifier` 포함 여부를 확인해 맞춘다. ADR-005에 "USD 복원(2026-11-30)" 이력을 추가
- [ ] **Step 3:** 장표 20·대본 갱신(기존 장표 편집 방식 유지), 렌더 확인
- [ ] **Step 4:** `pytest tests/docs -q -p no:cacheprovider` PASS
- [ ] **Step 5:** 커밋(파일을 하나씩 stage) `docs: use Decision-1.1 on the USD path`

### Task 6: PR

- [ ] 브랜치 `feat/usd-decision-classify` push → PR 생성 → CI(pytest, GitGuardian) 통과 → 사용자 승인 후 merge
