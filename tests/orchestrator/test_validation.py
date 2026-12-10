import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from journey.entry import handle_start
from journey.models import UsdOfficerDecision, UsdStartRequest
from journey.orchestration import JOURNEY_VERSION
from journey.validation import parse_start_request, validate_officer_decision
from shared.contracts import USD_V1

USD = USD_V1.model_dump()
ELIGIBLE = {**USD, "decision": "eligible", "max_amount_cents": 800_000}
REFER = {**USD, "decision": "refer", "max_amount_cents": 800_000}
INELIGIBLE = {**USD, "decision": "ineligible", "max_amount_cents": 0}


def d(**kw):
    return {**USD, "officer_id": "officer-1", **kw}


@pytest.mark.parametrize(
    ("raw", "policy", "error"),
    [
        ("approve", ELIGIBLE, "invalid_payload"),
        (d(decision="approve", amount_cents=10_000, extra=1), ELIGIBLE, "invalid_payload"),
        ({"officer_id": "officer-1", "decision": "approve", "amount_cents": 500_000}, ELIGIBLE, "invalid_payload"),
        (d(decision="approve", amount_cents=500_000), {**ELIGIBLE, "currency": "KRW"}, "invalid_payload"),
        (d(decision="approve", amount_cents=500_000), INELIGIBLE, "override_required"),
        (d(decision="approve", amount_cents=500_000), None, "override_required"),
        (d(decision="approve", amount_cents=500_000, policy_override=True), INELIGIBLE, "reason_required"),
        (d(decision="approve", policy_override=True, reason="소명"), None, "amount_required"),
        (d(decision="approve", amount_cents=1_000_001, policy_override=True, reason="소명"), INELIGIBLE,
         "invalid_payload"),
        (d(decision="conditional", amount_cents=300_000, policy_override=True, reason="소명",
           conditions=["월별 매출 보고"]), INELIGIBLE, "conditional_retired"),
        (d(decision="approve"), ELIGIBLE, "amount_required"),
        (d(decision="approve", amount_cents=800_001), ELIGIBLE, "amount_exceeds_policy"),
        (d(decision="conditional", amount_cents=500_000, conditions=["월별 매출 보고"]), ELIGIBLE,
         "conditional_retired"),
        (d(decision="approve", amount_cents=500_000), REFER, "reason_required"),
        (d(decision="decline"), INELIGIBLE, "reason_required"),
    ],
)
def test_rejects_invalid_decisions(raw, policy, error):
    assert validate_officer_decision(raw, policy) == (None, error)


@pytest.mark.parametrize(
    ("raw", "policy"),
    [
        (d(decision="approve", amount_cents=800_000), ELIGIBLE),
        (d(decision="approve", amount_cents=500_000, reason="세금 신고 소명 확인"), REFER),
        (d(decision="decline", reason="정책 부적격"), INELIGIBLE),
        (d(decision="decline", reason="데이터 불충분"), None),
    ],
)
def test_accepts_valid_decisions(raw, policy):
    decision, error = validate_officer_decision(raw, policy)
    assert error is None and decision == UsdOfficerDecision.model_validate(raw)


@pytest.mark.parametrize("policy", [INELIGIBLE, None])
def test_officer_can_override_policy_decline_with_reason(policy):
    raw = d(decision="approve", amount_cents=500_000, policy_override=True, reason="주거래처 계약서로 매출 소명")
    decision, error = validate_officer_decision(raw, policy)
    assert error is None and decision.policy_override and decision.amount_cents == 500_000


def test_override_flag_is_cleared_when_policy_allows_approval():
    raw = d(decision="approve", amount_cents=800_000, policy_override=True)
    decision, error = validate_officer_decision(raw, ELIGIBLE)
    assert error is None and decision.policy_override is False


START = {**USD, "application_id": "app-1", "applicant_id": "x", "requested_amount_cents": 500_000,
         "requested_tenor_months": 6}


@pytest.mark.parametrize(
    "payload",
    [
        START | {"application_id": "A1"},
        START | {"requested_amount_cents": 9_999},
        START | {"requested_tenor_months": 2},
        START | {"requested_tenor_months": 13},
        START | {"x": 1},
        START | {"sla_hours": 0},
        # 미결 종료는 SLA 초과보다 뒤여야 한다
        START | {"sla_hours": 24, "close_hours": 24},
    ],
)
def test_start_request_rejects_bad_input(payload):
    assert parse_start_request(START) == UsdStartRequest.model_validate(START)
    with pytest.raises(ValidationError):
        parse_start_request(payload)


def test_start_request_reads_new_and_stored_tenors():
    for months in (3, 6, 12):
        assert parse_start_request(START | {"requested_tenor_months": months}).requested_tenor_months == months


def test_krw_message_is_rejected():
    krw = {"application_id": "app-1", "applicant_id": "seller", "requested_amount_krw": 500_000,
           "requested_tenor_months": 6}
    with pytest.raises(ValidationError):
        parse_start_request(krw)
    client = AsyncMock()
    assert asyncio.run(handle_start(client, json.dumps(krw))) is None
    client.start_new.assert_not_called()


def test_handle_start_stamps_journey_version():
    client = AsyncMock()
    client.get_status.return_value = None
    asyncio.run(handle_start(client, json.dumps(START | {"journey_version": 1})))
    assert client.start_new.await_args.args[2]["journey_version"] == JOURNEY_VERSION == 2


def test_override_amount_cannot_exceed_requested_amount():
    raw = d(decision="approve", amount_cents=500_001, policy_override=True, reason="소명")
    assert validate_officer_decision(raw, INELIGIBLE, requested_amount_cents=500_000) == (None, "amount_exceeds_request")
    assert validate_officer_decision(raw, None, requested_amount_cents=500_000) == (None, "amount_exceeds_request")
    ok = d(decision="approve", amount_cents=500_000, policy_override=True, reason="소명")
    decision, error = validate_officer_decision(ok, INELIGIBLE, requested_amount_cents=500_000)
    assert error is None and decision.amount_cents == 500_000


def test_override_without_requested_amount_keeps_product_range_only():
    raw = d(decision="approve", amount_cents=900_000, policy_override=True, reason="소명")
    decision, error = validate_officer_decision(raw, INELIGIBLE)
    assert error is None and decision.amount_cents == 900_000


def test_requested_amount_does_not_change_policy_path():
    raw = d(decision="approve", amount_cents=800_001)
    assert validate_officer_decision(raw, ELIGIBLE, requested_amount_cents=900_000) == (None, "amount_exceeds_policy")
