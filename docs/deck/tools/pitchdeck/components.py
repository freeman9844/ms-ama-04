"""글 넘침 추정과 편집 가능한 텍스트·도형 기본 함수."""
import math
import unicodedata
from pathlib import Path

from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from . import style as S


class DeckBuildError(Exception):
    pass


def px(v: float) -> Emu:
    return Emu(round(v * S.EMU_PER_PX))


def em_px(size_pt: float) -> float:
    return size_pt * 96 / 72


WIDE_SYMBOLS = frozenset("→←↔↑↓—※…%")


def text_em(text: str) -> float:
    """Malgun Gothic 기준 근사 폭: 한글·전각 1em, 넓은 기호 1em, 대문자 0.66em(굵게), 그 밖 0.55em."""
    def em(ch: str) -> float:
        if ch in WIDE_SYMBOLS or unicodedata.east_asian_width(ch) in ("W", "F"):
            return 1.0
        return 0.66 if "A" <= ch <= "Z" else 0.55
    return sum(em(ch) for ch in text)


def _word_lines(word_w: float, width: float) -> tuple[int, float]:
    """한 줄보다 긴 단어를 글자 단위로 잘랐을 때 추가 줄 수와 마지막 줄 폭."""
    extra = math.ceil(word_w / width) - 1
    return extra, word_w - extra * width


def count_lines(text: str, width_px: float, size_pt: float) -> int:
    em = em_px(size_pt)
    space = 0.55 * em
    total = 0
    for para in text.split("\n"):
        lines, line_w = 1, 0.0
        for word in para.split(" "):
            if not word:
                continue
            ww = text_em(word) * em
            if line_w and line_w + space + ww <= width_px:
                line_w += space + ww
                continue
            if line_w:
                lines += 1
            extra, line_w = _word_lines(ww, width_px) if ww > width_px else (0, ww)
            lines += extra
        total += lines
    return total


def need_height(paragraphs: list[str], w: float, size: float, pad: float) -> float:
    lines = sum(count_lines(p, w - 2 * pad, size) for p in paragraphs)
    return lines * em_px(size) * S.LINE + 2 * pad


def fit_size(paragraphs: list[str], w: float, h: float, size: float, *, where: str, pad: float = S.PAD) -> float:
    s = size
    while s >= S.MIN_PT - 1e-9:
        if need_height(paragraphs, w, s, pad) <= h:
            return s
        s = round(s - S.STEP_PT, 2)
    raise DeckBuildError(f"{where}: 글이 넘칩니다")


def set_font(run, size: float, color: str, bold: bool = False) -> None:
    f = run.font
    f.size = Pt(size)
    f.bold = bold
    f.color.rgb = RGBColor.from_string(color)
    f.name = S.FONT
    rpr = run._r.get_or_add_rPr()
    latin = rpr.find(qn("a:latin"))
    for tag in ("a:cs", "a:ea"):
        if rpr.find(qn(tag)) is None:
            el = rpr.makeelement(qn(tag), {"typeface": S.FONT})
            latin.addnext(el)


_ALIGN = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}


def add_box(slide, x, y, w, h, *, fill: str | None = None, line: str | None = None, shape=MSO_SHAPE.RECTANGLE):
    sh = slide.shapes.add_shape(shape, px(x), px(y), px(w), px(h))
    if fill:
        sh.fill.solid()
        sh.fill.fore_color.rgb = RGBColor.from_string(fill)
    else:
        sh.fill.background()
    if line:
        sh.line.color.rgb = RGBColor.from_string(line)
        sh.line.width = Pt(0.75)
    else:
        sh.line.fill.background()
    sh.shadow.inherit = False
    return sh


def add_text(slide, x, y, w, h, paragraphs: list[str], size: float, *, color: str, bold: bool = False,
             align: str = "l", fill: str | None = None, line: str | None = None, bullets: bool = False,
             pad: float = S.PAD, anchor: str = "t", shape=MSO_SHAPE.RECTANGLE):
    if fill or line:
        sh = add_box(slide, x, y, w, h, fill=fill, line=line, shape=shape)
    else:
        sh = slide.shapes.add_textbox(px(x), px(y), px(w), px(h))
    tf = sh.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = px(pad)
    tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[anchor]
    for i, text in enumerate(paragraphs):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = _ALIGN[align]
        run = p.add_run()
        run.text = f"• {text}" if bullets else text
        set_font(run, size, color, bold)
    return sh


def fitted_text(slide, x, y, w, h, paragraphs: list[str], size: float, *, where: str, bullets: bool = False,
                pad: float = S.PAD, **kw):
    shown = [f"• {p}" for p in paragraphs] if bullets else paragraphs
    s = fit_size(shown, w, h, size, where=where, pad=pad)
    return add_text(slide, x, y, w, h, paragraphs, s, bullets=bullets, pad=pad, **kw)

# ── body 배치 ─────────────────────────────────────────────
DEFAULT_H = {"heading": 24, "tiles": 60, "steps": 96}
MIN_PART_H = 24


def _stack(parts: list, x: float, w: float, where: str, bottom: float, middle: bool = False,
           top: float = S.BODY_TOP) -> list:
    fixed = [p.get("h", DEFAULT_H.get(p.get("type"))) for p in parts]
    room = bottom - top - S.GAP * (len(parts) - 1)
    free = [i for i, h in enumerate(fixed) if h is None]
    left = room - sum(h for h in fixed if h is not None)
    share = left / len(free) if free else 0
    if left < 0 or (free and share < MIN_PART_H):
        raise DeckBuildError(f"{where}: 몸통 높이가 모자랍니다")
    out, y = [], top + (left / 2 if middle and not free else 0)
    for part, h in zip(parts, fixed):
        h = share if h is None else h
        if part.get("type") == "row":
            kids = part["parts"]
            ratio = part.get("widths") or [1] * len(kids)
            if len(ratio) != len(kids):
                raise DeckBuildError(f"{where}: row widths 개수가 칸 수와 다릅니다")
            free_w = w - S.ROW_GAP * (len(kids) - 1)
            kx = x
            for kid, r in zip(kids, ratio):
                kw = free_w * r / sum(ratio)
                out.append((kid, (kx, y, kw, h)))
                kx += kw + S.ROW_GAP
        else:
            out.append((part, (x, y, w, h)))
        y += h + S.GAP
    return out


def layout_body(body, *, where: str, bottom: float = S.BODY_BOTTOM, middle: bool = False,
                top: float = S.BODY_TOP) -> list:
    if isinstance(body, dict):
        right_x = S.LEFT + S.COL_LEFT_W + S.COL_GAP
        return (_stack(body.get("left", []), S.LEFT, S.COL_LEFT_W, where, bottom, middle, top)
                + _stack(body.get("right", []), right_x, S.COL_RIGHT_W, where, bottom, middle, top))
    return _stack(body or [], S.LEFT, S.WIDTH, where, bottom, middle, top)


def fit_image(img_w: int, img_h: int, box: tuple) -> tuple:
    bx, by, bw, bh = box
    k = min(bw / img_w, bh / img_h)
    w, h = img_w * k, img_h * k
    return (bx + (bw - w) / 2, by + (bh - h) / 2, w, h)


# ── 부품 ──────────────────────────────────────────────────
BOX_STYLE = {"plain": ("pale", "line", "dark"), "value": ("mint", "teal", "teal"), "warn": ("cream", "amber", "brown")}
STEP_ROLE = {"ai": ("mint", "teal"), "code": ("dark", "white"), "human": ("cream", "brown"), "neutral": ("pale", "ink")}
TILE_STYLE = {"cream": ("cream", "amber"), "mint": ("mint", "teal")}
CELL_PAD = 4
CAPTION_H = 36


def _c(name: str) -> str:
    return S.C[name]


def _picture(slide, path: Path, box: tuple, where: str) -> None:
    if not path.is_file():
        raise DeckBuildError(f"{where}: 그림 파일이 없습니다 {path.name}")
    from pptx.parts.image import Image
    x, y, w, h = fit_image(*Image.from_file(str(path)).size, box)
    slide.shapes.add_picture(str(path), px(x), px(y), px(w), px(h))


def _heading(slide, part, rect, where, assets):
    x, y, w, h = rect
    fitted_text(slide, x, y, w, h, [part["text"]], 12, where=where, color=_c("dark"), bold=True, pad=2)


def _box(slide, part, rect, where, assets):
    x, y, w, h = rect
    fill, line, title_c = (_c(k) for k in BOX_STYLE[part.get("style", "plain")])
    add_box(slide, x, y, w, h, fill=fill, line=line, shape=MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.04
    top = y
    if part.get("title"):
        fitted_text(slide, x, y + 2, w, 34, [part["title"]], 12, where=f"{where} 제목", color=title_c,
                    bold=True, pad=6)
        top = y + 32
    items = part.get("items")
    paras = items if items else ([part["text"]] if part.get("text") else [])
    if paras:
        fitted_text(slide, x, top, w, y + h - top, paras, S.BODY_PT, where=where, color=_c("ink"),
                    bullets=bool(items))


def _cell_border(cell, color: str) -> None:
    # 스키마상 ln*은 채우기보다 앞에 와야 PowerPoint가 읽는다
    tc_pr = cell._tc.get_or_add_tcPr()
    for i, tag in enumerate(("a:lnL", "a:lnR", "a:lnT", "a:lnB")):
        ln = tc_pr.makeelement(qn(tag), {"w": "9525"})
        fill = ln.makeelement(qn("a:solidFill"), {})
        fill.append(fill.makeelement(qn("a:srgbClr"), {"val": color}))
        ln.append(fill)
        tc_pr.insert(i, ln)


def _row_heights(rows: list, widths: list, size: float) -> list:
    return [max(count_lines(str(c), cw - 2 * CELL_PAD, size) for c, cw in zip(r, widths))
            * em_px(size) * S.LINE + 2 * CELL_PAD for r in rows]


def _table(slide, part, rect, where, assets):
    x, y, w, h = rect
    rows = part["rows"]
    ratio = part.get("widths") or [1] * len(rows[0])
    widths = [w * r / sum(ratio) for r in ratio]
    size = S.BODY_PT
    while sum(_row_heights(rows, widths, size)) > h:
        if size <= S.MIN_PT:
            raise DeckBuildError(f"{where}: 표가 넘칩니다")
        size = max(S.MIN_PT, round(size - S.STEP_PT, 2))
    heights = _row_heights(rows, widths, size)
    if len(rows) > 1:
        extra = (h - sum(heights)) / (len(rows) - 1)
        heights = [heights[0]] + [rh + extra for rh in heights[1:]]
    shape = slide.shapes.add_table(len(rows), len(widths), px(x), px(y), px(w), px(sum(heights)))
    table = shape.table
    table.first_row = True
    table.horz_banding = False
    for j, cw in enumerate(widths):
        table.columns[j].width = px(cw)
    for i, (row, rh) in enumerate(zip(rows, heights)):
        table.rows[i].height = px(rh)
        for j, value in enumerate(row):
            cell = table.cell(i, j)
            cell.margin_left = cell.margin_right = cell.margin_top = cell.margin_bottom = px(CELL_PAD)
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor.from_string(
                _c("dark") if i == 0 else (_c("white") if i % 2 else _c("pale")))
            tf = cell.text_frame
            tf.word_wrap = True
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            run = tf.paragraphs[0].add_run()
            run.text = str(value)
            set_font(run, size, _c("white") if i == 0 else _c("ink"), bold=i == 0)
            _cell_border(cell, _c("line"))


def _steps(slide, part, rect, where, assets):
    x, y, w, h = rect
    items, arrow = part["items"], 24
    bw = (w - arrow * (len(items) - 1)) / len(items)
    for i, item in enumerate(items):
        fill, color = (_c(k) for k in STEP_ROLE[item.get("role", "neutral")])
        bx = x + i * (bw + arrow)
        fitted_text(slide, bx, y, bw, h, [item["text"]], S.BODY_PT, where=f"{where} {i + 1}단계", color=color,
                    bold=True, align="c", anchor="m", fill=fill, pad=6, shape=MSO_SHAPE.ROUNDED_RECTANGLE)
        if i:
            add_text(slide, bx - arrow, y, arrow, h, ["→"], 14, color=_c("gray"), bold=True, align="c",
                     anchor="m", pad=0)


def _screen(slide, part, rect, where, assets):
    x, y, w, h = rect
    fitted_text(slide, x, y, w, CAPTION_H, [part.get("caption", "")], S.BODY_PT, where=f"{where} 캡션",
                color=_c("white"), bold=True, fill=_c("dark"), anchor="m", pad=6)
    add_box(slide, x, y + CAPTION_H, w, h - CAPTION_H, fill=_c("white"), line=_c("line"))
    _picture(slide, assets / part["file"], (x + 4, y + CAPTION_H + 4, w - 8, h - CAPTION_H - 8), where)


def _tiles(slide, part, rect, where, assets):
    x, y, w, h = rect
    items = part["items"]
    fill, line = (_c(k) for k in TILE_STYLE[part.get("style", "cream")])
    tw = (w - S.GAP * (len(items) - 1)) / len(items)
    for i, item in enumerate(items):
        tx = x + i * (tw + S.GAP)
        add_box(slide, tx, y, tw, h, fill=fill, line=line)
        fitted_text(slide, tx, y + 2, tw, 32, [item["value"]], 14, where=f"{where} {i + 1}값", color=_c("dark"),
                    bold=True, align="c", pad=4)
        fitted_text(slide, tx, y + 30, tw, h - 30, [item["label"]], S.BODY_PT, where=f"{where} {i + 1}설명",
                    color=_c("gray"), align="c", pad=4)


def _image(slide, part, rect, where, assets):
    _picture(slide, assets / part["file"], rect, where)


ICON_PX = 44


def _icons(slide, part, rect, where, assets):
    """아이콘 카드 격자: 카드마다 아이콘(위 가운데) · 서비스 이름 · 이점 한 줄."""
    x, y, w, h = rect
    items, cols = part["items"], part.get("cols", 6)
    rows = math.ceil(len(items) / cols)
    cw = (w - S.GAP * (cols - 1)) / cols
    ch = (h - S.GAP * (rows - 1)) / rows
    for i, item in enumerate(items):
        cx, cy = x + (i % cols) * (cw + S.GAP), y + (i // cols) * (ch + S.GAP)
        add_box(slide, cx, cy, cw, ch, fill=_c("pale"), line=_c("line"), shape=MSO_SHAPE.ROUNDED_RECTANGLE
                ).adjustments[0] = 0.06
        _picture(slide, assets / item["icon"], (cx + (cw - ICON_PX) / 2, cy + 8, ICON_PX, ICON_PX), where)
        top = cy + 8 + ICON_PX + 2
        fitted_text(slide, cx, top, cw, 24, [item["name"]], 12, where=f"{where} {i + 1}이름", color=_c("dark"),
                    bold=True, align="c", pad=2)
        fitted_text(slide, cx, top + 24, cw, cy + ch - top - 24, [item["text"]], S.BODY_PT,
                    where=f"{where} {i + 1}설명", color=_c("ink"), align="c", pad=4)


STATE_VIA_H = 46
STATE_ARROW = 22
STATE_ACCENT = {"ai": "teal", "code": "dark", "human": "amber", "neutral": "line"}
STRIPE_H, STRIPE_STEP, ROW_H, ROW_STEP, LEGEND_H = 5, 7, 24, 26, 26


def _ledger(slide, item, cx, cw, y, done: int, template: str | None, where: str) -> float:
    """카드 안 문서 timeline: 앞 전이까지 쌓인 줄은 회색 줄무늬, 이번 전이에 쌓인 줄은 띠와 같은 색 칸."""
    new = item.get("timeline") or []
    if not new:
        return y
    if template:
        fitted_text(slide, cx, y, cw, ROW_H, [template.format(n=done + len(new))], S.BODY_PT, where=f"{where} 줄 수",
                    color=_c("gray"), bold=True, pad=2, align="c")
        y += ROW_H
    for _ in range(done):
        add_box(slide, cx + 8, y, cw - 16, STRIPE_H, fill=_c("line"))
        y += STRIPE_STEP
    role = item.get("role", "neutral")
    fill, color = (_c(k) for k in STEP_ROLE[role])
    for st in new:
        fitted_text(slide, cx + 6, y, cw - 12, ROW_H, [f"+ {st}"], S.BODY_PT, where=f"{where} 새 줄", color=color,
                    bold=True, align="c", anchor="m", fill=fill, line=_c(STATE_ACCENT[role]), pad=2)
        y += ROW_STEP
    return y + 2


def _legend(slide, legend: dict, x, y) -> None:
    size = em_px(S.BODY_PT)
    add_box(slide, x, y + 10, 28, STRIPE_H, fill=_c("line"))
    w = text_em(legend["old"]) * size + 12
    add_text(slide, x + 32, y, w, LEGEND_H, [legend["old"]], S.BODY_PT, color=_c("gray"), anchor="m", pad=2)
    x += 32 + w + 16
    for role in ("code", "ai", "human"):
        add_box(slide, x, y + 6, 14, 14, fill=_c(STEP_ROLE[role][0]), line=_c(STATE_ACCENT[role]))
        x += 18
    add_text(slide, x + 2, y, text_em(legend["new"]) * size + 12, LEGEND_H, [legend["new"]], S.BODY_PT,
             color=_c("gray"), anchor="m", pad=2)


def _states(slide, part, rect, where, assets):
    """상태 전이 카드 한 줄: 카드마다 옮긴 주체(위 띠) · 상태 · 시각 · 문서 timeline · 문서 필드, 카드 사이 화살표."""
    x, y, w, h = rect
    items = part["items"]
    legend = part.get("legend")
    if legend:
        h -= LEGEND_H + 4
        _legend(slide, legend, x, y + h + 4)
    cw = (w - STATE_ARROW * (len(items) - 1)) / len(items)
    top = y + STATE_VIA_H + 6
    body_h = y + h - top
    done = 0
    for i, item in enumerate(items):
        cx, cwh = x + i * (cw + STATE_ARROW), f"{where} {i + 1}카드"
        fill, color = (_c(k) for k in STEP_ROLE[item.get("role", "neutral")])
        fitted_text(slide, cx, y, cw, STATE_VIA_H, [item["via"]], S.BODY_PT, where=f"{cwh} 주체", color=color,
                    bold=True, align="c", anchor="m", fill=fill, pad=3, shape=MSO_SHAPE.ROUNDED_RECTANGLE)
        add_box(slide, cx, top, cw, body_h, fill=_c("white"), line=_c("line"))
        fitted_text(slide, cx, top + 4, cw, 26, [item["status"]], 13, where=f"{cwh} 상태", color=_c("teal"),
                    bold=True, align="c", pad=2)
        fitted_text(slide, cx, top + 28, cw, 24, [item["at"]], S.BODY_PT, where=f"{cwh} 시각", color=_c("gray"),
                    align="c", pad=2)
        ly = _ledger(slide, item, cx, cw, top + 52, done, part.get("ledger"), cwh)
        done += len(item.get("timeline") or [])
        if ly > top + body_h:
            raise DeckBuildError(f"{cwh} timeline: 카드 높이가 모자랍니다")
        if item.get("lines"):
            fitted_text(slide, cx, ly, cw, top + body_h - ly - 2, item["lines"], S.BODY_PT, where=f"{cwh} 필드",
                        color=_c("ink"), pad=6)
        if i:
            add_text(slide, cx - STATE_ARROW, top, STATE_ARROW, body_h, ["→"], 14, color=_c("gray"), bold=True,
                     align="c", anchor="m", pad=0)


PARTS = {"heading": _heading, "box": _box, "table": _table, "steps": _steps, "screen": _screen,
         "tiles": _tiles, "image": _image, "icons": _icons, "states": _states}


def render_part(slide, part: dict, rect: tuple, *, assets: Path, where: str) -> None:
    kind = part.get("type")
    if kind not in PARTS:
        raise DeckBuildError(f"{where}: 알 수 없는 부품 {kind!r}")
    PARTS[kind](slide, part, rect, where, assets)
