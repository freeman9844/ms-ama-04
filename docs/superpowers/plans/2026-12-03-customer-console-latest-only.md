# 고객 콘솔 최신 건 중심 개편 구현 계획

> **에이전트 작업자용:** 필수 하위 스킬: superpowers:subagent-driven-development(권장) 또는 superpowers:executing-plans로 이 계획을 작업 단위로 구현한다. 단계는 체크박스(`- [ ]`)로 추적한다.

**목표:** 고객 콘솔의 신청 현황·상환 플랜·받은 안내·동의 관리가 최신 한 건 기준으로 보이고, `받은 안내`에 재생이 기록한 발송 안내(상환 플랜 제안 포함)가 시뮬레이션 날짜 그대로 남게 한다.

**구조:** 콘솔 화면만 고친다(설계안 A). `borrower_plan`(`src/console/monitoring.py`)에서 오늘 날짜 필터를 빼고 플랜 제안 행에 상태를 붙인다. `borrower_page`(`src/console/app.py`)가 최신 신청·최신 대출·현재/이전 동의를 고르고, 고객 템플릿 4개가 그 결과만 그린다.

**기술 스택:** Python 3.12, FastAPI, Jinja2, pytest(`fastapi.testclient`), JSON 번역 카탈로그(`src/console/locales/ko/*.json`).

**설계 문서:** `docs/superpowers/specs/2026-12-03-customer-console-latest-only-design.md`

## 전역 제약

- 오케스트레이터·목 API·데이터 모델·시뮬레이션 날짜·심사역 콘솔·`이의제기` 메뉴는 바꾸지 않는다.
- 과거 기록을 지우거나 접근을 막지 않는다. `/apply/<ID>`·삭제 증명 주소는 그대로 열린다.
- "최신" 기준: `submitted_at` 내림차순 첫 건(문자열 비교, 없으면 `""`). 네 메뉴 모두 같다.
- 받은 안내 표시 조건: `status == "sent"`이고 `by`가 `BORROWER_NOTICE_BY`인 연락. `on <= today` 조건만 뺀다.
- 보류(`deferred`)·건너뜀(`skipped`) 연락을 발송처럼 보이게 하지 않는다. 고객 화면에 심사역 ID·내부 사유가 나오지 않는다.
- 화면 문구는 영어 원문을 `_()`로 쓰고 `src/console/locales/ko/customer.json`에 한국어를 더한다(`tests/console/test_i18n.py`가 확인).
- 테스트 명령(작업 트리 루트에서): `C:\Users\jungwoonlee\orca\projects\ama-agent-04\.venv\Scripts\python.exe -m pytest <대상> -q`. 아래에서는 `PY -m pytest`로 줄인다. 기준: `tests\console\test_privacy.py`+`test_i18n.py` 156건 통과.
- 문서는 한국어. 마크다운 범위 물결표는 `\~`, 표 셀 안 `|`는 `\|`로 쓴다.
- 커밋 메시지 끝에 트레일러 두 줄:
  `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`
  `Copilot-Session: 44cb812d-930f-498d-8cc6-d57017dba7a9`

## 검토 초점

1. **보류된 플랜 제안 연락:** `self_plan_offer` 연락이 `deferred`로만 있으면 받은 안내에 제안 행이 나오지 않아야 한다(합성 행도 만들지 않음). → 작업 1 `test_deferred_offer_contact_is_not_synthesized`
2. **최신 신청이 아직 대출 전:** 최신 신청에 대출이 없으면 상환 플랜·받은 안내는 직전 대출을 보여야 한다. → 작업 2 `test_plans_fall_back_to_previous_loan_when_latest_has_none`
3. **신청이 하나도 없는데 동의만 있음:** 동의를 숨기지 말고 전부 "현재 동의"로 보여야 한다. → 작업 3 `test_consents_without_applications_are_all_current`
4. **이전 동의의 삭제 증명 링크:** 접힌 "이전 동의 기록" 안에서도 증명 링크가 살아 있고 철회 버튼은 없어야 한다. → 작업 3 `test_consents_page_splits_current_and_previous`
5. **다른 셀러의 대출:** 최신 대출을 고를 때도 `applicant_id`가 다른 대출은 건너뛴다(기존 `test_plans_page_without_own_loan_has_no_offer`가 계속 통과해야 함). → 작업 2에서 회귀 확인

---

### Task 1: 받은 안내 — 날짜 필터 제거와 플랜 제안 행

**파일:**
- 수정: `src/console/monitoring.py:547-561` (`borrower_plan`)
- 수정: `src/console/app.py:1134-1142` (`borrower_plans`가 `today`를 넘기지 않게)
- 수정: `src/console/templates/borrower_notices.html`
- 수정: `src/console/locales/ko/customer.json`
- 수정: `docs/limitations.md:42`
- 테스트: `tests/console/test_privacy.py`

**인터페이스:**
- 만든다: `borrower_plan(loan: Mapping[str, Any], contacts: Mapping[str, Any] | None) -> dict[str, Any]` — `today` 인자를 없앤다. 반환 키는 그대로(`loan_id`, `offer`, `plan_change`, `notices`, `status`). `notices`의 각 항목에 `plan_status: str | None`이 추가된다. `script_id == "self_plan_offer"`인 행은 `_borrower_plan_status(offer, change)` 값이고, 나머지는 `None`이다.

- [ ] **1단계: 실패하는 테스트 작성**

`test_borrower_sees_received_notices`를 고친다. 연락 데이터는 그대로 두고 단언만 바꾼다.
- `2026-10-02`(sent, 미래)가 보인다.
- `2026-09-29`(skipped)·`2026-09-30`(deferred)은 숨는다.
- 순서는 `09-10 < 09-28 < 10-01 < 10-02`이다.
- 표 머리에 `"일자(시뮬레이션)"`가 있다.

새 테스트 세 개(같은 파일, `plan_env` 사용):

```python
OFFER_TEXT = "Review available options for your $1779 payment on 2026-11-30."

def notices_section(client):
    page = client.get(f"{BORROWER}/notices", headers=CUSTOMER).text
    start = page.index('id="notices"')
    return page[start:page.index("</section>", start)]

def test_notices_offer_row_shows_plan_status_and_link(plan_env):
    contacts = {("app-1", "rp-1"): {"contacts": [
        {"on": "2026-09-10", "status": "sent", "by": "early_warning", "script_id": "self_plan_offer", "text": OFFER_TEXT}]}}
    client, _ = plan_env(plan_loan(offer_status="open", change_status=None), contacts)
    section = notices_section(client)
    assert OFFER_TEXT in section and "플랜을 골라 주세요" in section and f'href="{PLANS}"' in section

def test_notices_synthesizes_offer_row_without_contact(plan_env):
    client, _ = plan_env(plan_loan(offer_status="chosen", change_status="approved"))
    section = notices_section(client)
    assert "2026-09-10" in section and "상환 플랜 제안" in section and f'href="{PLANS}"' in section
    assert section.count(f'href="{PLANS}"') == 1

def test_deferred_offer_contact_is_not_synthesized(plan_env):
    contacts = {("app-1", "rp-1"): {"contacts": [
        {"on": "2026-09-10", "status": "deferred", "reason": "weekly_limit", "by": "early_warning",
         "script_id": "self_plan_offer", "text": OFFER_TEXT}]}}
    client, _ = plan_env(plan_loan(offer_status="open", change_status=None), contacts)
    section = notices_section(client)
    assert "2026-09-10" not in section and f'href="{PLANS}"' not in section
```

- [ ] **2단계: 실패 확인**

실행: `PY -m pytest tests\console\test_privacy.py -q -k "notices"`
예상: 새 테스트 3개와 고친 테스트가 FAIL(미래 날짜가 숨거나 링크가 없음)

- [ ] **3단계: `borrower_plan` 구현**

- 필터에서 `c["on"] <= today`를 뺀다(`c.get("on")`이 비어 있는 행은 계속 뺀다).
- 각 행에 `plan_status`를 단다.
- 합성 행: `offer`가 있고 `offer.get("sent_on")`이 있으며 연락 기록에 `script_id == "self_plan_offer"`인 행이 **상태와 상관없이 하나도 없을 때만** 아래 행을 더한 뒤 `on`으로 정렬한다.
  ```python
  {"loan_id", "on": sent_on, "script_id": "self_plan_offer", "text": None, "status": "sent", "reason": None, "plan_status": status}
  ```
- `borrower_plans`(`app.py`)에서 `today` 계산과 인자를 지운다.
- `"차주 화면의 …받은 안내"` docstring에 "시뮬레이션 날짜 전체(2026-12-03)"를 덧붙인다.

- [ ] **4단계: 템플릿과 번역**

`borrower_notices.html`:
- 날짜 머리를 `_("Date (simulated)")`로 바꾼다.
- 상태 칸에서 `n.plan_status`가 있으면 기존 상태 뒤에 ` · {{ n.plan_status|borrower_plan_label }} · <a href="/borrower/{{ applicant_id|path }}/plans">{{ _("Repayment plan") }}</a>`를 붙인다.

`customer.json`에 `"Date (simulated)": "일자(시뮬레이션)"`를 더한다.

- [ ] **5단계: 통과 확인**

실행: `PY -m pytest tests\console\test_privacy.py tests\console\test_i18n.py -q`
예상: 전부 PASS

- [ ] **6단계: 문서**

`docs/limitations.md:42` 끝 문장을 고친다.
- 받은 안내는 최신 대출의 발송 기록을 시뮬레이션 날짜(목 API 기준일 다음 영업일부터라 미래일 수 있다) 그대로 모두 보인다.
- 셀프 상환 플랜 제안도 상태와 함께 나온다.
- 갱신 표기 `(P5a, 2026-11-11 갱신; 2026-12-03 데모용 날짜 필터 제거)`.

- [ ] **7단계: 커밋**

```bash
git add src/console/monitoring.py src/console/app.py src/console/templates/borrower_notices.html src/console/locales/ko/customer.json tests/console/test_privacy.py docs/limitations.md
git commit -m "feat(console): show all sent notices with plan-offer status"
```

---

### Task 2: 신청 현황·상환 플랜 — 최신 신청과 최신 대출만

**파일:**
- 수정: `src/console/app.py:1105-1142` (`borrower_page`, `borrower_loans`)
- 수정: `src/console/templates/borrower.html`
- 수정: `docs/architecture.md:92`
- 테스트: `tests/console/test_privacy.py`

**인터페이스:**
- 쓴다: 작업 1의 `borrower_plan(loan, contacts)`.
- 만든다(모두 `create_app` 안 지역 함수):
  - `newest_first(applications: list[dict]) -> list[dict]`: `str(d.get("submitted_at") or "")` 내림차순. `rows`와 대출 선택이 함께 쓴다.
  - `borrower_loans(applicant_id, applications) -> list[dict]`: 이름은 그대로 두고 **최신 대출 하나만 담은 목록(0\~1개)**을 돌려준다. `newest_first` 순으로 돌며 기존 조건(`loan is not None`, 같은 `applicant_id`, `is_usd(doc)`, `is_usd(loan)`)을 처음 만족하는 대출에서 멈춘다.
  - `borrower_plans`는 그대로라 `plans`는 0\~1개다. 템플릿 루프는 바꾸지 않는다.

- [ ] **1단계: 실패하는 테스트 작성**

`env` 픽스처의 문서에 `submitted_at`을 준다(최신이 app-1):
- `make_usd_doc(submitted_at="2026-11-01T09:00:00+09:00")`
- `decided`(app-2)에 `submitted_at="2026-10-01T09:00:00+09:00"`

`plan_env`의 `build`에 `docs=None, loans=None` 인자를 더한다. 주어지면 `FakeStore(docs)`·`FakeMonitoring(loans, [], contacts)`를 쓰고, 없으면 지금처럼 `[make_usd_doc()]`·`[loan]`을 쓴다.

고칠 테스트:
- `test_status_page_lists_own_applications_with_customer_status` → `test_status_page_shows_only_latest_application`:
  - `"app-1" in page and "app-2" not in page and "app-9" not in page and "<table" not in page and "심사" in page`
  - 최신 신청 링크는 `source == "customer"`일 때만이므로, 이 픽스처에서는 `'href="/apply/app-1"' not in page`
- `test_status_page_shows_latest_application_as_hero`: `tbody` 정규식을 지우고 `"app-1" in hero and 'aria-current="step"' in hero`만 남긴다.

새 테스트:

```python
def two_loans(make_usd_doc):
    docs = [make_usd_doc(submitted_at="2026-09-01T09:00:00+09:00"),
            make_usd_doc(id="app-3", application_id="app-3", submitted_at="2026-11-01T09:00:00+09:00")]
    old = plan_loan(offer_status="open", change_status=None)
    new = plan_loan(offer_status="kept", change_status=None) | {"id": "app-3"}
    return docs, old, new

def test_plans_show_only_latest_loan(plan_env, make_usd_doc):
    docs, old, new = two_loans(make_usd_doc)
    client, _ = plan_env(old, docs=docs, loans=[old, new])
    section = self_plan(client.get(PLANS, headers=CUSTOMER).text)
    assert "app-3" in section and "app-1" not in section and f'action="{PLAN_PATH}"' not in section

def test_plans_fall_back_to_previous_loan_when_latest_has_none(plan_env, make_usd_doc):
    docs, old, _ = two_loans(make_usd_doc)
    client, _ = plan_env(old, docs=docs, loans=[old])
    section = self_plan(client.get(PLANS, headers=CUSTOMER).text)
    assert "app-1" in section and f'action="{PLAN_PATH}"' in section
```

`test_borrower_sees_received_notices`의 연락 키 `("app-1", "rp-1")`로 `two_loans` + `loans=[old, new]`를 쓰면 받은 안내에 `"받은 안내가 없습니다."`가 나와야 한다(최신 대출 app-3의 연락이 없음). 이것을 `test_notices_show_only_latest_loan`으로 더한다.

- [ ] **2단계: 실패 확인**

실행: `PY -m pytest tests\console\test_privacy.py -q -k "status_page or plans_ or latest"`
예상: 새 테스트·고친 테스트 FAIL(app-2·app-1이 함께 보임)

- [ ] **3단계: 구현**

- `newest_first`를 만들고 `rows` 정렬이 이것을 쓰게 한다.
- `borrower_loans`를 위 인터페이스대로 바꾼다. docstring은 `"최신 대출(대출 id = 신청 id) 하나. 최신 신청이 대출 전이면 직전 대출."`

`borrower.html`:
- 표(`<table>`…`</table>`)를 지운다.
- 히어로 아래에 `{% if latest.link %}<p><a href="/apply/{{ latest.application_id|path }}">{{ _("Application details") }}</a></p>{% endif %}`를 둔다.
  - 이 msgid는 `monitoring.json`에 이미 있다. `test_every_msgid_has_korean`이 `customer.json`에도 요구하면 같은 번역 `"신청 상세"`를 더한다.

- [ ] **4단계: 통과 확인**

실행: `PY -m pytest tests\console\test_privacy.py tests\console\test_i18n.py -q`
예상: 전부 PASS(`test_plans_page_without_own_loan_has_no_offer` 포함)

- [ ] **5단계: 문서**

`docs/architecture.md:92`의 `/borrower/<신청인>` 신청 현황·상환 플랜·받은 안내·동의 관리·이의제기 뒤에 `(최신 신청·최신 대출 기준, 2026-12-03)`을 넣는다.

- [ ] **6단계: 커밋**

```bash
git add src/console/app.py src/console/templates/borrower.html src/console/locales/ko/customer.json tests/console/test_privacy.py docs/architecture.md
git commit -m "feat(console): show only latest application and loan to borrower"
```

---

### Task 3: 동의 관리 — 현재 동의와 접힌 이전 동의 기록

**파일:**
- 수정: `src/console/app.py` (`borrower_page`)
- 수정: `src/console/templates/borrower_consents.html`
- 수정: `src/console/locales/ko/customer.json`
- 테스트: `tests/console/test_privacy.py`

**인터페이스:**
- 쓴다: 작업 2의 `newest_first`, `rows`.
- 만든다: `borrower_page`가 템플릿에 넘기는 `consents`는 **현재 동의만**이다. 새 컨텍스트 `past_consents: list[dict]`를 더한다.
  - 기준 `latest_id = rows[0]["application_id"] if rows else None`
  - 현재 = `latest_id is None`이거나 `c.get("application_id") == latest_id`
  - 이전 = 나머지(저장소 순서 유지)

- [ ] **1단계: 실패하는 테스트 작성**

`test_consents_page_shows_own_consents_notices_proof_and_revoke`를 `test_consents_page_splits_current_and_previous`로 바꾼다(작업 2의 `env` 날짜로 최신은 app-1).

```python
page = client.get(f"{HOME}/consents", headers=CUSTOMER).text
current, past = page.split('<details class="past-consents">', 1)
assert "c-1" in current and "c-0" not in current and "c-9" not in page
assert "이전 동의 기록 (1)" in past and "c-0" in past and "만료" in past
assert f'href="{HOME}/consents/c-0/proof"' in past and "/consents/c-0/revoke" not in page
assert f'action="{HOME}/consents/c-1/revoke"' in current
assert "동의 만료 예정 안내" in current and "2027년 1월 30일에 만료됩니다." in current
```

새 테스트:

```python
def test_consents_without_applications_are_all_current(raw, key):
    deps = ConsoleDeps(store=FakeStore([]), raw=raw, queue=FakeQueue(), pseudonym_key=key,
                       privacy=FakePrivacy([consent("c-1", "app-1")], [], []))
    client = TestClient(create_app(deps), cookies={"ama_locale_v2": "ko"})
    page = client.get(f"{HOME}/consents", headers=CUSTOMER).text
    assert "c-1" in page and "past-consents" not in page
```

- [ ] **2단계: 실패 확인**

실행: `PY -m pytest tests\console\test_privacy.py -q -k consents`
예상: 두 테스트 FAIL(`past-consents` 없음)

- [ ] **3단계: 구현**

`borrower_page`는 위 인터페이스대로 `consents`·`past_consents`를 나눠 넘긴다. `consents_for_applicant` 호출은 그대로 둔다.

`borrower_consents.html`:
- 기존 `<article class="consent">` 본문을 같은 파일의 매크로 `consent_card(c)`로 옮긴다.
- `{% for c in consents %}{{ consent_card(c) }}{% else %}<p>{{ _("No consent records.") }}</p>{% endfor %}` 뒤에 `past_consents`가 있으면 `<details class="past-consents"><summary>{{ _("Previous consent records (%(n)s)", n=past_consents|length) }}</summary>` 안에 같은 매크로로 그린다.
- 매크로가 `applicant_id`·`csrf`를 못 보면 인자로 넘긴다.

`customer.json`에 `"Previous consent records (%(n)s)": "이전 동의 기록 (%(n)s)"`를 더한다.

- [ ] **4단계: 통과 확인**

실행: `PY -m pytest tests\console -q`
예상: 전부 PASS(철회·삭제 증명·이의제기 기존 테스트 포함)

- [ ] **5단계: 커밋**

```bash
git add src/console/app.py src/console/templates/borrower_consents.html src/console/locales/ko/customer.json tests/console/test_privacy.py
git commit -m "feat(console): group borrower consents by latest application"
```
