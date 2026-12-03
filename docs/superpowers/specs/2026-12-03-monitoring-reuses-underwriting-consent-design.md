# 사후 감시가 심사 동의를 재사용하는 설계 (2026-12-03)

## 의도

고객이 대출을 한 번 신청하고 26주 사후 감시 재생을 돌리면 고객 콘솔 `동의 관리`에 동의가 두 개(심사 동의 + 사후 감시 동의) 보인다. 재생을 다시 돌릴 때마다 사후 감시 동의가 하나씩 더 생긴다. 사후 감시는 데모 목적이고 심사 동의의 기간이 1년(`CONSENT_TTL_DAYS = 365`)이라 26주 재생을 충분히 덮으므로, 별도의 사후 감시 동의 없이 심사 동의 하나로 신청·사후 감시를 모두 처리한다(사용자 결정).

## 현재 동작

- 신청: `src/orchestrator/journey/activities.py:221-223`이 범위 `account, tax, pg, marketplace`, 목적 `Working capital loan assessment`로 동의를 만든다. 대출 문서의 `underwriting_consent_id`가 이 동의다.
- 사후 감시 재생 시작(`start_replay`, `src/orchestrator/journey/monitoring.py:259-306`): 재생마다 Mock `POST /consents`로 범위 `USD_MONITORING_SCOPES = ("account", "pg", "marketplace")`, 목적 `Post-loan monitoring`의 새 동의를 만들고, `schedule_lifecycle`로 동의 문서·수명주기를 시작하고, `loan["monitoring_consent_ids"]`에 쌓는다. 받은 토큰으로 `flow`·`pg_flow`·`market_flow`를 받아 그 동의의 원천 컨테이너(`raw_container(consent_id)`)에 `flow.json`·`pg_flow.json`·`market_flow.json`으로 저장하고, `loan["monitoring"]["consent_id"]`에 그 동의 ID를 둔다.
- 사후 원천을 읽는 곳(`_stored_flow`, `_market`, PG 원장 읽기, `run_consent_agent`, 번역용 `pretranslate._loan_raw`)은 모두 `loan["monitoring"]["consent_id"]`로 컨테이너를 찾는다.
- 접근 토큰은 Mock이 동의를 만들 때 한 번만 발급하는 서명 토큰(`issue_token`, 동의 내용 JSON + HMAC)이고 어디에도 저장하지 않는다. 배포용 레지스트리(`BlobConsentRegistry`)는 동의 ID별 `active`/`revoked` 표시만 저장한다. 그래서 지금은 심사 동의의 토큰을 다시 얻을 방법이 없다.
- 심사 동의는 승인 뒤에도 살아 있다. 목적 종료는 거절·결정 없이 종료·실패 때와 상환 완료(`loan_repaid`, `_settle_payoff`) 때뿐이다.

## 목표

1. 재생 시작 때 새 동의를 만들지 않는다. 심사 동의에 대해 Mock에서 사후 감시 범위로 좁힌 토큰을 다시 받아 쓴다.
2. 사후 원천 파일(`flow.json`·`pg_flow.json`·`market_flow.json`)은 심사 동의의 원천 컨테이너에 저장한다. 심사 원천과 파일 이름이 겹치지 않는다(`profile`·`transactions`·`tax`·`pg`·`marketplace.json`).
3. 고객 콘솔 `동의 관리`에는 대출 한 건당 동의가 하나(심사 동의)만 보인다. 철회·만료·목적 종료(상환 완료 포함)가 이 동의 하나로 신청 원천과 사후 원천을 함께 지운다.

## 비목표·반목표

- 심사 동의의 범위·목적 문구·기간은 바꾸지 않는다.
- 이미 만들어진 사후 감시 동의 문서·수명주기는 지우거나 바꾸지 않는다(만료·목적 종료로 정상 정리된다).
- 토큰을 Cosmos·Key Vault 등에 저장하지 않는다(사용자가 기각).
- 반목표: 심사 동의가 끝났는데 재발급 토큰으로 원천을 받는 것, 재발급 토큰이 원래 동의보다 넓은 범위나 긴 기간을 갖는 것.

## 접근 방법

| 안 | 내용 | 장단점 | 결정 |
|---|---|---|---|
| A. Mock 토큰 재발급 API | 레지스트리에 동의 내용을 보관하고, 유효한 동의에 한해 같은 동의 ID로 범위를 좁힌 토큰을 다시 서명 | 토큰을 저장하지 않음. 권한 판단은 동의 발급처(Mock)가 한다. 변경 전 동의는 재발급 불가 | **채택**(사용자 선택) |
| B. 심사 토큰 보관 | 신청 때 받은 토큰을 저장소에 두고 재사용 | 구현은 단순하지만 365일짜리 전체 범위 bearer 토큰을 저장 | 기각(보안) |
| C. 사후 감시 동의 유지 + 재생 간 재사용 | 유효한 사후 감시 동의가 있으면 새로 만들지 않음 | 동의 2개는 그대로 | 기각(사용자 의도와 다름) |
| D. 현행 유지 | — | — | 기각 |

## 정해진 것

### Mock API (`src/mockapis`)

- `GrantAuthority`에 `get(consent_id) -> ConsentGrant | None`을 추가한다. `ConsentRegistry`는 이미 있다. `BlobConsentRegistry.record`는 기존 `active` 표시 블롭에 더해 동의 내용(`grant.model_dump_json()`)을 별도 블롭(예: `<id>.grant`, 덮어쓰기 금지)으로 쓰고, `get`이 그것을 읽는다. 기존 `active`/`revoked` 블롭 형식과 `active()`·`revoke()`는 그대로다. **(내 판단)** 블롭 이름은 구현자가 정하되 `active()`가 읽는 블롭과 겹치지 않아야 한다.
- 새 엔드포인트 `POST /consents/{consent_id}/token`, 본문 `{"scopes": [...]}`. 응답은 `POST /consents`와 같은 `UsdConsentResponse`(같은 `consent_id`, 원래 `expires_at`, 상품 메타 포함)다. 새 토큰의 grant는 원래 grant에서 `scopes`만 요청 범위로 바꾼 것이다.
  - 동의 내용이 없음(형식이 틀린 ID 포함) → 404 `unknown_consent`
  - 철회됨(`active()`가 거짓) → 401 `revoked`
  - 만료됨 → 401 `expired`
  - 요청 범위가 원래 범위의 부분집합이 아님 또는 빈 범위 → 403 `scope`
  - `fault == "unavailable"`이면 503(기존 규칙과 같게)

### 오케스트레이터

- `MockApi` 프로토콜(`activities.py:89` 근처)과 `HttpMockApi`(`adapters.py`)에 `reissue_token(consent_id, scopes) -> dict`를 더한다. 테스트용 가짜 구현도 맞춘다.
- `start_replay`:
  - 동의 생성·`schedule_lifecycle`·`monitoring_consent_ids` 추가를 없앤다.
  - `consent_id = loan["underwriting_consent_id"]`로 두고 `deps.mock.reissue_token(consent_id, list(USD_MONITORING_SCOPES))`로 토큰을 받는다. 상품 메타 검사(`is_usd`)는 그대로 한다.
  - `loan["monitoring"]["consent_id"]`에 심사 동의 ID를 넣는다. 그러면 사후 원천의 저장·읽기 코드와 번역용 원천 로딩은 바뀌지 않는다.
  - 재발급이 401(`revoked`/`expired`)이면 지금의 `ConsentEnded`처럼 `stopped` + `monitoring_consent_ended`로 끝낸다. **(내 판단)** 오류 코드 문자열은 기존 기록과의 호환을 위해 그대로 두고, 콘솔 라벨이 "사후 감시 동의"를 가리키면 "동의 종료"로 고친다.
  - 재발급이 404(`unknown_consent`, 변경 전에 만든 동의라 Mock에 내용이 없음)이면 재생을 `failed`로 끝내고 오류 `consent_reissue_unavailable`을 남긴다. 콘솔은 "이 신청의 동의로는 재생할 수 없습니다. 새로 신청해 주세요."에 해당하는 문구를 보인다. 예전 방식(사후 감시 동의 생성)으로 되돌아가지 않는다(사용자 승인).
- `_settle_payoff`는 그대로 둔다. 예전 대출의 `monitoring_consent_ids`·`monitoring.consent_id`를 계속 읽어 남은 사후 감시 동의도 목적 종료하고, 새 대출은 심사 동의 ID 하나로 중복 제거된다.
- `_resume_blocker`의 두 번째 검사(사후 동의)는 같은 ID면 중복일 뿐이라 남겨도 되고, 문구만 일반화해도 된다(구현자 판단).
- `USD_MONITORING_SCOPES`는 재발급 범위로 계속 쓴다(심사 범위에서 `tax`를 뺀 것).

### 콘솔

- 동의 목록은 동의 문서를 그대로 그리므로 별도 변경이 필요 없다. 새 대출은 `동의 관리`에 심사 동의 하나만 보인다. 예전 대출의 사후 감시 동의는 지금처럼 보인다.
- 새 오류 코드(`consent_reissue_unavailable`)의 라벨과 `locales/ko` 번역을 더한다.

## 검증

- `tests/mockapis`: 재발급 성공(같은 ID·좁힌 범위·원래 만료), 범위 확대 403, 철회 401, 만료 401, 모르는 동의 404, `BlobConsentRegistry`의 동의 내용 저장·읽기.
- `tests/orchestrator/test_monitoring_handlers.py`: 재생 시작이 새 동의를 만들지 않고 `create_consent`를 부르지 않음, `monitoring.consent_id == underwriting_consent_id`, 사후 원천이 심사 동의 컨테이너에 저장됨, `monitoring_consent_ids`가 늘지 않음, 재발급 401 → `stopped`, 404 → `failed`(`consent_reissue_unavailable`), 상환 완료 목적 종료가 심사 동의에 한 번 감. 기존 테스트 중 사후 감시 동의 생성을 전제로 한 단언은 새 동작에 맞게 고친다.
- 영향받는 콘솔·i18n 테스트(`tests/console`) 통과.

## 문서

- `docs/agents.md`(동의 안내 절의 "심사·사후 감시 동의", 다국어 번역 절의 "모니터링 동의의 사후 흐름"), `docs/adr/ADR-013-agent-autonomy-mapping.md`(`loan_repaid` 대상), `docs/architecture.md`의 사후 흐름·동의 설명을 "사후 감시는 심사 동의로 재발급한 토큰을 쓴다"로 고친다. 2026-12-02 설계 문서처럼 이력 문서는 고치지 않는다.

## 구현자에게 맡기는 것

- 동의 내용 블롭 이름, 재발급 요청·응답 모델 이름.
- 콘솔 오류 문구의 정확한 표현.
- `_resume_blocker` 정리 여부.
