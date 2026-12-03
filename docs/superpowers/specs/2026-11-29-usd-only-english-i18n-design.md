# USD 단일 상품 · 영어 원문 · 다국어(i18n) 구조 설계

- 작성일: 2026-11-29
- 상태: 초안(사용자 검토 대기)
- 관련: [USD 전환 계획](../plans/2026-11-24-english-usd-service.md), [USD 전환 런북](../../runbook/usd-cutover.md), [에이전트 문서 · 영문 화면 번역](../../agents.md#다국어-데이터-번역), [화면 번역 규칙](../../../src/console/locales/README.md)

## 1. 의도와 배경

AMALend는 USD 상품으로 전환을 마쳤다. 그런데도 코드와 데이터는 아직 "KRW가 원래 상품, USD는 덧붙인 상품"인 모양이다.

- KRW 상품은 신규 접수가 없고 `/legacy/...` 직접 주소로만 열리는 아카이브다. 그런데도 `src` 약 70개 파일(484곳)과 테스트 약 60개 파일에 KRW 분기가 남아 있다.
- 화면 문구는 한국어 원문이 메시지 키다(카탈로그 1,319개). 영어는 이를 옮긴 번역이고, 기본 표시 언어라서 "메인"처럼 보일 뿐이다.
- 반대로 USD 데이터(에이전트 의견, 경보, 안내문, 정책 사유)는 영어가 원문이다. 그래서 원문 언어가 "UI는 한국어, 데이터는 영어"로 엇갈려 있다.
- 데이터 번역(사전 번역, 즉시 번역)은 한국어→영어 한 방향만 된다. 그래서 한국어 화면에서는 USD 데이터가 영어로 남는다.

사용자 요청은 다음 세 가지다.

1. KRW 상품을 모두 지운다. 코드와 Azure에 남은 데이터가 대상이다.
2. 영어를 원문(메인)으로 삼는다. 화면 문구도 영어가 원문이다.
3. i18n 다국어 구조를 만들어 한국어로 바꿔 보는 기능을 지원한다.

## 2. 목표 · 비목표 · 반목표

### 목표

- 운영 상품은 USD 하나이고, 코드에 KRW 상품 경로가 없다. 대상은 `_krw` 계약 필드, `/legacy` 경로, `legacy=` 질의 모드, KRW 정책 규칙(v1~v4), KRW 셀러·시뮬레이터, KRW 평가 데이터셋이다.
- Azure의 KRW 기록(Cosmos 문서, 동의 원천 Blob, 그 기록에 딸린 번역·삭제 증명·분류 캐시, 남은 오케스트레이션)은 **백업 없이 삭제**한다(사용자 결정).
- 화면 문구의 메시지 키는 영어 원문이다. 한국어는 `locales/ko/*.json`(영어 원문 → 한국어) 번역이다.
- 지원 언어는 `locales/<언어>/` 폴더로 정한다. 새 언어는 카탈로그 폴더를 더하고 언어 이름 하나만 등록하면 화면 문구가 바뀐다. 데이터 번역도 설정으로 대상 언어를 늘릴 수 있다.
- 한국어 화면에서 에이전트가 쓴 영어 데이터를 **영어→한국어 기계 번역**으로 보여 준다. 지금의 4단계 흐름(카탈로그 → 저장 번역 → 메모리 캐시 → 지연 번역), 가명 토큰 보존, 기계 번역 표시, 원문이 감사 기준이라는 원칙은 그대로다.
- KRW 데이터로 돌던 평가 suite(`classify`, `underwriting`, `early_warning`, `safety`)를 **USD 합성 데이터로 옮겨** 다시 실행하고, 새 보고서를 남긴다(사용자 결정).

### 비목표

- 문서(`docs/`), 코드 주석, docstring, 로그 메시지의 언어는 한국어로 둔다. KRW 제거와 i18n에 관련된 서술만 갱신한다(사용자 결정).
- 과거 이력은 그대로 둔다. 대상은 `eval/reports/*` 보고서, ADR, 블로그, 발표 자료, 계획·설계 문서다.
- USD 쪽 모듈과 파일의 이름은 바꾸지 않는다. `usd_*.py`, `UsdProduct`, `shared/krcalendar.py` 등이 해당한다. 동작이 같으면 이름 정리는 하지 않는다.
- 표준 gettext(Babel `.po`)나 고정 메시지 ID로 옮기지 않는다(B·C안 기각, §4).
- 차주용 다국어 발송은 하지 않는다. 차주에게 실제로 보내는 문구는 계속 영어 원문 하나다.
- 복수형(`ngettext`)과 CLDR 기반 숫자·날짜 형식은 넣지 않는다. 지금 화면이 쓰는 `$` 금액과 KST 시각 형식을 그대로 쓴다.

### 반목표 (기술적으로 돌아가도 실패로 본다)

- USD 에이전트의 동작이나 출력이 바뀐다. 지시문, 도구 설명, 검증, 모델이 해당한다.
- 영어 기본 화면이 지금의 USD 영어 화면과 달라진다. 지워진 KRW 링크와 언어 전환 표시는 예외다.
- 영어 화면에 한국어 UI 문구가 섞이거나, 한국어 화면에 번역 안 된 영어 UI 문구가 섞인다. 데이터 문구는 예외다.
- 번역 모델에 가명처리 안 된 문구가 간다. 또는 기계 번역이 원문을 대체해 감사 기준이 흐려진다.
- KRW 삭제가 USD 기록을 하나라도 건드린다. 또는 삭제하려고 Cosmos·Storage의 공용 네트워크 접근이나 로컬 키 인증을 켠다.

## 3. 제약

- 지금 USD가 KRW 출신 모듈 일부를 함께 쓴다. KRW 전용으로 보이는 모듈도 지우기 전에 USD 의존을 확인해야 한다.
  - `mockapis/synth.py`·`postloan.py`가 `sellerdata/engine.py`·`costs.py`·`categories.py`·`personas.py`·`marketplace.py`를 가져온다.
  - `agents/usd_monitoring.py`가 `ledger_monitor`·`monitoring.week_window`·`pg_ledger.weekly_reconciliation`·`forecast.project_usd`를 쓴다.
  - `usd_early_warning.py`가 `early_warning`·`underwriting`의 공용 부분을 가져온다.
  - USD 셀러 생성이 `demo.py`의 데모 ID·시드 21개(KRW 페르소나와 같은 ID)를 쓴다.
- USD 장면 셀러와 시드는 바뀌면 안 된다. ID와 시드가 같아야 같은 장면이 재현된다.
- 데이터 평면이 사설이다(Cosmos `publicNetworkAccess: Disabled`, `disableLocalAuth: true`). 삭제는 VNet 안에서 관리 ID로 실행해야 한다.
- 변경 피드 사전 번역은 리스 세대(`LEASE_GENERATION`)로 백필한다. 대상 경로나 언어를 바꾸면 세대를 올려야 다시 읽는다.
- 콘솔은 Cosmos에 쓰지 않는다. 즉시 번역 결과는 메모리 캐시에만 남는다.
- 평가 실행은 비용이 든다. 기존 평가 예산 한도 안에서 suite별로 나눠 실행한다(지난번 $5.45 예산 정지 교훈).
- 커밋은 기존 규칙을 따른다(`freeman9844` 토큰으로 push, Copilot 트레일러).

## 4. 접근 방식 (검토한 안과 선택)

| 안 | 내용 | 판단 |
|---|---|---|
| **A. 지금 구조를 뒤집기 (선택)** | 직접 만든 JSON 카탈로그(`console/i18n.py`)를 유지하고 메시지 키를 영어 원문으로 바꾼다. `locales/ko/*.json`을 새로 두고, 지원 언어는 폴더에서 찾는다. 데이터 번역에 언어 축을 더한다. | 템플릿의 `_()` 620곳과 테스트 가드를 그대로 쓴다. 한국어 카탈로그는 기존 영어 카탈로그를 뒤집어 자동으로 만든다. 의존성이 늘지 않는다. |
| B. 표준 gettext(Babel `.po`/`.mo`) | `pybabel`로 추출하고 Jinja i18n 확장을 쓴다. 복수형과 번역 도구를 지원한다. | 빌드 단계와 의존성이 늘고 1,319개를 옮겨야 한다. 외부 번역가가 없는 캡스톤 범위에는 과하다. |
| C. 고정 메시지 ID(`home.title`) | 키와 문구를 분리한다. | 호출부 1,319곳을 다시 쓰고 템플릿 가독성이 떨어진다. |

사용자가 A안을 골랐다. KRW 제거는 방법이 하나뿐이다(지우기). 순서는 **KRW 제거를 먼저 하고 그다음 i18n 전환**으로 한다. 반대로 하면 곧 지울 KRW 문구 수백 개까지 뒤집고 번역해야 한다.

## 5. 설계

### 5.1 KRW 상품 제거 (코드)

**원칙:** "KRW 전용"이면 지우고, "USD가 쓰는 공용"이면 남긴다. 파일 단위 판단은 import 그래프로 한다.

1. **계약과 판별**
   - `shared/contracts.py`, `shared/product_context.py`, `shared/portfolio.py`에서 KRW 계약을 지운다. 대상은 `*_krw` 필드, `ApplicantProfile`·`Transaction`의 KRW 전용 형태, 판별에서 None을 KRW로 보는 분기다.
   - `product_of(record)`는 USD 계약이 없는 기록을 받으면 **거부**한다(예외 또는 명시적 오류). 그 뒤의 `if product else` 분기는 USD 쪽만 남긴다.
   - USD 계약이 상속하는 공용 기반 클래스(`UsdProfile`의 `ApplicantProfile` 상속 등)는 필요한 만큼 남기거나 USD 쪽으로 합친다. 구조는 builder가 정한다.
2. **에이전트**
   - `underwriting`, `collections`, `early_warning`, `notices`, `officer_chat`, `txn_classify`, `data_assembly`, `features`, `marketplace`, `pg_ledger`, `monitoring`, `forecast`, `escalation`, `ledger_monitor`가 대상이다.
   - KRW 분기, 한국어 지시문(`ANALYST_INSTRUCTIONS` 등), 한국어 템플릿 문안, `_krw` 계산을 지운다. 지금 USD에 쓰이는 영어 지시문(`usd_language.native_spec`과 호출부의 영어 텍스트)이 유일한 지시문이 된다.
   - **USD 에이전트에 실제로 들어가는 지시문, 도구 설명, 출력 스키마는 바이트 단위로 같아야 한다**(§7 검증).
   - USD가 쓰는 공용 함수는 남긴다. `week_window`, `weekly_reconciliation`, `project_usd`, `ledger_monitor` 상수 등이 해당한다.
3. **정책 서비스:** `policy/rulesets/v1~v4.yaml`과 KRW 규칙 처리를 지운다. `usd-v1`, `usd-v2`만 남는다.
4. **모의 API(`mockapis`)**
   - KRW 시뮬레이터, 페르소나, 영수증, 사후 시나리오(`postloan_scenarios`), KRW 사례 생성(`generate_case`, `generate_postloan`)을 지운다.
   - USD 생성이 쓰는 부분은 남기거나 USD 모듈로 옮긴다. 데모 ID·시드(`demo.py`의 21개 + USD 전용 8개)는 USD 장면 정의로 옮겨 **값을 그대로** 둔다.
5. **콘솔**
   - `/legacy...` 경로 전부(`app.py`의 목록·대출·차주·이의·운영)를 지운다. 대상은 `legacy=` 인자(앱 프로토콜, `adapters.py`, `ops.py`, 저장소 질의), 템플릿의 `prefix`, `krw` 필터, `_krw` 분기, KRW 데이터 카탈로그 항목이다.
   - 옛 직접 링크는 404가 된다.
6. **오케스트레이터 · ops · opsjob · opsmetrics:** KRW 분기, KRW 부하 그리드, KRW 집계를 지운다. 사전 번역은 §5.3에서 바뀐다.
7. **테스트**
   - KRW 전용 테스트는 지운다(약 14개 파일). 대상은 `test_forecast`·`ledger_monitor`·`marketplace`·`pg_ledger`·`txn_classify`, `mockapis/test_policy_v3_thresholds`·`policy_v4_sellers`·`sellerdata*`·`receipts`·`marketplace_synth`, `evals/test_datasets`, `policy/test_engine`·`test_rules`다.
   - 혼합 테스트는 USD 단언만 남긴다. 지운 파일에 USD 단언이 있었다면 USD 테스트로 옮긴다.
8. **설정 · 인프라:** KRW 전용 환경 변수나 파라미터가 있으면 지운다. `USD_ORIGINATION_ENABLED`는 유지한다.

### 5.2 평가 suite의 USD 전환

- `evals/datasets.py`의 KRW 데이터셋을 USD 합성 사례(`usd_scenes.py`, `generate_usd_case`)로 바꾼다.
  - `classify`: USD 거래 적요 분류. 정답 라벨은 USD 생성기의 카테고리다.
  - `underwriting`: USD 장면과 아키타입별 기대 판정·근거다.
  - `early_warning`: 기존 `early_warning_usd`와 합쳐 suite 하나로 둔다.
  - `safety`: USD 의견 기준선 위의 주입·반사실 케이스다.
- 채점자, 리포트 형식(`report.py`)과 suite 이름은 유지한다. `early_warning_usd`는 별칭으로 남기거나 지운다(builder 판단).
- **지표 (설계자 판단):** USD에 같은 개념이 있는 지표는 이름을 유지한다. 분류 정확도, 판정 일치, 근거 인용, 주입 저항 등이 해당한다.
  - KRW 규칙에 묶인 지표는 USD 규칙의 대응 지표로 바꾼다. R101 `tax_bank_match_ratio`, R108 `settlement_gap_detection_rate`, S001 `seller_evidence_cited` → S003–S005, R111–R113. 보고서에 대응표를 적는다.
  - `early_warning`은 USD 단계 지표(`stage_match`, `valid_rate`, `forbidden_rate`)를 기준으로 한다. 경보 지표(정밀도, 재현율, 선행 기간, 원인 정확도)는 USD 장면에서 계산할 수 있는 것만 더한다.
  - 과거 KRW 보고서와는 "같은 개념" 수준에서만 비교한다.
- Azure 평가 작업으로 suite별로 실행하고 보고서를 `eval/reports/`에 남긴다. `docs/AGENTS.md`, `docs/limitations.md` 등의 인용 수치는 새 보고서로 갱신하되, 과거 수치는 "KRW 기준(이력)"으로 표시해 남긴다.

### 5.3 다국어 구조

#### 화면 문구 (`src/console/i18n.py`)

- `SOURCE = "en"`, `DEFAULT = "en"`이다. `LOCALES`는 `("en", *locales/ 아래 폴더)`로 시작할 때 정한다.
  - 언어별 표시 이름(자기 언어로 쓴 이름: English, 한국어)은 `locales/languages.json` 한 곳에 둔다.
  - 폴더는 있는데 이름이 없거나, 이름은 있는데 폴더가 없으면 시작할 때 실패한다.
- `CATALOGS`는 원문이 아닌 모든 언어를 읽는다. 원문 언어에는 카탈로그가 없다(키가 곧 문구).
- `_()`, `pgettext("ctx", ...)`, `label()`, `%(name)s` 규칙은 그대로다.
  - `*_LABELS` 사전의 표시명은 영어 원문으로 바꾼다.
  - `pgettext` 키는 `"context|English"`이다.
- **원문 전환은 자동 변환으로 한다.** 일회성 스크립트로 진행하고, 저장소에는 남기지 않는다.
  1. 템플릿과 Python의 `_("한국어")`·`pgettext(ctx, "한국어")`·`*_LABELS` 값을 `en` 카탈로그의 영어로 바꾼다.
  2. 같은 대응으로 `ko` 카탈로그(영어 → 한국어)를 만든다.
  3. **충돌은 자동으로 넘기지 않고 목록으로 낸다.** 서로 다른 한국어가 같은 영어가 되는 경우(예: 상태 "승인"과 "승인됨" → "Approved")다. 문맥(`pgettext`)을 더하거나 한국어를 하나로 맞춰 해결한다(builder 판단).
  4. `%(name)s` 자리표시자, `%%`, 따옴표·이스케이프를 보존하는지 검사한다.
- 파일 구성: `locales/ko/*.json`은 지금의 영역별 파일(base, customer, detail, home, monitoring, usd, data)을 따른다. KRW 전용 항목은 빠진다. `locales/en/`은 지운다.
- 언어 전환(`_lang.html`)은 `LOCALES`를 돌며 그린다. 현재 언어는 굵게, 나머지는 링크다.
- 언어 결정은 `?lang=` → 쿠키 → 영어 순이다. 쿠키 값은 지금도 `ko`/`en`이라 그대로 쓴다. `Accept-Language`는 지금처럼 쓰지 않는다(지금 동작 유지, builder가 원하면 추가 가능).
- `locales/README.md`를 새 규칙(영어 원문, 언어 추가 방법, 용어집 방향)으로 고친다.

#### 데이터 번역 (`console/translate.py`, `agents/translator.py`, `agents/pretranslate.py`, 오케스트레이터 사전 번역)

- **원문 언어 판별:** `has_korean()`을 문구의 원문 언어를 돌려주는 함수로 바꾼다(`detect_lang(text) -> str | None`).
  - 지원 언어의 문자 체계(한글 → ko, 라틴 → en)로 판단하고, 판단할 수 없으면 None(번역하지 않음)이다.
  - 번역 조건은 "원문 언어가 화면 언어와 다르다"이다. 심사역이 한국어로 쓴 사유를 영어 화면에서 볼 때처럼 한→영도 같은 규칙으로 동작한다.
  - 숫자·코드·토큰만 있는 문구는 번역하지 않는다.
- **번역기:** `Translator.translate(texts, source, target)`이다.
  - 지시문은 원문·대상 언어를 인자로 받는 하나의 템플릿이다. 용어집은 언어 쌍별 파일(예: `locales/glossary.<source>-<target>.json` 또는 기존 README 용어집을 데이터로 옮긴 것)에서 읽는다.
  - 금액 규칙은 "`$` 금액·숫자·날짜·규칙 코드·지표 ID·가명 토큰은 그대로"로 바꾼다. 원화 변환 규칙은 지운다.
  - 에이전트 이름(`console-translator`), 모델, 게이트웨이 연결은 그대로다.
- **저장 번역(`translations` 컨테이너)**
  - 문서를 `{"id": sha256(target + "\n" + masked), "owner_id", "source", "lang": target, "text", "model", "translated_at"}`로 바꾼다. 대상 언어가 키에 들어가 같은 문구의 여러 언어 번역이 공존한다.
  - 기존 문서(`en` 필드)는 모두 KRW 한→영 번역이라 §5.4에서 컨테이너째 비운다. 옛 모양과의 호환 읽기는 두지 않는다.
- **메모리 캐시 · 지연 번역**
  - 캐시 키에 대상 언어를 넣는다.
  - `data-mt` 요청과 `/i18n/translate`는 화면 언어를 대상으로 쓴다. 서버가 요청의 로캘(쿠키·쿼리)로 정하고, 클라이언트가 보낸 언어를 믿지 않는다.
  - HMAC 티켓(`mt_ticket`) 메시지에 대상 언어를 넣는다.
- **사전 번역(변경 피드)**
  - 추출 조건은 "허용 경로의 문자열 중 원문 언어가 대상 언어와 다른 것"이다.
  - 대상 언어 목록은 설정(`TRANSLATION_TARGETS`, 기본 `ko`)이다.
  - 허용 경로(`ALLOWLIST`)에는 지금 `|mt`로 보이지만 빠져 있는 USD 전용 필드를 더한다. `why_now`, `outlook`, `adjust_reason`(`loan.html`)이 해당한다(설계자 판단). 빠진 경로는 `test_pretranslate_coverage.py`가 잡는다.
  - 경로 추가와 언어 바뀜이 함께 반영되도록 `LEASE_GENERATION`을 올린다.
- **표시 규칙은 그대로다.**
  - `|mt`: 기계 번역은 점선 밑줄과 "기계 번역 · 원문" 툴팁을 단다.
  - `|mt_ref`: 차주에게 보낸·차주가 쓴 원문(영어)을 두고 한국어 참고 번역을 덧붙인다.
  - `|dt`·`|dl`: 카탈로그만 쓴다.
  - 영어 화면에서 영어 데이터는 아무 표시 없이 원문 그대로 나온다. 지금 USD 화면과 같다.
- **고정 데이터 문구:** 코드가 만든 고정 영어 데이터 문구는 `ko/data.json`으로 결정론 번역한다. 정책 사유, 고정 안내, 채널·업종 이름이 해당한다.
- **심사역 채팅 (설계자 판단):** 모델은 근거 경로만 고르고, 답변 문장은 서버가 `evidence_menu(snapshot, language)`로 만든다.
  - 모델 입력은 지금처럼 영어(`answer_language="en"`)로 고정한다. USD 에이전트 입력을 바꾸지 않으려는 것이다(반목표).
  - 한국어 화면에서는 서버가 답변의 라벨·안내 문구를 한국어 카탈로그로 보인다. 근거로 인용한 영어 문구(에이전트 claim·확인 사항)는 `|mt`와 같은 4단계 데이터 번역(기계 번역 표시 포함)으로 보인다.
  - 근거 경로와 수치 검증 규칙은 그대로다.

### 5.4 Azure 데이터 삭제 (백업 없음)

- **실행 위치:** VNet 안의 일회성 Container Apps Job이다.
  - 기존 작업 이미지·관리 ID를 쓰거나 전용 ID를 더한다. Cosmos 데이터 평면 쓰기 권한과 동의 Blob 컨테이너 삭제 권한이 필요하다.
  - 공용 네트워크와 로컬 키 인증은 켜지 않는다.
  - 코드는 `src/ops`의 명령 하나로 둔다(예: `python -m ops.purge_krw --dry-run|--execute`).
- **판별 규칙:** 컨테이너마다 USD 계약 필드가 없는 문서를 KRW로 본다. `shared/portfolio.py`의 판별과 같은 기준이며, 삭제 명령은 판별 함수를 **새 코드가 아니라 제거 전 판별 규칙의 사본**으로 가진다.
  - `applications`, `loans`, `alerts`, `grievances`, `consents`가 대상이다.
  - `deletion_proofs`는 삭제된 동의의 것을 지운다.
  - `translations`는 컨테이너 전체를 비운다(§5.3).
  - Blob은 KRW 동의의 `consent-<id>` 원천 컨테이너가 대상이다.
  - 오케스트레이터는 KRW 기록의 대기·실행 중 인스턴스를 종료하고 지운다.
- **상품 표시가 없는 문서 (설계자 판단)**
  - `classifications` 캐시: 적요에 한글이 있는 항목(KRW 적요)만 지운다. 영어 적요 항목은 USD 캐시라 남긴다.
  - `alerts`의 연락 한도 문서(`cap-<sha(applicant)>:<date>`): 지우지 않는다. 날짜 단위 슬롯이라 지난 날짜는 판단에 쓰이지 않는다. KRW와 같은 데모 ID를 쓰는 USD 차주의 7일 연락 한도를 지키려는 것이다.
  - 그 밖에 상품 표시가 없는 문서 종류가 나오면 지우지 않고 dry-run 보고에 따로 적는다.
- **절차**
  1. `--dry-run`으로 컨테이너별 대상 수, USD 수, 판별 불가 수를 낸다.
  2. 사용자에게 보고한다.
  3. `--execute`로 지운다.
  4. 다시 세어 KRW 0건, USD 수 불변을 확인한다.
  - USD 문서가 판별 규칙에 걸리면 그 컨테이너는 멈추고 보고한다.
- **순서와 중단:** 새 코드(KRW 경로 없음)를 배포하기 **전에** 오케스트레이터와 변경 피드 트리거를 멈추고 데이터를 지운다. 새 코드는 KRW 기록을 읽을 수 없기 때문이다.
  - 그동안 USD 데모도 멈춘다(예상 30~60분).
  - 사용자가 이 중단을 받아들였고, 준비되면 바로 진행해도 된다(2026-11-29 결정).
  - 정확한 배포·삭제 순서와 펜스는 builder가 런북에 쓴다.

### 5.5 배포와 문서

- 콘솔, 오케스트레이터(Functions), 모의 API, 정책, 평가 이미지를 다시 빌드·배포한다.
- 고칠 문서:
  - `docs/AGENTS.md`의 영문 화면 번역 절은 "다국어 데이터 번역"으로 바꾼다.
  - `docs/architecture.md`, `docs/limitations.md`, `docs/business-case.md`, `docs/agents.md`, `docs/runbook/usd-cutover.md`의 KRW 아카이브 서술을 고친다.
  - `src/console/locales/README.md`를 고친다.
  - 새 ADR 하나를 쓴다: "USD 단일 상품과 영어 원문 i18n".
- 발표 자료와 블로그는 바꾸지 않는다.

## 6. 단계와 결과물 (권장 순서, PR 단위)

1. **PR 1 — KRW 코드 제거:** §5.1이다. USD 기본 화면과 에이전트 입력이 바뀌지 않았음을 증명한다(§7).
2. **PR 2 — 평가 USD 전환:** §5.2이다. 가짜 백엔드 테스트가 통과하고 Azure 실행 보고서가 나온다.
3. **PR 3 — 화면 문구 영어 원문화 + 다국어 구조:** §5.3 화면 문구 부분이다.
4. **PR 4 — 데이터 번역 언어 축:** §5.3 데이터 번역 부분이다.
5. **운영 — 삭제와 배포:** §5.4–5.5이다. 실행 전에 dry-run 결과를 사용자에게 보고한다.

PR 1과 PR 3은 많은 파일을 건드리므로 순서대로 병합한다.

## 7. 검증 기준

- 전체 `pytest`가 통과한다(CI 포함). `src`에 `_krw`, `/legacy`, `legacy=`, KRW 규칙 버전 참조가 없다(테스트로 고정).
- **USD 불변성:** 변경 전후로 다음을 비교해 차이가 없어야 한다.
  - USD 장면별 에이전트 `AgentSpec`(지시문, 도구, 스키마)
  - 생성된 USD 합성 사례(시드별 해시)
  - 콘솔 미리보기(`consolepreview`)의 영어 화면 HTML(정규화 후)
  - 차이는 지운 링크와 언어 전환 마크업만 허용한다.
- **카탈로그 가드**
  - 모든 `_()`·`pgettext`·`*_LABELS` 원문이 각 비원문 언어 카탈로그에 있다.
  - 자리표시자가 일치하고, 카탈로그 값은 그 언어로 쓰였다(한국어 카탈로그 값은 한글 포함).
  - 템플릿·Python의 사용자 노출 문자열은 `_()`를 거친다. 원문 쪽 검사가 "한글 금지"에서 "원문 언어 아닌 문자 금지"로 바뀐다.
  - 영어 화면에 한글 UI 문구가 없고, 한국어 화면에 카탈로그 누락 문구가 없다(미리보기 전 화면).
- **데이터 번역**
  - 영→한, 한→영 단위 테스트를 둔다. 범위는 판별, 캐시 키의 언어 분리, 저장 문서 모양, 티켓의 언어 포함, 토큰 보존 실패 시 원문 표시, 사전 번역 추출(영어 문구가 `ko` 대상으로 뽑힘)이다.
  - `test_pretranslate_coverage.py`는 계속 통과한다.
- **평가:** 네 suite가 USD 데이터로 Azure에서 끝까지 돌고 보고서가 남는다. 수치가 크게 나빠지면 보고한다. 이 작업은 프롬프트를 바꾸지 않으므로 차이는 데이터셋 차이로 설명한다.
- **운영**
  - dry-run과 실행 뒤 KRW 문서 0건, USD 문서 수 불변을 확인한다.
  - 배포 뒤 콘솔 영어·한국어 화면을 둘러본다. 신청 상세, 대출, 경보, 이의, 차주 화면이 대상이다.
  - 한국어 화면에서 에이전트 의견이 기계 번역(점선 밑줄)으로 바뀌는지 확인한다.
  - `/legacy`가 404인지 확인한다.

## 8. builder에게 맡기는 것

- KRW 출신 공용 모듈을 남길지 USD 모듈로 옮길지, 파일 경계를 어떻게 둘지.
- `product_of`가 USD 계약이 없을 때 실패하는 방식(예외 종류와 위치).
- 번역 충돌을 해결하는 방식(문맥 추가 또는 한국어 통일)과 용어집 파일 형식.
- 평가 데이터셋의 사례 수와 기대 라벨 설계. 단, 기존 지표·리포트 형식과 비용 한도는 지킨다.
- 삭제 작업의 실행 ID와 권한 부여 방식, 배포·삭제 순서의 세부 런북.
- PR 분할의 세부 조정(위 순서를 크게 바꾸지 않는 선에서).
