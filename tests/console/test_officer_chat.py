import json
from copy import deepcopy

import pytest

from agents.features import ANNUAL_RATE
from console.assessment import assessment_panels
from console.officer_chat import (
    HISTORY_MESSAGES,
    MESSAGE_MAX,
    SETTLEMENT_KEYS,
    SNAPSHOT_MAX_CHARS,
    build_snapshot,
    clean_history,
    validate_question,
    verified_policy,
)
from console.views import detail_view
from policy.engine import evaluate
from policy.rules import rules_for_version
from shared.contracts import USD_V1
from tests.policy.conftest import usd_features


def _view(make_usd_doc, key, **overrides):
    return detail_view(make_usd_doc(**overrides), None, key, restore=False)


def test_snapshot_keeps_whitelisted_sections(make_usd_doc, key):
    snap = build_snapshot(_view(make_usd_doc, key))
    assert set(snap) == {"application", "cashflow", "marketplace", "policy", "agent_opinion", "officer_decision", "truncated"}
    assert snap["application"] == {**USD_V1.model_dump(), "application_id": "app-1", "status": "awaiting_officer",
                                   "requested_amount_cents": 800_000, "requested_tenor_months": 6,
                                   "industry": "cafe"}
    cash = snap["cashflow"]
    assert cash["monthly"] == [{"month": "2026-09", "revenue_cents": 900_000, "operating_out_cents": 600_000,
                                "debt_service_cents": 20_000, "owner_draw_cents": 20_000}]
    assert cash["features"]["dscr"] == 1.8 and cash["features"]["avg_monthly_inflow_cents"] == 900_000
    assert "region" not in cash["features"] and "application_id" not in cash["features"]
    assert cash["signals"] == {"owner_draw_ratio": 0.1, "new_installment_cents": 140_000}
    assert cash["capacity"] == {"new_installment_cents": 140_000, "months": 1, "short_months": [],
                                "assumed_annual_rate": ANNUAL_RATE}
    assert cash["settlement"] == {"available": False}
    assert snap["policy"]["reason_codes"] == [{"code": "R101", "message": "DSCR 충족", "observed": 1.8,
                                               "threshold": 1.25}]
    assert snap["policy"]["max_amount_cents"] == 600_000
    opinion = snap["agent_opinion"]
    assert opinion["recommendation"] == "decline" and opinion["review_passed"] is True
    assert opinion["claims"][1] == {"text": "DSCR 1.8로 정책 기준을 넘는다",
                                    "evidence": {"S:2026-09:index": 1.0, "P:R101:threshold": 1.25}}
    assert "proposed_structure" not in opinion
    assert opinion["claims"][0]["txn_ids"] == make_usd_doc()["assessment"]["claims"][0]["txn_ids"]
    assert snap["officer_decision"] is None and snap["truncated"] is False
    assert snap["marketplace"] == {"available": False, "as_of": None, "platforms": [], "truncated": False}


def _marketplace_source():
    return {**USD_V1.model_dump(), "available": True, "as_of": "2026-09-30", "platforms": [{
        "platform": "coupang", "gross_90d_cents": 123_456, "rating": 4.8, "orders_90d": 81,
        "return_rate_90d": .02, "opened_on": "2021-01-01", "business_name": "Private Store",
        "seller_grade": "Gold", "notes": "private text",
    }], "contact": "private@example.test"}


def test_snapshot_marketplace_is_typed_allowlist(make_usd_doc, key):
    view = _view(make_usd_doc, key)
    source = _marketplace_source()
    view["doc"]["underwriting"]["marketplace"] = source
    original = deepcopy(view["doc"])
    market = build_snapshot(view)["marketplace"]
    row = market["platforms"][0]
    assert market["available"] is True and market["as_of"] == "2026-09-30"
    assert row["gross_90d_cents"] == 123_456 and row["platform"] == "coupang"
    assert row["orders_90d"] == 81 and row["rating"] == 4.8
    assert row["review_count"] is None and row["cancel_rate_90d"] is None
    assert all(value not in str(market) for value in ("Private Store", "private text", "Gold", "private@example"))
    assert view["doc"] == original


def test_snapshot_marketplace_rejects_mismatched_product(make_usd_doc, key):
    view = _view(make_usd_doc, key)
    source = _marketplace_source()
    source["currency"] = "KRW"
    view["doc"]["underwriting"]["marketplace"] = source
    with pytest.raises(ValueError):
        build_snapshot(view)


@pytest.mark.parametrize("field,value", [
    ("gross_90d_cents", True), ("orders_90d", -1), ("return_rate_90d", float("nan")),
    ("cancel_rate_90d", 1.1), ("rating", 5.1), ("opened_on", "yesterday"), ("platform", "Unknown Store"),
])
def test_snapshot_marketplace_rejects_invalid_field_types(make_usd_doc, key, field, value):
    view = _view(make_usd_doc, key)
    source = _marketplace_source()
    source["platforms"][0][field] = value
    view["doc"]["underwriting"]["marketplace"] = source
    with pytest.raises(ValueError):
        build_snapshot(view)


def test_trimmed_platforms_cannot_look_complete(make_usd_doc, key):
    view = _view(make_usd_doc, key)
    source = _marketplace_source()
    source["platforms"] = [dict(source["platforms"][0]) for _ in range(150)]
    view["doc"]["underwriting"]["marketplace"] = source
    snap = build_snapshot(view)
    assert snap["marketplace"]["truncated"] is True and snap["truncated"] is True
    assert len(json.dumps(snap, ensure_ascii=False)) <= 24_000
    assert len(source["platforms"]) == 150


def test_snapshot_capacity_matches_detail_panel(make_usd_doc, key):
    uw = make_usd_doc()["underwriting"]
    uw["signals"] = uw["signals"] | {"new_installment_cents": 950_000}
    view = _view(make_usd_doc, key, underwriting=uw)
    capacity = build_snapshot(view)["cashflow"]["capacity"]
    assert capacity == {"new_installment_cents": 950_000, "months": 1, "short_months": ["2026-09"],
                        "assumed_annual_rate": ANNUAL_RATE}
    assert len(capacity["short_months"]) == assessment_panels(view)["capacity"]["short_months"]


def test_snapshot_settlement_subset(make_usd_doc, key):
    pg = {"available": True, "pg_reconciliation_ratio": 0.82, "pg_top_platform_share": 0.9,
          "pg_take_rate_trend_pp": 1.4, "pg_cash_conversion_days": 6.3, "pg_offset_rate_trend_pp": 0.21,
          "pg_advance_share": 0.125, "pg_advance_suspected_count": 2, "unmatched_count": 3, "settlement_count": 40,
          "period": {"from": "2026-04-01", "to": "2026-09-30"},
          "unmatched": [{"platform": "coupang", "amount_cents": 1}], "platforms": [{"platform": "x", "share": 1}]}
    uw = make_usd_doc()["underwriting"] | {"pg_ledger": pg}
    settlement = build_snapshot(_view(make_usd_doc, key, underwriting=uw))["cashflow"]["settlement"]
    assert settlement == {k: pg[k] for k in SETTLEMENT_KEYS}
    assert "unmatched" not in settlement


def test_snapshot_officer_checks_subset(make_usd_doc, key):
    uw = make_usd_doc()["underwriting"]
    uw["features"] = uw["features"] | {"pg_reconciliation_ratio": 0.82}
    doc = make_usd_doc(underwriting=uw)
    doc["assessment"] = doc["assessment"] | {
        "officer_checks": [{"text": "정산 대사율이 낮다", "metric_ids": ["M:pg_reconciliation_ratio"], "supported": True}]
    }
    opinion = build_snapshot(detail_view(doc, None, key, restore=False))["agent_opinion"]
    assert opinion["officer_checks"] == [{"text": "정산 대사율이 낮다",
                                         "evidence": {"M:pg_reconciliation_ratio": 0.82}, "supported": True}]


def test_snapshot_officer_checks_empty_when_assessment_has_none(make_usd_doc, key):
    opinion = build_snapshot(_view(make_usd_doc, key))["agent_opinion"]
    assert opinion["officer_checks"] == []


def test_fit_trims_officer_checks_last(make_usd_doc, key):
    doc = make_usd_doc()
    doc["assessment"] = doc["assessment"] | {
        "officer_checks": [{"text": f"확인 {i} " + "가" * 900, "metric_ids": ["M:dscr"], "supported": True}
                           for i in range(40)]
    }
    snap = build_snapshot(detail_view(doc, None, key, restore=False))
    assert len(json.dumps(snap, ensure_ascii=False)) <= SNAPSHOT_MAX_CHARS
    assert snap["truncated"] is True and 0 < len(snap["agent_opinion"]["officer_checks"]) < 40


def test_snapshot_excludes_identifiers(make_usd_doc, key):
    officer = {"decision": "approve", "amount_cents": 500_000, "officer_id": "oid-officer",
               "reason": "김대표와 통화함", "conditions": ["빈스카페 매출 확인"], "policy_override": False}
    snap = build_snapshot(_view(make_usd_doc, key, officer_decision=officer))
    text = json.dumps(snap, ensure_ascii=False)
    for secret in ("빈스카페", "김대표", "123-45-67890", "seller-dailylook-01", "oid-officer", "통화함", "급여 이직원"):
        assert secret not in text
    assert snap["officer_decision"] == {"decision": "approve", "amount_cents": 500_000}


def test_archived_chat_context_never_contains_old_claims_or_structure(make_usd_doc, key):
    doc = make_usd_doc()
    a = doc["assessment"]
    a.pop("schema_version")
    a.update(summary="$3,110 offer", proposed_structure={"amount_cents": 311_000})
    snap = build_snapshot(detail_view(doc, None, key, restore=False))
    assert snap["agent_opinion"] == {"state": "legacy"}
    assert "3,110" not in str(snap) and "311000" not in str(snap)


def test_review_stamp_does_not_make_an_explicit_counteroffer_displayable(make_usd_doc, key):
    from agents.pretranslate import extract

    doc = make_usd_doc()
    a = doc["assessment"]
    a["summary"] = "We do not recommend reducing the amount to $3,110."
    a["claims"][0]["text"] = "Alternative amount: $3,110"
    a["officer_checks"] = [{"text": "Recommend approving $3,110", "metric_ids": ["M:dscr"]}]
    v = detail_view(doc, None, key, restore=False)
    assert "3,110" not in str(v) and "3,110" not in str(build_snapshot(v))
    assert "3,110" not in str(extract("applications", doc, "ko"))
    assert a["claims"][1]["text"] in str(v) and "3,110" in a["summary"]


def test_snapshot_trims_claims_from_end_to_cap(make_usd_doc, key):
    doc = make_usd_doc()
    claims = [{"text": f"주장 {i} " + "가" * 900, "metric_ids": ["M:dscr"], "txn_ids": []} for i in range(40)]
    doc["assessment"] = doc["assessment"] | {"claims": claims}
    snap = build_snapshot(detail_view(doc, None, key, restore=False))
    assert len(json.dumps(snap, ensure_ascii=False)) <= SNAPSHOT_MAX_CHARS
    assert snap["truncated"] is True
    kept = snap["agent_opinion"]["claims"]
    assert 0 < len(kept) < 40 and kept[0]["text"].startswith("주장 0 ")


def test_validate_question():
    assert validate_question("  왜 회부?  ") == "왜 회부?"
    assert validate_question("가" * 500) == "가" * 500
    for bad in ("", "   ", "가" * 501, None, 3, ["q"]):
        assert validate_question(bad) is None


def test_clean_history_keeps_recent_valid_messages():
    raw = [{"role": "user" if i % 2 == 0 else "assistant", "text": f"{i}" + "나" * 3000} for i in range(20)]
    raw += [{"role": "system", "text": "x"}, {"role": "user"}, "bad", {"role": "user", "text": "   "}]
    history = clean_history(raw)
    assert len(history) == HISTORY_MESSAGES
    assert history[0]["text"].startswith("8") and all(len(m["text"]) == MESSAGE_MAX for m in history)
    assert {m["role"] for m in history} == {"user", "assistant"}
    assert clean_history("nope") == [] and clean_history(None) == []


def _decided_doc(make_usd_doc, version="usd-v1", **kw):
    """정책 엔진으로 판정한 USD 특성·판정을 담은 신청 문서."""
    f = usd_features(application_id="app-1", **kw)
    doc = make_usd_doc(requested_amount_cents=f.requested_amount_cents, received_at="2026-11-09T09:00:00+09:00")
    doc["underwriting"]["features"] = f.model_dump(mode="json")
    doc["policy"] = evaluate(f, rules_for_version(version)).model_dump(mode="json")
    return doc


def _policy_of(doc, key):
    return build_snapshot(detail_view(doc, None, key, restore=False))["policy"]


def test_snapshot_policy_rules_and_trace(make_usd_doc, key):
    p = _policy_of(_decided_doc(make_usd_doc, business_age_months=11), key)
    assert p["decision"] == "refer"
    assert p["rules"]["version"] == "usd-v1" and p["rules"]["product"]["limit_unit_cents"] == 10_000
    assert p["rules"]["product"]["inflow_multiplier"] == 1.5
    assert p["rules"]["refers"][0] == {"code": "R102", "message": "High revenue volatility",
                                       "field": "revenue_volatility", "op": "gt", "threshold": 0.5}
    assert p["rules"]["rate_bands"] == [{"band": "A", "min_dscr": 2.0}, {"band": "B", "min_dscr": 1.5},
                                        {"band": "C", "min_dscr": 1.2}, {"band": "D", "min_dscr": 1.0}]
    assert p["trace_note"] is None
    trace = p["trace"]
    assert {c["code"] for c in trace["checks"] if c["result"] == "hit"} == {"R104"}
    assert next(c for c in trace["checks"] if c["code"] == "R102") == {
        "code": "R102", "message": "High revenue volatility", "kind": "refer", "field": "revenue_volatility",
        "op": "gt", "observed": 0.1, "threshold": 0.5, "result": "pass"}
    assert trace["band"]["band"] == p["rate_band"] == "A"
    assert trace["band"]["bands"] == p["rules"]["rate_bands"]
    assert trace["limit"]["limit_cents"] == p["max_amount_cents"] == 500_000
    assert set(trace) == {"checks", "limit", "band", "substitutions"}
    assert not any(s["applied"] for s in trace["substitutions"])


def test_snapshot_policy_degrades_when_rules_store_is_unavailable(make_usd_doc, key, monkeypatch):
    from policy.store import RuleStore, RulesUnavailable

    doc = _decided_doc(make_usd_doc)

    def down(self, version):
        raise RulesUnavailable("down")

    monkeypatch.setattr(RuleStore, "for_version", down)
    p = _policy_of(doc, key)
    assert p["decision"] == doc["policy"]["decision"]
    assert p["rules"] is None and p["trace"] is None
    assert p["trace_note"] == "The stored evidence could not verify this policy trace."


def test_snapshot_trace_null_on_mismatch(make_usd_doc, key):
    doc = _decided_doc(make_usd_doc)
    doc["policy"]["max_amount_cents"] -= 10_000
    p = _policy_of(doc, key)
    assert p["rules"] is not None and p["trace"] is None and p["trace_note"] == "The stored evidence could not verify this policy trace."


def test_snapshot_capacity_states_assumed_rate(make_usd_doc, key):
    assert build_snapshot(_view(make_usd_doc, key))["cashflow"]["capacity"]["assumed_annual_rate"] == ANNUAL_RATE


def test_fit_never_trims_policy(make_usd_doc, key):
    doc = _decided_doc(make_usd_doc)
    full = _policy_of(doc, key)
    claims = [{"text": f"주장 {i} " + "가" * 900, "metric_ids": ["M:dscr"], "txn_ids": []} for i in range(40)]
    doc["assessment"] = doc["assessment"] | {"claims": claims}
    snap = build_snapshot(detail_view(doc, None, key, restore=False))
    assert snap["truncated"] is True and snap["policy"] == full and full["trace"] is not None


def test_usd_v2_decision_is_verified_with_its_own_rules_and_substitution_trace():
    f = usd_features(cash_buffer_days=6.0, pg_reconciliation_ratio=1.0, pg_cash_conversion_days=6.0,
                     pg_top_platform_share=0.6, mkt_tenure_months=30)
    policy = evaluate(f, rules_for_version("usd-v2")).model_dump(mode="json")
    doc = USD_V1.model_dump() | {"requested_amount_cents": f.requested_amount_cents}
    p = verified_policy(doc, policy, f.model_dump(mode="json"))
    assert p is not None and p["rules_version"] == "usd-v2" and p["trace_note"] is None
    assert p["rules"]["version"] == "usd-v2" and p["trace"] is not None
    assert [s["code"] for s in p["trace"]["substitutions"] if s["applied"]] == ["S003"]
