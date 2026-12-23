import json

import pytest

from ops import cli, worker_rbac
from ops.azcli import OpsError

ENV = {
    "AZURE_SUBSCRIPTION_ID": "sub-1",
    "AZURE_ENV_NAME": "test",
    "AZURE_RESOURCE_GROUP": "rg-test",
    "DATA_STORAGE_NAME": "stdata1",
    "KEYVAULT_NAME": "kv1",
    "COSMOS_ENDPOINT": "https://cosmos1.documents.azure.com:443/",
    "COSMOS_DATABASE": "lending",
    "AI_ACCOUNT_NAME": "ais1",
    "SANDBOX_GROUP_NAME": "sbx-test",
}

PRINCIPALS = {role: f"{n}0000000-0000-0000-0000-000000000000" for n, role in enumerate(
    ("journey", "agent-assemble", "agent-assess", "consent", "monitoring", "wake"), start=1)}
IDENTITIES = {
    "journey": "id-wk-journey-test",
    "agent-assemble": "id-wk-assemble-test",
    "agent-assess": "id-wk-assess-test",
    "consent": "id-wk-consent-test",
    "monitoring": "id-wk-monitoring-test",
    "wake": "id-wake-test",
}

BASE = "/subscriptions/sub-1/resourceGroups/rg-test/providers"
COSMOS = f"{BASE}/Microsoft.DocumentDB/databaseAccounts/cosmos1"
STORAGE = f"{BASE}/Microsoft.Storage/storageAccounts/stdata1"
SECRET = f"{BASE}/Microsoft.KeyVault/vaults/kv1/secrets/pseudonym-key"
FOUNDRY = f"{BASE}/Microsoft.CognitiveServices/accounts/ais1"
SANDBOX = f"{BASE}/Microsoft.App/sandboxGroups/sbx-test"

COSMOS_WRITE = "00000000-0000-0000-0000-000000000002"
BLOB_CONTRIBUTOR = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
BLOB_READER = "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1"


def rbac(principal, scope, role, name):
    return {"id": f"{scope}/providers/Microsoft.Authorization/roleAssignments/{name}", "principalId": principal,
            "scope": scope, "roleDefinitionId": f"/subscriptions/sub-1/providers/Microsoft.Authorization/"
                                                f"roleDefinitions/{role}"}


def cosmos(principal, scope, role, name):
    return {"id": f"{COSMOS}/sqlRoleAssignments/{name}", "name": name, "principalId": principal, "scope": scope,
            "roleDefinitionId": f"{COSMOS}/sqlRoleDefinitions/{role}"}


def live_state():
    """매트릭스와 정확히 같은 라이브 상태: ({principal: [RBAC 할당]}, [Cosmos 할당])."""
    ids = worker_rbac.ResourceIds.from_env(ENV)
    expected = worker_rbac.expected_grants(worker_rbac.load_matrix(), PRINCIPALS, ids)
    by_principal = {pid: [] for pid in PRINCIPALS.values()}
    cosmos_items = []
    for n, grant in enumerate(sorted(expected, key=lambda g: (g.principal_id, g.scope, g.role))):
        if grant.cosmos:
            cosmos_items.append(cosmos(grant.principal_id, grant.scope, grant.role, f"c{n}"))
        else:
            by_principal[grant.principal_id].append(rbac(grant.principal_id, grant.scope, grant.role, f"r{n}"))
    return by_principal, cosmos_items


def build(fake_runner, by_principal, cosmos_items, principals=PRINCIPALS):
    fake = fake_runner(ENV)
    for role, pid in principals.items():
        fake.on("az", "identity", "show", "-g", "rg-test", "-n", IDENTITIES[role], results=[pid + "\n"])
        fake.on("az", "role", "assignment", "list", "--assignee", pid, results=[json.dumps(by_principal.get(pid, []))])
    fake.on("az", "cosmosdb", "sql", "role", "assignment", "list", results=[json.dumps(cosmos_items)])
    return fake


def deletes(fake):
    return [c for c in fake.calls if "delete" in c]


def test_expected_grants_mirror_bicep_scopes():
    ids = worker_rbac.ResourceIds.from_env(ENV)
    expected = worker_rbac.expected_grants(worker_rbac.load_matrix(), PRINCIPALS, ids)
    assess = PRINCIPALS["agent-assess"]
    assert {(g.scope, g.role, g.cosmos) for g in expected if g.principal_id == assess} == {
        *((f"{COSMOS}/dbs/lending/colls/{c}".lower(), COSMOS_WRITE, True)
          for c in ("applications", "consents", "deletion_proofs")),
        (STORAGE.lower(), BLOB_READER, False),
        (SECRET.lower(), "4633458b-17de-408a-b874-0445c86b69e6", False),
        (FOUNDRY.lower(), "53ca6127-db72-4b80-b1b0-d745d6d5456d", False),
        (FOUNDRY.lower(), "5e0bd9bd-7b93-4f28-af87-19fc36ad61bd", False),
        (SANDBOX.lower(), "c24cf47c-5077-412d-a19c-45202126392c", False),
    }


def test_status_reports_old_database_scope_cosmos_as_extra(fake_runner):
    by_principal, cosmos_items = live_state()
    cosmos_items.append(cosmos(PRINCIPALS["journey"], f"{COSMOS}/dbs/lending", COSMOS_WRITE, "old"))
    missing, extra = worker_rbac.status(build(fake_runner, by_principal, cosmos_items))
    assert missing == set()
    assert [(x.assignment_id, x.grant.scope) for x in extra] == [("old", f"{COSMOS}/dbs/lending".lower())]


def test_status_reports_account_blob_contributor_for_reader_role_as_extra(fake_runner):
    by_principal, cosmos_items = live_state()
    pid = PRINCIPALS["agent-assess"]
    by_principal[pid].append(rbac(pid, STORAGE, BLOB_CONTRIBUTOR, "old"))
    missing, extra = worker_rbac.status(build(fake_runner, by_principal, cosmos_items))
    assert missing == set()
    assert [(x.grant.role, x.grant.scope) for x in extra] == [(BLOB_CONTRIBUTOR, STORAGE.lower())]


def test_prune_ignores_unmanaged_roles_and_principals(fake_runner):
    by_principal, cosmos_items = live_state()
    pid = PRINCIPALS["agent-assemble"]
    by_principal[pid] += [
        rbac(pid, f"{BASE}/Microsoft.Insights/components/appi", "3913510d-42f4-4e42-8a64-420c390055eb", "metrics"),
        rbac(pid, f"{BASE}/Microsoft.ContainerRegistry/registries/acr", "7f951dda-4ed3-4680-a7ca-43fe172d538d", "acr"),
        rbac(pid, f"{BASE}/Microsoft.ServiceBus/namespaces/sb", "4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0", "bus"),
        # 관리 역할이라도 관리 범위가 아니면, 관리 범위라도 관리 역할이 아니면 두어야 한다.
        rbac(pid, f"{BASE}/Microsoft.Storage/storageAccounts/strules", BLOB_CONTRIBUTOR, "rules"),
        rbac(pid, f"{STORAGE}/blobServices/default/containers/x", BLOB_CONTRIBUTOR, "container"),
        rbac(pid, "/subscriptions/sub-1", BLOB_CONTRIBUTOR, "subscription"),
        rbac(pid, STORAGE, "acdd72a7-3385-48ef-bd42-f606fba81ae7", "reader"),
    ]
    console = "70000000-0000-0000-0000-000000000000"
    cosmos_items.append(cosmos(console, f"{COSMOS}/dbs/lending", COSMOS_WRITE, "console"))
    by_principal[pid].append(rbac(console, STORAGE, BLOB_CONTRIBUTOR, "console-blob"))
    fake = build(fake_runner, by_principal, cosmos_items)
    assert worker_rbac.prune(fake, apply=True) == []
    assert deletes(fake) == []


def test_prune_dry_run_deletes_nothing_and_apply_deletes_extras(fake_runner):
    by_principal, cosmos_items = live_state()
    pid = PRINCIPALS["agent-assess"]
    old_blob = rbac(pid, STORAGE, BLOB_CONTRIBUTOR, "old-blob")
    by_principal[pid].append(old_blob)
    cosmos_items.append(cosmos(pid, COSMOS, COSMOS_WRITE, "old-cosmos"))

    fake = build(fake_runner, by_principal, cosmos_items)
    assert len(worker_rbac.prune(fake, apply=False)) == 2
    assert deletes(fake) == []

    fake = build(fake_runner, by_principal, cosmos_items)
    assert len(worker_rbac.prune(fake, apply=True)) == 2
    assert deletes(fake) == [
        ["az", "role", "assignment", "delete", "--ids", old_blob["id"], "--subscription", "sub-1"],
        ["az", "cosmosdb", "sql", "role", "assignment", "delete", "-a", "cosmos1", "-g", "rg-test",
         "--role-assignment-id", "old-cosmos", "--yes", "--subscription", "sub-1"],
    ]


def test_missing_grant_is_reported(fake_runner):
    by_principal, cosmos_items = live_state()
    pid = PRINCIPALS["journey"]
    scope = f"{COSMOS}/dbs/lending/colls/loans".lower()
    cosmos_items = [c for c in cosmos_items if (c["principalId"], c["scope"]) != (pid, scope)]
    missing, extra = worker_rbac.status(build(fake_runner, by_principal, cosmos_items))
    assert missing == {worker_rbac.Grant(pid, scope, COSMOS_WRITE, True)}
    assert extra == []


def test_cli_status_exit_code_2_on_diff(fake_runner, capsys):
    by_principal, cosmos_items = live_state()
    assert cli.main(["rbac", "workers", "status"], runner=build(fake_runner, by_principal, cosmos_items)) == 0
    cosmos_items.append(cosmos(PRINCIPALS["journey"], f"{COSMOS}/dbs/lending", COSMOS_WRITE, "old"))
    capsys.readouterr()
    assert cli.main(["rbac", "workers", "status"], runner=build(fake_runner, by_principal, cosmos_items)) == 2
    out = capsys.readouterr().out
    assert "missing 0, extra 1" in out
    assert f"journey dbs/lending {COSMOS_WRITE}" in out


def missing_and_extra():
    """좁은 할당 하나가 아직 없고 옛 데이터베이스 범위 할당이 남은 상태와, 없는 할당의 출력 줄."""
    by_principal, cosmos_items = live_state()
    removed = cosmos_items.pop()
    cosmos_items.append(cosmos(removed["principalId"], f"{COSMOS}/dbs/lending", COSMOS_WRITE, "old"))
    worker = next(w for w, p in PRINCIPALS.items() if p == removed["principalId"])
    container = removed["scope"].rsplit("/", 1)[-1]
    role = removed["roleDefinitionId"].rsplit("/", 1)[-1]
    return by_principal, cosmos_items, f"  missing {worker} colls/{container} {role}"


@pytest.mark.parametrize("flags", [[], ["--apply"]])
def test_prune_deletes_nothing_while_grants_are_missing(fake_runner, capsys, flags):
    by_principal, cosmos_items, missing_line = missing_and_extra()
    fake = build(fake_runner, by_principal, cosmos_items)
    assert cli.main(["rbac", "workers", "prune", *flags], runner=fake) == 2
    out = capsys.readouterr().out
    assert missing_line in out and "azd provision" in out
    assert deletes(fake) == []


def test_prune_function_refuses_apply_while_grants_are_missing(fake_runner):
    by_principal, cosmos_items, _ = missing_and_extra()
    fake = build(fake_runner, by_principal, cosmos_items)
    with pytest.raises(OpsError, match="azd provision"):
        worker_rbac.prune(fake, apply=True)
    assert deletes(fake) == []


def test_prune_force_deletes_extras_despite_missing(fake_runner, capsys):
    by_principal, cosmos_items, _ = missing_and_extra()
    fake = build(fake_runner, by_principal, cosmos_items)
    assert cli.main(["rbac", "workers", "prune", "--apply", "--force"], runner=fake) == 2
    assert "지운 할당 1건" in capsys.readouterr().out
    assert len(deletes(fake)) == 1

    fake = build(fake_runner, by_principal, cosmos_items)
    assert len(worker_rbac.prune(fake, apply=True, force=True)) == 1
    assert len(deletes(fake)) == 1


@pytest.mark.parametrize("broken", ["empty-principal", "empty-assignment-id", "empty-cosmos-name", "empty-env"])
def test_prune_deletes_nothing_when_input_is_untrustworthy(fake_runner, broken):
    """빈 식별자가 az에 넘어가면 범위가 넓어질 수 있으므로 삭제를 시작하기 전에 멈춘다."""
    by_principal, cosmos_items = live_state()
    pid = PRINCIPALS["wake"]
    by_principal[PRINCIPALS["journey"]].append(rbac(PRINCIPALS["journey"], STORAGE, BLOB_READER, "deletable"))
    if broken == "empty-assignment-id":
        by_principal[pid].append({**rbac(pid, STORAGE, BLOB_READER, "x"), "id": ""})
    if broken == "empty-cosmos-name":
        cosmos_items.append({**cosmos(pid, COSMOS, COSMOS_WRITE, "x"), "name": ""})
    principals = {**PRINCIPALS, "wake": ""} if broken == "empty-principal" else PRINCIPALS
    fake = build(fake_runner, by_principal, cosmos_items, principals)
    if broken == "empty-env":
        fake.env["KEYVAULT_NAME"] = ""
    with pytest.raises(OpsError):
        worker_rbac.prune(fake, apply=True)
    assert deletes(fake) == []
