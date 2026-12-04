"""미리보기용 합성 데이터와 메모리 저장소. 실제 차주·실제 측정값이 아니다(화면 확인 전용).

신청 11건(상태 골고루), 대출 3건(재생 완료·재생 중·재생 전), 운영 측정 실행 1개를 USD 사례로 만든다. 신청의 심사
지표·월별 현금흐름·지출 구성·정책 판정은 USD 장면 셀러(mockapis.demo.build_usd_cases) 합성 거래에 실제 엔진
(agents.features.compute_usd_underwriting, 정책 usd-v2)을 돌려 만든다. 대출 주차 행·감시 일지·경보는 USD 사후
흐름(mockapis.postloan.generate_usd_postloan)을 에이전트 없는 폴백으로 재생해 만든다. 금액은 모두 센트다.
원천 데이터(RawStore)는 비워 두어 상세 화면은 가명 토큰 복원 불가 상태로 보인다.
"""

from datetime import date, datetime, timedelta, timezone
from functools import cache
from typing import Any

from agents.features import compute_usd_underwriting
from agents.incident import new_watch, watch_week
from agents.usd_early_warning import fallback_stage
from agents.usd_monitoring import observe_usd
from shared.portfolio import in_portfolio
from console.app import ConsoleDeps
from console.auth import CREDIT_OFFICER, Principal
from console.system_quality import QualityInputs
from console.system_service import Links, SystemHealth
from evals.usd_scenes import prepare
from mockapis.demo import build_usd_cases
from mockapis.synth import UsdCase
from agents.early_warning import EwContext
from policy.engine import decision_payload, explain
from policy.rules import current_usd_rules
from shared.opinions import opinion_state
from shared.contracts import USD_V1, UsdPolicyDecision
from opsmetrics.projection import project

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 3, 10, 0, tzinfo=KST)
DAY = NOW.replace(hour=9, minute=0)
RUN_ID = "load-20261103090000"
PRINCIPAL = Principal(user_id="preview-officer", name="Preview officer", roles=frozenset({CREDIT_OFFICER}))
FLOW = ("received", "consent_granted", "data_assembled", "underwritten", "assessed", "awaiting_officer")
OFFSETS = (0, 20, 65, 100, 190, 195)
AS_OF = date(2026, 11, 2)
TENOR = 6
USD = USD_V1.model_dump()
AMOUNT = 500_000
# 신청 번호 → USD 장면 셀러. 정책 판정이 고루 나오게 골랐다(적격·회부·부적격).
SELLERS = {1: "seller-mangwon-02", 2: "seller-candle-05", 3: "seller-dailylook-01", 4: "seller-gearstore-06",
           5: "seller-phonecase-25", 6: "seller-knitroom-04", 7: "seller-ceramic-08", 8: "seller-kitchen-12",
           9: "seller-glowlab-03", 10: "seller-tint-17", 11: "seller-linen-10"}


@cache
def _cases() -> dict[str, UsdCase]:
    return build_usd_cases(AS_OF)


def seller(n: int) -> UsdCase:
    return _cases()[SELLERS[n]]


def _underwriting(app_id: str, case: UsdCase, amount: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """오케스트레이터 underwrite·evaluate_policy가 USD로 저장하는 모양."""
    uw = compute_usd_underwriting(app_id, case.profile, case.transactions, case.tax_filings, as_of=AS_OF,
                                  requested_amount_cents=amount, requested_tenor_months=TENOR,
                                  pg_settlements=case.pg_settlements, marketplace=case.marketplace)
    underwriting = {
        **USD, "features": uw.features.model_dump(mode="json"), "signals": uw.signals, "flags": list(uw.flags),
        "monthly": uw.monthly, "expense_breakdown": uw.expense_breakdown, "expense_monthly": uw.expense_monthly,
        "settlement_profile": None, "classification": None, "category_overrides": {}, "pg_ledger": uw.pg_ledger,
        "marketplace": uw.marketplace,
    }
    decision = explain(uw.features, current_usd_rules(USD_V1.product_version)).decision
    return underwriting, UsdPolicyDecision.model_validate(decision_payload(decision)).model_dump(mode="json")


def _at(start: datetime, seconds: int) -> str:
    return (start + timedelta(seconds=seconds)).isoformat()


def _timeline(start: datetime, statuses: tuple[str, ...], extra: tuple[tuple[str, int], ...] = ()) -> list[dict]:
    out = [{"status": s, "at": _at(start, OFFSETS[i])} for i, s in enumerate(statuses)]
    out += [{"status": s, "at": _at(start, sec)} for s, sec in extra]
    return out


REC_OF = {"eligible": "approve", "refer": "refer", "ineligible": "decline"}
OPINION_SUMMARIES = {
    "approve": "The requested amount is within the policy limit, and repayment capacity and the cash buffer "
               "support full approval.",
    "refer": "Policy refers this application. Check the referral reasons against the transactions, then review the "
             "full requested amount again.",
    "decline": "Current policy does not allow full approval of the requested amount. Check the policy decision and "
               "limit.",
    "conditional": "Historical conditional approval opinion.",
}
PREVIEW_SCORES = {"approve": 82, "refer": 55, "decline": 24}


def _assessment(app_id: str, rec: str, uw: dict[str, Any], policy: dict[str, Any], amount: int) -> dict[str, Any]:
    f = uw["features"]
    limit = policy["max_amount_cents"] or 0
    if rec != "conditional" and amount > limit:
        rec = "decline"
    assessment = {
        **USD, "application_id": app_id, "schema_version": "2",
        "recommendation": rec,
        **({"approval_score": PREVIEW_SCORES[rec]} if rec in PREVIEW_SCORES else {}),
        "summary": OPINION_SUMMARIES[rec],
        "claims": [
            {"text": f"DSCR {f['dscr']:.2f}", "metric_ids": ["M:dscr"], "txn_ids": []},
            {"text": "Cash buffer days", "metric_ids": ["M:cash_buffer_days"], "txn_ids": []},
            {"text": "Average monthly inflow", "metric_ids": ["M:avg_monthly_inflow_cents"], "txn_ids": []},
        ],
        "officer_checks": [{"text": "Compare settlement statements with bank deposits.",
                            "metric_ids": ["M:pg_reconciliation_ratio"], "supported": True}],
        "counterfactuals": [
            {"metric_id": "M:cash_buffer_days", "current": f["cash_buffer_days"], "target": 30.0,
             "explanation": "A cash buffer of 30 days or more widens the limit headroom."},
        ],
        "review": {"passed": True, "rounds": 2, "issues": []},
        "models": {"analyst": "gpt-5.6-sol", "reviewer": "gpt-5.6-luna"},
    }
    if rec == "conditional":
        assessment.update(schema_version="1", proposed_structure={
            "amount_cents": min(amount, limit), "tenor_months": TENOR, "schedule": "level",
            "reduced_payment_months": [], "rationale": "Historical review conditions"})
    return assessment


def _doc(n: int, status: str, timeline: list[dict], *, rec: str | None = "policy", amount: int = AMOUNT,
         **overrides: Any) -> dict[str, Any]:
    """rec="policy"면 정책 판정을 따른 추천(적격→승인, 검토 필요→검토, 부적격→거절)을 쓴다."""
    app_id = f"app-20261103-p{n:02d}"
    case = seller(n)
    doc: dict[str, Any] = {
        **USD, "id": app_id, "application_id": app_id, "applicant_id": case.profile.applicant_id,
        "source": "customer", "requested_amount_cents": amount, "requested_tenor_months": TENOR, "status": status,
        "submitted_at": timeline[0]["at"], "received_at": timeline[0]["at"], "updated_at": timeline[-1]["at"],
        "timeline": timeline, "underwriting": None, "policy": None, "assessment": None, "flags": [],
        "sla": {"hours": 24, "deadline": (datetime.fromisoformat(timeline[0]["at"]) + timedelta(hours=24)).isoformat(),
                "escalated": False},
        "decision_attempts": [], "officer_decision": None, "error": None,
    }
    if any(t["status"] == "underwritten" for t in timeline):
        doc["underwriting"], doc["policy"] = _underwriting(app_id, case, amount)
        doc["flags"] = list(doc["underwriting"]["flags"])
    if rec is not None and doc["policy"] is not None:
        rec = REC_OF[doc["policy"]["decision"]] if rec == "policy" else rec
        doc["assessment"] = _assessment(app_id, rec, doc["underwriting"], doc["policy"], amount)
        doc["assessment_run"] = _assessment_run()
        doc["steps"] = [{"step": "assess", "outcome": "ok", "agent": True, "duration_ms": 31_400, "usage": [
            {"model": "gpt-5.6-sol", "input_tokens": 18_200, "output_tokens": 2_900, "calls": 5},
            {"model": "gpt-5.6-luna", "input_tokens": 4_100, "output_tokens": 380, "calls": 1}]}]
    doc.update(overrides)
    return doc


def _assessment_run() -> dict[str, Any]:
    """반성 루프 기록 예시: 1라운드는 근거 검사에서 돌려보내고 2라운드에 검토를 통과한다(도구 인자는 비움)."""
    def calls(*names: str) -> list[dict[str, Any]]:
        return [{"name": n, "arguments": {}, "error": None} for n in names]

    return {"models": {"analyst": "gpt-5.6-sol", "reviewer": "gpt-5.6-luna"}, "rounds": [
        {"round": 1, "analyst": {"total_tokens": 11_800, "tool_calls": calls(
            "get_metrics", "get_monthly_series", "query_transactions", "code_interpreter")},
         "grounding_issues": ["claim 3: the number 4.7 is not in the evidence list"]},
        {"round": 2, "analyst": {"total_tokens": 9_300, "tool_calls": calls("get_metrics")}, "grounding_issues": [],
         "reviewer": {"total_tokens": 4_480, "tool_calls": []}, "review_issues": []},
    ]}


def _start(minutes_ago: int) -> datetime:
    return NOW - timedelta(minutes=minutes_ago)


def _decision(decision: str, amount: int | None, reason: str, conditions: tuple[str, ...] = ()) -> dict[str, Any]:
    return {**USD, "decision": decision, "amount_cents": amount, "officer_id": "preview-officer",
            "conditions": list(conditions), "reason": reason}


def applications() -> list[dict[str, Any]]:
    s = [_start(m) for m in (6, 1500, 300, 280, 260, 240, 30, 2, 90, 12, 1800)]
    return [
        _doc(1, "awaiting_officer", _timeline(s[0], FLOW)),
        _doc(2, "escalated", _timeline(s[1], FLOW, (("escalated", 86_400),)),
             sla={"hours": 24, "deadline": _at(s[1], 86_400), "escalated": True}),
        _doc(3, "approved", _timeline(s[2], FLOW, (("approved", 3_600),)),
             officer_decision=_decision("approve", AMOUNT, "Within the policy limit; repayment capacity is sufficient.")),
        _doc(4, "conditionally_approved", _timeline(s[3], FLOW, (("conditionally_approved", 4_000),)),
             amount=400_000, rec="conditional",  # P9 이전 조건부 승인 문서도 그대로 보여야 한다
             officer_decision=_decision("conditional", 400_000, "Conditions set for the off-season.",
                                        ("Monthly sales report",))),
        _doc(5, "declined", _timeline(s[4], FLOW, (("declined", 3_000),)),
             officer_decision=_decision("decline", None, "Policy ineligible (R001 short transaction history, "
                                                         "R104 business under 12 months).")),
        _doc(6, "withdrawn", _timeline(s[5], FLOW[:3], (("withdrawn", 120),)), rec=None),
        _doc(7, "data_incomplete", _timeline(s[6], FLOW[:2], (("data_incomplete", 70),)), rec=None),
        _doc(8, "received", _timeline(s[7], FLOW[:1]), rec=None),
        _doc(9, "failed", _timeline(s[8], FLOW[:4], (("failed", 150),)), rec=None,
             error={"stage": "assess", "message": "Model response timed out (synthetic example)"}),
        _doc(10, "assessed", _timeline(s[9], FLOW[:5])),
        _doc(11, "approved", _timeline(s[10], FLOW, (("approved", 2_400),)), amount=300_000,
             officer_decision=_decision("approve", 300_000, "Within the policy limit.")),
    ]


INSTALLMENT = 84_000
DUES = ("2026-12-02", "2027-01-01", "2027-01-31")


def _replay(n: int, replay_id: str, weeks: int) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """USD 사후 흐름을 폴백 조사로 재생한다(오케스트레이터 USD 주간 처리와 같은 주차 기록·경보 모양).

    (대출 기준선·승인 근거, 감시 기록, 경보 문서)."""
    app_id = f"app-20261103-p{n:02d}"
    scene = prepare(SELLERS[n], as_of=AS_OF)
    loan, start = scene.loan, scene.flow.start
    mon = loan["monitoring"]
    terms = {**USD, "amount_cents": AMOUNT, "tenor_months": TENOR}
    watch = new_watch()
    entries: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []
    for week in range(1, weeks + 1):
        visible = scene.visible(week)
        obs = observe_usd(loan, visible, scene.pg, week, {}, scene.market)
        mon["weeks"].append({"week": week, "row": obs.rows[-1], "triggers": obs.triggers,
                             "bank_only_triggers": obs.bank_only, "explained": obs.explained})
        seen = {t for e in entries for t in e["triggers"]}
        alert_id = f"ew-{replay_id}-w{week:02d}"

        def investigate(base: str | None, week=week, visible=visible, obs=obs, alert_id=alert_id):
            return fallback_stage(EwContext(
                alert_id=alert_id, loan_id=app_id, week=week, start=start, industry=scene.industry,
                triggers=obs.triggers, rows=obs.rows, baseline=loan["baseline"], transactions=visible,
                categories=obs.cats, mask=lambda text: text, terms=terms, candidates=obs.candidates,
                signals=obs.signals, base_stage=base), "agents_disabled")

        line, result = watch_week(watch, list(obs.signals), week=week, replay_id=replay_id, high_recheck=True,
                                  explained=bool(obs.explained), market=scene.market is not None,
                                  investigate=investigate)
        entry = {"week": week, "row": obs.rows[-1], "triggers": obs.triggers,
                 "new_triggers": [t for t in obs.triggers if t not in seen],
                 "bank_only_triggers": list(obs.bank_only), "explained": obs.explained, "basis": obs.basis,
                 "candidates": [c.to_dict() for c in obs.candidates], "classification": None,
                 "projection": obs[4], "investigation": None, "alert_id": None, "repayment": None, "case_id": None}
        if result is not None:
            entry["investigation"] = {"decision": result.decision, "reason": result.reason, "record": result.record}
        if line["stage_up"] and result is not None and result.alert is not None:
            alerts.append({"id": alert_id, **result.alert.model_dump(mode="json"), "incident_id": watch["open"]["id"],
                           "replay_id": replay_id, "status": "open", "created_at": NOW.isoformat(),
                           "collections": None, "restructure": None, "event_error": None})
            watch["open"]["alert_id"] = alert_id
            entry["alert_id"] = alert_id
            line.update(alert_id=alert_id, alert_action="created")
        entry["watch"] = line
        entries.append(entry)
    monitoring = {
        "replay_id": replay_id, "consent_id": None, "flow_start": start.isoformat(), "mode": "inline",
        "processed_week": weeks, "seen_triggers": sorted({t for e in entries for t in e["triggers"]}),
        "overrides": {}, "weeks": entries, "alert_ids": [a["alert_id"] for a in alerts], "error": None, "pg": "ok",
        "ledger_baseline": None, "watch": watch, "escalation": {},
    }
    return loan, monitoring, alerts


def _loan(n: int, amount: int, base: dict[str, Any], monitoring: dict | None) -> dict[str, Any]:
    app_id = f"app-20261103-p{n:02d}"
    return {
        **USD, "id": app_id, "loan_id": app_id, "application_id": app_id,
        "applicant_id": seller(n).profile.applicant_id, "industry": seller(n).profile.industry,
        "underwriting_consent_id": None, "decision": "approve", "amount_cents": amount, "tenor_months": TENOR,
        "approved_at": (NOW - timedelta(days=1)).isoformat(), "baseline": base["baseline"],
        "approval_basis": base["approval_basis"], "monitoring": monitoring, "updated_at": NOW.isoformat(),
    }


def _repayment(replay_id: str) -> dict[str, Any]:
    """납부·납부·미납(3회차) 원장. 3회차는 13주차 추심 건으로 이어진다."""
    statuses = ("paid", "paid", "missed")
    return {"installment_cents": INSTALLMENT, "schedule": [
        {"no": i, "due_on": due, "amount_cents": INSTALLMENT, "status": st,
         "paid_cents": INSTALLMENT if st == "paid" else 0, "balance_cents": 0 if st == "paid" else INSTALLMENT,
         "reminded_on": (date.fromisoformat(due) - timedelta(days=3)).isoformat(), "reminder_status": "sent",
         "txn_id": f"t-pay-{i}" if st == "paid" else None, "case_id": f"rc-{replay_id}-i{i}" if st == "missed" else None}
        for i, (due, st) in enumerate(zip(DUES, statuses, strict=True), start=1)]}


def _case(loan_id: str, replay_id: str, recent: dict[str, Any]) -> dict[str, Any]:
    case_id = f"rc-{replay_id}-i3"
    return {
        **USD, "id": case_id, "kind": "repayment_case", "case_id": case_id, "loan_id": loan_id,
        "replay_id": replay_id, "week": 13, "as_of": DUES[2],
        "installment": {"no": 3, "due_on": DUES[2], "amount_cents": INSTALLMENT}, "missed_count": 1,
        "recent_alert": {k: recent.get(k) for k in ("alert_id", "week", "severity", "summary")},
        "status": "restructure_pending", "created_at": NOW.isoformat(), "event_error": None,
        "collections": {"decision": "routed", "reason": "Synthetic example", "at": NOW.isoformat(), "record": {},
                        "contacts": [{"ref": case_id, "on": DUES[2], "at": NOW.isoformat(),
                                      "script_id": "hardship_offer", "status": "sent", "reason": None,
                                      "by": "agent"}]},
        "restructure": {"request_id": f"rs-{case_id}", "category": "debt_overload",
                        "note": "Overlapping high-cost borrowing (synthetic example)", "status": "pending_officer",
                        "created_at": NOW.isoformat()},
    }


@cache
def _replays() -> tuple:
    return _replay(3, "rp-preview-1", 13), _replay(4, "rp-preview-2", 4)


def loans() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    from copy import deepcopy

    (base1, mon1, alerts1), (base2, mon2, alerts2) = deepcopy(_replays())
    mon1.update(status="completed", started_at=(NOW - timedelta(hours=2)).isoformat())
    mon2.update(status="replaying", started_at=(NOW - timedelta(minutes=2)).isoformat())
    done = _loan(3, AMOUNT, base1, mon1)
    running = _loan(4, 400_000, base2, mon2)
    idle = _loan(11, 300_000, prepare(SELLERS[11], as_of=AS_OF).loan, None)
    done["repayment"] = _repayment("rp-preview-1")
    case_id = "rc-rp-preview-1-i3"
    done["monitoring"]["case_ids"] = [case_id]
    done["monitoring"]["weeks"][12]["case_id"] = case_id
    alerts = [*alerts1, _case(done["id"], "rp-preview-1", alerts1[-1]), *alerts2]
    return [done, running, idle], alerts


def _projected(i: int, industry: str, rec: str, region: str, age: str, outcomes: tuple[str, str]) -> dict:
    sub = DAY + timedelta(minutes=i)
    usage = [{"model": "gpt-5.6-luna", "input_tokens": 1200, "output_tokens": 150, "calls": 1}]
    return {
        **USD, "application_id": f"r-{i:02d}", "applicant_id": f"load-usd-{i:02d}", "status": "awaiting_officer",
        "submitted_at": sub.isoformat(), "received_at": sub.isoformat(), "source": "load", "run_id": RUN_ID,
        "segment": {"industry": industry, "region": region, "business_age_band": age},
        "steps": [{"step": "classify", "outcome": outcomes[0], "agent": True, "usage": usage},
                  {"step": "assess", "outcome": outcomes[1], "agent": True, "usage": usage}],
        "timeline": [{"status": "awaiting_officer", "at": (sub + timedelta(minutes=3 + i % 5)).isoformat()}],
        "flags": [], "policy": {"decision": "eligible", "reason_codes": []},
        "assessment": {"schema_version": "2", "review": {"passed": True}, "recommendation": rec}, "officer_decision": None,
        "requested_amount_cents": AMOUNT,
    }


def ops_docs() -> list[dict[str, Any]]:
    food = ("approve", "decline", "refer", "decline", "approve", "decline", "refer", "decline", "approve",
            "decline", "refer")
    plan = ([("Apparel", "approve")] * 10 + [("Food", r) for r in food]
            + [("Pet supplies", "approve"), ("Pet supplies", "decline"), ("Pet supplies", "approve")])
    docs = []
    for i, (industry, rec) in enumerate(plan):
        outcomes = ("ok", "degraded" if i % 7 == 3 else ("failed" if i == 20 else "ok"))
        docs.append(_projected(i, industry, rec, "Seoul" if i % 2 else "Busan", "3년+" if i % 3 else "1~3년", outcomes))
    return docs


class MemoryApplications:
    def __init__(self, docs: list[dict[str, Any]]):
        self.docs = {d["id"]: d for d in docs}

    def list_recent(self, limit: int) -> list[dict[str, Any]]:
        rows = [{"id": d["id"], "applicant_id": d["applicant_id"], "status": d["status"],
                 **{k: d[k] for k in ("requested_amount_cents", "currency") if k in d}, "updated_at": d["updated_at"],
                 "recommendation": opinion_state(d.get("assessment"))} for d in self.docs.values()
                if in_portfolio(d) and not d["id"].startswith("smoke-") and d.get("source") not in ("load", "fault")]
        return sorted(rows, key=lambda r: r["updated_at"], reverse=True)[:limit]

    def list_status_rows(self) -> list[dict[str, Any]]:
        return [{"status": d["status"], "recommendation": opinion_state(d.get("assessment"))}
                for d in self.docs.values() if in_portfolio(d)]

    def for_applicant(self, applicant_id: str) -> list[dict[str, Any]]:
        return [d for d in self.docs.values() if d["applicant_id"] == applicant_id and in_portfolio(d)]

    def get(self, application_id: str) -> dict[str, Any] | None:
        return self.docs.get(application_id)


class NoRaw:
    def get_json(self, container: str, name: str) -> None:
        return None


class RecordingQueue:
    """결정·재생 메시지를 기록만 한다(오케스트레이터 없음)."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def send(self, queue: str, message: dict[str, Any]) -> None:
        self.sent.append((queue, message))


class MemoryMonitoring:
    def __init__(self, loans: list[dict[str, Any]], alerts: list[dict[str, Any]]):
        self.loans = {d["id"]: d for d in loans}
        self.alerts = alerts

    def list_loans(self, limit: int) -> list[dict[str, Any]]:
        return [{"id": d["id"], "applicant_id": d["applicant_id"], "industry": d["industry"],
                 **{k: d[k] for k in ("amount_cents", "currency") if k in d}, "tenor_months": d["tenor_months"],
                 "monitoring_status": (d["monitoring"] or {}).get("status"),
                 "alerts": len(d["monitoring"]["alert_ids"]) if d["monitoring"] else None,
                 "updated_at": d["updated_at"]} for d in self.loans.values() if in_portfolio(d)][:limit]

    def get_loan(self, loan_id: str) -> dict[str, Any] | None:
        return self.loans.get(loan_id)

    def list_alerts(self, loan_id: str, replay_id: str) -> list[dict[str, Any]]:
        return [a for a in self.alerts if a["loan_id"] == loan_id and a["replay_id"] == replay_id]

    def get_contacts(self, loan_id: str, replay_id: str) -> dict[str, Any] | None:
        return None


class EmptyPrivacy:
    def consents_for_applicant(self, applicant_id: str) -> list[dict[str, Any]]:
        return []

    def consents_for_application(self, application_id: str) -> list[dict[str, Any]]:
        return []

    def get_consent(self, consent_id: str) -> None:
        return None

    def get_proof(self, consent_id: str) -> None:
        return None

    def list_grievances(self, limit: int) -> list[dict[str, Any]]:
        return []

    def grievances_for_applicant(self, applicant_id: str) -> list[dict[str, Any]]:
        return []

    def get_grievance(self, application_id: str, grievance_id: str) -> None:
        return None


class MemoryOps:
    def __init__(self, runs: dict[str, list[dict[str, Any]]]):
        self.data = runs

    def runs(self) -> list[str]:
        return [r for r, docs in self.data.items() if any(in_portfolio(d) for d in docs)]

    def by_run(self, run_id: str) -> list[dict[str, Any]]:
        return [d for d in self.data[run_id] if in_portfolio(d)]

    def recent(self, limit: int) -> list[dict[str, Any]]:
        docs = [d for run in self.data.values() for d in run if in_portfolio(d)]
        return sorted(docs, key=lambda d: d.get("received_at") or "", reverse=True)[:limit]


class InMemoryTranslations:
    """저장된 사전 번역(owner → {id: 번역문}). 읽기 전용. id에 대상 언어가 들어 있어 언어가 섞이지 않는다."""

    def __init__(self, items: dict[str, dict[str, str]] | None = None) -> None:
        self.items = items or {}
        self.calls: list[tuple[str, str]] = []

    def for_owner(self, owner: str, lang: str) -> dict[str, str]:
        self.calls.append((owner, lang))
        return dict(self.items.get(owner, {}))


class PreviewSystemSource:
    """/system 화면용 고정 합성 행. 정상·주의(APIM 429 약 6%)·회색(Service Bus 일시 정지)이 함께 보이게 짠다."""

    ROWS = {
        "requests": [
            {"role": "console", "total": 500, "failed": 2},
            {"role": "orchestrator", "total": 150, "failed": 0},
            {"role": "func-preview", "total": 300, "failed": 1},
            {"role": "policy", "total": 200, "failed": 0},
            {"role": "mockapi", "total": 100, "failed": 2},
            {"role": "apim-preview", "total": 575, "failed": 37},
        ],
        "dependencies": [
            {"role": "console", "target": "cosmos-preview.documents.azure.com", "total": 400, "failed": 1, "p95_ms": 12},
            {"role": "console", "target": "stfnpreview.queue.core.windows.net", "total": 120, "failed": 0, "p95_ms": 8},
            {"role": "console", "target": "aispreview.services.ai.azure.com", "total": 90, "failed": 0, "p95_ms": 1500},
            {"role": "orchestrator", "target": "aispreview.services.ai.azure.com", "total": 90, "failed": 0, "retried": 3, "p95_ms": 1800},
            {"role": "orchestrator", "target": "ca-policy-preview.example.invalid", "total": 200, "failed": 0, "p95_ms": 35},
            {"role": "orchestrator", "target": "ca-mockapi-preview.example.invalid", "total": 100, "failed": 2, "p95_ms": 60},
            {"role": "orchestrator", "target": "cosmos-preview.documents.azure.com", "total": 300, "failed": 0, "p95_ms": 14},
            {"role": "orchestrator", "target": "stdatpreview.blob.core.windows.net", "total": 150, "failed": 0, "p95_ms": 20},
            {"role": "orchestrator", "target": "kv-preview.vault.azure.net", "total": 40, "failed": 0, "p95_ms": 9},
        ],
    }
    # (구독, API, 호출, 429). `data-assembly`·`grievance-reply-agent`는 미사용 줄이라 행을 빼 호출 0건(회색 "미사용")으로
    # 보이게 한다. 429 합계 37/575가 약 6.4%라 경보 alert-gateway-throttle이 켜진다.
    GATEWAY = [
        ("gw-analyst", "agents", 150, 30, 6200), ("gw-early-warning", "agents", 80, 7, 4100),
        ("gw-reviewer", "agents", 60, 0, 3300),
        ("gw-txn-classifier", "agents", 120, 0, 700), ("gw-collections", "agents", 25, 0, 1500),
        ("gw-consent-notice", "agents", 10, 0, 800),
        ("gw-officer-chat", "agents", 60, 0, 2100), ("gw-translator", "agents", 30, 0, 600),
        ("gw-txn-classifier", "decision", 40, 0, 450),
    ]
    # gw-data-assembly는 GATEWAY에도 없는 미사용 줄이라 여기서도 뺀다(남겨두면 호출 0건인데
    # 토큰만 90,000/TPM 3.8%로 잡혀, 타일은 "미사용"인데 표는 사용 중인 것처럼 보인다).
    TOKENS_PER_HOUR = {"gw-analyst": 6_000_000, "gw-early-warning": 1_200_000, "gw-reviewer": 500_000,
                       "gw-txn-classifier": 300_000, "gw-collections": 20_000,
                       "gw-officer-chat": 700_000, "gw-translator": 80_000}

    def resources(self) -> list[dict[str, str]]:
        def res(kind: str, name: str, availability: str = "Available") -> dict[str, str]:
            return {"id": f"/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-preview/providers/{kind}/{name}",
                    "name": name, "type": kind.lower(), "availability": availability}

        return [
            res("Microsoft.Network/applicationGateways", "agw-preview"),
            res("Microsoft.App/containerApps", "ca-console-preview"),
            res("Microsoft.App/containerApps", "ca-policy-preview"),
            res("Microsoft.App/containerApps", "ca-mockapi-preview"),
            res("Microsoft.Storage/storageAccounts", "stfnpreview"),
            res("Microsoft.Storage/storageAccounts", "stdatpreview"),
            res("Microsoft.Web/sites", "func-preview"),
            res("Microsoft.DocumentDB/databaseAccounts", "cosmos-preview"),
            res("Microsoft.CognitiveServices/accounts", "aispreview"),
            res("Microsoft.ApiManagement/service", "apim-preview"),
            res("Microsoft.KeyVault/vaults", "kv-preview"),
            res("Microsoft.Search/searchServices", "srch-preview"),
            res("Microsoft.OperationalInsights/workspaces", "log-preview"),
        ]

    def logs(self, name: str, kql: str, timespan: timedelta) -> list[dict[str, Any]]:
        hours = timespan.total_seconds() / 3600
        match name:
            case "requests" | "dependencies":
                return [dict(r) for r in self.ROWS[name]]
            case "gateway":
                return [{"subscription": sub, "api": api, "total": total, "failed": 0, "throttled": throttled,
                         "blocked": 0, "backend_failed": 0, "p95_ms": p95}
                        for sub, api, total, throttled, p95 in self.GATEWAY]
            case "tokens":
                return [{"agent": sub, "tokens": int(per_hour * hours)} for sub, per_hour in self.TOKENS_PER_HOUR.items()]
            case "appgw":
                return [{"total": 800, "failed": 0}]
            case "exceptions":
                return [{"role": "func-preview", "type": "HttpRequestException", "count": 1},
                        {"role": "mockapi", "type": "TimeoutException", "count": 2}]
            case "chat":
                return [{"result": "ok", "n": 6}, {"result": "verification_failed", "n": 1}]
            case "translate":
                return [{"result": "ok", "n": 48}, {"result": "failed", "n": 2}]
            case "pretranslate":
                return [{"n": 0}]
            case "alert-gateway-throttle":
                return [{"total": 575, "throttled": 37}]
            case _:
                return []

    def cosmos_quality(self, since: datetime) -> QualityInputs:
        apps: list[dict[str, Any]] = []
        for i in range(50):
            assessed = i < 47
            app: dict[str, Any] = {
                "has_run": True, "has_assessment": assessed, "flags": [] if assessed else ["assessment_unavailable"],
                "classification": {"metrics": {"fallback_items": 1 if i < 2 else 0, "unique_descriptions": 10, "cache_hits": 4}},
            }
            if assessed:
                app["review"] = {"passed": True, "rounds": 1 if i < 42 else 2}
            apps.append(app)
        # 진행 중인 신청은 assessment_run이 null이라 has_run이 false다. 품질 분모에 들어가면 안 된다.
        apps += [{"has_run": False, "has_assessment": False, "flags": []} for _ in range(3)]
        ew_lines = [{"agent": "fallback" if i == 0 else "agent", "kind": "call", "stage": "watch",
                     "base_stage": "watch" if i % 8 else "normal"} for i in range(40)]
        proposals = [{"by": "fallback" if i == 0 else "agent", "mode": "auto" if i % 3 == 0 else "review"} for i in range(24)]
        return QualityInputs(apps=apps, ew_lines=ew_lines, proposals=proposals,
                             notice_sources=["agent"] * 8, reply_sources=["agent"] * 12)


def build_deps() -> ConsoleDeps:
    loan_docs, alerts = loans()
    product = USD_V1.model_dump()
    app_id = "preview-usd-bakery"
    bakery = dict(product, id=app_id, application_id=app_id, applicant_id="seller-bakery-20",
                  submitted_at=NOW.isoformat(), received_at=NOW.isoformat(), updated_at=NOW.isoformat(),
                  source="customer", status="approved", requested_amount_cents=500000, requested_tenor_months=6,
                  policy=dict(product, decision="eligible", max_amount_cents=600000, rules_version="usd-v1"),
                  underwriting={"features": product, "monthly": [{"month": "2026-10", "revenue_cents": 1652700,
                      "operating_out_cents": 800000, "debt_service_cents": 18500, "owner_draw_cents": 24000}]},
                  assessment=dict(product, schema_version="2", review={"passed": True}, recommendation="approve",
                                  summary="Settlement receipts support the requested amount."),
                  officer_decision=dict(product, decision="approve", amount_cents=500000, officer_id="preview-officer",
                                        reason="Verified settlement receipts."))
    return ConsoleDeps(
        store=MemoryApplications([*applications(), bakery]), raw=NoRaw(), queue=RecordingQueue(),
        pseudonym_key=b"preview-pseudonym-key-not-secret-0000", demo_principal=PRINCIPAL,
        monitoring=MemoryMonitoring(loan_docs, alerts), clock=lambda: NOW, privacy=EmptyPrivacy(),
        ops=MemoryOps({RUN_ID: ops_docs(), "preview-usd": [project(bakery)]}),
        system=SystemHealth(PreviewSystemSource(), Links(None, None, None)),
    )
