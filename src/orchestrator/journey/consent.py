"""동의 수명주기: 만료 타이머, 갱신 안내, 삭제와 삭제 증명.

수명주기 상태는 동의 문서의 `lifecycle`에 두고 `journey.consent_graph`의 상태 기계가 진행한다.
명령은 inbox(`consent_commands`)와 `consent` 큐로 들어온다(스펙 5.5b).
끝나면 원천 데이터(Blob), 목업 동의 레지스트리, Foundry 대화·컨테이너(와 분석가 Sandbox)를 지우고
삭제 증명(deletion_proofs, id = consent_id)을 남긴다. 신청 문서(판단 기록)는 남긴다.
"""

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from agents.notices import RETAINED, consent_facts, write_notice
from agents.sandbox import is_sandbox_target
from journey.activities import ENDED_CONSENT, TOPIC_CONSENT, Deps, raw_container, retry_purpose_end, update_doc
from shared.deletion import proof_is_current
from shared.errors import safe_error
from shared.product_context import product_tags

log = logging.getLogger("journey.consent")
PROOFS_CONTAINER = "deletion_proofs"
# sweep이 원천 쓰기 없이 끝난 동의의 삭제를 다시 시도하는 상한(증명 attempts 기준). 이후는 운영자 명령으로 처리한다.
MAX_SWEEP_DELETION_ATTEMPTS = 20
# 끝나지 않았다고 표시된 시도라도 이보다 오래되면 작업자가 죽은 것으로 보고 펜스를 푼다. 안전 조건이 아니라
# "그 작업자가 끝났다"를 보장하는 여유다(워커 메시지 잠금 갱신 상한 30분, sweep 시도 상한 안).
FENCE_STALE_AFTER = timedelta(hours=1)
# 끝낸 동작 → (삭제 사유, 계기)
_END = {"revoke": ("revoked", "revoke"), "expire_now": ("expired", "expire_now"), "timer": ("expired", "timer"),
        "purpose_end": ("purpose_ended", "purpose_end")}
_EVENTS = {"expired": "consent.expired", "revoked": "consent.revoked", "purpose_ended": "consent.purpose_ended"}
# 끝난 상태 → 삭제 요청이 남지 않았을 때 쓰는 계기
_TRIGGERS = {"revoked": "revoke", "purpose_ended": "purpose_end"}


class IncompleteDeletion(RuntimeError):
    """일부 항목을 지우지 못했거나 삭제를 확인하지 못했다. 증명은 미완료로 남고 재시도한다."""


def _item(kind: str, target: str, outcome: str, verified: bool, detail: str | None = None) -> dict[str, Any]:
    return {"kind": kind, "target": target, "outcome": outcome, "verified": verified, "detail": detail}


def _error(e: Exception) -> str:
    return safe_error(e, limit=200)


def _delete_raw(deps: Deps, container: str, *, fence_writers: bool = False) -> dict[str, Any]:
    try:
        outcome = "deleted" if deps.raw.delete_container(container) else "absent"
        # 삭제 중인 컨테이너는 잠시 빈 채로 보이므로 없음(None)과 빈 목록 모두 삭제 확인이다.
        remaining = deps.raw.manifest(container)
        return _item("raw_container", container, outcome, remaining is None if fence_writers else not remaining)
    except Exception as e:  # noqa: BLE001 - 항목 실패는 증명에 남기고 재시도한다
        return _item("raw_container", container, "failed", False, _error(e))


def _revoke_registry(deps: Deps, consent_id: str) -> dict[str, Any]:
    try:
        outcome = deps.mock.revoke(consent_id)
        return _item("consent_registry", consent_id, outcome, outcome == "revoked",
                     "tombstone_acknowledged" if outcome == "revoked" else None)
    except Exception as e:  # noqa: BLE001
        return _item("consent_registry", consent_id, "failed", False, type(e).__name__)


def _verified_item(item: dict) -> bool:
    # Completed legacy proofs remain history; don't reuse a bare 404 or unspecified 2xx to finish a new proof.
    return item["verified"] and (item["kind"] != "consent_registry" or
                                 item["outcome"] == "revoked" and item.get("detail") == "tombstone_acknowledged")


def start_raw_repair(deps: Deps, cid: str, container: str) -> None:
    def mark(doc: dict) -> None:
        doc["raw_repair_generation"] = doc.get("raw_repair_generation", 0) + 1
        doc.update(raw_repair_pending=True, deletion_complete=False)

    consent = update_doc(deps.store, "consents", cid, cid, mark)
    if consent:
        try:
            _repair_raw(deps, consent, container)
        except Exception as exc:  # The sweep owns the persisted repair; do not restart servicing.
            log.warning("Raw deletion checkpoint deferred: %s (%s)", cid, type(exc).__name__)


def _repair_raw(deps: Deps, consent: dict, container: str) -> bool:
    """The consent marker survives worker loss, including between consent and proof writes."""
    cid, generation = consent["id"], consent["raw_repair_generation"]

    def invalidate(proof: dict) -> bool | None:
        if proof.get("raw_repair_generation", 0) >= generation:
            return False
        proof.update(complete=False, raw_repair_generation=generation)
        raw = next(i for i in proof["items"] if i["kind"] == "raw_container")
        raw.update(verified=False, outcome="pending", detail="late_write")

    update_doc(deps.store, PROOFS_CONTAINER, cid, cid, invalidate)
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    if not proof or proof.get("raw_repair_generation") != generation:
        return False
    raw = next(i for i in proof["items"] if i["kind"] == "raw_container")
    needs_verification = not raw["verified"]
    if needs_verification:
        raw = _delete_raw(deps, container, fence_writers=bool(consent.get("raw_write_count")))
        proof["items"] = [raw if i["kind"] == "raw_container" else i for i in proof["items"]]
    complete = (not consent.get("foundry_repair_pending") and not consent.get("assessment_runs")
                and all(_verified_item(i) for i in proof["items"]))
    if needs_verification or proof["complete"] != complete:
        proof["complete"] = complete
        proof["attempts"] = proof.get("attempts", 0) + 1
        proof["deleted_at"] = deps.clock().isoformat()
        if proof["complete"] and not proof.get("event_published"):
            _publish_ended(deps, proof)
        if not deps.store.replace(PROOFS_CONTAINER, proof, proof["_etag"]):
            return False

    def finish(doc: dict) -> bool | None:
        if doc.get("raw_repair_generation") != generation or not doc.get("raw_repair_pending"):
            return False
        outcome = raw["outcome"] if raw["verified"] else "failed"
        history = doc.setdefault("late_cleanup", [])
        last = history[-1] if history else {}
        if (last.get("generation"), last.get("outcome")) != (generation, outcome):
            history.append({"kind": "raw_container", "target": container, "outcome": outcome,
                            "generation": generation, "at": deps.clock().isoformat()})
        if raw["verified"]:
            doc.update(raw_repair_pending=False, deletion_complete=proof["complete"] and not doc.get("foundry_repair_pending"))
            if proof["complete"] or not doc.get("deletion_request"):
                _finish_writes(doc)

    update_doc(deps.store, "consents", cid, cid, finish)
    return raw["verified"]


def _finish_writes(doc: dict) -> None:
    if doc.get("deletion_request") and not any(n["kind"] == "deletion" for n in doc.get("notices", [])):
        doc["deletion_notice_pending"] = True
    doc["raw_write_count"] = 0


def repair_foundry(deps: Deps, consent: dict) -> None:
    try:
        delete_consent_data(deps, _deletion_request(deps, consent))
    except IncompleteDeletion:
        pass  # The timer retries the persisted targets, not the assessment.


def _deletion_request(deps: Deps, consent: dict) -> dict:
    cid = consent["id"]
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid) or {}
    return consent.get("deletion_request") or {
        "consent_id": cid, "reason": consent["status"],
        "trigger": proof.get("trigger", _TRIGGERS.get(consent["status"], "timer")),
        "requested_by": proof.get("requested_by", "system"),
    }


def _retry_deletion(deps: Deps, consent: dict, ref: str) -> None:
    """원천 쓰기 없이 끝난 동의의 삭제 미완료(등록부 철회·대화 삭제 실패)를 상한까지 다시 지운다."""
    cid = consent["id"]
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid) or {}
    if proof_is_current(consent, proof):
        # 증명은 끝났는데 동의 문서 표시만 남은 경우다. 다시 지우지 않고 표시만 맞춘다.
        update_doc(deps.store, "consents", cid, cid,
                   lambda doc: doc.update(deletion_complete=True) if proof_is_current(doc, proof) else False)
    elif proof.get("attempts", 0) >= MAX_SWEEP_DELETION_ATTEMPTS and not _fence_released(deps, consent, proof):
        log.warning("deletion_retry_exhausted ref=%s", ref)
        return
    else:
        delete_consent_data(deps, _deletion_request(deps, consent))
    send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})


def _fence_released(deps: Deps, consent: dict, proof: dict) -> bool:
    """After the attempt cap, keep releasing stale fences (no remote calls) when only the fence is left."""
    if not proof.get("foundry_inventory_pending") or not all(i.get("verified") for i in proof.get("items", [])):
        return False
    return not _release_stale_fences(deps, consent).get("assessment_runs")


def sweep_raw_repairs(deps: Deps) -> int:
    """삭제 복구 대상을 하나씩 다시 처리한다. 살펴본 동의 수를 돌려준다."""
    ids = list(deps.store.pending_raw_repairs())
    for cid in ids:
        ref = hashlib.sha256(cid.encode()).hexdigest()[:12]
        try:
            consent = deps.store.read("consents", cid, cid)
            if not consent:
                continue
            if consent.get("purpose_end_pending"):
                try:
                    retry_purpose_end(deps, cid)
                except Exception as exc:  # 대기 해제 실패가 이미 종료된 동의의 삭제 복구를 막지 않는다.
                    log.warning("purpose_end_deferred ref=%s reason=%s", ref, type(exc).__name__)
            if consent.get("status") not in ENDED_CONSENT:
                continue
            if consent.get("foundry_repair_pending"):
                repair_foundry(deps, consent)
            elif consent.get("raw_write_count") and consent.get("deletion_request"):
                delete_consent_data(deps, consent["deletion_request"])
                send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})
            elif consent.get("raw_repair_pending"):
                if not _repair_raw(deps, consent, consent.get("raw_container") or raw_container(cid)):
                    log.warning("raw_repair_deferred ref=%s reason=unverified", ref)
            elif consent.get("deletion_complete") is False:
                _retry_deletion(deps, consent, ref)
            elif consent.get("deletion_notice_pending"):
                send_consent_notice(deps, {"consent_id": cid, "kind": "deletion"})
        except Exception:  # Per-item retry: never log raw SDK errors or block the rest of the scan.
            log.warning("raw_repair_deferred ref=%s reason=checkpoint", ref)
    return len(ids)


def _delete_conversation(deps: Deps, conversation_id: str) -> dict[str, Any]:
    if deps.agents is None:
        return _item("conversation", conversation_id, "failed", False, "agents_disabled")
    runner: Any = deps.agents
    try:
        outcome = str(runner.delete_conversation(conversation_id))
    except Exception:  # noqa: BLE001
        outcome = "failed"
    try:
        exists = runner.conversation_exists(conversation_id)
    except Exception:  # noqa: BLE001
        exists = None
    detail = "verify_failed" if exists is None else None
    return _item("conversation", conversation_id, outcome, outcome in ("deleted", "absent") and exists is False, detail)


def _container_kind(target: str) -> str:
    return "sandbox" if is_sandbox_target(target) else "container"


def _delete_container(deps: Deps, container: dict[str, Any]) -> dict[str, Any]:
    target = container["id"]
    kind = _container_kind(target)
    if container.get("deleted"):
        return _item(kind, target, "deleted", True, "deleted_after_run")
    # Sandbox 대상은 SandboxRunner가, 그 밖은 Foundry 컨테이너 API가 지운다. 항목 모양은 같고 kind만 다르다.
    runner: Any = deps.sandbox if kind == "sandbox" else deps.agents
    if runner is None:
        return _item(kind, target, "failed", False, "sandbox_disabled" if kind == "sandbox" else "agents_disabled")
    delete, probe = ((runner.delete, runner.exists) if kind == "sandbox"
                     else (runner.delete_container, getattr(runner, "container_exists", None)))
    try:
        if delete(target):
            return _item(kind, target, "deleted", True)
        # A prior DELETE may have succeeded before its proof lost an ETag race.
        if probe is not None and probe(target) is False:
            return _item(kind, target, "absent", True)
    except Exception:  # noqa: BLE001
        pass
    return _item(kind, target, "failed", False)


def _proof_summary(proof: dict[str, Any]) -> dict[str, Any]:
    return {"proof_id": proof["id"], "complete": proof["complete"], "reason": proof["reason"]}


def _publish_ended(deps: Deps, proof: dict[str, Any]) -> None:
    if deps.events is None:
        proof["event_error"] = "servicebus_disabled"
        return
    kind = _EVENTS[proof["reason"]]
    consent = deps.store.read("consents", proof["consent_id"], proof["consent_id"])
    if (not consent or consent.get("assessment_runs")
            or proof.get("foundry_generation", 0) != consent.get("foundry_generation", 0)
            or proof.get("raw_repair_generation", 0) != consent.get("raw_repair_generation", 0)):
        return
    message = {
        **product_tags(consent),
        "type": kind,
        "consent_id": proof["consent_id"],
        "application_id": proof["application_id"],
        "proof_id": proof["id"],
        "deleted_at": proof["deleted_at"],
    }
    try:
        deps.events.publish(TOPIC_CONSENT, message, f"{kind}:{proof['consent_id']}")
        proof["event_published"], proof["event_error"] = True, None
    except Exception as e:  # noqa: BLE001 - 알림 실패가 삭제를 무효로 하지 않는다
        proof["event_error"] = _error(e)


def _classify_fences(consent: dict, now: datetime) -> tuple[list[str], list[str]]:
    """Split a consent's fences into (stale, legacy). A fresh registered fence is in neither."""
    meta = consent.get("assessment_run_meta", {})
    stale: list[str] = []
    legacy: list[str] = []
    for run in consent.get("assessment_runs", []):
        entry = meta.get(run)
        try:
            registered = entry["targets"] == "registered"
            age = now - datetime.fromisoformat(entry["started_at"])
        except (KeyError, TypeError, ValueError):
            legacy.append(run)
            continue
        if not registered:
            legacy.append(run)
        elif age >= FENCE_STALE_AFTER:
            stale.append(run)
    return stale, legacy


def _release_stale_fences(deps: Deps, consent: dict) -> dict:
    """Release fences left by a dead worker. Their targets were registered before any data was sent, so no remote call is needed.

    A fence without the registered marker predates pre-registration: it is never released here.
    """
    now = deps.clock()
    stale, legacy = _classify_fences(consent, now)
    if legacy:
        log.warning("fence_legacy_pending ref=%s", hashlib.sha256(consent["id"].encode()).hexdigest()[:12])
    if not stale:
        return consent

    def release(doc: dict) -> bool | None:
        done = _classify_fences(doc, now)[0]
        if not done:
            return False
        runs, meta = doc["assessment_runs"], doc.get("assessment_run_meta", {})
        for r in done:
            runs.remove(r)
            meta.pop(r, None)
        doc.setdefault("fence_reconciliations", []).append({"runs": done, "reason": "stale", "at": now.isoformat()})

    return update_doc(deps.store, "consents", consent["id"], consent["id"], release) or consent


def delete_consent_data(deps: Deps, payload: dict[str, Any]) -> dict[str, Any]:
    """동의로 모은 데이터를 지우고 삭제 증명을 남긴다. 완료된 증명이 있으면 그대로 돌려준다."""
    consent_id = payload["consent_id"]
    existing = deps.store.read(PROOFS_CONTAINER, consent_id, consent_id)
    current = deps.store.read("consents", consent_id, consent_id)
    if product_tags(payload) and (not current or product_tags(current) != product_tags(payload)):
        raise ValueError("Deletion request does not match consent")
    if existing and current and current.get("raw_repair_pending"):
        if not _repair_raw(deps, current, current.get("raw_container") or raw_container(consent_id)):
            raise IncompleteDeletion(f"Raw repair pending: {consent_id}")
        existing = deps.store.read(PROOFS_CONTAINER, consent_id, consent_id)
        current = deps.store.read("consents", consent_id, consent_id)
    if proof_is_current(current, existing):
        return _proof_summary(existing)
    now = deps.clock().isoformat()

    def mark(consent: dict[str, Any]) -> None:
        # 먼저 끝난 상태로 표시해야 늦게 끝난 에이전트 실행이 남긴 대화도 바로 지워진다.
        if consent.get("status") not in ENDED_CONSENT:
            consent["status"], consent["ended_at"] = payload["reason"], now
        consent["deletion_proof_id"] = consent_id
        if consent.get("raw_write_count") or consent.get("assessment_runs") or consent.get("foundry_repair_pending"):
            consent.setdefault("deletion_request", {**product_tags(consent), **{
                k: payload[k] for k in ("consent_id", "reason", "trigger", "requested_by")}})

    consent = update_doc(deps.store, "consents", consent_id, consent_id, mark)
    if consent is None:
        raise LookupError(f"동의 문서 없음: {consent_id}")
    if consent.get("assessment_runs"):
        consent = _release_stale_fences(deps, consent)
    container = consent.get("raw_container") or raw_container(consent_id)
    steps: list[tuple[str, str, Callable[[], dict[str, Any]]]] = [
        ("consent_registry", consent_id, lambda: _revoke_registry(deps, consent_id))
    ]
    steps += [("conversation", c, partial(_delete_conversation, deps, c)) for c in consent.get("foundry_conversations", [])]
    steps += [(_container_kind(c["id"]), c["id"], partial(_delete_container, deps, c))
              for c in consent.get("foundry_containers", [])]
    if existing is None:
        # Both the lifecycle and the sweep can start here. Only the first manifest survives.
        manifest = deps.raw.manifest(container) or []
        application_id = consent.get("application_id")
        pending = [_item("raw_container", container, "pending", False)]
        pending.extend(_item(kind, target, "pending", False) for kind, target, _ in steps)
        deps.store.create_if_absent(PROOFS_CONTAINER, {
            **product_tags(consent),
            "id": consent_id, "consent_id": consent_id, "application_id": application_id,
            "applicant_id": consent.get("applicant_id"), "reason": consent["status"],
            "trigger": payload["trigger"], "requested_by": payload["requested_by"], "deleted_at": now,
            "items": pending, "manifest": manifest,
            "manifest_sha256": hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
            "retained": ([{"kind": "application_record", "target": f"applications/{application_id}", "note": RETAINED}]
                         if application_id else []),
            "complete": False, "attempts": 0, "raw_repair_generation": consent.get("raw_repair_generation", 0),
            "foundry_inventory_pending": bool(consent.get("assessment_runs")),
            "event_published": False, "event_error": None,
        })
        existing = deps.store.read(PROOFS_CONTAINER, consent_id, consent_id)
        if not existing:
            raise IncompleteDeletion(f"Deletion checkpoint unavailable: {consent_id}")
        if proof_is_current(deps.store.read("consents", consent_id, consent_id), existing):
            return _proof_summary(existing)
    if (existing.get("raw_repair_generation", 0) > consent.get("raw_repair_generation", 0)
            or existing.get("foundry_generation", 0) > consent.get("foundry_generation", 0)):
        raise IncompleteDeletion(f"Deletion generation changed: {consent_id}")
    done = {(i["kind"], i["target"]): i for i in existing["items"] if _verified_item(i)}
    items = [_delete_raw(deps, container, fence_writers=bool(consent.get("raw_write_count")))]
    items += [done.get((kind, target)) or run() for kind, target, run in steps]
    inventory_pending = bool(consent.get("assessment_runs"))
    proof = dict(existing, items=items, complete=not inventory_pending and all(i["verified"] for i in items),
                 foundry_inventory_pending=inventory_pending,
                 foundry_generation=consent.get("foundry_generation", 0), deleted_at=now,
                 attempts=existing.get("attempts", 0) + 1, raw_repair_generation=consent.get("raw_repair_generation", 0))
    if proof["complete"] and not proof.get("event_published"):
        _publish_ended(deps, proof)
    if not deps.store.replace(PROOFS_CONTAINER, proof, existing["_etag"]):
        raise IncompleteDeletion(f"Deletion proof changed: {consent_id}")

    def finish(doc: dict[str, Any]) -> bool | None:
        if (doc.get("raw_repair_generation", 0) != proof["raw_repair_generation"]
                or doc.get("foundry_generation", 0) != proof["foundry_generation"]):
            return False
        if proof["complete"]:
            doc.pop("foundry_repair_pending", None)
            _finish_writes(doc)
        doc["deletion_complete"] = proof["complete"] and not doc.get("raw_repair_pending")

    final = update_doc(deps.store, "consents", consent_id, consent_id, finish)
    if final and (final.get("raw_repair_pending") or proof["complete"] and not proof_is_current(final, proof)):
        raise IncompleteDeletion(f"Raw repair pending: {consent_id}")
    if not proof["complete"]:
        failed = [f"{i['kind']}:{i['target']}" for i in items if not i["verified"]]
        raise IncompleteDeletion(f"삭제 미완료 {consent_id}: {', '.join(failed)}")
    return _proof_summary(proof)


def _notice_summary(entry: dict[str, Any]) -> dict[str, Any]:
    return {"kind": entry["kind"], "source": entry["source"], "title": entry["title"]}


def send_consent_notice(deps: Deps, payload: dict[str, Any]) -> dict[str, Any]:
    """갱신 예정·삭제 완료 안내문을 써서 동의 문서 notices에 남긴다(발송은 시뮬레이션)."""
    consent_id, kind = payload["consent_id"], payload["kind"]
    consent = deps.store.read("consents", consent_id, consent_id)
    if consent is None:
        raise LookupError(f"동의 문서 없음: {consent_id}")

    def sent_deletion(doc: dict[str, Any]) -> dict[str, Any] | None:
        return next((n for n in doc.get("notices", []) if n["kind"] == "deletion"), None)

    if product_tags(payload) and product_tags(consent) != product_tags(payload):
        raise ValueError("Notice request does not match consent")
    proof = prior = None
    if kind == "deletion":
        proof = deps.store.read(PROOFS_CONTAINER, consent_id, consent_id)
        if not proof_is_current(consent, proof):
            raise LookupError(f"완료된 삭제 증명 없음: {consent_id}")
        if (prior := sent_deletion(consent)) is not None and not consent.get("deletion_notice_pending"):
            return _notice_summary(prior)
    if prior is not None:
        entry = prior
    else:
        notice = write_notice(consent_facts(kind, consent, proof=proof), runner=deps.agents, model=deps.notice_model)
        entry = {"kind": kind, "at": deps.clock().isoformat(), **notice.as_dict()}

    def append(doc: dict[str, Any]) -> bool | None:
        if kind == "deletion" and not proof_is_current(doc, proof):
            raise LookupError(f"완료된 삭제 증명 없음: {consent_id}")
        if kind == "deletion":
            pending = doc.pop("deletion_notice_pending", False)
            if sent_deletion(doc) is not None:
                return bool(pending)
        doc.setdefault("notices", []).append(entry)
        return None

    update_doc(deps.store, "consents", consent_id, consent_id, append)
    return _notice_summary(entry)


CONSENT_ACTIVITIES: dict[str, Callable[[Deps, Any], Any]] = {
    f.__name__: f for f in (delete_consent_data, send_consent_notice)
}
