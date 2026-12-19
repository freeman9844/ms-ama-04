"""Durable → Service Bus 컷오버 이전 스크립트(스펙 5.9). job-wake를 `python -m runtime cutover`로 한 번 돌려 실행한다.

Cosmos는 Private Endpoint 뒤에 있어 VNet 안(job-wake, runtime 이미지)에서만 돈다(판정 R17). 진행 중인 Durable 인스턴스를
옮기지 않고 Cosmos 문서에서 새 상태(`run`, `lifecycle`)를 다시 만든다.
- 심사역 대기(awaiting_officer·escalated) 신청: `sla`로 `run`(phase=officer)과 `wake_at`을 채운다.
- 처리 중간(received~assessed) 신청: failed(error.stage=cutover)로 끝내고 재시작 start를 outbox에 넣는다.
  기존 should_start 규칙(실패 뒤 재시작)으로 드라이버가 세대를 올려 처음 단계부터 다시 시작한다(판정 R12).
  outbox는 job-wake가 1분 뒤 보낸다.
- 살아 있는 동의(granted): 만료·목적 종료·갱신 안내로 `lifecycle`과 `wake_at`을 채운다.
Durable 인스턴스 종료와 함수 앱 중지는 이 스크립트 전에 운영 도구(`python -m ops cutover`)가 한다(판정 R18).
"""
from copy import deepcopy
from datetime import datetime
from typing import Any, Protocol

from journey.entry import parse_start
from journey.graph import _new_run, generation_of
from journey.models import Status, new_lifecycle, renewal_at
from runtime.bus import Envelope

APPLICATIONS = "applications"
CONSENTS = "consents"
JOURNEY_QUEUE = "journey"
OFFICER = (Status.AWAITING_OFFICER.value, Status.ESCALATED.value)
MID_PIPELINE = tuple(s.value for s in (Status.RECEIVED, Status.CONSENT_GRANTED, Status.DATA_ASSEMBLED,
                                       Status.DATA_INCOMPLETE, Status.UNDERWRITTEN, Status.ASSESSED))
LIVE_CONSENT = "granted"
# 시작 요청 중 신청 문서에 그대로 남는 선택 필드. sla_hours·close_hours는 심사역 대기 전에는 문서에 없어 기본값으로 시작한다.
_OPTIONAL_START = ("submitted_at", "source", "run_id")


class Store(Protocol):
    def without_field(self, container: str, field: str) -> list[dict[str, Any]]: ...
    def replace(self, container: str, document: dict[str, Any], etag: str | None) -> bool: ...


def _counts() -> dict[str, int]:
    return {"officer": 0, "restarted": 0, "unrestartable": 0, "consents": 0, "conflicts": 0}


def _officer_run(doc: dict[str, Any]) -> dict[str, Any]:
    sla = doc["sla"]
    # 판정 R6: SLA 상향·미결 종료 시각을 다시 계산하려고 시작 요청 값을 run에 둔다.
    run = _new_run(sla["hours"], sla["close_hours"])
    run.update(phase="officer", token="await_officer:1", wake_at=sla["deadline"],
               wake_kind="close" if sla.get("escalated") else "sla")
    return run


def _start_body(doc: dict[str, Any]) -> dict[str, Any]:
    body = {k: doc.get(k) for k in ("application_id", "applicant_id", "product_version", "currency", "language",
                                     "requested_amount_cents", "requested_tenor_months")}
    body["auto_adjust_consent"] = doc.get("auto_adjust") is not None
    body.update({k: doc[k] for k in _OPTIONAL_START if doc.get(k) is not None})
    return body


def _restart(doc: dict[str, Any], now: datetime) -> bool:
    """신청을 failed로 끝내고 재시작 start를 outbox에 넣는다. 시작 요청으로 다시 만들 수 없으면 실패로만 끝낸다."""
    at = now.isoformat()
    doc["error"] = {"stage": "cutover", "message": "Durable 전환: 처음 단계부터 다시 시작"}
    doc["status"] = Status.FAILED.value
    doc["updated_at"] = at
    doc.setdefault("timeline", []).append({"status": Status.FAILED.value, "at": at})
    body = _start_body(doc)
    app_id = doc["application_id"]
    restartable = parse_start(body) is not None
    outbox = []
    if restartable:
        # 드라이버가 재시작하며 세대를 generation_of(doc) + 1로 올린다. 보내는 쪽이 같은 세대로 MessageId를 만든다(R12).
        envelope = Envelope(JOURNEY_QUEUE, body, f"start:{app_id}~g{generation_of(doc) + 1}", session_id=app_id)
        outbox.append(envelope.to_dict())
    # phase=done이어야 드라이버가 재시작할 수 있는 실패 신청으로 본다(driver._restartable).
    doc["run"] = {"phase": "done", "outbox": outbox}
    return restartable


def _lifecycle(doc: dict[str, Any]) -> dict[str, Any]:
    lc = new_lifecycle(datetime.fromisoformat(doc["expires_at"]))
    if any(isinstance(n, dict) and n.get("kind") == "renewal" for n in doc.get("notices") or []):
        lc["reminded"] = True
    purpose_end = doc.get("purpose_end")
    if isinstance(purpose_end, dict) and purpose_end.get("delete_at"):
        # 목적 종료를 받은 동의는 갱신 안내를 보내지 않는다(consent_graph._wait와 같다).
        lc.update(delete_at=purpose_end["delete_at"], purposed=True, reminded=True)
    deadline = datetime.fromisoformat(lc["expires_at"])
    if lc["delete_at"]:
        deadline = min(deadline, datetime.fromisoformat(lc["delete_at"]))
    lc["wake_at"] = deadline.isoformat() if lc["reminded"] else renewal_at(
        datetime.fromisoformat(lc["expires_at"])).isoformat()
    return lc


def _save(store: Store, container: str, doc: dict[str, Any], counts: dict[str, int], key: str,
          dry_run: bool) -> None:
    if dry_run or store.replace(container, doc, doc.get("_etag")):
        counts[key] += 1
    else:
        counts["conflicts"] += 1


def migrate(store: Store, now: datetime, *, dry_run: bool = False) -> dict[str, int]:
    """Durable 시절 문서(`run`·`lifecycle` 없음)에 새 상태를 채운다. 다시 돌려도 이미 옮긴 문서는 건너뛴다.

    dry_run이면 바꿀 문서 수만 센다. 반환: officer·restarted·unrestartable·consents·conflicts 건수.
    """
    counts = _counts()
    for stored in store.without_field(APPLICATIONS, "run"):
        status = stored.get("status")
        doc = deepcopy(stored)
        if status in OFFICER and isinstance(doc.get("sla"), dict):
            doc["run"] = _officer_run(doc)
            _save(store, APPLICATIONS, doc, counts, "officer", dry_run)
        elif status in MID_PIPELINE:
            key = "restarted" if _restart(doc, now) else "unrestartable"
            _save(store, APPLICATIONS, doc, counts, key, dry_run)
    for stored in store.without_field(CONSENTS, "lifecycle"):
        if stored.get("status") != LIVE_CONSENT or not stored.get("expires_at"):
            continue
        doc = deepcopy(stored)
        doc["lifecycle"] = _lifecycle(doc)
        _save(store, CONSENTS, doc, counts, "consents", dry_run)
    return counts
