"""내용 YAML → 1219 스타일 pptx와 발표 대본."""
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pptx import Presentation
from pptx.dml.color import RGBColor

from . import style as S
from .check import small_runs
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


def section_label(no: int, slide: dict, appendix_no: int | None, lang: str = "ko") -> str:
    section = slide.get("section", "")
    if appendix_no is not None:
        return S.LABELS[lang]["appendix"].format(n=appendix_no, section=section)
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
    fitted_text(sl, 186, 612, 1036, 60, [text], S.BODY_PT, where=f"{where} 가치 띠", color=C["dark"], anchor="m")


def render_content(sl, slide: dict, ctx: dict) -> None:
    where = ctx["where"]
    _frame(sl, ctx["label"], ctx["page"], slide["title"], ctx["footer"], where)
    if slide.get("lead"):
        fitted_text(sl, 48, 106, 1184, 29, [slide["lead"]], 12, where=f"{where} 요지", color=C["gray"], pad=2)
    bottom = S.BODY_BOTTOM if slide.get("value") else S.BAND_BOTTOM
    top = S.BODY_TOP if slide.get("lead") else S.BODY_TOP_NO_LEAD
    for part, rect in layout_body(slide.get("body"), where=where, bottom=bottom, top=top,
                                  middle=slide.get("valign") == "middle"):
        render_part(sl, part, rect, assets=ctx["assets"], where=f"{where} {part.get('type')}")
    if slide.get("cite"):
        cite = slide["cite"]
        box = add_text(sl, 48, 682, 840, 16, [cite["text"]], 9, color=C["gray"], pad=0)
        if cite.get("url"):
            box.text_frame.paragraphs[0].runs[0].hyperlink.address = cite["url"]
    if slide.get("value"):
        labels = S.LABELS[ctx["lang"]]
        default = labels["appendix_value"] if ctx["appendix"] else labels["act_value"].get(slide.get("act"),
                                                                                         labels["value"])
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
    total, appendix_no, lang = len(slides), None, deck.get("lang", "ko")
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
            "label": section_label(no, slide, appendix_no, lang), "appendix": appendix_no is not None, "deck": deck,
            "lang": lang,
        }
        RENDERERS[kind](sl, slide, ctx)
        sl.notes_slide.notes_text_frame.text = (slide.get("notes") or "").strip()
        if kind == "divider":
            appendix_no = 0

    small = small_runs(prs, S.MIN_PT)
    if small:
        raise DeckBuildError("12pt 미만 글자: " + ", ".join(small))
    out = out_dir / deck["output"]
    prs.save(str(out))
    seconds = timing(spec)
    script = out.with_suffix(".script.md")
    script.write_text(render_script(spec, seconds), encoding="utf-8")
    return BuildResult(pptx=out, script=script, slides=total, seconds=seconds)


# ── 짙은 장·영상 장 ───────────────────────────────────────
def _dark(sl) -> None:
    sl.background.fill.solid()
    sl.background.fill.fore_color.rgb = RGBColor.from_string(C["dark"])


def parse_duration(text: str) -> int:
    m = re.fullmatch(r"(\d+):([0-5]\d)", str(text).strip())
    if not m:
        raise DeckBuildError(f"영상 길이 형식이 m:ss가 아닙니다: {text!r}")
    return int(m[1]) * 60 + int(m[2])


def render_cover(sl, slide: dict, ctx: dict) -> None:
    where = ctx["where"]
    _dark(sl)
    add_text(sl, 67, 70, 1146, 24, [slide["label"]], 12, color=C["d_label"], bold=True, pad=0)
    fitted_text(sl, 67, 104, 1146, 84, [slide["title"]], 48, where=f"{where} 제목", color=C["white"], bold=True, pad=2)
    fitted_text(sl, 67, 192, 1146, 44, [slide["subtitle"]], 22, where=f"{where} 부제", color=C["white"], bold=True,
                pad=2)
    fitted_text(sl, 67, 250, 1146, 100, [slide["desc"]], 13.5, where=f"{where} 설명", color=C["d_body"], pad=2)
    for i, card in enumerate(slide["cards"]):
        x, y = 67 + i * 290, 394
        add_box(sl, x, y, 274, 178, fill=C["card"])
        cw = f"{where} 카드{i + 1}"
        fitted_text(sl, x, y + 16, 274, 48, [card["value"]], 26, where=cw, color=C["gold"], bold=True, pad=2,
                    align="c")
        fitted_text(sl, x, y + 68, 274, 26, [card["label"]], 12, where=cw, color=C["white"], bold=True, pad=2,
                    align="c")
        fitted_text(sl, x, y + 96, 274, 76, [card["desc"]], S.BODY_PT, where=cw, color=C["d_card"], align="c")
    if slide.get("bottom"):
        add_text(sl, 67, 600, 1146, 24, [slide["bottom"]], S.BODY_PT, color=C["d_page"], pad=0)


def render_closing(sl, slide: dict, ctx: dict) -> None:
    """맺음 장: 검증된 숫자 4장 → 약속 3가지와 시작 경로 → 금색 요청 띠."""
    where = ctx["where"]
    _dark(sl)
    add_text(sl, 48, 34, 900, 24, [slide["label"]], 12, color=C["d_label"], bold=True, pad=0)
    add_text(sl, 1136, 24, 96, 20, [ctx["page"]], 10, color=C["d_page"], align="r", pad=0)
    fitted_text(sl, 48, 60, 1184, 56, [slide["title"]], 32, where=f"{where} 제목", color=C["white"], bold=True,
                pad=2)
    if slide.get("subtitle"):
        fitted_text(sl, 48, 118, 1184, 30, [slide["subtitle"]], 14, where=f"{where} 부제", color=C["d_body"], pad=2)
    proofs = slide["proofs"]
    pw = (1184 - 16 * (len(proofs) - 1)) / len(proofs)
    for i, p in enumerate(proofs):
        x, y, pw_where = 48 + i * (pw + 16), 160, f"{where} 증거{i + 1}"
        add_box(sl, x, y, pw, 150, fill=C["card"])
        fitted_text(sl, x, y + 10, pw, 52, [p["value"]], 32, where=pw_where, color=C["gold"], bold=True, pad=2,
                    align="c", anchor="m")
        fitted_text(sl, x, y + 64, pw, 28, [p["label"]], 13, where=pw_where, color=C["white"], bold=True, pad=2,
                    align="c")
        fitted_text(sl, x + 8, y + 94, pw - 16, 52, [p["note"]], S.BODY_PT, where=pw_where, color=C["d_card"],
                    align="c", pad=2)
    y0, rows = 326, slide["pillars"]
    rh = (250 - 8 * (len(rows) - 1)) / len(rows)
    for i, v in enumerate(rows):
        y, pwh = y0 + i * (rh + 8), f"{where} 약속{i + 1}"
        add_box(sl, 48, y, 6, rh, fill=C["gold"])
        fitted_text(sl, 64, y, 650, 28, [v["title"]], 14, where=pwh, color=C["gold"], bold=True, pad=2)
        fitted_text(sl, 64, y + 28, 650, rh - 28, [v["text"]], S.BODY_PT, where=pwh, color=C["d_body"], pad=2)
    path = slide["path"]
    add_box(sl, 740, y0, 492, 250, fill=C["card"])
    fitted_text(sl, 756, y0 + 8, 460, 30, [path["title"]], 14, where=f"{where} 경로", color=C["d_label"], bold=True,
                pad=2)
    sh = (250 - 48 - 6 * (len(path["steps"]) - 1)) / len(path["steps"])
    for i, step in enumerate(path["steps"]):
        fitted_text(sl, 756, y0 + 44 + i * (sh + 6), 460, sh, [step], S.BODY_PT + 1, where=f"{where} 경로{i + 1}",
                    color=C["white"], anchor="m", line=C["d_page"], pad=8)
    fitted_text(sl, 48, 592, 1184, 56, [slide["ask"]], 20, where=f"{where} 요청", color=C["dark"], bold=True,
                fill=C["gold"], align="c", anchor="m", pad=6)
    if slide.get("ref"):
        add_text(sl, 48, 656, 840, 22, [slide["ref"]], S.BODY_PT, color=C["d_page"], pad=0)


def render_video(sl, slide: dict, ctx: dict) -> None:
    where = ctx["where"]
    try:
        parse_duration(slide["duration"])
    except DeckBuildError as exc:
        raise DeckBuildError(f"{where}: {exc}") from None
    _frame(sl, ctx["label"], ctx["page"], slide["title"], ctx["footer"], where)
    add_box(sl, 240, 150, 800, 450, fill=C["dark"])
    add_text(sl, 240, 300, 800, 70, ["▶"], 40, color=C["white"], align="c", pad=0)
    add_text(sl, 240, 380, 800, 28, [slide["file"]], 12, color=C["white"], bold=True, align="c", pad=2)
    add_text(sl, 240, 410, 800, 28, [slide["duration"]], 12, color=C["d_label"], align="c", pad=2)


def render_divider(sl, slide: dict, ctx: dict) -> None:
    _dark(sl)
    add_text(sl, 1136, 24, 96, 20, [ctx["page"]], 10, color=C["d_page"], align="r", pad=0)
    fitted_text(sl, 96, 280, 1088, 70, [slide["title"]], 40, where=f"{ctx['where']} 제목", color=C["white"],
                bold=True, pad=0)
    if slide.get("subtitle"):
        add_text(sl, 96, 360, 1088, 40, [slide["subtitle"]], 16, color=C["d_body"], pad=0)


RENDERERS.update(cover=render_cover, closing=render_closing, video=render_video, divider=render_divider)


# ── 발표 시간과 대본 ──────────────────────────────────────
QA_PREFIX = "질의응답 참고:"
QA_PREFIXES = (QA_PREFIX, "Q&A note:")


def notes_body(notes: str) -> str:
    return "\n".join(ln for ln in (notes or "").splitlines() if not ln.strip().startswith(QA_PREFIXES))


def speech_chars(notes: str) -> int:
    return len("".join(notes_body(notes).split()))


def speech_words(notes: str) -> int:
    return len(notes_body(notes).split())


def _rate(deck: dict) -> tuple[float, callable]:
    """한국어는 공백 뺀 글자 수/분, 영어(words_per_min)는 단어 수/분으로 말 시간을 잰다."""
    if deck.get("words_per_min"):
        return deck["words_per_min"], speech_words
    return deck["chars_per_min"], speech_chars


def speech_seconds(notes: str, cpm: float, count=speech_chars) -> float:
    return count(notes) / cpm * 60


def slide_seconds(slide: dict, cpm: float, count=speech_chars) -> float:
    video = parse_duration(slide["duration"]) if slide.get("kind") == "video" else 0
    return speech_seconds(slide.get("notes"), cpm, count) + video


def timing(spec: dict) -> dict[str, float]:
    rate, count = _rate(spec["deck"])
    sec = {str(a): 0.0 for a in range(1, 6)} | {"main": 0.0, "speech": 0.0, "video": 0.0}
    for s in spec["slides"]:
        if s.get("optional"):
            continue
        talk, total = speech_seconds(s.get("notes"), rate, count), slide_seconds(s, rate, count)
        if s.get("act") in range(1, 6):
            sec[str(s["act"])] += total
        sec["main"] += total
        sec["speech"] += talk
        sec["video"] += total - talk
    return sec


def mmss(sec: float, lang: str = "ko") -> str:
    s = round(sec)
    if lang == "en":
        return f"{s // 60}:{s % 60:02d}"
    return f"{s // 60}분 {s % 60:02d}초"


def _md(text: str) -> str:
    return str(text).replace("~", r"\~")


def _cell(text: str) -> str:
    return _md(text).replace("|", r"\|")


SCRIPT = {
    "ko": {"title": "발표 대본", "appendix": " (부록)", "unit": "자", "act": "{a}막",
           "head": "{n}장(본편 {m}장 · 부록 {k}장) · 본편 예상 {main}(말 {speech} + 영상 {video}) · 목표 {target}분",
           "table": ["| 막 | 장 | 예상 |", "|---|---|---|"]},
    "en": {"title": "Presenter script", "appendix": " (appendix)", "unit": " words", "act": "Act {a}",
           "head": "{n} slides (main {m} · appendix {k}) · main est. {main} (speech {speech} + video {video})"
                   " · target {target} min",
           "table": ["| Act | Slides | Est. |", "|---|---|---|"]},
}


def render_script(spec: dict, seconds: dict) -> str:
    deck, slides = spec["deck"], spec["slides"]
    lang = deck.get("lang", "ko")
    t, rate, count = SCRIPT[lang], *_rate(deck)
    main = [s for s in slides if not s.get("optional")]
    out = [
        f"# {_md(deck['title'])} — {t['title']}",
        "",
        t["head"].format(n=len(slides), m=len(main), k=len(slides) - len(main), main=mmss(seconds["main"], lang),
                         speech=mmss(seconds["speech"], lang), video=mmss(seconds["video"], lang),
                         target=deck["duration_min"]),
        "",
        *t["table"],
    ]
    for a in range(1, 6):
        ids = "·".join(s["id"] for s in main if s.get("act") == a)
        out.append(f"| {t['act'].format(a=a)} | {_cell(ids)} | {mmss(seconds[str(a)], lang)} |")
    for n, s in enumerate(slides, 1):
        title = s.get("title", s["id"]) + (t["appendix"] if s.get("optional") else "")
        out += ["", f"## {n}. {_md(title)}", "",
                f"_{mmss(slide_seconds(s, rate, count), lang)} · {count(s.get('notes'))}{t['unit']}_", "",
                _md((s.get("notes") or "").strip())]
    return "\n".join(out) + "\n"
