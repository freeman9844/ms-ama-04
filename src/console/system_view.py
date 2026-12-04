"""시스템 상태(/system) 흐름도 표시 모델. 고정 좌표 SVG에 올릴 노드·화살표·Foundry 에이전트 타일을 만든다(I/O 없음)."""
from typing import Any

from console import i18n
from console.i18n import _
from console import system_rules
from console.system_rules import AGENT_LANES, NODES, Level

SYMBOLS = {Level.OK: "●", Level.WARN: "▲", Level.BAD: "■", Level.GRAY: "◌"}
BOX_W, BOX_H = 170, 48
CANVAS_W, CANVAS_H = 1280, 700
APIM_LINK = "#agents"

# 노드 왼쪽 위 모서리. docs/architecture.md "컨테이너" 다이어그램의 흐름을 왼쪽에서 오른쪽, 위에서 아래로 편다.
# foundry는 POSITIONS 대신 GROUP(에이전트 타일 상자)으로 그린다.
# policy~servicebus 세로 칸은 간격 14px로 눌러, Orchestrator→APIM 점선(Decision-1.1)의 라벨(x=980 고정, 박스 폭이
# 같은 두 상자를 잇는 선의 중점은 항상 두 중심의 중점이다, y≈345, 두 줄 텍스트라 ty±12 바깥으로도 더 여유를 둔다)이
# 지나는 자리 위로 servicebus 상자(바닥 306)를 충분히 비켜 둔다.
POSITIONS: dict[str, tuple[int, int]] = {
    "appgw": (20, 190), "console": (250, 190), "queues": (480, 190), "orchestrator": (710, 190),
    "policy": (980, 10), "mockapi": (980, 72), "blob": (980, 134), "keyvault": (980, 196), "servicebus": (980, 258),
    "cosmos": (250, 330), "search": (250, 420),
    "apim": (1080, 460), "models": (1080, 580),
}
NODE_LABELS = {n.key: n.label for n in NODES}

# Foundry 그룹 상자(x, y, w, h). 아래 가운데, APIM·Models는 오른쪽, Cosmos·AI Search는 왼쪽(겹치지 않음).
GROUP: tuple[int, int, int, int] = (440, 430, 608, 262)
TILE_W, TILE_H = 150, 36
_GROUP_HEADER_H = 74  # 그룹 머리(기호+이름+수치 / 건수 요약 / 품질 요약) 높이
_LANE_LABEL_W = 100  # 줄 이름(review/post/console/unused) 칸 너비
_LEFT_PAD = 15
_LABEL_GAP = 8
_TILE_GAP = 10
_LANE_V_GAP = 10

_LANE_LABEL_KEYS: dict[str, str] = {
    "review": "Application review", "post": "Post-loan monitoring",
    "console": "Console", "unused": "Unused (USD path)",
}
_BUCKET_LABEL_KEYS: dict[str, str] = {
    "ok": "Normal %(n)s", "warn": "Caution %(n)s", "bad": "Critical %(n)s",
    "low": "Low sample %(n)s", "unused": "Unused %(n)s",
}
_COUNT_ORDER = ("ok", "warn", "bad", "low", "unused")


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


def _box(key: str) -> tuple[float, float, float, float]:
    """상자(x, y, w, h). foundry는 에이전트 타일을 담는 GROUP이고, 나머지는 POSITIONS + BOX_W/H다."""
    if key == "foundry":
        return GROUP
    x, y = POSITIONS[key]
    return x, y, BOX_W, BOX_H


def _anchor(point: tuple[float, float], other: tuple[float, float], half_w: float, half_h: float) -> tuple[float, float]:
    """중심 point에서 other 쪽으로 나가는 선이 point가 속한 상자(반너비 half_w, 반높이 half_h) 테두리와 만나는 점."""
    dx, dy = other[0] - point[0], other[1] - point[1]
    scale = min(half_w / abs(dx) if dx else float("inf"), half_h / abs(dy) if dy else float("inf"), 1.0)
    return point[0] + dx * scale, point[1] + dy * scale


def _center(key: str) -> tuple[float, float]:
    x, y, w, h = _box(key)
    return x + w / 2, y + h / 2


def _lane_label(lane: str) -> str:
    return _(_LANE_LABEL_KEYS[lane])


def _bucket_label(bucket: str, n: int) -> str:
    return _(_BUCKET_LABEL_KEYS[bucket], n=n)


def _counts_text(counts: dict[str, int] | None) -> str:
    if counts is None:
        return "—"
    return " · ".join(_bucket_label(b, counts[b]) for b in _COUNT_ORDER if counts[b])


def _quality_text(quality_warn: int | None) -> str:
    if quality_warn is None:
        return _("Quality —")
    if quality_warn == 0:
        return ""
    return _("Quality ▲%(n)s", n=quality_warn)


def _group_quality_level(quality_warn: int | None) -> Level:
    if quality_warn is None:
        return Level.GRAY
    return Level.WARN if quality_warn else Level.OK


def _tile_metric(bucket: str, total: int, failed_pct: float | None, throttled: int) -> str:
    if bucket == "failed":
        return _("Query failed")
    if bucket == "unused":
        return _("Unused")
    text = _("%(n)s calls", n=_compact(total))
    if total > 0:
        text += f" · {failed_pct:.1f}% · 429 {throttled}"
    return text


_NAME_MAX = 18  # 평소: 18자까지 그대로, 넘으면 17자+말줄임
_NAME_MAX_WARN = 11  # 품질 ▲ 표식이 붙는 타일: 표식과 겹치지 않게 더 짧게 줄인다(10자+말줄임)


def _tile_label(name: str, quality_warn: bool) -> str:
    limit = _NAME_MAX_WARN if quality_warn else _NAME_MAX
    return name if len(name) <= limit else f"{name[:limit - 1]}…"


def _tile_title(name: str, bucket: str, total: int, failed_pct: float | None, throttled: int) -> str:
    if bucket == "failed":
        return f"{name} · {_('Query failed')}"
    if bucket == "unused":
        return f"{name} · {_('Unused')}"
    pct = failed_pct if failed_pct is not None else 0.0
    return f"{name} · {_('%(n)s calls', n=f'{total:,}')} · {_('%(pct)s failed', pct=f'{pct:.1f}%')} · 429 {throttled}"


def flow_view(data: dict[str, Any]) -> dict[str, Any]:
    throttle = data["throttle_pct"]
    nodes = []
    for node in NODES:
        if node.key == "foundry":
            continue
        n = data["nodes"][node.key]
        x, y = POSITIONS[node.key]
        nodes.append({
            "key": node.key, "label": i18n.label(NODE_LABELS, node.key), "x": x, "y": y, "level": n["level"], "symbol": SYMBOLS[n["level"]],
            "metric": _metric(node.key, n, throttle), "link": APIM_LINK if node.key == "apim" else n["link"],
        })
    edges = []
    for e in data["edges"]:
        a, b = _center(e["src"]), _center(e["dst"])
        aw, ah = _box(e["src"])[2:]
        bw, bh = _box(e["dst"])[2:]
        (x1, y1) = _anchor(a, b, aw / 2, ah / 2)
        (x2, y2) = _anchor(b, a, bw / 2, bh / 2)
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

    foundry = data["nodes"]["foundry"]
    gx, gy, gw, gh = GROUP
    group = {
        "x": gx, "y": gy, "w": gw, "h": gh,
        "level": foundry["level"], "symbol": SYMBOLS[foundry["level"]],
        "label": i18n.label(NODE_LABELS, "foundry"), "metric": _metric("foundry", foundry, throttle),
        "link": foundry["link"], "counts": _counts_text(data["agent_counts"]),
        "quality": _quality_text(data["quality_warn"]), "quality_level": _group_quality_level(data["quality_warn"]),
    }

    lanes = []
    tiles = []
    tiles_x = gx + _LEFT_PAD + _LANE_LABEL_W + _LABEL_GAP
    agents = iter(data["agents"])
    for lane_idx, (lane, names) in enumerate(AGENT_LANES):
        row_y = gy + _GROUP_HEADER_H + lane_idx * (TILE_H + _LANE_V_GAP)
        lanes.append({"label": _lane_label(lane), "x": gx + _LEFT_PAD, "y": row_y + TILE_H // 2 + 4})
        for tile_idx, name in enumerate(names):
            t = next(agents)
            tiles.append({
                "name": name, "x": tiles_x + tile_idx * (TILE_W + _TILE_GAP), "y": row_y, "w": TILE_W, "h": TILE_H,
                "level": t["level"], "symbol": SYMBOLS[t["level"]],
                "label": _tile_label(name, t["quality_warn"]),
                "metric": _tile_metric(t["bucket"], t["total"], t["failed_pct"], t["throttled"]),
                "title": _tile_title(name, t["bucket"], t["total"], t["failed_pct"], t["throttled"]),
                "quality_warn": t["quality_warn"], "href": f"#agent-{name}",
            })

    return {"width": CANVAS_W, "height": CANVAS_H, "box_w": BOX_W, "box_h": BOX_H, "nodes": nodes, "edges": edges,
            "others": others, "failed_parts": data["failed_parts"], "group": group, "lanes": lanes, "tiles": tiles}
