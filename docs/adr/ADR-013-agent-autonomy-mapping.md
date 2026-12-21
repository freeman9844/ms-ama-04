# ADR-013: 다섯 에이전트의 자율 수준 대응

## 상태
채택(2026-12-02) · as-built · 개정(2026-12-03, Early-Warning 사전 동의 자동 조정) · 구현 위치 갱신(2026-12-20, Durable → Service Bus 런타임 [ADR-014](ADR-014-servicebus-aca-runtime.md))

## 맥락
Case Study는 에이전트 5개와 자율 수준을 정했다. Data Assembly(L3), Underwriting(L2), Early-Warning(L4), Collections(L3), Consent Lifecycle(L4)이다. 루브릭 A7은 "에이전트처럼 보이게 만든 스크립트 흐름"을 감점한다. 구현은 `src/agents/`의 Foundry 프롬프트 에이전트 9개와 오케스트레이터의 결정론 코드(2026-12-19 전에는 Durable 오케스트레이션, 이후 Service Bus 워커의 상태 기계, [ADR-014](ADR-014-servicebus-aca-runtime.md))로 나뉘어 있어서, 요구된 5개와 1:1로 대응되지 않는다([에이전트](../agents.md)).

2026-12-02에 구현을 요구 표와 맞춰 보니 세 군데가 비어 있었다(설계 `docs/superpowers/specs/2026-12-02-agent-autonomy-gaps-design.md` §1).

| 에이전트 | 요구 | 그때 구현 | 공백 |
|---|---|---|---|
| Consent Lifecycle | L4: 만료가 삭제를 이끈다 | 만료·철회·지금 만료 때만 삭제, 동의 기간 1년 | 거절되거나 상환이 끝나 목적이 끝나도 원천 데이터를 1년 동안 보관 |
| Collections | L3: 사전 승인 스크립트 안에서 스스로 실행 | 모든 메시지를 심사역이 승인해야 발송(2026-11-11) | 실제로는 L2(제안만) |
| Data Assembly | L3 | 결정론 코드(동의 확인 수집, 재시도, 완결성) | LLM을 두지 않은 이유를 적은 기록이 없음 |

## 결정
**"에이전트"는 LLM을 쓰는지가 아니라 소유한 업무와 자율 수준으로 정의한다.** 업무를 끝까지 책임지고 정해진 범위 안에서 사람 없이 행동하면 그 수준의 에이전트로 본다. 판단이 필요한 곳에만 LLM을 두고, 규제·감사 대상 판정과 발송 조건은 결정론 코드가 정한다.

| 에이전트(Case Study) | 업무 | 수준 | 결정론 코드 | LLM | 사람 개입 |
|---|---|---|---|---|---|
| Data Assembly | 동의 범위 안 원천 수집, 완결성 판단 | L3 | `assemble`(`src/agents/data_assembly.py`): 동의 범위 확인 뒤 수집, `unavailable`은 `MAX_ATTEMPTS=3`회 재시도, `missing_sources`로 완결성 판단, 형식 오류는 fail-closed | `txn-classifier`: 규칙 `classify-v1`이 못 푼 적요만 Decision-1.1 + `gpt-5.6-luna` 폴백([ADR-005](ADR-005-classification-model.md)) | 필수 원천이 없으면 `incomplete`로 심사 없이 심사역에게 넘김 |
| Underwriting | 신용 평가 의견 | L2 | 정책 엔진이 자격·한도·금리 판정([ADR-003](ADR-003-deterministic-policy.md)), 근거 검증 도구 | `underwriting-analyst`(`gpt-5.6-sol`)와 `underwriting-reviewer`(`gpt-5.6-luna`)가 의견과 독립 검토 | 최종 결정은 늘 심사역 |
| Early-Warning | 사후 감시 경보, 단계 안내, 사전 동의 대출의 일정 자동 조정 | L4 | 탐지기, 단계별 자동 안내(`src/agents/escalation.py`, 사전 승인 템플릿), 사전 동의 대출의 2단계 이동·3단계 분할 자동 적용(`_auto_adjust`, `src/orchestrator/journey/monitoring.py`) | `early-warning-investigator`가 경보 조사·심각도 조정(`raise_alert`) | 사전 동의 대출은 자동(통지만), 그 밖의 일정 변경(셀프 플랜)은 고객 선택 + 심사역 승인 |
| Collections | 미납 회차 연락 | L3(단계 자율) | `autonomy_for`(`src/agents/collections.py`)가 자동 발송 여부를 판정, `build_proposal`의 정책 확인(5개, 재조정 상담 시 6개)과 발송 시점 재검사(`fair_check`) | `collections-agent`가 승인 스크립트 enum 안에서 `propose` | 첫 연체·저위험이 아니면 심사역 승인. 재조정 결정은 사람만 |
| Consent Lifecycle | 만료·철회·목적 종료 뒤 삭제와 증명 | L4 | 상태 기계 `consent_transition`·`ConsentDriver`(`src/orchestrator/journey/consent_graph.py`, `wk-consent`·job-wake)가 타이머·삭제·검증·재시도, 삭제는 `delete_consent_data`(`src/orchestrator/journey/consent.py`). 2026-12-19 전에는 Durable `consent_lifecycle` | `consent-notice-agent`가 갱신·삭제 안내문 작성(검사 실패 시 템플릿) | 없음(갱신은 안내만, 재동의 기능 없음) |

**Data Assembly(설계 C-A, C-C 서술 포함).** 수집은 동의 범위·재시도·완결성처럼 규칙으로 정할 수 있는 판단뿐이라 결정론 코드가 L3 행동을 스스로 수행한다. 판단이 필요한 정제 단계인 거래 분류는 `txn-classifier`가 맡으며, 이것을 Data Assembly의 판단 부분으로 묶어 설명한다. KRW 시절의 `data-assembly` LLM 에이전트(도구 `fetch_source`)는 2026-11-07 분석에서 트레이스 161건 중 17건만 `complete`로 보고했다. 동의 범위 이름과 원천 이름을 따로 준 입력 탓에 모델이 원천을 건너뛰었고, 결정적 안전망이 매번 보완했다. 그래서 USD 전환 때 이 에이전트를 호출에서 뺐다(2026-11-29 `d632262`).

**Consent Lifecycle(설계 A2).** 동의 기간은 심사·사후 감시 모두 365일(`CONSENT_TTL_DAYS`)이다. 목적이 끝나면 `consent-commands` 큐에 `purpose_end` 명령을 넣는다. 수명주기는 만료를 `min(기존 만료, delete_at)`으로 당기고, 유예 `PURPOSE_END_GRACE_DAYS=30`일 뒤 기존 삭제 경로로 지운다. 삭제 사유는 `purpose_ended`, 동의 상태도 `purpose_ended`다.

| 목적 종료(`purpose`) | 보내는 곳 | 대상 동의 |
|---|---|---|
| `declined` | 신청 오케스트레이션, 거절 결정 뒤 | 심사 동의 |
| `closed_no_decision` | 신청 오케스트레이션, 결정 없이 종료한 뒤 | 심사 동의 |
| `failed` | 신청 오케스트레이션 `_fail` 뒤 | 심사 동의(있을 때만) |
| `loan_repaid` | 사후 감시 재생이 끝났고 모든 회차가 `paid`일 때(`_settle_payoff`) | 심사 동의(2026-12-03 이전 대출은 남은 사후 감시 동의도) |

승인과 철회 뒤에는 보내지 않는다. 승인은 대출로 이어지고, 철회는 이미 삭제 경로에 있기 때문이다. 목적 종료 뒤에는 갱신 안내를 보내지 않는다. `loan_repaid`를 보낸 대출에는 `repaid_at`이 남고 새 재생을 시작할 수 없다.

**Collections(설계 B2).** 다음을 모두 만족할 때만 에이전트가 심사역 승인 없이 보낸다(`by="agent"`). 승인 대기 항목(hold)을 만들지 않고 재생도 멈추지 않는다.

1. 이 대출의 첫 연체(`missed_count == 1`)
2. 초안 스크립트가 사전 승인 문구 `check_in`·`payment_reminder`·`missed_payment` 중 하나(`AUTO_SEND_SCRIPTS`)
3. 상환 곤란 신호 없음: 초안의 곤란 분류, 최근 경보의 `primary_cause`·`secondary_causes`가 `HARDSHIP_CAUSES`(`sales_slump`·`settlement_hold`·`return_spike`·`high_cost_borrowing`), 경보 심각도 `high` 중 어느 것도 없음
4. 에이전트 초안(폴백 초안 아님)
5. `build_proposal`의 정책 확인(5개, 재조정 상담 시 6개) 전부 통과
6. 스위치 `COLLECTIONS_AUTO_SEND` 켜짐(기본 켜짐, 인프라에 설정 없음)
7. 발송 시점 재검사 통과: `fair_check`의 연락 시간(08\~21시 KST)·7일 7회 한도, `settle_proposal`의 문구 검사

하나라도 어긋나면 지금처럼 심사역 승인 대기로 가고, 제안서에 `autonomy: {mode, reasons}`와 `decided_by`를 남긴다. 사유 코드는 `auto_send_disabled`, `not_first_miss`, `script_needs_officer`, `hardship_signal:<원인>`, `fallback_draft`, `check_failed:<검사 ID>`, `send_time_check:<코드>`다. 판정은 결정론 코드가 하고 LLM은 참여하지 않는다. 이 결정은 2026-11-11 설계의 반목표 "추심 메시지가 심사역 승인 없이 나간다"를 대체한다.

## 2026-12-03 개정: 사전 동의 대출의 일정 자동 조정

높음 경보가 이어질 때 상환일 이동·분할을 묻지 않고 진행해 달라는 요구에 따라, Early-Warning이 **신청 때 미리 동의한 대출**의 일정을 심사역 승인 없이 바꾼다(설계 `docs/superpowers/specs/2026-12-03-auto-plan-adjust-consent-design.md`). 경보 때 동의 없이 상환일·출금일을 바꾸면 계약 조건과 자동이체 출금 승인 범위를 일방적으로 바꾸는 셈이라, 동의는 신청서의 선택 체크박스(문구 버전 `aa-v1`, 필수 아님)로 받는다. 고객이 미리 정한 범위 안이라 심사역 승인은 두지 않고(사용자 결정), 심사역은 기록을 본다.

- 2단계(높음 2주 연속)는 남은 예정 회차의 상환일 이동(원래 상환일 + 10일 상한), 3단계(높음 3주 연속, 동의한 대출만)는 다음 예정 회차 50:50 분할(둘째 분할분은 15일 뒤 다음 영업일)이다. 이미 옮긴 회차는 나누지 않으므로(`already_moved`) 2단계 이동이 적용된 대출은 3단계를 늘 건너뛴다.
- 미리 검증(`apply_plan`) → 통지(`auto_contact`, 시뮬레이션 10:00 KST, 7일 7회) → 통지가 `sent`일 때만 적용한다. 통지가 `deferred`면 적용하지 않고 다시 시도하지 않는다. 변경 기록에는 `decided_by: "auto"`, `officer_id: None`, `consent_terms_version`이 남는다.
- 고객은 고객 콘솔 `상환 플랜` 메뉴에서 언제든 끌 수 있고 다음 단계부터 적용된다. 다시 켜기와 자동 변경 되돌리기는 없다. 동의하지 않은 대출과 옛 대출은 지금처럼 셀프 플랜 제안 → 고객 선택 → 심사역 승인이다.
- 판정·적용은 결정론 코드가 하고 LLM은 참여하지 않는다. 회수·한도 축소·부도 확정·금리 변경은 여전히 하지 않는다.
## 검토한 대안
| 대안 | 장점 | 기각 이유 |
|---|---|---|
| A1. 목적 종료 즉시 삭제(`expire_now`) | 가장 단순 | 이의 제기와 장부 확인에 쓸 근거가 바로 사라짐 |
| A3. 결정 시점마다 동의 기간을 다시 계산 | 명령이 늘지 않음 | 동의 문서의 기간 자체가 바뀌어 mock API와 삭제 증명의 의미가 흐려짐 |
| B1. 추심은 지금처럼 제안만 | 사람이 모든 연락을 봄 | L2로 남아 A7 공백이 그대로 |
| B3. 검사만 통과하면 전부 자동 발송 | 심사역 부담 최소 | 상환 곤란 차주에게도 사람 확인 없이 연락이 나감 |
| C-B. LLM 수집 에이전트 신설 | 요구 표에 문자 그대로 맞음 | 수집에 LLM 판단이 필요 없고, KRW 시절 161건 중 `complete` 보고 17건(나머지는 코드 판정과 불일치) 이력이 있음. 사용자가 설계를 보류함 |

## 결과
- 장점: 다섯 에이전트가 요구 수준으로 동작한다는 것을 코드 위치와 함께 말할 수 있다. 목적이 끝난 원천 데이터는 1년 대신 30일 유예 뒤 지워지고, 삭제 증명에 사유 `purpose_ended`가 남는다. 저위험 첫 연체는 사람 없이 나가고, 상환 곤란 차주는 늘 사람이 본다. 심사역 화면에 "Sent by agent (auto, pre-approved script)" 또는 "Why officer approval: …"로 판정 사유가 보인다.
- 대가: 데모 시나리오 5개(dailylook 매출 급감, gearstore 정산 보류, linen 반품 급증, tangerine 비용 급증, snackbox 고금리 차입)의 미납은 모두 곤란 원인이라 승인 대기로 간다. 라이브 데모의 자동 발송은 2026-12-02에 추가한 운영 오류 장면(`seller-petcare-16`, 시나리오 `missed_debit`: 자동이체 동의 만료로 1회차 미출금 → 5영업일 뒤 재출금, 경보 없음) 하나로 보이고, 조건별 판정은 단위 테스트(`tests/agents/test_collections.py`, `tests/orchestrator/test_monitoring_handlers.py`)가 증명한다. 6개월을 넘는 대출은 26주 재생 안에 상환이 끝나지 않아 `loan_repaid`에 이르지 않는다. 미납·부분납이 남은 대출의 동의는 1년 만료까지 남는다. 이미 끝난 신청·대출에는 소급하지 않는다. 이의 제기가 열려 있어도 유예가 끝나면 삭제한다([한계](../limitations.md)).
- 2026-12-19(ADR-014 런타임 전환): Data Assembly(`assemble_data`)와 Underwriting(`assess_credit`) 단계는 여정 워커가 직접 돌리지 않고 단계 실행 워커 `wk-agent-assemble`·`wk-agent-assess`가 맡는다(`src/orchestrator/journey/graph.py:45` `REMOTE_STEPS`, `src/orchestrator/journey/agent_steps.py` `run_agent_step`). 에이전트의 업무·수준·사람 개입은 바뀌지 않는다. 목적 종료 명령은 큐 대신 inbox(`consent_commands`)에 먼저 남기고 버스로 보낸다(`src/orchestrator/journey/activities.py:748` `retry_purpose_end`).
- 2026-12-20: 단계 메시지의 `step`이 문자열이 아니면 거부하고(PR #145, `agent_steps.py:75`), 표시를 넘겨준 이전 워커가 늦게 끝나도 먼저 기록된 `run.result`를 덮어쓰지 않는다(PR #148, `_record` `:123`, [배포 기록](../runbook/deploy-history.md#2026-12-20-에이전트-단계-결과-선기록-유지원천-오류-본문-제거-배포pr-148-22477734)).

## 재검토 조건
- 실제 추심 데이터에서 자동 발송 건의 민원·수정률이 쌓여 조건을 넓히거나 좁힐 근거가 생길 때.
- 데이터 수집에 규칙으로 정할 수 없는 판단(원천 선택, 이상 데이터 판정 등)이 필요해질 때.
- 목적 종료 유예 기간이나 이의 제기 중 보존 요건이 법률 검토로 정해질 때.
- 동의 갱신을 판단하는 에이전트가 필요해질 때(지금은 만료 7일 전 안내만 한다).

## 근거
- 설계: `docs/superpowers/specs/2026-12-02-agent-autonomy-gaps-design.md` §4·§5.
- 구현: `src/agents/collections.py`(`autonomy_for`, `AUTO_SEND_SCRIPTS`, `HARDSHIP_CAUSES`), `src/orchestrator/journey/consent_graph.py`(`purpose_end` 처리, 2026-12-19 전에는 `consent.py`의 Durable 수명주기), `src/orchestrator/journey/models.py`(`PurposeEnd`, `PURPOSE_END_GRACE_DAYS`, `CONSENT_TTL_DAYS`), `src/orchestrator/journey/payoff.py`(`_settle_payoff`), `src/agents/data_assembly.py`.
- 데이터 수집 에이전트 제거: [에이전트](../agents.md#데이터-수집결정적-l3), [운영 실행 기록](../runbook/deploy-history.md) 2026-11-07 분석, 커밋 `d632262`.
- 대체한 결정: `docs/superpowers/specs/2026-11-11-postloan-escalation-approval-design.md` 반목표.
- 2026-12-03 개정: 설계 `docs/superpowers/specs/2026-12-03-auto-plan-adjust-consent-design.md`, 구현 `src/agents/escalation.py`(`next_stage`, `auto_adjust_message`), `src/orchestrator/journey/monitoring_adjustments.py`(`_auto_adjust` `:104`, `_withdraw_auto_adjust` `:224`, 2026-12-12 커밋 `11e31df7`에서 `monitoring.py`에서 분리했다. 결정 표의 `monitoring.py`는 그 전 위치), `src/shared/auto_adjust.py`(`AUTO_ADJUST_TERMS_VERSION`).
