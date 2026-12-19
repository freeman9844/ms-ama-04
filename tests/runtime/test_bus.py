import json
from datetime import UTC, datetime, timedelta, timezone

import azure.servicebus
import pytest
from runtime.bus import Envelope, ServiceBusSender, is_bus_enabled

from tests.runtime.fakes import FakeBus

NOT_BEFORE = datetime(2026, 12, 18, 9, 30, tzinfo=UTC)


class FakeSdkSender:
    def __init__(self, fail_close: bool = False) -> None:
        self.messages: list = []
        self.closed = False
        self.fail_close = fail_close

    def send_messages(self, message) -> None:
        self.messages.append(message)

    def close(self) -> None:
        self.closed = True
        if self.fail_close:
            raise RuntimeError("link detached")


class FakeClient:
    def __init__(self, fqdn, credential) -> None:
        self.fqdn = fqdn
        self.senders: dict[str, FakeSdkSender] = {}
        self.closed = False

    def get_queue_sender(self, queue_name: str) -> FakeSdkSender:
        return self.senders.setdefault(queue_name, FakeSdkSender(fail_close=queue_name == "broken"))

    def close(self) -> None:
        self.closed = True


def test_envelope_round_trips_through_outbox_dict():
    envelope = Envelope(
        queue="journey",
        body={"type": "x", "메모": "한글"},
        message_id="m-1",
        session_id="s-1",
        not_before=NOT_BEFORE,
    )

    data = envelope.to_dict()

    assert data["not_before"] == NOT_BEFORE.isoformat()
    json.dumps(data)
    assert Envelope.from_dict(data) == envelope
    plain = Envelope(queue="q", body={}, message_id="m-2")
    assert Envelope.from_dict(plain.to_dict()) == plain


def test_service_bus_sender_sets_ids_and_schedule(monkeypatch):
    monkeypatch.setattr(azure.servicebus, "ServiceBusClient", FakeClient)
    sender = ServiceBusSender("ns.servicebus.windows.net", object())

    sender.send(
        Envelope(
            queue="journey",
            body={"메모": "한글"},
            message_id="m-1",
            session_id="s-1",
            not_before=NOT_BEFORE,
        )
    )
    sender.send(Envelope(queue="journey", body={"a": 1}, message_id="m-2"))
    sender.send(Envelope(queue="other", body={}, message_id="m-3"))

    client = sender._client
    assert set(client.senders) == {"journey", "other"}
    first, second = client.senders["journey"].messages
    assert first.message_id == "m-1"
    assert first.session_id == "s-1"
    assert first.scheduled_enqueue_time_utc == NOT_BEFORE
    assert first.content_type == "application/json"
    assert str(first) == json.dumps({"메모": "한글"}, ensure_ascii=False)
    assert second.scheduled_enqueue_time_utc is None
    assert second.session_id is None


def test_service_bus_sender_schedules_in_utc_and_rejects_naive(monkeypatch):
    monkeypatch.setattr(azure.servicebus, "ServiceBusClient", FakeClient)
    sender = ServiceBusSender("ns.servicebus.windows.net", object())
    kst = timezone(timedelta(hours=9))

    sender.send(Envelope(queue="journey", body={}, message_id="m-1", not_before=NOT_BEFORE.astimezone(kst)))

    (message,) = sender._client.senders["journey"].messages
    assert message.scheduled_enqueue_time_utc == NOT_BEFORE
    assert message.scheduled_enqueue_time_utc.utcoffset() == timedelta(0)
    with pytest.raises(ValueError):
        sender.send(Envelope(queue="journey", body={}, message_id="m-2", not_before=datetime(2026, 12, 18, 9, 30)))


def test_service_bus_sender_close_closes_every_sender_and_client(monkeypatch):
    monkeypatch.setattr(azure.servicebus, "ServiceBusClient", FakeClient)
    sender = ServiceBusSender("ns.servicebus.windows.net", object())
    for queue in ("broken", "journey"):
        sender.send(Envelope(queue=queue, body={}, message_id=f"m-{queue}"))
    client = sender._client

    sender.close()

    assert all(s.closed for s in client.senders.values())
    assert client.closed


def test_is_bus_enabled():
    assert is_bus_enabled({"SERVICEBUS_ENABLED": "true", "SERVICEBUS_FQDN": "x"})
    assert is_bus_enabled({"SERVICEBUS_ENABLED": "True", "SERVICEBUS_FQDN": "x"})
    assert not is_bus_enabled({"SERVICEBUS_ENABLED": "false", "SERVICEBUS_FQDN": "x"})
    assert not is_bus_enabled({"SERVICEBUS_ENABLED": "true", "SERVICEBUS_FQDN": ""})
    assert not is_bus_enabled({"SERVICEBUS_ENABLED": "", "SERVICEBUS_FQDN": "x"})
    assert not is_bus_enabled({"SERVICEBUS_FQDN": "x"})
    assert not is_bus_enabled({})


def test_fake_bus_fails_then_dedups_by_message_id():
    bus = FakeBus()
    bus.fail_next = 1
    envelope = Envelope(queue="q", body={}, message_id="m-1")

    try:
        bus.send(envelope)
    except RuntimeError:
        pass
    assert bus.sent == [] and bus.fail_next == 0
    bus.send(envelope)
    bus.send(envelope)

    assert bus.sent == [envelope]
