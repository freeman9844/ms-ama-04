"""azd 환경 값 읽기/쓰기와 프로비저닝."""
from __future__ import annotations

import json
import secrets

from ops.azcli import OpsError, Runner, is_not_found, subscription_runner

# 프로비저닝 때 Bicep 보안 파라미터로 넘기는 앱 비밀. 처음 한 번만 생성하고 이후 유지합니다.
APP_SECRETS = ("MOCK_CONSENT_SECRET", "PSEUDONYM_KEY")
MIN_SECRET_LENGTH = 32
# T13 이전 네임스페이스의 동의 이벤트 토픽. 지금은 같은 이름의 큐(job-wake·wk-consent)가 쓰고 토픽은 consent.events다.
LEGACY_CONSENT_TOPIC = "consent"


def parse_env_values(text: str) -> dict[str, str]:
    """`azd env get-values` 출력(KEY="VALUE" 줄)을 사전으로 바꿉니다."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw = line.partition("=")
        raw = raw.strip()
        if len(raw) >= 2 and raw[0] == raw[-1] == '"':
            raw = raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        values[key.strip()] = raw
    return values


def get_env(runner: Runner) -> dict[str, str]:
    return parse_env_values(runner(["azd", "env", "get-values"]))


def set_env(runner: Runner, key: str, value: str) -> None:
    runner(["azd", "env", "set", key, value])


def ensure_app_secrets(runner: Runner, env: dict[str, str]) -> None:
    for key in APP_SECRETS:
        if len(env.get(key, "")) < MIN_SECRET_LENGTH:
            set_env(runner, key, secrets.token_urlsafe(48))


def _names(az: Runner, args: list[str]) -> list[str]:
    try:
        return json.loads(az([*args, "--query", "[].name", "-o", "json"]) or "[]")
    except OpsError as err:
        if is_not_found(err):
            return []
        raise


def drop_legacy_consent_topic(runner: Runner, env: dict[str, str]) -> bool:
    """살아 있는 네임스페이스에 옛 토픽 consent가 남아 있으면 지운다. 지웠으면 True.

    큐와 토픽은 한 이름 공간을 쓰므로 토픽이 남아 있으면 큐 consent PUT이 409로 프로비저닝 전체를 막는다.
    증분 배포는 템플릿에서 빠진 토픽을 지우지 않는다. Service Bus는 비워질 수 있는 전달 수단이고(스펙 §3)
    토픽 목록에 있을 때만 지우므로 이미 큐가 된 consent는 건드리지 않는다. 몇 번 실행해도 같다.
    """
    group, namespace = env.get("AZURE_RESOURCE_GROUP"), env.get("SERVICEBUS_NAME")
    if not (group and namespace and env.get("AZURE_SUBSCRIPTION_ID", "").strip()):
        return False  # 첫 프로비저닝 전: 네임스페이스가 아직 없다.
    az = subscription_runner(runner, env)
    if namespace not in _names(az, ["az", "servicebus", "namespace", "list", "-g", group]):
        return False
    base = ["-g", group, "--namespace-name", namespace]
    if LEGACY_CONSENT_TOPIC not in _names(az, ["az", "servicebus", "topic", "list", *base]):
        return False
    try:
        az(["az", "servicebus", "topic", "delete", *base, "-n", LEGACY_CONSENT_TOPIC])
    except OpsError as err:
        if not is_not_found(err):
            raise
    return True


def provision(runner: Runner) -> None:
    """모든 ops 프로비저닝 경로(deploy·window·console·pause·resume)가 거치는 곳이라 옛 토픽 정리를 여기서 한다."""
    env = get_env(runner)
    ensure_app_secrets(runner, env)
    drop_legacy_consent_topic(runner, env)
    runner(["azd", "provision", "--no-prompt"], stream=True)
