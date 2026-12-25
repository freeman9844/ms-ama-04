"""신청 드라이버(ETag 저장·outbox 전송·인라인 단계 실행) 테스트. 저장소는 메모리, 버스는 FakeBus, 활동은 스텁."""

import json
import logging
from copy import deepcopy
from datetime import timedelta

import pytest

from journey import driver as driver_module
from journey.activities import Conflict, Deps
from journey.driver import InvalidMessage, JourneyDriver, Deferred, event_from_message, run_message_id
from journey.graph import JOURNEY_VERSION, Event, transition
from tests.orchestrator.graph_driver import (
    ASSESSED,
    COMPLETE,
    CONSENT,
    NOW,
    START,
    UNDERWRITING,
    USD,
    acts,
    boom,
    sequence,
    statuses,
)
from tests.runtime.fakes import FakeBus

APP = "app-1"
KEY = ("applications", APP)
SECRET = CONSENT["token"]


class MemoryStore:
    """etag 조건부 교체를 흉내 내는 메모리 저장소. history에 저장된 모든 문서를 남긴다."""

    def __init__(self):
        self.docs, self.etags, self.conflicts, self.history = {}, {}, 0, []

    def upsert(self, container, document):
        doc = {k: v for k, v in deepcopy(document).items() if k != "_etag"}
        self.docs[(container, document["id"])] = doc
        self.etags[(container, document["id"])] = self.etags.get((container, document["id"]), 0) + 1
        self.history.append(deepcopy(doc))

    def create_if_absent(self, container, document):
        if (container, document["id"]) not in self.docs:
            self.upsert(container, document)

    def read(self, container, item_id, partition_key):
        doc = self.docs.get((container, item_id))
        return {**deepcopy(doc), "_etag": str(self.etags[(container, item_id)])} if doc else None

    def replace(self, container, document, etag):
        key = (container, document["id"])
        if self.conflicts:
            self.conflicts -= 1
            self.etags[key] += 1
        if key not in self.docs or str(self.etags[key]) != etag:
            return False
        self.upsert(container, document)
        return True


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Mock:
    def __init__(self):
        self.reissued = []

    def reissue_token(self, consent_id, scopes):
        self.reissued.append((consent_id, list(scopes)))
        return {"consent_id": consent_id, "token": "reissued-token", "scopes": scopes}


class Env:
    def __init__(self, **overrides):
        self.store, self.bus, self.clock, self.mock = MemoryStore(), FakeBus(), Clock(NOW), Mock()
        self.sleeps, self.calls = [], []
        activities = {name: self._stub(name, fn) for name, fn in acts(**overrides).items()}
        deps = Deps(store=self.store, raw=None, mock=self.mock, policy=None, events=None,
                    pseudonym_key=b"k" * 32, clock=self.clock)
        self.driver = JourneyDriver(deps, self.bus, self.clock, sleep=self.sleeps.append, activities=activities)

    def _stub(self, name, fn):
        def act(_deps, payload):
            self.calls.append(name)
            return fn(payload)

        return act

    def doc(self):
        return self.store.docs[KEY]

    def seed(self, doc):
        self.store.upsert("applications", doc)


def start():
    return Event("start", payload=START)


def consent_running(started_at, **run):
    """request_consent 실행 중 표시가 있는 새 문서."""
    step = transition(None, start(), NOW)
    cmd = step.commands[0]
    step.doc["run"]["running"] = {"token": cmd.token, "started_at": started_at.isoformat(),
                                  "step": cmd.step, "payload": cmd.payload}
    step.doc["run"].update(run)
    return step.doc


def test_start_runs_inline_consent_and_sends_assemble():
    e = Env()
    e.driver.handle(APP, start())
    doc = e.doc()
    assert e.bus.sent[-1].message_id == "app-1:assemble_data:1"
    assert e.bus.sent[-1].queue == "agent-assemble"
    assert e.bus.sent[-1].body["payload"]["token"] == SECRET
    assert doc["status"] == "consent_granted"
    assert doc["run"]["outbox"] == []
    assert doc["run"]["token"] == "assemble_data:1"
    assert e.calls == ["request_consent"]


def test_outbox_survives_send_failure():
    e = Env()
    e.bus.fail_next = 1
    with pytest.raises(RuntimeError, match="bus unavailable"):
        e.driver.handle(APP, start())
    assert [o["message_id"] for o in e.doc()["run"]["outbox"]] == ["app-1:assemble_data:1"]
    assert e.bus.sent == []
    assert e.driver.flush_outbox(APP) == 1
    assert [m.message_id for m in e.bus.sent] == ["app-1:assemble_data:1"]
    assert e.doc()["run"]["outbox"] == []
    assert e.driver.flush_outbox(APP) == 0


def test_flush_records_dispatch_due_for_remote_step():
    e = Env()
    e.driver.handle(APP, start())
    assert e.doc()["run"]["dispatch"] == {
        "token": "assemble_data:1", "due": (NOW + timedelta(minutes=30)).isoformat(), "resends": 0}


def outbox_doc(envelope, **run):
    doc = transition(None, start(), NOW).doc
    doc["run"].update(token=envelope.body["token"], outbox=[envelope.to_dict()], **run)
    return doc


def remote(token, not_before=None):
    from runtime.bus import Envelope
    return Envelope("agent-assess", {"application_id": APP, "step": "assess_credit", "token": token,
                                     "payload": {}, "generation": 1}, f"{APP}:{token}", not_before=not_before)


def test_flush_dispatch_due_starts_at_not_before():
    e = Env()
    e.seed(outbox_doc(remote("assess_credit:2", NOW + timedelta(seconds=60))))
    e.driver.flush_outbox(APP)
    assert e.doc()["run"]["dispatch"]["due"] == (NOW + timedelta(seconds=60, minutes=30)).isoformat()


def test_flush_keeps_resends_for_same_token():
    e = Env()
    e.seed(outbox_doc(remote("assess_credit:2"),
                      dispatch={"token": "assess_credit:2", "due": NOW.isoformat(), "resends": 2}))
    e.driver.flush_outbox(APP)
    assert e.doc()["run"]["dispatch"]["resends"] == 2


def test_flush_inline_or_timer_envelope_records_no_dispatch():
    from runtime.bus import Envelope
    e = Env()
    timer = Envelope("journey", {"kind": "timer", "token": "assess_credit:2", "generation": 1}, f"{APP}:timer",
                     session_id=APP)
    e.seed(outbox_doc(timer))
    e.driver.flush_outbox(APP)
    assert "dispatch" not in e.doc()["run"]


def test_redelivered_message_flushes_left_outbox_without_rerun():
    e = Env()
    e.bus.fail_next = 1
    with pytest.raises(RuntimeError):
        e.driver.handle(APP, start())
    e.driver.handle(APP, start())
    assert [m.message_id for m in e.bus.sent] == ["app-1:assemble_data:1"]
    assert e.doc()["run"]["outbox"] == []
    assert e.calls == ["request_consent"]


def test_send_failure_does_not_block_inline_step():
    e = Env()
    e.bus.fail_next = 1
    with pytest.raises(RuntimeError):
        e.driver.handle(APP, start())
    # 남은 outbox 전송이 또 실패해도 이미 실행 중 표시를 건 underwrite는 실행한다.
    e.bus.fail_next = 1
    e.driver.handle(APP, Event("step_done", "assemble_data:1", COMPLETE))
    assert e.calls == ["request_consent", "underwrite", "evaluate_policy"]
    assert [m.message_id for m in e.bus.sent] == ["app-1:assemble_data:1", "app-1:assess_credit:1"]
    assert e.doc()["run"]["outbox"] == []


def test_consent_token_is_stored_only_in_outbox_until_sent():
    e = Env()
    e.bus.fail_next = 1
    with pytest.raises(RuntimeError):
        e.driver.handle(APP, start())
    recorded = [s["run"]["result"] for s in e.store.history if s["run"]["result"]]
    assert [r["token"] for r in recorded] == ["request_consent:1"]
    assert "token" not in recorded[0]["value"]
    for snapshot in e.store.history:
        rest = deepcopy(snapshot)
        rest["run"]["outbox"] = []
        assert SECRET not in json.dumps(rest)
    assert SECRET in json.dumps(e.doc()["run"]["outbox"])
    e.driver.flush_outbox(APP)
    assert SECRET not in json.dumps(e.doc())


def test_inline_activity_retries_three_times_5s():
    e = Env(request_consent=sequence(boom, boom, CONSENT))
    e.driver.handle(APP, start())
    assert e.sleeps == [5, 5]
    assert e.calls == ["request_consent"] * 3
    assert e.doc()["status"] == "consent_granted"


def test_inline_activity_exhausted_becomes_step_failed(monkeypatch):
    seen = []

    def spy(doc, event, now):
        seen.append(event)
        return transition(doc, event, now)

    monkeypatch.setattr(driver_module, "transition", spy)

    def too_long(_):
        raise ValueError("x" * 500)

    e = Env(request_consent=too_long)
    e.driver.handle(APP, start())
    assert e.sleeps == [5, 5]
    assert e.calls == ["request_consent"] * 3
    assert seen[-1] == Event("step_failed", "request_consent:1", "ValueError: " + "x" * 300)
    doc = e.doc()
    assert doc["status"] == "failed"
    assert doc["error"] == {"stage": "request_consent", "message": "x" * 300}
    assert doc["run"]["phase"] == "done"
    assert doc["run"]["result"] is None


def test_source_validation_failure_does_not_store_raw_values():
    from pydantic import BaseModel

    class Profile(BaseModel):
        employees: int

    def invalid_source(_):
        Profile.model_validate({"employees": "kim.secret@example.com"})

    e = Env(request_consent=invalid_source)
    e.driver.handle(APP, start())
    doc = e.doc()
    assert doc["status"] == "failed"
    assert doc["error"]["message"].startswith("1개 오류: employees(int_parsing)")
    assert "kim.secret@example.com" not in json.dumps(e.store.history, ensure_ascii=False)
    assert "kim.secret@example.com" not in json.dumps([m.body for m in e.bus.sent], ensure_ascii=False)


def test_underwrite_with_recorded_result_is_not_rerun():
    e = Env()
    e.driver.handle(APP, start())
    step = transition(e.doc(), Event("step_done", "assemble_data:1", COMPLETE), NOW)
    cmd = step.commands[0]
    assert cmd.token == "underwrite:1"
    step.doc["run"]["running"] = {"token": cmd.token, "started_at": NOW.isoformat(),
                                  "step": cmd.step, "payload": cmd.payload}
    step.doc["run"]["result"] = {"token": cmd.token, "value": UNDERWRITING}
    e.seed(step.doc)
    # 같은 단계 완료 메시지가 다시 온다(잠금 만료). 기록된 결과로 이어 가고 underwrite는 다시 부르지 않는다.
    e.driver.handle(APP, Event("step_done", "assemble_data:1", COMPLETE))
    assert e.calls == ["request_consent", "evaluate_policy"]
    assert e.doc()["status"] == "underwritten"
    assert e.doc()["underwriting"]["features"] == UNDERWRITING["features"]
    assert e.bus.sent[-1].message_id == "app-1:assess_credit:1"


def test_etag_conflict_reapplies_transition():
    e = Env()
    e.driver.handle(APP, start())
    e.store.conflicts = 2
    e.driver.handle(APP, Event("step_done", "assemble_data:1", COMPLETE))
    doc = e.doc()
    assert e.store.conflicts == 0
    assert e.calls == ["request_consent", "underwrite", "evaluate_policy"]
    assert statuses(doc) == ["received", "consent_granted", "data_assembled", "underwritten"]
    assert e.bus.sent[-1].message_id == "app-1:assess_credit:1"


def test_persistent_etag_conflict_raises_for_redelivery():
    e = Env()
    e.driver.handle(APP, start())
    e.store.conflicts = 5
    with pytest.raises(Conflict):
        e.driver.handle(APP, Event("step_done", "assemble_data:1", COMPLETE))
    assert e.doc()["status"] == "consent_granted"
    assert e.calls == ["request_consent"]


def test_start_for_existing_application_is_ignored():
    e = Env()
    e.driver.handle(APP, start())
    e.driver.handle(APP, start())
    assert e.calls == ["request_consent"]
    assert len(e.bus.sent) == 1
    # 끝난 실패 신청은 새로 시작한다(기존 should_start의 Failed 재시작).
    failed = {**e.doc(), "status": "failed"}
    failed["run"] = {**failed["run"], "phase": "done"}
    e.seed(failed)
    e.driver.handle(APP, start())
    assert e.calls == ["request_consent", "request_consent"]
    assert statuses(e.doc()) == ["received", "consent_granted"]


def fail_done(doc, **run):
    """실패로 끝난(목적 종료까지 마친) 문서로 바꾼다."""
    return {**doc, "status": "failed", "run": {**doc["run"], "phase": "done", **run}}


def test_restart_uses_next_generation_message_ids():
    e = Env()
    e.driver.handle(APP, start())
    assert "generation" not in e.doc()["run"]
    assert run_message_id(e.doc(), "resume", "t") == "app-1:resume:t"
    e.seed(fail_done(e.doc()))
    e.driver.handle(APP, start())
    assert e.doc()["run"]["generation"] == 2
    assert [m.message_id for m in e.bus.sent] == ["app-1:assemble_data:1", "app-1~g2:assemble_data:1"]
    assert e.doc()["run"]["token"] == "assemble_data:1"
    assert run_message_id(e.doc(), "assemble_data:1", "done") == "app-1~g2:assemble_data:1:done"
    e.seed(fail_done(e.doc()))
    e.driver.handle(APP, start())
    assert e.doc()["run"]["generation"] == 3
    assert e.bus.sent[-1].message_id == "app-1~g3:assemble_data:1"


def test_restart_carries_unsent_outbox():
    e = Env()
    e.driver.handle(APP, start())
    left = {"queue": "agent-assess", "body": {"application_id": APP, "step": "assess_credit", "token": "assess_credit:2",
                                              "payload": {}},
            "message_id": "app-1:assess_credit:2", "session_id": None, "not_before": None}
    e.seed(fail_done(e.doc(), outbox=[left]))
    e.driver.handle(APP, start())
    assert [m.message_id for m in e.bus.sent] == [
        "app-1:assemble_data:1", "app-1:assess_credit:2", "app-1~g2:assemble_data:1"]
    assert e.doc()["run"]["outbox"] == []


def test_stale_marker_without_payload_fails_step():
    e = Env()
    doc = consent_running(NOW)
    del doc["run"]["running"]["payload"]
    e.seed(doc)
    e.clock.now = NOW + timedelta(minutes=31)
    e.driver.handle(APP, Event("resume"))
    doc = e.doc()
    assert e.calls == []
    assert doc["status"] == "failed"
    assert doc["error"] == {"stage": "request_consent", "message": "missing payload"}
    assert doc["run"]["phase"] == "done"
    e.driver.handle(APP, Event("resume"))
    assert statuses(e.doc()) == ["received", "failed"]


def test_fresh_running_marker_defers_resume_and_redelivery():
    e = Env()
    e.seed(consent_running(NOW))
    e.clock.now = NOW + timedelta(minutes=10)
    with pytest.raises(Deferred):
        e.driver.handle(APP, Event("resume"))
    with pytest.raises(Deferred):
        e.driver.handle(APP, start())
    assert e.calls == []


def test_stale_running_marker_reruns_on_resume_only():
    e = Env()
    e.seed(consent_running(NOW))
    e.clock.now = NOW + timedelta(minutes=31)
    # 일반 메시지는 낡은 표시를 건드리지 않는다(job-wake가 resume을 보낸다).
    e.driver.handle(APP, start())
    assert e.calls == []
    e.driver.handle(APP, Event("resume"))
    assert e.calls == ["request_consent"]
    assert e.doc()["status"] == "consent_granted"
    assert e.bus.sent[-1].message_id == "app-1:assemble_data:1"


def test_resume_without_marker_or_after_finish_is_noop():
    e = Env()
    e.seed(consent_running(NOW, running=None))
    e.clock.now = NOW + timedelta(hours=1)
    e.driver.handle(APP, Event("resume"))
    done = consent_running(NOW, phase="done")
    e.seed(done)
    e.driver.handle(APP, Event("resume"))
    e.driver.handle("app-unknown", Event("resume"))
    assert e.calls == []
    assert e.bus.sent == []


def test_recorded_consent_result_reissues_token():
    e = Env()
    recorded = {k: CONSENT[k] for k in ("consent_id", "scopes", "expires_at")}
    e.seed(consent_running(NOW, result={"token": "request_consent:1", "value": recorded}))
    e.driver.handle(APP, Event("resume"))
    assert e.calls == []
    assert e.mock.reissued == [("c-1", CONSENT["scopes"])]
    assert e.bus.sent[-1].body["payload"]["token"] == "reissued-token"
    assert e.doc()["status"] == "consent_granted"


def test_driver_logs_hide_consent_id_and_token(caplog):
    caplog.set_level(logging.DEBUG)
    e = Env(end_consent_purpose=boom)
    e.driver.handle(APP, start())
    e.driver.handle(APP, Event("step_done", "assemble_data:1", COMPLETE))
    e.driver.handle(APP, Event("step_done", "assess_credit:1", ASSESSED))
    assert e.doc()["status"] == "awaiting_officer"
    e.store.upsert("consents", {"id": "c-1", "consent_id": "c-1", "status": "granted",
                                "expires_at": (NOW + timedelta(days=20)).isoformat()})
    decline = {**USD, "decision": "decline", "officer_id": "o-1", "reason": "too risky"}
    e.driver.handle(APP, Event("officer_decision", payload=decline))
    doc = e.doc()
    assert doc["status"] == "declined"
    assert doc["run"]["phase"] == "done"
    assert e.calls[-3:] == ["end_consent_purpose"] * 3
    assert "동의 목적 종료 실패 ref=" in caplog.text
    assert "c-1" not in caplog.text
    assert SECRET not in caplog.text


APPROVE = {**USD, "decision": "approve", "officer_id": "o-1", "amount_cents": 800_000}


def awaiting_env(**consent):
    """심사역 대기 신청. consent를 주면 그 필드로 동의 문서 c-1을 심는다."""
    e = Env()
    e.driver.handle(APP, start())
    e.driver.handle(APP, Event("step_done", "assemble_data:1", COMPLETE))
    e.driver.handle(APP, Event("step_done", "assess_credit:1", ASSESSED))
    assert e.doc()["status"] == "awaiting_officer"
    if consent:
        e.store.upsert("consents", {"id": "c-1", "consent_id": "c-1", "status": "granted",
                                    "expires_at": (NOW + timedelta(days=20)).isoformat(), **consent})
    return e


def test_decision_rejected_when_consent_revoked_but_event_not_arrived():
    e = awaiting_env(status="revoked")
    e.driver.handle(APP, Event("officer_decision", payload=APPROVE))
    doc = e.doc()
    assert doc["status"] == "withdrawn" and doc["officer_decision"] is None
    assert doc["withdrawal"]["reason"] == "consent_revoked"


def test_decision_rejected_when_consent_expired():
    e = awaiting_env(expires_at=(NOW - timedelta(seconds=1)).isoformat())
    e.driver.handle(APP, Event("officer_decision", payload=APPROVE))
    assert e.doc()["withdrawal"]["reason"] == "consent_expired"


def test_decision_rejected_when_consent_missing():
    e = awaiting_env()
    e.driver.handle(APP, Event("officer_decision", payload=APPROVE))
    assert e.doc()["status"] == "withdrawn" and e.doc()["withdrawal"]["reason"] == "consent_missing"


def test_decision_applies_when_consent_active():
    e = awaiting_env(status="granted")
    e.driver.handle(APP, Event("officer_decision", payload=APPROVE))
    assert e.doc()["status"] == "approved"


def test_withdrawn_message_carries_reason():
    _, event = event_from_message({"kind": "withdrawn", "application_id": APP, "consent_id": "c-1",
                                   "requested_by": "system", "reason": "consent_expired"})
    assert event.payload["reason"] == "consent_expired"


def test_decision_message_maps_to_event():
    decision = {**USD, "decision": "approve", "officer_id": "o-1", "amount_cents": 1_000_000}
    app_id, event = event_from_message({"application_id": APP, "decision": decision})
    assert app_id == APP
    assert event == Event("officer_decision", payload=decision)
    with pytest.raises(InvalidMessage):
        event_from_message({"application_id": APP, "decision": {"decision": "maybe"}})


def test_start_message_maps_to_event():
    app_id, event = event_from_message(dict(START))
    assert app_id == APP
    assert event.kind == "start"
    assert event.payload["journey_version"] == JOURNEY_VERSION
    assert event.payload["application_id"] == APP
    with pytest.raises(InvalidMessage):
        event_from_message({**START, "requested_tenor_months": 3})


def test_runtime_messages_map_to_events():
    # 세대가 없는 본문은 1세대다(판정 R14).
    assert event_from_message({"application_id": APP, "kind": "step_done", "token": "assemble_data:1",
                               "payload": COMPLETE}) == (APP, Event("step_done", "assemble_data:1", COMPLETE, 1))
    assert event_from_message({"application_id": APP, "kind": "step_failed", "token": "assess_credit:2",
                               "payload": "AgentError: down", "generation": 2}) == (
        APP, Event("step_failed", "assess_credit:2", "AgentError: down", 2))
    wake = "2026-11-03T15:00:00+00:00"
    assert event_from_message({"kind": "timer", "token": wake}, session_id=APP) == (APP, Event("timer", wake,
                                                                                             generation=1))
    assert event_from_message({"kind": "resume", "generation": 3}, session_id=APP) == (
        APP, Event("resume", generation=3))
    assert event_from_message({"application_id": APP, "kind": "withdrawn", "consent_id": "c-1",
                               "requested_by": "applicant"}) == (
        APP, Event("withdrawn", payload={"consent_id": "c-1", "requested_by": "applicant"}))
    for bad in ({"kind": "resume"}, {"application_id": APP, "kind": "explode"},
                {"application_id": APP, "kind": "step_done"},
                *({"application_id": APP, "kind": "resume", "generation": g} for g in (0, "2", True))):
        with pytest.raises(InvalidMessage):
            event_from_message(bad)


def assemble_done(**extra):
    return event_from_message({"application_id": APP, "kind": "step_done", "token": "assemble_data:1",
                               "payload": COMPLETE, **extra})[1]


def test_body_without_generation_applies_to_first_generation():
    e = Env()
    e.driver.handle(APP, start())
    assert e.bus.sent[-1].body["generation"] == 1
    e.driver.handle(APP, assemble_done())
    assert e.doc()["status"] == "underwritten"
    assert e.calls == ["request_consent", "underwrite", "evaluate_policy"]


def test_old_generation_events_are_ignored_after_restart():
    e = Env()
    e.driver.handle(APP, start())
    e.seed(fail_done(e.doc()))
    e.driver.handle(APP, start())
    assert e.bus.sent[-1].body["generation"] == 2
    before, sent, calls = deepcopy(e.doc()), list(e.bus.sent), list(e.calls)
    saves = len(e.store.history)
    # 이전 실행의 늦은 완료(세대 없음 = 1, 같은 토큰)와 resume은 문서를 바꾸지 않고 명령도 내지 않는다.
    e.driver.handle(APP, assemble_done())
    e.driver.handle(APP, assemble_done(generation=1))
    e.driver.handle(APP, Event("resume", generation=1))
    assert e.doc() == before
    assert len(e.store.history) == saves
    assert (e.bus.sent, e.calls) == (sent, calls)
    # 현재 세대의 완료는 적용한다.
    e.driver.handle(APP, assemble_done(generation=2))
    assert e.doc()["status"] == "underwritten"
    assert e.calls == calls + ["underwrite", "evaluate_policy"]
    assert e.bus.sent[-1].message_id == "app-1~g2:assess_credit:1"
    assert e.bus.sent[-1].body["generation"] == 2