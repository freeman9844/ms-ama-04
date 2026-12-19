import json
import signal
import threading
from types import SimpleNamespace

import pytest

import runtime.__main__ as entry
from journey import telemetry
from runtime import worker
from tests.runtime.test_cutover import FakeStore, application, consent


@pytest.fixture(autouse=True)
def no_telemetry(monkeypatch):
    monkeypatch.setattr(telemetry, "setup", lambda: False)


def test_main_dispatches_role(monkeypatch):
    calls = []
    monkeypatch.setattr(worker, "serve", lambda role: calls.append(role))
    assert entry.main(["agent-assess"]) == 0
    assert calls == ["agent-assess"]


@pytest.mark.parametrize("argv", [[], ["nope"], ["journey", "extra"], ["outbox-pending", "x"],
                                  ["cutover", "--force"], ["cutover", "--dry-run", "--dry-run"]])
def test_main_rejects_unknown_role(monkeypatch, capsys, argv):
    monkeypatch.setattr(worker, "serve", lambda role: pytest.fail("serve 호출"))
    assert entry.main(argv) == 2
    assert "usage" in capsys.readouterr().err


def test_sigterm_handler_sets_stop():
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    stop = threading.Event()
    try:
        assert worker.install_signal_handlers(stop)
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        assert stop.is_set()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def test_signal_handlers_are_skipped_off_main_thread():
    result = []
    thread = threading.Thread(target=lambda: result.append(worker.install_signal_handlers(threading.Event())))
    thread.start()
    thread.join()
    assert result == [False]

class OutboxStore(FakeStore):
    def __init__(self, pending):
        super().__init__()
        self.pending, self.asked = pending, []

    def pending_outboxes(self, before_iso):
        self.asked.append(before_iso)
        return [("applications", f"app-{i}") for i in range(self.pending)]


@pytest.fixture
def task_deps(monkeypatch):
    built = []

    def use(store):
        def build(env):
            built.append(dict(env))
            return SimpleNamespace(store=store, bus=None)

        monkeypatch.setattr(worker, "build_deps", build)
        monkeypatch.setattr(worker, "serve", lambda role: pytest.fail("serve 호출"))
        return built

    return use


@pytest.mark.parametrize(("pending", "code"), [(0, 0), (2, worker.OUTBOX_PENDING_EXIT)])
def test_outbox_pending_exit_code_and_count(task_deps, capsys, monkeypatch, pending, code):
    monkeypatch.setenv("SERVICEBUS_ENABLED", "true")
    store = OutboxStore(pending)
    built = task_deps(store)
    assert entry.main(["outbox-pending"]) == code
    assert capsys.readouterr().out.splitlines() == [f"OUTBOX_PENDING {pending}"]
    assert len(store.asked) == 1
    # 비우기 확인은 보내지 않는다. 문서만 읽도록 버스를 끄고 Deps를 만든다.
    assert built[0]["SERVICEBUS_ENABLED"] == "false"


@pytest.mark.parametrize("dry_run", [False, True])
def test_cutover_prints_result_line(task_deps, capsys, dry_run):
    store = FakeStore([application("app-mid", "received")], [consent("c-1")])
    task_deps(store)
    assert entry.main(["cutover", *(["--dry-run"] if dry_run else [])]) == 0
    [line] = [x for x in capsys.readouterr().out.splitlines() if x.startswith("CUTOVER_RESULT ")]
    counts = json.loads(line.removeprefix("CUTOVER_RESULT "))
    assert counts == {"officer": 0, "restarted": 1, "unrestartable": 0, "consents": 1, "conflicts": 0}
    assert (store.writes == []) is dry_run


def test_task_failure_exits_nonzero(task_deps):
    class Broken(OutboxStore):
        def pending_outboxes(self, before_iso):
            raise ConnectionError("cosmos")

    task_deps(Broken(0))
    with pytest.raises(ConnectionError):
        entry.main(["outbox-pending"])
