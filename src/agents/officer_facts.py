"""Server-rendered evidence choices. The model selects keys, never labels, values or units."""

import re
from collections.abc import Mapping
from typing import Any

from shared.amount_advice import has_proposal
from shared.money import format_usd

SETTLEMENT_RATE = "cashflow.settlement.pg_reconciliation_ratio"

_OFFER = re.compile(
    r"감액|대체\s*금액|대안(?:\s*금액|으로)|일부만\s*승인|한도(?:만큼|까지)\s*(?:대출|승인)|"
    r"(?:금액|대출|신청액|한도).{0,35}(?:낮추|줄이|축소)|"
    r"\b(?:counteroffer|(?:smaller|lower|reduced) (?:amount|loan)|partial approval|"
    r"reduce (?:it|the (?:loan|amount|request))|(?:would|could|should) (?:offer|lend)|"
    r"(?:offer|lend|approve|suggest|recommend)\s+\d+|lend (?:up to |at )?the (?:policy )?(?:limit|cap))\b", re.I)
_MONEY = re.compile(r"(?:[₩$]|\b(?:krw|usd)\b|\d[\d,.]*\s*(?:[억만천백]*\s*원|million|thousand|[mk]\b)|"
                    r"\d{1,3}(?:,\d{3})+|\d{5,}|[일이삼사오육칠팔구십백천만억]+\s*원|\b(?:won|dollars?)\b)", re.I)
_IMPLICIT = re.compile(r"(?:이면|라면|수준이면).{0,16}(?:적절|충분|진행|적당)|정도가\s*적당|"
                       r"\b(?:would work|would (?:be|make) (?:a |the )?(?:prudent|safer|suitable)|"
                       r"(?:suitable|prudent|recommended|appropriate) loan size)\b", re.I)
_EN_AMOUNT = r"(?:KRW|₩|USD|\$)\s*\d[\d,]*(?:\.\d{1,2})?"
_KO_AMOUNT = r"\d[\d,]*\s*(?:억|천만|백만|만|천)?\s*원"
_DEPOSIT_CHECK = re.compile(
    rf"\b(?:match|compare|reconcile|verify|check)\s+(?:the\s+)?(?:{_EN_AMOUNT}\s+deposit\b|deposit of\s+{_EN_AMOUNT}\b)|"
    rf"(?:{_KO_AMOUNT}(?:의|짜리)?\s*입금|입금액\s*{_KO_AMOUNT})"
    r"(?=[^.!?;\n]{0,40}(?:대조|확인))", re.I)
_VERDICT = re.compile(r"승인|거절|비권고|판단\s*보류|감액|조건부|"
                      r"\b(?:approv\w*|declin\w*|reject\w*|refer the request|defer judgment|"
                      r"(?:wise|unwise|safe) to proceed|go ahead with the loan)\b", re.I)


def counteroffer(text: str, requested: int | None, *, usd: bool = False) -> bool:
    # Field labels describe facts, not imperative verbs ("policy limit KRW …").
    clauses = re.sub(r"\bpolicy (?:limit|cap)\b|(?:실제\s*)?승인액(?:은|는)?", "field", text, flags=re.I)
    return bool(_OFFER.search(text) or has_proposal(clauses, requested, usd=usd) or (_MONEY.search(text) and _IMPLICIT.search(text)))


def reviewed_detail(text: str, requested: int | None) -> bool:
    return bool(text.strip() and not (_VERDICT.search(text) or counteroffer(text, requested)
                                      or _MONEY.search(_DEPOSIT_CHECK.sub("", text))))


def evidence_menu(snapshot: Mapping[str, Any]) -> dict[str, str]:
    app = snapshot.get("application") or {}
    missing = "not recorded"
    facts: dict[str, str] = {}

    def amount(value: Any) -> str:
        return format_usd(value) if type(value) is int else missing

    def money(path: str, label: str, value: Any) -> None:
        facts[path] = f"{label}: {amount(value)}"

    policy = snapshot.get("policy") or {}
    officer = snapshot.get("officer_decision") or {}
    cf = snapshot.get("cashflow") or {}
    money("application.requested_amount_cents", "Requested amount", app.get("requested_amount_cents"))
    money("policy.max_amount_cents", "Policy limit", policy.get("max_amount_cents"))
    money("officer_decision.amount_cents", "Officer-approved amount",
          officer.get("amount_cents") if officer.get("decision") in ("approve", "conditional") else None)
    money("cashflow.features.avg_monthly_inflow_cents", "Average monthly inflow",
          (cf.get("features") or {}).get("avg_monthly_inflow_cents"))

    # These branches are the console's allowlisted, factual snapshot, not agent prose.
    # Keep a row's rule code or month when displaying one of its members.
    def walk(path: str, label: str, value: Any) -> None:
        if path in facts or value is None:
            return
        if isinstance(value, Mapping):
            for key, child in value.items():
                walk(f"{path}.{key}", f"{label} · {key}", child)
        elif isinstance(value, (tuple, list)):
            for index, child in enumerate(value):
                row = (child.get("code") or child.get("month")) if isinstance(child, Mapping) else None
                walk(f"{path}.{index}", f"{label} [{row or index}]", child)
        elif isinstance(value, (str, bool, int, float)):
            is_money = path.rsplit(".", 1)[-1].endswith("_cents")
            facts[path] = f"{label}: {amount(value) if is_money else value}"

    walk("policy", "Policy", policy)
    walk("cashflow", "Cash flow", cf)
    settlement = cf.get("settlement") or {}
    ratio = settlement.get("pg_reconciliation_ratio") if settlement.get("available") is True else None
    percent = f"{ratio * 100:g}%" if type(ratio) in (int, float) and 0 <= ratio <= 1 else missing
    facts[SETTLEMENT_RATE] = f"Settlement reconciliation rate: {percent}"
    if "cashflow.features.pg_reconciliation_ratio" in facts:
        facts["cashflow.features.pg_reconciliation_ratio"] = facts[SETTLEMENT_RATE]
    capacity = cf.get("capacity") or {}
    if "short_months" in capacity:
        rows = {r.get("month"): r for r in cf.get("monthly") or ()}
        reasons = []
        for index, month in enumerate(capacity["short_months"]):
            row = rows.get(month, {})
            if all(type(row.get(k)) in (int, float) for k in ("revenue_cents", "operating_out_cents")):
                reason = "Revenue less operating outflows does not cover existing debt service and the new installment."
            else:
                reason = "The revenue or expense record is incomplete."
            reasons.append(f"{month}: {reason}")
            facts[f"cashflow.capacity.short_months.{index}"] = reasons[-1]
        if reasons:
            facts["cashflow.capacity.short_months"] = "\n".join(reasons)
        elif rows:
            facts["cashflow.capacity.short_months"] = "No recorded month has a shortfall."
    walk("officer_decision.decision", "Officer decision", officer.get("decision"))
    walk("application.requested_tenor_months", "Requested term (months)", app.get("requested_tenor_months"))

    opinion = snapshot.get("agent_opinion") or {}
    if (opinion.get("review_passed") is True and opinion.get("state") != "legacy"
            and opinion.get("recommendation") in ("approve", "refer", "decline")):
        for group, label in (("claims", "Reviewed evidence"), ("officer_checks", "Next check")):
            for index, item in enumerate(opinion.get(group) or ()):
                evidence = item.get("evidence") or {}
                refs = [f"{key}: {amount(v) if key.endswith('_cents') else v}"
                        for key, v in evidence.items() if type(v) in (int, float)]
                refs.extend(t for t in item.get("txn_ids") or ()
                            if isinstance(t, str) and re.fullmatch(r"[a-zA-Z0-9_:.~-]{1,128}", t))
                text = item.get("text") or ""
                if refs:
                    detail = text if reviewed_detail(text, app.get("requested_amount_cents")) else ""
                    evidence_text = ", ".join(refs)
                    facts[f"agent_opinion.{group}.{index}"] = (
                        f"{label}: {detail} ({evidence_text})" if detail else f"{label}: {evidence_text}")
    return facts
