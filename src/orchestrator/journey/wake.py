"""job-wake 한 회차(스펙 5.3, 5.4, 5.5b). 1분마다 도는 Container Apps Job이 부른다.

- Service Bus가 켜져 있으면 1분 넘게 남은 신청 outbox를 다시 보내고, 만기된 신청 타이머(`run.wake_at`)와
  30분 넘은 실행 중 표시(`run.running`)를 메시지로 깨운다. 브로커는 받았지만 30분 안에 워커가 잡지 않은 원격 단계
  (`run.dispatch`)는 3회까지 다시 보내고 그 뒤 실패 처리한다. 또 2~10분 전에 바뀐 번역 대상 문서의 번역 요청을
  같은 MessageId로 다시 보낸다. 다음 주차나 추심 메시지가 유실돼 15분 넘게 replaying에 멈춘 사후 재생은 monitoring-replay
  큐에 recover 명령을 보내 monitoring 워커가 그 메시지를 다시 발행하게 한다(같은 주차 3회까지, 넘으면 failed).
  job-wake는 loans를 읽기만 한다. 꺼져 있으면(pause) 신청 여정은 멈춰 있으므로 건너뛴다. pause 펜스
  (SERVICEBUS_FENCED, 판정 R22) 동안에도 버스 없이 돌아 철회·동의 타이머의 철회 봉투를 신청 outbox에만 남긴다.
  resume 뒤 첫 회차가 그 outbox를 보낸다.
- 동의 명령 inbox와 동의 타이머는 버스와 관계없이 `ConsentDriver`로 직접 처리한다. 버스가 켜져 있으면
  inbox는 `consent` 큐 워커의 몫이라 2분 넘게 처리되지 않은 명령만 집는다.
- 삭제 복구(`sweep_raw_repairs`)는 늘 돈다.

항목마다 따로 처리한다. 한 항목이 실패해도 예외 종류만 남기고 나머지를 이어 간다(동의 ID·토큰은 남기지 않는다).
"""

import logging
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

from agents.data_assembly import SourceError
from agents.pretranslate import SOURCES
from journey.activities import Deps, update_doc
from journey.agent_steps import _result_envelope
from journey.consent import sweep_raw_repairs
from journey.consent_graph import ConsentDriver, ConsentEvent
from journey.driver import CONTAINER, SAVE_ATTEMPTS, STALE_RUNNING, JourneyDriver, _failure, run_message_id
from journey.graph import (
    DISPATCH_UNCLAIMED_ERROR, INLINE_STEPS, REMOTE_STEPS, _assemble_payload, _assess_payload, generation_of,
)
from journey.monitoring import LOANS, REPLAY_STALL, REPLAY_STALL_MAX_AGE, stalled_replay_due
from journey.publishing import pretranslate_envelope
from runtime.bus import BusSender, Envelope
from shared.consent_inbox import INBOX_CONTAINER
from shared.product_context import product_tags

log = logging.getLogger("journey.wake")
JOURNEY_QUEUE = "journey"
REPLAY_QUEUE = "monitoring-replay"
OUTBOX_GRACE = timedelta(minutes=1)
INBOX_GRACE = timedelta(minutes=2)
PRETRANSLATE_WINDOW = timedelta(minutes=10)
PRETRANSLATE_GRACE = timedelta(minutes=2)
# 동의 토큰 재발급의 영구 실패(철회·만료 401, 권한 403, 모르는 동의 404). 나머지(503, 연결 오류)는 다음 분에 다시 한다.
PERMANENT_SOURCE_STATUS = frozenset({401, 403, 404})
# 잡히지 않은 원격 단계를 다시 보내는 최대 횟수(리뷰 #6). 그 뒤에는 이 오류로 단계를 실패 처리한다.
REDISPATCH_LIMIT = 3
DISPATCH_UNCLAIMED = f"{DISPATCH_UNCLAIMED_ERROR}: dispatch_unclaimed after {REDISPATCH_LIMIT} resends"
T = TypeVar("T")


def run_wake(deps: Deps, bus: BusSender | None, clock: Callable[[], datetime]) -> dict[str, int]:
    """한 회차를 돈다. 항목별 처리 수를 돌려준다."""
    now = clock()
    store = deps.store
    counts = dict.fromkeys(("journey_timers", "stale", "redispatch", "outbox", "pretranslate", "consent_timers",
                            "inbox", "repairs", "replay"), 0)
    if bus is not None:
        journeys = JourneyDriver(deps, bus, clock)
        counts["outbox"] = _each("outbox", lambda: store.pending_outboxes((now - OUTBOX_GRACE).isoformat()),
                                 lambda item: _flush(journeys, item))
        counts["journey_timers"] = _each("journey_timers", lambda: store.due_journeys(now.isoformat()),
                                         lambda app: _send_timer(deps, bus, app, now))
        counts["stale"] = _each("stale", lambda: store.stale_runnings((now - STALE_RUNNING).isoformat()),
                                lambda app: _resend_stale(deps, bus, app, now))
        counts["redispatch"] = _each("redispatch", lambda: store.unclaimed_dispatches(now.isoformat()),
                                     lambda app: _redispatch(deps, bus, app, now))
        counts["pretranslate"] = _resend_pretranslate(deps, bus, now)
        counts["replay"] = _each(
            "replay", lambda: store.stalled_replays((now - REPLAY_STALL).isoformat(),
                                                    (now - REPLAY_STALL_MAX_AGE).isoformat()),
            lambda loan_id: _request_recovery(deps, bus, loan_id, now))
    consents = ConsentDriver(deps, bus, clock)
    before = None if bus is None else (now - INBOX_GRACE).isoformat()
    # 명령을 타이머보다 먼저 적용한다. 철회·목적 종료가 같은 회차의 만료 타이머보다 앞서야 사유가 맞다.
    counts["inbox"] = _each("inbox", lambda: sorted(store.pending_inbox(before), key=_received_at),
                            lambda doc: _apply_inbox(deps, consents, doc, clock))
    counts["consent_timers"] = _each("consent_timers", lambda: store.due_consents(now.isoformat()),
                                     lambda cid: bool(consents.handle(cid, ConsentEvent("timer"))))
    try:
        counts["repairs"] = sweep_raw_repairs(deps)
    except Exception as e:  # noqa: BLE001 - 항목 실패는 sweep이 거른다. 질의 실패도 다른 항목을 막지 않는다
        log.warning("job-wake repairs 실패 reason=%s", type(e).__name__)
    return counts


def _each(kind: str, query: Callable[[], Iterable[T]], handle: Callable[[T], bool]) -> int:
    try:
        items = list(query())
    except Exception as e:  # noqa: BLE001
        log.warning("job-wake %s 조회 실패 reason=%s", kind, type(e).__name__)
        return 0
    done = 0
    for item in items:
        try:
            if handle(item):
                done += 1
        except Exception as e:  # noqa: BLE001 - 항목 하나의 실패가 나머지를 막지 않는다
            log.warning("job-wake %s 항목 실패 reason=%s", kind, type(e).__name__)
    return done


# ---- 신청 여정 ----

def _flush(journeys: JourneyDriver, item: tuple[str, str]) -> bool:
    container, item_id = item
    if container != CONTAINER:
        log.warning("job-wake outbox 모르는 컨테이너: %s", container)
        return False
    return journeys.flush_outbox(item_id) > 0


def _live_run(deps: Deps, application_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    doc = deps.store.read(CONTAINER, application_id, application_id)
    run = doc.get("run") if doc else None
    if not isinstance(run, dict) or run.get("phase") == "done":
        return None
    return doc, run


def _send_timer(deps: Deps, bus: BusSender, application_id: str, now: datetime) -> bool:
    """만기된 run.wake_at을 timer 메시지로 깨운다.

    MessageId 끝에 이번 회차의 UTC 분(yyyyMMddHHmm)을 붙인다(판정 R11). 같은 분의 회차는 중복 감지로 한 건이고,
    시계 차이로 전이가 버린 타이머는 다음 분에 다시 간다. 전이는 토큰으로 멱등이라 중복은 해가 없다.
    """
    live = _live_run(deps, application_id)
    if live is None:
        return False
    doc, run = live
    wake_at = run.get("wake_at")
    if not isinstance(wake_at, str) or not wake_at or datetime.fromisoformat(wake_at) > now:
        return False
    minute = now.astimezone(UTC).strftime("%Y%m%d%H%M")
    bus.send(Envelope(
        JOURNEY_QUEUE,
        {"kind": "timer", "token": wake_at, "generation": generation_of(doc)},
        run_message_id(doc, "timer", wake_at, minute),
        session_id=application_id,
    ))
    return True


def _resend_stale(deps: Deps, bus: BusSender, application_id: str, now: datetime) -> bool:
    """30분 넘은 실행 중 표시를 다시 깨운다(판정 R1, R13). 결과가 기록돼 있어도 보낸다.

    원격 단계는 결과가 기록돼 있으면 그 결과로 journey 큐에 step_done·step_failed를 다시 보내고, 없으면 에이전트 큐에
    단계 명령을 다시 보낸다. 표시에 입력이 없어(판정 R7) 문서로 다시 만든다. 조립 단계 입력의 동의 토큰은 같은 동의로
    다시 받고, 동의가 끝나 재발급이 영구 실패하면 step_failed를 보낸다. 인라인 단계는 journey 큐에 resume을 보낸다.
    """
    live = _live_run(deps, application_id)
    if live is None:
        return False
    doc, run = live
    running, token = run.get("running"), run.get("token")
    if not isinstance(running, dict) or not token or running.get("token") != token:
        return False
    started_at = str(running.get("started_at"))
    if not _is_stale(started_at, now):
        return False
    step = running.get("step") or token.rpartition(":")[0]
    generation = generation_of(doc)
    result = run.get("result")
    if step in REMOTE_STEPS and isinstance(result, dict) and result.get("token") == token:
        # 결과는 기록됐고 step_done만 유실됐다(판정 R13). 다시 실행하지 않고 기록된 결과를 보낸다.
        envelope = _result_envelope(doc, token, result)
    elif step in REMOTE_STEPS:
        envelope = _remote_envelope(deps, doc, step, token, run_message_id(doc, token, "stale", started_at))
    elif step in INLINE_STEPS:
        envelope = Envelope(JOURNEY_QUEUE, {"kind": "resume", "generation": generation},
                            run_message_id(doc, "resume", started_at), session_id=application_id)
    else:
        return False
    bus.send(envelope)
    return True


def _remote_envelope(deps: Deps, doc: dict[str, Any], step: str, token: str, message_id: str) -> Envelope:
    """원격 단계 명령을 문서로 다시 만든다. 동의가 끝나 토큰 재발급이 영구 실패하면 step_failed 봉투를 돌려준다."""
    try:
        payload = _step_payload(deps, doc, step)
    except SourceError as e:
        if e.status not in PERMANENT_SOURCE_STATUS:
            raise
        # 동의가 철회·만료됐거나 없다. 매분 같은 실패를 반복하지 않게 단계 실패로 끝낸다(driver._recorded_event와 같이).
        log.warning("job-wake 동의 토큰 재발급 영구 실패 status=%s", e.status)
        return _result_envelope(doc, token, {"token": token, "error": _failure(e)})
    body = {"application_id": doc["application_id"], "step": step, "token": token,
            "payload": payload, "generation": generation_of(doc)}
    return Envelope(REMOTE_STEPS[step], body, message_id)


def _redispatch(deps: Deps, bus: BusSender, application_id: str, now: datetime) -> bool:
    """브로커는 받았는데 수신 기한(run.dispatch.due)까지 워커가 잡지 않은 원격 단계를 다시 보낸다(리뷰 #6).

    느린 큐와 잃어버린 메시지를 구분하지 않는다. 중복 명령은 워커의 실행 중 표시·기록된 결과가 한 번만 실행되게 한다.
    REDISPATCH_LIMIT번 다시 보낸 뒤에도 잡히지 않으면 DispatchUnclaimed step_failed로 신청을 끝낸다. 그 봉투는
    "<token>:done" MessageId라 늦게 끝난 워커의 step_done은 중복 감지로 버려진다.
    """
    live = _live_run(deps, application_id)
    if live is None:
        return False
    doc, run = live
    dispatch, token = run.get("dispatch"), run.get("token")
    if not isinstance(dispatch, dict) or not token or dispatch.get("token") != token:
        return False
    running, result = run.get("running"), run.get("result")
    if (isinstance(running, dict) and running.get("token") == token) or (
            isinstance(result, dict) and result.get("token") == token):
        return False
    try:
        if datetime.fromisoformat(str(dispatch.get("due"))) > now:
            return False
    except ValueError:
        pass
    step = token.rpartition(":")[0]
    if step not in REMOTE_STEPS:
        return False
    resends = int(dispatch.get("resends") or 0)
    if resends >= REDISPATCH_LIMIT:
        log.warning("job-wake 원격 단계 미수신 %s회 재전송 뒤 실패 종료 step=%s", resends, step)
        bus.send(_result_envelope(doc, token, {"token": token, "error": DISPATCH_UNCLAIMED}))
        return True
    bus.send(_remote_envelope(deps, doc, step, token, run_message_id(doc, token, "redispatch", str(resends + 1))))
    due = (now + STALE_RUNNING).isoformat()

    def mutate(d: dict[str, Any]) -> bool | None:
        r = d.get("run")
        current = r.get("dispatch") if isinstance(r, dict) else None
        if not isinstance(current, dict) or r.get("token") != token or current.get("token") != token:
            return False
        r["dispatch"] = {"token": token, "due": due, "resends": resends + 1}
        return None

    # 기록이 실패해도 다음 회차가 같은 MessageId로 다시 보내므로 중복 감지가 거른다.
    update_doc(deps.store, CONTAINER, application_id, application_id, mutate, SAVE_ATTEMPTS)
    return True


def _step_payload(deps: Deps, doc: dict[str, Any], step: str) -> dict[str, Any]:
    if step == "assess_credit":
        return _assess_payload(doc)
    consent = doc["consent"]
    reissued = deps.mock.reissue_token(consent["consent_id"], consent["scopes"])
    return _assemble_payload(doc, reissued["token"])


def _is_stale(started_at: str, now: datetime) -> bool:
    try:
        return now - datetime.fromisoformat(started_at) >= STALE_RUNNING
    except (TypeError, ValueError):
        return True


# ---- 사후 재생 ----

def _request_recovery(deps: Deps, bus: BusSender, loan_id: str, now: datetime) -> bool:
    """멈춘 재생의 복구를 monitoring 워커에 맡긴다. job-wake는 loans를 읽기만 한다(쓰기·flow.updated 발행 권한이 없다).

    MessageId에 주차와 시도 회차를 넣어, 워커가 처리하기 전 다음 분 회차가 같은 명령을 내면 중복 감지가 거른다.
    """
    loan = deps.store.read(LOANS, loan_id, loan_id)
    due = stalled_replay_due(loan, now)
    if due is None:
        return False
    replay_id, week, attempt = due
    body = {"loan_id": loan_id, "action": "recover", "replay_id": replay_id, **product_tags(loan)}
    bus.send(Envelope(REPLAY_QUEUE, body, f"recover:{loan_id}:{replay_id}:{week}:{attempt}"))
    return True


# ---- 번역 요청 ----

def _resend_pretranslate(deps: Deps, bus: BusSender, now: datetime) -> int:
    """쓰기 시 발행이 유실됐을 수 있는 최근 변경 문서의 번역 요청을 같은 MessageId로 다시 보낸다(스펙 5.7).

    창은 (now-10분, now-2분]이다. 방금 쓴 문서는 쓰기 경로가 보내 중복을 만들지 않게 2분 비우고, MessageId에
    `_etag`가 있어 이미 보낸 요청은 Service Bus가 버린다.
    """
    since, until = int((now - PRETRANSLATE_WINDOW).timestamp()), int((now - PRETRANSLATE_GRACE).timestamp())
    sent = 0
    for source in SOURCES:
        sent += _each(
            "pretranslate", lambda source=source: [(source, c) for c in deps.store.recent_changes(source, since, until)],
            lambda item: _send_pretranslate(bus, *item))
    return sent


def _send_pretranslate(bus: BusSender, source: str, change: dict[str, Any]) -> bool:
    if not (change.get("id") and change.get("pk") and change.get("_etag")):
        return False
    bus.send(pretranslate_envelope(source, change["id"], change["pk"], change["_etag"]))
    return True


# ---- 동의 ----

def _received_at(doc: dict[str, Any]) -> datetime:
    try:
        at = datetime.fromisoformat(doc.get("received_at"))
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=UTC)
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def _apply_inbox(deps: Deps, consents: ConsentDriver, doc: dict[str, Any], clock: Callable[[], datetime]) -> bool:
    """inbox 명령을 동의 상태 기계에 넣고 처리 완료로 표시한다. 처리 중 예외면 표시하지 않아 다음 회차가 다시 집는다."""
    command = doc.get("command")
    consent_id = doc["consent_id"]
    consents.handle(consent_id, ConsentEvent("command", None, command if isinstance(command, dict) else None))
    mark_inbox_processed(deps, doc["id"], consent_id, clock)
    return True


def mark_inbox_processed(deps: Deps, inbox_id: str, consent_id: str, clock: Callable[[], datetime]) -> None:
    """inbox 문서에 processed_at을 ETag 조건부로 채운다. 이미 채워졌거나 문서가 없으면 그대로 둔다."""

    def mark(d: dict[str, Any]) -> bool | None:
        if d.get("processed_at"):
            return False
        d["processed_at"] = clock().isoformat()
        return None

    update_doc(deps.store, INBOX_CONTAINER, inbox_id, consent_id, mark, SAVE_ATTEMPTS)
