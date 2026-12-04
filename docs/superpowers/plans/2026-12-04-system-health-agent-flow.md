# 시스템 상태 흐름도 에이전트 펼침 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/system` 흐름도의 `Foundry` 노드를 처음부터 펼친 에이전트 그룹(단계별 타일 줄)으로 바꿔, 흐름도 한 장에서 에이전트별 이슈가 보이게 한다.

**Architecture:** 타일 수치는 흐름도가 이미 조회하는 APIM `gateway` 행으로 계산한다. 흐름도와 에이전트 표가 같은 `gateway` 스냅숏을 읽도록 기간별 공유 캐시를 두고, 스냅숏이 바뀌면 이전 스냅숏으로 만든 섹션 캐시는 무효로 본다. 품질 표식은 흐름도가 에이전트 섹션 캐시를 기다리지 않고 읽기만 해서 붙인다.

**Tech Stack:** Python 3.12, FastAPI, Jinja2, htmx, 인라인 SVG, pytest.

**Spec:** `docs/superpowers/specs/2026-12-04-system-health-agent-flow-design.md`(상위: `docs/superpowers/specs/2026-12-03-system-health-design.md`)

## Global Constraints

- 흐름도는 `SystemHealth.agents()`를 부르지 않고, `tokens`·`chat`·`translate`·`pretranslate`·Cosmos 조회를 기다리지 않는다. 기존 테스트 `test_flow_does_not_depend_on_agents_section`과 `test_flow_carries_apim_wide_429_ratio_without_agents_queries`는 수정 없이 통과해야 한다.
- 새 KQL·Cosmos 조회는 추가하지 않는다. `QUERIES` 사전은 바꾸지 않는다.
- 판정 함수(`node_level`·`edge_level`·`agent_system_level`·`quality_level`·`badge`)와 `_compute_summary`의 배지 규칙은 바꾸지 않는다. 그룹 머리 카운트는 배지에 들어가지 않는다.
- 데이터 없음·조회 실패·표본 부족은 회색(`◌`)이며 초록으로 그리지 않는다.
- 화면 문구는 영어 원문을 `_()`로 감싸고, 한국어는 `src/console/locales/ko/system.json`에 둔다(`src/console/locales/README.md` 규칙). 에이전트 이름은 번역하지 않는다.
- 템플릿 부분 화면에 `style=` 속성을 쓰지 않는다(`test_partials_have_no_inline_style`). 스타일은 `src/console/static/console.css`에 둔다.
- 테스트 실행: `python -m pytest <경로> -q`(pyproject의 `pythonpath = ["src", "src/orchestrator"]`).
- 커밋 메시지 끝에 trailer 두 줄을 넣는다: `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`, `Copilot-Session: c781d9fd-2f62-4e7f-a3bc-37de237bb335`.
- 마크다운 표 셀 안의 `|`는 `\|`, 범위 `~`는 `\~`로 쓴다.

## Review Focus

- **`gateway` 조회 실패:** 타일이 모두 회색 "조회 실패"이고 그룹 머리 수치가 `—`여야 한다. 초록 타일이나 `정상 0`이 보이면 안 된다(Task 3 테스트).
- **화면을 처음 열 때(에이전트 섹션 캐시 없음):** 그룹 머리에 회색 `품질 —`가 보여야 한다. 표식이 없다고 품질이 괜찮다고 읽히면 안 된다(Task 3 테스트).
- **기간 전환(1시간 → 24시간):** 공유 `gateway` 캐시가 기간별로 나뉘어, 24시간 타일에 1시간 수치가 섞이지 않아야 한다(Task 2 테스트).
- **긴 에이전트 이름(`early-warning-investigator`):** 타일에서 잘려도 `<title>` 툴팁에 전체 이름이 있어야 한다(Task 4 테스트).
- **APIM 진단 구독(`gw-probe`)·빈 구독 행:** 어떤 타일에도 세지 않아야 한다(Task 3 테스트).

---

### Task 1: 에이전트 줄 정의와 `Console → Foundry` 화살표

**Files:**
- Modify: `src/console/system_rules.py`
- Test: `tests/console/test_system_rules.py`

**Interfaces:**
- Produces:
  - `AGENT_LANES: tuple[tuple[str, tuple[str, ...]], ...]`: (줄 키, 에이전트 이름들). 순서는 `("review", ("txn-classifier", "underwriting-analyst", "underwriting-reviewer"))`, `("post", ("early-warning-investigator", "collections-agent", "consent-notice-agent"))`, `("console", ("officer-assistant", "console-translator"))`, `("unused", ("data-assembly", "grievance-reply-agent"))`.
  - `UNUSED_AGENTS: frozenset[str]`: `"unused"` 줄의 이름들.
  - `agent_bucket(agent: str, level: Level, total: int) -> str`: `"ok"`·`"warn"`·`"bad"`·`"low"`·`"unused"` 중 하나.
  - `EDGES`에 `Edge("console", "foundry", "dep", "console|services.ai.azure.com")` 추가. 위치는 `Edge("orchestrator", "foundry", ...)` 바로 앞이다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_agent_lanes_cover_every_agent_once():
    names = [n for _, lane in AGENT_LANES for n in lane]
    assert sorted(names) == sorted(a.name for a in AGENTS)
    assert [k for k, _ in AGENT_LANES] == ["review", "post", "console", "unused"]
    assert UNUSED_AGENTS == {"data-assembly", "grievance-reply-agent"}


def test_agent_bucket():
    assert agent_bucket("underwriting-analyst", Level.OK, 100) == "ok"
    assert agent_bucket("underwriting-analyst", Level.WARN, 100) == "warn"
    assert agent_bucket("officer-assistant", Level.GRAY, 0) == "low"      # 활성 줄의 0건은 미사용이 아니다
    assert agent_bucket("collections-agent", Level.GRAY, 7) == "low"
    assert agent_bucket("data-assembly", Level.GRAY, 0) == "unused"
    assert agent_bucket("data-assembly", Level.GRAY, 5) == "low"           # 미사용 줄도 트래픽이 생기면 정상 규칙
    assert agent_bucket("grievance-reply-agent", Level.WARN, 40) == "warn"


def test_console_calls_foundry_directly():
    assert Edge("console", "foundry", "dep", "console|services.ai.azure.com") in EDGES
```

`test_graph_is_consistent`는 그대로 둔다(노드 수 14 유지).

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/console/test_system_rules.py -q`
Expected: FAIL(`ImportError: cannot import name 'AGENT_LANES'`)

- [ ] **Step 3: `system_rules.py`에 위 Interfaces 구현**

`agent_bucket`: `level`이 GRAY가 아니면 `level.value`를 그대로 돌려준다. GRAY이면 `agent in UNUSED_AGENTS and total == 0`일 때 `"unused"`, 아니면 `"low"`다.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/console/test_system_rules.py tests/console/test_system_service.py -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/console/system_rules.py tests/console/test_system_rules.py
git commit -m "feat(system): 에이전트 줄 정의와 Console → Foundry 화살표"
```

---

### Task 2: 흐름도·에이전트 표가 같은 `gateway` 스냅숏을 읽게 하기

**Files:**
- Modify: `src/console/system_service.py`(`Section`, `SystemHealth.__init__`, `_cached`, `_compute_flow`, `_compute_agents`)
- Test: `tests/console/test_system_service.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class GatewaySnapshot: version: int; rows: list[dict[str, Any]]; at: datetime`
  - `Section`에 필드 `gateway_version: int | None = None` 추가. 흐름도·에이전트 섹션은 계산에 쓴 스냅숏의 `version`을 싣는다.
  - `SystemHealth._gateway_fresh(hours: int) -> GatewaySnapshot | None`: `clock() - at < ttl`인 스냅숏만 돌려준다.
  - `SystemHealth._gateway_keep(hours: int, rows: list[dict]) -> GatewaySnapshot`: 잠금 안에서 새 스냅숏이 이미 있으면 그것을 돌려주고, 없으면 `version`을 1 올려 저장한다. 같은 진행 중 조회를 함께 쓴 두 섹션이 서로 다른 버전을 만들지 않게 한다.
  - `SystemHealth._gateway_version(hours: int) -> int | None`: 신선도와 관계없이 마지막 스냅숏의 버전.

**동작:**
- `_compute_flow`와 `_compute_agents`는 `_gateway_fresh(hours)`가 있으면 `gateway`를 조회하지 않고 그 행을 쓴다. 없으면 지금처럼 `self._logs("gateway", span)`를 제출하고, 마감 안에 성공했을 때만 `_gateway_keep`으로 저장한 뒤 돌려받은 스냅숏의 행을 쓴다. 실패·시간 초과는 저장하지 않는다. 그래서 늦게 끝난 결과도 캐시되지 않는다(`test_in_flight_query_is_reused_while_slow` 유지).
- `_cached`의 캐시 적중 조건에 다음을 더한다: `hit.gateway_version is None or hit.gateway_version == self._gateway_version(key[1])`. 다른 섹션이 새 스냅숏을 받아 오면 이전 스냅숏으로 만든 섹션은 TTL 안이어도 다시 계산한다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def _gw(sub, total, throttled=0):
    return {"subscription": sub, "api": "agents", "total": total, "failed": 0, "throttled": throttled,
            "blocked": 0, "backend_failed": 0, "p95_ms": 5}


def test_flow_and_agents_share_one_gateway_query_per_window():
    src = FakeSource(logs={"gateway": [_gw("gw-analyst", 100)]})
    s = SystemHealth(src, NONE)
    s.flow(1); s.agents(1)
    assert src.calls.count("gateway") == 1
    s.agents(24)
    assert src.calls.count("gateway") == 2                 # 기간이 다르면 따로 조회한다


def test_newer_gateway_snapshot_invalidates_older_section():
    now = [datetime(2026, 12, 4, tzinfo=UTC)]
    src = FakeSource(logs={"gateway": [_gw("gw-analyst", 100)]})
    s = SystemHealth(src, NONE, clock=lambda: now[0])
    s.flow(1)
    now[0] += timedelta(seconds=30); s.agents(1)          # 같은 스냅숏을 읽는다
    assert src.calls.count("gateway") == 1
    src.rows["gateway"] = [_gw("gw-analyst", 100, throttled=40)]
    now[0] += timedelta(seconds=31); s.flow(1)            # 흐름도 TTL 만료 → 새 스냅숏
    assert src.calls.count("gateway") == 2
    now[0] += timedelta(seconds=1)                         # 에이전트 섹션은 TTL 안이지만 스냅숏이 바뀌었다
    row = next(r for r in s.agents(1).data["rows"] if r["name"] == "underwriting-analyst")
    assert row["throttled"] == 40 and src.calls.count("gateway") == 2
```

기존 `test_compute_exception_becomes_failed_section_not_error`의 끝부분은 실패 섹션을 다시 계산하는지 보는 것이다. 이제 `gateway`는 공유 캐시에서 오므로, 그 확인을 `tokens` 호출 수로 바꾼다. 의도는 같다.

```python
    before = src.calls.count("tokens")
    s.agents(1)
    assert src.calls.count("tokens") == before + 1
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/console/test_system_service.py -q`
Expected: 새 테스트 두 개가 FAIL(`gateway` 호출 수 2 ≠ 1 등)

- [ ] **Step 3: 위 Interfaces와 동작 구현**

스냅숏 사전은 `dict[int, GatewaySnapshot]`이고 `threading.Lock` 하나로 보호한다. `_compute_flow`는 `alerts` 조회와 겹쳐 실행되도록 지금처럼 제출 → `self.alerts(hours)` → 수집 순서를 지킨다. 흐름도의 `rows["gateway"]`·`failed` 처리 방식은 그대로 둔다(스냅숏에서 왔으면 성공으로 본다).

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/console/test_system_service.py tests/console/test_system_page.py -q`
Expected: PASS(기존 테스트 포함)

- [ ] **Step 5: 커밋**

```bash
git add src/console/system_service.py tests/console/test_system_service.py
git commit -m "feat(system): 흐름도와 에이전트 표가 같은 gateway 스냅숏을 읽게 함"
```

---

### Task 3: 흐름도 데이터에 에이전트 타일·그룹 머리 카운트·품질 표식 추가

**Files:**
- Modify: `src/console/system_service.py`
- Test: `tests/console/test_system_service.py`

**Interfaces:**
- Consumes: Task 1 `AGENT_LANES`, `UNUSED_AGENTS`, `agent_bucket`. Task 2 공유 스냅숏.
- Produces:
  - 모듈 함수 `_own_rows(gateway: list[dict], subscription: str) -> list[dict]`: `subscription` 일치이면서 `api != "decision"`인 행.
  - 모듈 함수 `_agent_system(own: list[dict]) -> dict[str, Any]`: 키 `level`·`total`·`failed_pct`·`throttled`·`blocked`·`p95_ms`. `_agent_row`는 이 함수 결과를 펼쳐 쓰도록 바꾼다(행의 키와 값은 지금과 같다).
  - 모듈 함수 `_agent_tiles(gateway: list[dict] | None, quality: dict[str, Level] | None) -> tuple[list[dict], dict[str, int] | None, int | None]`. 반환값은 (타일들, 카운트, 품질 주의 수)다.
    - 타일 dict 키: `name`·`lane`·`level`·`total`·`failed_pct`·`throttled`·`bucket`·`quality_warn: bool`. 순서는 `AGENT_LANES` 순서다.
    - `gateway is None`(조회 실패)이면 모든 타일이 `level=Level.GRAY`, `total=0`, `failed_pct=None`, `throttled=0`, `bucket="failed"`, `quality_warn=False`이고, 카운트는 `None`이다.
    - 카운트: 버킷별 개수 사전(`"ok"`·`"warn"`·`"bad"`·`"low"`·`"unused"`, 없는 버킷은 0).
    - `quality is None`이면 품질 주의 수는 `None`이고 모든 `quality_warn=False`다. 아니면 `quality_warn = lane != "unused" and quality.get(name) is Level.WARN`이고, 품질 주의 수는 그 개수다.
  - 흐름도 `data`에 새 키 `agents`(타일들), `agent_counts`, `quality_warn`을 넣는다.
  - 품질 사전: `_compute_flow`는 `self._cache.get(("agents", hours))`를 **읽기만** 한다(`agents()`도, 잠금도 쓰지 않는다). 항목이 있고 `not data["quality_failed"]`이면 `{r["name"]: r["quality_level"] for r in data["rows"]}`이고, 아니면 `None`이다.

- [ ] **Step 1: 실패하는 테스트 작성**

테스트 파일 머리에 `from console.system_service import _agent_tiles`를 더한다(`_gw`는 Task 2에서 정의).

```python
def test_flow_tiles_match_agent_rows_and_lanes():
    gateway = [_gw("gw-analyst", 100, throttled=10), _gw("gw-officer-chat", 5), _gw("gw-probe", 500), _gw("", 50),
               {**_gw("gw-txn-classifier", 40), "api": "decision"}]
    s = SystemHealth(FakeSource(logs={"gateway": gateway}), NONE)
    flow, rows = s.flow(1).data, {r["name"]: r for r in s.agents(1).data["rows"]}
    tiles = {t["name"]: t for t in flow["agents"]}
    assert [t["name"] for t in flow["agents"]][:3] == ["txn-classifier", "underwriting-analyst", "underwriting-reviewer"]
    for name, t in tiles.items():
        assert (t["level"], t["total"], t["throttled"]) == (rows[name]["level"], rows[name]["total"], rows[name]["throttled"])
    assert tiles["underwriting-analyst"]["bucket"] == "warn"
    assert tiles["txn-classifier"]["total"] == 0           # decision API는 타일에 들어가지 않는다
    assert tiles["officer-assistant"]["bucket"] == "low"
    assert tiles["data-assembly"]["bucket"] == "unused"
    assert flow["agent_counts"] == {"ok": 0, "warn": 1, "bad": 0, "low": 7, "unused": 2}


def test_unused_lane_with_traffic_is_judged_normally():
    tiles = {t["name"]: t for t in SystemHealth(FakeSource(logs={"gateway": [_gw("gw-grievance", 30)]}), NONE).flow(1).data["agents"]}
    assert (tiles["grievance-reply-agent"]["bucket"], tiles["grievance-reply-agent"]["level"]) == ("ok", Level.OK)


def test_gateway_failure_greys_tiles_and_unknown_counts():
    flow = SystemHealth(FakeSource(fail={"gateway"}), NONE).flow(1).data
    assert {t["bucket"] for t in flow["agents"]} == {"failed"}
    assert {t["level"] for t in flow["agents"]} == {Level.GRAY}
    assert flow["agent_counts"] is None


def test_quality_marks_come_from_agents_cache_only():
    from console.system_quality import QualityInputs
    gateway = [_gw("gw-analyst", 100)]
    apps = [{"has_run": True, "has_assessment": i < 40, "flags": []} for i in range(50)]   # 80% < 95%
    src = FakeSource(logs={"gateway": gateway}, quality=QualityInputs(apps=apps))
    s = SystemHealth(src, NONE)
    first = s.flow(1).data
    assert first["quality_warn"] is None and not any(t["quality_warn"] for t in first["agents"])
    assert ("agents", 1) not in s._cache and "tokens" not in src.calls
    s.agents(1)
    s._cache.pop(("flow", 1))
    again = {t["name"]: t for t in s.flow(1).data["agents"]}
    assert again["underwriting-analyst"]["quality_warn"] is True
    assert s.flow(1).data["quality_warn"] == 1


def test_unused_lane_never_gets_quality_mark_and_none_quality_is_not_unknown():
    tiles, _, warn = _agent_tiles([], {"grievance-reply-agent": Level.WARN, "underwriting-analyst": Level.GRAY})
    assert warn == 0 and not any(t["quality_warn"] for t in tiles)
    tiles, _, warn = _agent_tiles([], {})                  # 품질 None(원천 없음)만 있어도 "모름"이 아니다
    assert warn == 0
```

`apps` 고정값은 `quality_rows` 기준 분석가 채택 40/50(80%)이다(계획 작성 시 확인함).

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/console/test_system_service.py -q`
Expected: FAIL(`KeyError: 'agents'`, `ImportError: _agent_tiles`)

- [ ] **Step 3: 위 Interfaces 구현**

`_compute_flow`에서 `gateway`가 `failed`에 있으면 `_agent_tiles(None, quality)`를 쓰고, 아니면 `_agent_tiles(rows["gateway"], quality)`를 쓴다. `_compute_agents`의 `own = [...]` 필터는 `_own_rows`로 바꾼다.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/console/test_system_service.py tests/console/test_system_page.py -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/console/system_service.py tests/console/test_system_service.py
git commit -m "feat(system): 흐름도 데이터에 에이전트 타일과 품질 표식 추가"
```

---

### Task 4: Foundry 그룹·타일 그리기, 표 행 앵커, 도움말

**Files:**
- Modify: `src/console/system_view.py`, `src/console/templates/_system_flow.html`, `src/console/templates/_system_agents.html`, `src/console/templates/system.html`, `src/console/static/console.css`, `src/console/locales/ko/system.json`
- Create: `tests/console/test_system_view.py`
- Test: `tests/console/test_system_page.py`

**Interfaces:**
- Consumes: Task 3 흐름도 `data["agents"]`·`data["agent_counts"]`·`data["quality_warn"]`, Task 1 `AGENT_LANES`.
- Produces(`flow_view` 반환 dict의 새 키):
  - `group`: `{"x", "y", "w", "h", "level", "symbol", "label", "metric", "link", "counts": str, "quality": str, "quality_level": Level}`. `foundry` 노드는 `nodes` 목록에서 빠지고 이 그룹으로 그린다. `level`·`symbol`·`metric`·`link`는 지금 foundry 노드 값 그대로다.
  - `lanes`: `[{"label": str, "x": int, "y": int}]`(`AGENT_LANES` 순서).
  - `tiles`: `[{"name", "x", "y", "w", "h", "level", "symbol", "metric": str, "title": str, "quality_warn": bool, "href": "#agent-<name>"}]`.
  - `system_view` 상수: `GROUP: tuple[int, int, int, int]`(x, y, w, h), `TILE_W`, `TILE_H`. 함수 `_box(key: str) -> tuple[float, float, float, float]`는 노드는 `POSITIONS` + `BOX_W/H`, `"foundry"`는 `GROUP`을 돌려준다. `_anchor(point, other, half_w, half_h)`는 화살표 끝을 각 상자 크기의 테두리에 맞춘다.

**문구(영어 원문 → `ko/system.json`):**

| 원문 | 한국어 |
|---|---|
| `Application review` | `신청 심사` |
| `Post-loan monitoring` | `사후 모니터링`(기존 키 재사용, 다른 파일 번역과 같아야 함) |
| `Console` | `콘솔` |
| `Unused (USD path)` | `미사용(USD 경로)` |
| `Unused` | `미사용` |
| `Normal %(n)s` | `정상 %(n)s` |
| `Caution %(n)s` | `주의 %(n)s` |
| `Critical %(n)s` | `이상 %(n)s` |
| `Low sample %(n)s` | `표본 적음 %(n)s` |
| `Unused %(n)s` | `미사용 %(n)s` |
| `Quality ▲%(n)s` | `품질 ▲%(n)s` |
| `Quality —` | `품질 —` |
| `Quality ▲` | `품질 ▲` |
| `Flow tiles show agent system status. A small "Quality ▲" mark means the adoption rate is below target; the tile color does not change. "Quality —" means quality is not known yet.` | `흐름도 타일은 에이전트 시스템 상태입니다. 작은 "품질 ▲" 표식은 채택률이 목표보다 낮다는 뜻이며 타일 색은 바뀌지 않습니다. "품질 —"는 품질을 아직 모른다는 뜻입니다.` |

**표시 규칙:**
- `counts`: 0이 아닌 버킷만 `ok → warn → bad → low → unused` 순서로 ` · `로 잇는다. `agent_counts is None`이면 `"—"`다.
- `quality`: `quality_warn is None`이면 `_("Quality —")`(회색)이다. 0이면 빈 문자열이고, 그 밖에는 `_("Quality ▲%(n)s", n=...)`(주의색)다.
- 타일 `metric`: `bucket == "failed"`이면 `_("Query failed")`, `"unused"`이면 `_("Unused")`다. 그 밖에는 `_("%(n)s calls", n=_compact(total))`이고, `total > 0`이면 ` · {failed_pct:.1f}% · 429 {throttled}`를 붙인다.
- 타일 `title`: 전체 이름 + 줄바꿈 없는 수치(`name · N calls · x% failed · 429 n`).
- 타일 이름은 SVG에서 잘리지 않게 줄인다(예: 18자 넘으면 `…`). 전체 이름은 `<title>`에 있다.
- 에이전트 표 행: 이름에 공백이 없는 행에만 `id="agent-{{ r.name }}"`을 붙인다(Decision-1.1 행 제외).
- 도움말 `<ul>`의 기호 설명 줄 앞에 위 도움말 문장 한 줄을 넣는다.
- 좌표: 캔버스를 키워도 된다. 시작안은 캔버스 약 1240×700, 그룹을 아래 가운데, `APIM`·`Models`를 그룹 오른쪽, `Cosmos`·`AI Search`는 그룹과 겹치지 않는 왼쪽이다. `Console → Foundry` 화살표가 다른 상자를 가로지르지 않게 맞춘다(시각 확인은 Task 5).
- CSS: 그룹은 `<g class="node group lv-…">`로 그려 기존 `.node.lv-*` 색을 쓴다. 타일은 `<g class="tile lv-{{ t.level }}">`(테스트가 이 접두를 센다), 스타일 `.tile.lv-*`, 품질 표식 `.q-mark`, 줄 이름 `.lane-label`, 그룹 머리의 회색 `품질 —` `.q-unknown`을 더한다. `.flow-svg`의 `min-width`는 새 캔버스에 맞게 조정한다.

- [ ] **Step 1: 실패하는 테스트 작성**

`tests/console/test_system_view.py`:

```python
from console.system_service import Links, SystemHealth
from console.system_view import flow_view
from tests.console.conftest import FakeSource


def _rects(view):
    g = view["group"]
    nodes = [(n["x"], n["y"], view["box_w"], view["box_h"]) for n in view["nodes"]]
    return (g["x"], g["y"], g["w"], g["h"]), nodes, [(t["x"], t["y"], t["w"], t["h"]) for t in view["tiles"]]


def _overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def test_flow_layout_has_no_overlaps():
    view = flow_view(SystemHealth(FakeSource(), Links(None, None, None)).flow(1).data)
    group, nodes, tiles = _rects(view)
    boxes = nodes + [group]
    assert all(0 <= x and 0 <= y and x + w <= view["width"] and y + h <= view["height"] for x, y, w, h in boxes)
    assert not any(_overlap(a, b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
    assert all(group[0] <= x and group[1] <= y and x + w <= group[0] + group[2] and y + h <= group[1] + group[3]
               for x, y, w, h in tiles)
    assert not any(_overlap(a, b) for i, a in enumerate(tiles) for b in tiles[i + 1:])
    assert "foundry" not in {n["key"] for n in view["nodes"]} and len(view["tiles"]) == 10
```

`tests/console/test_system_page.py`에 추가:

```python
def test_flow_draws_agent_group_tiles_and_links(key):
    gateway = [{"subscription": "gw-early-warning", "api": "agents", "total": 100, "failed": 0, "throttled": 10,
                "blocked": 0, "backend_failed": 0, "p95_ms": 900}]
    body = _client(key, _health(logs={"gateway": gateway})).get("/system/flow?hours=1", headers=principal(AUDITOR)).text
    assert 'class="node group' in body and "신청 심사" in body and "미사용(USD 경로)" in body
    assert 'href="#agent-early-warning-investigator"' in body and "<title>early-warning-investigator" in body
    assert "주의 1" in body and "미사용 2" in body and "품질 —" in body
    assert "100건 · 0.0% · 429 10" in body


def test_flow_gateway_failure_shows_gray_tiles_not_green(key):
    body = _client(key, _health(fail={"gateway"})).get("/system/flow?hours=1", headers=principal(AUDITOR)).text
    tiles = body.split('class="tile ')[1:]
    assert len(tiles) == 10 and all(t.startswith("lv-gray") for t in tiles) and "조회 실패" in body


def test_agents_rows_have_anchors(key):
    body = _client(key, _health()).get("/system/agents", headers=principal(AUDITOR)).text
    assert 'id="agent-underwriting-analyst"' in body and 'id="agent-txn-classifier (' not in body
```

- [ ] **Step 2: 실패 확인**

Run: `python -m pytest tests/console/test_system_view.py tests/console/test_system_page.py -q`
Expected: FAIL(`KeyError: 'group'` 등)

- [ ] **Step 3: `system_view.py`·템플릿·CSS·카탈로그 구현**

`flow_view`에서 `foundry` 노드를 `nodes` 대신 `group`으로 옮긴다. 화살표 끝점은 `_box`로 구한 양쪽 상자 크기로 `_anchor`를 부른다. 타일 좌표는 `GROUP` 안쪽에서 머리 높이와 줄 이름 폭을 뺀 영역에 `AGENT_LANES` 순서로 놓는다. 템플릿은 그룹 → 줄 이름 → 타일(각각 `<a href="#agent-…">`) 순으로 그리고, 화살표는 지금처럼 노드보다 먼저 그린다.

- [ ] **Step 4: 통과 확인**

Run: `python -m pytest tests/console -q -k "system or preview"`
Expected: PASS(`test_partials_have_no_inline_style`, `test_flow_draws_nodes_edges_and_links` 포함)

- [ ] **Step 5: 커밋**

```bash
git add src/console/system_view.py src/console/templates/_system_flow.html src/console/templates/_system_agents.html src/console/templates/system.html src/console/static/console.css src/console/locales/ko/system.json tests/console/test_system_view.py tests/console/test_system_page.py
git commit -m "feat(system): 흐름도에 Foundry 에이전트 그룹과 타일 그리기"
```

---

### Task 5: 미리보기 데이터, 실데이터 확인, 운영 문서

**Files:**
- Modify: `src/consolepreview/fixtures.py`(`PreviewSystemSource`), `docs/runbook/operate.md`("시스템 상태 화면" 절)
- Test: `tests/console/test_preview.py`(기존)

- [ ] **Step 1: 미리보기 고정값 수정**

- `GATEWAY`에서 `gw-data-assembly`·`gw-grievance` 행을 뺀다. 그래야 미사용 회색 두 개가 보인다.
- APIM 합계는 575, 429는 37이다(약 6.4%, 경보는 계속 켜짐). `ROWS["requests"]`의 `apim-preview` 행과 `alert-gateway-throttle` 반환값의 `total`을 575로 맞추고 주석을 고친다.
- `dependencies`에 `{"role": "console", "target": "aispreview.services.ai.azure.com", "total": 90, "failed": 0, "p95_ms": 1500}`을 더한다.
- 결과는 정상 5, 주의 2(analyst·early-warning), 표본 적음 1(consent-notice 10건), 미사용 2, 품질 ▲1(analyst 47/50)이다.

- [ ] **Step 2: 미리보기 확인**

Run: `python -m pytest tests/console/test_preview.py -q`
Expected: PASS

미리보기 서버를 띄워 `/system`을 브라우저로 연다(실행 방법은 `src/consolepreview` README나 모듈 docstring 참고). 다음을 확인한다.
- 화살표가 상자를 가로지르지 않는지
- 타일 이름·수치가 잘리지 않는지
- 60초 뒤 그룹 머리가 `품질 —`에서 `품질 ▲1`로 바뀌는지
- 타일을 누르면 표 행으로 이동하는지

좌표 문제가 보이면 `system_view.py` 상수만 고치고 `test_system_view.py`를 다시 돌린다.

- [ ] **Step 3: `console → services.ai.azure.com` 실데이터 확인(spec "확인 필요" 1)**

Run(배포 작업 영역 접근이 있을 때): `az monitor log-analytics query -w <MONITOR_WORKSPACE_ID> --analytics-query "AppDependencies | where TimeGenerated > ago(1d) and AppRoleName startswith 'console' and Target contains 'services.ai.azure.com' | summarize count()" -o tsv`

Expected: 0보다 큰 수. 0이거나 접근할 수 없으면 화살표는 그대로 두고, Step 4 문서에 "콘솔 → Foundry 화살표는 의존성 행이 없으면 회색"이라고 적는다.

- [ ] **Step 4: 운영 문서 갱신**

`docs/runbook/operate.md` "시스템 상태 화면" 절에 흐름도 설명 단락을 더한다.
- Foundry 그룹과 네 줄 구성
- 타일 색 = 시스템 판정(표와 같은 값)
- 품질 ▲ 표식과 `품질 —`의 뜻, 첫 화면에서 `품질 —`였다가 다음 갱신에 채워질 수 있다는 점
- 미사용 줄 규칙(0건이면 미사용, 트래픽이 생기면 정상 판정)
- 표본 적음 칸
- 타일 클릭 시 표 행으로 이동
- 그룹 머리 카운트는 배지에 들어가지 않는다는 점
- Step 3 결과

같은 절의 "조회 결과는 (부분, 기간) 단위로 … 캐시" 문장에 "APIM 조회 결과는 흐름도와 에이전트 표가 같은 것을 공유한다"를 덧붙인다. 표 셀의 `|`·`~` 이스케이프 규칙을 지킨다.

- [ ] **Step 5: 전체 확인과 커밋**

Run: `python -m pytest tests/console -q`
Expected: PASS

```bash
git add src/consolepreview/fixtures.py docs/runbook/operate.md
git commit -m "docs(system): 흐름도 에이전트 그룹 운영 설명과 미리보기 데이터"
```
