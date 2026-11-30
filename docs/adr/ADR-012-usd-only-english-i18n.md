# ADR-012: USD 단일 상품, 영어 원문, 자체 JSON 카탈로그 i18n

## 상태
채택(2026-11-29) · as-built. KRW 상품과 데이터는 [삭제됨(2026-11-29)](../runbook/krw-purge.md)이다.

## 맥락
- USD 상품이 생긴 뒤에도 KRW는 "읽기 전용 archive"로 남아 있었다. `src` 안 KRW 참조가 484곳(약 70개 파일, 테스트 약 60개 파일)이었고, 신규 기능마다 KRW 분기를 함께 유지해야 했다.
- UI 원문 키가 한국어였다(카탈로그 1,319개). 그런데 USD 상품의 데이터는 영어라 원문 언어가 맞지 않았다.
- 데이터 기계 번역은 ko→en 한 방향만 지원했다. 언어를 추가할 축이 없었다.
- 스펙: `docs/superpowers/specs/2026-11-29-usd-only-english-i18n-design.md`.

## 결정
- **USD 단일 상품.** KRW 코드를 제거한다. `product_of`는 USD가 아닌 값을 거절한다. 신청 금액은 $100\~$10,000(`MIN_REQUEST_CENTS`·`MAX_REQUEST_CENTS`, `src/shared/money.py`)이다.
- **영어가 원문 언어.** UI 메시지 키는 영어 원문이고, 한국어는 번역 카탈로그다.
- **i18n A안: 기존 JSON 카탈로그를 유지한다.** `console/i18n.py`가 영어 원문을 메시지 키로 쓰고, `locales/<lang>/` 폴더 목록이 지원 언어 목록이다(`src/console/locales/README.md`).
- **데이터 번역에 언어 축을 둔다.** `detect_lang`이 원문 언어를 찾고, `Translator.translate(texts, source, target)`가 번역한다. `translations` 문서는 `{id=sha256(lang+"\n"+masked), owner_id, source, lang, text, model, translated_at}` 모양이다. 대상 언어는 `TRANSLATION_TARGETS`(기본 `ko`)이고, 캐시 세대 `LEASE_GENERATION`은 3이다.
- **KRW 데이터는 백업 없이 삭제한다.** VNet Job(`ops.purge_krw`)으로 dry-run 뒤 execute했다. 백업은 사용자가 하지 않기로 결정했다.

## 검토한 대안
| 대안 | 장점 | 기각 이유 |
|---|---|---|
| B. 표준 gettext(Babel `.po`/`.mo`) | 도구 생태계, 번역가 도구 호환 | 빌드 단계와 의존성이 늘고 1,319개 항목을 옮겨야 한다. 이번 범위(언어 2개)에 비해 무겁다 |
| C. 고정 메시지 ID(`home.title`) | 원문 문구를 바꿔도 키가 안 바뀜 | 호출 지점 1,319곳을 고쳐야 하고 템플릿 가독성이 나빠진다 |
| KRW를 archive로 계속 보관 | 과거 데이터 조회 | KRW 분기 유지 비용이 계속 들고, 데모 데이터라 보존 가치가 낮다 |
| 삭제 전 백업 | 되돌릴 수 있음 | 사용자 결정: 백업 없이 삭제 |

## 결과
- `/legacy`와 `/legacy/loans`는 404를 반환한다. 콘솔 영어 화면에는 한글이 "한국어" 전환 링크 외에 없고, 한국어 상세 화면에는 기계 번역 표시가 붙는다.
- 삭제한 KRW 데이터: applications 146, loans 12, consents 146, classifications 118, deletion_proofs 12, translations 1,767, 원천 blob 134. Durable 인스턴스 268개를 종료하고 이력 292개를 지웠다. USD 데이터(applications 50, loans 26, consents 102, alerts 97, blob 102)는 그대로다. ACR 이미지 `purge-krw:9b9ccbb`, 고아 증명 71건, `cap-` 경보 405건은 일부러 남겼다([KRW 삭제 런북](../runbook/krw-purge.md)).
- 평가는 USD로 옮겼다(분류 `job-eval-g4nnrya`(규칙 기준선, 이력), 심사·안전성 `job-eval-b079a7z`, 조기경보 `job-eval-p6uxbbd`). 2026-11-30 Decision-1.1 복원 뒤 분류 현행 평가는 `job-eval-xv9ktac`다. 반사실 비교 가능 쌍은 KRW 기준 5/6에서 2/6으로 줄었다(비교 가능한 쌍의 일관성은 100% 유지). 프롬프트는 같으므로 USD 데이터셋에서 varied 쪽 luna 평가서가 검토를 통과하지 못해 비교 불가가 된 것으로 설명한다.
- 알려진 한계(전환 시점): 규칙 분류기는 어려운 영문 적요(hard_bank 144건)의 22.2%만 맞혔다(전환 당시 USD 심사에 의미 기반 분류 없음). 아래 재검토 조건에 따라 2026-11-30 Decision-1.1을 USD 경로에 복원해 84.7%가 됐다([ADR-005](ADR-005-classification-model.md#usd-경로-복원2026-11-30)). `owner_translations`는 채워지지 않는다. 영어 화면이 Cosmos를 한 번 더 읽는다. `DATA_ASSEMBLY_MODEL` 설정이 남아 있다(`CLASSIFIER_MODEL`과 `classifications` 컨테이너는 복원된 분류 경로가 다시 쓴다). 자세한 내용은 [한계](../limitations.md#에이전트모델)에 있다.
- 지원 언어를 늘리려면 `locales/<lang>/`을 추가하고 `TRANSLATION_TARGETS`에 코드를 넣으면 된다.

## 재검토 조건
- 언어가 더 늘거나 외부 번역가가 붙으면 gettext(B안)를 다시 검토한다.
- 실제 USD 고객이 생기면 KRW 삭제처럼 데이터 보존·삭제 정책을 새로 정한다.
- 의미 기반 거래 분류가 필요해지면(hard_bank 22.2%) 분류 모델을 다시 도입한다([ADR-005](ADR-005-classification-model.md)). → 2026-11-30 이 조건을 실행했다. Decision-1.1 + luna 폴백을 USD 경로에 복원했고, hard_bank 정확도는 84.7%다(`eval/reports/job-eval-xv9ktac/report.md`, [ADR-005](ADR-005-classification-model.md#usd-경로-복원2026-11-30)).

## 근거
- 스펙: `docs/superpowers/specs/2026-11-29-usd-only-english-i18n-design.md`
- 삭제 런북: [krw-purge](../runbook/krw-purge.md)
- 평가 보고서: `eval/reports/job-eval-g4nnrya/report.md`(분류 규칙 기준선), `eval/reports/job-eval-xv9ktac/report.md`(분류 현행, 2026-11-30), `eval/reports/job-eval-b079a7z/report.md`, `eval/reports/job-eval-p6uxbbd/report.md`
- 코드: `src/console/i18n.py`, `src/console/locales/README.md`, `src/agents/translator.py`, `src/ops/purge_krw.py`, `src/shared/money.py`
- 배포 기록: [deploy-history](../runbook/deploy-history.md)
