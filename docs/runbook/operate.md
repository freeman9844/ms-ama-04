# 운영 (operate)

배포된 데모 환경을 평소에 다루는 사람을 위한 안내입니다. 명령은 `src/ops/cli.py` 기준이며, 아래 표·명령 블록 일부는 README 원문을 그대로 옮겼습니다.

## 일시 정지·재개

| 명령 | 용도 |
|------|------|
| `python -m ops window open [--ip <IP>] [--acr]` | 배포 창 열기: 운영자 공인 IP만 허용(`--acr`은 ACR 빌드 창). 실측 11.0분(P2, Cosmos 갱신이 약 8분; 최근 실측은 [deploy](deploy.md#배포-창)) |
| `python -m ops window status` | 창 상태 확인. 공인 IP가 바뀌었거나 이전 `window close`가 실패해 `닫는 중`이면 경고(종료 코드 2) |
| `python -m ops window close` | 배포 창 닫기(작업 후 반드시 실행). 실측 10.8분(P2) |
| `python -m ops deploy [policy\|mockapi\|console\|eval\|runtime\|all]` | 앱 배포(P3·P4b): 정책·Mock·콘솔·평가(`eval`)·Service Bus 워커(`runtime`) 이미지 ACR Build → 이미지 교체. `window open --acr` 필요 |
| `python -m ops smoke` | VNet 안 smoke Job 실행 → App Gateway가 멈춰 있으면 시작(약 6분) → 운영자 PC에서 콘솔 로그인 관문 확인(P4b) |
| `python -m ops pause [--discard-dlq]` / `resume` | Service Bus Premium 삭제/복구(비용 절감). 실측 pause 1,726초(펜스 포함)·resume 468초(2026-12-24 `2c53c07b`), 1,856초·444초(2026-12-19 `4e6e154`). 펜스 전 pause 907초·resume 466초(2026-12-19, 이력), 전환 전 pause 5.8분, resume 4.7분(P2) |
| `python -m ops waf ip-filter off\|on\|status [--ip <IP>]` | 콘솔 WAF 운영자 IP 규칙 끄기(데모 비밀번호로 대신)·켜기·상태. [deploy](deploy.md#콘솔-테스트-기간에-ip-규칙-끄기) |
| `python -m ops sandbox probe` | 분석가 Sandbox 격리 확인(결과 `ops/reports/sandbox-probe-<UTC>/`). [deploy](deploy.md#sandbox-격리-확인) |
| `python -m ops teardown --confirm rg-amalend` | SRE Agent(`rg-<env>-sre`가 있으면 `sre down`) → capability host → Foundry 계정 purge → 리소스 그룹 삭제 → Key Vault purge |
| `python -m ops sre up` / `check` / `down --confirm rg-amalend-sre` | Azure SRE Agent 구성·점검·삭제(선택, 별도 리소스 그룹). [아래](#azure-sre-agent선택) 참고 |

teardown 뒤 같은 azd 환경으로 다시 만들 때는 **다른 `ops` 명령보다 먼저 `azd provision --no-prompt`를 실행**하세요.
azd 환경에 이전 `AI_ACCOUNT_NAME`이 남아 있어, `ops window/pause/resume`을 먼저 실행하면 `DEPLOY_CAPHOST`가
`false`로 바뀌고 새 환경에 capability host가 만들어지지 않습니다.

- `python -m ops pause`(`src/ops/lifecycle.py`): 2026-12-19 Service Bus 전환 뒤에는 바로 지우지 않고 먼저 비웁니다.
  0. 큐·구독의 DLQ가 하나라도 있으면 플래그를 바꾸기 전에 "pause 거부: 배달 못 한 메시지(DLQ) …"로 멈춥니다. 콘솔 결정이 들어 있을 수 있으니 확인·처리한 뒤 다시 하고, 버려도 되면 `python -m ops pause --discard-dlq`를 씁니다.
  1. `SERVICEBUS_DRAINING=true`로 프로비저닝해 콘솔·운영·smoke 쪽 쓰기를 멈춥니다(콘솔 쓰기 503).
  2. 큐·구독이 0, outbox 대기가 0(VNet 안 `job-wake outbox-pending`, 로그에 `OUTBOX_PENDING 0`이 있어야 함), 다시 큐가 0이 될 때까지 기다립니다.
  3. `SERVICEBUS_FENCED=true`로 프로비저닝해 job-wake도 버스 없이 돌게 합니다(펜스, 판정 R22). 펜스 전에 시작한 job-wake 실행이 끝나기를 기다리고 큐·구독이 0인지 다시 봅니다. 이제 동의 철회·타이머는 Cosmos outbox에만 남습니다.
  4. Service Bus 사설 엔드포인트와 네임스페이스를 지우고 `SERVICEBUS_ENABLED`·`SERVICEBUS_DRAINING`·`SERVICEBUS_FENCED=false`로 프로비저닝합니다.
  - 15분 안에 비지 않거나, 펜스 뒤 10분 안에 큐가 다시 비지 않거나, 확인이 실패하거나, 삭제 전에 Ctrl+C로 끊으면 "pause 거부: …"로 멈추고 `SERVICEBUS_DRAINING`·`SERVICEBUS_FENCED=false`로 되돌립니다. 되돌리기도 실패하면 그렇게 알리니 `python -m ops resume`으로 풉니다. 삭제 단계 실패("pause 삭제 단계 실패 …")는 펜스를 그대로 두므로 `python -m ops pause`를 다시 하거나 `python -m ops resume`을 합니다. 이미 없으면 "이미 없습니다"라고만 알립니다.
- **pause 중 동작:** 신청·결정·재생 같은 콘솔 쓰기는 503(Paused)입니다. 동의 철회·만료·목적 종료만 콘솔이 Cosmos `consent_commands`(동의 명령 inbox)에 쓰고 1분 주기 `job-wake`가 처리합니다(실측 12\~13초 뒤 삭제 증명). 심사역 SLA 상향 같은 신청 타이머는 resume 뒤 처리됩니다. 전환 전 Durable 시기의 "인라인 모드"(이벤트 발행 생략, `servicebus_disabled`)는 더 이상 쓰지 않습니다.
- `python -m ops resume`: `SERVICEBUS_ENABLED=true`·`SERVICEBUS_DRAINING=false`·`SERVICEBUS_FENCED=false`로 프로비저닝해 Service Bus를 다시 만듭니다. 첫 job-wake가 pause 동안 outbox에 남은 철회·타이머를 보냅니다. 직후 1\~2분 `job-wake`에 연결·인증 오류가 날 수 있고 다음 주기에 다시 보냅니다. 재개 뒤에는 구독 규칙이 `subject-label`인지 확인하고([deploy](deploy.md#service-bus-구독-규칙-확인)) 콘솔이 응답하지 않으면 `ops deploy console`을 다시 합니다([deploy](deploy.md#pauseresume)).
- 맨 `azd provision`이 아니라 `ops` 명령으로 프로비저닝합니다. `ops`는 `ops.azdenv.provision`을 거쳐 옛 `consent` 토픽을 지웁니다.
- 실측: pause 1,856초·resume 444초(2026-12-19 20:24\~21:05, 펜스 포함 provision 3번, [배포 기록](deploy-history.md#2026-12-19-main-배포와-fence-포함-pauseresume-리허설pr-132-병합본-4e6e154)). 펜스 전 구현: pause 907초·resume 466초(2026-12-19, `ops/reports/load-20261219003724/scale-pause.md`, 이력). 전환 전: pause 5.8분·resume 4.7분(P2), pause 6.0분·resume 4.5분(P4b) — `docs/runbook/deploy-history.md`의 "운영 명령" 표와 "실제 배포 기록(P4b…)" 표.

## 구버전 합성 상환 흐름 복구

재생 실패 사유가 `ambiguous_scheduled_debit`이면 기존 대출에서 재생을 새로 시작하지 않는다. 회차 키가 없는 자동이체와 별도 지연 납부를 날짜·금액만으로 구분할 수 없다. 기존 대출·재생 ID를 보관하고 스케줄, 충당액·잔액, 변경 이력과 연락 기록을 읽기 전용으로 확인한다. 거래 삭제, 회차 키 소급 부여, 실패 주차 강제 완료를 하지 않는다.

데모를 이어갈 때는 같은 합성 업체로 **별도의 신규 합성 신청·대출**을 만들고 새 모니터링 동의와 재생 ID를 사용한다. 자동이체에 `scheduled_item_key`가 있는 새 흐름으로 26주를 재생한다. 출금 거래별 원금액과 실제 충당액이 일치하는지, 같은 연락이 중복되지 않는지, 실패한 원본 대출과 흐름이 그대로인지 대조한다. 이것은 실대출 마이그레이션이나 예전 약정의 복원이 아니다.

로컬 재현: `python -m pytest -q tests/orchestrator/test_monitoring_handlers.py -k stored_legacy_plan` (Mock API·메모리 저장소, Azure 호출 없음).

## smoke

`python -m ops smoke`는 VNet 안 smoke Job을 실행하고(`src/ops/smoke_checks.py`의 `build_checks`), 이어서 운영자 PC에서 콘솔 관문을 확인합니다. Job의 점검 항목은 다음 순서입니다.

| 점검 이름 | 함수 | 확인하는 것 |
|-----------|------|-------------|
| `dns:<호스트>` | `check_private_dns` | 서비스 호스트가 사설 주소로 풀리는지 |
| `chat:<모델>` | `check_chat` | 배포된 채팅 모델에 짧은 요청 |
| `blob` | `check_blob` | 데이터 Storage의 Blob 컨테이너 목록 조회 |
| `cosmos` | `check_cosmos` | Cosmos DB 데이터베이스 목록 조회 |
| `keyvault` | `check_keyvault` | Key Vault 비밀 목록 조회 |
| `health:policy` | `check_health` | 정책 엔진 상태 |
| `health:mockapi` | `check_health` | Mock API 상태 |
| `servicebus` | `check_servicebus` | Service Bus 토픽에 메시지 전송(Service Bus가 켜져 있을 때만) |
| `agent` | `check_agent` | Foundry 프롬프트 에이전트 생성·호출·삭제(capability host 경로 포함) |
| `decision` | `check_decision` | Decision-1.1(`decision-1-1`, `systemone`) 질문 1건 — 배포 확인용(USD 심사 경로는 2026-11-30부터 규칙 미분류 적요 분류에 같은 API를 호출) |
| `journey` | `check_journey` | 신청 → 심사역 대기 → 승인 → 모니터링 등록까지 신청 여정 |
| `consent` | `check_consent_deletion` | 동의 만료 → 삭제 증명 완료, 신청 문서 보존 |

- 점검 개수는 모델·호스트·Service Bus 상태에 따라 달라집니다. 실측: 24/24 통과(P5b, `docs/runbook/deploy-history.md`의 "실제 배포 기록(P5b…)" 표), 전환 직후 34/34(2026-12-19, `job-smoke-on31acj`). 이후 배포마다 성공(최근 2026-12-21, [배포 기록](deploy-history.md#2026-12-21-의존성-업데이트-반영-재배포pr-137153-5d3afc8d)).
- 2026-12-19부터 `journey`·`consent` 점검은 Service Bus `journey`·`consent` 큐에 메시지를 넣습니다. pause 중(Service Bus 없음)에는 이 두 점검이 실패하므로 `ops resume` 뒤에 돌립니다.
- `journey`는 실행마다 `smoke-<UTC 날짜>-<시각>` 신청을 만들고 Cosmos에 남깁니다.
- Job이 끝나면 App Gateway 상태를 봅니다. 테넌트 비용 자동화가 매일 밤 게이트웨이를 멈추고(2026-12-01 확인), 2026-12-20부터는 데모 사이에 운영자도 멈춰 두므로 `Stopped`이면 시작하고 "App Gateway가 멈춰 있어 다시 시작했습니다."를 출력합니다(`src/ops/console_access.py`의 `ensure_gateway_running`, 약 6분). 그래서 콘솔을 쓰기 전에는 `ops smoke`부터 돌립니다.
- 콘솔 관문은 `src/ops/console_gate.py`가 확인합니다(운영자 IP가 `CONSOLE_IP`와 다르면 403. WAF IP 규칙을 끈 데모 비밀번호 모드에서는 로그인 화면이 열림).
- 실패 원인별 대응은 [troubleshooting](troubleshooting.md)을 봅니다.

## 규칙·규정 해설 게시

VNet 안 `job-rules`가 실행합니다. eval 이미지에 든 원문만 올리므로 원문을 바꿨으면 먼저 `python -m ops deploy eval`을 합니다.

| 명령 | 용도 |
|------|------|
| `python -m ops rules publish <version> [--current <product_version>]` | 규칙 게시. `MANUAL_SEARCH_ENDPOINT`가 있으면 해설도 WORM에 올리고 색인합니다. 포인터를 옮긴 뒤 해설 단계가 실패하면 게시 결과를 출력한 뒤 종료 코드 1로 끝나고 오류에 포인터 변경 내용이 담깁니다 |
| `python -m ops rules manual <version>` | 해설만 개정 게시·색인(`published.json`의 `revision`·해시를 PR로 먼저 올림). 규칙 Blob·포인터는 건드리지 않습니다 |
| `python -m ops rules index <version>` | 인덱스를 잃었거나 어긋났을 때 WORM의 현재 개정 Blob에서 다시 색인합니다(Blob은 쓰지 않음) |
| `python -m ops rules status` | 규칙은 카탈로그와 `published.json` 해시만 비교하고(Blob·포인터는 목록 출력), 해설은 Blob·개정·문서 수(코드 수 × 3)를 비교해 `drift`에 보고합니다. 해설 점검이 실패하면 `manual.error`에 담고 규칙 상태는 그대로 출력합니다 |

`publish`와 `manual`의 사전 점검은 추적 변경 없음·HEAD ⊆ `origin/main`·로컬 해시와 `published.json` 일치입니다. 해설 검색이 어긋나도 판정과 채팅은 막히지 않습니다(해설 없이 답하고 `officer_chat manual_unavailable` 로그). 처음 켜는 순서는 [deploy](deploy.md#규정-해설-최초-전환)입니다.

## 평가(eval)

- **결과**: `eval/reports/<실행 이름>/`의 `summary.json`(전체 수치), `report.md`(한국어 리포트, 실패 유형 카탈로그, 사람 검토 표본, 한계),
  `calls.jsonl`(호출 계측). Job은 같은 파일을 Blob `eval-reports/<실행 이름>/`에도 올립니다.

```powershell
python -m evals --fake --out $env:TEMP\eval-fake    # 로컬 회귀(모델 호출 없음, 같은 형식의 리포트)
python -m ops window open --acr                     # 평가 이미지 빌드에만 필요
python -m ops deploy eval                           # az acr build → SERVICE_EVAL_IMAGE_NAME → provision(job-eval 갱신)
python -m ops window close
python -m ops eval --suite all                      # Job 시작 → 종료 대기 → Log Analytics에서 리포트 복원 → eval/reports/
python -m ops eval --collect <실행 이름>            # 회수만 다시(로그 수집 지연으로 복원 실패했을 때)
python -m ops gateway probe --mode throttle         # AI 게이트웨이 토큰 한도(429) 재현 → eval/reports/<실행>/probe.json
python -m ops gateway probe --mode unsafe           # 콘텐츠 차단(403) 재현. 재현 안 되면 종료 코드 2
$env:PYTHONPATH='src'; python -m evals.usd_lead_time --out eval\reports\usd-lead-<시각>   # 조기경보 리드 백테스트(로컬, 모델 호출 없음, 약 40초)
```

- 산출물은 `eval/reports/<실행 이름>/`에 저장됩니다. 현행 USD 실측 실행은 분류 `eval/reports/job-eval-xv9ktac/report.md`(규칙 vs Decision-1.1 운영 구성), 심사·안전성 `eval/reports/job-eval-vt80bia/report.md`, 조기경보 `eval/reports/job-eval-5qk0rop/report.md`(둘 다 2026-12-02), 측정 보정 재측정 `eval/reports/job-eval-e7rglss/report.md`(2026-12-28, 주입 전달 기록·경보 본문 금지 표현 검사, 모델 비교 기준선), 조기경보 리드 백테스트 `eval/reports/usd-lead-20261202113554/report.md`(2026-12-02, eBay·Qoo10 채널과 플랫폼별 반품·취소율 반영 재실행)입니다. 리드 백테스트는 usd-v2 승인 셀러 12명 × 시나리오 9개 × 충격 시점 0·28·56일 × 시드 3개(stable은 0일만, 26주, 900경로)를 결정적 탐지기로 재생해 첫 경보·지속 경보와 첫 미납 회차의 간격, 정밀도, 회복·무충격 오경보를 셉니다. 13·26·39·52주 관찰 기간 민감도 표도 붙습니다(`--weeks`, `--seeds`, `--horizons`, 약 15분). 분류 규칙 기준선 `eval/reports/job-eval-g4nnrya/report.md`는 이력, `eval/reports/job-eval-9imbutm/report.md`는 KRW 기준(이력)입니다.
- `ops eval --suite`의 값은 `all`, `classify`, `underwriting`, `early_warning`, `safety`입니다(`src/ops/cli.py`의 `EVAL_SUITES`).
- `python -m ops eval compare <실행> [<실행> …]`은 끝난 평가 실행들의 `eval/reports/<실행>/summary.json`을 기준선과 비교해 분석 모델 후보를 고르고 비교 리포트 경로를 출력합니다(`src/ops/model_compare.py`). 후보가 없으면 "교체 없음"입니다.
- 결과 해석과 한계는 리포트의 한계 절과 [deploy-history](deploy-history.md)의 P6a 절을 봅니다.
- `ops gateway probe`는 eval Job으로 프로브를 돌려 AI 게이트웨이 동작을 확인합니다(`--mode all|throttle|unsafe`, 기본 `all`; `--collect <실행>`으로 끝난 결과만 회수). 프로브 모드에서는 클라이언트 429 재시도를 꺼서 APIM의 429가 그대로 보입니다. `AI_GATEWAY_ROUTING`이 켜져 있어야 합니다([deploy](deploy.md#ai-게이트웨이-켜기끄기)). 평가 리포트의 게이트웨이 줄은 "콘텐츠 차단 N건, 토큰 한도 N건"으로 요약합니다.
- APIM이 비정상일 때의 롤백 빠른 경로(앱 설정 `AI_GATEWAY=off` 직접 변경)는 [deploy](deploy.md#ai-게이트웨이-켜기끄기)를 봅니다.
- 게이트웨이 로그(`ApiManagementGatewayLogs`)와 에이전트별 토큰 지표(AppMetrics `Total Tokens`, `Properties.agent`)는 Log Analytics에서 봅니다. TPM을 바꿀 때는 지표의 1분 피크를 기준으로 `infra/resources.bicep`의 `gateways` 표를 고칩니다.

## 운영 지표·장애 주입

```powershell
python -m ops load                                              # 측정 배치(기본 48건=균형 격자 전체) → ops/reports/load-<시각>/
python -m ops load --budget 20                                  # 비용 가드 한도 상향(기본 $8, 최대 $30)
python -m ops load --count 48 --interval 2 --replays 10 --budget 30   # 혼합 부하: 신청 + 사후 재생 10건
python -m ops fault run source-flaky                            # 장애 ① → ops/reports/fault-<시각>/
python -m ops fault run policy-down                             # 장애 ②
python -m ops fault status                                      # 장애 토글 상태
python -m ops metrics --run load-<시각> --fault-runs fault-<…> fault-<…>   # report.md·metrics.json
```

- `ops load`의 `--count`는 1\~48(기본값은 균형 격자 크기 `len(LOAD_GRID)`), `--interval`은 제출 간격(초, 기본 15)입니다. 결과는 `ops/reports/load-<시각>/`에 저장되며, 최신 측정 실행은 `ops/reports/load-20261219022222/report.md`(Service Bus·ACA 런타임, R21 재측정, USD 균형 48건, `--budget 20`)이고, 같은 런타임 첫 회차 `load-20261219003724`, Durable 마지막 회차 `load-20261209004615`, `load-20261130104720`(USD 첫 균형 48건)·`load-20261128132033`(USD 전환 전)·`load-20261102110233`(24건)은 이력입니다. 처음 3건(표본)으로 비용 가드가 예상 비용을 계산하고, 한도를 넘거나 대기 시간 안에 끝난 표본이 없어 추정할 수 없으면 나머지 제출을 멈춥니다. 한도는 기본 $8(`BUDGET_GUARD_USD`)이고 `--budget`(Job 환경 변수 `OPS_BUDGET_USD`)으로 $30까지 올립니다. USD 48건은 약 $13.5(2026-12-09 $13.46)가 들어 기본 한도로는 중간에 멈춥니다.
- `--replays N`(0\~20, Job 환경 변수 `OPS_REPLAYS`)은 표본 가드를 통과한 직후 재생 가능한 대출 N건에 26주 사후 재생 시작 명령을 콘솔 재생 버튼과 같은 모양으로 `monitoring-replay` 큐에 보냅니다. 상환 완료·상환 확인 대기·재생 중·결정 대기 대출은 고르지 않습니다. 가능 대출이 모자라면 있는 만큼만 보내고 요약(`summary.json`의 `replays`)과 보고서 "혼합 재생" 줄에 요청·발송 수와 신청 대기 종료 시점 재생 상태를 남깁니다. 가드가 제출을 멈추면 재생도 보내지 않습니다.
- 단계 성공률(SLO2)은 에이전트 단계(`classify`, `assess`)만 셉니다. 데이터 수집은 결정적 코드라 2026-11-30부터 에이전트 단계에서 뺐습니다(`src/orchestrator/journey/metering.py`). 그 전에 저장된 신청은 수집 단계가 degraded로 남아 있어 `ops metrics`가 그대로 셉니다. 분류 단계는 결정 모델·보조 분류 호출이 하나라도 실패하면(`decision_errors + fallback_errors > 0`) `degraded`로 기록되어 성공에서 빠집니다(2026-12-28부터, 그 전에는 `ok`).
- `ops fault run <시나리오>`는 장애를 켜고 신청을 제출한 뒤 `finally`에서 원복합니다. 시나리오는 `source-flaky`, `policy-down`, `analyst-overload`입니다. `analyst-overload`는 APIM `gw-analyst` 제품 정책의 TPM을 25,000으로 낮추고 24건(5초 간격)을 넣은 뒤 원래 값으로 되돌립니다(`src/ops/overload.py`).
- `python -m ops fault tpm [<값>]`은 `gw-analyst` TPM을 보여 주거나 바꿉니다(바꾼 뒤 다시 읽어 확인). 손으로 바꿨다면 `infra/resources.bicep`의 `gateways` 값으로 되돌리거나 다음 프로비저닝으로 복원합니다.
- `ops metrics`의 `--recollect`는 job-ops로 신청 상태를 다시 수집하고, `--fixed-monthly-usd`는 Cost Management 대신 고정비(월, USD)를 직접 넣습니다.
- 장애를 수동으로 켜고 끄는 명령(`src/ops/cli.py`): `python -m ops fault source flaky|off`, `python -m ops fault policy on|off`.
- **장애 토글 확인**: `python -m ops fault status`는 `source: off|flaky`, `policy: off|unavailable`, `analyst-tpm: <값>`을 한 줄씩 출력합니다. 시연이나 측정 전에 둘 다 `off`인지 확인합니다. 켜진 채 남았으면 `python -m ops fault source off` / `policy off`(또는 `azd provision`)로 원복합니다.
- `source-flaky`가 켜져 있는 동안에는 콘솔 차주 시뮬레이터 재생이 실패합니다.

## 시스템 상태 화면

콘솔 한 화면으로 "시스템이 지금 안정적인가"를 판단하고, 깊은 조사는 항목마다 붙은 Azure 포털 링크로 넘깁니다(설계: [spec](../superpowers/specs/2026-12-03-system-health-design.md)). 콘솔은 판정과 핵심 수치까지만 보이고 재시작·스케일 같은 조치는 하지 않습니다.

### 메뉴 위치와 설정

- 사이드바 `Ops metrics` 바로 아래 `System health`(한국어 "시스템 상태", `/system`)입니다. 접근 권한은 `/ops`와 같습니다(심사역·감사자).
- 화면은 네 부분입니다: 요약 배지(`/system/summary`), 아키텍처 흐름도(`/system/flow`), 에이전트별 표(`/system/agents`), 경보 조건과 최근 예외(`/system/alerts`). 부분마다 따로 불러오므로 한 부분이 느리거나 실패해도 다른 부분은 그려집니다. 60초마다 자동 갱신하고 `새로 고침` 버튼도 있습니다. 기간은 최근 1시간(기본)·24시간·7일 중에서 고릅니다.
- 콘솔 환경 변수 `MONITOR_WORKSPACE_ID`(Log Analytics 작업 영역)와 `MONITOR_SCOPE`(조회할 리소스 그룹 범위)가 둘 다 있어야 켜집니다. 하나라도 없으면 `/system`은 404 `system health not configured`를 돌려주고 사이드바 메뉴는 그대로 보입니다. 포털 링크용 `MONITOR_APPI_ID`(App Insights)·`MONITOR_WORKBOOK_ID`(Workbook)·`MONITOR_APIM_ID`(APIM)는 없으면 해당 링크만 빠집니다.
- 콘솔 관리 ID `id-console`에 리소스 그룹 범위 Monitoring Reader가 있어야 조회됩니다(`infra/`, [architecture](../architecture.md)의 콘솔 행). 모든 조회는 읽기 전용입니다.
- 조회 결과는 (부분, 기간) 단위로 60초 동안 프로세스 메모리에 캐시하고, 같은 조회가 진행 중이면 새로 내지 않고 그 결과를 같이 씁니다. 제한 시간 10초는 조회 하나가 아니라 부분(섹션) 전체의 마감입니다. 그 안에 끝나지 않은 조회는 실패로 보고 그 조회에 기대는 부분만 회색으로 그립니다. 레플리카가 여럿이면 각자 캐시하므로 레플리카마다 값이 조금 다를 수 있습니다([한계](../limitations.md#운영관측)). APIM 조회 결과는 흐름도와 에이전트 표가 같은 것을 공유합니다(기간별 공유 캐시). 대개 같으며, 스냅숏 만료 경계나 조회 실패 직후에는 최대 한 갱신 주기(60초) 동안 어긋날 수 있습니다.

### 배지 의미

| 배지 | 뜻 |
|---|---|
| ● 정상(초록) | 판정에 쓸 데이터가 있고 이상·주의가 없음 |
| ▲ 주의(주황) | 실패율·429 비율이 기준을 넘었거나 Resource Health가 `Degraded` |
| ■ 이상(빨강) | Resource Health `Unavailable`, 화살표 실패율 5% 초과, 또는 충족된 경보 조건(대응 노드를 이상으로 올림) |
| ◌ 데이터 부족(회색) | 표본이 모자라거나 데이터가 없음. 핵심 노드(Console·Orchestrator·APIM·Foundry) 중 하나라도 회색이면 전체 배지는 "정상" 대신 "데이터 부족"입니다. 이상·주의가 있으면 그것이 우선합니다 |
| ◌ 일부 조회 실패(회색) | 그 부분의 조회가 실패함. 실패한 부분의 요약 숫자는 "—"로 보이고 초록으로 그리지 않습니다 |

- 데이터 없음·조회 실패·표본 부족·Service Bus 일시 정지는 회색이며 이상·주의로 세지 않습니다(Resource Health가 `Available`인 노드는 표본이 적어도 초록입니다).
- 전체 배지는 시스템 신호(노드·화살표·에이전트 시스템 열·충족된 경보)만으로 정합니다. 에이전트 품질 주의는 배지와 분리해 옆에 "품질 주의 N개"로 따로 보입니다. 그 밖에 충족된 경보 조건 수, Resource Health `Available` 리소스 수/전체, 마지막 갱신 시각이 있습니다.
- Service Bus는 평상시 일시 정지(네임스페이스 삭제, [일시 정지·재개](#일시-정지재개))라서 회색 "일시 정지"로 보입니다.
- Container Apps(`console`·`policy`·`mockapi`)와 모델 배포는 Azure Resource Health가 상태를 알려 주지 않습니다. 이 노드들은 App Insights 신호만으로 판정하고 Resource Health 포털 링크가 없습니다. 모델 노드는 APIM → 모델 화살표 신호로만 판정합니다.

### 판정 기준

숫자는 `src/console/system_rules.py` 상수 한 곳에만 있고, 경보 4개의 이름·창·KQL은 `src/shared/ops_alerts.json` 하나에서 정합니다(bicep과 콘솔이 같은 파일을 읽으므로 화면과 경보 메일의 기준이 어긋나지 않습니다).

이 4개와 별도로 `alert-law-daily-cap`이 `log-<접미사>` 일일 상한(2 GB) 도달을 알립니다(콘솔 화면에는 없음). 상한에 닿으면 다음 재설정 시각까지 수집이 멈추고, 위 경보와 콘솔 화면도 빈 데이터라 조용해집니다. 급할 때는 `az monitor log-analytics workspace update -g rg-<환경> -n log-<접미사> --quota -1`로 풉니다. 다음 `azd provision`(`ops pause`·`ops resume` 포함)이 상한을 다시 2 GB로 되돌리므로, 원인을 줄인 뒤에 재배포합니다.

`alert-worker-data-403`(15분, 콘솔 화면에는 없음)은 워커 관리 ID 6개의 Cosmos·Key Vault·Blob 쓰기/삭제·Foundry 403을 셉니다(`agent-assess`의 Blob 삭제 403은 job-wake가 다시 지우는 의도한 경로라 제외). 울리면 경보 쿼리 결과의 `svc`·`who`·`op`로 어느 역할(`az identity list -g rg-<환경> --query "[].{n:name,p:principalId}"`)이 무엇을 거부당했는지 보고, `infra/worker-data-grants.json` 매트릭스에 그 칸을 더할지 코드 경로가 잘못됐는지 판단합니다. 매트릭스를 바꾼 뒤에는 provision과 `python -m ops rbac workers status`로 확인합니다.

`alert-gateway-throttle`(1시간, APIM 429 비율 > 5%·표본 ≥ 20)은 대개 에이전트 제품의 TPM 한도(`OpenAITokenLimitExceeded`)가 원인입니다. 멈춘 사후 재생(장애·한도 등으로 쌓인 것)을 다시 이어 갈 때는 **한 건씩** 재개하고, 앞 건이 다음 일시 정지나 완료에 닿은 뒤 다음 건을 재개합니다. 2026-12-29에 4건을 동시에 재개하자 조기경보 조사가 1분 186K로 `gw-early-warning` 150K를, 추심 제안이 1분 10.5K로 `gw-collections`(당시 10K)를 넘어 호출 210회 중 65회가 429였고 이 경보가 울렸습니다. 재시도·폴백이 흡수해 단계 실패는 없었지만 토큰과 시간이 늘어납니다([배포 기록](deploy-history.md#2026-12-29-게이트웨이-429-경보-분석-추심-제안-기록-경합-수정gw-collections-20k)).

| 대상 | 주의(▲) | 이상(■) | 회색 |
|---|---|---|---|
| 노드 | Resource Health `Degraded`, 또는 실패율 > 1%(표본 ≥ 20) | Resource Health `Unavailable`, 또는 대응 경보 조건 충족 | Resource Health 상태가 없거나 `Unknown`이면서 표본 < 20. `Available`이면 표본이 적어도 정상(초록)입니다 |
| 화살표 | 실패율 > 1%(표본 ≥ 20) | 실패율 > 5%(표본 ≥ 20) | 표본 < 20(호출 0 포함). 신호가 없는 Foundry → AI Search는 늘 회색입니다 |
| 에이전트(시스템) | 429 비율 > 5% 또는 실패율 > 1%(표본 ≥ 20) | — | 표본 < 20 |
| 에이전트(품질) | 채택률 < 95%. `underwriting-reviewer`는 첫 라운드 통과율 < 80% | — | 표본 < 10이면 색 없이 "표본 부족" |

- 노드와 에이전트는 실패율만으로는 이상이 되지 않습니다. 노드가 이상이 되는 길은 Resource Health `Unavailable`과 충족된 경보 조건입니다.
- **무엇을 실패로 세는지는 원천마다 다릅니다.** 요청 기반 노드(Console·Policy·Mock API·APIM의 `AppRequests`)는 4xx 클라이언트 오류를 429만 빼고 실패로 세지 않습니다. 앱 쪽 4xx(검증 실패·없는 리소스)는 시스템 불안정이 아니기 때문입니다. 이 쪽에서 429는 실패입니다. 에이전트 행과 Foundry → APIM·Orchestrator → APIM(Decision) 화살표(게이트웨이 로그)는 응답 코드 5xx만 실패로 세고, 429와 차단(401·403)은 실패와 따로 셉니다(429는 429 비율, 401·403은 "차단"으로 에이전트 행에만 보입니다. 화살표는 호출·실패 두 값만 가집니다). APIM → 모델 화살표는 모델 백엔드 응답 코드(`BackendResponseCode >= 500`)를 실패로 셉니다. 의존성 화살표(Cosmos·Policy·Mock API·Blob·Key Vault 등)도 요청 기반 노드와 같은 규칙으로 4xx를 429만 빼고 실패로 세지 않습니다. Cosmos SDK의 교차 파티션 쿼리 계획 협상(400)이나 Foundry의 "없음" 확인(404) 같은 정상 응답 때문에 화살표가 이상이 되지 않게 하려는 것입니다. 단, 의존성 화살표에서 같은 작업(`OperationId`)이 같은 이름으로 35초 안에 다시 호출한 429는 재시도로 회복된 것으로 보고 실패에서 빼 "재시도"로 따로 셉니다(에이전트 런타임 백오프 상한 30초 + 여유). APIM의 429 비율에는 이 건도 들어 있습니다. Application Gateway 화살표는 HTTP 5xx입니다. Orchestrator 노드는 워커(`wk-*` Container Apps)와 `job-wake` 잡의 리소스 상태, 그리고 워커 역할이 부른 의존성 화살표(Service Bus → Orchestrator, Orchestrator → Cosmos·Foundry·Policy 등)의 호출·실패를 합쳐 판정합니다. 워커는 `AppRequests`를 내지 않기 때문입니다. 그 밖의 노드(Cosmos·Blob·Service Bus 등 요청 역할이 없는 것)는 들어오는 화살표의 호출·실패를 합쳐 판정합니다.
- 화살표의 점선은 호출이 0이라는 뜻이 아니라, 처음부터 선택적인 연결(Orchestrator → APIM Decision, Foundry → AI Search, Orchestrator → Service Bus)을 나타내는 고정 모양입니다. 호출이 없는 화살표는 점선 여부와 상관없이 회색입니다.
- 경보 4개는 에이전트 단계 실패율(1시간), Policy 서킷 open(15분), APIM 429 비율(1시간), 런타임 예외(`wk-*`·`job-wake`의 `AppExceptions` ≥ 3건, 1시간)입니다. 충족 여부는 각 경보의 창(`window`)으로 따로 계산합니다. 충족된 경보는 대응 노드(에이전트 단계·런타임 예외 → Orchestrator, `apim-*` → APIM, Policy 서킷 → Policy)를 이상으로 올립니다. 노드 표본 기준(≥ 20)이 경보 기준(예: 런타임 예외 ≥ 3건)과 달라 경보가 울리는데 노드가 초록인 일을 막으려는 것입니다. 워커는 처리 실패를 경고 로그로 남기고 메시지를 포기(abandon)하므로 `AppExceptions`에는 스팬 안에서 난 예외만 잡힙니다. 반복 실패는 Service Bus DLQ 경보 `alert-sb-deadletter`(`infra/modules/servicebus.bicep`)와 Container Apps 로그로 봅니다([문제 해결](troubleshooting.md#service-bus--aca-런타임)). 런타임 예외 경보는 SDK가 재시도로 회복한 일시 장애(예: job-wake 시작 시 Cosmos 연결 시간 초과)에도 울립니다. 진단 순서는 [문제 해결](troubleshooting.md#alert-runtime-exceptions-경보가-울렸을-때)을 봅니다.
- 에이전트 표의 TPM 사용률은 선택 기간의 토큰 합 ÷ (기간 분 × 에이전트 TPM 한도)입니다. 에이전트별 호출·429·차단·p95는 APIM 구독 이름(`gw-*`)으로 나눕니다. 표는 `src/console/system_rules.py`의 `AGENTS` 전체를 보이므로 USD 경로가 부르지 않는 `data-assembly`(`gw-data-assembly`) 행도 있고, 호출이 없으면 회색으로 남습니다(품질 신호는 없음). `txn-classifier`는 Decision-1.1 호출을 센 행이 하나 더 붙습니다.
- 최근 예외는 선택한 기간(1시간·24시간·7일)을 따르는 상위 10개(역할·예외 종류별 건수)입니다.
- 화살표 라벨은 두 줄입니다. 윗줄은 기간 내 호출 수(1만 건부터 `65.1k건`처럼 줄임), 아랫줄은 실패율입니다. 재시도로 회복된 429가 있으면 아랫줄이 `0.4% · 재시도 77`처럼 바뀌고, 툴팁에 "재시도로 회복된 429 N건"이 붙습니다. 정확한 호출 수는 라벨에 마우스를 올리면 보입니다. 호출이 많아도 실패가 없으면 `0.0%`입니다.
- 노드 라벨은 Resource Health가 `Unavailable`·`Degraded`이면 실패율·429 비율 대신 그 상태("사용 불가"·"성능 저하")를 보입니다. 색을 정한 원인을 먼저 보이려는 것입니다. 예: APIM Developer SKU는 플랫폼 업그레이드 중 Resource Health가 `Unavailable`("Upgrading", Transient)이 되어 트래픽 실패가 없어도 APIM 노드와 전체 배지가 이상이 됩니다(2026-12-04 00:03 KST 관측).

### 품질 신호: 24시간 고정과 합성 트래픽

- 품질 신호는 기간 선택과 상관없이 **최근 24시간 고정**입니다(열 머리에 기간을 적었습니다). 데모 환경은 트래픽이 적어 1시간으로 자르면 품질 표가 대부분 비기 때문입니다.
- 지표는 채택률(에이전트 결과가 쓰인 비율 = 1 − 결정적 폴백·템플릿 대체 비율)에 에이전트별 보조 지표 하나를 더한 것입니다. `underwriting-reviewer`만 채택률 대신 첫 라운드 통과율을 씁니다. 표본이 10 미만이면 판정하지 않고 "표본 부족"으로 둡니다.
- Cosmos 문서에서 세는 품질 신호(분류·심사·조기경보·추심·동의 안내·이의 회신)는 홈 목록과 같은 기준으로 합성 트래픽(부하·장애 주입·smoke 신청)을 뺍니다. 의도적 실패가 채택률을 왜곡하기 때문입니다. 반면 App Insights·APIM에서 오는 시스템 신호(흐름도·에이전트 시스템 열·예외)는 트래픽을 나눌 수 없어 합성 트래픽을 포함합니다. 부하 시험이나 장애 주입 중에는 같은 에이전트 행에서 시스템 신호와 품질 신호의 표본이 다를 수 있습니다(화면 도움말에도 적혀 있습니다).
- 조기경보의 주간 기록에는 시각이 없어, 최근 24시간에 갱신된 대출의 주간 기록 전체를 셉니다([한계](../limitations.md#운영관측)).

### Foundry 그룹(흐름도)

흐름도의 `Foundry` 노드는 접히지 않는 그룹 상자이며, 처음부터 펼친 에이전트 타일을 네 줄로 보입니다: 신청 심사(`txn-classifier`·`underwriting-analyst`·`underwriting-reviewer`), 사후(`early-warning-investigator`·`collections-agent`·`consent-notice-agent`), 콘솔(`officer-assistant`·`console-translator`), 미사용(USD 경로)(`data-assembly`·`grievance-reply-agent`). **타일 색은 에이전트 표 행과 같은 시스템 판정**(`agent_system_level`, 위 "판정 기준"의 에이전트(시스템) 기준과 동일)이라 같은 기간이면 흐름도 타일과 표 행의 색이 어긋나지 않습니다.

- **품질 ▲ 표식:** 품질이 주의(채택률이 목표 미만)인 타일에만 모서리에 작은 "품질 ▲"를 붙입니다. 타일 색 자체는 바꾸지 않습니다. 품질이 정상·표본 부족이거나 품질 신호가 아예 없는 에이전트(`data-assembly`)는 표식이 없습니다. **미사용 줄 타일에는 품질 표식을 붙이지 않습니다** — `grievance-reply-agent`는 USD 경로에서 응답이 늘 템플릿 대체라, 표본이 쌓이면 채택률 0%로 거짓 경보가 나기 때문입니다.
- **그룹 머리의 품질 줄은 네 가지 상태가 있습니다.** (1) 에이전트 섹션의 같은 기간 결과가 캐시에 아직 없거나 조회에 실패했으면 회색 "품질 —"(아직 모름). 화면을 처음 열 때는 흐름도와 에이전트 섹션이 함께 로드되므로 첫 그림에는 "품질 —"가 보이고, 다음 자동 갱신(60초) 때 에이전트 섹션 캐시가 채워지면 다른 상태로 바뀔 수 있습니다. (2) 주의인 에이전트가 있으면 "품질 ▲N"(N은 주의 에이전트 수). (3) **에이전트 섹션이 로드됐고 주의 에이전트가 0이면 품질 줄 자체가 보이지 않습니다**(빈 줄이나 "품질 ▲0"이 아니라 줄이 통째로 없음) — 이는 모든 에이전트가 품질 목표를 만족한다는 뜻이며, 줄이 없다고 해서 로딩이 멈춘 것이 아닙니다. (4) **게이트웨이(APIM) 조회가 실패해 타일이 모두 회색 "조회 실패"로 바뀌면, 품질 섹션에 캐시된 주의 결과가 남아 있어도 품질 줄은 회색 "품질 —"로 보입니다**(줄이 아예 없어지지 않습니다) — 게이트웨이를 못 읽어 타일 자체를 못 믿는 때에, 지난 캐시만으로 "모두 정상"처럼 줄이 사라지면 실제로 있던 품질 주의를 놓칠 수 있기 때문입니다.
- **미사용 줄:** `data-assembly`·`grievance-reply-agent`는 늘 미사용 줄에 있습니다. 호출이 0건이면 회색 "미사용"으로 보이고 그룹 머리 "미사용" 칸에 셉니다. 호출이 생기면(예상 밖 트래픽) 다른 타일과 같은 규칙으로 판정해 정상·주의·표본 적음 중 하나로 보이며 미사용 칸에서 빠집니다.
- **표본 적음 칸:** 미사용 줄이 아닌 에이전트가 회색(호출 20건 미만, 0건 포함)이면 그룹 머리 "표본 적음" 칸에 셉니다. 타일에는 회색 ◌와 실제 호출 수가 그대로 보입니다. 1시간 범위의 한산한 시간대에 흔하므로 "정상"과 섞이지 않도록 따로 셉니다. 활성 줄(신청 심사·사후·콘솔) 에이전트의 호출 0건은 "미사용"이 아니라 이 "표본 적음"입니다.
- **타일 클릭:** 타일을 누르면 에이전트 표의 해당 행(`#agent-<이름>` 앵커)으로 이동합니다. `AI 게이트웨이(APIM)` 노드의 `#agents` 링크는 그대로 있습니다.
- **그룹 머리 카운트는 배지에 들어가지 않습니다.** "Foundry · 정상 N · 주의 N · 표본 적음 N · 미사용 N · 품질 ▲N"은 표시용 요약일 뿐이고, 전체 배지·"품질 주의 N개"는 기존처럼 노드·화살표·에이전트 표 행 수준으로만 정합니다. 그룹 상자 색도 타일 상태를 다시 섞지 않고 기존 Foundry 노드 판정(Resource Health + 들어오는 화살표)을 그대로 씁니다.
- **`Console → Foundry` 화살표:** `officer-assistant`·`console-translator`는 콘솔이 Foundry를 직접 부르므로 흐름도에 화살표가 하나 더 있습니다(`Orchestrator → Foundry`와 별개). 원천은 `AppDependencies`의 `AppRoleName == "console"`이고 `Target`에 `services.ai.azure.com`이 들어간 행입니다. **실데이터 확인(2026-12-04, `log-amalend` 작업 영역, 최근 1일):** 63건으로, 콘솔이 Foundry를 직접 호출하고 있음을 확인했습니다(`AppRoleName=console`, `Target=ais-<접미사>.services.ai.azure.com`). 의존성 행이 없거나 표본이 20건 미만이면 다른 화살표와 같은 규칙으로 회색 점선입니다.

### 조회 실패와 포털 조사

1. 화면에서 회색 ◌ "일부 조회 실패"나 "조회 실패"가 보이면 그 부분의 숫자를 믿지 말고(요약 숫자는 "—") 포털에서 직접 봅니다. 초록이 아니라는 것이 곧 이상이라는 뜻은 아닙니다.
2. 행·노드 옆 링크로 넘어갑니다. 에이전트 행은 해당 KQL이 채워진 App Insights 로그와 Workbook, 노드는 그 리소스의 포털 개요 화면(왼쪽 메뉴의 Resource Health에서 상태 이력)이고 APIM은 APIM 화면입니다. 화면 위쪽 `App Insights 열기`·`워크북 열기`는 전체 단위입니다. Container Apps·모델 배포 노드는 Resource Health 목록에 없어 리소스 링크가 없으므로 App Insights 로그와 Container Apps 화면을 직접 엽니다.
3. 부분 하나가 계속 실패하면 원인을 좁힙니다. (1) 콘솔 관리 ID의 Monitoring Reader가 리소스 그룹 범위에 있는지, (2) `MONITOR_*` 환경 변수가 맞는지, (3) 콘솔 로그(로거 `console.system`)의 `system health query failed name=… error=…` 경고에서 부분 이름과 오류 종류(시간 초과는 `timeout`)를 봅니다. 품질 신호 실패(Cosmos)는 [한계](../limitations.md#운영관측)의 배포 뒤 확인 항목을 봅니다.
4. 경보 메일이 왔다면 화면의 "경보 조건"에서 같은 조건이 충족됐는지 확인한 뒤, 대응 노드·에이전트 행의 링크로 로그를 엽니다.

## Azure SRE Agent(선택)

경보 원인 조사를 Azure SRE Agent에 맡겨 볼 때 씁니다. 상시 비용이 있어(아래) **필요할 때 만들고 끝나면 지우는** 방식을 권장합니다. 정의는 모두 코드에 있어 같은 명령으로 다시 만들 수 있습니다.

| 파일 | 내용 |
|------|------|
| `infra/sre-agent/main.bicep` | 구독 범위. `rg-<env>-sre` 그룹과 모듈 호출 |
| `infra/sre-agent/modules/identity.bicep` | 사용자 할당 ID `id-sre-<env>` |
| `infra/sre-agent/modules/agent.bicep` | 에이전트 `sre-<env>`(`Microsoft.App/agents@2025-05-01-preview`), 자체 텔레메트리(`log-sre-<env>`·`appi-sre-<env>`), 본 환경 App Insights·Log Analytics 커넥터, 운영자 SRE Agent Administrator |
| `infra/sre-agent/modules/target-roles.bicep` | 본 환경 그룹(`rg-<env>`)에 Reader·Log Analytics Reader(사용자 할당 ID·시스템 ID 둘 다) |
| `infra/sre-agent/automations.json` | 인시던트 플랫폼(Azure Monitor), 하위 에이전트 `alert-investigator`, 경보 필터(Sev0\~2 → 자동 조사), 일일 점검 작업(`0 0 * * *`, UTC로 보임 = KST 09:00) |

기본값은 권한 `Low`(읽기 전용)·모드 `Review`(조치 전 승인)·월 사용량 상한 500 AAU입니다(`main.bicep` 파라미터).

> **라이브 상한은 1500 AAU입니다(2026-12-29).** 상한을 넘어 멈춘 에이전트를 발표 때까지 쓰려고 2026-12-28에 ARM PATCH로 `monthlyAgentUnitLimit`를 1000으로 올리고 다시 시작했습니다. 그날 조사 5건 뒤 1001.55 AAU로 다시 멈췄고(`stopReason: AgentUnitExceededLimit`), 12-29에 같은 방법으로 1500으로 올려 다시 시작했습니다(`ops sre check` 전부 통과). 멈춘 동안에는 Sev0\~2 경보 자동 조사와 일일 점검이 돌지 않으므로, 경보를 기대했는데 스레드가 없으면 먼저 `runningState`·`stopReason`을 봅니다. Bicep 기본값 500은 새 환경용 안전값이라 그대로 두었으므로, `ops sre up`을 다시 실행하면 500으로 돌아갑니다(`ops sre up`에는 상한 인자가 없습니다). 올린 상한을 유지하려면 `az deployment sub create -f infra/sre-agent/main.bicep`에 `monthlyAgentUnitLimit=1500`을 더해 배포하고 `ops sre check`로 확인합니다(`ops sre up`은 다시 실행하지 않습니다). 상한은 정확히 끊기지 않아 조금 넘을 수 있습니다. 같은 날 경보 4건 자동 조사와 일일 점검 기록은 [`ops/reports/sre-investigation-20261228/README.md`](../../ops/reports/sre-investigation-20261228/README.md)에 있습니다(대화 원문은 `threads.json`, 이메일·구독 ID는 가림).

```powershell
$env:PYTHONPATH='src'
python -m ops sre up                              # Bicep 배포(약 4~8분) → 자동화 적용. 다시 실행해도 됩니다
python -m ops sre check                           # 에이전트·플랫폼·커넥터·역할·자동화 점검(실패 시 종료 코드 2)
python -m ops sre down --confirm rg-amalend-sre   # 본 그룹의 역할 할당 제거 → sre 그룹 삭제
```

- `up`은 두 단계입니다. (1) `az deployment sub create`로 Bicep 배포, (2) `automations.json` 적용 — 인시던트 플랫폼은 ARM PATCH, 나머지는 데이터 평면 `PUT {agentEndpoint}/api/v2/extendedAgent/{agents|incidentFilters|scheduledtasks}/{이름}`(토큰 대상 `https://azuresre.dev`)입니다. 형식은 microsoft/sre-agent `sreagent-templates`의 `apply-extras.sh`를 따릅니다.
- 인시던트 플랫폼을 바꾸면 에이전트가 수 분간 `InProgress`이고, 그동안 필터 PUT은 `IncidentPlatformConfigurationPending`으로 거부됩니다. `up`은 `Succeeded`까지 기다린 뒤 적용하며, 같은 설정이면 PATCH를 건너뜁니다.
- 인시던트 필터의 `handlingAgent`는 실제 하위 에이전트 이름이어야 합니다(`default`는 없음). 그래서 하위 에이전트를 먼저 만듭니다.
- 에이전트 엔드포인트는 해시가 붙은 이름(`sre-<env>--xxxx.xxxx.<region>.azuresre.ai`)이라 계산하지 않고 `properties.agentEndpoint`를 읽습니다.
- 포털: `https://sre.azure.com/#/agent/<구독>/rg-<env>-sre/sre-<env>`.
- **중지해도 과금됩니다.** 상시 비용은 에이전트가 있는 동안 계속 나가므로, 쓰지 않으면 `down`으로 지웁니다.
- `down`이 본 그룹의 역할 할당을 먼저 지우는 이유: 리소스 그룹을 지워도 다른 그룹(`rg-<env>`)에 준 역할 할당은 남아 주인 없는 할당이 됩니다. 주체는 에이전트의 ID와 사용자 할당 ID `id-sre-<env>`에서 찾으므로, `up`이 에이전트를 만들기 전에 실패했어도 할당이 남지 않습니다. 이미 지워졌으면 아무것도 하지 않습니다.
- `ops teardown`은 `rg-<env>-sre`가 있으면 `sre down`을 먼저 실행합니다. SRE 그룹은 본 그룹 밖에 있어 본 그룹을 지워도 남고 계속 과금되기 때문입니다.

## 비용 관리

`ops pause`로 Service Bus Premium을 지워도 아래 항목은 남습니다. 표는 README 원문(첫 실제 배포 기준 대략값)입니다.

| 항목 | 비용 | 비고 |
|------|------|------|
| Service Bus Premium 1 MU | 약 $677 | 쓰지 않을 때 `pause` |
| AI Search Basic | 약 $74 | Foundry 벡터 저장소·규정 해설 색인(`policy-manual`, 2026-12-23) |
| ACR Premium | 약 $50 | Private Endpoint 필요 |
| Private Endpoint 약 17개 | 약 $125 | 개당 약 $7.3. 현행 11개(Functions·Storage 큐·테이블 PE 정리 뒤 규칙 저장소 `strul` blob·App Configuration 2개 추가, 2026-12-22). `pause` 중에는 Service Bus PE가 없어 10개 |
| 모델, Container Apps(Service Bus 워커 5개 최소 0·`job-wake`), Cosmos serverless | 사용량 기반 | 유휴 시 거의 0. Functions 앱은 2026-12-19 정지 뒤 제거(T17) |
| Application Gateway WAF v2 | 약 $370 | 콘솔 진입점([ADR-011](../adr/ADR-011-appgw-waf-entry.md)). 테넌트 자동화가 매일 밤 멈추고, 2026-12-20부터 데모 사이에는 정지(`ops smoke`가 다시 시작) |

월 고정비의 실측 추정은 [비용 모델](../cost-model.md#월-고정비)의 2026-12-28 측정(Cost Management 2026-12-20\~12-26 일평균 × 30, App Gateway 제외 월 $1,072.48·포함 $1,138.94, Foundry Models와 사용량 비례 미터 제외, `ops/reports/load-20261228143553/report.md` 2장)을 봅니다. 전환 전 창(12-11\~12-17)은 월 $1,206.97이고, 그 창의 옛 정의 값은 최신 `ops/reports/load-20261219022222/report.md`의 월 $1,253.15입니다. 그 전 값은 `ops/reports/load-20261209004615/report.md`(12-01\~12-07, 월 $1,195.40, 2026-12-03 재개 뒤 켜 둔 Service Bus Premium 포함), 직전 값은 `ops/reports/load-20261130104720/report.md`(11-22\~11-28, 월 $822.74)입니다. 위 표와 집계 방식이 달라 직접 비교하지 않습니다. `ops metrics` 보고서 2장은 Content Safety·Defender for AI 토큰을 고정비가 아니라 "부대비용/건"으로 따로 보여 줍니다(부대비용 비율은 부하가 있던 2026-12-20 재계산 신청당 $0.3823을 쓰고, 월 1,000건이면 $1.70/건). 유휴일이 많은 창은 부대비용 비율이 크게 나오므로(12-20\~12-26 창 283%) 그 값을 대표값으로 쓰지 않습니다.

### 심사 뒤 절감 순서

심사가 끝나면 데모에 꼭 필요하지 않은 것부터 끕니다. App Gateway 금액은 [비용 모델](../cost-model.md#월-고정비)의 실제 청구 대조(2026-12-08 조회) 기준이고, SRE Agent 금액은 정가 추정입니다.

1. **SRE Agent 삭제:** `python -m ops sre down --confirm rg-amalend-sre`. 별도 그룹 `rg-amalend-sre`는 측정 고정비에 들어 있지 않습니다. 2027-01-03 07:25 UTC까지는 상시 실행 요금이 면제되어 활성 사용 요금만 내지만, 면제가 끝나면 상시 약 $292/월(정가 추정, [비용 모델](../cost-model.md#월-고정비) 표)이 더해지고 중지해도 과금됩니다. 데모에 필수가 아니므로 면제가 끝나기 전에 가장 먼저 지웁니다. 다시 만들 때는 `python -m ops sre up`입니다([Azure SRE Agent](#azure-sre-agent선택)).
2. **App Gateway 중지:** `az network application-gateway stop -g rg-amalend -n <이름>`(이름은 `az network application-gateway list -g rg-amalend --query "[].name" -o tsv`). 30일 실측 약 $195로 `rg-amalend`에서 가장 큰 항목입니다. 콘솔 진입점이 사라지므로 데모를 모두 마친 뒤에 멈춥니다. 다시 열 때는 `python -m ops smoke`가 멈춘 App Gateway를 시작합니다([smoke](#smoke)). 2026-12-20부터는 데모 사이에도 멈춰 두고 있고(2026-12-21 01:20 다시 정지), 테넌트 비용 자동화도 매일 밤 멈춥니다([deploy](deploy.md#app-gateway-야간-정지)).
3. **Service Bus 일시 정지:** `python -m ops pause`. Service Bus Premium을 지우고, 복구는 `python -m ops resume`입니다([일시 정지·재개](#일시-정지재개)).
