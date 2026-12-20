# 콘솔 화면 번역

화면 문구의 원문은 영어다. 템플릿과 Python에 쓴 영어 문장이 곧 메시지 키이고, 영어 화면에는 카탈로그 없이 그대로 나온다.
다른 언어는 `<언어>/*.json`(영어 원문 → 그 언어)에 둔다. 한국어는 `ko/*.json`(영어 → 한국어)이다. 파일은 화면 영역별로 나눈다(`base`·`customer`·`detail`·`home`·`monitoring`·`system`·`usd`·`data`).
같은 원문이 여러 파일에 있으면 번역이 같아야 한다(다르면 앱이 시작하지 않는다). 카탈로그에 없는 키는 영어 원문으로 보인다.

- 템플릿: `{{ _("Applications") }}`, 값은 `{{ _("%(n)s cases", n=count) }}`. 템플릿의 `_()` 원문에서 리터럴 `%`는 `%%`로 쓴다.
- Python: `from console.i18n import _` 후 `_("Applications")`, 값은 `_("%(n)s cases", n=count)`. 값을 넘길 때만 `%%`가 필요하다.
- 상태 코드 → 표시명 사전(`*_LABELS`)은 영어 원문으로 두고, 보여줄 때 `i18n.label(사전, 코드)` 또는 필터로 번역한다.
- **충돌이 나면 `pgettext`를 쓴다.** 같은 영어가 문맥마다 다른 번역이 되면 `pgettext("문맥", "English")`를 쓰고 카탈로그 키는 `"문맥|English"`다.
  - 예: 일정 변경 표의 `pgettext("plan", "Change")` = 변경, 지표 표의 `_("Change")` = 변화. 정책 판정의 `pgettext("policy", "Decision")` = 판정, 심사역 결정의 `_("Decision")` = 결정.
  - 문맥 없이 한 번역으로 맞출 수 있으면 그쪽을 먼저 고른다.
- 데이터 문구는 `console/translate.py`가 옮긴다. `ko/data.json`은 코드가 만든 고정 영어 데이터 → 한국어(셀러 상호·채널·업종·지역·업력 구간·정책 사유·고정 안내 문구)이고, 같은 키가 화면 문구와 겹치면 번역이 같아야 한다.
- 템플릿에서 데이터는 `|dt`(카탈로그만, 차트·표 라벨), `|dl`(`상호 · 채널·채널 · 업종` 라벨), `|mt`(조회 순서 4단계: 카탈로그 → 저장 번역 → 메모리 캐시 → 대기, 점선 밑줄), `|mt_ref`(차주에게 보낸·차주가 쓴 원문을 두고 화면 언어 참고 번역을 덧붙임, 같은 4단계)를 쓴다. `|mt`는 HTML을 돌려주므로 속성 값 안에서는 쓰지 않는다.
  - 문구의 원문 언어가 화면 언어와 같으면 번역하지 않는다. 영어 화면의 영어 데이터는 아무 표시 없이 원문 그대로다.
  - 저장 번역은 오케스트레이터가 미리 만든 `translations`(owner·대상 언어 단위, `for_owner(owner, lang)`)다. 화면 문구를 그 건의 가명처리기로 다시 마스킹한 문구에 화면 언어를 붙인 `sha256(lang + "\n" + 마스킹 문구)`가 키라서, 조회·메모리 캐시·`data-mt`가 모두 마스킹 문구를 쓴다. 토큰이 달라진 저장 번역은 무시한다.
  - 대기(`data-mt`)는 마스킹 문구를 싣는다. 브라우저(`static/mt.js`)는 각 요소의 `data-mt-restore`에 있는 값만 되돌린다. 같은 번역을 공유해도 이미 가려진 문구에는 이름을 복원하지 않는다. 저장 번역은 서버가 같은 원칙으로 복원한다.
  - 어떤 문구가 사전 번역 대상인지는 `src/agents/pretranslate.py`의 `ALLOWLIST`가 정한다. 심사 의견은 검토를 통과한 v2만 추출하며 과거 제안 구조·검토 라운드 원문은 번역하지 않는다. 새 `|mt`·`|mt_ref` 문구를 템플릿에 더하면 그 허용 경로도 맞춰야 한다(`tests/console/test_pretranslate_coverage.py`가 빠진 곳을 알려 준다).

## 언어 결정

- 지원 언어(`i18n.LOCALES`)는 원문 영어와 이 폴더 아래 카탈로그 폴더다(`("en", *정렬된 폴더)`). 언어 전환도 이 순서로 그리고, 현재 언어는 굵게, 나머지는 링크다.
- 언어 이름은 `languages.json`(`{"en": "English", "ko": "한국어"}`) 한 곳에 그 언어로 적는다. 폴더는 있는데 이름이 없거나, 이름은 있는데 폴더가 없으면 앱이 시작하지 않는다.
- 언어는 `?lang=<코드>` → `ama_locale_v2` 쿠키 → 영어 순으로 정한다. 지원하지 않는 값은 건너뛰고, 둘 다 없으면 영어다. `?lang=`으로 고르면 쿠키에 남는다. 구 `lang` 쿠키와 `Accept-Language`는 사용하지 않는다.

## 새 언어 추가

일본어(`ja`)를 예로 든다.

1. **폴더:** `locales/ja/`를 만들고 영역별 JSON에 영어 원문 → 일본어를 둔다. `pgettext` 키(`"문맥|English"`)와 `%(name)s`·`%%` 자리표시자는 원문 그대로 둔다. 원문 언어(`en`) 폴더는 두지 않고, 이 폴더 아래에는 언어 카탈로그 말고 다른 폴더를 두지 않는다(언어로 읽힌다).
2. **`languages.json`:** `"ja": "日本語"`를 더한다. 이것만으로 언어 전환·`?lang=ja`·쿠키가 동작하고 화면 문구가 바뀐다.
3. **데이터 번역 대상(`TRANSLATION_TARGETS`):** 사전 번역(런타임 워커·`job-wake`) 설정 `TRANSLATION_TARGETS`(기본 `ko`, `infra/resources.bicep`의 `runtimeSettings`)에 `ja`를 더한다. 그래야 에이전트 의견·경보 요약 같은 데이터 문구가 미리 일본어로 번역돼 `translations`에 저장된다. 더하지 않아도 화면의 즉시 번역(`data-mt`)은 화면 언어로 동작한다.
4. **용어집 파일:** 번역기(`console-translator`)는 언어 쌍별 용어집 `src/agents/glossary/<원문>-<대상>.json`(원문 용어 → 대상 용어 JSON 객체)을 쓴다. `en-ja.json`을 더하고, 일본어로 쓴 데이터를 영어 화면에서 보여야 하면 `ja-en.json`도 더한다. 단 새 언어가 데이터의 **원문** 언어가 되면(예: 일본어로 쓴 데이터) 용어집만으로는 부족하다. 원문 언어 판별 `shared.lang.detect_lang`(`src/shared/lang.py`)이 지금은 `ko`·`en`·`None`만 돌려주므로 일본어를 판별하도록 넓혀야 한다(그 전에는 일본어 문구가 판별 불가(`None`, 번역 안 함)로 보이고, 알파벳 단어가 섞이면 `en`으로 잘못 판별된다). 아래 표가 `en-ko.json`의 기준이고, 용어집과 화면 카탈로그는 같은 말을 쓴다(`tests/agents/test_translator.py`가 확인).

## 용어집 (English → 한국어)

| English | 한국어 |
|---|---|
| Underwriting Console | 심사 콘솔 |
| credit officer (짧게 officer) | 심사역 |
| application | 신청 |
| post-loan monitoring | 사후 모니터링 |
| grievance | 이의제기 |
| borrower | 차주 |
| seller | 셀러 |
| working-capital loan | 운전자금 대출 |
| repayment / due date / installment | 상환 / 상환일 / 회차 |
| missed payment / delinquency | 미납 / 연체 |
| collections | 추심 |
| early warning / alert | 조기경보 / 경보 |
| restructuring | 재조정 |
| installment split / due-date move | 분할납부 / 상환일 이동 |
| settlement (payout) | 정산 |
| policy engine / policy limit | 정책 엔진 / 정책 한도 |
| approve / decline / reject | 승인 / 거절 / 반려 |
| override approval | 정책 예외 승인 |
| consent / revoke(d) / expired | 동의 / 철회 / 만료 |
| pseudonym / pseudonymization / restore | 가명 / 가명처리 / 복원 |
| re-review / uphold original decision | 재심사 / 원결정 유지 |
| underwriting opinion | 심사 의견 |
| evidence | 근거 |
| repayment capacity | 상환 여력 |
| cash flow | 현금흐름 |
| revenue / operating costs / owner draw | 매출 / 운영비 / 대표자 인출 |
| replay | 재생(사후 시나리오) |
| proposal / sent / deferred / skipped | 제안 / 발송 / 보류 / 건너뜀 |
| industry / region / business age | 업종 / 지역 / 업력 |
| fairness | 공정성 |
