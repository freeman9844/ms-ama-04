"""심사역 콘솔 화면 데이터. 가명 토큰 복원과 근거 값 조회를 여기서 한다.

에이전트 결과(assessment)는 가명 토큰([[KIND_hex]])이 들어간 채 저장된다. 복원 권한이 있으면
원천 데이터(Blob)로 같은 키의 가명처리기를 다시 만들어 토큰→원문 매핑을 채운 뒤 되돌린다.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from agents.data_assembly import build_pseudonymizer, case_entities
from agents.pretranslate import load_case_raw
from agents.evidence import build_catalog
from console.i18n import CATALOGS, _, label
from console.officer_chat import verified_policy
from policy.rules import UsdRuleSet, rules_for_version
from policy.store import RulesUnavailable
from shared.contracts import UsdProduct, UsdTransaction
from shared.product_context import require_product, validate_usd_evidence
from shared.opinions import opinion_state, published_opinion
from shared.pseudonymize import Pseudonymizer
from shared.usd_source import UsdProfile

DECIDABLE = frozenset({"awaiting_officer", "escalated"})


class RawStore(Protocol):
    def get_json(self, container: str, name: str) -> Any: ...


@dataclass(frozen=True)
class RawData:
    profile: UsdProfile
    transactions: list[UsdTransaction]


def raw_container(consent_id: str) -> str:
    # journey.activities.raw_container와 같아야 한다(테스트로 고정). 콘솔은 오케스트레이터 의존성을 끌어오지 않는다.
    return f"consent-{consent_id}"


def load_raw(store: RawStore, doc: Mapping[str, Any]) -> RawData | None:
    raw = load_case_raw("applications", doc, store, lambda *_: None)
    return RawData(*raw) if raw else None


def _map_strings(value: Any, fn: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [_map_strings(v, fn) for v in value]
    if isinstance(value, dict):
        return {k: _map_strings(v, fn) for k, v in value.items()}
    return value


def case_masker(raw: RawData | None, key: bytes, *, display_name: str | None = None) -> Pseudonymizer:
    entities = case_entities(raw.profile, raw.transactions) if raw else {}
    if display_name:
        entities[display_name] = "BIZNAME"
    # Officer text can contain a display name from another UI language.
    # 카탈로그는 영어 → 한국어이므로 양방향으로 찾는다.
    aliases = {other: kind for name, kind in entities.items() for catalog in CATALOGS.values()
               for source, target in catalog.items() if name in (source, target)
               for other in (source, target) if other != name}
    return Pseudonymizer(key, aliases | entities)


def decision_for_display(decision: Mapping[str, Any], mask: Callable[[str], str] | None) -> dict[str, Any]:
    """An auditor's copy: officer-entered text was not pseudonymized at write time."""
    shown = dict(decision)
    if mask is not None:
        for field in ("reason", "conditions"):
            if field in shown:
                shown[field] = _map_strings(shown[field], mask)
    elif shown.get("reason") or shown.get("conditions"):
        shown.update(reason=_("The decision reason and conditions cannot be shown as pseudonyms without the source data."), conditions=[])
    return shown


def entered_text_for_display(record: Mapping[str, Any] | None, fields: Iterable[str],
                             mask: Callable[[str], str] | None) -> Any:
    """An auditor's copy of officer- or borrower-entered text, which is stored as typed.

    Without the case masker (no source data) the text is withheld rather than shown unmasked.
    """
    if not record:
        return record
    shown = dict(record)
    for field in fields:
        if not shown.get(field):
            continue
        if mask is not None:
            shown[field] = _map_strings(shown[field], mask)
        else:
            shown[field] = [] if isinstance(shown[field], list) else _(
                "This text cannot be shown as pseudonyms without the source data.")
    return shown


def _text_functions(raw: RawData | None, key: bytes, restore: bool) -> tuple[str, Callable[[str], str], Callable[[str], str]]:
    """(pii 상태, 모델 출력 변환, 원천 텍스트 변환)."""
    if raw is None:
        return ("unavailable" if restore else "masked"), (lambda s: s), (lambda s: s)
    if not restore:
        return "masked", (lambda s: s), case_masker(raw, key).mask
    p = build_pseudonymizer(key, raw.profile, raw.transactions)
    # 토큰은 결정적(HMAC)이라 같은 원문을 다시 가명처리하면 저장된 토큰과 같은 매핑이 생긴다.
    p.mask(" ".join((raw.profile.business_name, raw.profile.representative_name, raw.profile.business_reg_no)))
    for t in raw.transactions:
        p.mask(t.description)
    return "restored", p.restore, (lambda s: s)


def _referenced(claims: Iterable[Mapping[str, Any]]) -> list[str]:
    seen: dict[str, None] = {}
    for c in claims:
        for txn_id in c.get("txn_ids", ()):
            seen.setdefault(txn_id, None)
    return list(seen)


def _usd_policy_evidence(policy: Mapping[str, Any], product: UsdProduct) -> dict[str, Any]:
    """Read only cited policy values. Never repair product tags on the original decision."""
    tags = product.model_dump()
    policy_fields = dict(policy)
    cash = policy_fields.pop("cash_only", None)
    for record in (policy_fields, cash):
        if record is None:
            continue
        if not isinstance(record, Mapping) or any(k in record and record[k] != v for k, v in tags.items()):
            raise ValueError("Stored policy contradicts the application product")
        validate_usd_evidence({k: v for k, v in record.items() if k not in tags})
    return {k: policy[k] for k in ("max_amount_cents", "reason_codes") if k in policy}


def detail_view(doc: Mapping[str, Any], raw: RawData | None, key: bytes, *, restore: bool) -> dict[str, Any]:
    pii, model_text, raw_text = _text_functions(raw, key, restore)
    uw = doc.get("underwriting") or {}
    policy = doc.get("policy")
    product = require_product(doc)
    catalog_policy = _usd_policy_evidence(policy, product) if policy else None
    catalog = (
        build_catalog(uw.get("features") or {}, uw.get("signals") or {}, uw.get("monthly") or [], catalog_policy,
                      partial_usd=True)
        if uw and catalog_policy is not None
        else {}
    )
    state = opinion_state(doc.get("assessment"))
    assessment = _map_strings(published_opinion(doc.get("assessment"), doc.get("requested_amount_cents")), model_text)
    display_doc = {k: v for k, v in doc.items() if k not in ("assessment", "assessment_run")}
    if not restore and (decision := doc.get("officer_decision")):
        display_doc["officer_decision"] = decision_for_display(decision, raw_text if raw else None)
    if (error := doc.get("error")) and error.get("stage") in ("assess", "assess_credit"):
        display_doc["error"] = {"stage": error["stage"], "message": _("No opinion")}
    claims = [
        {
            "text": c["text"],
            "evidence": [(m, catalog.get(m)) for m in c.get("metric_ids", ())],
            "txn_ids": list(c.get("txn_ids", ())),
        }
        for c in (assessment or {}).get("claims", ())
    ]
    officer_checks = None
    if assessment is not None and "officer_checks" in assessment:
        officer_checks = [
            {
                "text": c.get("text", ""),
                "evidence": [(m, catalog.get(m)) for m in c.get("metric_ids", ())],
                "supported": c.get("supported"),
            }
            for c in assessment["officer_checks"] or ()
        ]
    wanted = set(_referenced(claims))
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
    checked = verified_policy(doc, policy, uw.get("features"))
    trace = (checked or {}).get("trace") or {}
    return {
        "doc": display_doc,
        "pii": pii,
        "opinion_state": state,
        "assessment": assessment,
        "claims": claims,
        "officer_checks": officer_checks,
        "transactions": transactions,
        "missing_transactions": bool(wanted.difference(t["txn_id"] for t in transactions)),
        "features": uw.get("features") or {},
        "policy": policy,
        "decidable": doc.get("status") in DECIDABLE,
        "max_amount_cents": (policy or {}).get("max_amount_cents"),
        "policy_blocked": (policy or {}).get("decision") not in ("eligible", "refer"),
        "policy_compare": _policy_compare(policy),
        "policy_change": _policy_change(policy, trace, uw.get("features") or {}),
        "verified_policy": checked,
        "substitutions": _substitutions(trace),
    }


def _policy_compare(policy: Any) -> dict[str, Any] | None:
    """v4 판정의 '현금흐름만 볼 때' 비교. cash_only가 null이거나 없는 판정(v3 이하)은 None.

    bank_tax는 비교에서 지운 것이 마켓 자료뿐이 아니라 대안 데이터(PG·마켓) 전체인 규정(usd-v2~)이면 True다.
    """
    cash = policy.get("cash_only") if isinstance(policy, Mapping) else None
    if not isinstance(cash, Mapping):
        return None
    try:
        rules = rules_for_version(policy.get("rules_version"))
    except RulesUnavailable:
        return None  # 기준 규정을 못 읽으면 어느 쪽 비교인지 알 수 없어 숨긴다
    return {"cash": {"decision": cash.get("decision"), "max": cash.get("max_amount_cents")},
            "seller": {"decision": policy.get("decision"), "max": policy.get("max_amount_cents")},
            "bank_tax": isinstance(rules, UsdRuleSet) and bool(rules.alt_data_features)}


REASON_UNITS: dict[str, Callable[[float], str]] = {
    "pg_cash_conversion_days": lambda v: _("%(v)s days", v=f"{v:.1f}"),
    "pg_advance_suspected_count": lambda v: _("%(v)s", v=f"{v:.0f}"),
    "pg_offset_rate_trend_pp": lambda v: f"{v:.1f}%p",
    "mkt_cancel_rate_90d": lambda v: f"{v * 100:.1f}%",
    "mkt_return_rate_90d": lambda v: f"{v * 100:.1f}%",
    "mkt_days_since_suspension": lambda v: _("%(v)s days", v=f"{v:.0f}"),
    "pg_reconciliation_ratio": lambda v: f"{v * 100:.1f}%",
    "tax_bank_match_ratio": lambda v: f"{v * 100:.1f}%",
    "cash_buffer_days": lambda v: _("%(v)s days", v=f"{v:.1f}"),
    "mkt_tenure_months": lambda v: _("%(v)s months", v=f"{v:.0f}"),
    "mkt_review_count": lambda v: _("%(v)s", v=f"{v:.0f}"),
}


def reason_text(field: str | None, value: Any) -> str | None:
    """단위가 있는 사유 지표의 표시값. 그 밖의 필드는 None이라 호출한 쪽이 기존 표시를 쓴다."""
    if field not in REASON_UNITS or not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return REASON_UNITS[field](value)


DECISION_RANK = {"ineligible": 0, "refer": 1, "eligible": 2}
OP_LABELS = {"lt": "below %(t)s", "le": "%(t)s or less", "gt": "above %(t)s", "ge": "%(t)s or more"}
POLICY_FIELD_LABELS = {
    "months_of_history": "Transaction history (months)", "dscr": "DSCR", "tax_bank_match_ratio": "Tax-to-bank match rate",
    "revenue_volatility": "Revenue volatility", "cash_buffer_days": "Cash buffer days", "business_age_months": "Business age (months)",
    "high_cost_lender_count": "High-cost loan repayment transactions", "revenue_trend_ratio": "Recent revenue trend",
    "pg_top_platform_share": "Largest channel share", "pg_reconciliation_ratio": "Settlement deposit ratio",
    "pg_cash_conversion_days": "Days to cash", "pg_advance_suspected_count": "Estimated early settlements",
    "pg_offset_rate_trend_pp": "Ad-cost offset rate change (pp)", "max_amount_cents": "Policy limit",
    "mkt_tenure_months": "Marketplace tenure", "mkt_rating": "Marketplace rating", "mkt_review_count": "Marketplace reviews",
    "mkt_return_rate_90d": "Marketplace return rate", "mkt_cancel_rate_90d": "Marketplace cancel rate",
    "mkt_days_since_suspension": "Days since suspension",
}
# 대체 규칙이 왜 원래 사유를 덮을 수 있는지 심사역에게 풀어 쓴다. 기준 숫자는 조건 행이 보여 준다.
SUBSTITUTION_NOTE_LABELS = {
    "S001": "Bank history is short, but a long marketplace tenure and a strong reputation show how long the business has actually operated. Because the short-history risk remains, the case goes to officer review instead of being declined.",
    "S002": "The registered business is young, but marketplace tenure and rating show the seller was operating before registration, so this reason is cleared.",
    "S003": "The cash buffer is thin, but settlements reach the bank account in full and turn into cash quickly, so repayment funds are refilled often. Short-term liquidity holds despite the thin balance, so this reason is cleared.",
    "S004": "Monthly revenue swings widely, but a long tenure, many reviews and a high rating show steady demand. The swings are treated as seasonal, so this reason is cleared.",
    "S005": "Tax filings report less revenue than bank deposits, but the settlement ledger reconciles with deposits and confirms actual sales. Because the under-reporting risk remains, the case goes to officer review instead of being declined.",
}


def _condition(field: Any, op: Any, observed: Any, threshold: Any) -> dict[str, Any]:
    return {"field": field, "label": label(POLICY_FIELD_LABELS, field), "op": OP_LABELS.get(op),
            "observed": observed, "threshold": threshold}


def _substitutions(trace: Mapping[str, Any]) -> list[dict[str, Any]]:
    """대상 규칙에 걸린 셀러 데이터 대체(S0xx)만 고른다. 계산 과정을 만들 수 없으면 빈 목록."""
    checks = {c.get("code"): c for c in trace.get("checks") or () if isinstance(c, Mapping)}
    rows = []
    for s in trace.get("substitutions") or ():
        if not s.get("target_hit"):
            continue
        state = "applied" if s.get("applied") else ("blocked" if s.get("conditions_met") else "unmet")
        rows.append({"code": s.get("code"), "replaces": s.get("replaces"), "state": state,
                     "blocked_by": list(s.get("blocked_by") or ()), "message": s.get("message"),
                     "outcome": s.get("outcome"), "note": SUBSTITUTION_NOTE_LABELS.get(s.get("code")),
                     "replaces_message": (checks.get(s.get("replaces")) or {}).get("message"),
                     "conditions": [_condition(c.get("field"), c.get("op"), c.get("observed"), c.get("threshold"))
                                    | {"met": c.get("result") == "hit"} for c in s.get("conditions") or ()]})
    return rows


def _policy_change(policy: Any, trace: Mapping[str, Any], features: Mapping[str, Any]) -> dict[str, Any] | None:
    """usd-v2~ 판정에서 '은행·세무 기록만 볼 때'와 최종 판정이 왜 다른지 사유 코드별로 풀어 쓴다.

    저장된 두 판정의 사유 코드와 적용된 대체만으로 만든다. 한도 설명은 다시 계산한 과정(trace)이 있을 때만 붙인다.
    """
    compare = _policy_compare(policy)
    if not compare or not compare["bank_tax"]:
        return None
    try:
        rules = rules_for_version(policy.get("rules_version"))
    except RulesUnavailable:
        return None
    cash = policy["cash_only"]
    ops = {c.code: c.op for c in (*rules.knockouts, *rules.refers)} | {"R900": "lt", "R901": "lt"}
    subs = {s.code: s for s in rules.substitutions}
    applied = {subs[c].replaces: subs[c] for c in policy.get("applied_substitutions") or () if c in subs}
    final = [r for r in policy.get("reason_codes") or () if isinstance(r, Mapping)]
    final_codes = {r.get("code") for r in final}

    def step(r: Mapping[str, Any], kind: str, by: str | None = None) -> dict[str, Any]:
        return {"code": r.get("code"), "message": r.get("message"), "kind": kind, "by": by,
                **_condition(r.get("field"), ops.get(r.get("code")), r.get("observed"), r.get("threshold"))}

    steps = []
    for r in cash.get("reason_codes") or ():
        if not isinstance(r, Mapping):
            continue
        sub = applied.get(r.get("code"))
        if r.get("code") in final_codes:
            steps.append(step(r, "kept"))
        elif sub:
            steps.append(step(r, "softened" if sub.outcome == "refer" else "cleared", sub.code))
        else:
            steps.append(step(r, "resolved"))
    cash_codes = {s["code"] for s in steps}
    steps += [step(r, "added") for r in final if r.get("code") not in cash_codes and r.get("code") not in subs]

    before, after = cash.get("decision"), policy.get("decision")
    low, high = cash.get("max_amount_cents"), policy.get("max_amount_cents")
    if before != after:
        headline = "up" if DECISION_RANK.get(after, -1) > DECISION_RANK.get(before, -1) else "down"
    elif isinstance(low, int) and isinstance(high, int) and low != high:
        headline = "limit_up" if high > low else "limit_down"
    else:
        headline = "reasons" if any(s["kind"] != "kept" for s in steps) else "same"

    notes = []
    limit = (trace or {}).get("limit") or {}
    inflow = limit.get("inflow_cap_cents") or 0
    # 정산 예정금이 실제로 한도를 끌어올렸을 때만(신청액·상품 상한·대체 상한이 정한 한도가 아닐 때) 설명한다.
    if limit and (limit.get("settlement_cap_cents") or 0) > inflow and (limit.get("before_rounding_cents") or 0) > min(
            inflow, limit.get("requested_amount_cents") or 0, limit.get("product_max_cents") or 0):
        notes.append({"kind": "settlement", "avg": limit.get("avg_monthly_inflow_cents"),
                      "multiplier": f"{limit.get('inflow_multiplier'):g}", "inflow": limit.get("inflow_cap_cents"),
                      "pending": features.get("mkt_pending_settlement_cents"),
                      "ratio": f"{limit.get('pending_settlement_ratio') * 100:g}%",
                      "settlement": limit.get("settlement_cap_cents")})
    if limit.get("substituted_cap_cents") is not None and after != "ineligible":
        notes.append({"kind": "substituted", "cap": limit["substituted_cap_cents"]})
    return {"headline": headline, "before": before, "after": after, "low": low, "high": high,
            "steps": steps, "limit_notes": notes}
