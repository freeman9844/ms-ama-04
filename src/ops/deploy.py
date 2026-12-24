"""앱 배포: ACR Build 이미지 → azd 환경 기록 → 이미지 교체(필요할 때만 프로비저닝)."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from ops.azcli import OpsError, Runner, subscription_runner
from ops.azdenv import get_env, provision, set_env

ROOT = Path(__file__).resolve().parents[2]
TARGETS = ("policy", "mockapi", "console", "eval", "runtime", "all")
# 규칙 저장소를 끄면(RULES_STORE_ENABLED=false) job-rules가 없다. 환경 값이 비면 이미지 교체 대상에서 뺀다.
OPTIONAL_TARGETS = frozenset({"RULES_JOB_NAME"})


@dataclass(frozen=True)
class ContainerService:
    name: str
    dockerfile: str
    env_key: str
    # (종류 app|job, 이름이 든 azd 환경 키). 이미지만 바꿀 때 갱신할 대상입니다.
    targets: tuple[tuple[str, str], ...] = ()


CONTAINERS = (
    ContainerService("policy", "src/policy/Dockerfile", "SERVICE_POLICY_IMAGE_NAME", (("app", "POLICY_APP_NAME"),)),
    ContainerService("mockapi", "src/mockapis/Dockerfile", "SERVICE_MOCKAPI_IMAGE_NAME",
                     (("app", "MOCKAPI_APP_NAME"),)),
    ContainerService("console", "src/console/Dockerfile", "SERVICE_CONSOLE_IMAGE_NAME",
                     (("app", "CONSOLE_APP_NAME"),)),
    ContainerService("eval", "src/evals/Dockerfile", "SERVICE_EVAL_IMAGE_NAME",
                     (("job", "EVAL_JOB_NAME"), ("job", "OPS_JOB_NAME"), ("job", "RULES_JOB_NAME"))),
    # Service Bus 워커(역할별 앱)와 job-wake는 한 이미지를 args로 나눠 쓴다.
    ContainerService("runtime", "src/runtime/Dockerfile", "SERVICE_RUNTIME_IMAGE_NAME",
                     (("app", "WK_JOURNEY_APP_NAME"), ("app", "WK_ASSEMBLE_APP_NAME"), ("app", "WK_ASSESS_APP_NAME"),
                      ("app", "WK_CONSENT_APP_NAME"), ("app", "WK_MONITORING_APP_NAME"), ("job", "WAKE_JOB_NAME"))),
)


def default_tag() -> str:
    return time.strftime("%Y%m%d%H%M%S", time.gmtime())


def _az_kind(kind: str) -> list[str]:
    return ["az", "containerapp", "job"] if kind == "job" else ["az", "containerapp"]


def _current_image(az: Runner, env: dict[str, str], kind: str, name: str) -> str:
    shown = json.loads(az([*_az_kind(kind), "show", "-g", env["AZURE_RESOURCE_GROUP"], "-n", name, "-o", "json"])
                       or "{}")
    containers = shown.get("properties", {}).get("template", {}).get("containers") or [{}]
    return containers[0].get("image", "")


def _can_swap_image(az: Runner, env: dict[str, str], services: list[ContainerService]) -> bool:
    """모든 대상이 이미 ACR 이미지로 떠 있으면(레지스트리 설정 있음) 이미지만 바꿔도 Bicep 선언과 같아집니다."""
    registry = env["AZURE_CONTAINER_REGISTRY_ENDPOINT"] + "/"
    for service in services:
        if not service.targets:
            return False
        for kind, key in service.targets:
            if key in OPTIONAL_TARGETS and not env.get(key):
                continue
            if not env.get(key) or not _current_image(az, env, kind, env[key]).startswith(registry):
                return False
    return True


def deploy_images(runner: Runner, services: list[ContainerService], root: Path, tag: str, *,
                  full_provision: bool = False) -> list[str]:
    env = get_env(runner)
    if env.get("ACR_PUBLIC") != "true":
        raise OpsError("ACR 빌드 창이 닫혀 있습니다. `python -m ops window open --acr`를 먼저 실행하세요.")
    az = subscription_runner(runner, env)
    swap = not full_provision and _can_swap_image(az, env, services)
    images = []
    for service in services:
        repository = f"{service.name}:{tag}"
        az(["az", "acr", "build", "-r", env["ACR_NAME"], "-t", repository, "-f", service.dockerfile,
            "--platform", "linux/amd64", str(root)], stream=True)
        image = f"{env['AZURE_CONTAINER_REGISTRY_ENDPOINT']}/{repository}"
        # 다음 프로비저닝도 같은 이미지를 쓰도록 먼저 기록합니다.
        set_env(runner, service.env_key, image)
        if swap:
            for kind, key in service.targets:
                if key in OPTIONAL_TARGETS and not env.get(key):
                    continue
                az([*_az_kind(kind), "update", "-g", env["AZURE_RESOURCE_GROUP"], "-n", env[key],
                    "--image", image, "-o", "none"])
        images.append(image)
    if not swap:
        provision(runner)  # 자리표시 이미지면 command·레지스트리 설정까지 Bicep이 정리합니다.
    return images


def deploy(runner: Runner, target: str, *, root: Path | None = None, tag: str | None = None,
           full_provision: bool = False) -> list[str]:
    """target: policy | mockapi | console | eval | runtime | all. 배포한 이미지 목록을 돌려줍니다."""
    if target not in TARGETS:
        raise OpsError(f"알 수 없는 배포 대상: {target}")
    root = root or ROOT
    deployed: list[str] = []
    services = [s for s in CONTAINERS if target in (s.name, "all")]
    if services:
        deployed += deploy_images(runner, services, root, tag or default_tag(), full_provision=full_provision)
    return deployed
