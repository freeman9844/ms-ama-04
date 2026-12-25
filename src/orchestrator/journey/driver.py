"""신청 여정 드라이버(Service Bus + Container Apps, 스펙 5.1~5.4).

메시지 하나를 이벤트로 바꿔 `transition`에 넣고, 새 문서를 Cosmos ETag 조건부로 저장한다. 보낼 봉투는 같은 쓰기에
`run.outbox`로 남기고, 저장한 뒤 보내고 비운다. 보내다 실패하면 outbox가 남아 재전달·job-wake가 다시 보낸다.
인라인 단계는 실행 전에 `run.running`을 저장하고(전이와 같은 쓰기), 실행 뒤 `run.result`를 저장한 다음
`step_done`을 적용한다. 재전달된 메시지는 기록된 결과로 이어 가고, 실행 중 표시가 30분 안이면 미룬다(Deferred).
낡은 표시는 job-wake가 보내는 `resume` 메시지에서만 다시 실행한다.
"""

import hashlib
import logging
import time
import uuid
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, TypeVar

from pydantic import ValidationError

from journey.activities import ACTIVITIES, Conflict, Deps, consent_end_reason, update_doc
from journey.graph import (
    INLINE_STEPS, JOURNEY_VERSION, REMOTE_STEPS, Command, Event, generation_of, message_id, transition,
)
from journey.metering import STEPS, run_metered
from journey.models import OfficerMessage, UsdOfficerDecision, UsdStartRequest
from runtime.bus import BusSender, Envelope
from shared.contracts import MAX_TENOR_MONTHS, MIN_TENOR_MONTHS
from shared.errors import safe_error

log = logging.getLogger("journey.driver")
CONTAINER = "applications"
CONSENTS = "consents"
# 잠금 자동 갱신 상한과 같다. 이보다 오래된 실행 중 표시는 주인이 없다고 본다.
STALE_RUNNING = timedelta(minutes=30)
# 인라인 단계 재시도: 5초 간격 3회.
INLINE_ATTEMPTS = 3
INLINE_BACKOFF_S = 5
SAVE_ATTEMPTS = 5
STALE_NO_PAYLOAD = "StaleMarker: missing payload"
T = TypeVar("T")


def parse_start(body: str | dict[str, Any]) -> UsdStartRequest | None:
    """신청 메시지를 검증한다. 형식이 틀리거나 상품 기간 밖이면 경고를 남기고 None."""
    try:
        if isinstance(body, dict):
            req = UsdStartRequest.model_validate(body)
        else:
            req = UsdStartRequest.model_validate_json(body)
    except ValidationError as e:
        log.warning("잘못된 신청 메시지 폐기: %s", e.errors(include_input=False)[:3])
        return None
    # 스키마(1~12)는 재실행 호환용이라 넓다. 새 신청은 상품 기간만 받는다.
    if not MIN_TENOR_MONTHS <= req.requested_tenor_months <= MAX_TENOR_MONTHS:
        log.warning("상품 기간 밖 신청 폐기: %s (%d개월)", req.application_id, req.requested_tenor_months)
        return None
    return req


def start_payload(req: UsdStartRequest) -> dict[str, Any]:
    """새 신청은 현재 동작 버전으로 시작한다."""
    return {**req.model_dump(mode="json", exclude_none=True), "journey_version": JOURNEY_VERSION}


def parse_decision(body: str | dict[str, Any]) -> OfficerMessage | None:
    """콘솔 결정 메시지를 검증한다. 틀리면 경고를 남기고 None."""
    try:
        if isinstance(body, dict):
            msg = OfficerMessage.model_validate(body)
        else:
            msg = OfficerMessage.model_validate_json(body)
        UsdOfficerDecision.model_validate(msg.decision)
    except ValidationError as e:
        log.warning("잘못된 결정 메시지 폐기: %s", e.errors(include_input=False)[:3])
        return None
    return msg


class Deferred(Exception):
    """다른 복제본이 단계를 실행 중이다(실행 중 표시가 30분 안). 워커는 메시지를 완료 처리한다."""


class InvalidMessage(ValueError):
    """이벤트로 바꿀 수 없는 메시지. 워커가 배달 못 함 큐로 보낸다."""


class _OtherGeneration(Exception):
    """이벤트 세대가 문서의 run 세대와 다르다."""


class JourneyDriver:
    def __init__(
        self,
        deps: Deps,
        bus: BusSender,
        clock: Callable[[], datetime],
        sleep: Callable[[float], None] = time.sleep,
        *,
        activities: Mapping[str, Callable[[Deps, dict], Any]] | None = None,
    ) -> None:
        self.deps, self.bus, self.clock, self.sleep = deps, bus, clock, sleep
        self.activities = ACTIVITIES if activities is None else activities

    def handle(self, application_id: str, event: Event) -> None:
        try:
            if event.generation is not None:
                _check_generation(self._read(application_id), event)
            if event.kind == "resume":
                self.flush_outbox(application_id)
                cmd = self._continue(application_id, resume=True)
            else:
                changed, cmd = self._apply(application_id, event)
                if not changed:
                    # 재전달·늦은 메시지다. 남은 outbox를 보내고, 기록된 인라인 결과가 있으면 이어 간다.
                    self.flush_outbox(application_id)
                    cmd = self._continue(application_id, resume=False)
        except _OtherGeneration as e:
            # 재시작 전 실행의 늦은 메시지(판정 R14). 문서를 바꾸지 않고 명령도 내지 않는다.
            log.info("다른 세대 메시지 버림: %s %s (%s)", application_id, event.kind, e)
            return
        self._run_inline(application_id, cmd)

    def flush_outbox(self, application_id: str) -> int:
        """run.outbox의 봉투를 보내고 보낸 것만 비운다. 같은 MessageId라 다시 보내도 중복 감지가 거른다."""
        doc = self._read(application_id)
        run = doc.get("run") if doc else None
        outbox = list(run.get("outbox") or []) if isinstance(run, dict) else []
        if not outbox:
            return 0
        for item in outbox:
            self.bus.send(Envelope.from_dict(item))
        sent = {item["message_id"] for item in outbox}
        now = self.clock()
        remote_queues = set(REMOTE_STEPS.values())

        def clear(d: dict[str, Any]) -> bool | None:
            r = d.get("run")
            if not isinstance(r, dict):
                return False
            before = r.get("outbox") or []
            after = [item for item in before if item["message_id"] not in sent]
            if len(after) == len(before):
                return False
            r["outbox"] = after
            _record_dispatch(r, [item for item in before if item["message_id"] in sent], remote_queues, now)
            return None

        update_doc(self.store, CONTAINER, application_id, application_id, clear, SAVE_ATTEMPTS)
        return len(outbox)

    @property
    def store(self) -> Any:
        return self.deps.store

    # ---- 전이·저장 ----

    def _read(self, application_id: str) -> dict[str, Any] | None:
        return self.store.read(CONTAINER, application_id, application_id)

    def _with_consent_check(self, base: dict[str, Any] | None, event: Event, now: datetime) -> Event:
        """심사역 대기 신청의 결정이면 신청 동의를 다시 읽어, 끝났으면 그 사유를 이벤트에 싣는다.

        철회·만료 이벤트가 결정보다 늦게 도착해도 끝난 동의로 승인하지 않게 한다. 저장 재시도마다 다시 읽는다.
        """
        if event.kind != "officer_decision" or base is None or base["run"].get("phase") != "officer":
            return event
        consent = base.get("consent")
        if not isinstance(consent, dict) or not consent.get("consent_id"):
            return event
        cid = consent["consent_id"]
        ended = consent_end_reason(self.store.read(CONSENTS, cid, cid), now)
        return replace(event, consent_ended=ended) if ended else event

    def _apply(self, application_id: str, event: Event) -> tuple[bool, Command | None]:
        """읽기 → 전이 → outbox·실행 중 표시와 함께 조건부 저장 → outbox 전송. 문서를 바꿨는지와 인라인 명령을 돌려준다."""
        for _ in range(SAVE_ATTEMPTS):
            stored = self._read(application_id)
            if event.kind == "start":
                if stored is not None and not _restartable(stored):
                    log.info("중복 신청 무시: %s (%s)", application_id, stored.get("status"))
                    return False, None
                base = None
            elif stored is None or not isinstance(stored.get("run"), dict):
                return False, None
            else:
                # 확인과 저장 사이에 재시작됐을 수 있어 읽을 때마다 다시 본다.
                _check_generation(stored, event)
                base = stored
            now = self.clock()
            step = transition(base, self._with_consent_check(base, event, now), now)
            if step.doc is None or (step.doc is base and not step.commands):
                return False, None
            doc = step.doc
            run = doc["run"]
            if base is None and stored is not None:
                # 실패한 신청 재시작(판정 R12): 세대를 올려 MessageId가 이전 실행과 겹치지 않게 하고,
                # 아직 못 보낸 이전 outbox는 그대로 넘겨 보낸다. 시작 전이는 인라인 명령만 내므로 봉투 ID는 새 세대로 만들어진다.
                run["generation"] = generation_of(stored) + 1
                run["outbox"] = list((stored.get("run") or {}).get("outbox") or [])
            envelopes = [c.envelope.to_dict() for c in step.commands if c.mode == "send" and c.envelope is not None]
            run["outbox"] = [*(run.get("outbox") or []), *envelopes]
            inline = next((c for c in step.commands if c.mode == "inline"), None)
            owner = uuid.uuid4().hex
            if inline is not None:
                run["running"] = _marker(inline, now, owner)
            if self._save(stored, doc, owner):
                if run["outbox"]:
                    self._flush_after_save(application_id, inline)
                return True, inline
        raise Conflict(f"{CONTAINER}/{application_id}: 동시 수정 충돌")

    def _flush_after_save(self, application_id: str, inline: Command | None) -> None:
        try:
            self.flush_outbox(application_id)
        except Exception as e:
            if inline is None:
                raise
            # 이미 실행 중 표시를 걸었다. 전송 실패로 멈추면 표시가 낡을 때까지 단계가 묶이므로 실행은 이어 간다.
            # 남은 outbox는 다음 메시지·job-wake가 보낸다.
            log.warning("outbox 전송 실패(인라인 단계는 계속): %s reason=%s", application_id, type(e).__name__)

    def _save(self, stored: dict[str, Any] | None, doc: dict[str, Any], owner: str) -> bool:
        if stored is None:
            # 새 신청은 한 번만 만든다. 다른 복제본이 먼저 만들었으면 실행 중 표시의 주인이 다르다.
            self.store.create_if_absent(CONTAINER, doc)
            created = self._read(doc["id"])
            running = ((created or {}).get("run") or {}).get("running")
            return isinstance(running, dict) and running.get("owner") == owner
        return bool(self.store.replace(CONTAINER, doc, stored.get("_etag")))

    # ---- 인라인 단계 ----

    def _run_inline(self, application_id: str, cmd: Command | None) -> None:
        while cmd is not None:
            event = self._execute(application_id, cmd)
            if event.kind == "step_done" and not self._record(application_id, cmd, event.payload):
                return
            _, cmd = self._apply(application_id, event)

    def _execute(self, application_id: str, cmd: Command) -> Event:
        fn = self.activities[cmd.step]
        try:
            value = self._with_retry(lambda: self._call(cmd.step, fn, deepcopy(cmd.payload)))
        except Exception as e:  # noqa: BLE001 - 소진된 실패는 step_failed 이벤트가 된다
            if cmd.step == "end_consent_purpose":
                ref = hashlib.sha256(str(cmd.payload.get("consent_id", "")).encode()).hexdigest()[:12]
                log.warning("동의 목적 종료 실패 ref=%s reason=%s", ref, type(e).__name__)
            else:
                log.warning("인라인 단계 실패: %s %s reason=%s", application_id, cmd.step, type(e).__name__)
            return Event("step_failed", cmd.token, _failure(e))
        return Event("step_done", cmd.token, value)

    def _call(self, step: str, fn: Callable[[Deps, dict], Any], payload: dict) -> Any:
        # 계측 단계(STEPS)만 run_metered로 감싼다. 모니터링 등록·목적 종료는 직접 부른다.
        return run_metered(step, fn, self.deps, payload) if step in STEPS else fn(self.deps, payload)

    def _with_retry(self, fn: Callable[[], T]) -> T:
        for attempt in range(1, INLINE_ATTEMPTS + 1):
            try:
                return fn()
            except Exception:
                if attempt == INLINE_ATTEMPTS:
                    raise
                self.sleep(INLINE_BACKOFF_S)
        raise AssertionError("unreachable")

    def _record(self, application_id: str, cmd: Command, value: Any) -> bool:
        """실행 결과를 run.result에 남긴다. 그사이 단계가 바뀌었으면 버린다."""
        recorded = False

        def mutate(doc: dict[str, Any]) -> bool | None:
            nonlocal recorded
            recorded = False
            run = doc.get("run")
            if not isinstance(run, dict) or run.get("token") != cmd.token or run.get("phase") == "done":
                return False
            run["result"] = {"token": cmd.token, "value": _redact(cmd.step, value)}
            recorded = True
            return None

        update_doc(self.store, CONTAINER, application_id, application_id, mutate, SAVE_ATTEMPTS)
        if not recorded:
            log.info("늦은 인라인 결과 버림: %s %s", application_id, cmd.token)
        return recorded

    def _continue(self, application_id: str, *, resume: bool) -> Command | None:
        """끊긴 인라인 단계를 이어 간다. 결과가 있으면 적용하고, 실행 중 표시가 30분 안이면 미룬다.

        낡은 표시는 resume일 때만 다시 실행한다(스펙 5.4, 판정 R1).
        """
        doc = self._read(application_id)
        run = doc.get("run") if doc else None
        if not isinstance(run, dict) or run.get("phase") == "done":
            return None
        token = run.get("token") or ""
        step = token.rpartition(":")[0]
        if step not in INLINE_STEPS:
            return None
        result = run.get("result")
        if isinstance(result, dict) and result.get("token") == token:
            _, cmd = self._apply(application_id, self._recorded_event(step, token, result.get("value")))
            return cmd
        running = run.get("running")
        if not isinstance(running, dict) or running.get("token") != token:
            return None
        if not self._is_stale(running):
            raise Deferred(f"{application_id} {token} 실행 중")
        if not resume:
            return None
        return self._claim(application_id, token, running)

    def _recorded_event(self, step: str, token: str, value: Any) -> Event:
        if step == "request_consent" and isinstance(value, dict) and "token" not in value:
            # 동의 토큰은 문서에 남기지 않았다. 같은 동의로 토큰을 다시 받아 다음 단계에 넘긴다.
            try:
                reissued = self._with_retry(lambda: self.deps.mock.reissue_token(value["consent_id"], value["scopes"]))
            except Exception as e:  # noqa: BLE001
                log.warning("동의 토큰 재발급 실패 reason=%s", type(e).__name__)
                return Event("step_failed", token, _failure(e))
            value = {**value, "token": reissued["token"]}
        return Event("step_done", token, value)

    def _is_stale(self, running: dict[str, Any]) -> bool:
        try:
            started = datetime.fromisoformat(running["started_at"])
        except (KeyError, TypeError, ValueError):
            return True
        return self.clock() - started >= STALE_RUNNING

    def _claim(self, application_id: str, token: str, running: dict[str, Any]) -> Command | None:
        """낡은 실행 중 표시를 새 시각으로 고쳐 쓰고(ETag) 같은 명령을 다시 만든다."""
        payload = running.get("payload")
        if not isinstance(payload, dict):
            # 다시 실행할 입력이 없다. 매 resume마다 아무것도 못 하고 남지 않게 단계 실패로 드러낸다.
            log.warning("실행 중 표시에 단계 입력이 없어 단계 실패 처리: %s %s", application_id, token)
            _, cmd = self._apply(application_id, Event("step_failed", token, STALE_NO_PAYLOAD))
            return cmd
        now, owner = self.clock(), uuid.uuid4().hex
        claimed = False

        def mutate(doc: dict[str, Any]) -> bool | None:
            nonlocal claimed
            claimed = False
            run = doc.get("run")
            current = run.get("running") if isinstance(run, dict) else None
            if (not isinstance(current, dict) or run.get("token") != token
                    or current.get("started_at") != running.get("started_at")):
                return False
            current.update(started_at=now.isoformat(), owner=owner)
            claimed = True
            return None

        update_doc(self.store, CONTAINER, application_id, application_id, mutate, SAVE_ATTEMPTS)
        if not claimed:
            raise Deferred(f"{application_id} {token} 다른 복제본이 이어 받음")
        log.info("낡은 실행 중 표시 다시 실행: %s %s", application_id, token)
        return Command("inline", running.get("step") or token.rpartition(":")[0], payload, token)


def _restartable(stored: dict[str, Any]) -> bool:
    """실패로 끝난(목적 종료까지 마친) 신청만 새로 시작한다."""
    run = stored.get("run")
    return stored.get("status") == "failed" and (not isinstance(run, dict) or run.get("phase") == "done")


def _check_generation(doc: dict[str, Any] | None, event: Event) -> None:
    """세대 범위 이벤트가 문서의 현재 세대와 다르면 _OtherGeneration(판정 R14). 문서가 없으면 통과(전이가 거른다)."""
    if event.generation is None or doc is None or not isinstance(doc.get("run"), dict):
        return
    current = generation_of(doc)
    if event.generation != current:
        raise _OtherGeneration(f"메시지 {event.generation}세대, 현재 {current}세대")


def run_message_id(doc: dict[str, Any], *parts: str) -> str:
    """문서의 현재 세대로 여정 MessageId를 만든다(완료·타이머·resume 등, 판정 R12). 예: run_message_id(doc, "resume", at)."""
    return message_id(doc["application_id"], generation_of(doc), *parts)


def _record_dispatch(run: dict[str, Any], sent: list[dict[str, Any]], remote_queues: set[str], now: datetime) -> None:
    """지금 단계의 원격 명령을 브로커가 받았으면 수신 기한(run.dispatch)을 남긴다(리뷰 #6).

    워커가 기한 안에 잡지 않으면 job-wake가 다시 보낸다. 같은 토큰을 다시 보낸 것(assess 백오프)은 재전송 횟수를 잇는다.
    """
    token = run.get("token")
    for item in sent:
        if item.get("queue") not in remote_queues or item.get("body", {}).get("token") != token:
            continue
        not_before = item.get("not_before")
        start = max(now, datetime.fromisoformat(not_before)) if not_before else now
        previous = run.get("dispatch")
        resends = previous.get("resends", 0) if isinstance(previous, dict) and previous.get("token") == token else 0
        run["dispatch"] = {"token": token, "due": (start + STALE_RUNNING).isoformat(), "resends": resends}


def _marker(cmd: Command, now: datetime, owner: str) -> dict[str, Any]:
    # 낡은 표시를 resume으로 다시 실행하려면 단계와 입력이 필요하다.
    return {"token": cmd.token, "started_at": now.isoformat(), "step": cmd.step, "payload": cmd.payload,
            "owner": owner}


def _redact(step: str, value: Any) -> Any:
    """동의 토큰은 run.result에도 남기지 않는다(판정 R7)."""
    if step == "request_consent" and isinstance(value, dict):
        return {k: v for k, v in value.items() if k != "token"}
    return value


def _failure(error: BaseException) -> str:
    """step_failed 페이로드 형식(판정 R8). 메시지 본문을 300자로 자르고, 검증 오류는 입력값을 뺀다."""
    return safe_error(error, limit=len(type(error).__name__) + 2 + 300)


def event_from_message(body: Mapping[str, Any], session_id: str | None = None) -> tuple[str, Event]:
    """journey 큐 메시지 본문을 (신청 번호, 이벤트)로 바꾼다. 틀린 메시지는 InvalidMessage.

    `kind`가 없으면 신청(UsdStartRequest) 또는 콘솔 결정(OfficerMessage) 메시지다. 신청 번호가 본문에 없으면
    세션 ID(= 신청 번호)를 쓴다.
    """
    if not isinstance(body, Mapping):
        raise InvalidMessage("메시지 본문이 객체가 아님")
    kind = body.get("kind")
    if kind is None:
        if "decision" in body:
            msg = parse_decision(dict(body))
            if msg is None:
                raise InvalidMessage("잘못된 결정 메시지")
            return msg.application_id, Event("officer_decision", payload=msg.decision)
        req = parse_start(dict(body))
        if req is None:
            raise InvalidMessage("잘못된 신청 메시지")
        return req.application_id, Event("start", payload=start_payload(req))
    application_id = body.get("application_id") or session_id
    if not isinstance(application_id, str) or not application_id:
        raise InvalidMessage("신청 번호 없음")
    if kind in ("step_done", "step_failed", "timer"):
        token = body.get("token")
        if not isinstance(token, str) or not token:
            raise InvalidMessage(f"{kind} 메시지에 token 없음")
        payload = None if kind == "timer" else body.get("payload")
        return application_id, Event(kind, token=token, payload=payload, generation=_body_generation(body))
    if kind == "resume":
        return application_id, Event("resume", generation=_body_generation(body))
    if kind == "withdrawn":
        payload = body.get("payload")
        if payload is None:
            payload = {k: body[k] for k in ("consent_id", "requested_by", "reason") if k in body}
        return application_id, Event("withdrawn", payload=payload)
    raise InvalidMessage(f"알 수 없는 메시지 종류: {kind}")


def _body_generation(body: Mapping[str, Any]) -> int:
    """세대 범위 메시지의 세대. 없으면 1(판정 R14)."""
    generation = body.get("generation", 1)
    if type(generation) is not int or generation < 1:
        raise InvalidMessage("generation은 1 이상의 정수")
    return generation