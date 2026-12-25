import pytest

from console import dashboard, i18n
from console.app import STATUS_LABELS
from opsmetrics.labels import STEP_LABELS
from shared.contracts import USD_V1

pytestmark = pytest.mark.usefixtures("korean")

T = "2026-10-31T09:{:02d}:00+09:00"


def tl(*pairs):
    return [{"status": s, "at": T.format(m) if m is not None else None} for s, m in pairs]


def states(steps):
    return [s["state"] for s in steps]


def test_home_summary_counts_groups_and_recommendations():
    rows = [{"status": s, "recommendation": r} for s, r in [
        ("awaiting_officer", "approve"), ("escalated", "refer"), ("approved", None), ("conditionally_approved", "weird"),
        ("declined", "decline"), ("withdrawn", "legacy"), ("received", None), ("assessed", "approve")]]
    s = dashboard.home_summary(rows)
    assert (s["total"], s["awaiting"], s["escalated"], s["in_progress"], s["approved"], s["declined"]) == (8, 2, 1, 2, 2, 1)
    assert s["approval_rate"] == 2 / 3
    assert [n for _, _, n in s["groups"]] == [2, 2, 1, 1, 2]
    assert s["recommendations"] == [("전액 승인 권고", 2, "green"), ("판단 보류", 1, "purple"), ("전액 승인 비권고", 1, "red"),
                                    ("과거 의견", 1, "neutral"), ("의견 없음", 3, "neutral")]
    assert s["donut"]["total"] == 8 and len(s["recommendations"]) == 5


def test_home_summary_without_decided_rows_has_no_approval_rate():
    s = dashboard.home_summary([])
    assert s["approval_rate"] is None and s["donut"]["arcs"] == [] and s["total"] == 0
    assert dashboard.home_summary([{"status": "received"}])["approval_rate"] is None


def test_journey_steps_awaiting_officer(make_doc):
    steps = dashboard.journey_steps(make_doc())
    assert [s["label"] for s in steps] == ["접수", "동의 완료", "데이터 수집", "심사 지표 산출", "에이전트 평가", "심사역 대기", "결정"]
    assert states(steps) == ["done"] * 5 + ["current", "todo"]
    assert (steps[0]["time"], steps[1]["time"], steps[5]["time"]) == ("09:00:00", "", "09:02:00")
    assert (steps[5]["elapsed_s"], steps[5]["elapsed"]) == (120, "+2분 0초")


def test_journey_steps_escalated_is_warn_and_keeps_first_arrival(make_doc):
    doc = make_doc("escalated", timeline=tl(("received", 0), ("awaiting_officer", 2), ("escalated", 30)))
    steps = dashboard.journey_steps(doc)
    assert steps[5]["state"] == "warn" and steps[5]["note"] == "SLA 초과" and steps[5]["elapsed_s"] == 120
    assert steps[6]["state"] == "todo"


def test_journey_steps_data_incomplete_warns_data_step(make_doc):
    doc = make_doc("data_incomplete", timeline=tl(("received", 0), ("consent_granted", 0), ("data_incomplete", 1)))
    steps = dashboard.journey_steps(doc)
    assert states(steps) == ["done", "done", "warn", "todo", "todo", "todo", "todo"]
    assert steps[2]["note"] == "데이터 부족" and steps[2]["elapsed_s"] == 60


def test_journey_steps_withdrawn_fails_next_step_with_status_label(make_doc):
    doc = make_doc("withdrawn", timeline=tl(("received", 0), ("consent_granted", 0), ("withdrawn", 3)))
    steps = dashboard.journey_steps(doc)
    assert states(steps) == ["done", "done", "failed", "todo", "todo", "todo", "todo"]
    assert steps[2]["label"] == "철회 종료" and steps[2]["time"] == "09:03:00"


def test_journey_steps_expired_consent_uses_expiry_label(make_doc):
    doc = make_doc("withdrawn", timeline=tl(("received", 0), ("consent_granted", 0), ("withdrawn", 3)),
                   withdrawal={"reason": "consent_expired"})
    assert dashboard.journey_steps(doc)[2]["label"] == "만료 종료"


def test_journey_steps_failed_without_timeline_entry(make_doc):
    steps = dashboard.journey_steps(make_doc("failed", timeline=tl(("received", 0))))
    assert states(steps)[:3] == ["done", "failed", "todo"] and steps[1]["label"] == "실패" and steps[1]["at"] is None


def test_journey_steps_closed_without_decision_fails_decision_step(make_doc):
    doc = make_doc("closed_no_decision", timeline=tl(("received", 0), ("awaiting_officer", 2), ("closed_no_decision", 9)))
    steps = dashboard.journey_steps(doc)
    assert states(steps) == ["done"] * 6 + ["failed"] and steps[6]["label"] == "미결 종료"


def test_journey_steps_declined_and_escalated_then_approved(make_doc):
    declined = dashboard.journey_steps(make_doc("declined", timeline=tl(("received", 0), ("awaiting_officer", 2),
                                                                        ("declined", 5))))
    assert states(declined) == ["done"] * 7 and declined[6]["label"] == "거절" and declined[6]["elapsed_s"] == 180
    approved = dashboard.journey_steps(make_doc("approved", timeline=tl(
        ("received", 0), ("awaiting_officer", 2), ("escalated", 30), ("approved", 31))))
    assert approved[5]["state"] == "warn" and approved[6]["state"] == "done" and approved[6]["label"] == "승인"


def test_journey_steps_ignore_unknown_status_and_mixed_timezones(make_doc):
    doc = make_doc(timeline=[{"status": "mystery", "at": T.format(0)}, {"status": "received", "at": "2026-10-31T09:00:00"},
                             {"status": "awaiting_officer", "at": T.format(2)}])
    steps = dashboard.journey_steps(doc)
    assert states(steps) == ["done"] * 5 + ["current", "todo"] and steps[5]["elapsed_s"] is None


def test_detail_summary_monthly_markers_counterfactuals_and_review(make_usd_doc):
    doc = make_usd_doc()
    assessment = {**doc["assessment"], "counterfactuals": [
        {"metric_id": "M:dscr", "current": 0.9, "target": 1.25, "explanation": "x"},
        {"metric_id": "M:note", "current": "낮음", "target": "보통", "explanation": "y"}]}
    policy = {**doc["policy"], "reason_codes": doc["policy"]["reason_codes"] + [
        {"code": "R109", "message": "범주형", "observed": None, "threshold": "A"}]}
    s = dashboard.detail_summary({"doc": doc, "policy": policy, "assessment": assessment})
    assert [s_["state"] for s_ in s["steps"]][5] == "current"
    group = s["monthly"]["groups"][0]
    assert group["label"] == "26-09" and [len(b["parts"]) for b in group["bars"]] == [1, 3]
    assert group["bars"][0]["parts"][0]["tip"] == "2026-09 매출 $9000"
    assert [(p["value"], p["negative"]) for p in s["monthly_net"]["points"]] == [(260_000, False)]
    assert [label for label, _ in s["monthly_legend"]] == ["매출", "운영비", "상환", "대표자 인출", "순현금흐름(매출−지출)"]
    assert [m["code"] for m in s["markers"]] == ["R101"] and s["markers"][0]["bar"] == {"fill": 80.0, "mark": 55.56}
    assert s["counterfactuals"][0]["bar"]["bars"][1]["w"] == 204.0 and s["counterfactuals"][1]["bar"] is None
    assert [(r["label"], r["state"], r["note"]) for r in s["review"]] == [
        ("분석 에이전트", "done", "gpt-5.4"), ("검토 에이전트", "done", "1회")]


def test_detail_summary_splits_expenses_into_groups_with_net_line(make_usd_doc):
    doc = make_usd_doc()
    uw = doc["underwriting"]
    uw["monthly"].append({"month": "2026-10", "revenue_cents": 100_000, "operating_out_cents": 200_000,
                          "debt_service_cents": 0, "owner_draw_cents": 0})
    zero = {f"{k}_cents": 0 for k in ("supplier", "rent", "payroll", "tax_insurance", "other_operating",
                                      "debt_service", "owner_draw", "unclassified")}
    uw["expense_monthly"] = [
        {**zero, "month": "2026-09", "supplier_cents": 400_000, "rent_cents": 100_000, "payroll_cents": 100_000,
         "tax_insurance_cents": 20_000, "other_operating_cents": 10_000, "debt_service_cents": 20_000,
         "owner_draw_cents": 20_000, "unclassified_cents": 10_000},
        {**zero, "month": "2026-10", "supplier_cents": 200_000}]
    s = dashboard.detail_summary({"doc": doc, "policy": None, "assessment": None})
    bars = s["monthly"]["groups"][0]["bars"]
    assert [p["color"] for p in bars[1]["parts"]] == ["neutral", "purple", "amber", "teal", "orange", "red", "pink", "grey"]
    assert bars[1]["parts"][0]["tip"] == "2026-09 거래처·물류 $4000"
    assert [(p["value"], p["negative"]) for p in s["monthly_net"]["points"]] == [(220_000, False), (-100_000, True)]
    assert s["monthly_net"]["vmax"] == s["monthly"]["vmax"]
    assert [label for label, _ in s["monthly_legend"]] == [
        "매출", "거래처·물류", "임대료", "인건비", "세금·4대보험", "기타 운영비", "기존 상환", "대표자 인출", "미분류",
        "순현금흐름(매출−지출)"]


def test_detail_summary_without_underwriting_or_assessment(make_doc):
    s = dashboard.detail_summary({"doc": make_doc("received", underwriting=None, assessment=None), "policy": None,
                                  "assessment": None})
    assert s["monthly"] is None and s["markers"] == [] and s["counterfactuals"] == [] and s["review"] is None
    assert s["monthly_net"] is None


def usd_detail(**underwriting):
    return dashboard.detail_summary({"doc": {**USD_V1.model_dump(), "underwriting": underwriting}})


def test_usd_monthly_keeps_cents_and_gaps_in_the_net_line():
    s = usd_detail(monthly=[
        {"month": "2026-08", "revenue_cents": 20_099, "operating_out_cents": 10_049,
         "debt_service_cents": 0, "owner_draw_cents": 49},
        {"month": "2026-09", "revenue_cents": 0, "operating_out_cents": 50, "debt_service_cents": 0},
        {"month": "2026-10", "revenue_cents": 0, "operating_out_cents": 0,
         "debt_service_cents": 0, "owner_draw_cents": 0},
    ])
    chart = s["monthly"]
    revenue, expenses = chart["groups"][0]["bars"]
    assert (revenue["parts"][0]["value"], revenue["parts"][0]["tip"]) == (20_099, "2026-08 매출 $201")
    assert [(p["value"], p["tip"].split()[-1]) for p in expenses["parts"]] == [
        (10_049, "$100"), (0, "$0"), (49, "$0")]
    missing = chart["groups"][1]["bars"][1]["parts"][-1]
    assert missing["value"] is None and missing["tip"].endswith(" -")
    assert [(p["i"], p["value"]) for p in s["monthly_net"]["points"]] == [(0, 10_001), (2, 0)]
    assert [t["text"] for t in chart["ticks"]] == ["$0", "$100", "$201"]
    assert s["monthly_net"]["ticks"] == chart["ticks"]


def test_usd_monthly_net_uses_detailed_expense_cents():
    s = usd_detail(monthly=[{"month": "2026-09", "revenue_cents": 245}],
                   expense_monthly=[{"month": "2026-09", "supplier_cents": 299, "rent_cents": 0,
                                     "payroll_cents": 0, "tax_insurance_cents": 0, "other_operating_cents": 0,
                                     "debt_service_cents": 0, "owner_draw_cents": 0, "unclassified_cents": 7}])
    expense = s["monthly"]["groups"][0]["bars"][1]["parts"][0]
    assert (expense["value"], expense["tip"]) == (299, "2026-09 거래처·물류 $3")
    assert [p["value"] for p in s["monthly_net"]["points"]] == [-61]


def test_usd_settlement_advance_percentage_uses_unrounded_native_amounts():
    card = usd_detail(pg_ledger={"available": True, "pg_reconciliation_ratio": 0, "monthly_take_rate": [
        {"month": "2026-09", "fee_rate": .042, "offset_rate": 0, "rate": .042}], "unmatched": [
        {"net_cents": 151, "advance": {"amount_cents": 129, "lead_days": 0}},
        {"net_cents": 151, "advance": {"lead_days": 2}},
    ]})["settlement"]
    assert [r["cause"] for r in card["unmatched"]] == [
        "선지급 추정(0일 전, 정산액의 85%)", "원인 미상 — 지연·다른 계좌·상계 확인"]
    assert card["kpis"][0]["value"] == "0.0%"
    assert card["take_rate"]["groups"][0]["bars"][0]["parts"][0]["tip"].endswith(" 4.2%")


def test_usd_settlement_counts_keep_missing_distinct_from_zero():
    pg = {"available": True, "unmatched": [{"net_cents": 151}]}
    for counts, unmatched, total in [({}, None, None), ({"settlement_count": 0, "unmatched_count": 0}, 0, 0),
                                     ({"settlement_count": 34, "unmatched_count": 12}, 12, 34)]:
        card = usd_detail(pg_ledger={**pg, **counts})["settlement"]
        assert card["unmatched_count"] == unmatched
        assert card["settlement_count"] == total
        assert f"정산 {total if total is not None else '—'}건" in card["note"]
        assert f"정산 {unmatched if unmatched is not None else '—'}건" in card["unmatched_heading"]


def test_usd_settlement_cycles_show_platform_specific_business_days():
    platforms = [{"platform": p} for p in ("coupang", "naver_smart_store", "11st", "ebay", "qoo10", "unknown")]
    ledger = {"available": True, "platforms": platforms}
    with i18n.use("en"):
        cycles = usd_detail(pg_ledger=ledger)["settlement"]["cycles"]
    assert [p["cycle"] for p in cycles] == [
        "20 business days after the order date", "5 business days after the order date",
        "12 business days after the order date", "2 business days after the order date",
        "8 business days after the order date", "—"]
    with i18n.use("ko"):
        assert usd_detail(pg_ledger=ledger)["settlement"]["cycles"][0]["cycle"] == "주문일로부터 20영업일 후"


def test_usd_marketplace_pending_cents_do_not_imply_zero_assignment():
    card = usd_detail(marketplace={"available": True, "platforms": [
        {"platform": "coupang", "pending_settlement_cents": 149, "return_rate_90d": .035},
        {"platform": "11st", "pending_settlement_cents": 0}],
        "mkt_pending_settlement_cents": 149})["marketplace"]
    assert [(p["pending"], p["assigned"]) for p in card["platforms"]] == [(149, None), (0, None)]
    assert card["platforms"][0]["return_rate"] == "3.5%"
    assert card["pending"] == {"total": 149, "assigned": None, "net": 149}
    assert card["features"]["mkt_pending_settlement_cents"] == 149
    assert "mkt_pending_settlement_krw" not in card["features"]


def test_usd_marketplace_rows_show_sales_mix_order_value_late_shipments_and_payout_without_grade():
    with i18n.use("en"):
        card = usd_detail(marketplace={"available": True, "platforms": [
            {"platform": "coupang", "gross_90d_cents": 750_000, "orders_90d": 150, "late_shipment_rate_90d": .012,
             "seller_grade": "Gold"},
            {"platform": "qoo10", "gross_90d_cents": 250_000, "orders_90d": 0},
            {"platform": "ebay", "gross_90d_cents": 0}]})["marketplace"]
    rows = card["platforms"]
    assert [(r["platform"], r["share"], r["avg_order"], r["late_rate"], r["payout"]) for r in rows] == [
        ("Coupang", "75.0%", 5_000, "1.2%", "D+20 business days"), ("Qoo10", "25.0%", None, "—", "D+8 business days"),
        ("eBay", "0.0%", None, "—", "D+2 business days")]
    assert all("grade" not in r for r in rows)
    partial = usd_detail(marketplace={"available": True, "platforms": [
        {"platform": "coupang", "gross_90d_cents": 750_000}, {"platform": "ebay"}]})["marketplace"]
    assert [r["share"] for r in partial["platforms"]] == ["—", "—"]


def test_usd_marketplace_names_the_retired_own_store_channel_as_legacy():
    platforms = [{"platform": "own_store", "gross_90d_cents": 100}]
    for lang, name in (("en", "Own store (legacy)"), ("ko", "자사몰(이전)")):
        with i18n.use(lang):
            card = usd_detail(marketplace={"available": True, "platforms": platforms})["marketplace"]
        assert card["platforms"][0]["platform"] == name

def test_usd_marketplace_partial_amounts_do_not_become_a_total():
    card = usd_detail(marketplace={"available": True, "platforms": [
        {"platform": "coupang", "pending_settlement_cents": 150}, {"platform": "11st"}]})["marketplace"]
    assert card["pending"] == {"total": None, "assigned": None, "net": None}


def test_loans_summary_counts():
    rows = [{"monitoring_status": "completed", "alerts": 2}, {"monitoring_status": "replaying", "alerts": 0},
            {"monitoring_status": None, "alerts": None}, {"monitoring_status": "failed", "alerts": True}]
    assert dashboard.loans_summary(rows) == {"total": 4, "replaying": 1, "completed": 1, "not_started": 1, "alerts": 2}


def test_alert_steps_branches():
    full = dashboard.alert_steps({"week": 1, "severity": "high", "collections": {"decision": "routed"},
                                  "restructure": {"status": "pending_officer"}})
    assert [(s["label"], s["state"], s["note"]) for s in full] == [
        ("탐지", "done", "1주차"), ("조기경보 조사", "done", "높음"), ("추심 에이전트", "done", "routed"),
        ("재조정 결정", "current", "심사역 대기")]
    # 미납 추심 뒤 경보는 심사역 검토용이다(차주 연락 없음). 위 두 경우는 옛 경보 문서.
    review = dashboard.alert_steps({"week": 4, "severity": "medium", "collections": None, "restructure": None})
    assert [(s["label"], s["state"], s["note"]) for s in review] == [
        ("탐지", "done", "4주차"), ("조기경보 조사", "done", "중간"), ("심사역 검토", "done", "연락 없음")]
    done = dashboard.alert_steps({"week": 4, "severity": "low", "collections": {"decision": "x"},
                                  "restructure": {"status": "declined"}})
    assert (done[-1]["state"], done[-1]["note"]) == ("done", "거절")


def test_alert_followups_link_missed_payment_contacts_to_cited_alert():
    case = {"case_id": "rc-1", "installment": {"no": 3}, "recent_alert": {"alert_id": "ew-12"},
            "collections": {"decision": "routed", "contacts": [
                {"at": "2026-11-09T16:13:21", "script_id": "hardship_offer", "status": "sent"}]},
            "restructure": {"status": "pending_officer"}}
    waiting = {"case_id": "rc-2", "installment": {"no": 4}, "recent_alert": {"alert_id": "ew-12"}}
    other = {"case_id": "rc-0", "installment": {"no": 1}, "recent_alert": None}
    links = dashboard.alert_followups([case, waiting, other])
    assert set(links) == {"ew-12"}
    assert links["ew-12"][0] == {"case_id": "rc-1", "no": 3, "decision": "routed", "proposal": None,
                                 "restructure": "pending_officer", "contacts": [{"at": "2026-11-09T16:13:21", "script_id": "hardship_offer",
                                               "status": "sent"}]}
    assert links["ew-12"][1]["contacts"] == [] and links["ew-12"][1]["decision"] is None
    steps = dashboard.alert_steps({"week": 12, "severity": "high", "collections": None, "restructure": None},
                                  links["ew-12"][:1])
    assert [(s["label"], s["state"], s["note"]) for s in steps] == [
        ("탐지", "done", "12주차"), ("조기경보 조사", "done", "높음"),
        ("미납 추심 연락", "done", "3회차 · hardship_offer"), ("재조정 결정", "current", "심사역 대기")]
    pending = dashboard.alert_steps({"week": 12, "severity": "high"}, links["ew-12"][1:])
    assert (pending[-1]["label"], pending[-1]["state"], pending[-1]["note"]) == ("미납 추심 연락", "current", "4회차")


def week(n, buffer, triggers=(), new=()):
    row = {"start": f"2026-09-0{n}", "end": f"2026-09-0{n + 6}", "revenue_cents": 800_000 + n, "buffer_days": buffer}
    return {"week": n, "row": row, "triggers": list(triggers), "new_triggers": list(new)}


def test_loan_summary_progress_severity_buffer_and_chart():
    view = {
        "loan": {"currency": "USD", "baseline": {"avg_weekly_revenue_cents": 900_000, "cash_buffer_days": 30.0}},
        "monitoring": {"processed_week": 3},
        "weeks": [week(1, 20.0), week(2, 12.5, ["new_debt"], ["new_debt"]), week(3, None, ["new_debt"])],
        "alerts": [{"alert_id": "ew-1", "week": 2, "severity": "high"}, {"alert_id": "ew-2", "severity": "medium"}],
    }
    s = dashboard.loan_summary(view)
    assert (s["processed"], s["progress_pct"], s["alerts"]) == (3, 11.5, 2)
    assert s["severity"] == {"high": 1, "medium": 1, "low": 0}
    assert (s["min_buffer"], s["min_buffer_week"], s["baseline_buffer"]) == (12.5, 2, 30.0)
    colors = [g["bars"][0]["parts"][0]["color"] for g in s["chart"]["groups"]]
    assert colors == ["blue", "red", "red"] and s["chart"]["refs"][0]["label"] == "기준 주매출"
    assert "신규 차입" in s["chart"]["groups"][1]["bars"][0]["parts"][0]["tip"]
    none_tip = s["chart"]["groups"][2]["bars"][0]["parts"][0]["tip"]
    assert "None" not in none_tip and "· 버퍼 -일" in none_tip
    top = s["chart"]["groups"][1]["bars"][0]["top"]
    assert [(m["week"], m["y"]) for m in s["markers"]] == [(2, round(top - 6, 2))]
    assert len(s["line"]["segments"]) == 1 and len(s["line"]["points"]) == 2
    assert s["line"]["x"] == s["chart"]["x1"] and s["line"]["points"][0]["x"] == s["chart"]["groups"][0]["cx"]
    assert set(s["alert_steps"]) == {"ew-1", "ew-2"}
    assert s["case_steps"] == {} and s["repayment"] is None


def test_case_steps():
    c = {"installment": {"no": 3, "due_on": "2027-01-29"}, "collections": {"decision": "routed"},
         "restructure": {"status": "pending_officer"}}
    steps = dashboard.case_steps(c)
    assert [(s["label"], s["state"], s["note"]) for s in steps] == [
        ("미납", "done", "3회차 2027-01-29"), ("추심 에이전트", "done", "routed"), ("재조정 결정", "current", "심사역 대기")]
    waiting = dashboard.case_steps({**c, "collections": None, "restructure": None})
    assert [s["state"] for s in waiting] == ["done", "current"]
    # 추심 제안(2026-11-11)이 있으면 재조정 앞에 "심사역 승인" 단계를 둔다.
    proposed = dashboard.case_steps({**c, "collections": {"decision": "proposed"}, "restructure": None,
                                     "proposal": {"status": "pending_officer"}})
    assert [(s["label"], s["state"], s["note"]) for s in proposed][1:] == [
        ("추심 에이전트", "done", "proposed"), ("심사역 승인", "current", "심사역 승인 대기")]
    approved = dashboard.case_steps({**c, "proposal": {"status": "modified"}})
    assert [(s["label"], s["state"], s["note"]) for s in approved][2:] == [
        ("심사역 승인", "done", "수정 후 승인"), ("재조정 결정", "current", "심사역 대기")]


def test_alert_steps_with_auto_contacts_and_proposal_followup():
    alert = {"week": 3, "severity": "high", "auto_contacts": [{"stage": 1, "status": "sent"},
                                                               {"stage": 2, "status": "skipped"}]}
    steps = dashboard.alert_steps(alert)
    assert [(s["label"], s["note"]) for s in steps][2:] == [
        ("단계 자동 안내", "1단계 발송 · 2단계 건너뜀"), ("심사역 검토", "미납 추심 없음")]
    case = {"case_id": "rc-1", "installment": {"no": 3}, "recent_alert": {"alert_id": "ew-3"},
            "collections": {"decision": "proposed", "contacts": []},
            "proposal": {"status": "approved", "contact": {"at": "t", "script_id": "missed_payment", "status": "sent"}}}
    links = dashboard.alert_followups([case])
    assert links["ew-3"][0]["contacts"] == [{"at": "t", "script_id": "missed_payment", "status": "sent"}]
    followed = dashboard.alert_steps(alert, links["ew-3"])
    assert [(s["label"], s["state"], s["note"]) for s in followed][3:] == [
        ("미납 추심 연락", "done", "3회차 · missed_payment"), ("심사역 승인", "done", "승인")]


def test_loan_summary_repayment_and_cases():
    schedule = [{"status": "paid"}, {"status": "paid"}, {"status": "missed"}]
    case = {"case_id": "rc-1", "installment": {"no": 3, "due_on": "2027-01-29"}, "collections": None, "restructure": None}
    s = dashboard.loan_summary({"loan": {"baseline": {}, "repayment": {"schedule": schedule}}, "monitoring": {},
                                "weeks": [], "alerts": [], "cases": [case]})
    assert s["repayment"] == {"paid": 2, "total": 3, "missed": 1} and list(s["case_steps"]) == ["rc-1"]


def test_loan_summary_before_replay():
    s = dashboard.loan_summary({"loan": {"baseline": {}}, "monitoring": {}, "weeks": [], "alerts": []})
    assert s["chart"] is None and s["line"] is None and s["min_buffer"] is None and s["progress_pct"] == 0.0
    assert s["expected_chart"] is None and s["forecast"] is None


def test_loan_summary_expected_and_forecast_charts():
    w1, w2, w3 = week(1, 20.0), week(2, 15.0), week(3, 9.0, ["projected_shortfall"])
    w1["row"]["expected_revenue_cents"], w2["row"]["expected_revenue_cents"] = 800_000, 1_200_000
    path = [{"date": f"2026-09-{d:02d}", "balance_cents": 100_000 - d * 10_000} for d in range(10, 38 - 10)]
    w3["row"].update(projected_min_balance_cents=-70_000, projected_min_date="2026-09-27",
                     shortfall_date="2026-09-21")
    w3["projection"] = {"start_balance_cents": 100_000, "path": path}
    view = {"loan": {"baseline": {}}, "monitoring": {"processed_week": 3}, "weeks": [w1, w2, w3], "alerts": []}
    s = dashboard.loan_summary(view)
    e, line = s["expected_chart"], s["expected_line"]
    assert e["vmax"] == 1_200_000 and line["vmax"] == e["vmax"]
    assert [g["bars"][0]["parts"][0]["color"] for g in e["groups"]] == ["blue", "amber", "blue"]  # 기대의 85% 미만
    assert [p["i"] for p in line["points"]] == [0, 1] and line["points"][1]["x"] == e["groups"][1]["cx"]
    f = s["forecast"]
    assert (f["week"], f["start_balance"], f["shortfall_date"], f["min_balance"]) == (3, 100_000, "2026-09-21", -70_000)
    assert f["chart"]["points"][0]["label"] == "09-10" and f["chart"]["low"]["value"] == path[-1]["balance_cents"]


def test_loan_summary_forecast_uses_latest_projection():
    w1, w2 = week(1, 20.0), week(2, 15.0)
    w1["projection"] = {"start_balance": 1, "attainment": 1.0, "path": [{"date": "2026-09-08", "balance": 5}], "totals": {}}
    s = dashboard.loan_summary({"loan": {"baseline": {}}, "monitoring": {}, "weeks": [w1, w2], "alerts": []})
    assert s["forecast"]["week"] == 1 and s["expected_chart"] is None


def test_ops_summary_gauges_steps_and_fairness():
    seg = {"assessed": 5, "insufficient": False}
    industry_values = {
        "카페": {**seg, "approve_rate": 1.0}, "한식": {**seg, "approve_rate": 0.0},
        "편의점": {"assessed": 2, "insufficient": True, "approve_rate": 0.5},
        "기타": {"assessed": 0, "insufficient": True, "approve_rate": None}}
    s = {
        "latency": {"p95_min": 8.0, "target_min": 10.0, "met": True},
        "agent_success": {"rate": 0.95, "met": False, "by_step": {"underwrite": {"ok": 3, "degraded": 1, "failed": 0},
                                                                  "assess": {"ok": 0, "degraded": 0, "failed": 0}}},
        "fairness": {"axes": {"industry": {"values": industry_values, "alert": False},
                              "region": {"values": industry_values, "alert": True}}},
    }
    u = dashboard.ops_summary(s, STEP_LABELS)
    assert (u["latency"]["pct"], u["latency_tone"], u["success"]["pct"], u["success_tone"]) == (40.0, "green", 95.0, "red")
    assert [r["label"] for r in u["steps"]] == ["신용 평가", "심사 지표 산출"] and u["steps"][0]["empty"]
    chart = u["fairness"]["industry"]
    assert [r["text"] for r in chart["refs"]] == ["100%", "0%"] and chart["vmax"] == 100.0
    assert [r["color"] for r in chart["refs"]] == ["neutral", "neutral"]
    assert [r["color"] for r in u["fairness"]["region"]["refs"]] == ["red", "red"]
    parts = [g["bars"][0]["parts"][0] for g in chart["groups"]]
    assert [p["color"] for p in parts] == ["blue", "blue", "grey", "grey"]
    assert parts[2]["tip"].endswith("표본 부족") and parts[3]["tip"] == "기타 추천 없음"


def test_ops_summary_without_samples_is_neutral():
    u = dashboard.ops_summary({"latency": {"p95_min": None, "target_min": 10.0, "met": False},
                               "agent_success": {"rate": None, "met": False, "by_step": {}},
                               "fairness": {"axes": {}}}, STEP_LABELS)
    assert (u["latency_tone"], u["success_tone"], u["steps"], u["fairness"]) == ("neutral", "neutral", [], {})
    assert all(r["empty"] for r in u["funnel"]) and u["step_latency"] is None and u["throughput"] is None
    assert (u["model_cost"]["arcs"], u["step_cost"]["bars"], u["reasons"]["bars"], u["flags"]["bars"]) == ([], [], [], [])


def test_ops_insights_funnel_latency_cost_reasons_flags_throughput():
    s = {
        "funnel": {"policy": {"eligible": 3, "refer": 1, "none": 1}, "recommendation": {"approve": 2, "odd": 1},
                   "officer": {"approve": 1, "none": 4}},
        "step_latency": {"assess": {"n": 4, "p50_ms": 2_340, "p95_ms": 12_000}},
        "ai_cost": {"by_model": {"gpt-5.4": {"cost_usd": 0.0123456}, "decision-1": {"cost_usd": None},
                                 "gpt-5.4-mini": {"cost_usd": 0.001}},
                    "by_step": {"assess": {"cost_usd": 0.0133456}}},
        "reason_codes": [{"key": "R101", "count": 3}, {"key": "R002", "count": 1}],
        "flags": [{"key": "agent_fallback", "count": 2}, {"key": "new_flag", "count": 1}],
        "throughput": {"buckets": [{"start": f"2026-11-04T01:{m:02d}:00+00:00", "received": m // 10, "reached": 1}
                                   for m in (0, 10)]},
    }
    u = dashboard.ops_insights(s, STEP_LABELS)
    assert [r["label"] for r in u["funnel"]] == ["정책 판정", "에이전트 권고", "심사역 결정"]
    assert [(p["part"], p["color"]) for p in u["funnel"][0]["parts"]] == [
        ("적격", "green"), ("심사역 회부", "amber"), ("판정 없음", "neutral")]
    assert [(p["part"], p["color"]) for p in u["funnel"][1]["parts"]] == [("전액 승인 권고", "green"), ("odd", "grey")]
    assert [p["part"] for p in u["funnel"][2]["parts"]] == ["승인", "미결정"]
    group = u["step_latency"]["groups"][0]
    assert group["label"] == "신용 평가" and [b["parts"][0]["value"] for b in group["bars"]] == [2.3, 12.0]
    assert u["step_latency"]["ticks"][-1]["text"] == "12초"
    assert [(a["label"], a["value"]) for a in u["model_cost"]["arcs"]] == [("gpt-5.4", 0.0123), ("gpt-5.4-mini", 0.001)]
    assert u["model_cost"]["total"] == 0.0133 and u["model_colors"][0] == ("gpt-5.4", "blue", "$0.0123")
    assert [(b["label"], b["value"]) for b in u["step_cost"]["bars"]] == [("신용 평가", 0.0133)]
    assert [(b["label"], b["color"]) for b in u["reasons"]["bars"]] == [("R101", "amber"), ("R002", "red")]
    assert [b["label"] for b in u["flags"]["bars"]] == ["에이전트 대체 경로 사용", "new_flag"]
    assert [g["label"] for g in u["throughput"]["groups"]] == ["10:00", ""]
    assert u["throughput"]["groups"][1]["bars"][1]["parts"][0]["tip"] == "10:10 심사역 대기 도달 1건"


def test_formatters():
    assert dashboard.elapsed_text(None) == "" and dashboard.elapsed_text(5) == "+5초"
    assert dashboard.elapsed_text(3725) == "+1시간 2분"
    assert dashboard.clock("bad") == "" and dashboard.clock(None) == ""
    assert dashboard.clock("2026-01-01T01:00:00+00:00") == "10:00:00"


def test_status_labels_are_shared_with_app():
    from console import statuses
    assert STATUS_LABELS is statuses.STATUS_LABELS


def test_gateway_blocks_lists_blocked_steps_in_order():
    doc = {"steps": [
        {"step": "assemble", "usage": [{"model": "m", "gateway": "content_blocked"}]},
        {"step": "classify", "usage": [{"model": "m", "gateway": "rate_limited"}]},
        {"step": "assemble", "usage": [{"model": "m", "gateway": "content_blocked"}]},
        {"step": "consent", "usage": []},
    ]}
    assert dashboard.gateway_blocks(doc) == ["데이터 수집"]
    assert dashboard.gateway_blocks({}) == []


LEDGER = {"available": True, "period": {"from": "2026-05-01", "to": "2026-11-01"}, "settlement_count": 120,
          "pg_reconciliation_ratio": 0.62, "pg_top_platform_share": 0.56, "pg_hhi": 0.45, "pg_take_rate_trend_pp": 1.8,
          "platforms": [{"platform": "coupang", "gross_cents": 60_000_000, "share": 0.56, "unpaid_cents": 21_000_000},
                        {"platform": "naver_smart_store", "gross_cents": 47_000_000, "share": 0.44, "unpaid_cents": 0}],
          "monthly_take_rate": [{"month": "2026-05", "rate": 0.081}, {"month": "2026-10", "rate": 0.099}],
          "unmatched_count": 30, "unmatched": [{"settled_on": "2026-10-27", "platform": "coupang", "net_cents": 512_000}]}


def test_settlement_card_warns_low_reconciliation():
    card = dashboard.settlement_card(LEDGER)
    assert card["available"] and card["kpis"][0]["tone"] == "red" and card["kpis"][0]["value"] == "62.0%"
    assert [b["label"] for b in card["platforms"]["bars"]][:1] == ["Coupang"]
    assert card["unmatched"][0]["net_cents"] == 512_000 and card["unmatched_count"] == 30


def test_settlement_card_unavailable_for_old_docs():
    assert dashboard.settlement_card(None) == {"available": False}
    assert dashboard.settlement_card({"available": False}) == {"available": False}


def test_settlement_card_does_not_plot_undefined_concentration():
    card = dashboard.settlement_card({**LEDGER, "pg_top_platform_share": None,
                                      "platforms": [{"platform": "coupang", "share": None}]})
    assert card["platforms"]["bars"] == [] and card["kpis"][1]["value"] == "—"


LEDGER_V2 = {
    **LEDGER,
    "pg_cash_conversion_days": 21.4, "pg_advance_suspected_count": 1, "pg_advance_share": 0.92,
    "platforms": [{"platform": "coupang", "gross_cents": 60_000_000, "share": 0.56, "unpaid_cents": 21_000_000,
                   "lag_days": 32},
                  {"platform": "naver_smart_store", "gross_cents": 47_000_000, "share": 0.44, "unpaid_cents": 0,
                   "lag_days": 8}],
    "monthly_take_rate": [{"month": "2026-05", "rate": 0.081, "fee_rate": 0.07, "offset_rate": 0.011},
                          {"month": "2026-10", "rate": 0.099, "fee_rate": 0.085, "offset_rate": 0.014}],
    "unmatched": [{"settled_on": "2026-10-27", "platform": "coupang", "net_cents": 512_000,
                   "advance": {"booked_on": "2026-10-21", "amount_cents": 435_000, "lead_days": 6}},
                  {"settled_on": "2026-10-02", "platform": "11st", "net_cents": 210_000, "advance": None}],
}


def test_settlement_card_new_kpis_guide_and_split_take_rate():
    card = dashboard.settlement_card(LEDGER_V2)
    assert [k["label"] for k in card["kpis"]] == ["정산금 계좌 입금", "최대 채널 비중", "현금화 일수",
                                                   "공제율 변화(6개월)", "선정산 추정"]
    assert card["kpis"][2]["value"] == "21.4일" and (card["kpis"][4]["value"], card["kpis"][4]["tone"]) == \
        ("1건", "red")
    assert card["kpis"][4]["sub"] == "미입금액의 92%"  # 건수 비율이 아니라 금액 비율 문구다
    assert [t for t, _ in card["guide"]] == ["정산금 계좌 입금", "월별 공제율", "현금화 일수", "선정산 추정",
                                              "채널 집중도(HHI)"]
    hhi_text = dict(card["guide"])["채널 집중도(HHI)"]
    assert "정책 기준은 없" in hhi_text
    assert "최대 채널 비중" in hhi_text
    assert "쏠려 있다는 뜻입니다(기준 80% 이하, R107)" not in hhi_text
    assert card["take_rate_kind"] == "split" and card["cycles"][0] == \
        {"platform": "Coupang", "cycle": "주문일로부터 20영업일 후", "lag_days": 32}
    assert card["unmatched"][0]["cause"] == "선지급 추정(6일 전, 정산액의 85%)"
    assert card["unmatched"][1]["cause"] == "원인 미상 — 지연·다른 계좌·상계 확인"


def test_settlement_card_unknown_platform_cycle_uses_em_dash():
    ledger = {**LEDGER_V2, "platforms": [{"platform": "기타몰", "gross_cents": 1000, "share": 1.0, "unpaid_cents": 0,
                                          "lag_days": None}]}
    card = dashboard.settlement_card(ledger)
    assert card["cycles"][0]["cycle"] == "—"


def test_settlement_card_without_v2_fields():
    card = dashboard.settlement_card(LEDGER)
    assert card["kpis"][2]["value"] == "—" and card["kpis"][4]["value"] == "—"
    assert card["take_rate_kind"] == "single" and card["unmatched"][0]["cause"] == "—"
