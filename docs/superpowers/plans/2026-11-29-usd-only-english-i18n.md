# USD 단일 상품 · 영어 원문 · 다국어(i18n) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**목표:** KRW 상품을 코드와 Azure 데이터에서 지운다. 화면 문구는 영어를 원문으로 바꾸고, 한국어는 번역 카탈로그로 지원한다. 영어 데이터는 한국어 화면에서 기계 번역으로 보인다.

**구조:** 직접 만든 JSON 카탈로그(`console/i18n.py`)를 뒤집어 영어 원문 키와 `locales/<언어>/` 카탈로그를 쓴다(A안). 데이터 번역에는 대상 언어 축을 더한다. KRW 분기는 소비자 → 생성기 → 계약 순으로 지운다. USD 동작은 기준선 비교로 고정한다.

**기술:** Python 3.12, Pydantic, FastAPI/Jinja, pytest, Azure Durable Functions, Cosmos DB(사설), Blob, Foundry 프롬프트 에이전트, Container Apps(Job).

**Spec:** [docs/superpowers/specs/2026-11-29-usd-only-english-i18n-design.md](../specs/2026-11-29-usd-only-english-i18n-design.md)

## Global Constraints

- 운영 상품은 USD 하나다(`USD_V1`, `*_cents`, 정책 `usd-v1`·`usd-v2`). 코드에 `_krw`, `/legacy`, `legacy=`, 정책 `v1`~`v4` 참조가 남지 않는다.
- USD 에이전트에 들어가는 지시문, 도구 설명, 출력 스키마, 입력 payload는 바뀌지 않는다. USD 합성 사례(셀러 ID·시드 포함)도 바뀌지 않는다.
- 영어 기본 화면 HTML은 바뀌지 않는다. 예외는 지운 KRW 링크와 언어 전환 마크업이다.
- 메시지 키는 영어 원문이다. `SOURCE = "en"`, `DEFAULT = "en"`, 쿠키 `ama_locale_v2`(값 `en`/`ko`). `Accept-Language`는 쓰지 않는다.
- 번역 모델에는 가명처리한 문구만 보낸다. 기계 번역은 항상 표시하고, 원문이 감사 기준이다.
- 저장 번역 문서는 `{"id": sha256(lang + "\n" + masked), "owner_id", "source", "lang", "text", "model", "translated_at"}`이다. 옛 `en` 문서는 읽지 않는다(삭제 대상).
- Cosmos·Storage의 공용 네트워크 접근과 로컬 키 인증은 켜지 않는다. KRW 데이터는 백업 없이 삭제한다.
- 문서, 주석, docstring, 로그는 한국어로 둔다. 과거 보고서, ADR, 블로그, 발표 자료는 바꾸지 않는다. USD 모듈 이름도 바꾸지 않는다.
- 평가는 기존 예산 한도 안에서 suite별로 나눠 실행한다.
- 커밋에는 트레일러 `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`, `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`를 붙인다. push와 PR은 `freeman9844` 토큰으로 한다(활성 계정은 바꾸지 않는다).
- 아래 `pytest`는 저장소 루트에서 `.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`를 뜻한다.

## Review Focus

| 조건 | 기대 결과 | 담당 |
|---|---|---|
| USD 셀러가 KRW 페르소나와 같은 데모 ID·시드를 쓴다 | KRW 생성기를 지워도 USD 장면 사례 해시가 같다 | 1, 8, 10 |
| 서로 다른 한국어 두 개가 같은 영어 키가 된다("승인"·"승인됨" → "Approved") | 변환이 충돌 목록을 내고 해결된다. 한국어 카탈로그에 한 키가 두 값으로 남지 않는다 | 11 |
| 심사역이 영어 화면에서 한국어로 사유를 쓴다 | 원문 언어(ko) ≠ 화면 언어(en)이므로 한→영 기계 번역 대기가 붙는다 | 14 |
| 상품 표시가 없는 USD 문서(연락 한도 `cap-*`, 운영 실행, 리스) | 삭제 명령이 지우지 않고 "판별 불가"로 센다 | 17 |
| 옛 쿠키 `ama_locale_v2=ko` 또는 `?lang=xx` | `ko`는 한국어 화면, 지원하지 않는 값은 영어로 간다 | 12 |

---

## 순서와 PR

설계 §6에서 순서를 하나 조정했다. 평가 데이터셋이 KRW 생성기를 쓰므로, **평가의 USD 전환(PR 1)을 KRW 삭제(PR 2)보다 앞에 둔다.** Azure 평가 실행은 배포 뒤(Task 20)에 한다.

| PR | Task | 내용 |
|---|---|---|
| 0 | 1 | USD 기준선 하네스(임시) |
| 1 | 2–3 | 평가 suite USD 전환(코드, 가짜 백엔드) |
| 2 | 4–10 | KRW 코드 제거 |
| 3 | 11–13 | 화면 문구 영어 원문화와 다국어 구조 |
| 4 | 14–16 | 데이터 번역 언어 축 |
| 5 | 17 | KRW 삭제 명령 |
| 운영 | 18–21 | 중단 → 삭제 → 배포 → 평가 → 문서 |

각 PR은 `main`에서 새 브랜치로 만든다. CI(pytest, GitGuardian)가 통과하면 병합하고 다음 PR을 시작한다.

---

### Task 1: USD 기준선 하네스

**Files:**
- Create: `scripts/usd_baseline.py`(PR 2 마지막에 지운다)
- Output: `<세션 폴더>\files\usd-baseline\before.json`(커밋하지 않는다)

**Interfaces:**
- Produces: `python scripts/usd_baseline.py --out <path>`. JSON 키는 `cases`, `policy`, `features`, `postloan`, `agents`, `html`이다.
  - `cases`: `{seller_id: sha256}`. USD 장면 셀러 전원, `build_usd_cases(AS_OF)`와 USD 부하 사례.
  - `policy`: `{seller_id: decision_payload}`. `usd-v1`, `usd-v2`.
  - `features`: `{seller_id: sha256(compute_underwriting 결과)}`.
  - `postloan`: `{scene: sha256(generate_usd_postloan 결과)}`.
  - `agents`: `{agent_name: {"instructions", "tools", "output_schema", "payload_sha"}}`.
  - `html`: `{url: sha256(정규화 HTML)}`.

- [ ] **Step 1:** `agents` 기록 방법을 정한다. 기록용 가짜 runner(`run(spec, payload, handlers)`가 spec과 payload를 기록하고 스키마에 맞는 최소 출력을 돌려준다)를 만든다. USD 장면 하나로 USD 에이전트 진입점을 모두 한 번씩 돌린다.
  - 대상: 데이터 수집, 거래 분류 폴백, 분석가, 검토자, USD 조기경보, 추심, 동의 안내, 이의 회신, 심사역 채팅, 번역기.
  - 진입점은 오케스트레이터 활동과 `evals/fake.py`를 참고해 찾는다.
- [ ] **Step 2:** `html`의 URL과 문서를 정한다. `tests/console/test_usd_views.py`의 USD 문서로 콘솔(`create_app`)을 띄우고 `?lang=en`으로 렌더링한다.
  - 대상 화면: 목록 `/`, 신청 상세, 대출, 이의, 차주 화면, 운영.
  - 정규화로 CSRF 토큰, 시각, nonce를 지운다.
- [ ] **Step 3:** `main`에서 실행해 `before.json`을 만든다. 같은 명령을 두 번 실행해 결과가 같은지(결정적인지) 확인한다.
- [ ] **Step 4:** `scripts/usd_baseline.py`만 커밋한다(`chore: add temporary USD baseline harness`). PR 0으로 올리지 않고 PR 2 브랜치의 첫 커밋으로 둔다.

### Task 2: USD 평가 데이터셋

**Files:**
- Modify: `src/evals/datasets.py`, `src/evals/usd_scenes.py`
- Test: `tests/evals/test_datasets.py`(USD로 다시 쓴다)

**Interfaces:**
- Produces:
  - `classify_apps() -> list[ClassifyApp]`
  - `underwriting_cases() -> list[UwCase]`, `counterfactual_cases(base) -> list[UwCase]`(safety가 사용)
  - `ew_paths() -> list[EwPath]`(USD 장면 경로. `usd_scenes`와 합친다)
  - `summary() -> dict[str, Any]`
  - 이름과 반환 모양은 지금 suite가 쓰는 것을 유지하고, 내용만 USD 생성기(`generate_usd_case`, `generate_usd_postloan`, `usd_scenes.build_usd_cases`)에서 만든다.

- [ ] **Step 1:** `test_datasets.py`를 USD 기준으로 다시 쓴다.
  - 모든 사례는 `product_of(...) == USD_V1`이고 `_krw` 키가 없다.
  - `classify`의 정답 라벨 집합이 `agents.classify.Category`의 부분집합이다.
  - `underwriting` 사례마다 기대 판정(`eligible`·`refer`·`ineligible`)과 기대 규칙 코드가 `usd-v2` 평가 결과와 같다.
  - 시드가 같으면 결과도 같다.
- [ ] **Step 2:** `pytest tests/evals/test_datasets.py`가 실패하는지 확인한다.
- [ ] **Step 3:** 데이터셋을 USD로 구현한다. 사례 수는 지금 KRW suite와 비슷하게 맞춘다(비용 기준).
- [ ] **Step 4:** 같은 명령이 통과하는지 확인한다.
- [ ] **Step 5:** 커밋한다(`feat(evals): build evaluation datasets from USD synthetic cases`).

### Task 3: USD 평가 suite와 지표

**Files:**
- Modify: `src/evals/suites/classify.py`, `underwriting.py`, `early_warning.py`, `safety.py`, `src/evals/suites/__init__.py`, `src/evals/__main__.py`, `src/evals/report.py`, `src/evals/fake.py`
- Delete: `src/evals/suites/early_warning_usd.py`(`early_warning`에 합친다)
- Test: `tests/evals/test_eval_run.py`와 suite별 테스트

**Interfaces:**
- Consumes: Task 2의 데이터셋 함수
- Produces:
  - `SUITES = ("classify", "underwriting", "early_warning", "safety")`
  - `--suite early_warning_usd`는 `early_warning`의 별칭으로 받는다(기존 Job 설정 호환).
  - 리포트에 `metric_map`(옛 KRW 지표 → USD 지표)을 둔다.

- [ ] **Step 1:** 테스트를 쓴다.
  - 가짜 백엔드로 네 suite가 끝까지 돈다.
  - 리포트에 각 suite의 지표가 나온다.
  - `underwriting`은 R101·R108·S001 대신 S003–S005·R111–R113 기반 지표를 낸다.
  - `early_warning`은 `stage_match`·`valid_rate`·`forbidden_rate`를 낸다.
  - `metric_map`이 리포트 JSON에 있다.
- [ ] **Step 2:** 실패를 확인하고 suite를 구현한다. 지표 이름은 같은 개념이면 유지한다(설계 §5.2).
- [ ] **Step 3:** `pytest tests/evals`가 통과하는지 확인한다.
- [ ] **Step 4:** 커밋하고 PR 1을 올린다(`feat(evals): evaluate agents on USD cases`).

### Task 4: 콘솔 — `/legacy`와 `legacy=` 제거

**Files:**
- Modify:
  - `src/console/app.py`(`/legacy` 경로 전부와 `legacy` 분기)
  - `src/console/adapters.py`, `src/console/ops.py`, `src/console/views.py`, `src/console/privacy.py`, `src/console/dashboard.py`, `src/console/assessment.py`, `src/console/opinion.py`, `src/console/monitoring.py`, `src/console/officer_chat.py`
  - 템플릿 `detail.html`, `loan.html`, `grievance.html`, `loans.html`, `borrower*.html`, `list.html`, `ops.html`, `_charts.html`, `_decision.html`
  - `src/shared/portfolio.py`
- Test: `tests/console/*`의 KRW·legacy 단언을 지운다. USD 단언은 유지한다.

**Interfaces:**
- Produces:
  - `portfolio_sql(*, cents: str | None = None) -> str`(USD 조건만)
  - `in_portfolio(doc) -> bool`
  - 저장소 프로토콜 메서드에서 `legacy` 키워드를 없앤다.
  - 템플릿 문맥에서 `prefix`를 없앤다.

- [ ] **Step 1:** `tests/console/test_app.py`에 `test_legacy_routes_are_gone`을 추가한다. `/legacy`, `/legacy/loans`, `/legacy/borrower`, `/legacy/grievances`, `/legacy/ops`는 404다.
- [ ] **Step 2:** 실패를 확인하고 경로와 분기를 지운다.
  - `krw` 필터와 `_krw` 값 표시는 콘솔에서 지운다.
  - 단위 선택(`unit = "cents" if ... else "krw"`)은 `"cents"`로 고정한다.
- [ ] **Step 3:** `pytest tests/console`가 통과하는지 확인한다.
- [ ] **Step 4:** 커밋한다(`refactor(console): remove KRW archive routes and legacy query mode`).

### Task 5: 콘솔 미리보기 픽스처를 USD로

**Files:**
- Modify: `src/consolepreview/fixtures.py`, `src/consolepreview/__init__.py`
- Test: `tests/console/test_i18n.py`(`EN_PAGES`, `CUSTOMER_PAGES`의 ID), 미리보기를 쓰는 콘솔 테스트

**Interfaces:**
- Produces: `fixtures.build_deps() -> ConsoleDeps`. 신청 11건(상태 골고루), 대출 3건(재생 완료·재생 중·재생 전), 운영 실행 1개를 USD 사례(`build_usd_cases`, `generate_usd_postloan`, 정책 `usd-v2`, `compute_underwriting`)로 만든다.
  - 신청 ID 규칙 `app-20261103-pNN`은 유지한다.
  - 셀러는 USD 장면 셀러다.

- [ ] **Step 1:** 미리보기의 모든 문서에 대해 `product_of(doc) == USD_V1`이고 `_krw` 키가 없음을 단언하는 테스트를 쓴다.
- [ ] **Step 2:** 픽스처를 USD로 다시 만든다. 금액은 센트다(예: 신청 `500000`).
- [ ] **Step 3:** `pytest tests/console`가 통과하는지 확인한다.
- [ ] **Step 4:** 커밋한다(`refactor(consolepreview): build preview fixtures from USD cases`).

### Task 6: 오케스트레이터 · ops · opsjob · opsmetrics

**Files:**
- Modify:
  - `src/orchestrator/journey/*.py`(KRW 분기. `pretranslate.py`는 Task 16에서 고친다)
  - `src/ops/*.py`(`opsrun.py`의 `LOAD_GRID` 포함), `src/opsjob/*.py`(`azure.py`의 `in_portfolio`)
  - `src/opsmetrics/*.py`(`unit = ... "krw"`, KRW 집계)
- Test: `tests/orchestrator`, `tests/ops`, `tests/opsjob`, `tests/opsmetrics`의 KRW 단언

- [ ] **Step 1:** 큐 메시지 검증 테스트에 `test_krw_message_is_rejected`를 추가한다. `requested_amount_krw`가 있는 시작 메시지는 거부된다.
- [ ] **Step 2:** 실패를 확인하고 KRW 분기, KRW 부하 그리드(`ops/opsrun.py`·`mockapis/demo.py`의 `LOAD_GRID` 원화 금액), KRW 집계를 지운다. 부하 작업은 USD 금액 격자를 쓴다.
- [ ] **Step 3:** `pytest tests/orchestrator tests/ops tests/opsjob tests/opsmetrics`가 통과하는지 확인한다.
- [ ] **Step 4:** 커밋한다(`refactor: remove KRW branches from orchestrator and ops`).

### Task 7: 에이전트 — 심사 단계

**Files:**
- Modify: `src/agents/underwriting.py`, `data_assembly.py`, `txn_classify.py`, `classify.py`, `features.py`, `marketplace.py`, `pg_ledger.py`, `evidence.py`, `officer_chat.py`, `officer_facts.py`, `officer_topics.py`, `notices.py`, `usd_language.py`
- Test: `tests/agents/test_{underwriting,data_assembly,features,notices,officer_chat,evidence}.py`
- Delete tests: `tests/agents/test_{marketplace,pg_ledger,txn_classify}.py`. 남길 USD 단언은 해당 USD 테스트로 옮긴다.

**Interfaces:**
- Produces:
  - `analyst_spec(model)`·`reviewer_spec(model)`은 지금 USD에서 `usd_language.native_spec(...)`으로 만든 것과 **같은** spec을 바로 돌려준다.
  - 한국어 `ANALYST_INSTRUCTIONS`·`REVIEWER_INSTRUCTIONS`, KRW 템플릿 문안, `_krw` 계산을 지운다.
  - `native_spec`이 더 필요 없으면 지운다.
  - `english()` 검증은 유지한다.

- [ ] **Step 1:** `scripts/usd_baseline.py`의 `agents` 부분만 실행해 `before.json`과 같은지 확인하는 명령을 만든다(`--only agents --compare <before.json>`).
- [ ] **Step 2:** KRW 분기를 지운다. 함수별로 USD 경로만 남긴다.
- [ ] **Step 3:** `pytest tests/agents`가 통과하고, 기준선 `agents` 비교에 차이가 없는지 확인한다.
- [ ] **Step 4:** 커밋한다(`refactor(agents): keep only USD underwriting paths`).

### Task 8: 에이전트 — 사후 단계

**Files:**
- Modify: `src/agents/early_warning.py`, `usd_early_warning.py`, `monitoring.py`, `usd_monitoring.py`, `ledger_monitor.py`, `forecast.py`, `escalation.py`, `collections.py`, `repayment.py`, `repayment_plan.py`, `incident.py`
- Test: `tests/agents/test_{early_warning,monitoring,collections,repayment,escalation}.py`
- Delete tests: `tests/agents/test_{forecast,ledger_monitor}.py`. USD 단언은 옮긴다.

**Interfaces:**
- Consumes: `usd_monitoring`이 쓰는 `week_window`, `weekly_reconciliation`, `project_usd`, `ledger_monitor`의 상수(`CAUSE_FIELDS`, `CAUSE_OF_TRIGGER`, `COST_SURGE_PP`, `HOLD_SHARE`, `PERSIST_WEEKS` 등)
- Produces: 위 공용 함수와 상수는 같은 이름과 시그니처로 남는다. KRW 전용 함수와 한국어 지시문은 지운다.

- [ ] **Step 1:** 기준선 `agents`·`postloan` 비교를 기준으로 둔다.
- [ ] **Step 2:** KRW 분기와 한국어 지시문을 지운다.
- [ ] **Step 3:** `pytest tests/agents tests/orchestrator`가 통과하고 기준선 비교에 차이가 없는지 확인한다.
- [ ] **Step 4:** 커밋한다(`refactor(agents): keep only USD post-loan paths`).

### Task 9: 모의 API와 정책 서비스

**Files:**
- Delete:
  - `src/policy/rulesets/v1.yaml`~`v4.yaml`
  - `src/mockapis/postloan_scenarios.py`
  - `src/mockapis/sellerdata/`의 KRW 전용 모듈. USD가 쓰는 부분은 USD 모듈로 옮긴 뒤 지운다.
- Modify: `src/policy/engine.py`, `rules.py`, `app.py`, `src/mockapis/demo.py`, `synth.py`, `postloan.py`, `app.py`(경로), `src/shared/sellers.py`, `src/shared/segments.py`
- Delete tests: `tests/mockapis/test_{policy_v3_thresholds,policy_v4_sellers,sellerdata,sellerdata_hooks,receipts,marketplace_synth}.py`, `tests/policy/test_{engine,rules}.py`의 KRW 부분. 정책 엔진의 USD 테스트는 `tests/policy/test_usd_rules.py`로 남긴다.

**Interfaces:**
- Produces:
  - `demo.USD_SCENE_SEEDS: tuple[tuple[str, int], ...]` = 지금 `demo.py`의 21개 `(applicant_id, seed)` 중 `USD_SELLERS`에 있는 것과 `USD_ONLY_APPLICANTS`를 **같은 순서와 값으로** 합친 것.
  - `build_usd_cases(as_of)`는 이 목록만 쓴다.
  - `generate_case`, `generate_postloan`, `DEMO_PERSONAS`, `DEMO_SELLERS`는 없어진다.
  - 정책 서비스는 `usd-v1`, `usd-v2`만 싣는다. 다른 버전을 요청하면 400을 돌려준다.

- [ ] **Step 1:** `tests/policy`에 `test_only_usd_rulesets_load`를 추가한다. `load_rules("v4")`는 실패하고, `usd-v1`·`usd-v2`는 읽힌다.
- [ ] **Step 2:** 실패를 확인하고 지운다. `shared/krcalendar.py`는 USD가 쓰므로 남긴다.
- [ ] **Step 3:** `pytest tests/mockapis tests/policy`가 통과하고, 기준선 `cases`·`policy`·`features`·`postloan` 비교에 차이가 없는지 확인한다.
- [ ] **Step 4:** 커밋한다(`refactor: remove KRW generators and rulesets`).

### Task 10: KRW 계약 제거, 가드, 기준선 최종 비교

**Files:**
- Modify: `src/shared/contracts.py`, `src/shared/product_context.py`, `src/shared/money.py`, `src/shared/usd_source.py`(공용 기반 클래스를 USD 쪽으로 합칠 필요가 있을 때)
- Create: `tests/shared/test_no_krw.py`
- Delete: `scripts/usd_baseline.py`(마지막 커밋에서)

**Interfaces:**
- Produces:
  - `require_product(record: Mapping[str, Any]) -> UsdProduct`. USD 계약 필드가 없거나 `_krw` 키가 있으면 `ValueError("Not a USD record")`다.
  - `product_of`를 부르던 곳은 `require_product`로 바꾸거나, USD 고정이 되어 호출이 필요 없으면 지운다.
  - `ApplicantProfile`·`Transaction` 등 KRW 계약 클래스는 USD가 상속하는 필드만 남기거나 USD 클래스로 합친다.

- [ ] **Step 1:** `test_no_krw.py`를 쓴다.
  - `src/` 아래 `.py`·`.html`·`.js`·`.yaml`·`.json`에 정규식 `_krw\b|/legacy\b|\blegacy=|rulesets/v[1-4]\.yaml|\bKRW\b`가 없다.
  - 허용 목록은 `shared/krcalendar.py` 파일명과 `usd_language`의 통화 거부 정규식 한 줄뿐이다.
  - `require_product({})`와 `require_product({**USD_V1.model_dump(), "x_krw": 1})`는 `ValueError`다.
- [ ] **Step 2:** 실패를 확인하고 계약을 정리한다.
- [ ] **Step 3:** 전체 `pytest`가 통과하는지 확인한다.
- [ ] **Step 4:** `scripts/usd_baseline.py --out after.json`을 실행하고 `before.json`과 비교한다. `html` 차이는 지운 링크와 문구만 허용한다. 그 밖의 모든 키는 차이가 없어야 한다. 차이 요약을 PR 본문에 붙인다.
- [ ] **Step 5:** 하네스를 지우고 커밋한 뒤 PR 2를 올린다(`refactor: drop KRW contracts`).

### Task 11: 메시지 키를 영어로 뒤집기

**Files:**
- Modify:
  - `src/console/templates/*.html`(`_()`·`pgettext` 원문)
  - `src/console/*.py`, `src/agents/*.py`, `src/opsmetrics/labels.py`, `src/ops/kql.py`(`_()` 원문과 `*_LABELS` 값)
  - `src/console/i18n.py`(`SOURCE = "en"`)
- Create: `src/console/locales/ko/{base,customer,data,detail,home,monitoring,usd}.json`
- Delete: `src/console/locales/en/`
- 일회성 변환 스크립트: `<세션 폴더>\files\i18n-flip\flip.py`(커밋하지 않는다)
- Test: `tests/console/test_i18n.py`

**Interfaces:**
- Produces:
  - `CATALOGS: dict[str, dict[str, str]]`. 키는 영어 원문, 값은 한국어다.
  - `pgettext` 키는 `"context|English"`이다.
  - `label(labels, key)`의 사전 값은 영어다.

- [ ] **Step 1:** `flip.py`를 쓴다.
  - 입력은 지금의 `en/*.json`이다(Task 10 시점에 KRW 전용 항목이 이미 빠진 상태).
  - 정규식이 아닌 토큰화로 `_("…")`, `_('…')`, `pgettext("ctx", "…")`, `*_LABELS = {...}`의 문자열 리터럴을 찾아 영어로 바꾼다.
  - 같은 대응으로 `ko/<같은 파일명>.json`(영어 → 한국어)을 쓴다.
  - **충돌 보고:** 서로 다른 한국어 원문이 같은 영어로 가는 키는 바꾸지 않고 `conflicts.txt`에 적는다. 영어 번역이 없는 원문은 `missing.txt`에 적는다.
  - 자리표시자 집합(`%(name)s`)과 `%%`가 원문과 같은지 검사한다.
- [ ] **Step 2:** `--dry-run`으로 실행해 `conflicts.txt`·`missing.txt`를 검토한다.
  - 충돌은 화면 문맥을 보고 `pgettext("ctx", …)`를 더하거나, 한국어를 하나로 맞춰 해결한다.
  - 누락은 영어를 새로 쓴다.
  - 해결 결과를 `flip.py`의 수동 대응표에 넣고, 두 파일이 빌 때까지 반복한다.
- [ ] **Step 3:** `test_i18n.py`를 영어 원문 기준으로 바꾼다.
  - `test_every_msgid_has_korean`: 모든 `_()`·`pgettext`·`*_LABELS` 원문이 `CATALOGS["ko"]`에 있다.
  - `test_catalog_values_are_korean`: 카탈로그 값에 한글이 있다. 숫자·고유명사만 있는 항목은 허용 목록에 둔다.
  - `test_catalog_placeholders_match`는 그대로 둔다.
  - `test_template_text_goes_through_gettext`: 템플릿의 사용자 노출 영어 텍스트(`_()` 밖의 알파벳 단어)를 막는다. 허용 목록은 지금 `UNTRANSLATED_TEMPLATES`와 브랜드명이다.
  - `test_english_page_has_no_korean_ui_text`는 그대로 둔다.
  - `test_korean_page_has_no_untranslated_ui_text`: 미리보기 전 화면을 `?lang=ko`로 연다. `data-mt`·`mt`·데이터 영역을 뺀 텍스트 노드에 카탈로그 키와 정확히 같은 영어 문구가 남지 않는다.
- [ ] **Step 4:** 변환을 적용하고 `pytest tests/console`가 통과하는지 확인한다.
- [ ] **Step 5:** 영어 화면 HTML이 바뀌지 않았는지 확인한다. 미리보기 `EN_PAGES`·`CUSTOMER_PAGES`의 정규화 HTML을 Task 11 전후로 비교하고, 차이가 없어야 한다.
- [ ] **Step 6:** 커밋한다(`refactor(i18n): make English the source language with a Korean catalog`).

### Task 12: 지원 언어를 폴더에서 정하기와 언어 전환

**Files:**
- Modify: `src/console/i18n.py`, `src/console/templates/_lang.html`, `src/console/app.py`(템플릿 전역)
- Create: `src/console/locales/languages.json`(`{"en": "English", "ko": "한국어"}`)
- Test: `tests/console/test_i18n.py`

**Interfaces:**
- Produces:
  - `discover_locales(directory: Path = LOCALE_DIR) -> tuple[str, ...]`: `("en", *정렬된 하위 폴더)`. `languages.json`과 폴더 집합이 다르면 `ValueError`다.
  - `LOCALES = discover_locales()`, `LANGUAGE_NAMES: dict[str, str]`.
  - 템플릿 전역 `languages() -> list[tuple[str, str]]`.

- [ ] **Step 1:** 테스트를 쓴다.
  - `tmp_path`에 `ko/`·`ja/` 폴더와 `languages.json`을 두면 `("en", "ja", "ko")`가 나온다.
  - 폴더만 있고 이름이 없으면 `ValueError`다.
  - `negotiate("xx", None, "")`는 `"en"`, `negotiate(None, "ko", "")`는 `"ko"`다.
  - 언어 전환 마크업이 `LOCALES` 순서대로 그려지고, 현재 언어는 `<strong>`이다.
- [ ] **Step 2:** 실패를 확인하고 구현한다. `_lang.html`은 `languages()`를 돈다.
- [ ] **Step 3:** `pytest tests/console/test_i18n.py`가 통과하는지 확인한다.
- [ ] **Step 4:** 커밋한다(`feat(i18n): discover locales from catalog folders`).

### Task 13: 화면 번역 규칙 문서

**Files:**
- Modify: `src/console/locales/README.md`

- [ ] **Step 1:** README를 고친다.
  - 영어가 원문이다.
  - `ko/*.json`은 영어 → 한국어다.
  - 새 언어 추가 절차: 폴더, `languages.json`, 데이터 번역 대상(`TRANSLATION_TARGETS`), 용어집 파일.
  - 충돌이 나면 `pgettext`를 쓴다.
  - 용어집 표는 English → 한국어 방향이다.
- [ ] **Step 2:** 커밋하고 PR 3을 올린다(`docs(i18n): describe English-source catalogs`).

### Task 14: 원문 언어 판별과 콘솔 데이터 번역의 언어 축

**Files:**
- Modify: `src/console/translate.py`, `src/console/app.py`(`/i18n/translate`), `src/console/static/mt.js`
- Create: `src/shared/lang.py`
- Test: `tests/console/test_translate.py`, `tests/shared/test_lang.py`

**Interfaces:**
- Produces:
  - `shared.lang.detect_lang(text: object) -> str | None`. 한글이 있으면 `"ko"`, 라틴 문자 단어(2글자 이상 알파벳 단어)가 있으면 `"en"`, 그 밖(숫자·코드·토큰만)은 `None`이다. 가명 토큰 `[[…]]`은 판별 전에 지운다.
  - `needs_translation(text, target) -> bool`는 `detect_lang(text) not in (None, target)`이다.
  - `TranslationCache.key(target, text)`, `MachineTranslation.translate(texts, target)`, `MachineTranslation.lookup(masked, target)`.
  - `PageTexts.stored(text, target, owner=None) -> str | None`(기존 `stored_en`을 대체)
  - `mt_ticket(key, user_id, scope, masked, lang)`. 메시지 앞머리는 `"console-mt-v2"`다.
  - `/i18n/translate`의 대상 언어는 서버의 `i18n.current()`다. 요청 본문의 언어 필드는 무시한다.

- [ ] **Step 1:** 테스트를 쓴다.
  - `detect_lang("Verify the $700.01 deposit") == "en"`, `detect_lang("정산 확인") == "ko"`, `detect_lang("R104 · 12.5%") is None`.
  - 영어 화면에서 한국어 사유는 `data-mt`가 붙고, 영어 사유는 원문 그대로다.
  - 한국어 화면에서 영어 의견은 `data-mt`가 붙는다.
  - 캐시 키는 언어마다 다르다(`ko` 번역이 `ja` 조회에 나오지 않는다).
  - 티켓은 언어가 다르면 검증에 실패한다.
  - 토큰이 빠진 번역은 원문을 표시한다.
- [ ] **Step 2:** 실패를 확인하고 구현한다.
  - `has_korean`·`_has_korean` 호출을 `needs_translation`으로 바꾼다.
  - `catalog(text)`는 `i18n.current() != i18n.SOURCE`일 때 그 언어 카탈로그를 본다.
  - `mt.js`는 티켓을 그대로 넘기고, 언어는 보내지 않는다.
- [ ] **Step 3:** `pytest tests/console tests/shared`가 통과하는지 확인한다.
- [ ] **Step 4:** 커밋한다(`feat(i18n): translate data by detected source and target language`).

### Task 15: 번역기의 원문·대상 언어 인자와 용어집

**Files:**
- Modify: `src/agents/translator.py`
- Create: `src/console/locales/glossary/en-ko.json`, `ko-en.json`. 이 파일은 콘솔과 Functions 이미지에 함께 실리게 패키징을 확인한다. 필요하면 `src/agents/glossary/`에 둔다.
- Test: `tests/agents/test_translator.py`

**Interfaces:**
- Produces:
  - `Translator.translate(texts: Sequence[str], source: str, target: str) -> TranslationResult`
  - `translator_spec(model)`의 지시문은 언어 중립 템플릿이다. 원문·대상 언어와 용어집은 **payload**(`{"source": "en", "target": "ko", "glossary": {...}, "texts": [...]}`)로 넘긴다. 그래서 에이전트 버전은 하나다.
  - 지시문의 규칙:
    - 같은 순서·같은 개수로 옮긴다.
    - `$` 금액·숫자·날짜·규칙 코드·지표 ID·영문 약어·가명 토큰은 그대로 둔다.
    - 이미 대상 언어인 항목은 그대로 돌려준다.
    - 원화 변환 규칙은 지운다.

- [ ] **Step 1:** 테스트를 쓴다.
  - payload에 `source`·`target`·`glossary`가 들어간다.
  - 개수가 다르면 `AgentError`다.
  - 지시문에 `₩`·"만 원"이 없다.
  - 용어집 파일의 키·값이 비어 있지 않다.
- [ ] **Step 2:** 실패를 확인하고 구현한다. `MachineTranslation`은 각 문구의 `detect_lang`으로 원문 언어를 묶어 배치를 나눈다(한 배치에는 한 원문 언어만).
- [ ] **Step 3:** `pytest tests/agents/test_translator.py tests/console/test_translate.py`가 통과하는지 확인한다.
- [ ] **Step 4:** 커밋한다(`feat(translator): take source and target languages with glossaries`).

### Task 16: 사전 번역 — 대상 언어, 문서 모양, 허용 경로, 심사역 채팅

**Files:**
- Modify:
  - `src/agents/pretranslate.py`
  - `src/orchestrator/function_app.py`(`LEASE_GENERATION`을 2 → 3으로), `src/orchestrator/journey/pretranslate.py`(`TRANSLATION_TARGETS`)
  - `src/console/adapters.py`(저장 번역 읽기)
  - `src/console/officer_chat.py`, `src/agents/officer_chat.py`
  - `infra/resources.bicep`(Functions 설정 `TRANSLATION_TARGETS=ko`)
- Test: `tests/agents/test_pretranslate.py`, `tests/orchestrator/test_pretranslate*.py`, `tests/console/test_pretranslate_coverage.py`, `tests/console/test_officer_chat.py`

**Interfaces:**
- Produces:
  - `translation_id(masked: str, lang: str) -> str` = `sha256(f"{lang}\n{masked}")`.
  - `translation_doc(owner, source, masked, lang, text, model, at) -> dict`. 키는 Global Constraints의 문서 모양을 따른다.
  - `extract(source, doc, target) -> list[str]`: 허용 경로의 문자열 중 `needs_translation(text, target)`인 것.
  - `ALLOWLIST["loans"]`(또는 `alerts`, 실제 저장 위치에 맞춰)에 `why_now`, `outlook`, `adjust_reason` 경로를 더한다.
  - 저장소 `for_owner(owner, lang) -> dict[id, text]`.
  - 심사역 채팅: 모델 payload의 `answer_language`는 항상 `"en"`이다. 콘솔이 응답을 그릴 때 라벨은 `_()`, 인용 근거 문구는 `|mt` 경로로 보인다.

- [ ] **Step 1:** 테스트를 쓴다.
  - 영어 USD 의견 문서에서 `extract(..., "ko")`가 요약·claim을 뽑는다.
  - `translation_doc`에 `lang`·`text`가 있고 `en` 키가 없다.
  - 같은 문구도 `ko`·`ja` id가 다르다.
  - 커버리지 테스트가 `why_now`·`outlook`·`adjust_reason`을 요구한다.
  - 한국어 화면의 채팅 응답에 한국어 라벨과 `data-mt`(또는 저장 번역 `mt-done`)가 있다.
  - 모델 payload의 `answer_language`는 `"en"`이다.
- [ ] **Step 2:** 실패를 확인하고 구현한다.
- [ ] **Step 3:** 전체 `pytest`가 통과하는지 확인한다.
- [ ] **Step 4:** `docs/AGENTS.md`의 "영문 화면 번역" 절을 "다국어 데이터 번역"으로 바꾼다. 문서 모양, 대상 언어, 리스 세대 3을 반영한다.
- [ ] **Step 5:** 커밋하고 PR 4를 올린다(`feat(i18n): pretranslate English records into target languages`).

### Task 17: KRW 삭제 명령

**Files:**
- Create: `src/ops/purge_krw.py`, `tests/ops/test_purge_krw.py`

**Interfaces:**
- Produces: `python -m ops.purge_krw --dry-run|--execute`
  - 관리 ID(`DefaultAzureCredential`, `AZURE_CLIENT_ID`)로 Cosmos(`COSMOS_ENDPOINT`, DB `lending`)와 Blob(`STORAGE_ACCOUNT_URL`)에 접속한다.
  - 출력은 JSON 한 줄이다: `{container: {"krw": n, "usd": n, "unknown": n, "deleted": n}}`.
- 판별 규칙(모듈 안에 자체적으로 둔다. 지운 `portfolio_sql(legacy=True)`의 사본이다):
  - `applications`·`loans`·`grievances`·`consents`: `USD_V1`의 필드가 하나도 없으면 KRW, 모두 같으면 USD, 그 밖은 unknown.
  - `alerts`: 같은 규칙이다. `id`가 `cap-`로 시작하면 항상 unknown(남긴다).
  - `classifications`: 적요(`description`)에 한글이 있으면 KRW, 아니면 USD.
  - `deletion_proofs`: KRW로 지운 동의의 `consent_id`면 KRW, 아니면 USD.
  - `translations`: 모두 삭제(설계 §5.3).
  - Blob: KRW 동의 `consent_id`의 `consent-<id>` 컨테이너를 삭제한다.
  - `leases`, `enterprise_memory` DB: 건드리지 않는다.
  - 어떤 컨테이너든 USD로 판별된 문서가 삭제 대상에 들어가면 그 컨테이너 처리를 멈추고 종료 코드 2를 낸다.

- [ ] **Step 1:** 테스트를 쓴다(메모리 가짜 Cosmos·Blob).
  - KRW·USD·cap 문서가 섞인 입력에서 dry-run 수가 맞다.
  - execute 뒤 USD·cap 문서가 남는다.
  - 판별 규칙을 망가뜨린 경우(USD가 대상에 포함) 종료 코드 2다.
  - Blob은 KRW 동의 컨테이너만 지운다.
- [ ] **Step 2:** 실패를 확인하고 구현한다. 지원 SDK는 이미 의존성에 있는 `azure-cosmos`, `azure-storage-blob`이다.
- [ ] **Step 3:** `pytest tests/ops/test_purge_krw.py`가 통과하는지 확인한다.
- [ ] **Step 4:** 커밋하고 PR 5를 올린다(`feat(ops): add one-off KRW purge command`).

### Task 18: 운영 — 중단, 삭제

PR 1~5가 모두 병합된 `main` 기준이다. 사용자는 30~60분 중단을 승인했다.

- [ ] **Step 1:** 런북 `docs/runbook/krw-purge.md`를 쓴다. 순서, 명령, 확인 기준, 되돌릴 수 없음을 적는다.
- [ ] **Step 2:** 삭제 명령이 들어간 ops 이미지를 빌드해 ACR에 올린다. VNet 안의 일회성 Container Apps Job을 만든다.
  - Job은 기존 Container Apps 환경을 쓰고, 관리 ID를 붙인다.
  - 필요한 권한: Cosmos 데이터 평면 기여자(`lending` DB 범위), Storage Blob 데이터 기여자.
  - 권한 부여는 기존 ID에 범위를 좁혀 주거나 Job 전용 ID를 만든다. 공용 접근과 키는 켜지 않는다.
- [ ] **Step 3:** 오케스트레이터 Functions 앱을 멈춘다(변경 피드 트리거 포함). Durable 작업 허브에서 KRW 기록의 실행 중·대기 인스턴스를 종료하고 지운다(인스턴스 입력에 `requested_amount_krw` 또는 USD 필드 없음).
- [ ] **Step 4:** `--dry-run`을 실행해 결과를 사용자에게 보고한다. `usd` 수는 미리 기록해 둔다. unknown 문서 종류가 cap 외에 있으면 멈추고 묻는다.
- [ ] **Step 5:** `--execute`를 실행한다. 다시 `--dry-run`을 돌려 KRW 0건, USD 수 불변을 확인한다.

### Task 19: 운영 — 배포와 확인

- [ ] **Step 1:** 콘솔, 오케스트레이터, 모의 API, 정책, 평가, opsjob 이미지를 빌드·배포한다(기존 배포 절차). `TRANSLATION_TARGETS=ko` 설정을 반영한다.
- [ ] **Step 2:** Functions 앱을 다시 시작한다. 리스 세대 3의 변경 피드가 최근 7일 USD 문서를 다시 읽어 `ko` 번역을 저장하는지 Application Insights 로그(소스·owner·개수·결과)로 확인한다.
- [ ] **Step 3:** 콘솔을 둘러본다(영어, 한국어).
  - 대상: 목록, 신청 상세, 대출, 경보, 이의, 차주, 운영, 심사역 채팅.
  - 한국어 화면에서 에이전트 의견이 기계 번역(점선 밑줄)이고, 차주 문구는 영어 원문에 한국어 참고가 붙는다.
  - `/legacy`는 404다.
  - USD 신규 신청(장면 하나)이 끝까지 처리된다.
- [ ] **Step 4:** 삭제 Job과 임시 권한을 지운다.

### Task 20: Azure 평가 실행

- [ ] **Step 1:** 평가 Job으로 `classify`, `underwriting`, `early_warning`, `safety`를 suite별로 따로 실행한다. 예산 한도는 기존 값을 쓴다.
- [ ] **Step 2:** 보고서를 `eval/reports/<job>/`에 받아 커밋한다.
- [ ] **Step 3:** 수치가 과거 KRW 보고서보다 크게 나쁘면(같은 개념 지표 기준 10%p 이상 하락) 사용자에게 보고한다. 프롬프트는 바뀌지 않았으므로 원인은 데이터셋 차이로 설명한다.

### Task 21: 문서와 ADR

**Files:**
- Modify: `docs/AGENTS.md`(평가 인용 수치), `docs/architecture.md`, `docs/limitations.md`, `docs/business-case.md`, `docs/agents.md`, `docs/runbook/usd-cutover.md`
- Create: `docs/adr/ADR-0NN-usd-only-english-i18n.md`(다음 번호)

- [ ] **Step 1:** KRW 아카이브 서술을 "삭제됨(2026-11-29)"으로 바꾼다. 평가 인용은 새 보고서로 갱신하고, 과거 수치는 "KRW 기준(이력)"으로 표시한다.
- [ ] **Step 2:** ADR을 쓴다. 맥락, 결정(USD 단일 상품, 영어 원문, A안 i18n, 백업 없는 삭제), 결과, 검토한 대안(B·C안)을 담는다.
- [ ] **Step 3:** `python -m pytest -q -p no:cacheprovider tests/docs`가 통과하는지 확인한다.
- [ ] **Step 4:** 커밋하고 PR을 올린다(`docs: record USD-only product and English-source i18n`).
