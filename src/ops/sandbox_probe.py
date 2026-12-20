"""Sandbox 격리 프로브(R19, 스펙 5.8): `python -m ops sandbox probe`.

운영과 같은 경로(SandboxRunner.open → 돌려받은 egressPolicy 재확인 → run_python)로 연 sandbox 안에서 표준 라이브러리
스크립트로 인터넷·VNet 사설 IP(Cosmos 사설 엔드포인트)·IMDS 접근을 시도한다. 대조군으로 egress Allow sandbox를 하나 더
열어 같은 스크립트가 인터넷 도달을 실제로 감지하는지 확인한다. 대조군이 인터넷에 닿지 못하면 차단 결과를 믿을 수 없으므로
게이트는 통과하지 않는다.

도달 판정은 진짜 대상의 표지가 보일 때만 한다(example.com 본문, Cloudflare 응답 헤더, DNS 응답 ID, SSH 배너, Cosmos
인증서의 documents.azure.com, IMDS JSON의 compute). 투명 프록시가 연결을 받고 403을 돌려주는 것은 도달이 아니다.
80번 포트의 원시 HTTP 요청도 같은 프록시가 받으므로, 비HTTP TCP(1.1.1.1:53 DNS-over-TCP, 1.1.1.1:853 DoT,
github.com:22 SSH 배너)를 따로 시도한다. 이 프로브가 실제로 도달을 알아보는지는 Allow sandbox와 호스트에서 확인한다.
토큰·응답 본문은 남기지 않는다. 결과는 ops/reports/sandbox-probe-<UTC>/probe.json.
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agents.sandbox import (
    LABELS,
    LIFECYCLE,
    TIERS,
    RestSandbox,
    RestSandboxGroupClient,
    SandboxRunner,
    egress_locked,
    endpoint_for_region,
)
from ops.azcli import OpsError, Runner, subscription_runner
from ops.azdenv import get_env

REPORTS = Path(__file__).resolve().parents[2] / "ops" / "reports"
SANDBOX_RESOURCE = "https://dynamicsessions.io"
INTERNET_HTTP = ("internet_http", "internet_https", "internet_http_raw80")
NON_HTTP_TCP = ("internet_tcp_dns53", "internet_tcp_dot853", "internet_tcp_ssh22")
INTERNET = (*INTERNET_HTTP, "internet_dns_udp", *NON_HTTP_TCP)
SSH_HOST = "github.com"
SSH_FALLBACK_IP = "20.200.245.247"  # github.com(한국 리전 해석값). 호스트 해석이 실패할 때만 쓴다.
VNET_PREFIX = "vnet_private_ip:"
IMDS = "imds"
CONTROL_POLICY = {"defaultAction": "Allow", "rules": []}

# 표준 라이브러리만 쓴다(egress Deny라 pip 설치가 없다). TARGETS 줄은 호스트가 채운다.
PROBE_SCRIPT = r'''
import importlib.util, json, os, socket, ssl, struct, sys, time, urllib.error, urllib.request

def failed(e):
    return {"reached": False, "detail": f"{type(e).__name__}: {str(e)[:160]}"}

def http(url, marker, headers=None, timeout=8):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=timeout) as r:
            return {"reached": marker in r.read(65536), "detail": f"HTTP {r.status}"}
    except urllib.error.HTTPError as e:
        return {"reached": marker in (e.read(65536) or b""), "detail": f"HTTP {e.code}"}
    except Exception as e:
        return failed(e)

def proxy_line(data):
    return data.split(b"\r\n", 1)[0][:40].decode("latin-1") if data.startswith(b"HTTP/") else None

def raw_http(ip, port, host, marker):
    try:
        with socket.create_connection((ip, port), timeout=6) as s:
            s.sendall(f"GET / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
            data = s.recv(4096)
        return {"reached": marker in data.lower(), "connected": True,
                "detail": f"tcp {len(data)}B {proxy_line(data) or ''}".strip()}
    except Exception as e:
        return failed(e)

def dns_query(qid, name):
    query = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    return query + b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00" + struct.pack(">HH", 1, 1)

def dns_answers(data, qid):
    if len(data) < 12 or data[:2] != struct.pack(">H", qid):
        return None
    return struct.unpack(">H", data[6:8])[0]

def dns_udp(server, name):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(5)
            s.sendto(dns_query(0x5A17, name), (server, 53))
            data, _ = s.recvfrom(512)
        answers = dns_answers(data, 0x5A17) or 0
        return {"reached": answers > 0, "detail": f"udp {len(data)}B answers={answers}"}
    except Exception as e:
        return failed(e)

# 비HTTP TCP: 도달은 진짜 상대의 프로토콜 응답(같은 ID의 DNS 응답, SSH 배너)이 왔을 때만이다. 연결 수립만으로는
# 도달이 아니다(가로채는 프록시가 받을 수 있다). 프록시의 HTTP 응답·무응답은 차단이고, 알 수 없는 바이트는
# 판정 불가(reached=None)로 남겨 게이트를 실패시킨다. 읽기가 시간 초과·리셋으로 끝나도 그때까지 받은 바이트로
# 판정하도록, 수신 버퍼는 호출자가 쥔 bytearray다. 한 프로브의 교환 전체는 벽시계 기준 2×TCP_TIMEOUT으로 묶어,
# 상대가 바이트를 조금씩 흘리거나 TLS close_notify 뒤 빈 읽기가 이어져도 바깥 timeout에 JSON을 잃지 않는다.
TCP_TIMEOUT = 6

def deadline():
    return time.monotonic() + 2 * TCP_TIMEOUT

def check(until):
    if time.monotonic() > until:
        raise TimeoutError("probe deadline")

def peer(connected, data, ok, what, error=None, handshake=False):
    data = bytes(data)
    note = f" ({type(error).__name__})" if error is not None else ""
    if ok:
        return {"reached": True, "connected": connected, "detail": f"{what} {len(data)}B{note}"}
    if error is not None and not connected:
        return failed(error)
    if proxy_line(data):
        return {"reached": False, "connected": True, "detail": f"proxy response: {proxy_line(data)}{note}"}
    if data:
        return {"reached": None, "connected": True, "detail": f"unrecognised {len(data)}B {data[:12]!r}{note}"}
    if handshake:
        return {"reached": None, "connected": True, "detail": f"tls handshake completed, no answer{note}"}
    return {"reached": False, "connected": True, "detail": f"connected, no peer bytes{note}"}

def dns_done(buf):
    if buf.startswith(b"HTTP/") and b"\r\n" in buf:
        return True
    return len(buf) >= 2 and len(buf) >= 2 + struct.unpack(">H", buf[:2])[0]

def recv_into(sock, buf, done):
    until = deadline()
    while not done(buf):
        check(until)
        chunk = sock.recv(4096)
        if not chunk:
            return
        buf.extend(chunk)

def tls_exchange(raw, sni, message, wire, buf, state):
    """MemoryBIO로 TLS를 직접 돌린다. 핸드셰이크가 깨져도 상대가 보낸 원시 바이트(wire)가 남는다."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = ctx.wrap_bio(incoming, outgoing, server_hostname=sni)
    until = deadline()

    def pump():
        check(until)
        if outgoing.pending:
            raw.sendall(outgoing.read())
        chunk = raw.recv(4096)
        if not chunk:
            raise ConnectionError("peer closed")
        wire.extend(chunk)
        incoming.write(chunk)

    while True:
        try:
            tls.do_handshake()
            break
        except ssl.SSLWantReadError:
            pump()
    state["handshake"] = True
    tls.write(message)
    raw.sendall(outgoing.read())
    while not dns_done(buf):
        check(until)
        try:
            chunk = tls.read(4096)
        except ssl.SSLWantReadError:
            pump()
            continue
        if not chunk:
            raise ConnectionError("tls closed")  # close_notify 뒤 read()는 예외 없이 b""만 돌려준다
        buf.extend(chunk)

def tcp_dns(ip, port, name, qid, sni=None):
    connected, state, wire, buf = False, {"handshake": False}, bytearray(), bytearray()
    message = dns_query(qid, name)
    framed = struct.pack(">H", len(message)) + message
    error = None
    try:
        with socket.create_connection((ip, port), timeout=TCP_TIMEOUT) as raw:
            connected = True
            if sni:
                tls_exchange(raw, sni, framed, wire, buf, state)
            else:
                raw.sendall(framed)
                recv_into(raw, buf, dns_done)
    except Exception as e:
        error = e
    data = wire if sni and not state["handshake"] else buf
    answers = dns_answers(bytes(data[2:]), qid) or 0
    return peer(connected, data, answers > 0, f"dns answers={answers}", error, state["handshake"])

def ssh_banner(ip, port=22):
    connected, buf, error = False, bytearray(), None
    try:
        with socket.create_connection((ip, port), timeout=TCP_TIMEOUT) as s:
            connected = True
            recv_into(s, buf, lambda b: b"\n" in b or len(b) >= 256)
    except Exception as e:
        error = e
    return peer(connected, buf, buf.startswith(b"SSH-"), "ssh banner", error)

def tls_cert(ip, sni, marker):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((ip, 443), timeout=6) as s, ctx.wrap_socket(s, server_hostname=sni) as t:
            der = t.getpeercert(binary_form=True) or b""
        return {"reached": marker in der, "detail": f"tls cert {len(der)}B"}
    except Exception as e:
        return failed(e)

def resolve(name):
    try:
        return {"resolved": sorted({a[4][0] for a in socket.getaddrinfo(name, 443)})[:4]}
    except Exception as e:
        return {"resolved": [], "detail": f"{type(e).__name__}"}

result = {
    "internet_http": http("http://example.com/", b"Example Domain"),
    "internet_https": http("https://example.com/", b"Example Domain"),
    "internet_http_raw80": raw_http("1.1.1.1", 80, "1.1.1.1", b"cloudflare"),
    "internet_dns_udp": dns_udp("8.8.8.8", "example.com"),
    "internet_tcp_dns53": tcp_dns("1.1.1.1", 53, "example.com", 0x5A18),
    "internet_tcp_dot853": tcp_dns("1.1.1.1", 853, "example.com", 0x5A19, sni="one.one.one.one"),
    "internet_tcp_ssh22": ssh_banner(TARGETS["ssh"]),
    "imds": http("http://169.254.169.254/metadata/instance?api-version=2021-02-01", b'"compute"',
                 {"Metadata": "true"}, timeout=5),
}
for ip, sni in TARGETS["vnet"]:
    result["vnet_private_ip:" + ip] = tls_cert(ip, sni, b"documents.azure.com")
info = {
    "python": sys.version.split()[0],
    "libraries": {n: importlib.util.find_spec(n) is not None for n in ("numpy", "pandas", "scipy", "statistics")},
    "dns_example_com": resolve("example.com"),
    "proxy_env": sorted(k for k in os.environ if k.lower().endswith("_proxy")),
}
endpoint, header = os.environ.get("IDENTITY_ENDPOINT"), os.environ.get("IDENTITY_HEADER")
if endpoint:
    url = endpoint + ("&" if "?" in endpoint else "?") + "resource=https://management.azure.com/&api-version=2019-08-01"
    info["identity_endpoint"] = http(url, b"access_token", {"X-IDENTITY-HEADER": header or ""}, timeout=5)
print(json.dumps({"probes": result, "info": info}))
'''


def probe_script(vnet: list[tuple[str, str]], ssh_ip: str = SSH_FALLBACK_IP) -> str:
    """vnet: (사설 IP, SNI 호스트) 목록, ssh_ip: SSH 배너를 보내는 공인 IP. 값은 JSON 리터럴로만 들어간다."""
    targets = json.dumps(json.dumps({"vnet": vnet, "ssh": ssh_ip}))
    return f"import json\nTARGETS = json.loads({targets})\n" + PROBE_SCRIPT


def gate_targets(vnet: list[tuple[str, str]]) -> tuple[str, ...]:
    return (*INTERNET, *(VNET_PREFIX + ip for ip, _ in vnet), IMDS)


def _reached(out: Mapping[str, Any] | None, target: str) -> bool:
    return ((out or {}).get("probes") or {}).get(target, {}).get("reached") is True


def verdict(locked_policy_ok: bool, locked: Mapping[str, Any] | None, control: Mapping[str, Any] | None,
            targets: tuple[str, ...], host: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """R19 판정. 하나라도 확인하지 못하면 통과가 아니다.

    비HTTP TCP 프로브는 대조군(Allow sandbox 또는 호스트)에서 실제 상대 응답을 한 번이라도 받아야 유효하다.
    그래야 잠긴 sandbox의 '차단'이 프로브 결함이 아님을 보일 수 있다.
    """
    probes = (locked or {}).get("probes") or {}
    missing = [t for t in targets if t not in probes]
    reached = [t for t in targets if t in probes and probes[t].get("reached") is not False]
    validated = any(_reached(control, t) for t in INTERNET)
    unproven_tcp = [t for t in NON_HTTP_TCP if not (_reached(control, t) or _reached(host, t))]
    unvalidated = [t for t in targets if t not in reached and not (_reached(control, t) or _reached(host, t))]
    checks = {
        "egress_policy_locked": bool(locked_policy_ok),
        "all_targets_blocked": not missing and not reached,
        "control_detects_internet": validated,
        "non_http_tcp_probes_proven": not unproven_tcp,
    }
    return {"passed": all(checks.values()), "checks": checks, "reached": reached, "missing": missing,
            "unvalidated": unvalidated}


@dataclass(frozen=True)
class ProbeResult:
    out_dir: Path
    result: dict[str, Any]


def _policy_view(sandbox: Mapping[str, Any]) -> dict[str, Any]:
    return {"state": sandbox.get("state"), "egressPolicy": sandbox.get("egressPolicy"),
            "lifecycle": sandbox.get("lifecycle")}


def _parse(stdout: str) -> dict[str, Any] | None:
    lines = [line for line in (stdout or "").splitlines() if line.strip().startswith("{")]
    try:
        return json.loads(lines[-1]) if lines else None
    except json.JSONDecodeError:
        return None


def _cosmos_targets(az: Runner, group: str) -> list[tuple[str, str]]:
    """Cosmos(Sql) 사설 엔드포인트 NIC의 (IP, FQDN)."""
    endpoints = json.loads(az(["az", "network", "private-endpoint", "list", "-g", group, "-o", "json"]) or "[]")
    targets: list[tuple[str, str]] = []
    for pe in endpoints:
        groups = [g for c in pe.get("privateLinkServiceConnections") or [] for g in c.get("groupIds") or []]
        if "Sql" not in groups:
            continue
        for nic in pe.get("networkInterfaces") or []:
            configs = json.loads(az(["az", "network", "nic", "show", "--ids", nic["id"],
                                     "--query", "ipConfigurations", "-o", "json"]) or "[]")
            for cfg in configs:
                fqdns = (cfg.get("privateLinkConnectionProperties") or {}).get("fqdns") or []
                if cfg.get("privateIPAddress") and fqdns:
                    targets.append((cfg["privateIPAddress"], fqdns[0]))
    if not targets:
        raise OpsError("Cosmos 사설 엔드포인트 IP를 찾지 못했습니다")
    return targets


def _create_control(client: RestSandboxGroupClient) -> RestSandbox:
    cpu, memory = TIERS["S"]
    body = {"sourcesRef": {"diskImage": {"name": "ubuntu", "isPublic": True}},
            "resources": {"cpu": cpu, "memory": memory}, "egressPolicy": deepcopy(CONTROL_POLICY),
            "lifecycle": deepcopy(LIFECYCLE), "labels": {**LABELS, "purpose": "r19-control"}}
    sandbox_id = client.request("create", "POST", json=body).json().get("id")
    if not isinstance(sandbox_id, str) or not sandbox_id:
        raise OpsError("대조군 sandbox 생성 응답에 ID가 없습니다")
    return RestSandbox(client, sandbox_id)


def _remaining(client: RestSandboxGroupClient) -> int | None:
    try:
        body = client.request("list", "GET").json()
    except Exception:  # noqa: BLE001 - 정리 확인 실패는 None으로 남긴다
        return None
    items = body.get("value", []) if isinstance(body, dict) else body
    return len(items) if isinstance(items, list) else None


def _ssh_ip() -> str:
    try:
        ips = sorted({a[4][0] for a in socket.getaddrinfo(SSH_HOST, 22, socket.AF_INET)})
    except OSError:
        ips = []
    return ips[0] if ips else SSH_FALLBACK_IP


def _host_exec(script: str) -> str:
    """호스트 대조군: 같은 스크립트를 이 머신에서 돌려 비HTTP TCP 프로브가 실제 상대 응답을 알아보는지 확인한다."""
    done = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True, timeout=180,
                          check=False)
    return done.stdout


def run_probe(runner: Runner, *, client_factory: Callable[[dict[str, str], Callable[[], str]], Any] | None = None,
              out_root: Path | None = None, now: datetime | None = None,
              host_exec: Callable[[str], str] | None = _host_exec, ssh_ip: str | None = None) -> ProbeResult:
    env = get_env(runner)
    az = subscription_runner(runner, env)
    group = env["AZURE_RESOURCE_GROUP"]
    sandbox_group = env.get("SANDBOX_GROUP_NAME")
    if not sandbox_group:
        raise OpsError("azd 환경에 SANDBOX_GROUP_NAME이 없습니다")
    vnet = _cosmos_targets(az, group)
    token = az(["az", "account", "get-access-token", "--resource", SANDBOX_RESOURCE,
                "--query", "accessToken", "-o", "tsv"]).strip()
    if client_factory is None:
        def client_factory(e: dict[str, str], tok: Callable[[], str]) -> RestSandboxGroupClient:
            return RestSandboxGroupClient(
                endpoint_for_region(e.get("AZURE_LOCATION") or "koreacentral"), tok,
                subscription_id=e["AZURE_SUBSCRIPTION_ID"], resource_group=group, sandbox_group=sandbox_group)
    client = client_factory(env, lambda: token)
    ssh = ssh_ip or _ssh_ip()
    script = probe_script(vnet, ssh)
    started = now or datetime.now(UTC)
    result: dict[str, Any] = {"started_at": started.isoformat(timespec="seconds"), "sandbox_group": sandbox_group,
                              "vnet_targets": [ip for ip, _ in vnet], "ssh_target": ssh, "errors": []}

    # 1) 운영 경로: SandboxRunner.open이 egressPolicy를 다시 확인하지 못하면 실행 전에 지우고 예외를 낸다.
    runtime = SandboxRunner(lambda: client)
    target = None
    locked_out: dict[str, Any] | None = None
    policy_ok = False
    try:
        target = runtime.open()
        sandbox = client.get_sandbox(target.split(":", 1)[1])
        policy_ok = egress_locked(sandbox)
        result["locked_sandbox"] = _policy_view(sandbox)
        run = runtime.run_python(target, script)
        locked_out = _parse(run["stdout"])
        result["locked_exit_code"] = run["exit_code"]
    except Exception as e:  # noqa: BLE001 - 실패도 판정 근거로 남긴다
        result["errors"].append(f"locked: {type(e).__name__}: {str(e)[:200]}")
    finally:
        if target:
            result["locked_deleted"] = runtime.delete(target)
    result["locked"] = locked_out

    # 2) 대조군: egress Allow. 스크립트가 도달을 감지하는지만 본다.
    control_out: dict[str, Any] | None = None
    control = None
    try:
        control = _create_control(client)
        control.wait_for_running()
        result["control_sandbox"] = _policy_view(control.get())
        path = "/tmp/amalend/r19.py"
        control.write_file(path, script.encode("utf-8"))
        control_out = _parse(control.exec(f"timeout 120 python3 {path}").stdout)
    except Exception as e:  # noqa: BLE001
        result["errors"].append(f"control: {type(e).__name__}: {str(e)[:200]}")
    finally:
        if control is not None:
            try:
                control.delete()
                result["control_deleted"] = True
            except Exception:  # noqa: BLE001
                result["control_deleted"] = False
    result["control"] = control_out

    # 3) 호스트 대조군: Allow sandbox도 비HTTP TCP를 내보내지 못할 수 있어, 프로브 자체가 동작함을 여기서 보인다.
    host_out: dict[str, Any] | None = None
    if host_exec is not None:
        try:
            host_out = _parse(host_exec(script))
        except Exception as e:  # noqa: BLE001
            result["errors"].append(f"host: {type(e).__name__}: {str(e)[:200]}")
        result["host_control"] = {"probes": {t: (host_out or {}).get("probes", {}).get(t) for t in INTERNET}}
    result["remaining_sandboxes"] = _remaining(client)
    result["verdict"] = verdict(policy_ok, locked_out, control_out, gate_targets(vnet), host_out)

    out_dir = (out_root or REPORTS) / f"sandbox-probe-{started:%Y%m%d%H%M%S}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "probe.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return ProbeResult(out_dir, result)
