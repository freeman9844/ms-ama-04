"""내용 YAML → 1219 스타일 pptx와 발표 대본."""
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pptx import Presentation

from . import style as S
from .components import DeckBuildError, add_box, add_text, fitted_text, layout_body, px, render_part

C = S.C


@dataclass
class BuildResult:
    pptx: Path
    script: Path
    slides: int
    seconds: dict[str, float] = field(default_factory=dict)


def load_spec(path: Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def section_label(no: int, slide: dict, appendix_no: int | None) -> str:
    section = slide.get("section", "")
    if appendix_no is not None:
        return f"A{appendix_no} · 부록 · {section}"
    return f"{no:02d} · {section}"


def _frame(sl, label: str, page: str, title: str, footer: str, where: str) -> None:
    add_text(sl, 48, 24, 800, 20, [label], 10, color=C["teal"], bold=True, pad=0)
    add_text(sl, 1136, 24, 96, 20, [page], 10, color=C["gray"], align="r", pad=0)
    fitted_text(sl, 48, 50, 1184, 53, [title], 24, where=f"{where} 제목", color=C["dark"], bold=True, pad=4)
    add_text(sl, 900, 682, 332, 16, [footer], 8, color=C["gray"], align="r", pad=0)


def _value_band(sl, value, label: str, where: str) -> None:
    if isinstance(value, dict):
        label, text = value.get("label", label), value["text"]
    else:
        text = value
    add_box(sl, 48, 612, 1184, 60, fill=C["mint"])
    add_text(sl, 48, 612, 130, 60, [label], 12, color=C["white"], bold=True, align="c", fill=C["teal"],
             pad=4, anchor="m")
    fitted_text(sl, 186, 612, 1036, 60, [text], 10.5, where=f"{where} 가치 띠", color=C["dark"], anchor="m")


def render_content(sl, slide: dict, ctx: dict) -> None:
    where = ctx["where"]
    _frame(sl, ctx["label"], ctx["page"], slide["title"], ctx["footer"], where)
    if slide.get("lead"):
        fitted_text(sl, 48, 106, 1184, 29, [slide["lead"]], 12, where=f"{where} 요지", color=C["gray"], pad=2)
    for part, rect in layout_body(slide.get("body"), where=where):
        render_part(sl, part, rect, assets=ctx["assets"], where=f"{where} {part.get('type')}")
    if slide.get("value"):
        default = S.APPENDIX_VALUE_LABEL if ctx["appendix"] else S.ACT_VALUE_LABEL.get(slide.get("act"), "기술 가치")
        _value_band(sl, slide["value"], default, where)


RENDERERS = {"content": render_content}


def build(spec_path: Path, out_dir: Path | None = None) -> BuildResult:
    spec_path = Path(spec_path)
    spec = load_spec(spec_path)
    deck, slides = spec["deck"], spec["slides"]
    out_dir = Path(out_dir) if out_dir else spec_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    assets = Path(deck.get("assets", "assets"))
    if not assets.is_absolute():
        assets = spec_path.parent / assets

    prs = Presentation()
    prs.slide_width, prs.slide_height = px(S.SLIDE_W), px(S.SLIDE_H)
    blank = prs.slide_layouts[6]
    total, appendix_no = len(slides), None
    for no, slide in enumerate(slides, 1):
        where = f"{no}장 {slide.get('id')}"
        kind = slide.get("kind")
        if kind not in RENDERERS:
            raise DeckBuildError(f"{where}: 알 수 없는 kind {kind!r}")
        if appendix_no is not None:
            appendix_no += 1
        sl = prs.slides.add_slide(blank)
        ctx = {
            "no": no, "where": where, "page": f"{no} / {total}", "footer": deck["footer"], "assets": assets,
            "label": section_label(no, slide, appendix_no), "appendix": appendix_no is not None, "deck": deck,
        }
        RENDERERS[kind](sl, slide, ctx)
        sl.notes_slide.notes_text_frame.text = (slide.get("notes") or "").strip()
        if kind == "divider":
            appendix_no = 0

    out = out_dir / deck["output"]
    prs.save(str(out))
    return BuildResult(pptx=out, script=out.with_suffix(".script.md"), slides=total)
