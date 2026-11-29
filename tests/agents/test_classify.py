from datetime import date

import pytest

from agents.classify import RULES_VERSION, Category, classify
from shared.contracts import USD_V1, UsdTransaction


def _txn(amount: int, description: str, code: str) -> UsdTransaction:
    return UsdTransaction(
        **USD_V1.model_dump(),
        txn_id="t-1",
        booked_on=date(2026, 10, 1),
        amount_cents=amount,
        balance_after_cents=100_000,
        description=description,
        txn_type_code=code,
    )


@pytest.mark.parametrize(
    ("amount", "description", "code", "want"),
    [
        (50_000, "Cash deposit", "TRANSFER_IN", Category.UNCLASSIFIED_IN),
        (-9_000, "Phone bill", "AUTO_DEBIT", Category.UNCLASSIFIED_OUT),
        (-35_000, "FundingLee P2P loan repayment", "AUTO_DEBIT", Category.HIGH_COST_LENDER),
        (-65_000, "IBK loan repayment", "AUTO_DEBIT", Category.LOAN_REPAYMENT),
        (50_000, "Hangyeol advance payout", "TRANSFER_IN", Category.LOAN_PROCEEDS),
    ],
)
def test_rules_cover_edge_descriptions(amount, description, code, want):
    assert classify(_txn(amount, description, code)) == want


def test_rules_version_is_pinned():
    assert RULES_VERSION == "classify-v1"
