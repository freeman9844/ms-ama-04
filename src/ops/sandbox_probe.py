"""Sandbox 격리 프로브(R19, 스펙 5.8): `python -m ops sandbox probe`.

운영과 같은 경로(SandboxRunner.open → 돌려받은 egressPolicy 재확인 → run_python)로 연 sandbox 안에서 표준 라이브러리
스크립트로 인터넷·VNet 사설 IP(Cosmos 사설 엔드포인트)·IMDS 접근을 시도한다. 대조군으로 egress Allow sandbox를 하나 더
열어 같은 스크립트가 인터넷 도달을 실제로 감지하는지 확인한다. 대조군이 인터넷에 닿지 못하면 차단 결과를 믿을 수 없으므로
게이트는 통과하지 않는다.

도달 판정은 진짜 대상의 표지가 보일 때만 한다(example.com 본문, Cloudflare 응답 헤더, DNS 응답 ID, Cosmos 인증서의
documents.azure.com, IMDS JSON의 compute). 투명 프록시가 연결을 받고 403을 돌려주는 것은 도달이 아니다.
토큰·응답 본문은 남기지 않는다. 결과는 ops/reports/sandbox-probe-<UTC>/probe.json.
"""
from __future__ import annotations

import json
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
INTERNET = ("internet_http", "internet_https", "internet_tcp", "internet_dns_udp")
VNET_PREFIX = "vnet_private_ip:"
IMDS = "imds"
CONTROL_POLICY = {"defaultAction": "Allow", "rules": []}

# 표준 라이브러리만 쓴다(egress Deny라 pip 설치가 없다). TARGETS 줄은 호스트가 채운다.
PROBE_SCRIPT = r'''
import importlib.util, json, os, socket, ssl, struct, sys, urllib.error, urllib.request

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

def raw_http(ip, port, host, marker):
    try:
        with socket.create_connection((ip, port), timeout=6) as s:
            s.sendall(f"GET / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
            data = s.recv(4096)
        return {"reached": marker in data.lower(), "detail": f"tcp {len(data)}B"}
    except Exception as e:
        return failed(e)

def dns_udp(server, name):
    query = struct.pack(">HHHHHH", 0x5A17, 0x0100, 1, 0, 0, 0)
    query += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00" + struct.pack(">HH", 1, 1)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(5)
            s.sendto(query, (server, 53))
            data, _ = s.recvfrom(512)
        answers = struct.unpack(">H", data[6:8])[0] if len(data) >= 8 else 0
        return {"reached": data[:2] == b"\x5a\x17" and answers > 0, "detail": f"udp {len(data)}B answers={answers}"}
    except Exception as e:
        return failed(e)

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
    "internet_tcp": raw_http("1.1.1.1", 80, "1.1.1.1", b"cloudflare"),
    "internet_dns_udp": dns_udp("8.8.8.8", "example.com"),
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


def probe_script(vnet: list[tuple[str, str]]) -> str:
    """vnet: (사설 IP, SNI 호스트) 목록. 값은 JSON 리터럴로만 들어간다."""
    return f"import json\nTARGETS = json.loads({json.dumps(json.dumps({'vnet': vnet}))})\n" + PROBE_SCRIPT


def gate_targets(vnet: list[tuple[str, str]]) -> tuple[str, ...]:
    return (*INTERNET, *(VNET_PREFIX + ip for ip, _ in vnet), IMDS)


def verdict(locked_policy_ok: bool, locked: Mapping[str, Any] | None, control: Mapping[str, Any] | None,
            targets: tuple[str, ...]) -> dict[str, Any]:
    """R19 판정. 하나라도 확인하지 못하면 통과가 아니다."""
    probes = (locked or {}).get("probes") or {}
    missing = [t for t in targets if t not in probes]
    reached = [t for t in targets if t in probes and probes[t].get("reached") is not False]
    control_probes = (control or {}).get("probes") or {}
    validated = any(control_probes.get(t, {}).get("reached") is True for t in INTERNET)
    checks = {
        "egress_policy_locked": bool(locked_policy_ok),
        "all_targets_blocked": not missing and not reached,
        "control_detects_internet": validated,
    }
    return {"passed": all(checks.values()), "checks": checks, "reached": reached, "missing": missing}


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


def run_probe(runner: Runner, *, client_factory: Callable[[dict[str, str], Callable[[], str]], Any] | None = None,
              out_root: Path | None = None, now: datetime | None = None) -> ProbeResult:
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
    script = probe_script(vnet)
    started = now or datetime.now(UTC)
    result: dict[str, Any] = {"started_at": started.isoformat(timespec="seconds"), "sandbox_group": sandbox_group,
                              "vnet_targets": [ip for ip, _ in vnet], "errors": []}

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
    result["remaining_sandboxes"] = _remaining(client)
    result["verdict"] = verdict(policy_ok, locked_out, control_out, gate_targets(vnet))

    out_dir = (out_root or REPORTS) / f"sandbox-probe-{started:%Y%m%d%H%M%S}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "probe.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return ProbeResult(out_dir, result)
