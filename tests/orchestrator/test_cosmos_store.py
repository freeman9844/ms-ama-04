import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from journey.adapters import CosmosStore


@pytest.fixture
def cosmos(monkeypatch):
    class CosmosResourceExistsError(Exception):
        pass

    class CosmosBatchOperationError(Exception):
        def __init__(self, status_code):
            self.status_code = status_code

    client = Mock()
    monkeypatch.setitem(sys.modules, "azure.cosmos", SimpleNamespace(CosmosClient=Mock(return_value=client)))
    monkeypatch.setitem(sys.modules, "azure.cosmos.exceptions", SimpleNamespace(
        CosmosResourceExistsError=CosmosResourceExistsError, CosmosBatchOperationError=CosmosBatchOperationError))
    store = CosmosStore("local", "db", None)
    container = client.get_database_client.return_value.get_container_client.return_value
    return store, container, CosmosResourceExistsError


def test_create_if_absent_uses_create_and_accepts_duplicate(cosmos):
    store, container, conflict = cosmos
    doc = {"id": "app-1", "loan_id": "app-1"}
    container.create_item.side_effect = [None, conflict()]
    store.create_if_absent("loans", doc)
    store.create_if_absent("loans", doc)
    assert container.create_item.call_count == 2
    container.create_item.assert_called_with(doc)
    container.upsert_item.assert_not_called()


def test_create_if_absent_propagates_other_errors(cosmos):
    store, container, _ = cosmos
    container.create_item.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        store.create_if_absent("loans", {"id": "app-1", "loan_id": "app-1"})


def test_pending_raw_repairs_scans_purpose_end_across_partitions(cosmos):
    store, container, _ = cosmos
    container.query_items.return_value = iter(["c-1", "c-2"])
    assert store.pending_raw_repairs() == ["c-1", "c-2"]
    call = container.query_items.call_args
    assert call.kwargs["enable_cross_partition_query"] is True
    assert "IS_OBJECT(c.purpose_end_pending)" in call.args[0]


@pytest.mark.parametrize("existing", [True, False])
def test_contact_batch_conditions_every_write_in_the_loan_partition(cosmos, existing):
    store, container, _ = cosmos
    case = {"id": "rc", "_etag": "case-v1", "loan_id": "loan"}
    log = {"id": "contacts", "loan_id": "loan"}
    if existing:
        log["_etag"] = "log-v2"
    assert store.replace_batch("alerts", "loan", [case, log])
    expected_log = ("replace", ("contacts", log), {"if_match_etag": "log-v2"}) if existing else ("create", (log,))
    container.execute_item_batch.assert_called_once_with(
        batch_operations=[("replace", ("rc", case), {"if_match_etag": "case-v1"}), expected_log],
        partition_key="loan")


@pytest.mark.parametrize("status", [409, 412, 503])
def test_batch_conflict_requires_reread_other_errors_propagate(cosmos, status):
    from azure.cosmos.exceptions import CosmosBatchOperationError

    store, container, _ = cosmos
    container.execute_item_batch.side_effect = CosmosBatchOperationError(status)
    doc = {"id": "rc", "_etag": "v1", "loan_id": "loan"}
    if status == 503:
        with pytest.raises(CosmosBatchOperationError):
            store.replace_batch("alerts", "loan", [doc])
    else:
        assert not store.replace_batch("alerts", "loan", [doc])


def test_due_queries_compare_real_instants_across_offsets(cosmos):
    # KST로 저장된 wake_at도 실제 시각으로 비교한다. 문자열 경계는 +14시간 넓혀 후보만 고른다.
    store, container, _ = cosmos
    now = "2026-12-19T01:00:00+00:00"
    container.query_items.return_value = iter([
        {"id": "due-kst", "at": "2026-12-19T09:59:00+09:00"},
        {"id": "later-kst", "at": "2026-12-19T10:01:00+09:00"},
        {"id": "due-utc", "at": "2026-12-19T01:00:00+00:00"},
    ])
    assert store.due_consents(now) == ["due-kst", "due-utc"]
    sql, = container.query_items.call_args.args
    assert "IN ('waiting', 'deleting')" in sql
    assert container.query_items.call_args.kwargs["parameters"] == [{"name": "@bound", "value": "2026-12-19T15:01:00"}]


def test_stale_runnings_treat_unreadable_started_at_as_stale(cosmos):
    store, container, _ = cosmos
    container.query_items.return_value = iter([
        {"id": "old", "at": "2026-12-19T09:29:00+09:00"},
        {"id": "fresh", "at": "2026-12-19T09:31:00+09:00"},
        {"id": "broken"},
    ])
    assert store.stale_runnings("2026-12-19T00:30:00+00:00") == ["old", "broken"]


def test_unclaimed_dispatches_queries_due_and_filters(cosmos):
    store, container, _ = cosmos
    container.query_items.return_value = iter([
        {"id": "a", "at": "2026-12-19T00:59:00+00:00"},
        {"id": "b", "at": "2026-12-19T01:01:00+00:00"},
        {"id": "broken"},
    ])
    assert store.unclaimed_dispatches("2026-12-19T01:00:00+00:00") == ["a"]
    sql, = container.query_items.call_args.args
    assert "c.run.dispatch.due <= @bound" in sql and "c.run.phase != 'done'" in sql


def test_pending_outboxes_use_last_write_time(cosmos):
    store, container, _ = cosmos
    container.query_items.return_value = iter(["app-1"])
    assert store.pending_outboxes("2026-12-19T01:00:00+00:00") == [("applications", "app-1")]
    assert container.query_items.call_args.kwargs["parameters"] == [{"name": "@ts", "value": 1797642000}]


def test_stalled_replays_filter_window_across_offsets(cosmos):
    store, container, _ = cosmos
    container.query_items.return_value = iter([
        {"id": "stalled-kst", "at": "2026-12-19T09:44:00+09:00"},
        {"id": "recent", "at": "2026-12-19T09:46:00+09:00"},
        {"id": "too-old", "at": "2026-12-18T00:59:00+00:00"},
        {"id": "broken"},
    ])
    assert store.stalled_replays("2026-12-19T00:45:00+00:00", "2026-12-18T01:00:00+00:00") == ["stalled-kst"]
    sql, = container.query_items.call_args.args
    assert "c.monitoring.status = 'replaying'" in sql and "c.monitoring.processed_week <= 26" in sql
