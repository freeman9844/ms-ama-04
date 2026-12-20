"""역할별 Service Bus 워커(스펙 5.1~5.7). `python -m runtime <role>`로 돈다.

역할마다 받는 큐·구독(`ROLES`)이 정해져 있다. 소스마다 `concurrency`개의 스레드가 메시지를 한 건씩 받아 처리한다.
스레드마다 Service Bus 클라이언트를 따로 열고(SDK 수신자는 스레드 안전하지 않다), 보내기는 `deps.bus` 하나를 함께 쓴다.

- 성공과 `Deferred`(다른 복제본이 실행 중, 판정 R1)는 완료한다. 낡은 실행 중 표시는 job-wake가 다시 깨운다.
- 본문 형식 오류(`ValidationError`, `InvalidMessage`, JSON 객체가 아님)는 배달 못 함 큐로 보낸다(`invalid_body`).
- 그 밖의 예외는 포기(abandon)한다. Service Bus가 다시 배달하고, 최대 배달 수를 넘으면 배달 못 함 큐로 간다.

로그에는 예외 종류만 남긴다(본문·입력값에 개인정보가 있을 수 있다). SIGTERM을 받으면 새 메시지를 받지 않고
처리 중인 메시지를 최대 240초 기다린 뒤 끝낸다. `wake` 역할은 `run_wake`를 한 번 돌고 끝난다(1분 Container Apps Job).
운영 작업(`TASKS`: outbox-pending)은 같은 job을 args만 바꿔 한 번 돌린다(`run_task`, 판정 R17).
"""

import json
import logging
import os
import signal
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from journey.activities import Deps
from journey.adapters import build_deps
from journey.agent_steps import run_agent_step
from journey.consent_graph import ConsentDriver, ConsentEvent
from journey.driver import Deferred, InvalidMessage, JourneyDriver, event_from_message
from journey.grievance import handle_grievance, handle_grievance_decision
from journey.graph import REMOTE_STEPS
from journey.monitoring import (
    TOPIC_FLOW,
    TOPIC_REPAYMENT,
    handle_flow_update,
    handle_replay,
    handle_repayment_updated,
    handle_restructure_decision,
)
from journey.pretranslate import handle_pretranslate
from journey.publishing import PRETRANSLATE_QUEUE
from journey.wake import JOURNEY_QUEUE, mark_inbox_processed, run_wake
from runtime.bus import BusSender, is_bus_enabled
from shared.consent_inbox import CONSENT_QUEUE

log = logging.getLogger("runtime.worker")

# SDK의 ServiceBusReceivedMessage. str()이 본문, message_id·session_id 속성이 있다.
ReceivedMessage = Any
Handler = Callable[[Deps, BusSender, dict[str, Any], ReceivedMessage], None]

LOCK_RENEWAL_SECONDS = 1800
DRAIN_SECONDS = 240.0
RECEIVE_WAIT_SECONDS = 5
# 받을 세션을 기다리는 시간. 지나면 OperationTimeoutError가 나고 다시 기다린다.
SESSION_WAIT_SECONDS = 10
RETRY_PAUSE_SECONDS = 5.0
INVALID_BODY = "invalid_body"
INBOX_MESSAGE_PREFIX = "consent-cmd:"


@dataclass(frozen=True)
class Source:
    entity: str
    subscription: str | None
    sessions: bool
    handler: Handler
    concurrency: int


def utc_now() -> datetime:
    """드라이버 시계. UTC이고, not_before도 이 시계로 계산된다."""
    return datetime.now(UTC)


# ---- 처리기 ----

def _journey(deps: Deps, bus: BusSender, body: dict[str, Any], msg: ReceivedMessage) -> None:
    # timer·resume 본문에는 신청 번호가 없어 세션 ID(= 신청 번호)를 쓴다.
    application_id, event = event_from_message(body, msg.session_id)
    JourneyDriver(deps, bus, utc_now).handle(application_id, event)


def _agent(deps: Deps, bus: BusSender, body: dict[str, Any], msg: ReceivedMessage) -> None:
    run_agent_step(deps, bus, body, utc_now)


def _consent(deps: Deps, bus: BusSender, body: dict[str, Any], msg: ReceivedMessage) -> None:
    consent_id = msg.session_id or body.get("consent_id")
    if not isinstance(consent_id, str) or not consent_id:
        raise InvalidMessage("동의 ID 없음")
    outcome = ConsentDriver(deps, bus, utc_now).handle(consent_id, ConsentEvent("command", None, body))
    message_id = msg.message_id or ""
    if message_id.startswith(INBOX_MESSAGE_PREFIX):
        # job-wake가 2분 뒤 같은 명령을 다시 적용하지 않게 inbox 문서를 처리 완료로 표시한다(_apply_inbox와 같이).
        mark_inbox_processed(deps, message_id.removeprefix(INBOX_MESSAGE_PREFIX), consent_id, utc_now)
    if outcome == "invalid":
        raise InvalidMessage("동의 명령이 형식이나 동의와 맞지 않음")


def _text(body: dict[str, Any]) -> str:
    return json.dumps(body, ensure_ascii=False)


# 아래 처리기는 틀린 본문을 스스로 버리고(로그만) 돌아오므로 완료된다.

def _grievance(deps: Deps, bus: BusSender, body: dict[str, Any], msg: ReceivedMessage) -> None:
    handle_grievance(deps, _text(body))


def _grievance_decision(deps: Deps, bus: BusSender, body: dict[str, Any], msg: ReceivedMessage) -> None:
    handle_grievance_decision(deps, _text(body))


def _replay(deps: Deps, bus: BusSender, body: dict[str, Any], msg: ReceivedMessage) -> None:
    # 같은 재생 명령이 다시 배달돼도 같은 command_id라 한 번만 반영된다.
    if not msg.message_id:
        raise InvalidMessage("재생 명령에 MessageId 없음")
    handle_replay(deps, _text(body), command_id=msg.message_id)


def _restructure_decision(deps: Deps, bus: BusSender, body: dict[str, Any], msg: ReceivedMessage) -> None:
    handle_restructure_decision(deps, _text(body))


def _pretranslate(deps: Deps, bus: BusSender, body: dict[str, Any], msg: ReceivedMessage) -> None:
    handle_pretranslate(deps, body)


def _flow_updated(deps: Deps, bus: BusSender, body: dict[str, Any], msg: ReceivedMessage) -> None:
    handle_flow_update(deps, _text(body))


def _repayment_updated(deps: Deps, bus: BusSender, body: dict[str, Any], msg: ReceivedMessage) -> None:
    handle_repayment_updated(deps, _text(body))


ROLES: dict[str, list[Source]] = {
    "journey": [Source(JOURNEY_QUEUE, None, True, _journey, 8)],
    "agent-assemble": [Source(REMOTE_STEPS["assemble_data"], None, False, _agent, 2)],
    "agent-assess": [Source(REMOTE_STEPS["assess_credit"], None, False, _agent, 2)],
    "consent": [Source(CONSENT_QUEUE, None, True, _consent, 4)],
    "monitoring": [
        Source("grievances", None, False, _grievance, 2),
        Source("grievance-decisions", None, False, _grievance_decision, 2),
        Source("monitoring-replay", None, False, _replay, 2),
        Source("restructure-decisions", None, False, _restructure_decision, 2),
        Source(PRETRANSLATE_QUEUE, None, False, _pretranslate, 2),
        Source(TOPIC_FLOW, "early-warning", True, _flow_updated, 2),
        Source(TOPIC_REPAYMENT, "collections", True, _repayment_updated, 2),
    ],
    "wake": [],
}

# 한 번 돌고 끝나는 운영 작업(판정 R17). 운영 도구가 job-wake를 args만 바꿔 시작하고, 종료 코드·로그 줄로 결과를 읽는다.
# 값은 받을 수 있는 선택 인자.
TASKS: dict[str, tuple[str, ...]] = {"outbox-pending": ()}
OUTBOX_PENDING_EXIT = 3
OUTBOX_PENDING_PREFIX = "OUTBOX_PENDING"


# ---- 메시지 하나 ----

def _body(msg: ReceivedMessage) -> dict[str, Any]:
    try:
        body = json.loads(str(msg))
    except ValueError as e:
        raise InvalidMessage("JSON이 아님") from e
    if not isinstance(body, dict):
        raise InvalidMessage("메시지 본문이 객체가 아님")
    return body


def _tracer() -> Any:
    from opentelemetry import trace

    return trace.get_tracer("runtime.worker")


def _text_value(value: Any) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def _trace_carrier(msg: ReceivedMessage) -> dict[str, str]:
    """보낸 쪽 SDK가 application_properties에 넣은 W3C 추적 문맥. 받은 메시지는 키·값이 bytes다."""
    props = getattr(msg, "application_properties", None) or {}
    carrier = {_text_value(k): _text_value(v) for k, v in props.items()
               if _text_value(k) in ("traceparent", "tracestate", "Diagnostic-Id")}
    if "traceparent" not in carrier and "Diagnostic-Id" in carrier:
        carrier["traceparent"] = carrier["Diagnostic-Id"]
    return carrier


def _start_message_span(source: Source, msg: ReceivedMessage) -> tuple[Any, Any]:
    """보낸 쪽 추적을 잇는 CONSUMER 스팬을 연다. 실패하면 (None, None): 텔레메트리가 처리를 막지 않는다."""
    try:
        from opentelemetry import propagate
        from opentelemetry.trace import SpanKind

        attrs = {"messaging.system": "servicebus", "messaging.destination.name": source.entity,
                 "messaging.operation": "process"}
        if source.subscription:
            attrs["messaging.destination.subscription.name"] = source.subscription
        for key, attr in (("message_id", "messaging.message.id"),
                          ("delivery_count", "messaging.servicebus.message.delivery_count")):
            value = getattr(msg, key, None)
            if isinstance(value, (str, int)):
                attrs[attr] = value
        cm = _tracer().start_as_current_span(
            f"ServiceBus.process {source.entity}", context=propagate.extract(_trace_carrier(msg)),
            kind=SpanKind.CONSUMER, attributes=attrs, record_exception=False, set_status_on_exception=False)
        return cm, cm.__enter__()
    except Exception as e:  # noqa: BLE001
        log.debug("메시지 스팬 시작 실패 reason=%s", type(e).__name__)
        return None, None


def _end_message_span(cm: Any, span: Any, outcome: str) -> None:
    if cm is None:
        return
    try:
        span.set_attribute("outcome", outcome)
        if outcome != "completed":
            from opentelemetry.trace import Status, StatusCode

            span.set_status(Status(StatusCode.ERROR, outcome))
    except Exception:  # noqa: BLE001
        pass
    try:
        cm.__exit__(None, None, None)
    except Exception:  # noqa: BLE001
        pass


def process(source: Source, deps: Deps, bus: BusSender, receiver: Any, msg: ReceivedMessage) -> str:
    """메시지 하나를 처리하고 결과대로 정산한다. completed | dead_lettered | abandoned | settle_failed.

    처리는 보낸 쪽 추적(traceparent)을 부모로 하는 스팬 안에서 돈다. 처리기의 스팬·호출·후속 발행이 같은 추적에 붙는다.
    """
    cm, span = _start_message_span(source, msg)
    outcome = "abandoned"
    try:
        outcome = _process(source, deps, bus, receiver, msg)
        return outcome
    finally:
        _end_message_span(cm, span, outcome)


def _process(source: Source, deps: Deps, bus: BusSender, receiver: Any, msg: ReceivedMessage) -> str:
    try:
        source.handler(deps, bus, _body(msg), msg)
    except Deferred:
        log.info("다른 복제본이 실행 중이라 완료 처리 entity=%s", source.entity)
        return _settle(source, "completed", lambda: receiver.complete_message(msg))
    except (ValidationError, InvalidMessage) as e:
        # 입력값이 담길 수 있어 예외 메시지 대신 종류만 남긴다.
        reason = type(e).__name__
        log.warning("잘못된 메시지 배달 못 함 entity=%s reason=%s", source.entity, reason)
        return _settle(source, "dead_lettered", lambda: receiver.dead_letter_message(
            msg, reason=INVALID_BODY, error_description=reason))
    except Exception as e:  # noqa: BLE001 - 다시 배달받아 재시도한다
        log.warning("메시지 처리 실패, 포기 entity=%s reason=%s", source.entity, type(e).__name__)
        return _settle(source, "abandoned", lambda: receiver.abandon_message(msg))
    return _settle(source, "completed", lambda: receiver.complete_message(msg))


def _settle(source: Source, outcome: str, settle: Callable[[], None]) -> str:
    try:
        settle()
    except Exception as e:  # noqa: BLE001 - 잠금을 잃었으면 다시 배달된다(처리기는 멱등이다)
        log.warning("메시지 정산 실패 entity=%s outcome=%s reason=%s", source.entity, outcome, type(e).__name__)
        return "settle_failed"
    return outcome


# ---- 수신 루프 ----

def _client_factory(env: Mapping[str, str]) -> Callable[[], Any]:
    from azure.identity import ManagedIdentityCredential
    from azure.servicebus import ServiceBusClient

    credential = ManagedIdentityCredential(client_id=env["AZURE_CLIENT_ID"])
    fqdn = env["SERVICEBUS_FQDN"]
    return lambda: ServiceBusClient(fqdn, credential)


def _renewer(max_workers: int) -> Any:
    from azure.servicebus import AutoLockRenewer

    return AutoLockRenewer(max_lock_renewal_duration=LOCK_RENEWAL_SECONDS, max_workers=max_workers)


def _receiver(client: Any, source: Source, renewer: Any) -> Any:
    from azure.servicebus import NEXT_AVAILABLE_SESSION

    options: dict[str, Any] = {"auto_lock_renewer": renewer, "max_wait_time": RECEIVE_WAIT_SECONDS}
    if source.sessions:
        options.update(session_id=NEXT_AVAILABLE_SESSION, max_wait_time=SESSION_WAIT_SECONDS)
    if source.subscription is None:
        return client.get_queue_receiver(queue_name=source.entity, **options)
    return client.get_subscription_receiver(
        topic_name=source.entity, subscription_name=source.subscription, **options)


def _pump(connect: Callable[[], Any], source: Source, deps: Deps, bus: BusSender, renewer: Any,
          stop: threading.Event) -> None:
    """멈출 때까지 한 건씩 받아 처리한다. 세션 소스는 세션이 비면 놓고 다음 세션을 잡는다."""
    from azure.servicebus.exceptions import OperationTimeoutError

    client = connect()
    try:
        while not stop.is_set():
            try:
                with _receiver(client, source, renewer) as receiver:
                    while not stop.is_set():
                        messages = receiver.receive_messages(max_message_count=1, max_wait_time=RECEIVE_WAIT_SECONDS)
                        if not messages:
                            if source.sessions:
                                break
                            continue
                        for msg in messages:
                            process(source, deps, bus, receiver, msg)
            except OperationTimeoutError:
                continue  # 받을 세션이 없었다
            except Exception as e:  # noqa: BLE001 - 연결 실패는 잠시 쉬고 다시 연다
                log.warning("수신 실패 entity=%s reason=%s", source.entity, type(e).__name__)
                stop.wait(RETRY_PAUSE_SECONDS)
    finally:
        _close(client, "client")


def _run_sources(sources: list[Source], deps: Deps, bus: BusSender, connect: Callable[[], Any],
                 stop: threading.Event) -> None:
    total = sum(s.concurrency for s in sources)
    # 수신자마다 메시지 잠금과 세션 잠금을 하나씩 갱신할 수 있게 넉넉히 둔다.
    renewer = _renewer(2 * total + 2)
    threads = [
        threading.Thread(target=_pump, args=(connect, s, deps, bus, renewer, stop),
                         name=f"{s.entity}-{i}", daemon=True)
        for s in sources for i in range(s.concurrency)
    ]
    for thread in threads:
        thread.start()
    try:
        while not stop.wait(1.0):
            pass
    finally:
        stop.set()
        deadline = time.monotonic() + DRAIN_SECONDS
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        if alive := sum(t.is_alive() for t in threads):
            log.warning("종료 대기 시간 초과, 처리 중 스레드 %d개를 두고 끝낸다", alive)
        _close(renewer, "renewer")


def _close(resource: Any, kind: str) -> None:
    close = getattr(resource, "close", None)
    if close is None:
        return
    try:
        close()
    except Exception as e:  # noqa: BLE001 - 종료 중 실패는 종류만 남긴다
        log.warning("%s 닫기 실패 reason=%s", kind, type(e).__name__)


def install_signal_handlers(stop: threading.Event) -> bool:
    """SIGTERM·SIGINT에 stop을 건다. 신호 처리기는 주 스레드에서만 걸 수 있다."""
    if threading.current_thread() is not threading.main_thread():
        return False

    def handle(signum: int, frame: Any) -> None:
        log.info("종료 신호 %s, 새 메시지를 받지 않는다", signum)
        stop.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, handle)
    return True


def run_task(task: str, args: list[str], env: Mapping[str, str] = os.environ) -> int:
    """운영 작업을 한 번 돈다. 문서만 읽고 쓰므로 버스는 끄고 Deps를 만든다(보내기·번역 요청 없음).

    - outbox-pending: 남은 신청 outbox 수를 `OUTBOX_PENDING <n>`으로 찍고, 0이면 0, 남았으면 3으로 끝난다.
    실패는 예외로 올라가 0이 아닌 코드로 끝난다(job 실행 Failed).
    """
    if task not in TASKS:
        raise ValueError(f"알 수 없는 작업: {task}")
    deps = build_deps({**env, "SERVICEBUS_ENABLED": "false"})
    now = utc_now()
    pending = len(deps.store.pending_outboxes(now.isoformat()))
    print(f"{OUTBOX_PENDING_PREFIX} {pending}", flush=True)
    return 0 if pending == 0 else OUTBOX_PENDING_EXIT


def serve(role: str, env: Mapping[str, str] = os.environ, stop: threading.Event | None = None) -> None:
    if role not in ROLES:
        raise ValueError(f"알 수 없는 역할: {role}")
    if role != "wake" and not is_bus_enabled(env):
        raise RuntimeError("Service Bus가 꺼져 있어 워커를 시작하지 않는다")
    stop = stop or threading.Event()
    install_signal_handlers(stop)
    deps = build_deps(env)
    bus = deps.bus
    try:
        if role == "wake":
            counts = run_wake(deps, bus, utc_now)
            log.info("job-wake 완료 %s", counts)
            return
        if bus is None:
            raise RuntimeError("Deps에 Service Bus sender가 없다")
        _run_sources(ROLES[role], deps, bus, _client_factory(env), stop)
    finally:
        if bus is not None:
            _close(bus, "sender")
