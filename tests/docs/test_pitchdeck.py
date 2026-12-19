"""피치 장표 생성기(docs/deck/tools/pitchdeck) 단위 테스트: 1219 스타일 틀, 넘침 추정, 부품, 장 종류, 대본."""
from pathlib import Path

import pytest
import yaml
from pptx import Presentation

from pitchdeck import DeckBuildError, build
from pitchdeck.components import count_lines, fit_size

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


def spec(tmp_path: Path, slides: list):
    deck = {"title": "t", "footer": "AMALend · AMA Capstone", "output": "out.pptx",
            "duration_min": 45, "chars_per_min": 337, "assets": str(ASSETS)}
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


def test_fit_shrinks_then_fails():
    assert 9 <= fit_size(["가" * 60], 400, 60, 12, where="x") < 12
    with pytest.raises(DeckBuildError, match="x"):
        fit_size(["가" * 400], 200, 30, 12, where="x")


def test_fit_wraps_on_spaces():
    # 폭 6em에 4em 어절: 글자 폭 합(17.65em)으로는 3줄이지만 어절 단위로는 4줄
    assert count_lines("가나다라 마바사아 자차카타 파하가나", 6 * 16, 12) == 4
