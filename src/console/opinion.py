"""신청 상세 '에이전트 의견' 탭 계산. 순수 함수이고 그리기는 `_charts.html` 매크로가 한다.

입력은 `views.detail_view` 결과다(주장 근거 값·가명 처리는 이미 끝남). 반성 루프 기록(`assessment_run`)과
에이전트 단계 사용량(`steps`의 assess)은 신청 문서에서 읽는다. 도구 인자 본문은 보여주지 않고 개수만 센다.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from console import charts, i18n
from console.assessment import RECOMMENDATION_TONES, claim_check
from console.dashboard import POLICY_DECISIONS, RECOMMENDATION_LABELS, usd_tick
from console.i18n import _
from shared.contracts import APPROVAL_SCORE_BANDS, Recommendation, score_in_band

RECOMMENDATION_MEANINGS = {
    "approve": "Current evidence supports approving the full request. The officer makes the final decision.",
    "refer": "Evidence is missing or conflicting. Verify it and reassess the full request.",
    "decline": "Current policy or verified evidence does not support approving the full request.",
}
ALIGNED = {"eligible": {"approve"}, "refer": {"refer"}, "ineligible": {"decline"}}
METRIC_LABELS = {
    "dscr": "DSCR", "cash_buffer_days": "Cash buffer days", "revenue_volatility": "Revenue volatility",
    "tax_bank_match_ratio": "Tax-to-bank match rate", "business_age_months": "Business age (months)",
    "months_of_history": "Transaction history (months)", "avg_monthly_inflow_cents": "Avg. monthly deposits",
    "requested_amount_cents": "Requested amount", "requested_tenor_months": "Requested term (months)", "months_used": "Months used",
    "avg_monthly_noi_cents": "Avg. monthly net operating income", "avg_monthly_debt_service_cents": "Avg. monthly existing repayments",
    "new_installment_cents": "This loan's monthly installment", "avg_monthly_owner_draw_cents": "Avg. monthly owner draw",
    "dscr_after_owner_draw": "DSCR after owner draw", "unclassified_count": "Unclassified transactions",
    "high_cost_lender_count": "High-cost loan repayment transactions", "loan_proceeds_count": "Loan proceeds deposits",
    "max_amount_cents": "Policy limit",
    "pg_reconciliation_ratio": "Settlement deposit ratio", "pg_top_platform_share": "Largest channel share",
    "pg_hhi": "Channel concentration (HHI)", "pg_take_rate_trend_pp": "Deduction rate change (pp)",
    "pg_cash_conversion_days": "Days to cash", "pg_offset_rate_trend_pp": "Ad-cost offset rate change (pp)",
    "pg_advance_share": "Estimated early-payout share", "pg_advance_suspected_count": "Estimated early settlements",
    "pg_unmatched_count": "Undeposited settlements",
    "revenue_trend_ratio": "Recent revenue trend",
}
MONTHLY_LABELS = {"revenue": "Revenue", "operating_out": "Operating costs", "debt_service": "Repayments", "owner_draw": "Owner draw",
                  "index": "Revenue index"}
METRIC_LABELS["mkt_pending_settlement_cents"] = "Net pending settlement"
# 근거 출처: (키, 이름, 색). 표·도넛·범례가 같은 순서를 쓴다. 이름은 화면에 낼 때 번역한다.
SOURCES = (("M", "Cash-flow metrics", "blue"), ("S", "Monthly flows", "teal"), ("P", "Policy result", "purple"),
           ("txn", "Evidence transactions", "orange"), ("missing", "Not verified", "red"))
TOOL_LABELS = {"get_metrics": "Metric lookup", "get_monthly_series": "Monthly flow lookup",
               "get_settlement_summary": "Settlement ledger reconciliation lookup",
               "query_transactions": "Transaction lookup", "code_interpreter": "Code calculation",
               "run_python": "Code calculation"}
ISSUES_CHART = {"width": 480, "height": 200}


def _num_text(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:,.3g}" if abs(v) < 1000 else f"{v:,.0f}"


def evidence_label(metric_id: str) -> str:
    """근거 ID → 사람이 읽는 이름. 모르는 형식은 ID 그대로."""
    parts = metric_id.split(":")
    if parts[0] == "M" and len(parts) == 2:
        return i18n.label(METRIC_LABELS, parts[1])
    if parts[0] == "S" and len(parts) == 3:
        return f"{parts[1]} {i18n.label(MONTHLY_LABELS, parts[2].removesuffix('_cents'))}"
    if parts[0] == "P" and len(parts) == 2:
        return i18n.label(METRIC_LABELS, parts[1])
    if parts[0] == "P" and len(parts) == 3:
        if parts[2] == "observed":
            return _("Policy %(code)s observed", code=parts[1])
        return _("Policy %(code)s threshold", code=parts[1])
    return metric_id


def evidence_value(metric_id: str, value: Any, cents_ids: frozenset[str] = frozenset()) -> str:
    if not charts.is_num(value):
        return _("None")
    field = metric_id.split(":")[-1]
    if field.endswith("_cents") or metric_id in cents_ids:
        return usd_tick(value)
    return _num_text(value)


def _source(metric_id: str) -> str:
    head = metric_id.split(":", 1)[0]
    return head if head in ("M", "S", "P") else "M"


def _recommendation(assessment: Mapping[str, Any], policy: Mapping[str, Any], requested: Any, limit: Any) -> dict[str, Any]:
    rec = assessment.get("recommendation") or ""
    decision = policy.get("decision")
    decision_label, decision_tone = POLICY_DECISIONS.get(decision, (decision or "No decision", "neutral"))
    aligned = rec in ALIGNED.get(decision, set())
    if decision != "ineligible" and charts.is_num(requested) and charts.is_num(limit) and requested > limit:
        aligned = rec == "decline"
        relation = _("The request exceeds the policy limit, so full approval is not possible.")
    elif not decision:
        relation = _("There is no policy decision, so use the recommendation for reference only.")
    elif aligned:
        relation = _("The policy decision and agent recommendation agree.")
    elif decision == "eligible":
        relation = _("Policy eligibility does not establish full approval. Review the evidence and next checks.")
    else:
        relation = _("The policy decision and agent recommendation disagree. Check the evidence table and evidence transactions first.")
    return {
        "label": i18n.label(RECOMMENDATION_LABELS, rec, "No opinion"),
        "tone": RECOMMENDATION_TONES.get(rec, "neutral"),
        "meaning": _(RECOMMENDATION_MEANINGS[rec]) if rec in RECOMMENDATION_MEANINGS else "",
        "policy": _(decision_label), "policy_tone": decision_tone,
        "aligned": aligned, "relation": relation,
    }


def _claims(claims: Sequence[Mapping[str, Any]], cents_ids: frozenset[str],
            found_transactions: set[str]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    counts = {key: 0 for key, _label, _color in SOURCES}
    rows = []
    for i, c in enumerate(claims, start=1):
        evidence = []
        for metric_id, value in c.get("evidence") or ():
            missing = value is None
            counts["missing" if missing else _source(metric_id)] += 1
            evidence.append({"id": metric_id, "label": evidence_label(metric_id),
                             "value": evidence_value(metric_id, value, cents_ids), "missing": missing})
        txn_ids = list(c.get("txn_ids") or ())
        for txn_id in txn_ids:
            counts["txn" if txn_id in found_transactions else "missing"] += 1
        rows.append({"n": i, "text": c.get("text", ""), "evidence": evidence, "txn_ids": txn_ids,
                     **claim_check(c, found_transactions), "sources": len(evidence) + len(txn_ids)})
    return rows, counts


def _evidence_mix(counts: Mapping[str, int]) -> dict[str, Any] | None:
    segments = [(_(label), counts[key], color) for key, label, color in SOURCES]
    if not any(v for _label, v, _color in segments):
        return None
    return {"donut": charts.donut(segments),
            "legend": [(label, color, _("%(n)s", n=v)) for label, v, color in segments if v]}


def _counterfactuals(items: Sequence[Mapping[str, Any]], cents_ids: frozenset[str]) -> list[dict[str, Any]]:
    rows = []
    for cf in items:
        metric_id, cur, tgt = str(cf.get("metric_id") or ""), cf.get("current"), cf.get("target")
        delta = pct = None
        if charts.is_num(cur) and charts.is_num(tgt):
            delta = tgt - cur
            pct = delta / abs(cur) * 100 if cur else None
        rows.append({
            "label": evidence_label(metric_id), "id": metric_id,
            "unit": "usd_cents" if metric_id.endswith("_cents") or metric_id in cents_ids else "",
            "current": evidence_value(metric_id, cur, cents_ids), "target": evidence_value(metric_id, tgt, cents_ids),
            "change": ("+" if delta and delta > 0 else "") + evidence_value(metric_id, delta, cents_ids) if delta is not None
            else "-",
            "pct": f"{pct:+.0f}%" if pct is not None else "-",
            "direction": _("Raise") if delta and delta > 0 else _("Lower") if delta and delta < 0 else _("Keep"),
            "explanation": cf.get("explanation") or "",
        })
    return rows


def _issue_count(entry: Mapping[str, Any], key: str) -> int | None:
    issues = entry.get(key)
    return len(issues) if isinstance(issues, list) else None


def _round(entry: Mapping[str, Any]) -> dict[str, Any]:
    grounding = _issue_count(entry, "grounding_issues")
    review = _issue_count(entry, "review_issues")
    if entry.get("analyst_error"):
        outcome, tone = _("Analysis failed"), "red"
    elif grounding:
        outcome, tone = _("Evidence fix requested"), "amber"
    elif entry.get("reviewer_error"):
        outcome, tone = _("Review failed"), "red"
    elif review:
        outcome, tone = _("Review issues"), "amber"
    elif entry.get("contract_issues"):
        outcome, tone = _("Validation failed"), "red"
    elif review == 0 and isinstance(entry.get("reviewer"), Mapping) and grounding == 0:
        outcome, tone = _("Passed"), "green"
    else:
        outcome, tone = "-", "neutral"
    reviewer_text = (_("Skipped (evidence check not passed)") if grounding else _("Failed") if entry.get("reviewer_error")
                     else _("Issues: %(n)s", n=review) if review is not None else "-")
    return {
        "n": entry["round"], "grounding": grounding, "review": review, "reviewer": reviewer_text,
        "outcome": outcome, "tone": tone,
    }


def _last_assess_step(doc: Mapping[str, Any]) -> Mapping[str, Any]:
    return next((s for s in reversed(doc.get("steps") or ()) if isinstance(s, Mapping) and s.get("step") == "assess"), {})


def review_history(doc: Mapping[str, Any], *, published: bool) -> dict[str, Any] | None:
    """Project only the last persisted run. Never pass drafts, tool arguments or issue text to the template."""
    run = doc.get("assessment_run")
    if not isinstance(run, Mapping):
        return None
    last = _last_assess_step(doc)
    if not published and last.get("outcome") == "failed" and (code := last.get("detail")):
        # A thrown retry leaves the preceding assessment_run in the document. A returned failure's
        # step code is record.error_code, or (older documents) the leading safe token of record.error,
        # or "error" for a non-ASCII message.
        error = str(run.get("error") or "").lstrip()
        if not (run.get("error_code") == code or error.startswith(code)
                or (code == "error" and error and not error[0].isascii())):
            return None
    rounds = sorted((r for r in run.get("rounds") or ()
                     if isinstance(r, Mapping) and type(r.get("round")) is int), key=lambda r: r["round"])
    if not rounds:
        return None
    rows = [_round(r) for r in rounds]
    if not published:
        return {"rows": rows}
    tools: dict[str, int] = {}
    for r, row in zip(rounds, rows, strict=True):
        actors = [actor for key in ("analyst", "reviewer") if isinstance(actor := r.get(key), Mapping)]
        tokens = [a.get("total_tokens") for a in actors]
        row["tokens"] = sum(tokens) if tokens and all(type(t) is int for t in tokens) else None
        calls = r["analyst"].get("tool_calls") if isinstance(r.get("analyst"), Mapping) else None
        row["tools"] = len(calls) if isinstance(calls, list) else None
        for call in calls or ():
            if isinstance(call, Mapping) and isinstance(name := call.get("name"), str) and name in TOOL_LABELS:
                tools[name] = tools.get(name, 0) + 1
    tool_bars = [(i18n.label(TOOL_LABELS, n), c, "blue") for n, c in sorted(tools.items(), key=lambda kv: -kv[1])]
    groups = [(_("Round %(n)s", n=r["n"]),
               [[("grounding", r["grounding"], "amber",
                  _("Round %(n)s evidence check: %(count)s", n=r["n"], count=r["grounding"] if r["grounding"] is not None else "—")),
                 ("review", r["review"], "red", _("Round %(n)s review issues: %(count)s", n=r["n"], count=r["review"] if r["review"] is not None else "—"))]])
              for r in rows]
    return {
        "rows": rows,
        "tools": charts.hbars(tool_bars, width=420, label_w=110) if tool_bars else None,
        "issues_chart": charts.columns(groups, **ISSUES_CHART) if any(r["grounding"] or r["review"] for r in rows)
        else None,
    }


def _usage(doc: Mapping[str, Any], models: Mapping[str, str]) -> dict[str, Any] | None:
    step = _last_assess_step(doc)
    if not step:
        return None
    role_of = {m: r for r, m in models.items()}
    by_model: dict[str, dict[str, int]] = {}
    for u in step.get("usage") or ():
        m = str(u.get("model") or "")
        agg = by_model.setdefault(m, {"calls": 0, "input": 0, "output": 0})
        agg["calls"] += int(u.get("calls") or 0)
        agg["input"] += int(u.get("input_tokens") or 0)
        agg["output"] += int(u.get("output_tokens") or 0)
    roles = {"analyst": _("Analysis"), "reviewer": _("Review")}
    rows = [{"model": m, "role": roles.get(role_of.get(m, ""), "-"), **v} for m, v in by_model.items()]
    colors = ("blue", "purple", "teal", "orange")
    bars = [(r["model"], r["input"] + r["output"], colors[i % len(colors)]) for i, r in enumerate(rows)]
    ms = step.get("duration_ms")
    return {
        "rows": rows, "bars": charts.hbars(bars, width=420, label_w=110) if any(b[1] for b in bars) else None,
        "seconds": round(ms / 1000, 1) if charts.is_num(ms) else None,
        "tokens": sum(r["input"] + r["output"] for r in rows),
    }


OFFICER_CHECK_STATUS = {True: ("ok", "Review passed"), False: ("failed", "Review not passed")}  # 문구는 화면에 낼 때 번역


def _officer_checks(view: Mapping[str, Any], cents_ids: frozenset[str]) -> dict[str, Any]:
    """검토된 현행 의견의 확인 사항(생략과 빈 배열은 모두 확인 사항 없음)."""
    checks = view.get("officer_checks")
    if not checks:
        return {"state": "empty", "items": [], "verified": 0, "total": 0}
    items = []
    for i, c in enumerate(checks, start=1):
        status, status_text = OFFICER_CHECK_STATUS.get(c.get("supported"), ("unknown", "No review result"))
        status_text = _(status_text)
        evidence = [{"id": m, "label": evidence_label(m), "value": evidence_value(m, val, cents_ids), "missing": val is None}
                    for m, val in c.get("evidence") or ()]
        items.append({"n": i, "text": c.get("text", ""), "evidence": evidence, "status": status,
                      "status_text": status_text})
    verified = sum(1 for i in items if i["status"] == "ok")
    return {"state": "listed", "items": items, "verified": verified, "total": len(items)}


def policy_cents_ids(policy: Mapping[str, Any] | None) -> frozenset[str]:
    return frozenset(f"P:{r['code']}:{key}" for r in (policy or {}).get("reason_codes") or ()
                     if (r.get("field") or "").endswith("_cents") for key in ("observed", "threshold"))


def _score_kpi(assessment: Mapping[str, Any]) -> dict[str, str]:
    # 저장 문서는 재검증하지 않으므로 권고 구간 안의 정수만 표시한다.
    rec, score = assessment.get("recommendation") or "", assessment.get("approval_score")
    if not score_in_band(rec, score):
        return {"score": "—", "score_sub": "", "score_tone": "neutral"}
    lo, hi = APPROVAL_SCORE_BANDS[Recommendation(rec)]
    band = i18n.label(RECOMMENDATION_LABELS, rec, "No opinion")
    return {"score": f"{score} / 100", "score_sub": _("%(band)s band (%(lo)s–%(hi)s)", band=band, lo=lo, hi=hi),
            "score_tone": RECOMMENDATION_TONES[rec]}


def opinion_panel(view: Mapping[str, Any]) -> dict[str, Any] | None:
    assessment = view.get("assessment")
    if not assessment:
        return None
    doc = view["doc"]
    policy = view.get("policy") or {}
    cents_ids = policy_cents_ids(policy)
    claims, counts = _claims(view.get("claims") or (), cents_ids, {t["txn_id"] for t in view.get("transactions") or ()})
    review = assessment.get("review") or {}
    usage = _usage(doc, assessment.get("models") or {})
    ok = sum(1 for c in claims if c["ok"])
    return {
        "recommendation": _recommendation(assessment, policy, doc.get("requested_amount_cents"), policy.get("max_amount_cents")),
        "kpi": {
            "grounded": f"{ok}/{len(claims)}", "grounded_tone": "green" if claims and ok == len(claims) else "amber",
            "review": (_("Passed") if review.get("passed") else _("Not passed")) if review else "-",
            "review_sub": _("Round %(n)s", n=review["rounds"]) if charts.is_num(review.get("rounds")) else "",
            "review_tone": "green" if review.get("passed") else ("red" if review else "neutral"),
            **_score_kpi(assessment),
        },
        "claims": claims,
        "mix": _evidence_mix(counts),
        "counterfactuals": _counterfactuals(assessment.get("counterfactuals") or (), cents_ids),
        "usage": usage,
        "models": assessment.get("models") or {},
        "officer_checks": _officer_checks(view, cents_ids),
    }
