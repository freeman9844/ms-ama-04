import json

import pytest

from agents.sandbox import EGRESS_POLICY, RestSandbox
from ops import sandbox_probe
from ops.sandbox_probe import INTERNET, gate_targets, probe_script, run_probe, verdict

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
])
def test_verdict_requires_every_target_blocked_and_a_working_control(policy_ok, locked, control, passed):
    assert verdict(policy_ok, locked, control, TARGETS)["passed"] is passed


def test_probe_script_is_valid_python_with_literal_targets():
    compile(probe_script([("10.0.0.1", "a'b\".documents.azure.com")]), "probe", "exec")


def test_run_probe_passes_and_cleans_up(fake_runner, tmp_path):
    group = FakeGroup(locked_out=_probes(), control_out=_probes(reached=INTERNET))
    result = run_probe(_runner(fake_runner), client_factory=lambda env, token: group, out_root=tmp_path)
    assert result.result["verdict"]["passed"] is True
    assert sorted(group.deleted) == ["sb-1", "sb-2"] and group.executed == ["sb-1", "sb-2"]
    saved = json.loads((result.out_dir / "probe.json").read_text(encoding="utf-8"))
    assert saved["vnet_targets"] == ["192.168.1.13"] and "tok" not in json.dumps(saved)


def test_run_probe_never_executes_when_egress_policy_is_not_echoed(fake_runner, tmp_path):
    group = FakeGroup(get_policy=None, locked_out=_probes(), control_out=_probes(reached=INTERNET))
    result = run_probe(_runner(fake_runner), client_factory=lambda env, token: group, out_root=tmp_path)
    assert result.result["verdict"]["passed"] is False
    assert "sb-1" in group.deleted and "sb-1" not in group.executed
    assert result.result["errors"][0].startswith("locked: SandboxIsolationError")


def test_run_probe_requires_cosmos_private_endpoint(fake_runner, tmp_path):
    runner = fake_runner(ENV).on("az", "network", "private-endpoint", results=["[]"])
    with pytest.raises(sandbox_probe.OpsError, match="Cosmos"):
        run_probe(runner, client_factory=lambda env, token: FakeGroup(), out_root=tmp_path)
