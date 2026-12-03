# 시스템 상태(System health) 화면 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 심사역 콘솔 사이드바 `Ops metrics` 아래에 `System health`(`/system`) 화면을 추가한다. 운영자가 아키텍처 흐름도와 에이전트별 시스템·품질 신호, 경보 조건, 최근 예외를 한 화면에서 보고 시스템이 안정적인지 판단하게 한다.

**Architecture:** 콘솔이 화면을 열 때 Log Analytics KQL, Resource Health(ARM REST), Cosmos를 직접 조회한다. 결과는 (섹션, 기간) 단위로 60초 동안 메모리에 캐시한다. 판정 규칙과 품질 집계는 Azure를 모르는 순수 모듈이다. 조회는 `SystemSource` Protocol 뒤에 숨겨 테스트와 미리보기에서는 가짜 원천을 쓴다. 화면은 틀 페이지 하나와 섹션별 부분 HTML 4개로 구성하고, htmx로 따로 불러온다.

**Tech Stack:** Python 3.12, FastAPI, Jinja2, htmx 2, `azure-monitor-query==2.0.0`(LogsQueryClient), httpx(ARM REST), azure-cosmos, Bicep, pytest

**Spec:** `docs/superpowers/specs/2026-12-03-system-health-design.md`

## Global Constraints

- 접근 권한은 `/ops`와 같다(`viewer(request)`, 심사역과 감사자). 설정이 없으면 404 `"system health not configured"`를 돌려주고, 사이드바 메뉴는 그대로 둔다.
- 데이터가 없거나, 조회가 실패했거나, 표본이 부족하면 항상 회색이다. 이런 경우가 초록으로 보이면 안 된다.
- 임계값(값은 `system_rules.py` 상수 한 곳에만 둔다)
  - 노드와 에이전트의 실패율 주의 기준: `> 1%`
  - 화살표 이상 기준: `> 5%`
  - 429 비율: `> 5%`
  - 시스템 표본: `>= 20`
  - 품질 채택률: `< 95%`(reviewer 첫 라운드 통과율은 `< 80%`)
  - 품질 표본: `< 10`이면 "표본 부족"
- 기간
  - 시스템 신호는 1시간(기본) 또는 24시간이다.
  - 품질 신호는 24시간으로 고정한다.
  - 경보 조건은 각 경보의 `window`를 쓴다.
- 경보 4개의 이름, 창, KQL은 `src/shared/ops_alerts.json` 하나에서만 정한다. bicep과 콘솔이 같은 파일을 읽는다.
- 화면과 로그에 원문 PII, 프롬프트, 모델 응답을 남기지 않는다. KQL은 `result=`처럼 코드값만 뽑는다. Cosmos 조회는 필요한 필드만 투영한다.
- CSP가 `style-src 'self'`다. 템플릿과 SVG에서 `style=` 속성을 쓰지 말고 class와 `console.css`를 쓴다.
- 콘솔 모듈은 `azure.*`를 import 시점에 불러오지 않는다. 함수 안에서 지연 import한다(`tests/console/test_dockerfile.py`가 검사한다).
- 화면 문구의 원문은 영어다. 한국어 번역은 `src/console/locales/ko/system.json`에 둔다. 에이전트 이름, 리소스 이름, 예외 종류는 번역하지 않는다.
- 각 조회의 제한 시간은 10초, 캐시 TTL은 60초, 자동 갱신 주기는 `hx-trigger="every 60s"`다.
- 콘솔 MI에는 리소스 그룹 범위로 `Monitoring Reader`(`43d0d8ad-25c7-4714-9337-8ba259a9fe05`) 하나만 준다.

## Review Focus

1. **트래픽이 거의 없는 1시간 창**(데모 환경, 모든 역할 요청이 0\~19건)
   - 기대 동작: 배지는 "정상"이 아니라 회색 "데이터 부족"이다.
   - 테스트: Task 4의 `test_quiet_hour_is_no_data_not_ok`.
2. **Log Analytics 조회가 10초를 넘거나 PARTIAL 결과를 줄 때**
   - 기대 동작: 해당 섹션만 "조회 실패"(회색)로 보이고, 다른 섹션은 정상으로 그려진다.
   - 배지 옆에 "일부 조회 실패"가 붙는다.
   - 테스트: Task 4의 `test_slow_section_fails_alone`, Task 5의 `test_partial_result_is_failure`.
3. **필드가 없거나 None인 옛 Cosmos 문서**
   - 예: `classification: None`, `assessment_run` 없음, `watch` 없음, `proposal` 없음.
   - 기대 동작: 예외 없이 그 문서만 분모에서 빠진다.
   - 테스트: Task 3의 `test_missing_fields_are_skipped`.
4. **CSP 때문에 인라인 style이 막히는 경우**
   - 기대 동작: 흐름도 색이 class로 입혀져 실제 브라우저에서도 보인다.
   - 테스트: Task 6의 `test_partials_have_no_inline_style`.
5. **표에 없는 이름**(APIM 구독 `gw-probe`나 새 `gw-*`, 빈 구독 값, 대응 표에 없는 Azure 리소스)
   - 기대 동작: probe와 모르는 구독은 에이전트 행을 만들지 않는다.
   - 표에 없는 리소스는 "기타 리소스"에 상태와 함께 보인다.
   - 테스트: Task 4의 `test_unknown_names_do_not_break_tables`.

---

## 파일 구조

| 파일 | 책임 |
|---|---|
| `src/shared/ops_alerts.json` (새 파일) | 경보 4개(name·description·window·frequency·query)의 단일 원천 |
| `src/console/system_rules.py` (새 파일) | `Level`, 임계값 상수, 노드·화살표·에이전트 정적 표, 판정 함수, 배지 |
| `src/console/system_quality.py` (새 파일) | Cosmos와 로그 행 → 에이전트별 `Quality` 집계(순수 함수) |
| `src/console/system_service.py` (새 파일) | `SystemSource` Protocol, KQL 텍스트, TTL 캐시, 제한 시간, 섹션 조립, 포털 딥링크 |
| `src/console/system_azure.py` (새 파일) | Azure 어댑터(LogsQueryClient, ARM Resource Health, Cosmos 품질 조회), `build_system` |
| `src/console/templates/system.html`, `_system_summary.html`, `_system_flow.html`, `_system_agents.html`, `_system_alerts.html` (새 파일) | 틀과 섹션 부분 HTML |
| `src/console/locales/ko/system.json` (새 파일) | 한국어 카탈로그 |
| `infra/modules/rg-roles.bicep` (새 파일) | 리소스 그룹 범위 역할 부여 |
| `src/console/app.py`, `adapters.py`, `main.py`, `templates/base.html`, `static/console.css` | 의존성 필드, 라우트, 연결, 로거, nav, 스타일 |
| `src/consolepreview/fixtures.py` | 미리보기용 가짜 원천 |
| `infra/modules/ops-insights.bicep`, `infra/resources.bicep` | `loadJsonContent`, `workbookId` 출력, 역할, 환경 변수 |
| `requirements-console.txt`, `src/console/locales/README.md`, `docs/architecture.md`, `docs/runbook/operate.md`, `docs/limitations.md` | 의존성과 문서 |

테스트 명령은 저장소 루트에서 `python -m pytest <경로> -v`로 실행한다. `pyproject.toml`에 `pythonpath = ["src", "src/orchestrator"]`가 설정되어 있다.

---

### Task 1: 경보 기준 단일 원천

**Files:**
- Create: `src/shared/ops_alerts.json`
- Modify: `infra/modules/ops-insights.bicep:70-99`(alerts 배열 → `loadJsonContent`), 같은 파일 끝에 `output workbookId string = workbook.id`
- Test: `tests/infra/test_ops_job.py`

**Interfaces:**
- Produces: `src/shared/ops_alerts.json`
  - 형식은 `[{"name": str, "description": str, "window": "PT1H"|"PT15M", "frequency": str, "query": str}, ...]`다.
  - 값은 지금 bicep 배열의 4개를 글자 그대로 옮긴다.
  - JSON 안의 큰따옴표는 이스케이프한다.
- Produces: `opsInsights.outputs.workbookId`(Task 8이 사용)

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
ALERTS_JSON = Path(__file__).resolve().parents[2] / "src" / "shared" / "ops_alerts.json"

def test_alert_rules_come_from_shared_json(variant):
    spec = json.loads(ALERTS_JSON.read_text(encoding="utf-8"))
    rules = {r["name"]: r["properties"] for r in variant.of_type("Microsoft.Insights/scheduledQueryRules")}
    assert set(rules) == {a["name"] for a in spec} and len(spec) == 4
    for a in spec:
        p = rules[a["name"]]
        assert (p["windowSize"], p["evaluationFrequency"], p["description"]) == (a["window"], a["frequency"], a["description"])
        assert p["criteria"]["allOf"][0]["query"] == a["query"]
    assert "loadJsonContent('../../src/shared/ops_alerts.json')" in (INFRA / "modules" / "ops-insights.bicep").read_text(encoding="utf-8")
```

(`INFRA`가 없으면 `Path(__file__).resolve().parents[2] / "infra"`로 정의한다.)

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/infra/test_ops_job.py::test_alert_rules_come_from_shared_json -v`
Expected: FAIL(`FileNotFoundError` 또는 `loadJsonContent` 문자열 없음)

- [ ] **Step 3: JSON을 만들고 bicep을 `var alerts = loadJsonContent('../../src/shared/ops_alerts.json')`로 바꾼다. `output workbookId`도 추가한다.**

- [ ] **Step 4: 새 테스트와 기존 경보 테스트가 모두 통과하는지 확인한다**

Run: `python -m pytest tests/infra/test_ops_job.py -v`
Expected: PASS(`test_alerts_and_workbook` 포함. 창 목록은 `["PT15M","PT1H","PT1H","PT1H"]`로 그대로다)

- [ ] **Step 5: 커밋한다**

```bash
git add src/shared/ops_alerts.json infra/modules/ops-insights.bicep tests/infra/test_ops_job.py
git commit -m "refactor(infra): move ops alert criteria to shared JSON"
```

---

### Task 2: 판정 규칙과 정적 표

**Files:**
- Create: `src/console/system_rules.py`
- Test: `tests/console/test_system_rules.py`

**Interfaces:**
- Produces(모두 `console.system_rules`에 있다)
  - `class Level(StrEnum)`: `OK="ok"`, `WARN="warn"`, `BAD="bad"`, `GRAY="gray"`. 심각도 순서는 `BAD > WARN > OK > GRAY`다.
  - 상수
    - `MIN_SYSTEM_SAMPLE = 20`, `MIN_QUALITY_SAMPLE = 10`
    - `FAIL_WARN_PCT = 1.0`, `FAIL_BAD_PCT = 5.0`, `THROTTLE_WARN_PCT = 5.0`
    - `QUALITY_TARGET_PCT: dict[str, float]`(기본값 95.0, `"underwriting-reviewer": 80.0`), `quality_target(agent: str) -> float`
  - `@dataclass(frozen=True) class Node(key: str, label: str, resource_types: tuple[str, ...], name_prefixes: tuple[str, ...], roles: tuple[str, ...], core: bool = False, pausable: bool = False)`
    - `roles`는 `AppRoleName` 접두사다.
  - `NODES: tuple[Node, ...]`
    - key는 `appgw`, `console`, `queues`, `orchestrator`, `cosmos`, `policy`, `mockapi`, `foundry`, `apim`, `models`, `blob`, `keyvault`, `search`, `servicebus`다.
    - core 노드는 `console`, `orchestrator`, `apim`, `foundry`다. pausable 노드는 `servicebus`다.
    - 역할 접두사는 `console`→`("console",)`, `orchestrator`→`("orchestrator","func-")`, `apim`→`("apim-",)`, `policy`→`("policy",)`, `mockapi`→`("mockapi",)`다.
  - `@dataclass(frozen=True) class Edge(src: str, dst: str, source: str, match: str, dashed: bool = False)`
    - `source`는 `"dep"`, `"requests"`, `"gateway"`, `"appgw"`, `"none"` 중 하나다.
    - `match`의 의미
      - `"dep"`이면 `"<호출 역할 접두사>|<Target 부분 문자열>"`이다.
      - `"requests"`이면 역할 접두사다.
      - `"gateway"`이면 `"agents"`, `"decision"`, `"backend"` 중 하나다.
  - `EDGES: tuple[Edge, ...]`는 `docs/architecture.md` "컨테이너" 다이어그램의 화살표와 1:1이다.
    - `appgw→console`(appgw)
    - `console→cosmos`(dep `console|documents.azure.com`)
    - `console→queues`(dep `console|queue.core.windows.net`)
    - `queues→orchestrator`(requests `func-`)
    - `orchestrator→foundry`(dep `orchestrator|services.ai.azure.com`)
    - `foundry→apim`(gateway agents)
    - `orchestrator→apim`(gateway decision, dashed)
    - `apim→models`(gateway backend)
    - `foundry→search`(none, dashed)
    - `orchestrator→policy`(dep `orchestrator|ca-policy`)
    - `orchestrator→mockapi`(dep `orchestrator|ca-mockapi`)
    - `orchestrator→cosmos`, `→blob`(`blob.core.windows.net`), `→keyvault`(`vault.azure.net`), `→servicebus`(`servicebus.windows.net`, dashed)
    - Target 문자열은 Task 5 Step 1에서 실데이터로 확인하고 고친다.
  - `@dataclass(frozen=True) class Agent(name: str, subscription: str, tpm: int)`
  - `AGENTS: tuple[Agent, ...]`
    - `agents.gateway.CONNECTIONS`에서 `gateway-probe`를 뺀 10개를 그 순서로 담는다.
    - TPM은 `infra/resources.bicep`의 `gateways` 값을 쓴다.
  - `DECISION_ROW = "txn-classifier (Decision-1.1)"`
  - `ALERT_TARGET: dict[str, str]`
    - `alert-function-failures`→`orchestrator`, `alert-agent-step-failure`→`orchestrator`
    - `alert-policy-circuit-open`→`policy`, `alert-gateway-throttle`→`apim`
  - `def node_level(health: str | None, total: int, failed: int) -> Level`
  - `def edge_level(total: int, failed: int) -> Level`
  - `def agent_system_level(total: int, failed: int, throttled: int) -> Level`
  - `def quality_level(agent: str, adopted: int, total: int) -> Level`(OK, WARN, GRAY만 돌려준다)
  - `def worst(levels: Iterable[Level]) -> Level`(비어 있으면 GRAY)
  - `def badge(system: Iterable[Level], core: Iterable[Level]) -> Level`

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
from console.system_rules import (AGENTS, Level, agent_system_level, badge, edge_level, node_level, quality_level)

@pytest.mark.parametrize("health,total,failed,want", [
    ("Unavailable", 100, 0, Level.BAD), ("Degraded", 0, 0, Level.WARN), ("Available", 100, 2, Level.WARN),
    ("Available", 100, 1, Level.OK), ("Available", 0, 0, Level.OK), ("Available", 19, 10, Level.OK),
    ("Unknown", 0, 0, Level.GRAY), (None, 0, 0, Level.GRAY), (None, 19, 0, Level.GRAY), (None, 20, 0, Level.OK),
])
def test_node_level(health, total, failed, want):
    assert node_level(health, total, failed) is want

@pytest.mark.parametrize("total,failed,want", [(0, 0, Level.GRAY), (19, 19, Level.GRAY), (100, 1, Level.OK),
                                               (100, 2, Level.WARN), (100, 5, Level.WARN), (100, 6, Level.BAD)])
def test_edge_level(total, failed, want):
    assert edge_level(total, failed) is want

def test_agent_system_level():
    assert agent_system_level(100, 0, 6) is Level.WARN
    assert agent_system_level(100, 2, 0) is Level.WARN
    assert agent_system_level(100, 1, 5) is Level.OK
    assert agent_system_level(19, 0, 19) is Level.GRAY

def test_quality_level_uses_per_agent_target():
    assert quality_level("underwriting-analyst", 94, 100) is Level.WARN
    assert quality_level("underwriting-analyst", 95, 100) is Level.OK
    assert quality_level("underwriting-reviewer", 82, 100) is Level.OK
    assert quality_level("underwriting-reviewer", 79, 100) is Level.WARN
    assert quality_level("collections-agent", 0, 9) is Level.GRAY

def test_badge_priority():
    assert badge([Level.OK, Level.BAD, Level.WARN], [Level.GRAY]) is Level.BAD
    assert badge([Level.OK, Level.WARN], [Level.GRAY]) is Level.WARN
    assert badge([Level.OK], [Level.OK, Level.GRAY]) is Level.GRAY
    assert badge([Level.OK, Level.GRAY], [Level.OK]) is Level.OK

def test_agents_match_gateway_connections_and_bicep():
    from agents.gateway import CONNECTIONS
    text = (ROOT / "infra" / "resources.bicep").read_text(encoding="utf-8")
    tpm = {n: int(v) for n, v in re.findall(r"\{ name: '(gw-[a-z-]+)', tpm: (\d+) \}", text)}
    assert [(a.name, a.subscription) for a in AGENTS] == [(k, v) for k, v in CONNECTIONS.items() if k != "gateway-probe"]
    assert all(a.tpm == tpm[a.subscription] for a in AGENTS)
```

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/console/test_system_rules.py -v`
Expected: FAIL(`ModuleNotFoundError: console.system_rules`)

- [ ] **Step 3: 위 Interfaces대로 `src/console/system_rules.py`를 구현한다**
  - 비율 비교는 `failed * 100 / total > FAIL_WARN_PCT`처럼 초과(`>`)로 한다. 경보 KQL과 같다.
  - `node_level`의 규칙
    - health가 `"Unavailable"`이면 BAD, `"Degraded"`이면 WARN이다.
    - 표본이 20 이상이고 실패율이 1%를 넘으면 WARN이다.
    - health가 `"Available"`이면 OK다.
    - health가 None이나 `"Unknown"`이면 표본이 20 이상일 때 OK, 아니면 GRAY다.

- [ ] **Step 4: 통과를 확인한다**

Run: `python -m pytest tests/console/test_system_rules.py -v`
Expected: PASS

- [ ] **Step 5: 커밋한다**

```bash
git add src/console/system_rules.py tests/console/test_system_rules.py
git commit -m "feat(console): add system health judgment rules"
```

---

### Task 3: 에이전트 품질 집계

**Files:**
- Create: `src/console/system_quality.py`
- Test: `tests/console/test_system_quality.py`

**Interfaces:**
- Consumes: `system_rules.quality_level`, `MIN_QUALITY_SAMPLE`
- Produces(`console.system_quality`)
  - `@dataclass(frozen=True) class Quality(total: int, adopted: int, extra_label: str, extra: float | int | None)`
    - `rate` 속성은 `total`이 0이면 None이고, 아니면 `adopted * 100 / total`이다.
    - `extra_label`은 영어 원문이다(예: `"luna fallback"`). 화면에서 `_()`로 번역한다.
  - `@dataclass class QualityInputs`. 모든 필드의 기본값은 빈 목록이나 0이다.
    - `apps: list[dict]`: 키는 `classification`, `review`, `has_run`, `has_assessment`, `flags`다.
    - `ew_lines: list[dict]`: `watch` 줄. 키는 `agent`, `stage`, `base_stage`, `kind`다.
    - `proposals: list[dict]`: 키는 `by`, `mode`다.
    - `notice_sources: list[str | None]`
    - `reply_sources: list[str | None]`
    - `chat_results: dict[str, int]`: result별 건수다.
    - `translate_results: dict[str, int]`
    - `pretranslate_failures: int`
  - `def quality_rows(inputs: QualityInputs) -> dict[str, Quality]`
    - 키는 `system_rules.AGENTS`의 이름이다. `data-assembly`는 원천이 없어 키를 만들지 않는다. 화면에는 "—"로 보인다.
- 에이전트별 정의(spec 표를 코드로 옮긴다)
  - `txn-classifier`
    - total: `classification`이 dict인 문서 수
    - adopted: 그중 `"error"` 키가 없는 문서 수
    - extra(`"luna fallback"`, %): `Σmetrics.fallback_items ÷ Σ(metrics.unique_descriptions − metrics.cache_hits)`. 분모가 0이면 None이다.
  - `underwriting-analyst`
    - total: `has_run`이거나 `flags`에 `assessment_unavailable`이 있는 문서 수
    - adopted: `has_assessment`
    - extra(`"no assessment"`, 건수): `assessment_unavailable` 플래그 건수
  - `underwriting-reviewer`
    - total: `review`가 dict이거나 `flags`에 `review_not_passed`가 있는 문서 수
    - adopted: `review.passed`이고 `review.rounds == 1`인 문서 수
    - extra(`"avg rounds"`): `review.rounds`의 평균
  - `early-warning-investigator`
    - total: `agent`가 `"agent"` 또는 `"fallback"`인 줄 수(`"stored"`와 None은 뺀다)
    - adopted: `agent == "agent"`
    - extra(`"±1 adjusted"`, %): total 줄 중 `kind == "call"`이면서 `stage != base_stage`인 비율
  - `collections-agent`
    - total: `by`가 있는 제안 수
    - adopted: `by != "fallback"`
    - extra(`"auto send"`, %): `mode == "auto"`
  - `consent-notice-agent`와 `grievance-reply-agent`
    - total: None이 아닌 source 수
    - adopted: `source == "agent"`
    - extra는 None이다.
  - `officer-assistant`
    - total: `chat_results` 합계
    - adopted: `ok`
    - extra(`"verification failed"`, %): `verification_failed` 비율
  - `console-translator`
    - total과 adopted: `translate_results` 합계와 `ok`
    - extra(`"pretranslate failures"`, 건수): `pretranslate_failures`

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
from console.system_quality import QualityInputs, quality_rows

def test_classifier_and_reviewer():
    apps = [{"classification": {"metrics": {"fallback_items": 1, "unique_descriptions": 5, "cache_hits": 1}}},
            {"classification": {"error": "Timeout: x"}},
            {"review": {"passed": True, "rounds": 1}, "has_run": True, "has_assessment": True, "flags": []},
            {"review": {"passed": True, "rounds": 3}, "has_run": True, "has_assessment": True, "flags": []},
            {"has_run": True, "has_assessment": False, "flags": ["assessment_unavailable", "review_not_passed"]}]
    q = quality_rows(QualityInputs(apps=apps))
    assert (q["txn-classifier"].total, q["txn-classifier"].adopted, q["txn-classifier"].extra) == (2, 1, 25.0)
    assert (q["underwriting-reviewer"].total, q["underwriting-reviewer"].adopted, q["underwriting-reviewer"].extra) == (3, 1, 2.0)
    assert (q["underwriting-analyst"].total, q["underwriting-analyst"].adopted, q["underwriting-analyst"].extra) == (3, 2, 1)

def test_early_warning_excludes_stored():
    lines = [{"agent": "agent", "kind": "call", "stage": "high", "base_stage": "medium"},
             {"agent": "fallback", "kind": "call", "stage": "medium", "base_stage": "medium"},
             {"agent": "stored", "kind": "call"}, {"agent": None, "kind": "hold"}]
    q = quality_rows(QualityInputs(ew_lines=lines))["early-warning-investigator"]
    assert (q.total, q.adopted, q.extra) == (2, 1, 50.0)

def test_console_agents_from_log_counts():
    q = quality_rows(QualityInputs(chat_results={"ok": 8, "verification_failed": 2}, translate_results={"ok": 3},
                                   pretranslate_failures=4))
    assert (q["officer-assistant"].rate, q["officer-assistant"].extra) == (80.0, 20.0)
    assert (q["console-translator"].total, q["console-translator"].extra) == (3, 4)

def test_missing_fields_are_skipped():
    inputs = QualityInputs(apps=[{}, {"classification": None, "review": None, "flags": None}],
                           ew_lines=[{}], proposals=[{}], notice_sources=[None], reply_sources=[None])
    q = quality_rows(inputs)
    assert all(v.total == 0 and v.rate is None for v in q.values())
    assert "data-assembly" not in q
```

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/console/test_system_quality.py -v`
Expected: FAIL(`ModuleNotFoundError`)

- [ ] **Step 3: `quality_rows`를 구현한다. 누락 필드는 `(d.get(...) or {})`로 다룬다.**

- [ ] **Step 4: 통과를 확인한다**

Run: `python -m pytest tests/console/test_system_quality.py -v`
Expected: PASS

- [ ] **Step 5: 커밋한다**

```bash
git add src/console/system_quality.py tests/console/test_system_quality.py
git commit -m "feat(console): aggregate per-agent quality signals"
```

---

### Task 4: 조회 서비스(캐시, 제한 시간, 섹션 조립)

**Files:**
- Create: `src/console/system_service.py`
- Test: `tests/console/test_system_service.py`(가짜 원천 `FakeSource`는 이 파일 안에 둔다. Task 6과 7은 `tests/console/conftest.py`로 옮긴 것을 쓴다)

**Interfaces:**
- Consumes: Task 2와 Task 3의 모든 공개 이름, `src/shared/ops_alerts.json`
- Produces(`console.system_service`)
  - `class SystemSource(Protocol)`
    - `def resources(self) -> list[dict[str, str]]`
      - 각 항목은 `{"id", "name", "type", "availability"}`다. availability는 `Available`, `Degraded`, `Unavailable`, `Unknown` 중 하나다.
    - `def logs(self, name: str, kql: str, timespan: timedelta) -> list[dict[str, Any]]`
      - 실패하면 예외를 던진다. PARTIAL 결과도 예외다.
    - `def cosmos_quality(self, since: datetime) -> QualityInputs`
      - Cosmos 필드만 채운다. 로그 필드는 서비스가 채운다.
  - `QUERIES: dict[str, str]`(시스템 신호와 품질 로그용 KQL)
    - 이름과 반환 열은 다음과 같다. 실제 열 이름은 Task 5 Step 1에서 확인한다.
      - `requests`: `role, total, failed`. AppRequests에서 `AppRoleName`과 `Success == false`로 집계한다.
      - `dependencies`: `role, target, total, failed, p95_ms`(AppDependencies)
      - `gateway`: `subscription, api, total, failed, throttled, blocked, backend_failed, p95_ms`
        - ApiManagementGatewayLogs의 `ApimSubscriptionId`, `ApiId`를 쓴다.
        - failed는 `ResponseCode >= 500`, throttled는 `== 429`, blocked는 `in (401, 403)`, backend_failed는 `BackendResponseCode >= 500`, p95는 `TotalTime`의 p95다.
      - `tokens`: `agent, tokens`(AppMetrics, namespace `ama-llm`, `Properties.agent`)
      - `appgw`: `total, failed`(AGWAccessLogs, `HttpStatus >= 500`)
      - `exceptions`: `role, type, count`. 상위 10개다.
      - `chat`: `result, n`
        - 조건은 `AppTraces | where Message startswith "officer_chat " and Message !contains " topic="`이다.
        - 이어서 `parse Message with * " result=" result " " *`로 result를 뽑는다.
      - `translate`: `result, n`(`Message startswith "machine_translate "`)
      - `pretranslate`: `n`(`Message startswith "pretranslate batch failed"`)
  - `load_alerts() -> list[dict]`
    - `Path(__file__).resolve().parents[1] / "shared" / "ops_alerts.json"`을 읽는다.
  - `@dataclass(frozen=True) class Links(appi_id: str | None, workbook_id: str | None, apim_id: str | None)`
    - `def resource(self, resource_id: str) -> str`
      - 반환 형식: `f"https://portal.azure.com/#@/resource{resource_id}/overview"`
    - `def logs(self, kql: str) -> str | None`
      - `appi_id`가 없으면 None이다.
      - 반환 형식: `https://portal.azure.com/#blade/Microsoft_Azure_Monitoring_Logs/LogsBlade/resourceId/{quote(appi_id, safe='')}/source/LogsBlade.AnalyticsShareLinkToQuery/query/{quote(b64(gzip(kql)), safe='')}`
  - `@dataclass(frozen=True) class Section(ok: bool, data: Any, at: datetime, error: str | None = None)`
  - `class SystemHealth`
    - 생성자: `__init__(self, source: SystemSource, links: Links, *, alerts: list[dict] | None = None, clock: Callable[[], datetime] = ..., ttl: float = 60.0, timeout: float = 10.0)`
    - `def flow(self, hours: int) -> Section`
      - data: `{"nodes": {key: {"level", "health", "total", "failed", "link", "note"}}, "edges": [{"src", "dst", "level", "total", "failed", "p95_ms", "dashed"}], "others": [{"name", "type", "level", "link"}], "failed_parts": list[str]}`
    - `def agents(self, hours: int) -> Section`
      - data: `{"rows": [{"name", "level", "total", "failed_pct", "throttled", "blocked", "p95_ms", "tokens", "tpm_pct", "quality": Quality | None, "quality_level", "logs_link"}], "quality_failed": bool}`
      - `DECISION_ROW`는 `api == "decision"` 행에서 만든다.
    - `def alerts(self) -> Section`
      - data: `{"alerts": [{"name", "description", "met": bool | None, "link"}], "exceptions": [...]}`
      - 경보 조회가 실패하면 `met=None`(회색)이다.
    - `def summary(self, hours: int) -> Section`
      - data: `{"badge": Level, "partial": bool, "quality_warn": int, "alerts_met": int, "alerts_total": 4, "available": int, "resources": int}`
- 규칙
  - 캐시 키는 `(섹션, hours)`다. 성공한 결과만 `ttl`초 동안 둔다.
  - 키마다 `threading.Lock`을 두어 동시 요청이 한 번만 조회하게 한다.
  - 각 원천 호출은 모듈 수준 `ThreadPoolExecutor`에서 실행하고 `future.result(timeout=self.timeout)`로 기다린다. 예외나 타임아웃이 나면 `Section(ok=False, error=...)`이다.
  - 섹션 실패의 단위
    - `flow`: 하위 조회(resources, requests, dependencies, gateway, appgw, 경보)가 실패하면 이름을 `failed_parts`에 넣고 그 노드나 화살표만 회색으로 만든다. 섹션은 `ok=True`다.
    - `agents`: `gateway` 조회가 실패하면 `ok=False`다. `tokens`, Cosmos 품질, 로그 품질 조회가 실패하면 해당 열만 회색(`quality_failed=True`)이다.
    - `alerts`: 경보마다 실패하면 `met=None`이고, `exceptions`가 실패하면 `exceptions=None`("Query failed")이다. 섹션은 `ok=True`다.
  - 경보 조회는 `source.logs(a["name"], a["query"], <a["window"]를 timedelta로>)`다. 행이 1개 이상이면 충족이다. 경보 규칙이 `Count > 0`이기 때문이다.
  - 품질 신호의 기간은 항상 24시간이다.
  - 충족된 경보는 `ALERT_TARGET`의 노드를 `Level.BAD`로 올린다.
  - 노드에 매칭되는 리소스가 없고 `pausable`이면 `level=GRAY`, `note="paused"`다.
  - `summary` 배지에 넣는 값
    - system: 노드, 화살표, 에이전트 시스템 열, 충족된 경보
    - core: core 노드의 level
  - `partial`은 섹션 중 하나라도 `ok=False`거나 `failed_parts`가 있으면 True다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**

```python
class FakeSource:
    def __init__(self, logs=None, resources=None, fail=(), delay=None):
        self.rows, self.res, self.fail, self.delay, self.calls = logs or {}, resources or [], set(fail), delay or {}, []
    def resources(self):
        if "resources" in self.fail: raise RuntimeError("arm down")
        return self.res
    def logs(self, name, kql, timespan):
        self.calls.append(name); time.sleep(self.delay.get(name, 0))
        if name in self.fail: raise RuntimeError(f"{name} failed")
        return self.rows.get(name, [])
    def cosmos_quality(self, since):
        return QualityInputs()

def test_quiet_hour_is_no_data_not_ok():
    res = [{"id": "/x/ca-console", "name": "ca-console", "type": "Microsoft.App/containerApps", "availability": "Unknown"}]
    s = SystemHealth(FakeSource(resources=res, logs={"requests": [{"role": "console", "total": 3, "failed": 0}]}), Links(None, None, None))
    assert s.summary(1).data["badge"] is Level.GRAY

def test_alert_met_raises_node_to_bad():
    src = FakeSource(logs={"alert-function-failures": [{"failed": 3}],
                           "requests": [{"role": "func-ama", "total": 100, "failed": 3}]})
    s = SystemHealth(src, Links(None, None, None))
    assert s.flow(1).data["nodes"]["orchestrator"]["level"] is Level.BAD
    assert s.summary(1).data["alerts_met"] == 1 and s.summary(1).data["badge"] is Level.BAD

def test_slow_section_fails_alone():
    s = SystemHealth(FakeSource(delay={"gateway": 0.5}), Links(None, None, None), timeout=0.1)
    assert s.agents(1).ok is False
    assert s.flow(1).ok is True
    assert s.summary(1).data["partial"] is True

def test_cache_reuses_within_ttl_and_not_failures():
    now = [datetime(2026, 12, 3, tzinfo=UTC)]
    src = FakeSource(fail={"gateway"})
    s = SystemHealth(src, Links(None, None, None), clock=lambda: now[0])
    s.flow(1); s.flow(1)
    assert src.calls.count("requests") == 1
    before = src.calls.count("gateway")
    s.agents(1); s.agents(1)
    assert src.calls.count("gateway") == before + 2
    now[0] += timedelta(seconds=61); s.flow(1)
    assert src.calls.count("requests") == 2
    now[0] += timedelta(seconds=61); s.flow(1)
    assert src.calls.count("requests") == 2

def test_servicebus_missing_is_paused_gray():
    node = SystemHealth(FakeSource(), Links(None, None, None)).flow(1).data["nodes"]["servicebus"]
    assert (node["level"], node["note"]) == (Level.GRAY, "paused")

def test_unknown_names_do_not_break_tables():
    src = FakeSource(logs={"gateway": [{"subscription": "gw-probe", "api": "openai", "total": 50, "failed": 0, "throttled": 0, "blocked": 0, "backend_failed": 0, "p95_ms": 1},
                                       {"subscription": "", "api": "openai", "total": 5, "failed": 0, "throttled": 0, "blocked": 0, "backend_failed": 0, "p95_ms": 1}]},
                     resources=[{"id": "/x/foo", "name": "foo", "type": "Microsoft.Web/staticSites", "availability": "Available"}])
    s = SystemHealth(src, Links(None, None, None))
    names = [r["name"] for r in s.agents(1).data["rows"]]
    assert "gateway-probe" not in names and "" not in names
    assert [o["name"] for o in s.flow(1).data["others"]] == ["foo"]

def test_alert_queries_match_shared_json():
    assert {a["name"] for a in load_alerts()} == set(ALERT_TARGET)

def test_logs_link_encodes_query():
    link = Links("/subscriptions/s/resourceGroups/r/providers/microsoft.insights/components/appi-x", None, None).logs("AppRequests | take 1")
    assert link.startswith("https://portal.azure.com/#blade/Microsoft_Azure_Monitoring_Logs/LogsBlade/resourceId/%2Fsubscriptions")
    assert Links(None, None, None).logs("x") is None
```

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/console/test_system_service.py -v`
Expected: FAIL(`ModuleNotFoundError`)

- [ ] **Step 3: Interfaces대로 구현한다**
  - 노드와 리소스 대응 규칙
    - `type`이 `resource_types` 중 하나이고(대소문자 무시) `name`이 `name_prefixes` 중 하나로 시작하면 그 노드다.
    - 한 노드에 리소스가 여럿이면 가장 나쁜 availability를 쓴다.
    - 매칭되지 않은 리소스는 `others`에 넣는다.

- [ ] **Step 4: 통과를 확인한다**

Run: `python -m pytest tests/console/test_system_service.py tests/console/test_system_rules.py tests/console/test_system_quality.py -v`
Expected: PASS

- [ ] **Step 5: 커밋한다**

```bash
git add src/console/system_service.py tests/console/test_system_service.py
git commit -m "feat(console): add cached system health service"
```

---

### Task 5: Azure 어댑터와 콘솔 연결

**Files:**
- Create: `src/console/system_azure.py`
- Modify
  - `src/console/adapters.py`: `_LIST_QUERY`의 합성 제외 조건을 상수 `REAL_ONLY`로 뽑아 재사용한다. `build_deps`에 `system=build_system(env, credential, db)`를 추가한다.
  - `src/console/app.py:227-250`: `system: "SystemHealth | None" = None`
  - `src/console/main.py:15-16`: `logging.getLogger("console.translate").setLevel(logging.INFO)`
  - `requirements-console.txt`: `azure-monitor-query==2.0.0`
- Test: `tests/console/test_system_azure.py`, `tests/console/test_dockerfile.py`

**Interfaces:**
- Consumes: `SystemSource`, `SystemHealth`, `Links`, `QualityInputs`
- Produces(`console.system_azure`)
  - `class AzureSystemSource`
    - 생성자: `__init__(self, *, workspace_id: str, scope: str, credential: Any, db: Any, logs_client: Any | None = None, http: httpx.Client | None = None)`
    - `scope`는 `/subscriptions/<sub>/resourceGroups/<rg>`다.
    - `resources()`는 각 `value[]`의 `properties.availabilityState`를 `availability`로 쓴다.
  - `def build_system(env: Mapping[str, str], credential: Any, db: Any) -> SystemHealth | None`
    - `MONITOR_WORKSPACE_ID`와 `MONITOR_SCOPE`가 모두 있을 때만 켠다.
    - 링크는 `MONITOR_APPI_ID`, `MONITOR_WORKBOOK_ID`, `MONITOR_APIM_ID`로 만든다. 셋 다 선택이다.
- 구현 규칙
  - `logs`
    - `LogsQueryClient(credential).query_workspace(workspace_id, kql, timespan=timespan, server_timeout=10)`를 쓴다.
    - `status != LogsQueryStatus.SUCCESS`이면 `RuntimeError`를 던진다.
    - `azure.monitor.query`는 함수 안에서 import한다.
  - `resources`
    - `GET https://management.azure.com{scope}/providers/Microsoft.ResourceHealth/availabilityStatuses?api-version=2024-02-01`(httpx, timeout 10)을 부르고 `nextLink`를 따라간다.
    - 토큰은 `credential.get_token("https://management.azure.com/.default")`로 얻는다.
    - 각 `value[]`의 `id`에서 `/providers/Microsoft.ResourceHealth` 앞부분을 리소스 id로 쓴다. `name`과 `type`도 그 id에서 뽑는다.
  - `cosmos_quality(since)`: 다섯 조회 모두 `REAL_ONLY`와 `@since`를 쓰고, 화면에 필요한 필드만 투영한다.
    - applications(`c.updated_at >= @since`): `c.underwriting.classification AS classification`, `c.assessment.review AS review`, `IS_DEFINED(c.assessment_run) AS has_run`, `(IS_DEFINED(c.assessment) AND NOT IS_NULL(c.assessment)) AS has_assessment`, `c.flags`
    - loans: `SELECT w.watch.agent, w.watch.stage, w.watch.base_stage, w.watch.kind FROM c JOIN w IN c.monitoring.weeks WHERE c.updated_at >= @since`
      - 주간 기록에는 시각이 없다. 그래서 "최근 24시간에 갱신된 대출의 주간 기록 전체"를 센다. Task 9에서 limitations에 적는다.
      - `watch` 키 경로는 `_watch_usd_week`(`src/orchestrator/journey/monitoring.py`)에서 확인한다.
    - alerts: `c.kind = 'repayment_case' AND c.collections.at >= @since` → `c.proposal.by AS by`, `c.proposal.autonomy.mode AS mode`
    - consents: `SELECT VALUE n.source FROM c JOIN n IN c.notices WHERE n.at >= @since`
    - grievances: `SELECT VALUE c.reply.source FROM c WHERE c.reply.at >= @since`

- [ ] **Step 1: 실데이터로 확인한다(배포 환경과 `az login`이 있을 때)**

Run(각 KQL에 대해): `az monitor log-analytics query -w <lawCustomerId> --analytics-query "<QUERIES[name]>" -t PT24H -o table`

Expected: 각 쿼리가 오류 없이 열을 돌려준다.
- `gateway`의 `subscription` 값이 `gw-*`인지 확인한다.
- `dependencies`의 `target`을 보고 `EDGES.match`를 맞춘다.
- `chat`의 `result`가 ok 같은 코드값인지 확인한다.

결과(맞춘 값, 안 되는 원천)는 spec "위험·확인 필요" 절에 한 줄씩 적는다. 환경이 없으면 이 단계를 건너뛰었다고 커밋 메시지에 적는다.

- [ ] **Step 2: 실패하는 테스트를 쓴다**

```python
def test_build_system_needs_workspace_and_scope():
    assert build_system({}, object(), object()) is None
    assert build_system({"MONITOR_WORKSPACE_ID": "w"}, object(), object()) is None
    s = build_system({"MONITOR_WORKSPACE_ID": "w", "MONITOR_SCOPE": "/subscriptions/s/resourceGroups/r"}, object(), object())
    assert isinstance(s, SystemHealth)

def test_partial_result_is_failure():
    class Client:
        def query_workspace(self, *a, **k):
            return SimpleNamespace(status="PARTIAL", partial_error="x", tables=[])
    src = AzureSystemSource(workspace_id="w", scope="/s", credential=None, db=None, logs_client=Client())
    with pytest.raises(RuntimeError):
        src.logs("requests", "AppRequests", timedelta(hours=1))

def test_resource_health_follows_next_link():
    pages = {"https://management.azure.com/s/providers/Microsoft.ResourceHealth/availabilityStatuses?api-version=2024-02-01":
                 {"value": [{"id": "/s/providers/Microsoft.App/containerApps/ca-console/providers/Microsoft.ResourceHealth/availabilityStatuses/current",
                             "properties": {"availabilityState": "Available"}}], "nextLink": "https://next"},
             "https://next": {"value": []}}
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=pages[str(r.url)])))
    cred = SimpleNamespace(get_token=lambda *_: SimpleNamespace(token="t"))
    [r] = AzureSystemSource(workspace_id="w", scope="/s", credential=cred, db=None, http=http).resources()
    assert (r["name"], r["type"], r["availability"]) == ("ca-console", "Microsoft.App/containerApps", "Available")

def test_translate_logger_is_info():
    # console.main은 import 때 build_deps()를 부르므로 소스로 확인한다.
    text = (ROOT / "src" / "console" / "main.py").read_text(encoding="utf-8")
    assert re.search(r'getLogger\("console\.translate"\)', text) and text.count("setLevel(logging.INFO)") >= 2
```

`main.py`에서는 chat 로거와 같은 방식으로 `console.translate`에도 `setLevel(logging.INFO)`와 stdout 핸들러를 붙인다.

`test_dockerfile.py`의 `code` 문자열에 `console.system_service, console.system_azure`를 추가하고, 다음 단언도 추가한다.
```python
assert (app / "shared" / "ops_alerts.json").exists()
```

`LogsQueryStatus` 비교가 문자열 `"PARTIAL"`과도 맞도록 구현한다. `str(status).endswith("SUCCESS")`가 아니면 실패로 본다.

- [ ] **Step 3: 실패를 확인한다**

Run: `python -m pytest tests/console/test_system_azure.py tests/console/test_dockerfile.py -v`
Expected: FAIL(`ModuleNotFoundError: console.system_azure`)

- [ ] **Step 4: 구현하고 의존성 한 줄과 로거 한 줄을 추가한다**

- [ ] **Step 5: 통과를 확인하고 기존 콘솔 테스트가 깨지지 않았는지 본다**

Run: `python -m pytest tests/console -q`
Expected: 모두 PASS(목록 조회 테스트는 `REAL_ONLY` 추출 뒤에도 같은 SQL을 돌려줘야 한다)

- [ ] **Step 6: 커밋한다**

```bash
git add src/console/system_azure.py src/console/adapters.py src/console/app.py src/console/main.py requirements-console.txt tests/console/test_system_azure.py tests/console/test_dockerfile.py
git commit -m "feat(console): add Azure monitor adapters for system health"
```

---

### Task 6: 화면(라우트, 템플릿, nav, i18n)

**Files:**
- Modify: `src/console/app.py`(`/ops` 라우트 근처, 약 1276행), `src/console/templates/base.html:21`, `src/console/static/console.css`, `src/console/locales/README.md`(파일 영역 목록에 `system` 추가)
- Create: `templates/system.html`, `_system_summary.html`, `_system_flow.html`, `_system_agents.html`, `_system_alerts.html`, `locales/ko/system.json`
- Test: `tests/console/test_system_page.py`(`FakeSource`는 `tests/console/conftest.py`로 옮긴다)

**Interfaces:**
- Consumes: `ConsoleDeps.system: SystemHealth | None`, `Section`, `Level`
- Produces: 라우트
  - `GET /system?hours=1|24`: 틀 화면이다. `{% set nav = "system" %}`
  - `GET /system/summary?hours=`, `GET /system/flow?hours=`, `GET /system/agents?hours=`, `GET /system/alerts`: 부분 HTML이다.
  - `hours`는 `Literal[1, 24] = 1`이다. 다른 값은 422다.
- 화면 규칙
  - 각 섹션 컨테이너는 `hx-get="/system/<섹션>?hours=N" hx-trigger="load, every 60s, refresh from:body"`다.
  - 수동 갱신 버튼은 `hx-on:click="htmx.trigger(document.body, 'refresh')"`다.
  - 기간 선택은 `?hours=` 링크 두 개다.
  - 상태 표시는 class `lv-ok`, `lv-warn`, `lv-bad`, `lv-gray`와 기호(●, ▲, ■, ◌)를 함께 쓴다. 색만으로 구분하지 않는다.
  - 흐름도는 고정 좌표 `<svg>`다. 노드는 `<a href=link><g class="node lv-*">`이고, 화살표는 `<line class="edge lv-* [dashed]">`다. 노드에 핵심 수치(실패율 또는 429%)를 텍스트로 보인다.
  - APIM 노드의 링크는 `#agents`다.
  - 섹션 `ok=False`이면 회색 박스 `"Query failed"`를 보이고 링크(App Insights)를 남긴다.
  - 품질 열 머리에 `"Quality (last 24 hours)"`를 쓴다. 표본이 10 미만이면 `"Insufficient sample"`이다.
  - 도움말(`<details>`)에 판정 기준 요약과 다음 문구를 둔다.
    - `"System signals include load and fault tests; quality signals exclude them."`
- nav: `base.html` 21행 아래에 다음 줄을 추가한다.
  `<li class="n-system{% if nav == 'system' %} active{% endif %}"><a href="/system">{{ _("System health") }}</a></li>`
- ko 카탈로그 예시: `"System health": "시스템 상태"`, `"Query failed": "조회 실패"`, `"Insufficient sample": "표본 부족"`, `"No data": "데이터 부족"`, `"Paused": "일시 정지"`, `"Some queries failed": "일부 조회 실패"`, `"Quality warnings: %(n)s": "품질 주의 %(n)s개"`. 화면의 모든 `_()` 원문을 넣는다. `test_every_msgid_has_korean`이 검사한다.

- [ ] **Step 1: 실패하는 테스트를 쓴다**(`test_ops_page.py` 패턴을 따른다)
  - 테스트 파일 안에 `_client(key, system) -> TestClient` 헬퍼를 둔다.
  - 헬퍼는 `TestClient(create_app(ConsoleDeps(store=None, raw=None, queue=None, pseudonym_key=key, system=system)), follow_redirects=False, cookies={"ama_locale_v2": "ko"})`를 돌려준다.
  - 요청 헤더는 `principal(AUDITOR)`를 쓴다.

```python
def test_system_requires_login_and_config(key):
    assert _client(key, None).get("/system").status_code == 401
    r = _client(key, None).get("/system", headers=principal(AUDITOR))
    assert r.status_code == 404 and "system health not configured" in r.text

def test_nav_has_system_link(key):
    r = _client(key, SystemHealth(FakeSource(), Links(None, None, None))).get("/system", headers=principal(AUDITOR))
    assert '<a href="/system">시스템 상태</a>' in r.text and 'hx-get="/system/flow?hours=1"' in r.text

def test_bad_hours_is_422(key):
    c = _client(key, SystemHealth(FakeSource(), Links(None, None, None)))
    assert c.get("/system/flow?hours=7", headers=principal(AUDITOR)).status_code == 422

def test_failed_section_is_gray_not_green(key):
    c = _client(key, SystemHealth(FakeSource(fail={"gateway"}), Links(None, None, None)))
    body = c.get("/system/agents?hours=1", headers=principal(AUDITOR)).text
    assert "조회 실패" in body and "lv-ok" not in body

def test_summary_shows_no_data_badge_on_quiet_hour(key):
    body = _client(key, SystemHealth(FakeSource(), Links(None, None, None))).get("/system/summary", headers=principal(AUDITOR)).text
    assert "데이터 부족" in body and "lv-gray" in body

@pytest.mark.parametrize("part", ["summary", "flow", "agents", "alerts"])
def test_partials_have_no_inline_style(key, part):
    body = _client(key, SystemHealth(FakeSource(), Links(None, None, None))).get(f"/system/{part}", headers=principal(AUDITOR)).text
    assert "style=" not in body
```

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/console/test_system_page.py -v`
Expected: FAIL(404 또는 assert)

- [ ] **Step 3: 라우트, 템플릿, CSS, 카탈로그를 구현한다.** 라우트는 `ops_store()`처럼 `system_health()` 헬퍼를 두어 None이면 404를 던진다. 부분 HTML도 `render(...)`를 쓴다.

- [ ] **Step 4: 통과를 확인하고 i18n 테스트를 함께 돌린다**

Run: `python -m pytest tests/console/test_system_page.py tests/console/test_i18n.py tests/console/test_ops_page.py -v`
Expected: PASS

- [ ] **Step 5: 커밋한다**

```bash
git add src/console/app.py src/console/templates src/console/static/console.css src/console/locales tests/console/test_system_page.py tests/console/conftest.py
git commit -m "feat(console): add System health page"
```

---

### Task 7: 미리보기 고정 데이터

**Files:**
- Modify: `src/consolepreview/fixtures.py`(`build_deps` 459행 근처)
- Test: `tests/console/test_preview.py`(경로 parametrize에 `/system`, `/system/flow`, `/system/agents`, `/system/alerts`, `/system/summary` 추가), `tests/console/test_i18n.py`(`test_english_page_has_no_korean_ui_text`, `test_korean_page_has_no_untranslated_ui_text`의 `page` 목록에 `/system/agents` 추가)

**Interfaces:**
- Consumes: `SystemSource`, `SystemHealth`, `Links`, `QualityInputs`
- Produces: `class PreviewSystemSource`(fixtures.py 안)
  - 고정 행을 돌려준다.
  - 흐름도에는 정상, 주의(APIM 429 6%), 회색(Service Bus 일시 정지) 노드가 하나 이상씩 있어야 한다.
  - 에이전트 표에는 `underwriting-analyst` 품질 ▲(94%), `officer-assistant` 표본 부족 행이 있어야 한다.
  - 경보는 `alert-gateway-throttle` 하나만 충족한다.
  - `build_deps()`에 `system=SystemHealth(PreviewSystemSource(), Links(None, None, None))`를 넣는다.

- [ ] **Step 1: preview·i18n 테스트에 경로를 추가한다(실패 테스트)**

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/console/test_preview.py tests/console/test_i18n.py -v`
Expected: FAIL(`/system` 404)

- [ ] **Step 3: `PreviewSystemSource`를 구현하고 `build_deps`에 연결한다**

- [ ] **Step 4: 통과를 확인한다**

Run: `python -m pytest tests/console/test_preview.py tests/console/test_i18n.py -v`
Expected: PASS

- [ ] **Step 5: 화면을 직접 확인한다.** 콘솔 미리보기를 `python -m consolepreview`로 띄운다(`PYTHONPATH=src;src/orchestrator`). 브라우저에서 `/system`을 열어 다음을 본다.
  - 흐름도 색이 보인다(CSP 위반 없음, 개발자 도구 콘솔에 오류 없음).
  - 60초 뒤 갱신 시각이 바뀐다.

- [ ] **Step 6: 커밋한다**

```bash
git add src/consolepreview/fixtures.py tests/console/test_preview.py tests/console/test_i18n.py
git commit -m "feat(consolepreview): add system health fixtures"
```

---

### Task 8: 인프라(권한과 환경 변수)

**Files:**
- Create: `infra/modules/rg-roles.bicep`
- Modify: `infra/resources.bicep`(역할 표 106-122행, `caConsole` envVars 660-676행, 새 module 선언)
- Test: `tests/infra/test_console.py`

**Interfaces:**
- Consumes: `monitoring.outputs.lawCustomerId`, `monitoring.outputs.appiId`, `opsInsights.outputs.workbookId`(Task 1), `names.apim`
- Produces
  - `rg-roles.bicep`
    - 파라미터는 `roleAssignments array`(`{principalId, roleId, principalType}`)다.
    - `resource ra 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for a in roleAssignments: { name: guid(resourceGroup().id, a.principalId, a.roleId), properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', a.roleId), principalId: a.principalId, principalType: a.principalType } }]`
  - `resources.bicep`
    - 역할 표에 `monitoringReader: '43d0d8ad-25c7-4714-9337-8ba259a9fe05'`를 추가한다.
    - `module consoleRgRoles 'modules/rg-roles.bicep' = { name: 'console-rg-roles', params: { roleAssignments: [ { principalId: identities.outputs.consolePrincipalId, roleId: role.monitoringReader, principalType: sp } ] } }`
  - 콘솔 환경 변수
    - `MONITOR_WORKSPACE_ID`(lawCustomerId)
    - `MONITOR_SCOPE`(`resourceGroup().id`)
    - `MONITOR_APPI_ID`(appiId)
    - `MONITOR_WORKBOOK_ID`(workbookId)
    - `MONITOR_APIM_ID`(`resourceId('Microsoft.ApiManagement/service', names.apim)`)

- [ ] **Step 1: 테스트를 고친다(실패 테스트)**
  - `EXPECTED_CONSOLE_GRANTS`에 `"console-rg-roles": {"monitoringReader"}`를 추가한다. 주석은 "시스템 상태 화면: 로그 쿼리·Resource Health 읽기"로 단다.
  - `test_console_runs_in_internal_environment_with_own_identity`의 env 집합에 위 5개를 추가한다.
  - 새 테스트를 추가한다.

```python
MONITORING_READER = "43d0d8ad-25c7-4714-9337-8ba259a9fe05"

def test_console_reads_monitoring_at_resource_group_scope(closed):
    ras = [r for r in closed.of_type("Microsoft.Authorization/roleAssignments")
           if r["properties"]["roleDefinitionId"].endswith(MONITORING_READER)]
    assert len(ras) == 1 and "/providers/" not in ras[0]["properties"].get("scope", "/subscriptions/x/resourceGroups/y")
    env = {e["name"]: e.get("value") for e in closed.one(CA, "ca-console")["properties"]["template"]["containers"][0]["env"]}
    assert re.fullmatch(r"/subscriptions/[^/]+/resourceGroups/[^/]+", env["MONITOR_SCOPE"])
```

(펼침 결과에서 역할 부여 리소스의 `scope` 표현을 보고 단언을 맞춘다. 목적은 "리소스 그룹 범위이고, 개별 리소스 범위가 아님"이다.)

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/infra/test_console.py -v`
Expected: FAIL(grants 불일치, env 불일치)

- [ ] **Step 3: bicep을 구현한다**

- [ ] **Step 4: 인프라 테스트 전체를 돌린다**

Run: `python -m pytest tests/infra -q`
Expected: 모두 PASS

- [ ] **Step 5: 커밋한다**

```bash
git add infra/modules/rg-roles.bicep infra/resources.bicep tests/infra/test_console.py
git commit -m "feat(infra): grant console Monitoring Reader and system health settings"
```

---

### Task 9: 문서

**Files:**
- Modify: `docs/architecture.md`, `docs/runbook/operate.md`, `docs/limitations.md`
- 수정 전에 `docs/AGENTS.md`를 읽고 문서 규칙을 따른다.

- [ ] **Step 1: 문서를 갱신한다**
  - `architecture.md`: 구성요소 계약 표의 콘솔 행에 데이터("Log Analytics 쿼리, Resource Health 읽기")와 권한("리소스 그룹 Monitoring Reader")을 추가한다.
  - `runbook/operate.md`: "시스템 상태 화면" 절을 추가한다. 내용은 다음과 같다.
    - 메뉴 위치
    - 배지 의미(정상, 주의, 이상, 데이터 부족, 일부 조회 실패)
    - 판정 기준 표(spec "판정 기준"의 수치)
    - 품질 24시간 고정과 합성 트래픽 차이
    - 조회 실패 시 포털 링크로 조사하는 방법
  - `limitations.md`에 다음을 추가한다.
    - 캐시는 프로세스 메모리라 레플리카마다 따로 있다.
    - 시스템 표본 20 미만, 품질 표본 10 미만은 판정하지 않는다.
    - 조기경보 품질은 최근 24시간에 갱신된 대출의 주간 기록 전체를 센다.
    - APIM 구독별 분리는 Task 5 Step 1 결과에 따른다.
  - 표 안의 `|`는 `\|`로, 범위 `~`는 `\~`로 쓴다.

- [ ] **Step 2: 문서 테스트가 있으면 돌린다**

Run: `python -m pytest tests -q -k "doc or readme or architecture"`
Expected: PASS(해당 테스트가 없으면 "no tests ran")

- [ ] **Step 3: 전체 테스트를 돌린다**

Run: `python -m pytest -q`
Expected: 모두 PASS

- [ ] **Step 4: 커밋한다**

```bash
git add docs/architecture.md docs/runbook/operate.md docs/limitations.md
git commit -m "docs: describe system health screen"
```
