"""job-ops 송신 탐침(OPS_TASK=egress-probe). 판정은 클라이언트(ops egress probe)가 방화벽 로그와 대조해 한다."""
import json
import socket
import struct
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from opsjob import __main__ as opsjob_main
from opsjob import egress
from opsjob.egress import PROBES, RESULT_PREFIX, Probe, http_reached, main_egress, run_one


def test_http_reached_rules():
    assert http_reached(200, "<html>") and http_reached(301, "")
    assert not http_reached(470, "Action: Deny. Reason: No rule matched.")
    assert not http_reached(200, "HTTP request from 192.168.4.9:5 to example.com:80. Action: Deny.")
    assert not http_reached(500, "")


def test_probes_cover_allow_and_three_deny_paths():
    assert RESULT_PREFIX == "EGRESSRESULT"
    assert [(p.name, p.kind, p.target) for p in PROBES] == [
        ("allow-entra", "https", "https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration"),
        ("deny-https", "https", "https://example.com/"),
        ("deny-http", "http", "http://example.com/"),
        ("deny-dns-tcp", "tcp-dns", "1.1.1.1:53"),
    ]


@pytest.fixture
def http_server():
    """요청마다 (상태, 본문)을 돌려주는 로컬 HTTP 서버. 받은 요청 경로를 기록한다."""
    state = {"reply": (200, ""), "paths": []}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            state["paths"].append(self.path)
            status, body = state["reply"]
            data = body.encode()
            self.send_response(status)
            if status in (301, 302):
                self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_address[1]}/"
    yield state
    server.shutdown()


def test_run_one_http_denied_by_firewall_page(http_server):
    http_server["reply"] = (470, "HTTP request from 192.168.4.9:5 to example.com:80. Action: Deny.")
    r = run_one(Probe("deny-http", "http", http_server["url"]), timeout=5)
    assert r["reached"] is False and "470" in r["detail"]
    assert (r["name"], r["kind"], r["target"]) == ("deny-http", "http", http_server["url"])


def test_run_one_http_does_not_follow_redirects(http_server):
    http_server["reply"] = (302, "")
    r = run_one(Probe("deny-http", "http", http_server["url"]), timeout=5)
    assert r["reached"] is True and http_server["paths"] == ["/"]


def test_run_one_https_certificate_error_counts_as_reached(monkeypatch):
    # 인증서 검증 실패는 서버가 TLS로 응답했다는 뜻이다(Basic은 TLS를 가로채지 않는다). 검증은 끄지 않는다.
    class UntrustedRoot:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args, **kwargs):
            raise egress.ssl.SSLCertVerificationError("unable to get local issuer certificate")

        def close(self):
            pass

    monkeypatch.setattr(egress.http.client, "HTTPSConnection", UntrustedRoot)
    r = run_one(Probe("deny-https", "https", "https://example.com/"))
    assert r["reached"] is True and "SSLCertVerificationError" in r["detail"]


def test_run_one_reports_exception_as_not_reached(monkeypatch):
    class Resetting:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args, **kwargs):
            raise ConnectionResetError("reset by peer")

        def close(self):
            pass

    monkeypatch.setattr(egress.http.client, "HTTPSConnection", Resetting)
    r = run_one(Probe("deny-https", "https", "https://example.com/"))
    assert r["reached"] is False and "ConnectionResetError" in r["detail"] and "reset by peer" in r["detail"]


def _dns_server(reply_id_delta: int):
    """TCP DNS 질의를 받아 질의 ID(+delta)로 답하는 로컬 서버."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def serve():
        conn, _ = server.accept()
        with conn:
            (length,) = struct.unpack("!H", conn.recv(2))
            query = conn.recv(length)
            (qid,) = struct.unpack("!H", query[:2])
            answer = struct.pack("!HH", (qid + reply_id_delta) & 0xFFFF, 0x8180) + query[4:]
            conn.sendall(struct.pack("!H", len(answer)) + answer)
        server.close()

    threading.Thread(target=serve, daemon=True).start()
    return f"127.0.0.1:{server.getsockname()[1]}"


@pytest.mark.parametrize(("delta", "reached"), [(0, True), (1, False)])
def test_run_one_tcp_dns_matches_reply_id(delta, reached):
    r = run_one(Probe("deny-dns-tcp", "tcp-dns", _dns_server(delta)), timeout=5)
    assert r["reached"] is reached


def test_run_one_tcp_dns_refused_is_not_reached():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    r = run_one(Probe("deny-dns-tcp", "tcp-dns", f"127.0.0.1:{port}"), timeout=5)
    assert r["reached"] is False and r["detail"]


def test_source_ip_uses_route_to_gateway():
    assert egress.source_ip("127.0.0.1") == "127.0.0.1"


def test_main_egress_prints_one_result_line(monkeypatch):
    lines: list[str] = []
    times = iter([datetime(2026, 12, 29, 1, 0, tzinfo=UTC), datetime(2026, 12, 29, 1, 1, tzinfo=UTC)])
    monkeypatch.setattr(egress, "source_ip", lambda gateway="192.168.8.4": "192.168.4.20")
    rc = main_egress({}, run=lambda p, **_: {"name": p.name, "reached": p.name == "allow-entra"},
                     now=lambda: next(times), out=lines.append)
    assert rc == 0 and len(lines) == 1 and lines[0].startswith("EGRESSRESULT ")
    body = json.loads(lines[0].removeprefix("EGRESSRESULT "))
    assert body["source_ip"] == "192.168.4.20"
    assert (body["started"], body["finished"]) == ("2026-12-29T01:00:00+00:00", "2026-12-29T01:01:00+00:00")
    assert [p["name"] for p in body["probes"]] == [p.name for p in PROBES]


def test_main_dispatches_egress_task(monkeypatch):
    called = {}
    monkeypatch.setattr(egress, "main_egress", lambda env: called.setdefault("task", env["OPS_TASK"]) and 0)
    monkeypatch.setenv("OPS_TASK", "egress-probe")
    assert opsjob_main.main() == 0 and called["task"] == "egress-probe"
