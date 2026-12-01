"""상환 스케줄 공유 규칙(스펙 §3.1). Mock 사후 흐름과 오케스트레이터 원장이 같은 상환일을 쓴다."""

from datetime import date, timedelta

from shared.krcalendar import next_business_day, previous_business_day

LENDER_DEBIT = "에이엠에이렌딩 대출상환"
LENDER_CREDIT = "에이엠에이렌딩 대출실행"  # 자체 대출금 입금(사후 재생 1일차). 신규 차입으로 세지 않는다(2026-11-11)
USD_DEBIT = "AMALend loan repayment"
CYCLE_DAYS = 30
REMINDER_DAYS = 3


def due_dates(start: date, days: int) -> list[date]:
    """start부터 days일 범위 안의 상환일. 휴일이면 다음 영업일, 범위를 넘으면 앞 영업일."""
    last = start + timedelta(days=days - 1)
    out: list[date] = []
    k = 1
    while (d := start + timedelta(days=CYCLE_DAYS * k)) <= last:
        due = next_business_day(d)
        out.append(due if due <= last else previous_business_day(d))
        k += 1
    return out


def usd_installments(start: date, principal: int, months: int) -> list[tuple[date, int]]:
    from shared.contracts import MAX_TENOR_MONTHS, READ_MIN_TENOR_MONTHS
    from shared.money import MAX_REQUEST_CENTS, MIN_REQUEST_CENTS

    if (type(months) is not int or not READ_MIN_TENOR_MONTHS <= months <= MAX_TENOR_MONTHS
            or type(principal) is not int or not MIN_REQUEST_CENTS <= principal <= MAX_REQUEST_CENTS):
        raise ValueError("Invalid USD principal or tenor")
    base, remainder = divmod(principal, months)
    # Dues 1-3 keep the 13-week window's roll-back rule and dues 4-6 the 26-week one, so older ledgers keep
    # their dates and the 26-week replay sees six installments for every tenor. A longer loan's later dues
    # fall after the replay and stay scheduled.
    end = months * CYCLE_DAYS + 1
    dates = due_dates(start, 91)[:months] + due_dates(start, min(end, 181))[3:] + due_dates(start, end)[6:]
    return [(d, base + (remainder if n == months else 0)) for n, d in enumerate(dates, 1)]
