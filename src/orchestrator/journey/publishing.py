"""번역 요청 발행(스펙 5.7). 변경 피드 대신 쓰기 성공 뒤 `pretranslate` 큐에 요청을 낸다.

`PublishingStore`는 문서 저장소를 감싼다. 번역 대상 컨테이너(`SOURCES`)에 쓰고 나면 문서를 다시 읽어 `_etag`를
얻고 `pt:<source>:<id>:<_etag>` 메시지를 보낸다. 발행 실패는 쓰기를 실패시키지 않는다. 유실된 요청은
`run_wake`가 최근 변경 문서를 같은 MessageId로 다시 보내 메운다(중복은 Service Bus가 버린다).
"""

import logging
from typing import Any

from agents.pretranslate import SOURCES, owner_of
from journey.activities import DocumentStore
from runtime.bus import BusSender, Envelope

log = logging.getLogger("journey.publishing")
PRETRANSLATE_QUEUE = "pretranslate"


def pretranslate_envelope(source: str, item_id: str, partition_key: str, etag: str) -> Envelope:
    return Envelope(
        PRETRANSLATE_QUEUE,
        {"source": source, "id": item_id, "pk": partition_key},
        f"pt:{source}:{item_id}:{etag}",
    )


class PublishingStore:
    def __init__(self, inner: DocumentStore, bus: BusSender) -> None:
        self._inner = inner
        self._bus = bus

    def __getattr__(self, name: str) -> Any:
        # 쓰기 외의 읽기·질의는 그대로 안쪽 저장소에 맡긴다.
        return getattr(self._inner, name)

    def upsert(self, container: str, document: dict[str, Any]) -> None:
        self._inner.upsert(container, document)
        self._publish(container, document)

    def create_if_absent(self, container: str, document: dict[str, Any]) -> None:
        self._inner.create_if_absent(container, document)
        self._publish(container, document)

    def replace(self, container: str, document: dict[str, Any], etag: str | None) -> bool:
        replaced = self._inner.replace(container, document, etag)
        if replaced:
            self._publish(container, document)
        return replaced

    def replace_batch(self, container: str, partition_key: str, documents: list[dict[str, Any]]) -> bool:
        replaced = self._inner.replace_batch(container, partition_key, documents)
        if replaced:
            for document in documents:
                self._publish(container, document)
        return replaced

    def _publish(self, container: str, document: dict[str, Any]) -> None:
        """쓰기 성공 뒤에만 부른다. 어떤 실패도 쓰기를 되돌리거나 실패시키지 않는다(예외 종류만 남긴다)."""
        if container not in SOURCES:
            return
        try:
            partition_key = owner_of(container, document)
            if not partition_key:
                return
            stored = self._inner.read(container, document["id"], partition_key)
            if not stored or not stored.get("_etag"):
                return
            self._bus.send(pretranslate_envelope(container, document["id"], partition_key, stored["_etag"]))
        except Exception as e:  # noqa: BLE001 - 유실분은 job-wake가 다시 보낸다
            log.warning("pretranslate 발행 실패 source=%s reason=%s", container, type(e).__name__)
