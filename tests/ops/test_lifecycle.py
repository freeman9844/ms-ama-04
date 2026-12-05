import pytest

from ops.azcli import OpsError
from ops.lifecycle import pause, resume, teardown

ENV = {
    "AZURE_SUBSCRIPTION_ID": "sub-azd",
    "AZURE_RESOURCE_GROUP": "rg-amalend",
    "AZURE_LOCATION": "koreacentral",
    "AI_ACCOUNT_NAME": "ais-x",
    "AI_PROJECT_NAME": "proj-lending",
    "FOUNDRY_PROJECT_CAPHOST": "caphost-lending",
    "KEYVAULT_NAME": "kvx",
    "SERVICEBUS_NAME": "sb-x",
    "DEPLOY_CAPHOST": "false",
}
NOT_FOUND = OpsError("(ResourceNotFound) The resource was not found")


def test_pause_deletes_endpoint_then_namespace_then_provisions(fake_runner):
    runner = fake_runner(ENV).on("az", "servicebus", "namespace", "list", results=['["sb-x"]'])
    assert pause(runner) is True
    assert runner.env["SERVICEBUS_ENABLED"] == "false"
    pe = runner.index("az", "network", "private-endpoint", "delete")
    assert runner.calls[pe][runner.calls[pe].index("-n") + 1] == "pe-sb-x-namespace"
    assert pe < runner.index("az", "servicebus", "namespace", "delete") < runner.index("azd", "provision")


def test_pause_is_idempotent_when_already_deleted(fake_runner):
    runner = fake_runner(ENV).on("az", "servicebus", "namespace", "list", results=["[]"])
    assert pause(runner) is False
    assert runner.commands("az", "servicebus", "namespace", "delete") == []
    assert len(runner.commands("azd", "provision")) == 1


def test_resume_enables_service_bus_and_provisions(fake_runner):
    runner = fake_runner({**ENV, "SERVICEBUS_ENABLED": "false"})
    resume(runner)
    assert runner.env["SERVICEBUS_ENABLED"] == "true"
    assert len(runner.commands("azd", "provision")) == 1


def test_teardown_requires_matching_confirmation(fake_runner):
    runner = fake_runner(ENV)
    with pytest.raises(OpsError, match="rg-amalend"):
        teardown(runner, "rg-other")
    assert runner.commands("az", "group", "delete") == []


def test_teardown_order_and_group_retry(fake_runner):
    # Review Focus #4: caphost → 계정 → purge 후 RG 삭제. 서브넷 점유로 실패하면 기다렸다 재시도합니다.
    in_use = OpsError("InUseSubnetCannotBeDeleted: Subnet snet-agents is in use")
    runner = (fake_runner(ENV)
              .on("az", "account", "show", results=["sub-1\n"])
              .on("az", "rest", "--method", "get", results=[NOT_FOUND])
              .on("az", "group", "delete", results=[in_use, in_use, ""]))
    sleeps = []
    teardown(runner, "rg-amalend", sleep=sleeps.append)

    project_caphost = runner.index("az", "rest", "--method", "delete")
    account_caphost = runner.index("az", "rest", "--method", "delete", start=project_caphost + 1)
    assert "/projects/proj-lending/capabilityHosts/caphost-lending" in runner.calls[project_caphost][-1]
    assert "/capabilityHosts/ais-x@aml_aiagentservice" in runner.calls[account_caphost][-1]
    order = [
        account_caphost,
        runner.index("az", "cognitiveservices", "account", "delete"),
        runner.index("az", "cognitiveservices", "account", "purge"),
        runner.index("az", "group", "delete"),
        runner.index("az", "keyvault", "purge"),
    ]
    assert order == sorted(order)
    assert len(runner.commands("az", "group", "delete")) == 3
    assert sleeps.count(300) == 2
    assert runner.env["DEPLOY_CAPHOST"] == "true"


def test_teardown_removes_sre_group_before_main_resources(fake_runner):
    runner = (fake_runner({**ENV, "AZURE_ENV_NAME": "amalend"})
              .on("az", "group", "exists", results=["true\n"])
              .on("az", "rest", "--method", "get", results=[NOT_FOUND]))
    teardown(runner, "rg-amalend", sleep=lambda s: None)

    groups = [c[c.index("-n") + 1] for c in runner.commands("az", "group", "delete")]
    assert groups == ["rg-amalend-sre", "rg-amalend"]
    assert runner.index("az", "group", "delete") < runner.index("az", "cognitiveservices", "account", "delete")


def test_teardown_skips_sre_when_group_absent(fake_runner):
    runner = (fake_runner({**ENV, "AZURE_ENV_NAME": "amalend"})
              .on("az", "group", "exists", results=["false\n"])
              .on("az", "rest", "--method", "get", results=[NOT_FOUND]))
    teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert [c[c.index("-n") + 1] for c in runner.commands("az", "group", "delete")] == ["rg-amalend"]


def test_teardown_tolerates_already_deleted_resources(fake_runner):
    runner = (fake_runner(ENV)
              .on("az", "account", "show", results=["sub-1\n"])
              .on("az", "rest", results=[NOT_FOUND])
              .on("az", "cognitiveservices", results=[NOT_FOUND])
              .on("az", "group", "delete", results=[OpsError("(ResourceGroupNotFound) missing")])
              .on("az", "keyvault", "purge", results=[NOT_FOUND]))
    teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert len(runner.commands("az", "group", "delete")) == 1
    assert runner.env["DEPLOY_CAPHOST"] == "true"


def test_teardown_does_not_treat_wrong_subscription_as_deleted(fake_runner):
    # SubscriptionNotFound는 "이미 삭제됨"이 아니라 구독을 잘못 본 것입니다. 성공으로 끝내지 않습니다.
    wrong = OpsError("(SubscriptionNotFound) The subscription 'sub-azd' could not be found.")
    runner = fake_runner(ENV).on("az", "rest", "--method", "delete", results=[wrong])
    with pytest.raises(OpsError, match="SubscriptionNotFound"):
        teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert runner.commands("az", "group", "delete") == []
    assert runner.env["DEPLOY_CAPHOST"] == "false"


def test_is_not_found_markers():
    from ops.azcli import is_not_found

    assert is_not_found(OpsError('Not Found({"error":{"code":"NotFound","message":"missing"}})'))
    assert is_not_found(OpsError("(ResourceGroupNotFound) Resource group 'rg' could not be found."))
    assert not is_not_found(OpsError("(AuthorizationNotFound) No authorization for scope"))
    assert not is_not_found(OpsError("(SubscriptionNotFound) The subscription 'x' could not be found."))


def test_teardown_gives_up_after_retries(fake_runner):
    in_use = OpsError("InUseSubnetCannotBeDeleted")
    runner = (fake_runner(ENV)
              .on("az", "account", "show", results=["sub-1\n"])
              .on("az", "rest", "--method", "get", results=[NOT_FOUND])
              .on("az", "group", "delete", results=[in_use]))
    with pytest.raises(OpsError, match="InUseSubnet"):
        teardown(runner, "rg-amalend", sleep=lambda s: None, group_retries=2)
    assert len(runner.commands("az", "group", "delete")) == 2


def _assert_scoped_to(runner, subscription):
    az_calls = [c for c in runner.calls if c[:1] == ["az"]]
    assert az_calls
    for call in az_calls:
        if call[1] == "rest":
            assert f"/subscriptions/{subscription}/" in call[call.index("--url") + 1]
        else:
            assert call[call.index("--subscription") + 1] == subscription, call


def test_teardown_targets_azd_subscription_not_cli_default(fake_runner):
    # az CLI가 다른 구독을 보고 있으면 not-found를 "이미 삭제됨"으로 오인해 성공으로 끝나거나,
    # 같은 이름의 다른 RG를 지울 수 있습니다. 모든 az 호출을 azd 환경의 구독으로 고정합니다.
    runner = (fake_runner(ENV)
              .on("az", "account", "show", results=["sub-cli\n"])
              .on("az", "rest", "--method", "get", results=[NOT_FOUND]))
    teardown(runner, "rg-amalend", sleep=lambda s: None)
    _assert_scoped_to(runner, "sub-azd")


def test_pause_targets_azd_subscription(fake_runner):
    runner = fake_runner(ENV).on("az", "servicebus", "namespace", "list", results=['["sb-x"]'])
    pause(runner)
    _assert_scoped_to(runner, "sub-azd")


def test_teardown_refuses_without_azd_subscription(fake_runner):
    env = {k: v for k, v in ENV.items() if k != "AZURE_SUBSCRIPTION_ID"}
    runner = fake_runner(env)
    with pytest.raises(OpsError, match="AZURE_SUBSCRIPTION_ID"):
        teardown(runner, "rg-amalend", sleep=lambda s: None)
    assert [c for c in runner.calls if c[:1] == ["az"]] == []
