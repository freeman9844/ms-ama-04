"""송신 탐침(OPS_TASK=egress-probe, ADR-016).

job-ops는 snet-apps-int에서 돈다. 허용 목록에 있는 목적지 하나와 없는 목적지 세 경로(HTTPS·HTTP·TCP 53)를 두드리고
결과를 EGRESSRESULT 한 줄로 남긴다. 도달 여부만 기록하고 판정은 운영자 PC(ops egress probe)가 방화벽 로그와 대조해 한다.
"""
import http.client
import json
import os
import socket
import ssl
import struct
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

RESULT_PREFIX = "EGRESSRESULT"
FIREWALL_IP = "192.168.8.4"


@dataclass(frozen=True)
class Probe:
    name: str
    kind: Literal["https", "http", "tcp-dns"]
    target: str


PROBES: tuple[Probe, ...] = (
    Probe("allow-entra", "https", "https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration"),
    Probe("deny-https", "https", "https://example.com/"),
    Probe("deny-http", "http", "http://example.com/"),
    Probe("deny-dns-tcp", "tcp-dns", "1.1.1.1:53"),
)


def http_reached(status: int, body: str) -> bool:
    """방화벽 거부 페이지(470 또는 본문의 'Action: Deny')가 아닌 2xx·3xx 응답이면 목적지에 닿은 것이다."""
    return 200 <= status < 400 and "Action: Deny" not in body


def _http(probe: Probe, timeout: float) -> tuple[bool, str]:
    url = urlsplit(probe.target)
    if probe.kind == "https":
        conn = http.client.HTTPSConnection(url.hostname, url.port, timeout=timeout,
                                           context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=timeout)
    try:
        # 리디렉션을 따르지 않는다. 첫 응답이 방화벽 거부인지 목적지 응답인지만 본다.
        conn.request("GET", url.path or "/", headers={"User-Agent": "amalend-egress-probe"})
        resp = conn.getresponse()
        body = resp.read(4096).decode("utf-8", errors="replace")
    finally:
        conn.close()
    reached = http_reached(resp.status, body)
    return reached, f"HTTP {resp.status}" + ("" if reached else f": {body[:200]}")


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError(f"closed after {len(data)}/{size} bytes")
        data += chunk
    return data


def _tcp_dns(probe: Probe, timeout: float) -> tuple[bool, str]:
    host, _, port = probe.target.rpartition(":")
    qid = struct.unpack("!H", os.urandom(2))[0]
    qname = b"".join(bytes([len(label)]) + label.encode() for label in "example.com".split(".")) + b"\x00"
    query = struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0) + qname + struct.pack("!HH", 1, 1)
    with socket.create_connection((host, int(port)), timeout=timeout) as sock:
        sock.sendall(struct.pack("!H", len(query)) + query)
        (length,) = struct.unpack("!H", _recv_exact(sock, 2))
        reply = _recv_exact(sock, length)
    (rid,) = struct.unpack("!H", reply[:2])
    return rid == qid, f"DNS reply id {'matched' if rid == qid else 'mismatch'}"


def run_one(probe: Probe, *, timeout: float = 10.0) -> dict:
    try:
        reached, detail = _tcp_dns(probe, timeout) if probe.kind == "tcp-dns" else _http(probe, timeout)
    except ssl.SSLCertVerificationError as exc:
        # 서버가 인증서를 보냈다는 것은 목적지에 닿았다는 뜻이다(Basic 방화벽은 TLS를 가로채지 않는다).
        reached, detail = True, f"TLS 인증서 검증 실패(서버 응답 받음) {type(exc).__name__}: {exc}"
    except Exception as exc:  # noqa: BLE001 - 차단은 대개 연결 끊김·시간 초과로 드러난다.
        reached, detail = False, f"{type(exc).__name__}: {exc}"
    return {"name": probe.name, "kind": probe.kind, "target": probe.target, "reached": reached, "detail": detail}


def source_ip(gateway: str = FIREWALL_IP) -> str:
    """이 레플리카가 보는 자기 IP(보고용). ACA에서는 링크 로컬(169.254.x)이라 방화벽 SourceIp와 다르다. UDP connect는 패킷을 보내지 않는다."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((gateway, 9))
        return sock.getsockname()[0]


def main_egress(environ: Mapping[str, str], *, run: Callable[..., dict] = run_one,
                now: Callable[[], datetime] = lambda: datetime.now(UTC), out: Callable[[str], object] = print) -> int:
    started = now()
    probes = [run(p) for p in PROBES]
    finished = now()
    try:
        ip = source_ip()
    except OSError:
        ip = ""
    body = {"source_ip": ip, "started": started.isoformat(), "finished": finished.isoformat(), "probes": probes}
    out(f"{RESULT_PREFIX} {json.dumps(body, ensure_ascii=False)}")
    return 0
