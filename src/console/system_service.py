"""시스템 상태(/system) 조회 서비스. Azure 호출은 SystemSource 뒤에 숨기고 이 모듈은 azure.*를 import하지 않는다.

섹션(summary·flow·agents·alerts)은 (섹션, 기간) 키별로 성공한 결과만 ttl초 캐시하고, 원천 호출마다 제한 시간을 둔다.
한 섹션이 실패하거나 느려도 다른 섹션은 영향을 받지 않는다.
"""
import base64
import gzip
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

from console.system_quality import Quality, QualityInputs, quality_rows
from console.system_rules import (
    AGENT_LANES,
    AGENTS,
    ALERT_TARGET,
    DECISION_ROW,
    EDGES,
    NODES,
    Level,
    agent_bucket,
    agent_system_level,
    badge,
    edge_level,
    node_level,
    quality_level,
)

_LOG = logging.getLogger("console.system")

QUALITY_HOURS = 24

# 4xx(429 제외)는 클라이언트 오류라 노드 실패로 세지 않는다. 5xx·429·숫자가 아니거나 빈 코드는 실패다.
_FAILED = 'Success == false and not(ResultCode matches regex "^4[0-9][0-9]$" and ResultCode != "429")'

# 열 이름과 값은 배포 환경 Log Analytics에서 확인했다(spec "위험·확인 필요").
QUERIES: dict[str, str] = {
    "requests": f"AppRequests | summarize total = count(), failed = countif({_FAILED}) by role = AppRoleName",
    # requests와 같은 규칙이다. Cosmos SDK의 query plan 400, Foundry의 확인용 404 같은 정상 4xx를 실패로 세지 않는다.
    # 429 뒤 같은 작업·이름의 다음 호출이 35초 안에 있으면 재시도로 회복된 것으로 보고 실패에서 빼 따로 센다
    # (agents/runtime.py 백오프 상한 30초 + 여유). 2026-11-28 Foundry 429 96건 중 77건이 이렇게 회복됐고,
    # 남은 19건은 GatewayThrottled 예외 19건과 일치했다.
    "dependencies": (
        "AppDependencies | sort by OperationId asc, Name asc, TimeGenerated asc "
        '| extend retried = ResultCode == "429" and isnotempty(OperationId) '
        "and next(OperationId) == OperationId and next(Name) == Name and next(TimeGenerated) - TimeGenerated <= 35s "
        f"| summarize total = count(), failed = countif({_FAILED} and not(retried)), retried = countif(retried), "
        "p95_ms = percentile(DurationMs, 95) by role = AppRoleName, target = Target"
    ),
    "gateway": (
        "ApiManagementGatewayLogs | summarize total = count(), failed = countif(ResponseCode >= 500), "
        "throttled = countif(ResponseCode == 429), blocked = countif(ResponseCode in (401, 403)), "
        "backend_failed = countif(BackendResponseCode >= 500), p95_ms = percentile(TotalTime, 95) "
        "by subscription = ApimSubscriptionId, api = ApiId"
    ),
    # llm-emit-token-metric은 Prompt/Completion/Total Tokens를 따로 보낸다. 합계만 쓰고, agent 차원은 APIM 구독 이름(gw-*)이다.
    # AppMetrics는 지표 네임스페이스(ama-llm)를 열이나 Properties에 남기지 않으므로 agent 차원이 gw-*인 것으로 가른다.
    "tokens": (
        'AppMetrics | where Name == "Total Tokens" and tostring(Properties.agent) startswith "gw-" '
        "| summarize tokens = sum(Sum) by agent = tostring(Properties.agent)"
    ),
    "appgw": "AGWAccessLogs | summarize total = count(), failed = countif(HttpStatus >= 500)",
    "exceptions": (
        "AppExceptions | summarize n = count() by role = AppRoleName, type = ExceptionType "
        "| project role, type, count = n | top 10 by count desc"
    ),
    "chat": (
        'AppTraces | where Message startswith "officer_chat " and Message !contains " topic=" '
        '| parse Message with * " result=" result " " * | where isnotempty(result) '
        "| summarize n = count() by result"
    ),
    "translate": (
        'AppTraces | where Message startswith "machine_translate " '
        '| parse Message with * " result=" result " " * | summarize n = count() by result'
    ),
    "pretranslate": 'AppTraces | where Message startswith "pretranslate batch failed" | summarize n = count()',
}

_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="system-health")

_AVAILABILITY_RANK = {"Available": 0, "Unknown": 1, "Degraded": 2, "Unavailable": 3}
_COSMOS_FREE_AGENTS = {"officer-assistant", "console-translator"}
_DURATION = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


class SystemSource(Protocol):
    def resources(self) -> list[dict[str, str]]: ...

    def logs(self, name: str, kql: str, timespan: timedelta) -> list[dict[str, Any]]: ...

    def cosmos_quality(self, since: datetime) -> QualityInputs: ...


def load_alerts() -> list[dict]:
    path = Path(__file__).resolve().parents[1] / "shared" / "ops_alerts.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _duration(iso: str) -> timedelta:
    match = _DURATION.match(iso)
    if not match or not any(match.groups()):
        raise ValueError(f"unsupported duration: {iso}")
    days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    return timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)


@dataclass(frozen=True)
class Links:
    appi_id: str | None
    workbook_id: str | None
    apim_id: str | None

    def resource(self, resource_id: str) -> str:
        return f"https://portal.azure.com/#@/resource{resource_id}/overview"

    def logs(self, kql: str) -> str | None:
        if not self.appi_id:
            return None
        packed = base64.b64encode(gzip.compress(kql.encode("utf-8"))).decode("ascii")
        return (
            "https://portal.azure.com/#blade/Microsoft_Azure_Monitoring_Logs/LogsBlade/resourceId/"
            f"{quote(self.appi_id, safe='')}/source/LogsBlade.AnalyticsShareLinkToQuery/query/{quote(packed, safe='')}"
        )


@dataclass(frozen=True)
class Section:
    ok: bool
    data: Any
    at: datetime
    error: str | None = None
    gateway_version: int | None = None


@dataclass(frozen=True)
class GatewaySnapshot:
    version: int
    rows: list[dict[str, Any]]
    at: datetime


def _int(value: Any) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _opt_float(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _sum(rows: list[dict], failed_key: str = "failed") -> tuple[int, int, float | None]:
    p95s = [p for r in rows if (p := _opt_float(r.get("p95_ms"))) is not None]
    return sum(_int(r.get("total")) for r in rows), sum(_int(r.get(failed_key)) for r in rows), max(p95s, default=None)


def _throttle_pct(gateway: list[dict]) -> float | None:
    """APIM 전체(모든 구독·API) 429 비율(%). 호출이 없으면 None."""
    total = sum(_int(r.get("total")) for r in gateway)
    return sum(_int(r.get("throttled")) for r in gateway) * 100 / total if total else None


def _own_rows(gateway: list[dict], subscription: str) -> list[dict]:
    """구독이 같고 decision API가 아닌(에이전트 자신의) 게이트웨이 행."""
    return [r for r in gateway if r.get("subscription") == subscription and r.get("api") != "decision"]


def _agent_system(own: list[dict]) -> dict[str, Any]:
    total, bad, p95 = _sum(own)
    throttled = sum(_int(r.get("throttled")) for r in own)
    return {
        "level": agent_system_level(total, bad, throttled),
        "total": total,
        "failed_pct": bad * 100 / total if total else None,
        "throttled": throttled,
        "blocked": sum(_int(r.get("blocked")) for r in own),
        "p95_ms": p95,
    }


_AGENT_BY_NAME = {a.name: a for a in AGENTS}


def _agent_tiles(
    gateway: list[dict] | None, quality: dict[str, Level] | None
) -> tuple[list[dict], dict[str, int] | None, int | None]:
    """흐름도의 에이전트 타일을 AGENT_LANES 순서로 만든다. gateway가 None이면(조회 실패) 모두 회색 "실패" 타일이고
    품질 주의 표식도 전부 끈다(조회 실패 타일에 지난 품질 표식이 남지 않게 한다). 이때 그룹 머리 품질 합계도
    (캐시된 품질이 있어도) None으로 둬 "품질 —"가 보이게 한다. 0을 돌려주면 "모든 에이전트가 품질 목표를
    충족"으로 읽혀, 숨겨진 캐시 주의가 거짓으로 괜찮다고 보일 수 있다."""
    tiles: list[dict] = []
    for lane, names in AGENT_LANES:
        for name in names:
            if gateway is None:
                level, total, failed_pct, throttled, bucket = Level.GRAY, 0, None, 0, "failed"
                quality_warn = False
            else:
                own = _own_rows(gateway, _AGENT_BY_NAME[name].subscription)
                system = _agent_system(own)
                level, total, failed_pct, throttled = system["level"], system["total"], system["failed_pct"], system["throttled"]
                bucket = agent_bucket(name, level, total)
                quality_warn = quality is not None and lane != "unused" and quality.get(name) is Level.WARN
            tiles.append({
                "name": name, "lane": lane, "level": level, "total": total,
                "failed_pct": failed_pct, "throttled": throttled, "bucket": bucket, "quality_warn": quality_warn,
            })
    counts = None
    if gateway is not None:
        counts = dict.fromkeys(("ok", "warn", "bad", "low", "unused"), 0)
        for t in tiles:
            counts[t["bucket"]] += 1
    quality_warn_total = None if gateway is None or quality is None else sum(1 for t in tiles if t["quality_warn"])
    return tiles, counts, quality_warn_total


def _error_name(exc: BaseException) -> str:
    return "timeout" if isinstance(exc, TimeoutError) else type(exc).__name__


class SystemHealth:
    def __init__(
        self,
        source: SystemSource,
        links: Links,
        *,
        alerts: list[dict] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        ttl: float = 60.0,
        timeout: float = 10.0,
    ):
        self.source = source
        self.links = links
        self.alert_rules = load_alerts() if alerts is None else alerts
        self.clock = clock
        self.ttl = timedelta(seconds=ttl)
        self.timeout = timeout
        self._cache: dict[tuple[str, int | None], Section] = {}
        self._locks: dict[tuple[str, int | None], threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._inflight: dict[tuple[str, timedelta | None], Future] = {}
        self._inflight_guard = threading.Lock()
        self._gateway_snapshots: dict[int, GatewaySnapshot] = {}
        self._gateway_guard = threading.Lock()

    # 캐시와 원천 호출

    def _cached(self, key: tuple[str, int | None], compute: Callable[[], Section]) -> Section:
        with self._locks_guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            hit = self._cache.get(key)
            if (
                hit is not None
                and self.clock() - hit.at < self.ttl
                and (hit.gateway_version is None or hit.gateway_version == self._gateway_version(key[1]))
            ):
                return hit
            try:
                section = compute()
            except Exception as exc:  # 조회 밖(규칙·집계)의 예외도 500 대신 회색 실패로 돌려준다
                _LOG.warning("system health section failed section=%s error=%s", key[0], type(exc).__name__)
                section = self._failed(_error_name(exc))
            if section.ok:
                self._cache[key] = section
            else:
                self._cache.pop(key, None)
            return section

    def _submit(self, calls: dict[str, tuple[timedelta | None, Callable[[], Any]]]) -> tuple[dict[str, Future], float]:
        return {name: self._start((name, span), fn) for name, (span, fn) in calls.items()}, time.monotonic() + self.timeout

    def _start(self, key: tuple[str, timedelta | None], fn: Callable[[], Any]) -> Future:
        """같은 (이름, 기간) 조회가 진행 중이면 새로 내지 않고 그 future를 재사용한다. 느린 원천에서 작업자가 쌓이지 않게 한다."""
        with self._inflight_guard:
            running = self._inflight.get(key)
            if running is not None and not running.done():
                return running
            future = self._inflight[key] = _POOL.submit(fn)

        def clear(done: Future) -> None:
            with self._inflight_guard:
                if self._inflight.get(key) is done:
                    del self._inflight[key]

        future.add_done_callback(clear)
        return future

    @staticmethod
    def _collect(pending: tuple[dict[str, Future], float]) -> dict[str, tuple[Any, str | None]]:
        futures, deadline = pending
        results: dict[str, tuple[Any, str | None]] = {}
        for name, future in futures.items():
            try:
                results[name] = (future.result(timeout=max(0.0, deadline - time.monotonic())), None)
            except Exception as exc:  # 한 조회의 실패가 섹션 전체로 번지지 않게 이름만 남긴다
                _LOG.warning("system health query failed name=%s error=%s", name, type(exc).__name__)
                results[name] = (None, _error_name(exc))
        return results

    def _logs(self, name: str, span: timedelta) -> tuple[timedelta, Callable[[], list[dict[str, Any]]]]:
        return span, partial(self.source.logs, name, QUERIES[name], span)

    def _failed(self, error: str) -> Section:
        return Section(False, None, self.clock(), error)

    # gateway 스냅숏: 흐름도·에이전트 섹션이 기간(hours)별로 같은 조회 결과를 나눠 쓴다.

    def _gateway_fresh(self, hours: int) -> GatewaySnapshot | None:
        snapshot = self._gateway_snapshots.get(hours)
        if snapshot is not None and self.clock() - snapshot.at < self.ttl:
            return snapshot
        return None

    def _gateway_keep(self, hours: int, rows: list[dict[str, Any]]) -> GatewaySnapshot:
        """잠금 안에서 저장한다. 신선한 스냅숏이 이미 있으면(다른 섹션이 먼저 저장했거나, 같은 진행 중
        조회를 함께 기다려 만든 것이면) 그것을 그대로 돌려주고, 느리게 도착한 쪽의(어쩌면 더 오래된) rows로
        덮어쓰지 않는다. 신선한 스냅숏이 없을 때만 version을 1 올려 저장한다."""
        with self._gateway_guard:
            existing = self._gateway_snapshots.get(hours)
            if existing is not None and self.clock() - existing.at < self.ttl:
                return existing
            version = (existing.version if existing is not None else 0) + 1
            snapshot = GatewaySnapshot(version, rows, self.clock())
            self._gateway_snapshots[hours] = snapshot
            return snapshot

    def _gateway_version(self, hours: int) -> int | None:
        snapshot = self._gateway_snapshots.get(hours)
        return snapshot.version if snapshot is not None else None

    # 경보

    def alerts(self, hours: int) -> Section:
        return self._cached(("alerts", hours), partial(self._compute_alerts, hours))

    def _compute_alerts(self, hours: int) -> Section:
        calls: dict[str, tuple[timedelta | None, Callable[[], Any]]] = {
            a["name"]: (_duration(a["window"]), partial(self.source.logs, a["name"], a["query"], _duration(a["window"])))
            for a in self.alert_rules
        }
        calls["exceptions"] = self._logs("exceptions", timedelta(hours=hours))
        results = self._collect(self._submit(calls))
        alerts = []
        for a in self.alert_rules:
            rows, err = results[a["name"]]
            alerts.append({
                "name": a["name"],
                "description": a["description"],
                "title": a.get("title", a["description"]),
                "met": None if err else len(rows) > 0,
                "link": self.links.logs(a["query"]),
            })
        rows, err = results["exceptions"]
        exceptions = None if err else [
            {"role": _text(r.get("role")), "type": _text(r.get("type")), "count": _int(r.get("count"))} for r in rows
        ]
        return Section(True, {"alerts": alerts, "exceptions": exceptions}, self.clock())

    # 흐름도

    def flow(self, hours: int) -> Section:
        return self._cached(("flow", hours), partial(self._compute_flow, hours))

    def _compute_flow(self, hours: int) -> Section:
        span = timedelta(hours=hours)
        fresh = self._gateway_fresh(hours)
        calls: dict[str, tuple[timedelta | None, Callable[[], Any]]] = {"resources": (None, self.source.resources)}
        calls.update({name: self._logs(name, span) for name in ("requests", "dependencies", "appgw")})
        if fresh is None:
            calls["gateway"] = self._logs("gateway", span)
        pending = self._submit(calls)
        alerts = self.alerts(hours)  # 위 조회와 겹쳐 실행되도록 결과를 모으기 전에 부른다
        results = self._collect(pending)

        failed = {name for name, (_, err) in results.items() if err}
        rows = {name: [] if name in failed else value for name, (value, _) in results.items()}
        gateway_version = fresh.version if fresh is not None else None
        if fresh is not None:
            rows["gateway"] = fresh.rows
        elif "gateway" not in failed:
            snapshot = self._gateway_keep(hours, rows["gateway"])
            rows["gateway"] = snapshot.rows
            gateway_version = snapshot.version
        alert_list = alerts.data["alerts"] if alerts.ok else []
        if not alerts.ok or any(a["met"] is None for a in alert_list):
            failed.add("alerts")
        met_nodes = {ALERT_TARGET[a["name"]] for a in alert_list if a["met"] and a["name"] in ALERT_TARGET}

        edges = [self._edge(e, rows, failed) for e in EDGES]
        nodes, others = self._nodes(rows, edges, failed, met_nodes)
        resources = rows["resources"]
        order = ("resources", "requests", "dependencies", "gateway", "appgw", "alerts")
        gateway_rows = None if "gateway" in failed else rows["gateway"]
        agent_tiles, agent_counts, quality_warn = _agent_tiles(gateway_rows, self._agent_quality(hours))
        data = {
            "nodes": nodes,
            "edges": [{k: v for k, v in e.items() if k != "source"} for e in edges],
            "others": others,
            "failed_parts": [name for name in order if name in failed],
            "available": sum(1 for r in resources if r.get("availability") == "Available"),
            "resources": len(resources),
            "throttle_pct": None if "gateway" in failed else _throttle_pct(rows["gateway"]),
            "agents": agent_tiles,
            "agent_counts": agent_counts,
            "quality_warn": quality_warn,
        }
        return Section(True, data, self.clock(), gateway_version=gateway_version)

    def _agent_quality(self, hours: int) -> dict[str, Level] | None:
        """agents 섹션을 계산하지 않고, TTL 안에 있는 캐시 결과가 있을 때만 읽는다(에이전트 섹션 조회를 기다리지 않는다).
        TTL이 지난 캐시는 더 이상 "최근" 품질이 아니므로 모름(None)으로 취급한다(스펙: agents 캐시를 TTL 이내에서만 쓴다)."""
        cached = self._cache.get(("agents", hours))
        if cached is None or cached.data["quality_failed"] or self.clock() - cached.at >= self.ttl:
            return None
        return {r["name"]: r["quality_level"] for r in cached.data["rows"]}

    @staticmethod
    def _edge(edge, rows: dict[str, list], failed: set[str]) -> dict[str, Any]:
        source_name = {"dep": "dependencies", "requests": "requests", "gateway": "gateway", "appgw": "appgw"}.get(edge.source)
        retried = 0
        match edge.source:
            case "dep":
                roles, _, target = edge.match.partition("|")
                prefixes = tuple(roles.split(","))
                picked = [r for r in rows["dependencies"]
                          if _text(r.get("role")).lower().startswith(prefixes) and target in _text(r.get("target")).lower()]
                total, bad, p95 = _sum(picked)
                retried = sum(_int(r.get("retried")) for r in picked)
            case "requests":
                picked = [r for r in rows["requests"] if _text(r.get("role")).lower().startswith(edge.match)]
                total, bad, p95 = _sum(picked)
            case "appgw":
                total, bad, p95 = _sum(rows["appgw"])
            case "gateway":
                subscriptions = {a.subscription for a in AGENTS}
                if edge.match == "agents":
                    total, bad, p95 = _sum([r for r in rows["gateway"]
                                            if r.get("subscription") in subscriptions and r.get("api") != "decision"])
                elif edge.match == "decision":
                    total, bad, p95 = _sum([r for r in rows["gateway"] if r.get("api") == "decision"])
                else:
                    total, bad, p95 = _sum(rows["gateway"], "backend_failed")
            case _:
                total, bad, p95 = 0, 0, None
        unknown = edge.source == "none" or source_name in failed
        return {
            "src": edge.src, "dst": edge.dst, "source": source_name, "dashed": edge.dashed,
            "level": Level.GRAY if unknown else edge_level(total, bad),
            "total": total, "failed": bad, "retried": retried, "p95_ms": p95,
        }

    def _nodes(self, rows: dict[str, list], edges: list[dict], failed: set[str], met_nodes: set[str]):
        matched_ids: set[str] = set()
        nodes: dict[str, dict[str, Any]] = {}
        for node in NODES:
            found = [r for r in rows["resources"]
                     if _text(r.get("type")).lower() in node.resource_types
                     and _text(r.get("name")).lower().startswith(node.name_prefixes)]
            matched_ids.update(r.get("id") for r in found)
            health = None
            link = None
            if found:
                top = max(found, key=lambda r: _AVAILABILITY_RANK.get(r.get("availability"), 1))
                health = top.get("availability") if top.get("availability") in _AVAILABILITY_RANK else "Unknown"
                link = self.links.resource(top["id"])
            elif node.key == "apim" and self.links.apim_id:
                link = self.links.resource(self.links.apim_id)

            if node.roles:
                picked = [r for r in rows["requests"] if _text(r.get("role")).lower().startswith(node.roles)]
                total, bad, _ = _sum(picked)
                needs = {"requests"}
            elif node.outgoing:
                # 이 노드가 한쪽 끝인 dep 화살표(호출자는 모두 워커 역할: Service Bus 수신·Cosmos·Foundry 등)를 센다.
                related = [e for e in edges if e["source"] == "dependencies" and node.key in (e["src"], e["dst"])]
                total, bad = sum(e["total"] for e in related), sum(e["failed"] for e in related)
                needs = {"dependencies"}
            else:
                related = [e for e in edges if e["source"] and (e["dst"] == node.key or (e["source"] == "appgw" and e["src"] == node.key))]
                total, bad = sum(e["total"] for e in related), sum(e["failed"] for e in related)
                needs = {e["source"] for e in related}

            note = None
            if "resources" in failed or needs & failed:
                level, note = Level.GRAY, "query failed"
            elif not found and node.pausable:
                level, note = Level.GRAY, "paused"
            else:
                level = node_level(health, total, bad)
            if node.key in met_nodes:
                level = Level.BAD
            nodes[node.key] = {"level": level, "health": health, "total": total, "failed": bad, "link": link, "note": note}

        others = [
            {"name": _text(r.get("name")), "type": _text(r.get("type")),
             "level": node_level(r.get("availability"), 0, 0), "link": self.links.resource(r["id"])}
            for r in rows["resources"] if r.get("id") not in matched_ids
        ]
        return nodes, others

    # 에이전트 표

    def agents(self, hours: int) -> Section:
        return self._cached(("agents", hours), partial(self._compute_agents, hours))

    def _compute_agents(self, hours: int) -> Section:
        span, day = timedelta(hours=hours), timedelta(hours=QUALITY_HOURS)
        since = self.clock() - day
        fresh = self._gateway_fresh(hours)
        calls: dict[str, tuple[timedelta | None, Callable[[], Any]]] = {
            "tokens": self._logs("tokens", span),
            "cosmos": (day, partial(self.source.cosmos_quality, since)),
            "chat": self._logs("chat", day),
            "translate": self._logs("translate", day),
            "pretranslate": self._logs("pretranslate", day),
        }
        if fresh is None:
            calls["gateway"] = self._logs("gateway", span)
        results = self._collect(self._submit(calls))

        if fresh is not None:
            gateway, gateway_version = fresh.rows, fresh.version
        else:
            gateway, err = results["gateway"]
            if err:
                return self._failed(err)
            snapshot = self._gateway_keep(hours, gateway)
            gateway, gateway_version = snapshot.rows, snapshot.version
        bad_sources = {name for name, (_, e) in results.items() if e}

        tokens = None if "tokens" in bad_sources else {_text(r.get("agent")): _int(r.get("tokens")) for r in results["tokens"][0]}
        inputs = results["cosmos"][0] if "cosmos" not in bad_sources else QualityInputs()
        if not isinstance(inputs, QualityInputs):
            inputs, bad_sources = QualityInputs(), bad_sources | {"cosmos"}
        inputs = replace(
            inputs,
            chat_results={_text(r.get("result")): _int(r.get("n")) for r in results["chat"][0] or []},
            translate_results={_text(r.get("result")): _int(r.get("n")) for r in results["translate"][0] or []},
            pretranslate_failures=sum(_int(r.get("n")) for r in results["pretranslate"][0] or []),
        )
        quality = quality_rows(inputs)
        unavailable = set()
        if "cosmos" in bad_sources:
            unavailable |= quality.keys() - _COSMOS_FREE_AGENTS
        if "chat" in bad_sources:
            unavailable.add("officer-assistant")
        if bad_sources & {"translate", "pretranslate"}:
            unavailable.add("console-translator")

        rows = []
        for agent in AGENTS:
            own = _own_rows(gateway, agent.subscription)
            q = None if agent.name in unavailable else quality.get(agent.name)
            tok = None if tokens is None else tokens.get(agent.subscription, 0)
            rows.append(self._agent_row(
                agent.name, own, tok, None if tok is None else tok / (hours * 60) * 100 / agent.tpm, q,
                f'ApiManagementGatewayLogs | where ApimSubscriptionId == "{agent.subscription}" and ResponseCode >= 400 '
                "| order by TimeGenerated desc | take 50",
            ))
            if agent.name == "txn-classifier":
                rows.append(self._agent_row(
                    DECISION_ROW, [r for r in gateway if r.get("api") == "decision"], None, None, None,
                    'ApiManagementGatewayLogs | where ApiId == "decision" and ResponseCode >= 400 '
                    "| order by TimeGenerated desc | take 50",
                ))
        return Section(True, {"rows": rows, "quality_failed": bool(bad_sources)}, self.clock(), gateway_version=gateway_version)

    def _agent_row(self, name: str, own: list[dict], tokens: int | None, tpm_pct: float | None,
                   quality: Quality | None, kql: str) -> dict[str, Any]:
        return {
            "name": name,
            **_agent_system(own),
            "tokens": tokens,
            "tpm_pct": tpm_pct,
            "quality": quality,
            "quality_level": Level.GRAY if quality is None else quality_level(name, quality.adopted, quality.total),
            "logs_link": self.links.logs(kql),
        }

    # 요약

    def summary(self, hours: int) -> Section:
        return self._cached(("summary", hours), partial(self._compute_summary, hours))

    def _compute_summary(self, hours: int) -> Section:
        flow, agents, alerts = self.flow(hours), self.agents(hours), self.alerts(hours)
        system: list[Level] = []
        core: list[Level] = []
        partial_result = not (flow.ok and agents.ok and alerts.ok)
        available = resources = None
        if flow.ok:
            data = flow.data
            partial_result |= bool(data["failed_parts"])
            system += [n["level"] for n in data["nodes"].values()] + [e["level"] for e in data["edges"]]
            core += [data["nodes"][n.key]["level"] for n in NODES if n.core]
            if "resources" not in data["failed_parts"]:
                available, resources = data["available"], data["resources"]
        quality_warn = None
        if agents.ok:
            system += [r["level"] for r in agents.data["rows"]]
            if not agents.data["quality_failed"]:
                quality_warn = sum(1 for r in agents.data["rows"] if r["quality_level"] is Level.WARN)
        met = None
        if alerts.ok:
            fired = sum(1 for a in alerts.data["alerts"] if a["met"])
            system += [Level.BAD] * fired
            if all(a["met"] is not None for a in alerts.data["alerts"]):
                met = fired
        data = {
            "badge": badge(system, core),
            "partial": partial_result,
            "quality_warn": quality_warn,
            "alerts_met": met,
            "alerts_total": len(self.alert_rules),
            "available": available,
            "resources": resources,
        }
        return Section(True, data, self.clock())
