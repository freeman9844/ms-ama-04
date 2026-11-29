"""평가·데모·부하용 seed 결정론적 합성 USD 마켓플레이스 셀러 데이터(엔진: mockapis.sellerdata.usd).

셀러 레버는 shared.sellers.UsdSeller에 있다. risk="stressed"는 기준일 STRESS_DAYS일 전부터 매출 하락·고비용 차입,
risk="assigned"는 기준일 ASSIGNED_DAYS일 전부터 주력 플랫폼 정산을 선정산업체에 양도한다.
"""

import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from shared.krcalendar import month_add
from mockapis.sellerdata.usd import business_reg_no, simulate_usd
from mockapis.sellerdata.usd_market import build_usd_market
from shared.contracts import USD_V1, StorePenalty, UsdTransaction
from shared.sellers import usd_seller
from shared.usd_source import UsdMarketplace, UsdOrderDay, UsdProfile, UsdSettlement, UsdTaxFiling

__all__ = ["UsdCase", "generate_usd_case"]

STRESS_DAYS = 60
ASSIGNED_DAYS = 90  # 기준일 90일 전부터 최대 플랫폼 정산을 선정산업체에 양도


@dataclass(frozen=True)
class UsdCase:
    profile: UsdProfile
    opening_balance_cents: int
    transactions: tuple[UsdTransaction, ...]
    pg_settlements: tuple[UsdSettlement, ...]
    tax_filings: tuple[UsdTaxFiling, ...]
    marketplace: UsdMarketplace
    pending: tuple[UsdSettlement, ...]
    orders: tuple[UsdOrderDay, ...]


def generate_usd_case(applicant_id: str, as_of: date, seed: int) -> UsdCase:
    seller = usd_seller(applicant_id)
    meta = USD_V1.model_dump()
    start = date(*month_add(as_of.year, as_of.month, -seller.history_months), 1)
    opening = 3 * seller.weekly_sales_cents
    offsets = {}
    if seller.offset_rise_days:
        rise_from = as_of - timedelta(days=seller.offset_rise_days)
        offsets["deduction_rate"] = lambda day: seller.offset_rise_rate if day >= rise_from else Decimal(0)
    books = simulate_usd(seller, applicant_id, start, as_of - timedelta(days=1), seed, opening,
                         stress_from=as_of - timedelta(days=STRESS_DAYS) if seller.risk == "stressed" else None,
                         advance_from=as_of - timedelta(days=ASSIGNED_DAYS) if seller.risk == "assigned" else None,
                         growth_from=as_of - timedelta(days=seller.growth_days) if seller.growth_days else None,
                         **offsets)
    profile = UsdProfile(**meta, applicant_id=applicant_id, business_name=seller.business_name,
                         representative_name=seller.representative, industry=seller.industry, region=seller.region,
                         business_age_months=seller.business_age_months,
                         business_reg_no=business_reg_no(random.Random(seed)))
    penalties = () if not seller.suspension_days_ago else (
        StorePenalty(platform=seller.channel_percent[0][0], occurred_on=as_of-timedelta(days=seller.suspension_days_ago),
                     kind="suspension"),)
    market = build_usd_market(seller, as_of, seed, books.orders, books.pending, penalties)
    filings = []
    for month in range(seller.history_months):
        begin = date(*month_add(start.year, start.month, month), 1)
        end = date(*month_add(begin.year, begin.month, 1), 1)
        declared = sum(s.net_cents for s in books.settlements if begin <= s.settled_on < end)
        declared = declared * seller.tax_declared_percent // 100
        filings.append(UsdTaxFiling(**meta, period_start=begin, period_end=end-timedelta(days=1),
                                    declared_revenue_cents=declared))
    return UsdCase(profile, opening, books.transactions, books.settlements, tuple(filings), market,
                   books.pending, books.orders)
