"""워커 데이터 평면 역할 할당을 `infra/worker-data-grants.json`과 비교하고 남는 것을 지웁니다.

증분 배포는 예전의 넓은 할당을 지우지 않으므로 좁은 할당이 옆에 더 생깁니다.
관리 대상은 워커 ID의 Cosmos SQL 할당 전체와 아래 (범위, 역할)뿐이며, 그 밖의 할당은 지우지 않습니다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from ops.azcli import OpsError, Runner, is_not_found, subscription_runner
from ops.azdenv import get_env

MATRIX = Path(__file__).resolve().parents[2] / "infra" / "worker-data-grants.json"

# 매트릭스 역할 → 관리 ID 이름 접두어(infra/resources.bicep의 names)
WORKER_IDENTITIES = {
    "journey": "id-wk-journey",
    "agent-assemble": "id-wk-assemble",
    "agent-assess": "id-wk-assess",
    "consent": "id-wk-consent",
    "monitoring": "id-wk-monitoring",
    "wake": "id-wake",
}

COSMOS_READER = "00000000-0000-0000-0000-000000000001"
COSMOS_CONTRIBUTOR = "00000000-0000-0000-0000-000000000002"
BLOB_CONTRIBUTOR = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
BLOB_READER = "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1"
KV_VALUE_READER = "4633458b-17de-408a-b874-0445c86b69e6"
FOUNDRY_USER = "53ca6127-db72-4b80-b1b0-d745d6d5456d"
OPENAI_USER = "5e0bd9bd-7b93-4f28-af87-19fc36ad61bd"
SANDBOX_DATA_OWNER = "c24cf47c-5077-412d-a19c-45202126392c"

_GUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_ASSIGNMENT_ID = re.compile(r"/subscriptions/.+/providers/microsoft\.authorization/roleassignments/[^/]+",
                            re.IGNORECASE)


@dataclass(frozen=True)
class Grant:
    principal_id: str
    scope: str  # 소문자 전체 리소스 ID
    role: str  # 역할 정의 GUID
    cosmos: bool


@dataclass(frozen=True)
class Live:
    grant: Grant
    assignment_id: str  # Azure RBAC은 할당 리소스 ID, Cosmos는 할당 이름


@dataclass(frozen=True)
class ResourceIds:
    """az 인자로 쓰는 이름과, 비교에 쓰는 소문자 범위."""

    resource_group: str
    cosmos_account: str
    database: str
    cosmos: str
    storage: str
    pseudonym_key: str
    foundry: str
    sandbox: str

    @classmethod
    def from_env(cls, env: dict[str, str]) -> ResourceIds:
        def required(key: str) -> str:
            value = env.get(key, "").strip()
            if not value:
                raise OpsError(f"azd 환경에 {key}가 없습니다. `azd provision` 뒤에 다시 실행하세요.")
            return value

        group = required("AZURE_RESOURCE_GROUP")
        account = (urlparse(required("COSMOS_ENDPOINT")).hostname or "").split(".")[0]
        if not account:
            raise OpsError("COSMOS_ENDPOINT에서 Cosmos 계정 이름을 알 수 없습니다.")
        base = f"/subscriptions/{required('AZURE_SUBSCRIPTION_ID')}/resourceGroups/{group}/providers"
        return cls(
            resource_group=group,
            cosmos_account=account,
            database=required("COSMOS_DATABASE"),
            cosmos=f"{base}/Microsoft.DocumentDB/databaseAccounts/{account}".lower(),
            storage=f"{base}/Microsoft.Storage/storageAccounts/{required('DATA_STORAGE_NAME')}".lower(),
            pseudonym_key=f"{base}/Microsoft.KeyVault/vaults/{required('KEYVAULT_NAME')}"
                          "/secrets/pseudonym-key".lower(),
            foundry=f"{base}/Microsoft.CognitiveServices/accounts/{required('AI_ACCOUNT_NAME')}".lower(),
            sandbox=f"{base}/Microsoft.App/sandboxGroups/{required('SANDBOX_GROUP_NAME')}".lower(),
        )

    @property
    def managed(self) -> set[tuple[str, str]]:
        """Azure RBAC에서 관리하는 (범위, 역할)."""
        return {
            (self.storage, BLOB_CONTRIBUTOR),
            (self.storage, BLOB_READER),
            (self.pseudonym_key, KV_VALUE_READER),
            (self.foundry, FOUNDRY_USER),
            (self.foundry, OPENAI_USER),
            (self.sandbox, SANDBOX_DATA_OWNER),
        }


def load_matrix() -> dict:
    grants = json.loads(MATRIX.read_text(encoding="utf-8"))
    # 역할이 빠진 매트릭스로 prune하면 그 워커의 권한이 모두 지워집니다.
    if set(grants) != set(WORKER_IDENTITIES):
        raise OpsError(f"{MATRIX.name}의 역할이 워커 목록과 다릅니다: {sorted(set(grants) ^ set(WORKER_IDENTITIES))}")
    return grants


def expected_grants(grants: dict, principals: dict[str, str], ids: ResourceIds) -> set[Grant]:
    """infra/resources.bicep이 매트릭스로 만드는 할당과 같은 집합."""
    expected: set[Grant] = set()
    for worker, spec in grants.items():
        principal = principals[worker].lower()
        for container, access in spec["cosmos"].items():
            scope = f"{ids.cosmos}/dbs/{ids.database}/colls/{container}".lower()
            role = COSMOS_READER if access == "read" else COSMOS_CONTRIBUTOR
            expected.add(Grant(principal, scope, role, True))
        rbac = [(ids.storage, BLOB_READER if spec["blob"] == "reader" else BLOB_CONTRIBUTOR)]
        if spec["pseudonymKey"]:
            rbac.append((ids.pseudonym_key, KV_VALUE_READER))
        if spec["foundry"]:
            rbac += [(ids.foundry, FOUNDRY_USER), (ids.foundry, OPENAI_USER)]
        if spec["sandbox"]:
            rbac.append((ids.sandbox, SANDBOX_DATA_OWNER))
        expected.update(Grant(principal, scope, role, False) for scope, role in rbac)
    return expected


def _worker_principals(az: Runner, env: dict[str, str], ids: ResourceIds) -> dict[str, str]:
    env_name = env.get("AZURE_ENV_NAME", "").strip()
    if not env_name:
        raise OpsError("azd 환경에 AZURE_ENV_NAME이 없습니다.")
    principals = {}
    for worker, prefix in WORKER_IDENTITIES.items():
        name = f"{prefix}-{env_name}"
        principal = az(["az", "identity", "show", "-g", ids.resource_group, "-n", name,
                        "--query", "principalId", "-o", "tsv"]).strip().lower()
        # 빈 --assignee는 다른 주체의 할당까지 조회할 수 있습니다.
        if not _GUID.fullmatch(principal):
            raise OpsError(f"{name}의 principalId를 확인할 수 없습니다.")
        principals[worker] = principal
    return principals


def live_grants(az: Runner, principals: dict[str, str], ids: ResourceIds) -> list[Live]:
    """워커 ID의 라이브 할당 중 관리 대상만 돌려줍니다.

    삭제에 쓸 식별자가 비었거나 형식이 다르면, 아무것도 지우기 전에 실패합니다.
    """
    workers = {p.lower() for p in principals.values()}
    live: list[Live] = []
    for principal in sorted(workers):
        output = az(["az", "role", "assignment", "list", "--assignee", principal, "--all", "-o", "json"])
        for item in json.loads(output or "[]"):
            scope = item["scope"].lower()
            role = item["roleDefinitionId"].rsplit("/", 1)[-1].lower()
            if item["principalId"].lower() != principal or (scope, role) not in ids.managed:
                continue
            assignment_id = item.get("id") or ""
            if not _ASSIGNMENT_ID.fullmatch(assignment_id):
                raise OpsError(f"역할 할당 ID를 알 수 없습니다: {assignment_id!r}")
            live.append(Live(Grant(principal, scope, role, False), assignment_id))

    output = az(["az", "cosmosdb", "sql", "role", "assignment", "list",
                 "-a", ids.cosmos_account, "-g", ids.resource_group, "-o", "json"])
    for item in json.loads(output or "[]"):
        principal = item["principalId"].lower()
        if principal not in workers:
            continue
        name = item.get("name") or ""
        if not name:
            raise OpsError("Cosmos 역할 할당 이름을 알 수 없습니다.")
        role = item["roleDefinitionId"].rsplit("/", 1)[-1].lower()
        live.append(Live(Grant(principal, item["scope"].lower(), role, True), name))
    return live


def diff(expected: set[Grant], live: list[Live]) -> tuple[set[Grant], list[Live]]:
    """(missing, extra)"""
    return expected - {item.grant for item in live}, [item for item in live if item.grant not in expected]


@dataclass(frozen=True)
class _Snapshot:
    az: Runner
    ids: ResourceIds
    workers: dict[str, str]  # principalId → 매트릭스 역할
    missing: set[Grant]
    extra: list[Live]

    def line(self, label: str, grant: Grant) -> str:
        scope = "/".join(grant.scope.split("/")[-2:])
        return f"  {label} {self.workers[grant.principal_id]} {scope} {grant.role}"

    def missing_lines(self) -> list[str]:
        ordered = sorted(self.missing, key=lambda g: (self.workers[g.principal_id], g.scope, g.role))
        return [self.line("missing", grant) for grant in ordered]

    def refusal(self) -> str:
        """좁은 할당이 없는 채로 넓은 할당을 지우면 워커가 403이 됩니다."""
        return (f"필요한 할당 {len(self.missing)}건이 없어 아무것도 지우지 않았습니다. "
                "먼저 `azd provision`을 실행하세요.")


def _snapshot(runner: Runner) -> _Snapshot:
    env = get_env(runner)
    az = subscription_runner(runner, env)
    ids = ResourceIds.from_env(env)
    matrix = load_matrix()
    principals = _worker_principals(az, env, ids)
    missing, extra = diff(expected_grants(matrix, principals, ids), live_grants(az, principals, ids))
    return _Snapshot(az, ids, {p: worker for worker, p in principals.items()}, missing, extra)


def _delete(snapshot: _Snapshot) -> None:
    ids = snapshot.ids
    for done, item in enumerate(snapshot.extra):
        if item.grant.cosmos:
            args = ["az", "cosmosdb", "sql", "role", "assignment", "delete", "-a", ids.cosmos_account,
                    "-g", ids.resource_group, "--role-assignment-id", item.assignment_id, "--yes"]
        else:
            args = ["az", "role", "assignment", "delete", "--ids", item.assignment_id]
        try:
            snapshot.az(args)
        except OpsError as err:
            if not is_not_found(err):
                raise OpsError(f"{len(snapshot.extra)}건 중 {done}건을 지운 뒤 실패했습니다: {err}") from err


def status(runner: Runner) -> tuple[set[Grant], list[Live]]:
    snapshot = _snapshot(runner)
    return snapshot.missing, snapshot.extra


def prune(runner: Runner, *, apply: bool, force: bool = False) -> list[Live]:
    """남는 할당 목록을 돌려줍니다. apply=True면 지우되, 없는 할당이 있으면 force 없이는 거부합니다."""
    snapshot = _snapshot(runner)
    if apply:
        if snapshot.missing and not force:
            raise OpsError(snapshot.refusal())
        _delete(snapshot)
    return snapshot.extra


def run_status(runner: Runner, out) -> int:
    snapshot = _snapshot(runner)
    print(f"missing {len(snapshot.missing)}, extra {len(snapshot.extra)}", file=out)
    for line in snapshot.missing_lines():
        print(line, file=out)
    for item in snapshot.extra:
        print(snapshot.line("extra", item.grant), file=out)
    return 2 if snapshot.missing or snapshot.extra else 0


def run_prune(runner: Runner, out, *, apply: bool, force: bool = False) -> int:
    snapshot = _snapshot(runner)
    if apply and snapshot.missing and not force:
        print(snapshot.refusal(), file=out)
        for line in snapshot.missing_lines():
            print(line, file=out)
        return 2
    if apply:
        _delete(snapshot)
        print(f"지운 할당 {len(snapshot.extra)}건", file=out)
    else:
        print(f"지울 할당 {len(snapshot.extra)}건(--apply로 실행)", file=out)
    for item in snapshot.extra:
        print(snapshot.line("extra", item.grant), file=out)
    if snapshot.missing:
        print(f"필요한 할당 {len(snapshot.missing)}건이 없습니다. `azd provision`을 실행한 뒤 "
              "`python -m ops rbac workers status`로 확인하세요.", file=out)
        for line in snapshot.missing_lines():
            print(line, file=out)
        return 2
    return 0
