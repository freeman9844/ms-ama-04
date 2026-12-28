import json
from datetime import date
from pathlib import Path

import pytest

from ops.azcli import OpsError
from ops.costs import monthly_fixed_usd, period
from ops.kql import dependency_counts, relabel, target_label

ENV = {"AZURE_SUBSCRIPTION_ID": "sub", "AZURE_RESOURCE_GROUP": "rg"}


def result(rows, currency="USD"):
    return json.dumps({"properties": {
        "columns": [{"name": "totalCost"}, {"name": "UsageDate"}, {"name": "MeterCategory"}, {"name": "Meter"},
                    {"name": "Currency"}],
        "rows": [[cost, day, cat, meter[0] if meter else "m", currency] for cost, day, cat, *meter in rows]}})


ROWS = [(10.0, 20261025, "Azure Cosmos DB"), (4.0, 20261025, "Foundry Models"),
        (12.0, 20261026, "Azure Cosmos DB"), (2.0, 20261026, "Container Apps")]


def test_period_is_last_seven_completed_days():
    assert period(date(2026, 11, 2)) == (date(2026, 10, 25), date(2026, 10, 31))


def test_cost_excludes_foundry_models_and_retries_429(fake_runner):
    runner = fake_runner(ENV).on("az", "rest", results=[OpsError("명령 실패(1)\n(429) Too Many Requests"), result(ROWS)])
    bodies, sleeps = [], []

    def spy(args, *, stream=False):
        if args[:2] == ["az", "rest"]:
            bodies.append(json.loads(Path(args[args.index("--body") + 1][1:]).read_text(encoding="utf-8")))
        return runner(args, stream=stream)

    usd, source, _ = monthly_fixed_usd(spy, ENV, date(2026, 11, 2), sleep=sleeps.append)
    assert usd == 360.0  # (10 + 12 + 2) / 2일 × 30
    assert sleeps == [20.0]
    assert bodies[0]["timePeriod"] == {"from": "2026-10-25T00:00:00Z", "to": "2026-10-31T23:59:59Z"}
    assert [g["name"] for g in bodies[0]["dataset"]["grouping"]] == ["MeterCategory", "Meter"]
    assert "Foundry Models" in source and "2일" in source


def test_usage_meters_leave_fixed_cost_as_ratio_to_model_cost(fake_runner):
    # Content Safety(Foundry Tools)·Defender for AI 토큰은 모델 호출에 비례한다. 고정비가 아니다.
    rows = [(10.0, 20261025, "Azure Cosmos DB"), (4.0, 20261025, "Foundry Models"),
            (2.0, 20261025, "Foundry Tools", "Standard Text Records"),
            (1.0, 20261025, "Microsoft Defender for Cloud", "Standard Tokens"),
            (3.0, 20261025, "Microsoft Defender for Cloud", "Standard Node")]
    runner = fake_runner(ENV).on("az", "rest", results=[result(rows)])
    usd, source, ratio = monthly_fixed_usd(runner, ENV, date(2026, 11, 2), sleep=lambda s: None)
    assert usd == 390.0  # (10 + 3) × 30
    assert ratio == pytest.approx(0.75)  # (2 + 1) / 4
    assert "Defender for AI" in source and "Content Safety" in source


def test_usage_ratio_is_none_without_model_cost(fake_runner):
    rows = [(10.0, 20261025, "Azure Cosmos DB"), (2.0, 20261025, "Foundry Tools", "Standard Text Records")]
    runner = fake_runner(ENV).on("az", "rest", results=[result(rows)])
    usd, _, ratio = monthly_fixed_usd(runner, ENV, date(2026, 11, 2), sleep=lambda s: None)
    assert usd == 300.0 and ratio is None


def test_non_usd_requires_fx(fake_runner):
    runner = fake_runner(ENV).on("az", "rest", results=[result([(14000.0, 20261025, "Azure Cosmos DB")], "KRW")])
    with pytest.raises(OpsError, match="--fx-krw-per-usd"):
        monthly_fixed_usd(runner, ENV, date(2026, 11, 2), sleep=lambda s: None)
    usd, source, _ = monthly_fixed_usd(runner, ENV, date(2026, 11, 2), fx_krw_per_usd=1400.0,
                                       sleep=lambda s: None)
    assert usd == 300.0 and "1400" in source


def test_non_429_error_is_not_retried(fake_runner):
    runner = fake_runner(ENV).on("az", "rest", results=[OpsError("AuthorizationFailed")])
    with pytest.raises(OpsError, match="AuthorizationFailed"):
        monthly_fixed_usd(runner, ENV, date(2026, 11, 2), sleep=lambda s: pytest.fail("재시도 금지"))


def week_rows(gateway_days):
    days = range(20261220, 20261227)
    return ([(30.0, d, "Azure Cosmos DB") for d in days]
            + [(8.46, d, "Application Gateway") for d in list(days)[:gateway_days]])


def test_cost_reports_app_gateway_share(fake_runner):
    # 콘솔을 쓸 때만 켜는 App Gateway는 대표 월 고정비에서 빼서 따로 적는다(값 자체는 기존 계산 그대로).
    runner = fake_runner(ENV).on("az", "rest", results=[result(week_rows(3))])
    usd, source, _ = monthly_fixed_usd(runner, ENV, date(2026, 12, 28), sleep=lambda s: None)
    assert usd == round((30.0 * 7 + 8.46 * 3) / 7 * 30, 2)
    assert "Application Gateway 제외 시 월 $900.00" in source
    assert "과금 3일" in source and "하루 $8.46" in source


def test_cost_without_app_gateway_rows_reports_zero_share(fake_runner):
    runner = fake_runner(ENV).on("az", "rest", results=[result(week_rows(0))])
    usd, source, _ = monthly_fixed_usd(runner, ENV, date(2026, 12, 28), sleep=lambda s: None)
    assert usd == 900.0
    assert "Application Gateway 제외 시 월 $900.00" in source and "과금 0일" in source


def test_cost_app_gateway_share_uses_fx(fake_runner):
    rows = [(14000.0, 20261025, "Azure Cosmos DB"), (7000.0, 20261025, "Application Gateway")]
    runner = fake_runner(ENV).on("az", "rest", results=[result(rows, "KRW")])
    usd, source, _ = monthly_fixed_usd(runner, ENV, date(2026, 11, 2), fx_krw_per_usd=1400.0, sleep=lambda s: None)
    assert usd == 450.0
    assert "Application Gateway 제외 시 월 $300.00" in source and "하루 $5.00" in source


def test_dependency_counts_single_line_query(fake_runner):
    rows = json.dumps([{"app": "fault-1-01", "Target": "ca-policy", "AppRoleName": "orchestrator",
                        "total": "3", "failed": "3"}])
    runner = fake_runner().on("az", "monitor", "log-analytics", "query", results=[rows])
    assert dependency_counts(runner, "law", ["fault-1-01"], sleep=lambda s: None) == {
        "fault-1-01": [{"target": "policy", "role": "orchestrator", "total": 3, "failed": 3, "throttled": 0}]}
    call = runner.commands("az", "monitor")[0]
    kql = call[call.index("--analytics-query") + 1]
    # az.cmd는 큰따옴표·줄바꿈이 든 인자를 깨뜨린다.
    assert "\n" not in kql and '"' not in kql and "'fault-1-01'" in kql
    # Policy ASGI 내부 스팬(`POST /v1/decisions http send` 등)은 호출 증거가 아니다.
    assert "not(Name endswith ' http send' or Name endswith ' http receive')" in kql


@pytest.mark.parametrize(("target", "label"), [
    ("stfnabc.queue.core.windows.net:None", "storage-queue"),
    ("stdatabc.blob.core.windows.net:None", "storage-blob"),
    ("cosmos-abc-koreacentral.documents.azure.com:None", "cosmos"),
    ("ais-abc.services.ai.azure.com", "foundry"),
    ("kv-abc.vault.azure.net", "key-vault"),
    ("ca-mockapi.beach-123.koreacentral.azurecontainerapps.io", "mockapi"),
    ("ca-policy", "policy"),
    ("169.254.255.2:8081", "link-local"),
    ("10.0.0.4", "ip-address"),
    ("api.example.com", "external-host"),
    ("API.Example.COM:443", "external-host"),
    ("ContainerProxy.read_item", "ContainerProxy.read_item"),
    ("invoke_agent data-assembly", "invoke_agent data-assembly"),
    ("unknown", "unknown"),
])
def test_target_label_hides_resource_hostnames(target, label):
    assert target_label(target) == label


def test_relabel_merges_rows_with_same_label_and_role():
    deps = {"a": [{"target": "x.queue.core.windows.net:None", "role": "orchestrator", "total": 1, "failed": 0},
                  {"target": "y.queue.core.windows.net:None", "role": "orchestrator", "total": 2, "failed": 1},
                  {"target": "y.queue.core.windows.net:None", "role": "policy", "total": 1, "failed": 0}],
            "b": []}
    assert relabel(deps) == {"a": [{"target": "storage-queue", "role": "orchestrator", "total": 3, "failed": 1,
                                    "throttled": 0},
                                   {"target": "storage-queue", "role": "policy", "total": 1, "failed": 0,
                                    "throttled": 0}],
                             "b": []}


def test_kql_throttled_counts(fake_runner):
    rows = json.dumps([
        {"app": "load-1-01", "Target": "ais-a.services.ai.azure.com", "AppRoleName": "orchestrator",
         "total": "5", "failed": "2", "throttled": "2"},
        {"app": "load-1-01", "Target": "ais-a.services.ai.azure.com:443", "AppRoleName": "orchestrator",
         "total": "3", "failed": "1", "throttled": "1"},
    ])
    runner = fake_runner().on("az", "monitor", "log-analytics", "query", results=[rows])
    assert dependency_counts(runner, "law", ["load-1-01"], sleep=lambda s: None) == {
        "load-1-01": [{"target": "foundry", "role": "orchestrator", "total": 8, "failed": 3, "throttled": 3}]}
    kql = runner.commands("az", "monitor")[0]
    # az.cmd 때문에 큰따옴표 대신 작은따옴표를 쓴다.
    assert "throttled = countif(ResultCode == '429')" in kql[kql.index("--analytics-query") + 1]


def _named(cost_column, rows):
    return json.dumps({"properties": {
        "columns": [{"name": cost_column, "type": "Number"}, {"name": "UsageDate", "type": "Number"},
                    {"name": "MeterCategory", "type": "String"}, {"name": "Currency", "type": "String"}],
        "rows": [[cost, day, cat, "USD"] for cost, day, cat in rows]}})


@pytest.mark.parametrize("column", ["Cost", "PreTaxCost", "CostUSD"])
def test_cost_column_is_resolved_from_response(fake_runner, column):
    # 응답 열 이름은 별칭(totalCost)이 아니라 원본 열(Cost·PreTaxCost)로 올 수 있다. 그 밖엔 첫 Number 열.
    runner = fake_runner(ENV).on("az", "rest", results=[_named(column, ROWS)])
    usd, _, _ = monthly_fixed_usd(runner, ENV, date(2026, 11, 2), sleep=lambda s: None)
    assert usd == 360.0


@pytest.mark.parametrize("body", [
    {"properties": {"columns": [{"name": "UsageDate", "type": "Number"}], "rows": [[20261025]]}},
    {"properties": {"columns": [{"name": "Cost"}, {"name": "UsageDate"}], "rows": [["x", 20261025]]}},
    {"properties": {"columns": [{"name": "Cost"}], "rows": [[1.0]]}},
    {"unexpected": True},
])
def test_malformed_response_is_ops_error(fake_runner, body):
    runner = fake_runner(ENV).on("az", "rest", results=[json.dumps(body)])
    with pytest.raises(OpsError, match="비용 응답 해석 실패"):
        monthly_fixed_usd(runner, ENV, date(2026, 11, 2), sleep=lambda s: None)
