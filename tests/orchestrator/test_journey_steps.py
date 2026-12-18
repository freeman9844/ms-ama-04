import json
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from journey.activities import Deps, end_consent_purpose, send_purpose_end
from journey.consent import sweep_raw_repairs
from journey.metering import METER_KEY
from journey.models import PURPOSE_END_GRACE_DAYS, UsdConsentCommand, UsdStartRequest
from shared.consent_inbox import INBOX_CONTAINER
from shared.contracts import USD_V1
from tests.runtime.fakes import FakeBus

# test_journey.py와 같은 상수(importlib 모드라 테스트 모듈끼리 import할 수 없다).
USD = USD_V1.model_dump()
START = {
    **USD,
    "application_id": "app-1",
    "applicant_id": "seller-dailylook-01",
    "requested_amount_cents": 1_000_000,
    "requested_tenor_months": 6,
}
CONSENT = {
    "consent_id": "c-1",
    "token": "secret-token",
    "scopes": ["account", "tax", "pg"],
    "expires_at": "2027-01-30T15:00:00+00:00",
}
COMPLETE = {"status": "complete", "missing_sources": [], "flags": [], "conversation_id": "conv_1"}
UNDERWRITING = {
    "features": {"application_id": "app-1", "dscr": 3.8},
    "monthly": [{"month": "2026-10", "revenue": 1}],
    "signals": {},
    "flags": ["high_cost_lender_detected"],
}
ELIGIBLE = {**USD, "application_id": "app-1", "decision": "eligible", "max_amount_cents": 1_000_000, "rate_band": "A"}
APPROVE = {**USD, "decision": "approve", "officer_id": "officer-1", "amount_cents": 1_000_000}
DECLINE = {**USD, "decision": "decline", "officer_id": "officer-1", "reason": "정책 부적격"}
ASSESSMENT = {"application_id": "app-1", "recommendation": "approve", "review": {"passed": True, "rounds": 1}}
ASSESSED = {"assessment": ASSESSMENT, "flags": [], "record": {"rounds": [{"round": 1}]}}


def acts(**overrides):
    base = {
        "request_consent": lambda _: CONSENT,
        "assemble_data": lambda _: COMPLETE,
        "underwrite": lambda _: UNDERWRITING,
        "evaluate_policy": lambda _: ELIGIBLE,
        "assess_credit": lambda _: ASSESSED,
        "register_monitoring": lambda p: {"loan_id": p["application_id"]},
    }
    return base | overrides


def boom(_):
    raise RuntimeError("down")


T = "2026-11-01T15:00:0{}+00:00"


def metered(result, step_outcome="ok", usage=None, substeps=None, s=1, e=2):
    meter = {"started_at": T.format(s), "ended_at": T.format(e), "outcome": step_outcome,
             "usage": usage or [], "substeps": substeps or []}
    return lambda _: {**result, METER_KEY: meter}


USAGE = [{"model": "gpt-5.4-mini", "input_tokens": 10, "output_tokens": 5, "calls": 2}]
FEATURES = {**UNDERWRITING["features"], "industry": "카페", "region": "서울 성동구", "business_age_months": 40}


def test_start_request_accepts_optional_meta():
    req = UsdStartRequest.model_validate({**START, "submitted_at": "2026-11-01T14:59:00+00:00", "source": "load",
                                       "run_id": "load-20261102010000"})
    assert req.source == "load" and req.submitted_at.tzinfo is not None
    naive = UsdStartRequest.model_validate({**START, "submitted_at": "2026-11-01T14:59:00"})
    assert naive.submitted_at.isoformat() == "2026-11-01T14:59:00+00:00"
    with pytest.raises(ValidationError):
        UsdStartRequest.model_validate({**START, "run_id": "bad id!"})
    with pytest.raises(ValidationError):
        UsdStartRequest.model_validate({**START, "source": "other"})


def test_steps_are_recorded_from_meter(run_journey):
    classify = {"step": "classify", "started_at": T.format(3), "ended_at": T.format(4), "outcome": "ok",
                "usage": [{"model": "decision-1", "input_tokens": 0, "output_tokens": 0, "calls": 2}]}
    a = acts(
        request_consent=metered(CONSENT),
        assemble_data=metered(COMPLETE, usage=USAGE),
        underwrite=metered({**UNDERWRITING, "features": FEATURES}, substeps=[classify], s=3, e=4),
        evaluate_policy=metered(ELIGIBLE),
        assess_credit=metered(ASSESSED, usage=USAGE),
    )
    _, ctx = run_journey(START, a, [("event", APPROVE)])
    doc = ctx.saved[-1]
    assert [s["step"] for s in doc["steps"]] == ["consent", "assemble", "underwrite", "classify", "policy", "assess"]
    assert doc["steps"][1]["agent"] is False and doc["steps"][3]["agent"] is True
    assert doc["steps"][5]["usage"] == USAGE and doc["steps"][5]["agent"] is True
    assert doc["steps"][3]["duration_ms"] == 1000
    assert doc["segment"] == {"industry": "카페", "region": "서울", "business_age_band": "3년+"}


def test_meter_is_not_left_in_document(run_journey):
    a = acts(assemble_data=metered(COMPLETE), underwrite=metered(UNDERWRITING), evaluate_policy=metered(ELIGIBLE),
             assess_credit=metered(ASSESSED))
    _, ctx = run_journey(START, a, [("event", APPROVE)])
    assert all(METER_KEY not in json.dumps(d, ensure_ascii=False) for d in ctx.saved)
    assert ctx.saved[-1]["policy"] == ELIGIBLE


def test_missing_or_bad_meter_falls_back_to_result(run_journey):
    a = acts(assemble_data=lambda _: {**COMPLETE, METER_KEY: "garbage"})
    _, ctx = run_journey(START, a, [("event", APPROVE)])
    steps = {s["step"]: s for s in ctx.saved[-1]["steps"]}
    assert steps["assemble"]["outcome"] == "ok" and steps["assemble"]["usage"] == []
    assert steps["policy"]["outcome"] == "ok"  # 계량 없는 스텁도 결과로 기록
    assert ctx.saved[-1]["status"] == "approved"


def test_failed_activity_is_recorded_as_failed_step(run_journey):
    # 정책 실패 건은 예외 승인 확인 없이는 승인할 수 없으므로 승인 시도 뒤 거절로 끝낸다.
    _, ctx = run_journey(START, acts(evaluate_policy=boom), [("event", APPROVE), ("event", DECLINE)])
    policy = [s for s in ctx.saved[-1]["steps"] if s["step"] == "policy"][0]
    assert policy["outcome"] == "failed" and policy["detail"] == "RuntimeError"


def test_meta_and_tags_are_passed_only_when_present(run_journey):
    _, plain = run_journey(START, acts(), [("event", APPROVE)])
    assert all("_tags" not in c.input for c in plain.calls if c.name != "save_document")
    doc = plain.saved[-1]
    assert (doc["submitted_at"], doc["source"], doc["run_id"], doc["segment"]) == (None, None, None, None)

    start = {**START, "source": "load", "run_id": "load-1", "submitted_at": "2026-11-01T14:59:00+00:00"}
    _, tagged = run_journey(start, acts(), [("event", APPROVE)])
    for name in ("request_consent", "assemble_data", "underwrite", "evaluate_policy", "assess_credit"):
        assert tagged.called(name)[0].input["_tags"] == {"source": "load", "run_id": "load-1"}
    assert "_tags" not in tagged.called("register_monitoring")[0].input
    doc = tagged.saved[-1]
    assert (doc["source"], doc["run_id"], doc["submitted_at"]) == ("load", "load-1", "2026-11-01T14:59:00+00:00")


def test_auto_adjust_consent_is_recorded_on_application(run_journey):
    _, plain = run_journey(START, acts(), [("event", APPROVE)])
    assert plain.saved[-1]["auto_adjust"] is None
    _, opted = run_journey({**START, "auto_adjust_consent": True}, acts(), [("event", APPROVE)])
    aa = opted.saved[-1]["auto_adjust"]
    assert (aa["consented"], aa["terms_version"], aa["withdrawn_at"]) == (True, "aa-v1", None)
    assert aa["consented_at"] == opted.saved[-1]["received_at"]


class _Store:
    def __init__(self, *docs):
        self.docs = {d["id"]: dict(deepcopy(d), _etag="1") for d in docs}
        self.inbox = []

    def read(self, container, item_id, partition_key):
        assert container == "consents"
        return deepcopy(self.docs.get(item_id))

    def replace(self, container, document, etag):
        current = self.read(container, document["id"], document["id"])
        if not current or current["_etag"] != etag:
            return False
        self.docs[document["id"]] = dict(deepcopy(document), _etag=str(int(etag) + 1))
        return True

    def pending_raw_repairs(self):
        return [cid for cid, doc in self.docs.items() if doc.get("purpose_end_pending")]

    def create_if_absent(self, container, document):
        assert container == INBOX_CONTAINER
        self.inbox.append(deepcopy(document))


def inbox(deps):
    """inbox에 남은 동의 명령."""
    return [d["command"] for d in deps.store.inbox]


NOW = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


def purpose_deps(status="granted", bus=None):
    store = _Store({**USD, "id": "c-1", "consent_id": "c-1", "status": status})
    return Deps(store=store, raw=None, mock=None, policy=None, events=None, pseudonym_key=b"k" * 32,
                clock=lambda: NOW, bus=bus)


def test_end_consent_purpose_queues_command_after_grace():
    bus = FakeBus()
    deps = purpose_deps(bus=bus)
    result = end_consent_purpose(deps, {"consent_id": "c-1", "purpose": "declined", "application_id": "app-1"})
    delete_at = NOW + timedelta(days=PURPOSE_END_GRACE_DAYS)
    assert result == {"consent_id": "c-1", "delete_at": delete_at.isoformat()}
    (message,) = inbox(deps)
    ((doc,), (envelope,)) = deps.store.inbox, bus.sent
    assert (envelope.queue, envelope.message_id, envelope.session_id) == ("consent", f"consent-cmd:{doc['id']}", "c-1")
    assert envelope.body == message and doc["processed_at"] is None
    command = UsdConsentCommand.model_validate(message)
    assert (command.action, command.purpose, command.requested_by) == ("purpose_end", "declined", "system:journey")
    assert command.delete_at == NOW + timedelta(days=30)
    # 철회 이벤트 경로와 섞이지 않게 신청 ID는 싣지 않는다. 빈 필드도 싣지 않는다.
    assert "application_id" not in message and None not in message.values()


@pytest.mark.parametrize("status", ["expired", "revoked", "purpose_ended"])
def test_send_purpose_end_skips_ended_consent(status):
    bus = FakeBus()
    deps = purpose_deps(status, bus)
    assert send_purpose_end(deps, "c-1", "declined", "system:journey") is None
    assert bus.sent == [] and inbox(deps) == []


def test_send_purpose_end_skips_missing_consent_and_uses_inbox_without_bus():
    bus = FakeBus()
    missing = purpose_deps(bus=bus)
    assert send_purpose_end(missing, "c-9", "failed", "system:journey") is None
    assert bus.sent == [] and inbox(missing) == []
    # 버스가 꺼져 있어도(pause) 명령은 inbox에 남아 job-wake가 처리한다.
    paused = purpose_deps()
    assert send_purpose_end(paused, "c-1", "failed", "system:journey") is not None
    assert [c["action"] for c in inbox(paused)] == ["purpose_end"]
    assert not paused.store.docs["c-1"].get("purpose_end_pending")


@pytest.mark.parametrize("purpose", ["declined", "closed_no_decision", "failed"])
def test_purpose_end_activity_retry_after_checkpoint_failure_keeps_deadline(purpose, monkeypatch):
    deps = purpose_deps(bus=FakeBus())
    payload = {"consent_id": "c-1", "purpose": purpose, "application_id": "app-1", "requested_at": NOW.isoformat()}
    with monkeypatch.context() as m:
        m.setattr(deps.store, "replace", lambda *_: False)
        with pytest.raises(RuntimeError):
            end_consent_purpose(deps, payload)
    assert not inbox(deps) and not deps.store.docs["c-1"].get("purpose_end_pending")
    result = end_consent_purpose(replace(deps, clock=lambda: NOW + timedelta(days=1)), payload)
    (message,) = inbox(deps)
    assert result["delete_at"] == message["delete_at"] == (NOW + timedelta(days=30)).isoformat()
    UsdConsentCommand.model_validate(message)


@pytest.mark.parametrize("purpose", ["declined", "closed_no_decision", "failed"])
def test_purpose_end_retry_keeps_deadline(purpose, monkeypatch):
    deps = purpose_deps(bus=FakeBus())
    payload = {"consent_id": "c-1", "purpose": purpose, "application_id": "app-1"}
    with monkeypatch.context() as m:
        m.setattr(deps.store, "create_if_absent", lambda c, doc: boom(doc))
        with pytest.raises(RuntimeError):
            end_consent_purpose(deps, payload)
    pending = deps.store.docs["c-1"].get("purpose_end_pending")
    assert pending == {"purpose": purpose, "requested_by": "system:journey",
                       "delete_at": (NOW + timedelta(days=30)).isoformat()}
    later = replace(deps, clock=lambda: NOW + timedelta(days=1))
    sweep_raw_repairs(later)
    assert not deps.store.docs["c-1"].get("purpose_end_pending")
    sweep_raw_repairs(later)
    (message,) = inbox(deps)
    assert len(deps.bus.sent) == 1
    assert message == {**USD, "consent_id": "c-1", "action": "purpose_end", **pending}


@pytest.mark.parametrize("prior", ["purpose_end_pending", "purpose_end"])
def test_purpose_end_repeat_uses_earlier_deadline(prior):
    deps = purpose_deps(bus=FakeBus())
    earlier = (NOW + timedelta(days=2)).isoformat()
    record = {"purpose": "declined", "delete_at": earlier}
    record.update({"requested_by": "system:journey"} if prior == "purpose_end_pending" else {"at": NOW.isoformat()})
    deps.store.docs["c-1"][prior] = record
    assert send_purpose_end(deps, "c-1", "declined", "system:journey") == earlier
    assert inbox(deps)[0]["delete_at"] == earlier
    assert not deps.store.docs["c-1"].get("purpose_end_pending")


def test_purpose_end_invalid_request_cannot_dispatch_existing_pending():
    deps = purpose_deps(bus=FakeBus())
    pending = {"purpose": "failed", "requested_by": "system:journey", "delete_at": NOW.isoformat()}
    deps.store.docs["c-1"]["purpose_end_pending"] = pending
    with pytest.raises(ValidationError):
        send_purpose_end(deps, "c-1", "invalid", "system:journey")
    assert not inbox(deps) and deps.store.docs["c-1"]["purpose_end_pending"] == pending


def test_purpose_end_cleanup_preserves_concurrent_request(monkeypatch):
    deps = purpose_deps(bus=FakeBus())
    newer = {"purpose": "failed", "requested_by": "system:journey", "delete_at": (NOW + timedelta(days=1)).isoformat()}
    write = deps.store.replace

    def race(container, doc, etag):
        if not doc.get("purpose_end_pending"):
            assert write(container, dict(doc, purpose_end_pending=newer), etag)
        return write(container, doc, etag)

    monkeypatch.setattr(deps.store, "replace", race)
    send_purpose_end(deps, "c-1", "declined", "system:journey")
    assert len(inbox(deps)) == 1
    assert deps.store.docs["c-1"].get("purpose_end_pending") == newer


def test_purpose_end_checkpoint_conflict_rechecks_revocation(monkeypatch):
    deps = purpose_deps(bus=FakeBus())
    write = deps.store.replace

    def revoke(container, doc, etag):
        current = deps.store.read(container, "c-1", "c-1")
        assert write(container, dict(current, status="revoked"), etag)
        return write(container, doc, etag)

    monkeypatch.setattr(deps.store, "replace", revoke)
    assert send_purpose_end(deps, "c-1", "declined", "system:journey") is None
    assert deps.store.docs["c-1"]["status"] == "revoked" and not inbox(deps)
