from datetime import date, timedelta

import pytest

from shared.krcalendar import is_business_day
from shared.repayment import due_dates, usd_installments

START = date(2026, 11, 2)


def test_due_dates_for_demo_start():
    # 12/2(수), 1/1 공휴일 → 1/4(월), 1/31(일)은 범위(1/31) 안이지만 다음 영업일 2/1이 넘쳐 앞 영업일 1/29(금)
    assert due_dates(START, 91) == [date(2026, 12, 2), date(2027, 1, 4), date(2027, 1, 29)]


def test_due_dates_short_ranges():
    assert due_dates(START, 30) == []
    assert due_dates(START, 31) == [date(2026, 12, 2)]


@pytest.mark.parametrize("start", [date(2026, 1, 5) + timedelta(weeks=k) for k in range(52)])
def test_three_business_dues_inside_range(start):
    dues = due_dates(start, 91)
    assert len(dues) == 3 and dues == sorted(set(dues))
    assert all(is_business_day(d) and start < d <= start + timedelta(days=90) for d in dues)


@pytest.mark.parametrize("months", [3, 4, 6, 9, 12])
def test_usd_installments_cover_new_and_stored_tenors(months):
    dues = usd_installments(START, 1_000_000, months)
    assert len(dues) == months and sum(c for _, c in dues) == 1_000_000
    assert [d for d, _ in dues] == sorted({d for d, _ in dues})
    if months == 12:
        # 26주 재생 안의 6회차까지는 6개월 대출과 날짜가 같다.
        assert [d for d, _ in dues[:6]] == [d for d, _ in usd_installments(START, 1_000_000, 6)]
    with pytest.raises(ValueError):
        usd_installments(START, 1_000_000, 13)
    with pytest.raises(ValueError):
        usd_installments(START, 1_000_000, 2)
