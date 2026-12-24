"""동의 수명주기 상태 기계와 드라이버(스펙 5.3, 5.5, 5.5b).

상태는 동의 문서의 `lifecycle`에 둔다. `consent_transition`은 순수 함수로, 동의 문서와 이벤트(타이머 만기, 명령)를
받아 새 문서와 실행할 명령을 낸다. `ConsentDriver`가 문서를 ETag 조건부로 저장한 뒤 명령을 실행한다.

- 대기(waiting): 갱신 시각(만료 7일 전)에 안내를 한 번 보내고 만료(또는 목적 종료 `delete_at`, 더 이른 값)까지 기다린다.
  `wake_at`이 다음 깨어날 시각이며 job-wake가 만기를 찾아 타이머 이벤트를 넣는다.
- 삭제 중(deleting): 삭제를 맡은 처리자가 끝내면 삭제 완료(deleted)나 삭제 실패(deletion_failed)가 된다.
  처리자가 죽어 `wake_at`(시작 + 30분)을 넘기면 타이머가 같은 사유로 삭제를 다시 건다.
- 삭제 실패로 끝난 동의에 명령이 오면 같은 사유로 다시 삭제한다(`retried`).
"""

import hashlib
import logging
import time
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, TypeVar

from pydantic import ValidationError

from journey.activities import ENDED_CONSENT, Conflict, Deps, update_doc
from journey.consent import _END, CONSENT_ACTIVITIES
from journey.driver import CONTAINER as APPLICATIONS
from journey.driver import INLINE_ATTEMPTS, INLINE_BACKOFF_S, SAVE_ATTEMPTS, STALE_RUNNING, JourneyDriver, run_message_id
from journey.graph import Command
from journey.models import UsdConsentCommand, new_lifecycle
from runtime.bus import BusSender, Envelope
from shared.product_context import product_tags

log = logging.getLogger("journey.consent_graph")
CONSENTS = "consents"
JOURNEY_QUEUE = "journey"
# 끝난 동의 상태 → 삭제를 다시 걸 때의 동작(옛 수명주기 재시작과 같다)
_RETRY_ACTION = {"revoked": "revoke", "purpose_ended": "purpose_end", "expired": "expire_now"}
T = TypeVar("T")


@dataclass(frozen=True)
class ConsentEvent:
    kind: Literal["timer", "command"]
    action: str | None = None
    payload: dict | None = None


@dataclass
class ConsentStep:
    consent: dict
    commands: list[Command] = field(default_factory=list)


def _aware(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


def _ref(consent_id: str) -> str:
    return hashlib.sha256(consent_id.encode()).hexdigest()[:12]


def consent_transition(consent: dict, event: ConsentEvent, now: datetime) -> ConsentStep:
    """동의 문서와 이벤트로 다음 문서와 명령을 낸다. 입력 문서는 바꾸지 않는다."""
    step = _transition(consent, event, now)
    if (event.kind == "command" and event.action == "revoke" and step.commands
            and not any(c.mode == "send" for c in step.commands)):
        # 철회 명령으로 삭제를 (다시) 걸면 신청 철회도 다시 낸다. 첫 전달에서 철회 기록이 실패했을 수 있다.
        payload = event.payload or {}
        withdrawal = _withdrawal(consent, payload, str(payload.get("requested_by") or "unknown")[:64])
        if withdrawal is not None:
            step.commands.insert(0, withdrawal)
    return step


def _transition(consent: dict, event: ConsentEvent, now: datetime) -> ConsentStep:
    if consent.get("status") == "void":
        return ConsentStep(consent)
    doc = deepcopy(consent)
    payload = event.payload or {}
    by = str(payload.get("requested_by") or "unknown")[:64] if event.kind == "command" else "system"
    lc = doc.get("lifecycle")
    if not isinstance(lc, dict):
        if doc.get("status") in ENDED_CONSENT:
            # 수명주기 없이 끝난 동의(이전 수명주기에서 삭제 실패). 명령으로만 다시 지운다.
            if event.kind != "command" or doc.get("deletion_complete"):
                return ConsentStep(consent)
            doc["lifecycle"] = new_lifecycle(datetime.fromisoformat(doc["expires_at"]))
            return _end_from_status(doc, by, now)
        # 수명주기가 없던 동의(P5b 이전 동의)는 동의 문서의 만료 시각으로 채운다.
        doc["lifecycle"] = new_lifecycle(datetime.fromisoformat(doc["expires_at"]))
        lc = doc["lifecycle"]
    state = lc.get("state")
    if state == "waiting":
        if doc.get("status") in ENDED_CONSENT:
            # 다른 경로로 이미 끝났다. 갱신 안내를 보내지 않고 삭제를 마무리한다.
            return _end_from_status(doc, by, now)
        return _wait(doc, event, payload, by, now)
    ended = lc.get("ended") or {}
    if state == "deleting":
        if event.kind == "timer" and (wake := _aware(lc.get("wake_at"))) is not None and now >= wake:
            # 삭제를 맡은 처리자가 끝내지 못했다. 같은 사유로 다시 건다.
            return _delete(doc, ended.get("action", "expire_now"), ended.get("by", "system"), now)
    elif (event.kind == "command" and doc.get("status") in ENDED_CONSENT
          and not doc.get("deletion_complete") and state in ("deleted", "deletion_failed")):
        # 삭제가 끝내 실패한 동의. 끝난 사유 그대로 미완료 항목을 다시 지운다.
        return _delete(doc, ended.get("action") or _RETRY_ACTION[doc["status"]], by, now)
    if event.kind == "command" and event.action == "revoke" and ended.get("action") == "revoke":
        # 철회 명령의 재전달. 동의는 이미 끝났지만 신청 철회 알림은 다시 낸다(같은 MessageId라 중복은 걸러진다).
        withdrawal = _withdrawal(consent, payload, by)
        return ConsentStep(consent, [withdrawal] if withdrawal else [])
    return ConsentStep(consent)


def _wait(doc: dict, event: ConsentEvent, payload: Mapping[str, Any], by: str, now: datetime) -> ConsentStep:
    lc = doc["lifecycle"]
    commands: list[Command] = []
    action = event.action if event.kind == "command" else None
    if action == "purpose_end":
        delete_at = _record_purpose_end(doc, payload, now)
        if delete_at is not None and (lc.get("delete_at") is None or delete_at < datetime.fromisoformat(lc["delete_at"])):
            lc["delete_at"] = delete_at.isoformat()
        lc.update(reminded=True, purposed=True, purpose_by=by)
        action = None
    if action == "remind_now" and not lc.get("purposed"):
        commands.append(_notice(doc, "renewal"))
        lc["reminded"] = True
    if action in ("revoke", "expire_now"):
        withdrawal = _withdrawal(doc, payload, by, "consent_revoked" if action == "revoke" else "consent_expired")
        step = _delete(doc, action, by, now, commands)
        if withdrawal is not None:
            step.commands.insert(0, withdrawal)
        return step
    deadline = _deadline(lc)
    if now >= deadline:
        if lc.get("purposed"):
            return _delete(doc, "purpose_end", lc.get("purpose_by") or "system", now, commands)
        step = _delete(doc, "timer", "system", now, commands)
        if (withdrawal := _withdrawal(doc, {}, "system", "consent_expired")) is not None:
            step.commands.insert(0, withdrawal)
        return step
    renewal = datetime.fromisoformat(lc["renewal_at"])
    if not lc.get("reminded") and now >= renewal:
        commands.append(_notice(doc, "renewal"))
        lc["reminded"] = True
    lc["wake_at"] = (deadline if lc.get("reminded") else renewal).isoformat()
    return ConsentStep(doc, commands)


def _deadline(lc: Mapping[str, Any]) -> datetime:
    expires = datetime.fromisoformat(lc["expires_at"])
    delete_at = _aware(lc.get("delete_at"))
    return min(expires, delete_at) if delete_at is not None else expires


def _record_purpose_end(doc: dict, payload: Mapping[str, Any], now: datetime) -> datetime | None:
    """동의 문서에 목적 종료를 남기고 실제 삭제 시각을 돌려준다. 이미 같거나 더 이른 delete_at이면 그대로 둔다."""
    wanted = _aware(payload.get("delete_at"))
    prior = doc.get("purpose_end")
    prior_at = _aware(prior.get("delete_at")) if isinstance(prior, dict) else None
    if wanted is None:
        return prior_at
    if prior_at is not None and prior_at <= wanted:
        return prior_at
    doc["purpose_end"] = {"purpose": payload.get("purpose"), "at": now.isoformat(), "delete_at": wanted.isoformat()}
    return wanted


def _end_from_status(doc: dict, by: str, now: datetime) -> ConsentStep:
    """수명주기 밖에서 끝난 동의를 끝난 상태에 맞춘다. 삭제가 끝났으면 기록만, 아니면 같은 사유로 지운다."""
    lc = doc["lifecycle"]
    action = _RETRY_ACTION[doc["status"]]
    record = doc.get("purpose_end") if action == "purpose_end" else None
    if isinstance(record, dict) and record.get("delete_at"):
        lc.update(purposed=True, delete_at=record["delete_at"])
    if doc.get("deletion_complete"):
        lc.update(state="deleted", wake_at=None, ended={"action": action, "by": by})
        return ConsentStep(doc)
    return _delete(doc, action, by, now)


def _delete(doc: dict, action: str, by: str, now: datetime, commands: list[Command] | None = None) -> ConsentStep:
    lc = doc["lifecycle"]
    reason, trigger = _END[action]
    consent_id = doc.get("consent_id") or doc["id"]
    lc.update(state="deleting", ended={"action": action, "by": by}, wake_at=(now + STALE_RUNNING).isoformat())
    lc.pop("result", None)
    delete = Command("inline", "delete_consent_data",
                     {**product_tags(doc), "consent_id": consent_id, "reason": reason, "trigger": trigger,
                      "requested_by": by},
                     f"delete_consent_data:{action}")
    return ConsentStep(doc, [*(commands or []), delete])


def _notice(doc: dict, kind: str) -> Command:
    consent_id = doc.get("consent_id") or doc["id"]
    return Command("inline", "send_consent_notice", {**product_tags(doc), "consent_id": consent_id, "kind": kind},
                   f"send_consent_notice:{kind}")


def _withdrawal(doc: Mapping[str, Any], payload: Mapping[str, Any], by: str,
                reason: str = "consent_revoked") -> Command | None:
    """신청 여정에 철회 이벤트를 낸다. MessageId 세대는 드라이버가 신청 문서로 정한다.

    철회는 명령에 신청 번호가 있을 때만, 만료는 명령에 없으면 동의 문서의 신청 번호로 낸다.
    """
    application_id = payload.get("application_id")
    if not application_id and reason == "consent_expired":
        application_id = doc.get("application_id")
    if not application_id:
        return None
    consent_id = doc.get("consent_id") or doc["id"]
    body = {"kind": "withdrawn", "application_id": application_id, "consent_id": consent_id, "requested_by": by,
            "reason": reason}
    envelope = Envelope(JOURNEY_QUEUE, body, f"{application_id}:withdrawn:{consent_id}", session_id=application_id)
    return Command("send", "withdrawn", body, f"withdrawn:{consent_id}", envelope)


def _outcome(before: Mapping[str, Any], step: ConsentStep, event: ConsentEvent, changed: bool) -> str:
    """기존 결과 어휘: raised | started | retried | ignored (invalid·unknown은 드라이버가 정한다)."""
    lc = before.get("lifecycle")
    if not isinstance(lc, dict):
        if before.get("status") == "granted":
            return "started"
        return "retried" if changed else "ignored"
    if lc.get("state") == "waiting":
        return "raised" if changed or step.commands or event.kind == "command" else "ignored"
    if changed:
        return "retried"
    return "raised" if step.commands else "ignored"


class ConsentDriver:
    """동의 상태 기계를 Cosmos ETag로 저장하고 명령을 실행한다. 버스가 없으면(pause) 철회 알림은 신청 outbox에만 넣는다."""

    def __init__(
        self,
        deps: Deps,
        bus: BusSender | None,
        clock: Callable[[], datetime],
        sleep: Callable[[float], None] = time.sleep,
        *,
        activities: Mapping[str, Callable[[Deps, dict], Any]] | None = None,
    ) -> None:
        self.deps, self.bus, self.clock, self.sleep = deps, bus, clock, sleep
        self.activities = CONSENT_ACTIVITIES if activities is None else activities

    def handle(self, consent_id: str, event: ConsentEvent) -> str:
        """raised | started | retried | unknown | ignored | invalid."""
        cmd = None
        if event.kind == "command":
            try:
                cmd = UsdConsentCommand.model_validate(event.payload or {})
            except ValidationError as e:
                log.warning("잘못된 동의 명령 폐기: %s", e.errors(include_input=False)[:3])
                return "invalid"
            if cmd.consent_id != consent_id or event.action not in (None, cmd.action):
                return "invalid"
            event = ConsentEvent("command", cmd.action, cmd.model_dump(mode="json", exclude_none=True))
        store = self.deps.store
        for _ in range(SAVE_ATTEMPTS):
            consent = store.read(CONSENTS, consent_id, consent_id)
            if consent is None:
                return "unknown"
            if cmd is not None and (product_tags(consent) != product_tags(event.payload)
                                    or cmd.application_id and cmd.application_id != consent.get("application_id")):
                return "invalid"
            step = consent_transition(consent, event, self.clock())
            changed = step.consent != consent
            if changed and not store.replace(CONSENTS, step.consent, consent.get("_etag")):
                continue
            outcome = _outcome(consent, step, event, changed)
            self._run(consent_id, step.commands)
            return outcome
        raise Conflict(f"{CONSENTS}/{consent_id}: 동시 수정 충돌")

    # ---- 명령 실행 ----

    def _run(self, consent_id: str, commands: list[Command]) -> None:
        # 신청 철회를 먼저 알려 여정이 바로 멈추게 한다. 그다음 안내·삭제를 순서대로 실행한다.
        # 철회 기록이 실패해도 삭제는 진행하고, 마지막에 다시 던져 명령 재전달로 철회만 다시 낸다.
        failure: Exception | None = None
        for cmd in commands:
            if cmd.mode == "send" and cmd.envelope is not None:
                try:
                    self._withdraw(consent_id, cmd.envelope)
                except Exception as e:  # noqa: BLE001 - 아래에서 다시 던진다
                    failure = e
        for cmd in commands:
            if cmd.mode != "inline":
                continue
            if cmd.step == "delete_consent_data":
                self._delete(consent_id, cmd)
            else:
                self._notice(consent_id, cmd.payload)
        if failure is not None:
            raise failure

    def _notice(self, consent_id: str, payload: dict) -> bool:
        try:
            self.activities["send_consent_notice"](self.deps, deepcopy(payload))
        except Exception as e:  # noqa: BLE001 - 안내 실패가 만료 처리를 막지 않는다
            log.warning("동의 안내 실패 ref=%s kind=%s reason=%s", _ref(consent_id), payload.get("kind"),
                        type(e).__name__)
            return False
        return True

    def _delete(self, consent_id: str, cmd: Command) -> None:
        payload = cmd.payload
        reason = payload["reason"]
        ended = {"action": cmd.token.partition(":")[2], "by": payload["requested_by"]}
        try:
            result = self._with_retry(lambda: self.activities["delete_consent_data"](self.deps, deepcopy(payload)))
        except Exception as e:  # noqa: BLE001 - 증명은 미완료로 남는다. 명령으로 다시 시작할 수 있다
            log.warning("동의 삭제 실패 ref=%s reason=%s", _ref(consent_id), type(e).__name__)
            self._finish(consent_id, ended, "deletion_failed",
                         {"status": "deletion_failed", "reason": reason, "error": str(e)[:300]})
            return
        reason = (result or {}).get("reason", reason)
        notice = {**product_tags(payload), "consent_id": payload["consent_id"], "kind": "deletion"}
        sent = self._notice(consent_id, notice)
        self._finish(consent_id, ended, "deleted",
                     {"status": "deleted", "reason": reason, "notice": "sent" if sent else "failed"})

    def _finish(self, consent_id: str, ended: dict, state: str, result: dict) -> None:
        def mark(doc: dict[str, Any]) -> bool | None:
            lc = doc.get("lifecycle")
            # 다른 처리자가 이미 마무리했거나 다른 사유로 다시 걸었으면 덮지 않는다.
            if not isinstance(lc, dict) or lc.get("state") != "deleting" or lc.get("ended") != ended:
                return False
            lc.update(state=state, wake_at=None, result=result)
            return None

        update_doc(self.deps.store, CONSENTS, consent_id, consent_id, mark, SAVE_ATTEMPTS)

    def _with_retry(self, fn: Callable[[], T]) -> T:
        # 5초 간격 3회 재시도.
        for attempt in range(1, INLINE_ATTEMPTS + 1):
            try:
                return fn()
            except Exception:
                if attempt == INLINE_ATTEMPTS:
                    raise
                self.sleep(INLINE_BACKOFF_S)
        raise AssertionError("unreachable")

    def _withdraw(self, consent_id: str, envelope: Envelope) -> None:
        """진행 중인 신청의 run.outbox에 철회 봉투를 넣고, 버스가 있으면 보낸다(스펙 5.5b)."""
        application_id = envelope.body["application_id"]

        def add(doc: dict[str, Any]) -> bool | None:
            run = doc.get("run")
            if not isinstance(run, dict) or run.get("phase") == "done":
                return False
            item = Envelope(envelope.queue, envelope.body, run_message_id(doc, "withdrawn", consent_id),
                            session_id=application_id).to_dict()
            outbox = list(run.get("outbox") or [])
            if any(i.get("message_id") == item["message_id"] for i in outbox):
                return False
            run["outbox"] = [*outbox, item]
            return None

        doc = update_doc(self.deps.store, APPLICATIONS, application_id, application_id, add, SAVE_ATTEMPTS)
        if self.bus is None or doc is None or not isinstance(doc.get("run"), dict):
            return
        try:
            JourneyDriver(self.deps, self.bus, self.clock).flush_outbox(application_id)
        except Exception as e:  # noqa: BLE001 - outbox에 남았으니 job-wake가 다시 보낸다
            log.warning("신청 철회 전송 실패(outbox 대기): %s reason=%s", application_id, type(e).__name__)
