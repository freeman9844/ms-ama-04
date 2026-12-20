"""ANALYST_CODE_RUNTIME=sandbox: 분석가 run_python을 Container Apps Sandbox에서 돌리는 경로."""

import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from agents.runtime import AgentError, AgentSpec, FoundryAgents
from agents.sandbox import (
    AUTO_DELETE_S,
    EGRESS_POLICY,
    SANDBOX_API_VERSION,
    STDERR_LIMIT,
    STDOUT_LIMIT,
    ExecResult,
    RestSandboxGroupClient,
    SandboxHttpError,
    SandboxRunner,
    egress_locked,
)
from agents.underwriting_specs import ANALYST_TOOLS, RUN_PYTHON_TOOL, analyst_spec, analyst_tools
from journey.activities import Deps
from journey.adapters import agent_settings
from journey.consent import PROOFS_CONTAINER, IncompleteDeletion, delete_consent_data

BASE = "https://ais.example/api/projects/proj-lending"


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str


def spec(tools) -> AgentSpec:
    return AgentSpec(
        name="underwriting-analyst", model="gpt-5.4", instructions="지시문", tools=tuple(tools),
        output_name="r", output_model=Out,
        output_schema={"type": "object", "properties": {"status": {"type": "string"}}, "required": ["status"],
                       "additionalProperties": False},
    )


def fc(call_id: str, name: str, args: dict) -> dict:
    return {"type": "function_call", "call_id": call_id, "name": name, "arguments": json.dumps(args)}


def respond(*items: dict) -> httpx.Response:
    return httpx.Response(200, json={"status": "completed", "output": list(items), "usage": {"total_tokens": 1}})


def message(obj: dict) -> dict:
    return {"type": "message", "content": [{"type": "output_text", "text": json.dumps(obj)}]}


class FakeFoundry:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[tuple[str, str, object]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, body))
        if request.url.path.endswith("/versions"):
            return httpx.Response(200, json={"version": "1"})
        if request.url.path.endswith("/conversations"):
            return httpx.Response(200, json={"id": "conv_1"})
        if request.url.path.endswith("/responses"):
            return self.responses.pop(0)
        if request.method == "DELETE":
            return httpx.Response(200, json={"deleted": True})
        return httpx.Response(404)

    def paths(self, method: str, suffix: str) -> list:
        return [c for c in self.calls if c[0] == method and c[1].endswith(suffix)]


class NotFound(Exception):
    status_code = 404


class FakeSandbox:
    def __init__(self, group: "FakeGroup", sandbox_id: str):
        self.group, self.sandbox_id = group, sandbox_id

    def wait_for_running(self, timeout):
        if self.group.fail_wait:
            raise TimeoutError("not running")

    def ensure_running(self, timeout):
        self.group.ensured.append(self.sandbox_id)

    def write_file(self, path, content):
        self.group.files[path] = content

    def exec(self, command):
        self.group.commands.append(command)
        return self.group.result

    def delete(self):
        if self.sandbox_id not in self.group.live:
            raise NotFound()
        self.group.live.discard(self.sandbox_id)
        self.group.deleted.append(self.sandbox_id)


class FakeGroup:
    """SDK SandboxGroupClient 모양의 가짜. 실제 Azure 리소스는 만들지 않는다."""

    def __init__(self, *, fail_create=False, fail_wait=False, result=None, egress=EGRESS_POLICY):
        self.fail_create, self.fail_wait, self.egress = fail_create, fail_wait, egress
        self.result = result or ExecResult("4\n", "", 0)
        self.created: list[dict] = []
        self.live: set[str] = set()
        self.deleted: list[str] = []
        self.ensured: list[str] = []
        self.files: dict[str, bytes] = {}
        self.commands: list[str] = []

    def create_sandbox(self, **kwargs):
        if self.fail_create:
            raise RuntimeError("quota sb-secret")
        self.created.append(kwargs)
        sandbox_id = f"sb{len(self.created)}"
        self.live.add(sandbox_id)
        return FakeSandbox(self, sandbox_id)

    def get_sandbox_client(self, sandbox_id):
        return FakeSandbox(self, sandbox_id)

    def get_sandbox(self, sandbox_id):
        if sandbox_id not in self.live:
            raise NotFound()
        return {"id": sandbox_id, "state": "Running", "egressPolicy": deepcopy(self.egress)}


def foundry(fake: FakeFoundry, group: FakeGroup | None = None) -> FoundryAgents:
    sandbox = SandboxRunner(lambda: group) if group is not None else None
    return FoundryAgents(BASE, lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(fake)),
                         sleep=lambda _: None, sandbox=sandbox)


def test_foundry_runtime_keeps_code_interpreter():
    assert analyst_tools("foundry") is ANALYST_TOOLS
    default, explicit = analyst_spec("gpt-5.4"), analyst_spec("gpt-5.4", "foundry")
    assert default.definition() == explicit.definition()
    assert default.tools is ANALYST_TOOLS and default.uses_container_template and not default.uses_sandbox
    with pytest.raises(ValueError):
        analyst_tools("docker")


def test_sandbox_runtime_swaps_tool_and_registers_target():
    tools = analyst_spec("gpt-5.4", "sandbox").tools
    assert RUN_PYTHON_TOOL in tools and not any(t.get("type") == "code_interpreter" for t in tools)
    assert [t for t in tools if t is not RUN_PYTHON_TOOL] == [t for t in ANALYST_TOOLS if t.get("type") == "function"]

    code = "print(2 + 2)"
    fake = FakeFoundry(respond(fc("c1", "run_python", {"code": code})), respond(message({"status": "ok"})))
    group = FakeGroup()
    registered = []
    agents = foundry(fake, group)

    run = agents.run(spec(tools), "입력", {}, register=lambda conv, cids: registered.append((conv, cids)))

    assert registered == [("conv_1", ["sandbox:sb1"])]
    assert run.containers == ("sandbox:sb1",)
    assert fake.paths("POST", "/containers") == []
    # 정의에 컨테이너 입력이 없고 응답 본문에도 structured_inputs가 없다.
    assert all("structured_inputs" not in (body or {}) for _, path, body in fake.paths("POST", "/responses"))
    assert run.tool_calls[0].name == "run_python"
    assert run.tool_calls[0].arguments == {"code_chars": len(code),
                                           "code_sha256": hashlib.sha256(code.encode()).hexdigest()}
    assert run.tool_calls[0].output == {"stdout": "4\n", "stderr": "", "exit_code": 0}
    assert code not in json.dumps(run.record())
    sent = json.loads(fake.paths("POST", "/responses")[1][2]["input"][0]["output"])
    assert sent == {"stdout": "4\n", "stderr": "", "exit_code": 0}

    assert agents.container_exists("sandbox:sb1") is True
    assert agents.delete_container("sandbox:sb1") is True and group.deleted == ["sb1"]
    assert agents.container_exists("sandbox:sb1") is False
    assert agents.delete_container("sandbox:sb1") is False
    assert fake.paths("DELETE", "/containers/sandbox:sb1") == []


def test_sandbox_runtime_without_runner_fails_before_remote_calls():
    fake = FakeFoundry()
    with pytest.raises(AgentError, match="sandbox_disabled"):
        foundry(fake).run(spec(analyst_tools("sandbox")), "입력", {})
    assert fake.calls == []


def test_run_python_truncates_output_and_returns_exit_code():
    group = FakeGroup(result=ExecResult("o" * (STDOUT_LIMIT + 5), "e" * (STDERR_LIMIT + 5), 3))
    runner = SandboxRunner(lambda: group, timeout_s=45)
    code = "import os; os.system('rm -rf /')  # '; echo pwned"

    out = runner.run_python("sandbox:sb9", code)

    assert out == {"stdout": "o" * STDOUT_LIMIT, "stderr": "e" * STDERR_LIMIT, "exit_code": 3}
    assert group.ensured == ["sb9"]
    [(path, body)] = group.files.items()
    assert body == code.encode("utf-8") and path.startswith("/tmp/amalend/") and path.endswith(".py")
    assert group.commands == [f"timeout 45 python3 {path}"]
    assert code not in group.commands[0]
    with pytest.raises(ValueError):
        runner.run_python("cntr_1", code)


def test_run_python_handler_rejects_empty_code():
    fake = FakeFoundry(respond(fc("c1", "run_python", {"code": " "})), respond(message({"status": "ok"})))
    group = FakeGroup()
    run = foundry(fake, group).run(spec(analyst_tools("sandbox")), "입력", {})
    assert run.tool_calls[0].output == {"error": "invalid_arguments"} and group.commands == []


@pytest.mark.parametrize("group", [FakeGroup(fail_create=True), FakeGroup(fail_wait=True),
                                   FakeGroup(egress={"defaultAction": "Allow"})],
                         ids=["create", "wait", "egress-open"])
def test_sandbox_open_failure_is_agent_error_with_no_leftover(group):
    fake = FakeFoundry()
    registered = []

    with pytest.raises(AgentError) as e:
        foundry(fake, group).run(spec(analyst_tools("sandbox")), "입력", {},
                                 register=lambda conv, cids: registered.append((conv, cids)))

    assert str(e.value).startswith("sandbox_open_failed: ")
    assert "sb-secret" not in str(e.value) and "sb1" not in str(e.value)
    assert e.value.conversation_id == "conv_1" and e.value.containers == ()
    assert registered == [] and fake.paths("POST", "/responses") == []
    # 만들어졌다가 Running이 되지 못했거나 egress 차단을 확인하지 못한 Sandbox는 그 자리에서 지운다.
    assert group.live == set()
    assert group.deleted == (["sb1"] if group.created else [])


class MemoryStore:
    def __init__(self):
        self.docs, self.etags = {}, {}

    def upsert(self, container, document):
        key = (container, document["id"])
        self.docs[key] = deepcopy({k: v for k, v in document.items() if k != "_etag"})
        self.etags[key] = self.etags.get(key, 0) + 1

    def create_if_absent(self, container, document):
        if (container, document["id"]) not in self.docs:
            self.upsert(container, document)

    def read(self, container, item_id, partition_key):
        doc = self.docs.get((container, item_id))
        return {**deepcopy(doc), "_etag": str(self.etags[(container, item_id)])} if doc else None

    def replace(self, container, document, etag):
        key = (container, document["id"])
        if key not in self.docs or str(self.etags[key]) != etag:
            return False
        self.upsert(container, document)
        return True


class EmptyRaw:
    def delete_container(self, container):
        return False

    def manifest(self, container):
        return None


class Registry:
    def revoke(self, consent_id):
        return "revoked"


class Outbox:
    def __init__(self):
        self.sent = []

    def publish(self, topic, message, message_id):
        self.sent.append((topic, message, message_id))


class ContainerRunner:
    def __init__(self):
        self.deleted = []

    def delete_conversation(self, conversation_id):
        return "deleted"

    def delete_container(self, container_id):
        assert not container_id.startswith("sandbox:")
        self.deleted.append(container_id)
        return True


def test_sandbox_target_deleted_on_consent_deletion_with_same_item_shape():
    group = FakeGroup()
    group.live.update({"sb1"})
    runner = ContainerRunner()
    deps = Deps(store=MemoryStore(), raw=EmptyRaw(), mock=Registry(), policy=None, events=Outbox(),
                pseudonym_key=b"k" * 32, clock=lambda: datetime(2026, 12, 18, tzinfo=UTC), agents=runner,
                sandbox=SandboxRunner(lambda: group))
    deps.store.upsert("consents", {
        "id": "c1", "status": "granted", "foundry_conversations": [],
        "foundry_containers": [{"id": "sandbox:sb1", "deleted": False}, {"id": "sandbox:sb2", "deleted": True},
                               {"id": "sandbox:sb3", "deleted": False}, {"id": "cntr_1", "deleted": False}],
    })

    result = delete_consent_data(deps, {"consent_id": "c1", "reason": "revoked", "trigger": "revoke",
                                        "requested_by": "borrower:x"})

    assert result["complete"] is True
    items = {i["target"]: i for i in deps.store.read(PROOFS_CONTAINER, "c1", "c1")["items"]}
    assert items["sandbox:sb1"] == {"kind": "sandbox", "target": "sandbox:sb1", "outcome": "deleted",
                                    "verified": True, "detail": None}
    assert items["sandbox:sb2"]["detail"] == "deleted_after_run" and items["sandbox:sb2"]["kind"] == "sandbox"
    # 이미 없는 Sandbox(삭제가 404)는 존재 확인으로 부재를 검증한다.
    assert (items["sandbox:sb3"]["outcome"], items["sandbox:sb3"]["verified"]) == ("absent", True)
    assert items["cntr_1"]["kind"] == "container" and items["sandbox:sb1"].keys() == items["cntr_1"].keys()
    assert group.deleted == ["sb1"] and runner.deleted == ["cntr_1"]


def test_sandbox_target_without_runner_stays_failed():
    deps = Deps(store=MemoryStore(), raw=EmptyRaw(), mock=Registry(), policy=None, events=Outbox(),
                pseudonym_key=b"k" * 32, clock=lambda: datetime(2026, 12, 18, tzinfo=UTC), agents=ContainerRunner())
    deps.store.upsert("consents", {"id": "c1", "status": "granted",
                                   "foundry_containers": [{"id": "sandbox:sb1", "deleted": False}]})
    with pytest.raises(IncompleteDeletion, match="sandbox:sandbox:sb1"):
        delete_consent_data(deps, {"consent_id": "c1", "reason": "revoked", "trigger": "revoke",
                                   "requested_by": "borrower:x"})
    item = deps.store.read(PROOFS_CONTAINER, "c1", "c1")["items"][-1]
    assert (item["kind"], item["outcome"], item["detail"]) == ("sandbox", "failed", "sandbox_disabled")


def test_rest_client_matches_documented_endpoints():
    seen: list[httpx.Request] = []
    states = iter(["Creating", "Running", "Running", "Stopped", "Running"])

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if request.method == "POST" and path.endswith("/sandboxes"):
            return httpx.Response(201, json={"id": "sb1", "state": "Creating"})
        if request.method == "GET" and path.endswith("/sandboxes/sb1"):
            # 서비스는 정책을 http 절로 정규화해 돌려줄 수 있다.
            return httpx.Response(200, json={"id": "sb1", "state": next(states), "egressPolicy": {
                "http": {"defaultAction": "Deny", "rules": [], "trafficInspection": "Full"}}})
        if request.method == "GET":
            return httpx.Response(404, json={"error": {"message": "sb-missing"}})
        if path.endswith("/executeShellCommand"):
            return httpx.Response(200, json={"exitCode": 0, "stdout": "4\n", "stderr": "", "executionTimeMs": 5})
        return httpx.Response(200 if request.method == "DELETE" else 204)

    group = RestSandboxGroupClient(
        "https://management.koreacentral.azuredevcompute.io", lambda: "tok", subscription_id="sub",
        resource_group="rg", sandbox_group="grp", client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=lambda _: None, clock=lambda: 0.0,
    )
    runner = SandboxRunner(lambda: group, disk_id="img-1", timeout_s=30)
    code = "print(2 + 2)"

    target = runner.open()
    out = runner.run_python(target, code)

    assert target == "sandbox:sb1" and out == {"stdout": "4\n", "stderr": "", "exit_code": 0}
    assert all(r.url.params["api-version"] == SANDBOX_API_VERSION for r in seen)
    assert all(r.headers["authorization"] == "Bearer tok" for r in seen)
    assert all(r.url.path.startswith("/subscriptions/sub/resourceGroups/rg/sandboxGroups/grp/sandboxes")
               for r in seen)
    create = json.loads(seen[0].content)
    assert create["sourcesRef"] == {"diskImage": {"id": "img-1"}}
    assert create["resources"] == {"cpu": "1000m", "memory": "2048Mi"} and create["labels"]["app"] == "amalend"
    # 스펙 5.8: egress 기본 차단(비HTTP 포함)과 유휴 일시정지·자동 삭제를 생성 요청에 싣는다.
    assert create["egressPolicy"] == {"defaultAction": "Deny", "rules": [], "trafficInspection": "Full",
                                      "enforcementMode": "Enforced"}
    assert create["lifecycle"] == {
        "autoSuspendPolicy": {"enabled": True, "interval": 300, "mode": "Memory"},
        "autoDeletePolicy": {"enabled": True, "deleteIntervalInSeconds": AUTO_DELETE_S, "trigger": "AfterSuspend"}}
    calls = [(r.method, r.url.path.rsplit("/sb1", 1)[-1]) for r in seen]
    assert calls == [("POST", "/subscriptions/sub/resourceGroups/rg/sandboxGroups/grp/sandboxes"),
                     ("GET", ""), ("GET", ""), ("GET", ""), ("GET", ""), ("POST", "/resume"), ("GET", ""),
                     ("POST", "/files"), ("POST", "/executeShellCommand")]
    write = seen[-2]
    assert write.content == code.encode() and write.url.params["createDirs"] == "true"
    command = json.loads(seen[-1].content)["command"]
    assert command.startswith("timeout 30 python3 /tmp/amalend/") and code not in command

    assert runner.exists("sandbox:gone") is False
    with pytest.raises(SandboxHttpError) as e:
        group.get_sandbox("gone")
    assert e.value.status_code == 404 and "gone" not in str(e.value)
    assert runner.delete("sandbox:sb1") is True and seen[-1].method == "DELETE"


def test_agent_settings_wires_sandbox_only_when_configured():
    base = {"AI_PROJECT_ENDPOINT": BASE, "AZURE_SUBSCRIPTION_ID": "sub", "AZURE_RESOURCE_GROUP": "rg"}
    token = lambda scope: "tok"  # noqa: E731

    plain = agent_settings({"AI_PROJECT_ENDPOINT": BASE}, token)
    assert "sandbox" not in plain and "analyst_code_runtime" not in plain
    assert plain["agents"]._sandbox is None

    on = agent_settings({**base, "ANALYST_CODE_RUNTIME": "sandbox", "SANDBOX_GROUP": "grp", "SANDBOX_TIER": "M"}, token)
    assert on["analyst_code_runtime"] == "sandbox" and isinstance(on["sandbox"], SandboxRunner)
    assert on["agents"]._sandbox is on["sandbox"] and on["sandbox"]._memory == "4096Mi"

    # 플래그를 되돌려도 남은 sandbox:<id> 대상을 지울 수 있게 러너는 남긴다.
    off = agent_settings({**base, "SANDBOX_GROUP": "grp"}, token)
    assert "analyst_code_runtime" not in off and isinstance(off["sandbox"], SandboxRunner)

    with pytest.raises(ValueError, match="SANDBOX_GROUP"):
        agent_settings({**base, "ANALYST_CODE_RUNTIME": "sandbox"}, token)
    with pytest.raises(ValueError, match="ANALYST_CODE_RUNTIME"):
        agent_settings({**base, "ANALYST_CODE_RUNTIME": "docker"}, token)
    with pytest.raises(ValueError):
        agent_settings({"SANDBOX_GROUP": "grp"}, token)


@pytest.mark.parametrize("policy, locked", [
    (EGRESS_POLICY, True),
    ({"defaultAction": "Deny"}, True),
    ({"http": {"defaultAction": "Deny", "rules": [], "enforcementMode": "Enforced"}}, True),
    (None, False),
    ({}, False),
    ({"defaultAction": "Allow"}, False),
    ({"defaultAction": "Deny", "enforcementMode": "Audit"}, False),
    ({"defaultAction": "Deny", "trafficInspection": "Partial"}, False),
    ({"defaultAction": "Deny", "trafficInspection": "None"}, False),
    ({"defaultAction": "Deny", "rules": [{"match": {"host": "*"}, "action": {"type": "Allow"}}]}, False),
    ({"defaultAction": "Deny", "hostRules": [{"pattern": "*", "action": "Allow"}]}, False),
    ({"http": {"defaultAction": "Deny"}, "defaultAction": "Allow"}, False),
    ({"defaultAction": "Deny", "transportRules": {"defaultAction": "Allow", "rules": []}}, False),
], ids=["sent", "minimal", "http-section", "missing", "empty", "allow", "audit", "partial", "no-inspection",
        "allow-rule", "host-rule", "mixed", "transport-allow"])
def test_egress_locked_accepts_only_deny_all_enforced(policy, locked):
    assert egress_locked({"id": "sb1", "egressPolicy": policy}) is locked
