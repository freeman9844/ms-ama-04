import json
import math
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evals.transport import chunks
from ops.azcli import OpsError
from ops.opsrun import JOB_TIMEOUT_S, load, metrics, new_run_id

T0 = datetime(2026, 11, 2, 1, 0, tzinfo=UTC)
ENV = {"AZURE_SUBSCRIPTION_ID": "sub", "AZURE_RESOURCE_GROUP": "rg", "OPS_JOB_NAME": "job-ops",
       "LOG_ANALYTICS_CUSTOMER_ID": "law"}
TEMPLATE = {"containers": [{"name": "ops", "env": []}]}


def doc(run_id, i, *, arch="healthy", rec="approve", minutes=4):
    return {
        "application_id": f"{run_id}-{i:02d}", "applicant_id": f"load-{arch}-{i}", "status": "awaiting_officer",
        "submitted_at": "2026-11-02T01:00:00+00:00", "received_at": "2026-11-02T01:00:05+00:00",
        "source": "load", "run_id": run_id, "segment": {"industry": "카페", "region": "서울", "business_age_band": "1~3년"},
        "steps": [{"step": "assemble", "outcome": "ok", "agent": True,
                   "usage": [{"model": "gpt-5.4-mini", "input_tokens": 1000, "output_tokens": 100, "calls": 1}]}],
        "timeline": [{"status": "awaiting_officer", "at": f"2026-11-02T01:{minutes:02d}:00+00:00"}],
        "flags": [], "policy": {"decision": "eligible", "reason_codes": []},
        "assessment": {"schema_version": "2", "review": {"passed": True}, "recommendation": rec}, "officer_decision": None,
    }


def _save(root: Path, run_id: str, docs: list, summary: dict | None = None):
    (root / run_id).mkdir(parents=True)
    (root / run_id / "docs.json").write_text(json.dumps({"runs": {run_id: docs}}), encoding="utf-8")
    (root / run_id / "summary.json").write_text(json.dumps(summary or {"unreached": []}), encoding="utf-8")


def _rows(run_id: str, files: dict[str, bytes]) -> str:
    lines = [x for name, data in files.items() for x in chunks(run_id, name, data, piece=50)]
    return json.dumps([{"Log_s": f"t stdout F {x}"} for x in lines])


def _job_runner(fake_runner, run_id, files):
    return (fake_runner(ENV)
            .on("az", "containerapp", "job", "show", results=[json.dumps(TEMPLATE)])
            .on("az", "rest", results=['{"name": "job-ops-x1"}'])
            .on("az", "containerapp", "job", "execution", "show", results=["Running\n", "Succeeded\n"])
            .on("az", "monitor", "log-analytics", "query", results=[_rows(run_id, files)]))


def _spy(runner, bodies):
    def call(args, *, stream=False):
        if args[:2] == ["az", "rest"]:
            bodies.append(json.loads(Path(args[args.index("--body") + 1][1:]).read_text(encoding="utf-8")))
        return runner(args, stream=stream)
    return call


def test_new_run_id():
    assert new_run_id("load", T0) == "load-20261102010000"


def test_load_starts_job_and_saves_outputs(fake_runner, tmp_path):
    run_id = "load-20261102010000"
    summary = {"run_id": run_id, "submitted": 48, "reached": 48, "unreached": [], "aborted": False}
    runner = _job_runner(fake_runner, run_id, {"docs.json": b'{"runs": {}}', "summary.json": json.dumps(summary).encode()})
    bodies = []
    result = load(_spy(runner, bodies), count=48, interval_s=15, now=T0, out_root=tmp_path, sleep=lambda s: None)
    env = {e["name"]: e["value"] for e in bodies[0]["containers"][0]["env"]}
    assert env == {"OPS_RUN_ID": run_id, "OPS_MODE": "load", "OPS_COUNT": "48", "OPS_INTERVAL_S": "15",
                   "OPS_SOURCE": "load"}
    assert result.summary == summary and result.execution == "job-ops-x1"
    assert json.loads((tmp_path / run_id / "run.json").read_text(encoding="utf-8"))["execution"] == "job-ops-x1"


def test_load_rejects_count_over_grid(fake_runner, tmp_path):
    runner = fake_runner(ENV)
    with pytest.raises(OpsError, match="1~48"):
        load(runner, count=49, out_root=tmp_path)
    assert runner.commands("az") == []


def test_load_passes_raised_budget_and_rejects_out_of_range(fake_runner, tmp_path):
    run_id = "load-20261102010000"
    summary = {"run_id": run_id, "submitted": 48, "reached": 48, "unreached": [], "aborted": False}
    runner = _job_runner(fake_runner, run_id, {"docs.json": b'{"runs": {}}', "summary.json": json.dumps(summary).encode()})
    bodies = []
    load(_spy(runner, bodies), count=48, budget_usd=20, now=T0, out_root=tmp_path, sleep=lambda s: None)
    assert {e["name"]: e["value"] for e in bodies[0]["containers"][0]["env"]}["OPS_BUDGET_USD"] == "20"
    with pytest.raises(OpsError, match="--budget"):
        load(fake_runner(ENV), budget_usd=31, out_root=tmp_path)


def test_load_passes_replays_override(fake_runner, tmp_path):
    run_id = "load-20261102010000"
    summary = {"run_id": run_id, "submitted": 48, "reached": 48, "unreached": [], "aborted": False}
    runner = _job_runner(fake_runner, run_id, {"docs.json": b'{"runs": {}}', "summary.json": json.dumps(summary).encode()})
    bodies = []
    load(_spy(runner, bodies), count=48, replays=5, now=T0, out_root=tmp_path, sleep=lambda s: None)
    assert {e["name"]: e["value"] for e in bodies[0]["containers"][0]["env"]}["OPS_REPLAYS"] == "5"
    with pytest.raises(OpsError, match="--replays"):
        load(fake_runner(ENV), replays=21, out_root=tmp_path)


def test_metrics_without_cost_access_still_reports(fake_runner, tmp_path):
    _save(tmp_path, "load-1", [doc("load-1", i) for i in range(1, 6)])

    def no_access(*a, **k):
        raise OpsError("명령 실패(1): az rest\nAuthorizationFailed")

    out = metrics(fake_runner(ENV), "load-1", out_root=tmp_path, now=T0, cost_fn=no_access)
    data = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert data["summary"]["fixed"] == {"monthly_usd": None, "source": "측정 불가(명령 실패(1): az rest)"}
    assert data["summary"]["latency"]["n"] == 5 and data["summary"]["ai_cost"]["applications"] == 5
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "합성 데이터 기준" in report and "측정 불가" in report


def test_metrics_manual_fixed_cost_skips_query(fake_runner, tmp_path):
    _save(tmp_path, "load-1", [doc("load-1", 1)])

    def never(*a, **k):
        raise AssertionError("Cost Management를 부르면 안 됨")

    out = metrics(fake_runner(ENV), "load-1", out_root=tmp_path, now=T0, fixed_monthly_usd=100.0, cost_fn=never)
    summary = json.loads((out / "metrics.json").read_text(encoding="utf-8"))["summary"]
    assert summary["fixed"] == {"monthly_usd": 100.0, "source": "수동 입력"}
    assert summary["unit_economics"][0]["fixed_usd"] == 1.0
    assert summary["ai_addon"]["ratio"] is None
    assert "AI 부대비용: 미측정" in (out / "report.md").read_text(encoding="utf-8")


def test_metrics_reports_usage_addon_ratio(fake_runner, tmp_path):
    _save(tmp_path, "load-1", [doc("load-1", 1)])
    out = metrics(fake_runner(ENV), "load-1", out_root=tmp_path, now=T0,
                  cost_fn=lambda *a, **k: (200.0, "실측", 0.5))
    summary = json.loads((out / "metrics.json").read_text(encoding="utf-8"))["summary"]
    assert summary["ai_addon"]["ratio"] == 0.5
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "모델 사용료의 50%" in report and "| 부대비용/건 |" in report


def test_metrics_reads_fairness_gap_override(fake_runner, tmp_path, monkeypatch):
    monkeypatch.setenv("FAIRNESS_GAP_PP", "35")
    _save(tmp_path, "load-1", [doc("load-1", 1)])
    out = metrics(fake_runner(ENV), "load-1", out_root=tmp_path, now=T0, fixed_monthly_usd=1.0)
    summary = json.loads((out / "metrics.json").read_text(encoding="utf-8"))["summary"]
    assert summary["fairness"]["threshold_pp"] == 35.0
    assert "임계값 35pp" in (out / "report.md").read_text(encoding="utf-8")

def test_metrics_recollects_missing_runs_and_adds_fault_section(fake_runner, tmp_path):
    _save(tmp_path, "load-1", [doc("load-1", 1)])
    fault_docs = [{**doc("fault-1", 1), "source": "fault", "flags": ["policy_unavailable"]}]
    collected = {"runs": {"load-1": [doc("load-1", 1), doc("load-1", 2)], "fault-1": fault_docs}}
    run_id = "collect-20261102010000"
    runner = _job_runner(fake_runner, run_id, {"docs.json": json.dumps(collected).encode(),
                                                "summary.json": b'{"mode": "collect"}'})
    (tmp_path / "fault-1").mkdir()
    (tmp_path / "fault-1" / "run.json").write_text(
        json.dumps({"run_id": "fault-1", "fault": {"scenario": "policy-down", "reverted": True}}), encoding="utf-8")
    seen = {}

    def deps(az, workspace, ids, **kw):
        seen["ids"] = ids
        return {ids[0]: [{"target": "ca-policy", "role": "orchestrator", "total": 0, "failed": 0}]}

    bodies = []
    out = metrics(_spy(runner, bodies), "load-1", fault_runs=["fault-1"], out_root=tmp_path, now=T0,
                  fixed_monthly_usd=0.0, kql_fn=deps, sleep=lambda s: None)
    env = {e["name"]: e["value"] for e in bodies[0]["containers"][0]["env"]}
    assert (env["OPS_MODE"], env["OPS_RUN_IDS"]) == ("collect", "load-1,fault-1")
    data = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert data["summary"]["applications"] == 2
    (fault,) = data["faults"]
    assert fault["scenario"] == "policy-down" and fault["reverted"] is True and seen["ids"] == ["fault-1-01"]
    assert fault["applications"][0]["flags"] == ["policy_unavailable"]
    assert "policy-down" in (out / "report.md").read_text(encoding="utf-8")


def test_metrics_malformed_cost_response_degrades(fake_runner, tmp_path):
    _save(tmp_path, "load-1", [doc("load-1", 1)])
    runner = fake_runner(ENV).on("az", "rest", results=['{"properties": {"columns": [], "rows": [[1]]}}'])
    out = metrics(runner, "load-1", out_root=tmp_path, now=T0, sleep=lambda s: None)
    fixed = json.loads((out / "metrics.json").read_text(encoding="utf-8"))["summary"]["fixed"]
    assert fixed["monthly_usd"] is None and fixed["source"].startswith("측정 불가(비용 응답 해석 실패")


def test_load_rejects_schedule_beyond_job_timeout(fake_runner, tmp_path):
    runner = fake_runner(ENV)
    # (48-1)×60 + 2×1500 = 5820초 > replicaTimeout 5400
    with pytest.raises(OpsError, match="5400"):
        load(runner, count=48, interval_s=60, out_root=tmp_path)
    assert runner.commands("az") == []


def test_run_job_default_poll_budget_covers_job_timeout(fake_runner, tmp_path):
    run_id = "load-20261102010000"
    # JOB_TIMEOUT_S(5400초, job-ops replicaTimeout)만큼은 "Running"이 나와도 포기하면 안 된다.
    # 구 기본값(poll_wait=15 × poll_limit=250=3750초)은 여기서 시간 초과로 깨진다.
    poll_wait = 15
    running_calls = math.ceil(JOB_TIMEOUT_S / poll_wait) + 1
    files = {"docs.json": b'{"runs": {}}', "summary.json": json.dumps({"unreached": []}).encode()}
    runner = (fake_runner(ENV)
              .on("az", "containerapp", "job", "show", results=[json.dumps(TEMPLATE)])
              .on("az", "rest", results=['{"name": "job-ops-x1"}'])
              .on("az", "containerapp", "job", "execution", "show",
                  results=["Running\n"] * running_calls + ["Succeeded\n"])
              .on("az", "monitor", "log-analytics", "query", results=[_rows(run_id, files)]))

    result = load(runner, count=48, interval_s=15, now=T0, out_root=tmp_path, sleep=lambda s: None)

    assert result.execution == "job-ops-x1"
    show_calls = runner.commands("az", "containerapp", "job", "execution", "show")
    assert len(show_calls) >= math.ceil(JOB_TIMEOUT_S / poll_wait)


def _overload_run(tmp_path, docs):
    _save(tmp_path, "load-1", docs, {"submitted": 3, "unreached": []})
    (tmp_path / "load-1" / "run.json").write_text(json.dumps({"run_id": "load-1", "fault": {
        "scenario": "analyst-overload", "product": "gw-analyst", "tpm": 25000, "original_tpm": 250000,
        "reverted": True}}), encoding="utf-8")


def test_metrics_adds_overload_section(fake_runner, tmp_path):
    retried = {**doc("load-1", 2), "assessment_attempts": [
        {"attempt": 1, "outcome": "analyst_unavailable", "rounds": []}, {"attempt": 2, "outcome": "passed", "rounds": []}]}
    _overload_run(tmp_path, [doc("load-1", 1), retried])
    seen = {}

    def deps(az, workspace, ids, **kw):
        seen["ids"] = ids
        return {ids[0]: [{"target": "foundry", "role": "orchestrator", "total": 4, "failed": 1, "throttled": 1}]}

    out = metrics(fake_runner(ENV), "load-1", out_root=tmp_path, now=T0, fixed_monthly_usd=0.0, kql_fn=deps,
                  sleep=lambda s: None)
    o = json.loads((out / "metrics.json").read_text(encoding="utf-8"))["overload"]
    assert seen["ids"] == ["load-1-01", "load-1-02"]
    assert (o["submitted"], o["reached"], o["unreached"], o["recovered"], o["retried"]) == (3, 2, 1, 1, 1)
    assert o["passed"] is False and o["fault"]["original_tpm"] == 250000
    assert o["dependencies"]["load-1-01"][0]["throttled"] == 1 and o["dependencies_error"] is None
    assert "과부하 복원력" in (out / "report.md").read_text(encoding="utf-8")


def test_metrics_overload_survives_kql_failure(fake_runner, tmp_path):
    _overload_run(tmp_path, [doc("load-1", 1)])

    def broken(*a, **k):
        raise OpsError("명령 실패(1): az monitor\nboom")

    out = metrics(fake_runner(ENV), "load-1", out_root=tmp_path, now=T0, fixed_monthly_usd=0.0, kql_fn=broken,
                  sleep=lambda s: None)
    o = json.loads((out / "metrics.json").read_text(encoding="utf-8"))["overload"]
    assert o["dependencies"] is None and o["dependencies_error"] == "명령 실패(1): az monitor"
    assert o["reached"] == 1


def test_metrics_without_overload_meta_has_no_section(fake_runner, tmp_path):
    _save(tmp_path, "load-1", [doc("load-1", 1)])
    out = metrics(fake_runner(ENV), "load-1", out_root=tmp_path, now=T0, fixed_monthly_usd=0.0,
                  kql_fn=lambda *a, **k: pytest.fail("과부하 회차가 아니면 KQL을 부르지 않음"))
    assert "overload" not in json.loads((out / "metrics.json").read_text(encoding="utf-8"))