"""분석가 run_python 도구를 Azure Container Apps Sandbox에서 실행한다(ANALYST_CODE_RUNTIME=sandbox).

`azure-containerapps-sandbox` SDK(1.0.0b2·b3)는 Python 3.13 이상만 지원하고 런타임 이미지는 3.12라,
SDK와 같은 메서드 모양(create_sandbox·get_sandbox·get_sandbox_client, wait_for_running·ensure_running·
write_file·exec·delete)을 httpx로 문서의 REST 경로에 맞춰 구현했다(`RestSandboxGroupClient`).
런타임이 3.13이 되면 client_factory만 SDK의 SandboxGroupClient로 바꿔 끼우면 된다.
코드는 파일로 써서 고정 명령으로 실행하고 명령 문자열에 끼워 넣지 않는다. 로그에 ID·코드를 남기지 않는다.
"""

import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

SANDBOX_PREFIX = "sandbox:"
CODE_RUNTIMES = ("foundry", "sandbox")
STDOUT_LIMIT = 20000
STDERR_LIMIT = 4000
# SDK 기본값이 작은 등급(S)이다. SDK에는 등급 개념이 없어 CPU·메모리 쌍으로 옮긴다.
TIERS = {"S": ("1000m", "2048Mi"), "M": ("2000m", "4096Mi")}
SANDBOX_SCOPE = "https://dynamicsessions.io/.default"
SANDBOX_API_VERSION = "2026-09-01-preview"
OPEN_TIMEOUT_S = 180
WORKDIR = "/tmp/amalend"
LABELS = {"app": "amalend", "role": "underwriting-analyst"}
_RESUMABLE = {"stopped", "suspended", "idle"}
_FAILED = {"failed", "deleting", "stopfailed"}


def endpoint_for_region(region: str) -> str:
    """SDK의 endpoint_for_region과 같은 규칙."""
    return f"https://management.{region}.azuredevcompute.io"


def code_runtime_from_env(env: Mapping[str, str]) -> str:
    """ANALYST_CODE_RUNTIME(기본 foundry). 모르는 값은 조용히 foundry로 두지 않고 실패한다."""
    runtime = env.get("ANALYST_CODE_RUNTIME") or "foundry"
    if runtime not in CODE_RUNTIMES:
        raise ValueError(f"Unknown ANALYST_CODE_RUNTIME: {runtime}")
    return runtime


def runner_from_env(env: Mapping[str, str], token: Callable[[], str]) -> "SandboxRunner | None":
    """SANDBOX_GROUP이 있으면 SandboxRunner를 만든다(token은 SANDBOX_SCOPE 토큰). 클라이언트는 첫 호출 때 만든다.

    오케스트레이터(agent_settings)와 평가 백엔드가 같은 해석을 쓴다.
    """
    group = env.get("SANDBOX_GROUP")
    if not group:
        return None
    timeout_s = int(env.get("SANDBOX_TIMEOUT_S") or 120)
    subscription_id = env.get("SANDBOX_SUBSCRIPTION_ID") or env.get("AZURE_SUBSCRIPTION_ID")
    resource_group = env.get("SANDBOX_RESOURCE_GROUP") or env.get("AZURE_RESOURCE_GROUP")
    if not subscription_id or not resource_group:
        raise ValueError("SANDBOX_GROUP requires a subscription and resource group")

    def client() -> RestSandboxGroupClient:
        return RestSandboxGroupClient(
            endpoint_for_region(env.get("SANDBOX_REGION") or "koreacentral"), token,
            subscription_id=subscription_id, resource_group=resource_group, sandbox_group=group,
            exec_timeout=timeout_s + 60,
        )

    return SandboxRunner(client, tier=env.get("SANDBOX_TIER") or "S", timeout_s=timeout_s,
                         disk=env.get("SANDBOX_DISK") or "ubuntu", disk_id=env.get("SANDBOX_DISK_ID") or None)


def sandbox_from_env(env: Mapping[str, str], token: Callable[[], str]) -> tuple[str, "SandboxRunner | None"]:
    """(런타임, 러너). sandbox인데 SANDBOX_GROUP이 없으면 foundry로 떨어지지 않고 실패한다."""
    runtime = code_runtime_from_env(env)
    runner = runner_from_env(env, token)
    if runtime == "sandbox" and runner is None:
        raise ValueError("ANALYST_CODE_RUNTIME=sandbox requires SANDBOX_GROUP")
    return runtime, runner


def is_sandbox_target(target: str) -> bool:
    return isinstance(target, str) and target.startswith(SANDBOX_PREFIX)


def _sandbox_id(target: str) -> str:
    if not is_sandbox_target(target) or not target[len(SANDBOX_PREFIX):]:
        raise ValueError("Not a sandbox target")
    return target[len(SANDBOX_PREFIX):]


def _not_found(e: Exception) -> bool:
    return getattr(e, "status_code", None) == 404


class SandboxRunner:
    """실행마다 Sandbox 하나를 열고 run_python을 그 안에서 돌린 뒤 지운다."""

    def __init__(
        self, client_factory: Callable[[], Any], tier: str = "S", timeout_s: int = 120, *,
        disk: str | None = "ubuntu", disk_id: str | None = None,
    ) -> None:
        if tier not in TIERS:
            raise ValueError(f"Unknown sandbox tier: {tier}")
        if int(timeout_s) <= 0:
            raise ValueError("Sandbox timeout must be positive")
        self._factory = client_factory
        self._client: Any = None
        self._cpu, self._memory = TIERS[tier]
        self.timeout_s = int(timeout_s)
        self._source = {"disk_id": disk_id} if disk_id else {"disk": disk}

    def _group(self) -> Any:
        if self._client is None:
            self._client = self._factory()
        return self._client

    def open(self) -> str:
        sandbox = self._group().create_sandbox(cpu=self._cpu, memory=self._memory, labels=dict(LABELS), **self._source)
        try:
            sandbox.wait_for_running(timeout=OPEN_TIMEOUT_S)
        except Exception:
            # 기록 전이라 아무도 지우지 않을 대상이다. 정리 실패는 삼키고 원래 예외를 올린다.
            try:
                sandbox.delete()
            except Exception:  # noqa: BLE001
                pass
            raise
        return SANDBOX_PREFIX + sandbox.sandbox_id

    def run_python(self, target: str, code: str) -> dict[str, Any]:
        if not isinstance(code, str):
            raise TypeError("code must be a string")
        sandbox = self._group().get_sandbox_client(_sandbox_id(target))
        sandbox.ensure_running(timeout=OPEN_TIMEOUT_S)
        path = f"{WORKDIR}/{uuid.uuid4().hex}.py"
        sandbox.write_file(path, code.encode("utf-8"))
        # 명령은 고정 형식이고 path는 이 함수가 만든 값뿐이다. 코드는 파일 본문으로만 간다.
        result = sandbox.exec(f"timeout {self.timeout_s} python3 {path}")
        return {
            "stdout": str(result.stdout or "")[:STDOUT_LIMIT],
            "stderr": str(result.stderr or "")[:STDERR_LIMIT],
            "exit_code": int(result.exit_code),
        }

    def delete(self, target: str) -> bool:
        """지웠으면 True. 이미 없거나(404) 실패하면 False이고 예외는 없다."""
        try:
            self._group().get_sandbox_client(_sandbox_id(target)).delete()
        except Exception:  # noqa: BLE001 - 삭제 확인은 exists로 한다
            return False
        return True

    def exists(self, target: str) -> bool | None:
        """404만 부재로 본다. 알 수 없으면 None."""
        try:
            self._group().get_sandbox(_sandbox_id(target))
        except Exception as e:  # noqa: BLE001
            return False if _not_found(e) else None
        return True


class SandboxHttpError(RuntimeError):
    """REST 호출 실패. 메시지에 ID·본문을 넣지 않는다."""

    def __init__(self, operation: str, status_code: int | None) -> None:
        super().__init__(f"sandbox {operation}: HTTP {status_code}")
        self.status_code = status_code


@dataclass(frozen=True)
class ExecResult:
    stdout: str
    stderr: str
    exit_code: int


class RestSandboxGroupClient:
    """SDK SandboxGroupClient와 같은 모양의 최소 REST 구현(API 버전 2026-09-01-preview)."""

    def __init__(
        self, endpoint: str, token: Callable[[], str], *, subscription_id: str, resource_group: str,
        sandbox_group: str, client: httpx.Client | None = None, timeout: float = 60.0,
        exec_timeout: float = 180.0, poll_interval: float = 3.0,
        sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._base = (f"{endpoint.rstrip('/')}/subscriptions/{subscription_id}/resourceGroups/{resource_group}"
                      f"/sandboxGroups/{sandbox_group}/sandboxes")
        self._token = token
        self._client = client or httpx.Client(timeout=timeout)
        self.exec_timeout = exec_timeout
        self.poll_interval = poll_interval
        self.sleep = sleep
        self.clock = clock

    def request(self, operation: str, method: str, path: str = "", *, timeout: float | None = None,
                **kwargs: Any) -> httpx.Response:
        params = {"api-version": SANDBOX_API_VERSION, **kwargs.pop("params", {})}
        headers = {"Authorization": f"Bearer {self._token()}", **kwargs.pop("headers", {})}
        if timeout is not None:
            kwargs["timeout"] = timeout
        try:
            r = self._client.request(method, self._base + path, params=params, headers=headers, **kwargs)
        except httpx.HTTPError as e:
            raise SandboxHttpError(f"{operation} {type(e).__name__}", None) from e
        if r.status_code >= 400:
            raise SandboxHttpError(operation, r.status_code)
        return r

    def create_sandbox(self, *, cpu: str, memory: str, disk: str | None = None, disk_id: str | None = None,
                       labels: dict[str, str] | None = None) -> "RestSandbox":
        if bool(disk) == bool(disk_id):
            raise ValueError("Pick exactly one of disk or disk_id")
        image = {"id": disk_id} if disk_id else {"name": disk, "isPublic": True}
        body: dict[str, Any] = {
            "sourcesRef": {"diskImage": image},
            "resources": {"cpu": cpu, "memory": memory},
            "lifecycle": {"autoSuspendPolicy": {"enabled": True, "interval": 300, "mode": "Memory"}},
        }
        if labels:
            body["labels"] = labels
        sandbox_id = self.request("create", "POST", json=body).json().get("id")
        if not isinstance(sandbox_id, str) or not sandbox_id:
            raise SandboxHttpError("create", None)
        return RestSandbox(self, sandbox_id)

    def get_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        return self.request("get", "GET", f"/{sandbox_id}").json()

    def get_sandbox_client(self, sandbox_id: str) -> "RestSandbox":
        return RestSandbox(self, sandbox_id)


class RestSandbox:
    def __init__(self, group: RestSandboxGroupClient, sandbox_id: str) -> None:
        self._group = group
        self.sandbox_id = sandbox_id

    def _path(self, tail: str = "") -> str:
        return f"/{self.sandbox_id}{tail}"

    def get(self) -> dict[str, Any]:
        return self._group.get_sandbox(self.sandbox_id)

    def delete(self) -> None:
        self._group.request("delete", "DELETE", self._path())

    def wait_for_running(self, timeout: float = OPEN_TIMEOUT_S) -> None:
        deadline = self._group.clock() + timeout
        while True:
            state = str(self.get().get("state") or "").lower()
            if state == "running":
                return
            if state in _FAILED:
                raise RuntimeError("Sandbox did not start")
            if self._group.clock() >= deadline:
                raise TimeoutError("Sandbox did not reach Running")
            self._group.sleep(self._group.poll_interval)

    def ensure_running(self, timeout: float = OPEN_TIMEOUT_S) -> None:
        state = str(self.get().get("state") or "").lower()
        if state == "running":
            return
        if state in _RESUMABLE:
            self._group.request("resume", "POST", self._path("/resume"))
        self.wait_for_running(timeout)

    def write_file(self, path: str, content: bytes) -> None:
        self._group.request("write_file", "POST", self._path("/files"), params={"path": path, "createDirs": "true"},
                            content=content, headers={"Content-Type": "application/octet-stream"})

    def exec(self, command: str) -> ExecResult:
        body = self._group.request("exec", "POST", self._path("/executeShellCommand"), json={"command": command},
                                   timeout=self._group.exec_timeout).json()
        return ExecResult(str(body.get("stdout") or ""), str(body.get("stderr") or ""), int(body.get("exitCode", -1)))
