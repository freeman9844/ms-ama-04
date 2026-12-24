"""에이전트 단계 워커(agent-assemble·agent-assess 큐) 테스트. 저장소는 메모리, 버스는 FakeBus, 활동은 스텁."""

import json
import logging
from datetime import timedelta

import pytest

from journey.activities import Deps
from journey.agent_steps import run_agent_step
from journey.driver import Deferred, InvalidMessage, JourneyDriver, event_from_message
from journey.graph import Event, transition
from tests.orchestrator.graph_driver import (
    ASSESSED,
    COMPLETE,
    CONSENT,
    ELIGIBLE,
    NOW,
    START,
    UNDERWRITING,
    acts,
)
from tests.orchestrator.test_driver import Clock, MemoryStore
from tests.runtime.fakes import FakeBus

APP = "app-1"
KEY = ("applications", APP)
SECRET = CONSENT["token"]
_BEFORE = {
    "assemble_data": (("request_consent:1", CONSENT),),
    "assess_credit": (("request_consent:1", CONSENT), ("assemble_data:1", COMPLETE),
                      ("underwrite:1", UNDERWRITING), ("evaluate_policy:1", ELIGIBLE)),
}


def at_step(step, generation=None):
    """원격 단계 명령을 막 낸 신청 문서와 그 명령 본문."""
    s = transition(None, Event("start", payload=START), NOW)
    if generation is not None:
        s.doc["run"]["generation"] = generation
    for token, value in _BEFORE[step]:
        s = transition(s.doc, Event("step_done", token, value), NOW)
    (cmd,) = s.commands
    assert cmd.step == step and cmd.envelope is not None
    return s.doc, cmd.envelope.body


class Env:
    def __init__(self, step="assess_credit", generation=None, **overrides):
        self.store, self.bus, self.clock = MemoryStore(), FakeBus(), Clock(NOW)
        self.calls = []
        doc, self.body = at_step(step, generation)
        self.store.upsert("applications", doc)
        self.activities = {name: self._stub(name, fn) for name, fn in acts(**overrides).items()}
        self.deps = Deps(store=self.store, raw=None, mock=None, policy=None, events=None,
                         pseudonym_key=b"k" * 32, clock=self.clock)

    def _stub(self, name, fn):
        def act(_deps, payload):
            self.calls.append(name)
            return fn(payload)

        return act

    def run(self, body=None):
        run_agent_step(self.deps, self.bus, body or self.body, self.clock, activities=self.activities)

    def doc(self):
        return self.store.docs[KEY]

    def mark_running(self, started_at):
        doc = self.doc()
        doc["run"]["running"] = {"token": doc["run"]["token"], "started_at": started_at.isoformat(),
                                 "step": "assess_credit", "owner": "other"}


def strip_meter(payload):
    return {k: v for k, v in payload.items() if k != "_meter"}


def test_assess_runs_once_and_sends_done():
    e = Env()
    e.run()
    assert e.calls == ["assess_credit"]
    sent = e.bus.sent[-1]
    assert sent.message_id == f"{APP}:assess_credit:1:done"
    assert sent.session_id == APP and sent.queue == "journey"
    assert sent.body["kind"] == "step_done" and sent.body["token"] == "assess_credit:1"
    assert sent.body["generation"] == 1
    assert strip_meter(sent.body["payload"]) == ASSESSED
    run = e.doc()["run"]
    assert run["result"]["token"] == "assess_credit:1"
    assert run["running"]["token"] == "assess_credit:1" and run["running"]["started_at"] == NOW.isoformat()


def test_claim_clears_dispatch():
    e = Env()
    e.doc()["run"]["dispatch"] = {"token": "assess_credit:1", "due": NOW.isoformat(), "resends": 0}
    e.run()
    run = e.doc()["run"]
    assert run["running"]["token"] == "assess_credit:1" and "dispatch" not in run


def test_duplicate_dispatch_runs_activity_once():
    # job-wake 재전송(리뷰 #6) 뒤 원래 명령도 늦게 도착했다. 같은 토큰이라 활동은 한 번만 돈다.
    e = Env()
    e.run()
    first = e.bus.sent[-1]
    e.clock.now = NOW + timedelta(minutes=31)
    e.run(dict(e.body))
    assert e.calls == ["assess_credit"]
    assert e.bus.sent[-1] == first and first.message_id == f"{APP}:assess_credit:1:done"


def test_redelivered_assess_with_result_does_not_rerun():
    e = Env()
    e.run()
    first = e.bus.sent[-1]
    e.bus.sent.clear()
    e.clock.now = NOW + timedelta(hours=1)
    e.run()
    assert e.calls == ["assess_credit"]
    assert e.bus.sent == [first]


def test_fresh_running_marker_defers():
    e = Env()
    e.mark_running(NOW - timedelta(minutes=29))
    with pytest.raises(Deferred):
        e.run()
    assert e.calls == [] and e.bus.sent == []


def test_stale_running_marker_reruns():
    e = Env()
    e.mark_running(NOW - timedelta(minutes=31))
    e.run()
    assert e.calls == ["assess_credit"]
    assert e.bus.sent[-1].message_id == f"{APP}:assess_credit:1:done"
    assert e.doc()["run"]["running"]["started_at"] == NOW.isoformat()


def test_late_stale_worker_keeps_replacement_result():
    e = Env()
    calls = []

    def assess(_deps, _payload):
        calls.append(len(calls))
        if len(calls) == 1:
            # 이 실행이 30분을 넘기는 사이 다른 복제본이 표시를 넘겨받아 먼저 결과를 남긴다.
            e.clock.now = NOW + timedelta(minutes=31)
            run_agent_step(e.deps, e.bus, e.body, e.clock, activities={"assess_credit": assess})
            return {**ASSESSED, "by": "stale"}
        return {**ASSESSED, "by": "replacement"}

    run_agent_step(e.deps, e.bus, e.body, e.clock, activities={"assess_credit": assess})
    assert calls == [0, 1]
    assert e.doc()["run"]["result"]["value"]["by"] == "replacement"
    assert [m.body["payload"]["by"] for m in e.bus.sent] == ["replacement"]


def test_stale_token_is_dropped():
    e = Env()
    e.doc()["run"]["token"] = "assess_credit:2"
    before = json.dumps(e.doc(), sort_keys=True)
    e.run()
    assert e.calls == [] and e.bus.sent == []
    assert json.dumps(e.doc(), sort_keys=True) == before


def test_activity_exception_sends_step_failed():
    e = Env(assess_credit=lambda _: (_ for _ in ()).throw(RuntimeError("x" * 400)))
    e.run()
    sent = e.bus.sent[-1]
    assert sent.message_id == f"{APP}:assess_credit:1:done" and sent.session_id == APP
    assert sent.body["kind"] == "step_failed" and sent.body["generation"] == 1
    assert sent.body["payload"] == "RuntimeError: " + "x" * 300
    # 재전달은 같은 실패를 다시 보내고 활동을 다시 부르지 않는다.
    e.bus.sent.clear()
    e.run()
    assert e.calls == ["assess_credit"] and e.bus.sent == [sent]


def test_other_generation_command_is_dropped():
    e = Env(generation=2)
    e.run({**e.body, "generation": 1})
    e.run({k: v for k, v in e.body.items() if k != "generation"})
    assert e.calls == [] and e.bus.sent == []
    assert e.doc()["run"]["running"] is None


def test_second_generation_done_message_id():
    e = Env(generation=2)
    e.run()
    sent = e.bus.sent[-1]
    assert sent.message_id == f"{APP}~g2:assess_credit:1:done"
    assert sent.body["generation"] == 2 and sent.session_id == APP


def test_done_message_advances_journey_driver():
    e = Env()
    e.run()
    sent = e.bus.sent[-1]
    app_id, event = event_from_message(sent.body, sent.session_id)
    JourneyDriver(e.deps, e.bus, e.clock, sleep=lambda _: None, activities=e.activities).handle(app_id, event)
    doc = e.doc()
    assert doc["status"] == "awaiting_officer" and doc["assessment"] == ASSESSED["assessment"]


@pytest.mark.parametrize("change", [{"step": "underwrite"}, {"step": ["assess_credit"]}, {"token": "underwrite:1"},
                                    {"application_id": None}, {"generation": 0}])
def test_invalid_command_raises(change):
    e = Env()
    with pytest.raises(InvalidMessage):
        e.run({**e.body, **change})


def test_agent_step_logs_hide_consent_id_and_token(caplog):
    caplog.set_level(logging.DEBUG)
    e = Env("assemble_data", assemble_data=lambda _: (_ for _ in ()).throw(RuntimeError("down")))
    assert e.body["payload"]["token"] == SECRET
    e.run()
    e.run()
    e.run({**e.body, "token": "assemble_data:9"})
    assert e.bus.sent[-1].body == {"kind": "step_failed", "application_id": APP, "token": "assemble_data:1",
                                   "payload": "RuntimeError: down", "generation": 1}
    assert "assemble_data" in caplog.text
    assert "c-1" not in caplog.text and SECRET not in caplog.text
    # 실행 중 표시·결과에도 동의 토큰(단계 입력)을 남기지 않는다.
    assert SECRET not in json.dumps(e.store.history)
