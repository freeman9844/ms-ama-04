"""데모·부하 신청자 구성(USD 장면 셀러·부하 격자)과 환경설정 로더."""

import os
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

from mockapis.postloan import UsdPostLoanFlow, generate_usd_postloan
from mockapis.synth import UsdCase, generate_usd_case
from shared.sellers import USD_SCENE_SELLER_IDS
from shared.krcalendar import next_business_day
from shared.segments import LOAD_GRID

KST = timezone(timedelta(hours=9), "KST")

# USD 장면 셀러 (applicant_id, seed). 장면 셀러 01~21은 seed 101~121, USD 전용 장면 셀러 22~29는 122~129.
USD_SCENE_SEEDS: tuple[tuple[str, int], ...] = tuple(zip(USD_SCENE_SELLER_IDS, range(101, 130), strict=True))
# 장면별 신청 금액(센트). 없으면 500_000. 시나리오 실행기가 쓴다.
SCENE_REQUEST_CENTS: dict[str, int] = {"seller-popup-29": 1_000_000}
POSTLOAN_SEED_OFFSET = 1000


def build_usd_cases(as_of: date) -> dict[str, UsdCase]:
    return {seller: generate_usd_case(seller, as_of, seed) for seller, seed in USD_SCENE_SEEDS}


class FlowStore:
    """기준일로 심사 장부·사후 흐름을 요청 시 생성하는 LRU 캐시. 장면 셀러와 부하 격자 신청자(load-*)를 안다."""

    def __init__(self, as_of: date, maxsize: int = 256) -> None:
        self._as_of = as_of
        # 대출은 영업일에 실행된다. 오케스트레이터가 첫 거래일로 상환 원장을 만들므로 시작일에 거래가 있어야 상환일이 맞는다.
        self._start = next_business_day(as_of)
        self._seeds = dict(USD_SCENE_SEEDS) | {a.applicant_id: a.seed for a in LOAD_GRID}
        self.usd_case = lru_cache(maxsize=maxsize)(self._usd_case)
        self.usd_flow = lru_cache(maxsize=maxsize)(self._usd_flow)

    def _usd_case(self, applicant_id: str) -> UsdCase | None:
        if applicant_id not in self._seeds:
            return None
        return generate_usd_case(applicant_id, self._as_of, self._seeds[applicant_id])

    def _usd_flow(self, applicant_id: str, loan_id: str, amount_cents: int, installment_cents: int,
                  tenor_months=None) -> UsdPostLoanFlow | None:
        case = self.usd_case(applicant_id)
        if case is None:
            return None
        return generate_usd_postloan(case, self._start, self._seeds[applicant_id] + POSTLOAN_SEED_OFFSET,
                                     loan_id=loan_id, amount_cents=amount_cents, installment_cents=installment_cents,
                                     tenor_months=tenor_months)


def load_secret(env: Mapping[str, str] = os.environ) -> bytes:
    value = env.get("MOCK_CONSENT_SECRET", "")
    if len(value) < 32:
        raise RuntimeError("MOCK_CONSENT_SECRET는 32자 이상이어야 한다")
    return value.encode()


def resolve_as_of(env: Mapping[str, str] = os.environ, now: datetime | None = None) -> date:
    if raw := env.get("MOCK_AS_OF"):
        return date.fromisoformat(raw)
    return (now or datetime.now(KST)).astimezone(KST).date()
