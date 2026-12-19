"""글 넘침 추정과 편집 가능한 텍스트·도형 기본 함수."""
import math
import unicodedata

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


def text_em(text: str) -> float:
    return sum(1.0 if unicodedata.east_asian_width(ch) in ("W", "F") else 0.55 for ch in text)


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
