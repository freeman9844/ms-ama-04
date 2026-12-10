import threading
import time
from collections import defaultdict
from datetime import date

import pytest

from agents.data_assembly import build_pseudonymizer
from console.system_quality import QualityInputs
from shared.contracts import USD_V1, UsdTransaction
from shared.usd_source import UsdProfile

KEY = b"console-test-pseudonym-key-0123456789"
USD = USD_V1.model_dump()
PROFILE = UsdProfile(
    **USD, applicant_id="seller-dailylook-01", business_name="빈스카페", business_reg_no="123-45-67890",
    representative_name="김대표", industry="cafe", region="서울", business_age_months=48,
)
TXNS = [
    UsdTransaction(**USD, txn_id="t1", booked_on=date(2026, 9, 1), amount_cents=-250_000, balance_after_cents=1_000_000,
                   description="급여 이직원", txn_type_code="TRANSFER_OUT"),
    UsdTransaction(**USD, txn_id="t2", booked_on=date(2026, 9, 2), amount_cents=-100_000, balance_after_cents=900_000,
                   description="김대표 개인이체", txn_type_code="TRANSFER_OUT"),
    UsdTransaction(**USD, txn_id="t3", booked_on=date(2026, 9, 3), amount_cents=500_000, balance_after_cents=1_400_000,
                   description="카드매출 정산", txn_type_code="CARD_SETTLE"),
]
USD_TXNS = TXNS


GATE_TIMEOUT_S = 5.0


class FakeSource:
    """gates[name]이 있으면 logs(name)는 그 Event가 열릴 때까지 막힌다(느린 조회). entered[name]은 진입 시 열린다."""

    def __init__(self, logs=None, resources=None, fail=(), gates=None, quality=None):
        self.rows, self.res, self.fail, self.calls = logs or {}, resources or [], set(fail), []
        self.gates: dict[str, threading.Event] = gates or {}
        self.entered: defaultdict[str, threading.Event] = defaultdict(threading.Event)
        self.spans: dict[str, list] = {}
        self.quality = quality

    def release(self):
        for gate in self.gates.values():
            gate.set()

    def resources(self):
        if "resources" in self.fail:
            raise RuntimeError("arm down")
        return self.res

    def logs(self, name, kql, timespan):
        self.calls.append(name)
        self.spans.setdefault(name, []).append(timespan)
        self.entered[name].set()
        gate = self.gates.get(name)
        if gate is not None and not gate.wait(GATE_TIMEOUT_S):
            raise RuntimeError(f"{name} gate never released")
        if name in self.fail:
            raise RuntimeError(f"{name} failed")
        return self.rows.get(name, [])

    def cosmos_quality(self, since):
        if "cosmos" in self.fail:
            raise RuntimeError("cosmos down")
        return self.quality or QualityInputs()


def wait_until(pred, timeout=GATE_TIMEOUT_S):
    """조건이 참이 될 때까지 짧게 폴링한다. 시간 가정이 아니라 상한이다."""
    deadline = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.01)


def mask(text: str) -> str:
    return build_pseudonymizer(KEY, PROFILE, TXNS).mask(text)


class FakeRaw:
    def __init__(self, blobs: dict[tuple[str, str], object] | None = None):
        self.blobs = blobs if blobs is not None else {
            ("consent-c-1", "profile.json"): PROFILE.model_dump(mode="json"),
            ("consent-c-1", "transactions.json"): [t.model_dump(mode="json") for t in TXNS],
        }
        self.reads: list[tuple[str, str]] = []

    def get_json(self, container: str, name: str):
        self.reads.append((container, name))
        return self.blobs.get((container, name))


def make_doc(status: str = "awaiting_officer", **overrides) -> dict:
    doc = {
        "id": "app-1",
        "application_id": "app-1",
        "applicant_id": "seller-dailylook-01",
        "requested_amount_krw": 30_000_000,
        "requested_tenor_months": 12,
        "status": status,
        "received_at": "2026-10-31T09:00:00+09:00",
        "updated_at": "2026-10-31T09:02:00+09:00",
        "timeline": [
            {"status": "received", "at": "2026-10-31T09:00:00+09:00"},
            {"status": "awaiting_officer", "at": "2026-10-31T09:02:00+09:00"},
        ],
        "consent": {"consent_id": "c-1", "scopes": ["account", "tax", "pg"], "expires_at": "2027-01-29T09:00:00+09:00"},
        "underwriting": {
            "features": {"dscr": 1.8, "avg_monthly_inflow_krw": 42_000_000, "industry": "cafe"},
            "signals": {"owner_draw_ratio": 0.1},
            "flags": [],
            "monthly": [{"month": "2026-09", "revenue": 40_000_000, "operating_out": 30_000_000,
                         "debt_service": 1_000_000, "owner_draw": 1_000_000}],
            "classification": None,
            "category_overrides": {},
        },
        "policy": {
            "application_id": "app-1", "decision": "eligible", "max_amount_krw": 20_000_000, "rate_band": "B",
            "reason_codes": [{"code": "R101", "message": "DSCR 충족", "field": "dscr", "observed": 1.8,
                              "threshold": 1.25}],
            "rules_version": "2026.11-v1",
        },
        "assessment": {
            "application_id": "app-1",
            "schema_version": "2", "recommendation": "decline",
            "summary": mask("빈스카페(대표 김대표)는 계절성이 있다"),
            "claims": [
                {"text": mask("김대표 개인이체가 월 100만원이다"), "metric_ids": ["M:dscr", "M:unknown"],
                 "txn_ids": ["t2"]},
                {"text": "DSCR 1.8로 정책 기준을 넘는다", "metric_ids": ["S:2026-09:index", "P:R101:threshold"],
                 "txn_ids": []},
            ],
            "counterfactuals": [],
            "review": {"passed": True, "rounds": 1, "issues": []},
            "models": {"analyst": "gpt-5.4", "reviewer": "gpt-5.4-mini"},
        },
        "flags": [],
        "sla": {"hours": 24, "deadline": "2026-11-01T09:00:00+09:00", "escalated": False},
        "decision_attempts": [],
        "officer_decision": None,
        "error": None,
    }
    doc.update(overrides)
    return doc


def make_usd_doc(status: str = "awaiting_officer", **overrides) -> dict:
    """make_doc과 같은 건을 USD 상품 문서로. 금액은 센트다."""
    doc = make_doc(status)
    del doc["requested_amount_krw"]
    doc.update(USD, requested_amount_cents=800_000, requested_tenor_months=6)
    uw = doc["underwriting"]
    uw["features"] = dict(USD, application_id="app-1", dscr=1.8, cash_buffer_days=45, revenue_volatility=0.2,
                          tax_bank_match_ratio=0.95, months_of_history=12, business_age_months=48, industry="cafe",
                          region="Seoul", avg_monthly_inflow_cents=900_000, requested_amount_cents=800_000,
                          requested_tenor_months=6)
    uw["signals"] = {"owner_draw_ratio": 0.1, "new_installment_cents": 140_000}
    uw["monthly"] = [{"month": "2026-09", "revenue_cents": 900_000, "operating_out_cents": 600_000,
                      "debt_service_cents": 20_000, "owner_draw_cents": 20_000}]
    doc["policy"] = dict(USD, application_id="app-1", rules_version="usd-v1", decision="eligible",
                         max_amount_cents=600_000, rate_band="B", reason_codes=[
                             {"code": "R101", "message": "DSCR 충족", "field": "dscr", "observed": 1.8,
                              "threshold": 1.25}])
    doc["assessment"] = {**doc["assessment"], **USD}
    doc.update(overrides)
    return doc


def make_usd_raw() -> "FakeRaw":
    return FakeRaw({
        ("consent-c-1", "profile.json"): {**PROFILE.model_dump(mode="json"), **USD},
        ("consent-c-1", "transactions.json"): [t.model_dump(mode="json") for t in USD_TXNS],
    })


@pytest.fixture
def raw():
    return FakeRaw()


@pytest.fixture
def usd_raw():
    return make_usd_raw()


@pytest.fixture
def key():
    return KEY


@pytest.fixture
def korean():
    # 원문이 영어이므로 한국어 라벨을 단언하는 단위 테스트는 한국어 로케일에서 돌린다.
    from console import i18n

    with i18n.use("ko"):
        yield


@pytest.fixture(name="make_doc")
def make_doc_fixture():
    return make_doc


@pytest.fixture(name="make_usd_doc")
def make_usd_doc_fixture():
    return make_usd_doc


@pytest.fixture(name="fake_raw")
def fake_raw_fixture():
    return FakeRaw


@pytest.fixture(name="mask")
def mask_fixture():
    return mask


@pytest.fixture(name="raw_txns")
def raw_txns_fixture():
    return [t.model_dump(mode="json") for t in TXNS]


@pytest.fixture(name="raw_profile")
def raw_profile_fixture():
    return PROFILE.model_dump(mode="json")
