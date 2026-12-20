import json
import logging
import threading
import time
from dataclasses import replace
from datetime import timedelta

import pytest
from pydantic import BaseModel

from journey import monitoring
from journey.driver import Deferred, InvalidMessage
from journey.wake import run_wake
from runtime import worker
from runtime.worker import ROLES, Source, process
from shared.consent_inbox import INBOX_CONTAINER, envelope_for
from tests.orchestrator.test_wake import NOW, consent_env, env, purpose_end
from tests.runtime.fakes import FakeBus

BUS_ENV = {"SERVICEBUS_ENABLED": "true", "SERVICEBUS_FQDN": "ns.servicebus.windows.net", "AZURE_CLIENT_ID": "cid"}
# 예전 함수 앱이 받던 큐. Durable 진입 큐는 journey(시작·결정)와 consent(수명주기·명령) 큐로 대체됐다.
FORMER_QUEUES = {"grievances", "grievance-decisions", "monitoring-replay", "restructure-decisions"}


class Msg:
    def __init__(self, body, message_id="m-1", session_id=None):
        self.text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        self.message_id, self.session_id = message_id, session_id

    def __str__(self):
        return self.text


class Receiver:
    def __init__(self, messages=(), fail_settle=False):
        self.pending, self.settled, self.fail_settle = list(messages), [], fail_settle
        self.receives = 0
        self._lock = threading.Lock()

    def receive_messages(self, max_message_count=1, max_wait_time=None):
        with self._lock:
            self.receives += 1
            if self.pending:
                return [self.pending.pop(0)]
        time.sleep(0.01)
        return []

    def _settle(self, *record):
        if self.fail_settle:
            raise RuntimeError("lock lost")
        self.settled.append(record)

    def complete_message(self, msg):
        self._settle("complete", msg.message_id)

    def abandon_message(self, msg):
        self._settle("abandon", msg.message_id)

    def dead_letter_message(self, msg, reason=None, error_description=None):
        self._settle("dead_letter", msg.message_id, reason, error_description)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Client:
    def __init__(self, receivers):
        self.receivers, self.closed, self.opened = receivers, 0, []

    def get_queue_receiver(self, queue_name, **options):
        self.opened.append((queue_name, None, options.get("session_id")))
        return self.receivers[queue_name]

    def get_subscription_receiver(self, topic_name, subscription_name, **options):
        self.opened.append((topic_name, subscription_name, options.get("session_id")))
        return self.receivers[topic_name]

    def close(self):
        self.closed += 1


class Closing(FakeBus):
    def __init__(self):
        super().__init__()
        self.closed = False

    def close(self):
        self.closed = True


class Item(BaseModel):
    amount: int


@pytest.fixture(autouse=True)
def no_signal_handlers(monkeypatch):
    monkeypatch.setattr(worker, "install_signal_handlers", lambda stop: False)


def source(handler, entity="q", sessions=False):
    return Source(entity, None, sessions, handler, 1)


def run(handler, msg=None):
    receiver = Receiver()
    deps, _, _ = env()
    outcome = process(source(handler), deps, FakeBus(), receiver, msg or Msg({"a": 1}))
    return outcome, receiver.settled


def test_success_completes():
    seen = []
    outcome, settled = run(lambda deps, bus, body, msg: seen.append(body))
    assert outcome == "completed" and settled == [("complete", "m-1")]
    assert seen == [{"a": 1}]


def test_deferred_completes():
    # 판정 R1: 다른 복제본이 실행 중이면 완료한다. 낡은 실행 중 표시는 job-wake가 다시 깨운다.
    def busy(deps, bus, body, msg):
        raise Deferred("app-1 assess_credit:1 실행 중")

    assert run(busy) == ("completed", [("complete", "m-1")])


def test_validation_error_dead_letters():
    def validate(deps, bus, body, msg):
        Item.model_validate({"amount": "개인정보-값"})

    def invalid(deps, bus, body, msg):
        raise InvalidMessage("신청 번호 없음")

    outcome, settled = run(validate)
    assert outcome == "dead_lettered"
    assert settled == [("dead_letter", "m-1", "invalid_body", "ValidationError")]
    assert run(invalid)[1] == [("dead_letter", "m-1", "invalid_body", "InvalidMessage")]
    # JSON이 아니거나 객체가 아닌 본문은 처리기에 가지 않는다.
    for body in ("{not json", "[1, 2]"):
        assert run(lambda *a: pytest.fail("처리기 호출"), Msg(body))[1] == [
            ("dead_letter", "m-1", "invalid_body", "InvalidMessage")]


def test_unexpected_error_abandons(caplog):
    def boom(deps, bus, body, msg):
        raise RuntimeError("민감한 본문 값")

    with caplog.at_level(logging.WARNING, logger="runtime.worker"):
        assert run(boom) == ("abandoned", [("abandon", "m-1")])
    assert "RuntimeError" in caplog.text and "민감한" not in caplog.text


def test_settlement_failure_is_logged_not_raised(caplog):
    receiver = Receiver(fail_settle=True)
    deps, _, _ = env()
    with caplog.at_level(logging.WARNING, logger="runtime.worker"):
        outcome = process(source(lambda *a: None), deps, FakeBus(), receiver, Msg({}))
    assert outcome == "settle_failed" and "RuntimeError" in caplog.text


TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT_SPAN_ID = "00f067aa0ba902b7"


@pytest.fixture
def spans(monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(worker, "_tracer", lambda: provider.get_tracer("test"))
    return exporter


def current_trace_id():
    from opentelemetry import trace

    return format(trace.get_current_span().get_span_context().trace_id, "032x")


def test_message_span_continues_sender_trace(spans):
    # SDK가 받은 메시지의 application_properties는 키·값이 bytes다.
    msg = Msg({"a": 1}, session_id="app-1")
    msg.application_properties = {b"traceparent": f"00-{TRACE_ID}-{PARENT_SPAN_ID}-01".encode()}
    seen = []
    outcome, _ = run(lambda deps, bus, body, m: seen.append(current_trace_id()), msg)
    assert outcome == "completed" and seen == [TRACE_ID]
    (span,) = spans.get_finished_spans()
    assert span.name == "ServiceBus.process q"
    assert format(span.context.trace_id, "032x") == TRACE_ID
    assert format(span.parent.span_id, "016x") == PARENT_SPAN_ID
    assert span.attributes["messaging.destination.name"] == "q"
    assert span.attributes["messaging.operation"] == "process"
    assert span.attributes["outcome"] == "completed"


def test_message_without_trace_context_starts_new_trace(spans):
    def boom(deps, bus, body, msg):
        raise RuntimeError("x")

    assert run(boom)[0] == "abandoned"
    (span,) = spans.get_finished_spans()
    assert span.parent is None and span.attributes["outcome"] == "abandoned"


def test_tracing_failure_does_not_block_processing(monkeypatch):
    def broken():
        raise RuntimeError("tracer")

    monkeypatch.setattr(worker, "_tracer", broken)
    assert run(lambda *a: None) == ("completed", [("complete", "m-1")])


def serve_in_thread(monkeypatch, role, sources, receivers, bus, stop):
    deps, _, _ = env()
    client, renewer = Client(receivers), Closing()
    monkeypatch.setitem(ROLES, role, sources)
    monkeypatch.setattr(worker, "build_deps", lambda env: replace(deps, bus=bus))
    monkeypatch.setattr(worker, "_client_factory", lambda env: lambda: client)
    monkeypatch.setattr(worker, "_renewer", lambda max_workers: renewer)
    thread = threading.Thread(target=worker.serve, args=(role, BUS_ENV, stop), daemon=True)
    thread.start()
    return thread, client, renewer


def test_sigterm_drains_in_flight(monkeypatch):
    started, release, stop = threading.Event(), threading.Event(), threading.Event()

    def slow(deps, bus, body, msg):
        started.set()
        release.wait(5)

    receiver = Receiver([Msg({"n": 1}, "m-1"), Msg({"n": 2}, "m-2")])
    bus = Closing()
    thread, client, renewer = serve_in_thread(monkeypatch, "test", [Source("q", None, False, slow, 1)],
                                              {"q": receiver}, bus, stop)
    assert started.wait(5)
    stop.set()
    time.sleep(0.1)
    assert thread.is_alive() and receiver.settled == []
    release.set()
    thread.join(5)

    assert not thread.is_alive()
    # 처리 중이던 메시지는 끝내고, 멈춘 뒤에는 새 메시지를 받지 않는다.
    assert receiver.settled == [("complete", "m-1")]
    assert [m.message_id for m in receiver.pending] == ["m-2"]
    assert bus.closed and renewer.closed and client.closed >= 1


def test_drain_gives_up_after_deadline(monkeypatch):
    started, release, stop = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(worker, "DRAIN_SECONDS", 0.1)

    def stuck(deps, bus, body, msg):
        started.set()
        release.wait(5)

    bus = Closing()
    thread, _, _ = serve_in_thread(monkeypatch, "test", [Source("q", None, False, stuck, 1)],
                                   {"q": Receiver([Msg({})])}, bus, stop)
    try:
        assert started.wait(5)
        stop.set()
        thread.join(5)
        assert not thread.is_alive() and bus.closed
    finally:
        release.set()


def test_session_source_opens_next_available_session(monkeypatch):
    from azure.servicebus import NEXT_AVAILABLE_SESSION

    seen, stop = threading.Event(), threading.Event()
    sources = [Source(monitoring.TOPIC_FLOW, "early-warning", True, lambda *a: seen.set(), 1)]
    thread, client, _ = serve_in_thread(monkeypatch, "test", sources,
                                        {monitoring.TOPIC_FLOW: Receiver([Msg({}, session_id="s-1")])}, Closing(), stop)
    assert seen.wait(5)
    stop.set()
    thread.join(5)
    assert client.opened[0] == (monitoring.TOPIC_FLOW, "early-warning", NEXT_AVAILABLE_SESSION)


def test_worker_role_refuses_to_start_when_bus_off(monkeypatch):
    monkeypatch.setattr(worker, "build_deps", lambda env: pytest.fail("Deps를 만들면 안 된다"))
    with pytest.raises(RuntimeError):
        worker.serve("journey", {"SERVICEBUS_ENABLED": "false"}, threading.Event())


def test_unknown_role_is_rejected():
    with pytest.raises(ValueError):
        worker.serve("nope", BUS_ENV, threading.Event())


def find(role, entity):
    return next(s for s in ROLES[role] if s.entity == entity)


def test_replay_uses_message_id_as_command_id(monkeypatch):
    calls = []
    monkeypatch.setattr(worker, "handle_replay", lambda deps, body, command_id=None: calls.append((body, command_id)))
    deps, _, _ = env()
    receiver = Receiver()

    outcome = process(find("monitoring", "monitoring-replay"), deps, FakeBus(), receiver,
                      Msg({"loan_id": "L-1", "메모": "한글"}, message_id="sb-42"))

    assert outcome == "completed"
    assert calls == [(json.dumps({"loan_id": "L-1", "메모": "한글"}, ensure_ascii=False), "sb-42")]


def test_journey_resume_takes_application_id_from_session(monkeypatch):
    handled = []

    class Driver:
        def __init__(self, deps, bus, clock):
            assert clock().tzinfo is not None
            self.bus = bus

        def handle(self, application_id, event):
            handled.append((application_id, event.kind, event.generation))

    monkeypatch.setattr(worker, "JourneyDriver", Driver)
    deps, _, _ = env()
    outcome = process(find("journey", "journey"), deps, FakeBus(), Receiver(),
                      Msg({"kind": "resume", "generation": 2}, session_id="app-9"))
    assert outcome == "completed" and handled == [("app-9", "resume", 2)]


def test_consent_command_marks_inbox_processed(monkeypatch):
    deps, store, clock = consent_env(NOW + timedelta(days=1))
    monkeypatch.setattr(worker, "utc_now", clock)
    inbox_id = purpose_end(store, 5, clock.now)
    envelope = envelope_for(store.read(INBOX_CONTAINER, inbox_id, "c-1"))
    receiver = Receiver()

    outcome = process(find("consent", "consent"), deps, FakeBus(), receiver,
                      Msg(envelope.body, envelope.message_id, envelope.session_id))

    assert outcome == "completed"
    assert store.read("consents", "c-1", "c-1")["lifecycle"]["delete_at"] == (NOW + timedelta(days=5)).isoformat()
    assert store.read(INBOX_CONTAINER, inbox_id, "c-1")["processed_at"] == clock.now.isoformat()
    # 처리 완료로 표시했으니 job-wake가 2분 뒤 같은 명령을 다시 적용하지 않는다.
    clock.now += timedelta(minutes=5)
    assert run_wake(deps, FakeBus(), clock)["inbox"] == 0


def test_invalid_consent_command_dead_letters_and_marks_processed(monkeypatch):
    deps, store, clock = consent_env(NOW + timedelta(days=1))
    monkeypatch.setattr(worker, "utc_now", clock)
    inbox_id = purpose_end(store, 5, clock.now)
    envelope = envelope_for(store.read(INBOX_CONTAINER, inbox_id, "c-1"))
    receiver = Receiver()

    outcome = process(find("consent", "consent"), deps, FakeBus(), receiver,
                      Msg({**envelope.body, "action": "bogus"}, envelope.message_id, envelope.session_id))

    assert outcome == "dead_lettered"
    assert receiver.settled == [("dead_letter", envelope.message_id, "invalid_body", "InvalidMessage")]
    assert store.read(INBOX_CONTAINER, inbox_id, "c-1")["processed_at"] == clock.now.isoformat()


def test_wake_role_runs_once_and_exits(monkeypatch):
    calls, bus = [], Closing()
    deps, _, _ = env()
    monkeypatch.setattr(worker, "build_deps", lambda env: replace(deps, bus=bus))
    monkeypatch.setattr(worker, "_client_factory", lambda env: pytest.fail("wake는 수신하지 않는다"))
    monkeypatch.setattr(worker, "run_wake", lambda d, b, clock: calls.append((b, clock().tzinfo)) or {})

    worker.serve("wake", BUS_ENV, threading.Event())

    assert calls == [(bus, calls[0][1])] and calls[0][1] is not None
    assert bus.closed


def test_wake_role_runs_without_bus(monkeypatch):
    calls = []
    deps, _, _ = env()
    monkeypatch.setattr(worker, "build_deps", lambda env: deps)
    monkeypatch.setattr(worker, "run_wake", lambda d, b, clock: calls.append(b) or {})
    worker.serve("wake", {}, threading.Event())
    assert calls == [None]


def test_every_former_function_trigger_has_a_role():
    topics = {(monitoring.TOPIC_FLOW, "early-warning"), (monitoring.TOPIC_REPAYMENT, "collections")}

    entities = {s.entity for sources in ROLES.values() for s in sources}
    subscriptions = {(s.entity, s.subscription) for sources in ROLES.values() for s in sources if s.subscription}
    assert FORMER_QUEUES <= entities
    assert topics <= subscriptions
    assert {"journey", "consent", "pretranslate"} <= entities
    assert all(s.sessions for s in ROLES["monitoring"] if s.subscription)
    assert find("journey", "journey").sessions and find("consent", "consent").sessions
    assert ROLES["wake"] == []
