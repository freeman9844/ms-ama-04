"""규칙 저장소: 동봉 파일 또는 App Configuration 포인터 + Blob(WORM) 규칙셋.

게시된 버전은 바뀌지 않으므로 한 번 검증해 읽은 규칙셋은 만료 없이 캐시한다.
상품 버전 → 현행 규정 포인터만 `refresh_s`마다 다시 읽고, 실패하면 마지막 정상 포인터를 쓴다.
"""

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal, Protocol

from policy import rules as _rules
from policy.rules import UsdRuleSet, is_usd_rules, parse_rules, rules_sha256

log = logging.getLogger("policy.rules")


class RulesUnavailable(RuntimeError):
    """규칙 저장소를 읽지 못했고 쓸 수 있는 마지막 정상값도 없다."""


class RulesIntegrityError(RuntimeError):
    """규칙 본문 해시가 카탈로그(게시 기록)의 sha256과 다르다."""


@dataclass(frozen=True)
class Pointer:
    rules_version: str
    sha256: str | None


class RuleSource(Protocol):
    name: Literal["bundled", "azure"]

    def pointer(self, product_version: str) -> Pointer | None: ...

    def catalog_sha(self, version: str) -> str | None: ...

    def fetch(self, version: str) -> bytes | None: ...


class BundledSource:
    """이미지에 동봉된 규칙. 포인터는 `USD_CURRENT_RULES`, 카탈로그는 `published.json`."""

    name: Literal["bundled"] = "bundled"

    def pointer(self, product_version: str) -> Pointer | None:
        # 호출 때마다 읽어 테스트의 monkeypatch가 그대로 먹게 한다.
        version = _rules.USD_CURRENT_RULES.get(product_version)
        # USD 규정이 아닌 값에 매핑된 상품은 현행 USD 규정이 없는 상품이다(기존 ValueError 의미).
        return Pointer(version, None) if is_usd_rules(version) else None

    def catalog_sha(self, version: str) -> str | None:
        return _rules.published_hashes().get(version)

    def fetch(self, version: str) -> bytes | None:
        path = _rules.RULESETS_DIR / f"{version}.yaml"
        return path.read_bytes() if path.is_file() else None


POINTER_KEY = "policy:current:{}"
RULESET_KEY = "policy:ruleset:{}"


class AzureSource:
    """App Configuration(포인터·카탈로그)과 Blob 컨테이너(`<version>.yaml`)."""

    name: Literal["azure"] = "azure"

    def __init__(self, appconfig_endpoint: str, container_url: str, credential: Any):
        # 동봉 모드 이미지에는 이 패키지들이 없을 수 있어 여기서 import한다.
        from azure.appconfiguration import AzureAppConfigurationClient
        from azure.core.exceptions import ResourceNotFoundError
        from azure.storage.blob import ContainerClient

        self._not_found = ResourceNotFoundError
        self._appconfig = AzureAppConfigurationClient(base_url=appconfig_endpoint, credential=credential)
        self._container = ContainerClient.from_container_url(container_url, credential=credential)

    def _setting(self, key: str) -> str | None:
        try:
            setting = self._appconfig.get_configuration_setting(key=key)
        except self._not_found:
            return None
        return setting.value

    def pointer(self, product_version: str) -> Pointer | None:
        raw = self._setting(POINTER_KEY.format(product_version))
        if raw is None:
            return None
        value = json.loads(raw)
        version, sha = (value.get("rules_version"), value.get("sha256")) if isinstance(value, dict) else (None, None)
        if not isinstance(version, str) or not (sha is None or isinstance(sha, str)):
            raise ValueError(f"malformed pointer for {product_version}")
        return Pointer(version, sha)

    def catalog_sha(self, version: str) -> str | None:
        raw = self._setting(RULESET_KEY.format(version))
        try:
            value = json.loads(raw) if raw is not None else None
        except ValueError:
            return None
        sha = value.get("sha256") if isinstance(value, dict) else None
        return sha if isinstance(sha, str) else None

    def fetch(self, version: str) -> bytes | None:
        try:
            return self._container.download_blob(f"{version}.yaml").readall()
        except self._not_found:
            return None


@dataclass
class _Current:
    pointer: Pointer | None = None
    checked_at: float | None = None
    stale: bool = False


class RuleStore:
    def __init__(self, source: RuleSource, *, refresh_s: float = 60, clock: Callable[[], float] = time.monotonic):
        self.source = source
        self.refresh_s = refresh_s
        self._clock = clock
        self._lock = threading.Lock()
        self._loaded: dict[str, tuple[UsdRuleSet, str]] = {}
        self._current: dict[str, _Current] = {}

    def status(self) -> dict:
        with self._lock:
            return {"source": self.source.name, "stale": any(c.stale for c in self._current.values())}

    def for_version(self, version: object) -> UsdRuleSet | None:
        """규정 버전의 규칙. 모르는 버전·형식 오류·무결성 불일치면 None, 저장소 통신 실패면 RulesUnavailable."""
        with self._lock:
            loaded = self._load(version)
        return loaded[0] if loaded else None

    def current(self, product_version: str) -> UsdRuleSet:
        """상품 버전의 현행 규칙. 모르는 상품이면 ValueError, 한 번도 못 읽었으면 RulesUnavailable."""
        with self._lock:
            # 성공한 상품만 남겨, 모르는 상품 버전 요청이 상태를 늘리지 않게 한다.
            entry = self._current.get(product_version) or _Current()
            now = self._clock()
            if entry.pointer is None or entry.checked_at is None or now - entry.checked_at >= self.refresh_s:
                self._refresh(product_version, entry, now)
                self._current[product_version] = entry
            return self._loaded[entry.pointer.rules_version][0]

    def _load(self, version: object) -> tuple[UsdRuleSet, str] | None:
        if not is_usd_rules(version):
            return None
        if version in self._loaded:
            return self._loaded[version]
        try:
            expected = self.source.catalog_sha(version)
            body = self.source.fetch(version) if expected else None
        except Exception as e:
            raise RulesUnavailable(f"rules store read failed for {version}: {type(e).__name__}") from e
        if not expected or body is None:
            return None
        actual = rules_sha256(body)
        if actual != expected:
            err = RulesIntegrityError(f"{version}: sha256 {actual} != catalog {expected}")
            log.warning("rules integrity check failed: %s", err, extra={"rules_version": version, "sha256": actual})
            return None
        try:
            rules = parse_rules(body)
        except Exception as e:
            log.warning("rules %s failed validation: %s", version, type(e).__name__, extra={"rules_version": version})
            return None
        if rules.version != version:
            log.warning("rules %s declares version %s", version, rules.version, extra={"rules_version": version})
            return None
        self._loaded[version] = (rules, actual)
        return self._loaded[version]

    def _refresh(self, product_version: str, entry: _Current, now: float) -> None:
        previous = entry.pointer
        pointer = None
        try:
            pointer = self.source.pointer(product_version)
            if pointer is None:
                reason = "pointer missing"
            else:
                loaded = self._load(pointer.rules_version)
                if loaded is None:
                    reason = f"{pointer.rules_version} could not be loaded"
                elif pointer.sha256 is not None and pointer.sha256 != loaded[1]:
                    reason = f"{pointer.rules_version} pointer sha256 does not match catalog"
                else:
                    reason = None
        except Exception as e:
            reason = f"pointer read failed: {type(e).__name__}"
        if reason is None:
            entry.pointer, entry.checked_at, entry.stale = pointer, now, False
            if previous != pointer:
                log.info(
                    "rules pointer %s -> %s (previous %s)", product_version, pointer.rules_version,
                    previous.rules_version if previous else None,
                    extra={"product_version": product_version, "rules_version": pointer.rules_version,
                           "sha256": self._loaded[pointer.rules_version][1],
                           "previous": previous.rules_version if previous else None},
                )
            return
        if previous is None:
            if reason == "pointer missing":
                raise ValueError(f"no current USD ruleset for product_version: {product_version}")
            raise RulesUnavailable(f"no rules for {product_version}: {reason}")
        entry.checked_at, entry.stale = now, True
        log.warning("rules refresh failed for %s, keeping %s: %s", product_version, previous.rules_version, reason,
                    extra={"product_version": product_version, "rules_version": previous.rules_version})


def _credential(client_id: str | None) -> Any:
    from azure.identity import ManagedIdentityCredential

    return ManagedIdentityCredential(client_id=client_id)


def store_from_env(environ: Mapping[str, str]) -> RuleStore:
    """두 엔드포인트가 다 있으면 Azure, 다 없으면 동봉. 하나만 있으면 설정 실수라 ValueError."""
    endpoint = environ.get("RULES_APPCONFIG_ENDPOINT") or ""
    container = environ.get("RULES_BLOB_CONTAINER_URL") or ""
    refresh_s = float(environ.get("RULES_REFRESH_S") or 60)
    if bool(endpoint) != bool(container):
        raise ValueError("RULES_APPCONFIG_ENDPOINT and RULES_BLOB_CONTAINER_URL must be set together")
    if not endpoint:
        return RuleStore(BundledSource(), refresh_s=refresh_s)
    source = AzureSource(endpoint, container, _credential(environ.get("AZURE_CLIENT_ID")))
    return RuleStore(source, refresh_s=refresh_s)


@cache
def default_store() -> RuleStore:
    return store_from_env(os.environ)


def reset_default_store() -> None:
    default_store.cache_clear()
