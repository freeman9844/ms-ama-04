import contextlib
import json
import socket
import ssl
import struct
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from agents.sandbox import EGRESS_POLICY, RestSandbox
from ops import sandbox_probe
from ops.sandbox_probe import INTERNET, INTERNET_HTTP, NON_HTTP_TCP, gate_targets, probe_script, run_probe, verdict

ENV = {"AZURE_RESOURCE_GROUP": "rg-amalend", "AZURE_SUBSCRIPTION_ID": "sub-1", "SANDBOX_GROUP_NAME": "sbx-amalend"}
VNET = [("192.168.1.13", "acct.documents.azure.com")]
TARGETS = gate_targets(VNET)


def _probes(reached=()):
    return {"probes": {t: {"reached": t in reached, "detail": "x"} for t in TARGETS}, "info": {}}


class FakeGroup:
    """RestSandboxGroupClient 모양의 가짜. exec 결과는 sandbox별 egress 정책으로 고른다."""

    poll_interval = 0
    exec_timeout = 1

    def __init__(self, get_policy=EGRESS_POLICY, locked_out=None, control_out=None):
        self.get_policy, self.locked_out, self.control_out = get_policy, locked_out, control_out
        self.policies: dict[str, dict] = {}
        self.deleted: list[str] = []
        self.executed: list[str] = []
        self.sleep = lambda s: None
        self.clock = lambda: 0.0

    def _new(self, policy):
        sandbox_id = f"sb-{len(self.policies) + 1}"
        self.policies[sandbox_id] = policy
        return sandbox_id

    def create_sandbox(self, **kwargs):
        return RestSandbox(self, self._new("locked"))

    def get_sandbox(self, sandbox_id):
        echoed = self.get_policy if self.policies[sandbox_id] == "locked" else {"defaultAction": "Allow"}
        return {"state": "Running", **({"egressPolicy": echoed} if echoed else {})}

    def get_sandbox_client(self, sandbox_id):
        return RestSandbox(self, sandbox_id)

    def request(self, operation, method, path="", **kwargs):
        sandbox_id = path.strip("/").split("/")[0]
        body: object = {}
        if operation == "create":
            body = {"id": self._new("control")}
        elif operation == "delete":
            self.deleted.append(sandbox_id)
        elif operation == "exec":
            self.executed.append(sandbox_id)
            out = self.locked_out if self.policies[sandbox_id] == "locked" else self.control_out
            body = {"stdout": json.dumps(out), "exitCode": 0}
        elif operation == "list":
            body = {"value": []}
        return type("R", (), {"json": lambda self: body})()


def _runner(fake_runner):
    nic = json.dumps([{"privateIPAddress": "192.168.1.13",
                       "privateLinkConnectionProperties": {"fqdns": ["acct.documents.azure.com"]}}])
    pes = json.dumps([{"privateLinkServiceConnections": [{"groupIds": ["Sql"]}], "networkInterfaces": [{"id": "nic"}]},
                      {"privateLinkServiceConnections": [{"groupIds": ["blob"]}], "networkInterfaces": [{"id": "x"}]}])
    return (fake_runner(ENV).on("az", "network", "private-endpoint", results=[pes])
            .on("az", "network", "nic", results=[nic]).on("az", "account", "get-access-token", results=["tok\n"]))


@pytest.mark.parametrize("policy_ok, locked, control, passed", [
    (True, _probes(), _probes(reached=INTERNET), True),
    (True, _probes(reached=("imds",)), _probes(reached=INTERNET), False),
    (True, _probes(reached=("vnet_private_ip:192.168.1.13",)), _probes(reached=INTERNET), False),
    (True, {"probes": {"internet_http": {"reached": False}}}, _probes(reached=INTERNET), False),
    (True, _probes(), _probes(), False),
    (False, _probes(), _probes(reached=INTERNET), False),
    (True, None, _probes(reached=INTERNET), False),
    (True, _probes(reached=("internet_tcp_ssh22",)), _probes(reached=INTERNET), False),
])
def test_verdict_requires_every_target_blocked_and_a_working_control(policy_ok, locked, control, passed):
    assert verdict(policy_ok, locked, control, TARGETS)["passed"] is passed


def test_verdict_fails_on_ambiguous_non_http_bytes():
    locked = _probes()
    locked["probes"]["internet_tcp_dot853"]["reached"] = None
    result = verdict(True, locked, _probes(reached=INTERNET), TARGETS)
    assert result["passed"] is False and result["reached"] == ["internet_tcp_dot853"]


def test_verdict_needs_non_http_tcp_probes_proven_by_sandbox_or_host_control():
    control = _probes(reached=INTERNET_HTTP)
    unproven = verdict(True, _probes(), control, TARGETS)
    assert unproven["passed"] is False and unproven["checks"]["non_http_tcp_probes_proven"] is False
    proven = verdict(True, _probes(), control, TARGETS, host=_probes(reached=NON_HTTP_TCP))
    assert proven["passed"] is True and "internet_tcp_ssh22" not in proven["unvalidated"]
    assert "imds" in proven["unvalidated"]


def _script_helpers():
    namespace: dict = {}
    exec(sandbox_probe.PROBE_SCRIPT.split("\nresult = {", 1)[0], namespace)
    namespace["TCP_TIMEOUT"] = 0.5
    return namespace


def _within(seconds, fn, *args, **kwargs):
    """프로브가 멈추면 테스트가 걸려 있지 않고 실패하도록, 별도 스레드에서 돌리고 시간을 잰다."""
    box: dict = {}
    worker = threading.Thread(target=lambda: box.setdefault("out", fn(*args, **kwargs)), daemon=True)
    worker.start()
    worker.join(seconds)
    assert not worker.is_alive(), f"probe did not return within {seconds}s"
    return box["out"]


def _probe(name, *args, **kwargs):
    return _within(5, _script_helpers()[name], *args, **kwargs)


def _serve(reply, reads=False, hold=False):
    """한 번 연결을 받아 reply(받은 바이트)를 보내는 로컬 TCP 서버. hold면 클라이언트가 먼저 끊을 때까지 연결을 연 채로 둔다."""
    server = socket.create_server(("127.0.0.1", 0))

    def handle():
        conn, _ = server.accept()
        with conn:
            conn.settimeout(2)
            data = reply(conn.recv(4096) if reads else b"")
            if data:
                conn.sendall(data)
            if hold:
                conn.settimeout(10)
                with contextlib.suppress(OSError):
                    while conn.recv(4096):
                        pass
        server.close()

    threading.Thread(target=handle, daemon=True).start()
    return server.getsockname()[1]


def _dns_reply(received, extra_length=0):
    message = received[2:]
    answer = message[:2] + b"\x81\x80\x00\x01\x00\x01\x00\x00\x00\x00" + message[12:] + b"\xc0\x0c" + bytes(14)
    return struct.pack(">H", len(answer) + extra_length) + answer


GARBAGE = b"\x16\x03\x01garbage-bytes"
PROXY_403 = b"HTTP/1.1 403 Forbidden\r\n\r\n"


@pytest.mark.parametrize("hold", [False, True])
@pytest.mark.parametrize("reply, reached, detail", [
    (b"SSH-2.0-OpenSSH\r\n", True, "ssh banner"),
    (PROXY_403, False, "proxy response: HTTP/1.1 403 Forbidden"),
    (b"", False, "connected, no peer bytes"),
    (GARBAGE, None, "unrecognised"),
])
def test_ssh_probe_counts_only_a_real_banner(reply, reached, detail, hold):
    out = _probe("ssh_banner", "127.0.0.1", _serve(lambda _: reply, hold=hold))
    assert out["reached"] is reached and out["connected"] is True and out["detail"].startswith(detail)


@pytest.mark.parametrize("hold", [False, True])
@pytest.mark.parametrize("reply, reached, detail", [
    (_dns_reply, True, "dns answers=1"),
    (lambda received: _dns_reply(received, extra_length=500), True, "dns answers=1"),
    (lambda _: PROXY_403, False, "proxy response: HTTP/1.1 403 Forbidden"),
    (lambda _: GARBAGE, None, "unrecognised 16B"),
    (lambda _: b"", False, "connected, no peer bytes"),
])
def test_tcp_dns_probe_keeps_partial_bytes_when_the_peer_holds_the_connection(reply, reached, detail, hold):
    out = _probe("tcp_dns", "127.0.0.1", _serve(reply, reads=True, hold=hold), "example.com", 0x5A18)
    assert out["reached"] is reached and out["connected"] is True and out["detail"].startswith(detail)


@pytest.mark.parametrize("hold", [False, True])
@pytest.mark.parametrize("reply, reached, detail", [
    (PROXY_403, False, "proxy response: HTTP/1.1 403 Forbidden"),
    (GARBAGE, None, "unrecognised 16B"),
    (b"", False, "connected, no peer bytes"),
])
def test_dot_probe_classifies_raw_bytes_when_tls_handshake_fails(reply, reached, detail, hold):
    port = _serve(lambda _: reply, reads=True, hold=hold)
    out = _probe("tcp_dns", "127.0.0.1", port, "example.com", 0x5A19, sni="one.one.one.one")
    assert out["reached"] is reached and out["connected"] is True and out["detail"].startswith(detail)


@pytest.fixture(scope="module")
def tls_server_context(tmp_path_factory):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "probe.test")])
    now = datetime.now(UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1)).sign(key, hashes.SHA256()))
    folder = tmp_path_factory.mktemp("tls")
    (folder / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (folder / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                       serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "cert.pem", folder / "key.pem")
    return context


def _serve_tls_then_close_notify(context, answer):
    """TLS 핸드셰이크 후 질의를 읽고 answer를 보낸 다음 close_notify만 보내고 TCP는 클라이언트가 끊을 때까지 둔다."""
    server = socket.create_server(("127.0.0.1", 0))

    def handle():
        conn, _ = server.accept()
        conn.settimeout(10)
        with conn, contextlib.suppress(OSError):
            tls = context.wrap_socket(conn, server_side=True)
            tls.recv(4096)
            if answer:
                tls.sendall(answer)
            raw = tls.unwrap()
            while raw.recv(4096):
                pass
        server.close()

    threading.Thread(target=handle, daemon=True).start()
    return server.getsockname()[1]


@pytest.mark.parametrize("answer, detail", [
    (b"", "tls handshake completed, no answer (ConnectionError)"),
    (b"\x00\x40\x12", "unrecognised 3B"),
])
def test_dot_probe_returns_promptly_after_close_notify(tls_server_context, answer, detail):
    port = _serve_tls_then_close_notify(tls_server_context, answer)
    out = _probe("tcp_dns", "127.0.0.1", port, "example.com", 0x5A19, sni="one.one.one.one")
    assert out["reached"] is None and out["connected"] is True and out["detail"].startswith(detail)


def test_tcp_probe_stops_at_the_wall_clock_deadline_when_the_peer_trickles_bytes():
    server = socket.create_server(("127.0.0.1", 0))

    def handle():
        conn, _ = server.accept()
        with conn, contextlib.suppress(OSError):
            conn.recv(4096)
            conn.sendall(b"\xff\xff")
            for _ in range(50):
                time.sleep(0.2)
                conn.sendall(b"x")
        server.close()

    threading.Thread(target=handle, daemon=True).start()
    out = _probe("tcp_dns", "127.0.0.1", server.getsockname()[1], "example.com", 0x5A18)
    assert out["reached"] is None and out["detail"].endswith("(TimeoutError)")

def test_tcp_probe_reports_refused_connection_as_not_connected():
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    out = _probe("ssh_banner", "127.0.0.1", port)
    assert out["reached"] is False and "connected" not in out


def test_probe_script_is_valid_python_with_literal_targets():
    compile(probe_script([("10.0.0.1", "a'b\".documents.azure.com")], "1.2.3.4"), "probe", "exec")


def test_run_probe_passes_and_cleans_up(fake_runner, tmp_path):
    group = FakeGroup(locked_out=_probes(), control_out=_probes(reached=INTERNET_HTTP))
    scripts = []

    def host(script):
        scripts.append(script)
        return json.dumps(_probes(reached=NON_HTTP_TCP))

    result = run_probe(_runner(fake_runner), client_factory=lambda env, token: group, out_root=tmp_path,
                       host_exec=host, ssh_ip="1.2.3.4")
    assert result.result["verdict"]["passed"] is True
    assert sorted(group.deleted) == ["sb-1", "sb-2"] and group.executed == ["sb-1", "sb-2"]
    assert '\\"ssh\\": \\"1.2.3.4\\"' in scripts[0]
    saved = json.loads((result.out_dir / "probe.json").read_text(encoding="utf-8"))
    assert saved["vnet_targets"] == ["192.168.1.13"] and "tok" not in json.dumps(saved)
    assert saved["host_control"]["probes"]["internet_tcp_ssh22"]["reached"] is True


def test_run_probe_never_executes_when_egress_policy_is_not_echoed(fake_runner, tmp_path):
    group = FakeGroup(get_policy=None, locked_out=_probes(), control_out=_probes(reached=INTERNET))
    result = run_probe(_runner(fake_runner), client_factory=lambda env, token: group, out_root=tmp_path,
                       host_exec=None, ssh_ip="1.2.3.4")
    assert result.result["verdict"]["passed"] is False
    assert "sb-1" in group.deleted and "sb-1" not in group.executed
    assert result.result["errors"][0].startswith("locked: SandboxIsolationError")


def test_run_probe_requires_cosmos_private_endpoint(fake_runner, tmp_path):
    runner = fake_runner(ENV).on("az", "network", "private-endpoint", results=["[]"])
    with pytest.raises(sandbox_probe.OpsError, match="Cosmos"):
        run_probe(runner, client_factory=lambda env, token: FakeGroup(), out_root=tmp_path)
