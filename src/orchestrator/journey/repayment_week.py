"""주차별 예정 상환액과 안내, 납부·미납 판정 및 추심 건 생성."""

from datetime import date
from typing import Any

from agents.collections import remind
from agents.escalation import sim_now
from agents.repayment import early_reminder_on, item_amount, item_key, reminder_on, week_events
from journey.activities import Deps
from journey.monitoring_collections import _adjust_case, _contacts_doc, _reserve_contact, _save_contacts
from journey.monitoring_common import ALERTS, _installment, _meta
from shared.contracts import UsdTransaction
from shared.money import format_usd


def _due_list(loan: dict[str, Any]) -> dict[date, int] | None:
    """전망에서 뺄 예정 회차의 상환일별 금액(같은 날 회차는 합한다). 상환 원장이 없으면 None."""
    led = loan.get("repayment")
    if not led:
        return None
    out: dict[date, int] = {}
    for s in led["schedule"]:
        if s["status"] == "scheduled":
            d = date.fromisoformat(s["due_on"])
            out[d] = out.get(d, 0) + item_amount(s, _installment(led))
    return out


def _reminder_ref(replay_id: str, item: dict[str, Any]) -> str:
    """상환 안내 ref. 옮기거나 나눈 회차(from_due_on)는 키가 원래 회차와 겹칠 수 있어 따로 둔다(옛 날짜 안내를 다시 쓰지 않게)."""
    return f"{replay_id}-{item_key(item)}{'-m' if item.get('from_due_on') else ''}"


def _due_reminders(
    schedule: list[dict[str, Any]], ev: Any, lo: date, early_from: date | None
) -> tuple[list[tuple[str, date]], list[tuple[str, date]]]:
    """이번 주 (5일 전, 3일 전) 안내 [(키, 안내일)]. 플랜 변경으로 옮긴 회차는 안내일이 이미 공개된 주차로 지나갔으면
    이번 주 첫날에 늦게라도 보낸다(상환일까지). 5일 전 안내는 3일 전 안내일이 아직 오지 않았을 때만 늦게 보낸다."""
    due_of = {item_key(s): date.fromisoformat(s["due_on"]) for s in schedule}
    early = [(k, early_reminder_on(due_of[k])) for k in ev.early_reminders]
    regular = [(k, reminder_on(due_of[k])) for k in ev.reminders]
    for s in schedule:
        key, due = item_key(s), due_of[item_key(s)]
        if not s.get("from_due_on") or s["status"] != "scheduled" or due < lo:
            continue
        if s.get("reminded_on") is None and reminder_on(due) < lo:
            regular.append((key, lo))
        if (early_from is not None and early_from <= lo and s.get("early_reminded_on") is None
                and early_reminder_on(due) < lo < reminder_on(due)):
            early.append((key, lo))
    return early, regular


def _repayment_week(
    deps: Deps,
    loan_id: str,
    replay_id: str,
    loan: dict[str, Any],
    visible: list[UsdTransaction],
    lo: date,
    hi: date,
    week: int,
    entry: dict[str, Any],
) -> None:
    """이번 주 상환 안내(3일 전, 조기경보 1단계 뒤 5일 전) 발송, 상환일 납부·미납 판정. 미납이면 추심 건을 연다."""
    led = loan.get("repayment")
    if not led:
        return
    stage1 = (loan["monitoring"].get("escalation") or {}).get("stage1")
    early_from = date.fromisoformat(stage1["on"]) if isinstance(stage1, dict) else None
    amount_key, paid_key, balance_key = "amount_cents", "paid_cents", "balance_cents"
    installment = _installment(led)
    ev = week_events(led["schedule"], visible, lo, hi, early_from=early_from,
                     installment_cents=installment, loan_id=loan_id)
    by_key = {item_key(s): s for s in led["schedule"]}
    early, regular = _due_reminders(led["schedule"], ev, lo, early_from)
    if early or regular:
        contacts = _contacts_doc(deps, loan_id, replay_id)
        # 자동 안내는 시뮬레이션 안내일 10:00 KST에 보낸 것으로 보고 공정 연락 규칙을 적용한다.
        for key, on in early:
            item = by_key[key]
            ref = f"{_reminder_ref(replay_id, item)}-e"
            sent = next((c for c in contacts["contacts"] if c.get("ref") == ref and c.get("by") == "early_reminder"), None)
            if sent is None:
                text = (f"An automatic payment of {format_usd(item_amount(item, installment))} is scheduled "
                        f"for {item['due_on']}. Please check your available balance.")
                sent = remind(ref, contacts["contacts"], on, sim_now(on), script_id="early_reminder",
                              by="early_reminder", text=text)
                _reserve_contact(deps, loan_id, sent)
                contacts["contacts"].append(sent)
            item.update(early_reminded_on=sent["on"], early_reminder_status=sent["status"])
        for key, on in regular:
            item, ref = by_key[key], _reminder_ref(replay_id, by_key[key])
            sent = next((c for c in contacts["contacts"] if c.get("ref") == ref and c.get("by") == "reminder"), None)
            if sent is None:
                sent = remind(ref, contacts["contacts"], on, sim_now(on), text=(
                    f"Your payment of {format_usd(item_amount(item, installment))} is due on {item['due_on']}."))
                _reserve_contact(deps, loan_id, sent)
                contacts["contacts"].append(sent)
            item.update(reminded_on=sent["on"], reminder_status=sent["status"])
        _save_contacts(deps, contacts)
    open_cases = list(ev.missed)
    for key, allocations in ev.allocations.items():
        item = by_key[key]
        item.setdefault("allocations", []).extend(allocations)
        paid = item.get(paid_key, 0) + sum(a[amount_key] for a in allocations)
        balance = item_amount(item, installment) - paid
        item.update({paid_key: paid, balance_key: balance}, status="partial" if balance else "paid",
                    txn_id=allocations[-1]["txn_id"])
        if item.get("case_id") and _adjust_case(deps, loan_id, item["case_id"], balance):
            open_cases.append(key)
    mon = loan["monitoring"]
    missed_keys = set(ev.missed) | {item_key(s) for s in led["schedule"]
                                    if s.get("case_id") or s["status"] in ("partial", "missed")
                                    or any(a["booked_on"] > s["due_on"] for a in s.get("allocations", ()))}
    for key in open_cases:
        item, case_id = by_key[key], f"rc-{replay_id}-{key}"
        contact_on = hi.isoformat() if item.get("case_id") else max(
            [item["due_on"], *(a["booked_on"] for a in item.get("allocations", ()))]
        )
        if item.get("case_id"):
            # A different ID binds officer decisions (including queued retries) to this quote.
            case_id += f"-b{item[balance_key]}"
        if item["status"] == "scheduled":
            item.update({paid_key: 0, balance_key: item_amount(item, installment)}, status="missed")
        item["case_id"] = case_id
        mon.setdefault("case_ids", []).append(case_id)
        entry.setdefault("case_ids", []).append(case_id)
        entry["case_id"] = entry["case_ids"][0]
        if deps.store.read(ALERTS, case_id, loan_id):
            continue  # Case was already saved before a failed week commit.
        recent = _recent_alert(deps, loan, loan_id)
        deps.store.upsert(
            ALERTS,
            {
                "id": case_id,
                "kind": "repayment_case",
                **_meta(loan),
                "case_id": case_id,
                "loan_id": loan_id,
                "replay_id": replay_id,
                "week": week,
                "as_of": contact_on,
                "installment": {"no": item["no"], "due_on": item["due_on"],
                                amount_key: item[balance_key]},
                balance_key: item[balance_key],
                "missed_count": sum(by_key[k]["due_on"] <= contact_on for k in missed_keys),
                "recent_alert": recent,
                "status": "open",
                "created_at": deps.clock().isoformat(),
                "collections": None,
                "proposal": None,
                "restructure": None,
                "event_error": None,
            },
        )
    # 주차 기록은 회차 번호로 남긴다(옛 주차 기록과 같은 형태).
    entry["repayment"] = {
        "reminders": [by_key[k]["no"] for k in ev.reminders],
        "paid": [by_key[k]["no"] for k, _ in ev.paid],
        "missed": [by_key[k]["no"] for k in ev.missed],
    }


def _recent_alert(deps: Deps, loan: dict[str, Any], loan_id: str) -> dict[str, Any] | None:
    """미납 추심 건에 싣는 최근 경보. 열린 사건의 가장 최근 경보만이다(없으면 None, 스펙 §7.4)."""
    incident = (loan["monitoring"].get("watch") or {}).get("open")
    alert_id = incident.get("alert_id") if incident else None
    a = deps.store.read(ALERTS, alert_id, loan_id) if alert_id else None
    if not a:
        return None
    return {
        "alert_id": a.get("alert_id") or a.get("id"),
        "week": a.get("week"),
        "severity": a.get("severity"),
        "summary": a.get("summary"),
        "signals": [s["kind"] for s in a.get("signals") or []],
        # 경보 원인은 추심 입력에 그대로 싣는다(스펙 §7.4). 옛 경보 문서엔 없어 None·[]가 된다.
        "primary_cause": a.get("primary_cause"),
        "secondary_causes": list(a.get("secondary_causes") or []),
        # 확인할 조치는 추심 제안서 근거에 싣는다. 옛 경보 문서엔 없어 None이 된다.
        "check_action": a.get("check_action"),
    }
