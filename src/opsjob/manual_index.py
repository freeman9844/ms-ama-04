"""규정 해설의 WORM 보관, AI Search 색인, 상태 비교. 색인의 원본은 늘 WORM Blob이다."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

import httpx

from agents.manual_search import COGNITIVE_SCOPE, CONNECT_TIMEOUT_S, EMBEDDING_DIMENSIONS, Embedder
from opsjob.rules import PublishError, RulesClients, _ensure_blob
from policy.manual import (
    MANUALS_DIR,
    SECTIONS,
    ManualError,
    ManualPassage,
    manual_blob_name,
    manual_manifest,
    manual_manifest_name,
    manual_published,
    parse_manual,
    read_manual,
    rule_codes,
)
from policy.rules import RULESETS_DIR, parse_rules, rules_sha256

# 색인은 전 단락을 한 번에 임베딩하므로 채팅용 읽기 시간 제한보다 길게 둔다.
EMBED_TIMEOUT_S = 60.0


class ManualIndex(Protocol):
    def ensure(self) -> None: ...

    def upload(self, docs: Sequence[dict]) -> None:
        """mergeOrUpload."""

    def documents(self, version: str) -> dict[str, dict]:
        """그 버전의 id → `{"revision", "sha256"}`."""

    def delete(self, ids: Sequence[str]) -> None: ...


def index_documents(passages: Sequence[ManualPassage], *, revision: int, sha256: str,
                    vectors: Sequence[Sequence[float]]) -> list[dict]:
    return [
        {"id": p.id, "rules_version": p.rules_version, "code": p.code, "section": p.section, "title": p.title,
         "content": p.content, "content_vector": list(vector), "sha256": sha256, "revision": revision}
        for p, vector in zip(passages, vectors, strict=True)
    ]


def _record(version: str, manuals_dir: Path) -> tuple[int, str]:
    entry = manual_published(manuals_dir).get(version)
    if entry is None:
        raise PublishError(f"no manual for {version!r} in published.json")
    return entry["revision"], entry["sha256"]


def _codes(version: str, rulesets_dir: Path) -> tuple[str, ...]:
    return rule_codes(parse_rules((rulesets_dir / f"{version}.yaml").read_bytes()))


def _parse_checked(version: str, raw: bytes, rulesets_dir: Path) -> tuple[ManualPassage, ...]:
    try:
        passages = parse_manual(version, raw)
    except ManualError as e:
        raise PublishError(str(e)) from e
    if {p.code for p in passages} != set(_codes(version, rulesets_dir)):
        raise PublishError(f"{version} manual codes do not match {version}.yaml")
    return passages


def publish_manual(clients: RulesClients, index: ManualIndex, embedder: Embedder, version: str, *,
                   source_image: str, manuals_dir: Path = MANUALS_DIR, rulesets_dir: Path = RULESETS_DIR) -> dict:
    revision, sha = _record(version, manuals_dir)
    raw = read_manual(version, manuals_dir)
    if rules_sha256(raw) != sha:
        raise PublishError(f"{version}.md sha256 {rules_sha256(raw)} does not match published.json ({sha})")
    # WORM에 올리면 고칠 수 없으므로 올리기 전에 검사한다.
    _parse_checked(version, raw, rulesets_dir)
    blob = _ensure_blob(clients, manual_blob_name(version, revision), raw, sha, source_image)
    manifest = manual_manifest(version, manuals_dir)
    manifest_state = _ensure_blob(clients, manual_manifest_name(version, revision), manifest,
                                  rules_sha256(manifest), source_image)
    result = index_manual(clients, index, embedder, version, manuals_dir=manuals_dir, rulesets_dir=rulesets_dir)
    return result | {"blob": blob, "manifest": manifest_state}


def index_manual(clients: RulesClients, index: ManualIndex, embedder: Embedder, version: str, *,
                 manuals_dir: Path = MANUALS_DIR, rulesets_dir: Path = RULESETS_DIR) -> dict:
    revision, sha = _record(version, manuals_dir)
    name = manual_blob_name(version, revision)
    stored = clients.get_blob(name)
    if stored is None:
        raise PublishError(f"{name} is not published")
    actual = rules_sha256(stored[0])
    if actual != sha:
        raise PublishError(f"{name} sha256 {actual} does not match published.json ({sha})")
    passages = _parse_checked(version, stored[0], rulesets_dir)
    vectors = embedder.embed([f"{p.title}\n{p.content}" for p in passages])
    docs = index_documents(passages, revision=revision, sha256=sha, vectors=vectors)
    index.ensure()
    index.upload(docs)
    stale = sorted(index.documents(version).keys() - {doc["id"] for doc in docs})
    if stale:
        index.delete(stale)
    return {"version": version, "revision": revision, "sha256": sha, "blob": name, "documents": len(docs),
            "deleted": stale}


def manual_status(clients: RulesClients, index: ManualIndex, *, manuals_dir: Path = MANUALS_DIR,
                  rulesets_dir: Path = RULESETS_DIR) -> tuple[dict, list[dict]]:
    state: dict[str, dict] = {}
    drift: list[dict] = []
    for version in sorted(manual_published(manuals_dir)):
        revision, sha = _record(version, manuals_dir)
        stored = clients.get_blob(manual_blob_name(version, revision))
        blob_sha = rules_sha256(stored[0]) if stored else None
        documents = index.documents(version)
        expected = len(SECTIONS) * len(_codes(version, rulesets_dir))
        state[version] = {"revision": revision, "sha256": sha, "blob_sha256": blob_sha,
                          "documents": len(documents), "expected_documents": expected}
        found = {"kind": "manual", "version": version}
        if blob_sha != sha:
            drift.append(found | {"issue": "blob", "published_sha": sha, "blob_sha": blob_sha})
        manifest = clients.get_blob(manual_manifest_name(version, revision))
        if manifest is None or manifest[0] != manual_manifest(version, manuals_dir):
            drift.append(found | {"issue": "manifest"})
        outdated = sorted(doc_id for doc_id, doc in documents.items()
                          if (doc["revision"], doc["sha256"]) != (revision, sha))
        if outdated:
            drift.append(found | {"issue": "index_revision", "ids": outdated})
        if len(documents) != expected:
            drift.append(found | {"issue": "document_count", "documents": len(documents), "expected": expected})
    return state, drift


def _index_definition(name: str) -> Any:
    from azure.search.documents.indexes.models import (
        HnswAlgorithmConfiguration,
        HnswParameters,
        SearchableField,
        SearchField,
        SearchFieldDataType,
        SearchIndex,
        SimpleField,
        VectorSearch,
        VectorSearchProfile,
    )

    text = SearchFieldDataType.String
    return SearchIndex(
        name=name,
        fields=[
            SimpleField(name="id", type=text, key=True),
            SimpleField(name="rules_version", type=text, filterable=True),
            SimpleField(name="code", type=text, filterable=True),
            SimpleField(name="section", type=text, filterable=True),
            SearchableField(name="title", analyzer_name="en.microsoft"),
            SearchableField(name="content", analyzer_name="en.microsoft"),
            SearchField(name="content_vector", type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                        searchable=True, vector_search_dimensions=EMBEDDING_DIMENSIONS,
                        vector_search_profile_name="manual-vector"),
            SimpleField(name="sha256", type=text),
            SimpleField(name="revision", type=SearchFieldDataType.Int32, filterable=True),
        ],
        vector_search=VectorSearch(
            algorithms=[HnswAlgorithmConfiguration(name="manual-hnsw", parameters=HnswParameters(metric="cosine"))],
            profiles=[VectorSearchProfile(name="manual-vector", algorithm_configuration_name="manual-hnsw")],
        ),
    )


class AzureManualIndex:
    def __init__(self, endpoint: str, name: str, credential: Any):
        from azure.core.exceptions import ResourceNotFoundError
        from azure.search.documents import SearchClient
        from azure.search.documents.indexes import SearchIndexClient

        self._not_found = ResourceNotFoundError
        self._name = name
        self._indexes = SearchIndexClient(endpoint, credential)
        self._search = SearchClient(endpoint, name, credential)

    def ensure(self) -> None:
        try:
            self._indexes.get_index(self._name)
        except self._not_found:
            self._indexes.create_or_update_index(_index_definition(self._name))

    def upload(self, docs: Sequence[dict]) -> None:
        self._check("upload", self._search.merge_or_upload_documents(documents=list(docs)))

    def documents(self, version: str) -> dict[str, dict]:
        try:
            hits = self._search.search(search_text="*", filter=f"rules_version eq '{version}'",
                                       select=["id", "revision", "sha256"], top=1000)
            return {hit["id"]: {"revision": hit["revision"], "sha256": hit["sha256"]} for hit in hits}
        except self._not_found:
            # 인덱스가 아직 없다.
            return {}

    def delete(self, ids: Sequence[str]) -> None:
        self._check("delete", self._search.delete_documents(documents=[{"id": doc_id} for doc_id in ids]))

    def _check(self, action: str, results: Sequence[Any]) -> None:
        # 문서별 실패는 예외 없이 결과에만 담긴다.
        failed = [result.key for result in results if not result.succeeded]
        if failed:
            raise PublishError(f"index {action} failed for {failed}")


def build_manual(environ: Mapping[str, str], credential: Any) -> tuple[ManualIndex, Embedder] | None:
    endpoint = environ.get("MANUAL_SEARCH_ENDPOINT")
    if not endpoint:
        return None
    embedding_endpoint = environ.get("EMBEDDING_ENDPOINT")
    deployment = environ.get("EMBEDDING_DEPLOYMENT")
    if not embedding_endpoint or not deployment:
        raise PublishError("EMBEDDING_ENDPOINT and EMBEDDING_DEPLOYMENT are required")
    embedder = Embedder(embedding_endpoint, deployment, lambda: credential.get_token(COGNITIVE_SCOPE).token,
                        client=httpx.Client(timeout=httpx.Timeout(EMBED_TIMEOUT_S, connect=CONNECT_TIMEOUT_S)))
    return AzureManualIndex(endpoint, environ.get("MANUAL_INDEX") or "policy-manual", credential), embedder
