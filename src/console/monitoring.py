"""콘솔의 사후 모니터링 화면 데이터(P5a). 경보 문장의 가명 토큰 복원과 근거 값 조회를 한다.

오케스트레이터는 심사 동의의 프로필 + 모니터링 동의의 사후 흐름(flow.json)으로 가명처리기를 만든다.
복원도 같은 입력으로 해야 같은 토큰 매핑이 나온다.
"""

import re
from collections.abc import Mapping
from typing import Any, Protocol

from agents.collections import RepaymentCase, usd_text_choices
from agents.pretranslate import load_case_raw
from agents.repayment import item_amount, item_key
from console import i18n
from console.i18n import _
from console.views import RawData, RawStore, _map_strings, _text_functions, entered_text_for_display
from shared.auto_adjust import auto_adjust_state
from shared.product_context import is_usd

SEVERITY_LABELS = {"low": "Low", "medium": "Medium", "high": "High"}
ACTION_LABELS = {
    "monitor": "Monitor",
    "contact_borrower": "Contact borrower",
    "hardship_review": "Hardship review",
    "officer_review": "Officer review",
}
MONITORING_LABELS = {
    "replaying": "Replaying",
    "paused": "Awaiting officer decision",
    "awaiting_customer": "Awaiting customer response",
    "awaiting_resume": "Awaiting resume confirmation",
    "stopped": "Replay stopped",
    "completed": "Replay completed",
    "failed": "Replay failed",
}
TRIGGER_LABELS = {
    "inflow_drop": "Revenue drop",
    "buffer_drop": "Cash buffer decline",
    "volatility_spike": "Volatility spike",
    "new_debt": "New borrowing",
    "projected_shortfall": "Projected shortfall",
    "sales_slump": "Order decline",
    "settlement_hold": "Settlement hold",
    "return_spike": "Return spike",
    "cost_surge": "Deduction increase",
    "due_shortfall": "Due-date balance shortfall",
    "basis_breach": "Approval basis broken",
}
REPAYMENT_LABELS = {"scheduled": "Scheduled", "paid": "Paid", "partial": "Partially paid", "missed": "Missed"}
# USD 감시 일지(단계형 조기경보).
STAGE_LABELS = {"normal": "Normal", "watch": "Watch", "medium": "Medium", "high": "High", "resolved": "Resolved"}
SOURCE_LABELS = {"bank": "Bank", "settlement": "Settlement", "market": "Market"}
SIGNAL_LABELS = TRIGGER_LABELS | {
    "orders_dip": "Orders dipped",
    "returns_rising": "Return rate rising",
    "deductions_rising": "Deduction rate rising",
    "cancel_rise": "Cancel rate up",
    "cancel_spike": "Cancel rate spike",
    "rating_drop": "Rating drop",
    "grade_down": "Grade downgrade",
    "account_warning": "Seller warning/suspension",
    "market_score_drop": "Market score drop",
    "market_score_crash": "Market score crash",
}
# 일지 줄의 설명. 키는 incident.py의 kind(explained·suppressed·hold·quiet·resolved_quiet·resolved_agent)와
# 줄의 에이전트(fallback)·경보 처리(updated). normal·call은 신호와 판단이 줄을 채워 따로 설명하지 않는다.
QUIET_FOLD_MIN = 2  # 감시 일지에서 한 행으로 접는 연속 조용한 주 수의 하한
SIGNAL_STREAK_MIN = 2  # 신호 칩·열린 사건 머리말에 "N주 연속"을 붙이는 연속 주 수의 하한
JOURNAL_LABELS = {
    "explained": "Normal · bank inflow dip explained by the payout schedule",
    "suppressed": "Normal · resolved signal continues",
    "hold": "No change · stage kept",
    "quiet": "No signals for %(n)s week(s)",
    "resolved_quiet": "Resolved · no signals for 2 weeks in a row",
    "resolved_agent": "Resolved · agent decision",
    "fallback": "Agent unavailable · rule stage",
    "updated": "Cause updated",
}
# 승인 근거 코드(USD 정산·마켓 신호) → 승인 당시 근거 설명.
BASIS_LABELS = {
    "S003": "Fast, accurate settlements",
    "S005": "Ledger proves sales",
    "S004": "Seasonal sales pattern",
}
# 승인 근거 지표 id(판정 규칙의 `monitor.metric`) → 표시 이름.
BASIS_METRIC_LABELS = {
    "recon_ratio": "Reconciliation ratio",
    "orders_vs_prior_year": "Orders vs last year",
}
# 감시 일지 증거 칩: 지표 이름(근거 ID의 마지막 조각) → (라벨, 단위). 단위는 pct·usd·text·rating·count.
# USD 신호가 인용하는 지표 전부다(usd_monitoring._EVIDENCE·판정 규칙의 monitor.metric). 표에 없는 지표는 ID와 값 그대로 보인다.
EVIDENCE_LABELS = {
    "orders_vs_expected": ("Settlement orders vs expected", "pct"),
    "revenue_vs_expected": ("Bank revenue vs expected", "pct"),
    "projected_min_balance_cents": ("Projected min balance", "usd"),
    "due_balance_cents": ("Balance on due date", "usd"),
    "order_gross_cents": ("Orders", "usd"),
    "expected_orders_cents": ("Expected orders", "usd"),
    "held_cents": ("Held", "usd"),
    "mkt_grade": ("Market grade", "text"),
    "mkt_cancel_rate": ("Cancel rate", "pct"),
    "return_rate": ("Return rate", "pct"),
    "deduction_rate": ("Deduction rate", "pct"),
    "mkt_rating": ("Rating", "rating"),
    "mkt_penalties": ("Account warnings", "count"),
    "mkt_score": ("Market score", "count"),
    "mkt_worst_score": ("Lowest major market score", "count"),
    "recon_ratio": (BASIS_METRIC_LABELS["recon_ratio"], "pct"),
    "orders_vs_prior_year": (BASIS_METRIC_LABELS["orders_vs_prior_year"], "pct"),
}
# 감시 그래프 점수 칩 툴팁: 마켓 플랫폼 코드(usd_market_score 주차 행) → 이름, 감점 지표 → 문장 속 이름.
# own_store: 2026-12-01 eBay·Qoo10 도입 전에 저장된 신청·대출 문서만 가진 코드.
PLATFORM_LABELS = {"coupang": "Coupang", "naver_smart_store": "Naver Smart Store", "11st": "11st", "ebay": "eBay", "qoo10": "Qoo10",
                   "own_store": "Own store (legacy)"}
METRIC_LABELS = {"cancel": "cancel rate", "returns": "return rate", "rating": "rating", "grade": "grade", "penalty": "seller warning"}
# 재생을 멈춘 대기 항목(2026-11-11). 이 순서대로 멈춤 배너에 보인다(journey.holds.HOLD_ORDER와 같은 순서).
HOLD_LABELS = {
    "collections_proposal": "Awaiting collections approval",
    "customer_response": "Awaiting customer response",
    "plan_change": "Awaiting plan change approval",
    "restructure": "Awaiting restructuring decision",
}
# 추심 제안서의 정책 확인 항목(agents.collections.build_proposal의 checks[].id).
CHECK_LABELS = {
    "approved_script": "Approved script",
    "contact_hours": "Contact hours",
    "weekly_limit": "7 contacts in 7 days",
    "banned_words": "No banned phrases",
    "pii_tokens": "No pseudonym tokens",
    "hardship_grounds": "Restructuring grounds",
}
SCRIPT_LABELS = {
    "check_in": "Check-in",
    "payment_reminder": "Due-date reminder",
    "missed_payment": "Missed-payment notice",
    "hardship_offer": "Hardship consultation offer",
    "officer_callback": "Callback notice",
    "balance_warning": "Low-balance warning",
    "early_reminder": "5-day early reminder",
    "self_plan_offer": "Repayment plan offer",
    "auto_move_notice": "Automatic due-date move notice",
    "auto_split_notice": "Automatic installment split notice",
}
# 추심 제안서가 심사역 승인으로 간 사유(agents.collections.autonomy_for·run_collections의 autonomy.reasons).
# 사유 코드는 "hardship_signal:sales_slump"처럼 콜론 뒤 세부를 달 수 있다.
AUTONOMY_REASON_LABELS = {
    "auto_send_disabled": "Auto-send is turned off",
    "not_first_miss": "Not the first missed installment",
    "script_needs_officer": "Script needs officer approval",
    "hardship_signal": "Hardship signal",
    "fallback_draft": "Fallback draft (agent unavailable)",
    "check_failed": "Check failed",
    "send_time_check": "Blocked by the send-time check",
}
CONTACT_STATUS_LABELS = {"sent": "Sent", "deferred": "Deferred", "skipped": "Skipped"}
CONTACT_REASON_LABELS = {
    "contact_hours": "Outside contact hours",
    "weekly_limit": "Over 7 contacts in 7 days",
    "no_options": "No options to choose",
    "already_moved": "Installment already moved",
    "ambiguous_scheduled_debit": "Scheduled debit could not be identified",
    "auto_adjust_withdrawn": "Auto-adjust withdrawn",
}
PROPOSAL_LABELS = {
    "paid": "Closed: paid in full",
    "superseded": "Closed: balance changed",
    "pending_officer": "Awaiting officer approval",
    "approved": "Approved",
    "modified": "Approved with edits",
    "rejected": "Rejected",
}
PLAN_OPTION_LABELS = {"move": "Due-date move", "split": "Installment split", "keep": "Keep current schedule"}
OFFER_LABELS = {"open": "Awaiting customer response", "chosen": "Customer choice", "kept": "Chose to keep", "expired": "Expired (continued without customer response)"}
PLAN_CHANGE_LABELS = {"pending_officer": "Awaiting officer approval", "approved": "Approved", "declined": "Rejected"}
# 재생 오류 코드(monitoring.error). 예외 문자열 오류는 라벨이 없어 원문 그대로 보인다.
REPLAY_ERROR_LABELS = {
    "monitoring_consent_ended": "Replay stopped because the consent ended.",
    "consent_reissue_unavailable": "This application's consent cannot be used for a replay. Please apply again.",
}
# 차주 화면의 셀프 플랜 상태(borrower_plan의 status). 심사역 ID·결정 사유는 차주에게 보이지 않는다.
BORROWER_PLAN_LABELS = {
    "open": "Please choose a plan",
    "reviewing": "Under officer review",
    "approved": "Approved (schedule changed)",
    "declined": "Rejected (repay on current schedule)",
    "kept": "Keep current schedule",
    "expired": "Expired",
}
# 차주 화면 "받은 안내"에 싣는 연락(3일 전 기본 안내·조기경보 단계 안내·5일 전 추가 안내·심사역 승인 추심 문구·
# 저위험 첫 연체 자동 발송 추심 문구). 기본 안내는 문구가 기록되지 않아 스크립트 라벨로 보인다.
BORROWER_NOTICE_BY = ("reminder", "early_warning", "early_reminder", "officer", "agent")
# 템플릿 필터 이름 → 라벨(없는 값은 원문 그대로).
MONITORING_FILTERS = {
    "hold_label": HOLD_LABELS,
    "check_label": CHECK_LABELS,
    "script_label": SCRIPT_LABELS,
    "contact_status_label": CONTACT_STATUS_LABELS,
    "contact_reason_label": CONTACT_REASON_LABELS,
    "proposal_label": PROPOSAL_LABELS,
    "plan_option_label": PLAN_OPTION_LABELS,
    "offer_label": OFFER_LABELS,
    "plan_change_label": PLAN_CHANGE_LABELS,
    "replay_error_label": REPLAY_ERROR_LABELS,
    "borrower_plan_label": BORROWER_PLAN_LABELS,
    "basis_label": BASIS_LABELS,
    "basis_metric_label": BASIS_METRIC_LABELS,
    "source_label": SOURCE_LABELS,
    "signal_label": SIGNAL_LABELS,
    "platform_label": PLATFORM_LABELS,
}
# 조기경보 원인 라벨(2026-11-11). 경보 문서 primary_cause·secondary_causes 값(str)을 그대로 키로 쓴다.
CAUSE_LABELS = {
    "sales_slump": "Sales slump",
    "settlement_hold": "Settlement hold",
    "return_spike": "Return spike",
    "cost_surge": "Cost increase",
    "high_cost_borrowing": "High-cost borrowing",
    "settlement_assigned": "Settlement assignment",
}
NO_CAUSE_LABEL = "—"
NO_LEDGER_LABEL = "No settlement ledger"
# collections·restructure는 미납 추심 전환 전에 경보 문서에 붙던 필드다(옛 문서 표시용).
_SHOWN_FIELDS = ("summary", "check_action", "signals", "collections", "restructure", "why_now", "outlook", "adjust_reason")
_JOURNAL_TEXT = ("why_now", "outlook", "adjust_reason")
_CASE_FIELDS = ("recent_alert", "collections", "restructure")
# 제안서에서 가명 토큰을 복원할 필드. 고객 문구(text·sent_text)는 토큰이 없어 그대로 보인다.
_PROPOSAL_FIELDS = ("reason", "hardship", "evidence")
_ITEM_KEY = re.compile(r"i(\d+)(?:p(\d+))?")


class MonitoringStore(Protocol):
    def list_loans(self, limit: int) -> list[dict[str, Any]]: ...

    def get_loan(self, loan_id: str) -> dict[str, Any] | None: ...

    def list_alerts(self, loan_id: str, replay_id: str) -> list[dict[str, Any]]: ...

    def get_contacts(self, loan_id: str, replay_id: str) -> dict[str, Any] | None: ...


def load_monitoring_raw(store: RawStore, loan: Mapping[str, Any]) -> RawData | None:
    raw = load_case_raw("loans", loan, store, lambda *_: None)
    return RawData(*raw) if raw else None


def loan_view(
    loan: Mapping[str, Any],
    alerts: list[dict[str, Any]],
    raw: RawData | None,
    key: bytes,
    *,
    restore: bool,
    contacts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    pii, model_text, raw_text = _text_functions(raw, key, restore)
    mon = loan.get("monitoring") or {}
    weeks = mon.get("weeks") or []
    rows = [w["row"] for w in weeks]
    usd = is_usd(loan)
    catalog = {f"{'F' if k.startswith(('projected_', 'due_balance', 'shortfall_date', 'next_due_on')) else 'W'}:{r['week']}:{k}": v
               for r in rows for k, v in r.items()}
    catalog.update({f"B:{k}": v for k, v in (loan.get("baseline") or {}).items()})
    ledger_rows = [r for r in rows if "order_gross_cents" in r]
    ledger_note = _(NO_LEDGER_LABEL) if weeks and not ledger_rows else None
    journal = _journal_view(weeks, catalog)
    for line in journal["lines"] if journal else ():
        line.update(_map_strings({k: line[k] for k in _JOURNAL_TEXT}, model_text))
    market_rows = [r for r in rows if "mkt_cancel_rate" in r]
    shown: list[dict[str, Any]] = []
    cases: list[dict[str, Any]] = []
    wanted: dict[str, None] = {}
    for doc in sorted(alerts, key=lambda d: d.get("week", 0)):
        if doc.get("kind") == "repayment_case":
            text = _map_strings({k: doc.get(k) for k in _CASE_FIELDS}, model_text)
            proposal = doc.get("proposal")
            if proposal:
                proposal = {**proposal, **_map_strings({k: proposal.get(k) for k in _PROPOSAL_FIELDS}, model_text)}
                if _pending(proposal) and is_usd(doc):
                    proposal["text_choices"] = usd_text_choices(proposal.get("script_id", ""), "modify", RepaymentCase.from_doc(doc))
            cases.append(
                {
                    **doc,
                    **text,
                    "proposal": proposal,
                    "decidable": _pending(text["restructure"]),
                    "proposal_decidable": _pending(proposal),
                }
            )
            continue
        text = _map_strings({k: doc.get(k) for k in _SHOWN_FIELDS}, model_text)
        signals = []
        for s in text["signals"] or ():
            signals.append(
                {
                    "kind": s["kind"],
                    "text": s["text"],
                    "evidence": [(m, catalog.get(m)) for m in s.get("metric_ids", ())],
                    "txn_ids": list(s.get("txn_ids", ())),
                    "source": s.get("source"),
                }
            )
            for t in s.get("txn_ids", ()):
                wanted.setdefault(t, None)
        restructure = text["restructure"]
        shown.append(
            {
                **doc,
                **text,
                "signals": signals,
                "decidable": _pending(restructure),
                "cause_label": i18n.label(CAUSE_LABELS, doc.get("primary_cause"), NO_CAUSE_LABEL),
                "secondary_labels": [i18n.label(CAUSE_LABELS, c) for c in doc.get("secondary_causes") or ()],
                "auto_contacts": _auto_contacts(mon, doc.get("alert_id"), contacts),
            }
        )
    transactions = [
        {
            "txn_id": t.txn_id,
            "booked_on": t.booked_on.isoformat(),
            "amount_cents": getattr(t, "amount_cents", None),
            "description": raw_text(t.description),
        }
        for t in (raw.transactions if raw else ())
        if t.txn_id in wanted
    ]
    plan = _plan_view(loan.get("repayment") or {})
    if not restore:
        # 심사역이 입력한 사유는 쓸 때 가명처리하지 않는다. 감사자에게는 이 건의 가명처리기로 가려 보여 준다.
        officer_text = raw_text if raw else None
        for item in (*shown, *cases):
            item["restructure"] = entered_text_for_display(item.get("restructure"), ("reason",), officer_text)
        for case in cases:
            case["proposal"] = entered_text_for_display(case.get("proposal"), ("decision_reason",), officer_text)
        plan["plan_change"] = entered_text_for_display(plan["plan_change"], ("reason",), officer_text)
    return {
        "loan": loan,
        "monitoring": mon,
        "weeks": weeks,
        "alerts": shown,
        "cases": cases,
        "transactions": transactions,
        "pii": pii,
        "ledger_rows": ledger_rows,
        "ledger_note": ledger_note,
        "journal": journal,
        "market_rows": market_rows,
        "market_note": _("No marketplace data") if usd and weeks and not market_rows else None,
        "basis_cards": _basis_cards(loan, weeks),
        **({"signal_hits": signal_metrics(weeks)} if usd else {}),
        **plan,
        "holds": sorted(mon.get("holds") or (), key=lambda h: list(HOLD_LABELS).index(h) if h in HOLD_LABELS else 99),
        "auto_adjust": auto_adjust_state(loan),
    }


def _journal_view(weeks: list[dict[str, Any]], catalog: Mapping[str, Any]) -> dict[str, Any] | None:
    """USD 감시 일지: 주별 일지 줄(최신 주가 먼저)과 열린 사건. 일지 줄이 하나도 없는 옛 재생은 None."""
    entries = [(w["week"], w["watch"], w.get("row") or {}) for w in weeks if w.get("watch")]
    if not entries:
        return None
    lines: list[dict[str, Any]] = []
    incident: dict[str, Any] | None = None
    streaks: dict[tuple[str, str], int] = {}
    prev_week: int | None = None
    for week, watch, row in entries:
        if watch.get("stage") == "resolved":
            incident = None
        elif watch.get("incident_id"):
            if incident is None or incident["id"] != watch["incident_id"]:
                incident = {"id": watch["incident_id"], "since": week}
            incident["stage"] = watch["stage"]
        # 신호마다 끊김 없이 이어진 주 수(이번 주 포함). 일지가 빈 주가 끼면 처음부터 센다.
        contiguous = prev_week is not None and week == prev_week + 1
        streaks = {key: (streaks.get(key, 0) if contiguous else 0) + 1
                   for key in {(s.get("source"), s["code"]) for s in watch.get("signals") or ()}}
        prev_week = week
        sources = _journal_sources(watch, row, catalog)
        for src in sources:
            for sig in src["signals"]:
                sig["streak"] = streaks.get((src["source"], sig["code"]), 1)
        lines.append({
            "week": week,
            "stage": watch["stage"],
            "kind": watch.get("kind"),
            "quiet_weeks": watch.get("quiet_weeks") or 0,
            "agent": watch.get("agent"),
            "why_now": watch.get("why_now"),
            "outlook": watch.get("outlook"),
            "adjust_reason": watch.get("adjust_reason"),
            "alert_id": watch.get("alert_id"),
            "alert_action": watch.get("alert_action"),
            "notes": _journal_notes(watch),
            "sources": sources,
        })
    persisting = [{"code": sig["code"], "weeks": sig["streak"]}
                  for src in lines[-1]["sources"] for sig in src["signals"] if sig["streak"] >= SIGNAL_STREAK_MIN]
    lines.reverse()
    return {
        "lines": lines,
        "rows": _journal_rows(lines),
        "open": ({"stage": incident["stage"], "since": incident["since"], "persisting": persisting}
                 if incident else None),
    }


def _quiet_key(line: Mapping[str, Any]) -> tuple[tuple[str, str], ...] | None:
    """접어도 되는 조용한 주의 원천 상태. 정상 단계에 메모·경보·설명·신호가 하나라도 있으면 None."""
    if (line["stage"] != "normal" or line["notes"] or line["alert_id"]
            or any(line[k] for k in ("why_now", "outlook", "adjust_reason"))):
        return None
    states = tuple((s["source"], s["state"]) for s in line["sources"])
    return None if any(state == "signal" for _source, state in states) else states


def _journal_rows(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """최신 주가 먼저인 일지 줄을 화면 행으로 묶는다. 원천 상태가 같은 조용한 주가 2주 이상 이어지면 한 행으로 접는다."""
    rows: list[dict[str, Any]] = []
    run: list[dict[str, Any]] = []

    def flush() -> None:
        if len(run) >= QUIET_FOLD_MIN:
            weeks = sorted(ln["week"] for ln in run)
            rows.append({"quiet": True, "first": weeks[0], "last": weeks[-1], "weeks": weeks, "count": len(weeks),
                         "stage": run[0]["stage"], "sources": run[0]["sources"]})
        else:
            rows.extend({"quiet": False, "line": ln} for ln in run)
        run.clear()

    for line in lines:
        key = _quiet_key(line)
        if run and (key != _quiet_key(run[-1]) or line["week"] != run[-1]["week"] - 1):
            flush()
        if key is None:
            rows.append({"quiet": False, "line": line})
        else:
            run.append(line)
    flush()
    return rows


def _journal_notes(watch: Mapping[str, Any]) -> list[str]:
    keys = [watch.get("kind"), "fallback" if watch.get("agent") == "fallback" else None,
            "updated" if watch.get("alert_action") == "updated" else None]
    return [_(JOURNAL_LABELS[k], n=watch.get("quiet_weeks") or 0) for k in keys if k in JOURNAL_LABELS]


def _journal_sources(watch: Mapping[str, Any], row: Mapping[str, Any], catalog: Mapping[str, Any]) -> list[dict[str, Any]]:
    # 마켓 흐름이 있어도 그 주 스냅샷 행(mkt_*)이 없으면 자료 없음이다. 정상으로 보이지 않게 한다.
    market_missing = not watch.get("market") or "mkt_cancel_rate" not in row
    out = []
    for source in SOURCE_LABELS:
        signals = [
            {"code": s["code"], "strength": s.get("strength"),
             "evidence": [_evidence(m, catalog.get(m)) for m in s.get("metric_ids", ())]}
            for s in watch.get("signals") or () if s.get("source") == source
        ]
        state = "signal" if signals else "missing" if source == "market" and market_missing else "normal"
        out.append({"source": source, "state": state, "signals": signals})
    return out


def _evidence(metric_id: str, value: Any) -> dict[str, Any]:
    metric = metric_id.split(":")[-1]
    label, unit = EVIDENCE_LABELS.get(metric, (None, None))
    return {"id": metric_id, "metric": metric, "label": label, "unit": unit, "value": value}


def signal_metrics(weeks: list[dict[str, Any]]) -> dict[int, set[str]]:
    """주차 → 그 주 일지 신호가 인용한 지표 이름(근거 ID의 마지막 조각). 신호·일지가 없는 주는 빈 집합."""
    return {w["week"]: {m.split(":")[-1] for s in (w.get("watch") or {}).get("signals") or ()
                        for m in s.get("metric_ids", ())}
            for w in weeks}


def stage_label(stage: str | None) -> str:
    # 단계 "Watch"(관찰)는 조치 라벨 "Monitor"와 다른 영어다.
    return _(STAGE_LABELS.get(stage or "", stage or "-"))


def autonomy_reason_label(reason: str | None) -> str:
    """승인 사유 코드 → 표시명. 콜론 뒤 세부는 번역하지 않고 그대로 붙인다(예: "Hardship signal: sales_slump")."""
    code, sep, detail = (reason or "").partition(":")
    text = i18n.label(AUTONOMY_REASON_LABELS, code)
    return f"{text}: {detail}" if sep else text


def metric_label(metric: str | None) -> str:
    """점수 감점 지표 이름. 문장 속에 들어가 영어는 소문자다("Coupang cancel rate −9.0")."""
    text = METRIC_LABELS.get(metric or "")
    return _(text) if text else metric or "-"


def _basis_cards(loan: Mapping[str, Any], weeks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """승인 근거별 승인값·하한과 최근 값. 근거가 기록되지 않은 대출은 빈 목록."""
    cards = []
    for item in loan.get("approval_basis") or ():
        code = item["code"]
        entries = [(w["week"], e) for w in weeks for e in w.get("basis") or () if e.get("code") == code]
        last = entries[-1][1] if entries else None
        cards.append({
            "code": code,
            "metric": item.get("metric"),
            "approved": item.get("approved"),
            "floor": item.get("floor"),
            "latest": last.get("value") if last else None,
            "latest_week": entries[-1][0] if entries else None,
            "status": last.get("status") if last else None,
            "breach_week": next((n for n, e in entries if e.get("status") == "breach"), None),
        })
    return cards


def installment_label(item: Mapping[str, Any]) -> str:
    """회차 표시: 분할 회차는 "2-1회차"처럼."""
    part = item.get("part")
    return _("Installment %(no)s-%(part)s", no=item["no"], part=part) if part else _("Installment %(no)s", no=item["no"])


def _key_label(key: str) -> str:
    m = _ITEM_KEY.fullmatch(key)
    if not m:
        return key
    return installment_label({"no": m.group(1), "part": m.group(2)})


def _auto_contacts(
    mon: Mapping[str, Any], alert_id: str | None, contacts: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    """이 경보로 나간 단계 자동 안내(조기경보 1·2·3단계). 문구는 연락 기록 문서에서 ref로 찾는다.

    사전 동의 대출의 2·3단계(auto)는 일정을 바로 바꾸고 알린 기록이다. 옛 문서에는 stage3 키가 없다."""
    escalation = mon.get("escalation") or {}
    by_ref = {c.get("ref"): c for c in (contacts or {}).get("contacts") or () if c.get("by") == "early_warning"}
    out = []
    for stage in (1, 2, 3):
        rec = escalation.get(f"stage{stage}")
        if not rec or not alert_id or rec.get("alert_id") != alert_id:
            continue
        auto = bool(rec.get("auto"))
        default_script = {1: "balance_warning", 2: "auto_move_notice" if auto else "self_plan_offer",
                          3: "auto_split_notice"}[stage]
        sent = by_ref.get(f"{mon.get('replay_id')}-s{stage}") if rec.get("status") != "skipped" else None
        out.append(
            {
                "stage": stage,
                "on": rec.get("on"),
                "status": rec.get("status"),
                "reason": rec.get("reason"),
                "auto": auto,
                "change_id": rec.get("change_id"),
                "script_id": (sent or {}).get("script_id") or default_script,
                "text": (sent or {}).get("text"),
            }
        )
    return out


def _plan_view(led: Mapping[str, Any]) -> dict[str, Any]:
    """플랜 제안·변경 요청·변경 이력(2026-11-11). 옛 문서는 셋 다 없다."""
    amount = "amount_cents"
    installment = led.get("installment_cents") or 0
    by_key = {item_key(s): s for s in led.get("schedule") or ()}
    change = led.get("plan_change")
    if change:
        before = [
            {"label": _key_label(k), "due_on": s.get("due_on") if s else None,
             amount: item_amount(s, installment) if s else None}
            for k in change.get("replaces") or ()
            for s in (by_key.get(k),)
        ]
        after = [{"label": installment_label(i), "due_on": i.get("due_on"), amount: i.get(amount)}
                 for i in change.get("items") or ()]
        change = {**change, "before": before, "after": after}
    history = [_labelled(h) for h in led.get("plan_history") or ()]
    return {
        "offer": led.get("offer"),
        "plan_change": change,
        "plan_decidable": _pending(change),
        "plan_history": history,
    }


def _pending(request: Mapping[str, Any] | None) -> bool:
    """재조정 요청·추심 제안·플랜 변경 요청이 심사역 결정을 기다리는지."""
    return bool(request) and request.get("status") == "pending_officer"


def borrower_plan(loan: Mapping[str, Any], contacts: Mapping[str, Any] | None) -> dict[str, Any]:
    """차주 화면의 대출별 셀프 플랜 제안·플랜 변경 결과·받은 안내(2026-11-11).

    받은 안내는 오늘 날짜로 거르지 않고 재생의 시뮬레이션 날짜 그대로 모두 싣는다(2026-12-03, 데모용).
    """
    led = loan.get("repayment") or {}
    offer, change = led.get("offer"), led.get("plan_change")
    status = _borrower_plan_status(offer, change)
    records = (contacts or {}).get("contacts") or ()
    notices = [
        {"loan_id": loan["id"], "on": c.get("on") or "", "script_id": c.get("script_id"), "text": c.get("text"),
         "status": c.get("status"), "reason": c.get("reason"),
         "plan_status": status if c.get("script_id") == "self_plan_offer" else None}
        for c in records
        if c.get("by") in BORROWER_NOTICE_BY and c.get("status") == "sent" and c.get("on")
    ]
    # 제안 연락 기록이 아예 없을 때만 제안 발송일로 행을 만든다(보류된 제안 연락은 살리지 않는다).
    if offer and offer.get("sent_on") and not any(c.get("script_id") == "self_plan_offer" for c in records):
        notices.append({"loan_id": loan["id"], "on": offer["sent_on"], "script_id": "self_plan_offer", "text": None,
                        "status": "sent", "reason": None, "plan_status": status})
    return {"loan_id": loan["id"], "offer": offer, "plan_change": change,
            "notices": sorted(notices, key=lambda n: n["on"]), "status": status,
            "auto_adjust": _auto_adjust_view(loan), "auto_changes": _auto_changes(led)}


def _labelled(h: Mapping[str, Any]) -> dict[str, Any]:
    """플랜 변경 이력 항목의 바뀌기 전·후 회차에 회차 라벨을 붙인다."""
    return {
        **h,
        "before": [{**b, "label": _key_label(b["key"])} for b in h.get("before") or ()],
        "after": [{**a, "label": _key_label(a["key"])} for a in h.get("after") or ()],
    }


def _auto_adjust_view(loan: Mapping[str, Any]) -> dict[str, Any]:
    """사전 동의 상태(켜짐·꺼짐·없음)와 동의·끈 시각. 옛 대출은 none."""
    record = loan.get("auto_adjust") if isinstance(loan.get("auto_adjust"), Mapping) else {}
    return {"state": auto_adjust_state(loan), "terms_version": record.get("terms_version"),
            "consented_at": record.get("consented_at"), "withdrawn_at": record.get("withdrawn_at")}


def _auto_changes(led: Mapping[str, Any]) -> list[dict[str, Any]]:
    """사전 동의로 자동 적용된 일정 변경(읽기 전용)."""
    return [_labelled(h) for h in led.get("plan_history") or () if h.get("decided_by") == "auto"]


def _borrower_plan_status(offer: Mapping[str, Any] | None, change: Mapping[str, Any] | None) -> str | None:
    if not offer:
        return None
    status = offer.get("status")
    if status != "chosen":
        return status
    if change and change.get("status") in ("approved", "declined"):
        return change["status"]
    return "reviewing"
