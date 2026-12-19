"""컷오버 이전 스크립트(runtime.cutover.migrate, 판정 R17로 VNet 안 job-wake에서 실행) 테스트."""
import copy
from datetime import UTC, datetime

from journey.driver import _restartable, event_from_message
from journey.entry import parse_start
from runtime.cutover import migrate
from tests.orchestrator.test_driver import Env

NOW = datetime(2026, 12, 20, 3, 0, tzinfo=UTC)
PRODUCT = {"product_version": "usd-v1", "currency": "USD", "language": "en"}


class FakeStore:
    def __init__(self, applications=(), consents=()):
        self.docs = {"applications": {d["id"]: d for d in applications},
                     "consents": {d["id"]: d for d in consents}}
        self.writes = []

    def without_field(self, container, field):
        return [copy.deepcopy(d) for d in self.docs[container].values() if d.get(field) is None]

    def replace(self, container, document, etag):
        current = self.docs[container][document["id"]]
        if current.get("_etag") != etag:
            return False
        self.writes.append((container, document["id"]))
        self.docs[container][document["id"]] = {**copy.deepcopy(document), "_etag": f"{etag}+"}
        return True


def application(app_id, status, **extra):
    return {"id": app_id, "application_id": app_id, "applicant_id": "seller-1", **PRODUCT,
            "requested_amount_cents": 500_000, "requested_tenor_months": 6, "received_at": "2026-12-19T00:00:00+00:00",
            "submitted_at": None, "source": "console", "run_id": None, "status": status, "updated_at": None,
            "timeline": [{"status": "received", "at": "2026-12-19T00:00:00+00:00"}], "consent": None,
            "auto_adjust": None, "error": None, "sla": None, "_etag": "e1", **extra}


def awaiting(app_id, escalated):
    deadline = "2026-12-26T00:00:00+00:00" if escalated else "2026-12-20T01:00:00+00:00"
    return application(app_id, "escalated" if escalated else "awaiting_officer",
                       sla={"hours": 25, "close_hours": 168, "deadline": deadline, "escalated": escalated})


def consent(consent_id, **extra):
    return {"id": consent_id, "consent_id": consent_id, "applicant_id": "seller-1", "status": "granted",
            "expires_at": "2027-12-01T00:00:00+00:00", "notices": [], "_etag": "c1", **extra}


def test_migrate_awaiting_officer_restores_sla_wake():
    store = FakeStore([awaiting("app-sla", False), awaiting("app-esc", True)])
    counts = migrate(store, NOW)
    assert counts["officer"] == 2
    sla = store.docs["applications"]["app-sla"]["run"]
    assert (sla["phase"], sla["token"], sla["wake_at"], sla["wake_kind"]) == (
        "officer", "await_officer:1", "2026-12-20T01:00:00+00:00", "sla")
    # 판정 R6: 시작 요청 값이 sla에만 남아 있으므로 run에 다시 채운다.
    assert (sla["sla_hours"], sla["close_hours"], sla["outbox"], sla["running"]) == (25, 168, [], None)
    esc = store.docs["applications"]["app-esc"]["run"]
    assert (esc["wake_at"], esc["wake_kind"]) == ("2026-12-26T00:00:00+00:00", "close")
    assert store.docs["applications"]["app-esc"]["status"] == "escalated"


def test_migrate_mid_pipeline_fails_and_restarts():
    store = FakeStore([application("app-mid", "data_assembled", source="customer", run_id="load-1",
                                   auto_adjust={"granted_at": "2026-12-19T00:00:00+00:00"}),
                       application("app-done", "approved")])
    counts = migrate(store, NOW)
    assert counts["restarted"] == 1
    doc = store.docs["applications"]["app-mid"]
    assert doc["status"] == "failed"
    assert doc["error"]["stage"] == "cutover"
    assert doc["timeline"][-1] == {"status": "failed", "at": NOW.isoformat()}
    # 실패로 끝난 신청이라 기존 재시작 규칙(should_start: Failed 재시작)으로 드라이버가 다시 시작한다.
    assert _restartable(doc)
    [envelope] = doc["run"]["outbox"]
    assert envelope["queue"] == "journey"
    assert envelope["session_id"] == "app-mid"
    assert envelope["message_id"] == "start:app-mid~g2"
    req = parse_start(envelope["body"])
    assert req is not None
    assert (req.application_id, req.requested_amount_cents, req.source, req.run_id, req.auto_adjust_consent) == (
        "app-mid", 500_000, "customer", "load-1", True)
    assert "app-done" not in {i for _, i in store.writes}


def test_migrate_live_consent_sets_lifecycle_wake():
    reminded = consent("c-reminded", notices=[{"kind": "renewal", "at": "2027-11-24T00:00:00+00:00"}])
    purposed = consent("c-purposed", purpose_end={"purpose": "declined", "at": "2026-12-01T00:00:00+00:00",
                                                  "delete_at": "2026-12-31T00:00:00+00:00"})
    store = FakeStore(consents=[consent("c-fresh"), reminded, purposed, consent("c-revoked", status="revoked")])
    counts = migrate(store, NOW)
    assert counts["consents"] == 3
    fresh = store.docs["consents"]["c-fresh"]["lifecycle"]
    assert (fresh["state"], fresh["reminded"], fresh["wake_at"]) == ("waiting", False, "2027-11-24T00:00:00+00:00")
    again = store.docs["consents"]["c-reminded"]["lifecycle"]
    assert (again["reminded"], again["wake_at"]) == (True, "2027-12-01T00:00:00+00:00")
    ending = store.docs["consents"]["c-purposed"]["lifecycle"]
    assert (ending["purposed"], ending["delete_at"], ending["wake_at"]) == (
        True, "2026-12-31T00:00:00+00:00", "2026-12-31T00:00:00+00:00")
    assert "lifecycle" not in store.docs["consents"]["c-revoked"]


def test_migrate_is_idempotent():
    store = FakeStore([awaiting("app-sla", False), application("app-mid", "assessed")], [consent("c-1")])
    migrate(store, NOW)
    writes = list(store.writes)
    assert migrate(store, NOW) == {"officer": 0, "restarted": 0, "unrestartable": 0, "consents": 0, "conflicts": 0}
    assert store.writes == writes


def test_migrated_start_restarts_with_next_generation():
    store = FakeStore([application("app-1", "consent_granted")])
    migrate(store, NOW)
    migrated = {k: v for k, v in store.docs["applications"]["app-1"].items() if k != "_etag"}
    e = Env()
    e.seed(migrated)
    # job-wake가 outbox를 보내기 전에 journey 워커가 시작을 받아도 새 세대로 다시 시작한다(판정 R12).
    [envelope] = migrated["run"]["outbox"]
    app_id, event = event_from_message(envelope["body"], envelope["session_id"])
    e.driver.handle(app_id, event)
    doc = e.doc()
    assert doc["run"]["generation"] == 2
    assert doc["status"] != "failed"
    assert "app-1~g2:assemble_data:1" in [m.message_id for m in e.bus.sent]
    # 같은 시작이 다시 와도(outbox 재전송) 진행 중이라 무시한다.
    before = len(e.store.history)
    e.driver.handle(app_id, event)
    assert len(e.store.history) == before
