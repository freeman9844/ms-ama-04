"""빌드한 장표의 내용 글씨 크기 검사."""
from .components import px

FRAME_TOP, FRAME_BOTTOM = px(50), px(682)  # 위쪽 라벨·쪽 번호 줄과 하단 출처 줄은 장의 틀


def _frames(shape):
    if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        yield shape.text_frame
    if getattr(shape, "has_table", False) and shape.has_table:
        yield from (cell.text_frame for row in shape.table.rows for cell in row.cells)


def small_runs(prs, floor: float) -> list[str]:
    found = []
    for no, slide in enumerate(prs.slides, 1):
        for shape in slide.shapes:
            if shape.top < FRAME_TOP or shape.top >= FRAME_BOTTOM:
                continue
            for tf in _frames(shape):
                for run in (r for p in tf.paragraphs for r in p.runs):
                    size = run.font.size.pt if run.font.size else None
                    if size is None or size < floor - 1e-9:
                        found.append(f"{no}장 {run.text[:20]} {size}pt")
    return found
