"""동봉 규칙셋·해설 게시·상태 Job 작업(`OPS_TASK=rules-publish|rules-manual|rules-index|rules-status`).

이미지에 동봉된 YAML과 해설만 Blob(WORM)·App Configuration·AI Search에 게시한다. 임의 내용을 받는 입력은 없다.
"""

import json
import re
import traceback
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from policy.rules import RULESETS_DIR, parse_rules, rules_sha256
from policy.store import CLIENT_OPTIONS, POINTER_KEY, RULESET_KEY

RESULT_PREFIX = "RULESRESULT "
_VERSION_RE = re.compile(r"usd-v\d+")
_PRODUCT_RE = re.compile(r"[A-Za-z0-9._-]+")
_POINTER_PREFIX = POINTER_KEY.format("")
_RULESET_PREFIX = RULESET_KEY.format("")


class PublishError(Exception):
    """게시를 중단해야 하는 오류. 메시지는 그대로 결과에 실린다."""


class RulesClients(Protocol):
    def get_blob(self, name: str) -> tuple[bytes, dict] | None: ...

    def put_blob_if_absent(self, name: str, data: bytes, metadata: dict) -> bool:
        """`If-None-Match: *`로 올린다. 이미 있으면 False."""

    def list_blobs(self) -> list[str]: ...

    def immutability(self) -> dict: ...

    def get_key(self, key: str) -> dict | None: ...

    def set_key(self, key: str, value: dict) -> None: ...

    def list_keys(self, prefix: str) -> dict[str, dict]: ...


def _published(rulesets_dir: Path) -> dict[str, str]:
    return json.loads((rulesets_dir / "published.json").read_text(encoding="utf-8"))


def _read_image_rules(version: str, rulesets_dir: Path) -> tuple[bytes, str]:
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        raise PublishError(f"invalid ruleset version: {version!r}")
    path = rulesets_dir / f"{version}.yaml"
    if not path.is_file():
        raise PublishError(f"{version}.yaml is not bundled in this image")
    raw = path.read_bytes()
    try:
        rules = parse_rules(raw)
    except Exception as e:
        raise PublishError(f"{version}.yaml failed validation: {type(e).__name__}") from e
    if rules.version != version:
        raise PublishError(f"{version}.yaml declares version {rules.version}")
    sha = rules_sha256(raw)
    expected = _published(rulesets_dir).get(version)
    if sha != expected:
        raise PublishError(f"{version}.yaml sha256 {sha} does not match published.json ({expected})")
    return raw, sha


def _ensure_blob(clients: RulesClients, name: str, raw: bytes, sha: str, source_image: str) -> str:
    existing = clients.get_blob(name)
    if existing is None:
        if clients.put_blob_if_absent(name, raw, {"sha256": sha, "source_image": source_image}):
            return "uploaded"
        # 읽은 뒤 다른 게시가 먼저 올렸다. 그 내용을 다시 읽어 비교한다.
        existing = clients.get_blob(name)
        if existing is None:
            raise PublishError(f"{name} upload was rejected but the blob cannot be read")
    actual = rules_sha256(existing[0])
    if actual != sha:
        raise PublishError(f"{name} already exists with different content (sha256 {actual})")
    return "exists"


def publish(clients: RulesClients, version: str, current_product: str | None, *, source_image: str,
            now: datetime, rulesets_dir: Path = RULESETS_DIR) -> dict:
    if current_product is not None and not _PRODUCT_RE.fullmatch(current_product):
        raise PublishError(f"invalid product version: {current_product!r}")
    raw, sha = _read_image_rules(version, rulesets_dir)
    blob = _ensure_blob(clients, f"{version}.yaml", raw, sha, source_image)

    key = RULESET_KEY.format(version)
    entry = clients.get_key(key)
    if entry is None:
        clients.set_key(key, {"sha256": sha, "published_at": now.astimezone(UTC).isoformat(),
                              "source_image": source_image})
        catalog = "written"
    elif entry.get("sha256") != sha:
        raise PublishError(f"catalog {key} already exists with sha256 {entry.get('sha256')}")
    else:
        catalog = "exists"

    pointer = None
    if current_product:
        pointer_key = POINTER_KEY.format(current_product)
        previous = clients.get_key(pointer_key)
        clients.set_key(pointer_key, {"rules_version": version, "sha256": sha})
        pointer = {"product": current_product,
                   "previous": previous.get("rules_version") if previous else None,
                   "rules_version": version}
    return {"version": version, "sha256": sha, "blob": blob, "catalog": catalog, "pointer": pointer}


def status(clients: RulesClients, *, rulesets_dir: Path = RULESETS_DIR) -> dict:
    pointers = {k.removeprefix(_POINTER_PREFIX): v for k, v in sorted(clients.list_keys(_POINTER_PREFIX).items())}
    catalog_entries = clients.list_keys(_RULESET_PREFIX)
    catalog = {k.removeprefix(_RULESET_PREFIX): v.get("sha256") for k, v in sorted(catalog_entries.items())}
    drift = [
        {"version": version, "image_sha": image_sha, "catalog_sha": catalog[version]}
        for version, image_sha in sorted(_published(rulesets_dir).items())
        if version in catalog and catalog[version] != image_sha
    ]
    return {"pointers": pointers, "catalog": catalog, "blobs": clients.list_blobs(),
            "immutability": clients.immutability(), "drift": drift}


class AzureRulesClients:
    """실제 Blob 컨테이너와 App Configuration. 읽기 쪽 `AzureSource`와 같은 키·블롭 이름을 쓴다."""

    def __init__(self, appconfig_endpoint: str, container_url: str, credential: Any):
        from azure.appconfiguration import AzureAppConfigurationClient
        from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
        from azure.storage.blob import ContainerClient

        self._not_found = ResourceNotFoundError
        self._exists = ResourceExistsError
        self._appconfig = AzureAppConfigurationClient(base_url=appconfig_endpoint, credential=credential,
                                                      **CLIENT_OPTIONS)
        self._container = ContainerClient.from_container_url(container_url, credential=credential, **CLIENT_OPTIONS)

    def get_blob(self, name: str) -> tuple[bytes, dict] | None:
        try:
            downloader = self._container.download_blob(name)
            return downloader.readall(), dict(downloader.properties.metadata or {})
        except self._not_found:
            return None

    def put_blob_if_absent(self, name: str, data: bytes, metadata: dict) -> bool:
        try:
            self._container.upload_blob(name, data, metadata=metadata, overwrite=False)
        except self._exists:
            return False
        return True

    def list_blobs(self) -> list[str]:
        return sorted(b.name for b in self._container.list_blobs())

    def immutability(self) -> dict:
        props = self._container.get_container_properties()
        return {
            "has_immutability_policy": bool(props.has_immutability_policy),
            "has_legal_hold": bool(props.has_legal_hold),
            "immutable_storage_with_versioning_enabled": bool(props.immutable_storage_with_versioning_enabled),
        }

    def get_key(self, key: str) -> dict | None:
        try:
            setting = self._appconfig.get_configuration_setting(key=key)
        except self._not_found:
            return None
        return json.loads(setting.value)

    def set_key(self, key: str, value: dict) -> None:
        from azure.appconfiguration import ConfigurationSetting

        self._appconfig.set_configuration_setting(
            ConfigurationSetting(key=key, value=json.dumps(value), content_type="application/json"))

    def list_keys(self, prefix: str) -> dict[str, dict]:
        settings = self._appconfig.list_configuration_settings(key_filter=f"{prefix}*")
        return {s.key: json.loads(s.value) for s in settings}


def build_clients(environ: Mapping[str, str]) -> RulesClients:
    from azure.identity import ManagedIdentityCredential

    endpoint = environ.get("RULES_APPCONFIG_ENDPOINT") or ""
    container = environ.get("RULES_BLOB_CONTAINER_URL") or ""
    if not endpoint or not container:
        raise PublishError("RULES_APPCONFIG_ENDPOINT and RULES_BLOB_CONTAINER_URL are required")
    credential = ManagedIdentityCredential(client_id=environ.get("AZURE_CLIENT_ID"))
    return AzureRulesClients(endpoint, container, credential)


def main_rules(environ: Mapping[str, str]) -> int:
    from azure.identity import ManagedIdentityCredential

    from opsjob import manual_index  # manual_index가 이 모듈을 import하므로 여기서 불러온다.

    task = environ.get("OPS_TASK")

    def build_indexer():
        # 해설 설정이 빠져도 규칙 작업은 돌아야 하므로 해설을 쓰는 자리에서만 만든다.
        return manual_index.build_manual(
            environ, ManagedIdentityCredential(client_id=environ.get("AZURE_CLIENT_ID")))

    try:
        clients = build_clients(environ)
        version = environ.get("RULES_VERSION") or ""
        source_image = environ.get("RULES_SOURCE_IMAGE") or "unknown"
        if task == "rules-publish":
            result = publish(clients, version, environ.get("RULES_CURRENT_PRODUCT") or None,
                             source_image=source_image, now=datetime.now(UTC))
            result["manual"] = "skipped"
            try:
                manual = build_indexer()
                if manual is not None:
                    result["manual"] = manual_index.publish_manual(
                        clients, *manual, version, source_image=source_image)
            except Exception as e:
                # 규칙은 이미 게시됐으므로 바뀐 내용(이전 포인터 포함)을 잃지 않게 결과에 남긴다.
                traceback.print_exc()
                result["manual"] = "failed"
                result["error"] = (
                    f"rules {version} were published but the manual step failed: {type(e).__name__}: {e} "
                    f"(blob={result['blob']}, catalog={result['catalog']}, "
                    f"pointer={json.dumps(result['pointer'])})")
        elif task == "rules-status":
            result = status(clients)
            result["manual"] = None
            try:
                manual = build_indexer()
                if manual is not None:
                    result["manual"], extra = manual_index.manual_status(clients, manual[0])
                    result["drift"] += extra
            except Exception as e:
                # 검색·임베딩 장애가 규칙 포인터·카탈로그 진단까지 가리지 않게 한다.
                traceback.print_exc()
                result["manual"] = {"error": f"{type(e).__name__}: {e}"}
        elif task in ("rules-manual", "rules-index"):
            manual = build_indexer()
            if manual is None:
                raise PublishError(f"MANUAL_SEARCH_ENDPOINT is required for {task}")
            if task == "rules-manual":
                result = manual_index.publish_manual(clients, *manual, version, source_image=source_image)
            else:
                result = manual_index.index_manual(clients, *manual, version)
        else:
            raise PublishError(f"unknown rules task: {task!r}")
    except PublishError as e:
        print(RESULT_PREFIX + json.dumps({"error": str(e)}))
        return 1
    print(RESULT_PREFIX + json.dumps(result))
    return 1 if "error" in result else 0
