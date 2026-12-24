"""규칙셋·해설 게시·상태 명령: job-rules(OPS_TASK=rules-publish|rules-manual|rules-index|rules-status)를 시작해
결과 한 줄을 읽는다.

운영자 PC에서는 게시 전 편의 검사(preflight)만 하고, 신뢰 경계는 Job이 이미지 동봉 YAML·해설만 올리는 데 있다.
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from pathlib import Path

from ops.azcli import OpsError, Runner, subprocess_runner, subscription_runner
from ops.azdenv import get_env
from ops.jobs import log_hint, result_line, start_job, wait_status
from policy.manual import MANUALS_DIR, manual_published, read_manual
from policy.rules import RULESETS_DIR, rules_sha256

ROOT = Path(__file__).resolve().parents[2]
RESULT_PREFIX = "RULESRESULT"  # opsjob.rules.RESULT_PREFIX와 같다(ops는 opsjob을 import하지 않는다).
_VERSION_RE = re.compile(r"usd-v\d+")


def _git(args: list[str]) -> str:
    return subprocess_runner(["git", "-C", str(ROOT), *args])


def _git_ready(git: Callable[[list[str]], str]) -> None:
    if git(["status", "--porcelain", "--untracked-files=no"]).strip():
        raise OpsError("작업 트리에 커밋하지 않은 변경이 있습니다. 커밋하거나 정리한 뒤 다시 실행하세요.")
    try:
        git(["merge-base", "--is-ancestor", "HEAD", "origin/main"])
    except OpsError as err:
        raise OpsError("HEAD가 origin/main에 없습니다. 병합·푸시한 커밋에서 실행하세요"
                       "(origin/main이 오래됐다면 `git fetch origin main` 후 다시 실행).") from err


def _check_manual(version: str, published: dict[str, dict], manuals_dir: Path) -> None:
    if not (manuals_dir / f"{version}.md").is_file():
        raise OpsError(f"{version}.md가 {manuals_dir}에 없습니다.")
    expected = published[version]["sha256"]
    actual = rules_sha256(read_manual(version, manuals_dir))
    if actual != expected:
        raise OpsError(f"{version}.md의 sha256({actual})이 manuals/published.json({expected})과 다릅니다.")


def preflight(version: str, *, git: Callable[[list[str]], str] = _git, rulesets_dir: Path = RULESETS_DIR,
              manuals_dir: Path = MANUALS_DIR) -> None:
    """실수를 일찍 잡는 검사: 작업 트리가 깨끗하고, HEAD가 origin/main에 있고, 로컬 YAML·해설 해시가 published.json과 같다."""
    if not _VERSION_RE.fullmatch(version):
        raise OpsError(f"규칙 버전 형식이 아닙니다: {version!r} (예: usd-v2)")
    _git_ready(git)
    path = rulesets_dir / f"{version}.yaml"
    if not path.is_file():
        raise OpsError(f"{path.name}이 {rulesets_dir}에 없습니다.")
    expected = json.loads((rulesets_dir / "published.json").read_text(encoding="utf-8")).get(version)
    actual = rules_sha256(path.read_bytes())
    if actual != expected:
        raise OpsError(f"{path.name}의 sha256({actual})이 published.json({expected})과 다릅니다.")
    published = manual_published(manuals_dir)
    if version in published:
        _check_manual(version, published, manuals_dir)


def preflight_manual(version: str, *, git: Callable[[list[str]], str] = _git, manuals_dir: Path = MANUALS_DIR) -> None:
    """해설만 게시하기 전의 검사: git 상태와 해설 해시를 본다."""
    _git_ready(git)
    published = manual_published(manuals_dir)
    if version not in published:
        raise OpsError(f"{version!r}의 해설이 manuals/published.json에 없습니다.")
    _check_manual(version, published, manuals_dir)


def _run(runner: Runner, overrides: dict[str, str], *, sleep: Callable[[float], None], poll_wait: float = 15,
         poll_limit: int = 40, log_wait: float = 30, log_limit: int = 20,
         progress: Callable[[str], None] | None = None) -> dict:
    env = get_env(runner)
    job = env.get("RULES_JOB_NAME")
    if not job:
        raise OpsError("azd 환경에 RULES_JOB_NAME이 없습니다. 규칙 저장소를 켜고 인프라를 갱신(azd provision)한 뒤 "
                       "다시 실행하세요.")
    group = env["AZURE_RESOURCE_GROUP"]
    az = subscription_runner(runner, env)
    execution = start_job(az, env, group, job, overrides)
    if progress:
        progress(f"{job} 시작: {execution}. 끝날 때까지 기다립니다.")
    # 게시 오류(PublishError)도 결과 줄을 남기고 Failed로 끝나므로 상태가 아니라 결과 줄로 판정한다.
    status = wait_status(az, env, group, job, execution, sleep=sleep, poll_wait=poll_wait, poll_limit=poll_limit,
                         label="규칙 Job")
    try:
        line = result_line(az, env.get("LOG_ANALYTICS_CUSTOMER_ID", ""), execution, RESULT_PREFIX, sleep=sleep,
                           wait=log_wait, limit=log_limit)
        result = json.loads(line)
    except (OpsError, ValueError) as err:
        raise OpsError(f"규칙 Job {execution}이 {status}인데 {RESULT_PREFIX} 결과를 읽지 못했습니다"
                       f"(인증·네트워크·이미지 오류일 수 있음): {err}\n{log_hint(env, execution)}") from err
    if not isinstance(result, dict):
        raise OpsError(f"규칙 Job {execution}의 {RESULT_PREFIX} 결과가 JSON 객체가 아닙니다: {line}")
    if "error" in result:
        raise OpsError(f"규칙 Job {execution} 실패: {result['error']}")
    if status != "Succeeded":
        raise OpsError(f"규칙 Job {execution}이 {status}로 끝났습니다.\n{log_hint(env, execution)}")
    return result


def publish(runner: Runner, version: str, current: str | None, *, sleep: Callable[[float], None] = time.sleep,
            git: Callable[[list[str]], str] = _git, **job_kw) -> dict:
    """동봉 규칙셋을 Blob(WORM)·App Configuration에 게시한다. current가 있으면 그 상품 버전의 포인터도 옮긴다."""
    preflight(version, git=git)
    overrides = {"OPS_TASK": "rules-publish", "RULES_VERSION": version}
    if current:
        overrides["RULES_CURRENT_PRODUCT"] = current
    return _run(runner, overrides, sleep=sleep, **job_kw)


def manual(runner: Runner, version: str, *, sleep: Callable[[float], None] = time.sleep,
           git: Callable[[list[str]], str] = _git, **job_kw) -> dict:
    """해설만 Blob(WORM)에 게시하고 색인한다. 규칙 Blob과 포인터는 건드리지 않는다."""
    preflight_manual(version, git=git)
    return _run(runner, {"OPS_TASK": "rules-manual", "RULES_VERSION": version}, sleep=sleep, **job_kw)


def index(runner: Runner, version: str, *, sleep: Callable[[float], None] = time.sleep, **job_kw) -> dict:
    """WORM Blob에서 해설을 다시 색인한다. 로컬 원문을 올리지 않으므로 git 검사는 하지 않는다."""
    return _run(runner, {"OPS_TASK": "rules-index", "RULES_VERSION": version}, sleep=sleep, **job_kw)


def status(runner: Runner, *, sleep: Callable[[float], None] = time.sleep, **job_kw) -> dict:
    return _run(runner, {"OPS_TASK": "rules-status"}, sleep=sleep, **job_kw)
