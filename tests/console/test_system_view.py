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
