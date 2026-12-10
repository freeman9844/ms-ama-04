# 묶음 C3 코드 정리 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 평가·운영 재시도 동등성을 테스트로 고정하고, sleep 기반 테스트를 이벤트 대기로 바꾸고, 단가 로더를 하나로 합치고, 한도 일치 테스트를 두고, 파일럿 원가 단위를 USD로 바꾼다.

**Architecture:** 동작 변경은 단가 로더 통합(평가가 `opsmetrics.prices`를 쓰게)과 파일럿 단위(`COST_UNIT`)뿐이다. 나머지는 테스트 추가·테스트 더블 교체다.

**Tech Stack:** Python 3.12, pytest, httpx.

**Spec:** `docs/superpowers/specs/2026-12-10-hardening-c-design.md`(C3 절)

## Global Constraints

- 데모 기능·화면은 바꾸지 않는다. 이력 서술(KRW 기준(이력) 문단·보고서)은 그대로 둔다.
- 정책 YAML(`src/policy/rulesets/*.yaml`)은 버전별 기록이라 정의를 옮기지 않는다.
- 이미지 안에서도 같은 `prices.json`을 읽는다(평가 이미지 `/app/evals/prices.json`·`/app/opsmetrics`, 콘솔 이미지 `/app/evals/prices.json`·`/app/opsmetrics`).
- CI ruff 0.17.6(F·E9) 통과.

## 계획 단계에서 내린 판단(spec과 다른 점)

- **평가 `ConnectError` 재시도는 넣지 않는다.** spec은 평가 `MeteredTransport`가 운영처럼 연결 오류를 재시도한다고 했지만, 평가는 운영과 같은 `FoundryAgents._call`(`src/agents/runtime.py:294-297`)을 계량 클라이언트 위에서 쓴다(`src/evals/backend.py:87,105`). 이미 운영과 같이 재시도하고 시도마다 계량된다(`error="ConnectError"` 기록). 결정 경로 `DecisionClient`는 운영도 연결 오류를 재시도하지 않는다(`src/agents/txn_classify.py:132-133`). 전송에 재시도를 더하면 에이전트 경로가 이중 재시도(최대 4×(1+throttle_retries)회)가 돼 평가가 운영과 달라진다. 대신 동등성을 가드 테스트로 고정한다(Task 1).
- **단가 로더는 `opsmetrics.prices`로 합친다.** 평가 보고서가 `_source`(단가 출처)를 쓰므로(`src/evals/__main__.py:151`) 필터 전 원본을 읽는 함수를 따로 둔다.

## Review Focus

1. 평가 보고서의 `prices_source`가 통합 뒤 빈 문자열이 됨 → Task 3 테스트가 `summary.json`의 `prices_source`를 확인.
2. 게이트 이벤트를 풀지 않아 공유 스레드 풀(`_POOL`, 16개)이 막힘 → 게이트 대기는 상한(5초)이 있고 각 테스트가 `finally`에서 연다.
3. 정책 YAML 한도가 바뀌었는데 `money.py`만 남음(또는 반대) → Task 4 테스트가 모든 `usd-*.yaml`을 본다.
4. 파일럿 CSV를 예전 `krw` 헤더로 넣음 → 헤더 검사(`FIELDS`)가 그대로 거부한다(Task 5 테스트).
5. 평가에 전송 재시도를 나중에 다시 넣어 이중 재시도 → Task 1 테스트가 시도 수(2회)를 고정.

---

### Task 1: 평가·운영 연결 오류 재시도 동등성 가드

**Files:**
- Modify: `tests/evals/test_metering.py`, `src/evals/metering.py`(`MeteredTransport` docstring 한 줄)

- [ ] **Step 1: 테스트** — `test_connect_error_is_retried_once_by_agents_not_transport`:
  - `httpx.MockTransport`가 첫 요청에 `httpx.ConnectError("down")`, 두 번째에 `200 {"id": "conv_1"}`.
  - `MeteredTransport(meter, mock, sleep=lambda _: None)` 클라이언트로 `FoundryAgents("https://fake", lambda: "t", client=client, sleep=lambda _: None)`를 만들고 `_call("POST", "/openai/v1/conversations", {})`.
  - 단언: 결과 `id == "conv_1"`, mock 호출 2회, `meter.records`의 `error`가 `["ConnectError", None]`, 각 `retries == 0`.
  - 가드 테스트라 처음부터 통과할 수 있다. 통과하면 `MeteredTransport`에 `except httpx.HTTPError`에서 재시도하도록 잠깐 바꿔 실패하는지 확인하고 되돌린다(테스트가 이중 재시도를 잡는지 검증).
- [ ] **Step 2: docstring** — `MeteredTransport` docstring에 한 줄: 연결 오류는 재시도하지 않는다. 운영과 같게 `FoundryAgents._call`이 재시도한다(여기서도 하면 이중 재시도).
- [ ] **Step 3: 확인** — `pytest tests/evals/test_metering.py -q -p no:cacheprovider` PASS.
- [ ] **Step 4: 커밋** — `test(evals): 연결 오류 재시도를 운영과 같은 한 곳에 고정`

### Task 2: sleep 기반 테스트를 이벤트 대기로

**Files:**
- Modify: `tests/console/conftest.py`(`FakeSource`), `tests/console/test_system_service.py`(`test_slow_section_fails_alone`, `test_slow_section_does_not_clobber_a_fresher_gateway_snapshot_stored_meanwhile`, `test_in_flight_query_is_reused_while_slow`)

**Interfaces:**
- Produces: `FakeSource(..., gates: dict[str, threading.Event] | None = None)` — `logs(name)`는 `gates[name]`이 있으면 `wait(GATE_TIMEOUT_S)`(5.0)로 막힌다. `delay` 인자는 지운다(쓰는 곳은 위 세 테스트뿐). `FakeSource.entered: dict[str, threading.Event]` — `logs(name)` 진입 시 set.

- [ ] **Step 1: `FakeSource` 교체** — `time.sleep(delay)` 대신 진입 이벤트 set → 게이트 대기. `time` import 제거.
- [ ] **Step 2: 세 테스트 교체**
  - `test_slow_section_fails_alone`: `gates={"gateway": Event()}`, 단언 뒤 `finally`에서 `set()`.
  - 스냅숏 경합 테스트: `gates={"requests": Event()}`. `time.sleep(0.1)` 대신 `src.entered["requests"].wait(5)` 그리고 `s._inflight`에 `"gateway"` 키가 없어질 때까지 조건 대기(헬퍼 `wait_until(pred, timeout=5.0)`: 0.01초 간격 폴링, 시간 초과면 `AssertionError`). `t.join()` 전에 게이트를 연다.
  - 진행 중 재사용 테스트: 첫 게이트로 두 번 시간 초과 단언 → 게이트를 열고 `wait_until(lambda: not s._inflight)` → `src.gates["gateway"] = Event()`(새 게이트)로 세 번째 호출도 시간 초과·호출 2회 단언 → `finally`에서 연다.
- [ ] **Step 3: 확인** — `pytest tests/console/test_system_service.py -q -p no:cacheprovider` PASS를 3번 반복(흔들림 확인). `rg -n "time\.sleep" tests/console` 결과 없음.
- [ ] **Step 4: 커밋** — `test(console): 시스템 상태 테스트의 sleep을 이벤트 대기로`

### Task 3: 단가 로더 통합

**Files:**
- Modify: `src/opsmetrics/prices.py`, `src/evals/__main__.py`, `tests/evals/test_eval_run.py`

**Interfaces:**
- Produces: `opsmetrics.prices.read_price_file(path: Path | None = None) -> dict[str, Any]`(원본, `_source` 포함). `load_prices`는 이것을 걸러 쓴다(동작 그대로). `evals.__main__.load_prices`는 `read_price_file`을 가져와 같은 이름으로 둔다(테스트 import 호환).

- [ ] **Step 1: 실패하는 테스트** — `test_report_records_price_source`: `main(["--fake", "--suite", "classify", "--out", str(tmp_path)], env={}, log=lambda m: None)` 뒤 `summary.json`의 `prices_source`가 `"Azure OpenAI Global Standard"`로 시작. 그리고 `evals.__main__.load_prices is opsmetrics.prices.read_price_file`.
- [ ] **Step 2: 실패 확인** — 두 번째 단언에서 FAIL.
- [ ] **Step 3: 구현** — `prices.py`에 `read_price_file`, `load_prices`는 그 결과를 거른다. `evals/__main__.py`의 `def load_prices`와 `importlib.resources` import를 지우고 `from opsmetrics.prices import read_price_file as load_prices`.
- [ ] **Step 4: 확인** — `pytest tests/evals tests/opsmetrics tests/console/test_dockerfile.py tests/evals/test_dockerfile.py -q -p no:cacheprovider` PASS.
- [ ] **Step 5: 커밋** — `refactor: 평가 단가 로더를 opsmetrics.prices로 합침`

### Task 4: 제품 한도 일치 테스트

**Files:**
- Modify: `tests/shared/test_money.py`

- [ ] **Step 1: 테스트** — `test_request_bounds_match_every_usd_ruleset`: `src/policy/rulesets/usd-*.yaml`(1개 이상) 각각 `yaml.safe_load(...)["product"]`의 `min_amount_cents == MIN_REQUEST_CENTS`, `max_amount_cents == MAX_REQUEST_CENTS`. 실패 메시지에 파일 이름.
- [ ] **Step 2: 확인** — PASS(현재 일치). YAML의 `max_amount_cents`를 잠깐 바꿔 FAIL을 보고 되돌린다.
- [ ] **Step 3: 커밋** — `test(shared): 요청 한도와 정책 YAML 한도 일치 고정`

### Task 5: 파일럿 원가 단위를 USD로

**Files:**
- Modify: `src/opsmetrics/pilot.py`(`COST_UNIT = "usd"`, 주석), `src/opsmetrics/officer_pilot.py`(`"krw_per_application"` → `f"{pilot.COST_UNIT}_per_application"`), `tests/opsmetrics/test_pilot.py`, `tests/opsmetrics/test_officer_pilot.py`, `docs/business-case.md:130-142,178-185`

- [ ] **Step 1: 테스트를 먼저 바꾼다** — 두 테스트 파일의 `krw`를 `usd`로(헤더, `--fixed-usd`, 출력 키, 오류 메시지 필드). 숫자는 그대로(단위 없는 계산). 그리고 `test_rejects_legacy_krw_header`: 예전 헤더 `application_id,outcome,hands_on_minutes,labor_krw_per_hour,nonlabor_krw`는 `ValueError("CSV header must contain exactly once")`.
- [ ] **Step 2: 실패 확인** — `pytest tests/opsmetrics/test_pilot.py tests/opsmetrics/test_officer_pilot.py -q -p no:cacheprovider` FAIL.
- [ ] **Step 3: 구현** — `COST_UNIT = "usd"`. 주석: 파일럿 원가 입력·출력 통화, 상품 통화와 같은 USD. `officer_pilot.py` 두 곳은 `COST_UNIT`에서 만든 키를 쓴다.
- [ ] **Step 4: 문서** — `business-case.md`
  - `:132` 헤더 `labor_usd_per_hour,nonlabor_usd`, 예시 행 `a,funded,30,40,2`·`b,withdrawn,15,40,0`.
  - `:138` `--fixed-usd 3`.
  - `:140` 계산 문장: 45분·$35.00, 전체 신청당 22.5분·$17.50(2건), 실행당 45분·$35.00(1건).
  - `:180` 헤더 같은 방식, 예시 행 시급 `40`, memo 비인건비 `0.30`.
  - `:185` 건당 변동원가 $20.00과 $12.30.
- [ ] **Step 5: 확인** — 위 pytest PASS, `pytest tests/docs -q -p no:cacheprovider` PASS. 예시 값을 CLI로 검산: 임시 CSV로 `python -m opsmetrics.pilot ... --fixed-usd 3` → `usd_per_application "17.50"`, `officer_pilot` → no_memo `20.00`·memo `12.30`.
- [ ] **Step 6: 커밋** — `refactor(opsmetrics): 파일럿 원가 단위를 USD로`
