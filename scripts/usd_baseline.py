"""USD 동작 기준선(임시). KRW 삭제 전후 USD 결과가 같은지 비교하려고 쓴다(Task 10에서 지운다).

    python scripts/usd_baseline.py --out before.json
    python scripts/usd_baseline.py --only agents html --compare before.json
"""

import argparse
import dataclasses
import hashlib
import hmac
import json
import re
import sys
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for sub in ("src/orchestrator", "src"):
    if str(ROOT / sub) not in sys.path:
        sys.path.insert(0, str(ROOT / sub))

from pydantic import BaseModel  # noqa: E402

from agents.runtime import AgentError, AgentRun, ToolCall  # noqa: E402
from evals import usd_scenes  # noqa: E402
from mockapis import demo, postloan  # noqa: E402
from shared.contracts import USD_V1  # noqa: E402
from shared.sellers import USD_SELLERS  # noqa: E402

KEYS = ("cases", "policy", "features", "postloan", "agents", "html")
KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 24, 10, 0, tzinfo=KST)
USD = USD_V1.model_dump()
KEY = b"usd-baseline-pseudonym-key-000000"
EW_SCENES = (("seller-tint-17", 6), ("seller-snackbox-22", 3), ("seller-linen-10", 3), ("seller-gearstore-06", 3),
             ("seller-tangerine-15", 3), ("seller-dailylook-01", 7))
ANALYST_MODEL, REVIEWER_MODEL, LUNA = "gpt-5.6-sol", "gpt-5.6-luna", "gpt-5.6-luna"


# --- 직렬화 ---

def jsonable(v: Any) -> Any:
    if isinstance(v, BaseModel):
        return jsonable(v.model_dump(mode="json"))
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        return {f.name: jsonable(getattr(v, f.name, None)) for f in dataclasses.fields(v)}
    if isinstance(v, tuple) and hasattr(v, "_asdict"):
        return jsonable(v._asdict())
    if isinstance(v, Enum):
        return jsonable(v.value)
    if isinstance(v, Mapping):
        return {k if isinstance(k, str) else str(jsonable(k)): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, (set, frozenset)):
        return sorted(jsonable(x) for x in v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, bytes):
        return v.hex()
    if callable(v):
        return "<callable>"
    return v


def dumps(v: Any, indent: int | None = None) -> str:
    return json.dumps(jsonable(v), sort_keys=True, ensure_ascii=False, indent=indent)


def sha(v: Any) -> str:
    return hashlib.sha256((v if isinstance(v, str) else dumps(v)).encode()).hexdigest()


# --- 입력 ---

def seeds() -> list[list]:
    found = getattr(demo, "USD_SCENE_SEEDS", None)
    if found is None:
        found = [(s, seed) for s, _, seed, _ in demo.DEMO_APPLICANTS if s in USD_SELLERS]
        found += list(demo.USD_ONLY_APPLICANTS)
    return [list(x) for x in found]


def sellers() -> list[str]:
    return [s for s, _ in seeds()]


def underwrite_fn():
    from agents import features
    return getattr(features, "compute_usd_underwriting", None) or features.compute_underwriting


def uw_result(seller: str):
    case = usd_scenes.case_at(seller)
    return underwrite_fn()(
        f"usd-{seller.removeprefix('seller-')}", case.profile, case.transactions, case.tax_filings,
        as_of=usd_scenes.AS_OF, requested_amount_cents=usd_scenes.AMOUNT_CENTS,
        requested_tenor_months=usd_scenes.TENOR_MONTHS, pg_settlements=case.pg_settlements,
        marketplace=case.marketplace)


def stored_uw(result) -> dict[str, Any]:
    """activities.underwrite가 USD로 저장하는 모양."""
    return {**USD, "features": result.features.model_dump(mode="json"), "signals": result.signals,
            "flags": list(result.flags), "monthly": result.monthly, "expense_breakdown": result.expense_breakdown,
            "expense_monthly": result.expense_monthly, "settlement_profile": None, "classification": None,
            "category_overrides": {}, "pg_ledger": result.pg_ledger, "marketplace": result.marketplace}


def policy_for(result) -> dict[str, Any]:
    """HttpPolicyApi가 돌려주는 USD 현행 판정."""
    from policy.engine import decision_payload, explain
    from policy.rules import current_usd_rules
    from shared.contracts import UsdPolicyDecision
    payload = decision_payload(explain(result.features, current_usd_rules("usd-v1")).decision)
    return UsdPolicyDecision.model_validate(payload).model_dump(mode="json")


# --- cases / features / policy / postloan ---

def capture_cases() -> dict[str, Any]:
    from mockapis.synth import generate_usd_case
    built = demo.build_usd_cases(usd_scenes.AS_OF)
    out = {"seeds": seeds(), "build_usd_cases_keys": sorted(built), "sellers": {},
           "usd_load_grid": [jsonable(a) for a in demo.LOAD_GRID if a.applicant_id in USD_SELLERS],
           "scene_request_cents": jsonable(getattr(demo, "SCENE_REQUEST_CENTS", None))}
    for seller, seed in seeds():
        case = built[seller]
        out["sellers"][seller] = {
            "sha": sha(case), "direct_sha": sha(generate_usd_case(seller, usd_scenes.AS_OF, seed)),
            "scene_case_sha": sha(usd_scenes.case_at(seller)), "profile": jsonable(case.profile),
            "counts": {k: len(getattr(case, k)) for k in ("transactions", "pg_settlements", "tax_filings",
                                                          "pending", "orders")},
            "opening_balance_cents": case.opening_balance_cents,
        }
    return out


def capture_features() -> dict[str, Any]:
    out = {}
    for seller in sellers():
        r = uw_result(seller)
        out[seller] = {"sha": sha(r), "features": jsonable(r.features), "flags": jsonable(r.flags),
                       "signals_sha": sha(r.signals), "monthly_sha": sha(r.monthly),
                       "expense_sha": sha([r.expense_breakdown, r.expense_monthly]),
                       "pg_ledger_sha": sha(r.pg_ledger), "marketplace_sha": sha(r.marketplace),
                       "stored_sha": sha(stored_uw(r)), "scene_underwrite_sha": sha(usd_scenes.underwrite_at(seller))}
    return out


def capture_policy() -> dict[str, Any]:
    from policy.engine import decision_payload, explain
    from policy.rules import current_usd_rules, rules_for_version
    out = {"current_usd_rules": current_usd_rules("usd-v1").version, "sellers": {}}
    for seller in sellers():
        r = uw_result(seller)
        row = {}
        for version in ("usd-v1", "usd-v2"):
            ex = explain(r.features, rules_for_version(version))
            row[version] = {"decision": decision_payload(ex.decision), "explain_sha": sha(ex)}
        row["stored"] = policy_for(r)
        out["sellers"][seller] = row
    return out


def capture_postloan() -> dict[str, Any]:
    from shared.krcalendar import next_business_day
    from shared.repayment import usd_installments
    offset = getattr(demo, "POSTLOAN_SEED_OFFSET", 1000)
    store = demo.FlowStore({}, usd_scenes.AS_OF)
    seed_of = {s: n for s, n in seeds()}
    start = next_business_day(usd_scenes.AS_OF)
    installment = usd_installments(start, usd_scenes.AMOUNT_CENTS, usd_scenes.TENOR_MONTHS)[0][1]
    out = {"installment_cents": installment, "sellers": {}}
    for seller in sellers():
        scene = usd_scenes.prepare(seller)
        loan_id = f"loan-{seller}"
        flow = store.usd_flow(seller, loan_id, usd_scenes.AMOUNT_CENTS, installment, usd_scenes.TENOR_MONTHS)
        manual = postloan.generate_usd_postloan(
            usd_scenes.case_at(seller), start, seed_of[seller] + offset, loan_id=loan_id,
            amount_cents=usd_scenes.AMOUNT_CENTS, installment_cents=installment, tenor_months=usd_scenes.TENOR_MONTHS)
        lines = usd_scenes.scene_replay(seller)
        out["sellers"][seller] = {
            "scene_flow_sha": sha(scene.flow), "scene_loan": jsonable(scene.loan), "scene_pg_sha": sha(scene.pg),
            "scene_market_sha": sha(scene.market), "industry": jsonable(scene.industry),
            "flowstore_sha": sha(flow), "flowstore_matches_manual": sha(flow) == sha(manual),
            "scenario": jsonable(flow.scenario), "journal_sha": sha(lines), "journal": jsonable(lines),
        }
    return out


# --- 기록용 가짜 러너 ---

def _sample(schema: Mapping[str, Any]) -> Any:
    if "enum" in schema:
        return schema["enum"][0]
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if t == "object":
        props = schema.get("properties") or {}
        return {k: _sample(props[k]) for k in schema.get("required", ()) if k in props}
    return {"string": "", "integer": 1, "number": 0, "boolean": False, "array": []}.get(t)


def _tool(tool: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]]:
    fn = tool.get("function") or tool
    return fn.get("name", ""), fn.get("parameters") or {}


_WRITE_TOOLS = ("propose", "raise_alert", "fetch_source")


class Recorder:
    def __init__(self) -> None:
        self.agents: dict[str, dict[str, Any]] = {}
        self.n = 0
        self.label = ""
        self.state: dict[str, Any] = {}

    def run(self, spec, input_text, handlers, *, max_rounds: int = 6) -> AgentRun:
        self.n += 1
        cid = f"conv-{self.n:04d}"
        spec_doc = {**_spec_doc(spec), "throttle_retries": getattr(spec, "throttle_retries", None)}
        entry = self.agents.setdefault(spec.name, {"specs": {}, "calls": []})
        spec_sha = sha(spec_doc)
        entry["specs"][spec_sha] = spec_doc
        probes = {}
        for tool in spec.tools:
            name, params = _tool(tool)
            if name in _WRITE_TOOLS or name not in handlers:
                continue
            try:
                probes[name] = sha(handlers[name](_sample(params)))
            except Exception as e:  # noqa: BLE001
                probes[name] = f"error:{type(e).__name__}"
        calls: list[ToolCall] = []

        def track(name):
            def call(args):
                out = handlers[name](args)
                calls.append(ToolCall(name, args, out))
                return out
            return call

        record = {"label": self.label, "conversation_id": cid, "spec_sha": spec_sha, "input": input_text,
                  "input_sha": sha(input_text), "handlers": sorted(handlers), "probes": probes}
        entry["calls"].append(record)
        try:
            out = RESPONDERS[spec.output_name](self, spec, input_text, {k: track(k) for k in handlers})
            output = spec.output_model.model_validate(out)
        except Exception as e:  # noqa: BLE001
            record["responder_error"] = f"{type(e).__name__}: {e}"[:300]
            raise AgentError(record["responder_error"], cid) from e
        finally:
            record["tool_calls"] = [{"name": c.name, "arguments": jsonable(c.arguments), "output_sha": sha(c.output)}
                                    for c in calls]
        record["output"] = jsonable(output)
        return AgentRun(spec.name, "1", cid, output, calls, 0, 1, model=spec.model)

    def delete_container(self, container_id: str) -> bool:
        return True

    def delete_conversation(self, conversation_id: str) -> str:
        return "deleted"


def _analyst(rec: Recorder, spec, text, handlers):
    ctx = rec.state["uw_ctx"]
    bound = ctx.policy_bound
    metric = next(k for k in sorted(ctx.catalog) if k.startswith("M:") and not k.startswith("M:requested_"))
    rec.state["claims"] = 1
    return {"recommendation": bound.value if bound else "approve",
            "summary": "The cash flow evidence was reviewed against the policy outcome.",
            "claims": [{"text": "The cited cash flow metric was reviewed.", "metric_ids": [metric], "txn_ids": []}],
            "counterfactuals": [], "officer_checks": []}


def _reviewer(rec: Recorder, spec, text, handlers):
    return {"verdicts": [{"claim_index": i, "supported": True, "reason": "The cited metric supports the claim."}
                         for i in range(rec.state.get("claims", 1))],
            "summary_supported": True, "feedback": "", "check_verdicts": []}


def _ew(rec: Recorder, spec, text, handlers):
    from agents.usd_early_warning import OUTLOOK_FALLBACK, WHY_NOW_FALLBACK, usd_fallback_alert
    ctx = rec.state["ew_ctx"]
    stage = re.search(r"Base stage: (\w+)\.", text)[1]
    if stage in ("medium", "high"):
        alert = usd_fallback_alert(ctx, stage).model_dump(mode="json")
        handlers["raise_alert"]({
            "severity": stage, "summary": alert["summary"], "check_action": alert.get("check_action") or "",
            "recommended_action": alert["recommended_action"],
            "signals": [{k: s[k] for k in ("kind", "text", "metric_ids", "txn_ids")} for s in alert["signals"]],
            "primary_cause": alert.get("primary_cause") or "", "secondary_causes": alert.get("secondary_causes") or []})
    return {"stage": stage, "why_now": WHY_NOW_FALLBACK[None], "outlook": OUTLOOK_FALLBACK[stage],
            "adjust_reason": "", "reason": "The detector signals were reviewed."}


def _collections(rec: Recorder, spec, text, handlers):
    handlers["propose"]({"script_id": "missed_payment",
                         "reason": "Notify the borrower about the outstanding installment."})
    return {"decision": "proposed", "reason": "A reminder for the outstanding installment was proposed."}


def _notice(rec: Recorder, spec, text, handlers):
    from agents.notices import template_notice
    return template_notice(json.loads(text)).model_dump()


def _officer(rec: Recorder, spec, text, handlers):
    return {"answer": "policy.decision\nagent_opinion.recommendation"}


def _translate(rec: Recorder, spec, text, handlers):
    return {"translations": list(json.loads(text)["texts"])}


RESPONDERS = {"analyst_draft": _analyst, "review": _reviewer, "ew_stage": _ew, "collections_decision": _collections,
              "notice": _notice, "officer_answer": _officer, "translations": _translate}


# --- 에이전트 ---

def _spec_doc(spec) -> dict[str, Any]:
    return {"name": spec.name, "model": spec.model, "instructions": spec.instructions, "tools": jsonable(spec.tools),
            "output_name": spec.output_name, "output_schema": jsonable(spec.output_schema)}


def uw_context(seller: str):
    from agents.classify import classify
    from agents.data_assembly import build_pseudonymizer
    from agents.underwriting import UnderwritingContext
    case = usd_scenes.case_at(seller)
    result = uw_result(seller)
    uw = stored_uw(result)
    return UnderwritingContext(
        application_id=result.features.application_id, features=uw["features"], signals=uw["signals"],
        flags=tuple(uw["flags"]), monthly=uw["monthly"], policy=policy_for(result), classification=None,
        transactions=case.transactions, categories={t.txn_id: classify(t).value for t in case.transactions},
        mask=build_pseudonymizer(KEY, case.profile, case.transactions).mask, settlement=uw["pg_ledger"],
        marketplace=uw["marketplace"])


def run_assessments(rec: Recorder) -> dict[str, Any]:
    from agents.underwriting import assess
    out = {}
    for seller in sellers():
        rec.label = f"assess:{seller}"
        ctx = uw_context(seller)
        rec.state["uw_ctx"] = ctx
        out[seller] = jsonable(assess(ctx, runner=rec, analyst_model=ANALYST_MODEL, reviewer_model=REVIEWER_MODEL))
    return out


def run_ew(rec: Recorder) -> dict[str, Any]:
    from agents.usd_early_warning import investigate_usd
    out = {}
    for seller, week in EW_SCENES:
        rec.label = f"ew:{seller}"
        results = []

        def decide(ctx):
            rec.state["ew_ctx"] = ctx
            res = investigate_usd(ctx, runner=rec, model=LUNA)
            results.append({"week": ctx.week, "result": jsonable(res)})
            return res

        lines = usd_scenes.scene_replay(seller, decide=decide)
        out[seller] = {"scene_week": week, "scene_context_sha": sha(usd_scenes.scene_context(seller, week)),
                       "journal_sha": sha(lines), "journal": jsonable(lines), "results": results}
    return out


def run_collections(rec: Recorder) -> dict[str, Any]:
    from agents.collections import CollectionsContext, RepaymentCase, act
    from agents.data_assembly import build_pseudonymizer
    case = usd_scenes.case_at("seller-dailylook-01")
    mask = build_pseudonymizer(KEY, case.profile, case.transactions).mask
    alert = {"alert_id": "ew-usd-w07", "week": 7, "severity": "high", "summary": "Weekly receipts fell below baseline.",
             "signals": [], "primary_cause": "sales_slump", "secondary_causes": []}
    out = {}
    for label, missed, recent in (("first-miss", 1, None), ("repeat-high", 2, alert)):
        rec.label = f"collections:{label}"
        rc = RepaymentCase.from_doc({**USD, "case_id": f"rc-usd-{label}", "loan_id": "loan-usd",
                                     "installment": {"no": missed + 1, "due_on": "2027-01-25",
                                                     "amount_cents": usd_scenes.INSTALLMENT_CENTS},
                                     "missed_count": missed, "recent_alert": recent, "as_of": "2027-01-26"})
        ctx = CollectionsContext(case=rc, contacts=[], now=datetime(2027, 1, 26, 10, 0, tzinfo=KST), mask=mask,
                                 borrower_contacts_7d=0)
        out[label] = jsonable(act(ctx, runner=rec, model=LUNA))
    return out


def consent_doc(seller: str, status: str = "granted", **extra) -> dict[str, Any]:
    slug = seller.removeprefix("seller-")
    return {**USD, "id": f"c-{slug}", "consent_id": f"c-{slug}", "application_id": f"usd-{slug}",
            "applicant_id": seller, "scopes": ["account", "tax", "pg", "marketplace"],
            "purpose": "Working capital loan assessment", "granted_at": "2026-11-20T09:00:00+09:00",
            "expires_at": "2027-02-18T09:00:00+09:00", "status": status, "notices": [],
            "raw_container": f"consent-c-{slug}", **extra}


def proof_doc(seller: str) -> dict[str, Any]:
    slug = seller.removeprefix("seller-")
    return {**USD, "id": f"c-{slug}", "consent_id": f"c-{slug}", "application_id": f"usd-{slug}",
            "applicant_id": seller, "reason": "revoked", "trigger": "revoke", "requested_by": "borrower",
            "deleted_at": "2026-11-23T10:00:00+09:00",
            "items": [{"kind": "raw_container", "target": f"consent-c-{slug}", "outcome": "deleted", "verified": True,
                       "detail": None},
                      {"kind": "consent_registry", "target": f"c-{slug}", "outcome": "absent", "verified": True,
                       "detail": None}],
            "manifest": [{"name": "profile.json", "size": 321, "sha256": "a" * 64},
                         {"name": "transactions.json", "size": 4567, "sha256": "b" * 64}],
            "manifest_sha256": "f" * 64,
            "retained": [{"kind": "application_record", "target": f"applications/usd-{slug}",
                          "note": "Decision record (derived metrics and evidence IDs)"}],
            "complete": True, "attempts": 1, "event_published": False, "event_error": "servicebus_disabled"}


def run_notices(rec: Recorder) -> dict[str, Any]:
    from agents.notices import consent_facts, write_notice
    out = {}
    rec.label = "notice:renewal"
    out["renewal"] = jsonable(write_notice(consent_facts("renewal", consent_doc("seller-bakery-20")), runner=rec,
                                           model=LUNA).as_dict())
    rec.label = "notice:deletion"
    out["deletion"] = jsonable(write_notice(consent_facts("deletion", consent_doc("seller-bakery-20", "revoked"),
                                                          proof=proof_doc("seller-bakery-20")),
                                            runner=rec, model=LUNA).as_dict())
    return out


def grievance_reply(app_doc: dict[str, Any], decision: dict[str, Any], rec: Recorder | None):
    from agents.notices import grievance_facts, write_grievance_reply
    return jsonable(write_grievance_reply(grievance_facts(app_doc, decision), runner=rec, model=LUNA).as_dict())


def spec_only() -> dict[str, Any]:
    from agents import notices
    from agents.data_assembly import DEFAULT_MODEL, data_assembly_spec
    from agents.officer_chat import officer_spec
    from agents.translator import TRANSLATE_MODEL, translator_spec
    from agents.txn_classify import LlmFallback
    return {
        "data-assembly": {"reason": "activities.assemble_data passes runner=None for USD (deterministic collection).",
                          "spec": _spec_doc(data_assembly_spec(DEFAULT_MODEL))},
        "txn-classifier-fallback": {"reason": "USD underwrite skips the semantic classifier (_semantic).",
                                    "spec": _spec_doc(LlmFallback(Recorder(), LUNA).spec())},
        "grievance-reply": {"reason": "write_grievance_reply returns the USD template without calling the runner.",
                            "spec": _spec_doc(notices._spec(notices.GRIEVANCE_AGENT, LUNA,
                                                            notices.GRIEVANCE_INSTRUCTIONS))},
        "console-translator": {"reason": "USD screens carry no Korean data text, so the translator is not asked.",
                               "spec": _spec_doc(translator_spec(TRANSLATE_MODEL))},
        "officer-chat-base": {"reason": "Base spec; the USD chat call itself is recorded under agents.calls.",
                              "spec": _spec_doc(officer_spec(LUNA))},
    }


# --- 콘솔 HTML ---

class Apps:
    def __init__(self, docs):
        self.docs = {d["id"]: d for d in docs}

    def list_recent(self, limit, **_kw):
        from shared.opinions import opinion_state
        rows = [{"id": d["id"], "applicant_id": d["applicant_id"], "status": d["status"],
                 **{k: d[k] for k in ("requested_amount_cents", "currency") if k in d}, "updated_at": d["updated_at"],
                 "recommendation": opinion_state(d.get("assessment"))} for d in self.docs.values()]
        return sorted(rows, key=lambda r: (r["updated_at"], r["id"]), reverse=True)[:limit]

    def list_status_rows(self, **_kw):
        from shared.opinions import opinion_state
        return [{"status": d["status"], "recommendation": opinion_state(d.get("assessment"))}
                for d in self.docs.values()]

    def for_applicant(self, applicant_id, **_kw):
        return [d for d in self.docs.values() if d["applicant_id"] == applicant_id]

    def get(self, application_id):
        return self.docs.get(application_id)


class Raw:
    def __init__(self, blobs):
        self.blobs = blobs

    def get_json(self, container, name):
        return self.blobs.get((container, name))


class Queue:
    def __init__(self):
        self.sent = []

    def send(self, *args, **kwargs):
        self.sent.append((args, kwargs))


class Monitoring:
    def __init__(self, loans, alerts):
        self.loans = {d["id"]: d for d in loans}
        self.alerts = alerts

    def list_loans(self, limit, **_kw):
        return [{"id": d["id"], "applicant_id": d["applicant_id"], "industry": d["industry"],
                 **{k: d[k] for k in ("amount_cents", "currency") if k in d}, "tenor_months": d["tenor_months"],
                 "monitoring_status": (d.get("monitoring") or {}).get("status"),
                 "alerts": len((d.get("monitoring") or {}).get("alert_ids") or []),
                 "updated_at": d["updated_at"]} for d in self.loans.values()][:limit]

    def get_loan(self, loan_id):
        return self.loans.get(loan_id)

    def list_alerts(self, loan_id, replay_id):
        return [a for a in self.alerts if a["loan_id"] == loan_id and a.get("replay_id") == replay_id]

    def get_contacts(self, loan_id, replay_id):
        return None


class Privacy:
    def __init__(self, consents, proofs, grievances):
        self.consents = {c["id"]: c for c in consents}
        self.proofs = {p["id"]: p for p in proofs}
        self.grievances = {(g["application_id"], g["id"]): g for g in grievances}

    def consents_for_applicant(self, applicant_id, **_kw):
        return [c for c in self.consents.values() if c["applicant_id"] == applicant_id]

    def consents_for_application(self, application_id):
        return [c for c in self.consents.values() if c["application_id"] == application_id]

    def get_consent(self, consent_id):
        return self.consents.get(consent_id)

    def get_proof(self, consent_id):
        return self.proofs.get(consent_id)

    def list_grievances(self, limit, **_kw):
        return list(self.grievances.values())[:limit]

    def grievances_for_applicant(self, applicant_id, **_kw):
        return [g for g in self.grievances.values() if g["applicant_id"] == applicant_id]

    def get_grievance(self, application_id, grievance_id):
        return self.grievances.get((application_id, grievance_id))


class Ops:
    def __init__(self, runs):
        self.data = runs

    def runs(self, **_kw):
        return list(self.data)

    def by_run(self, run_id, **_kw):
        return list(self.data.get(run_id, []))

    def recent(self, limit, **_kw):
        docs = [d for run in self.data.values() for d in run]
        return sorted(docs, key=lambda d: (str(d.get("received_at") or ""), str(d.get("application_id") or "")),
                      reverse=True)[:limit]


STATUSES = ("awaiting_officer", "approved", "declined")


def app_doc(i: int, seller: str, assessment: dict[str, Any] | None) -> dict[str, Any]:
    slug = seller.removeprefix("seller-")
    result = uw_result(seller)
    at = (NOW - timedelta(minutes=i)).isoformat()
    status = STATUSES[i % 3]
    doc = {**USD, "id": f"usd-{slug}", "application_id": f"usd-{slug}", "applicant_id": seller, "source": "customer",
           "status": status, "requested_amount_cents": usd_scenes.AMOUNT_CENTS,
           "requested_tenor_months": usd_scenes.TENOR_MONTHS, "submitted_at": at, "received_at": at, "updated_at": at,
           "consent": {"consent_id": f"c-{slug}"}, "underwriting": stored_uw(result), "policy": policy_for(result),
           "assessment": (assessment or {}).get("assessment"), "flags": (assessment or {}).get("flags") or [],
           "timeline": [{"status": "received", "at": at}, {"status": "awaiting_officer", "at": at}]}
    if status != "awaiting_officer":
        decision = "approve" if status == "approved" else "decline"
        doc["officer_decision"] = {**USD, "decision": decision, "officer_id": "baseline-officer", "at": at,
                                   "amount_cents": usd_scenes.AMOUNT_CENTS if decision == "approve" else None,
                                   "conditions": [], "reason": "Verified settlement receipts."}
        doc["timeline"].append({"status": status, "at": at})
    return jsonable(doc)


def _week(n, watch, **row):
    return {"week": n, "row": {"week": n, "revenue_cents": 404123, "buffer_days": 7, **row}, "triggers": [],
            "watch": watch}


def _watch(stage, kind="call", **fields):
    return {"stage": stage, "kind": kind, "incident_id": None, "base_stage": None, "quiet_weeks": 0,
            "stage_up": False, "signals": [], "market": True, "agent": None, "why_now": None, "outlook": None,
            "adjust_reason": None, "alert_id": None, "alert_action": None, **fields}


def _sig(code, source, strength, *ids):
    return {"code": code, "source": source, "strength": strength, "metric_ids": list(ids)}


def loan_docs(seller: str) -> tuple[list[dict], list[dict]]:
    base = {**USD, "applicant_id": seller, "industry": "Food", "amount_cents": 500001, "tenor_months": 6,
            "decision": "approve", "baseline": {"avg_weekly_revenue_cents": 484000, "cash_buffer_days": 12},
            "updated_at": NOW.isoformat(), "approved_at": NOW.isoformat()}
    repay = dict(base, id="usd-loan", loan_id="usd-loan", application_id="usd-loan",
                 monitoring={"status": "completed", "processed_week": 1, "weeks": [
                     {"week": 1, "row": {"week": 1, "revenue_cents": 404123, "buffer_days": 7}}]},
                 repayment={"installment_cents": 83333, "schedule": [
                     {"no": 1, "amount_cents": 83333, "paid_cents": 1, "balance_cents": 83332, "due_on": "2026-11-24",
                      "status": "partial"}]})
    breach = {"code": "S003", "metric": "recon_ratio", "approved": 0.99, "floor": 0.95, "value": 0.81,
              "status": "breach"}

    def tw(n, full, bank, explained, basis=()):
        return {"week": n, "row": {"week": n, "revenue_cents": 404123, "buffer_days": 7}, "triggers": full,
                "bank_only_triggers": bank, "explained": explained, "basis": list(basis)}

    track = dict(base, id="usd-track", loan_id="usd-track", application_id="usd-track",
                 approval_basis=[{"code": "S003", "metric": "recon_ratio", "approved": 0.99, "floor": 0.95}],
                 monitoring={"status": "completed", "replay_id": "rp", "processed_week": 4, "alert_ids": ["ew-3"],
                             "weeks": [tw(1, [], [], []), tw(2, [], [], []), tw(3, ["basis_breach"], [], [], [breach]),
                                       tw(4, [], ["inflow_drop"], [{"trigger": "inflow_drop"}])]})
    weeks = [
        _week(1, _watch("normal", "normal"), mkt_cancel_rate=0.031),
        _week(2, _watch("watch", incident_id="in-rp-w02", base_stage="watch",
                        signals=[_sig("cancel_rise", "market", "weak", "W:2:mkt_cancel_rate")]), mkt_cancel_rate=0.046),
        _week(3, _watch("medium", incident_id="in-rp-w02", base_stage="medium", stage_up=True, agent="agent",
                        signals=[_sig("settlement_hold", "settlement", "strong", "W:3:held_cents"),
                                 _sig("account_warning", "market", "strong", "W:3:mkt_penalties")],
                        why_now="Cancellations rose before settlements were held.",
                        outlook="Deposits may fall by week 5.", alert_id="ew-j3", alert_action="created"),
              held_cents=380000, mkt_penalties=1),
        _week(4, _watch("medium", "hold", incident_id="in-rp-w02", base_stage="medium",
                        signals=[_sig("settlement_hold", "settlement", "strong", "W:4:held_cents")]), held_cents=380000),
        _week(5, _watch("high", incident_id="in-rp-w02", base_stage="high", stage_up=True, agent="agent",
                        signals=[_sig("projected_shortfall", "bank", "strong", "F:5:projected_min_balance_cents")],
                        why_now="Held settlements reduced deposits.", outlook="The week 6 payment may fall short.",
                        alert_id="ew-j5", alert_action="updated"),
              projected_min_balance_cents=-48000),
    ]
    journal = dict(base, id="usd-journal", loan_id="usd-journal", application_id="usd-journal",
                   monitoring={"status": "completed", "replay_id": "rp", "processed_week": 5, "weeks": weeks})
    alerts = [{"id": "ew-3", "alert_id": "ew-3", "loan_id": "usd-track", "replay_id": "rp", "week": 3,
               "severity": "high", "recommended_action": "check", "status": "open", "summary": "s",
               "primary_cause": "settlement_assigned", "models": {}}]
    return [repay, track, journal], alerts


class _Strip(HTMLParser):
    """`/legacy` 링크 요소와 언어 전환(`span.lang-switch`, templates/_lang.html)을 하위 트리째 지운다."""

    VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.out: list[str] = []
        self.depth = 0  # 지우는 중인 하위 트리 깊이
        self.removed = {"legacy": 0, "lang_switch": 0}
        self.names: dict[str, str] = {}

    def _drop(self, attrs) -> str | None:
        a = dict(attrs)
        if any((a.get(k) or "").startswith("/legacy") for k in ("href", "action")):
            return "legacy"
        if "lang-switch" in (a.get("class") or "").split():
            return "lang_switch"
        return None

    def handle_starttag(self, tag, attrs):
        if self.depth:
            self.depth += tag not in self.VOID
            return
        kind = self._drop(attrs)
        if kind:
            self.removed[kind] += 1
            self.depth = int(tag not in self.VOID)
            return
        self.out.append(self.get_starttag_text())
        self._name(tag)

    def _name(self, tag):
        # 종료 태그도 원래 대소문자(SVG linearGradient 등)로 다시 쓴다
        m = re.match(r"<([^\s/>]+)", self.get_starttag_text() or "")
        if m:
            self.names[tag] = m[1]

    def handle_startendtag(self, tag, attrs):
        if self.depth:
            return
        kind = self._drop(attrs)
        if kind:
            self.removed[kind] += 1
            return
        self.out.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        if self.depth:
            self.depth -= tag not in self.VOID
            return
        self.out.append(f"</{self.names.get(tag, tag)}>")

    def _keep(self, text):
        if not self.depth:
            self.out.append(text)

    def handle_data(self, data):
        self._keep(data)

    def handle_entityref(self, name):
        self._keep(f"&{name};")

    def handle_charref(self, name):
        self._keep(f"&#{name};")

    def handle_comment(self, data):
        self._keep(f"<!--{data}-->")

    def handle_decl(self, decl):
        self._keep(f"<!{decl}>")

    def handle_pi(self, data):
        self._keep(f"<?{data}>")

    def unknown_decl(self, data):
        self._keep(f"<![{data}]>")


HTML_SUBS = (
    (re.compile(r'(data-[\w-]*csrf=")[^"]*(")'), r"\1<csrf>\2"),
    (re.compile(r'(name="csrf"\s+value=")[^"]*(")'), r"\1<csrf>\2"),
    (re.compile(r'(name="csrf-token"\s+content=")[^"]*(")'), r"\1<csrf>\2"),
    (re.compile(r'(nonce=")[^"]*(")'), r"\1<nonce>\2"),
    (re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[+-]\d{2}:\d{2}|Z)?"), "<ts>"),
)


def normalize(html: str) -> tuple[str, dict[str, int]]:
    parser = _Strip()
    parser.feed(html)
    parser.close()
    html = "".join(parser.out)
    for pattern, repl in HTML_SUBS:
        html = pattern.sub(repl, html)
    return html, parser.removed


def page_slug(url: str) -> str:
    return re.sub(r"[^\w.-]+", "_", url.strip("/")) or "index"


HTML_TEXT: dict[str, str] = {}  # slug -> 정규화된 HTML (--out 옆 <stem>-html/에 쓴다)


def build_console(rec: Recorder, assessments: dict[str, Any]):
    from agents.officer_chat import OfficerChat
    from agents.translator import TRANSLATE_MODEL, Translator
    from console.app import ConsoleDeps
    from console.auth import CREDIT_OFFICER, Principal
    from opsmetrics.projection import project
    docs, blobs, consents, proofs, grievances = [], {}, [], [], []
    for i, seller in enumerate(sellers()):
        doc = app_doc(i, seller, assessments.get(seller))
        docs.append(doc)
        case = usd_scenes.case_at(seller)
        cid = doc["consent"]["consent_id"]
        blobs[(f"consent-{cid}", "profile.json")] = jsonable(case.profile)
        blobs[(f"consent-{cid}", "transactions.json")] = jsonable(case.transactions)
        consents.append(consent_doc(seller))
    bakery = next(d for d in docs if d["applicant_id"] == "seller-bakery-20")
    consents.append(consent_doc("seller-bakery-20", "revoked", id="c-bakery-20-old", consent_id="c-bakery-20-old",
                                ended_at="2026-11-23T10:00:00+09:00", deletion_proof_id="c-bakery-20-old",
                                deletion_complete=True))
    proofs.append(dict(proof_doc("seller-bakery-20"), id="c-bakery-20-old", consent_id="c-bakery-20-old"))
    for d in docs:
        if d["status"] == "awaiting_officer":
            continue
        slug = d["applicant_id"].removeprefix("seller-")
        g = {**USD, "id": f"grv-{slug}", "grievance_id": f"grv-{slug}", "application_id": d["id"],
             "applicant_id": d["applicant_id"], "text": "The limit is too low.", "submitted_at": NOW.isoformat(),
             "status": "pending_officer",
             "record": {k: d.get(k) for k in ("status", "policy", "assessment", "officer_decision")},
             "decision_attempts": [], "decision": None, "reply": None, "resolved_at": None}
        if d["status"] == "declined":
            decision = {"outcome": "uphold", "officer_id": "baseline-manager", "reason": "Policy limit applies.",
                        "at": NOW.isoformat()}
            rec.label = f"grievance:{d['id']}"
            g.update(status="resolved_upheld", decision=decision, resolved_at=NOW.isoformat(),
                     reply={**grievance_reply(d, decision, rec), "at": NOW.isoformat()})
        grievances.append(g)
        if len(grievances) >= 4:
            break
    loans, alerts = loan_docs("seller-bakery-20")
    deps = ConsoleDeps(
        store=Apps(docs), raw=Raw(blobs), queue=Queue(), pseudonym_key=KEY,
        demo_principal=Principal(user_id="baseline-officer", name="Baseline Officer",
                                 roles=frozenset({CREDIT_OFFICER})),
        monitoring=Monitoring(loans, alerts), clock=lambda: NOW, privacy=Privacy(consents, proofs, grievances),
        ops=Ops({"usd-baseline": [project(d) for d in docs]}), chat=OfficerChat(rec, LUNA),
        translator=Translator(rec, TRANSLATE_MODEL))
    return deps, docs, grievances, bakery


def capture_html(rec: Recorder, assessments: dict[str, Any]) -> dict[str, Any]:
    from fastapi.testclient import TestClient
    from console.app import CSRF_HEADER, create_app
    from console.auth import csrf_token
    deps, docs, grievances, bakery = build_console(rec, assessments)
    client = TestClient(create_app(deps), follow_redirects=False)
    focus = ["seller-bakery-20", *(s for s, _ in EW_SCENES)]
    urls = ["/", "/loans", "/grievances", "/ops", "/borrower",
            *(f"/applications/{d['id']}" for d in docs),
            *(f"/loans/{i}" for i in ("usd-loan", "usd-track", "usd-journal")),
            *(f"/grievances/{g['application_id']}/{g['id']}" for g in grievances)]
    for seller in focus:
        urls += [f"/borrower/{seller}", *(f"/borrower/{seller}/{p}" for p in
                                          ("plans", "notices", "consents", "grievances"))]
    urls.append("/borrower/seller-bakery-20/consents/c-bakery-20-old/proof")
    pages = {}
    rec.label = "html"
    for url in urls:
        r = client.get(f"{url}?lang=en")
        body, _removed = normalize(r.text)
        slug = page_slug(url)
        HTML_TEXT[slug] = body
        pages[url] = {"status": r.status_code, "sha": sha(body), "length": len(body), "file": f"{slug}.html"}
    assert len(HTML_TEXT) == len(urls), "page slug collision"
    token = csrf_token(hmac.new(KEY, b"console-csrf", hashlib.sha256).digest(), "baseline-officer")
    chats = {}
    for d in (bakery, docs[0]):
        rec.label = f"chat:{d['id']}"
        for q in ("What are the main risks?", "Explain the settlement evidence."):
            r = client.post(f"/applications/{d['id']}/chat?lang=en", headers={CSRF_HEADER: token},
                            json={"question": q, "history": []})
            chats[f"{d['id']}|{q}"] = {"status": r.status_code, "body": r.json()}
    return {"pages": pages, "chat": chats, "docs_sha": sha(docs), "queue_sent": len(deps.queue.sent)}


# --- 실행 ---

def capture_agents_and_html(want: set[str]) -> dict[str, Any]:
    rec = Recorder()
    assessments = run_assessments(rec)
    results: dict[str, Any] = {"assess": assessments}
    if "agents" in want:
        results["ew"] = run_ew(rec)
        results["collections"] = run_collections(rec)
        results["notices"] = run_notices(rec)
    out: dict[str, Any] = {}
    if "html" in want:
        out["html"] = capture_html(rec, assessments)
    if "agents" in want:
        out["agents"] = {"calls": rec.agents, "results": results, "spec_only": spec_only(),
                         "call_counts": {k: len(v["calls"]) for k, v in rec.agents.items()},
                         "responder_errors": sum("responder_error" in c for v in rec.agents.values()
                                                 for c in v["calls"])}
    return out


def capture(keys: list[str]) -> dict[str, Any]:
    simple = {"cases": capture_cases, "policy": capture_policy, "features": capture_features,
              "postloan": capture_postloan}
    out: dict[str, Any] = {k: simple[k]() for k in keys if k in simple}
    want = set(keys) & {"agents", "html"}
    if want:
        out.update(capture_agents_and_html(want))
    return {k: out[k] for k in keys}


def diff(a: Any, b: Any, path: str, out: list[str], limit: int = 40) -> None:
    if len(out) >= limit:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append(f"{path}/{k}: added")
            elif k not in b:
                out.append(f"{path}/{k}: removed")
            else:
                diff(a[k], b[k], f"{path}/{k}", out, limit)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{path}[{i}]", out, limit)
    elif a != b:
        out.append(f"{path}: {json.dumps(a, ensure_ascii=False)[:160]} -> {json.dumps(b, ensure_ascii=False)[:160]}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out")
    p.add_argument("--only", nargs="+", choices=KEYS)
    p.add_argument("--compare")
    args = p.parse_args(argv)
    keys = list(args.only or KEYS)
    data = json.loads(dumps(capture(keys)))
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(dumps(data, indent=1) + "\n", encoding="utf-8")
        if HTML_TEXT:
            html_dir = out.parent / f"{out.stem}-html"
            html_dir.mkdir(exist_ok=True)
            for old in html_dir.glob("*.html"):
                old.unlink()
            for slug, body in HTML_TEXT.items():
                (html_dir / f"{slug}.html").write_text(body, encoding="utf-8", newline="\n")
    if not args.compare:
        return 0
    before = json.loads(Path(args.compare).read_text(encoding="utf-8"))
    failed = False
    for k in keys:
        lines: list[str] = []
        if k not in before:
            lines.append("missing in baseline")
        else:
            diff(before[k], data[k], "", lines)
        print(f"[{k}] {'OK' if not lines else f'{len(lines)} difference(s) (first 40 shown)'}")
        for line in lines:
            print(f"  {line}")
        failed |= bool(lines)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
