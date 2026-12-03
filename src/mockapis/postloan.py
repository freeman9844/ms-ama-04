"""대출 실행 이후 182일(26주) USD 계좌 흐름·정산 원장·주간 마켓 스냅샷 합성(조기경보 재생용, seed 결정론적).

`generate_usd_postloan`이 심사 때와 같은 셀러 엔진(`simulate_usd`)에 원인별 훅을 얹어 만든다(USD_POSTLOAN_SCENARIOS):
매출 부진(4주차 주문 1/4), 정산 보류(주력 플랫폼 지급을 15~42일 보류 후 일괄 해제, held_cents·released_cents),
반품 급증(3~8주차 반품률 18%), 비용 증가(3주차부터 정산 공제 8%). 나머지 셀러는 STABLE(정상 영업)이다.
선지급 시나리오(ADVANCE_AFTER_LOAN): 3주차부터 주력 플랫폼 정산을 선지급 업체가 대신 받고 계좌에는 "Marketplace payout"
입금으로만 남는다(정산 원장은 그대로). 마켓 블립(MARKET_BLIP): 장부는 그대로고 마켓 취소율만 한 주 튄다.
선행 일수 백테스트 전용(셀러에 배정하지 않음): 점진 매출 감소(SALES_DECLINE, 3주차부터 매주 주문 6%p씩, 40%에서 멈춤),
지급 유보(PAYOUT_FREEZE, 3주차부터 주력 플랫폼 지급 90일 유보). `onset_shift`는 모든 충격 시점을 같은 일수만큼 늦춘다.
출금 동의 누락(MISSED_DEBIT): 자금 문제가 아닌 운영 장애로 1회차 자동이체만 빠지고 5영업일 뒤 다시 출금된다.
추심 단계 자율(어려움 신호 없는 첫 미납 → 사전 승인 문구 자동 발송) 데모 장면이며, 조기경보 백테스트에서는 뺀다.
- 상환: 30일 주기 상환일(`shared.repayment.due_dates`) 또는 상환 기간(`tenor_months`)의 원리금 일정. 기준일은 흐름의
  첫 거래일이다(오케스트레이터가 같은 기준으로 원장을 만든다).
- 원장·주문은 대출 전 8주(PRE_LOAN_DAYS)부터 남겨 기준선을 만들 수 있게 한다. 흐름은 지난해 같은 시기 주문
  (`prior_year_orders`, 날짜는 원본 그대로, 364일을 더해 쓴다)도 싣는다.
- 정산 원장에는 흐름 끝까지 들어온 주문 가운데 끝 뒤(플랫폼 지급 지연 이내)에 지급될 정산도 남긴다. 계좌·주문은
  끝에서 자른다. 그래야 마지막 몇 주의 정산 예정액과 28일 잔액 전망이 데이터 경계에서 0으로 꺼지지 않는다.
탐지는 `agents.usd_monitoring.observe_usd`가 원장 임계값으로 한다.
"""

from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from mockapis.synth import UsdCase
from mockapis.sellerdata.usd import BASE_RETURN_RATE, UsdPayoutHold, simulate_usd
from mockapis.sellerdata.usd_market_flow import MarketHooks, build_usd_market_flow
from shared.contracts import StorePenalty, UsdTransaction
from shared.sellers import usd_seller
from shared.usd_source import UsdMarketWeek, UsdOrderDay, UsdSettlement
from shared.money import MIN_REQUEST_CENTS, MAX_REQUEST_CENTS
from shared.krcalendar import next_business_day
from shared.repayment import due_dates

POSTLOAN_DAYS = 182  # 26주(agents.monitoring.WEEKS × 7). 6개월 상환의 6회차까지 들어온다
PRE_LOAN_DAYS = 56  # 원장 기준선용 대출 전 8주(심사 때 장부에서 가져온다)

# USD 사후 시나리오(usd-v1) 파라미터. 원인 배정은 FlowScenario 아래 USD_POSTLOAN_SCENARIOS.
USD_SLUMP_ONSET_DAY = 21
USD_ONSET_DAY = 14
USD_HOLD_TO_DAY = 41  # 주력 플랫폼(비중 최대) 지급을 이 날까지 보류하고
USD_HOLD_RELEASE_DAY = 44  # 이 날 이후 첫 영업일에 한꺼번에 푼다
USD_RETURN_TO_DAY = 55
USD_RETURN_SPIKE_RATE = Decimal(".18")
USD_RETURN_CALM_RATE = Decimal(".06")
USD_COST_DEDUCTION_RATE = Decimal(".08")  # 플랫폼 광고·풀필먼트 비용이 정산에서 공제된다
USD_POSTLOAN_ADVANCE_DAY = 14  # 이 날부터 주력 플랫폼 정산을 선지급 업체가 가져간다
USD_POSTLOAN_ADVANCE_LABEL = "Marketplace payout"  # 계좌에는 플랫폼 정산처럼 보이는 적요로 들어온다
PRIOR_YEAR_DAYS = 364  # 52주: 요일이 같다
PRIOR_YEAR_LEAD_DAYS = 21  # 지난해 같은 시점의 대출 전 3주도 함께 준다

# USD 주간 마켓 스냅샷 훅(build_usd_market_flow). Task 7이 조정할 수 있는 출발 값이다.
USD_MARKET_LEAD_DAY = 7  # 정산 보류·블립의 취소율 상승은 대출 시작 이 날부터 반영한다
USD_CANCEL_RISE_MULT = 3.0  # 취소율 배수(정산 보류). 뷰티 업종처럼 기준 취소율이 낮은 셀러도
# base+0.02 문턱을 넘도록 브리프 기본값(2.5)에서 조정했다(Task 1 자체 조정, Task 7이 다시 볼 수 있다)
USD_RATING_DROP = -0.3  # 반품 급증 때 주력 플랫폼 평점 변화
USD_RATING_FROM_DAY = 21  # 평점 하락 시작일
USD_GRADE_DOWN_DAY = 28  # 매출 부진 때 등급이 한 단계 내려가는 날
USD_BLIP_DAYS = (35, 41)  # 마켓 블립이 지속되는 구간(포함)
USD_BLIP_CANCEL_MULT = 3.5  # 블립 주 취소율 배수. 기준 취소율이 낮은 뷰티 셀러도 점수 85 아래로 분명히 내려가게 한다
# 백테스트 전용 미납 유도 시나리오
USD_DECLINE_STEP_PERCENT = 6  # 점진 매출 감소: 충격 뒤 매주 주문이 평소의 6%p씩 줄고
USD_DECLINE_FLOOR_PERCENT = 40  # 이 비율에서 멈춘다
USD_DECLINE_GRADE_PERCENT = 70  # 주문이 이 비율 아래로 내려가면 주력 플랫폼 등급이 한 단계 내려간다
USD_FREEZE_DAYS = 90  # 지급 유보: 주력 플랫폼 지급을 이 일수만큼 묶었다가 사흘 뒤 푼다
# 출금 동의 누락(MISSED_DEBIT): 1회차 자동이체가 빠지고, 이 영업일 수 뒤 다시 출금된다(잔액은 건강하다)
USD_DEBIT_RETRY_INSTALLMENT = 1
USD_DEBIT_RETRY_BUSINESS_DAYS = 5


class FlowScenario(StrEnum):
    STABLE = "stable"
    SALES_SLUMP = "sales_slump"
    SETTLEMENT_HOLD = "settlement_hold"
    RETURN_SPIKE = "return_spike"
    COST_SURGE = "cost_surge"
    ADVANCE_AFTER_LOAN = "advance_after_loan"
    MARKET_BLIP = "market_blip"  # 장부는 그대로고 마켓 취소율만 한 주 튄다
    SALES_DECLINE = "sales_decline"  # 백테스트 전용: 주문이 매주 조금씩 줄어든다
    PAYOUT_FREEZE = "payout_freeze"  # 백테스트 전용: 주력 플랫폼이 지급을 90일 유보한다
    MISSED_DEBIT = "missed_debit"  # 운영 장애: 1회차 자동이체만 빠지고 한 주 뒤 다시 출금된다(경보 대상 아님)

    @classmethod
    def _missing_(cls, value: object) -> "FlowScenario | None":
        return cls.SALES_SLUMP if value == "stacking" else None  # 옛 재생 문서 호환(2026-11-11)


# USD 사후 시나리오: 업종이 다른 건강 셀러 네 곳이 원인 하나씩을 맡고, USD 전용 장면 둘과 출금 누락 장면 하나가 더해진다.
# 나머지는 STABLE.
USD_POSTLOAN_SCENARIOS: dict[str, FlowScenario] = {
    "seller-dailylook-01": FlowScenario.SALES_SLUMP,
    "seller-gearstore-06": FlowScenario.SETTLEMENT_HOLD,
    "seller-linen-10": FlowScenario.RETURN_SPIKE,
    "seller-tangerine-15": FlowScenario.COST_SURGE,
    "seller-snackbox-22": FlowScenario.ADVANCE_AFTER_LOAN,
    "seller-tint-17": FlowScenario.MARKET_BLIP,
    "seller-petcare-16": FlowScenario.MISSED_DEBIT,
}


@dataclass(frozen=True)
class UsdPostLoanFlow:
    start: date
    end: date
    scenario: FlowScenario
    transactions: tuple[UsdTransaction, ...]
    orders: tuple[UsdOrderDay, ...]
    pg_settlements: tuple[UsdSettlement, ...]
    # Case orders from start - 21d - 364d to end - 364d, dates unshifted; consumers add 364 days.
    prior_year_orders: tuple[UsdOrderDay, ...] = ()
    market_weeks: tuple[UsdMarketWeek, ...] = ()


def generate_usd_postloan(case: UsdCase, start: date, seed: int, *, loan_id: str, amount_cents: int,
                          installment_cents: int, tenor_months: int | None = None,
                          scenario: FlowScenario | None = None, days: int = POSTLOAN_DAYS,
                          onset_shift: int = 0) -> UsdPostLoanFlow:
    """`scenario`·`days`·`onset_shift`는 조기경보 선행 일수 백테스트가 셀러에 원인을 바꿔 얹고, 기간을 늘리고,
    충격 시점을 늦출 때만 쓴다."""
    if (not loan_id or type(amount_cents) is not int or not MIN_REQUEST_CENTS <= amount_cents <= MAX_REQUEST_CENTS
            or type(installment_cents) is not int or not 0 < installment_cents <= amount_cents):
        raise ValueError("Invalid USD loan terms")
    if type(days) is not int or days < POSTLOAN_DAYS:
        raise ValueError(f"days must be an int >= {POSTLOAN_DAYS}")
    if type(onset_shift) is not int or not 0 <= onset_shift < days:
        raise ValueError("onset_shift must be an int in [0, days)")
    start = next_business_day(start)
    if start != next_business_day(case.transactions[-1].booked_on + timedelta(days=1)):
        raise ValueError("USD flow start must be contiguous with the account history")
    end = start + timedelta(days=days-1)
    seller_id = case.profile.applicant_id
    if scenario is None:
        scenario = USD_POSTLOAN_SCENARIOS.get(seller_id, FlowScenario.STABLE)
    installments = {day: (i, installment_cents) for i, day in enumerate(due_dates(start, days), 1)}
    if tenor_months is not None:
        from shared.repayment import usd_installments
        dues = usd_installments(start, amount_cents, tenor_months)
        if dues[0][1] != installment_cents:
            raise ValueError("Installment does not match loan terms")
        installments = {day: (i, a) for i, (day, a) in enumerate(dues, 1)}
    seller = usd_seller(seller_id)
    if scenario is FlowScenario.ADVANCE_AFTER_LOAN:
        seller = replace(seller, advance_label=USD_POSTLOAN_ADVANCE_LABEL)
    shock = start + timedelta(days=onset_shift)  # 시나리오 훅의 기준일. 대출·상환은 start 그대로다
    hooks = _usd_scenario(scenario, seller, shock)
    books = simulate_usd(seller, f"{seller_id}:{loan_id}", start, end, seed,
                         case.transactions[-1].balance_after_cents, pending=case.pending,
                         loan_id=loan_id, principal=amount_cents, installments=installments,
                         growth_from=start if seller.growth_days else None, **hooks)
    baseline = start - timedelta(days=PRE_LOAN_DAYS)
    year = timedelta(days=PRIOR_YEAR_DAYS)
    prior_from, prior_to = start - timedelta(days=PRIOR_YEAR_LEAD_DAYS) - year, end - year
    orders = tuple(o for o in case.orders if baseline <= o.order_on < start) + books.orders
    pg_settlements = (tuple(s for s in case.pg_settlements if baseline <= s.settled_on < start) + books.settlements
                      + _payout_tail(books.pending, end, hooks.get("hold")))
    market_weeks = ()
    if case.marketplace is not None:
        market_weeks = build_usd_market_flow(
            case.marketplace, start, orders, pg_settlements, _usd_market_hooks(scenario, seller, shock),
            seed=seed, industry=seller.industry).weeks
    return UsdPostLoanFlow(start, end, scenario, books.transactions, orders, pg_settlements,
                           tuple(o for o in case.orders if prior_from <= o.order_on <= prior_to), market_weeks)


def _main_platform(seller) -> str:
    """Main-share channel for one seller (same channel `build_usd_market` indexes as `platforms[0]`)."""
    return max(seller.channel_percent, key=lambda c: c[1])[0]


def _payout_tail(pending: tuple[UsdSettlement, ...], end: date,
                 hold: UsdPayoutHold | None) -> tuple[UsdSettlement, ...]:
    """Payouts for orders through `end` that settle after it (up to each platform's payout lag). The PG ledger
    already lists them, so the last weeks' pending settlements and scheduled payouts do not fall to zero at the
    data edge. A payout inside a hold window stays held, as `simulate_usd` would book it."""
    tail = []
    for s in pending:
        if s.settled_on <= end:
            continue
        if hold and s.platform_code == hold.platform_code and hold.held_from <= s.settled_on <= hold.held_to \
                and s.net_cents > 0:
            s = s.model_copy(update={"held_cents": s.net_cents, "net_cents": 0})
        tail.append(s)
    return tuple(tail)


def _decline_percent(onset: date):
    def sales_percent(d: date) -> int:
        if d < onset:
            return 100
        return max(USD_DECLINE_FLOOR_PERCENT, 100 - USD_DECLINE_STEP_PERCENT * ((d - onset).days // 7 + 1))
    return sales_percent


def _usd_scenario(scenario: FlowScenario, seller, start: date) -> dict:
    """simulate_usd hooks for one cause. Hold, returns and costs start in week 3 (day 14);
    the sales slump starts in week 4. `start` is the shock base (loan start + onset_shift)."""
    onset = start + timedelta(days=USD_ONSET_DAY)
    if scenario is FlowScenario.SALES_SLUMP:
        return {"slump_on": start + timedelta(days=USD_SLUMP_ONSET_DAY)}
    if scenario is FlowScenario.SETTLEMENT_HOLD:
        return {"hold": UsdPayoutHold(_main_platform(seller), onset, start + timedelta(days=USD_HOLD_TO_DAY),
                                      start + timedelta(days=USD_HOLD_RELEASE_DAY))}
    if scenario is FlowScenario.RETURN_SPIKE:
        spike_to = start + timedelta(days=USD_RETURN_TO_DAY)

        def return_rate(d: date) -> Decimal:
            if d < onset:
                return BASE_RETURN_RATE
            return USD_RETURN_SPIKE_RATE if d <= spike_to else USD_RETURN_CALM_RATE
        return {"return_rate": return_rate}
    if scenario is FlowScenario.COST_SURGE:
        return {"deduction_rate": lambda d: USD_COST_DEDUCTION_RATE if d >= onset else Decimal(0)}
    if scenario is FlowScenario.SALES_DECLINE:
        return {"sales_percent": _decline_percent(onset)}
    if scenario is FlowScenario.PAYOUT_FREEZE:
        return {"hold": UsdPayoutHold(_main_platform(seller), onset, onset + timedelta(days=USD_FREEZE_DAYS - 1),
                                      onset + timedelta(days=USD_FREEZE_DAYS + 2))}
    if scenario is FlowScenario.ADVANCE_AFTER_LOAN:
        # The lender keeps buying payouts that settle after the 26 weeks, so the last week still gets its advances.
        return {"advance_from": start + timedelta(days=USD_POSTLOAN_ADVANCE_DAY), "advance_to": date.max}
    if scenario is FlowScenario.MISSED_DEBIT:
        return {"debit_retry": (USD_DEBIT_RETRY_INSTALLMENT, USD_DEBIT_RETRY_BUSINESS_DAYS)}
    return {}


def _usd_market_hooks(scenario: FlowScenario, seller, start: date) -> MarketHooks:
    """build_usd_market_flow hooks for one cause. Only touches the main platform's weekly snapshot;
    the ledger/books hooks above are untouched, so MARKET_BLIP looks like STABLE in `_usd_scenario`."""
    if scenario is FlowScenario.SETTLEMENT_HOLD:
        rise_from, rise_to = start + timedelta(days=USD_MARKET_LEAD_DAY), start + timedelta(days=USD_HOLD_RELEASE_DAY)
        warn_on = start + timedelta(days=USD_ONSET_DAY)
        return MarketHooks(
            cancel_mult=lambda d: USD_CANCEL_RISE_MULT if rise_from <= d < rise_to else 1.0,
            penalties=(StorePenalty(platform=_main_platform(seller), occurred_on=warn_on, kind="warning"),))
    if scenario is FlowScenario.RETURN_SPIKE:
        drop_from, drop_to = start + timedelta(days=USD_RATING_FROM_DAY), start + timedelta(days=USD_RETURN_TO_DAY)
        return MarketHooks(rating_delta=lambda d: USD_RATING_DROP if drop_from <= d <= drop_to else 0.0)
    if scenario is FlowScenario.SALES_SLUMP:
        down_from = start + timedelta(days=USD_GRADE_DOWN_DAY)
        return MarketHooks(grade_steps=lambda d: 1 if d >= down_from else 0)
    if scenario is FlowScenario.SALES_DECLINE:
        percent = _decline_percent(start + timedelta(days=USD_ONSET_DAY))
        return MarketHooks(grade_steps=lambda d: 1 if percent(d) < USD_DECLINE_GRADE_PERCENT else 0)
    if scenario is FlowScenario.PAYOUT_FREEZE:
        return MarketHooks(penalties=(StorePenalty(platform=_main_platform(seller),
                                                   occurred_on=start + timedelta(days=USD_ONSET_DAY), kind="warning"),))
    if scenario is FlowScenario.MARKET_BLIP:
        blip_from = start + timedelta(days=USD_BLIP_DAYS[0])
        blip_to = start + timedelta(days=USD_BLIP_DAYS[1])
        return MarketHooks(cancel_mult=lambda d: USD_BLIP_CANCEL_MULT if blip_from <= d <= blip_to else 1.0)
    return MarketHooks()
