"""PG 원장 모니터 공용 정의(결정적): 원장 트리거 기준값, 원인 매핑, 원인 후보(스펙 §6).

- 원장 기준선은 대출 전 8주(PRE_LOAN_DAYS) 주문·정산으로 만든다.
- 차입(new_debt)은 다른 원인이 먼저(또는 같은 주) 났으면 결과(consequence)로 표시한다.
- 주간 행·트리거 계산은 `agents/usd_monitoring.py`가 한다.
"""

from dataclasses import dataclass
from typing import Any

from shared.contracts import AlertCause

PRE_LOAN_DAYS = 56  # 원장 기준선 구간(대출 전 8주)
HOLD_SHARE = 0.30
RETURN_SPIKE_MULT = 2.0
RETURN_SPIKE_PP = 0.05
COST_SURGE_PP = 0.04
PERSIST_WEEKS = 2

CAUSE_OF_TRIGGER: dict[str, AlertCause] = {
    "sales_slump": AlertCause.SALES_SLUMP,
    "settlement_hold": AlertCause.SETTLEMENT_HOLD,
    "return_spike": AlertCause.RETURN_SPIKE,
    "cost_surge": AlertCause.COST_SURGE,
    "new_debt": AlertCause.HIGH_COST_BORROWING,
}
CAUSE_FIELDS: dict[AlertCause, tuple[str, ...]] = {
    AlertCause.SALES_SLUMP: ("order_gross", "orders_vs_expected"),
    AlertCause.SETTLEMENT_HOLD: ("held", "advance_in"),
    AlertCause.RETURN_SPIKE: ("returns", "return_rate"),
    AlertCause.COST_SURGE: ("deductions", "deduction_rate"),
    AlertCause.HIGH_COST_BORROWING: ("high_cost_lender", "high_cost_count", "loan_proceeds"),
    AlertCause.SETTLEMENT_ASSIGNED: ("recon_ratio", "unreconciled_payout"),
}


@dataclass(frozen=True)
class CauseCandidate:
    """원인 후보: 첫 발화 주차와 그 주차 근거 ID. consequence는 다른 원인이 먼저(또는 같은 주) 났다는 뜻."""

    cause: AlertCause
    first_week: int
    evidence_ids: tuple[str, ...]
    consequence: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "cause": self.cause.value,
            "first_week": self.first_week,
            "evidence_ids": list(self.evidence_ids),
            "consequence": self.consequence,
        }
