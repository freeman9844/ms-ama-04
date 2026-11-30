"""거래 분류(결정적 규칙). 거래 유형 코드와 적요 키워드만 쓴다."""

from enum import StrEnum

from shared.contracts import UsdTransaction

RULES_VERSION = "classify-v1"


class Category(StrEnum):
    REVENUE = "revenue"
    TAX = "tax"
    SOCIAL_INSURANCE = "social_insurance"
    RENT = "rent"
    HIGH_COST_LENDER = "high_cost_lender"
    LOAN_REPAYMENT = "loan_repayment"
    PAYROLL = "payroll"
    OWNER_TRANSFER = "owner_transfer"
    LOAN_PROCEEDS = "loan_proceeds"
    UNCLASSIFIED_IN = "unclassified_in"
    UNCLASSIFIED_OUT = "unclassified_out"


# (유형 코드, 적요 키워드, 분류). 위에서부터 처음 맞는 규칙을 쓴다. 키워드는 소문자 적요에서 찾는다.
# 고금리·P2P를 일반 대출 상환보다 먼저 본다(고금리 상환이 일반 상환으로 섞이지 않게).
_RULES: tuple[tuple[str, str, Category], ...] = (
    ("PG_SETTLE", "", Category.REVENUE), ("CARD_SETTLE", "", Category.REVENUE),
    ("TAX", "", Category.TAX), ("AUTO_DEBIT", "rent", Category.RENT),
    ("AUTO_DEBIT", "high-cost", Category.HIGH_COST_LENDER), ("AUTO_DEBIT", "p2p", Category.HIGH_COST_LENDER),
    ("AUTO_DEBIT", "loan repayment", Category.LOAN_REPAYMENT), ("AUTO_DEBIT", "insurance", Category.SOCIAL_INSURANCE),
    ("TRANSFER_OUT", "payroll", Category.PAYROLL), ("TRANSFER_OUT", "owner withdrawal", Category.OWNER_TRANSFER),
    ("TRANSFER_IN", "loan proceeds", Category.LOAN_PROCEEDS), ("TRANSFER_IN", "advance", Category.LOAN_PROCEEDS),
    ("TRANSFER_IN", "settlement", Category.REVENUE), ("TRANSFER_IN", "payout", Category.REVENUE),
)


def classify(txn: UsdTransaction) -> Category:
    if txn.platform_code and txn.txn_type_code == "TRANSFER_IN" and txn.amount_cents > 0:
        return Category.REVENUE
    for code, keyword, category in _RULES:
        if code == txn.txn_type_code and keyword in txn.description.casefold():
            return category
    return Category.UNCLASSIFIED_IN if txn.amount_cents > 0 else Category.UNCLASSIFIED_OUT
