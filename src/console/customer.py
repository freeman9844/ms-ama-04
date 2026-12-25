"""고객 신청 페이지의 동의 문구와 진행 상태 표시. 내부 근거(지표·정책 코드·에이전트 서술)는 내보내지 않는다."""

from dataclasses import dataclass
from typing import Any

from pydantic import TypeAdapter

from console.i18n import _
from shared.contracts import MAX_TENOR_MONTHS, MIN_TENOR_MONTHS
from shared.money import RequestedUsdCents, parse_usd_cents
from shared.product_context import has_foreign_money

_USD_PRINCIPAL = TypeAdapter(RequestedUsdCents)
CONSENT_FIELDS = ("consent_account", "consent_tax", "consent_pg")
# 항목명·설명과 APPLY_ERRORS는 영어 원문이다. 화면(apply.html)에서 _()로 번역한다.
CONSENT_ITEMS = (
    ("consent_account", "bank account transaction history", "Deposits, withdrawals and balances (last 12 months)"),
    ("consent_tax", "Hometax tax filing records", "Value-added tax and comprehensive income tax returns"),
    ("consent_pg", "PG and marketplace settlement records",
     "Sales and settlements by channel, such as Smart Store and Coupang, plus ratings, review counts, seller grade and suspension history"),
)
APPLY_ERRORS = {
    "consent_required": "You must consent to all three data types to apply.",
    "applicant_invalid": "Choose the applying business from the list.",
    "amount_invalid": "Enter $100–$10,000 USD with at most two decimal places.",
    "tenor_invalid": f"Enter a loan term of {MIN_TENOR_MONTHS} to {MAX_TENOR_MONTHS} months.",
}

_REVIEWING = frozenset(
    {"received", "consent_granted", "data_assembled", "data_incomplete", "underwritten", "assessed"}
)
_OFFICER = frozenset({"awaiting_officer", "escalated"})


@dataclass(frozen=True)
class CustomerStatus:
    label: str
    tone: str
    message: str
    refresh: bool
    step: int | None  # 0 접수 · 1 데이터 심사 · 2 심사역 검토 · 3 결과
    approved: bool = False
    stopped: bool = False
    amount_cents: int | None = None


def _interrupted_step(doc: dict[str, Any]) -> int | None:
    for event in reversed(doc.get("timeline") or []):
        state = event.get("status")
        if state in _OFFICER:
            return 2
        if state == "received":
            return 0
        if state in _REVIEWING:
            return 1
    return None


def customer_status(doc: dict[str, Any] | None) -> CustomerStatus:
    if doc is None:
        return CustomerStatus(_("Awaiting receipt"), "pending", _("We are receiving your application. This page will refresh shortly."), True, 0)
    status = doc.get("status")
    if status in _OFFICER:
        return CustomerStatus(_("Under officer review"), "pending", _("A credit officer is reviewing your application."), True, 2)
    if status in {"approved", "conditionally_approved"}:
        decision = doc.get("officer_decision") or {}
        return CustomerStatus(_("Approved"), "good", _("Your loan has been approved."), False, 3,
                              amount_cents=decision.get("amount_cents"), approved=True)
    if status == "declined":
        return CustomerStatus(_("Declined"), "bad", _("This application was not approved. If you disagree with the decision, you can file a grievance from the Grievances menu under My loans."), False, 3)
    if status in _REVIEWING or status is None:
        return CustomerStatus(_("Under review"), "pending", _("We are reviewing your application with the data you provided."), True, 1)
    step = _interrupted_step(doc)
    if status == "withdrawn":
        withdrawal = doc.get("withdrawal")
        reason = withdrawal.get("reason") if isinstance(withdrawal, dict) else None
        if reason == "consent_expired":
            title, text = _("Closed: consent expired"), _("The review has ended because your consent to data use expired.")
        elif reason == "consent_purpose_ended":
            title, text = _("Closed: consent purpose ended"), _("The review has ended because the purpose of your consent to data use has ended.")
        elif reason == "consent_missing":
            title, text = _("Closed: consent not found"), _("The review has ended because we could not confirm your consent to data use.")
        else:
            title, text = _("Closed: consent revoked"), _("The review has ended because your consent to data use was revoked.")
        return CustomerStatus(title, "bad", text, False, step, stopped=True)
    return CustomerStatus(_("Closed"), "bad", _("Processing of your application has ended. Please contact customer service for details."), False, step, stopped=True)


def parse_requested_usd_cents(text: str) -> int:
    return _USD_PRINCIPAL.validate_python(parse_usd_cents(text))


def validate_apply(form: dict[str, str], applicants: tuple[str, ...]) -> str | None:
    """오류 코드를 돌려준다. 동의를 가장 먼저 본다."""
    if not all(form.get(f) == "on" for f in CONSENT_FIELDS):
        return "consent_required"
    return validate_request(form, applicants)


def validate_request(form: dict[str, str], applicants: tuple[str, ...]) -> str | None:
    """신청인·금액·기간 오류 코드. 고객 신청(/apply)과 콘솔 신규 신청이 같은 기준을 쓴다."""
    if form.get("applicant_id", "").strip() not in applicants:
        return "applicant_invalid"
    if {"product_version", "currency", "language", "requested_amount_cents"} & form.keys() or has_foreign_money(form):
        return "amount_invalid"
    try:
        parse_requested_usd_cents(form.get("requested_amount_usd", ""))
    except ValueError:
        return "amount_invalid"
    tenor = _digits(form.get("requested_tenor_months", ""))
    if tenor is None or not MIN_TENOR_MONTHS <= tenor <= MAX_TENOR_MONTHS:
        return "tenor_invalid"
    return None


def _digits(text: str) -> int | None:
    cleaned = text.replace(",", "").strip()
    return int(cleaned) if cleaned.isascii() and cleaned.isdigit() else None
