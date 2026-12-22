import io
import json

import pytest

from ops.azcli import OpsError
from ops.cli import main
from ops.deploy import deploy

ENV = {
    "AZURE_SUBSCRIPTION_ID": "sub-1",
    "AZURE_RESOURCE_GROUP": "rg-amalend",
    "ACR_NAME": "acrx",
    "AZURE_CONTAINER_REGISTRY_ENDPOINT": "acrx.azurecr.io",
    "OPERATOR_IP": "20.30.40.50",
    "ACR_PUBLIC": "true",
    "MOCK_CONSENT_SECRET": "m" * 64,
    "PSEUDONYM_KEY": "p" * 64,
}
APPS = {"POLICY_APP_NAME": "ca-policy", "MOCKAPI_APP_NAME": "ca-mockapi", "CONSOLE_APP_NAME": "ca-console",
        "EVAL_JOB_NAME": "job-eval", "OPS_JOB_NAME": "job-ops"}


def running_image(image):
    return json.dumps({"properties": {"template": {"containers": [{"image": image}]}}})


@pytest.fixture
def repo(tmp_path):
    files = {
        "src/agents/__init__.py": "",
        "src/agents/features.py": "",
        "src/shared/__init__.py": "",
        "src/shared/contracts.py": "",
    }
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def test_images_need_acr_build_window(fake_runner, repo):
    runner = fake_runner({**ENV, "ACR_PUBLIC": "false"})
    with pytest.raises(OpsError, match="--acr"):
        deploy(runner, "policy", root=repo, tag="t1")
    assert runner.commands("az", "acr") == []
    assert runner.commands("azd", "provision") == []


def test_policy_image_built_recorded_then_provisioned(fake_runner, repo):
    runner = fake_runner(ENV)
    deploy(runner, "policy", root=repo, tag="t1")
    [build] = runner.commands("az", "acr", "build")
    assert build[build.index("-r") + 1] == "acrx"
    assert build[build.index("-t") + 1] == "policy:t1"
    assert build[build.index("-f") + 1] == "src/policy/Dockerfile"
    assert str(repo) in build
    assert build[-2:] == ["--subscription", "sub-1"]
    assert runner.env["SERVICE_POLICY_IMAGE_NAME"] == "acrx.azurecr.io/policy:t1"
    assert "SERVICE_MOCKAPI_IMAGE_NAME" not in runner.env
    assert runner.index("az", "acr", "build") < runner.index("azd", "provision")


def test_all_builds_every_image_and_provisions_once(fake_runner, repo):
    runner = fake_runner(ENV)
    deploy(runner, "all", root=repo, tag="t2")
    tags = [c[c.index("-t") + 1] for c in runner.commands("az", "acr", "build")]
    assert tags == ["policy:t2", "mockapi:t2", "console:t2", "eval:t2", "runtime:t2"]
    assert runner.env["SERVICE_MOCKAPI_IMAGE_NAME"] == "acrx.azurecr.io/mockapi:t2"
    assert runner.env["SERVICE_CONSOLE_IMAGE_NAME"] == "acrx.azurecr.io/console:t2"
    assert len(runner.commands("azd", "provision")) == 1
    assert runner.commands("az", "functionapp") == []


def test_orchestrator_target_is_gone(fake_runner, repo):
    with pytest.raises(OpsError, match="orchestrator"):
        deploy(fake_runner(ENV), "orchestrator", root=repo, tag="t1")


def test_cli_deploy(fake_runner, repo, monkeypatch):
    monkeypatch.setattr("ops.deploy.ROOT", repo)
    runner = fake_runner(ENV)
    out = io.StringIO()
    assert main(["deploy", "mockapi"], runner=runner, out=out) == 0
    assert runner.env["SERVICE_MOCKAPI_IMAGE_NAME"].startswith("acrx.azurecr.io/mockapi:")
    assert "mockapi" in out.getvalue()


def test_console_image_built_from_repo_root(fake_runner, repo):
    # 콘솔 이미지는 src/agents·src/shared·journey 모델을 함께 복사하므로 저장소 루트가 빌드 컨텍스트입니다.
    runner = fake_runner(ENV)
    assert deploy(runner, "console", root=repo, tag="t3") == ["acrx.azurecr.io/console:t3"]
    [build] = runner.commands("az", "acr", "build")
    assert build[build.index("-f") + 1] == "src/console/Dockerfile"
    assert str(repo) in build


def test_eval_image_built_from_repo_root(fake_runner, repo):
    runner = fake_runner(ENV)
    assert deploy(runner, "eval", root=repo, tag="t4") == ["acrx.azurecr.io/eval:t4"]
    [build] = runner.commands("az", "acr", "build")
    assert build[build.index("-f") + 1] == "src/evals/Dockerfile"
    assert runner.env["SERVICE_EVAL_IMAGE_NAME"] == "acrx.azurecr.io/eval:t4"

def test_image_swapped_without_provision_when_app_already_runs_acr_image(fake_runner, repo):
    runner = fake_runner({**ENV, **APPS}).on("az", "containerapp", "show",
                                            results=[running_image("acrx.azurecr.io/console:old")])
    assert deploy(runner, "console", root=repo, tag="t5") == ["acrx.azurecr.io/console:t5"]
    [update] = runner.commands("az", "containerapp", "update")
    assert update[update.index("-n") + 1] == "ca-console"
    assert update[update.index("--image") + 1] == "acrx.azurecr.io/console:t5"
    assert update[-2:] == ["--subscription", "sub-1"]
    assert runner.env["SERVICE_CONSOLE_IMAGE_NAME"] == "acrx.azurecr.io/console:t5"
    assert runner.index("az", "acr", "build") < runner.index("az", "containerapp", "update")
    assert runner.commands("azd", "provision") == []


def test_eval_image_swaps_both_jobs(fake_runner, repo):
    runner = fake_runner({**ENV, **APPS}).on("az", "containerapp", "job", "show",
                                            results=[running_image("acrx.azurecr.io/eval:old")])
    deploy(runner, "eval", root=repo, tag="t6")
    names = [c[c.index("-n") + 1] for c in runner.commands("az", "containerapp", "job", "update")]
    assert names == ["job-eval", "job-ops"]
    assert runner.commands("azd", "provision") == []


def test_eval_image_also_swaps_rules_job_when_present(fake_runner, repo):
    runner = fake_runner({**ENV, **APPS, "RULES_JOB_NAME": "job-rules"}).on(
        "az", "containerapp", "job", "show", results=[running_image("acrx.azurecr.io/eval:old")])
    deploy(runner, "eval", root=repo, tag="t6")
    names = [c[c.index("-n") + 1] for c in runner.commands("az", "containerapp", "job", "update")]
    assert names == ["job-eval", "job-ops", "job-rules"]
    assert runner.commands("azd", "provision") == []


def test_deploy_runtime_swaps_all_worker_images(fake_runner, repo):
    workers = {"WK_JOURNEY_APP_NAME": "wk-journey", "WK_ASSEMBLE_APP_NAME": "wk-assemble",
               "WK_ASSESS_APP_NAME": "wk-assess", "WK_CONSENT_APP_NAME": "wk-consent",
               "WK_MONITORING_APP_NAME": "wk-monitoring", "WAKE_JOB_NAME": "job-wake"}
    runner = (fake_runner({**ENV, **workers})
              .on("az", "containerapp", "job", "show", results=[running_image("acrx.azurecr.io/runtime:old")])
              .on("az", "containerapp", "show", results=[running_image("acrx.azurecr.io/runtime:old")]))
    assert deploy(runner, "runtime", root=repo, tag="t8") == ["acrx.azurecr.io/runtime:t8"]
    [build] = runner.commands("az", "acr", "build")
    assert build[build.index("-f") + 1] == "src/runtime/Dockerfile"
    assert runner.env["SERVICE_RUNTIME_IMAGE_NAME"] == "acrx.azurecr.io/runtime:t8"
    apps = [c[c.index("-n") + 1] for c in runner.commands("az", "containerapp", "update")]
    jobs = [c[c.index("-n") + 1] for c in runner.commands("az", "containerapp", "job", "update")]
    assert apps == ["wk-journey", "wk-assemble", "wk-assess", "wk-consent", "wk-monitoring"]
    assert jobs == ["job-wake"]
    assert all(c[c.index("--image") + 1] == "acrx.azurecr.io/runtime:t8"
               for c in runner.commands("az", "containerapp") if "update" in c)
    assert runner.commands("azd", "provision") == []

@pytest.mark.parametrize("env, image", [
    ({**ENV, **APPS}, "mcr.microsoft.com/azurelinux/base/python:3.12"),  # 자리표시: 레지스트리 설정이 없습니다.
    (ENV, "acrx.azurecr.io/console:old"),  # 앱 이름이 아직 azd 환경에 없습니다.
])
def test_image_deploy_falls_back_to_provision(fake_runner, repo, env, image):
    runner = fake_runner(env).on("az", "containerapp", "show", results=[running_image(image)])
    deploy(runner, "console", root=repo, tag="t7")
    assert runner.commands("az", "containerapp", "update") == []
    assert len(runner.commands("azd", "provision")) == 1


def test_cli_deploy_provision_flag_forces_full_provision(fake_runner, repo, monkeypatch):
    monkeypatch.setattr("ops.deploy.ROOT", repo)
    runner = fake_runner({**ENV, **APPS}).on("az", "containerapp", "show",
                                            results=[running_image("acrx.azurecr.io/console:old")])
    assert main(["deploy", "console", "--provision"], runner=runner, out=io.StringIO()) == 0
    assert runner.commands("az", "containerapp", "update") == []
    assert len(runner.commands("azd", "provision")) == 1
