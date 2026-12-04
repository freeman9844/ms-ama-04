"""외부 명령(az, azd) 실행기. 테스트에서는 같은 호출 형식의 가짜로 바꿉니다."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from typing import Callable

Runner = Callable[..., str]  # runner(args: list[str], *, stream: bool = False) -> str

_NOT_FOUND_MARKERS = ("ResourceNotFound", "ResourceGroupNotFound", "(NotFound)", '"code":"NotFound"',
                      "Not Found(", "(404)", "was not found", "could not be found")
# 구독·권한을 잘못 본 오류는 메시지에 "could not be found"가 들어 있어도 "이미 삭제됨"이 아닙니다.
_WRONG_SCOPE_MARKERS = ("SubscriptionNotFound", "AuthorizationNotFound", "TenantNotFound")


class OpsError(RuntimeError):
    """운영 명령 실패."""


def _display(args: list[str]) -> str:
    """오류 메시지용 명령 문자열. `azd env set <KEY> <값>`의 값(비밀일 수 있음)은 가립니다."""
    if args[1:3] == ["env", "set"] and len(args) > 4:
        args = [*args[:4], *["***"] * (len(args) - 4)]
    return " ".join(args)


def subprocess_runner(args: list[str], *, stream: bool = False) -> str:
    """명령을 실행합니다. stream=True면 출력을 그대로 터미널에 보여 주고 빈 문자열을 돌려줍니다."""
    executable = shutil.which(args[0])
    if executable is None:
        raise OpsError(f"'{args[0]}' 명령을 찾을 수 없습니다. PATH를 확인하세요.")
    command = [executable, *args[1:]]
    if stream:
        completed = subprocess.run(command)
        if completed.returncode != 0:
            raise OpsError(f"명령 실패({completed.returncode}): {_display(args)}")
        return ""
    # errors="replace": Windows에서 az가 UTF-8이 아닌 바이트를 내면 읽기 스레드가 죽고 출력이 None이 됩니다.
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if completed.returncode != 0:
        raise OpsError(f"명령 실패({completed.returncode}): {_display(args)}\n{(completed.stderr or '').strip()}")
    return completed.stdout or ""


def is_not_found(err: OpsError) -> bool:
    text = str(err)
    if any(marker in text for marker in _WRONG_SCOPE_MARKERS):
        return False
    return any(marker in text for marker in _NOT_FOUND_MARKERS)


def subscription_runner(runner: Runner, env: dict[str, str]) -> Runner:
    """az 호출을 azd 환경의 구독(AZURE_SUBSCRIPTION_ID)으로 고정합니다.

    az CLI 기본 구독이 다르면 not-found를 "이미 삭제됨"으로 오인하거나 같은 이름의 다른 리소스를
    건드릴 수 있습니다. az rest는 URL에 구독이 들어가므로 그대로 둡니다.
    """
    subscription = env.get("AZURE_SUBSCRIPTION_ID", "").strip()
    if not subscription:
        raise OpsError("azd 환경에 AZURE_SUBSCRIPTION_ID가 없습니다. "
                       "`azd env new <이름> --subscription <ID>`로 만든 환경에서 실행하세요.")

    def scoped(args: list[str], *, stream: bool = False) -> str:
        args = list(args)
        if args[:1] == ["az"] and args[1:2] != ["rest"]:
            args += ["--subscription", subscription]
        return runner(args, stream=stream)

    return scoped


def _rest_with_body(az: Runner, method: str, url: str, body: dict, resource: str | None = None) -> dict:
    """az.cmd는 따옴표가 든 인자를 깨뜨리므로 본문은 임시 파일로 넘기고, 끝나면 바로 지운다.

    resource: ARM이 아닌 URL(예: SRE Agent 데이터 평면)에 쓸 토큰 대상(audience).
    """
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(body, f)
    args = ["az", "rest", "--method", method, "--url", url, "--body", f"@{f.name}"]
    if resource:
        args += ["--resource", resource, "--headers", "Content-Type=application/json"]
    try:
        return json.loads(az(args) or "{}")
    finally:
        os.unlink(f.name)


def rest_post(az: Runner, url: str, body: dict) -> dict:
    return _rest_with_body(az, "post", url, body)


def rest_put(az: Runner, url: str, body: dict, *, resource: str | None = None) -> dict:
    return _rest_with_body(az, "put", url, body, resource)


def rest_patch(az: Runner, url: str, body: dict) -> dict:
    return _rest_with_body(az, "patch", url, body)
