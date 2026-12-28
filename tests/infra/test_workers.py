"""Service Bus 워커 런타임 IaC: 큐, 역할별 워커 앱(KEDA), job-wake, Sandbox Group, DLQ 경보, 드레인(R16)·펜스(R22)."""
import json
import re
from collections import Counter

import pytest

from runtime.worker import ROLES
from tests.infra.test_console import INFRA, WORKER_IDENTITIES, _compile, _deployment, _fold_workers, _resources

GRANTS = json.loads((INFRA / "worker-data-grants.json").read_text(encoding="utf-8"))
CA = "Microsoft.App/containerApps"
JOB = "Microsoft.App/jobs"
SB = "Microsoft.ServiceBus/namespaces"
SANDBOX = "Microsoft.App/sandboxGroups"
COSMOS_RA = "Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments"
COSMOS_READER = "00000000-0000-0000-0000-000000000001"
COSMOS_CONTRIBUTOR = "00000000-0000-0000-0000-000000000002"
ROLE_SANDBOX_DATA_OWNER = "c24cf47c-5077-412d-a19c-45202126392c"
ROLE_BLOB_CONTRIBUTOR = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
ROLE_BLOB_READER = "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1"
RUNTIME_IMAGE = "acramatest.azurecr.io/runtime:v1"
RUNTIME_COMMAND = ["/opt/venv/bin/python", "-m", "runtime"]

# (앱, 역할 인수, messageCount, maxReplicas, cpu, memory, 원천)
WORKERS = [
    ("wk-journey", "journey", 20, 10, 0.5, "1Gi", [("journey", None)]),
    ("wk-agent-assemble", "agent-assemble", 2, 10, 1, "2Gi", [("agent-assemble", None)]),
    # 복제본당 동시 2건 × 4 = 8건: Durable 동시성과 같고 APIM TPM 한도 안이다(R21).
    ("wk-agent-assess", "agent-assess", 2, 4, 1, "2Gi", [("agent-assess", None)]),
    ("wk-consent", "consent", 10, 3, 0.5, "1Gi", [("consent", None)]),
    ("wk-monitoring", "monitoring", 5, 5, 1, "2Gi", [
        ("grievances", None), ("grievance-decisions", None), ("monitoring-replay", None),
        ("restructure-decisions", None), ("pretranslate", None),
        ("flow.updated", "early-warning"), ("repayment.updated", "collections"),
    ]),
]
# 앱 → 실행 ID(판정: 워커 역할마다 ID를 나눠 Service Bus 권한을 역할이 쓰는 엔터티로 좁힌다)
WORKER_IDENTITY = {"wk-journey": "id-wk-journey-amatest", "wk-agent-assemble": "id-wk-assemble-amatest",
                   "wk-agent-assess": "id-wk-assess-amatest", "wk-consent": "id-wk-consent-amatest",
                   "wk-monitoring": "id-wk-monitoring-amatest"}
QUEUES = {"journey": True, "agent-assemble": False, "agent-assess": False, "consent": True, "grievances": False,
          "grievance-decisions": False, "monitoring-replay": False, "restructure-decisions": False,
          "pretranslate": False}


@pytest.fixture(scope="module")
def draining(expand_azd):
    """azd 환경: pause 1단계(SERVICEBUS_DRAINING=true) + 런타임 이미지 배포됨 + 경보 이메일."""
    return expand_azd({"AZURE_ENV_NAME": "amatest", "OPERATOR_IP": "closed", "SERVICEBUS_ENABLED": "true",
                       "SERVICEBUS_DRAINING": "true", "SERVICE_RUNTIME_IMAGE_NAME": RUNTIME_IMAGE,
                       "OPS_ALERT_EMAIL": "ops@example.com"})


@pytest.fixture(scope="module")
def fenced(expand_azd):
    """azd 환경: pause 펜스(SERVICEBUS_FENCED=true, 판정 R22). 드레인 확인을 마친 뒤 job-wake만 버스를 끈다."""
    return expand_azd({"AZURE_ENV_NAME": "amatest", "OPERATOR_IP": "closed", "SERVICEBUS_ENABLED": "true",
                       "SERVICEBUS_DRAINING": "true", "SERVICEBUS_FENCED": "true",
                       "SERVICE_RUNTIME_IMAGE_NAME": RUNTIME_IMAGE})


def _container(app: dict) -> dict:
    [container] = app["properties"]["template"]["containers"]
    return container


def _env(resource: dict) -> dict:
    return {e["name"]: e.get("value") for e in _container(resource)["env"]}


def _identity_id(exp, name: str) -> str:
    return next(i["id"] for i in exp.of_type("Microsoft.ManagedIdentity/userAssignedIdentities") if i["name"] == name)


@pytest.mark.parametrize(("name", "role", "count", "max_replicas", "cpu", "memory", "sources"), WORKERS)
def test_worker_apps_scale_from_zero_with_identity_rule(draining, name, role, count, max_replicas, cpu, memory,
                                                        sources):
    app = draining.one(CA, name)
    props = app["properties"]
    assert props["environmentId"].endswith("/managedEnvironments/cae-int-amatest")
    assert props["workloadProfileName"] == "Consumption"
    assert not props["configuration"].get("ingress")  # 큐 소비자라 인그레스가 없다.
    worker, keda = _identity_id(draining, WORKER_IDENTITY[name]), _identity_id(draining, "id-keda-amatest")
    assert set(app["identity"]["userAssignedIdentities"]) == {worker, keda}
    # KEDA 전용 ID(Data Owner)는 스케일 규칙만 쓰고 컨테이너에는 토큰을 주지 않는다.
    assert props["configuration"]["identitySettings"] == [{"identity": keda, "lifecycle": "None"}]
    [registry] = props["configuration"]["registries"]
    assert re.fullmatch(r"acr[0-9a-z]{13}\.azurecr\.io", registry["server"]) and registry["identity"] == worker
    template = props["template"]
    assert template["terminationGracePeriodSeconds"] == 300
    container = _container(app)
    assert container["image"] == RUNTIME_IMAGE
    assert (container["command"], container["args"]) == (RUNTIME_COMMAND, [role])
    assert container["resources"] == {"cpu": cpu, "memory": memory}
    scale = template["scale"]
    assert (scale["minReplicas"], scale["maxReplicas"]) == (0, max_replicas)
    found = []
    for rule in scale["rules"]:
        custom = rule["custom"]
        assert custom["type"] == "azure-servicebus" and custom["identity"] == keda
        meta = custom["metadata"]
        assert re.fullmatch(r"sb-[0-9a-z]{13}", meta["namespace"]) and meta["messageCount"] == str(count)
        found.append((meta.get("queueName") or meta["topicName"], meta.get("subscriptionName")))
    assert found == sources
    env = _env(app)
    # 드레인 중에도 워커는 남은 메시지를 처리하므로 버스를 유지한다(R16).
    assert env["SERVICEBUS_ENABLED"] == "true" and env["SERVICEBUS_FQDN"].endswith(".servicebus.windows.net")
    assert env["OTEL_SERVICE_NAME"] == name and env["ANALYST_CODE_RUNTIME"] == "foundry"
    assert (env["SANDBOX_GROUP"], env["SANDBOX_REGION"]) == ("sbx-amatest", "koreacentral")
    assert {"AZURE_CLIENT_ID", "AZURE_SUBSCRIPTION_ID", "AZURE_RESOURCE_GROUP", "COSMOS_ENDPOINT", "COSMOS_DATABASE",
            "KEYVAULT_URI", "AI_PROJECT_ENDPOINT", "ANALYST_MODEL", "POLICY_URL", "MOCKAPI_URL",
            "APPLICATIONINSIGHTS_CONNECTION_STRING"} <= env.keys()
    # Functions·스토리지 큐 전용 설정은 넘기지 않는다.
    assert not [k for k in env if k == "QUEUE_ENDPOINT" or "__" in k]


def test_worker_apps_have_no_scale_rule_when_bus_paused(variant, closed):
    for name, *_ in WORKERS:
        paused = variant.one(CA, name)
        assert not paused["properties"]["template"]["scale"].get("rules"), name
        assert _env(paused)["SERVICEBUS_ENABLED"] == "false" and _env(paused)["SERVICEBUS_FQDN"] == ""
        # 이미지 배포 전(자리표시)에는 메시지가 쌓여도 소비자가 없으므로 깨우지 않는다.
        placeholder = closed.one(CA, name)
        assert not placeholder["properties"]["template"]["scale"].get("rules"), name
        assert _container(placeholder)["image"] == "mcr.microsoft.com/azurelinux/base/python:3.12"
        assert placeholder["properties"]["configuration"]["registries"] == []


def test_queues_have_duplicate_detection_and_sessions(closed, variant):
    queues = {q["name"].split("/")[-1]: q["properties"] for q in closed.of_type(f"{SB}/queues")}
    assert {name: props["requiresSession"] for name, props in queues.items()} == QUEUES
    for props in queues.values():
        assert props["lockDuration"] == "PT5M" and props["maxDeliveryCount"] == 10
        assert props["requiresDuplicateDetection"] is True
        assert props["duplicateDetectionHistoryTimeWindow"] == "PT1H"
        assert props["deadLetteringOnMessageExpiration"] is True
    # 분석 결과(step_done)·자료 묶음은 Premium 기본 1MB를 넘을 수 있다.
    for name in ("journey", "agent-assemble", "agent-assess"):
        assert queues[name]["maxMessageSizeInKilobytes"] == 4096
    assert variant.of_type(f"{SB}/queues") == []


def test_dead_letter_alert_on_namespace(closed, variant, draining):
    alert = closed.one("Microsoft.Insights/metricAlerts", "alert-sb-deadletter")
    props = alert["properties"]
    assert alert["location"] == "global"
    assert re.search(r"/namespaces/sb-[0-9a-z]{13}$", props["scopes"][0])
    assert (props["windowSize"], props["evaluationFrequency"], props["enabled"]) == ("PT5M", "PT1M", True)
    [criterion] = props["criteria"]["allOf"]
    assert props["criteria"]["odata.type"] == "Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria"
    assert (criterion["metricName"], criterion["timeAggregation"]) == ("DeadletteredMessages", "Maximum")
    assert (criterion["operator"], criterion["threshold"]) == ("GreaterThan", 0)
    assert props["actions"] == []  # 경보 이메일이 없으면 포털 경보만
    [action] = draining.one("Microsoft.Insights/metricAlerts", "alert-sb-deadletter")["properties"]["actions"]
    assert action["actionGroupId"].endswith("/actionGroups/ag-ops")
    assert not [a for a in variant.of_type("Microsoft.Insights/metricAlerts") if a["name"] == "alert-sb-deadletter"]


def test_wake_job_runs_every_minute(draining, variant):
    job = draining.one(JOB, "job-wake")
    props = job["properties"]
    config = props["configuration"]
    assert config["triggerType"] == "Schedule"
    assert config["scheduleTriggerConfig"] == {"cronExpression": "* * * * *", "parallelism": 1,
                                               "replicaCompletionCount": 1}
    assert (config["replicaTimeout"], config["replicaRetryLimit"]) == (300, 0)
    assert list(job["identity"]["userAssignedIdentities"]) == [_identity_id(draining, "id-wake-amatest")]
    container = _container(job)
    # ops는 ARM jobs/<job>/start로 args만 바꿔(outbox-pending) 1회 실행한다.
    assert (container["name"], container["image"]) == ("wake", RUNTIME_IMAGE)
    assert (container["command"], container["args"]) == (RUNTIME_COMMAND, ["wake"])
    assert _env(job)["SERVICEBUS_ENABLED"] == "true"
    # 버스가 꺼져도(pause) 동의 타이머·명령은 직접 처리하므로 Job은 남는다.
    assert _env(variant.one(JOB, "job-wake"))["SERVICEBUS_ENABLED"] == "false"


def test_draining_blocks_producers_but_keeps_namespace(draining, closed):
    params = draining.root_parameters()
    assert (params["serviceBusEnabled"], params["serviceBusDraining"]) == (True, True)
    assert params["runtimeImage"] == RUNTIME_IMAGE
    assert draining.of_type(SB) and draining.of_type(f"{SB}/queues")
    producers = [(CA, "ca-console"), (JOB, "job-ops")]
    for kind, name in producers:
        env = _env(draining.one(kind, name))
        assert (env["SERVICEBUS_ENABLED"], env["SERVICEBUS_FQDN"]) == ("false", ""), name
        env = _env(closed.one(kind, name))
        assert env["SERVICEBUS_ENABLED"] == "true", name
        assert env["SERVICEBUS_FQDN"].endswith(".servicebus.windows.net"), name
    smoke = json.loads(_env(draining.one(JOB, "job-smoke"))["SMOKE_CONFIG"])
    assert smoke["servicebus_host"] == ""


def test_fence_turns_off_wake_bus_only(fenced, draining):
    # 판정 R22: 펜스 뒤 job-wake는 버스 없이 돌아 철회·동의 타이머를 신청 outbox(Cosmos)에만 남긴다.
    params = fenced.root_parameters()
    assert (params["serviceBusEnabled"], params["serviceBusDraining"], params["serviceBusFenced"]) == (True, True, True)
    assert draining.root_parameters()["serviceBusFenced"] is False
    wake = _env(fenced.one(JOB, "job-wake"))
    assert (wake["SERVICEBUS_ENABLED"], wake["SERVICEBUS_FQDN"]) == ("false", "")
    assert wake["OTEL_SERVICE_NAME"] == "job-wake" and wake["COSMOS_DATABASE"]
    assert len(fenced.one(JOB, "job-wake")["properties"]["template"]["containers"][0]["env"]) == len(wake)
    assert _env(draining.one(JOB, "job-wake"))["SERVICEBUS_ENABLED"] == "true"
    # 네임스페이스는 남고, 워커는 남은 메시지를 계속 처리하며(R16), 생산자는 계속 막힌다.
    assert fenced.of_type(SB) and fenced.of_type(f"{SB}/queues")
    for name, *_ in WORKERS:
        env = _env(fenced.one(CA, name))
        assert env["SERVICEBUS_ENABLED"] == "true" and env["SERVICEBUS_FQDN"].endswith(".servicebus.windows.net")
        assert fenced.one(CA, name)["properties"]["template"]["scale"]["rules"], name
    for kind, name in [(CA, "ca-console"), (JOB, "job-ops")]:
        assert _env(fenced.one(kind, name))["SERVICEBUS_ENABLED"] == "false", name


def test_console_can_write_only_consent_commands(closed):
    containers = {c["name"].split("/")[-1] for c in
                  closed.of_type("Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers")}
    assert "consent_commands" in containers
    # 펼친 템플릿은 principalId가 모두 같은 자리표시라 콘솔 할당만 가리려면 컴파일 결과를 봅니다.
    [cosmos] = [m for m in _resources(_compile(INFRA / "resources.bicep")) if m.get("name") == "cosmos"]
    text = json.dumps(cosmos["properties"]["parameters"]["sqlRoleAssignments"])
    grants = set(re.findall(r"consolePrincipalId\.value.{0,80}?roleDefinitionGuid', '([0-9a-f-]+)', 'scope', '([^']+)'",
                            text))
    assert grants == {(COSMOS_READER, "database"), (COSMOS_CONTRIBUTOR, "container:consent_commands")}


def test_sandbox_group_unlinked_with_data_owner_role(closed):
    group = closed.one(SANDBOX, "sbx-")
    assert group["name"] == "sbx-amatest"
    # 환경 연결은 Express 환경만 받고(cae-int는 Consumption) 한 번 묶으면 풀 수 없어 묶지 않는다.
    assert "environmentId" not in group.get("properties", {})
    assert "identity" not in group
    assert closed.roles_on("sbx-") == {ROLE_SANDBOX_DATA_OWNER}  # 주체(워커·평가)는 아래 컴파일 검사가 본다.
    env = _env(closed.one(JOB, "job-eval"))
    assert (env["ANALYST_CODE_RUNTIME"], env["SANDBOX_GROUP"]) == ("foundry", "sbx-amatest")
    assert {"AZURE_SUBSCRIPTION_ID", "AZURE_RESOURCE_GROUP"} <= env.keys()


def _module_params() -> dict[str, str]:
    return {m.get("name"): json.dumps(m.get("properties", {}).get("parameters", {}))
            for m in _resources(_compile(INFRA / "resources.bicep"))}


def test_sandbox_grants_are_limited_to_matrix_roles_and_eval():
    granted = {name: text for name, text in _module_params().items() if "role').sandboxDataOwner" in text}
    assert list(granted) == ["sandbox-group"]
    text = granted["sandbox-group"]
    assert ".value.sandbox" in text
    who = re.findall(r"(\w+)PrincipalId\.value.{0,80}?role'\)\.sandboxDataOwner", text)
    assert [w for w in who if w not in WORKER_IDENTITIES] == ["eval"]


def test_worker_data_grants_cover_runtime_roles():
    assert set(GRANTS) == set(ROLES)
    for role, g in GRANTS.items():
        assert set(g) == {"cosmos", "blob", "pseudonymKey", "foundry", "sandbox", "gateway"}, role
        assert set(g["cosmos"].values()) <= {"read", "write"} and g["blob"] in {"reader", "contributor"}, role


def test_only_journey_calls_decision_api():
    # DecisionClient는 activities.underwrite → _semantic(journey 인라인 단계)만 씁니다.
    assert [r for r, g in GRANTS.items() if g["gateway"]] == ["journey"]


def test_llm_free_assemble_role_gets_no_model_or_key():
    a = GRANTS["agent-assemble"]
    assert (a["pseudonymKey"], a["foundry"], a["sandbox"], a["gateway"]) == (False, False, False, False)
    # classifications는 underwrite만 쓰고, deletion_proofs는 동의 종료 뒤 원본 삭제 복구가 씁니다.
    assert set(a["cosmos"]) == {"applications", "consents", "deletion_proofs"}


def test_worker_cosmos_grants_are_container_scoped(closed):
    scopes = {a["properties"]["scope"].rsplit("/", 1)[-1] for a in closed.of_type(COSMOS_RA)
              if "/colls/" in a["properties"]["scope"]}
    assert scopes == {c for g in GRANTS.values() for c in g["cosmos"]} | {"consent_commands"}


def test_cosmos_grants_skip_when_hash_matches():
    # 건당 약 25초 × 37건이라 목록이 직전 성공 provision과 같으면 다시 쓰지 않는다.
    template = _compile(INFRA / "modules" / "cosmos.bicep")
    [ra] = [r for r in _resources(template) if r["type"] == COSMOS_RA]
    assert "parameters('appliedGrantsHash')" in ra["condition"]
    assert "uniqueString(string(parameters('sqlRoleAssignments')))" in json.dumps(template)
    assert "grantsHash" in template["outputs"]


def test_cosmos_grants_hash_exposed_to_azd():
    assert "COSMOS_GRANTS_HASH" in _compile(INFRA / "main.bicep")["outputs"]
    param = (INFRA / "main.bicepparam").read_text(encoding="utf-8")
    assert "param appliedCosmosGrantsHash = readEnvironmentVariable('COSMOS_GRANTS_HASH', '')" in param


def test_cosmos_grants_deploy_when_hash_differs(expand_azd):
    # 펼친 결과는 같은 자리표시 principalId로 합쳐지므로 개수 대신 전달값과 존재를 본다.
    stale = expand_azd({"AZURE_ENV_NAME": "amatest", "OPERATOR_IP": "closed", "COSMOS_GRANTS_HASH": "stale"})
    assert _deployment(stale, "cosmos")["appliedGrantsHash"] == "stale"
    assert stale.of_type(COSMOS_RA)


def test_worker_role_counts_follow_matrix(closed):
    # 펼친 리소스는 같은 자리표시 principalId로 합쳐지므로 모듈 매개변수의 개수를 봅니다.
    def holders(field: str) -> int:
        return sum(g[field] for g in GRANTS.values())

    assert len(_deployment(closed, "apim")["allowedAppIds"]) == holders("gateway") + 1  # eval
    assert len(_deployment(closed, "sandbox-group")["roleAssignments"]) == holders("sandbox") + 1  # eval
    assert len(_deployment(closed, "keyvault")["secretRoleAssignments"]) == holders("pseudonymKey") + 1  # console
    # foundryUser·openAiUser 한 쌍씩 + smoke·eval·console·operator 각 2 + rules 1
    assert len(_deployment(closed, "foundry-account")["roleAssignments"]) == 2 * holders("foundry") + 9
    cosmos = Counter((a["scope"], a["roleDefinitionGuid"])
                     for a in _deployment(closed, "cosmos")["sqlRoleAssignments"]
                     if a["scope"].startswith("container:"))
    expected = Counter((f"container:{name}", COSMOS_READER if access == "read" else COSMOS_CONTRIBUTOR)
                       for g in GRANTS.values() for name, access in g["cosmos"].items())
    expected["container:consent_commands", COSMOS_CONTRIBUTOR] += 1  # console
    assert cosmos == expected
    blob = Counter(a["roleId"] for a in _deployment(closed, "storage-data")["roleAssignments"])
    readers = sum(g["blob"] == "reader" for g in GRANTS.values())
    assert blob[ROLE_BLOB_READER] == readers + 2  # smoke·console
    assert blob[ROLE_BLOB_CONTRIBUTOR] == len(GRANTS) - readers + 2  # apps·operator


@pytest.mark.parametrize(("module", "field"), [
    ("cosmos", "cosmos"), ("storage-data", "blob"), ("keyvault", "pseudonymKey"),
    ("foundry-account", "foundry"), ("sandbox-group", "sandbox"), ("apim", "gateway")])
def test_worker_data_modules_no_longer_map_all_workers(module, field):
    params = _module_params()[module]
    assert "variables('workerDataGrants')" in params and f".value.{field}" in params
    assert _fold_workers(params) == params


@pytest.mark.parametrize(("module", "role"), [("monitoring", "metricsPublisher"), ("acr", "acrPull")])
def test_worker_telemetry_and_pull_grants_stay_uniform(module, role):
    assert f"outputs.workersPrincipalId.value, 'roleId', variables('role').{role}" in _fold_workers(
        _module_params()[module])


def _bus_grants() -> list[dict]:
    return _compile(INFRA / "resources.bicep")["variables"]["workerBusGrants"]


def test_worker_bus_receive_grants_match_runtime_sources():
    grants = _bus_grants()
    assert {g["role"] for g in grants} == set(ROLES)
    for role, sources in ROLES.items():
        received = [(g.get("queue") or g["topic"], g.get("subscription")) for g in grants
                    if g["role"] == role and g["right"] == "receive"]
        assert received == [(s.entity, s.subscription) for s in sources], role
    # 받기는 큐·구독만, 보내기는 큐·토픽만 대상으로 합니다.
    for g in grants:
        assert g["right"] in {"receive", "send"} and ("queue" in g) != ("topic" in g), g
        assert ("subscription" in g) == (g["right"] == "receive" and "topic" in g), g
    assert len({json.dumps(g, sort_keys=True) for g in grants}) == len(grants)


def test_worker_bus_send_grants_follow_code_paths():
    sends = {}
    for g in _bus_grants():
        if g["right"] == "send":
            sends.setdefault(g["role"], set()).add(g.get("queue") or g["topic"])
    # pretranslate는 번역 대상 문서를 쓰는 모든 역할(PublishingStore)이 보냅니다.
    assert all("pretranslate" in s for s in sends.values())
    assert sends["agent-assemble"] == sends["agent-assess"] == {"journey", "pretranslate"}
    assert sends["monitoring"] == {"consent", "pretranslate", "grievance", "alert.raised", "flow.updated",
                                   "repayment.updated"}
    # 신청 outbox를 비우는 역할(여정·철회·job-wake)은 outbox의 모든 대상 큐에 보냅니다.
    outbox = {"journey", "agent-assemble", "agent-assess", "consent", "pretranslate", "consent.events"}
    assert sends["journey"] == sends["consent"] == outbox
    # job-wake는 멈춘 사후 재생을 감지만 하고 monitoring 워커에 recover 명령을 보냅니다. loans는 읽기만 합니다.
    assert sends["wake"] == outbox | {"monitoring-replay"}
    assert GRANTS["wake"]["cosmos"]["loans"] == "read"


def test_worker_identities_have_no_namespace_bus_role():
    [sb] = [m for m in _resources(_compile(INFRA / "resources.bicep")) if m.get("name") == "servicebus"]
    params = sb["properties"]["parameters"]
    namespace = json.dumps(params["roleAssignments"])
    assert "outputs.apps" in namespace and not [w for w in ("wk", "wake") if f"outputs.{w}" in namespace]
    entity = json.dumps(params["entityRoleAssignments"])
    assert "variables('workerBusGrants')" in entity and "role').sbReceiver" in entity and "role').sbSender" in entity


def test_entity_scoped_bus_role_assignments(closed, variant):
    scoped = {(r["scope"].split("/namespaces/", 1)[1].split("/", 1)[1],
               r["properties"]["roleDefinitionId"].rsplit("/", 1)[-1])
              for r in closed.of_type("Microsoft.Authorization/roleAssignments")
              if "/namespaces/" in r.get("scope", "") and r["scope"].count("/") > 8}
    receiver, sender = "4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0", "69a216fc-b8fb-44d8-bc22-1f3c2cd27a39"
    assert ("queues/agent-assess", receiver) in scoped and ("queues/agent-assess", sender) in scoped
    assert ("topics/flow.updated/subscriptions/early-warning", receiver) in scoped
    assert ("topics/consent.events", sender) in scoped
    assert not [s for s in scoped if s[0].startswith("topics/") and s[1] == receiver and "/subscriptions/" not in s[0]]
    # 버스를 끄면 엔터티도 권한도 없습니다.
    assert not [r for r in variant.of_type("Microsoft.Authorization/roleAssignments")
                if "/queues/" in r.get("scope", "") or "/topics/" in r.get("scope", "")]


def test_sandbox_disk_id_reaches_workers_only_when_set(expand_azd, closed):
    assert "SANDBOX_DISK_ID" not in _env(closed.one(CA, "wk-agent-assess"))
    disk = "/subscriptions/s/resourceGroups/rg/providers/Microsoft.App/sandboxDisks/py312"
    exp = expand_azd({"AZURE_ENV_NAME": "amatest", "OPERATOR_IP": "closed", "SANDBOX_DISK_ID": disk})
    assert _env(exp.one(CA, "wk-agent-assess"))["SANDBOX_DISK_ID"] == disk
    assert _env(exp.one(JOB, "job-eval"))["SANDBOX_DISK_ID"] == disk


@pytest.mark.parametrize("output", ["WK_JOURNEY_APP_NAME", "WK_ASSEMBLE_APP_NAME", "WK_ASSESS_APP_NAME",
                                    "WK_CONSENT_APP_NAME", "WK_MONITORING_APP_NAME", "WAKE_JOB_NAME",
                                    "SANDBOX_GROUP_NAME", "LOG_ANALYTICS_CUSTOMER_ID"])
def test_runtime_outputs_exposed_to_azd(output):
    # ops deploy runtime·pause는 azd env에서 앱·Job 이름을 읽는다.
    assert output in _compile(INFRA / "main.bicep")["outputs"]
