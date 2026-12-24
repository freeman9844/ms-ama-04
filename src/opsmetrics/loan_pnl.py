"""USD 소액 대출 1건의 취급 원가 전 기여(= 손익분기 취급 원가)와 민감도.

가정 출처(2026-12-24 조회): APR은 QuickBooks Term Loan 9.99~35.99%의 중간값, 조달금리는
연준 H.15(2026-12-22) 프라임 7.25%, 연 손실률은 Enova 2025년 4분기 소상공인 순상각률 4.6%.
"""

import argparse

from opsmetrics.cost import MANUAL_USD

BASE = {"principal": 6000.0, "apr": 0.2299, "months": 12, "funding_rate": 0.0725, "loss_rate": 0.046, "fee_rate": 0.0}
TARGET_USD = MANUAL_USD * 0.4  # 원문 60% 절감 목표
TECH_USD = 1.83  # 월 1,000건 기술비(docs/business-case.md 단위 경제, 2026-12-19)
OFFICER_USD_PER_HOUR = 40.0  # 파일럿 CSV 예시와 같은 가정
APRS = (0.0999, 0.2299, 0.3599)
LOSS_RATES = (0.046, 0.092, 0.138)
TERMS = (6, 12)
ALT_FUNDING = 0.0414  # 연방기금 실효금리(H.15 2026-12-22)


def loan_pnl(principal: float, apr: float, months: int, funding_rate: float, loss_rate: float,
             fee_rate: float = 0.0) -> dict:
    """원리금 균등 월상환. 조달비·예상 손실은 월초 잔액 평균 × 연율 × 기간(년)."""
    if principal <= 0 or months <= 0:
        raise ValueError("principal and months must be positive")
    if min(apr, funding_rate, loss_rate, fee_rate) < 0:
        raise ValueError("rates must be nonnegative")
    r = apr / 12
    payment = principal / months if r == 0 else principal * r / (1 - (1 + r) ** -months)
    balance, interest, opening = principal, 0.0, 0.0
    for _ in range(months):
        opening += balance
        due = balance * r
        interest += due
        balance -= payment - due
    avg = opening / months
    years = months / 12
    fee = principal * fee_rate
    funding = avg * funding_rate * years
    loss = avg * loss_rate * years
    return {"interest": interest, "fee": fee, "funding": funding, "expected_loss": loss,
            "contribution": interest + fee - funding - loss, "avg_balance": avg}


def renewal_cost_ceiling(first_cost: float, contribution: float, loans: int) -> float | None:
    """고객이 대출을 loans번 받을 때 고객 단위 손익분기가 되는 재대출 1건 취급 원가 상한."""
    if loans <= 1:
        return None
    return (contribution * loans - first_cost) / (loans - 1)


def _usd(v: float) -> str:
    return f"-${-v:,.0f}" if round(v) < 0 else f"${v:,.0f}"


def report() -> str:
    base = loan_pnl(**BASE)
    c = base["contribution"]
    lines = [
        "## 기본 사례($6,000 · 12개월 · APR 22.99% · 조달 7.25% · 손실 4.6%)", "",
        "| 항목 | 값 |", "|---|---|",
        f"| 이자 수입 | {_usd(base['interest'])} |",
        f"| 수수료 | {_usd(base['fee'])} |",
        f"| 조달비 | {_usd(base['funding'])} |",
        f"| 예상 손실 | {_usd(base['expected_loss'])} |",
        f"| 취급 원가 전 기여(손익분기 취급 원가) | {_usd(c)} |",
        f"| 평균 잔액 | {_usd(base['avg_balance'])} |",
        f"| 60% 절감 원가({_usd(TARGET_USD)})일 때 건당 손익 | {_usd(c - TARGET_USD)} |",
        f"| 손익분기에 필요한 수작업({_usd(MANUAL_USD)}) 대비 절감률 | {1 - c / MANUAL_USD:.1%} |",
        f"| 심사역 시간 예산(기술비 ${TECH_USD} 제외, ${OFFICER_USD_PER_HOUR:.0f}/h) | {(c - TECH_USD) / OFFICER_USD_PER_HOUR:.1f}시간 |",
        f"| 조달 {ALT_FUNDING:.2%}일 때 기여 | {_usd(loan_pnl(**(BASE | {'funding_rate': ALT_FUNDING}))['contribution'])} |",
        "", "## 민감도(취급 원가 전 기여)", "",
        "| 기간 | APR | " + " | ".join(f"손실 {x:.1%}" for x in LOSS_RATES) + " |",
        "|---|---|" + "---|" * len(LOSS_RATES),
    ]
    for months in TERMS:
        for apr in APRS:
            cells = [_usd(loan_pnl(**(BASE | {"months": months, "apr": apr, "loss_rate": x}))["contribution"])
                     for x in LOSS_RATES]
            lines.append(f"| {months}개월 | {apr:.2%} | " + " | ".join(cells) + " |")
    lines += ["", f"## 재대출 1건 취급 원가 상한(기여 {_usd(c)}, 고객 단위 손익분기)", "",
              "| 첫 대출 원가 | 2회 | 3회 | 4회 |", "|---|---|---|---|"]
    for first in (500.0, 1000.0, TARGET_USD):
        cells = []
        for n in (2, 3, 4):
            cap = renewal_cost_ceiling(first, c, n)
            cells.append("불가능" if cap < 0 else _usd(cap))
        lines.append(f"| {_usd(first)} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog="Example (repository root): $env:PYTHONPATH='src'; python -m opsmetrics.loan_pnl")
    parser.parse_args(argv)
    print(report())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
