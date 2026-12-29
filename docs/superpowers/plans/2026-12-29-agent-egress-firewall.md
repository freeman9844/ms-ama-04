# 에이전트 Egress 방화벽 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `snet-apps-int`·`snet-agents`의 인터넷 송신을 Azure Firewall Basic로 보내고, 시나리오에 필요한 FQDN만 허용한다. 나머지는 Audit에서 관찰한 뒤 Enforced에서 막는다.

**Architecture:** VNet에 방화벽 서브넷 두 개와 경로 테이블 `rt-egress`(0.0.0.0/0 → `192.168.8.4`)를 둔다. 경로 연결 여부와 catch-all `action`은 `EGRESS_MODE`(`off`·`standby`·`audit`·`enforced`)로 정한다. 허용 목록은 Firewall Policy 애플리케이션 규칙(`rcg-allow`)에 두고, 우선순위가 가장 낮은 `rcg-catchall`의 action만 모드에 따라 Allow/Deny로 바꾼다. 검증은 job-ops가 허용·차단 탐침을 돌리고, 운영자 PC가 방화벽 로그와 대조해 판정한다.

**Tech Stack:** Bicep(`Microsoft.Network/azureFirewalls@2024-05-01`, `firewallPolicies`, `routeTables`), PSRule 기반 `tests/infra`, Python 3.12(`src/opsjob`, `src/ops`), pytest, Azure CLI(`az monitor log-analytics query`), azd

**Spec:** `docs/superpowers/specs/2026-12-29-agent-egress-firewall-design.md`

## Global Constraints

- 파일은 CRLF, UTF-8(BOM 없음)이다. 편집은 기존 줄바꿈을 유지한다.
- Python은 `.venv\Scripts\python.exe`로 실행한다. 린트는 `ruff check src tests`다.
- 인프라 테스트는 `$env:RUN_INFRA_TESTS='1'` 후 `.venv\Scripts\python.exe -m pytest tests/infra -q`로 돈다(pwsh·PSRule 필요). CI는 `infra-tests.yml`이 `infra/**` 변경 PR에서 돌린다.
- 모든 최상위 리소스는 `tags` 파라미터를 받는다(`Control: Yes` 테스트).
- 서브넷 주소: `AzureFirewallSubnet` `192.168.8.0/26`, `AzureFirewallManagementSubnet` `192.168.8.64/26`. 방화벽 사설 IP 상수는 `192.168.8.4`다.
- 원본 주소: `snet-apps-int` `192.168.4.0/24`, `snet-agents` `192.168.0.0/24`
- 이름: `azfw-<env>`, `afwp-<env>`, `pip-azfw-<env>`, `pip-azfw-mgmt-<env>`, `rt-egress`, `rcg-allow`(우선순위 200), `rcg-catchall`(우선순위 65000), `alert-egress-denied`, `alert-egress-firewall-health`
- `EGRESS_MODE` 기본값은 `standby`다. 허용값 외의 값은 배포에서 실패한다(`@allowed`).
- `ops`는 `opsjob`을 import하지 않는다. 결과 접두어는 양쪽에 같은 문자열 상수로 둔다(`EGRESSRESULT`).
- 허용 목록에 금지 와일드카드를 넣지 않는다: `*`, 접미사 `.windows.net`·`.azure.com`·`.azure.net` 와일드카드(예외: 정확히 `*.identity.azure.net`, `*.login.microsoftonline.com`, `*.login.microsoft.com`)
- 라이브 환경 `rg-amalend`를 깨지 않는다. 경로 연결(`audit`)은 `standby` provision이 성공하고 방화벽 IP를 확인한 뒤에만 한다.
- PR 흐름: 브랜치 `feat/agent-egress-firewall` → PR → CI(Tests + Infra Tests) 녹색 → squash 병합

## Review Focus

1. **방화벽 로그 수집 지연:** AZFW 행은 수 분 늦게 들어온다. 탐침 직후 조회하면 행이 없어 차단을 증명하지 못한다. 판정 전에 행을 다시 조회해야 하고, 시간이 다 되면 "로그 없음"으로 실패해야 한다(오판으로 통과하면 안 됨). → Task 5 `test_verdict_requires_firewall_row`, `test_run_probe_polls_until_rows`
2. **경로를 먼저 붙이면 송신이 끊김:** 방화벽이 없거나 IP가 `192.168.8.4`가 아닌 상태에서 `audit`·`enforced`로 운영하면 모든 앱의 Entra 토큰이 실패한다. smoke가 이 상태를 안내 문구와 함께 실패로 보고해야 한다. → Task 5 `test_check_egress_firewall_*`
3. **Audit 허용이 Enforced에 남음:** 증분 배포는 지우지 않으므로, 모드 전환 뒤에도 catch-all이 Allow로 남는 일이 없어야 한다. → Task 2 `test_catchall_action_follows_mode`(같은 리소스의 action만 바뀜)
4. **웹 포트가 네트워크 규칙에서 먼저 허용됨:** 네트워크 규칙은 애플리케이션 규칙보다 먼저 처리된다. catch-all 네트워크 규칙에 TCP 80·443이 들어가면 FQDN 로그도, 허용 목록 판정도 사라진다. → Task 2 `test_catchall_network_excludes_web_ports`
5. **사설 PE 트래픽이 방화벽으로 우회:** `0.0.0.0/0` 외의 경로를 넣거나 다른 서브넷에 경로를 붙이면 PE·APIM·App Gateway 경로가 바뀐다. 두 서브넷 외에는 경로가 없어야 한다. → Task 1 `test_route_table_only_on_two_subnets`

---

### Task 1: `EGRESS_MODE` 파라미터, 방화벽 서브넷, 경로 테이블

**Files:**
- Modify: `infra/main.bicepparam`(36행 근처), `infra/main.bicep`(param 약 100~112행, resources 호출 약 196~200행)
- Modify: `infra/resources.bicep`(param 4~56행, `names` 60~111행, `module network` 171행)
- Modify: `infra/modules/network.bicep`
- Modify: `infra/tests/open.bicepparam`, `infra/tests/variant.bicepparam`
- Test: `tests/infra/test_network.py`

**Interfaces:**
- Produces: `infra/main.bicep`·`infra/resources.bicep` 파라미터 `egressMode string`(`@allowed(['off','standby','audit','enforced'])`, 기본 `'standby'`). `main.bicepparam`은 `readEnvironmentVariable('EGRESS_MODE', 'standby')`를 넘긴다.
- Produces: `network.bicep` 파라미터 `egressMode string`, 출력 `subnetIds`에 `AzureFirewallSubnet`·`AzureFirewallManagementSubnet` 키가 추가된다.
- Produces: `resources.bicep` 상수 `var firewallPrivateIp = '192.168.8.4'`. `network.bicep`에는 파라미터 `firewallPrivateIp string`으로 넘긴다.
- 테스트 변형: `closed`는 기본(`standby`), `opened`는 `open.bicepparam`의 `param egressMode = 'audit'`, `variant`는 `param egressMode = 'enforced'`

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/infra/test_network.py`)

```python
FIREWALL_SUBNETS = {"AzureFirewallSubnet": "192.168.8.0/26", "AzureFirewallManagementSubnet": "192.168.8.64/26"}
ROUTED = {"snet-apps-int", "snet-agents"}

# test_subnets_and_delegations: 기대 집합에 방화벽 서브넷 2개를 더한다(7개).
# test_every_subnet_has_owned_nsg: 방화벽 서브넷은 NSG를 붙일 수 없으므로 networkSecurityGroup이 없어야 한다.

def test_firewall_subnets(closed):
    subnets = _subnets(closed)
    for name, prefix in FIREWALL_SUBNETS.items():
        assert subnets[name]["addressPrefix"] == prefix
        assert "networkSecurityGroup" not in subnets[name]
        assert subnets[name]["delegations"] == []

def test_route_table_default_route(closed):
    rt = closed.one("Microsoft.Network/routeTables", "rt-egress")
    assert rt["properties"]["disableBgpRoutePropagation"] is True
    routes = [r["properties"] for r in rt["properties"]["routes"]]
    assert routes == [{"addressPrefix": "0.0.0.0/0", "nextHopType": "VirtualAppliance", "nextHopIpAddress": "192.168.8.4"}]

def test_standby_attaches_no_route(closed):
    assert all("routeTable" not in p for p in _subnets(closed).values())

@pytest.mark.parametrize("fixture", ["opened", "variant"])  # audit, enforced
def test_route_table_only_on_two_subnets(fixture, request):
    subnets = _subnets(request.getfixturevalue(fixture))
    routed = {n for n, p in subnets.items() if "routeTable" in p}
    assert routed == ROUTED
    assert all(subnets[n]["routeTable"]["id"].endswith("/routeTables/rt-egress") for n in ROUTED)

def test_azd_params_egress_mode(expand_azd):
    assert expand_azd({"AZURE_ENV_NAME": "amatest"}).root_parameters()["egressMode"] == "standby"
    assert expand_azd({"AZURE_ENV_NAME": "amatest", "EGRESS_MODE": "audit"}).root_parameters()["egressMode"] == "audit"

def test_off_mode_keeps_subnets_without_route_table(expand_azd):
    exp = expand_azd({"AZURE_ENV_NAME": "amatest", "EGRESS_MODE": "off"})
    assert set(FIREWALL_SUBNETS) <= set(_subnets(exp))
    assert exp.of_type("Microsoft.Network/routeTables") == []
```

- [ ] **Step 2: 실패 확인**

Run: `$env:RUN_INFRA_TESTS='1'; .venv\Scripts\python.exe -m pytest tests/infra/test_network.py -q`
Expected: 새 테스트와 서브넷 집합 테스트가 FAIL(`AzureFirewallSubnet` 없음, `egressMode` 없음)

- [ ] **Step 3: 구현**

- `network.bicep`
  - `subnets` 배열에 방화벽 서브넷 두 개를 추가한다(`nsg: ''`, `delegation: ''`). VNet 서브넷 속성은 `empty(s.nsg)`이면 `networkSecurityGroup`을 생략한다(`union`으로 조건부 속성).
  - `routeTable` 리소스 `rt-egress`는 `egressMode != 'off'`일 때 만든다.
  - `snet-apps-int`·`snet-agents`만, `egressMode`가 `audit`·`enforced`일 때 `routeTable: { id: rt.id }`를 붙인다.
  - 상단 주석을 서브넷 7개로 고치고, 방화벽 서브넷에 NSG가 없는 이유를 한 줄로 단다.
- 파라미터 경로는 `rulesStoreEnabled` 전달 방식을 따른다.

- [ ] **Step 4: 통과 확인**

Run: `$env:RUN_INFRA_TESTS='1'; .venv\Scripts\python.exe -m pytest tests/infra/test_network.py -q`
Expected: PASS. 이어서 `tests/infra` 전체를 돌려 다른 회귀가 없는지 본다.

- [ ] **Step 5: 커밋**

```bash
git add infra tests/infra
git commit -m "feat(infra): EGRESS_MODE, firewall subnets and rt-egress"
```

---

### Task 2: 방화벽 모듈(정책·허용 목록·catch-all·진단·경보)

**Files:**
- Create: `infra/modules/egress-firewall.bicep`
- Modify: `infra/resources.bicep`(`names`에 `azfw`·`afwp`·`pipAzfw`·`pipAzfwMgmt`. `opsInsights` 뒤에 모듈 호출. 출력 `FIREWALL_NAME`)
- Modify: `infra/main.bicep`(출력 `FIREWALL_NAME`·`EGRESS_MODE`)
- Test: `tests/infra/test_egress_firewall.py`

**Interfaces:**
- Consumes: Task 1의 `subnetIds['AzureFirewallSubnet']`·`['AzureFirewallManagementSubnet']`, `egressMode`, `firewallPrivateIp`. `monitoring.outputs.lawId`·`lawCustomerId`, `opsInsights.outputs.actionGroupId`
- Produces: 모듈 파라미터 `name, policyName, pipName, mgmtPipName, location, tags, mode('standby'|'audit'|'enforced'), firewallSubnetId, managementSubnetId, appsIntPrefix, agentsPrefix, lawId, lawCustomerId, actionGroupId`. 출력 `name`, `id`, `privateIp`
- Produces: azd 출력 `FIREWALL_NAME`(`off`면 `''`), `EGRESS_MODE`. Task 5가 `get_env`로 읽는다.

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/infra/test_egress_firewall.py`)

```python
APPS, AGENTS = "192.168.4.0/24", "192.168.0.0/24"
ALLOW = {  # (컬렉션, 규칙) -> (원본, FQDN)
    ("platform", "entra-identity"): ({APPS, AGENTS}, {"login.microsoftonline.com", "*.login.microsoftonline.com",
                                                      "*.login.microsoft.com", "*.identity.azure.net"}),
    ("platform", "aca-platform"): ({APPS}, {"mcr.microsoft.com", "*.data.mcr.microsoft.com",
                                            "packages.aks.azure.com", "acs-mirror.azureedge.net"}),
    ("app", "app-insights"): ({APPS}, {"koreacentral-0.in.applicationinsights.azure.com",
                                       "koreacentral.livediagnostics.monitor.azure.com"}),
    ("app", "arm"): ({APPS}, {"management.azure.com"}),
    ("app", "log-query"): ({APPS}, {"api.loganalytics.io"}),
    ("app", "sandbox-dataplane"): ({APPS}, {"management.koreacentral.azuredevcompute.io"}),
}
# ("platform", "law-ingest"): 원본 {APPS}, FQDN은 정확히 2개. <customerId>.ods.opinsights.azure.com, <customerId>.oms.opinsights.azure.com이고 와일드카드가 없다.

def test_firewall_basic_with_management_ip(closed): ...
    # sku {name: AZFW_VNet, tier: Basic}, ipConfigurations[0] 서브넷이 AzureFirewallSubnet, managementIpConfiguration 서브넷이 AzureFirewallManagementSubnet
    # 정책 sku.tier == Basic, threatIntelMode == Alert. 공용 IP 2개 모두 Standard/Static
def test_allowlist_exact(variant): ...        # rcg-allow 애플리케이션 규칙 == ALLOW + law-ingest, 모두 protocols [{Https, 443}], action Allow, priority 200
def test_allowlist_has_no_forbidden_wildcards(variant): ...  # Global Constraints의 금지 규칙
@pytest.mark.parametrize(("fixture", "action"), [("closed", "Allow"), ("opened", "Allow"), ("variant", "Deny")])
def test_catchall_action_follows_mode(fixture, action, request): ...
    # rcg-catchall priority 65000, 컬렉션 catchall-web·catchall-net 둘 다 action == 기대값, 원본 {APPS, AGENTS}
    # catchall-web 규칙 any-web: targetFqdns ['*'], protocols Http:80, Https:443
def test_catchall_network_excludes_web_ports(closed): ...
    # TCP 규칙 any-non-web-tcp의 destinationPorts == ['1-79','81-442','444-65535'], 규칙 any-udp-icmp는 UDP·ICMP와 '*'
    # TCP를 포함한 규칙 중 80·443을 덮는 범위가 없다
def test_catchall_depends_on_allow_group(closed): ...  # 같은 정책의 RCG PUT이 겹치면 실패하므로 순서대로 둔다
def test_firewall_diagnostics_dedicated(closed): ...   # AZFWApplicationRule·AZFWNetworkRule·AZFWThreatIntel, logAnalyticsDestinationType Dedicated
@pytest.mark.parametrize(("fixture", "severity"), [("closed", 3), ("opened", 3), ("variant", 2)])
def test_denied_alert_severity(fixture, severity, request): ...
    # alert-egress-denied: windowSize PT15M, 쿼리에 AZFWApplicationRule, AZFWNetworkRule, 'rcg-catchall', 'Deny', 열 Fqdn·SourceIp·RuleCollectionGroup이 있음
def test_firewall_health_alert(closed): ...   # metricAlerts alert-egress-firewall-health: severity 1, metric FirewallHealth, LessThan 90
def test_off_mode_has_no_firewall(expand_azd): ...
    # EGRESS_MODE=off: azureFirewalls·firewallPolicies·publicIPAddresses(pip-azfw*)·alert-egress-*가 없다. root 출력 FIREWALL_NAME == ''
```

- [ ] **Step 2: 실패 확인**

Run: `$env:RUN_INFRA_TESTS='1'; .venv\Scripts\python.exe -m pytest tests/infra/test_egress_firewall.py -q`
Expected: FAIL(`azureFirewalls` 없음)

- [ ] **Step 3: 구현**

- 허용 목록은 모듈 안 `var` 배열 하나로 두고 규칙마다 용도 주석을 단다(설계 문서 표와 같은 순서).
- catch-all action은 `mode == 'enforced' ? 'Deny' : 'Allow'`다.
- 방화벽 사설 IP는 Azure가 서브넷 첫 주소를 준다. 모듈 출력 `privateIp`는 `ipConfigurations[0].properties.privateIPAddress`다.
- 경보 쿼리는 `project TimeGenerated, SourceIp, Fqdn, DestinationIp, DestinationPort, Action, RuleCollectionGroup, Rule`로 열을 남긴다. Action Group은 `empty(actionGroupId) ? [] : [actionGroupId]`다.
- `resources.bicep` 호출은 `if (egressMode != 'off')`로 감싼다. `FIREWALL_NAME` 출력은 `egressMode == 'off' ? '' : names.azfw`다.

- [ ] **Step 4: 통과 확인**

Run: `$env:RUN_INFRA_TESTS='1'; .venv\Scripts\python.exe -m pytest tests/infra -q`
Expected: 전체 PASS(Control 태그 테스트 포함)

- [ ] **Step 5: 커밋**

```bash
git add infra tests/infra
git commit -m "feat(infra): Azure Firewall Basic egress allowlist with audit/enforced catch-all"
```

---

### Task 3: Job 측 탐침(`OPS_TASK=egress-probe`)

**Files:**
- Create: `src/opsjob/egress.py`
- Modify: `src/opsjob/__main__.py`(`RULES_TASKS` 분기 뒤에 `egress-probe` 분기)
- Test: `tests/opsjob/test_egress_job.py`

**Interfaces:**
- Produces(`src/opsjob/egress.py`):
  - `RESULT_PREFIX = "EGRESSRESULT"`
  - `@dataclass(frozen=True) class Probe: name: str; kind: Literal["https","http","tcp-dns"]; target: str`
  - `PROBES: tuple[Probe, ...]` = `allow-entra`(https, `https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration`), `deny-https`(https, `https://example.com/`), `deny-http`(http, `http://example.com/`), `deny-dns-tcp`(tcp-dns, `1.1.1.1:53`)
  - `http_reached(status: int, body: str) -> bool`: 200~399이고 body에 `"Action: Deny"`가 없으면 True. 470은 False
  - `run_one(probe: Probe, *, timeout: float = 10.0) -> dict` → `{"name","kind","target","reached": bool,"detail": str}`. 예외는 잡아 `reached False`, `detail`에 예외 이름과 메시지를 남긴다. 리디렉션은 따르지 않는다(`http.client` 직접 사용). https는 기본 `ssl.create_default_context()`로 검증한다. tcp-dns는 `example.com` A 질의를 TCP로 보내고, 응답 ID가 같으면 True다.
  - `source_ip(gateway: str = "192.168.8.4") -> str`: UDP 소켓 `connect` 후 `getsockname()[0]`
  - `main_egress(environ: Mapping[str, str], *, run=run_one, now=lambda: datetime.now(UTC), out=print) -> int`: `EGRESSRESULT {"source_ip","started","finished","probes":[...]}`(ISO 8601 UTC) 한 줄을 찍고 0을 돌려준다. 판정은 클라이언트가 한다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_http_reached_rules():
    assert http_reached(200, "<html>") and http_reached(301, "")
    assert not http_reached(470, "Action: Deny. Reason: No rule matched.")
    assert not http_reached(200, "HTTP request from 192.168.4.9:5 to example.com:80. Action: Deny.")
    assert not http_reached(500, "")

def test_probes_cover_allow_and_three_deny_paths():
    assert [p.name for p in PROBES] == ["allow-entra", "deny-https", "deny-http", "deny-dns-tcp"]

def test_run_one_reports_exception_as_not_reached(monkeypatch):  # https 연결이 ConnectionResetError
    r = run_one(Probe("deny-https", "https", "https://example.com/"))
    assert r["reached"] is False and "ConnectionResetError" in r["detail"]

def test_main_egress_prints_one_result_line(monkeypatch):
    lines = []
    monkeypatch.setattr(egress, "source_ip", lambda gateway="192.168.8.4": "192.168.4.20")
    rc = main_egress({}, run=lambda p, **_: {"name": p.name, "reached": p.name == "allow-entra"}, out=lines.append)
    assert rc == 0 and len(lines) == 1 and lines[0].startswith("EGRESSRESULT ")
    body = json.loads(lines[0].removeprefix("EGRESSRESULT "))
    assert body["source_ip"] == "192.168.4.20" and len(body["probes"]) == 4

def test_main_dispatches_egress_task(monkeypatch):  # opsjob.__main__.main(), OPS_TASK=egress-probe → egress.main_egress 호출
```

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/opsjob/test_egress_job.py -q`
Expected: FAIL(`opsjob.egress` 없음)

- [ ] **Step 3: `src/opsjob/egress.py` 구현과 `__main__` 분기 추가**(표준 라이브러리만 쓴다)

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/opsjob -q; .venv\Scripts\ruff.exe check src/opsjob tests/opsjob`
Expected: PASS, 린트 오류 0

- [ ] **Step 5: 커밋**

```bash
git add src/opsjob tests/opsjob
git commit -m "feat(opsjob): egress-probe task"
```

---

### Task 4: 클라이언트 판정·검토·smoke 방화벽 점검과 CLI

**Files:**
- Create: `src/ops/egress.py`
- Modify: `src/ops/cli.py`(sandbox 하위 명령 뒤 parser, 분기, smoke 분기 197~202행)
- Test: `tests/ops/test_egress.py`, `tests/ops/test_cli.py`(egress 분기 한두 개)

**Interfaces:**
- Consumes: Task 2의 azd 출력 `EGRESS_MODE`, `FIREWALL_NAME`. 기존 `OPS_JOB_NAME`, `AZURE_RESOURCE_GROUP`, `LOG_ANALYTICS_CUSTOMER_ID`. Task 3의 `EGRESSRESULT` JSON
- Consumes: `ops.jobs.start_job/wait_status/result_line/log_hint`, `ops.azdenv.get_env`, `ops.azcli.subscription_runner/OpsError/Runner`, `ops.sandbox_probe.REPORTS`
- Produces(`src/ops/egress.py`):
  - `RESULT_PREFIX = "EGRESSRESULT"`, `FIREWALL_IP = "192.168.8.4"`, `SUBNETS = {"snet-apps-int": "192.168.4.0/24", "snet-agents": "192.168.0.0/24"}`
  - `@dataclass(frozen=True) class EgressResult: out_dir: Path; result: dict`
  - `active_mode(env: dict[str, str]) -> str`: `EGRESS_MODE`, 없으면 `"standby"`
  - `check_egress_firewall(az: Runner, env: dict[str, str]) -> str | None`: 모드가 `audit`·`enforced`가 아니면 None. 아니면 `az network firewall show`로 `provisioningState`와 `ipConfigurations[0].privateIPAddress`를 읽는다. `Succeeded`·`192.168.8.4`가 아니면 OpsError(안내: "`azd env set EGRESS_MODE standby` 후 `azd provision`으로 경로를 먼저 떼고 방화벽을 확인하세요"). 정상이면 `"<이름> <IP> (<모드>)"`
  - `firewall_query(source_ip: str, start: str, end: str) -> str`: KQL. `AZFWApplicationRule`과 `AZFWNetworkRule`을 union하고 `SourceIp == source_ip`, `TimeGenerated between (start-1m .. end+5m)`로 거른다. 열은 `Fqdn, DestinationIp, DestinationPort, Protocol, Action, RuleCollectionGroup, Rule`이다.
  - `match_row(probe: dict, rows: list[dict]) -> dict | None`: https·http는 대상 호스트 = `Fqdn`이고 포트(443/80)가 같은 행, tcp-dns는 `DestinationIp == "1.1.1.1"`·`DestinationPort == 53` 행
  - `verdict(mode: str, probes: list[dict], rows: list[dict]) -> dict` → `{"mode", "passed": bool, "checks": [{"name","reached","fw_action","fw_group","ok","reason"}]}`
    - `allow-*`: reached True, 행 Action Allow, 그룹 `rcg-allow`
    - `deny-*`·audit: reached True(양성 대조), 행 Action Allow, 그룹 `rcg-catchall`
    - `deny-*`·enforced: reached False, 행 Action Deny, 그룹 `rcg-catchall`
    - 행이 없으면 ok False, reason `"방화벽 로그 없음"`
  - `run_probe(runner: Runner, *, sleep=time.sleep, poll_wait=15, poll_limit=40, log_wait=30, log_limit=20, fw_wait=30, fw_limit=20, out_root: Path | None = None) -> EgressResult`: 모드가 `audit`·`enforced`가 아니면 OpsError. 순서는 `check_egress_firewall` → `start_job(..., {"OPS_TASK": "egress-probe"})` → `wait_status` → `result_line` → 모든 탐침에 행이 생길 때까지 `firewall_query`를 `fw_limit`번 재조회 → `verdict` → `ops/reports/egress-probe-<UTC %Y%m%d%H%M%S>/probe.json`(`{"job": {...}, "rows": [...], "verdict": {...}}`)
  - `review(runner: Runner, *, hours: int = 24, out_root: Path | None = None) -> EgressResult`: `rcg-catchall` 행과 `Action == "Deny"` 행을 `subnet`(원본 IP를 `SUBNETS`로 분류, 밖이면 `"other"`), 목적지(`Fqdn`, 없으면 `DestinationIp`), `DestinationPort`, `Action` 기준으로 집계하고 count 내림차순으로 정렬한다. 결과 `{"hours", "total", "rows": [{"subnet","destination","port","action","count","first","last"}]}`를 `egress-review-<UTC>/review.json`에 쓴다.
- CLI
  - `python -m ops egress probe`: verdict를 출력하고, `passed`가 아니면 종료 코드 2
  - `python -m ops egress review [--hours N]`: 상위 20행과 파일 경로를 출력
  - `smoke`는 `ensure_gateway_running` 뒤에 `방화벽 확인: <결과>`를 출력한다. None이면 `"사용 안 함(<모드>)"`이다.

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/ops/test_egress.py`)

```python
ALLOW_ROW = {"Fqdn": "login.microsoftonline.com", "DestinationPort": 443, "Action": "Allow", "RuleCollectionGroup": "rcg-allow"}
def deny_rows(action): return [
    {"Fqdn": "example.com", "DestinationPort": 443, "Action": action, "RuleCollectionGroup": "rcg-catchall"},
    {"Fqdn": "example.com", "DestinationPort": 80, "Action": action, "RuleCollectionGroup": "rcg-catchall"},
    {"Fqdn": "", "DestinationIp": "1.1.1.1", "DestinationPort": 53, "Action": action, "RuleCollectionGroup": "rcg-catchall"}]
def probes(deny_reached): ...  # PROBES 4개 dict, allow-entra reached True, deny-* reached=deny_reached

def test_verdict_enforced_passes_when_blocked_and_logged():
    assert verdict("enforced", probes(False), [ALLOW_ROW, *deny_rows("Deny")])["passed"] is True
def test_verdict_enforced_fails_when_deny_target_reached():
    v = verdict("enforced", probes(True), [ALLOW_ROW, *deny_rows("Deny")])
    assert not v["passed"] and {c["name"] for c in v["checks"] if not c["ok"]} == {"deny-https", "deny-http", "deny-dns-tcp"}
def test_verdict_audit_requires_positive_control():
    assert verdict("audit", probes(True), [ALLOW_ROW, *deny_rows("Allow")])["passed"] is True
    assert verdict("audit", probes(False), [ALLOW_ROW, *deny_rows("Allow")])["passed"] is False
def test_verdict_requires_firewall_row():
    v = verdict("enforced", probes(False), [ALLOW_ROW])
    assert not v["passed"] and all(c["reason"] == "방화벽 로그 없음" for c in v["checks"] if c["name"].startswith("deny-"))
def test_verdict_allow_must_hit_allow_group():  # allow-entra 행이 rcg-catchall이면 실패(허용 목록 누락 감지)
def test_run_probe_polls_until_rows(tmp_path): ...
    # 가짜 runner: get_env는 EGRESS_MODE=enforced, firewall show는 Succeeded/192.168.8.4, job·result_line 정상
    # firewall 쿼리가 처음 두 번 [], 세 번째에 전체 행 → passed, sleep 호출 기록, probe.json 생성
def test_run_probe_fails_after_fw_limit_without_rows(tmp_path): ...  # 끝까지 [] → verdict.passed False(예외 아님), probe.json 남김
def test_run_probe_rejects_inactive_mode(): ...      # EGRESS_MODE=standby → OpsError, 메시지에 'audit'
def test_check_egress_firewall_skips_when_not_routed(): ...   # standby·off → None, az 호출 없음
def test_check_egress_firewall_rejects_wrong_ip(): ...        # 192.168.8.5 → OpsError, 메시지에 'EGRESS_MODE standby'
def test_check_egress_firewall_rejects_not_succeeded(): ...   # Updating → OpsError
def test_review_groups_by_subnet_and_destination(tmp_path): ...
    # 원본 192.168.0.12(agents), 192.168.4.7(apps-int) 행 → subnet 분류, count, 정렬, review.json
```

`tests/ops/test_cli.py`: `egress probe`가 실패 verdict에서 2를 돌려주는 테스트, smoke 출력에 `방화벽 확인:`이 들어가는 테스트(기존 smoke 테스트의 monkeypatch 방식을 따른다).

- [ ] **Step 2: 실패 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/ops/test_egress.py tests/ops/test_cli.py -q`
Expected: FAIL(`ops.egress` 없음)

- [ ] **Step 3: `src/ops/egress.py` 구현, `cli.py` 연결**

- `log_hint`·OpsError 문구는 `rules._run` 방식을 따른다.
- 로그 쿼리는 `result_line`처럼 `az monitor log-analytics query --workspace <customerId> --analytics-query <q> -o json`을 쓴다.

- [ ] **Step 4: 통과 확인**

Run: `.venv\Scripts\python.exe -m pytest tests/ops tests/opsjob -q; .venv\Scripts\ruff.exe check src tests`
Expected: PASS, 린트 오류 0

- [ ] **Step 5: 커밋**

```bash
git add src/ops tests/ops
git commit -m "feat(ops): egress probe verdict, review and smoke firewall check"
```

---

### Task 5: 문서

**Files:**
- Create: `docs/adr/ADR-016-agent-egress-firewall.md`(기존 ADR 형식: 상태·맥락·결정·대안·결과)
- Modify: `docs/adr/README.md`(목록 행), `tests/docs/test_docs.py`(필수 문서 목록에 ADR-016)
- Modify: `docs/limitations.md:301`(열린 과제 → 적용됨. 남은 위험: ARM·Entra는 전역 엔드포인트라 다른 테넌트 리소스로 가는 경로를 FQDN으로 막지 못함, 앱별 구분 없음(서브넷 단위), Agent 서브넷 차단 탐침 없음, Basic은 TLS 검사·IDPS 없음)
- Modify: `docs/security/threat-model.md`(데이터 유출 위협에 송신 허용 목록 통제·증거 추가)
- Modify: `docs/architecture.md`(서브넷 표에 2행: 서브넷 7개, NSG 5개 유지. 166행 "NSG 기본 아웃바운드 허용" 문장. 리소스 표에 방화벽·정책·경로 테이블)
- Modify: `docs/cost-model.md`(Firewall Basic $0.40/h + $0.07/GB + 공용 IP 2개 ≈ 월 $300. "측정 고정비 미포함 추정"으로 표시하고 다음 7일 측정에서 실측으로 바꾼다. 고정비 대비 약 +28%, 끄는 방법 `off`)
- Modify: `docs/runbook/deploy.md`(모드 네 단계 표, 전환·롤백 명령, `ops egress probe|review`, `off` 뒤 남은 리소스 정리: `az network firewall delete`, 정책, 공용 IP 2개, `rt-egress`)
- Modify: `docs/evidence.md` A3(증거 경로 자리: `ops/reports/egress-probe-*`, `egress-review-*`. 실제 값은 Task 6에서 채운다)

- [ ] **Step 1:** ADR-016 작성. 허용 목록 표는 설계 문서 표를 그대로 옮기고, Hosted Agent `egressPolicy`가 prompt agent에 적용되지 않는다는 사실과 B·C 대안의 기각 이유를 남긴다. 재검토 조건: Hosted Agent 전환 시 RAI `egressPolicy`로 이전, 앱별 구분이 필요하면 서브넷 분리, TLS 검사 요건이 생기면 Premium.
- [ ] **Step 2:** 나머지 문서를 갱신한다. 표 셀 안의 `|`는 `\|`로, 범위 물결표는 `\~`로 이스케이프한다.
- [ ] **Step 3: 확인**

Run: `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/docs`
Expected: PASS

- [ ] **Step 4: 커밋 후 PR**

```bash
git add docs tests/docs
git commit -m "docs: ADR-016 agent egress firewall and runbook"
```

`$env:GH_TOKEN = gh auth token -u freeman9844` → `git push -u origin feat/agent-egress-firewall` → `gh pr create -R freeman9844/ms-ama-04` → `gh pr checks <n> --watch`(Tests·Infra Tests 녹색) → `gh pr merge <n> --squash --delete-branch` → `git switch main; git pull`

---

### Task 6: 라이브 롤아웃(`rg-amalend`, 코드 변경 없음)

각 단계의 결과가 기대와 다르면 다음 단계로 가지 않는다. 되돌리기는 `audit`(차단 문제), `standby`(경로 문제) 순서다.

- [ ] **Step 1: eval 이미지 배포**(`opsjob/egress.py` 포함)
  Run: `.venv\Scripts\python.exe -m ops deploy eval`
  Expected: `배포했습니다: eval`
- [ ] **Step 2: standby provision**
  Run: `azd env set EGRESS_MODE standby; azd provision --no-prompt`
  Expected: 성공. `az network firewall show -g rg-amalend -n azfw-<env> --query "{s:provisioningState,ip:ipConfigurations[0].privateIPAddress}"` → `Succeeded`, `192.168.8.4`
- [ ] **Step 3: 서브넷 NSG 확인**
  Run: `az network vnet subnet show ... -n AzureFirewallSubnet --query networkSecurityGroup`(관리 서브넷도)
  Expected: `null`. 테넌트 자동화가 붙였다면 떼고 기록한다(다음 날 다시 확인).
- [ ] **Step 4: audit provision과 즉시 회귀**
  Run: `azd env set EGRESS_MODE audit; azd provision --no-prompt; .venv\Scripts\python.exe -m ops smoke; .venv\Scripts\python.exe -m ops egress probe`
  Expected: smoke 성공(`방화벽 확인: azfw-<env> 192.168.8.4 (audit)`), probe `passed: true`(deny 탐침이 목적지에 닿고 `rcg-catchall` Allow 행이 있음)
- [ ] **Step 5: audit 회귀 관문**: 합성 신청 1건 E2E(`python -m ops load --count 1`), 콘솔 로그인·상세·`/system`, job-wake·job-rules(`python -m ops rules status`), `python -m ops sandbox probe`
  Expected: 모두 전환 전과 같은 결과
- [ ] **Step 6: 24시간 이상 관찰**(밤 포함): 다음 날 `python -m ops egress review --hours 24`, 방화벽 상태, Activity Log(서비스 주체 `da847d8c-…`의 방화벽 작업 여부), 방화벽 서브넷 NSG를 확인한다.
  Expected: `snet-agents` 행이 보인다(Agent 서브넷 경로 동작 증거). 정당한 목적지는 허용 목록 PR로 추가하고(Task 2 테스트 `ALLOW` 갱신 포함), 근거 없는 목적지는 호출 주체를 찾아 기록한다.
- [ ] **Step 7: enforced provision과 검증**
  Run: `azd env set EGRESS_MODE enforced; azd provision --no-prompt; .venv\Scripts\python.exe -m ops smoke; .venv\Scripts\python.exe -m ops egress probe`
  Expected: probe `passed: true`(deny 탐침 3개가 막히고 `rcg-catchall` Deny 행 존재, allow-entra는 `rcg-allow`). 이어서 Step 5 회귀 관문을 다시 통과하고, 전환 전후 24시간 워커 예외 수(App Insights `exceptions`)가 늘지 않아야 한다.
- [ ] **Step 8: 24시간 경보 검토와 기록**: `alert-egress-denied` 발화마다 원인을 남긴다. `docs/runbook/deploy-history.md`(날짜, 모드 전환, 추가한 FQDN, probe·review 경로)와 `docs/evidence.md` A3 실제 값을 채워 문서 PR로 병합한다.
