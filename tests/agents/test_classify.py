from datetime import date

import pytest

from agents.classify import RULES_VERSION, Category, classify
from shared.contracts import Transaction


def _txn(amount: int, description: str, code: str) -> Transaction:
    return Transaction(
        txn_id="t-1",
        booked_on=date(2026, 10, 1),
        amount_krw=amount,
        balance_after_krw=1_000_000,
        description=description,
        txn_type_code=code,
    )


@pytest.mark.parametrize(
    ("amount", "description", "code", "want"),
    [
        (500_000, "현금 입금", "TRANSFER_IN", Category.UNCLASSIFIED_IN),
        (-90_000, "통신비", "AUTO_DEBIT", Category.UNCLASSIFIED_OUT),
        (-350_000, "펀딩리P2P 상환", "AUTO_DEBIT", Category.HIGH_COST_LENDER),
        (-650_000, "기업은행 대출상환", "AUTO_DEBIT", Category.LOAN_REPAYMENT),
        (500_000, "한결선정산 선지급", "TRANSFER_IN", Category.LOAN_PROCEEDS),
    ],
)
def test_rules_cover_edge_descriptions(amount, description, code, want):
    assert classify(_txn(amount, description, code)) == want


def test_rules_version_is_pinned():
    assert RULES_VERSION == "classify-v1"
