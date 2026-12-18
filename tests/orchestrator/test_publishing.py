"""번역 요청 쓰기 시 발행(PublishingStore)·재발행(run_wake)·처리(handle_pretranslate) 테스트."""

import logging
from datetime import timedelta

import pytest

from journey.publishing import PublishingStore
from journey.pretranslate import handle_pretranslate
from journey.wake import run_wake
from tests.orchestrator.graph_driver import NOW
from tests.orchestrator.test_pretranslate import FakeTranslator, app_doc, make_deps
from tests.orchestrator.test_wake import Clock, WakeStore, env
from tests.runtime.fakes import FakeBus

APP = "app-1"
BODY = {"source": "applications", "id": APP, "pk": APP}


class Store(WakeStore):
    def replace_batch(self, container, partition_key, documents):
        for document in documents:
            self.upsert(container, document)
        return True


def publishing(clock=None):
    clock = clock or Clock()
    bus = FakeBus()
    inner = Store(clock)
    return PublishingStore(inner, bus), inner, bus, clock


def test_upsert_on_source_publishes_once():
    store, _, bus, _ = publishing()
    store.upsert("applications", app_doc())
    (sent,) = bus.sent
    assert (sent.queue, sent.body, sent.message_id) == ("pretranslate", BODY, "pt:applications:app-1:1")
    assert sent.session_id is None


@pytest.mark.parametrize("write", ["create_if_absent", "replace", "replace_batch"])
def test_other_writes_on_source_publish_with_etag(write):
    store, inner, bus, _ = publishing()
    inner.upsert("loans", {"id": "l1", "loan_id": "l1"})
    doc = {"id": "l1", "loan_id": "l1", "summary": "x"}
    if write == "create_if_absent":
        store.create_if_absent("alerts", {"id": "a1", "loan_id": "l1"})
        expected = {"source": "alerts", "id": "a1", "pk": "l1"}
    elif write == "replace":
        assert store.replace("loans", doc, "1")
        expected = {"source": "loans", "id": "l1", "pk": "l1"}
    else:
        assert store.replace_batch("loans", "l1", [doc])
        expected = {"source": "loans", "id": "l1", "pk": "l1"}
    (sent,) = bus.sent
    assert sent.body == expected and sent.message_id.startswith(f"pt:{expected['source']}:{expected['id']}:")


def test_non_source_container_does_not_publish():
    store, _, bus, _ = publishing()
    store.upsert("consents", {"id": "c1", "consent_id": "c1"})
    store.create_if_absent("translations", {"id": "t1", "owner_id": APP})
    assert bus.sent == []


def test_failed_replace_does_not_publish():
    store, inner, bus, _ = publishing()
    inner.upsert("applications", app_doc())
    assert store.replace("applications", app_doc(), "stale-etag") is False
    assert bus.sent == []


def test_publish_failure_does_not_fail_write(caplog):
    store, inner, bus, _ = publishing()
    bus.fail_next = 1
    with caplog.at_level(logging.WARNING, logger="journey.publishing"):
        store.upsert("applications", app_doc(summary="Gana Mart"))
    assert inner.read("applications", APP, APP)["assessment"]["summary"] == "Gana Mart"
    assert bus.sent == []
    assert "RuntimeError" in caplog.text and "bus unavailable" not in caplog.text and "Gana Mart" not in caplog.text


def test_reads_and_queries_pass_through():
    store, inner, _, _ = publishing()
    inner.upsert("applications", app_doc())
    assert store.read("applications", APP, APP)["id"] == APP
    assert store.pending_raw_repairs() == []


def test_wake_resends_recent_source_changes_with_same_message_id():
    deps, inner, clock = env()
    bus = FakeBus()
    store = PublishingStore(inner, bus)
    bus.fail_next = 1
    store.upsert("applications", app_doc())
    assert bus.sent == []

    # 쓰기 직후 2분 안은 쓰기 경로의 몫이다. 10분이 지나면 창을 벗어난다.
    clock.now = NOW + timedelta(minutes=1)
    assert run_wake(deps, bus, clock)["pretranslate"] == 0
    clock.now = NOW + timedelta(minutes=5)
    assert run_wake(deps, bus, clock)["pretranslate"] == 1
    assert [(e.queue, e.body, e.message_id) for e in bus.sent] == [
        ("pretranslate", BODY, "pt:applications:app-1:1")]
    run_wake(deps, bus, clock)
    assert len(bus.sent) == 1
    clock.now = NOW + timedelta(minutes=11)
    assert run_wake(deps, bus, clock)["pretranslate"] == 0


def test_wake_skips_pretranslate_when_bus_is_off():
    deps, inner, clock = env()
    inner.upsert("applications", app_doc())
    clock.now = NOW + timedelta(minutes=5)
    assert run_wake(deps, None, clock)["pretranslate"] == 0


def test_handle_pretranslate_reads_and_translates():
    deps = make_deps(FakeTranslator())
    deps.store.upsert("applications", app_doc(summary="Gana Mart owner 010-1234-5678 confirmed"))
    report = handle_pretranslate(deps, BODY)
    assert report["translated"] == 1 and len(deps.translator.calls) == 1


def test_missing_doc_is_skipped():
    deps = make_deps(FakeTranslator())
    report = handle_pretranslate(deps, {"source": "applications", "id": "nope", "pk": "nope"})
    assert set(report.values()) == {0} and deps.translator.calls == []
    assert set(handle_pretranslate(deps, {"source": "consents", "id": "c1", "pk": "c1"}).values()) == {0}
