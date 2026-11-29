import hashlib
import hmac
import html
import json
import logging
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agents.runtime import AgentError, GatewayThrottled
from agents.pretranslate import translation_id
from console import i18n, translate
from console.translate import PageTexts, page_scope
from console.app import create_app
from console.auth import csrf_token
from console.ops import segment_value
from consolepreview import fixtures
from shared.pseudonymize import tokens
from shared.lang import detect_lang
from shared.segments import AGE_BANDS
from tests.console.conftest import KEY, PROFILE, make_usd_raw
from tests.console.test_i18n import CUSTOMER_PAGES, EN_PAGES, HANGUL

class FakeTranslator:
    def __init__(self, error=None):
        self.error, self.calls, self.pairs = error, [], []

    def translate(self, texts, source, target):
        self.calls.append(list(texts))
        self.pairs.append((source, target))
        if self.error:
            raise self.error
        return SimpleNamespace(translations=[f"{target.upper()}({t})" for t in texts], input_tokens=50, output_tokens=20)


@pytest.fixture
def mt():
    deps = fixtures.build_deps()
    active_sources(deps)
    deps.translator = FakeTranslator()
    return TestClient(create_app(deps), follow_redirects=False), deps


def active_sources(deps):
    # 미리보기 USD 자료는 영문이다. 기계 번역 경로를 태우려고 대출 경보 하나에만 한국어 문구를 넣는다.
    usd_sources(deps)
    _alert(deps)["summary"] = "이 대출의 정산 내역을 검토했습니다."


def usd_sources(deps):
    """미리보기 문서에 유효 동의와 USD 원천 Blob을 붙인다."""
    deps.raw = make_usd_raw()
    deps.raw.blobs[("consent-m-1", "flow.json")] = []
    deps.privacy.get_consent = lambda cid: {"id": cid, "status": "granted"} if cid in {"c-1", "m-1"} else None
    for doc in deps.store.docs.values():
        doc["consent"] = {"consent_id": "c-1"}
    for loan in deps.monitoring.loans.values():
        loan["underwriting_consent_id"] = "c-1"
        if loan.get("monitoring"):
            loan["monitoring"]["consent_id"] = "m-1"


def _alert(deps):
    return next(a for a in deps.monitoring.alerts if a["id"] == "ew-rp-preview-1-w05")


def browser_request(client, selector=lambda t: True):
    page = client.get(DETAIL, headers=EN_HEADERS).text
    grant = json.loads(re.search(r'<script type="application/json" class="mt-grant">(.*?)</script>', page).group(1))
    texts = sorted({t for t in _pending(page) if selector(t)})
    assert texts
    return {"texts": texts, "scope": grant["scope"], "tickets": [grant["tickets"][t] for t in texts]}


def _token(deps):
    key = hmac.new(deps.pseudonym_key, b"console-csrf", hashlib.sha256).digest()
    return csrf_token(key, deps.demo_principal.user_id)


def _post(client, deps, body, token=None):
    return client.post("/i18n/translate", json=body,
                       headers={"X-CSRF-Token": token or _token(deps), "Cookie": "ama_locale_v2=en"})


@pytest.fixture
def english():
    token = i18n._locale.set("en")
    yield
    i18n._locale.reset(token)


def test_age_band_shows_label_in_each_language():
    with i18n.use("en"):
        assert [segment_value(v) for v in AGE_BANDS] == ["<1 yr", "1–3 yrs", "3+ yrs"]
        assert segment_value("Food") == "Food"
    with i18n.use("ko"):
        assert [segment_value(v) for v in AGE_BANDS] == list(AGE_BANDS)


def test_mt_filter_marks_by_source(english):
    machine = translate.MachineTranslation(FakeTranslator())
    machine.cache.put("en", "캐시된 문장", "Cached sentence")
    f = translate.mt_filters(machine, KEY)
    assert str(f["mt"]("식품")) == '<span class="mt" data-mt="식품">식품</span>'  # 영어 데이터 카탈로그는 없다
    assert f["mt"]("ABC 123") == "ABC 123"
    cached = str(f["mt"]("캐시된 문장"))
    assert 'class="mt mt-done"' in cached and "Cached sentence" in cached and 'title="Machine translation' in cached
    assert str(f["mt"]("<b>새 문장</b>")) == \
        '<span class="mt" data-mt="&lt;b&gt;새 문장&lt;/b&gt;">&lt;b&gt;새 문장&lt;/b&gt;</span>'
    assert translate.mt_filters(None, KEY)["mt"]("새 문장") == "새 문장"


def test_mt_ref_keeps_sent_korean():
    machine = translate.MachineTranslation(FakeTranslator())
    f = translate.mt_filters(machine, KEY)
    with i18n.use("ko"):
        assert f["mt_ref"]("보낸 문구") == "보낸 문구"  # 한국어 화면
    token = i18n._locale.set("en")
    try:
        assert str(f["mt_ref"]("보낸 문구")) == '보낸 문구<span class="mt-ref" data-mt="보낸 문구"></span>'
    finally:
        i18n._locale.reset(token)


def profile(**overrides):
    return PROFILE.model_copy(update=overrides)


def test_stored_translation_restores_only_visible_values(english):
    page = PageTexts.for_case(KEY, profile(business_name="성수데일리룩"), [])
    masked = page.masked("성수데일리룩 매출 감소")
    page = PageTexts.for_case(KEY, profile(business_name="성수데일리룩"), [],
                              stored={translation_id(masked, "en"): masked.replace("매출 감소", "sales fell")})
    with page_scope(page):
        officer = str(translate.mt_filters(None, KEY)["mt"]("성수데일리룩 매출 감소"))
        auditor = str(translate.mt_filters(None, KEY)["mt"](masked))  # 감사자 화면은 원래 토큰
    # 가명 토큰은 원래 상호로 되돌린다(한국어 데이터를 영어로 옮기는 카탈로그는 없다).
    assert "성수데일리룩 sales fell" in officer and 'class="mt mt-done"' in officer
    assert "[[BIZNAME_" in auditor and "성수데일리룩" not in auditor


def test_stored_translation_with_missing_token_is_ignored(english):
    page = PageTexts.for_case(KEY, profile(business_name="성수데일리룩"), [])
    masked = page.masked("성수데일리룩 매출 감소")
    page = PageTexts.for_case(KEY, profile(business_name="성수데일리룩"), [], stored={translation_id(masked, "en"): "sales fell"})
    with page_scope(page):
        out = str(translate.mt_filters(translate.MachineTranslation(FakeTranslator()), KEY)["mt"]("성수데일리룩 매출 감소"))
    assert 'class="mt"' in out and f'data-mt="{masked}"' in out and "sales fell" not in out


def test_pending_carries_masked_text_and_token_map(english):
    page = PageTexts.for_case(KEY, PROFILE, [])
    machine = translate.MachineTranslation(FakeTranslator())
    with page_scope(page):
        out = str(translate.mt_filters(machine, KEY)["mt"]("연락처 010-1234-5678"))
    token = next(iter(tokens(out)))
    assert token.startswith("[[PHONE_") and "010-1234-5678" not in _pending(out)[0]
    assert json.loads(html.unescape(re.search(r'data-mt-restore="([^"]+)"', out)[1])) == {token: "010-1234-5678"}
    assert 'class="mt" data-mt="연락처 [[PHONE_' in out


def test_pending_without_page_masks_patterns_only(english):
    out = str(translate.mt_filters(translate.MachineTranslation(FakeTranslator()), KEY)["mt"]("연락처 010-1234-5678"))
    assert 'data-mt="연락처 [[PHONE_' in out


def test_machine_translation_rejects_token_loss():
    class Lossy(FakeTranslator):
        def translate(self, texts, source, target):
            return SimpleNamespace(translations=[t.split("]]")[-1] for t in texts], input_tokens=1, output_tokens=1)

    machine = translate.MachineTranslation(Lossy())
    masked = "연락처 [[PHONE_0123456789]] 입니다"
    out, _, _ = machine.translate([masked, "일반 문장"], "en")
    assert out[0] == "" and machine.lookup(masked, "en") is None
    # 토큰이 빠진 번역은 캐시되지 않아 다음 렌더도 원문(번역 대기)을 그린다.
    with i18n.use("en"):
        shown = str(translate.mt_filters(machine, KEY)["mt"](masked))
    assert shown == f'<span class="mt" data-mt="{masked}">{masked}</span>'


def test_page_language_decides_what_is_translated():
    f = translate.mt_filters(translate.MachineTranslation(FakeTranslator()), KEY)
    with i18n.use("en"):
        assert str(f["mt"]("정산 확인")) == '<span class="mt" data-mt="정산 확인">정산 확인</span>'
        assert f["mt"]("Verify the $700.01 deposit") == "Verify the $700.01 deposit"
    with i18n.use("ko"):
        assert f["mt"]("정산 확인") == "정산 확인"
        out = str(f["mt"]("Sales fell after the hold"))
        assert out == '<span class="mt" data-mt="Sales fell after the hold">Sales fell after the hold</span>'
        assert f["mt"]("R104 · 12.5%") == "R104 · 12.5%"


def test_korean_page_uses_korean_data_catalog():
    with i18n.use("ko"):
        assert translate.data("Food") == "식품"
        assert translate.data("정산 확인") == "정산 확인"
    with i18n.use("en"):
        assert translate.data("Food") == "Food"


def test_cache_is_keyed_by_target_language():
    machine = translate.MachineTranslation(FakeTranslator())
    machine.cache.put("ko", "Sales fell", "매출 감소")
    assert machine.lookup("Sales fell", "ko") == "매출 감소"
    assert machine.lookup("Sales fell", "ja") is None and machine.lookup("Sales fell", "en") is None
    assert translate.TranslationCache.key("ko", "x") != translate.TranslationCache.key("ja", "x")


def test_machine_translation_translates_toward_target_only():
    agent = FakeTranslator()
    machine = translate.MachineTranslation(agent)
    out, _, _ = machine.translate(["정산 확인", "Verify the deposit", "R104"], "en")
    assert out == ["EN(정산 확인)", "Verify the deposit", "R104"] and agent.calls == [["정산 확인"]]
    assert agent.pairs == [("ko", "en")]
    assert machine.lookup("정산 확인", "en") == "EN(정산 확인)" and machine.lookup("정산 확인", "ko") is None
    out, _, _ = machine.translate(["Verify the deposit", "정산 확인"], "ko")
    assert out == ["KO(Verify the deposit)", "정산 확인"] and agent.calls[1:] == [["Verify the deposit"]]
    assert agent.pairs[1:] == [("en", "ko")]


def test_machine_translation_batches_by_source_language_and_keeps_order():
    agent = FakeTranslator()
    machine = translate.MachineTranslation(agent)
    texts = ["정산 확인", "Sales fell", "R104", "매출 감소", "Verify the deposit", "정산 확인"]
    out, tokens_in, _ = machine.translate(texts, "ja")
    assert out == ["JA(정산 확인)", "JA(Sales fell)", "R104", "JA(매출 감소)", "JA(Verify the deposit)", "JA(정산 확인)"]
    # 한 배치에는 한 원문 언어만, 언어마다 한 번 부른다.
    assert sorted(zip(agent.pairs, agent.calls)) == [
        (("en", "ja"), ["Sales fell", "Verify the deposit"]), (("ko", "ja"), ["정산 확인", "매출 감소"])]
    assert tokens_in == 100


def test_stored_translation_is_looked_up_by_target_language():
    page = PageTexts.for_case(KEY, PROFILE, [])
    masked = page.masked("Sales fell")
    page = PageTexts.for_case(KEY, PROFILE, [], stored={translation_id(masked, "ko"): "매출 감소",
                                                        translation_id(masked, "ja"): "売上減少"})
    assert page.stored("Sales fell", "ko") == "매출 감소" and page.stored("Sales fell", "ja") == "売上減少"
    assert page.stored("Sales fell", "en") is None


def test_ticket_is_bound_to_target_language():
    scope = (("c-1", "profile.json"),)
    ticket = translate.mt_ticket(KEY, "u-1", scope, "Sales fell", "ko")
    body = {"scope": [list(p) for p in scope], "tickets": [ticket]}
    assert translate.verified_scope(KEY, "u-1", body, ["Sales fell"], "ko") == scope
    assert translate.verified_scope(KEY, "u-1", body, ["Sales fell"], "en") == ()
    assert ticket != translate.mt_ticket(KEY, "u-1", scope, "Sales fell", "en")


@pytest.mark.parametrize("page", [*EN_PAGES, *CUSTOMER_PAGES])
def test_english_pages_leave_only_pending_machine_translation(mt, page):
    client, deps = mt
    r = client.get(page, headers={"Cookie": "ama_locale_v2=en"})
    assert r.status_code == 200
    html = re.sub(r"<script.*?</script>|<style.*?</style>", " ", r.text, flags=re.S)
    html = re.sub(r'<span class="mt" data-mt="[^"]*"[^>]*>.*?</span>', " ", html, flags=re.S)
    html = re.sub(r'[^<>]*<span class="mt-ref" data-mt="[^"]*"[^>]*></span>', " ", html)  # 원문 + 영문 참고
    html = re.sub(r'(title|data-mt|aria-label)="[^"]*"', "", html)
    html = html.replace(deps.demo_principal.name, " ").replace("한국어", " ")
    leftover = sorted({line.strip() for line in re.sub(r"<[^>]+>", "\n", html).splitlines() if HANGUL.search(line)})
    assert leftover == []
    assert deps.translator.calls == []  # 렌더는 번역을 기다리지 않는다


def test_pages_load_mt_script_with_csrf(mt):
    client, deps = mt
    for lang in ("en", "ko"):
        page = client.get("/applications/app-20261103-p01", headers={"Cookie": f"ama_locale_v2={lang}"}).text
        assert re.search(r'<script src="/static/mt\.js\?v=[0-9a-f]{8,}" defer></script>', page)
        assert f'data-mt-csrf="{_token(deps)}"' in page


def test_korean_page_marks_english_data_and_binds_ticket_to_korean(mt):
    client, deps = mt
    page = client.get(DETAIL, params={"lang": "ko"}).text
    client.cookies.clear()  # 언어는 아래 요청마다 쿠키 헤더로 정한다
    pending = _pending(page)
    assert pending and all(detect_lang(t) == "en" for t in pending)
    assert "이 대출의 정산 내역을 검토했습니다." not in pending  # 한국어 경보 요약은 한국어 화면에서 원문 그대로
    grant = json.loads(re.search(r'<script type="application/json" class="mt-grant">(.*?)</script>', page).group(1))
    assert grant["title"] == "기계 번역 · 원문: "
    body = {"texts": pending[:1], "scope": grant["scope"], "tickets": [grant["tickets"][pending[0]]]}
    # 대상 언어는 서버의 화면 언어다. 요청 본문의 언어는 무시하고, 다른 언어 화면의 티켓은 통과하지 못한다.
    assert _post(client, deps, body | {"lang": "ko"}).status_code == 403
    r = client.post("/i18n/translate", json=body | {"lang": "en"},
                    headers={"X-CSRF-Token": _token(deps), "Cookie": "ama_locale_v2=ko"})
    assert r.status_code == 200 and r.json()["translations"] == [f"KO({pending[0]})"]
    assert deps.translator.calls == [pending[:1]] and deps.translator.pairs == [("en", "ko")]


def test_translate_endpoint_fills_cache_for_next_render(mt, caplog):
    client, deps = mt
    page = DETAIL
    payload = browser_request(client)
    texts = payload["texts"]
    with caplog.at_level(logging.INFO, logger="console.translate"):
        r = _post(client, deps, payload)
    assert r.status_code == 200
    assert r.json()["translations"] == [f"EN({t})" for t in texts]
    assert deps.translator.calls == [texts]  # 카탈로그·한글 없는 문구는 보내지 않는다
    assert "result=ok" in caplog.text and texts[0] not in caplog.text
    again = client.get(page, headers={"Cookie": "ama_locale_v2=en"}).text
    assert 'data-mt="' not in again and 'class="mt mt-done"' in again
    _post(client, deps, payload)
    assert len(deps.translator.calls) == 1


def test_translate_endpoint_masks_pii_before_model(mt):
    client, deps = mt
    _alert(deps)["summary"] = "연락처 010-1234-5678 확인"
    r = _post(client, deps, browser_request(client, lambda t: "[[PHONE_" in t))
    assert r.status_code == 200 and "010-1234-5678" not in json.dumps(deps.translator.calls, ensure_ascii=False)
    assert "[[PHONE_" in r.json()["translations"][0]


def test_translate_endpoint_blanks_token_loss(mt):
    client, deps = mt

    class Lossy(FakeTranslator):
        def translate(self, texts, source, target):
            return SimpleNamespace(translations=[t.split("]]")[-1] for t in texts], input_tokens=1, output_tokens=1)

    deps.translator = Lossy()
    client2 = TestClient(create_app(deps), follow_redirects=False)
    _alert(deps)["summary"] = "연락처 010-1234-5678 확인"
    r = _post(client2, deps, browser_request(client2, lambda t: "[[PHONE_" in t))
    assert r.status_code == 200 and r.json()["translations"] == [""]


def test_translate_endpoint_guards(mt):
    client, deps = mt
    assert _post(client, deps, {"texts": ["가"]}, token="bad").status_code == 403
    assert _post(client, deps, {"texts": []}).status_code == 400
    assert _post(client, deps, {"texts": ["가" * (translate.MAX_CHARS + 1)]}).status_code == 400
    assert _post(client, deps, {"texts": ["가"] * (translate.MAX_ITEMS + 1)}).status_code == 400
    assert _post(client, deps, {"texts": [1]}).status_code == 400


@pytest.mark.parametrize(("error", "status"), [(GatewayThrottled("rate_limited", "c"), 429), (AgentError("x"), 502)])
def test_translate_endpoint_errors(error, status):
    deps = fixtures.build_deps()
    active_sources(deps)
    deps.translator = FakeTranslator(error)
    client = TestClient(create_app(deps))
    assert _post(client, deps, browser_request(client)).status_code == status


def test_translate_endpoint_disabled_without_translator():
    deps = fixtures.build_deps()
    client = TestClient(create_app(deps))
    assert _post(client, deps, {"texts": ["새 문장"]}).status_code == 503
    assert "mt.js" not in client.get("/", headers={"Cookie": "ama_locale_v2=en"}).text


EN_HEADERS = {"Cookie": "ama_locale_v2=en"}
KO_HEADERS = {"Cookie": "ama_locale_v2=ko"}
DETAIL = "/loans/app-20261103-p03"
OWNER = "app-20261103-p03"


def _pending(text):
    return [html.unescape(t) for t in re.findall(r'data-mt="([^"]*)"', text)]


def test_unsigned_post_cannot_translate_free_text(mt):
    client, deps = mt
    r = _post(client, deps, {"texts": ["삭제 뒤의 자유 문구"]})
    assert r.status_code == 403 and not deps.translator.calls


@pytest.mark.parametrize("change", ["revoked", "raw_missing", "unknown_consent"])
def test_queued_browser_translation_rechecks_deleted_case(mt, change):
    client, deps = mt
    payload = browser_request(client)
    if change == "raw_missing":
        deps.raw.blobs.clear()
    else:
        deps.privacy.get_consent = lambda _: {"status": "revoked"} if change == "revoked" else None
    assert "data-mt=" not in client.get(DETAIL, headers=EN_HEADERS).text
    r = _post(client, deps, payload)
    assert r.status_code == 200 and r.json()["translations"] == [""] * len(payload["texts"]) and not deps.translator.calls


def test_browser_ticket_cannot_authorize_different_text_or_scope(mt):
    client, deps = mt
    payload = browser_request(client)
    assert _post(client, deps, payload | {"texts": ["다른 신청 문구"] * len(payload["texts"])}).status_code == 403
    assert _post(client, deps, payload | {"scope": [["other", "profile.json"]]}).status_code == 403
    assert deps.translator.calls == []


def test_english_detail_uses_stored_translation_without_browser_call(mt):
    client, deps = mt
    pending = _pending(client.get(DETAIL, headers=EN_HEADERS).text)
    assert pending
    deps.translations = fixtures.InMemoryTranslations(
        {OWNER: {translation_id(t, "en"): f"EN({t})" for t in pending}})
    again = TestClient(create_app(deps)).get(DETAIL, headers=EN_HEADERS).text
    assert "data-mt=" not in again and deps.translator.calls == []
    assert deps.translations.calls == [(OWNER, "en")]


@pytest.mark.parametrize("page", ["/applications/app-20261103-p01", DETAIL])
def test_korean_page_uses_stored_korean_translation_of_english_records(mt, page):
    client, deps = mt
    pending = [t for t in _pending(client.get(page, headers=KO_HEADERS).text) if detect_lang(t) == "en"]
    assert pending  # 영어 USD 의견·경보 문구가 한국어 화면의 번역 대상이다
    owner = page.rsplit("/", 1)[1]
    deps.translations = fixtures.InMemoryTranslations(
        {owner: {**{translation_id(t, "ko"): f"KO({t})" for t in pending},
                 **{translation_id(t, "en"): f"EN({t})" for t in pending}}})
    again = TestClient(create_app(deps)).get(page, headers=KO_HEADERS).text
    assert deps.translations.calls == [(owner, "ko")] and deps.translator.calls == []
    assert not set(_pending(again)) & set(pending) and "mt-done" in again
    assert "KO(" in again and "EN(" not in again


@pytest.mark.parametrize("page", ["/applications/app-20261103-p01", DETAIL, *CUSTOMER_PAGES])
def test_korean_page_reads_only_korean_translations(mt, page):
    client, deps = mt
    deps.translations = fixtures.InMemoryTranslations()
    r = client.get(page, headers=KO_HEADERS)
    assert r.status_code == 200 and all(lang == "ko" for _, lang in deps.translations.calls)
    assert "mt-tokens" not in r.text


def test_loan_page_reads_its_own_owner(mt):
    client, deps = mt
    deps.translations = fixtures.InMemoryTranslations()
    assert client.get("/loans/app-20261103-p03", headers=EN_HEADERS).status_code == 200
    assert deps.translations.calls == [("app-20261103-p03", "en")]


def test_translation_read_failure_falls_back_to_pending(mt, caplog):
    client, deps = mt

    class Broken:
        def for_owner(self, owner, lang):
            raise RuntimeError("cosmos-secret-detail")

    deps.translations = Broken()
    with caplog.at_level(logging.WARNING, logger="console.translate"):
        r = client.get(DETAIL, headers=EN_HEADERS)
    assert r.status_code == 200 and "data-mt=" in r.text
    assert OWNER in caplog.text and "cosmos-secret-detail" not in caplog.text


def _case_masker(deps):
    """오케스트레이터 사전 번역과 같은 방식(원천 프로필·거래의 개체)으로 대출 화면 문구를 가린다."""
    from agents.data_assembly import case_entities
    from agents.pretranslate import load_case_raw
    from shared.pseudonymize import Pseudonymizer

    loan = deps.monitoring.get_loan(OWNER)
    profile, txns = load_case_raw("loans", loan, deps.raw, lambda source, owner: None)
    return Pseudonymizer(deps.pseudonym_key, case_entities(profile, txns))


SEASONAL = "빈스카페(대표 김대표)는 계절성이 있다"


def test_auditor_sees_tokens_in_stored_translation(mt):
    from console.auth import AUDITOR, Principal

    _, deps = mt
    summary = _case_masker(deps).mask(SEASONAL)
    _alert(deps)["summary"] = summary
    deps.translations = fixtures.InMemoryTranslations(
        {OWNER: {translation_id(summary, "en"): summary.replace("는 계절성이 있다", " is seasonal")}})
    officer = TestClient(create_app(deps)).get(DETAIL, headers=EN_HEADERS).text
    assert "빈스카페(대표 김대표) is seasonal" in officer
    assert "[[BIZNAME_" not in officer
    deps.demo_principal = Principal("auditor", "Auditor", frozenset({AUDITOR}))
    page = TestClient(create_app(deps)).get(DETAIL, headers=EN_HEADERS).text
    assert "is seasonal" in page and "[[BIZNAME_" in page and "빈스카페" not in page and "김대표" not in page


def test_restore_values_are_scoped_to_pending_text(mt):
    client, deps = mt
    _alert(deps)["summary"] = _case_masker(deps).mask(SEASONAL)
    page = client.get(DETAIL, headers=EN_HEADERS).text
    found = re.findall(r'data-mt="([^"]*)" data-mt-restore="([^"]+)"', page)
    values = []
    for masked, encoded in found:
        mapping = json.loads(html.unescape(encoded))
        assert set(mapping) <= tokens(html.unescape(masked))
        values.extend(mapping.values())
    assert "김대표" in values or "빈스카페" in values


def test_loan_masking_matches_orchestrator(mt):
    client, deps = mt
    expected = _case_masker(deps)
    _alert(deps)["summary"] = expected.mask(SEASONAL)
    pending = _pending(client.get(DETAIL, headers=EN_HEADERS).text)
    assert expected.mask(SEASONAL) in pending and "빈스카페" not in expected.mask(SEASONAL)
    assert all(expected.mask(p) == p for p in pending)  # 화면이 보낸 문구는 이미 같은 마스킹 결과다


def test_unreadable_source_disables_pending_translation(key):
    page = PageTexts(translate.Pseudonymizer(key), {}, allow_pending=False)
    with page_scope(page), i18n.use("en"):
        machine = translate.MachineTranslation(FakeTranslator())
        filters = translate.mt_filters(machine, key)
        assert filters["mt"]("김대표 개인이체") == "김대표 개인이체"
        assert filters["mt_ref"]("김대표 개인이체") == "김대표 개인이체"
    assert not page.requested


def test_token_script_escapes_markup_characters():
    from console.app import _grant_script

    out = _grant_script({"[[PERSON_x]]": "</script><b>&"})
    assert "</script><b>" not in out
    assert json.loads(out.split(">", 1)[1].rsplit("</script>", 1)[0]) == {"[[PERSON_x]]": "</script><b>&"}
