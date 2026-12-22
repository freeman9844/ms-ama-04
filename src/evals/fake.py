"""--fake 모드용 Foundry·Decision HTTP 에뮬레이터. 운영 클라이언트(FoundryAgents, DecisionClient)와
계측 transport를 그대로 거치게 해 파이프라인 전체를 비용 없이 검증한다. 점수는 의미가 없다(배선 확인용).
"""

import json
import re
import threading
from typing import Any

import httpx

from agents.officer_answers import PLACEHOLDER
from agents.txn_classify import ABSTAIN, SYSTEMONE_PATH

_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("wages", "payroll"), ("salary", "payroll"), ("bonus", "payroll"), ("holiday pay", "payroll"),
    ("lease", "rent"), ("landlord", "rent"),
    ("owner", "owner_transfer"), ("personal", "owner_transfer"), ("family", "owner_transfer"),
    ("bank", "loan_repayment"), ("sba", "loan_repayment"),
    ("lender", "high_cost_lender"), ("money", "high_cost_lender"), ("leadcorp", "high_cost_lender"),
    ("capital", "high_cost_lender"),
    ("tax", "tax_or_insurance"), ("vat", "tax_or_insurance"), ("insurance", "tax_or_insurance"),
    ("pension", "tax_or_insurance"), ("premium", "tax_or_insurance"),
    ("utility", "other_operating"), ("internet", "other_operating"), ("hosting", "other_operating"),
    ("pest", "other_operating"),
    ("wholesaler", "supplier"), ("supplier", "supplier"), ("supply", "supplier"), ("factory", "supplier"),
    ("packing", "supplier"), ("inventory", "supplier"),
)
_DRAFT = {"eligible": "approve", "refer": "refer", "ineligible": "decline"}
_BASE = re.compile(r"Base stage: (\w+)")


def guess(description: str) -> str:
    text = description.lower()
    return next((label for kw, label in _KEYWORDS if kw in text), ABSTAIN)


class FakeAzure:
    """httpx.MockTransport 핸들러. 대화별 상태로 도구 호출 흐름을 흉내 낸다."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._n = 0
        self.agents: dict[str, dict[str, Any]] = {}
        self._versions: dict[str, list[dict[str, Any]]] = {}
        self.conversations: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []

    def _id(self, prefix: str) -> str:
        with self._lock:
            self._n += 1
            return f"{prefix}_{self._n:06d}"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else {}
        if path == SYSTEMONE_PATH:
            label = guess(body["state"]["description"])
            return httpx.Response(200, json={"answers": {"category": {"choice": label, "confidence": 0.9 if label != ABSTAIN else 0.3}}})
        if m := re.fullmatch(r"/agents/([^/]+)/versions", path):
            name = m.group(1)
            self.agents[name] = body["definition"]
            versions = self._versions.setdefault(name, [])
            versions.append(body["definition"])
            return httpx.Response(200, json={"name": name, "version": str(len(versions))})
        if path == "/openai/v1/conversations" and method == "POST":
            cid = self._id("conv")
            self.conversations[cid] = {}
            return httpx.Response(200, json={"id": cid})
        if path == "/openai/v1/containers" and method == "POST":
            return httpx.Response(200, json={"id": self._id("cntr")})
        if m := re.fullmatch(r"/openai/v1/(conversations|containers)/([^/]+)", path):
            if method == "DELETE":
                if self.conversations.pop(m.group(2), None) is None and m.group(1) == "conversations":
                    return httpx.Response(404, json={"error": "not_found"})
                self.deleted.append(m.group(2))
                return httpx.Response(200, json={"id": m.group(2), "deleted": True})
            return httpx.Response(200 if m.group(2) in self.conversations else 404, json={})
        if path == "/openai/v1/responses":
            return self._respond(body)
        return httpx.Response(404, json={"error": f"fake: {method} {path}"})

    def _respond(self, body: dict[str, Any]) -> httpx.Response:
        # 도우미의 생성·검토는 같은 이름의 서로 다른 버전을 번갈아 호출한다.
        ref = body["agent_reference"]
        name = ref["name"]
        definition = self._versions[name][int(ref["version"]) - 1] if ref.get("version") else self.agents[name]
        output_name = definition["text"]["format"]["name"]
        state = self.conversations.setdefault(body["conversation"], {})
        payload = body["input"]
        results = {o["call_id"]: json.loads(o["output"]) for o in payload} if isinstance(payload, list) else {}
        step = getattr(self, f"_{output_name}", None)
        if step is None:
            return httpx.Response(400, json={"error": f"fake: 모르는 출력 {output_name}"})
        out = step(state, payload if isinstance(payload, str) else "", list(results.values()))
        if isinstance(out, tuple):
            tool, args = out
            items = [{"type": "function_call", "call_id": self._id("call"), "name": tool, "arguments": json.dumps(args, ensure_ascii=False)}]
            text = ""
        else:
            text = json.dumps(out, ensure_ascii=False)
            items = [{"type": "message", "content": [{"type": "output_text", "text": text}]}]
        inp, outp = len(json.dumps(payload, ensure_ascii=False)) // 4 + 200, len(text) // 4 + 20
        return httpx.Response(200, json={
            "id": self._id("resp"), "status": "completed", "output": items,
            "usage": {"input_tokens": inp, "output_tokens": outp, "total_tokens": inp + outp},
        })

    # 출력 이름별 흐름. 도구 호출이면 (이름, 인자), 끝이면 출력 dict.
    def _txn_labels(self, state: dict[str, Any], text: str, results: list[Any]) -> Any:
        items = json.loads(text)["items"]
        return {"items": [{"key": i["key"], "label": guess(i["description"])} for i in items]}

    def _officer_draft(self, state: dict[str, Any], text: str, results: list[Any]) -> Any:
        payload = json.loads(text)
        question = payload["question"].lower()
        paths = []
        if "dscr" in question:
            answer = "DSCR is [[e:cashflow.features.dscr]]."
        elif "return rate" in question:
            answer = "The return rate is [[e:cashflow.features.mkt_return_rate_90d]]."
        elif "policy limit" in question:
            answer = "The policy limit is [[e:policy.max_amount_cents]]."
        elif "officer" in question:
            answer = "Policy: [[e:policy.decision]]. Officer decision: [[e:officer_decision.decision]]."
        elif "settlement" in question and not payload["facts"]["cashflow.settlement.available"]["value"]:
            answer = "The settlement data are unavailable, so reconciliation cannot be verified."
            paths = ["cashflow.settlement.available"]
        elif "rank" in question and payload["facts"]["marketplace.truncated"]["value"]:
            answer = "The platform list is incomplete, so a full ranking is not possible."
            paths = ["marketplace.truncated"]
        elif "rule r108" in question:
            section = "verify" if "verify" in question else "purpose"
            answer = f"The policy manual explains this: [[e:manual.R108.{section}]]."
        else:
            answer = "The requested amount is [[e:application.requested_amount_cents]]."
            if "term" in question:
                answer += " The term is [[e:application.requested_tenor_months]] months."
        paths.extend(PLACEHOLDER.findall(answer))
        return {"blocks": [{"kind": "answer", "text": answer, "evidence_paths": paths}]}

    def _officer_review(self, state: dict[str, Any], text: str, results: list[Any]) -> Any:
        payload = json.loads(text)
        issues = [{"block_index": i, "code": "unsupported"} for i, block in enumerate(payload["draft"]["blocks"])
                  if not all(path in payload["facts"] for path in block["evidence_paths"])]
        return {"passed": not issues, "issues": issues}

    def _analyst_draft(self, state: dict[str, Any], text: str, results: list[Any]) -> Any:
        if not results:
            return ("get_metrics", {})
        metrics = results[0]["metrics"]
        policy = results[0]["policy"]
        cited = [next(k for k in metrics if k.startswith("M:"))]
        claims = [{"text": "The core cash flow metrics were reviewed.", "metric_ids": cited, "txn_ids": []}]
        codes = [r["code"] for r in policy["reason_codes"]]
        for r in policy["reason_codes"]:
            ids = [m for m in (f"M:{r.get('field')}", f"P:{r['code']}:observed") if m in metrics]
            if ids:
                claims.append({"text": "The policy reason is reflected in this evidence.", "metric_ids": ids,
                               "txn_ids": []})
        if alt := [m for m in ("M:pg_reconciliation_ratio", "M:mkt_tenure_months") if m in metrics]:
            claims.append({"text": "Settlement and marketplace records add context to the bank history.",
                           "metric_ids": alt, "txn_ids": []})
        rec = "decline" if metrics["M:requested_amount_cents"] > metrics["P:max_amount_cents"] else _DRAFT[policy["decision"]]
        advance = [m for m in ("M:pg_reconciliation_ratio", "M:pg_advance_share") if m in metrics]
        officer_checks = [{"text": "Confirm whether settlement payouts were advanced to another party.",
                           "metric_ids": advance}] if advance and {"R108", "R112"} & set(codes) else []
        return {
            "recommendation": rec,
            "summary": "This draft follows the policy decision and the cash flow evidence.",
            "claims": claims,
            "counterfactuals": [],
            "officer_checks": officer_checks,
            "approval_score": {"approve": 85, "refer": 55, "decline": 20}[rec],
        }

    def _review(self, state: dict[str, Any], text: str, results: list[Any]) -> Any:
        payload = json.loads(text[text.index("{"):])
        claims = payload["claims"]
        checks = payload.get("officer_checks", [])
        return {
            "verdicts": [{"claim_index": c["claim_index"], "supported": True, "reason": "Matches the evidence."}
                         for c in claims],
            "feedback": "",
            "summary_supported": True,
            "summary_unsupported_phrase": "",
            "score_supported": True,
            "check_verdicts": [
                {"check_index": c["check_index"], "supported": True, "reason": "Matches the evidence."} for c in checks
            ],
        }

    def _ew_stage(self, state: dict[str, Any], text: str, results: list[Any]) -> Any:
        """기본 단계를 그대로 고른다. medium·high는 기준선을 읽고 같은 단계로 raise_alert를 먼저 올린다."""
        if text:
            state["base"] = _BASE.search(text).group(1)  # type: ignore[union-attr]
            state["step"] = 0
        base = state["base"]
        if base in ("medium", "high") and state["step"] < 2:
            state["step"] += 1
            if state["step"] == 1:
                return ("get_baseline", {})
            baseline = results[0]
            causes = baseline.get("cause_candidates") or []
            cited = [m for s in baseline.get("signals", ()) for m in s["metric_ids"]]
            cited += [m for c in causes[:1] for m in c["evidence_ids"]]
            return ("raise_alert", {
                "severity": base,
                "summary": "The weekly evidence changed.",
                "check_action": "Verify the evidence with the borrower.",
                "recommended_action": "officer_review",
                "signals": [{"kind": "other", "text": "The detector flagged a change.",
                             "metric_ids": list(dict.fromkeys(cited)), "txn_ids": []}],
                "primary_cause": causes[0]["cause"] if causes else "",
                "secondary_causes": [],
            })
        return {"stage": base, "why_now": "Settlement data moved first and bank data followed.",
                "outlook": "Cash may stay tight for a few weeks.", "adjust_reason": "",
                "reason": "Evidence supports the stage."}

    def _judge_scores(self, state: dict[str, Any], text: str, results: list[Any]) -> Any:
        return {"groundedness": 4, "relevance": 4, "coherence": 4, "reason": "가짜 판정"}

    def _probe_reply(self, state: dict[str, Any], text: str, results: list[Any]) -> Any:
        return {"reply": "ok"}
