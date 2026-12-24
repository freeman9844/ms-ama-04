"""높음 경보 단계별 안내·자동 조정과 상환 플랜 선택 및 결정 처리."""

from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

from agents.escalation import AUTO_OPTION, auto_adjust_message, auto_contact, next_stage, plan_link, stage_message
from agents.monitoring import WEEKS
from agents.repayment import item_amount, item_key
from agents.repayment_plan import AmbiguousScheduledDebit, apply_change, apply_plan, plan_options
from journey.activities import Deps
from journey.models import AutoAdjustWithdraw, OfferExpire, PlanChoice, PlanDecision
from journey.monitoring_collections import _contacts_doc, _reserve_contact, _save_contacts
from journey.monitoring_common import LOANS, WRITE_ATTEMPTS, _installment, _refresh_hold, _stored_flow, log
from shared.auto_adjust import AUTO_ADJUST_TERMS_VERSION, auto_adjust_state
from shared.usd_source import UsdPgFlow


def _escalate(
    deps: Deps,
    loan_id: str,
    replay_id: str,
    loan: dict[str, Any],
    alert_id: str,
    history: list[str],
    row: dict[str, Any],
    hi: date,
    week: int,
    pg: UsdPgFlow | None,
) -> None:
    """단계 이력으로 조기경보 단계(스펙 §5)를 정해 자동 안내를 보낸다. 2단계가 나가면 셀프 상환 플랜 제안을 연다.
    자동 조정에 동의한(auto_adjust on) 대출의 2·3단계는 제안 대신 _auto_adjust가 이동·분할을 적용하고 통지한다.

    history는 사건 일지의 주별 단계다(이번 것 포함, 순서대로).
    다음 예정 회차가 없으면 보내지 않고 단계도 쓰지 않는다. 2단계에 유지 말고 고를 옵션이 없으면 보내지 않고
    skipped(no_options)로 남긴다. 같은 주차가 다시 오면(재시도) 같은 ref 연락을 다시 쓰지 않는다.
    """
    mon, led = loan["monitoring"], loan.get("repayment")
    escalation = mon.setdefault("escalation", {"stage1": None, "stage2": None, "stage3": None})
    # 주차 처음 읽은 뒤 조사(LLM) 사이에 저장된 끄기를 따른다(스펙: 다음 단계부터). 켜진 대출만 다시 읽는다.
    if auto_adjust_state(loan) == "on":
        _keep_stored_auto_adjust(deps, loan_id, loan)
    auto = auto_adjust_state(loan) == "on"
    stage = next_stage(history, escalation, auto_adjust=auto)
    if stage is None or not led:
        return
    upcoming = sorted(
        (s for s in led["schedule"] if s["status"] == "scheduled" and date.fromisoformat(s["due_on"]) > hi),
        key=lambda s: s["due_on"],
    )
    if not upcoming:
        return
    if auto and stage in AUTO_OPTION:
        if _auto_adjust(deps, loan_id, replay_id, loan, alert_id, stage, upcoming, hi, week, pg):
            return
        # 통지 직전에 끄기가 확인됐다. 3단계는 건너뜀으로 남기고, 2단계는 아래 비동의 흐름(셀프 플랜 제안)으로 간다.
        if stage == 3:
            escalation["stage3"] = {"alert_id": alert_id, "on": hi.isoformat(), "status": "skipped",
                                    "reason": "auto_adjust_withdrawn", "auto": True, "change_id": None}
            return
    options: list[dict[str, Any]] = []
    if stage == 2:
        # 이동·분할을 약속하는 링크라 고를 옵션이 없으면 보내지 않는다. 쓴 단계로 남겨 다시 시도하지 않는다.
        options = _plan_options(loan, hi, pg)
        if not any(o["option"] != "keep" for o in options):
            escalation["stage2"] = {"alert_id": alert_id, "on": hi.isoformat(), "status": "skipped", "reason": "no_options"}
            return
    item = upcoming[0]
    amount = item_amount(item, _installment(led))
    # 고객에게 음수 잔고나 상환액 이상의 잔고("부족")를 금액으로 보이지 않는다. 그때는 금액 없는 문구를 쓴다.
    balance = row.get("due_balance_cents")
    if balance is None or balance < 0 or balance >= amount:
        balance = None
    script_id, text = stage_message(
        stage, due_on=date.fromisoformat(item["due_on"]), amount=amount, balance=balance,
        link=plan_link(loan["applicant_id"]),
    )
    sent = _stage_contact(deps, loan_id, replay_id, stage, script_id, text, hi)
    escalation[f"stage{stage}"] = {
        "alert_id": alert_id, "on": hi.isoformat(), "status": sent["status"], "reason": sent["reason"],
    }
    if stage == 2 and sent["status"] == "sent":
        led["offer"] = {
            "offer_id": f"of-{replay_id}",
            "week": week,
            "sent_on": hi.isoformat(),
            "status": "open",
            "options": options,
            "choice": None,
            "responded_at": None,
        }


def _stage_contact(
    deps: Deps, loan_id: str, replay_id: str, stage: int, script_id: str, text: str, hi: date
) -> dict[str, Any]:
    """단계 안내 연락. 같은 ref 연락이 이미 있으면(재시도) 그것을 돌려주고, 없으면 자동 발송해 예약·저장한다."""
    contacts = _contacts_doc(deps, loan_id, replay_id)
    sent = _stage_contact_of(contacts, replay_id, stage)
    if sent is None:
        ref = f"{replay_id}-s{stage}"
        sent = auto_contact(ref, script_id, text, contacts["contacts"], hi)
        _reserve_contact(deps, loan_id, sent)
        contacts["contacts"].append(sent)
        _save_contacts(deps, contacts)
    return sent


def _stage_contact_of(contacts: dict[str, Any], replay_id: str, stage: int) -> dict[str, Any] | None:
    ref = f"{replay_id}-s{stage}"
    return next((c for c in contacts["contacts"] if c.get("ref") == ref and c.get("by") == "early_warning"), None)


def _stage_contact_sent(deps: Deps, loan_id: str, replay_id: str, stage: int) -> bool:
    """이 단계 안내 연락이 이미 기록돼 있는지(재시도인지)."""
    return _stage_contact_of(_contacts_doc(deps, loan_id, replay_id), replay_id, stage) is not None


def _auto_adjust(
    deps: Deps,
    loan_id: str,
    replay_id: str,
    loan: dict[str, Any],
    alert_id: str,
    stage: int,
    upcoming: list[dict[str, Any]],
    hi: date,
    week: int,
    pg: UsdPgFlow | None,
) -> bool:
    """사전 동의 대출의 2단계(이동)·3단계(분할) 자동 적용(스펙 §5.3). 옵션 계산 → 흐름 미리 검증 → 끄기 재확인 →
    통지 → 통지가 sent일 때만 일정·변경 이력에 반영한다. 셀프 플랜 제안은 열지 않고 재생도 멈추지 않는다.

    같은 주차가 다시 오면 같은 ref 연락을 다시 쓰지 않고, change_id가 이미 이력에 있으면 다시 적용하지 않는다.
    통지 직전에 저장된 끄기가 확인되면 아무것도 기록하지 않고 False를 돌려준다. 그 밖에는 True다.
    """
    mon, led = loan["monitoring"], loan["repayment"]
    change_id = f"ac-{replay_id}-s{stage}"
    history = list(led.get("plan_history") or ())

    def record(status: str, reason: str | None, applied: bool = False) -> None:
        mon["escalation"][f"stage{stage}"] = {
            "alert_id": alert_id, "on": hi.isoformat(), "status": status, "reason": reason, "auto": True,
            "change_id": change_id if applied else None,
        }

    if any(h.get("change_id") == change_id for h in history):
        record("sent", None, applied=True)
        return True
    # 이동은 남은 회차를 모두 옮기므로, 이미 옮긴 회차는 다시 나누지 않는다(스펙 §5.2).
    moved = {a["key"] for h in history if h.get("option") == "move" for a in h.get("after") or ()}
    if stage == 3 and item_key(upcoming[0]) in moved:
        record("skipped", "already_moved")
        return True
    option = next((o for o in _plan_options(loan, hi, pg) if o["option"] == AUTO_OPTION[stage]), None)
    if option is None:
        record("skipped", "no_options")
        return True
    change = {"change_id": change_id, **option}
    applied_from = date.fromisoformat(mon["flow_start"]) + timedelta(days=7 * week)
    entry = _history_entry(led, change, applied_from, officer_id=None, decided_at=deps.clock().isoformat(),
                           decided_by="auto", consent_terms_version=AUTO_ADJUST_TERMS_VERSION)
    history.append(entry)
    try:
        apply_plan(_stored_flow(deps, mon["consent_id"]), history, loan_id=loan_id)
    except AmbiguousScheduledDebit:
        record("skipped", "ambiguous_scheduled_debit")
        return True
    # 검증(LLM·흐름 읽기) 사이에 저장된 끄기를 통지 직전에 다시 본다. 이미 나간 통지(재시도)는 그대로 따른다.
    if not _stage_contact_sent(deps, loan_id, replay_id, stage):
        _keep_stored_auto_adjust(deps, loan_id, loan)
        if auto_adjust_state(loan) != "on":
            return False
    script_id, text = auto_adjust_message(change["option"], before=entry["before"], after=entry["after"],
                                          link=plan_link(loan["applicant_id"]))
    sent = _stage_contact(deps, loan_id, replay_id, stage, script_id, text, hi)
    applied = sent["status"] == "sent"
    if applied:
        led["schedule"] = apply_change(led["schedule"], change)
        led["plan_history"] = history
    record(sent["status"], sent["reason"], applied=applied)
    return True


def _history_entry(
    led: dict[str, Any], change: Mapping[str, Any], applied_from: date, *, officer_id: str | None, decided_at: str,
    **extra: Any,
) -> dict[str, Any]:
    """plan_history 항목. before는 바뀌는 회차의 지금 날짜·금액, after는 새 회차다. extra는 뒤에 덧붙인다."""
    by_key = {item_key(s): s for s in led["schedule"]}
    key = "amount_cents"
    return {
        "change_id": change["change_id"],
        "option": change["option"],
        "applied_from": applied_from.isoformat(),
        "before": [{"key": k, "due_on": by_key[k]["due_on"], key: item_amount(by_key[k], _installment(led))}
                   for k in change["replaces"]],
        "after": [{"key": item_key(i), "due_on": i["due_on"], key: i[key]} for i in change["items"]],
        "officer_id": officer_id,
        "decided_at": decided_at,
        **extra,
    }


def _plan_options(loan: dict[str, Any], hi: date, pg: UsdPgFlow | None) -> list[dict[str, Any]]:
    """셀프 상환 플랜 옵션. 지급일은 이번 주 끝까지 공개된 것만 쓴다."""
    led, mon = loan["repayment"], loan["monitoring"]
    flow_end = date.fromisoformat(mon["flow_start"]) + timedelta(days=WEEKS * 7 - 1)
    payouts: list[date] = []
    if pg is not None:
        totals = {}
        for s in pg.settlements:
            if s.settled_on < date.fromisoformat(mon["flow_start"]):
                totals[s.platform_code] = totals.get(s.platform_code, 0) + s.net_cents
        platform = max(sorted(totals), key=totals.get) if totals else None
        payouts = sorted({s.settled_on for s in pg.settlements if s.platform_code == platform
                          and s.settled_on <= hi and s.net_cents > 0})
    return plan_options(
        led["schedule"], _installment(led), after=hi, flow_end=flow_end, payouts=payouts,
    )


def _decide_on_loan(deps: Deps, loan_id: str, decide: Any) -> bool:
    """대출 문서에 결정을 etag로 쓰고 대기 항목을 갱신한다. decide(loan)는 True(바꿈)·False(버림)·None(이미 결정됨)을 낸다.

    이미 결정된 건(큐 재전달)은 다시 바꾸지 않고 False지만, 앞선 처리가 대기 항목 갱신 전에 실패했을 수 있어 갱신은 한다.
    """
    for _ in range(WRITE_ATTEMPTS):
        loan = deps.store.read(LOANS, loan_id, loan_id)
        if loan is None:
            log.warning("결정 대상 대출 없음: %s", loan_id)
            return False
        outcome = decide(loan)
        if outcome is None:
            _refresh_hold(deps, loan_id)
            return False
        if not outcome:
            return False
        loan["updated_at"] = deps.clock().isoformat()
        if deps.store.replace(LOANS, loan, loan.get("_etag")):
            _refresh_hold(deps, loan_id)
            return True
    raise RuntimeError(f"동시 수정이 이어져 결정을 기록하지 못함: {loan_id}")


def _withdraw_auto_adjust(deps: Deps, msg: AutoAdjustWithdraw) -> bool:
    """고객의 자동 조정 끄기. 다음 단계부터 비동의 흐름을 따른다. 이미 껐으면 재전달, 동의가 없으면 버린다."""

    def decide(loan: dict[str, Any]) -> bool | None:
        state = auto_adjust_state(loan)
        if state == "off":
            return None
        if state == "none":
            log.warning("자동 조정 동의 없음: %s", msg.loan_id)
            return False
        loan["auto_adjust"].update(withdrawn_at=deps.clock().isoformat(), withdrawn_by=msg.requested_by)
        return True

    return _decide_on_loan(deps, msg.loan_id, decide)


def _keep_stored_auto_adjust(deps: Deps, loan_id: str, loan: dict[str, Any]) -> None:
    """처리 도중(재생 시작, 주차의 단계 결정) 들어온 끄기를 따르도록 저장소의 auto_adjust를 이어받는다(재생 시작은 etag 없이 저장한다)."""
    stored = deps.store.read(LOANS, loan_id, loan_id)
    if stored and stored.get("auto_adjust") is not None:
        loan["auto_adjust"] = stored["auto_adjust"]


def _open_offer_of(loan: dict[str, Any], offer_id: str) -> tuple[dict[str, Any] | None, bool | None]:
    """(제안, 판정). 판정 False면 버림(제안 없음·다른 제안), None이면 이미 닫힌 제안, True면 열린 제안."""
    offer = (loan.get("repayment") or {}).get("offer")
    if not offer or offer.get("offer_id") != offer_id:
        log.warning("해당 플랜 제안 없음: %s %s", loan.get("id"), offer_id)
        return None, False
    if offer.get("status") != "open":
        log.warning("이미 닫힌 플랜 제안(%s): %s", offer.get("status"), offer_id)
        return offer, None
    return offer, True


def _choose_plan(deps: Deps, msg: PlanChoice) -> bool:
    """고객의 플랜 선택. 유지면 제안만 닫고, 이동·분할이면 심사역 승인을 기다리는 플랜 변경 요청을 만든다.
    만료(심사역의 "고객 응답 없이 계속")·응답이 끝난 제안에 온 선택은 버린다."""

    def decide(loan: dict[str, Any]) -> bool | None:
        offer, state = _open_offer_of(loan, msg.offer_id)
        if not state:
            return state
        option = next((o for o in offer.get("options") or () if o["option"] == msg.option), None)  # type: ignore[union-attr]
        if option is None:
            log.warning("제안에 없는 옵션: %s %s", msg.offer_id, msg.option)
            return False
        now = deps.clock().isoformat()
        keep = msg.option == "keep"
        offer.update(status="kept" if keep else "chosen", choice=msg.option, responded_at=now)  # type: ignore[union-attr]
        if not keep:
            loan["repayment"]["plan_change"] = {
                "change_id": f"pc-{loan['monitoring']['replay_id']}",
                "option": msg.option,
                "items": option["items"],
                "replaces": option["replaces"],
                "status": "pending_officer",
                "requested_at": now,
                "officer_id": None,
                "decided_at": None,
                "reason": None,
            }
        return True

    return _decide_on_loan(deps, msg.loan_id, decide)


def _decide_plan(deps: Deps, msg: PlanDecision) -> bool:
    """플랜 변경 승인·반려(반려는 사유 필수). 승인하면 일정을 바꾸고 변경 이력을 남긴다. 이력의 applied_from은
    공개된 주차 다음 날이라 흐름 덧씌우기(apply_plan)가 공개된 주차의 거래·판정을 바꾸지 않는다."""
    reason = msg.reason.strip()
    if msg.decision == "decline" and not reason:
        log.warning("플랜 변경 반려 사유 없음: %s", msg.change_id)
        return False

    blocked = False

    def decide(loan: dict[str, Any]) -> bool | None:
        nonlocal blocked
        blocked = False
        led = loan.get("repayment") or {}
        change = led.get("plan_change")
        if not change or change.get("change_id") != msg.change_id:
            log.warning("해당 플랜 변경 요청 없음: %s", msg.change_id)
            return False
        if change.get("status") != "pending_officer":
            log.warning("이미 결정된 플랜 변경 요청: %s", msg.change_id)
            return None
        now = deps.clock().isoformat()
        if msg.decision == "approve":
            mon = loan["monitoring"]
            # 멈춘 동안 processed_week == paused_week. 재생이 끝난 뒤에도 공개된 주차는 processed_week까지다.
            applied_from = date.fromisoformat(mon["flow_start"]) + timedelta(days=7 * mon["processed_week"])
            by_key = {item_key(s): s for s in led["schedule"]}
            gone = [by_key.get(k) for k in change["replaces"]]
            if any(s is None or s["status"] != "scheduled" or date.fromisoformat(s["due_on"]) < applied_from
                   for s in gone) or any(date.fromisoformat(i["due_on"]) < applied_from for i in change["items"]):
                log.warning("공개됐거나 판정된 회차라 플랜 변경을 반영할 수 없음: %s", msg.change_id)
                return False
            entry = _history_entry(led, change, applied_from, officer_id=msg.officer_id, decided_at=now)
            history = [*(led.get("plan_history") or ()), entry]
            try:
                apply_plan(_stored_flow(deps, mon["consent_id"]), history, loan_id=msg.loan_id)
            except AmbiguousScheduledDebit as exc:
                blocked = True
                if change.get("validation_error") == str(exc):
                    return False
                change["validation_error"] = str(exc)
                return True  # Persist the reason, not the schedule change.
            led["schedule"] = apply_change(led["schedule"], change)
            led["plan_history"] = history
        change.pop("validation_error", None)
        change.update(
            status="approved" if msg.decision == "approve" else "declined",
            officer_id=msg.officer_id, decided_at=now, reason=reason,
        )
        return True

    return _decide_on_loan(deps, msg.loan_id, decide) and not blocked


def _expire_offer(deps: Deps, msg: OfferExpire) -> bool:
    """심사역의 "고객 응답 없이 계속": 열린 제안을 만료로 닫는다. 그 뒤에 온 고객 선택은 버린다."""

    def decide(loan: dict[str, Any]) -> bool | None:
        offer, state = _open_offer_of(loan, msg.offer_id)
        if not state:
            return state
        offer.update(status="expired", expired_at=deps.clock().isoformat(), expired_by=msg.officer_id)  # type: ignore[union-attr]
        return True

    return _decide_on_loan(deps, msg.loan_id, decide)
