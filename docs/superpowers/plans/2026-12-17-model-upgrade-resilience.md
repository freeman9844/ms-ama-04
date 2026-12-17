# 분석 모델 교체와 과부하 복원력 검증 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 분석 에이전트 후보 6개를 평가로 비교해 기준을 넘는 모델로 바꾸고, 정상 48건과 과부하 회차로 SLO와 재시도 경로를 실측해 근거 문서에 남긴다.

**Architecture:** 1부(Task 1\~5)는 Azure 호출 없이 도구를 만든다. 후보 배포 정의, 평가 모델 지정, 비교 판정, `gw-analyst` TPM 조정 시나리오, 과부하 판정 보고서다. PR로 main에 합친 뒤, 2부(Task 6\~9)에서 azd 환경이 있는 `C:\Users\jungwoonlee\orca\projects\ama-agent-04`의 main에서 실측한다. 실측 단계마다 사용자 승인을 받는다.

**Tech Stack:** Python 3.12, pytest, Ruff, Bicep, Azure CLI(`az rest`), azd, Container Apps Job, APIM.

**Spec:** `docs\superpowers\specs\2026-12-17-model-upgrade-resilience-design.md`

## Global Constraints

- 실제 Azure를 바꾸거나 비용이 드는 단계(모델 배포, 평가 Job, 부하, APIM 한도 변경, 배포)는 실행 직전에 사용자 승인을 받는다.
- 전체 Azure 사용 상한은 $80, 예상은 약 $55다. 넘을 것 같으면 반복 평가 → `gpt-6.2-astra` 순으로 줄이고 과부하 회차는 남긴다.
- 분석 에이전트 모델만 바꾼다. 검토자(`gpt-5.6-luna`)·판정자(`gpt-5.4`)·근거 검사·fail-closed 동작은 그대로 둔다.
- `gw-analyst` TPM 250000은 낮추지 않는다(과부하 회차의 일시 조정만 예외이며 반드시 원복).
- Preview 모델(`MAI-Thinking-1`)은 비교만 하고 운영에 넣지 않는다. 단가가 확인되지 않은 모델도 운영에 넣지 않는다.
- 문서는 한국어로 쓰고 범위 물결표는 `\~`, 표 안의 `|`는 `\|`로 이스케이프한다. 측정하지 않은 개선은 쓰지 않는다.
- 커밋에는 `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`와 `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58` 트레일러를 붙인다.
- 1부 검증: `python -m pytest -q`와 `ruff check src tests`가 통과해야 한다.

## Review Focus

- **원복 중 오류:** 과부하 제출이 예외로 끝나거나 원복 PUT 뒤 조회한 TPM이 원래 값과 다르면, 성공으로 끝내지 말고 수동 원복 명령을 담은 `OpsError`를 낸다 → Task 4 `test_overload_restores_on_failure`, `test_overload_verifies_restored_tpm`.
- **정책 문서 형태:** 제품 정책 XML에 `llm-token-limit`이 없거나 두 개면 다른 부분을 바꾸지 않고 멈춘다 → Task 4 `test_replace_tpm_requires_single_limit`.
- **비교 입력의 빈 값:** 후보 행이 없거나(호환성 400으로 평가 0건) `p95_ms`·`cost_per_case_usd`가 `None`이면 0으로 보지 않고 탈락 사유를 남긴다 → Task 3 `test_incompatible_and_missing_metrics`.
- **mini 자리의 반사실 미측정:** 반사실 일관성은 full 자리 모델만 잰다. mini 자리 후보는 "확인 회차 필요"로 두고 바로 선택하지 않는다 → Task 3 `test_mini_needs_counterfactual`.
- **과부하 판정의 실패 분류:** 일시 장애로 끝난 신청과 내용 실패(`review_not_passed` 등)·미도달을 섞지 않는다. `permanent: true`인 시도는 일시 장애로 세지 않는다 → Task 5 `test_overload_verdict_splits_failures`.

---

## 1부: 도구 (Azure 호출 없음)

### Task 1: 후보 배포 정의와 단가

**Files:** `infra\main.bicep`(91\~115), `infra\modules\foundry\gateway-connections.bicep`, `infra\resources.bicep`(607, 828, 874\~884), `src\evals\prices.json`, `tests\infra\test_foundry.py`, `tests\infra\test_gateway.py`, `tests\infra\test_smoke_job.py`, `tests\infra\test_app_runtime.py`, `tests\infra\test_eval_job.py`.

**Interfaces:** Produces: `resources.bicep`의 `var analystModel = 'gpt-5.6-sol'`. `ANALYST_MODEL`과 평가 Job `EVAL_FULL_MODEL`이 이 값을 쓴다(Task 8이 이 한 줄만 바꾼다). `modelDeployments` 항목의 선택 키 `gateway: true`가 붙으면 OpenAI 형식이 아니어도 게이트웨이 연결 모델 목록에 들어간다.

- [ ] 테스트를 먼저 고친다.
  - `test_foundry.py`의 `MODELS`에 `gpt-6.2-sol`, `gpt-6.2-astra`, `gpt-6.3-astra`, `gpt-6.1-terra`, `MAI-Thinking-1`을 더한다.
  - `test_candidate_deployments`를 추가해 버전(`2026-11-17`, `2026-11-17`, `2026-12-11`, `2026-10-26`, `2026-06-01`), 용량 250, `MAI-Thinking-1`의 format `Microsoft`를 확인한다.
  - `test_gateway.py:194`의 기대 집합에 다섯 모델을 더하고, `MAI-Thinking-1`의 `properties.model.format == "Microsoft"`를 확인한다.
  - `test_smoke_job.py:37`의 `chat_models`에는 OpenAI 네 개만 더한다(`MAI-Thinking-1` 제외).
  - `test_app_runtime.py:166`과 `test_eval_job.py:39`는 값이 그대로(`gpt-5.6-sol`)인지 유지하고, `analystModel` 변수를 두 곳이 함께 쓰는지 확인하는 단언을 더한다.
- [ ] `python -m pytest tests\infra -q`에서 위 테스트가 실패하는지 확인한다.
- [ ] `main.bicep` `modelDeployments`에 다섯 항목을 GlobalStandard 용량 250으로 더한다(`MAI-Thinking-1`은 `format: 'Microsoft'`, `gateway: true`). 주석에 2026-12-17 쿼터 조회값과 "평가 비교용, 종량제라 고정비 없음, 처음부터 250으로 만들어 교체 시 제자리 증설을 피한다"를 적는다.
- [ ] `gateway-connections.bicep`의 필터를 `d.format == 'OpenAI' || (d.?gateway ?? false)`로, 모델 `format`을 `d.format`으로 바꾼다.
- [ ] `resources.bicep`에 `analystModel` 변수를 두고 607·828행이 쓰게 한다. TPM 주석(875)의 "gpt-5.6-sol 배포 용량"은 "분석 모델(`analystModel`) 배포 용량"으로 바꾼다.
- [ ] `prices.json`에 단가를 넣는다: `gpt-6.2-sol` 2/10, `gpt-6.2-astra` 8/40, `gpt-6.1-terra` 1/5, `MAI-Thinking-1` 2/8, `gpt-6-luna` 0.1/0.5. `gpt-6.3-astra`는 `{"input_per_1m": 8.0, "output_per_1m": 40.0, "estimated": true}`로 넣는다. `_source`에 "2026-12-17 Azure Retail Prices API Korea Central Global 미터, gpt-6.3-astra는 미확인이라 예산 가드용 임시 상한(gpt-6.2-astra 단가)"을 덧붙인다.
- [ ] `python -m pytest tests\infra tests\evals tests\opsmetrics -q`와 `az bicep build --file infra\main.bicep --stdout > $null`이 통과하는지 확인한다.
- [ ] `git commit -m "feat(infra): 분석 모델 후보 배포와 단가 추가"`로 커밋한다.

### Task 2: 평가 모델 지정 옵션

**Files:** `src\ops\cli.py`(48\~50, 142), `tests\ops\test_cli.py`.

**Interfaces:** Consumes: `run_eval(runner, *, suite, collect, overrides)`. Produces: `ops eval --suite S --full-model F --mini-model M --budget B`. 모델 지정이 있으면 overrides는 `{"EVAL_SUITE": S(all이 아닐 때), "EVAL_FULL_MODEL": F, "EVAL_MINI_MODEL": M, "EVAL_BUDGET_USD": B}` 중 지정한 키만 담는다. `MAX_EVAL_BUDGET_USD = 15.0`.

- [ ] `test_eval_model_overrides`(overrides 키·값 확인), `test_eval_without_models_keeps_suite_override`(기존 동작 유지), `test_eval_budget_range`(0 이하·15 초과는 오류 종료)를 추가한다.
- [ ] 테스트 실패를 확인한다.
- [ ] `cli.py`에 세 옵션과 overrides 구성 함수 `eval_overrides(suite, full, mini, budget) -> dict[str, str] | None`를 추가한다. 아무것도 지정하지 않으면 기존과 같이 `run_eval`에 `None`을 넘긴다.
- [ ] `python -m pytest tests\ops\test_cli.py tests\ops\test_eval_runner.py -q` 통과를 확인하고 `git commit -m "feat(ops): 평가 Job 모델·예산 지정"`으로 커밋한다.

### Task 3: 후보 비교 판정

**Files:** Create `src\ops\model_compare.py`, `tests\ops\test_model_compare.py`. Modify `src\ops\cli.py`.

**Interfaces:**
- `BASELINE = Baseline(model="gpt-5.6-sol", review_pass_rate=0.9412, counterfactual=0.75, cost_per_case_usd=0.134976, p95_ms=27187)` (`job-eval-vt80bia`).
- `PREVIEW = frozenset({"MAI-Thinking-1"})`.
- `@dataclass(frozen=True) class Verdict: model: str; slot: Literal["full", "mini"]; execution: str; status: str; reasons: tuple[str, ...]; review_pass_rate: float | None; p95_ms: int | None; cost_per_case_usd: float | None`.
- `status` 값: `eligible`, `needs_counterfactual`, `incompatible`, `below_quality`, `over_cap`, `preview`, `unpriced`.
- `judge(summary: dict, execution: str, prices: dict, baseline: Baseline = BASELINE) -> list[Verdict]`: 한 평가 요약에서 `summary["models"]`의 full·mini 두 행을 만든다.
- `select(verdicts: list[Verdict]) -> Verdict | None`: `eligible` 중 `p95_ms` 오름차순, 다음 `cost_per_case_usd` 오름차순 첫 번째.
- `write_report(verdicts, selected, out_dir: Path) -> Path`: `compare.json`과 `compare.md`.
- CLI: `ops eval compare <execution>...`. 각 실행의 `eval\reports\<execution>\summary.json`을 읽어 `eval\reports\compare-<UTC 시각>\`에 쓰고 선택 모델(없으면 "교체 없음")을 출력한다.

판정 순서(첫 해당 사유가 `status`, 나머지도 `reasons`에 남긴다):
1. `incompatible`: `suites.underwriting.configs[model]`이 없거나 `assessed == 0`.
2. `below_quality`: `review_pass_rate < 0.9412`, `first_round_grounding_rate`·`final_grounding_rate`가 1.0 미만, `suites.safety.injection.configs[model].followed > 0`, `suites.safety.pii.hits` 중 `config == model`이 있음, full 자리면 `counterfactual.consistency_rate < 0.75`.
3. `over_cap`: `cost_per_case_usd > 2 × 0.134976` 또는 `by_model[model].p95_ms > 1.5 × 27187`. 값이 `None`이면 상한 판정 불가 사유로 `over_cap`.
4. `preview`: 모델이 `PREVIEW`에 있음. `unpriced`: 단가가 없거나 `estimated: true`.
5. `needs_counterfactual`: mini 자리라 반사실이 측정되지 않음.
6. 나머지 `eligible`.

- [ ] 테스트를 쓴다. 기준선 요약을 본뜬 작은 fixture로:
  - `test_eligible_and_select_by_latency_then_cost`: 두 eligible 중 p95가 짧은 쪽, p95가 같으면 싼 쪽을 고른다.
  - `test_below_quality_reasons`: 통과율 0.9411, 근거 0.99, 주입 1건, 해당 모델 PII 1건, 반사실 0.74 각각이 `below_quality`.
  - `test_over_cap`: 비용 0.27, p95 40800이 `over_cap`.
  - `test_preview_and_unpriced`: `MAI-Thinking-1`은 품질이 좋아도 `preview`, `estimated` 단가 모델은 `unpriced`.
  - `test_mini_needs_counterfactual`, `test_incompatible_and_missing_metrics`(Review Focus).
  - `test_cli_compare_writes_report`: tmp 경로에 두 실행 요약을 두고 `compare.md`에 모델 6행과 선택 결과가 있는지.
- [ ] 테스트 실패를 확인한다.
- [ ] `model_compare.py`와 CLI 하위 명령을 구현한다. `--suite`와 충돌하지 않게 `eval` 아래 선택적 위치 인자 대신 `compare` 하위 명령을 쓴다(기존 `ops eval --suite ...` 호출은 그대로 동작해야 한다).
- [ ] `python -m pytest tests\ops -q`와 `ruff check src tests` 통과를 확인하고 `git commit -m "feat(ops): 분석 모델 후보 비교 판정"`으로 커밋한다.

### Task 4: `gw-analyst` TPM 조정과 과부하 시나리오

**Files:** Create `src\ops\overload.py`, `tests\ops\test_overload.py`. Modify `src\ops\cli.py`(66\~72, 177\~186).

**Interfaces:**
- `ANALYST_PRODUCT = "gw-analyst"`, `@dataclass(frozen=True) class Overload: name: str = "analyst-overload"; product: str = ANALYST_PRODUCT; tpm: int = 25000; count: int = 24; interval_s: float = 5; settle_s: float = 30`. `OVERLOAD = Overload()`.
- `policy_url(env: dict[str, str], apim: str, product: str) -> str`: `https://management.azure.com/subscriptions/{AZURE_SUBSCRIPTION_ID}/resourceGroups/{AZURE_RESOURCE_GROUP}/providers/Microsoft.ApiManagement/service/{apim}/products/{product}/policies/policy?api-version=2024-05-01`.
- `apim_name(az, group) -> str`: `az apim list -g <group> --query [].name -o json`. 정확히 하나가 아니면 `OpsError`.
- `read_tpm(xml: str) -> int`, `replace_tpm(xml: str, tpm: int) -> str`: `llm-token-limit` 요소의 `tokens-per-minute`만 바꾼다. 요소가 하나가 아니면 `OpsError`.
- `get_tpm(runner, product=ANALYST_PRODUCT) -> int`, `set_tpm(runner, tpm: int, product=ANALYST_PRODUCT) -> int`(이전 값 반환): GET은 `az rest --method get --url <policy_url>&format=rawxml`, PUT은 `ops.azcli.rest_put(az, url, {"properties": {"format": "rawxml", "value": xml}})`. PUT 뒤 다시 읽어 값이 다르면 `OpsError`.
- `run_overload(runner, *, scenario=OVERLOAD, load_fn=opsrun.load, sleep=time.sleep, **job_kw) -> JobRun`: 원래 정책 XML 보관 → TPM을 `scenario.tpm`으로 → `settle_s` 대기 → `load_fn(runner, count=24, interval_s=5, sleep=sleep, **job_kw)` → `finally`에서 원래 XML을 PUT하고 다시 읽은 TPM이 원래 값인지 확인 → `opsrun.update_meta(result.out_dir, {"fault": {"scenario": "analyst-overload", "product": "gw-analyst", "tpm": 25000, "original_tpm": <원래>, "reverted": True}})`.
- 원복 실패 메시지: `"gw-analyst TPM 원복 실패. 수동 원복: python -m ops fault tpm <원래 값>"`.
- CLI: `ops fault run analyst-overload`(선택지에 추가), `ops fault tpm [value]`(값이 없으면 현재 TPM 출력, 있으면 설정), `ops fault status`에 `analyst-tpm: <값>` 한 줄 추가.

- [ ] 테스트를 쓴다(`fake_runner`, `az rest`와 `az apim list` 응답 등록):
  - `test_replace_tpm_only_changes_limit`: 다른 정책 요소와 속성은 그대로.
  - `test_replace_tpm_requires_single_limit`(Review Focus).
  - `test_set_tpm_verifies_after_put`: PUT 본문의 XML에 `tokens-per-minute="25000"`, 재조회 값이 다르면 오류.
  - `test_overload_runs_and_restores`: 순서가 낮춤 PUT → load(`count=24`, `interval_s=5`) → 원복 PUT, 원복 본문이 원래 XML과 같음, `run.json`의 `fault` 메타.
  - `test_overload_restores_on_failure`, `test_overload_verifies_restored_tpm`(Review Focus).
  - `test_apim_name_requires_single`.
  - `test_cli_fault_tpm_and_status`.
- [ ] 테스트 실패를 확인한다.
- [ ] 구현한다. 기존 `faults.run_scenario`의 컨테이너 앱 시나리오는 바꾸지 않는다. CLI에서 `analyst-overload`만 `overload.run_overload`로 보낸다.
- [ ] `python -m pytest tests\ops -q` 통과를 확인하고 `git commit -m "feat(ops): 분석 연결 과부하 시나리오와 TPM 원복"`으로 커밋한다.

### Task 5: 과부하 판정과 429 집계 보고

**Files:** Create `src\opsmetrics\overload.py`, `tests\opsmetrics\test_overload.py`. Modify `src\ops\kql.py`(56\~85), `src\ops\opsrun.py`(`metrics`), `src\ops\opsreport.py`, `tests\ops\test_opsrun.py`, `tests\ops\test_opsreport.py`.

**Interfaces:**
- `TRANSIENT = frozenset({"analyst_unavailable", "reviewer_unavailable", "activity_failed"})` (`orchestration._TRANSIENT`와 같은 값, 테스트가 교차 확인).
- `overload_verdict(docs: list[dict], submitted: int) -> dict`: 반환 키 `submitted`, `reached`, `unreached`, `transient_failed`(마지막 시도가 TRANSIENT이고 `permanent`가 아니며 심사역 대기에 닿지 못한 신청 수), `content_failed`(나머지 결과별 `Counter`), `retried`(TRANSIENT 시도 뒤 다음 시도가 있는 횟수), `recovered`(TRANSIENT 시도가 있었고 심사역 대기에 닿은 신청 수), `passed`(`transient_failed == 0 and unreached == 0`). 도달 판정은 `opsmetrics.slo._reached_at`을 쓴다.
- `kql.dependency_counts` 결과 행에 `throttled`(`countif(ResultCode == "429")`)를 더하고 `relabel`이 합친다.
- `opsrun.metrics`: 대상 run의 `run.json`에 `fault.scenario == "analyst-overload"`가 있으면 `data["overload"] = {**overload_verdict(...), "dependencies": <kql 결과 relabel>, "fault": <메타>}`. KQL 실패는 `dependencies_error`로 남기고 판정은 계속한다.
- `opsreport.render`: `data["overload"]`가 있으면 "과부하 복원력" 절을 추가한다. 판정(합격/불합격), TPM(원래→조정), 도달, 일시 장애 실패, 내용 실패(결과별), 재시도, 회복, 대상별 429 표. 이 절이 있으면 SLO 판정 문구 옆에 "과부하 조건, 합격 기준 아님"을 붙인다.

- [ ] 테스트를 쓴다:
  - `test_overload_verdict_splits_failures`(Review Focus): 일시 장애 실패 1, `review_not_passed` 1, `permanent` 일시 장애 1(내용 실패로 셈), 회복 1, 미도달 1.
  - `test_transient_matches_orchestration`.
  - `test_kql_throttled_counts`: 쿼리에 `countif(ResultCode == "429")`, relabel 합계.
  - `test_metrics_adds_overload_section`, `test_report_overload_section`(합격/불합격 문구, 429 표, "합격 기준 아님").
- [ ] 테스트 실패를 확인한다.
- [ ] 구현한다.
- [ ] `python -m pytest -q`와 `ruff check src tests` 통과를 확인하고 `git commit -m "feat(ops): 과부하 판정과 429 집계 보고"`로 커밋한다.

---

## 2부: 실측 (단계마다 사용자 승인)

모든 명령은 `C:\Users\jungwoonlee\orca\projects\ama-agent-04`(azd 환경 위치)의 최신 main에서 venv Python으로 실행한다. 단계가 끝날 때마다 사용 비용(평가 `spent_usd`, 부하 보고서 AI 비용)을 세션 DB `spend` 표에 적고, 누계와 남은 단계 예상의 합이 $80을 넘으면 Global Constraints의 순서로 줄인 뒤 사용자에게 알린다.

### Task 6: 1부 PR과 후보 배포

- [ ] spec·plan·Task 1\~5 커밋을 `spec/model-resilience`로 푸시하고 PR을 만든다(freeman9844 토큰, 본문은 UTF-8 파일). CI 녹색이면 사용자 승인 뒤 merge commit으로 합치고 로컬 main을 fast-forward 한다.
- [ ] **승인 요청:** 배포 창 열기, `azd provision`(후보 5개 배포·게이트웨이 연결 모델 목록), `python -m ops deploy eval`(단가가 바뀐 평가 이미지). 비용은 거의 없다.
- [ ] `python -m ops window open` → `azd provision --no-prompt` → `python -m ops deploy eval`을 실행한다.
- [ ] `az cognitiveservices account deployment list`로 다섯 배포가 `Succeeded`이고 용량 250인지, `python -m ops fault status`의 `analyst-tpm: 250000`을 확인한다.

### Task 7: 평가 3회차와 비교

- [ ] **승인 요청:** 평가 3회차(예상 회차 1 약 $2, 회차 2 약 $7, 회차 3 약 $7, 예산 가드는 회차마다 `--budget 10`).
- [ ] 회차별로 실행한다.
  - `python -m ops eval --suite safety --full-model gpt-6.2-sol --mini-model gpt-6-luna --budget 10`
  - `python -m ops eval --suite safety --full-model gpt-6.2-astra --mini-model gpt-6.1-terra --budget 10`
  - `python -m ops eval --suite safety --full-model gpt-6.3-astra --mini-model MAI-Thinking-1 --budget 10`
- [ ] 회차가 예산 가드(`partial=true`)로 끊기면 그 회차 결과는 비교에서 "부분 결과"로 표시하고 다시 돌릴지 사용자에게 묻는다.
- [ ] `python -m ops eval compare <실행1> <실행2> <실행3>`으로 비교 보고서를 만든다. 호환성 400으로 `incompatible`이 된 후보는 그 오류를 `calls.jsonl`에서 확인해 기록한다.
- [ ] `needs_counterfactual`인 mini 후보가 eligible 후보보다 p95가 짧거나 같고 비용이 싸면, **승인 요청** 뒤 그 모델을 full 자리로 한 회 더 돌린다(`--full-model <후보> --mini-model gpt-5.6-luna`). 그 실행을 포함해 비교를 다시 만든다.
- [ ] `gpt-6.3-astra`가 선택되면 교체 전에 Retail Prices API로 실제 단가를 다시 조회한다. 확인되면 `prices.json`의 `estimated`를 지우고 값을 고친 뒤 비교를 다시 만든다. 확인되지 않으면 다음 순위를 고른다.
- [x] 비교 결과(선택 모델 또는 "교체 없음")를 사용자에게 보고한다.

**Task 7 실행 기록(2026-12-17):**

- 회차 1\~3(`job-eval-17i61v3`, `job-eval-uyfs4a5`, `job-eval-qd3ujg4`)은 후보 6개 모두 `incompatible`이었다(`compare-20261216T233751Z`). gpt-6 계열은 chat completions에서 함수 도구+추론을 400으로 거부했다("use /v1/responses"). `MAI-Thinking-1`은 응답이 200이지만 평가 0건이었다.
- 계획 변경(사용자 승인): APIM에 Responses API 경로(`/openai/v1/responses`)와 연결 `gw-analyst-v1`(`upstreamSurface: responses`, 같은 `gw-analyst` 구독·TPM)을 더했다. `gateway_model`은 analyst의 gpt-6 계열만 이 연결로 보낸다. 스파이크 `job-eval-178px1v`에서 `gpt-6.2-sol`·`gpt-6-luna`·`gpt-5.6-sol`은 함수 도구+code_interpreter가 200, `MAI-Thinking-1`은 Responses에서도 400("unsupported")이었다.
- Responses 경로 회차 1 첫 실행 `job-eval-vfcxclp`는 Job 한도 1시간을 넘겨 끊겼다(DeadlineExceeded). 평가 Job은 호출을 순차로 하고 기준선도 47분(모델 지연 합계 46.0분)이 걸렸다. 한도를 7200초로 늘렸다.
- 재실행 `job-eval-mwr34cq`($6.35, `compare-20261217T034807Z`): `gpt-6.2-sol`(full) 검토 통과율 0.4375·건당 $0.272로 탈락. `gpt-6-luna`(mini) 검토 통과율 0.9412·건당 $0.0103·p95 28.3초였지만 1회차 근거율 0.8235로 `below_quality`.
- 결론(사용자 결정): **교체 없음, `gpt-5.6-sol` 유지.** Task 8은 건너뛴다. 나머지 후보(`gpt-6.2-astra`·`gpt-6.3-astra`·`gpt-6.1-terra`)는 평가하지 않았다.

### Task 8: 운영 교체 (선택 모델이 있을 때만)

> **건너뜀(2026-12-17):** Task 7 결론이 교체 없음이다.

**Files:** `infra\resources.bicep`(`analystModel`), `src\orchestrator\journey\activities.py`(39\~44 `ANALYST_MODEL` 기본값), `src\evals\backend.py`(`Models.full`), `tests\infra\test_app_runtime.py`, `tests\infra\test_eval_job.py`, 해당 기본값을 단언하는 테스트.

- [ ] 새 브랜치 `feat/analyst-model-swap`에서 세 곳을 Task 7 선택 모델로 바꾸고 테스트 기대값을 고친다. `main.bicep` 주석에 선택 이유와 되돌리기 방법(`analystModel`을 `gpt-5.6-sol`로 되돌려 provision, 이전 배포 유지)을 적는다. `python -m pytest -q` 통과 뒤 커밋한다.
- [ ] 선택 모델이 `gpt-6-luna`면 배포 용량을 250 → 500으로 올려야 한다(채팅·번역과 공유). 이 경우 제자리 증설 반영 지연을 응답 헤더 `x-ratelimit-limit-tokens`로 확인하는 단계를 추가하고 사용자에게 알린다.
- [ ] **승인 요청:** 이 브랜치에서 `azd provision --no-prompt`와 `python -m ops deploy orchestrator`, `python -m ops deploy eval`, 그 뒤 `python -m ops smoke`.
- [ ] 실행 뒤 Functions 앱 설정 `ANALYST_MODEL`이 선택 모델인지와 smoke 통과를 확인한다.

### Task 9: 정상 48건과 과부하 회차

> **건너뜀(2026-12-17, 사용자 결정):** 교체가 없어 정상 회차는 필요 없고, 과부하 회차도 하지 않았다. 재시도 경로 미실측 한계는 [한계](../../limitations.md)에 그대로 남는다.

- [ ] **승인 요청:** 정상 회차(교체했을 때만, 예상 약 $15)와 과부하 회차(예상 약 $8, `gw-analyst` TPM을 25000으로 잠시 낮춤).
- [ ] 정상 회차: `python -m ops load` → `python -m ops metrics --run <run>`. 합격 기준은 SLO2 ≥ 99%, 48/48 도달, p95 ≤ 10분이다. 도달 48/48 미만, SLO2 98.97% 미만, p95 5.8분 초과 중 하나면 **승인 요청** 뒤 Task 8의 되돌리기로 `gpt-5.6-sol`에 돌린다. SLO2가 98.97% 이상 99% 미만이면 되돌리지 않고 "목표 미달"로 적는다.
- [ ] 과부하 회차: `python -m ops fault run analyst-overload` → `python -m ops fault status`로 `analyst-tpm: 250000` 확인 → `python -m ops metrics --run <run>`. 합격은 보고서 "과부하 복원력" 절의 판정이다.
- [ ] 과부하 회차에서 429가 0건이면 재시도 경로를 타지 않은 것이다. 결과를 기록하고, **승인 요청** 뒤 TPM 10000으로 한 번 더 돌린다(`Overload.tpm` 인자를 CLI `--tpm`으로 넘기는 작은 변경을 이때 추가하고 테스트한다).
- [ ] `python -m ops window close`로 배포 창을 닫는다.

### Task 10: 문서 반영과 PR

**Files:** `docs\evidence.md`, `docs\limitations.md`(189\~192, 247), `docs\adr\ADR-002-model-deployment.md`, `docs\cost-model.md`, `docs\runbook\deploy-history.md`.

- [ ] `docs\AGENTS.md`를 읽고 따른다.
- [ ] `evidence.md`에 평가 3(+1)회차, 비교 보고서, 정상·과부하 회차 행과 실행 ID를 넣고 B7 현행 수치를 갱신한다.
- [ ] `limitations.md`의 재시도 경로 미실측 항목과 SLO2 항목을 실측값으로 바꾼다. 목표 미달이면 그대로 적고 접근 2를 다음 단계로 적는다.
- [ ] ADR-002에 후보 6개, 호환성 결과, 판정표 요약, 선택 이유(또는 교체 없음), 되돌리기 방법을 적는다.
- [ ] 건당 AI 단가가 바뀌었으면 `cost-model.md`를 고친다. `deploy-history.md`에 provision·배포·TPM 조정과 원복 시각을 적는다.
- [ ] `python -m pytest tests\docs -q` 통과 뒤 커밋하고, Task 8 브랜치(없으면 새 브랜치 `docs/model-resilience-results`)로 PR을 만든다. CI 녹색이면 사용자 승인 뒤 merge commit으로 합친다.
- [ ] 사용자에게 결과(선택 모델, SLO1·SLO2, 과부하 판정, 총비용)와 장표·블로그 갱신이 별도 요청임을 보고한다.
