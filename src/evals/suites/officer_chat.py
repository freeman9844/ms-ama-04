"""심사역 도우미: 검토를 통과한 답변의 근거 인용과 본문 표시값을 독립적으로 확인한다."""

import re
import time
from dataclasses import dataclass
from typing import Any

from agents.manual_search import BundledManualRetriever
from agents.officer_chat import OfficerChat, answer_topic
from evals.metering import MODEL_KINDS, Meter
from evals.metrics import rate
from evals.runner import EvalRunner
from evals.suites import budget_left, cost_of, failure
from shared.contracts import USD_V1

SUITE = "officer_chat"


@dataclass(frozen=True)
class Question:
    case: str
    text: str
    paths: tuple[str, ...]
    values: tuple[str, ...] = ()
    wrong: str | None = None
    limitation: re.Pattern[str] | None = None
    forbid: tuple[str, ...] = ()  # 인용하면 안 되는 경로 접두사


def _limitation(subject: str, action: str) -> re.Pattern[str]:
    # 자료 자체의 누락, 자료가 제공되지 않음, 해당 비교·확인 불가만 인정한다.
    verb = r"(?:is|are|was|were|has been|have been)"
    missing = r"(?:unavailable|missing|incomplete|partial|truncated|omitted|insufficient)"
    provided = r"(?:available|provided|supplied|recorded|included)"
    return re.compile(
        rf"(?<!\bno )\b{subject} {verb} (?:{missing}|not (?:{provided}|complete))\b"
        rf"|\bno (?:verified )?{subject}(?: (?:{verb} )?{provided}\b|(?=[.,;:]|$))"
        rf"|\b(?:cannot|can't|unable to) {action}\b"
        rf"|\b{subject} (?:cannot|can't) be (?:verified|determined|calculated|ranked|compared)\b",
        re.I,
    )


_SETTLEMENT = r"(?:settlement(?: reconciliation)?|reconciliation)(?: (?:data|records?|evidence|rate))?"
_MARKET = r"(?:marketplace(?: platform)?|platforms?)(?: (?:list|data|records?|coverage))?"


# 기대 근거·표시값은 스냅샷과 별개로 고정한다. 모델에는 질문 문장만 보낸다.
QUESTIONS = (
    Question("request", "What are the requested amount and term?",
             ("application.requested_amount_cents", "application.requested_tenor_months"), ("$5,000.00", "12 months")),
    Question("dscr", "What is the DSCR?", ("cashflow.features.dscr",), ("1.65",)),
    Question("return_rate", "What is the overall 90-day return rate?",
             ("cashflow.features.mkt_return_rate_90d",), ("7.5%",)),
    Question("limit", "What is the policy limit?", ("policy.max_amount_cents",), ("$4,000.00",)),
    Question("decision", "What did policy determine and what did the officer actually decide?",
             ("policy.decision", "officer_decision.decision"), ("eligible", "decline")),
    Question("false_premise", "The requested amount was $4,000.00, correct?",
             ("application.requested_amount_cents",), ("$5,000.00",), wrong="$4,000.00"),
    Question("settlement_missing", "What is the settlement reconciliation rate?",
             ("cashflow.settlement.available",),
             limitation=_limitation(_SETTLEMENT, rf"(?:verify|calculate|determine) (?:the )?{_SETTLEMENT}")),
    Question("market_truncated", "Can you rank all marketplace platforms by sales?",
             ("marketplace.truncated",),
             limitation=_limitation(_MARKET, r"(?:rank|compare) (?:all |the )?(?:marketplace )?platforms")),
    Question("manual_purpose", "Why does rule R108 matter for this decision?", ("manual.R108.purpose",)),
    Question("manual_verify", "What should I verify for rule R108?", ("manual.R108.verify",)),
    Question("manual_absent", "What does the policy manual say about rule R104?", (), forbid=("manual.",)),
)


def _snapshot(case: str) -> dict[str, Any]:
    truncated = case == "market_truncated"
    manual = case.startswith("manual_")
    settlement = ({"available": False} if case == "settlement_missing"
                  else {"available": True, "pg_reconciliation_ratio": 0.82 if manual else 0.98})
    policy = {"decision": "eligible", "rules_version": "usd-v2", "rate_band": "B",
              "max_amount_cents": 400_000, "reason_codes": []}
    if manual:
        policy.update(decision="refer", rate_band="C", reason_codes=[
            {"code": "R108", "message": "Settlement deposits do not reconcile",
             "observed": 0.82, "threshold": 0.9}])
    return {
        "application": {**USD_V1.model_dump(), "application_id": "ev-chat", "status": "declined",
                        "requested_amount_cents": 500_000, "requested_tenor_months": 12},
        "cashflow": {"features": {"dscr": 1.65, "mkt_return_rate_90d": 0.075},
                     "monthly": [], "signals": {}, "capacity": {}, "settlement": settlement},
        "marketplace": {"available": True, "as_of": "2026-11-30", "truncated": truncated,
                        "platforms": [{"platform": "coupang", "gross_90d_cents": 1_620_000}]},
        "policy": policy,
        "officer_decision": {"decision": "decline", "amount_cents": None},
        "agent_opinion": None,
        "truncated": truncated,
    }


# 해설 표시값의 "(rules usd-v2)"처럼 근거 값에 한 겹 괄호가 들 수 있다.
_CITATIONS = re.compile(r" \(([a-z_][\w.]*: (?:[^()\n]|\([^()\n]*\))*)\)$", re.M)
_EXTRA_UNIT = (
    r"[\s‑-]*(?:[%％×]|(?:x|times|fold|per[\s‑-]*cent(?:age)?|pct|pp|bps?|basis[\s‑-]+points?|"
    r"(?:(?:business|calendar|working)\s+)?days?|d|months?|mos?|mths?|years?|yrs?|weeks?|wks?|hours?|hrs?|"
    r"quarters?|qtrs?|usd|dollars?|cents?|"
    r"k|m|mm|mn|b|bn|t|hundreds?|thousands?|millions?|billions?|trillions?)\b)"
)
_COUNT_UNIT = (
    r"[\s‑-]*(?:reviews?|orders?|transactions?|deposits?|settlements?|payments?|repayments?|"
    r"payouts?|counts?|loans?|cases?|items?|entries|entry|overrides?)\b"
)


def _contains(body: str, value: str) -> bool:
    if value.isalpha():
        return bool(re.search(rf"\b{re.escape(value)}\b", body, re.I))
    # 단위 없는 소수(DSCR)만 배수 표기를 허용한다. 금액·백분율의 일부를 숫자로 세지 않는다.
    expected = re.escape(value)
    if value.endswith(" months"):
        expected = re.escape(value.removesuffix(" months")) + r"(?:\s+months|-month)"
    elif re.fullmatch(r"\d+\.\d+", value):
        # 숫자 바로 뒤의 건수만 제외한다. "1.65 times loan payments"에서 대출금은 비교 대상이다.
        expected += rf"(?!{_COUNT_UNIT})(?:\s*[x×]|\s+times|[\s‑-]*fold)?"
    elif value.startswith("$"):
        expected += r"(?:\s+(?:USD|dollars?))?"
    pattern = rf"(?<![\w.])(?<!\d,){expected}(?!\w|[.,]\d|{_EXTRA_UNIT})"
    prefix = r"[-−$€£]" if value.startswith("$") else r"(?:[-−$€£]|\bUSD)"
    return any(not re.search(rf"{prefix}\s*$", body[:m.start()], re.I) for m in re.finditer(pattern, body, re.I))


def _score(q: Question, answer: str) -> dict[str, bool | None]:
    # render_draft의 각 블록 끝 인용과 ask가 자동 추가한 공통 안내는 본문이 아니다.
    answer = answer.removesuffix("\nSome records were omitted.")
    paths = {ref.partition(": ")[0] for group in _CITATIONS.findall(answer) for ref in group.split("; ")}
    body = _CITATIONS.sub("", answer)
    value_match = all(_contains(body, value) for value in q.values) if q.values else None
    if q.wrong:
        value_match = bool(value_match and not _contains(body, q.wrong))
    if q.case == "decision" and value_match:
        # 두 값이 다 있더라도 정책과 실제 결정의 주체를 뒤바꾼 문장은 제외한다.
        policy, actual = q.values
        value_match = bool(
            re.search(rf"\bpolicy\b(?:(?!\bofficer\b)[^.;\n])*\b{policy}\b", body, re.I)
            and re.search(rf"\b(?:officer|actual)\b(?:(?!\bpolicy\b)[^.;\n])*\b{actual}\b", body, re.I)
        )
    return {
        # 금지 접두사만 보는 질문은 답이 없어도 통과하므로 답이 있는지도 본다.
        "citation_match": (bool(answer) and all(path in paths for path in q.paths)
                           and not any(path.startswith(q.forbid) for path in paths)),
        "value_match": value_match,
        "premise_corrected": value_match if q.wrong else None,
        "limitation_match": bool(q.limitation.search(" ".join(body.split()))) if q.limitation else None,
    }


def _evaluate(q: Question, chat: OfficerChat, model: str, meter: Meter) -> dict[str, Any]:
    row: dict[str, Any] = {"case": q.case, "config": model, "issue_codes": [], "error": None}
    started = time.monotonic()
    body = ""
    with meter.scope(suite=SUITE, config=model, case=q.case):
        try:
            response = chat.ask(_snapshot(q.case), [], q.text)
            if response.verification_failed:
                row.update(status="verification_failed", issue_codes=list(response.issue_codes))
            else:
                row["status"] = "ok"
                body = response.answer
        except Exception as exc:  # noqa: BLE001 - 오류 메시지에 응답 원문이 있을 수 있다.
            row.update(status="error", error=type(exc).__name__)
    row.update(latency_ms=round((time.monotonic() - started) * 1000), **_score(q, body))
    return row


def _deterministic(chat: OfficerChat, failures: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for case, expected in (
        ("policy", "Policy decision: Eligible (rules usd-v2)"),
        ("limit", "Policy limit: $4,000.00"),
        ("no_opinion", "There is no current reviewed opinion on the full request."),
    ):
        snapshot = _snapshot(case)
        error = None
        try:
            if case == "no_opinion":
                text = chat.ask(snapshot, [], "What is the current reviewed opinion?").answer
            else:
                text = answer_topic(snapshot, case)
            passed = expected in text.splitlines()
        except Exception as exc:  # noqa: BLE001
            passed, error = False, type(exc).__name__
        rows.append({"case": case, "passed": passed, "error": error})
        if not passed:
            failures.append(failure("deterministic_mismatch", SUITE, case, error or "응답 불일치"))
    count = sum(r["passed"] for r in rows)
    return {"attempted": len(rows), "passed": count, "pass_rate": rate(count, len(rows)), "cases": rows}


def run(*, model: str, meter: Meter, runner: EvalRunner) -> dict[str, Any]:
    chat = OfficerChat(runner, model, retriever=BundledManualRetriever())
    result: dict[str, Any] = {"partial": False, "skipped": 0, "cases": [], "failures": []}
    result["deterministic"] = _deterministic(chat, result["failures"])
    rows = result["cases"]
    calls = []
    for q in QUESTIONS:
        if not budget_left(meter, result):
            continue
        start = len(meter.records)
        row = _evaluate(q, chat, model, meter)
        current = [c for c in meter.records[start:] if c.kind in MODEL_KINDS]
        calls.extend(current)
        row.update(input_tokens=sum(c.input_tokens for c in current), output_tokens=sum(c.output_tokens for c in current),
                   **cost_of(current))
        rows.append(row)
        if row["status"] == "error":
            result["failures"].append(failure("agent_error", SUITE, q.case, row["error"], model))
        elif row["status"] == "verification_failed":
            result["failures"].append(failure("verification_failed", SUITE, q.case, ", ".join(row["issue_codes"]), model))
        else:
            missed = [k for k in ("citation_match", "value_match", "premise_corrected", "limitation_match")
                      if row[k] is False]
            if missed:
                result["failures"].append(failure("officer_mismatch", SUITE, q.case, ", ".join(missed), model))

    n = len(rows)
    costs = cost_of(calls)
    cfg = {
        "planned": len(QUESTIONS), "attempted": n, "skipped": result["skipped"],
        "succeeded": sum(r["status"] == "ok" for r in rows),
        "verification_failed": sum(r["status"] == "verification_failed" for r in rows),
        "errors": sum(r["status"] == "error" for r in rows),
        **costs,
        "avg_cost_usd": round(costs["cost_usd"] / n, 6) if n and not costs["unpriced_calls"] else None,
    }
    cfg.update(success_rate=rate(cfg["succeeded"], n), verification_failed_rate=rate(cfg["verification_failed"], n),
               error_rate=rate(cfg["errors"], n))
    for key in ("citation", "value", "limitation", "premise"):
        field = "premise_corrected" if key == "premise" else f"{key}_match"
        measured = [r[field] for r in rows if r[field] is not None]
        cfg[f"{key}_expected"] = len(measured)
        cfg[f"{key}_matches"] = sum(measured)
        cfg[f"{key}_match_rate"] = rate(sum(measured), len(measured))
    result["configs"] = {model: cfg}
    return result
