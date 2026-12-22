import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from console.adapters import REAL_ONLY
from console.system_azure import AzureSystemSource, build_system
from console.system_quality import QualityInputs
from console.system_service import SystemHealth

ROOT = Path(__file__).resolve().parents[2]
SCOPE = "/subscriptions/s/resourceGroups/r"


def test_build_system_needs_workspace_and_scope():
    assert build_system({}, object(), object()) is None
    assert build_system({"MONITOR_WORKSPACE_ID": "w"}, object(), object()) is None
    s = build_system({"MONITOR_WORKSPACE_ID": "w", "MONITOR_SCOPE": SCOPE}, object(), object())
    assert isinstance(s, SystemHealth)


def test_build_system_links_are_optional():
    env = {"MONITOR_WORKSPACE_ID": "w", "MONITOR_SCOPE": SCOPE, "MONITOR_APPI_ID": "/appi", "MONITOR_APIM_ID": "/apim"}
    s = build_system(env, object(), object())
    assert (s.links.appi_id, s.links.workbook_id, s.links.apim_id) == ("/appi", None, "/apim")


def test_partial_result_is_failure():
    class Client:
        def query_workspace(self, *a, **k):
            return SimpleNamespace(status="PARTIAL", partial_error="x", tables=[])

    src = AzureSystemSource(workspace_id="w", scope="/s", credential=None, db=None, logs_client=Client())
    with pytest.raises(RuntimeError):
        src.logs("requests", "AppRequests", timedelta(hours=1))


def test_logs_sets_server_timeout_and_returns_rows():
    calls = []

    class Client:
        def query_workspace(self, workspace_id, kql, **kwargs):
            calls.append((workspace_id, kql, kwargs))
            table = SimpleNamespace(columns=["role", "total"], rows=[["console", 3]])
            return SimpleNamespace(status="SUCCESS", tables=[table])

    src = AzureSystemSource(workspace_id="w", scope="/s", credential=None, db=None, logs_client=Client())
    assert src.logs("requests", "AppRequests", timedelta(hours=1)) == [{"role": "console", "total": 3}]
    assert calls == [("w", "AppRequests", {"timespan": timedelta(hours=1), "server_timeout": 10})]


def test_resource_health_follows_next_link():
    first = "https://management.azure.com/s/providers/Microsoft.ResourceHealth/availabilityStatuses?api-version=2024-02-01"
    nxt = "https://management.azure.com/s/providers/Microsoft.ResourceHealth/availabilityStatuses?api-version=2024-02-01&$skiptoken=x"
    pages = {first: {"value": [{"id": "/s/providers/Microsoft.App/containerApps/ca-console/providers/Microsoft.ResourceHealth/availabilityStatuses/current",
                                "properties": {"availabilityState": "Available"}}], "nextLink": nxt},
             nxt: {"value": []}}
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=pages[str(r.url)])))
    cred = SimpleNamespace(get_token=lambda *_: SimpleNamespace(token="t"))
    [r] = AzureSystemSource(workspace_id="w", scope="/s", credential=cred, db=None, http=http).resources()
    assert (r["name"], r["type"], r["availability"]) == ("ca-console", "Microsoft.App/containerApps", "Available")
    assert r["id"] == "/s/providers/Microsoft.App/containerApps/ca-console"


def test_resource_health_refuses_foreign_next_link_without_sending_token():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"value": [], "nextLink": "https://evil.example/next"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    cred = SimpleNamespace(get_token=lambda *_: SimpleNamespace(token="t"))
    with pytest.raises(RuntimeError):
        AzureSystemSource(workspace_id="w", scope="/s", credential=cred, db=None, http=http).resources()
    assert len(seen) == 1 and seen[0].startswith("https://management.azure.com/")


def test_resource_health_error_raises():
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, json={})))
    cred = SimpleNamespace(get_token=lambda *_: SimpleNamespace(token="t"))
    with pytest.raises(httpx.HTTPStatusError):
        AzureSystemSource(workspace_id="w", scope="/s", credential=cred, db=None, http=http).resources()


class Container:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def query_items(self, **kwargs):
        self.calls.append(kwargs)
        return iter(self.rows)


class Db:
    def __init__(self):
        self.containers = {}

    def get_container_client(self, name):
        return self.containers.setdefault(name, Container([{"name": name}]))


def test_cosmos_quality_projects_five_sources_with_real_only_and_since():
    db = Db()
    since = datetime(2026, 12, 3, tzinfo=UTC)
    q = AzureSystemSource(workspace_id="w", scope="/s", credential=None, db=db).cosmos_quality(since)
    assert isinstance(q, QualityInputs)
    assert set(db.containers) == {"applications", "loans", "alerts", "consents", "grievances"}
    for name, container in db.containers.items():
        [call] = container.calls
        assert REAL_ONLY in call["query"]
        assert call["enable_cross_partition_query"] is True
    assert q.apps == [{"name": "applications"}] and q.ew_lines == [{"name": "loans"}]
    assert q.proposals == [{"name": "alerts"}]
    assert "c.underwriting.classification AS classification" in db.containers["applications"].calls[0]["query"]
    assert "JOIN w IN c.monitoring.weeks" in db.containers["loans"].calls[0]["query"]


def test_cosmos_quality_since_compares_within_same_offset():
    # Cosmos는 시각 문자열을 사전순으로 비교한다. 대출·경보·동의·이의 시각은 KST(+09:00)로, 신청 상태 전이는
    # 오케스트레이션 시각(UTC)으로 쓰므로 UTC 기준값 하나로 비교하면 KST 문서는 24시간이 아니라 33시간 창이 된다.
    db = Db()
    AzureSystemSource(workspace_id="w", scope="/s", credential=None, db=db).cosmos_quality(datetime(2026, 12, 3, tzinfo=UTC))
    fields = {"applications": "c.updated_at", "loans": "c.updated_at", "alerts": "c.collections.at",
              "consents": "n.at", "grievances": "c.reply.at"}
    for name, field in fields.items():
        [call] = db.containers[name].calls
        assert call["parameters"] == [{"name": "@since", "value": "2026-12-03T09:00:00+09:00"},
                                      {"name": "@since_utc", "value": "2026-12-03T00:00:00+00:00"}]
        assert f"({field} >= @since AND ENDSWITH({field}, '+09:00'))" in call["query"], name
        assert f"({field} >= @since_utc AND NOT ENDSWITH({field}, '+09:00'))" in call["query"], name


def test_has_run_ignores_null_assessment_run():
    # 새 신청서는 "assessment_run": null로 시작하고 Cosmos에서 IS_DEFINED(null)은 true다.
    db = Db()
    AzureSystemSource(workspace_id="w", scope="/s", credential=None, db=db).cosmos_quality(datetime(2026, 12, 3, tzinfo=UTC))
    query = db.containers["applications"].calls[0]["query"]
    assert "IS_OBJECT(c.assessment_run) AS has_run" in query and "IS_DEFINED(c.assessment_run)" not in query


def test_translate_logger_is_info():
    # console.main은 import 때 build_deps()를 부르므로 소스로 확인한다.
    text = (ROOT / "src" / "console" / "main.py").read_text(encoding="utf-8")
    assert re.search(r'getLogger\("console\.translate"\)', text) and text.count("setLevel(logging.INFO)") >= 2


def test_manual_logger_is_info():
    # INFO가 아니면 manual_retrieval 커스텀 이벤트가 App Insights로 나가기 전에 버려진다.
    text = (ROOT / "src" / "console" / "main.py").read_text(encoding="utf-8")
    assert 'getLogger("console.manual").setLevel(logging.INFO)' in text
