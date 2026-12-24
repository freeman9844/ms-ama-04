# ADR-003: 결정적 Policy Engine + fail-closed

## 상태
채택(P1, 2026-10-31~11-02) · as-built · 2026-12-22 개정(규칙 저장소 분리)

## 맥락
자격·한도·금리 구간 같은 신용 규칙은 감사·재현이 가능해야 하고 규제 대상이다. LLM에 판정을 맡기면 근거 추적·버전 관리·재현이 어렵다. 과제 요구는 "결정론적 정책 엔진 + 심사역 승인"이다(상위 Spec §2.3·§4.1, `docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md`). 판정 서비스가 일시적으로 불능일 때 자동 승인이 새는 것을 막아야 한다.

## 결정
신용 규칙은 LLM 밖의 **결정적 Policy Engine**이 판정한다: 버전드 YAML 규칙(현행 `src/policy/rulesets/usd-v2.yaml`, 상품 버전 `usd-v1`이 `USD_CURRENT_RULES`로 `usd-v2`에 매핑, 상품 범위 $100\~$10,000·대체 적용 시 상한 $5,000. 원화 규칙 `v1`\~`v4`는 2026-11-29 삭제했고 아래 v3·v4 절은 그 이력이다. ADR-012 참조)을 `src/policy/rules.py`가 로드하고(`load_rules`, `current_usd_rules`), `src/policy/engine.py`가 순수 함수로 자격·한도·금리·reason code를 판정하며 응답에 `rules_version`을 담는다(`:66`, `:74`). 서비스 진입점은 `src/policy/app.py`다. LLM(분석가·검토자)은 **추천만** 만들고 판정 권한이 없다. Policy 호출이 실패하면 **fail-closed**로 진행하지 않는다: 오케스트레이터가 `policy_unavailable`+`assessment_unavailable` 플래그를 남기고 `awaiting_officer`로 심사역에게 넘기며(`src/orchestrator/journey/orchestration.py:198-201`, `:245`), 심사역 결정 검증은 정책 결과가 없거나 ineligible이면 기본적으로 승인을 거부한다(`override_required`). 2026-11-04 개정으로 심사역(CreditOfficer·CreditManager)이 **정책 예외 승인**을 할 수 있다. 콘솔이 "정책 결과상 거절이지만 승인하겠습니까?" 확인을 받고, 결정에 `policy_override=true`와 사유를 붙여야 한다. 금액은 USD 상품 범위(`RequestedUsdCents`, `src/shared/money.py`) 안이며, 콘솔과 오케스트레이터가 같은 검증을 다시 한다(`src/orchestrator/journey/validation.py`, `src/console/static/decision.js`). 자동 경로에서는 여전히 승인이 새지 않는다. 정책 판정이 eligible·refer인 건은 지금처럼 정책 한도를 넘는 승인을 막는다(`amount_exceeds_policy`). P9부터 심사역 결정은 승인/거절 두 가지이며 조건부 승인은 폐지했다(이전 `conditionally_approved` 문서는 읽기 전용 이력으로 표시). 반복 실패를 막는 서킷 브레이커는 `src/orchestrator/journey/circuit.py`(프로세스 단위)이고, `src/orchestrator/journey/adapters.py`의 `HttpPolicyApi`가 open 상태에서 `PolicyUnavailable("circuit_open")`을 던진다.

## 2026-11-08 개정: 정책 v3

- **R101 삭제:** 신고매출·계좌매출 불일치(`tax_bank_match_ratio < 0.7`)는 간이·면세 사업자와 신고 주기 차이 때문에 정상 셀러에게도 오탐이 났다. 지표는 계산·표시·근거 ID(`M:tax_bank_match_ratio`)로 남기고, 콘솔은 참고("watch") 지표로만 보여 준다. 옛 신청의 R101 사유는 읽기 전용 이력이다.
- **추가(모두 검토 `refer` 규칙):** R105 고비용 대부·P2P 상환 발견(`high_cost_lender_count > 0`), R106 최근 60일 매출 급감(`revenue_trend_ratio < 0.80`, 기준일 직전 60일 일평균 ÷ 그 앞 최대 180일(최소 60일) 일평균. 기준일은 신청 기준일과 마지막 계좌 거래일 다음 영업일 중 이른 날이라 목 데이터가 오래돼도 추세가 떨어지지 않는다), R107 판매 채널 편중(`pg_top_platform_share > 0.80`, 단일 플랫폼 셀러도 걸린다), R108 정산–입금 대사 불일치(`pg_reconciliation_ratio < 0.90`). 정산 지표는 `pg.json`을 계좌 입금과 대조하는 결정적 코드(`src/agents/pg_ledger.py`)가 만들고, LLM은 인용만 한다([에이전트](../agents.md#정산-원장-대사)).
- **값 없음 규칙 미적용:** 엔진은 관측값이 `None`이면 그 규칙을 적용하지 않고 사유도 남기지 않는다. 정산 자료가 없으면 R107·R108이, 이력이 짧아 추세를 못 재면 R106이 빠진다. 값이 없다고 거절하거나 검토로 돌리지 않는 이유는 자료 부재가 곧 위험 신호는 아니기 때문이다. 대신 콘솔이 "정산 자료 없음"으로 표시하고, `pg.json`이 손상되면 `pg_ledger_unavailable` 플래그를 남긴다.
- **임계값 근거(데모 케이스·평가 케이스 분포, 기준일 2026-10-01·11-02·11-09, 기간 6개월):** 정상 셀러의 대사율 최솟값은 1.0, ASSIGNED(정산 양도) 셀러의 최댓값은 0.776이라 R108 기준 0.90이 둘 사이에 들어간다. STRESSED 셀러의 매출 추세 최댓값은 0.799로 R106 기준 0.80 바로 아래다. **R106은 마진이 0.001뿐이라** 합성 데이터의 작은 변화나 다른 기준일에도 판정이 뒤집힐 수 있다. 합성 분포에 맞춘 값이지 실데이터로 보정한 값이 아니다.
- **데모 판정 변화:** 세금 불일치 셀러 4명(mangwon-02·kimchi-09·kitchen-12·petcare-16)은 다른 사유가 없어 적격이 된다. 스트레스 셀러 4명(glowlab-03·skinlab-11·cable-13·sofa-18)은 `refer`(R105·R106). 단일 플랫폼 셀러(candle-05·ceramic-08)는 R107로 `refer`이고, 이력 부족 셀러도 단일 플랫폼이면 R107이 더해진다. 정산 양도 셀러 mugshop-21은 `ineligible`(R002·R106·R108·R901)이다. 양도로 지급이 다른 곳에 들어가 매출이 줄고 "선정산 선지급" 입금(`LOAN_PROCEEDS`로 분류)이 매출에서 빠져 DSCR이 1.0 아래로 크게 내려가므로(신청 금액·기간에 따라 달라지며, 결정 불변성 테스트 입력인 330만 원·12개월·기준일 2026-11-01에서 0.393이고 기본 신청 조건 500만 원·6개월에서는 더 낮다), R108만의 검토가 아니라 R002 탈락에 R108·R106이 *왜 매출이 줄었는지*를 설명하는 사유로 붙는다.
- **배포 순서:** 새 특성 필드는 기본값 `None`이라 정책 서비스를 먼저 올려도 옛 특성을 받는다. 정책 → mockapi → 오케스트레이터 → 콘솔 순서로 배포한다.

## 2026-11-17 개정: 정책 v4

현금흐름만 보던 심사에 마켓 셀러만 가진 운영 데이터(입점 기간·평점·리뷰·반품·취소·판매정지·정산 예정금)를 더한다. 기본 규칙셋은 `src/policy/rulesets/v4.yaml`(`2026.11-v4`)이고 v3 이하는 이력으로 남는다(`rules_for_version`이 읽는다). 판정은 여전히 결정적 엔진이 하고 LLM은 인용만 한다. 설계는 `docs/superpowers/specs/2026-11-17-marketplace-seller-underwriting-design.md`다.

- **대체(substitution) 원칙:**
  - 셀러 근거로 기존 규칙 하나를 대체한다. 대상 규칙이 `hit`이고 `when` 조건이 모두 관측값이 있고 참일 때만 적용한다. 조건 값이 하나라도 `None`이면 적용하지 않는다.
  - **탈락 대체는 검토(refer)까지만** 간다(S001: R001 거래 이력 6개월 미만 → 검토 사유 S001). 사람 확인 없이 자동 적격이 되지 않게 하려는 것이다. 탈락이 아닌 규칙을 면제하는 S002(R104 업력 부족, `outcome: pass`)만 사유를 남기지 않고 지나간다.
  - **막는 규칙:** 대체할 수 없는 탈락(R002·R003·R900·R901) 중 하나라도 걸리면 어떤 대체도 판정에 반영하지 않는다. 사유 코드는 원래대로(R001·R104 포함) 남고, 추적에 대체 항목이 `not_applied`와 막은 규칙(`blocked_by`)으로 남는다. 콘솔은 "조건 충족, R002로 미적용"으로 보인다.
  - **한도 순서:** 대체 → 한도 → R900. `before = min(신청액, max(유입 한도, 정산 예정금 한도), 상품 최대)`이고, 탈락 규칙이 대체됐으면 대체 상한 500만 원으로 한 번 더 자른 뒤 10만 원 단위로 절사한다. 정산 예정금 한도는 `mkt_pending_settlement_krw × 0.8`이며 선정산 양도분은 뺀다(값이 없으면 0). 대체 상한은 탈락을 대체한 경우에만 걸린다. 금리 구간 규칙은 바꾸지 않았다.
  - **현금흐름만 판정(`cash_only`):** 같은 규칙셋에서 `mkt_*` 7개를 모두 `None`으로 바꾸고 대체·한도 보강 없이 다시 평가한 결과(판정·한도·사유 코드)를 함께 돌려준다. 콘솔은 "현금흐름만 볼 때 → 셀러 데이터 반영"으로 비교한다.
    - **USD(2026-11-25):** USD 상품 버전은 현행 규칙셋으로 매핑된다(`USD_CURRENT_RULES = {"usd-v1": "usd-v2"}`). `usd-v2`는 정산·마켓 대체 규칙 S003–S005와 위험 규칙 R111–R113을 더한다. 은행만 보는 범위는 규칙셋별 `alt_data_features`가 정해 PG·마켓 지표를 지우며, 비교 문구는 `usd-v2`가 "Bank and tax records only" / "With settlement and marketplace data", `usd-v1`은 위 "Cash flow only" / "With seller data"다. 은행 분류는 TRANSFER_IN + "payout"을 REVENUE로 본다(선지급 규칙 다음). 셀러가 "Marketplace payout"으로 기록한 선지급이 은행만 보는 쪽에서 매출처럼 보이게 하려는 것이다. 마켓 행은 `orders_90d`·`seller_grade`·`assigned_pending_cents`를 싣고 순 정산 예정액은 양도 금액을 뺀다.
- **대체 불가 규칙과 이유:**

  | 규칙 | 이유 |
  |---|---|
  | R002 (DSCR 1.0 미만) | 상환 능력은 평판으로 덮지 않는다 |
  | R003 (최근 90일 판매정지) | 플랫폼 제재는 평점·리뷰로 덮지 않는다 |
  | R900·R901 | 한도·금리 구간이 없어 대출 자체가 성립하지 않는다(엔진 예약 코드) |

  규칙 로더가 `replaces`에 R002·R003이나 엔진 예약 코드를 쓰면 거부한다.
- **임계값 근거(합성 분포 기반 데모 값):** 아키타입별 합성 기본값(입점 24개월 이상, 평점 정상 4.5\~4.9·STRESSED 4.2\~4.5·THIN_FILE 4.6\~4.9, 취소율 1\~6%, 정지 없음)에서 정상 셀러가 셀러 규칙에 걸리지 않게 잡았다. R110 평점 4.0 미만은 기본값 최저(4.2) 아래이고 데모 덮어쓰기(streetfit-19 평점 3.8) 위다. R109 반품률 15% 초과는 덮어쓴 ceramic-08(약 18%)을 잡도록 정했다. S001은 입점 18개월·평점 4.5·리뷰 100건·반품률 8% 이하, S002는 입점 18개월·평점 4.5다. R003의 90일은 합성 셀러 성과 창(`WINDOW_DAYS=90`)과 같다. 합성 분포에 맞춘 값이지 실데이터로 보정한 값이 아니다([한계](../limitations.md)).
- **데모 판정(기준일 2026-11-17, 신청 500만 원·6개월):** `V4_EXPECTED`(`tests/mockapis/test_policy_v4_sellers.py`)와 같다.

  | 셀러 | cash_only(현금흐름만) | v4 판정 | v4 사유 |
  |---|---|---|---|
  | knitroom-04 | ineligible (R001·R104·R107) | refer | S001·R107 (한도 500만 원) |
  | leather-14 | ineligible (R001·R104·R107) | refer | S001·R107 (한도 500만 원) |
  | petfood-07 | eligible | ineligible | R003 |
  | ceramic-08 | refer (R107) | refer | R107·R109 |
  | tint-17 | ineligible (R001·R002·R901·R104·R107) | ineligible | R001·R002·R901·R104·R107 (S001 조건은 충족했으나 R002·R901이 막아 미적용) |
  | streetfit-19 | ineligible (R001·R002·R901·R104) | ineligible | R001·R002·R901·R104·R110 (S001·S002 조건 미충족, 평점 3.8) |

  나머지 15개 데모 셀러는 v4 판정·사유가 cash_only와 같다(`test_policy_v4_sellers.py`).
- **petfood·ceramic의 v3 판정 변화:** 없다. 두 셀러만 계좌 합성에 셀러 훅을 걸어(petfood-07 판매정지 7일 동안 주력 플랫폼 주문 0, ceramic-08 최근 90일 반품률 약 18%) 합성 지문이 바뀌었다(petfood-07 `09c9d812b4991db7` → `b4c9cc0f667ef53b`, ceramic-08 `a5e85591324b25f3` → `ff34510fc5cd7e7c`). 기준일 2026-11-17·신청 500만 원·6개월로 잰 v3 판정은 petfood-07 `eligible`(사유 없음, DSCR 1.74)·ceramic-08 `refer`(R107, DSCR 1.21)로 훅 전과 같다. 다른 셀러와 평가 케이스 지문은 그대로다.
- **`P:S002` 근거가 없는 이유:** S002는 `outcome: pass` 규칙이라 적용돼도 사유 코드를 남기지 않는다. 근거 ID `P:<코드>:observed`·`P:<코드>:threshold`는 사유 코드에서 만들어지므로(S001은 첫 조건의 field·관측값·기준값을 사유에 싣는다) `P:S002`는 근거 카탈로그에 생기지 않는다. 확인 사항 근거 접두사에는 `P:S002:`가 들어 있지만 인용할 ID가 없다. S002가 적용됐다는 사실은 정책 추적(`substitutions`)에서 본다.
- **심사역 확인 사항:** S002로 적격이 돼도 모든 신청은 `awaiting_officer`에서 심사역이 결정하므로 자동 승인은 없다.
- **배포 순서·호환:** 정책 → mockapi → 오케스트레이터 → 콘솔 순서로 올린다. `mkt_*` 값이 하나도 없으면 정책 응답에서 `cash_only` 키를 뺀다(v3와 같은 모양, 버전 문자열만 v4). 옛 저장 문서에는 `cash_only`가 없거나 `null`인데, 콘솔은 둘 다 없는 것으로 다룬다. `ReasonCode.code` 패턴은 `^[RS]\d{3}$`로 넓어졌으므로 콘솔·오케스트레이터는 S 코드를 받아들인다.
- **동의·삭제:** 새 동의 범위 `marketplace`(`ConsentScope.MARKETPLACE`)와 원천 `marketplace.json`은 ADR-009 삭제 흐름에 포함된다. 신청 문서에는 파생 지표와 제재의 날짜·종류·플랫폼만 남고 자유 텍스트 사유는 없다.

## 2026-12-22 개정: 규칙 저장소 분리

규칙 **판정**은 그대로 결정적 엔진이 하고, 규칙 **본문의 보관·공급**만 바꿨다. 설계는 `docs/superpowers/specs/2026-12-22-rules-store-worm-appconfig-design.md`다.

- **동기:** 규칙 YAML이 컨테이너 이미지에 박혀 있으면, 이미지를 배포할 수 있는 사람이 소리 없이 규칙을 바꿀 수 있고 과거 결정이 어떤 규칙 본문으로 내려졌는지 사후에 증명하기 어렵다. 게시한 버전을 변경 불가로 보관하고 현행 버전을 별도 포인터로 가리키게 한다.
- **저장:** Git YAML → 게시 Job `job-rules` → Blob WORM(저장소 계정 `strul<sfx>`, 컨테이너 `rulesets`, 시간 기반 보존 1,825일) + App Configuration `appcs-<sfx>`의 포인터. `policy:ruleset:<version>`에 `{sha256, published_at, source_image}`, `policy:current:<product_version>`에 `{rules_version, sha256}`를 둔다. Blob은 `<version>.yaml`로 `If-None-Match: *` 업로드하고, 해시는 `src/policy/rulesets/published.json`이 고정한다.
- **권한 분리:** 읽기(Storage Blob Data Reader·App Configuration Data Reader)는 `id-apps`·`id-console`·`id-eval`, 쓰기(Blob Data Contributor·App Configuration Data Owner)는 전용 `id-rules`뿐이다. 두 저장소 모두 PE 전용이고 로컬 인증을 끈다. 게시 권한은 코드를 배포할 권한과 같고(ACR push + Container Apps 갱신), 게시 Job은 자기 이미지에 든 YAML만 읽으므로 임의 내용 입력 경로가 없다. `ops rules publish`는 추적 변경 없음·HEAD ⊆ origin/main·`published.json` 해시 일치를 먼저 확인한다.
- **런타임:** policy·콘솔·eval은 포인터를 60초마다(`RULES_REFRESH_S`) 폴링한다. 통신 장애 때는 마지막 정상본을 마지막 정상 확인 뒤 15분(`RULES_MAX_STALE_S`, 기본 900초)까지만 쓰며 `rules_stale`을 보고한다(2026-12-24). 한 번도 읽지 못했거나 15분을 넘겼거나, 본문·포인터 해시가 카탈로그와 다르면 policy는 503 `rules_unavailable`을 돌려주고 오케스트레이터가 fail-closed(`awaiting_officer`)로 처리한다. 상품 버전에 포인터가 없으면 400 `unsupported_product_version`이다. `/healthz`는 `rules_version`·`rules_source`(`bundled`\|`azure`)·`rules_stale`을 알린다. 저장소 설정이 없으면 동봉 YAML을 쓴다.
- **무결성 오류는 즉시 닫는다(2026-12-24):** 해시 불일치는 장애가 아니라 변조 신호라, 마지막 정상본으로 돌아가지 않고 바로 실패한다(`RulesIntegrityError`는 `RulesUnavailable`의 하위 클래스라 콘솔·policy 모두 같은 경로로 닫힌다). 이때 `policy.rules` 로거가 `rules_integrity_failed`(`rules_version`·`expected`·`actual`)를 남기고 경보 `alert-rules-integrity`(15분·5분)가 울린다. 판정 응답과 저장되는 판정 기록에는 적용한 규칙 본문의 검증된 해시 `rules_sha256`이 함께 남는다(이전 판정에는 없다).
- **규칙 파생 값도 버전을 따른다:** 콘솔 신호등 기준과 조기경보 하한이 코드 상수(`SIGNAL_RULES`·`BASIS_METRICS`)에서 결정의 `rules_version`을 따르는 `signal_rules(rules_version)`·`monitor_basis`로 바뀌었다. S003·S005 대사율 하한(0.95·0.90)과 S004 주문 비율(0.75)은 `usd-v2.yaml` 대체 항목의 `monitor` 필드로 옮겼다. 평가는 현행 버전을 기준으로 버전별 `UW_EXPECTED`로 채점한다. 새 버전의 평가 기대치가 eval 이미지에 들어 있어야 하므로, 새 버전 게시는 eval 이미지 배포를 거친다(policy·콘솔·런타임은 재배포하지 않는다).
- **WORM 잠금:** 처음에는 unlocked로 둔다. 잠금(`az storage container immutability-policy lock`)은 되돌릴 수 없고 보존 기간 동안 계정·리소스 그룹을 지울 수 없으므로, 승인된 운영 전환 때 한 번만 한다([런북](../runbook/deploy.md#규칙-저장소blob-worm--app-configuration)).
- **한계:** 편집 GUI가 없고, Developer SKU App Configuration은 SLA가 없다([한계](../limitations.md#규칙-저장소)).

## 검토한 대안
| 대안 | 장점 | 기각 이유 |
|---|---|---|
| LLM이 자격·한도까지 판정 | 코드가 적고 유연 | 감사·재현·버전 관리 불가, 규제·과제 요구 위반, 프롬프트 주입에 취약 |
| 코드 하드코딩 규칙 | 가장 빠름 | 규칙 변경이 재배포를 요구하고 버전 추적·근거 노출이 어려움 |
| Policy 실패 시 fail-open(기본 승인 진행) | 가용성 높음 | 판정 없이 승인이 새어 신용 리스크·규제 위반. 거부(fail-closed)가 안전 |
| 정책 거절 건은 사람도 승인 불가(개정 전 방식) | 통제가 가장 단순 | 정책은 심사역 판단을 돕는 도구이고 최종 책임은 사람에게 있다. 소명 자료로 예외를 인정할 길이 없으면 HITL이 형식이 된다. 확인·사유·감사 표시를 조건으로 예외 승인을 허용 |
| 규칙을 이미지에만 두기(2026-12-22 개정 전) | 단순하고 외부 의존이 없다 | 이미지 배포 권한자가 규칙을 조용히 바꿀 수 있고, 게시된 본문이 불변임을 증명할 수 없다. 개정이 보관·공급만 분리했다 |
| 규칙을 앱 설정(App Configuration) 값으로만 두기 | 실시간 변경이 쉽다 | 값을 덮어쓰거나 지울 수 있어 불변 보관이 안 된다. 포인터·해시만 App Configuration에 두고 본문은 WORM Blob에 둔다 |

## 결과
- 장점: 모든 판정에 규칙 버전·reason code가 붙어 설명 가능하고, 서비스 장애가 자동 승인으로 이어지지 않는다. 실측 policy-down에서 3건 모두 `policy:failed`로 멈추고 `awaiting_officer`로 복귀, `alert-policy-circuit-open` 발화(`docs/runbook/deploy-history.md:584`; 원시 `ops/reports/fault-20261102111750/`).
- 대가: Policy 장애 시 심사역 수동 심사로 부하가 쏠리고 자동 처리량이 떨어진다. 서킷 상태가 인스턴스별이라(ADR-001) 신청별 시험(half-open) 호출 수가 다르다(`docs/runbook/deploy-history.md:584`). 예외 승인은 정책 밖 신용 위험을 심사역 책임으로 옮기므로, 운영 전환 시 예외 승인률 모니터링과 2인 승인(관리자 결재) 검토가 필요하다.

## 재검토 조건
- 규칙셋이 커져 규칙 엔진 외부화(예: 전용 룰 서비스·DMN)가 필요할 때.
- 규칙 변경 승인에 두 사람 이상의 결재나 편집 GUI가 필요해질 때(현재는 PR·머지 승인이 유일한 변경 통제이고 WORM은 잠그지 않은 상태), 또는 App Configuration SLA가 필요해 SKU를 올려야 할 때.
- Flex 다중 인스턴스에서 전역 서킷이 필요할 때(분산 서킷, ADR-001).
- 실데이터 규제 검토에서 금리·한도 규칙 거버넌스 요건이 강화될 때.

## 근거
- 구현: `src/policy/rulesets/usd-v2.yaml`(현행, `usd-v1.yaml` 함께 있음). 원화 `v4.yaml`(당시 기본)·`v3.yaml`·`v2.yaml`·`v1.yaml`과 `tests/mockapis/test_policy_v4_sellers.py`는 커밋 `8fbc821f`(2026-11-29)에서 지웠다. 정산 지표 `src/agents/pg_ledger.py`, 셀러 지표 `src/agents/marketplace.py`, `src/policy/rules.py`, `src/policy/engine.py:167`(`rules_version`), `src/policy/app.py`. 결정 절의 `engine.py` `:66`·`:74`와 `orchestration.py` 줄 번호는 작성 당시(커밋 `10e1177e`) 기준이다.
- fail-closed: `src/orchestrator/journey/graph.py:440-450`(`_on_policy`, 2026-12-19 전에는 커밋 `4e6e154`의 `src/orchestrator/journey/orchestration.py:240-243`), `src/orchestrator/journey/validation.py`(예외 승인 검사 `validate_officer_decision`, 2026-11-29 전 `_validate_override`).
- 서킷: `src/orchestrator/journey/circuit.py`, `src/orchestrator/journey/adapters.py`.
- 실측: `ops/reports/load-20261102110233/report.md` 4장(정책 호출 수·`circuit_open`), 서킷 half-open·경보는 `docs/runbook/deploy-history.md:584`.
- 규칙 저장소(2026-12-22): `src/policy/store.py`, `src/policy/rulesets/published.json`, `src/opsjob/rules.py`, `src/ops/rules.py`, `infra/modules/appconfig.bicep`, `tests/policy/test_store.py`, `tests/infra/test_rules_store.py`, 설계 `docs/superpowers/specs/2026-12-22-rules-store-worm-appconfig-design.md`.
- 상위 Spec: `docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md` §4.1.
