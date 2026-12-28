# E 묶음 운영 증거 마감 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 사후 재생 자동 복구·혼합 부하·고정비 분리를 코드로 넣고, 라이브에서 7일 고정비·R21 혼합 부하·SRE Agent 조사를 실측해 문서·장표 한·영과 맞춘다.

**Architecture:** `job-wake`(`run_wake`)에 멈춘 사후 재생 스캔을 더하고 판정·재발행은 `journey/monitoring.py`에 둔다. 혼합 부하는 `job-ops`(`opsjob.run`)가 신청과 함께 `monitoring-replay` 큐로 재생 명령을 보낸다. 고정비는 `ops/costs.py`가 같은 Cost Management 응답에서 Application Gateway 몫을 따로 낸다.

**Tech Stack:** Python 3.12, pytest, Azure Cosmos DB, Service Bus Premium, Container Apps(워커·Job), Cost Management REST, pitchdeck(장표 빌더).

**Spec:** `docs/superpowers/specs/2026-12-28-evidence-closure-design.md`

## Global Constraints

- 문서·커밋 메시지 본문은 한국어. 변경은 PR → CI → squash 병합. gh·push는 매번 `gh auth token -u freeman9844` 토큰으로(`gh auth switch` 금지).
- 파일 EOL은 기존 파일을 따른다(CRLF·LF 혼재). 편집은 `[IO.File]` UTF-8 no BOM 또는 edit 도구.
- 불리한 측정값도 그대로 싣는다. 창·정의를 바꿔 숫자를 맞추지 않는다.
- 재생 복구 기준: 마지막 갱신 15분 초과(토픽 중복 감지 창 10분보다 김) · 24시간 이내 · 같은 주차 재발행 최대 3회 · 넘으면 `status = failed`, `error = replay_week_lost`.
- App Gateway: 평소 정지, 콘솔 쓸 때만 켠다. 대표 월 고정비 = App Gateway 제외 값, 켜는 비용은 하루당 값으로 따로 적는다.
- 혼합 부하 회차 예산 $30 이하(`OPS_BUDGET_USD` 상한 30).
- SRE Agent(`rg-amalend-sre`)는 유지한다. 2027-01-03 07:25 UTC 뒤 상시 월 약 $292(정가 추정) 문구는 남긴다.
- 커밋 trailer: `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`, `Copilot-Session: 05f1ca1b-6073-417d-bfb1-6b546f82cb58`.

## Review Focus

1. **복구 대상인데 그 주차 추심 건이 열려 있음** — 추심 메시지를 기다리는 중이므로 재발행하지 않아야 한다(Task 2 테스트 `test_recover_skips_week_with_open_case`).
2. **재발행 직후 원래 메시지가 늦게 도착** — 같은 주차가 두 번 처리되지 않아야 한다(Task 2 `test_recovered_week_is_processed_once_when_original_arrives_late`).
3. **복구 중 고객이 멈춤·철회** — `paused`·`stopped`·`awaiting_*` 재생은 건드리지 않고, 철회는 `_publish_week`가 `stopped`로 바꾼다(Task 2 `test_recover_ignores_held_or_finished_replay`, `test_recover_stops_withdrawn_replay`).
4. **재생할 수 있는 대출이 요청 수보다 적음** — 혼합 부하는 있는 만큼만 보내고 요청·실제 수를 요약에 남긴다(Task 4 `test_load_sends_only_available_replays_and_records_shortfall`).
5. **창에 App Gateway 행이 없음(완전히 정지된 창)** — 분리 값이 0·과금일 0으로 나오고 예외가 나지 않아야 한다(Task 3 `test_cost_without_app_gateway_rows_reports_zero_share`).

---

### Task 1: PR #190(dependabot) 처리

**Files:** 없음(원격 PR)

- [ ] **Step 1: CI 재실행** — `gh pr comment 190 -R freeman9844/ms-ama-04 -b "@dependabot rebase"` 뒤 `gh pr checks 190 -R freeman9844/ms-ama-04 --json name,state` 폴링. Expected: 모든 체크 SUCCESS.
- [ ] **Step 2: 병합** — `gh pr merge 190 -R freeman9844/ms-ama-04 --squash --delete-branch`. 실패 체크가 있으면 로그를 보고, fastapi·starlette 패치로 깨진 테스트만 이 묶음에서 고친다(별도 커밋).
- [ ] **Step 3: 작업 브랜치 갱신** — `git fetch origin; git rebase origin/main`(브랜치 `e-evidence-closure`). Expected: 충돌 없음.

### Task 2: 사후 재생 멈춤 자동 복구

**Files:**
- Modify: `src/orchestrator/journey/monitoring.py`(상수·`recover_stalled_replay` 추가, `_publish_week` 근처)
- Modify: `src/orchestrator/journey/activities.py:94` 근처(`DocumentStore.stalled_replays` 프로토콜)
- Modify: `src/orchestrator/journey/adapters.py:204` 근처(`CosmosStore.stalled_replays`)
- Modify: `src/orchestrator/journey/wake.py:49-76`(카운트 `replay` 추가, 모듈 docstring 한 줄)
- Test: `tests/orchestrator/test_monitoring_handlers.py`(복구 판정·이중 처리), `tests/orchestrator/test_wake.py`(`run_wake` 연결)

**Interfaces:**
- Produces:
  - `monitoring.REPLAY_STALL = timedelta(minutes=15)`, `REPLAY_STALL_MAX_AGE = timedelta(hours=24)`, `REPLAY_RECOVERY_LIMIT = 3`, `REPLAY_WEEK_LOST = "replay_week_lost"`
  - `DocumentStore.stalled_replays(before_iso: str, after_iso: str) -> list[str]` — `loans` 컨테이너에서 `monitoring.status = 'replaying'`, `monitoring.processed_week < WEEKS`, `after_iso < updated_at <= before_iso`인 대출 ID
  - `monitoring.recover_stalled_replay(deps: Deps, loan_id: str, now: datetime) -> bool` — 재발행 또는 `failed` 기록 시 True
  - 대출 문서 필드 `monitoring.recovery = {"week": int, "count": int}`

- [ ] **Step 1: 판정 테스트 작성** (`test_monitoring_handlers.py` 끝, 기존 `make_deps`·`approved_loan`·`replay`·`Outbox`·`pump`·`flows` 재사용)
  - `test_recover_republishes_next_week_after_stall`: Outbox로 재생 시작 → 1주차까지 `pump` → 2주차 메시지를 전달하지 않고 버림(유실) → 시계를 `updated_at + 16분`으로 → `recover_stalled_replay`가 True, `flows(outbox)` 마지막 항목이 `week == 2`, message_id `f"{TOPIC_FLOW}:{LOAN}:{replay_id}:2"`, `monitoring.recovery == {"week": 2, "count": 1}`.
  - `test_recover_waits_until_stall_threshold`: `updated_at + 14분`이면 False, 발행 없음.
  - `test_recover_skips_week_with_open_case`: 현재 주차 `case_ids`의 추심 건이 `status == "open"`이면 False.
  - `test_recover_ignores_held_or_finished_replay`: `status`가 `paused`·`awaiting_resume`·`awaiting_customer`·`stopped`·`completed`·`failed`면 False·문서 불변(parametrize).
  - `test_recover_stops_withdrawn_replay`: 동의 철회 뒤 복구 호출 → 재발행 없음, `monitoring.status == "stopped"`.
  - `test_recover_marks_failed_after_limit`: 같은 주차로 3회 재발행 뒤 4번째 호출 → True, `status == "failed"`, `error == "replay_week_lost"`, 추가 발행 없음.
  - `test_recover_count_resets_on_new_week`: 2주차 1회 복구 → 2주차 처리 완료·3주차 유실 → 복구 시 `recovery == {"week": 3, "count": 1}`.
  - `test_recovered_week_is_processed_once_when_original_arrives_late`: 복구 재발행 뒤 원래 메시지와 재발행 메시지를 모두 `pump` → 2주차 `weeks` 항목 1개, 3주차 발행 1회.
- [ ] **Step 2: 실패 확인** — `.\.venv\Scripts\python.exe -m pytest tests/orchestrator/test_monitoring_handlers.py -k recover -q`. Expected: ImportError/AttributeError로 FAIL.
- [ ] **Step 3: `recover_stalled_replay` 구현** — 대출을 읽어 조건(상태·주차·기준 시간 15분\~24시간·열린 추심 건 없음)을 확인하고, `update_doc`로 `monitoring.recovery`를 갱신하며 한도를 넘으면 `failed`/`replay_week_lost`를 쓴다. 한도 안이면 `_publish_week(deps, loan_id, replay_id, processed_week + 1)`(메시지 ID 원래 규칙). `recovery` 쓰기는 `updated_at`을 바꾸지 않는다(바꾸면 기준 시간이 매번 밀린다). 로그는 `_log_ref`.
- [ ] **Step 4: 통과 확인** — Step 2 명령. Expected: PASS.
- [ ] **Step 5: `run_wake` 연결 테스트** (`test_wake.py`): `WakeStore`에 `stalled_replays` 흉내를 더하고
  - `test_wake_recovers_stalled_replay_when_bus_on`: `deps.events`에 Outbox, `bus` 있음 → `counts["replay"] == 1`.
  - `test_wake_skips_replay_recovery_when_bus_off`: `bus is None` → `counts["replay"] == 0`, `stalled_replays` 호출 안 함.
- [ ] **Step 6: 구현** — `run_wake`의 `if bus is not None:` 블록에 `counts["replay"] = _each("replay", lambda: store.stalled_replays((now - REPLAY_STALL).isoformat(), (now - REPLAY_STALL_MAX_AGE).isoformat()), lambda loan_id: recover_stalled_replay(deps, loan_id, now))`. `deps.events is None`이면 건너뛴다. `CosmosStore.stalled_replays`는 `_query`·`_ids_at_or_before`와 같은 모양으로 `loans` 컨테이너를 조회(`c.monitoring.status = 'replaying' AND c.monitoring.processed_week < @weeks AND c.updated_at > @after AND c.updated_at <= @bound`).
- [ ] **Step 7: 통과 확인** — `.\.venv\Scripts\python.exe -m pytest tests/orchestrator -q`. Expected: 전부 PASS.
- [ ] **Step 8: 커밋** — `feat: job-wake가 멈춘 사후 재생 다음 주차를 다시 발행`

### Task 3: 고정비에서 Application Gateway 몫 분리

**Files:**
- Modify: `src/ops/costs.py:78-114`
- Test: `tests/ops/test_costs.py`

**Interfaces:**
- Produces: `monthly_fixed_usd`의 반환 모양은 그대로(`(월 고정비, 출처, 비율)`). 출처 문자열 끝에 `"; Application Gateway 제외 시 월 $X(창 안 과금 N일, 과금일 평균 하루 $Y)"`를 붙인다. `APP_GATEWAY = "Application Gateway"`(MeterCategory).

- [ ] **Step 1: 테스트 작성**
  - `test_cost_reports_app_gateway_share`: 7일 중 3일에 `Application Gateway` 행($8.46/일), 나머지 고정 행($30/일) → 월 고정비는 기존 계산 그대로(포함), 출처에 `"Application Gateway 제외 시 월 $900.00"`, `"과금 3일"`, `"하루 $8.46"`.
  - `test_cost_without_app_gateway_rows_reports_zero_share`: App Gateway 행 없음 → `"Application Gateway 제외 시 월"` 값 = 월 고정비, `"과금 0일"`, 예외 없음.
  - KRW 통화 경우는 기존 환율 나눗셈을 App Gateway 몫에도 적용(`test_cost_app_gateway_share_uses_fx`).
- [ ] **Step 2: 실패 확인** — `.\.venv\Scripts\python.exe -m pytest tests/ops/test_costs.py -q`. Expected: 새 3개 FAIL.
- [ ] **Step 3: 구현** — 같은 행 순회에서 `MeterCategory == APP_GATEWAY`인 `fixed` 행 합계와 과금일(`UsageDate` 집합)을 따로 모은다.
- [ ] **Step 4: 통과 확인** — `.\.venv\Scripts\python.exe -m pytest tests/ops -q`. Expected: PASS(보고서 테스트가 출처 문자열 전체를 비교하면 기대값만 갱신).
- [ ] **Step 5: 커밋** — `feat: 고정비 출처에 Application Gateway 제외 값 표시`

### Task 4: 혼합 부하(신청 + 사후 재생)

**Files:**
- Modify: `src/opsjob/run.py`(Config `replays: int = 0`, `config_from_env`의 `OPS_REPLAYS`, `run`의 재생 발송·요약)
- Modify: `src/opsjob/azure.py`(`CosmosRuns.replayable_loans`, `CosmosRuns.loans`, `ReplaySender`)
- Modify: `src/opsjob/__main__.py`(재생 발송기 연결)
- Modify: `src/ops/opsrun.py:93-107`(`load(..., replays: int = 0)` → `OPS_REPLAYS`), `src/ops/cli.py:93-96`(`--replays`)
- Modify: `src/ops/opsreport.py`(요약에 `replays`가 있으면 "혼합 재생" 줄)
- Test: `tests/opsjob/test_opsjob.py`, `tests/ops/test_opsrun.py`, `tests/ops/test_opsreport.py`

**Interfaces:**
- Produces:
  - `Store.replayable_loans(limit: int) -> list[dict]` — `repaid_at` 없음, `monitoring` 없음 또는 `status in ("completed","failed","stopped")`이고 `payoff_pending` 아님, USD 상품인 대출(최대 limit)
  - `Store.loans(ids: list[str]) -> list[dict]`
  - `ReplayQueue.send(loan: dict) -> None` — `Envelope("monitoring-replay", {"loan_id": loan["id"], **product_tags(loan)}, f"replay:{run_id}:{loan['id']}")`
  - `run(cfg, *, queue, store, prices, replay_queue=None, ...)`; 요약 `summary["replays"] = {"requested": int, "sent": [loan_id...], "status": {loan_id: {"status": str, "processed_week": int}}}`
  - `MAX_REPLAYS = 20`(`OPS_REPLAYS` 0\~20)
- [ ] **Step 1: 테스트 작성** (`test_opsjob.py`)
  - `test_load_sends_replays_after_guard_sample`: `count=8, replays=3` → 재생 3건은 예산 가드 표본(`GUARD_SAMPLE`) 통과 직후, 나머지 신청 발송 전에 한꺼번에 나간다(신청이 몰리는 구간과 겹침). 요약 `requested == 3`, `len(sent) == 3`.
  - `test_load_sends_only_available_replays_and_records_shortfall`: 재생 가능 대출 1건, `replays=3` → 1건만, `requested == 3`.
  - `test_load_without_replays_sends_none`: 기본값이면 `replayable_loans` 호출 없음, 요약에 `replays` 키 없음.
  - `test_aborted_load_sends_no_replays`: 가드가 `over_budget`이면 재생 0건.
  - `test_config_rejects_replays_out_of_range`: `OPS_REPLAYS=21` → ValueError.
  - (`test_opsrun.py`) `test_load_passes_replays_override`: `opsrun.load(..., replays=5)`가 `OPS_REPLAYS=5`를 넘긴다.
  - (`test_opsreport.py`) `test_report_mixed_replay_line`: 요약에 replays가 있으면 보고서에 "혼합 재생 요청 3 · 발송 3 · 상태" 줄.
- [ ] **Step 2: 실패 확인** — `.\.venv\Scripts\python.exe -m pytest tests/opsjob/test_opsjob.py tests/ops/test_opsrun.py tests/ops/test_opsreport.py -q`. Expected: 새 테스트 FAIL.
- [ ] **Step 3: 구현** — 위 Interfaces대로. 마지막 `_wait` 뒤 `store.loans(sent)`로 재생 상태를 요약에 담는다. `ops load --replays N` 도움말: "사후 재생을 섞을 대출 수(0~20, job-ops가 재생 가능 대출을 고름)". job-ops ID는 네임스페이스 Sender(`infra/resources.bicep:644`)·Cosmos 읽기(437)라 인프라 변경이 필요 없다 — 배포 때 확인.
- [ ] **Step 4: 통과 확인** — Step 2 명령. Expected: PASS.
- [ ] **Step 5: 커밋** — `feat: ops load에 사후 재생 혼합 옵션 추가`

### Task 5: 전체 테스트·배포·재생 복구 라이브 확인

**Files:** `docs/runbook/deploy-history.md`(새 절 끝에 추가)

- [ ] **Step 1: 전체 테스트** — `.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`(약 10분). Expected: 실패 0.
- [ ] **Step 2: 배포 전 대상 수** — 배포 전에 `stalled_replays` 조건(15분\~24시간)에 드는 라이브 대출 수를 센다(job-ops collect 또는 콘솔 대출 목록). 0이 아니면 숫자를 기록한다(배포 직후 이들이 재발행된다).
- [ ] **Step 3: 배포** — 기존 절차 `python -m ops deploy`(runtime·평가 이미지)와 필요 시 `ops window open/close`. Expected: `job-wake`·워커·`job-ops` 새 리비전, `python -m ops smoke` 통과.
- [ ] **Step 4: 라이브 유실 실험** — 테스트 대출 하나로 재생을 시작하고, 진행 중 다음 주차 `flow.updated` 메시지 하나를 실제로 잃게 한다(방법은 실행자 판단: 예를 들어 `early-warning` 구독 메시지를 Service Bus Explorer로 dead-letter 처리). 15분 뒤 `job-wake` 로그에 `replay` 1, 재생이 이어져 완료되는지 확인. 유실을 만들 수 없으면 job-wake 로그의 `replay` 카운트가 정상 재생 중 0(오탐 없음)임을 확인하고 증거 색인에 "대체 검증(단위 테스트)"으로 적는다.
- [ ] **Step 5: 기록·커밋** — `deploy-history.md`에 "2026-12-28 사후 재생 자동 복구 배포" 절(리비전, 실험 대출 ref, 시각, 결과). 커밋 `docs: 사후 재생 자동 복구 라이브 확인 기록`.

### Task 6: R21 혼합 부하와 7일 고정비 측정

**Files:** `ops/reports/load-<run>/`(생성), `docs/runbook/deploy-history.md`

- [ ] **Step 1: 회차 실행** — `python -m ops load --count 48 --interval 2 --replays 10 --budget 30`. Expected: 48/48 도달 목표, 요약에 재생 10건(또는 가능 수).
- [ ] **Step 2: 상한 도달 확인** — 같은 시간대 `wk-agent-assess` 최대 복제본(KQL·`az containerapp replica`/메트릭). 4에 닿지 않으면 `--interval 0`으로 한 번 더(예산 $30 안). 그래도 안 닿으면 "닿지 않음"으로 기록하고 진행.
- [ ] **Step 3: 보고서** — `python -m ops metrics --run <run>`. 오늘(12-28) 실행하면 Cost Management 창은 `period()` 규칙으로 **2026-12-20\~12-26**(전환 뒤 완전한 7일, spec의 12-19\~12-25 대신 도구 기본 창 — 12-19 부하일이 빠져 더 깨끗하다). Expected: 보고서 2장에 월 고정비와 "Application Gateway 제외 시" 값, 429·SLO2·p95·건당 AI 비용, 혼합 재생 줄.
- [ ] **Step 4: 재생 쪽 수치** — 회차 시간대 `wk-monitoring`·`gw-early-warning` 429 수와 재생 주차 진행(요약 `replays.status`)을 보고서 부록 또는 `deploy-history.md`에 적는다.
- [ ] **Step 5: App Gateway 정지** — 콘솔 사용이 없으면 `az network application-gateway stop -g rg-amalend -n agw-amalend`. Expected: `operationalState` Stopped.
- [ ] **Step 6: 기록·커밋** — `ops/reports/<run>/` 추가, `deploy-history.md` 절. 커밋 `ops: R21 혼합 부하·7일 고정비 재측정`.

### Task 7: SRE Agent 조사 1회 실행

**Files:** `ops/reports/sre-investigation-<날짜>/`(생성: 요약 md·원자료 json), `docs/runbook/deploy-history.md`

- [ ] **Step 1: 점검** — `python -m ops sre check`. Expected: 에이전트·커넥터·역할·자동화 통과.
- [ ] **Step 2: 조사 실행** — 우선 `alert-investigator` 자동화를 실제 경보로 태운다(예: Task 6 회차의 429·DLQ 경보가 울렸다면 그 경보, 아니면 테스트 경보). 안 되면 SRE Agent 채팅으로 "최근 24시간 rg-amalend 런타임 이상"을 조사시킨다.
- [ ] **Step 3: 기록** — 조사 시각, 트리거(경보 이름 또는 채팅), 에이전트 요약(한국어), 실행한 쿼리, AAU 사용량을 `ops/reports/sre-investigation-<날짜>/`에 저장. 비밀·토큰·개인정보는 빼고 대출 ID는 가린다.
- [ ] **Step 4: 커밋** — `ops: SRE Agent 조사 1회 실행 기록`.

### Task 8: 문서 정정(측정·복구·G1·SRE·증거 상태)

**Files:**
- Modify: `docs/cost-model.md`(13·24·121·125·142·146행 근처), `docs/limitations.md`(5·16·243행 근처와 재생 복구 서술), `docs/adr/ADR-014-servicebus-aca-runtime.md`(80·81·136행), `docs/runbook/troubleshooting.md`(27\~35행), `docs/runbook/operate.md`(App Gateway 켜고 끄기, SRE), `docs/business-case.md`(203행 근처 고정비 인용), `docs/security/threat-model.md`(재생 유실 서술이 있으면), `docs/demo/qa-bank.md:20`, `docs/evidence.md`(상태 열), `src/ops/sre_agent.py`(표기가 "실행 증거 없음"과 어긋나면)
- Test: `tests/docs`(기존 문서 테스트)

- [ ] **Step 1: 숫자 반영** — Task 6 보고서의 월 고정비(대표 = App Gateway 제외)와 App Gateway 하루 값, R21 결과로 "예비 추정 월 약 $1,150", "정식 7일 측정은 12-27 이후", "R21 미검증", "정식 7일 실측은 아직 없다"를 바꾼다. 사업 계획서 9개월 고정비는 새 대표값으로 다시 계산하고 계산식을 남긴다.
- [ ] **Step 2: 재생 복구** — troubleshooting의 재생 멈춤 대응을 "15분 뒤 job-wake가 다음 주차를 다시 보냄, 3회 뒤 `replay_week_lost`로 실패 기록 → 콘솔에서 재시작"으로. "사후 재생 유실 복구 없음" 서술을 grep(`유실`, `복구 없음`, `dead-letter`)으로 찾아 고친다.
- [ ] **Step 3: G1** — `qa-bank.md:20`의 "실데이터를 섀도 모드로만"을 "G1·G2·G4·G5가 열려 있으면 실데이터 없이 합성 0단계만, G3만 열려 있으면 섀도까지"로. 같은 서술을 `docs/` 전체 grep(`하나라도 열리면`, `섀도 모드만`)으로 찾아 고친다(장표는 Task 9).
- [ ] **Step 4: SRE** — Task 7 기록을 `cost-model.md`·`operate.md`·`deploy-history.md` SRE 절에 연결한다.
- [ ] **Step 5: 증거 색인 상태 열** — `evidence.md` 루브릭 표와 증거 표에 "상태" 열(라이브 / 대체 검증 / 미구현)을 추가하고 행마다 채운다. 12-25 실증 절과 이번 Task 5\~7 기록을 링크한다. 표 셀 안 `|`는 `\|`로, 범위 물결은 `\~`로.
- [ ] **Step 6: 문서 테스트** — `.\.venv\Scripts\python.exe -m pytest tests/docs -q`. Expected: PASS(새 숫자를 고정한 문서 테스트가 있으면 기대값 갱신).
- [ ] **Step 7: 커밋** — `docs: E 묶음 측정·복구·G1·SRE·증거 상태 반영`.

### Task 9: 장표 한·영 반영

**Files:** `docs/deck/capstone-pitch.yaml`, `docs/deck/capstone-pitch.en.yaml`, 생성물 `docs/deck/capstone-pitch(.en).pptx`·`.script.md`

- [ ] **Step 1: G1 문구** — 한 1291·1299·2301·2303행 근처와 영문 대응 줄의 "하나라도 열리면 섀도 모드만"을 Task 8 Step 3 기준으로(본문·notes 모두).
- [ ] **Step 2: 숫자** — 고정비·R21·재생 복구·SRE 관련 장의 숫자와 문구를 Task 8과 같게(한·영).
- [ ] **Step 3: 빌드** — `$env:PYTHONPATH="docs\deck\tools"; .\.venv\Scripts\python.exe -m pitchdeck docs\deck\capstone-pitch.yaml` 및 `.en.yaml`. PowerPoint가 파일을 열고 있으면(`~$` 파일) 임시 폴더로 빌드하고 사용자에게 닫아 달라고 한다. Expected: 69장, 본편 시간 60분 이내.
- [ ] **Step 4: QA** — 바뀐 장만 `msdeck.cmd render <pptx> -o <tmp> --slides N,M --engine powerpoint`로 한·영 PNG를 보고 넘침·줄바꿈을 고친다.
- [ ] **Step 5: 커밋** — `docs: 장표 한·영에 E 묶음 반영`.

### Task 10: 최종 검증·리뷰·병합

- [ ] **Step 1: 전체 테스트** — `.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`. Expected: 실패 0.
- [ ] **Step 2: 브랜치 리뷰** — code-review 에이전트로 `origin/main...HEAD` 리뷰. Critical·Important는 TDD로 고친다.
- [ ] **Step 3: PR** — push(freeman9844 토큰) → `gh pr create -R freeman9844/ms-ama-04` → CI 폴링 → `gh pr merge --squash --delete-branch` → 로컬 main pull.
- [ ] **Step 4: 공개 확인** — main의 Blog Pages·Tests 워크플로 성공, 문서 링크 확인.
