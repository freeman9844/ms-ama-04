import signal
import threading

import pytest

import runtime.__main__ as entry
from journey import telemetry
from runtime import worker


@pytest.fixture(autouse=True)
def no_telemetry(monkeypatch):
    monkeypatch.setattr(telemetry, "setup", lambda: False)


def test_main_dispatches_role(monkeypatch):
    calls = []
    monkeypatch.setattr(worker, "serve", lambda role: calls.append(role))
    assert entry.main(["agent-assess"]) == 0
    assert calls == ["agent-assess"]


@pytest.mark.parametrize("argv", [[], ["nope"], ["journey", "extra"]])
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
