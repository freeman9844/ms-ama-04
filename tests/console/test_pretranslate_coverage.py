"""미리보기 USD 문서를 실제 사전 번역 경로(handle_changes, 대상 언어 ko)에 넣은 뒤 한국어 화면을 그려, 브라우저 번역을
기다리는 data-mt 문구가 남지 않는지 본다. 화면이 |mt로 보이는 영어 데이터 문구는 모두 허용 경로에 있어야 한다.
"""

import html
import re
from copy import deepcopy
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from agents.pretranslate import SOURCES, owner_of
from agents.translator import TranslationResult
from console.app import create_app
from consolepreview import fixtures
from journey.activities import Deps
from journey.models import KST
from journey.pretranslate import TRANSLATIONS, handle_changes
from tests.console.test_i18n import CUSTOMER_PAGES, EN_PAGES

PAGES = [*EN_PAGES, *CUSTOMER_PAGES]
KO_HEADERS = {"Cookie": "ama_locale_v2=ko"}
WATCH = {"why_now": "Settlement data moved first and bank data followed.",
         "outlook": "Cash may stay tight for two more weeks.",
         "adjust_reason": "Held settlements rose again this week."}


class FixtureStore:
    """문서(읽기)와 translations(쓰기)를 한 저장소처럼 보이게 한다. 번역은 실제처럼 (owner, id)로 구분한다."""

    def __init__(self, applications, loans):
        self.docs = {"applications": applications, "loans": loans}
        self.translations: dict[tuple[str, str], dict] = {}

    def read(self, container, item_id, partition_key):
        if container == TRANSLATIONS:
            doc = self.translations.get((partition_key, item_id))
            return deepcopy(doc) if doc else None
        return self.docs.get(container, {}).get(item_id)

    def upsert(self, container, document):
        assert container == TRANSLATIONS
        self.translations[(document["owner_id"], document["id"])] = deepcopy(document)


class FakeTranslator:
    def translate(self, texts, source, target):
        return TranslationResult([f"{target.upper()}({t})" for t in texts], 1, 1)


def _pretranslate(deps, documents, raw):
    """문서를 소스별로 handle_changes에 넣는다. (저장소, 소스별 보고)."""
    store = FixtureStore({d["id"]: d for d in documents["applications"]}, {d["id"]: d for d in documents["loans"]})
    ids = {d["consent"]["consent_id"] for d in documents["applications"]}
    ids.update(d["monitoring"]["consent_id"] for d in documents["loans"] if d.get("monitoring"))
    store.docs["consents"] = {cid: deps.privacy.get_consent(cid) for cid in ids}
    pre = Deps(
        store=store, raw=raw, mock=None, policy=None, events=None, pseudonym_key=deps.pseudonym_key,
        clock=lambda: datetime(2026, 11, 15, 10, 0, tzinfo=KST), translator=FakeTranslator(),
        translate_model="gpt-test",
    )
    reports = {source: handle_changes(pre, source, documents[source]) for source in SOURCES}
    assert all(r["failed"] == r["rejected"] == 0 for r in reports.values()), reports
    return store, pre, reports


def _items(store):
    items: dict[str, dict[str, str]] = {}
    for doc in store.translations.values():
        assert "en" not in doc and doc["lang"] == "ko"
        items.setdefault(doc["owner_id"], {})[doc["id"]] = doc["text"]
    return items


def _pending(page_html):
    return {html.unescape(t) for t in re.findall(r'data-mt="([^"]*)"', page_html)}


def _render(deps, items, page):
    deps.translations = fixtures.InMemoryTranslations(items)
    deps.translator = FakeTranslator()
    r = TestClient(create_app(deps), follow_redirects=False).get(page, headers=KO_HEADERS)
    assert r.status_code == 200, (page, r.status_code)
    return r.text


def _preview_documents(deps):
    return {
        "applications": list(deps.store.docs.values()),
        "loans": list(deps.monitoring.loans.values()),
        "alerts": deps.monitoring.alerts,
        "grievances": [],
    }


@pytest.fixture(scope="module")
def preview_world():
    from tests.console.test_translate import usd_sources

    deps = fixtures.build_deps()
    usd_sources(deps)
    _add_stage_explanations(deps)
    documents = _preview_documents(deps)
    store, _, _ = _pretranslate(deps, documents, deps.raw)
    assert all(owner_of(s, d) for s, docs in documents.items() for d in docs)
    return deps, _items(store)


def _watched_loan(deps):
    return next(loan for loan in deps.monitoring.loans.values() if (loan.get("monitoring") or {}).get("weeks"))


def _add_stage_explanations(deps):
    """단계 기록(monitoring.weeks[].watch)과 경보 설명(why_now·outlook·adjust_reason)을 미리보기 대출 하나에 넣는다."""
    loan = _watched_loan(deps)
    week = loan["monitoring"]["weeks"][-1]
    week["watch"] = {"stage": "watch", **(week.get("watch") or {}), **WATCH}
    alert = next(a for a in deps.monitoring.alerts if a.get("loan_id") == loan["loan_id"])
    alert.update(WATCH)


@pytest.mark.parametrize("page", PAGES)
def test_allowlist_covers_every_preview_page(preview_world, page):
    deps, items = preview_world
    left = _pending(_render(deps, items, page))
    assert not left, f"{page}: 사전 번역이 덮지 못한 문구(마스킹) {sorted(left)}"


def test_stage_explanations_are_pretranslated(preview_world):
    deps, items = preview_world
    loan_id = _watched_loan(deps)["loan_id"]
    page = _render(deps, items, f"/loans/{loan_id}")
    assert not _pending(page)
    for text in WATCH.values():
        assert f"KO({text})" in page
