# 기술 문서 정합(루브릭 리뷰 묶음 3) 설계

- 날짜: 2026-12-25
- 크기: 작은 변경(문서 수정과 문서 검사 테스트, 제품 코드 변경 없음)
- 출처: 2026-12-24 루브릭 기준 전체 리뷰 40건 중 묶음 3(16\~24). 묶음 1(가드레일 보강)은 PR #179·#181로 끝났다.

## 의도

심사자는 README·아키텍처·한계·근거 색인·위협 모델·비용 모델을 읽고 점수를 매긴다. 이 문서들이 지금의 구성·실측과 어긋나면 심사자가 틀린 사실을 근거로 읽게 되고, 루브릭의 정확성·근거 항목에서 감점된다. 이번 작업은 리뷰에서 찾은 9곳을 현재 사실에 맞추고, 그중 다시 낡기 쉬운 곳은 CI가 잡도록 문서 검사를 더하는 것이다.

## 목표

- 아래 9개 항목을 현재 Bicep·실측 보고서·배포 기록과 맞춘다.
- 심사자가 README에서 바로 따라갈 수 있는 읽는 순서를 준다.
- 다시 어긋나기 쉬운 4곳에 원천(Bicep·다른 문서의 값)에서 읽어 대조하는 문서 테스트를 둔다.

## 비목표

- 장표(`docs/deck/**`), `docs/demo/**`, Q&A 은행은 건드리지 않는다(사용자 지시).
- 백서(`docs/thought-leadership*.md`)와 블로그(`blog/**`)는 묶음 5(선택 안 함)라 고치지 않는다.
- 배포 이력(`docs/runbook/deploy-history.md`)의 과거 기록은 당시 사실이므로 고치지 않는다.
- 측정을 새로 하지 않는다. 분류 평가도 다시 돌리지 않는다(20번 결정).
- 인프라·제품 코드는 바꾸지 않는다.

## 반목표(이러면 실패)

- 고친 문장이 새 사실을 지어내는 것. 모든 수치·상태는 리포 안의 Bicep, 보고서, ADR, 배포 기록 중 하나를 근거로 링크하거나 인용한다.
- 장표와 문서의 숫자가 새로 어긋나는 것(그래서 20번은 값을 바꾸지 않고 표시만 한다).
- "문구가 없음"만 확인하는 테스트. 테스트는 원천 값을 읽어 문서와 대조한다.

## 접근 방식

| 방식 | 내용 | 장단점 |
|---|---|---|
| **1. PR 하나 + 문서 검사 테스트(선택)** | 9개 항목을 한 PR로 고치고 `tests/docs/test_docs.py`에 원천 대조 검사를 더한다 | 작업이 조금 늘지만 이후 배포 기록을 더하며 다시 어긋나는 것을 CI가 잡는다. 리포는 이미 business-case 수치를 계산기와 대조하는 문서 테스트를 쓴다 |
| 2. PR 하나, 테스트 없이 | 문서만 고친다 | 가장 빠르나, 이번 9개 중 여럿이 바로 이렇게 낡은 것이다 |
| 3. 문서별 PR | 7\~8개 PR | 리뷰는 작지만 CI·병합 비용이 크고 문서 간 링크가 중간 상태에서 어긋날 수 있다 |

사용자는 1을 골랐다. 20번(macro F1)은 "다시 재기" 대신 "옛 정의 표시"를 골랐다(장표와 숫자 일치 유지, 라이브 작업 없음).

## 항목별 결정

각 항목의 "근거"는 고친 문장이 기대는 리포 안 원천이다.

1. **16 규칙 저장소 상태**
   - README:101의 "라이브 전환·실측은 아직 없다"를 2026-12-22 라이브 전환과 drift 없음으로 바꾸고 배포 기록에 링크한다. WORM unlocked·App Configuration Developer SKU 한계는 그대로 둔다.
   - business-case:35·163의 "불변"은 "버전별 보존(WORM 시간 기반 보존, 지금은 unlocked라 잠그기 전까지는 지울 수 있음)"처럼 실제 보장 수준으로 바꾼다. 248행 "판정 불변"은 다른 뜻(판정 재현)이면 두고, 같은 뜻이면 함께 고친다(빌더 확인).
   - 근거: `docs/runbook/deploy-history.md` 2026-12-22 규칙 저장소 전환 절, `docs/limitations.md#규칙-저장소`, `infra/modules`의 규칙 저장소 immutability 설정.
2. **17 장애 도메인 표**(architecture.md "장애 도메인")
   - "Container Apps 환경" 행: `infra/modules/aca-env.bicep`의 `zoneRedundant: false`. 영역 장애 시 워커·콘솔·job이 함께 멈춘다. 실측 없음.
   - "Cosmos DB" 행: `infra/modules/cosmos.bicep`의 단일 리전·`isZoneRedundant: false`. 진실의 원천이 한 곳이라 리전·영역 장애 시 전체 중단. Foundry와 같은 계정을 쓰는지(리뷰 지적)는 빌더가 Bicep으로 확인해 사실일 때만 적는다. 실측 없음.
3. **18 확장 경로**: 처리량 행의 확장 순서를 "모델·게이트웨이 TPM 쿼터 먼저, 그다음 복제본 상한"으로 바꾼다. 근거는 `ops/reports/load-20261219003724`의 `gw-analyst` 429 447건(동시 14)과 R21 상한.
4. **19 APIM 전환**(limitations.md:305): 지금 APIM은 Developer·classic `virtualNetworkType: 'Internal'`(`infra/modules/apim.bicep:37,42`)이다. v2 계층으로 옮기는 것은 SKU 변경이 아니라 새 인스턴스·네트워크 방식(주입/통합) 재설계·DNS·서브넷을 포함한 이전이라고 적는다. v2 계층별 네트워크 지원은 빌더가 Microsoft Learn에서 확인해 인용한다.
5. **20 분류 macro F1**: evidence.md:47-48의 0.778·0.920에 "옛 정의(2026-12-20 `c5f3db8f` 이전, 예측에만 나온 라벨 제외)" 표시를 붙이고 새 정의로는 재계산하지 않았다고 적는다. 같은 값을 쓰는 agents.md:51-55, ADR-005:117, limitations.md:122에도 같은 표시를 붙인다. 값은 바꾸지 않는다.
6. **21 위협 모델 D3**: "오탐 조정을 하지 않았다"를 #169(`cfa9a6a3`)의 채팅 본문 제외(`chatTextExclusion`: `SQLI` 942430, `MS-ThreatIntel-SQLI` 99031005)로 바꾼다. 상태는 "부분 완화"를 유지한다(다른 규칙은 조정 전).
7. **22 pause 실측**(limitations.md:247): 펜스 추가 뒤 라이브 실측 `ops pause` 1,726초·`ops resume` 468초와 펜스 상태 job-wake 처리 확인을 적는다(ADR-014:127-130, 2026-12-24 후속 검증 배포 기록). 907·466초는 펜스 전 이력으로 남긴다.
8. **23 비용 기준값**(cost-model.md:71): "이 문서의 비용 기준값은 12/09 값"을 당시 기준값(이력)으로 바꿔, 현행 기준값은 73행의 12/19 $0.2430 하나만 남긴다.
9. **24 심사자 경로**(README):
   - README에 "심사자 읽는 순서" 절을 짧게 둔다. 출발점은 루브릭 항목별 근거를 모은 `docs/evidence.md`이고, 이어서 아키텍처 → 한계 → 위협 모델 → 비용 모델 → ADR 색인 순으로 5\~6단계를 안내한다(순서와 문구는 빌더 판단).
   - README:26의 "`spec.md`·`facts.json`"은 v4 구성도의 사실 원천(`docs/diagrams/architecture-v4-en*/`)임을 경로로 밝히고, 현행 사실의 기준은 `docs/architecture.md`라고 쓴다.

## 문서 검사 테스트

`tests/docs/test_docs.py`에 더한다. 각 테스트는 고치기 전 문서에서 실패해야 한다(RED 확인).

- **D3 ↔ WAF 제외:** `infra/modules/appgw.bicep`의 `chatTextExclusion` 규칙 ID를 읽어 threat-model D3 행에 모두 나오는지 본다.
- **장애 도메인 ↔ 영역 중복:** `aca-env.bicep`의 `zoneRedundant: false`, `cosmos.bicep`의 `isZoneRedundant: false`이면 장애 도메인 표에 각 행이 있는지 본다.
- **비용 기준값 하나:** cost-model.md에서 "비용 기준값" 선언이 하나이고 그 값이 요약 표(11행)의 건당 AI 비용과 같은지 본다.
- **README 사실 원천 경로:** README가 `spec.md`·`facts.json`을 말할 때 존재하는 리포 경로로 가리키는지 본다.

기존 링크·앵커·경로 검사(`test_relative_links_resolve`, `test_anchor_links_resolve`, `test_repo_paths_exist`)가 새 링크도 검사한다.

## 제약

- 문서는 한국어, CRLF, UTF-8(BOM 없음). 범위 물결은 `\~`, 표 안 파이프는 `\|`.
- 커밋 trailer와 freeman9844 토큰 push·PR 규칙은 기존과 같다.
- 수치·상태는 리포 안 원천을 근거로만 쓴다.

## 빌더에게 남긴 것

- 각 문장의 정확한 표현, README 심사자 경로의 단계 문구.
- business-case:248 "판정 불변"을 고칠지(뜻 확인 뒤).
- Cosmos가 Foundry와 공유되는지 Bicep 확인.
- APIM v2 네트워크 지원의 Microsoft Learn 인용.
- 문서 테스트의 파싱 방식(정규식 범위 등).
