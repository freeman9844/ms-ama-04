from console.system_service import Links, SystemHealth
from console.system_view import flow_view
from tests.console.conftest import FakeSource


def _rects(view):
    g = view["group"]
    nodes = [(n["x"], n["y"], view["box_w"], view["box_h"]) for n in view["nodes"]]
    return (g["x"], g["y"], g["w"], g["h"]), nodes, [(t["x"], t["y"], t["w"], t["h"]) for t in view["tiles"]]


def _overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _label_rect(tx, ty):
    # 화살표 라벨은 두 줄(tspan dy=-12/+12)이라, 글자 높이까지 더하면 세로로 ty±22 정도를 차지한다(가로는 넉넉히 ±45).
    # system_view.py Important-2 수정 전에는 Decision-1.1 라벨의 윗줄이 Service Bus 상자 바닥과 실제로 겹쳤었다.
    return (tx - 45, ty - 22, 90, 44)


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


def test_edge_labels_never_land_inside_a_node_or_group_box():
    # Decision-1.1(Orchestrator→APIM 점선)처럼 건수가 있는 화살표의 라벨("40건 0.0%")은, 뷰·템플릿이 그리는
    # 자리(e.tx, e.ty)의 글자 영역이 다른 어떤 노드·그룹 상자와도 겹치면 안 된다(상자가 라벨 위에 그려져 숫자가 가려짐).
    gateway = [{"subscription": "", "api": "decision", "total": 40, "failed": 0, "throttled": 0,
                "blocked": 0, "backend_failed": 0, "p95_ms": 5}]
    view = flow_view(SystemHealth(FakeSource(logs={"gateway": gateway}), Links(None, None, None)).flow(1).data)
    group, nodes, _ = _rects(view)
    boxes = nodes + [group]
    labelled = [e for e in view["edges"] if e["text"] is not None]
    assert labelled  # Decision-1.1 라벨이 실제로 그려지는지(회귀 시 조용히 빠지지 않게) 확인
    for e in labelled:
        label = _label_rect(e["tx"], e["ty"])
        assert not any(_overlap(label, box) for box in boxes), e


def test_tile_label_shrinks_when_quality_mark_is_present():
    # "품질 ▲" 표식이 붙는 타일(예: underwriting-analyst)은 이름을 더 짧게 줄여 표식과 겹치지 않게 한다.
    # 표식이 없는 타일은 기존 길이(18자)를 그대로 유지한다.
    from console.system_quality import QualityInputs

    gateway = [{"subscription": "gw-analyst", "api": "agents", "total": 100, "failed": 0, "throttled": 0,
                "blocked": 0, "backend_failed": 0, "p95_ms": 5}]
    apps = [{"has_run": True, "has_assessment": i < 40, "flags": []} for i in range(50)]  # 80% < 95% → WARN
    s = SystemHealth(FakeSource(logs={"gateway": gateway}, quality=QualityInputs(apps=apps)), Links(None, None, None))
    s.flow(1)
    s.agents(1)
    s._cache.pop(("flow", 1))
    view = flow_view(s.flow(1).data)
    tiles = {t["name"]: t for t in view["tiles"]}

    warn_tile = tiles["underwriting-analyst"]
    assert warn_tile["quality_warn"] is True
    assert warn_tile["label"] == "underwriti…"
    assert len(warn_tile["label"]) <= 11

    plain_tile = tiles["underwriting-reviewer"]
    assert plain_tile["quality_warn"] is False
    assert plain_tile["label"] == plain_tile["name"][:17] + "…"

