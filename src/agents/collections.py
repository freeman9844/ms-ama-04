"""Collections 에이전트(L3, 스펙 §3.1·§3.3, 추심 심사역 승인 설계 §7).

- 상환일 자동이체가 처리되지 않은 미납 추심 건만 받는다. 조기경보는 참고 정보(recent_alert)일 뿐 연락 사유가 아니다.
- 에이전트는 제안만 한다(propose: 보낼 승인 스크립트, 재조정 상담 여부, 이유). 아무것도 보내지 않는다.
  제안서(build_proposal)는 실제로 보낼 문구·판단 근거·정책 확인 결과를 결정적으로 조립하고,
  심사역이 승인·수정·반려한 결정(settle_proposal)만 발송·재조정 요청이 된다(재조정 결정도 사람만 한다).
- 단계 자율(autonomy_for, 설계 §5.2): 어려움 신호 없는 첫 연체에 에이전트가 사전 승인 스크립트(AUTO_SEND_SCRIPTS)를
  제안했고 정책 확인을 모두 통과하면 심사역 승인 없이 그 문구를 그대로 보낸다(by="agent"). 판정은 LLM 없이 규칙으로 한다.
  그 밖의 건(재연체·어려움 신호·폴백 제안·검사 실패)은 모두 심사역 승인을 기다린다.
- 상환일 3일 전 안내(remind)는 LLM 없이 결정적으로 보낸다.
- 공정 추심 규칙(7일 7회, 08:00~21:00 KST)은 발송 시점에 결정적으로 강제한다. 위반이면 발송하지 않고 deferred로 남긴다.
  심사역이 승인·수정한 문구는 실제 시각으로 검사한다.
- 에이전트를 쓸 수 없거나 제안하지 않으면 최근 경보가 high면 hardship_offer, 아니면 missed_payment를 제안하고
  재조정 상담은 넣지 않는다. 폴백 제안도 같은 승인을 거친다.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from agents import usd_language
from agents.agent_session import AgentRunner, TargetCheckpoint, _fn, _Session
from agents.runtime import AgentSpec, Register, ToolHandler
from shared.contracts import HardshipCategory, UsdProduct
from shared.money import format_usd
from shared.product_context import has_foreign_money, is_usd, require_product
from shared.pseudonymize import has_token

COLLECTIONS_AGENT = "collections-agent"
KST = timezone(timedelta(hours=9))  # 한국은 서머타임이 없다
MAX_CONTACTS_PER_7_DAYS = 7
CONTACT_HOURS = (8, 21)
NOTE_MAX = 300
MESSAGE_MAX = 300
# 압박·위협이나 회수·한도 축소·부도·금리 변경으로 읽힐 수 있는 표현. 고객 문구에 들어가면 보내지 않는다.
BANNED_PHRASES: tuple[str, ...] = (
    "법적 조치",
    "압류",
    "소송",
    "고소",
    "형사",
    "신용불량",
    "가족",
    "직장",
    "회수",
    "한도 축소",
    "부도",
    "금리 인상",
    "즉시 상환",
    "강제",
)

# 준법 검토를 거친 스크립트만 쓴다(데모용 고정 카탈로그). 자리표시자는 회차·상환일·금액({no}, {due_on}, {amount})만 쓰고
# 개인 식별 정보 자리표시자는 두지 않는다. 추심 문구에는 셀프 상환 플랜 링크를 넣지 않는다.
USD_SCRIPTS = {
    "check_in": {"purpose": "Check-in", "text": "This is AMA Lending checking in. Please reply if you need support."},
    "payment_reminder": {"purpose": "Payment reminder", "text": "Your next payment is due on {due_on}. Please contact us if you need assistance."},
    "missed_payment": {"purpose": "Missed payment", "text": "The payment for installment {no}, due {due_on}, did not clear in full. The remaining amount is {amount}. Please contact us to discuss payment options."},
    "hardship_offer": {"purpose": "Optional hardship consultation", "text": "Installment {no}, due {due_on}, has an outstanding balance of {amount}. You may contact us to discuss scheduling options if you are experiencing difficulty."},
    "officer_callback": {"purpose": "Officer callback", "text": "A loan officer will contact you during business hours to discuss your account."},
}

# 미납과 함께 볼 때 재조정 상담 근거가 되는 조기경보 원인(스펙 §7.1).
HARDSHIP_CAUSES = {"sales_slump", "settlement_hold", "return_spike", "high_cost_borrowing"}
_HARDSHIP_CATEGORIES = [c.value for c in HardshipCategory if c.value != "none"]
# 저위험 첫 연체에 심사역 승인 없이 보낼 수 있는 사전 승인 스크립트(단계 자율, 설계 §5.2).
AUTO_SEND_SCRIPTS = ("check_in", "payment_reminder", "missed_payment")

PROPOSE_HINT = ("Rewrite reason and hardship_note as short plain English with qualitative grounds. "
                "Do not cite dates, dollar amounts or numbers other than the installment number and missed count; "
                "the officer already sees the installment details.")

INSTRUCTIONS = ("Review the missed installment and contacts. Propose only an approved script "
                "using propose. Never send a message. Explain grounds in English; monetary evidence is USD cents. "
                "Default to missed_payment. Suggest hardship consultation only for repeated missed payments or "
                "qualifying recent causes (sales_slump, settlement_hold, return_spike, high_cost_borrowing). "
                "Keep reason short and qualitative: do not cite dates, dollar amounts or numbers other than "
                "the installment number and missed count. If propose returns an error, fix the text and "
                "call propose again. "
                "Never set new repayment terms. Only an officer may approve a message or request.")

TOOLS: tuple[dict[str, Any], ...] = (
    _fn("get_case", "Return the missed installment, missed count and recent alert.", {}),
    _fn("get_contact_history", "Return recent contacts and remaining weekly contacts.", {}),
    _fn("list_scripts", "Return approved contact scripts.", {}),
    _fn(
        "propose",
        "Propose one approved script and optional hardship consultation to an officer. Never sends.",
        {
            "script_id": {"type": "string", "enum": list(USD_SCRIPTS)},
            "hardship_category": {"type": "string", "enum": [*_HARDSHIP_CATEGORIES, ""]},
            "hardship_note": {"type": "string"},
            "reason": {"type": "string"},
        },
    ),
)
OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        # "none"은 모델 자기보고용이다. 결과 decision은 제안이 항상 있으므로 늘 "proposed"다.
        "decision": {"type": "string", "enum": ["proposed", "none"]},
        "reason": {"type": "string"},
    },
    "required": ["decision", "reason"],
    "additionalProperties": False,
}


class CollectionsOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["proposed", "none"]
    reason: str


def collections_spec(model: str) -> AgentSpec:
    return usd_language.native_spec(AgentSpec(
        name=COLLECTIONS_AGENT,
        model=model,
        instructions=INSTRUCTIONS,
        tools=TOOLS,
        output_name="collections_decision",
        output_schema=OUTPUT_SCHEMA,
        output_model=CollectionsOutput,
    ), INSTRUCTIONS)


@dataclass(frozen=True)
class RepaymentCase:
    case_id: str
    loan_id: str
    installment_no: int
    due_on: date
    amount_cents: int
    missed_count: int
    recent_alert: dict[str, Any] | None
    product: UsdProduct
    as_of: date | None = None

    @property
    def money_fields(self):
        return {**self.product.model_dump(), "amount_cents": self.amount_cents}

    @property
    def contact_on(self) -> date:
        return self.as_of or self.due_on

    @classmethod
    def from_doc(cls, doc: Mapping[str, Any]) -> "RepaymentCase":
        inst = doc["installment"]
        if not is_usd(doc) or has_foreign_money(inst) or type(inst.get("amount_cents")) is not int:
            raise ValueError("Invalid USD installment")
        return cls(
            case_id=doc["case_id"],
            loan_id=doc["loan_id"],
            installment_no=inst["no"],
            due_on=date.fromisoformat(inst["due_on"]),
            amount_cents=inst["amount_cents"],
            product=require_product(doc),
            missed_count=doc["missed_count"],
            recent_alert=doc.get("recent_alert"),
            as_of=date.fromisoformat(doc.get("as_of") or inst["due_on"]),
        )


def _in_contact_hours(now: datetime) -> bool:
    return CONTACT_HOURS[0] <= now.astimezone(KST).hour < CONTACT_HOURS[1]


def _sent_in_window(contacts: Sequence[Mapping[str, Any]], on: date) -> int:
    """on까지 7일(on-6일~on) 안에 실제로 보낸(sent) 연락 수."""
    since = on - timedelta(days=6)
    return sum(1 for c in contacts if c.get("status") == "sent" and since <= date.fromisoformat(c["on"]) <= on)


def _banned_in(text: str) -> list[str]:
    english = ("legal action", "seize", "seizure", "lawsuit", "sue you", "will sue", "garnish", "prosecution", "your employer",
               "your family", "foreclosure", "repossession", "raise your interest", "increase your rate",
               "reduce your limit", "pay immediately", "immediate repayment", "declare default")
    return [p for p in (*BANNED_PHRASES, *english) if p in " ".join(text.casefold().split())]


def fair_check(contacts: Sequence[Mapping[str, Any]], on: date, now: datetime) -> str | None:
    """발송을 막는 사유. 횟수는 시뮬레이션 날짜(상환일·안내일), 시간대는 실제 KST 시각으로 본다."""
    if not _in_contact_hours(now):
        return "contact_hours"
    if _sent_in_window(contacts, on) >= MAX_CONTACTS_PER_7_DAYS:
        return "weekly_limit"
    return None


def message_issues(text: str) -> list[str]:
    """고객 문구가 연락 정책을 어기는 사유(한국어). 비어 있으면 통과."""
    if not text.strip():
        return ["문구가 비어 있습니다."]
    issues = []
    if len(text) > MESSAGE_MAX:
        issues.append(f"문구가 {MESSAGE_MAX}자를 넘습니다({len(text)}자).")
    issues += [f"금지 표현 '{p}'이(가) 들어 있습니다." for p in _banned_in(text)]
    if has_token(text):
        issues.append("가명 토큰이 들어 있습니다.")
    return issues


def remind(
    ref: str,
    contacts: Sequence[Mapping[str, Any]],
    on: date,
    now: datetime,
    *,
    script_id: str = "payment_reminder",
    by: str = "reminder",
    text: str | None = None,
) -> dict[str, Any]:
    """상환일 3일 전 안내(기본값). LLM 없이 공정 추심 규칙만 적용한다. text가 있으면 기록에 싣는다."""
    reason = fair_check(contacts, on, now)
    entry: dict[str, Any] = {
        "ref": ref,
        "on": on.isoformat(),
        "at": now.isoformat(),
        "script_id": script_id,
        "status": "deferred" if reason else "sent",
        "reason": reason,
        "by": by,
    }
    if text is not None:
        entry["text"] = text
    return entry


def render_script(script_id: str, case: RepaymentCase) -> str:
    """승인 스크립트에 회차·상환일·금액을 채운 실제 고객 문구."""
    return USD_SCRIPTS[script_id]["text"].format(
        no=case.installment_no, due_on=case.due_on.isoformat(), amount=format_usd(case.amount_cents)
    )


@dataclass
class CollectionsContext:
    case: RepaymentCase
    contacts: Sequence[Mapping[str, Any]]
    now: datetime
    mask: Callable[[str], str]
    borrower_contacts_7d: int | None = None
    draft: dict[str, Any] | None = field(default=None, init=False)

    def get_case(self, _: dict[str, Any]) -> dict[str, Any]:
        c = self.case
        recent = None
        if c.recent_alert:
            # 원인(primary_cause·secondary_causes)은 참고 정보로 전달만 한다. 옛 경보 문서엔 없어 None·[]가 된다.
            recent = {
                **{k: c.recent_alert[k] for k in ("severity", "signals", "week", "alert_id") if k in c.recent_alert},
                "summary": self.mask(str(c.recent_alert.get("summary") or "")),
                "primary_cause": c.recent_alert.get("primary_cause"),
                "secondary_causes": list(c.recent_alert.get("secondary_causes") or []),
            }
            if c.recent_alert.get("check_action") is not None:
                recent["check_action"] = self.mask(str(c.recent_alert["check_action"]))
        return {
            "case_id": c.case_id,
            "installment_no": c.installment_no,
            "due_on": c.due_on.isoformat(),
            **c.money_fields,
            "missed_count": c.missed_count,
            "recent_alert": recent,
        }

    def get_contact_history(self, _: dict[str, Any]) -> dict[str, Any]:
        on = self.case.contact_on
        since = on - timedelta(days=6)
        recent = [c for c in self.contacts if since <= date.fromisoformat(c["on"]) <= on]
        sent = self.borrower_contacts_7d if self.borrower_contacts_7d is not None else _sent_in_window(self.contacts, on)
        return {
            "recent": [{k: c.get(k) for k in ("on", "script_id", "status", "reason")} for c in recent[-10:]],
            "remaining_this_week": max(0, MAX_CONTACTS_PER_7_DAYS - sent),
            "contact_hours_kst": f"{CONTACT_HOURS[0]:02d}:00-{CONTACT_HOURS[1]:02d}:00",
        }

    def list_scripts(self, _: dict[str, Any]) -> dict[str, Any]:
        return {"scripts": [{"script_id": k, **v} for k, v in USD_SCRIPTS.items()]}

    def propose(self, args: dict[str, Any]) -> dict[str, Any]:
        if self.draft is not None:
            return {"error": "already_proposed"}
        script_id = args.get("script_id")
        if script_id not in USD_SCRIPTS:
            return {"error": "unknown_script"}
        category = args.get("hardship_category") or ""
        if category and category not in _HARDSHIP_CATEGORIES:
            return {"error": "invalid_category"}
        hardship = None
        texts = [str(args.get("reason") or "")]
        if category:
            texts.append(str(args.get("hardship_note") or ""))
        found = [i for s in texts for i in usd_language.issues(
            s, [self.case.amount_cents], [self.case.missed_count, self.case.installment_no])]
        if found or any(_banned_in(s) for s in texts):
            # 모델이 고쳐 다시 제안할 수 있게 거절 사유를 돌려준다.
            return {"error": "invalid_proposal_language_or_evidence", "issues": found or ["banned_phrase"],
                    "hint": PROPOSE_HINT}
        if category:
            hardship = {"category": category, "note": self.mask(str(args.get("hardship_note") or ""))[:NOTE_MAX]}
        self.draft = {
            "script_id": script_id,
            "hardship": hardship,
            "reason": self.mask(str(args.get("reason") or ""))[:NOTE_MAX],
            "by": "agent",
        }
        return {"accepted": True}

    def handlers(self) -> dict[str, ToolHandler]:
        return {
            "get_case": self.get_case,
            "get_contact_history": self.get_contact_history,
            "list_scripts": self.list_scripts,
            "propose": self.propose,
        }


@dataclass
class CollectionsResult:
    decision: str
    reason: str
    draft: dict[str, Any] | None
    record: dict[str, Any]
    conversations: list[str]


def _fallback_draft(case: RepaymentCase) -> dict[str, Any]:
    if (case.recent_alert or {}).get("severity") == "high":
        script_id, reason = "hardship_offer", "A recent high alert supports offering an optional hardship consultation."
    else:
        script_id, reason = "missed_payment", "Notify the borrower about the outstanding installment."
    return {"script_id": script_id, "hardship": None, "reason": reason, "by": "fallback"}


def _fallback(ctx: CollectionsContext, reason: str) -> CollectionsResult:
    # 에이전트가 실패 전에 제안했으면 그 제안을 쓴다.
    if ctx.draft is None:
        ctx.draft = _fallback_draft(ctx.case)
    return CollectionsResult("proposed", reason, ctx.draft, {"error": reason}, [])


def act(ctx: CollectionsContext, *, runner: AgentRunner | None, model: str,
        checkpoint: TargetCheckpoint | None = None, register: Register | None = None) -> CollectionsResult:
    if runner is None:
        return _fallback(ctx, "agents_disabled")
    session = _Session(runner, checkpoint, register)
    text = ctx.mask(f"Review missed installment {ctx.case.installment_no}.")
    run, _ = session.run(collections_spec(model), text, ctx.handlers())
    if run is None:
        result = _fallback(ctx, "agent_error")
        result.conversations = session.conversations
        return result
    out: CollectionsOutput = run.output  # type: ignore[assignment]
    record = {**usd_language.run_record(run, ctx.case.product), "model": model, "reported": out.decision}
    if ctx.draft is None:
        # 에이전트가 제안하지 않아도 심사역 승인 단계는 거친다(폴백 제안).
        ctx.draft = _fallback_draft(ctx.case)
        record["draft_fallback"] = "no_proposal"
    # 제안은 항상 있다(없으면 위에서 폴백). 모델이 보고한 decision은 record에만 남긴다.
    return CollectionsResult("proposed", ctx.draft["reason"], ctx.draft, record, session.conversations)


def _check(check_id: str, ok: bool, detail: str) -> dict[str, Any]:
    return {"id": check_id, "ok": ok, "detail": detail}


def _hardship_grounds(case: RepaymentCase) -> bool:
    return case.missed_count >= 2 or (case.recent_alert or {}).get("primary_cause") in HARDSHIP_CAUSES


def build_proposal(
    case: RepaymentCase,
    draft: Mapping[str, Any],
    contacts: Sequence[Mapping[str, Any]],
    now: datetime,
    escalation: Sequence[Mapping[str, Any]],
    mask: Callable[[str], str],
    *, borrower_contacts_7d: int | None = None,
) -> dict[str, Any]:
    """심사역 승인용 제안서(스펙 §7.2). 실제로 보낼 문구·판단 근거·정책 확인 결과를 LLM 없이 조립한다."""
    script_id = str(draft.get("script_id"))
    approved = script_id in USD_SCRIPTS
    text = render_script(script_id, case) if approved else ""
    hardship = draft.get("hardship")
    if hardship:
        hardship = {"category": hardship.get("category"), "note": mask(str(hardship.get("note") or ""))[:NOTE_MAX]}
    alert = case.recent_alert
    recent = None
    if alert:
        check_action = alert.get("check_action")
        recent = {
            "severity": alert.get("severity"),
            "primary_cause": alert.get("primary_cause"),
            "summary": mask(str(alert.get("summary") or "")),
            "check_action": mask(str(check_action)) if check_action is not None else None,
        }
    sent_7d = borrower_contacts_7d if borrower_contacts_7d is not None else _sent_in_window(contacts, case.contact_on)
    local = now.astimezone(KST)
    in_hours = _in_contact_hours(now)
    hours = f"{CONTACT_HOURS[0]:02d}:00~{CONTACT_HOURS[1]:02d}:00"
    details = {"approved_script": "Script is in the approved catalog.", "contact_hours": f"Contact hours: {hours} KST; now {local:%H:%M}.",
               "weekly_limit": f"{sent_7d} contacts in seven days; limit {MAX_CONTACTS_PER_7_DAYS}.",
               "banned_words": "Check for prohibited expressions.", "pii_tokens": "Check for pseudonym tokens.",
               "hardship_grounds": "Check repeated missed payments or a qualifying recent alert."}
    oks = {"approved_script": approved, "contact_hours": in_hours, "weekly_limit": sent_7d < MAX_CONTACTS_PER_7_DAYS,
           "banned_words": not _banned_in(text), "pii_tokens": not has_token(text)}
    if hardship:
        oks["hardship_grounds"] = _hardship_grounds(case)
    checks = [_check(k, ok, ("Pass: " if ok else "Fail: ") + details[k]) for k, ok in oks.items()]
    return {
        **case.product.model_dump(),
        "status": "pending_officer",
        "script_id": script_id,
        "text": text,
        "hardship": hardship,
        "reason": mask(str(draft.get("reason") or "")),
        "by": draft.get("by"),
        "evidence": {
            "installment_no": case.installment_no,
            "due_on": case.due_on.isoformat(),
            "contact_on": case.contact_on.isoformat(),
            **case.money_fields,
            "missed_count": case.missed_count,
            "recent_alert": recent,
            "contacts_7d": sent_7d,
            "escalation": [{k: e.get(k) for k in ("script_id", "on", "status")} for e in escalation],
        },
        "checks": checks,
        "created_at": now.isoformat(),
    }


@dataclass
class Settled:
    proposal: dict[str, Any]
    contact: dict[str, Any] | None
    restructure: dict[str, Any] | None
    errors: list[str]


def autonomy_for(case: RepaymentCase, proposal: Mapping[str, Any], *, enabled: bool) -> dict[str, Any]:
    """자동 발송(auto)인지 심사역 승인(officer)인지 LLM 없이 정한다. reasons는 승인으로 보내는 사유 코드다."""
    reasons = []
    if not enabled:
        reasons.append("auto_send_disabled")
    if case.missed_count != 1:
        reasons.append("not_first_miss")
    if proposal.get("script_id") not in AUTO_SEND_SCRIPTS:
        reasons.append("script_needs_officer")
    # 경보 원인은 case에서 읽는다(제안서 evidence.recent_alert에는 secondary_causes가 없다).
    alert = case.recent_alert or {}
    signals = [(proposal.get("hardship") or {}).get("category")]
    signals += [c for c in (alert.get("primary_cause"), *(alert.get("secondary_causes") or ())) if c in HARDSHIP_CAUSES]
    if alert.get("severity") == "high":
        signals.append("severity_high")
    reasons += [f"hardship_signal:{s}" for s in dict.fromkeys(s for s in signals if s)]
    if proposal.get("by") == "fallback":
        reasons.append("fallback_draft")
    reasons += [f"check_failed:{k['id']}" for k in proposal.get("checks") or () if not k.get("ok")]
    return {"mode": "officer" if reasons else "auto", "reasons": reasons}


def usd_text_choices(script: str, decision: str, case: RepaymentCase) -> list[str]:
    if script not in USD_SCRIPTS:
        return []
    choices = [render_script(script, case)]
    if decision == "modify":
        choices.append(f"Your balance is {format_usd(case.amount_cents)}.")
    return choices


def proposal_text_issues(text: str, script: str, decision: str, case: RepaymentCase) -> list[str]:
    issues = message_issues(text)
    choices = usd_text_choices(script, decision, case)
    if not choices:
        return ["This proposal does not have an approved USD script."]
    if issues or text not in choices:
        return ["Choose one of the following exact messages: " + " | ".join(choices)]
    return []


def settle_proposal(
    proposal: Mapping[str, Any],
    decision: str,
    *,
    text: str | None,
    include_hardship: bool | None,
    reason: str,
    contacts: Sequence[Mapping[str, Any]],
    now: datetime,
    officer_id: str,
    case: RepaymentCase,
    by: Literal["officer", "agent"] = "officer",
) -> Settled:
    """심사역 결정(승인·수정·반려)을 적용한다(스펙 §7.3). 오류가 있으면 아무것도 보내거나 바꾸지 않는다.

    by="agent"는 저위험 첫 연체 자동 발송이다. 심사역이 없으므로 officer_id를 남기지 않는다.
    """
    unchanged = dict(proposal)
    if proposal.get("status") != "pending_officer":
        return Settled(unchanged, None, None, ["이미 결정된 제안입니다."])
    reason = (reason or "").strip()
    decider = {"decided_by": by, "officer_id": officer_id if by == "officer" else None}
    # 재조정 상담은 에이전트 권고일 뿐, 심사역이 명시적으로 포함할 때만 요청을 만든다(기본은 문구만 발송).
    hardship = proposal.get("hardship") if include_hardship is True else None
    if include_hardship is True and not hardship and decision in ("approve", "modify"):
        return Settled(unchanged, None, None, ["제안에 재조정 상담이 없어 포함할 수 없습니다."])
    if decision == "approve":
        send_text = str(proposal.get("text") or "")
    elif decision == "modify":
        send_text = text or ""
    elif decision == "reject":
        if not reason:
            return Settled(unchanged, None, None, ["반려 사유를 입력해 주세요."])
        decided = {**proposal, "status": "rejected", **decider, "decided_at": now.isoformat(),
                   "decision_reason": reason}
        return Settled(decided, None, None, [])
    else:
        return Settled(unchanged, None, None, [f"알 수 없는 결정입니다: {decision}"])
    issues = proposal_text_issues(send_text, str(proposal.get("script_id")), decision, case)
    if issues:
        return Settled(unchanged, None, None, issues)
    contact = remind(case.case_id, contacts, case.contact_on, now, script_id=str(proposal.get("script_id")), by=by,
                     text=send_text)
    if by == "officer":
        contact["officer_id"] = officer_id
    restructure = None
    if hardship:
        restructure = {
            "request_id": f"rs-{case.case_id}",
            "category": hardship["category"],
            "note": str(hardship.get("note") or "")[:NOTE_MAX],
            "status": "pending_officer",
            "created_at": now.isoformat(),
        }
    decided = {**proposal, "status": "approved" if decision == "approve" else "modified", **decider,
               "decided_at": now.isoformat(), "decision_reason": reason}
    if decision == "modify":
        decided["sent_text"] = send_text
    return Settled(decided, contact, restructure, [])
