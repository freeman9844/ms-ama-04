"""시스템 상태(/system) 흐름도 표시 모델. 고정 좌표 SVG에 올릴 노드·화살표를 만든다(I/O 없음)."""
from typing import Any

from console import i18n
from console.i18n import _
from console import system_rules
from console.system_rules import NODES, Level

SYMBOLS = {Level.OK: "●", Level.WARN: "▲", Level.BAD: "■", Level.GRAY: "◌"}
BOX_W, BOX_H = 170, 48
CANVAS_W, CANVAS_H = 1170, 500
APIM_LINK = "#agents"

# 노드 왼쪽 위 모서리. docs/architecture.md "컨테이너" 다이어그램의 흐름을 왼쪽에서 오른쪽, 위에서 아래로 편다.
POSITIONS: dict[str, tuple[int, int]] = {
    "appgw": (20, 190), "console": (250, 190), "queues": (480, 190), "orchestrator": (710, 190),
    "policy": (980, 10), "mockapi": (980, 88), "blob": (980, 166), "keyvault": (980, 244), "servicebus": (980, 322),
    "cosmos": (250, 330), "search": (250, 420),
    "foundry": (480, 420), "apim": (710, 420), "models": (940, 420),
}
NODE_LABELS = {n.key: n.label for n in NODES}


def thresholds() -> dict[str, float]:
    """도움말에 적는 판정 기준. 값은 system_rules가 유일한 출처다."""
    return {"fail_warn": system_rules.FAIL_WARN_PCT, "fail_bad": system_rules.FAIL_BAD_PCT,
            "throttle": system_rules.THROTTLE_WARN_PCT, "system_sample": system_rules.MIN_SYSTEM_SAMPLE,
            "quality_sample": system_rules.MIN_QUALITY_SAMPLE, "quality": system_rules.DEFAULT_QUALITY_TARGET_PCT,
            "reviewer": system_rules.quality_target("underwriting-reviewer")}


def _health_text(health: str | None) -> str | None:
    return {"Available": _("Available"), "Degraded": _("Degraded"), "Unavailable": _("Unavailable")}.get(health or "")


def _metric(key: str, n: dict[str, Any], throttle: float | None) -> str:
    if n["note"] == "paused":
        return _("Paused")
    if n["note"] == "query failed":
        return _("Query failed")
    if n["health"] in ("Unavailable", "Degraded"):  # 색을 정한 원인을 수치보다 먼저 보인다
        return _health_text(n["health"])
    if key == "apim" and throttle is not None:
        return f"429 {throttle:.1f}%"
    if n["total"]:
        return _("%(pct)s failed", pct=f"{n['failed'] * 100 / n['total']:.1f}%")
    return _health_text(n["health"]) or _("No data")


def _compact(n: int) -> str:
    """화살표 사이 간격(60px)에 들어가도록 1만 건부터 k로 줄인다."""
    return f"{n:,}" if n < 10_000 else f"{n / 1000:.1f}k"


def _anchor(point: tuple[float, float], other: tuple[float, float]) -> tuple[float, float]:
    """중심 point에서 other 쪽으로 나가는 선이 상자 테두리와 만나는 점."""
    dx, dy = other[0] - point[0], other[1] - point[1]
    scale = min(BOX_W / 2 / abs(dx) if dx else float("inf"), BOX_H / 2 / abs(dy) if dy else float("inf"), 1.0)
    return point[0] + dx * scale, point[1] + dy * scale


def _center(key: str) -> tuple[float, float]:
    x, y = POSITIONS[key]
    return x + BOX_W / 2, y + BOX_H / 2


def flow_view(data: dict[str, Any]) -> dict[str, Any]:
    throttle = data["throttle_pct"]
    nodes = []
    for node in NODES:
        n = data["nodes"][node.key]
        x, y = POSITIONS[node.key]
        nodes.append({
            "key": node.key, "label": i18n.label(NODE_LABELS, node.key), "x": x, "y": y, "level": n["level"], "symbol": SYMBOLS[n["level"]],
            "metric": _metric(node.key, n, throttle), "link": APIM_LINK if node.key == "apim" else n["link"],
        })
    edges = []
    for e in data["edges"]:
        a, b = _center(e["src"]), _center(e["dst"])
        (x1, y1), (x2, y2) = _anchor(a, b), _anchor(b, a)
        pct = f"{e['failed'] * 100 / e['total']:.1f}%" if e["total"] else None
        retried = e.get("retried", 0)
        title = _("%(n)s calls · %(pct)s failed", n=f"{e['total']:,}", pct=pct) if e["total"] else None
        if title and retried:
            title += " · " + _("%(n)s 429s recovered by retry", n=f"{retried:,}")
        edges.append({
            "x1": round(x1, 1), "y1": round(y1, 1), "x2": round(x2, 1), "y2": round(y2, 1),
            "tx": round((x1 + x2) / 2, 1), "ty": round((y1 + y2) / 2 - 4, 1),
            "level": e["level"], "dashed": e["dashed"],
            "text": _("%(pct)s · retried %(n)s", pct=pct, n=_compact(retried)) if pct and retried else pct,
            "count": _("%(n)s calls", n=_compact(e["total"])) if e["total"] else None,
            "title": title,
        })
    others = [{**o, "symbol": SYMBOLS[o["level"]]} for o in data["others"]]
    return {"width": CANVAS_W, "height": CANVAS_H, "box_w": BOX_W, "box_h": BOX_H, "nodes": nodes, "edges": edges,
            "others": others, "failed_parts": data["failed_parts"]}
