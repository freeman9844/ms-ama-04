"""차주별 연락 예약과 추심 제안·발송·재조정 결정 처리."""

import hashlib
import json
from copy import deepcopy
from datetime import date, timedelta
from typing import Any

from agents.collections import (
    MAX_CONTACTS_PER_7_DAYS,
    CollectionsContext,
    RepaymentCase,
    act,
    autonomy_for,
    build_proposal,
    fair_check,
    settle_proposal,
)
from agents.data_assembly import build_pseudonymizer
from agents.monitoring import week_window
from agents.pretranslate import load_case_raw
from agents.repayment import current_quoted_installment
from journey.activities import Deps, run_consent_agent
from journey.models import CollectionsDecision, RestructureDecision
from journey.monitoring_common import ALERTS, LOANS, WRITE_ATTEMPTS, _meta, _refresh_hold, log
from shared.product_context import is_usd

AUTO_SEND_REASON = "Auto-sent: first missed installment with a pre-approved script"
# _publish_case records these right after sending repayment.updated, so a subscriber that read first sees only them change.
PUBLISH_MARKS = ("event_published", "event_error")
_UNCOMPARED = {*PUBLISH_MARKS, "_etag", "_ts", "_rid", "_self", "_attachments", "_lsn"}


def _case_fields(doc: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in _UNCOMPARED}


def _save_proposal(deps: Deps, loan_id: str, case_id: str, doc: dict[str, Any], seen: dict[str, Any]) -> None:
    """Keep the proposal when only the publisher's send record changed; any other change still conflicts."""
    for _ in range(WRITE_ATTEMPTS):
        if deps.store.replace(ALERTS, doc, doc.get("_etag")):
            return
        current = deps.store.read(ALERTS, case_id, loan_id)
        if current is None or _case_fields(current) != _case_fields(seen):
            break
        doc = {**doc, **{k: current[k] for k in PUBLISH_MARKS if k in current}, "_etag": current.get("_etag")}
        seen = current
    raise RuntimeError(f"추심 제안 기록 충돌: {case_id}")


def _contacts_doc(deps: Deps, loan_id: str, replay_id: str) -> dict[str, Any]:
    cid = f"contacts-{replay_id}"
    return deps.store.read(ALERTS, cid, loan_id) or {
        **_meta(deps.store.read(LOANS, loan_id, loan_id)), "id": cid, "loan_id": loan_id, "replay_id": replay_id,
        "contacts": []}


def _contact_identity(item: dict[str, str]) -> str:
    # Preserve hashes in existing cap windows. A tagged pair cannot equal a modern string ref.
    ref = item.get("ref") or ["legacy_alert", item["alert_id"]]
    return hashlib.sha256(json.dumps([item["loan_id"], ref, item["by"], item["on"]]).encode()).hexdigest()


def _reserve_contact(deps, loan_id, entry):
    """Reserve before delivery: conflicting loans cannot both consume the last slot.

    A failed subsequent loan write may temporarily overcount, never permit an extra send.
    Only identities and dates (not messages, balances or currency) cross loan partitions.
    """
    if entry["status"] != "sent":
        return
    borrower = deps.store.read(LOANS, loan_id, loan_id)["applicant_id"]
    partition = "cap-" + hashlib.sha256(borrower.encode()).hexdigest()
    slot = _contact_identity(dict(entry, loan_id=loan_id))
    on = date.fromisoformat(entry["on"])
    ends = [on + timedelta(days=i) for i in range(7)]
    for _ in range(WRITE_ATTEMPTS):
        writes, prior = [], None
        for end in ends:
            key = f"{partition}:{end}"
            doc = deps.store.read(ALERTS, key, partition)
            if doc is None:
                if prior is None:
                    prior = deps.store.prior_contact_slots(borrower, (on - timedelta(days=6)).isoformat(),
                                                           ends[-1].isoformat())
                doc = dict(id=key, loan_id=partition, slots=sorted({_contact_identity(s) for s in prior if
                           (end - timedelta(days=6)).isoformat() <= s["on"] <= end.isoformat()}))
            if slot not in doc["slots"]:
                if len(doc["slots"]) >= MAX_CONTACTS_PER_7_DAYS:
                    entry.update(status="deferred", reason="weekly_limit")
                    return
                doc["slots"].append(slot)
                writes.append(doc)
        if not writes or deps.store.replace_batch(ALERTS, partition, writes):
            return
    raise RuntimeError("Borrower contact reservation conflict")


def _save_contacts(deps: Deps, contacts: dict[str, Any]) -> None:
    if not deps.store.replace_batch(ALERTS, contacts["loan_id"], [contacts]):
        raise RuntimeError(f"연락 기록 충돌: {contacts['id']}")


def _recorded(contacts: list[dict[str, Any]], contact: dict[str, Any]) -> bool:
    return any(c.get("ref") == contact["ref"] and c.get("by") == contact["by"] for c in contacts)


def _adjust_case(deps: Deps, loan_id: str, case_id: str, balance: int) -> bool:
    """Keep decided history. Retire an unsent quote before exposing a new balance."""
    for _ in range(WRITE_ATTEMPTS):
        doc = deps.store.read(ALERTS, case_id, loan_id)
        if doc is None:
            raise RuntimeError(f"추심 건 없음: {case_id}")
        proposal = doc.get("proposal")
        if contact := (proposal or {}).get("contact"):
            if not _recorded(_contacts_doc(deps, loan_id, doc["replay_id"])["contacts"], contact):
                proposal.update(contact=None, delivery_blocked="stale_quote")
        unsent = (doc["status"] in ("open", "proposal_pending", "superseded", "paid")
                  or bool((proposal or {}).get("delivery_blocked")))
        doc["balance_cents"] = balance
        if unsent:
            status = "superseded" if balance else "paid"
            if doc["status"] != "restructure_pending":
                doc["status"] = status
            if proposal and proposal["status"] in ("pending_officer", "superseded", "paid"):
                proposal["status"] = status
        if deps.store.replace(ALERTS, doc, doc.get("_etag")):
            return unsent and balance > 0
    raise RuntimeError(f"추심 잔액 기록 충돌: {case_id}")


def run_collections(deps: Deps, loan_id: str, case_id: str, *, replay_id: str | None = None) -> dict[str, Any] | None:
    """추심 에이전트 제안을 제안서로 저장한다. 단계 자율(autonomy_for)이 auto면 사전 승인 문구를 바로 보내고(by="agent"),
    아니면 심사역 승인을 기다린다(발송은 심사역 결정 뒤)."""
    doc = deps.store.read(ALERTS, case_id, loan_id)
    loan = deps.store.read(LOANS, loan_id, loan_id)
    if doc is None or loan is None or doc.get("kind") != "repayment_case":
        return None
    if replay_id is not None and (doc["replay_id"] != replay_id or (loan.get("monitoring") or {}).get("replay_id") != replay_id):
        return None
    if doc.get("collections") is not None:
        # 자동 발송 문서를 쓴 뒤 연락 기록 전에 실패했으면 재전달 때 기록한다(ref·by로 중복 제거).
        if (doc.get("proposal") or {}).get("decided_by") == "agent":
            _append_contact(deps, loan_id, case_id)
        return None
    if doc.get("status") in ("paid", "superseded"):
        return None
    seen = deepcopy(doc)
    contacts = _contacts_doc(deps, loan_id, doc["replay_id"])["contacts"]
    if not (is_usd(loan) and is_usd(doc)):
        raise ValueError("Collection case does not match loan product")
    raw = load_case_raw("loans", loan, deps.raw, lambda *_: None)
    if raw is None:
        raise ValueError("Missing USD collection sources")
    mask = build_pseudonymizer(deps.key(), *raw).mask
    case, now = RepaymentCase.from_doc(doc), deps.clock()
    prior = deps.store.prior_contact_slots(loan["applicant_id"], (case.contact_on - timedelta(days=6)).isoformat(),
                                          case.contact_on.isoformat())
    count = len({_contact_identity(s) for s in prior})
    ctx = CollectionsContext(case=case, contacts=contacts, now=now, mask=mask, borrower_contacts_7d=count)
    result = run_consent_agent(deps, loan["monitoring"]["consent_id"], act, ctx, model=deps.collections_model)
    escalation = [c for c in contacts if c.get("by") == "early_warning"]
    proposal = build_proposal(case, result.draft or {}, contacts, now, escalation, mask, borrower_contacts_7d=count)
    autonomy = autonomy_for(case, proposal, enabled=deps.collections_auto_send)
    status = "proposal_pending"
    if autonomy["mode"] == "auto":
        blocked = fair_check(contacts, case.contact_on, now)
        if blocked is None:
            settled = settle_proposal(proposal, "approve", text=None, include_hardship=None, reason=AUTO_SEND_REASON,
                                      contacts=contacts, now=now, officer_id="", case=case, by="agent")
            if settled.errors:
                blocked = "invalid_text"
            elif settled.contact["status"] != "sent":  # type: ignore[index]
                blocked = settled.contact["reason"]  # type: ignore[index]
            else:
                proposal, status = settled.proposal | {"contact": settled.contact}, "contacted"
        if blocked is not None:
            autonomy = {"mode": "officer", "reasons": [f"send_time_check:{blocked}"]}
    doc["proposal"] = {**proposal, "autonomy": autonomy}
    doc["collections"] = {
        "decision": result.decision,
        "reason": result.reason,
        "contacts": [],
        "record": result.record,
        "at": now.isoformat(),
    }
    doc["status"] = status
    # 재시도 때 collections가 있으면 다시 제안하지 않는다(에이전트를 두 번 부르지 않는다).
    _save_proposal(deps, loan_id, case_id, doc, seen)
    if status == "contacted":
        # 문서를 먼저 쓴 뒤 연락을 기록한다(심사역 승인과 같다). 교차 대출 한도에 걸리면 deferred가 된다.
        _append_contact(deps, loan_id, case_id)
    return doc["collections"]


def _decide_restructure(deps: Deps, msg: RestructureDecision) -> bool:
    for _ in range(WRITE_ATTEMPTS):
        doc = deps.store.read(ALERTS, msg.alert_id, msg.loan_id)
        request = (doc or {}).get("restructure")
        if not request or request.get("status") != "pending_officer":
            log.warning("대기 중인 재조정 요청 없음: %s", msg.alert_id)
            if request:
                # 재전달: 결정은 기록됐지만 대기 항목 갱신 전에 실패했을 수 있다. 다시 결정하지 않고 상태만 고친다.
                _refresh_hold(deps, msg.loan_id)
            return False
        status = "approved" if msg.decision == "approve" else "declined"
        request.update(
            status=status, officer_id=msg.officer_id, reason=msg.reason, decided_at=deps.clock().isoformat()
        )
        doc["status"] = f"restructure_{status}"  # type: ignore[index]
        if deps.store.replace(ALERTS, doc, doc.get("_etag")):  # type: ignore[arg-type, union-attr]
            break
    else:
        raise RuntimeError(f"동시 수정이 이어져 재조정 결정을 기록하지 못함: {msg.alert_id}")
    _refresh_hold(deps, msg.loan_id)
    return True


def _contact_day_if_current(deps: Deps, case: dict[str, Any]) -> date | None:
    loan = deps.store.read(LOANS, case["loan_id"], case["loan_id"]) or {}
    item = current_quoted_installment(loan, case)
    if item is None:
        return None
    mon = loan["monitoring"]
    if mon["processed_week"] >= case["week"]:
        return week_window(date.fromisoformat(mon["flow_start"]), mon["processed_week"])[1]
    return date.fromisoformat(case.get("as_of") or item["due_on"])


def _decide_collections(deps: Deps, msg: CollectionsDecision) -> bool:
    """추심 제안 승인·수정·반려. 추심 건 문서(제안·상태·재조정 요청)를 먼저 쓰고 연락을 기록한 뒤 대기 항목을 갱신한다.

    결정 오류(금지 표현 등)면 문서를 바꾸지 않는다. 제안이 이미 결정됐으면(큐 재전달) 다시 결정하지 않고 False를 돌려주되,
    앞선 처리가 문서를 쓴 뒤 실패했을 수 있으니 제안에 남긴 연락을 기록하고(ref·by로 중복 제거) 대기 항목을 갱신한다.
    """
    for _ in range(WRITE_ATTEMPTS):
        doc = deps.store.read(ALERTS, msg.case_id, msg.loan_id)
        proposal = (doc or {}).get("proposal")
        if (doc or {}).get("kind") != "repayment_case" or not proposal:
            log.warning("대기 중인 추심 제안 없음: %s", msg.case_id)
            return False
        if proposal.get("status") != "pending_officer":
            log.warning("이미 결정된 추심 제안: %s", msg.case_id)
            if proposal.get("contact") is not None:
                _append_contact(deps, msg.loan_id, msg.case_id)
            _refresh_hold(deps, msg.loan_id)
            return False
        on = _contact_day_if_current(deps, doc)
        if on is None:
            return False
        settled = settle_proposal(
            doc["proposal"],  # type: ignore[index]
            msg.decision,
            text=msg.text,
            include_hardship=msg.include_hardship,
            reason=msg.reason,
            contacts=_contacts_doc(deps, msg.loan_id, doc["replay_id"])["contacts"],  # type: ignore[index]
            now=deps.clock(),
            officer_id=msg.officer_id,
            case=RepaymentCase.from_doc({**doc, "as_of": on.isoformat()}),
        )
        if settled.errors:
            log.warning("추심 결정 반영 불가: %s %s", msg.case_id, settled.errors)
            return False
        doc["proposal"] = settled.proposal | {"contact": settled.contact}  # type: ignore[index]
        if settled.restructure is not None:
            doc["restructure"] = settled.restructure  # type: ignore[index]
            doc["status"] = "restructure_pending"  # type: ignore[index]
        elif settled.contact is None:
            doc["status"] = "rejected"  # type: ignore[index]
        else:
            doc["status"] = "contacted" if settled.contact["status"] == "sent" else "deferred"  # type: ignore[index]
        # 문서를 먼저 쓴다: 같은 결정이 다시 와도 제안이 이미 결정돼 연락을 두 번 남기지 않는다.
        if deps.store.replace(ALERTS, doc, doc.get("_etag")):  # type: ignore[union-attr]
            break
    else:
        raise RuntimeError(f"동시 수정이 이어져 추심 결정을 기록하지 못함: {msg.case_id}")
    if settled.contact is not None:
        _append_contact(deps, msg.loan_id, msg.case_id)
    _refresh_hold(deps, msg.loan_id)
    return True


def _append_contact(deps: Deps, loan_id: str, case_id: str) -> None:
    for _ in range(WRITE_ATTEMPTS):
        case = deps.store.read(ALERTS, case_id, loan_id)
        if not case or not (contact := case["proposal"].get("contact")):
            return
        doc = _contacts_doc(deps, loan_id, case["replay_id"])
        if _recorded(doc["contacts"], contact):
            return
        on = _contact_day_if_current(deps, case)
        if on is None:
            case["proposal"].update(contact=None, delivery_blocked="stale_quote")
            if case["status"] in ("contacted", "deferred"):
                case["status"] = "superseded"
            if deps.store.replace(ALERTS, case, case.get("_etag")):
                return
            continue
        if contact["status"] == "sent":
            now = deps.clock()
            reason = fair_check(doc["contacts"], on, now)
            updated = {**contact, "on": on.isoformat(), "at": now.isoformat()}
            if reason:
                updated.update(status="deferred", reason=reason)
                if case["status"] == "contacted":
                    case["status"] = "deferred"
            _reserve_contact(deps, loan_id, updated)
            if updated["status"] == "deferred" and case["status"] == "contacted":
                case["status"] = "deferred"
            contact = case["proposal"]["contact"] = updated
        doc["contacts"].append(contact)
        # _adjust_case also replaces the case before saving the loan balance. Whichever
        # commits first wins; a changed quote or contact history aborts both batch writes.
        if deps.store.replace_batch(ALERTS, loan_id, [case, doc]):
            return
    # 기록 없이 성공으로 끝내지 않는다: 예외로 큐가 다시 보내게 하고, 재전달 때 제안에 남긴 연락으로 다시 기록한다.
    raise RuntimeError(f"동시 수정이 이어져 연락 기록을 남기지 못함: {loan_id} {case_id}")
