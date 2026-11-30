from datetime import date

import pytest

from shared.krcalendar import (
    CHUSEOK,
    add_business_days,
    festival_days,
    holidays,
    is_business_day,
    month_add,
    next_business_day,
    previous_business_day,
)


@pytest.mark.parametrize(
    ("day", "business"),
    [
        (date(2026, 9, 24), False),  # 추석 연휴
        (date(2026, 9, 25), False),  # 추석
        (date(2026, 10, 5), False),  # 개천절 대체공휴일
        (date(2026, 5, 1), False),  # 노동절(2026년부터 공휴일)
        (date(2025, 5, 1), True),
        (date(2026, 7, 17), False),  # 제헌절(2026년부터 공휴일)
        (date(2026, 2, 17), False),  # 설날
        (date(2026, 10, 6), True),
        (date(2026, 10, 10), False),  # 토요일
        (date(2029, 2, 13), True),  # 표 밖 연도는 고정 공휴일만 쓴다
        (date(2029, 3, 1), False),
    ],
)
def test_business_days(day, business):
    assert is_business_day(day) is business


def test_business_day_arithmetic_skips_chuseok():
    assert next_business_day(date(2026, 10, 3)) == date(2026, 10, 6)
    assert next_business_day(date(2026, 10, 6)) == date(2026, 10, 6)
    assert previous_business_day(date(2026, 9, 26)) == date(2026, 9, 23)
    assert add_business_days(date(2026, 9, 18), 5) == date(2026, 9, 29)
    assert add_business_days(date(2026, 9, 18), 0) == date(2026, 9, 18)


def test_festival_days_are_holidays():
    for year, chuseok in CHUSEOK.items():
        assert chuseok in holidays(year)
        assert chuseok in festival_days(year)
    assert festival_days(2029) == ()


def test_month_add_crosses_year_boundaries():
    assert month_add(2026, 11, 2) == (2027, 1)
    assert month_add(2026, 1, -1) == (2025, 12)
    assert month_add(2026, 6, 0) == (2026, 6)
