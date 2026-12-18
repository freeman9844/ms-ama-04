import json
import logging
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

log = logging.getLogger("runtime.bus")


@dataclass(frozen=True)
class Envelope:
    queue: str
    body: dict[str, Any]
    message_id: str
    session_id: str | None = None
    not_before: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        """outbox 저장용 JSON 직렬화 가능 형태. not_before는 ISO 문자열이다."""
        return {
            "queue": self.queue,
            "body": self.body,
            "message_id": self.message_id,
            "session_id": self.session_id,
            "not_before": self.not_before.isoformat() if self.not_before else None,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Envelope":
        not_before = data.get("not_before")
        return cls(
            queue=data["queue"],
            body=data["body"],
            message_id=data["message_id"],
            session_id=data.get("session_id"),
            not_before=datetime.fromisoformat(not_before) if not_before else None,
        )


class BusSender(Protocol):
    def send(self, envelope: Envelope) -> None: ...


class ServiceBusSender(BusSender):
    """큐별 SDK sender를 캐시한다. SDK sender는 스레드 안전하지 않아 워커 스레드들이 큐별 잠금으로 나눠 쓴다."""

    def __init__(self, fqdn: str, credential: Any) -> None:
        from azure.servicebus import ServiceBusClient

        self._client = ServiceBusClient(fqdn, credential)
        self._senders: dict[str, Any] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()

    def send(self, envelope: Envelope) -> None:
        from azure.servicebus import ServiceBusMessage

        with self._lock:
            sender = self._senders.get(envelope.queue)
            if sender is None:
                sender = self._senders[envelope.queue] = self._client.get_queue_sender(envelope.queue)
                self._locks[envelope.queue] = threading.Lock()
            lock = self._locks[envelope.queue]
        message = ServiceBusMessage(
            json.dumps(envelope.body, ensure_ascii=False),
            message_id=envelope.message_id,
            content_type="application/json",
            session_id=envelope.session_id,
        )
        if envelope.not_before is not None:
            message.scheduled_enqueue_time_utc = _as_utc(envelope.not_before)
        with lock:
            sender.send_messages(message)

    def close(self) -> None:
        """큐별 sender와 클라이언트를 닫는다. 하나가 실패해도 나머지를 닫는다."""
        with self._lock:
            senders, self._senders, self._locks = list(self._senders.values()), {}, {}
        for sender in senders:
            try:
                sender.close()
            except Exception as e:  # noqa: BLE001 - 종료 중 실패는 종류만 남긴다
                log.warning("Service Bus sender 닫기 실패 reason=%s", type(e).__name__)
        self._client.close()


def _as_utc(value: datetime) -> datetime:
    """SDK는 naive 시각을 UTC로 읽는다. 시간대 없는 값은 뜻이 모호하니 거부하고, 있는 값은 UTC로 바꾼다."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("not_before는 시간대가 있어야 한다")
    return value.astimezone(UTC)


def is_bus_enabled(env: Mapping[str, str]) -> bool:
    return env.get("SERVICEBUS_ENABLED", "").lower() == "true" and bool(env.get("SERVICEBUS_FQDN"))
