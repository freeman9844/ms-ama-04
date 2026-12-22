import io
import json

import pytest

from ops import cli, rules
from ops.azcli import OpsError
from policy.rules import published_hashes

VERSION = "usd-v1"
ENV = {
    "AZURE_SUBSCRIPTION_ID": "sub-1",
    "AZURE_RESOURCE_GROUP": "rg-amalend",
    "RULES_JOB_NAME": "job-rules",
    "LOG_ANALYTICS_CUSTOMER_ID": "law-1",
}
TEMPLATE = {"containers": [{"name": "rules", "image": "acr.io/eval:t", "env": [{"name": "OPS_MODE", "value": "x"}]}]}


def fake_git(status="", on_main=True):
    def git(args):
        if args[:2] == ["status", "--porcelain"]:
            # 실제 git처럼 --untracked-files=no면 `??` 줄을 내지 않는다.
            lines = status.splitlines()
            if "--untracked-files=no" in args:
                lines = [line for line in lines if not line.startswith("??")]
            return "\n".join(lines)
        if args[:2] == ["merge-base", "--is-ancestor"]:
            if not on_main:
                raise OpsError("명령 실패(1): git merge-base --is-ancestor HEAD origin/main")
            return ""
        raise AssertionError(f"예상 밖 git 호출: {args}")
    return git


def _rows(payload):
    return json.dumps([{"Log_s": f"2026-12-22T03:00:00Z stdout F RULESRESULT {json.dumps(payload)}"}])


@pytest.fixture(autouse=True)
def started(monkeypatch):
    """job start 본문(rest_post)을 잡아 시작한 컨테이너 환경 변수를 확인한다."""
    bodies = []

    def post(az, url, body):
        bodies.append(body)
        return {"name": "job-rules-1"}

    monkeypatch.setattr("ops.jobs.rest_post", post)
    return bodies


def _runner(fake_runner, payload=None, status="Succeeded", env=ENV):
    runner = (fake_runner(env)
              .on("az", "containerapp", "job", "show", results=[json.dumps(TEMPLATE)])
              .on("az", "containerapp", "job", "execution", "show", results=[status + "\n"]))
    return runner.on("az", "monitor", "log-analytics", "query",
                     results=[_rows(payload) if payload is not None else "[]"])


def _started_env(bodies):
    return {e["name"]: e["value"] for e in bodies[0]["containers"][0]["env"]}


def test_preflight_rejects_dirty_tree():
    with pytest.raises(OpsError, match="작업 트리"):
        rules.preflight(VERSION, git=fake_git(status=" M src/policy/rulesets/usd-v1.yaml"))


def test_preflight_ignores_untracked_files():
    rules.preflight(VERSION, git=fake_git(status="?? ama-origin.md\n?? memory261105.md"))


def test_preflight_rejects_head_not_on_main():
    with pytest.raises(OpsError, match="origin/main"):
        rules.preflight(VERSION, git=fake_git(on_main=False))


def test_preflight_passes_when_clean_on_main_and_hash_matches():
    rules.preflight(VERSION, git=fake_git())


def test_preflight_rejects_hash_mismatch(tmp_path):
    (tmp_path / f"{VERSION}.yaml").write_bytes(b"version: usd-v1\n")
    (tmp_path / "published.json").write_text(json.dumps({VERSION: "0" * 64}), encoding="utf-8")
    with pytest.raises(OpsError, match="published.json"):
        rules.preflight(VERSION, git=fake_git(), rulesets_dir=tmp_path)


def test_preflight_rejects_unknown_version():
    with pytest.raises(OpsError, match="usd-v99"):
        rules.preflight("usd-v99", git=fake_git())
    assert "usd-v99" not in published_hashes()


def test_publish_starts_rules_job_without_content(fake_runner, started):
    payload = {"version": VERSION, "sha256": "ab", "blob": "uploaded", "catalog": "written", "pointer": None}
    runner = _runner(fake_runner, payload)
    out = rules.publish(runner, VERSION, "usd-v0", sleep=lambda s: None, git=fake_git())
    assert out == payload
    assert _started_env(started) == {"OPS_MODE": "x", "OPS_TASK": "rules-publish", "RULES_VERSION": VERSION,
                                     "RULES_CURRENT_PRODUCT": "usd-v0"}


def test_publish_without_current_omits_pointer_variable(fake_runner, started):
    runner = _runner(fake_runner, {"version": VERSION})
    rules.publish(runner, VERSION, None, sleep=lambda s: None, git=fake_git())
    assert "RULES_CURRENT_PRODUCT" not in _started_env(started)


def test_publish_preflight_failure_never_starts_job(fake_runner):
    runner = _runner(fake_runner, {"version": VERSION})
    with pytest.raises(OpsError, match="작업 트리"):
        rules.publish(runner, VERSION, None, sleep=lambda s: None, git=fake_git(status=" M x"))
    assert runner.commands("az") == []


def test_status_starts_status_task(fake_runner, started):
    runner = _runner(fake_runner, {"pointers": {}, "drift": []})
    assert rules.status(runner, sleep=lambda s: None) == {"pointers": {}, "drift": []}
    assert _started_env(started)["OPS_TASK"] == "rules-status"


def test_manual_starts_manual_task(fake_runner, started):
    payload = {"version": VERSION, "documents": 3}
    out = rules.manual(_runner(fake_runner, payload), VERSION, sleep=lambda s: None, git=fake_git())
    assert out == payload
    assert _started_env(started) == {"OPS_MODE": "x", "OPS_TASK": "rules-manual", "RULES_VERSION": VERSION}


@pytest.mark.parametrize("command", [
    lambda runner: rules.manual(runner, VERSION, sleep=lambda s: None, git=fake_git()),
    lambda runner: rules.publish(runner, VERSION, None, sleep=lambda s: None, git=fake_git()),
], ids=["manual", "publish"])
def test_manual_hash_mismatch_never_starts_job(fake_runner, monkeypatch, command):
    monkeypatch.setattr("ops.rules.read_manual", lambda version, manuals_dir: b"edited")
    runner = _runner(fake_runner, {"version": VERSION})
    with pytest.raises(OpsError, match=f"{VERSION}.md의 sha256"):
        command(runner)
    assert runner.commands("az") == []


def test_preflight_manual_checks_git():
    with pytest.raises(OpsError, match="작업 트리"):
        rules.preflight_manual(VERSION, git=fake_git(status=" M x"))
    with pytest.raises(OpsError, match="origin/main"):
        rules.preflight_manual(VERSION, git=fake_git(on_main=False))


def test_manual_is_required_only_by_preflight_manual(tmp_path):
    (tmp_path / "published.json").write_text("{}", encoding="utf-8")
    rules.preflight(VERSION, git=fake_git(), manuals_dir=tmp_path)
    with pytest.raises(OpsError, match="해설"):
        rules.preflight_manual(VERSION, git=fake_git(), manuals_dir=tmp_path)


def test_preflight_manual_rejects_missing_source(tmp_path):
    (tmp_path / "published.json").write_text(json.dumps({VERSION: {"revision": 1, "sha256": "0"}}), encoding="utf-8")
    with pytest.raises(OpsError, match=f"{VERSION}.md"):
        rules.preflight_manual(VERSION, git=fake_git(), manuals_dir=tmp_path)


def test_index_starts_index_task_without_git(fake_runner, started, monkeypatch):
    def no_git(args):
        raise AssertionError(f"git을 부르면 안 됩니다: {args}")

    monkeypatch.setattr("ops.rules.subprocess_runner", no_git)
    rules.index(_runner(fake_runner, {"version": VERSION}), VERSION, sleep=lambda s: None)
    assert _started_env(started) == {"OPS_MODE": "x", "OPS_TASK": "rules-index", "RULES_VERSION": VERSION}


def test_requires_rules_job_in_azd_env(fake_runner):
    runner = fake_runner({k: v for k, v in ENV.items() if k != "RULES_JOB_NAME"})
    with pytest.raises(OpsError, match="RULES_JOB_NAME"):
        rules.status(runner, sleep=lambda s: None)


def test_job_error_result_becomes_ops_error(fake_runner):
    runner = _runner(fake_runner, {"error": "usd-v1.yaml sha256 x does not match"}, status="Failed")
    with pytest.raises(OpsError, match="does not match"):
        rules.status(runner, sleep=lambda s: None)


def test_missing_result_line_is_a_clear_failure(fake_runner):
    runner = _runner(fake_runner, None, status="Failed")
    with pytest.raises(OpsError, match="RULESRESULT") as err:
        rules.status(runner, sleep=lambda s: None, log_limit=1)
    assert "Failed" in str(err.value) and "job-rules-1" in str(err.value)


def test_cli_parses_rules_commands():
    args = cli.build_parser().parse_args(["rules", "publish", "usd-v3", "--current", "usd-v1"])
    assert (args.version, args.current) == ("usd-v3", "usd-v1")
    assert cli.build_parser().parse_args(["rules", "status"]).action == "status"


@pytest.mark.parametrize("action", ["manual", "index"])
def test_cli_routes_manual_commands(monkeypatch, action):
    monkeypatch.setattr(f"ops.rules.{action}", lambda runner, version, **kw: {"ran": action, "version": version})
    out = io.StringIO()
    assert cli.main(["rules", action, "usd-v2"], runner=lambda *a, **k: "", out=out) == 0
    assert json.loads(out.getvalue()) == {"ran": action, "version": "usd-v2"}


def test_cli_prints_result_as_indented_json(monkeypatch):
    monkeypatch.setattr("ops.rules.publish", lambda runner, version, current, **kw: {"version": version})
    out = io.StringIO()
    assert cli.main(["rules", "publish", "usd-v1"], runner=lambda *a, **k: "", out=out) == 0
    assert json.loads(out.getvalue()) == {"version": "usd-v1"}
    assert '\n  "version"' in out.getvalue()


def test_cli_reports_ops_error(monkeypatch):
    def boom(runner, **kw):
        raise OpsError("실패")
    monkeypatch.setattr("ops.rules.status", boom)
    assert cli.main(["rules", "status"], runner=lambda *a, **k: "", out=io.StringIO()) == 1
