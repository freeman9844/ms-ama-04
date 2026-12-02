"""동의 안내문·이의제기 회신 초안 에이전트(스펙 §3.1 Consent Lifecycle L4, §4.1 이의제기).

- 도구 없이 사실(facts)만 받아 쉬운 영어 안내문을 쓴다. 개인 식별 정보는 넘기지 않는다.
- 결과는 결정적으로 검사한다(필수 사실 포함, 근거 없는 숫자 금지). 통과하지 못하면 템플릿 문안을 쓴다.
- 이의제기 회신은 기록된 결과로 만든 템플릿 문안이다(모델을 거치지 않는다).
- 대화는 쓰고 나서 바로 삭제한다(안내문 사본은 동의·이의제기 문서에 남는다).
- 입력은 USD 상품 문서여야 한다.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from agents import usd_language
from shared.money import format_usd
from shared.product_context import has_foreign_money, is_usd, require_product
from agents.runtime import AgentSpec
from agents.underwriting import AgentRunner, _Session
from shared.pseudonymize import has_token

CONSENT_NOTICE_AGENT = "consent-notice-agent"
KST = timezone(timedelta(hours=9))
TITLE_MAX, BODY_MAX = 60, 1200
SCOPE_LABELS = {
    "account": "Account transactions",
    "tax": "Tax filings",
    "pg": "Card and PG settlements",
    "marketplace": "Marketplace sales performance",
}
REASON_LABELS = {"expired": "Consent period expired", "revoked": "Revoke consent", "purpose_ended": "Purpose ended"}
RETAINED = "Underwriting decision record (derived metrics and evidence IDs)"
DECISION_LABELS = {"approve": "Approved", "conditional": "Conditionally approved", "decline": "Declined"}
NOTICE_INSTRUCTIONS = (
    "Write a plain English notice using only the provided consent facts. "
    "Preserve the dates, scopes, revocation path or deletion receipt and retained record. Make no promises.")

DRAFT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "body": {"type": "string"}},
    "required": ["title", "body"],
    "additionalProperties": False,
}


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    body: str


def _spec(name: str, model: str, instructions: str) -> AgentSpec:
    return AgentSpec(
        name=name,
        model=model,
        instructions=instructions,
        tools=(),
        output_name="notice",
        output_schema=DRAFT_SCHEMA,
        output_model=Draft,
    )


@dataclass
class Notice:
    title: str
    body: str
    source: Literal["agent", "template"]
    issues: list[str] = field(default_factory=list)
    record: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"title": self.title, "body": self.body, "source": self.source, "issues": self.issues, "record": self.record}


def _product(facts: Mapping[str, Any]):
    if not is_usd(facts):
        raise ValueError("Notices require a USD product")
    return require_product(facts)


def consent_facts(
    kind: Literal["renewal", "deletion"], consent: Mapping[str, Any], *, proof: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """안내문 입력. 동의 ID·차주 ID 같은 식별자는 넣지 않는다(삭제 증명 번호는 차주가 조회에 쓰는 값이라 넣는다)."""
    labels = {"account": "bank transactions", "tax": "tax filings", "pg": "payment settlements",
              "marketplace": "marketplace performance"}
    facts = {**_product(consent).model_dump(), "kind": kind, "purpose": consent["purpose"],
             "scopes": [labels[s] for s in consent["scopes"]]}
    if kind == "renewal":
        return {**facts, "expires_on": datetime.fromisoformat(consent["expires_at"]).astimezone(KST).date().isoformat(),
                "revoke_path": "Consent management > Revoke consent"}
    if proof is None:
        raise ValueError("Deletion notice requires a deletion receipt")
    reasons = {"revoked": "consent withdrawal", "expired": "consent expiry",
               "purpose_ended": "end of the purpose (application closed or loan repaid)"}
    return {**facts, "reason": reasons[proof["reason"]],
            "ended_on": datetime.fromisoformat(proof["deleted_at"]).astimezone(KST).date().isoformat(),
            "proof_id": proof["id"], "deleted_items": len(proof.get("items", ())),
            "deleted_files": len(proof.get("manifest", ())), "retained": "decision record"}


def check_notice(facts: Mapping[str, Any], draft: Draft) -> list[str]:
    _product(facts)
    renewal = facts["kind"] == "renewal"
    required = ([facts["expires_on"], facts["revoke_path"], *facts["scopes"]] if renewal else
                [facts["reason"], facts["proof_id"], facts["retained"]])
    return _usd_draft_issues(draft, required, facts)


def template_notice(facts: Mapping[str, Any]) -> Draft:
    _product(facts)
    scopes = ", ".join(facts["scopes"])
    if facts["kind"] == "renewal":
        return Draft(title="Your data consent is expiring",
                     body=f"Consent to access {scopes} for {facts['purpose']} ends on {facts['expires_on']} (KST). "
                          f"Source data will be deleted after expiry. To end access now, select {facts['revoke_path']}.")
    return Draft(title="Source data deletion complete",
                 body=f"Following {facts['reason']}, we deleted {facts['deleted_items']} items, including "
                      f"{facts['deleted_files']} source files, on {facts['ended_on']} (KST). Receipt: {facts['proof_id']}. "
                      "We retain the decision record (derived metrics and evidence IDs) to explain the decision.")


def _draft(
    spec: AgentSpec,
    facts: Mapping[str, Any],
    runner: AgentRunner | None,
    check: Any,
    template: Any,
    model: str,
) -> Notice:
    if runner is None:
        fallback = template(facts)
        return Notice(fallback.title, fallback.body, "template", [], {"error": "agents_disabled"})
    session = _Session(runner)
    run, _ = session.run(spec, json.dumps(facts, ensure_ascii=False), {})
    conversations = {cid: _delete(runner, cid) for cid in session.conversations}
    if run is None:
        fallback = template(facts)
        return Notice(fallback.title, fallback.body, "template", [],
                      {"error": "notice_agent_unavailable", "conversations": conversations})
    record = {**run.record(), "model": model, "conversations": conversations}
    draft: Draft = run.output  # type: ignore[assignment]
    issues = check(facts, draft)
    if issues:
        fallback = template(facts)
        return Notice(fallback.title, fallback.body, "template", issues, record)
    return Notice(draft.title.strip(), draft.body.strip(), "agent", [], record)


def _delete(runner: AgentRunner, conversation_id: str) -> str:
    try:
        return str(runner.delete_conversation(conversation_id))  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - 대화 삭제 실패는 기록만 한다(입력에 개인정보 없음)
        return "failed"


def write_notice(facts: Mapping[str, Any], *, runner: AgentRunner | None, model: str) -> Notice:
    _product(facts)
    spec = _spec(CONSENT_NOTICE_AGENT, model, NOTICE_INSTRUCTIONS)
    return _draft(spec, facts, runner, check_notice, template_notice, model)


def grievance_facts(application: Mapping[str, Any], decision: Mapping[str, Any]) -> dict[str, Any]:
    """판단 기록(정책 사유)과 심사역 결정만 쓴다. 차주가 쓴 이의 내용은 넣지 않는다."""
    policy = application.get("policy") or {}
    product = _product(application)
    if policy and not is_usd(policy):
        raise ValueError("Grievance policy product mismatch")
    labels = {"approve": "approved", "conditional": "conditionally approved", "decline": "declined"}
    original = application.get("officer_decision") or {}
    facts = {**product.model_dump(), "original_decision": labels.get(original.get("decision"), "not recorded"),
             "outcome": {"uphold": "upheld", "rereview": "reviewed again"}[decision["outcome"]],
             "officer_reason": decision["reason"],
             "reasons": [{k: r.get(k) for k in ("message", "observed", "threshold")} for r in policy.get("reason_codes") or ()]}
    if decision["outcome"] == "rereview":
        if has_foreign_money(k for k, v in decision.items() if v is not None):
            raise ValueError("USD review cannot use a non-USD decision amount")
        facts.update(new_decision=labels[decision["new_decision"]], amount_cents=decision.get("amount_cents"))
    elif original.get("decision") == "approve":
        facts["amount_cents"] = original.get("amount_cents")
    return facts


def _usd_draft_issues(draft, required, facts):
    text = f"{draft.title} {draft.body}".replace(facts.get("proof_id") or "\0", "")
    values = [facts.get(k, 0) for k in ("deleted_items", "deleted_files")]
    values.extend(v for r in facts.get("reasons", ()) for k in ("observed", "threshold")
                  if isinstance(v := r.get(k), (int, float)))
    errors = usd_language.issues(text, [facts.get("amount_cents")], values)
    if (has_token(text) or not draft.title.strip() or not draft.body.strip() or
            re.search(r"\b(?:guarantee\w*|promise\w*|waive\w*|interest rate|fees?)\b", text, re.I) or
            len(draft.title) > TITLE_MAX or len(draft.body) > BODY_MAX or any(s not in draft.body for s in required)):
        errors.append("Invalid notice or missing required facts")
    return errors


def check_grievance_reply(facts: Mapping[str, Any], draft: Draft) -> list[str]:
    return [] if draft == template_grievance_reply(facts) else ["Use the recorded grievance outcome."]


def template_grievance_reply(facts: Mapping[str, Any]) -> Draft:
    _product(facts)
    body = (f"After reviewing your grievance, the original decision ({facts['original_decision']}) was upheld."
            if facts["outcome"] == "upheld" else f"Your application was reviewed again. Decision: {facts['new_decision']}.")
    if facts.get("amount_cents") is not None:
        body += f" Recorded amount: {format_usd(facts['amount_cents'])}."
    reasons = [r["message"] for r in facts["reasons"] if isinstance(r.get("message"), str)
               and not has_token(r["message"]) and not usd_language.issues(
                   r["message"], numbers=[v for v in (r["observed"], r["threshold"]) if isinstance(v, (int, float))])]
    if reasons:
        body += " Recorded policy reasons: " + "; ".join(reasons) + "."
    return Draft(title="Grievance review outcome", body=body)


def write_grievance_reply(facts: Mapping[str, Any], *, runner: AgentRunner | None, model: str) -> Notice:
    """기록된 결과로 만든 템플릿 회신. runner·model은 호출 계약을 위해 받지만 모델은 부르지 않는다."""
    receipt = template_grievance_reply(facts)
    return Notice(receipt.title, receipt.body, "template")
