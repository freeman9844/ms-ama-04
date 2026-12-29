import io

import pytest

from ops.azcli import OpsError
from ops.cli import main


@pytest.fixture(autouse=True)
def _cert_already_current(monkeypatch):
    # 인증서 확인은 test_appgw_cert.py가 다룹니다. 여기서는 "바뀐 것 없음"으로 둡니다.
    monkeypatch.setattr("ops.window.ensure_console_cert", lambda runner: False)

ENV = {"AZURE_RESOURCE_GROUP": "rg-amalend", "AI_ACCOUNT_NAME": "ais-x", "OPERATOR_IP": "closed"}


def test_window_open_uses_detected_public_ip(fake_runner):
    runner = fake_runner(ENV)
    out = io.StringIO()
    assert main(["window", "open"], runner=runner, public_ip=lambda: "20.30.40.50", out=out) == 0
    assert runner.env["OPERATOR_IP"] == "20.30.40.50"
    assert "window close" in out.getvalue()


def test_window_open_with_explicit_ip_and_acr(fake_runner):
    runner = fake_runner(ENV)
    main(["window", "open", "--ip", "20.30.40.60", "--acr"], runner=runner,
         public_ip=lambda: pytest.fail("감지하지 않아야 합니다"), out=io.StringIO())
    assert runner.env["OPERATOR_IP"] == "20.30.40.60"
    assert runner.env["ACR_PUBLIC"] == "true"


def test_window_status_returns_2_when_ip_changed(fake_runner):
    runner = fake_runner({**ENV, "OPERATOR_IP": "20.30.40.50"})
    out = io.StringIO()
    assert main(["window", "status"], runner=runner, public_ip=lambda: "20.30.40.99", out=out) == 2
    assert "20.30.40.99" in out.getvalue()


def test_window_status_survives_ip_lookup_failure(fake_runner):
    def offline():
        raise OSError("network down")
    out = io.StringIO()
    assert main(["window", "status"], runner=fake_runner(ENV), public_ip=offline, out=out) == 0
    assert "닫힘" in out.getvalue()


def test_window_status_reports_unfinished_close(fake_runner):
    runner = fake_runner({**ENV, "OPERATOR_IP": "closed", "WINDOW_STATE": "closing"})
    out = io.StringIO()
    assert main(["window", "status"], runner=runner, public_ip=lambda: "20.30.40.50", out=out) == 2
    text = out.getvalue()
    assert "닫는 중" in text and "None" not in text and "window close" in text


def test_teardown_requires_confirm_flag(fake_runner):
    with pytest.raises(SystemExit) as err:
        main(["teardown"], runner=fake_runner(ENV), out=io.StringIO())
    assert err.value.code == 2


@pytest.mark.parametrize(("argv", "discard"), [(["pause"], False), (["pause", "--discard-dlq"], True)])
def test_pause_passes_discard_dlq(monkeypatch, fake_runner, argv, discard):
    seen = []
    monkeypatch.setattr("ops.cli.pause", lambda runner, **kwargs: seen.append(kwargs) or True)
    assert main(argv, runner=fake_runner(ENV), out=io.StringIO()) == 0
    assert seen == [{"discard_dlq": discard}]


def test_ops_error_returns_1(fake_runner, capsys):
    def broken(args, *, stream=False):
        raise OpsError("azd 실패")
    assert main(["resume"], runner=broken, out=io.StringIO()) == 1
    assert "azd 실패" in capsys.readouterr().err


def test_fault_and_metrics_dispatch(monkeypatch, fake_runner, tmp_path):
    import ops.cli as cli

    seen = []
    monkeypatch.setattr(cli.faults, "set_fault", lambda r, target, on: seen.append(("set", target, on)))
    monkeypatch.setattr(cli.faults, "status", lambda r: {"source": "off", "policy": "unavailable"})
    monkeypatch.setattr(cli.overload, "get_tpm", lambda r: 200000)
    monkeypatch.setattr(cli.opsrun, "metrics", lambda r, run, **kw: seen.append(("metrics", run, kw)) or tmp_path)
    out = io.StringIO()
    assert cli.main(["fault", "source", "flaky"], runner=fake_runner(), out=out) == 0
    assert cli.main(["fault", "policy", "off"], runner=fake_runner(), out=out) == 0
    assert cli.main(["fault", "status"], runner=fake_runner(), out=out) == 0
    assert cli.main(["metrics", "--run", "load-1", "--fault-runs", "f-1", "f-2", "--fixed-monthly-usd", "50"],
                    runner=fake_runner(), out=out) == 0
    assert seen[:2] == [("set", "source", True), ("set", "policy", False)]
    assert seen[2][2]["fault_runs"] == ["f-1", "f-2"] and seen[2][2]["fixed_monthly_usd"] == 50.0
    assert "policy: unavailable" in out.getvalue()


def _capture_eval(monkeypatch):
    from types import SimpleNamespace
    seen = {}

    def fake_run_eval(runner, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(execution="job-eval-1", out_dir="eval/reports/job-eval-1",
                               summary={"partial": False, "spent_usd": 1.0, "failure_counts": {}})
    monkeypatch.setattr("ops.cli.run_eval", fake_run_eval)
    return seen


def test_eval_model_overrides(fake_runner, monkeypatch):
    seen = _capture_eval(monkeypatch)
    argv = ["eval", "--suite", "safety", "--full-model", "gpt-6.2-sol", "--mini-model", "gpt-6.1-terra",
            "--budget", "10"]
    assert main(argv, runner=fake_runner(ENV), out=io.StringIO()) == 0
    assert seen["overrides"] == {"EVAL_SUITE": "safety", "EVAL_FULL_MODEL": "gpt-6.2-sol",
                                 "EVAL_MINI_MODEL": "gpt-6.1-terra", "EVAL_BUDGET_USD": "10"}

    assert main(["eval", "--full-model", "MAI-Thinking-1"], runner=fake_runner(ENV), out=io.StringIO()) == 0
    assert seen["overrides"] == {"EVAL_FULL_MODEL": "MAI-Thinking-1"}

    assert main(["eval", "--code-runtime", "sandbox"], runner=fake_runner(ENV), out=io.StringIO()) == 0
    assert seen["overrides"] == {"ANALYST_CODE_RUNTIME": "sandbox"}


def test_eval_without_models_keeps_suite_override(fake_runner, monkeypatch):
    seen = _capture_eval(monkeypatch)
    assert main(["eval", "--suite", "safety"], runner=fake_runner(ENV), out=io.StringIO()) == 0
    assert seen["suite"] == "safety" and seen["overrides"] is None


@pytest.mark.parametrize("budget", ["0", "-1", "15.5"])
def test_eval_budget_range(fake_runner, monkeypatch, capsys, budget):
    seen = _capture_eval(monkeypatch)
    assert main(["eval", "--budget", budget], runner=fake_runner(ENV), out=io.StringIO()) == 1
    assert not seen and "15" in capsys.readouterr().err


def _egress_result(tmp_path, passed):
    from ops.egress import EgressResult

    return EgressResult(tmp_path / "egress-probe-x", {"verdict": {"mode": "enforced", "passed": passed, "checks": []}})


@pytest.mark.parametrize(("passed", "code"), [(True, 0), (False, 2)])
def test_egress_probe_exit_code_follows_verdict(fake_runner, monkeypatch, tmp_path, passed, code):
    monkeypatch.setattr("ops.cli.egress.run_probe", lambda runner, **kw: _egress_result(tmp_path, passed))
    out = io.StringIO()
    assert main(["egress", "probe"], runner=fake_runner(ENV), out=out) == code
    assert '"passed"' in out.getvalue() and "egress-probe-x" in out.getvalue()


def test_egress_review_passes_hours_and_prints_rows(fake_runner, monkeypatch, tmp_path):
    from ops.egress import EgressResult

    seen = {}
    rows = [{"subnet": "snet-apps-int", "destination": "pypi.org", "port": 443, "action": "Allow", "count": 5,
             "first": "a", "last": "b"}]
    monkeypatch.setattr("ops.cli.egress.review", lambda runner, hours: seen.setdefault("hours", hours)
                        and EgressResult(tmp_path / "egress-review-x", {"hours": hours, "total": 5, "rows": rows}))
    out = io.StringIO()
    assert main(["egress", "review", "--hours", "6"], runner=fake_runner(ENV), out=out) == 0
    assert seen == {"hours": 6}
    text = out.getvalue()
    assert "snet-apps-int" in text and "pypi.org:443" in text and "egress-review-x" in text


@pytest.mark.parametrize(("env", "expected"), [
    ({}, "방화벽 확인: 사용 안 함(standby)"),
    ({"EGRESS_MODE": "enforced"}, "방화벽 확인: azfw-x 192.168.8.4 (enforced)"),
])
def test_smoke_reports_firewall_check(fake_runner, monkeypatch, env, expected):
    monkeypatch.setattr("ops.cli.run_smoke", lambda runner: "job-smoke-1")
    monkeypatch.setattr("ops.cli.console_access.ensure_gateway_running", lambda runner: False)
    monkeypatch.setattr("ops.cli.check_console_gate", lambda env: "ok")
    monkeypatch.setattr("ops.cli.egress.check_egress_firewall",
                        lambda runner, env: "azfw-x 192.168.8.4 (enforced)" if env.get("EGRESS_MODE") else None)
    out = io.StringIO()
    assert main(["smoke"], runner=fake_runner(ENV | env), out=out) == 0
    assert expected in out.getvalue()


def test_smoke_fails_when_routed_without_firewall(fake_runner, monkeypatch, capsys):
    # 경로만 붙고 방화벽이 없으면 smoke Job 자체가 송신을 못 하므로, Job보다 먼저 점검해 standby 안내를 낸다.
    monkeypatch.setattr("ops.cli.run_smoke", lambda runner: pytest.fail("방화벽 점검이 smoke Job보다 먼저입니다"))
    monkeypatch.setattr("ops.cli.console_access.ensure_gateway_running", lambda runner: False)
    monkeypatch.setattr("ops.cli.check_console_gate", lambda env: pytest.fail("방화벽 점검이 실패하면 멈춥니다"))
    out = io.StringIO()
    assert main(["smoke"], runner=fake_runner(ENV | {"EGRESS_MODE": "audit"}), out=out) == 1
    assert "EGRESS_MODE standby" in capsys.readouterr().err
