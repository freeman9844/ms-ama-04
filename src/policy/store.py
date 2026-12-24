"""규칙 저장소: 동봉 파일 또는 App Configuration 포인터 + Blob(WORM) 규칙셋.

게시된 버전은 바뀌지 않으므로 한 번 검증해 읽은 규칙셋은 만료 없이 캐시한다.
상품 버전 → 현행 규정 포인터만 `refresh_s`마다 다시 읽는다. 통신 실패면 마지막 정상 포인터를 마지막 정상 확인 뒤
`max_stale_s`(기본 15분)까지만 쓰고, 무결성 오류(해시 불일치)는 이전 값으로 돌아가지 않고 바로 실패한다.
"""

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal, NoReturn, Protocol

from policy import rules as _rules
from policy.rules import UsdRuleSet, is_usd_rules, parse_rules, rules_sha256

log = logging.getLogger("policy.rules")


class RulesUnavailable(RuntimeError):
    """규칙 저장소를 읽지 못했고 쓸 수 있는 마지막 정상값도 없다."""


class RulesIntegrityError(RulesUnavailable):
    """규칙 본문 해시나 포인터의 sha256이 카탈로그(게시 기록)와 다르다. 이전 정상값으로 돌아가지 않는다."""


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
# 사설 엔드포인트가 응답 없이 막혀도 한 번의 갱신이 수 분씩 걸리지 않게 SDK 기본값(긴 대기·여러 번 재시도)을 줄인다.
CLIENT_OPTIONS = {"connection_timeout": 3, "read_timeout": 5, "retry_total": 1}


class AzureSource:
    """App Configuration(포인터·카탈로그)과 Blob 컨테이너(`<version>.yaml`)."""

    name: Literal["azure"] = "azure"

    def __init__(self, appconfig_endpoint: str, container_url: str, credential: Any):
        # 동봉 모드 이미지에는 이 패키지들이 없을 수 있어 여기서 import한다.
        from azure.appconfiguration import AzureAppConfigurationClient
        from azure.core.exceptions import ResourceNotFoundError
        from azure.storage.blob import ContainerClient

        self._not_found = ResourceNotFoundError
        self._appconfig = AzureAppConfigurationClient(base_url=appconfig_endpoint, credential=credential,
                                                      **CLIENT_OPTIONS)
        self._container = ContainerClient.from_container_url(container_url, credential=credential, **CLIENT_OPTIONS)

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


@dataclass(frozen=True)
class _Current:
    pointer: Pointer
    rules: UsdRuleSet
    checked_at: float
    ok_at: float
    stale: bool = False


class RuleStore:
    """원격 읽기는 잠금 밖에서 한다. 정상 포인터가 있으면 상품마다 갱신 하나만 돌고 나머지는 캐시를 쓴다."""

    def __init__(self, source: RuleSource, *, refresh_s: float = 60, max_stale_s: float = 900,
                 clock: Callable[[], float] = time.monotonic):
        self.source = source
        self.refresh_s = refresh_s
        self.max_stale_s = max_stale_s
        self._clock = clock
        self._lock = threading.Lock()
        self._loaded: dict[str, tuple[UsdRuleSet, str]] = {}
        # 성공한 상품만 남겨, 모르는 상품 버전 요청이 상태를 늘리지 않게 한다.
        self._current: dict[str, _Current] = {}
        self._refreshing: set[str] = set()

    def status(self) -> dict:
        with self._lock:
            return {"source": self.source.name, "stale": any(c.stale for c in self._current.values())}

    def for_version(self, version: object) -> UsdRuleSet | None:
        """규정 버전의 규칙. 모르는 버전·형식 오류면 None, 무결성 불일치면 RulesIntegrityError,
        저장소 통신 실패면 RulesUnavailable."""
        loaded = self._load(version)
        return loaded[0] if loaded else None

    def sha256_of(self, version: str) -> str | None:
        """이미 검증해 읽은 규정 버전의 sha256. 아직 읽지 않았으면 None."""
        with self._lock:
            loaded = self._loaded.get(version)
        return loaded[1] if loaded else None

    def current(self, product_version: str) -> UsdRuleSet:
        """상품 버전의 현행 규칙. 모르는 상품이면 ValueError, 무결성 오류면 RulesIntegrityError,
        한 번도 못 읽었거나 마지막 정상 확인 뒤 max_stale_s가 지났으면 RulesUnavailable."""
        with self._lock:
            entry = self._current.get(product_version)
            now = self._clock()
            if entry is not None:
                expired = entry.stale and now - entry.ok_at > self.max_stale_s
                if product_version in self._refreshing:
                    if expired:
                        raise RulesUnavailable(f"rules for {product_version} are stale beyond {self.max_stale_s}s")
                    return entry.rules
                if now - entry.checked_at < self.refresh_s and not expired:
                    return entry.rules
                self._refreshing.add(product_version)
        try:
            try:
                pointer, loaded, reason = self._read_pointer(product_version)
            except RulesIntegrityError:
                with self._lock:
                    self._current.pop(product_version, None)
                raise
            with self._lock:
                return self._apply(product_version, now, pointer, loaded, reason)
        finally:
            if entry is not None:
                with self._lock:
                    self._refreshing.discard(product_version)

    def _load(self, version: object) -> tuple[UsdRuleSet, str] | None:
        if not is_usd_rules(version):
            return None
        with self._lock:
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
            _integrity_failed(version, expected, actual)
        try:
            rules = parse_rules(body)
        except Exception as e:
            log.warning("rules %s failed validation: %s", version, type(e).__name__, extra={"rules_version": version})
            return None
        if rules.version != version:
            log.warning("rules %s declares version %s", version, rules.version, extra={"rules_version": version})
            return None
        with self._lock:
            # 동시에 같은 버전을 읽었으면 먼저 들어간 값을 쓴다(게시 버전은 불변이라 내용이 같다).
            return self._loaded.setdefault(version, (rules, actual))

    def _read_pointer(self, product_version: str) -> tuple[Pointer | None, tuple[UsdRuleSet, str] | None, str | None]:
        """잠금 밖에서 포인터와 규칙을 읽는다. (포인터, 로드 결과, 실패 사유|None)."""
        try:
            pointer = self.source.pointer(product_version)
            if pointer is None:
                return None, None, "pointer missing"
            loaded = self._load(pointer.rules_version)
        except RulesIntegrityError:
            raise
        except Exception as e:
            return None, None, f"pointer read failed: {type(e).__name__}"
        if loaded is None:
            return pointer, None, f"{pointer.rules_version} could not be loaded"
        if pointer.sha256 is not None and pointer.sha256 != loaded[1]:
            _integrity_failed(pointer.rules_version, loaded[1], pointer.sha256)
        return pointer, loaded, None

    def _apply(self, product_version: str, now: float, pointer: Pointer | None,
               loaded: tuple[UsdRuleSet, str] | None, reason: str | None) -> UsdRuleSet:
        """잠금 안에서 읽은 결과를 반영하고 쓸 규칙을 돌려준다."""
        previous = self._current.get(product_version)
        if reason is None:
            self._current[product_version] = _Current(pointer, loaded[0], now, now)
            if previous is None or previous.pointer != pointer:
                prev = previous.pointer.rules_version if previous else None
                log.info(
                    "rules pointer %s -> %s (previous %s)", product_version, pointer.rules_version, prev,
                    extra={"product_version": product_version, "rules_version": pointer.rules_version,
                           "sha256": loaded[1], "previous": prev},
                )
            return loaded[0]
        if previous is None:
            if reason == "pointer missing":
                raise ValueError(f"no current USD ruleset for product_version: {product_version}")
            raise RulesUnavailable(f"no rules for {product_version}: {reason}")
        if now - previous.ok_at > self.max_stale_s:
            del self._current[product_version]
            log.error("rules stale beyond %ss for %s: %s", self.max_stale_s, product_version, reason,
                      extra={"product_version": product_version, "rules_version": previous.pointer.rules_version})
            raise RulesUnavailable(f"rules for {product_version} are stale beyond {self.max_stale_s}s: {reason}")
        self._current[product_version] = _Current(previous.pointer, previous.rules, now, previous.ok_at, stale=True)
        log.warning("rules refresh failed for %s, keeping %s: %s", product_version, previous.pointer.rules_version,
                    reason, extra={"product_version": product_version, "rules_version": previous.pointer.rules_version})
        return previous.rules


def _integrity_failed(version: str, expected: str, actual: str) -> NoReturn:
    log.error("rules_integrity_failed", extra={"rules_version": version, "expected": expected, "actual": actual})
    raise RulesIntegrityError(f"{version}: sha256 {actual} != catalog {expected}")


def _credential(client_id: str | None) -> Any:
    from azure.identity import ManagedIdentityCredential

    return ManagedIdentityCredential(client_id=client_id)


def store_from_env(environ: Mapping[str, str]) -> RuleStore:
    """두 엔드포인트가 다 있으면 Azure, 다 없으면 동봉. 하나만 있으면 설정 실수라 ValueError."""
    endpoint = environ.get("RULES_APPCONFIG_ENDPOINT") or ""
    container = environ.get("RULES_BLOB_CONTAINER_URL") or ""
    timing = {"refresh_s": float(environ.get("RULES_REFRESH_S") or 60),
              "max_stale_s": float(environ.get("RULES_MAX_STALE_S") or 900)}
    if bool(endpoint) != bool(container):
        raise ValueError("RULES_APPCONFIG_ENDPOINT and RULES_BLOB_CONTAINER_URL must be set together")
    if not endpoint:
        return RuleStore(BundledSource(), **timing)
    source = AzureSource(endpoint, container, _credential(environ.get("AZURE_CLIENT_ID")))
    return RuleStore(source, **timing)


@cache
def default_store() -> RuleStore:
    return store_from_env(os.environ)


def reset_default_store() -> None:
    default_store.cache_clear()
