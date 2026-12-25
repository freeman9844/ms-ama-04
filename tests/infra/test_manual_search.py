"""정책 해설 검색 IaC: 임베딩 배포, AI Search RBAC, 콘솔·job-rules 환경 변수, 콘솔 이미지, SDK 고정."""
import json
import re

import pytest

from tests.infra.test_console import INFRA, _compile, _resources

ROOT = INFRA.parent
SEARCH = "Microsoft.Search/searchServices"
ACCOUNT = "Microsoft.CognitiveServices/accounts"
CA = "Microsoft.App/containerApps"
JOB = "Microsoft.App/jobs"
ROLE_INDEX_READER = "1407120a-92aa-4202-b7e9-c0e197c71c8f"
ROLE_INDEX_CONTRIBUTOR = "8ebe5a00-799e-43f5-93ac-243d3dce84a7"
ROLE_SERVICE_CONTRIBUTOR = "7ca78c08-252a-4471-8644-bb5ff32d4ba0"
ROLE_OPENAI_USER = "5e0bd9bd-7b93-4f28-af87-19fc36ad61bd"
EMBEDDING = "text-embedding-3-small"


def _module(name: str) -> dict:
    [m] = [m for m in _resources(_compile(INFRA / "resources.bicep")) if m.get("name") == name]
    return m


def _env(resource: dict) -> dict[str, str]:
    container = resource["properties"]["template"]["containers"][0]
    return {e["name"]: e.get("value") for e in container.get("env", [])}


def test_search_roles_are_least_privilege(closed):
    # 색인 읽기는 콘솔, 인덱스 생성·쓰기는 게시 Job(id-rules)만. 프로젝트 MI의 역할은 roles-pre가 따로 줍니다.
    pattern = r"outputs\.(\w+)PrincipalId\.value.{0,80}?role'\)\.(\w+)"
    grants = re.findall(pattern, json.dumps(_module("search")["properties"]["parameters"]))
    assert sorted(grants) == [("console", "searchIndexReader"), ("rules", "searchIndexContributor"),
                              ("rules", "searchServiceContributor")]
    assert {ROLE_INDEX_READER, ROLE_INDEX_CONTRIBUTOR, ROLE_SERVICE_CONTRIBUTOR} <= closed.roles_on("srch-")


def test_embedding_deployment(closed):
    [dep] = [d for d in closed.of_type(f"{ACCOUNT}/deployments") if d["name"].endswith(f"/{EMBEDDING}")]
    assert dep["properties"]["model"] == {"format": "OpenAI", "name": EMBEDDING, "version": "1"}
    assert dep["sku"]["name"] == "GlobalStandard"


def test_embedding_not_in_smoke_or_gateway(closed):
    smoke = json.loads(_env(closed.one(JOB, "job-smoke"))["SMOKE_CONFIG"])
    assert EMBEDDING not in smoke["chat_models"]
    conns = [c for c in closed.of_type(f"{ACCOUNT}/projects/connections")
             if c["properties"].get("category") == "ApiManagement"]
    assert conns
    for conn in conns:
        models = conn["properties"]["metadata"]["models"]
        models = models.removeprefix("[") if models.startswith("[[") else models
        assert EMBEDDING not in {m["name"] for m in json.loads(models)}


def test_manual_env_only_on_console_and_rules_job(closed):
    search = closed.one(SEARCH, "srch-")["name"]
    account = closed.one(ACCOUNT, "ais-")["name"]
    rules = closed.one("Microsoft.Storage/storageAccounts", "strul")["name"]
    # closed는 RULES_STORE_ENABLED=false다. 해설 manifest 주소는 규칙 저장소 전환과 관계없이 들어가야 한다.
    expected = {
        "MANUAL_SEARCH_ENDPOINT": f"https://{search}.search.windows.net",
        "MANUAL_INDEX": "policy-manual",
        "MANUAL_MANIFEST_CONTAINER_URL": f"https://{rules}.blob.core.windows.net/rulesets",
        "EMBEDDING_DEPLOYMENT": EMBEDDING,
        "EMBEDDING_ENDPOINT": f"https://{account}.openai.azure.com",
    }
    consumers = []
    for resource in closed.of_type(CA) + closed.of_type(JOB):
        env = {k: v for k, v in _env(resource).items() if k.startswith(("MANUAL_", "EMBEDDING_"))}
        if env:
            assert env == expected, resource["name"]
            consumers.append(resource["name"])
    assert sorted(consumers) == ["ca-console", "job-rules"]


def test_rules_identity_can_call_embeddings(closed):
    params = json.dumps(_module("foundry-account")["properties"]["parameters"])
    assert re.search(r"outputs\.rulesPrincipalId\.value.{0,80}?role'\)\.openAiUser", params)
    assert ROLE_OPENAI_USER in closed.roles_on("ais-")


def test_search_stays_private_keyless_no_semantic(closed):
    props = closed.one(SEARCH, "srch-")["properties"]
    assert props["publicNetworkAccess"] == "disabled" and props["disableLocalAuth"] is True
    assert props["semanticSearch"] == "disabled"


def test_console_image_bundles_manual():
    text = (ROOT / "src" / "console" / "Dockerfile").read_text(encoding="utf-8")
    assert "src/policy/manual.py" in text and "src/policy/manuals" in text


@pytest.mark.parametrize("name", ["requirements-console.txt", "requirements-eval.txt"])
def test_search_sdk_pinned(name):
    assert re.search(r"^azure-search-documents==\d", (ROOT / name).read_text(encoding="utf-8"), re.M)
