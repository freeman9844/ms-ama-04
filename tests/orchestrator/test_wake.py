"""job-wake 한 회차(run_wake) 테스트. 저장소는 메모리(Cosmos 질의와 같은 규칙), 버스는 FakeBus."""

import copy
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from agents.data_assembly import SourceError
from agents.monitoring import WEEKS
from agents.pretranslate import owner_of
from journey.activities import Deps, assemble_data, request_consent
from journey.consent import PROOFS_CONTAINER
from journey.driver import event_from_message
from journey.graph import Event, transition
from journey.models import new_lifecycle
from journey.wake import run_wake
from runtime.bus import Envelope
from shared.consent_inbox import INBOX_CONTAINER, inbox_doc
from shared.contracts import USD_V1
from tests.orchestrator.graph_driver import NOW, START, acts, drive
from tests.orchestrator.test_consent_lifecycle import MemoryStore, make_deps, usd_mock_client
from tests.runtime.fakes import FakeBus

USD = USD_V1.model_dump()
APP = "app-1"


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


class WakeStore(MemoryStore):
    """job-wake 질의를 CosmosStore와 같은 뜻으로 흉내 낸다. 문서마다 마지막 쓰기 시각(_ts)을 남긴다."""

    def __init__(self, clock):
        super().__init__()
        self.clock, self.written = clock, {}

    def upsert(self, container, document):
        super().upsert(container, document)
        self.written[(container, document["id"])] = self.clock()

    def _docs(self, container):
        return [d for (c, _), d in self.docs.items() if c == container]

    def _runs(self):
        return [(d, d["run"]) for d in self._docs("applications")
                if isinstance(d.get("run"), dict) and d["run"].get("phase") != "done"]

    def due_journeys(self, now_iso):
        now = datetime.fromisoformat(now_iso)
        return [d["id"] for d, r in self._runs() if r.get("wake_at") and datetime.fromisoformat(r["wake_at"]) <= now]

    def stale_runnings(self, before_iso):
        before = datetime.fromisoformat(before_iso)
        return [d["id"] for d, r in self._runs() if isinstance(r.get("running"), dict)
                and datetime.fromisoformat(r["running"]["started_at"]) <= before]

    def pending_outboxes(self, before_iso):
        before = datetime.fromisoformat(before_iso)
        return [("applications", d["id"]) for d, r in self._runs()
                if r.get("outbox") and self.written[("applications", d["id"])] <= before]

    def unclaimed_dispatches(self, now_iso):
        now = datetime.fromisoformat(now_iso)
        return [d["id"] for d, r in self._runs() if isinstance(r.get("dispatch"), dict)
                and datetime.fromisoformat(r["dispatch"]["due"]) <= now]

    def due_consents(self, now_iso):
        now = datetime.fromisoformat(now_iso)
        return [d["id"] for d in self._docs("consents")
                if (lc := d.get("lifecycle")) and lc.get("state") in ("waiting", "deleting") and lc.get("wake_at")
                and datetime.fromisoformat(lc["wake_at"]) <= now]

    def pending_inbox(self, before_iso):
        before = datetime.fromisoformat(before_iso) if before_iso else None
        return [dict(d) for d in self._docs(INBOX_CONTAINER) if not d.get("processed_at")
                and (before is None or datetime.fromisoformat(d["received_at"]) <= before)]

    def pending_raw_repairs(self):
        return []

    def stalled_replays(self, before_iso, after_iso):
        """CosmosStore.stalled_replays와 같다: replaying이고 26주 이하이며 updated_at이 (after, before]인 대출."""
        before, after = datetime.fromisoformat(before_iso), datetime.fromisoformat(after_iso)
        return [d["id"] for d in self._docs("loans") if (m := d.get("monitoring") or {}).get("status") == "replaying"
                and m.get("processed_week", 0) <= WEEKS and after < datetime.fromisoformat(d["updated_at"]) <= before]

    def recent_changes(self, container, since_ts, until_ts):
        """CosmosStore.recent_changes와 같다: _ts가 [since_ts, until_ts]인 문서의 {id, pk, _etag}."""
        out = []
        for d in self._docs(container):
            if since_ts <= int(self.written[(container, d["id"])].timestamp()) <= until_ts:
                out.append({"id": d["id"], "pk": owner_of(container, d), "_etag": str(self.etags[(container, d["id"])])})
        return out


class Mock:
    def __init__(self):
        self.reissued = []
        self.error = None

    def reissue_token(self, consent_id, scopes):
        self.reissued.append((consent_id, list(scopes)))
        if self.error is not None:
            raise self.error
        return {"consent_id": consent_id, "token": "reissued-token", "scopes": scopes}


def env(now=NOW):
    clock = Clock(now)
    store = WakeStore(clock)
    deps = Deps(store=store, raw=None, mock=Mock(), policy=None, events=None, pseudonym_key=b"k" * 32, clock=clock)
    return deps, store, clock


def officer_doc(generation=1):
    doc, _ = drive(START, acts())
    assert doc["run"]["phase"] == "officer"
    if generation > 1:
        doc["run"]["generation"] = generation
    return doc


def at_step(name, started_at):
    """name 단계 명령이 막 나간 문서. 실행 중 표시는 워커·드라이버처럼 입력 없이 건다."""
    step = transition(None, Event("start", payload=START), NOW)
    stubs = acts()
    while True:
        (cmd,) = step.commands
        if cmd.step == name:
            step.doc["run"]["running"] = {"token": cmd.token, "started_at": started_at.isoformat(), "step": cmd.step,
                                          "owner": "o"}
            return step.doc, cmd
        step = transition(step.doc, Event("step_done", cmd.token, stubs[cmd.step](cmd.payload)), NOW)


def minute(at):
    return at.astimezone(UTC).strftime("%Y%m%d%H%M")


# ---- 신청 여정 타이머 ----


def test_wake_sends_due_journey_timer_once():
    deps, store, clock = env()
    store.upsert("applications", officer_doc())
    wake_at = store.docs[("applications", APP)]["run"]["wake_at"]
    clock.now = datetime.fromisoformat(wake_at) + timedelta(seconds=1)
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["journey_timers"] == 1
    clock.now += timedelta(seconds=30)
    run_wake(deps, bus, clock)
    (envelope,) = bus.sent
    assert envelope.queue == "journey" and envelope.session_id == APP
    assert envelope.message_id == f"{APP}:timer:{wake_at}:{minute(clock.now)}"
    assert envelope.body == {"kind": "timer", "token": wake_at, "generation": 1}
    application_id, event = event_from_message(envelope.body, envelope.session_id)
    assert (application_id, event.kind, event.token, event.generation) == (APP, "timer", wake_at, 1)
    # 다음 분 회차는 다시 보낸다(판정 R11). 시계 차이로 버려진 타이머를 다음 분에 다시 깨운다.
    clock.now += timedelta(minutes=1)
    run_wake(deps, bus, clock)
    assert [e.message_id for e in bus.sent] == [
        f"{APP}:timer:{wake_at}:{minute(clock.now - timedelta(minutes=1))}",
        f"{APP}:timer:{wake_at}:{minute(clock.now)}",
    ]


def test_wake_timer_carries_generation_of_restarted_run():
    deps, store, clock = env()
    store.upsert("applications", officer_doc(generation=2))
    wake_at = store.docs[("applications", APP)]["run"]["wake_at"]
    clock.now = datetime.fromisoformat(wake_at)
    bus = FakeBus()
    run_wake(deps, bus, clock)
    (envelope,) = bus.sent
    assert envelope.message_id == f"{APP}~g2:timer:{wake_at}:{minute(clock.now)}"
    assert envelope.body["generation"] == 2


def test_wake_ignores_timer_not_yet_due():
    deps, store, clock = env()
    store.upsert("applications", officer_doc())
    clock.now = datetime.fromisoformat(store.docs[("applications", APP)]["run"]["wake_at"]) - timedelta(seconds=1)
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["journey_timers"] == 0 and bus.sent == []


def test_wake_skips_journey_timers_when_bus_off():
    deps, store, clock = env()
    doc = officer_doc()
    doc["run"]["outbox"] = [Envelope("journey", {"kind": "withdrawn"}, f"{APP}:withdrawn:c-1", APP).to_dict()]
    store.upsert("applications", doc)
    doc = store.read("applications", APP, APP)
    clock.now = datetime.fromisoformat(doc["run"]["wake_at"]) + timedelta(hours=1)
    counts = run_wake(deps, None, clock)
    assert (counts["journey_timers"], counts["outbox"], counts["stale"]) == (0, 0, 0)
    assert store.read("applications", APP, APP) == doc


# ---- outbox ----


def test_wake_resends_stale_outbox():
    deps, store, clock = env()
    doc = officer_doc()
    doc["run"]["wake_at"] = None
    item = Envelope("journey", {"kind": "withdrawn", "consent_id": "c-1"}, f"{APP}:withdrawn:c-1", APP)
    doc["run"]["outbox"] = [item.to_dict()]
    store.upsert("applications", doc)
    bus = FakeBus()
    # 1분 안의 outbox는 저장한 처리자가 보내는 중일 수 있어 건드리지 않는다.
    clock.now = NOW + timedelta(seconds=30)
    assert run_wake(deps, bus, clock)["outbox"] == 0 and bus.sent == []
    clock.now = NOW + timedelta(minutes=2)
    assert run_wake(deps, bus, clock)["outbox"] == 1
    assert bus.sent == [item]
    assert store.read("applications", APP, APP)["run"]["outbox"] == []


# ---- 낡은 실행 중 표시(판정 R1, R13) ----


def test_wake_resends_stale_assess_command_rebuilt_from_doc():
    deps, store, clock = env(NOW + timedelta(minutes=31))
    doc, cmd = at_step("assess_credit", NOW)
    store.upsert("applications", doc)
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["stale"] == 1
    (envelope,) = bus.sent
    assert envelope.queue == "agent-assess" and envelope.session_id is None
    assert envelope.message_id == f"{APP}:assess_credit:1:stale:{NOW.isoformat()}"
    assert envelope.body == cmd.envelope.body


def test_wake_resends_stale_assemble_with_reissued_token():
    deps, store, clock = env(NOW + timedelta(minutes=31))
    doc, cmd = at_step("assemble_data", NOW)
    store.upsert("applications", doc)
    bus = FakeBus()
    run_wake(deps, bus, clock)
    (envelope,) = bus.sent
    assert envelope.queue == "agent-assemble"
    assert envelope.message_id == f"{APP}:assemble_data:1:stale:{NOW.isoformat()}"
    assert envelope.body == {**cmd.envelope.body, "payload": {**cmd.payload, "token": "reissued-token"}}
    assert deps.mock.reissued == [(doc["consent"]["consent_id"], doc["consent"]["scopes"])]


@pytest.mark.parametrize("value", [{"token": "t"}, None])
def test_wake_resends_recorded_remote_result_without_reissue(value):
    deps, store, clock = env(NOW + timedelta(minutes=31))
    doc, cmd = at_step("assemble_data", NOW)
    doc["run"]["generation"] = 2
    result = {"token": cmd.token, "value": value} if value else {"token": cmd.token, "error": "SourceError: x"}
    doc["run"]["result"] = result
    store.upsert("applications", doc)
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["stale"] == 1
    (envelope,) = bus.sent
    assert deps.mock.reissued == []
    assert (envelope.queue, envelope.session_id) == ("journey", APP)
    assert envelope.message_id == f"{APP}~g2:{cmd.token}:done"
    kind = "step_done" if value else "step_failed"
    assert envelope.body == {"kind": kind, "application_id": APP, "token": cmd.token,
                             "payload": value if value else "SourceError: x", "generation": 2}


@pytest.mark.parametrize("status", [401, 403, 404])
def test_wake_fails_stale_assemble_when_consent_ended(status):
    deps, store, clock = env(NOW + timedelta(minutes=31))
    doc, cmd = at_step("assemble_data", NOW)
    store.upsert("applications", doc)
    deps.mock.error = SourceError(status, "consent_revoked")
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["stale"] == 1
    (envelope,) = bus.sent
    assert (envelope.queue, envelope.session_id) == ("journey", APP)
    assert envelope.message_id == f"{APP}:{cmd.token}:done"
    assert envelope.body == {"kind": "step_failed", "application_id": APP, "token": cmd.token,
                             "payload": "SourceError: consent_revoked", "generation": 1}
    # 이 step_failed로 여정이 신청을 실패로 끝내고 목적 종료로 간다(매분 같은 재발급 실패를 반복하지 않는다).
    _, event = event_from_message(envelope.body, envelope.session_id)
    step = transition(store.read("applications", APP, APP), event, clock.now)
    assert step.doc["run"]["phase"] == "end_purpose"
    assert [c.step for c in step.commands] == ["end_consent_purpose"]


@pytest.mark.parametrize("error", [SourceError(503, "unavailable"), SourceError(None, "ConnectError")])
def test_wake_retries_stale_assemble_on_transient_reissue_error(error, caplog):
    deps, store, clock = env(NOW + timedelta(minutes=31))
    doc, cmd = at_step("assemble_data", NOW)
    store.upsert("applications", doc)
    deps.mock.error = error
    bus = FakeBus()
    with caplog.at_level(logging.WARNING, logger="journey.wake"):
        assert run_wake(deps, bus, clock)["stale"] == 0
    assert bus.sent == [] and "reason=SourceError" in caplog.text
    deps.mock.error = None
    clock.now += timedelta(minutes=1)
    assert run_wake(deps, bus, clock)["stale"] == 1
    assert [e.queue for e in bus.sent] == ["agent-assemble"]


def test_wake_sends_resume_for_stale_inline_marker_even_with_result():
    deps, store, clock = env(NOW + timedelta(minutes=30))
    doc, cmd = at_step("underwrite", NOW)
    doc["run"]["generation"] = 2
    doc["run"]["result"] = {"token": cmd.token, "value": {"recorded": True}}
    store.upsert("applications", doc)
    bus = FakeBus()
    run_wake(deps, bus, clock)
    (envelope,) = bus.sent
    assert (envelope.queue, envelope.session_id) == ("journey", APP)
    assert envelope.message_id == f"{APP}~g2:resume:{NOW.isoformat()}"
    assert envelope.body == {"kind": "resume", "generation": 2}
    assert event_from_message(envelope.body, envelope.session_id)[1] == Event("resume", generation=2)


def test_wake_leaves_fresh_running_marker_alone():
    deps, store, clock = env(NOW + timedelta(minutes=29))
    store.upsert("applications", at_step("underwrite", NOW)[0])
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["stale"] == 0 and bus.sent == []


# ---- 잡히지 않은 원격 단계(리뷰 #6) ----


def dispatched(name, resends=0, due=NOW):
    """name 원격 명령을 브로커가 받았지만 워커가 잡지 않은 문서."""
    doc, cmd = at_step(name, NOW)
    doc["run"]["running"] = None
    doc["run"]["dispatch"] = {"token": cmd.token, "due": due.isoformat(), "resends": resends}
    return doc, cmd


def test_redispatch_resends_unclaimed_remote_step():
    deps, store, clock = env(NOW + timedelta(seconds=1))
    doc, cmd = dispatched("assemble_data")
    store.upsert("applications", doc)
    bus = FakeBus()
    counts = run_wake(deps, bus, clock)
    assert counts["redispatch"] == 1 and counts["stale"] == 0
    (envelope,) = bus.sent
    assert envelope.queue == "agent-assemble"
    assert envelope.message_id == f"{APP}:{cmd.token}:redispatch:1"
    assert envelope.body == {**cmd.envelope.body, "payload": {**cmd.payload, "token": "reissued-token"}}
    assert store.read("applications", APP, APP)["run"]["dispatch"] == {
        "token": cmd.token, "resends": 1, "due": (clock.now + timedelta(minutes=30)).isoformat()}
    # 같은 회차를 다시 돌려도 기한이 늘어 다시 보내지 않는다.
    assert run_wake(deps, bus, clock)["redispatch"] == 0 and len(bus.sent) == 1


@pytest.mark.parametrize("change", ["claimed", "recorded", "moved", "not_due"])
def test_redispatch_skips_claimed_or_recorded_or_moved(change):
    deps, store, clock = env(NOW + timedelta(seconds=1))
    doc, cmd = dispatched("assess_credit")
    run = doc["run"]
    if change == "claimed":
        run["running"] = {"token": cmd.token, "started_at": clock.now.isoformat(), "step": cmd.step, "owner": "o"}
    elif change == "recorded":
        run["result"] = {"token": cmd.token, "value": {}}
    elif change == "moved":
        run["dispatch"]["token"] = "assemble_data:1"
    else:
        run["dispatch"]["due"] = (clock.now + timedelta(seconds=1)).isoformat()
    store.upsert("applications", doc)
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["redispatch"] == 0 and bus.sent == []


def test_redispatch_permanent_source_error_fails_step():
    deps, store, clock = env(NOW + timedelta(seconds=1))
    doc, cmd = dispatched("assemble_data")
    store.upsert("applications", doc)
    deps.mock.error = SourceError(401, "consent_revoked")
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["redispatch"] == 1
    (envelope,) = bus.sent
    assert (envelope.queue, envelope.message_id) == ("journey", f"{APP}:{cmd.token}:done")
    assert envelope.body["kind"] == "step_failed" and envelope.body["payload"] == "SourceError: consent_revoked"


def test_unclaimed_after_three_resends_fails_journey():
    deps, store, clock = env(NOW + timedelta(seconds=1))
    doc, cmd = dispatched("assemble_data", resends=3)
    store.upsert("applications", doc)
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["redispatch"] == 1
    (envelope,) = bus.sent
    assert (envelope.queue, envelope.session_id) == ("journey", APP)
    assert envelope.message_id == f"{APP}:{cmd.token}:done"
    assert envelope.body["kind"] == "step_failed"
    assert envelope.body["payload"] == "DispatchUnclaimed: dispatch_unclaimed after 3 resends"
    assert deps.mock.reissued == []
    _, event = event_from_message(envelope.body, envelope.session_id)
    step = transition(store.read("applications", APP, APP), event, clock.now)
    assert step.doc["status"] == "failed" and step.doc["error"]["stage"] == "assemble_data"


# ---- 동의 타이머 ----


@pytest.mark.parametrize("state", ["waiting", "deleting"])
def test_wake_deletes_expired_consent_when_bus_off(state):
    clock = Clock()
    deps = replace(make_deps(usd_mock_client()), store=WakeStore(clock))
    grant = request_consent(deps, {**USD, "application_id": APP, "applicant_id": "seller-bakery-20"})
    cid = grant["consent_id"]
    assemble_data(deps, {**USD, "application_id": APP, **{k: grant[k] for k in ("consent_id", "token", "scopes")}})
    consent = deps.store.read("consents", cid, cid)
    if state == "waiting":
        clock.now = datetime.fromisoformat(consent["expires_at"]) + timedelta(minutes=1)
        reason = "expired"
    else:
        # 삭제를 맡은 처리자가 멈춘 동의. 30분 뒤 wake_at에 같은 사유로 다시 지운다.
        consent["lifecycle"].update(state="deleting", ended={"action": "revoke", "by": "borrower:a"},
                                    wake_at=(clock.now + timedelta(minutes=30)).isoformat())
        deps.store.upsert("consents", consent)
        clock.now += timedelta(minutes=31)
        reason = "revoked"
    counts = run_wake(deps, None, clock)
    assert counts["consent_timers"] == 1
    lifecycle = deps.store.read("consents", cid, cid)["lifecycle"]
    assert lifecycle["state"] == "deleted" and lifecycle["result"]["reason"] == reason
    proof = deps.store.read(PROOFS_CONTAINER, cid, cid)
    assert proof["complete"] and all(i["verified"] for i in proof["items"])


# ---- 동의 명령 inbox ----


def consent_env(now=NOW):
    deps, store, clock = env(now)
    expires = NOW + timedelta(days=20)
    store.upsert("consents", {**USD, "id": "c-1", "consent_id": "c-1", "application_id": APP,
                              "expires_at": expires.isoformat(), "status": "granted",
                              "lifecycle": new_lifecycle(expires)})
    return deps, store, clock


def purpose_end(store, days, received):
    cmd = {**USD, "consent_id": "c-1", "action": "purpose_end", "requested_by": "system:journey",
           "purpose": "declined", "delete_at": (NOW + timedelta(days=days)).isoformat()}
    doc = inbox_doc(cmd, received)
    store.create_if_absent(INBOX_CONTAINER, doc)
    return doc["id"]


def test_wake_applies_inbox_purpose_end_when_bus_off():
    deps, store, clock = consent_env(NOW + timedelta(days=1))
    # 더 이른 delete_at이 먼저 왔다. 나중에 받은 더 늦은 값이 덮지 않는다.
    early = purpose_end(store, 5, NOW + timedelta(seconds=1))
    late = purpose_end(store, 10, NOW + timedelta(seconds=2))
    assert run_wake(deps, None, clock)["inbox"] == 2
    lifecycle = store.read("consents", "c-1", "c-1")["lifecycle"]
    assert lifecycle["delete_at"] == (NOW + timedelta(days=5)).isoformat() == lifecycle["wake_at"]
    assert lifecycle["state"] == "waiting" and lifecycle["purposed"]
    for inbox_id in (early, late):
        assert store.read(INBOX_CONTAINER, inbox_id, "c-1")["processed_at"] == clock.now.isoformat()
    # 처리한 명령은 다시 집지 않는다.
    assert run_wake(deps, None, clock)["inbox"] == 0


def test_wake_leaves_fresh_inbox_to_worker_when_bus_on():
    deps, store, clock = consent_env(NOW + timedelta(days=1))
    stale = purpose_end(store, 5, clock.now - timedelta(minutes=3))
    fresh = purpose_end(store, 4, clock.now - timedelta(seconds=30))
    assert run_wake(deps, FakeBus(), clock)["inbox"] == 1
    assert store.read(INBOX_CONTAINER, stale, "c-1")["processed_at"] == clock.now.isoformat()
    assert store.read(INBOX_CONTAINER, fresh, "c-1")["processed_at"] is None
    assert store.read("consents", "c-1", "c-1")["lifecycle"]["delete_at"] == (NOW + timedelta(days=5)).isoformat()


def test_fenced_wake_keeps_inbox_revoke_in_outbox_until_resume():
    # 판정 R22: pause 펜스 뒤 job-wake는 버스 없이 돈다. 마지막 큐 확인과 네임스페이스 삭제 사이에 들어온 철회도
    # 신청 outbox(Cosmos)에만 남고, resume 뒤 첫 job-wake가 신청 여정에 보낸다. 보내다 잃는 길이 없다.
    deps, store, clock = consent_env(NOW + timedelta(days=1))
    doc = officer_doc()
    doc["run"]["wake_at"] = None
    store.upsert("applications", doc)
    cmd = {**USD, "consent_id": "c-1", "action": "revoke", "requested_by": "borrower:a", "application_id": APP}
    inbox = inbox_doc(cmd, clock.now - timedelta(seconds=10))
    store.create_if_absent(INBOX_CONTAINER, inbox)

    counts = run_wake(deps, None, clock)
    assert counts["inbox"] == 1 and counts["outbox"] == 0
    assert store.read(INBOX_CONTAINER, inbox["id"], "c-1")["processed_at"] == clock.now.isoformat()
    assert store.read("consents", "c-1", "c-1")["lifecycle"]["ended"] == {"action": "revoke", "by": "borrower:a"}
    [item] = store.read("applications", APP, APP)["run"]["outbox"]
    assert item["message_id"].startswith(f"{APP}:") and item["message_id"].endswith(":withdrawn:c-1")
    # 펜스가 길어져도 다음 회차는 보내지 않고 같은 항목을 그대로 둔다.
    clock.now += timedelta(minutes=5)
    assert run_wake(deps, None, clock)["outbox"] == 0
    assert store.read("applications", APP, APP)["run"]["outbox"] == [item]

    bus = FakeBus()
    clock.now += timedelta(minutes=1)
    assert run_wake(deps, bus, clock)["outbox"] == 1
    [sent] = bus.sent
    assert (sent.queue, sent.message_id, sent.session_id) == ("journey", item["message_id"], APP)
    assert sent.body == {"kind": "withdrawn", "application_id": APP, "consent_id": "c-1", "requested_by": "borrower:a",
                         "reason": "consent_revoked"}
    assert store.read("applications", APP, APP)["run"]["outbox"] == []


# ---- 격리 ----


def test_wake_isolates_item_failure(monkeypatch, caplog):
    deps, store, clock = consent_env()
    broken = officer_doc()
    broken.update(id="app-0", application_id="app-0")
    store.upsert("applications", broken)
    store.upsert("applications", officer_doc())
    inbox_id = purpose_end(store, 5, NOW)
    clock.now = datetime.fromisoformat(broken["run"]["wake_at"]) + timedelta(minutes=5)
    read = store.read

    def flaky(container, item_id, pk):
        if item_id == "app-0":
            raise RuntimeError("secret-token c-1")
        return read(container, item_id, pk)

    def down(_now_iso):
        raise TimeoutError("c-1")

    monkeypatch.setattr(store, "read", flaky)
    monkeypatch.setattr(store, "due_consents", down)
    bus = FakeBus()
    with caplog.at_level(logging.WARNING, logger="journey.wake"):
        counts = run_wake(deps, bus, clock)
    assert [e.session_id for e in bus.sent] == [APP]
    assert (counts["journey_timers"], counts["consent_timers"], counts["inbox"]) == (1, 0, 1)
    assert store.read(INBOX_CONTAINER, inbox_id, "c-1")["processed_at"] is not None
    assert "RuntimeError" in caplog.text and "TimeoutError" in caplog.text
    assert "secret-token" not in caplog.text and "c-1" not in caplog.text


# ---- 사후 재생 복구 ----


class Outbox:
    def __init__(self):
        self.sent = []

    def publish(self, topic, message, message_id, session_id=None):
        self.sent.append((topic, message, message_id, session_id))


def stalled_loan(store, updated_at):
    store.upsert("loans", {**USD, "id": "loan-1", "loan_id": "loan-1", "updated_at": updated_at.isoformat(),
                           "monitoring": {"replay_id": "rp-1", "status": "replaying", "processed_week": 0}})


def test_wake_requests_recovery_from_monitoring_worker():
    # job-wake는 loans를 읽기만 한다(권한 매트릭스). 복구 기록과 재발행은 monitoring 워커가 recover 명령으로 한다.
    deps, store, clock = env()
    deps = replace(deps, events=Outbox())
    stalled_loan(store, NOW - timedelta(minutes=16))
    before = copy.deepcopy(store.read("loans", "loan-1", "loan-1"))
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["replay"] == 1
    (command,) = [e for e in bus.sent if e.queue == "monitoring-replay"]
    assert command.body == {**USD, "loan_id": "loan-1", "action": "recover", "replay_id": "rp-1"}
    assert (command.message_id, command.session_id) == ("recover:loan-1:rp-1:1:1", None)
    assert deps.events.sent == [] and store.read("loans", "loan-1", "loan-1") == before
    # 워커가 아직 처리하지 않은 다음 분 회차는 같은 MessageId라 중복 감지가 거른다.
    clock.now += timedelta(minutes=1)
    run_wake(deps, bus, clock)
    assert len([e for e in bus.sent if e.queue == "monitoring-replay"]) == 1


def test_wake_waits_after_recovery_then_sends_next_attempt():
    deps, store, clock = env()
    stalled_loan(store, NOW - timedelta(minutes=40))
    doc = store.read("loans", "loan-1", "loan-1")
    doc["monitoring"]["recovery"] = {"week": 1, "count": 1, "at": (NOW - timedelta(minutes=5)).isoformat()}
    store.upsert("loans", doc)
    bus = FakeBus()
    assert run_wake(deps, bus, clock)["replay"] == 0
    clock.now += timedelta(minutes=11)
    assert run_wake(deps, bus, clock)["replay"] == 1
    assert [e.message_id for e in bus.sent if e.queue == "monitoring-replay"] == ["recover:loan-1:rp-1:1:2"]


def test_wake_skips_replay_recovery_when_bus_off(monkeypatch):
    deps, store, clock = env()
    deps = replace(deps, events=Outbox())
    stalled_loan(store, NOW - timedelta(minutes=16))
    monkeypatch.setattr(store, "stalled_replays", lambda *a: pytest.fail("bus off: 재생 복구를 하지 않는다"), raising=False)
    assert run_wake(deps, None, clock)["replay"] == 0
