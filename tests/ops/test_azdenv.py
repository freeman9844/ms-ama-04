import subprocess

import pytest

from ops import azcli
from ops.azcli import OpsError
from ops.azdenv import APP_SECRETS, LEGACY_CONSENT_TOPIC, provision


@pytest.mark.parametrize("stream", [False, True])
def test_env_set_failure_does_not_print_secret_value(monkeypatch, stream):
    monkeypatch.setattr(azcli.shutil, "which", lambda name: name)
    monkeypatch.setattr(azcli.subprocess, "run",
                        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, stdout="", stderr="env error"))
    with pytest.raises(azcli.OpsError) as err:
        azcli.subprocess_runner(["azd", "env", "set", "MOCK_CONSENT_SECRET", "s3cr3t"], stream=stream)
    assert "s3cr3t" not in str(err.value)
    assert "MOCK_CONSENT_SECRET" in str(err.value)


@pytest.mark.parametrize("returncode", [0, 1])
def test_runner_survives_output_lost_to_decode_error(monkeypatch, returncode):
    # Windows의 subprocess 읽기 스레드가 디코딩에 실패하면 stdout/stderr가 None으로 남습니다.
    calls = []

    def run(*a, **kw):
        calls.append(kw)
        return subprocess.CompletedProcess(a[0], returncode, stdout=None, stderr=None)

    monkeypatch.setattr(azcli.shutil, "which", lambda name: name)
    monkeypatch.setattr(azcli.subprocess, "run", run)
    if returncode:
        with pytest.raises(azcli.OpsError, match="명령 실패"):
            azcli.subprocess_runner(["az", "containerapp", "job", "execution", "show"])
    else:
        assert azcli.subprocess_runner(["az", "containerapp", "job", "execution", "show"]) == ""
    assert calls[0]["errors"] == "replace"


def test_provision_generates_missing_app_secrets_once(fake_runner):
    runner = fake_runner({"MOCK_CONSENT_SECRET": "too-short"})
    provision(runner)
    first = {k: runner.env[k] for k in APP_SECRETS}
    assert set(APP_SECRETS) == {"MOCK_CONSENT_SECRET", "PSEUDONYM_KEY"}
    assert all(len(v) >= 32 for v in first.values())
    assert first["MOCK_CONSENT_SECRET"] != first["PSEUDONYM_KEY"]
    assert runner.index("azd", "env", "set") < runner.index("azd", "provision")

    provision(runner)
    assert {k: runner.env[k] for k in APP_SECRETS} == first
    assert len(runner.commands("azd", "env", "set")) == 2


BUS_ENV = {"AZURE_SUBSCRIPTION_ID": "sub-azd", "AZURE_RESOURCE_GROUP": "rg-amalend", "SERVICEBUS_NAME": "sb-x",
           "MOCK_CONSENT_SECRET": "m" * 32, "PSEUDONYM_KEY": "p" * 32}


def test_provision_drops_legacy_consent_topic_before_provisioning(fake_runner):
    # 큐 consent(T13)는 같은 이름의 옛 토픽이 남아 있으면 409로 프로비저닝 전체를 막는다.
    runner = (fake_runner(BUS_ENV)
              .on("az", "servicebus", "namespace", "list", results=['["sb-x"]'])
              .on("az", "servicebus", "topic", "list", results=['["consent", "translations"]']))
    provision(runner)
    delete = runner.index("az", "servicebus", "topic", "delete")
    assert delete < runner.index("azd", "provision")
    args = runner.calls[delete]
    assert args[args.index("-n") + 1] == LEGACY_CONSENT_TOPIC == "consent"
    assert args[args.index("--namespace-name") + 1] == "sb-x" and args[args.index("-g") + 1] == "rg-amalend"
    assert args[args.index("--subscription") + 1] == "sub-azd"


@pytest.mark.parametrize("namespaces, topics", [('["sb-x"]', '["consent.events", "translations"]'), ("[]", None)],
                         ids=["already-queue", "no-namespace"])
def test_provision_leaves_bus_alone_without_legacy_topic(fake_runner, namespaces, topics):
    runner = fake_runner(BUS_ENV).on("az", "servicebus", "namespace", "list", results=[namespaces])
    if topics is not None:
        runner.on("az", "servicebus", "topic", "list", results=[topics])
    provision(runner)
    assert runner.commands("az", "servicebus", "topic", "delete") == []
    assert len(runner.commands("azd", "provision")) == 1
    if topics is None:
        assert runner.commands("az", "servicebus", "topic", "list") == []


def test_provision_tolerates_topic_already_gone_and_missing_group(fake_runner):
    gone = OpsError("(ResourceNotFound) The resource was not found")
    runner = (fake_runner(BUS_ENV)
              .on("az", "servicebus", "namespace", "list", results=['["sb-x"]'])
              .on("az", "servicebus", "topic", "list", results=['["consent"]'])
              .on("az", "servicebus", "topic", "delete", results=[gone]))
    provision(runner)
    assert len(runner.commands("azd", "provision")) == 1

    no_group = (fake_runner(BUS_ENV)
                .on("az", "servicebus", "namespace", "list",
                    results=[OpsError("(ResourceGroupNotFound) Resource group 'rg-amalend' could not be found.")]))
    provision(no_group)
    assert len(no_group.commands("azd", "provision")) == 1


def test_provision_does_not_hide_other_bus_errors(fake_runner):
    runner = (fake_runner(BUS_ENV)
              .on("az", "servicebus", "namespace", "list", results=['["sb-x"]'])
              .on("az", "servicebus", "topic", "list", results=['["consent"]'])
              .on("az", "servicebus", "topic", "delete", results=[OpsError("(AuthorizationFailed) denied")]))
    with pytest.raises(OpsError, match="AuthorizationFailed"):
        provision(runner)
    assert runner.commands("azd", "provision") == []


def test_provision_skips_bus_check_before_first_provision(fake_runner):
    runner = fake_runner({"AZURE_SUBSCRIPTION_ID": "sub-azd"})
    provision(runner)
    assert [c[:2] for c in runner.calls if c[0] == "az"] == []
