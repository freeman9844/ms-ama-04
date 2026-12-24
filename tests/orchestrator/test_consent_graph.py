"""동의 수명주기 상태 기계와 드라이버(Durable consent_lifecycle 대체). 옛 오케스트레이션·큐 테스트를 옮겼다."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from journey.activities import Deps, assemble_data, request_consent, schedule_lifecycle
from journey.consent import PROOFS_CONTAINER
from journey.consent_graph import ConsentDriver, ConsentEvent, consent_transition
from journey.driver import event_from_message
from journey.models import new_lifecycle, renewal_at
from mockapis.app import create_app as create_mock_app
from mockapis.demo import FlowStore
from shared.contracts import USD_V1
from tests.orchestrator.test_consent_lifecycle import AS_OF, NOW, SECRET, MemoryRaw, MemoryStore, make_deps
from tests.runtime.fakes import FakeBus

START = datetime(2026, 11, 1, 15, 0, tzinfo=UTC)
EXPIRES = START + timedelta(days=20)
USD = USD_V1.model_dump()


def boom(*_):
    raise RuntimeError("down")


class Clock:
    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now


def lifecycle_acts(**overrides):
    base = {
        "send_consent_notice": lambda p: {"kind": p["kind"], "source": "template", "title": "t"},
        "delete_consent_data": lambda p: {"proof_id": p["consent_id"], "complete": True, "reason": p["reason"]},
    }
    return base | overrides


class Harness:
    """동의 문서 하나와 드라이버. 활동은 호출만 기록하는 대역이다."""

    def __init__(self, acts=None, bus=None, lifecycle=True, store=None, **fields):
        self.store, self.clock, self.calls, self.sleeps = store or MemoryStore(), Clock(), [], []
        self.deps = Deps(store=self.store, raw=MemoryRaw(), mock=None, policy=None, events=None,
                         pseudonym_key=b"k" * 32, clock=self.clock, bus=bus)

        def record(name, fn):
            def call(deps, payload):
                self.calls.append((name, payload))
                return fn(payload)
            return call

        activities = {k: record(k, f) for k, f in (acts or lifecycle_acts()).items()}
        self.driver = ConsentDriver(self.deps, bus, self.clock, self.sleeps.append, activities=activities)
        if store is None:
            doc = {**USD, "id": "c-1", "consent_id": "c-1", "application_id": "app-1",
                   "expires_at": EXPIRES.isoformat(), "status": "granted", **fields}
            if lifecycle:
                doc.setdefault("lifecycle", new_lifecycle(datetime.fromisoformat(doc["expires_at"])))
            self.store.upsert("consents", doc)

    def doc(self):
        return self.store.read("consents", "c-1", "c-1")

    @property
    def lc(self):
        return self.doc()["lifecycle"]

    def wake(self):
        return datetime.fromisoformat(self.lc["wake_at"])

    def timer(self):
        """job-wake처럼 wake_at이 된 동의에 타이머 이벤트를 넣는다."""
        self.clock.now = max(self.clock.now, self.wake())
        return self.driver.handle("c-1", ConsentEvent("timer"))

    def command(self, action="revoke", **fields):
        payload = {**USD, "consent_id": "c-1", "action": action, "requested_by": "borrower:a", **fields}
        return self.driver.handle("c-1", ConsentEvent("command", action, payload))

    def names(self):
        return [(n, p.get("kind") or p.get("trigger")) for n, p in self.calls]

    def called(self, name):
        return [p for n, p in self.calls if n == name]


def application(h, phase, generation=1):
    h.store.upsert("applications", {"id": "app-1", "application_id": "app-1",
                                    "run": {"phase": phase, "generation": generation, "outbox": []}})


def end_payload(days, purpose="declined"):
    return {"requested_by": "system:journey", "purpose": purpose,
            "delete_at": (START + timedelta(days=days)).isoformat()}


# --- 수명주기(옛 consent_lifecycle 오케스트레이션) ---


def test_lifecycle_waits_in_chunks_reminds_then_expires():
    # 6일 쪼개기는 Durable 타이머 한도였다. 이제 wake_at은 갱신 시각, 그다음 만료 시각이다.
    h = Harness()
    assert h.wake() == START + timedelta(days=13)
    assert h.timer() == "raised"
    assert h.names() == [("send_consent_notice", "renewal")] and h.wake() == EXPIRES
    h.timer()
    assert h.lc["state"] == "deleted" and h.lc["wake_at"] is None
    assert h.lc["result"] == {"status": "deleted", "reason": "expired", "notice": "sent"}
    assert h.names() == [
        ("send_consent_notice", "renewal"),
        ("delete_consent_data", "timer"),
        ("send_consent_notice", "deletion"),
    ]
    assert h.called("delete_consent_data")[0] == {
        **USD, "consent_id": "c-1", "reason": "expired", "trigger": "timer", "requested_by": "system"
    }
    assert h.lc["ended"] == {"action": "timer", "by": "system"}


def test_revoke_during_wait_deletes_without_renewal():
    h = Harness()
    h.clock.now = START + timedelta(days=6)
    assert h.command("revoke", requested_by="borrower:seller-dailylook-01") == "raised"
    assert h.lc["result"]["reason"] == "revoked" and h.lc["state"] == "deleted"
    assert h.names() == [("delete_consent_data", "revoke"), ("send_consent_notice", "deletion")]
    assert h.called("delete_consent_data")[0]["requested_by"] == "borrower:seller-dailylook-01"
    # 끝난 동의의 늦은 타이머는 아무것도 하지 않는다.
    h.clock.now = EXPIRES
    assert h.driver.handle("c-1", ConsentEvent("timer")) == "ignored" and len(h.calls) == 2


def test_remind_now_sends_renewal_once_and_expire_now_ends():
    h = Harness()
    assert h.command("remind_now", requested_by="officer") == "raised"
    assert h.names() == [("send_consent_notice", "renewal")]
    # 안내를 보냈으니 다음 대기는 갱신 시점이 아니라 만료 시점을 향한다.
    assert h.wake() == EXPIRES
    h.clock.now = START + timedelta(days=12)
    h.command("expire_now", requested_by="officer")
    assert h.lc["result"]["reason"] == "expired"
    assert h.names() == [
        ("send_consent_notice", "renewal"),
        ("delete_consent_data", "expire_now"),
        ("send_consent_notice", "deletion"),
    ]


def test_initial_action_runs_without_waiting():
    h = Harness()
    h.command("revoke", requested_by="borrower:x")
    assert h.lc["result"]["reason"] == "revoked" and h.lc["wake_at"] is None
    assert h.called("delete_consent_data")[0]["requested_by"] == "borrower:x"


def test_initial_remind_now_then_waits_for_expiry():
    h = Harness()
    h.command("remind_now", requested_by="officer")
    assert h.names()[0] == ("send_consent_notice", "renewal") and h.wake() == EXPIRES
    h.timer()
    assert h.lc["state"] == "deleted" and h.names()[1] == ("delete_consent_data", "timer")


def test_already_expired_consent_is_deleted_without_renewal():
    h = Harness(expires_at=(START - timedelta(days=1)).isoformat())
    h.driver.handle("c-1", ConsentEvent("timer"))
    assert h.names() == [("delete_consent_data", "timer"), ("send_consent_notice", "deletion")]
    assert h.lc["result"]["reason"] == "expired"


def test_renewal_notice_failure_does_not_stop_expiry():
    h = Harness(lifecycle_acts(send_consent_notice=boom))
    h.timer()
    assert h.lc["reminded"] is True and h.wake() == EXPIRES
    h.timer()
    assert h.lc["result"] == {"status": "deleted", "reason": "expired", "notice": "failed"}


def test_deletion_failure_skips_deletion_notice():
    h = Harness(lifecycle_acts(delete_consent_data=boom))
    h.command("expire_now")
    assert h.lc["state"] == "deletion_failed" and h.lc["wake_at"] is None
    assert h.lc["result"] == {"status": "deletion_failed", "reason": "expired", "error": "down"}
    assert not h.called("send_consent_notice")
    # Durable RetryOptions처럼 5초 간격으로 3번 시도한다.
    assert len(h.called("delete_consent_data")) == 3 and h.sleeps == [5, 5]


def test_purpose_end_moves_expiry_and_skips_renewal():
    h = Harness()
    assert h.command("purpose_end", **end_payload(3)) == "raised"
    assert h.wake() == START + timedelta(days=3) and not h.calls
    h.timer()
    assert h.lc["result"] == {"status": "deleted", "reason": "purpose_ended", "notice": "sent"}
    assert h.names() == [("delete_consent_data", "purpose_end"), ("send_consent_notice", "deletion")]
    assert h.called("delete_consent_data")[0]["requested_by"] == "system:journey"


def test_earlier_purpose_end_wins():
    h = Harness()
    h.command("purpose_end", **end_payload(3))
    assert h.command("purpose_end", **end_payload(9)) == "raised"
    assert h.wake() == START + timedelta(days=3)
    assert datetime.fromisoformat(h.doc()["purpose_end"]["delete_at"]) == START + timedelta(days=3)


def test_revoke_during_purpose_grace_deletes_as_revoked():
    h = Harness()
    h.command("purpose_end", **end_payload(3))
    h.command("revoke", requested_by="borrower:x")
    assert h.lc["result"]["reason"] == "revoked"
    assert h.called("delete_consent_data")[0]["requested_by"] == "borrower:x"


def test_past_delete_at_deletes_without_timer():
    h = Harness()
    h.command("purpose_end", **end_payload(-1))
    assert h.lc["result"]["reason"] == "purpose_ended" and h.lc["state"] == "deleted"


def test_remind_now_after_purpose_end_sends_no_renewal():
    h = Harness()
    h.command("purpose_end", **end_payload(3))
    h.command("remind_now", requested_by="officer")
    assert not h.calls and h.wake() == START + timedelta(days=3)
    h.timer()
    assert h.lc["result"]["reason"] == "purpose_ended"
    assert h.names() == [("delete_consent_data", "purpose_end"), ("send_consent_notice", "deletion")]
    assert h.called("delete_consent_data")[0]["requested_by"] == "system:journey"


def test_initial_purpose_end_waits_for_grace():
    h = Harness(lifecycle=False)
    assert h.command("purpose_end", **end_payload(2)) == "started"
    assert h.wake() == START + timedelta(days=2) and not h.calls
    h.timer()
    assert h.lc["result"]["reason"] == "purpose_ended"
    assert h.names() == [("delete_consent_data", "purpose_end"), ("send_consent_notice", "deletion")]


def test_stalled_deletion_is_reissued_by_timer():
    # 삭제를 맡은 처리자가 죽으면(deleting에 남음) 30분 뒤 타이머가 같은 사유로 다시 지운다.
    h = Harness()
    doc = h.doc()
    step = consent_transition(doc, ConsentEvent("command", "revoke", {"requested_by": "borrower:a"}), START)
    assert h.store.replace("consents", step.consent, doc["_etag"])
    assert h.wake() == START + timedelta(minutes=30)
    h.clock.now = START + timedelta(minutes=10)
    assert h.driver.handle("c-1", ConsentEvent("timer")) == "ignored" and not h.calls
    assert h.timer() == "retried"
    assert h.names() == [("delete_consent_data", "revoke"), ("send_consent_notice", "deletion")]
    assert h.called("delete_consent_data")[0]["requested_by"] == "borrower:a"
    assert h.lc["state"] == "deleted"


# --- 명령 처리(옛 consent-lifecycle·consent-commands 큐) ---


def test_lifecycle_start_starts_once():
    # 수명주기 시작은 동의 문서에 lifecycle을 쓰는 것이다. 같은 동의에 다시 써도 하나다.
    store = MemoryStore()
    consent = {**USD, "id": "c-1", "consent_id": "c-1", "expires_at": EXPIRES.isoformat(), "status": "granted",
               "raw_container": "consent-c-1"}
    deps = Harness(lifecycle=False, store=store).deps
    schedule_lifecycle(deps, dict(consent))
    first = store.read("consents", "c-1", "c-1")["lifecycle"]
    assert first == new_lifecycle(EXPIRES)
    schedule_lifecycle(deps, dict(consent))
    assert store.read("consents", "c-1", "c-1")["lifecycle"] == first


def test_lifecycle_start_input_omits_absent_delete_at():
    h = Harness(lifecycle=False)
    h.driver.handle("c-1", ConsentEvent("timer"))
    assert h.lc["delete_at"] is None and "purpose_end" not in h.doc()


@pytest.mark.parametrize("phase", ["running", "waiting"])
def test_command_raises_event_and_withdraws_running_journey(phase):
    bus = FakeBus()
    h = Harness(bus=bus)
    application(h, phase, 1)
    assert h.command(application_id="app-1") == "raised"
    (envelope,) = bus.sent
    assert (envelope.queue, envelope.session_id, envelope.message_id) == ("journey", "app-1", "app-1:withdrawn:c-1")
    assert envelope.body == {"kind": "withdrawn", "application_id": "app-1", "consent_id": "c-1",
                             "requested_by": "borrower:a", "reason": "consent_revoked"}
    assert h.store.read("applications", "app-1", "app-1")["run"]["outbox"] == []
    assert h.lc["result"]["reason"] == "revoked"


def test_expire_now_withdraws_running_journey_as_expired():
    # 만료 명령에는 신청 번호가 없어도 동의 문서의 신청 번호로 대기 중인 신청을 끝낸다.
    bus = FakeBus()
    h = Harness(bus=bus)
    application(h, "waiting", 1)
    h.command("expire_now", requested_by="officer")
    (envelope,) = bus.sent
    assert envelope.message_id == "app-1:withdrawn:c-1"
    assert envelope.body == {"kind": "withdrawn", "application_id": "app-1", "consent_id": "c-1",
                             "requested_by": "officer", "reason": "consent_expired"}


def test_timer_expiry_withdraws_running_journey():
    bus = FakeBus()
    h = Harness(bus=bus)
    application(h, "waiting", 1)
    h.clock.now = EXPIRES
    h.driver.handle("c-1", ConsentEvent("timer"))
    (envelope,) = bus.sent
    assert envelope.body == {"kind": "withdrawn", "application_id": "app-1", "consent_id": "c-1",
                             "requested_by": "system", "reason": "consent_expired"}
    assert h.lc["result"]["reason"] == "expired"


def test_purpose_end_timer_does_not_withdraw():
    bus = FakeBus()
    h = Harness(bus=bus)
    application(h, "waiting", 1)
    h.command("purpose_end", **purpose_fields())
    h.clock.now = EXPIRES
    h.driver.handle("c-1", ConsentEvent("timer"))
    assert h.lc["ended"]["action"] == "purpose_end"
    assert not bus.sent and h.store.read("applications", "app-1", "app-1")["run"]["outbox"] == []


def test_expiry_of_finished_journey_sends_nothing():
    bus = FakeBus()
    h = Harness(bus=bus)
    application(h, "done", 1)
    h.command("expire_now", requested_by="officer")
    assert bus.sent == [] and h.store.read("applications", "app-1", "app-1")["run"]["outbox"] == []
    assert h.lc["result"]["reason"] == "expired"


def test_command_does_not_withdraw_finished_journey_or_on_other_actions():
    bus = FakeBus()
    h = Harness(bus=bus)
    application(h, "done", 1)
    h.command("remind_now", application_id="app-1")
    assert h.store.read("applications", "app-1", "app-1")["run"]["outbox"] == [] and not bus.sent
    h.command(application_id="app-1")
    assert not bus.sent and h.store.read("applications", "app-1", "app-1")["run"]["outbox"] == []
    assert h.lc["result"]["reason"] == "revoked"


def test_command_without_lifecycle_backfills_from_consent_doc():
    h = Harness(lifecycle=False)
    assert h.command("expire_now", requested_by="officer") == "started"
    assert h.lc["expires_at"] == EXPIRES.isoformat() and h.lc["ended"] == {"action": "expire_now", "by": "officer"}
    assert h.called("delete_consent_data")[0]["requested_by"] == "officer"


@pytest.mark.parametrize(("ended", "trigger"), [("revoked", "revoke"), ("expired", "expire_now")])
def test_command_after_failed_deletion_restarts_lifecycle_to_retry(ended, trigger):
    bus = FakeBus()
    h = Harness(bus=bus, lifecycle=False, status=ended, deletion_complete=False)
    application(h, "running", 1)
    assert h.command("remind_now", requested_by="officer", application_id="app-1") == "retried"
    assert h.names() == [("delete_consent_data", trigger), ("send_consent_notice", "deletion")]
    assert h.called("delete_consent_data")[0]["requested_by"] == "officer"
    assert not bus.sent  # 재시도는 신청 여정에 알리지 않는다
    h.store.upsert("consents", {**h.doc(), "deletion_complete": True})
    assert h.command("remind_now", requested_by="officer", application_id="app-1") == "ignored"
    assert len(h.called("delete_consent_data")) == 1


def test_command_after_failed_lifecycle_deletion_retries_same_reason():
    h = Harness(lifecycle_acts(delete_consent_data=boom))
    h.command("expire_now", requested_by="officer")
    assert h.lc["state"] == "deletion_failed"
    h.driver.activities = {**h.driver.activities, "delete_consent_data": lambda d, p: (h.calls.append(
        ("delete_consent_data", p)), {"proof_id": "c-1", "complete": True, "reason": p["reason"]})[1]}
    h.store.upsert("consents", {**h.doc(), "status": "expired", "deletion_complete": False})
    assert h.command("remind_now", requested_by="admin") == "retried"
    assert h.lc["state"] == "deleted" and h.called("delete_consent_data")[-1]["trigger"] == "expire_now"
    assert h.called("delete_consent_data")[-1]["requested_by"] == "admin"


DELETE_AT = (START + timedelta(days=30)).isoformat()


def purpose_fields(delete_at=DELETE_AT, purpose="declined"):
    return {"requested_by": "system:journey", "purpose": purpose, "delete_at": delete_at}


def test_purpose_end_command_records_schedule_and_raises_event():
    bus = FakeBus()
    h = Harness(bus=bus)
    application(h, "running", 1)
    assert h.command("purpose_end", **purpose_fields()) == "raised"
    record = h.doc()["purpose_end"]
    assert (record["purpose"], datetime.fromisoformat(record["delete_at"])) == ("declined", START + timedelta(days=30))
    assert datetime.fromisoformat(record["at"]).tzinfo is not None
    assert h.doc()["status"] == "granted"
    assert not bus.sent  # 철회가 아니므로 신청 여정에는 알리지 않는다
    assert (h.lc["purposed"], h.lc["purpose_by"]) == (True, "system:journey")
    assert datetime.fromisoformat(h.lc["delete_at"]) == START + timedelta(days=30)
    assert h.wake() == EXPIRES  # 만료가 유예보다 먼저다


def test_purpose_end_keeps_earlier_recorded_delete_at():
    earlier = {"purpose": "declined", "at": START.isoformat(), "delete_at": (START + timedelta(days=5)).isoformat()}
    h = Harness(purpose_end=earlier)
    assert h.command("purpose_end", **purpose_fields(purpose="loan_repaid")) == "raised"
    assert h.doc()["purpose_end"] == earlier
    assert h.wake() == START + timedelta(days=5)


def test_purpose_end_without_lifecycle_starts_with_delete_at():
    h = Harness(lifecycle=False)
    assert h.command("purpose_end", **purpose_fields()) == "started"
    assert h.lc["purposed"] is True and h.lc["purpose_by"] == "system:journey"
    assert datetime.fromisoformat(h.lc["delete_at"]) == START + timedelta(days=30)
    assert h.doc()["purpose_end"]["purpose"] == "declined"


def test_purpose_end_for_deleted_consent_is_ignored_and_doc_untouched():
    h = Harness(lifecycle=False, status="purpose_ended", deletion_complete=True)
    before = h.doc()
    assert h.command("purpose_end", **purpose_fields()) == "ignored"
    assert h.doc() == before and not h.calls


def test_command_after_failed_purpose_end_deletion_retries_with_recorded_delete_at():
    record = {"purpose": "declined", "at": START.isoformat(), "delete_at": (START + timedelta(days=5)).isoformat()}
    h = Harness(lifecycle=False, status="purpose_ended", deletion_complete=False, purpose_end=record)
    h.clock.now = START + timedelta(days=6)
    assert h.command("remind_now", requested_by="officer") == "retried"
    assert h.names() == [("delete_consent_data", "purpose_end"), ("send_consent_notice", "deletion")]
    assert datetime.fromisoformat(h.lc["delete_at"]) == START + timedelta(days=5)
    assert h.doc()["purpose_end"] == record


def test_command_for_unknown_completed_or_invalid_is_dropped():
    h = Harness(store=MemoryStore())
    assert h.command() == "unknown"
    done = Harness(lifecycle=False, status="revoked", deletion_complete=True)
    assert done.command(application_id="app-1") == "ignored" and not done.calls
    assert h.command(action="extend") == "invalid"
    assert Harness().command(requested_by="") == "invalid"


@pytest.mark.parametrize("stored", [USD, {}])
def test_lifecycle_and_command_dispatch_only_for_matching_stored_contract(stored):
    store = MemoryStore()
    store.upsert("consents", dict(stored, id="c-1", consent_id="c-1", application_id="app-1",
                                  expires_at=EXPIRES.isoformat(), status="granted",
                                  lifecycle=new_lifecycle(EXPIRES)))
    h = Harness(store=store)
    untagged = {k: v for k, v in {"consent_id": "c-1", "action": "revoke", "requested_by": "borrower:a"}.items()}
    assert h.driver.handle("c-1", ConsentEvent("command", "revoke", untagged)) == "invalid"
    if not stored:  # 태그 없는 옛 동의는 USD 명령으로도 다루지 않는다.
        assert h.command() == "invalid" and not h.calls
        return
    assert h.command(application_id="other") == "invalid" and not h.calls
    assert h.command() == "raised"
    assert h.called("delete_consent_data")[0]["requested_by"] == "borrower:a"


@pytest.mark.parametrize("enabled", [True, False])
def test_cutover_revoke_and_prove_usd_consent(enabled):
    from console.app import create_app
    from consolepreview.fixtures import build_deps
    from tests.console.test_privacy import FakePrivacy
    from tests.console.test_usd_views import token

    mock_client = TestClient(create_mock_app(FlowStore(AS_OF), SECRET, lambda: NOW))
    worker = make_deps(mock_client)
    ui = build_deps()
    ui.usd_origination_enabled = enabled
    ui.privacy = FakePrivacy([], [], [])
    client = TestClient(create_app(ui))
    seller = "seller-bakery-20"
    tags = USD_V1.model_dump()
    app_id = "privacy-usd"
    grant = request_consent(worker, dict(tags, application_id=app_id, applicant_id=seller))
    cid, bearer = grant["consent_id"], grant["token"]
    result = assemble_data(worker, dict(tags, application_id=app_id,
                           **{k: grant[k] for k in ("consent_id", "token", "scopes")}))
    assert result["status"] == "complete"
    ui.privacy.consents[cid] = worker.store.read("consents", cid, cid)

    path = f"/borrower/{seller}/consents"
    csrf = token(client.get(path).text)
    assert client.post(f"{path}/{cid}/revoke", data={"csrf": csrf}).status_code == 202
    queue, msg = ui.queue.sent[-1]
    assert queue == "consent-commands"
    assert all(msg.get(k) == tags.get(k) for k in tags)
    assert worker.store.read("consents", cid, cid)["lifecycle"]["state"] == "waiting"
    driver = ConsentDriver(worker, None, lambda: NOW)
    assert driver.handle(cid, ConsentEvent("command", msg["action"], msg)) == "raised"
    lifecycle = worker.store.read("consents", cid, cid)["lifecycle"]
    assert lifecycle["state"] == "deleted" and lifecycle["result"]["reason"] == "revoked"
    proof = worker.store.read(PROOFS_CONTAINER, cid, cid)
    event = worker.events.sent[-1][1]
    assert event["type"] == "consent.revoked" and all(event.get(k) == tags.get(k) for k in tags)
    assert proof["complete"] and proof["manifest"] and all(i["verified"] for i in proof["items"])
    assert worker.raw.manifest(f"consent-{cid}") is None
    assert mock_client.get("/mydata/profile", headers={"Authorization": "Bearer " + bearer}).status_code == 401
    ui.privacy.proofs[cid] = proof
    assert "transactions.json" in client.get(f"{path}/{cid}/proof").text


# --- 새 동작 ---


class NoQueue:
    def send(self, queue, message):
        raise AssertionError("수명주기는 큐를 쓰지 않는다")


def test_schedule_lifecycle_sets_wake_at_renewal_without_queue():
    store = MemoryStore()
    deps = replace(Harness(lifecycle=False, store=store).deps, queue=NoQueue())
    consent = {**USD, "id": "c-1", "consent_id": "c-1", "expires_at": EXPIRES.isoformat(), "status": "granted",
               "raw_container": "consent-c-1"}
    schedule_lifecycle(deps, dict(consent))
    lc = store.read("consents", "c-1", "c-1")["lifecycle"]
    assert (lc["state"], lc["wake_at"]) == ("waiting", renewal_at(EXPIRES).isoformat())
    assert lc["ended"] is None and not lc["reminded"] and not lc["purposed"]


def test_revoke_command_sends_withdrawal_to_journey_session():
    bus = FakeBus()
    h = Harness(bus=bus)
    application(h, "waiting", 1)
    h.command(application_id="app-1")
    (envelope,) = bus.sent
    assert (envelope.queue, envelope.session_id, envelope.message_id) == ("journey", "app-1", "app-1:withdrawn:c-1")
    # 신청 드라이버가 철회 이벤트로 읽는다(세대 검사 면제, R15).
    application_id, event = event_from_message(envelope.body, envelope.session_id)
    assert (application_id, event.kind) == ("app-1", "withdrawn")
    assert event.payload == {"consent_id": "c-1", "requested_by": "borrower:a", "reason": "consent_revoked"}
    # 재전달된 철회 명령도 같은 MessageId로 철회만 다시 낸다(중복은 버스가 거른다).
    assert h.command(application_id="app-1") == "raised"
    assert [e.message_id for e in bus.sent] == ["app-1:withdrawn:c-1"]
    assert h.store.read("applications", "app-1", "app-1")["run"]["outbox"] == []
    assert len(h.called("delete_consent_data")) == 1


def test_revoke_without_bus_puts_withdrawal_in_application_outbox():
    h = Harness()
    application(h, "running", 2)
    h.command(application_id="app-1")
    (item,) = h.store.read("applications", "app-1", "app-1")["run"]["outbox"]
    # 2세대 실행이라 MessageId에 세대 접두가 붙는다(R12).
    assert (item["queue"], item["session_id"]) == ("journey", "app-1")
    assert item["message_id"] == "app-1~g2:withdrawn:c-1"
    assert item["body"]["kind"] == "withdrawn"
    assert h.lc["result"]["reason"] == "revoked"


def test_redelivered_revoke_after_failed_withdrawal_and_deletion_sends_withdrawal():
    # 첫 전달: 신청 문서 읽기가 실패하고, 삭제는 동의를 revoked로 바꾼 뒤 실패한다(deletion_failed).
    # 재전달은 삭제 재시도 분기로 가지만 신청 철회도 다시 내야 한다.
    bus = FakeBus()
    attempts = []

    def delete(payload):
        attempts.append(payload["trigger"])
        h.store.upsert("consents", {**h.doc(), "status": "revoked", "deletion_complete": False})
        if len(attempts) <= 3:
            raise RuntimeError("down")
        return {"proof_id": "c-1", "complete": True, "reason": payload["reason"]}

    h = Harness(lifecycle_acts(delete_consent_data=delete), bus=bus)
    application(h, "waiting", 1)
    read = h.store.read
    failures = []

    def flaky_read(container, item_id, partition_key):
        if container == "applications" and not failures:
            failures.append(item_id)
            raise TimeoutError("cosmos down")
        return read(container, item_id, partition_key)

    h.store.read = flaky_read
    with pytest.raises(TimeoutError):
        h.command(application_id="app-1")
    assert not bus.sent and h.lc["state"] == "deletion_failed" and h.doc()["status"] == "revoked"

    assert h.command(application_id="app-1") == "retried"
    assert [e.message_id for e in bus.sent] == ["app-1:withdrawn:c-1"]
    assert h.lc["state"] == "deleted" and attempts == ["revoke"] * 4
