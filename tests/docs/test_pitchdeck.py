"""피치 장표 생성기(docs/deck/tools/pitchdeck) 단위 테스트: 1219 스타일 틀, 넘침 추정, 부품, 장 종류, 대본."""
from pathlib import Path

import pytest
import yaml
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from pitchdeck import DeckBuildError, build
from pitchdeck.check import small_runs
from pitchdeck.components import add_text, count_lines, fit_image, fit_size, layout_body, px, set_font

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "docs" / "deck" / "assets"

CONTENT = {
    "id": "solution", "kind": "content", "act": 2, "section": "해법",
    "title": "AMALend는 4종 데이터로 심사하고, 결정은 사람에게 남깁니다",
    "lead": "에이전트가 분류·대사·의견을 맡고, 판정은 코드가 내립니다",
    "body": [{"type": "box", "style": "plain", "title": "데이터", "items": ["은행", "세무", "PG", "마켓"]}],
    "value": "대출 기관은 근거를 보고 결정합니다",
    "notes": "해법을 보겠습니다.\n질의응답 참고: 근거는 부록에 있습니다.",
}


def spec(tmp_path: Path, slides: list, **deck_extra):
    deck = {"title": "t", "footer": "AMALend · AMA Capstone", "output": "out.pptx",
            "duration_min": 45, "chars_per_min": 337, "assets": str(ASSETS), **deck_extra}
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump({"deck": deck, "slides": slides}, allow_unicode=True), encoding="utf-8")
    result = build(path)
    return Presentation(str(result.pptx))


def test_content_frame_style(tmp_path):
    prs = spec(tmp_path, [CONTENT])
    s = prs.slides[0]
    texts = {sh.text_frame.text: sh for sh in s.shapes if sh.has_text_frame}
    title = texts[CONTENT["title"]]
    run = title.text_frame.paragraphs[0].runs[0]
    assert (run.font.size.pt, str(run.font.color.rgb), run.font.bold) == (24, "0B3C49", True)
    assert title.left == 48 * 9525 and title.top == 50 * 9525
    assert 'typeface="Malgun Gothic"' in run._r.xml and "<a:ea " in run._r.xml
    assert "01 · 해법" in texts and "1 / 1" in texts
    tab = texts["기술 가치"]
    assert (tab.top, str(tab.fill.fore_color.rgb)) == (612 * 9525, "0E7C86")
    assert "AMALend · AMA Capstone" in texts and not any("합성" in t for t in texts)
    assert s.notes_slide.notes_text_frame.text.strip() == CONTENT["notes"].strip()


def test_fit_floor_is_12pt():
    assert 12 <= fit_size(["가" * 40], 400, 60, 14, where="x") < 14
    with pytest.raises(DeckBuildError, match="x"):
        fit_size(["가" * 60], 400, 60, 12, where="x")  # 12pt 3줄 = 76px > 60, 12 아래로 줄이지 않음


def test_small_runs_reports_table_cells_and_skips_frame():
    prs = Presentation()
    prs.slide_width, prs.slide_height = px(1280), px(720)
    s = prs.slides.add_slide(prs.slide_layouts[6])
    add_text(s, 48, 24, 300, 20, ["라벨"], 10, color="000000")
    add_text(s, 900, 682, 300, 16, ["출처"], 8, color="000000")
    add_text(s, 48, 200, 300, 40, ["본문"], 10, color="000000")
    cell = s.shapes.add_table(1, 1, px(48), px(300), px(200), px(40)).table.cell(0, 0)
    run = cell.text_frame.paragraphs[0].add_run()
    run.text = "셀"
    set_font(run, 11, "000000")
    assert small_runs(prs, 12) == ["1장 본문 10.0pt", "1장 셀 11.0pt"]


def test_content_text_is_at_least_12pt(tmp_path):
    body = {"left": [{"type": "steps", "items": [{"text": "분류", "role": "ai"}, {"text": "판정", "role": "code"}],
                      "h": 72},
                     {"type": "table", "rows": [["a", "b"], ["1", "2"]]},
                     {"type": "tiles", "items": [{"value": "약 2.9분", "label": "p95"}]}],
            "right": [{"type": "box", "title": "t", "items": ["x"]},
                      {"type": "screen", "file": "console-tab-policy.png", "caption": "정책 탭 · 룰셋 버전과 사유 코드"}]}
    prs = spec(tmp_path, [{**CONTENT, "body": body}, COVER, CLOSING])
    assert small_runs(prs, 12) == []
    cap = next(sh for sh in prs.slides[0].shapes if sh.has_text_frame and sh.text_frame.text.startswith("정책 탭"))
    assert cap.height == 36 * 9525


def test_fit_wraps_on_spaces():
    # 폭 6em에 4em 어절: 글자 폭 합(17.65em)으로는 3줄이지만 어절 단위로는 4줄
    assert count_lines("가나다라 마바사아 자차카타 파하가나", 6 * 16, 12) == 4


def test_fit_counts_wide_symbols_and_capitals():
    # Malgun Gothic 실측: → 0.95~1.0em, 대문자 평균 0.63~0.66em — 0.55em으로 세면 1줄로 잘못 잡음
    assert count_lines("APIM→AOAI→KEDA→ACR→AKS→ADLS", 209, 10.5) == 2


def test_layout_two_columns_split_free_height():
    body = {"left": [{"type": "heading", "text": "a", "h": 24}, {"type": "box", "title": "b", "text": "c"}],
            "right": [{"type": "row", "parts": [{"type": "box", "title": "x", "text": "y"}] * 2}]}
    rects = [r for _, r in layout_body(body, where="t")]
    assert rects[0] == (48, 150, 470, 24) and rects[1] == (48, 186, 470, 414)
    assert rects[2] == (538, 150, 339, 450) and rects[3] == (893, 150, 339, 450)


def test_layout_row_widths_follow_ratio():
    row = {"type": "row", "h": 100, "widths": [2, 1],
           "parts": [{"type": "box", "text": "a"}, {"type": "box", "text": "b"}]}
    (_, (x1, _, w1, _)), (_, (x2, _, w2, _)) = layout_body([row], where="t")
    assert (x1, round(w1, 2), round(x2, 2), round(w2, 2)) == (48, 778.67, 842.67, 389.33)


def test_layout_row_widths_count_mismatch_fails():
    row = {"type": "row", "h": 100, "widths": [1, 1, 1],
           "parts": [{"type": "box", "text": "a"}, {"type": "box", "text": "b"}]}
    with pytest.raises(DeckBuildError, match="row widths 개수"):
        layout_body([row], where="t")


def test_layout_middle_centers_fixed_parts():
    body = [{"type": "heading", "text": "a", "h": 24}, {"type": "box", "title": "b", "text": "c", "h": 110}]
    assert [r for _, r in layout_body(body, where="t")][0][1] == 150
    rects = [r for _, r in layout_body(body, where="t", middle=True)]
    assert rects[0][1] == 150 + 152 and rects[1][1] == 150 + 152 + 24 + 12


def test_fit_image_keeps_aspect():
    assert fit_image(2000, 500, (0, 0, 400, 400)) == (0, 150, 400, 100)
    assert fit_image(500, 2000, (0, 0, 400, 400)) == (150, 0, 100, 400)


def test_table_overflow_names_slide(tmp_path):
    rows = [["장면", "설명"]] + [["O1", "정산 대사 0.98 이상 · 현금 전환 10일 이내 " * 3]] * 20
    bad = {**CONTENT, "id": "tbl", "body": [{"type": "table", "rows": rows, "h": 200}]}
    with pytest.raises(DeckBuildError, match="2장 tbl table"):
        spec(tmp_path, [CONTENT, bad])


def test_table_cell_borders_precede_fill(tmp_path):
    # OOXML tcPr 순서: lnL·lnR·lnT·lnB가 채우기보다 앞이어야 PowerPoint가 테두리를 읽음
    s = spec(tmp_path, [{**CONTENT, "body": [{"type": "table", "rows": [["a", "b"], ["1", "2"]]}]}]).slides[0]
    tc_pr = next(sh for sh in s.shapes if sh.has_table).table.cell(1, 0)._tc.tcPr
    assert [el.tag.split("}")[1] for el in tc_pr] == ["lnL", "lnR", "lnT", "lnB", "solidFill"]


def test_table_fills_assigned_height(tmp_path):
    rows = [["항목", "값"], ["원가", "$3,500"], ["목표", "$1,400"]]
    s = spec(tmp_path, [{**CONTENT, "body": [{"type": "table", "rows": rows, "h": 300}, {"type": "heading", "text": "끝"}]}])
    table = next(sh for sh in s.slides[0].shapes if sh.has_table)
    heights = [r.height for r in table.table.rows]
    assert abs(sum(heights) - 300 * 9525) <= 3
    assert heights[1] == heights[2] > heights[0]


def test_body_extends_when_no_value_band(tmp_path):
    slide = {**CONTENT, "body": [{"type": "table", "rows": [["a", "b"], ["1", "2"]]}]}
    del slide["value"]
    s = spec(tmp_path, [slide]).slides[0]
    table = next(sh for sh in s.shapes if sh.has_table)
    assert abs(table.top + sum(r.height for r in table.table.rows) - 672 * 9525) <= 3


def test_valign_middle_slide_centers_body(tmp_path):
    body = [{"type": "table", "rows": [["a", "b"], ["1", "2"]], "h": 134}]
    s = spec(tmp_path, [{**CONTENT, "valign": "middle", "body": body}]).slides[0]
    table = next(sh for sh in s.shapes if sh.has_table)
    assert abs(table.top - 308 * 9525) <= 3


def test_parts_render_editable(tmp_path):
    body = {"left": [{"type": "steps", "items": [{"text": "분류", "role": "ai"}, {"text": "판정", "role": "code"},
                                                 {"text": "결정", "role": "human"}], "h": 96},
                     {"type": "tiles", "style": "cream", "items": [{"value": "약 2.9분", "label": "p95"}] * 2}],
            "right": [{"type": "screen", "file": "console-tab-policy.png", "caption": "정책 탭"}]}
    s = spec(tmp_path, [{**CONTENT, "body": body}]).slides[0]
    kinds = {sh.shape_type for sh in s.shapes}
    assert MSO_SHAPE_TYPE.PICTURE in kinds
    code = next(sh for sh in s.shapes if sh.has_text_frame and sh.text_frame.text == "판정")
    assert str(code.fill.fore_color.rgb) == "0B3C49"
    assert any(sh.has_text_frame and sh.text_frame.text == "정책 탭" for sh in s.shapes)


def fmt(sec: float) -> str:
    s = round(sec)
    return f"{s // 60}분 {s % 60:02d}초"


VIDEO = {"id": "v", "kind": "video", "act": 1, "section": "소개 영상", "title": "AMALend 1분 소개",
         "file": "amalend-missing-beat-3d.en.mp4", "duration": "1:00", "notes": "영상을 보시죠."}


def test_video_placeholder(tmp_path):
    s = spec(tmp_path, [VIDEO]).slides[0]
    texts = [sh.text_frame.text for sh in s.shapes if sh.has_text_frame]
    assert "amalend-missing-beat-3d.en.mp4" in texts and "1:00" in texts and "▶" in texts
    assert "기술 가치" not in texts and "비즈니스 가치" not in texts


def test_bad_duration_fails(tmp_path):
    with pytest.raises(DeckBuildError, match="1장 v: 영상 길이"):
        spec(tmp_path, [{**VIDEO, "duration": "60s"}])


def test_appendix_label_and_page(tmp_path):
    div = {"id": "ap", "kind": "divider", "title": "부록", "subtitle": "상세 근거", "optional": True, "notes": "부록"}
    aps = [{**CONTENT, "id": f"ap-{i}", "act": None, "optional": True, "section": f"주제{i}"} for i in range(3)]
    s = spec(tmp_path, [CONTENT, div, *aps]).slides[4]
    texts = [sh.text_frame.text for sh in s.shapes if sh.has_text_frame]
    assert "A3 · 부록 · 주제2" in texts and "5 / 5" in texts and "요점" in texts


def test_timing_and_script(tmp_path):
    cpm = 337
    spec(tmp_path, [CONTENT, VIDEO])
    md = (tmp_path / "out.script.md").read_text(encoding="utf-8")
    talk = (len("".join(CONTENT["notes"].splitlines()[0].split())) + len("영상을보시죠.")) / cpm * 60
    assert f"본편 예상 {fmt(talk + 60)}" in md and "영상 1분 00초" in md
    assert md.count("\n## ") == 2


EN = {"lang": "en", "words_per_min": 150}
EN_CONTENT = {**CONTENT, "section": "Solution", "title": "AMALend underwrites with four data sources",
              "lead": "Agents classify; code decides", "value": "Lenders decide on evidence",
              "body": [{"type": "box", "title": "Data", "items": ["Bank", "Tax"]}],
              "notes": "Let us look at the solution.\nQ&A note: evidence is in the appendix."}


def test_english_deck_uses_english_frame_labels(tmp_path):
    div = {"id": "ap", "kind": "divider", "title": "Appendix", "optional": True, "notes": "Appendix"}
    ap = {**EN_CONTENT, "id": "ap-1", "act": None, "optional": True, "section": "Topic"}
    slides = spec(tmp_path, [EN_CONTENT, div, ap], **EN).slides
    texts = [[sh.text_frame.text for sh in s.shapes if sh.has_text_frame] for s in slides]
    assert "Technical value" in texts[0] and "기술 가치" not in texts[0]
    assert "A1 · Appendix · Topic" in texts[2] and "Key point" in texts[2]


def test_english_timing_counts_words(tmp_path):
    spec(tmp_path, [EN_CONTENT, {**VIDEO, "notes": "Watch the video."}], **EN)
    md = (tmp_path / "out.script.md").read_text(encoding="utf-8")
    talk = (6 + 3) / 150 * 60  # "Q&A note:" 줄은 말하지 않는다
    s = round(talk + 60)
    assert f"main est. {s // 60}:{s % 60:02d}" in md and "video 1:00" in md
    assert "Presenter script" in md and "_0:02 · 6 words_" in md


COVER = {"id": "c", "kind": "cover", "act": 1, "label": "AMA Capstone", "title": "AMALend", "subtitle": "부제",
         "desc": "설명", "cards": [{"value": "약 2.9분", "label": "속도", "desc": "p95"}] * 4, "bottom": "발표자",
         "notes": "안녕하세요"}
CLOSING = {"id": "z", "kind": "closing", "act": 5, "label": "결론", "title": "함께 열겠습니다",
           "subtitle": "검증 환경에서 이미 돌아가는 숫자입니다",
           "proofs": [{"value": f"{n}%", "label": "어려운 적요 정확도", "note": "규칙만 쓰면 22.2%"} for n in (81, 82, 83, 84)],
           "pillars": [{"title": f"가치{i}", "text": "설명"} for i in range(3)],
           "path": {"title": "시작은 작게", "steps": ["① 설치", "② 섀도 운영", "③ 확대"]},
           "ask": "섀도 모드 파일럿에 참여해 주십시오", "ref": "평가 기준별 근거 장 → 부록 A21", "notes": "감사합니다"}


def _run(slide, text):
    return next(sh for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text == text).text_frame.paragraphs[0].runs[0]


def test_cover_and_closing(tmp_path):
    cover, closing = spec(tmp_path, [COVER, CLOSING]).slides
    for s in (cover, closing):
        assert str(s.background.fill.fore_color.rgb) == "0B3C49"
        assert not any(sh.has_text_frame and sh.text_frame.text in ("비즈니스 가치", "기술 가치") for sh in s.shapes)
    num = _run(cover, "약 2.9분")
    assert (num.font.size.pt, str(num.font.color.rgb)) == (26, "FFD58A")


def test_closing_sells_with_big_proofs_and_bright_ask(tmp_path):
    s = spec(tmp_path, [CLOSING]).slides[0]
    texts = {sh.text_frame.text: sh for sh in s.shapes if sh.has_text_frame}
    proofs = [texts[p["value"]] for p in CLOSING["proofs"]]
    assert len({p.top for p in proofs}) == 1 and [p.left for p in proofs] == sorted(p.left for p in proofs)
    num = _run(s, "84%")
    assert num.font.size.pt >= 28 and str(num.font.color.rgb) == "FFD58A"
    ask = texts[CLOSING["ask"]]
    assert str(ask.fill.fore_color.rgb) == "FFD58A" and ask.top > proofs[0].top
    assert _run(s, CLOSING["ask"]).font.bold and str(_run(s, CLOSING["ask"]).font.color.rgb) == "0B3C49"
    assert all(t in texts for t in [*CLOSING["path"]["steps"], CLOSING["path"]["title"], CLOSING["ref"],
                                    CLOSING["subtitle"], *(p["title"] for p in CLOSING["pillars"])])
    assert small_runs(s.part.package.presentation_part.presentation, 12) == []


def test_body_starts_higher_without_lead(tmp_path):
    slide = {**CONTENT, "body": [{"type": "table", "rows": [["a", "b"], ["1", "2"]]}]}
    del slide["lead"]
    table = next(sh for sh in spec(tmp_path, [slide]).slides[0].shapes if sh.has_table)
    assert table.top == 114 * 9525


def test_icons_grid_draws_icon_name_and_text(tmp_path):
    items = [{"icon": "icon-service-bus.png", "name": f"서비스{i}", "text": "세션 큐로 흐름 소유"} for i in range(6)]
    body = [{"type": "icons", "cols": 3, "items": items, "h": 300}]
    s = spec(tmp_path, [{**CONTENT, "body": body}]).slides[0]
    pics = [sh for sh in s.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert len(pics) == 6
    assert len({p.top for p in pics}) == 2 and len({p.left for p in pics}) == 3
    names = [sh for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.startswith("서비스")]
    assert len(names) == 6 and small_runs(s.part.package.presentation_part.presentation, 12) == []


STATES = [
    {"via": "journey 큐 · 신청", "role": "code", "status": "received", "at": "17:00:33", "lines": ["timeline 1건"]},
    {"via": "agent-assess 워커", "role": "ai", "status": "assessed", "at": "+2m 29s", "lines": ["timeline 2건"]},
    {"via": "심사역 결정", "role": "human", "status": "approved", "at": "+1s", "lines": ["timeline 3건"]},
]


def test_states_draw_cards_left_to_right_with_arrows(tmp_path):
    s = spec(tmp_path, [{**CONTENT, "body": [{"type": "states", "items": STATES, "h": 200}]}]).slides[0]
    texts = {sh.text_frame.text: sh for sh in s.shapes if sh.has_text_frame}
    status = [texts[i["status"]] for i in STATES]
    assert [b.left for b in status] == sorted(b.left for b in status) and len({b.top for b in status}) == 1
    for item in STATES:
        via, card = texts[item["via"]], texts[item["status"]]
        assert via.top < card.top and via.left == card.left
        assert item["at"] in texts and item["lines"][0] in texts
    assert sum(1 for sh in s.shapes if sh.has_text_frame and sh.text_frame.text == "→") == len(STATES) - 1
    assert small_runs(s.part.package.presentation_part.presentation, 12) == []


def test_states_timeline_stacks_old_rows_and_colors_new_rows_like_band(tmp_path):
    items = [{**STATES[0], "lines": [], "timeline": ["received"]},
             {**STATES[1], "lines": [], "timeline": ["assessed", "awaiting_officer"]},
             {**STATES[2], "lines": [], "timeline": ["approved"]}]
    part = {"type": "states", "items": items, "h": 280, "ledger": "timeline {n}건",
            "legend": {"old": "이전 줄", "new": "이번 전이에 쌓인 줄 · 색 = 띠의 워커"}}
    s = spec(tmp_path, [{**CONTENT, "body": [part]}]).slides[0]
    texts = {sh.text_frame.text: sh for sh in s.shapes if sh.has_text_frame}
    for item in items:
        band = texts[item["via"]]
        for st in item["timeline"]:
            row = texts[f"+ {st}"]
            assert str(row.fill.fore_color.rgb) == str(band.fill.fore_color.rgb)
            assert band.left <= row.left < band.left + band.width
    assert texts["+ awaiting_officer"].top > texts["+ assessed"].top
    assert {"timeline 1건", "timeline 3건", "timeline 4건"} <= set(texts)
    stripes = [sh for sh in s.shapes if not (sh.has_text_frame and sh.text_frame.text)
               and sh.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE and sh.fill.type == 1
               and str(sh.fill.fore_color.rgb) == "C9D6D9" and sh.height < 10 * 9525]
    assert len(stripes) == 0 + 1 + 3 + 1  # 카드별 이전 줄 + 범례 견본 1
    assert "이전 줄" in texts and "이번 전이에 쌓인 줄 · 색 = 띠의 워커" in texts
    assert small_runs(s.part.package.presentation_part.presentation, 12) == []


def test_states_overflow_names_card(tmp_path):
    items = [*STATES[:2], {**STATES[2], "lines": ["사후 감시 등록 · 동의 재확인 " * 6]}]
    with pytest.raises(DeckBuildError, match="3카드"):
        spec(tmp_path, [{**CONTENT, "body": [{"type": "states", "items": items, "h": 160}]}])


def test_cite_line_sits_in_footer_row_with_link(tmp_path):
    cite = {"text": "출처: Mills & McCarthy (2014), HBS Working Paper 15-004", "url": "https://www.hbs.edu/x.pdf"}
    s = spec(tmp_path, [{**CONTENT, "cite": cite}]).slides[0]
    box = next(sh for sh in s.shapes if sh.has_text_frame and sh.text_frame.text == cite["text"])
    assert (box.left, box.top) == (48 * 9525, 682 * 9525)
    assert box.text_frame.paragraphs[0].runs[0].hyperlink.address == cite["url"]
