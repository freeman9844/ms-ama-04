# ADR-002: 모델 배포 유형 — Global Standard + 가명화

## 상태
채택(P2, 2026-10-31~11-02) · as-built · 개정(2026-12-29: MVP 조건부 결정과 운영 PTU 전환 명시)

## 맥락
과제는 "추론 처리가 국내에 머무를 것(processing stays in-country)"을 요구하지만, Korea Central regional 배포를 쓰기 어렵고 Global Standard는 추론 요청이 어느 Azure 리전에서든 처리될 수 있다. 상위 Spec §4.2(ADR-002)는 이 트레이드오프를 다룬다(`docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md` §4.2).

상위 Spec §4.2 ADR-002의 요지:

> **결정:** Global Standard 배포를 쓴다. **충돌:** 과제의 국내 처리 제약과 충돌한다. **완화책:** ① 모델 전송 전 가명화(상호·대표자명·계좌·사업자번호 토큰화 후 복원), ② 최소 전송(파생 지표·집계값), ③ 저장 데이터는 국내(Korea Central), ④ 가명화 누락률·PII 스캔 측정. **운영 전환 조건:** Korea Central regional 배포나 PTU로 전환, 중간 단계로 Data Zone Standard(APAC).

## 결정
**MVP 조건부 결정이다.** 이 환경은 MVP(검증 환경)라 비용과 쿼터를 이유로 종량제 **Global Standard**를 쓴다. 호출량이 작고 들쭉날쭉한 MVP에서는 쓴 만큼만 내는 종량제가 싸고, Global Standard가 가장 넓은 모델·TPM 쿼터를 준다. **실제 운영 환경에 적용하면 PTU(프로비저닝 처리량)로 전환한다.** 운영 물량에서는 예약 용량이 예측 가능한 처리량·지연을 보장하고, 가능하면 Korea Central regional PTU로 국내 처리 제약도 함께 닫는다(대상 모델의 regional PTU 가용성 확인이 전제다).

모델 배포 기본 SKU는 **Global Standard**이고, Bicep 파라미터로 바로 바꿀 수 있다: `chatModelSku`/`decisionModelSku`(기본값 `GlobalStandard`, 허용값 `GlobalStandard`·`DataZoneStandard`)는 `infra/main.bicep`에 선언되고, 실제 배포 리소스는 `infra/modules/foundry/account.bicep`의 `Microsoft.CognitiveServices/accounts/deployments`가 받는다. 완화책의 핵심인 **가명화**는 모델로 가는 모든 문자열에 적용한다: `build_pseudonymizer`(`src/agents/data_assembly.py:211`)가 만든 마스커를 심사·분류·조기경보 경로가 공유하고(`src/orchestrator/journey/activities.py`, `src/console/views.py`), 토큰화·복원·PII 탐지 구현은 `src/shared/pseudonymize.py`(`Pseudonymizer`, `find_pii`)에 있다.

## 검토한 대안
| 대안 | 장점 | 기각 이유 |
|---|---|---|
| Data Zone Standard(APAC) | 처리 범위를 APAC Data Zone으로 축소 | 여전히 국내 처리가 아니라 제약을 해소 못 함. gpt-5.4 쿼터가 더 작음(100K vs 250K TPM, 상위 Spec §4.2) |
| Korea Central regional 배포 | 국내 처리 보장 | 데모 시점에 해당 모델 regional 배포를 쓰기 어려움(상위 Spec §4.2) |
| PTU(프로비저닝 처리량) | 국내 처리(regional PTU)·예측 가능한 처리량·지연·물량이 크면 단가 유리 | MVP 물량에는 예약 용량 비용이 과다하다. 기각이 아니라 **운영 적용 시 채택할 목표 SKU**로 미룬다 |

## 결과
- 장점: 데모에서 가장 넓은 모델·쿼터를 쓰면서, SKU를 파라미터로 둬 운영 전환 시 한 줄로 바꾼다. 가명화·최소 전송으로 모델 전송 PII를 줄인다(실측: 검사한 모델 호출 341회 중 PII 잔존 0회, `eval/reports/job-eval-9imbutm/report.md` 5장).
- 대가: 추론 처리 위치가 국내로 보장되지 않는다(상위 Spec의 국내 처리 제약 미충족, as-built 잔여 위험). abuse monitoring 데이터 처리 조건 확인이 남는다. 그래서 이 예외는 **파일럿 전 관문 G1**이다. 닫히기 전에는 실데이터를 넣지 않는다(합성 0단계만, [위협 모델의 규제 매핑](../security/threat-model.md#규제--통제--증거--공백-매핑), 개인정보보호법 §28-8 국외 이전).
- as-built 차이: gpt-5.4의 GlobalStandard 배포 용량은 AI 게이트웨이(ADR-010) 도입 이후 200K TPM이고, DataZoneStandard일 때는 쿼터에 맞춰 100K다(`infra/main.bicep`).
- as-built 차이(2026-11-06): 분석 에이전트를 `gpt-6.1-sol`(v2026-09-29, GlobalStandard 150K TPM, DataZoneStandard 100K)로, 평가 Job full 구성을 `gpt-5.6-sol`(v2026-07-09, 50K)로 옮겼다. 두 모델도 같은 `chatModelSku`를 따르고 가명화 경로는 그대로다. 쿼터(GlobalStandard)는 두 모델 모두 250K, DataZoneStandard는 100K다.
- as-built 차이(2026-11-07): `gpt-6.1-sol`은 게이트웨이 연결(chat completions)에서 함수 도구 + 추론을 거부해(400, `reasoning.effort=none` 미지원) 분석가를 `gpt-5.6-sol`로 다시 옮겼다. `gpt-5.6-sol` 배포는 GlobalStandard 150K(분석가 `gw-analyst` 150K, 평가 Job과 공유 — 구독의 다른 리소스가 쿼터 100을 써서 이 배포의 최대치), DataZoneStandard 100K이고 `gpt-6.1-sol`은 50K로 줄여 보유만 한다. 2026-11-28 구독 쿼터가 1000으로 늘어 `gpt-5.6-sol`을 250K(`gw-analyst` 250K)로 올렸다. 게이트웨이를 거치지 않는 직접 호출(`/responses`)에서는 `gpt-6.1-sol`도 함수 도구가 동작한다(실측).
- as-built 차이(2026-12-17): 분석가 후보 6개(`gpt-6.2-sol`·`gpt-6.2-astra`·`gpt-6.3-astra`·`gpt-6.1-terra`·`gpt-6-luna`·`MAI-Thinking-1`)를 같은 평가로 비교했다. chat completions 게이트웨이 경로에서는 6개 모두 호환되지 않았다(gpt-6 계열은 함수 도구 + 추론에 400 "use /v1/responses", `compare-20261216T233751Z`). 그래서 APIM에 Responses 경로와 연결 `gw-analyst-v1`을 더했다([ADR-010](ADR-010-ai-gateway.md)). 이 경로에서 `gpt-6.2-sol`(full)은 검토 통과율 0.4375·건당 $0.2719로 품질·비용 상한에 걸렸고, `gpt-6-luna`(mini)는 검토 통과율 0.9412·건당 $0.0103이지만 1회차 근거율 0.8235로 기준선(1.0)에 못 미쳤다(`job-eval-mwr34cq`, `compare-20261217T034807Z`). `MAI-Thinking-1`은 Responses 경로에서도 400이다. **교체하지 않고 분석가는 `gpt-5.6-sol`을 유지한다.** 나머지 후보 3개는 Responses 경로로 평가하지 않았다. 후보 배포는 종량제라 보유만 한다.
- as-built 차이: `Microsoft-Decision-1.1`(2026-11-28 `Microsoft-Decision-1`에서 전환)은 APAC Global Standard 지원이 문서·CLI에서 엇갈려, 실패 시 `DataZoneStandard`로 전환하도록 `decisionModelSku`를 별도로 둔다(`infra/main.bicep`, [../runbook/troubleshooting.md](../runbook/troubleshooting.md)).

## 재검토 조건
- 실제 운영 환경에 적용할 때 PTU로 전환한다(가능하면 Korea Central regional PTU). 실데이터·실고객이 들어오면 즉시 Korea Central regional 또는 PTU로 전환(그 전 단계로 Data Zone Standard APAC).
- 운영 물량이 PTU 최소 단위를 채워 종량제보다 PTU가 싸지거나, 지연 SLO에 예약 용량이 필요할 때.
- 새 분석가 후보가 기준선(`gpt-5.6-sol`)의 검토 통과율·근거율을 맞추면서 더 싸거나 빠를 때. 게이트웨이 Responses 경로(2026-12-17)가 있어 gpt-6 계열도 함수 도구와 함께 평가할 수 있다.
- gpt-5.4·gpt-5.6-sol TPM 쿼터가 상한에 닿아 처리량 보장이 필요할 때.
- 규제 검토에서 국내 처리가 필수로 확정될 때.

## 근거
- SKU 파라미터: `infra/main.bicep`(`chatModelSku`·`decisionModelSku`), 배포 리소스 `infra/modules/foundry/account.bicep`.
- 가명화: `src/agents/data_assembly.py:72`(`build_pseudonymizer`, 결정 절의 `:211`은 작성 당시(커밋 `10e1177e`) 줄 번호), `src/shared/pseudonymize.py`.
- PII 스캔 실측: `eval/reports/job-eval-9imbutm/report.md` 5장.
- 분석가 후보 비교(2026-12-17): `eval/reports/compare-20261216T233751Z/compare.md`, `eval/reports/compare-20261217T034807Z/compare.md`, 계획 `docs/superpowers/plans/2026-12-17-model-upgrade-resilience.md` Task 7.
- 상위 Spec: `docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md` §4.2.
- 운영 전환 표: [../architecture.md](../architecture.md).
