import json
import logging
import sys
from types import SimpleNamespace

import httpx
import pytest
from azure.core.exceptions import ResourceNotFoundError

from agents import manual_search
from agents.manual_search import (
    AzureManualRetriever,
    BundledManualRetriever,
    Embedder,
    build_retriever,
    manual_filter,
)


def _doc(version, code, section):
    return {"id": f"{version}-{code}-{section}", "rules_version": version, "code": code, "section": section,
            "title": f"title {code}", "content": f"content {code} {section}"}


class FakeSearch:
    def __init__(self, docs):
        self.results = docs
        self.calls = []
        self.searches = 0

    def search(self, **kwargs):
        self.searches += 1
        self.calls.append(kwargs)
        return iter(self.results)

    def get_document(self, key, **kwargs):
        for doc in self.results:
            if doc["id"] == key:
                return doc
        raise ResourceNotFoundError("missing")


@pytest.fixture(autouse=True)
def _search_sdk(monkeypatch):
    """SDK가 없는 환경에서도 VectorizedQuery의 인자를 검사할 수 있게 한다."""
    try:
        import azure.search.documents.models  # noqa: F401
    except ImportError:
        stub = SimpleNamespace(VectorizedQuery=SimpleNamespace)
        monkeypatch.setitem(sys.modules, "azure.search.documents.models", stub)


@pytest.fixture
def fake_search():
    return FakeSearch([_doc("usd-v2", "R108", "verify"), _doc("usd-v2", "R108", "purpose"),
                       _doc("usd-v2", "R105", "verify")])


def _retriever(search):
    embedder = SimpleNamespace(embed=lambda texts: [[0.1] * 1536 for _ in texts])
    return AzureManualRetriever("https://search", "policy-manual", embedder, object(), search_client=search)


def test_manual_filter():
    assert manual_filter("usd-v2", ["R108", "S003"]) == (
        "rules_version eq 'usd-v2' and search.in(code, 'R108,S003', ',')")


@pytest.mark.parametrize("version,codes", [
    ("usd-v2' or true", ["R108"]), ("usd-v2", ["R108','x"]), ("usd-v2", []), ("usd-v2\n", ["R108"])])
def test_manual_filter_rejects_injection(version, codes):
    with pytest.raises(ValueError):
        manual_filter(version, codes)


def _embedder(vector_length, seen):
    def handler(request):
        seen.append(request)
        inputs = json.loads(request.content)["input"]
        return httpx.Response(200, json={"data": [
            {"index": i, "embedding": [0.5] * vector_length} for i in range(len(inputs))]})

    return Embedder("https://foundry.example/", "text-embedding-3-small", lambda: "tok",
                    client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_embedder_posts_to_foundry_v1_with_bearer():
    seen = []
    assert _embedder(1536, seen).embed(["a"]) == [[0.5] * 1536]
    [request] = seen
    assert request.method == "POST"
    assert str(request.url) == "https://foundry.example/openai/v1/embeddings"
    assert request.headers["Authorization"] == "Bearer tok"
    assert json.loads(request.content) == {"model": "text-embedding-3-small", "input": ["a"]}


def test_embedder_rejects_wrong_dimension():
    with pytest.raises(ValueError):
        _embedder(3, []).embed(["a"])


def test_azure_retriever_hybrid_query(fake_search):
    fake_search.results = fake_search.results[:2]
    hits = _retriever(fake_search).retrieve("usd-v2", ["R108"], "why")
    [call] = fake_search.calls
    assert call["filter"] == manual_filter("usd-v2", ["R108"])
    assert call["top"] == 3 and call["search_text"] == "why"
    assert call["vector_queries"][0].k_nearest_neighbors == 10
    assert call["vector_queries"][0].fields == "content_vector"
    assert call["select"] == ["id", "rules_version", "code", "section", "title", "content"]
    assert [h.id for h in hits] == ["usd-v2-R108-verify", "usd-v2-R108-purpose"]
    assert hits[0].content == "content R108 verify" and hits[0].title == "title R108"


def test_azure_retriever_drops_out_of_scope_hits(fake_search):
    fake_search.results = [_doc("usd-v1", "R108", "verify"), _doc("usd-v2", "R999", "verify"),
                           _doc("usd-v2", "R108", "purpose")]
    hits = _retriever(fake_search).retrieve("usd-v2", ["R108"], "why")
    assert [h.id for h in hits] == ["usd-v2-R108-purpose"]


def test_azure_retriever_without_codes_does_not_search(fake_search):
    assert _retriever(fake_search).retrieve("usd-v2", [], "why") == ()
    assert fake_search.searches == 0


def test_azure_retriever_emits_custom_event_without_question(fake_search, caplog):
    fake_search.results = fake_search.results[:2]
    with caplog.at_level(logging.INFO):
        _retriever(fake_search).retrieve("usd-v2", ["R108"], "secret question text")
    [rec] = [r for r in caplog.records if getattr(r, "microsoft.custom_event.name", None) == "manual_retrieval"]
    assert rec.rules_version == "usd-v2" and rec.doc_ids == "usd-v2-R108-verify,usd-v2-R108-purpose"
    assert rec.ranks == "1,2" and isinstance(rec.latency_ms, int)
    assert "secret question text" not in caplog.text
    assert "secret question text" not in str(rec.__dict__)


def test_lookup_reads_verify_by_id(fake_search):
    passages = _retriever(fake_search).lookup("usd-v2", ["R108", "R105"], "verify")
    assert [p.id for p in passages] == ["usd-v2-R108-verify", "usd-v2-R105-verify"]
    assert fake_search.searches == 0


def test_lookup_skips_missing_and_caps_at_three():
    search = FakeSearch([_doc("usd-v2", code, "verify") for code in ("R101", "R102", "R103", "R104")])
    passages = _retriever(search).lookup("usd-v2", ["R999", "R104", "R103", "R102", "R101"], "verify")
    assert [p.code for p in passages] == ["R104", "R103", "R102"]


def test_bundled_retriever_is_deterministic():
    r = BundledManualRetriever()
    assert [p.section for p in r.retrieve("usd-v2", ["R108"], "anything")] == ["purpose", "verify", "false_signals"]
    assert [p.id for p in r.retrieve("usd-v2", ["R108", "R105"], "x")] == [p.id for p in r.retrieve(
        "usd-v2", ["R108", "R105"], "y")]
    assert [p.id for p in r.lookup("usd-v2", ["R108", "R999", "R105"], "verify")] == [
        "usd-v2-R108-verify", "usd-v2-R105-verify"]


def test_build_retriever_disabled_without_endpoint():
    assert build_retriever({}, object()) is None


def test_build_retriever_wires_environment(monkeypatch):
    built = {}
    monkeypatch.setattr(manual_search, "AzureManualRetriever",
                        lambda *args, **kwargs: built.update(args=args, **kwargs) or "retriever")
    env = {"MANUAL_SEARCH_ENDPOINT": "https://search", "EMBEDDING_ENDPOINT": "https://foundry",
           "EMBEDDING_DEPLOYMENT": "text-embedding-3-small"}
    assert build_retriever(env, "credential") == "retriever"
    endpoint, index, embedder, credential = built["args"]
    assert (endpoint, index, credential) == ("https://search", "policy-manual", "credential")
    assert isinstance(embedder, Embedder)
    # INFO가 아니면 커스텀 이벤트가 App Insights로 나가기 전에 버려진다.
    assert built["log"].name == "console.manual" and built["log"].isEnabledFor(logging.INFO)
