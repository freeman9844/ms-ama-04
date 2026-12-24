"""규정 해설 검색. 검색 결과는 심사역 설명에만 쓰고 판정에는 쓰지 않는다."""

import json
import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

import httpx

from policy.manual import (
    MANUALS_DIR,
    SECTIONS,
    ManualPassage,
    manual_manifest_name,
    manual_published,
    parse_manual,
    passage_sha256,
    read_manual,
)

MANUAL_TOP = 3
VECTOR_K = 10
CONNECT_TIMEOUT_S = 3.0
READ_TIMEOUT_S = 5.0
EMBEDDING_DIMENSIONS = 1536
COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"

_FIELDS = ["id", "rules_version", "code", "section", "title", "content"]
_VERSION_RE = re.compile(r"usd-v\d+")
_CODE_RE = re.compile(r"[RS]\d{3}")


class ManualRetriever(Protocol):
    def retrieve(self, rules_version: str, codes: Sequence[str], question: str) -> tuple[ManualPassage, ...]: ...

    def lookup(self, rules_version: str, codes: Sequence[str], section: str) -> tuple[ManualPassage, ...]:
        """코드 순서대로 최대 `MANUAL_TOP`개. 없는 문서는 건너뛴다."""
        ...


def manual_filter(rules_version: str, codes: Sequence[str]) -> str:
    if not _VERSION_RE.fullmatch(rules_version):
        raise ValueError(f"invalid rules version: {rules_version!r}")
    if not codes or not all(_CODE_RE.fullmatch(code) for code in codes):
        raise ValueError(f"invalid rule codes: {list(codes)!r}")
    return f"rules_version eq '{rules_version}' and search.in(code, '{','.join(codes)}', ',')"


class Embedder:
    """Foundry 계정의 `/openai/v1/embeddings`를 직접 부른다. 색인과 검색이 같이 쓴다."""

    def __init__(self, endpoint: str, deployment: str, token: Callable[[], str], *,
                 client: httpx.Client | None = None) -> None:
        self._url = f"{endpoint.rstrip('/')}/openai/v1/embeddings"
        self._deployment = deployment
        self._token = token
        self._client = client or httpx.Client(timeout=httpx.Timeout(READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S))

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        response = self._client.post(
            self._url,
            headers={"Authorization": f"Bearer {self._token()}"},
            json={"model": self._deployment, "input": list(texts)},
        )
        response.raise_for_status()
        vectors = [item["embedding"] for item in sorted(response.json()["data"], key=lambda item: item["index"])]
        if len(vectors) != len(texts) or any(len(vector) != EMBEDDING_DIMENSIONS for vector in vectors):
            raise ValueError("unexpected embedding response shape")
        return vectors


class AzureManualRetriever:
    def __init__(self, endpoint: str, index: str, embedder: Embedder, credential: Any, *,
                 log: logging.Logger = logging.getLogger("agents.manual_search"), search_client: Any = None) -> None:
        if search_client is None:
            from azure.search.documents import SearchClient

            search_client = SearchClient(endpoint, index, credential, connection_timeout=CONNECT_TIMEOUT_S,
                                         read_timeout=READ_TIMEOUT_S, retry_total=0)
        self._client = search_client
        self._embedder = embedder
        self._log = log

    def retrieve(self, rules_version: str, codes: Sequence[str], question: str) -> tuple[ManualPassage, ...]:
        if not codes:
            return ()
        from azure.search.documents.models import VectorizedQuery

        scope = manual_filter(rules_version, codes)
        started = time.monotonic()
        [vector] = self._embedder.embed([question])
        hits = self._client.search(
            search_text=question,
            vector_queries=[VectorizedQuery(vector=vector, k_nearest_neighbors=VECTOR_K, fields="content_vector")],
            filter=scope,
            select=_FIELDS,
            top=MANUAL_TOP,
        )
        # 필터가 어긋나도 다른 버전·코드의 해설이 답에 섞이지 않게 한 번 더 거른다.
        passages = tuple(_passage(hit) for hit in hits
                         if hit["rules_version"] == rules_version and hit["code"] in codes)
        self._log.info("manual_retrieval", extra={
            "microsoft.custom_event.name": "manual_retrieval",
            "rules_version": rules_version,
            "doc_ids": ",".join(passage.id for passage in passages),
            "ranks": ",".join(str(rank) for rank in range(1, len(passages) + 1)),
            "latency_ms": int((time.monotonic() - started) * 1000),
        })
        return passages

    def lookup(self, rules_version: str, codes: Sequence[str], section: str) -> tuple[ManualPassage, ...]:
        from azure.core.exceptions import ResourceNotFoundError

        passages: list[ManualPassage] = []
        for code in codes:
            if len(passages) == MANUAL_TOP:
                break
            try:
                document = self._client.get_document(key=f"{rules_version}-{code}-{section}",
                                                     selected_fields=_FIELDS)
            except ResourceNotFoundError:
                continue
            passages.append(_passage(document))
        return tuple(passages)


def _passage(document: Mapping[str, Any]) -> ManualPassage:
    return ManualPassage(document["rules_version"], document["code"], document["section"],
                         document["title"], document["content"])


class BundledManualRetriever:
    """동봉 원문을 읽는 평가용 검색기. 질문을 무시하므로 결과가 결정적이다."""

    def __init__(self, manuals_dir: Path = MANUALS_DIR) -> None:
        self._manuals_dir = manuals_dir

    def retrieve(self, rules_version: str, codes: Sequence[str], question: str) -> tuple[ManualPassage, ...]:
        passages = self._passages(rules_version)
        return tuple(passages[code, section] for code in codes for section, _ in SECTIONS
                     if (code, section) in passages)[:MANUAL_TOP]

    def lookup(self, rules_version: str, codes: Sequence[str], section: str) -> tuple[ManualPassage, ...]:
        passages = self._passages(rules_version)
        return tuple(passages[code, section] for code in codes if (code, section) in passages)[:MANUAL_TOP]

    def _passages(self, rules_version: str) -> dict[tuple[str, str], ManualPassage]:
        parsed = parse_manual(rules_version, read_manual(rules_version, self._manuals_dir))
        return {(passage.code, passage.section): passage for passage in parsed}


class VerifiedManualRetriever:
    """검색 결과를 WORM manifest와 대조해, 요청과 다른 문서나 해시가 다른 발췌를 버린다.

    manifest를 읽지 못한 버전은 발췌를 보이지 않는다(fail-closed). 버전마다 따로 판정한다.
    """

    def __init__(self, inner: ManualRetriever, manifests: Callable[[str], Mapping[str, str] | None], *,
                 log: logging.Logger = logging.getLogger("agents.manual_search")) -> None:
        self.inner = inner
        self._manifests = manifests
        self._log = log

    def retrieve(self, rules_version: str, codes: Sequence[str], question: str) -> tuple[ManualPassage, ...]:
        hashes = self._hashes(rules_version)
        if hashes is None:
            return ()
        return self._verified(rules_version, codes, None, hashes,
                              self.inner.retrieve(rules_version, codes, question))

    def lookup(self, rules_version: str, codes: Sequence[str], section: str) -> tuple[ManualPassage, ...]:
        hashes = self._hashes(rules_version)
        if hashes is None:
            return ()
        return self._verified(rules_version, codes, section, hashes,
                              self.inner.lookup(rules_version, codes, section))

    def _hashes(self, rules_version: str) -> Mapping[str, str] | None:
        hashes = self._manifests(rules_version)
        if hashes is None:
            self._log.warning("manual_manifest_unavailable", extra={
                "microsoft.custom_event.name": "manual_manifest_unavailable", "rules_version": rules_version})
        return hashes

    def _verified(self, rules_version: str, codes: Sequence[str], section: str | None, hashes: Mapping[str, str],
                  passages: Sequence[ManualPassage]) -> tuple[ManualPassage, ...]:
        kept: list[ManualPassage] = []
        for passage in passages:
            if (passage.rules_version != rules_version or passage.code not in codes
                    or (section is not None and passage.section != section)):
                reason = "identity"
            elif hashes.get(passage.id) != passage_sha256(passage.title, passage.content):
                reason = "sha256"
            else:
                kept.append(passage)
                continue
            # 본문은 남기지 않는다. 어느 문서가 왜 빠졌는지만 남긴다.
            self._log.warning("manual_manifest_mismatch", extra={
                "microsoft.custom_event.name": "manual_manifest_mismatch", "rules_version": rules_version,
                "doc_id": passage.id, "reason": reason})
        return tuple(kept)


class BlobManifests:
    """WORM 컨테이너에서 이미지의 `published.json` 개정에 맞는 manifest를 읽는다. 성공한 것만 캐시한다."""

    def __init__(self, container: Any, manuals_dir: Path = MANUALS_DIR) -> None:
        self._container = container
        self._manuals_dir = manuals_dir
        self._cache: dict[str, dict[str, str]] = {}

    def __call__(self, rules_version: str) -> dict[str, str] | None:
        if rules_version in self._cache:
            return self._cache[rules_version]
        record = manual_published(self._manuals_dir).get(rules_version)
        if record is None:
            return None
        try:
            raw = self._container.download_blob(manual_manifest_name(rules_version, record["revision"])).readall()
            manifest = json.loads(raw)
            passages = manifest["passages"]
            matches = (manifest["version"], manifest["revision"], manifest["sha256"]) == (
                rules_version, record["revision"], record["sha256"])
        except Exception as error:  # noqa: BLE001 - 읽지 못하면 그 버전을 숨기고 다음 요청에서 다시 읽는다.
            logging.getLogger("console.manual").warning(
                "manual manifest %s unreadable: %s", rules_version, type(error).__name__)
            return None
        if not matches or not isinstance(passages, dict):
            return None
        self._cache[rules_version] = passages
        return passages


def build_retriever(env: Mapping[str, str], credential: Any) -> ManualRetriever | None:
    endpoint = env.get("MANUAL_SEARCH_ENDPOINT")
    if not endpoint:
        return None
    embedding_endpoint = env.get("EMBEDDING_ENDPOINT")
    deployment = env.get("EMBEDDING_DEPLOYMENT")
    if not embedding_endpoint or not deployment:
        raise ValueError("MANUAL_SEARCH_ENDPOINT needs EMBEDDING_ENDPOINT and EMBEDDING_DEPLOYMENT")
    embedder = Embedder(embedding_endpoint, deployment, lambda: credential.get_token(COGNITIVE_SCOPE).token)
    # 콘솔의 OTel 로거가 `console`이라 그 아래 로거의 이벤트만 App Insights로 나간다.
    log = logging.getLogger("console.manual")
    inner = AzureManualRetriever(endpoint, env.get("MANUAL_INDEX", "policy-manual"), embedder, credential, log=log)
    container_url = env.get("MANUAL_MANIFEST_CONTAINER_URL")
    if container_url:
        from azure.storage.blob import ContainerClient

        manifests: Callable[[str], Mapping[str, str] | None] = BlobManifests(
            ContainerClient.from_container_url(container_url, credential=credential,
                                               connection_timeout=CONNECT_TIMEOUT_S, read_timeout=READ_TIMEOUT_S,
                                               retry_total=1))
    else:
        manifests = _no_manifest
    return VerifiedManualRetriever(inner, manifests, log=log)


def _no_manifest(rules_version: str) -> None:
    return None
