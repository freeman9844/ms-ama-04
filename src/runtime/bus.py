import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol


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
    def __init__(self, fqdn: str, credential: Any) -> None:
        from azure.servicebus import ServiceBusClient

        self._client = ServiceBusClient(fqdn, credential)
        self._senders: dict[str, Any] = {}

    def send(self, envelope: Envelope) -> None:
        from azure.servicebus import ServiceBusMessage

        sender = self._senders.get(envelope.queue)
        if sender is None:
            sender = self._senders[envelope.queue] = self._client.get_queue_sender(envelope.queue)
        message = ServiceBusMessage(
            json.dumps(envelope.body, ensure_ascii=False),
            message_id=envelope.message_id,
            content_type="application/json",
            session_id=envelope.session_id,
        )
        if envelope.not_before is not None:
            message.scheduled_enqueue_time_utc = envelope.not_before
        sender.send_messages(message)


def is_bus_enabled(env: Mapping[str, str]) -> bool:
    return env.get("SERVICEBUS_ENABLED", "").lower() == "true" and bool(env.get("SERVICEBUS_FQDN"))
