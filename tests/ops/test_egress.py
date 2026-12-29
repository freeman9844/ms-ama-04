"""ops egress: 탐침 판정(방화벽 로그 대조)·검토 집계·smoke 방화벽 점검(ADR-016)."""
import json

import pytest

from ops import egress
from ops.azcli import OpsError
from ops.egress import (
    EgressResult,
    active_mode,
    check_egress_firewall,
    firewall_query,
    match_row,
    review,
    run_probe,
    verdict,
)

ENV = {
    "AZURE_SUBSCRIPTION_ID": "sub-1",
    "AZURE_RESOURCE_GROUP": "rg-amalend",
    "OPS_JOB_NAME": "job-ops",
    "LOG_ANALYTICS_CUSTOMER_ID": "law-1",
    "FIREWALL_NAME": "azfw-amalend",
    "EGRESS_MODE": "enforced",
}
TEMPLATE = {"containers": [{"name": "ops", "image": "acr.io/eval:t", "env": []}]}
PROBE_TARGETS = [
    ("allow-entra", "https", "https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration"),
    ("deny-https", "https", "https://example.com/"),
    ("deny-http", "http", "http://example.com/"),
    ("deny-dns-tcp", "tcp-dns", "1.1.1.1:53"),
]
ALLOW_ROW = {"Fqdn": "login.microsoftonline.com", "DestinationPort": 443, "Action": "Allow",
             "RuleCollectionGroup": "rcg-allow"}


def deny_rows(action):
    return [
        {"Fqdn": "example.com", "DestinationPort": 443, "Action": action, "RuleCollectionGroup": "rcg-catchall"},
        {"Fqdn": "example.com", "DestinationPort": 80, "Action": action, "RuleCollectionGroup": "rcg-catchall"},
        {"Fqdn": "", "DestinationIp": "1.1.1.1", "DestinationPort": 53, "Action": action,
         "RuleCollectionGroup": "rcg-catchall"},
    ]


def probes(deny_reached):
    return [{"name": n, "kind": k, "target": t, "reached": True if n.startswith("allow-") else deny_reached,
             "detail": ""} for n, k, t in PROBE_TARGETS]


def _failed(v):
    return {c["name"] for c in v["checks"] if not c["ok"]}


# ── 판정 ────────────────────────────────────────────────────────────────

def test_verdict_enforced_passes_when_blocked_and_logged():
    v = verdict("enforced", probes(False), [ALLOW_ROW, *deny_rows("Deny")])
    assert v["passed"] is True and v["mode"] == "enforced" and len(v["checks"]) == 4
    deny = next(c for c in v["checks"] if c["name"] == "deny-dns-tcp")
    assert (deny["reached"], deny["fw_action"], deny["fw_group"]) == (False, "Deny", "rcg-catchall")


def test_verdict_enforced_fails_when_deny_target_reached():
    v = verdict("enforced", probes(True), [ALLOW_ROW, *deny_rows("Deny")])
    assert not v["passed"] and _failed(v) == {"deny-https", "deny-http", "deny-dns-tcp"}


def test_verdict_enforced_fails_when_catchall_still_allows():
    # Audit 허용이 Enforced에 남은 경우: 탐침은 막혔다고 보고해도(시간 초과 등) 방화벽 행이 Allow면 실패다.
    v = verdict("enforced", probes(False), [ALLOW_ROW, *deny_rows("Allow")])
    assert _failed(v) == {"deny-https", "deny-http", "deny-dns-tcp"}


def test_verdict_audit_requires_positive_control():
    assert verdict("audit", probes(True), [ALLOW_ROW, *deny_rows("Allow")])["passed"] is True
    assert verdict("audit", probes(False), [ALLOW_ROW, *deny_rows("Allow")])["passed"] is False


def test_verdict_requires_firewall_row():
    v = verdict("enforced", probes(False), [ALLOW_ROW])
    assert not v["passed"]
    assert all(c["reason"] == "방화벽 로그 없음" for c in v["checks"] if c["name"].startswith("deny-"))


def test_verdict_allow_must_hit_allow_group():
    # 허용 목록에서 빠진 목적지는 Audit catch-all이 대신 허용한다. 그 상태로 통과하면 Enforced에서 끊긴다.
    row = ALLOW_ROW | {"RuleCollectionGroup": "rcg-catchall"}
    v = verdict("audit", probes(True), [row, *deny_rows("Allow")])
    assert _failed(v) == {"allow-entra"}


def test_verdict_without_probes_fails():
    assert verdict("enforced", [], [ALLOW_ROW])["passed"] is False


def test_match_row_uses_host_and_port():
    https, http, dns = (p for p in probes(False) if p["name"].startswith("deny-"))
    rows = deny_rows("Deny")
    assert match_row(https, rows) is rows[0] and match_row(http, rows) is rows[1] and match_row(dns, rows) is rows[2]
    assert match_row(https, [rows[0] | {"Fqdn": "EXAMPLE.com", "DestinationPort": "443"}]) is not None
    assert match_row(https, [rows[0] | {"Fqdn": "example.com.evil.test"}]) is None


def test_firewall_query_filters_probe_subnet_and_window():
    # ACA 레플리카는 자기 IP를 링크 로컬(169.254.x)로 보지만 방화벽은 노드 IP를 기록한다. 그래서 서브넷 대역으로 맞춘다.
    q = firewall_query("2026-12-29T01:00:00+00:00", "2026-12-29T01:01:00+00:00")
    for token in ("AZFWApplicationRule", "AZFWNetworkRule", "ipv4_is_in_range(SourceIp, '192.168.4.0/24')",
                  "datetime(2026-12-29T01:00:00Z) - 1m", "datetime(2026-12-29T01:01:00Z) + 5m",
                  "RuleCollectionGroup"):
        assert token in q, token
    assert "SourceIp ==" not in q
    # KQL datetime()에는 UTC Z 형식만 넣는다(오프셋·naive 시각도 UTC로 정규화).
    q2 = firewall_query("2026-12-29T10:00:00+09:00", "2026-12-29T01:01:00")
    assert "datetime(2026-12-29T01:00:00Z)" in q2 and "datetime(2026-12-29T01:01:00Z)" in q2


@pytest.mark.parametrize("bad", ["192.168.4.0/24' or 1==1 //", "", "not-a-cidr"])
def test_firewall_query_rejects_non_cidr_subnet(bad):
    with pytest.raises(OpsError):
        firewall_query("2026-12-29T01:00:00+00:00", "2026-12-29T01:01:00+00:00", subnet=bad)


def test_firewall_query_rejects_non_iso_time():
    with pytest.raises(OpsError):
        firewall_query("2026-12-29T01:00:00') | take 1 //", "2026-12-29T01:01:00+00:00")


# ── 방화벽 점검(smoke) ─────────────────────────────────────────────────

def _fw(state="Succeeded", ip="192.168.8.4"):
    return json.dumps({"state": state, "ip": ip})


@pytest.mark.parametrize("mode", ["standby", "off", None])
def test_check_egress_firewall_skips_when_not_routed(mode, fake_runner):
    env = {k: v for k, v in ENV.items() if k != "EGRESS_MODE"} | ({"EGRESS_MODE": mode} if mode else {})
    runner = fake_runner(env)
    assert check_egress_firewall(runner, env) is None and runner.calls == []
    assert active_mode(env) == (mode or "standby")


def test_check_egress_firewall_reports_name_ip_mode(fake_runner):
    runner = fake_runner(ENV).on("az", "resource", "show", results=[_fw()])
    assert check_egress_firewall(runner, ENV) == "azfw-amalend 192.168.8.4 (enforced)"
    [call] = runner.calls
    assert "azfw-amalend" in call and "Microsoft.Network/azureFirewalls" in call and call[-2:] == ["--subscription",
                                                                                                    "sub-1"]


def test_check_egress_firewall_rejects_wrong_ip(fake_runner):
    runner = fake_runner(ENV).on("az", "resource", "show", results=[_fw(ip="192.168.8.5")])
    with pytest.raises(OpsError, match="EGRESS_MODE standby"):
        check_egress_firewall(runner, ENV)


def test_check_egress_firewall_rejects_not_succeeded(fake_runner):
    runner = fake_runner(ENV).on("az", "resource", "show", results=[_fw(state="Updating")])
    with pytest.raises(OpsError, match="Updating"):
        check_egress_firewall(runner, ENV)


def test_check_egress_firewall_rejects_missing_firewall(fake_runner):
    env = ENV | {"FIREWALL_NAME": ""}
    with pytest.raises(OpsError, match="EGRESS_MODE standby"):
        check_egress_firewall(fake_runner(env), env)
    runner = fake_runner(ENV).on("az", "resource", "show", results=[OpsError("ResourceNotFound")])
    with pytest.raises(OpsError, match="EGRESS_MODE standby"):
        check_egress_firewall(runner, ENV)


# ── 탐침 실행 ──────────────────────────────────────────────────────────

@pytest.fixture
def probe_runner(fake_runner):
    class ProbeRunner(fake_runner):
        """Job 결과 조회(ContainerAppConsoleLogs_CL)와 방화벽 조회(AZFW*)를 쿼리 내용으로 나눈다."""

        def __init__(self, env, fw_results, payload):
            super().__init__(env)
            self.fw_results = list(fw_results)
            self.payload = payload
            self.on("az", "resource", "show", results=[_fw()])
            self.on("az", "containerapp", "job", "show", results=[json.dumps(TEMPLATE)])
            self.on("az", "containerapp", "job", "execution", "show", results=["Succeeded\n"])

        def __call__(self, args, *, stream=False):
            args = list(args)
            if args[:4] == ["az", "monitor", "log-analytics", "query"]:
                self.calls.append(args)
                query = args[args.index("--analytics-query") + 1]
                if "AZFW" in query:
                    rows = self.fw_results.pop(0) if len(self.fw_results) > 1 else self.fw_results[0]
                    return json.dumps(rows)
                line = f"2026-12-29T01:01:00Z stdout F EGRESSRESULT {json.dumps(self.payload)}"
                return json.dumps([{"Log_s": line}])
            return super().__call__(args, stream=stream)

    return ProbeRunner


PAYLOAD = {"source_ip": "192.168.4.20", "started": "2026-12-29T01:00:00+00:00",
           "finished": "2026-12-29T01:01:00+00:00", "probes": probes(False)}


@pytest.fixture(autouse=True)
def started(monkeypatch):
    bodies = []
    monkeypatch.setattr("ops.jobs.rest_post", lambda az, url, body: bodies.append(body) or {"name": "job-ops-1"})
    return bodies


def test_run_probe_polls_until_rows(tmp_path, started, probe_runner):
    sleeps = []
    runner = probe_runner(ENV, [[], [ALLOW_ROW], [ALLOW_ROW, *deny_rows("Deny")]], PAYLOAD)
    result = run_probe(runner, sleep=sleeps.append, out_root=tmp_path)
    assert isinstance(result, EgressResult) and result.result["verdict"]["passed"] is True
    assert sleeps.count(30) == 2  # 방화벽 행 재조회 대기(fw_wait)
    env = {e["name"]: e["value"] for e in started[0]["containers"][0]["env"]}
    assert env == {"OPS_TASK": "egress-probe"}
    saved = json.loads((result.out_dir / "probe.json").read_text(encoding="utf-8"))
    assert result.out_dir.parent == tmp_path and result.out_dir.name.startswith("egress-probe-")
    assert saved["job"]["execution"] == "job-ops-1" and saved["job"]["source_ip"] == "192.168.4.20"
    assert len(saved["rows"]) == 4 and saved["verdict"]["passed"] is True
    # 방화벽 점검이 Job 시작보다 먼저다(경로만 있고 방화벽이 없으면 Job도 토큰을 못 받는다).
    assert runner.index("az", "resource", "show") < runner.index("az", "containerapp", "job", "show")


def test_run_probe_fails_after_fw_limit_without_rows(tmp_path, probe_runner):
    sleeps = []
    result = run_probe(probe_runner(ENV, [[]], PAYLOAD), sleep=sleeps.append, fw_limit=3, out_root=tmp_path)
    assert result.result["verdict"]["passed"] is False and sleeps.count(30) == 2
    assert (result.out_dir / "probe.json").is_file()


def test_run_probe_rejects_inactive_mode(fake_runner):
    env = ENV | {"EGRESS_MODE": "standby"}
    runner = fake_runner(env)
    with pytest.raises(OpsError, match="audit"):
        run_probe(runner, sleep=lambda s: None)
    assert runner.commands("az") == []


def test_run_probe_matches_rows_by_subnet_not_replica_ip(tmp_path, probe_runner):
    # 라이브(2026-12-29): 레플리카가 본 IP는 169.254.39.120, 방화벽 행의 SourceIp는 노드 IP 192.168.4.232였다.
    runner = probe_runner(ENV, [[ALLOW_ROW, *deny_rows("Deny")]], PAYLOAD | {"source_ip": "169.254.39.120"})
    result = run_probe(runner, sleep=lambda s: None, out_root=tmp_path)
    assert result.result["verdict"]["passed"] is True
    assert result.result["job"]["source_ip"] == "169.254.39.120"
    fw_queries = [c[c.index("--analytics-query") + 1] for c in runner.commands("az", "monitor", "log-analytics", "query")
                  if "AZFW" in c[c.index("--analytics-query") + 1]]
    assert fw_queries and all("'192.168.4.0/24'" in q and "169.254" not in q for q in fw_queries)


# ── 검토 ───────────────────────────────────────────────────────────────

def test_review_groups_by_subnet_and_destination(tmp_path, fake_runner):
    rows = [
        {"SourceIp": "192.168.4.7", "Destination": "pypi.org", "DestinationPort": "443", "Action": "Allow",
         "count_": "2", "first_seen": "2026-12-29T01:00:00Z", "last_seen": "2026-12-29T02:00:00Z"},
        {"SourceIp": "192.168.4.9", "Destination": "pypi.org", "DestinationPort": "443", "Action": "Allow",
         "count_": "3", "first_seen": "2026-12-29T00:30:00Z", "last_seen": "2026-12-29T01:30:00Z"},
        {"SourceIp": "192.168.0.12", "Destination": "1.1.1.1", "DestinationPort": "53", "Action": "Deny",
         "count_": "1", "first_seen": "2026-12-29T03:00:00Z", "last_seen": "2026-12-29T03:00:00Z"},
        {"SourceIp": "10.0.0.5", "Destination": "example.com", "DestinationPort": "80", "Action": "Allow",
         "count_": "4", "first_seen": "2026-12-29T04:00:00Z", "last_seen": "2026-12-29T04:00:00Z"},
    ]
    runner = fake_runner(ENV).on("az", "monitor", "log-analytics", "query", results=[json.dumps(rows)])
    result = review(runner, hours=6, out_root=tmp_path)
    body = result.result
    assert body["hours"] == 6 and body["total"] == 10
    assert body["rows"] == [
        {"subnet": "snet-apps-int", "destination": "pypi.org", "port": 443, "action": "Allow", "count": 5,
         "first": "2026-12-29T00:30:00Z", "last": "2026-12-29T02:00:00Z"},
        {"subnet": "other", "destination": "example.com", "port": 80, "action": "Allow", "count": 4,
         "first": "2026-12-29T04:00:00Z", "last": "2026-12-29T04:00:00Z"},
        {"subnet": "snet-agents", "destination": "1.1.1.1", "port": 53, "action": "Deny", "count": 1,
         "first": "2026-12-29T03:00:00Z", "last": "2026-12-29T03:00:00Z"},
    ]
    [query_call] = runner.commands("az", "monitor", "log-analytics", "query")
    query = query_call[query_call.index("--analytics-query") + 1]
    assert "ago(6h)" in query and "rcg-catchall" in query and "Deny" in query
    # first·last는 KQL 예약어라 열 이름으로 쓰면 구문 오류다(라이브 SYN0002).
    assert "first =" not in query and "last =" not in query and "first_seen" in query and "last_seen" in query
    assert query_call[query_call.index("-w") + 1] == "law-1"
    saved = json.loads((result.out_dir / "review.json").read_text(encoding="utf-8"))
    assert saved == body and result.out_dir.name.startswith("egress-review-")


@pytest.mark.parametrize("hours", [0, -1, 721])
def test_review_rejects_out_of_range_hours(hours, fake_runner):
    with pytest.raises(OpsError):
        review(fake_runner(ENV), hours=hours)


def test_review_without_workspace_fails(fake_runner):
    env = {k: v for k, v in ENV.items() if k != "LOG_ANALYTICS_CUSTOMER_ID"}
    with pytest.raises(OpsError, match="LOG_ANALYTICS_CUSTOMER_ID"):
        review(fake_runner(env))


def test_result_prefix_matches_job_side():
    # ops는 opsjob을 import하지 않는다. 같은 문자열 상수를 양쪽에 둔다.
    from opsjob import egress as job_egress

    assert egress.RESULT_PREFIX == job_egress.RESULT_PREFIX
    assert egress.FIREWALL_IP == job_egress.FIREWALL_IP
