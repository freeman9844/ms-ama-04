"""에이전트 단계 워커(스펙 5.4). `agent-assemble`·`agent-assess` 큐의 단계 명령을 실행하고 결과를 `journey` 큐로 보낸다.

같은 명령이 다시 와도(잠금 만료·복제본 축소) 단계를 두 번 돌리지 않는다. 실행 전에 `run.running`을 ETag 조건부로
걸고, 실행 뒤 결과를 `run.result`에 남긴 다음 `step_done`(실패면 `step_failed`)을 보낸다. 결과가 이미 있으면
다시 보내기만 하고, 실행 중 표시가 30분 안이면 다른 복제본의 몫이라 `Deferred`를 낸다(워커는 메시지를 완료 처리).
단계 입력(동의 토큰 포함)은 문서에도 로그에도 남기지 않는다.
"""

import logging
import uuid
from collections.abc import Callable, Mapping
from copy import deepcopy
from datetime import datetime
from typing import Any

from journey.activities import ACTIVITIES, Deps, update_doc
from journey.driver import (
    CONTAINER,
    SAVE_ATTEMPTS,
    STALE_RUNNING,
    Deferred,
    InvalidMessage,
    _body_generation,
    _failure,
    run_message_id,
)
from journey.graph import REMOTE_STEPS, generation_of
from journey.metering import run_metered
from runtime.bus import BusSender, Envelope

log = logging.getLogger("journey.agent_steps")
JOURNEY_QUEUE = "journey"


def run_agent_step(
    deps: Deps,
    bus: BusSender,
    body: Mapping[str, Any],
    clock: Callable[[], datetime],
    *,
    activities: Mapping[str, Callable[[Deps, dict], Any]] | None = None,
) -> None:
    """단계 명령 하나를 처리한다. 틀린 본문은 InvalidMessage, 다른 복제본이 실행 중이면 Deferred."""
    application_id, step, token, payload, generation = _parse(body)
    outcome, doc, recorded = _claim(deps, application_id, step, token, generation, clock())
    if outcome == "drop":
        log.info("늦은 단계 명령 버림: %s %s %d세대", application_id, token, generation)
        return
    if outcome == "busy":
        raise Deferred(f"{application_id} {token} 실행 중")
    if outcome == "recorded":
        log.info("기록된 단계 결과 다시 보냄: %s %s", application_id, token)
        bus.send(_result_envelope(doc, token, recorded))
        return
    fn = (ACTIVITIES if activities is None else activities)[step]
    try:
        value = run_metered(step, fn, deps, deepcopy(payload))
        result = {"token": token, "value": value}
    except Exception as e:  # noqa: BLE001 - 활동 실패는 step_failed가 된다(재시도 없음)
        log.warning("에이전트 단계 실패: %s %s reason=%s", application_id, step, type(e).__name__)
        result = {"token": token, "error": _failure(e)}
    doc, result = _record(deps, application_id, token, generation, result)
    if doc is None:
        log.info("늦은 단계 결과 버림: %s %s", application_id, token)
        return
    bus.send(_result_envelope(doc, token, result))


def _parse(body: Mapping[str, Any]) -> tuple[str, str, str, dict[str, Any], int]:
    if not isinstance(body, Mapping):
        raise InvalidMessage("메시지 본문이 객체가 아님")
    application_id, step, token, payload = (body.get(k) for k in ("application_id", "step", "token", "payload"))
    if not isinstance(application_id, str) or not application_id:
        raise InvalidMessage("신청 번호 없음")
    if not isinstance(step, str) or step not in REMOTE_STEPS:
        raise InvalidMessage("에이전트 단계가 아님")
    if not isinstance(token, str) or token.rpartition(":")[0] != step:
        raise InvalidMessage("단계와 맞지 않는 token")
    if not isinstance(payload, dict):
        raise InvalidMessage("payload 없음")
    return application_id, step, token, payload, _body_generation(body)


def _current(doc: dict[str, Any], token: str, generation: int) -> dict[str, Any] | None:
    """명령이 문서의 지금 단계·세대와 맞으면 run을 돌려준다(판정 R14)."""
    run = doc.get("run")
    if (not isinstance(run, dict) or run.get("phase") == "done" or run.get("token") != token
            or generation_of(doc) != generation):
        return None
    return run


def _claim(
    deps: Deps, application_id: str, step: str, token: str, generation: int, now: datetime
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
    """실행 중 표시를 건다. ("run" | "recorded" | "busy" | "drop", 읽은 문서, 기록된 결과)."""
    outcome: tuple[str, dict[str, Any] | None, dict[str, Any] | None] = ("drop", None, None)
    owner = uuid.uuid4().hex

    def mutate(doc: dict[str, Any]) -> bool | None:
        nonlocal outcome
        run = _current(doc, token, generation)
        if run is None:
            outcome = ("drop", doc, None)
            return False
        result = run.get("result")
        if isinstance(result, dict) and result.get("token") == token:
            outcome = ("recorded", doc, result)
            return False
        running = run.get("running")
        if isinstance(running, dict) and running.get("token") == token and not _is_stale(running, now):
            outcome = ("busy", doc, None)
            return False
        # 다시 실행할 입력은 남기지 않는다. 조립 단계 입력에 동의 토큰이 있다(판정 R7).
        run["running"] = {"token": token, "started_at": now.isoformat(), "step": step, "owner": owner}
        run.pop("dispatch", None)  # 워커가 잡았으니 job-wake 재전송 대상이 아니다
        outcome = ("run", doc, None)
        return None

    update_doc(deps.store, CONTAINER, application_id, application_id, mutate, SAVE_ATTEMPTS)
    return outcome


def _record(deps: Deps, application_id: str, token: str, generation: int,
            result: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """결과를 run.result에 남긴다. (문서, 보낼 결과). 그사이 단계·세대가 바뀌었으면 문서는 None.

    실행 중 표시를 넘겨받은 다른 복제본이 먼저 결과를 남겼으면 덮어쓰지 않고 그 결과를 다시 보낸다.
    """
    recorded: dict[str, Any] | None = None
    final = result

    def mutate(doc: dict[str, Any]) -> bool | None:
        nonlocal recorded, final
        recorded, final = None, result
        run = _current(doc, token, generation)
        if run is None:
            return False
        existing = run.get("result")
        if isinstance(existing, dict) and existing.get("token") == token:
            recorded, final = doc, existing
            return False
        run["result"] = result
        recorded = doc
        return None

    update_doc(deps.store, CONTAINER, application_id, application_id, mutate, SAVE_ATTEMPTS)
    return recorded, final


def _is_stale(running: dict[str, Any], now: datetime) -> bool:
    try:
        started = datetime.fromisoformat(running["started_at"])
    except (KeyError, TypeError, ValueError):
        return True
    return now - started >= STALE_RUNNING


def _result_envelope(doc: dict[str, Any], token: str, result: dict[str, Any]) -> Envelope:
    """journey 큐로 보낼 단계 완료·실패 봉투. 한 시도의 결과는 하나라 둘 다 "<token>:done" MessageId를 쓴다."""
    failed = "error" in result
    application_id = doc["application_id"]
    return Envelope(
        queue=JOURNEY_QUEUE,
        body={
            "kind": "step_failed" if failed else "step_done",
            "application_id": application_id,
            "token": token,
            "payload": result["error"] if failed else result.get("value"),
            "generation": generation_of(doc),
        },
        message_id=run_message_id(doc, token, "done"),
        session_id=application_id,
    )
