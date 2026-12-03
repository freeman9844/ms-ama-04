"""Seeded USD order, payout and cash books for the opt-in synthetic product."""

import random
from collections.abc import Callable
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from shared.contracts import USD_V1, UsdTransaction
from shared.krcalendar import add_business_days, is_business_day
from shared.sellers import USD_CHANNEL_NAMES, USD_PAYOUT_BUSINESS_DAYS, UsdSeller
from shared.usd_source import UsdOrderDay, UsdSettlement

FEE = {"naver_smart_store": Decimal(".066"), "coupang": Decimal(".1155"),
       "11st": Decimal(".12"), "ebay": Decimal(".1325"), "qoo10": Decimal(".10")}


BASE_RETURN_RATE = Decimal(".02")
# 플랫폼별 반품 배율(%). 쿠팡은 무료 반품으로 높고, 해외 채널은 국제 반송비 때문에 낮다.
# 채널 비중으로 정규화해 셀러 전체 반품률은 그대로다(platform_share_factor).
PLATFORM_RETURN_PERCENT = {"naver_smart_store": 100, "coupang": 130, "11st": 110, "ebay": 60, "qoo10": 70}
# 사후 매출 부진(slump_on 이후): 영업일 주문이 평소의 이 비율로 줄고, 주문을 되살리려는 광고비가 영업일마다 나간다.
SLUMP_SALES_PERCENT = 25
SLUMP_AD_PERMILLE = 26  # 영업일 광고비(주 매출 대비 천분율)
# 스트레스·양도 원형 레버(UsdSeller.risk). 난수를 쓰지 않아 다른 셀러의 흐름은 그대로다.
STRESS_SALES_PERCENT = 60
STRESS_PROCEEDS_PERCENT = 22  # 주 매출 대비 2주마다 받는 고비용 차입액(월 매출의 약 5%)
STRESS_REPAYMENT_PERMILLE = 17  # 차입 1건마다 매주 금요일 상환액(주 매출 대비)
STRESS_LENDERS = ("Hanbit Credit high-cost", "Fundly P2P")
ADVANCE_PERCENT = 85
ADVANCE_LEAD_DAYS = 5
ADVANCE_DESCRIPTION = "Hangyeol early payout advance"


BRN_WEIGHTS = (1, 3, 7, 1, 3, 7, 1, 3, 5)


def brn_check_digit(first9: str) -> int:
    total = sum(int(c) * w for c, w in zip(first9, BRN_WEIGHTS))
    total += int(first9[8]) * 5 // 10
    return (10 - total % 10) % 10


def business_reg_no(rng: random.Random) -> str:
    """개인 과세사업자 형식(가운데 01~79) 사업자등록번호, 검증 숫자 포함."""
    first9 = f"{rng.randint(101, 899)}{rng.randint(1, 79):02d}{rng.randint(0, 9999):04d}"
    digits = first9 + str(brn_check_digit(first9))
    return f"{digits[:3]}-{digits[3:5]}-{digits[5:]}"


def is_valid_brn(value: str) -> bool:
    digits = value.replace("-", "")
    return len(digits) == 10 and digits.isdigit() and brn_check_digit(digits[:9]) == int(digits[9])


def platform_share_factor(seller: UsdSeller, percent_by_platform: dict[str, int], code: str) -> Decimal:
    """플랫폼 배율 ÷ 채널 비중 가중 평균 배율. 비중대로 섞으면 1이라 셀러 전체 비율은 바뀌지 않는다."""
    mean = sum(Decimal(percent * percent_by_platform.get(c, 100)) for c, percent in seller.channel_percent) / 100
    return Decimal(percent_by_platform.get(code, 100)) / mean if mean else Decimal(1)


def booked(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class UsdPayoutHold:
    """Payouts of one platform due in [held_from, held_to] are withheld and paid together on release_on."""
    platform_code: str
    held_from: date
    held_to: date
    release_on: date


@dataclass(frozen=True)
class UsdBooks:
    transactions: tuple[UsdTransaction, ...]
    settlements: tuple[UsdSettlement, ...]
    orders: tuple[UsdOrderDay, ...]
    pending: tuple[UsdSettlement, ...]


def simulate_usd(seller: UsdSeller, key: str, start: date, end: date, seed: int, opening: int, *,
                 pending=(), slump_on=None, loan_id=None, principal=0, installments=None,
                 return_rate=None, deduction_rate=None, hold: UsdPayoutHold | None = None,
                 stress_from: date | None = None, advance_from: date | None = None,
                 advance_to: date | None = None, growth_from: date | None = None,
                 sales_percent: Callable[[date], int] | None = None,
                 debit_retry: tuple[int, int] | None = None) -> UsdBooks:
    """Inclusive period. Materialize a payout once; that same net books the bank credit.

    return_rate(order_day) and deduction_rate(payout_day) return Decimal shares; hold withholds one platform's payouts.
    stress_from cuts sales and starts high-cost borrowing; advance_from sells the top platform's payouts to an
    early-payout lender, so the settlement is paid out but the bank sees a smaller, earlier advance instead.
    The lender buys payouts settling through advance_to (default end).
    The seller's season_percent and, from growth_from on, growth_percent scale daily sales and inventory purchases.
    sales_percent(order_day) scales daily sales only (inventory purchases keep their pace).
    debit_retry=(installment no, business days) skips that installment's scheduled debit (lapsed debit authorization)
    and collects it later as an unmarked repayment debit, so the ledger allocates it to the oldest balance.
    """
    rng = random.Random(seed)
    meta = USD_V1.model_dump()
    balance = opening
    deposits = defaultdict(list)
    for s in pending:
        deposits[s.settled_on].append(s)
    txns, payouts, orders = [], [], []
    advances = defaultdict(list)
    advanced = max(seller.channel_percent, key=lambda c: c[1])[0] if advance_from else None
    stress_loans = 0
    retries: dict[date, int] = {}
    return_factor = {code: platform_share_factor(seller, PLATFORM_RETURN_PERCENT, code) for code, _ in seller.channel_percent}

    def is_advanced(s):
        return advanced == s.platform_code and advance_from <= s.settled_on <= (advance_to or end) and s.net_cents > 0

    def post(amount, description, code, *, platform=None, loan=None, item=None):
        nonlocal balance
        balance += amount
        txns.append(UsdTransaction(**meta, txn_id=f"usd-v1:{key}:{d}:{len(txns)}", booked_on=d,
                                  amount_cents=amount, balance_after_cents=balance, description=description,
                                  txn_type_code=code, platform_code=platform, loan_id=loan, scheduled_item_key=item))

    def scaled(amount):
        if seller.season_percent:
            amount = amount * seller.season_percent[d.month - 1] // 100
        if growth_from and d >= growth_from:
            amount = amount * seller.growth_percent // 100
        return amount

    d = start
    held_total, released = 0, False
    while d <= end:
        if d == start and principal:
            post(principal, "AMALend loan proceeds", "TRANSFER_IN", loan=loan_id)
            post(-principal * 3 // 4, f"{seller.supplier} inventory purchase", "TRANSFER_OUT", loan=loan_id)
        if is_business_day(d):
            daily = seller.weekly_sales_cents * rng.randint(90, 110) // 500
            if slump_on and d >= slump_on:
                daily = daily * SLUMP_SALES_PERCENT // 100
            if stress_from and d >= stress_from:
                daily = daily * STRESS_SALES_PERCENT // 100
            if sales_percent:
                daily = daily * sales_percent(d) // 100
            daily = scaled(daily)
            for platform, percent in seller.channel_percent:
                gross = daily * percent // 100
                rate = return_rate(d) if return_rate else seller.return_rate or BASE_RETURN_RATE
                returns = booked(gross * rate * return_factor[platform])
                orders.append(UsdOrderDay(**meta, order_on=d, platform_code=platform,
                                          gross_cents=gross, returns_cents=returns))
                paid_on = add_business_days(d, USD_PAYOUT_BUSINESS_DAYS[platform])
                settleable = gross - returns
                fee = booked(settleable * FEE[platform])
                deduction = booked(settleable * deduction_rate(paid_on)) if deduction_rate else 0
                s = UsdSettlement(**meta, settled_on=paid_on, platform_code=platform, gross_cents=settleable,
                                  fee_cents=fee, deduction_cents=deduction, net_cents=settleable - fee - deduction)
                deposits[paid_on].append(s)
                if is_advanced(s):
                    advances[max(d, paid_on - timedelta(days=ADVANCE_LEAD_DAYS))].append(
                        s.net_cents * ADVANCE_PERCENT // 100)
            for day in sorted(k for k in advances if k <= d):
                for amount in advances.pop(day):
                    post(amount, seller.advance_label or ADVANCE_DESCRIPTION, "TRANSFER_IN")
            if hold and held_total and not released and d >= hold.release_on:
                released = True
                deposits[d].insert(0, UsdSettlement(**meta, settled_on=d, platform_code=hold.platform_code,
                                                    gross_cents=0, fee_cents=0, released_cents=held_total,
                                                    net_cents=held_total))
            for s in deposits.pop(d, []):
                if (hold and s.platform_code == hold.platform_code and hold.held_from <= d <= hold.held_to
                        and s.net_cents > 0):
                    held_total += s.net_cents
                    s = UsdSettlement(**(s.model_dump() | {"held_cents": s.net_cents, "net_cents": 0}))
                payouts.append(s)
                if s.net_cents and not is_advanced(s):
                    post(s.net_cents, f"{USD_CHANNEL_NAMES[s.platform_code]} settlement", "PG_SETTLE",
                         platform=s.platform_code)
            if stress_from and d >= stress_from + timedelta(days=14 * stress_loans):
                post(seller.weekly_sales_cents * STRESS_PROCEEDS_PERCENT // 100,
                     f"{STRESS_LENDERS[stress_loans % len(STRESS_LENDERS)]} loan proceeds", "TRANSFER_IN")
                stress_loans += 1
            if slump_on and d >= slump_on:
                post(-(seller.weekly_sales_cents * SLUMP_AD_PERMILLE // 1000), "Marketplace ads", "AUTO_DEBIT")
            post(-scaled(seller.weekly_sales_cents * seller.inventory_percent // 500), f"{seller.supplier} inventory",
                 "TRANSFER_OUT")
            if d.weekday() == 4:
                for i in range(stress_loans):
                    post(-(seller.weekly_sales_cents * STRESS_REPAYMENT_PERMILLE // 1000),
                         f"{STRESS_LENDERS[i % len(STRESS_LENDERS)]} repayment", "AUTO_DEBIT")
                post(-(seller.weekly_sales_cents // 10), "Staff payroll", "TRANSFER_OUT")
                floor = seller.weekly_sales_cents * seller.owner_floor_percent // 100
                if balance > floor:
                    post(floor - balance, "Owner withdrawal", "TRANSFER_OUT")
            if installments and d in installments:
                number, amount = installments[d]
                if debit_retry and number == debit_retry[0]:
                    retries[add_business_days(d, debit_retry[1])] = amount
                elif balance >= amount:
                    post(-amount, "AMALend loan repayment", "AUTO_DEBIT", loan=loan_id, item=f"i{number}")
            if d in retries and balance >= retries[d]:
                post(-retries.pop(d), "AMALend loan repayment", "AUTO_DEBIT", loan=loan_id)
        d += timedelta(days=1)
    return UsdBooks(tuple(txns), tuple(payouts), tuple(orders),
                    tuple(s for day in sorted(deposits) for s in deposits[day]))
