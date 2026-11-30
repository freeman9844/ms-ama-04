"""대출 사후 모니터링 공용 정의(결정적): 주차 창과 근거 카탈로그 필드.

- 주차 n은 흐름 시작일부터 7일 단위다(n=1이 첫 7일).
- 주간 행 계산은 `agents/usd_monitoring.py`가 한다.
- 근거 ID: W:{주차}:{필드}, F:{주차}:{전망 필드}, B:{기준선 이름}.
"""

from datetime import date, timedelta

WEEKS = 26  # 사후 재생 주차 수(6개월 상환 기간의 6회차까지 본다)
WEEK_FIELDS = (
    "revenue",
    "revenue_ratio",
    "expected_revenue",
    "revenue_vs_expected",
    "operating_out",
    "debt_service",
    "high_cost_lender",
    "high_cost_count",
    "loan_proceeds",
    "unclassified_in",
    "end_balance",
    "buffer_days",
    # 선정산 선지급과 주간 원장 집계
    "advance_in",
    "order_gross",
    "orders_vs_expected",
    "returns",
    "return_rate",
    "held",
    "deductions",
    "deduction_rate",
    "settle_net",
    # 대체 데이터 근거 지표
    "settle_coverage",
    "expected_orders",
    "orders_per_day_vs_expected",
    "orders_vs_prior_year",
    "recon_ratio",
    "unreconciled_payout",
    # 마켓 주간 스냅샷 지표(USD 행에 마켓 흐름이 있을 때만 채운다)
    "mkt_gross",
    "mkt_cancel_rate",
    "mkt_rating",
    "mkt_grade",
    "mkt_penalties",
    "mkt_pending",
    "mkt_score",
    "mkt_worst_score",
)
FORECAST_FIELDS = ("projected_min_balance", "projected_min_date", "shortfall_date", "next_due_on", "due_balance")


def week_window(start: date, week: int) -> tuple[date, date]:
    first = start + timedelta(days=7 * (week - 1))
    return first, first + timedelta(days=6)
