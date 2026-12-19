from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from journey.models import (
    KST,
    Status,
    UsdConsentCommand,
    UsdGrievanceDecision,
    UsdGrievanceSubmission,
    renewal_at,
)
from shared.contracts import USD_V1

NOW = datetime(2026, 11, 2, 9, 0, tzinfo=KST)
USD = USD_V1.model_dump()


def test_consent_command_actions():
    cmd = UsdConsentCommand(**USD, consent_id="abc", action="revoke", requested_by="borrower:seller-dailylook-01", application_id="app-1")
    assert cmd.application_id == "app-1"
    for action in ("expire_now", "remind_now"):
        assert UsdConsentCommand(**USD, consent_id="abc", action=action, requested_by="officer").application_id is None
    with pytest.raises(ValidationError):
        UsdConsentCommand(**USD, consent_id="abc", action="extend", requested_by="officer")


def test_purpose_end_command_requires_purpose_and_delete_at():
    base = {**USD, "consent_id": "abc", "requested_by": "system:journey"}
    ok = UsdConsentCommand.model_validate({**base, "action": "purpose_end", "purpose": "declined",
                                           "delete_at": "2026-12-31T00:00:00+09:00"})
    assert ok.purpose == "declined"
    with pytest.raises(ValidationError):
        UsdConsentCommand.model_validate({**base, "action": "purpose_end", "purpose": "declined"})
    with pytest.raises(ValidationError):
        UsdConsentCommand.model_validate({**base, "action": "expire_now", "purpose": "declined"})
    with pytest.raises(ValidationError):
        UsdConsentCommand.model_validate({**base, "action": "purpose_end", "purpose": "unknown",
                                          "delete_at": "2026-12-31T00:00:00+09:00"})


def test_grievance_submission_limits_text():
    ok = UsdGrievanceSubmission(**USD, grievance_id="grv-0a1b2c3d", application_id="app-1", applicant_id="a1", text="  다시 봐주세요 ")
    assert ok.text == "다시 봐주세요"
    for text in ("", "   ", "가" * 1001):
        with pytest.raises(ValidationError):
            UsdGrievanceSubmission(**USD, grievance_id="grv-0a1b2c3d", application_id="app-1", applicant_id="a1", text=text)
    with pytest.raises(ValidationError):
        UsdGrievanceSubmission(**USD, grievance_id="bad id", application_id="app-1", applicant_id="a1", text="x")


def _decision(**kw):
    base = dict(grievance_id="grv-0a1b2c3d", application_id="app-1", officer_id="o1", reason="기록 재검토")
    base.update(kw)
    return UsdGrievanceDecision(**USD, **base)


def test_grievance_decision_rereview_needs_new_decision_and_uphold_forbids_it():
    assert _decision(outcome="uphold").new_decision is None
    re = _decision(outcome="rereview", new_decision="conditional", amount_cents=1_000_000, conditions=["월 1회 보고"])
    assert re.new_decision == "conditional"
    with pytest.raises(ValidationError):
        _decision(outcome="rereview")
    with pytest.raises(ValidationError):
        _decision(outcome="uphold", new_decision="approve")
    with pytest.raises(ValidationError):
        _decision(outcome="uphold", reason="")


def test_withdrawn_status():
    assert Status.WITHDRAWN == "withdrawn"


def test_renewal_at_is_seven_days_before_expiry():
    expires = NOW + timedelta(days=90)
    assert renewal_at(expires) == expires - timedelta(days=7)
