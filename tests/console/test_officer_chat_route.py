import hashlib
import hmac
import json
import logging
import re

import pytest
from fastapi.testclient import TestClient
from markupsafe import Markup

from agents.officer_chat import ChatAnswer, OfficerChat
from agents.officer_facts import evidence_menu
from agents.pretranslate import translation_id
from agents.runtime import AgentError, GatewayBlocked, GatewayThrottled
from console import i18n
from console.app import ConsoleDeps, create_app
from console.auth import csrf_token
from console.officer_chat import CHAT_TOPICS, answer_markup
from policy.manual import ManualPassage
from tests.agents.test_officer_chat import FakeRunner, _draft, _run
from tests.console.test_app import AUDITOR_H, NO_ROLE, OFFICER, FakeQueue, FakeStore


class FakeChat:
    def __init__(self, error=None):
        self.error, self.calls, self.manual_calls = error, [], []

    def topic_manual(self, snapshot):
        self.manual_calls.append(snapshot)
        return (ManualPassage("usd-v2", "R108", "verify", "Settlement gap", "Match deposits. Then x."),)

    def ask(self, snapshot, history, question, language="ko", *, mask=None):
        self.mask = mask
        if mask is not None:
            question = mask(question)
            history = [{**t, "text": mask(t["text"])} for t in history]
        self.calls.append((snapshot, history, question))
        self.language = language
        if self.error:
            raise self.error
        return ChatAnswer(getattr(self, "answer", "정책 판정은 eligible입니다(정책 R101)."), 120, 30)


def _client(make_usd_doc, usd_raw, key, chat):
    deps = ConsoleDeps(store=FakeStore([make_usd_doc()]), raw=usd_raw, queue=FakeQueue(), pseudonym_key=key, chat=chat)
    return TestClient(create_app(deps), follow_redirects=False, cookies={"ama_locale_v2": "ko"})


def _token(key, user_id="oid-officer"):
    return csrf_token(hmac.new(key, b"console-csrf", hashlib.sha256).digest(), user_id)


def _post(client, key, body, headers=OFFICER, user_id="oid-officer", path="/applications/app-1/chat"):
    return client.post(path, json=body, headers=headers | {"X-CSRF-Token": _token(key, user_id)})


def test_chat_answers_with_snapshot(make_usd_doc, usd_raw, key):
    chat = FakeChat()
    r = _post(_client(make_usd_doc, usd_raw, key, chat), key, {"question": "  회부 사유는?  ", "history": []})
    assert r.status_code == 200 and r.json()["answer"] == "정책 판정은 eligible입니다(정책 R101)."
    assert r.json()["html"] == '<p class="chat-line">정책 판정은 eligible입니다(정책 R101).</p>'
    snapshot, history, question = chat.calls[0]
    assert question == "회부 사유는?" and history == []
    assert snapshot["application"]["application_id"] == "app-1" and snapshot["policy"]["decision"] == "eligible"


def test_chat_answers_in_english_whatever_the_page_language(make_usd_doc, usd_raw, key):
    chat = FakeChat()
    client = _client(make_usd_doc, usd_raw, key, chat)
    _post(client, key, {"question": "q"})
    assert chat.language == "en"
    client.cookies.set("ama_locale_v2", "en")
    _post(client, key, {"question": "q"})
    assert chat.language == "en"


def test_chat_sends_no_pii_and_masks_officer_text_with_case_entities(make_usd_doc, usd_raw, key):
    chat = FakeChat()
    history = [{"role": "user", "text": "김대표 이체는?"}, {"role": "assistant", "text": "자료에 없음"}]
    _post(_client(make_usd_doc, usd_raw, key, chat), key, {"question": "빈스카페 김대표의 상환 여력은?", "history": history})
    text = json.dumps(chat.calls[0], ensure_ascii=False)
    assert "빈스카페" not in text and "김대표" not in text and "seller-dailylook-01" not in text
    assert "[[" in chat.calls[0][2] and "[[" in chat.calls[0][1][0]["text"]


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_chat_model_masks_only_this_cases_display_alias(make_usd_doc, usd_raw, key, lang):
    usd_raw.blobs["consent-c-1", "profile.json"]["business_name"] = "해운대뷰티랩"
    runner = FakeRunner(result=_run())
    client = _client(make_usd_doc, usd_raw, key, OfficerChat(runner, "offline"))
    client.cookies.set("ama_locale_v2", lang)
    history = [{"role": "user", "text": "Compare Haeundae Beauty Lab."},
               {"role": "assistant", "text": "Checked HAEUNDAE BEAUTY LAB."}]
    response = _post(client, key, {"question": "Haeundae Beauty Lab or Yeonnam Candle Works?", "history": history})
    assert response.status_code == 200
    payload = runner.calls[0][1]
    assert "haeundae beauty lab" not in json.dumps(payload).casefold()
    assert "[[BIZNAME_" in payload["question"] and "Yeonnam Candle Works" in payload["question"]
    assert len(payload["history"]) == 2 and all("[[BIZNAME_" in t["text"] for t in payload["history"])


def test_free_question_route_uses_free_text_mask(make_usd_doc, usd_raw, key):
    runner = FakeRunner(result=_run())
    client = _client(make_usd_doc, usd_raw, key, OfficerChat(runner, "offline"))
    history = [{"role": "user", "text": "Mail a.b@x.com"}]
    response = _post(client, key, {"question": "Call 010 1234 5678 about card 4111 1111 1111 1111?",
                                   "history": history})
    assert response.status_code == 200
    sent = json.dumps(runner.calls[0][1])
    for raw in ("a.b@x.com", "010 1234 5678", "4111 1111 1111 1111"):
        assert raw not in sent
    assert "[[PHONE_" in runner.calls[0][1]["question"] and "[[ACCOUNT_" in runner.calls[0][1]["question"]
    assert "[[EMAIL_" in runner.calls[0][1]["history"][0]["text"]


def test_chat_refuses_when_raw_cannot_be_read(make_usd_doc, key):
    class Broken:
        def get_json(self, container, name):
            raise OSError("blob down")

    chat = FakeChat()
    r = _post(_client(make_usd_doc, Broken(), key, chat), key, {"question": "빈스카페는?"})
    assert r.status_code == 502 and chat.calls == []


def test_chat_trims_history(make_usd_doc, usd_raw, key):
    chat = FakeChat()
    history = [{"role": "user" if i % 2 == 0 else "assistant", "text": "다" * 2001} for i in range(20)]
    _post(_client(make_usd_doc, usd_raw, key, chat), key, {"question": "q", "history": history})
    sent = chat.calls[0][1]
    assert len(sent) == 12 and all(len(m["text"]) == 2000 for m in sent)


def test_chat_auth_and_csrf(make_usd_doc, usd_raw, key):
    client = _client(make_usd_doc, usd_raw, key, FakeChat())
    body = {"question": "q"}
    assert client.post("/applications/app-1/chat", json=body).status_code == 401
    assert client.post("/applications/app-1/chat", json=body, headers=NO_ROLE).status_code == 403
    assert client.post("/applications/app-1/chat", json=body, headers=OFFICER).status_code == 403
    assert client.post("/applications/app-1/chat", json=body,
                       headers=OFFICER | {"X-CSRF-Token": "0" * 64}).status_code == 403
    assert _post(client, key, body, headers=AUDITOR_H, user_id="oid-auditor").status_code == 200


@pytest.mark.parametrize("question", ["", "   ", "가" * 501, None])
def test_chat_rejects_bad_question(make_usd_doc, usd_raw, key, question):
    r = _post(_client(make_usd_doc, usd_raw, key, FakeChat()), key, {"question": question})
    assert r.status_code == 422 and r.json() == {"error": "Enter a question of 1 to 500 characters."}


def test_chat_not_found_and_disabled(make_usd_doc, usd_raw, key):
    r = _post(_client(make_usd_doc, usd_raw, key, FakeChat()), key, {"question": "q"}, path="/applications/nope/chat")
    assert r.status_code == 404 and r.json() == {"error": "신청을 찾을 수 없습니다."}
    r = _post(_client(make_usd_doc, usd_raw, key, None), key, {"question": "q"})
    assert r.status_code == 503 and r.json() == {"error": "Chat is unavailable."}


def test_usd_chat_disabled_error_is_english_with_korean_locale(raw, key):
    from shared.contracts import USD_V1
    doc = dict(USD_V1.model_dump(), id="app-1", application_id="app-1", requested_amount_cents=500000)
    response = _post(_client(lambda: doc, raw, key, None), key, {"question": "Can I chat?"})
    assert response.status_code == 503 and response.json()["error"].isascii()


def test_usd_missing_mask_sources_do_not_send_free_text(key):
    from shared.contracts import USD_V1
    from tests.console.conftest import FakeRaw
    doc = dict(USD_V1.model_dump(), id="app-1", application_id="app-1", consent={"consent_id": "missing"})
    chat = FakeChat()
    response = _post(_client(lambda: doc, FakeRaw({}), key, chat), key,
                     {"question": "Ask Jamie Park.", "history": [{"role": "user", "text": "Jamie Park"}]})
    assert response.status_code == 502 and not chat.calls


@pytest.fixture
def usd_chat_case(fake_raw, raw_profile):
    from shared.contracts import USD_V1
    from tests.console.test_assessment import usd_doc

    usd = USD_V1.model_dump()
    doc = usd_doc()
    doc.update(id="usd-1", consent={"consent_id": "c-1"})
    doc["underwriting"]["features"]["mkt_rating"] = 4.8
    doc["policy"].update(application_id="usd-1", cash_only=dict(usd, decision="eligible", max_amount_cents=410000,
                                                                 reason_codes=[]))
    doc["underwriting"].update(signals={"new_installment_cents": 101}, monthly=[
        {"month": "2026-01", "revenue_cents": 1000, "operating_out_cents": 100, "debt_service_cents": 0,
         "owner_draw_cents": 0}])
    raw = fake_raw({("consent-c-1", "profile.json"): {**raw_profile, **usd}, ("consent-c-1", "transactions.json"): []})
    return doc, raw


def test_chat_pricing_uses_verified_application_request(usd_chat_case, key):
    doc, raw = usd_chat_case
    runner = FakeRunner(result=_run("policy.trace.limit.requested_amount_cents"))
    client = _client(lambda: doc, raw, key, OfficerChat(runner, "offline"))
    path = "/applications/usd-1/chat"
    body = {"question": "Explain the calculation."}
    normal = _post(client, key, body, path=path)
    assert normal.status_code == 200 and "$5,000.51" in normal.json()["answer"]
    snap = runner.calls[0][1]["snapshot"]
    assert snap["policy"]["trace"]["limit"]["limit_cents"] == 410000
    assert "policy.trace.limit.requested_amount_cents" in evidence_menu(snap)
    # The inflow cap still binds, but the stored pricing inputs belong to a different request.
    doc["requested_amount_cents"] = 499949
    response = _post(client, key, body, path=path)
    assert response.status_code == 502 and len(runner.calls) == 2


@pytest.mark.parametrize("partial", ["policy", "cash_only", "features", "monthly", "empty_monthly"])
def test_usd_chat_rejects_display_only_partial_evidence(usd_chat_case, key, partial):
    doc, raw = usd_chat_case
    chat = FakeChat()
    client = _client(lambda: doc, raw, key, chat)
    def ask():
        return _post(client, key, {"question": "Explain my policy limit."}, path="/applications/usd-1/chat")
    assert ask().status_code == 200 and len(chat.calls) == 1
    if partial == "policy":
        del doc["policy"]["language"]
    elif partial == "cash_only":
        del doc["policy"]["cash_only"]["language"]
    elif partial == "features":
        del doc["underwriting"]["features"]["avg_monthly_inflow_cents"]
    elif partial == "empty_monthly":
        doc["underwriting"]["monthly"] = []
    else:
        del doc["underwriting"]["monthly"][0]["debt_service_cents"]
    assert ask().status_code == 502 and len(chat.calls) == 1
    if partial == "empty_monthly":
        doc["underwriting"]["features"]["months_of_history"] = 0
        reason = {"code": "R001", "message": "Less than six months of transaction history"}
        for result in (doc["policy"], doc["policy"]["cash_only"]):
            result.update(decision="ineligible", max_amount_cents=0, reason_codes=[reason])
        doc["policy"]["rate_band"] = None
        assert ask().status_code == 200 and len(chat.calls) == 2


@pytest.mark.parametrize("error, status, message", [
    (GatewayThrottled("rate_limited", "c"), 429, "Too many requests. Please ask again shortly."),
    (GatewayBlocked("content_blocked", "c"), 422, "This question cannot be answered."),
    (AgentError("응답 상태 failed", "c"), 502, "Could not get an answer."),
    (RuntimeError("token"), 502, "Could not get an answer."),
])
def test_chat_maps_agent_errors(make_usd_doc, usd_raw, key, error, status, message):
    r = _post(_client(make_usd_doc, usd_raw, key, FakeChat(error)), key, {"question": "q"})
    assert r.status_code == status and r.json() == {"error": message}


def test_chat_rejects_bad_bodies(make_usd_doc, usd_raw, key):
    client = _client(make_usd_doc, usd_raw, key, FakeChat())
    headers = OFFICER | {"X-CSRF-Token": _token(key)}
    assert client.post("/applications/app-1/chat", data={"question": "q"}, headers=headers).status_code == 415
    r = client.post("/applications/app-1/chat", content=b"{bad", headers=headers | {"Content-Type": "application/json"})
    assert r.status_code == 400 and r.json() == {"error": "요청 형식이 올바르지 않습니다."}
    r = client.post("/applications/app-1/chat", content=b"[1]", headers=headers | {"Content-Type": "application/json"})
    assert r.status_code == 400
    big = json.dumps({"question": "q", "history": [{"role": "user", "text": "x" * 140_000}]}).encode()
    r = client.post("/applications/app-1/chat", content=big, headers=headers | {"Content-Type": "application/json"})
    assert r.status_code == 413


def test_chat_log_has_metadata_only(make_usd_doc, usd_raw, key, caplog):
    caplog.set_level(logging.INFO, logger="console.chat")
    _post(_client(make_usd_doc, usd_raw, key, FakeChat()), key, {"question": "비밀 질문 문장"})
    _post(_client(make_usd_doc, usd_raw, key, FakeChat(GatewayThrottled("rate_limited", "c"))), key, {"question": "두번째 질문"})
    text = caplog.text
    assert "application_id=app-1" in text and "result=ok" in text and "result=throttled" in text
    assert "input_tokens=120" in text
    assert "비밀 질문" not in text and "두번째 질문" not in text and "eligible입니다" not in text


def test_decision_tab_renders_chat_panel(make_usd_doc, usd_raw, key):
    page = _client(make_usd_doc, usd_raw, key, FakeChat()).get("/applications/app-1", headers=OFFICER).text
    assert 'class="decision-layout"' in page and "data-officer-chat" in page
    assert 'data-url="/applications/app-1/chat"' in page
    assert re.search(r'data-csrf="([0-9a-f]{64})"', page).group(1) == _token(key)
    assert '<script src="/static/officer_chat.js" defer></script>' in page
    chips = re.findall(r'data-chat-topic="([a-z_]+)">([^<]+)</button>', page)
    with i18n.use("ko"):
        topics = {t: i18n.gettext(q) for t, q in CHAT_TOPICS.items()}
    assert chips and all(topics[t] == q for t, q in chips)
    assert ("policy", topics["policy"]) in chips
    assert 'maxlength="500"' in page
    assert 'name="decision"' in page  # 결정 폼은 그대로


def test_chat_panel_disabled_notice(make_usd_doc, usd_raw, key):
    page = _client(make_usd_doc, usd_raw, key, None).get("/applications/app-1", headers=OFFICER).text
    assert "채팅을 쓸 수 없습니다." in page and "officer_chat.js" not in page


def test_chat_panel_hidden_without_policy(make_usd_doc, usd_raw, key):
    deps = ConsoleDeps(store=FakeStore([make_usd_doc(status="assessing", policy=None, assessment=None)]), raw=usd_raw,
                       queue=FakeQueue(), pseudonym_key=key, chat=FakeChat())
    page = TestClient(create_app(deps), cookies={"ama_locale_v2": "ko"}).get("/applications/app-1", headers=OFFICER).text
    assert "심사 도우미" not in page


def test_chat_script_is_static_and_keeps_history_in_memory(make_usd_doc, usd_raw, key):
    r = _client(make_usd_doc, usd_raw, key, FakeChat()).get("/static/officer_chat.js")
    assert r.status_code == 200
    assert "X-CSRF-Token" in r.text and "localStorage" not in r.text and "sessionStorage" not in r.text


def test_topic_chip_answers_from_snapshot_without_model(make_usd_doc, usd_raw, key, caplog):
    caplog.set_level(logging.INFO, logger="console.chat")
    chat = FakeChat()
    r = _post(_client(make_usd_doc, usd_raw, key, chat), key, {"question": "정책 판정과 사유는?", "topic": "policy"})
    assert r.status_code == 200 and not chat.calls
    assert "Policy decision: Eligible" in r.json()["answer"]
    assert "topic=policy" in caplog.text and "정책 판정과" not in caplog.text


def test_only_manual_topics_add_policy_manual_lines(make_usd_doc, usd_raw, key):
    chat = FakeChat()
    client = _client(make_usd_doc, usd_raw, key, chat)
    body = _post(client, key, {"topic": "policy"}).json()
    assert "Policy manual: R108 — Match deposits." in body["answer"].splitlines()
    assert "규정 해설: " in body["html"]
    assert len(chat.manual_calls) == 1 and chat.manual_calls[0]["policy"]["decision"] == "eligible"
    assert "Policy manual:" not in _post(client, key, {"topic": "limit"}).json()["answer"]
    assert len(chat.manual_calls) == 1


class StoredTranslations:
    def __init__(self, items):
        self.items, self.calls = items, []

    def for_owner(self, owner, lang):
        self.calls.append((owner, lang))
        return self.items.get(lang, {})


EVIDENCE = "Reviewed evidence: Revenue stayed steady across months (cashflow.features.dscr: 1.4)"


def test_korean_chat_answer_shows_korean_labels_and_keeps_english_answer(make_usd_doc, usd_raw, key):
    r = _post(_client(make_usd_doc, usd_raw, key, FakeChat()), key, {"question": "q", "topic": "policy"})
    body = r.json()
    assert "Policy decision: Eligible" in body["answer"] and "정책" not in body["answer"]
    assert "정책 판정: " in body["html"] and "Policy decision" not in body["html"]
    assert "검토를 통과한 의견은" not in body["html"] and "현재 검토 의견이 없습니다" not in body["html"]


def test_korean_chat_quotes_evidence_through_stored_translation(make_usd_doc, usd_raw, key):
    translated = "월별 매출이 꾸준했습니다"
    stored = StoredTranslations({"ko": {translation_id("Revenue stayed steady across months", "ko"): translated}})
    chat = FakeChat()
    chat.answer = EVIDENCE
    deps = ConsoleDeps(store=FakeStore([make_usd_doc()]), raw=usd_raw, queue=FakeQueue(), pseudonym_key=key,
                       chat=chat, translations=stored)
    client = TestClient(create_app(deps), follow_redirects=False, cookies={"ama_locale_v2": "ko"})
    body = _post(client, key, {"question": "q"}).json()
    assert body["answer"] == EVIDENCE
    assert re.search(r'^<p class="chat-line">검토된 근거: <span class="mt mt-done"[^>]*>월별 매출이 꾸준했습니다</span> '
                     r'\(cashflow.features.dscr: 1.4\)</p>$', body["html"])
    assert stored.calls == [("app-1", "ko")]

    client.cookies.set("ama_locale_v2", "en")
    body = _post(client, key, {"question": "q"}).json()
    assert body["html"] == f'<p class="chat-line">{EVIDENCE}</p>'


def test_chat_keeps_answer_without_html_when_markup_fails(make_usd_doc, usd_raw, key, monkeypatch, caplog):
    def broken(text, mark):
        raise RuntimeError("markup broke")

    monkeypatch.setattr("console.application_routes.answer_markup", broken)
    caplog.set_level(logging.WARNING, logger="console.chat")
    r = _post(_client(make_usd_doc, usd_raw, key, FakeChat()), key, {"question": "q"})
    assert r.status_code == 200
    assert r.json() == {"answer": "정책 판정은 eligible입니다(정책 R101)."}
    assert "markup=failed" in caplog.text and "error=RuntimeError" in caplog.text


def test_chat_answer_markup_sends_only_quoted_detail_to_translation():
    sent = []

    def mark(text):
        sent.append(text)
        return Markup("<i>{}</i>").format(text)

    answer = "\n".join([EVIDENCE, "Next check: cashflow.features.dscr: 1.4", "Rate band: B", "<b>odd</b>"])
    with i18n.use("ko"):
        html = answer_markup(answer, mark)
    assert sent == ["Revenue stayed steady across months", "B", "<b>odd</b>"]
    assert "다음 확인: cashflow.features.dscr: 1.4" in html and "금리 구간: <i>B</i>" in html
    assert "<b>odd</b>" not in html and "&lt;b&gt;odd&lt;/b&gt;" in html


@pytest.mark.parametrize("label", ["Answer", "Explanation", "Next check", "Verified evidence"])
def test_answer_prose_translates_without_changing_citations(label):
    sent = []

    def mark(text):
        sent.append(text)
        return Markup("<i>{}</i>").format(text)

    refs = "cashflow.monthly.0.revenue_cents: -$8.02; cashflow.settlement.pg_reconciliation_ratio: 80.2%"
    text = f"{label}: Match the recorded amounts ({refs})"
    with i18n.use("ko"):
        html = str(answer_markup(text, mark))
    assert sent == ["Match the recorded amounts"]
    assert f"({refs})" in html
    assert "cashflow.monthly.0.revenue_cents" not in sent


def test_answer_prose_translates_nested_reviewed_citations():
    sent = []
    answer_markup("Answer: Compare the reviewed evidence (agent_opinion.claims.0: Seasonal (M:dscr: 1.4))",
                  lambda text: sent.append(text) or text)
    assert sent == ["Compare the reviewed evidence"]


def test_answer_translation_cannot_change_bound_values():
    sent = []

    def lossy_mark(text):
        sent.append(text)
        return text.replace("-$8.02", "$8.02").replace("80.2%", "82%").replace("Coupang", "Other")

    refs = ("cashflow.monthly.0.revenue_cents: -$8.02; "
            "cashflow.settlement.pg_reconciliation_ratio: 80.2%; "
            "marketplace.platforms.0.platform: Coupang")
    answer = f"Answer: Compare -$8.02 with 80.2% on Coupang ({refs})"
    rendered = str(answer_markup(answer, lossy_mark))
    assert "Compare -$8.02 with 80.2% on Coupang" in rendered
    assert all(value not in text for text in sent for value in ("-$8.02", "80.2%", "Coupang"))
    assert f"({refs})" in rendered


def test_model_html_remains_escaped():
    html = str(answer_markup(
        'Answer: <script>alert("x")</script> (policy.decision: <b>refer</b>)', lambda text: text))
    assert "<script>" not in html and "<b>" not in html
    assert "&lt;script&gt;" in html and "&lt;b&gt;" in html


def test_quality_failure_is_distinct_and_contains_no_draft(make_usd_doc, usd_raw, key, caplog):
    caplog.set_level(logging.INFO, logger="console.chat")
    rejected = "The unverified limit is $99,999."
    runner = FakeRunner(sequence=[_draft(rejected, ["policy.max_amount_cents"]),
                                  _draft(rejected, ["policy.max_amount_cents"], "draft-2")])
    question = "Please explain this private request."
    response = _post(_client(make_usd_doc, usd_raw, key, OfficerChat(runner, "offline")),
                     key, {"question": question})
    assert response.status_code == 200
    assert "The explanation could not be verified." in response.json()["answer"]
    assert "Verified evidence:" in response.json()["answer"]
    assert rejected not in response.text and rejected not in caplog.text and question not in caplog.text
    assert "result=verification_failed" in caplog.text
    assert "input_tokens=40 output_tokens=20" in caplog.text
    assert "설명을 검증하지 못했습니다." in response.json()["html"]


@pytest.mark.parametrize("error,status", [
    (GatewayThrottled("rate", "review-error"), 429),
    (GatewayBlocked("blocked", "review-error"), 422),
    (AgentError("failed", "review-error"), 502),
])
def test_review_failure_preserves_http_error_and_completed_usage(make_usd_doc, usd_raw, key, caplog, error, status):
    caplog.set_level(logging.INFO, logger="console.chat")
    runner = FakeRunner(sequence=[_run(), error])
    response = _post(_client(make_usd_doc, usd_raw, key, OfficerChat(runner, "offline")), key,
                     {"question": "Explain the policy."})
    assert response.status_code == status and "answer" not in response.json()
    assert runner.deleted == ["draft-1", "review-error"]
    assert "input_tokens=20 output_tokens=10" in caplog.text


def test_unknown_topic_is_rejected(make_usd_doc, usd_raw, key):
    chat = FakeChat()
    client = _client(make_usd_doc, usd_raw, key, chat)
    for topic in ("approve_it", [], {}):
        r = _post(client, key, {"question": "q", "topic": topic})
        assert r.status_code == 400
    assert not chat.calls


def test_usd_chips_follow_the_application_evidence(usd_chat_case, key):
    doc, raw = usd_chat_case
    client = _client(lambda: doc, raw, key, FakeChat())
    page = client.get("/applications/usd-1", headers=OFFICER).text
    topics = re.findall(r'data-chat-topic="([a-z_]+)"', page)
    assert {"policy", "limit", "market", "cash_only"} <= set(topics) and "capacity" not in topics
    answer = _post(client, key, {"question": "q", "topic": "cash_only"}, path="/applications/usd-1/chat").json()["answer"]
    assert "Eligible, limit $4,100.00" in answer
    answer = _post(client, key, {"question": "q", "topic": "market"}, path="/applications/usd-1/chat").json()["answer"]
    assert "Marketplace rating: 4.8" in answer

    doc["underwriting"]["monthly"][0]["operating_out_cents"] = 950
    page = client.get("/applications/usd-1", headers=OFFICER).text
    assert 'data-chat-topic="capacity"' in page
    answer = _post(client, key, {"question": "q", "topic": "capacity"}, path="/applications/usd-1/chat").json()["answer"]
    assert "2026-01: Revenue less operating outflows" in answer and "Short months: 1 of 1" in answer
