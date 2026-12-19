"""AMALend 피치 장표 스펙 검사: 덱 설정, 현행 40장 대응, 합성·run ID 노출, 콘솔 화면, 수치 출처."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DECK = ROOT / "docs" / "deck"
SPEC = DECK / "capstone-pitch.yaml"
# 현행 capstone-1215.pptx 장 번호 → 그 내용을 담는 새 장 id
COVERAGE = {
    1: "cover", 2: "summary", 3: "solution", 4: "market-gap", 5: "why-hard", 6: "why-amalend",
    7: "ap-principles", 8: "journey", 9: "agents", 10: "before-after", 11: "demo",
    12: "console-cashflow", 13: "console-marketplace", 14: "console-policy", 15: "console-opinion",
    16: "console-evidence-decision", 17: "post-loan-watch", 18: "architecture", 19: "ap-network",
    20: "ap-keyless", 21: "ap-components", 22: "ap-orchestration", 23: "ap-consent",
    24: "ap-ms-compute", 25: "ap-ms-data", 26: "ap-ms-foundry", 27: "ap-scenes",
    28: "policy-engine", 29: "grounded-opinion", 30: "post-loan-monitoring", 31: "responsible-ai",
    32: "ap-dev-process", 33: "ap-quality", 34: "ap-cost", 35: "ap-iac", 36: "ap-ops",
    37: "three-parties", 38: "adoption", 39: "ap-section-d", 40: "closing",
}
NEW_SLIDES = {"why-now", "ms-tech-summary", "lender-value", "poc", "ap-rubric"}
CONSOLE = {  # 계획서 "콘솔 화면 배치" 표와 같다
    "demo": ["console-application-summary.png"],
    "console-cashflow": ["console-tab-cashflow-capacity.png", "console-tab-cashflow-monthly.png"],
    "console-marketplace": ["console-tab-marketplace.png", "console-tab-settlement.png"],
    "console-policy": ["console-tab-policy.png"],
    "console-opinion": ["console-tab-opinion.png", "console-tab-reflection.png"],
    "console-evidence-decision": ["console-tab-evidence.png", "console-tab-consent.png", "console-tab-decision.png"],
    "post-loan-watch": ["console-loan-watch.png"],
    "ap-ops": ["console-system-health-flow.png"],
}
DECK_SETTINGS = {
    "title": "AMALend — 마켓 셀러 대출을 여는 에이전틱 심사 플랫폼",
    "theme": "light", "level": "L300", "story": "pitch", "duration_min": 45, "lang": "ko",
    "brand": "microsoft", "script": "full", "footer": "AMALend · AMA Capstone", "output": "capstone-pitch.pptx",
}
NON_SURFACE = {"notes", "source", "id", "layout", "archetype", "beat", "covers", "optional", "hidden", "skip", "grid", "theme"}
QA_PREFIX = "질의응답 참고:"
RUN_ID = re.compile(r"load-\d|job-eval-|\bn\s*=\s*\d|\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b")
FIGURE = re.compile(r"\$[\d,]+(?:\.\d+)?|\d+(?:\.\d+)?%")


def load() -> dict:
    return yaml.safe_load(SPEC.read_text(encoding="utf-8"))


def split(slides: list) -> tuple[list, list]:
    for i, s in enumerate(slides):
        if s.get("layout") == "section" and s.get("title") == "부록":
            return slides[:i], slides[i + 1:]
    return slides, []


def surface(obj) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [t for k, v in obj.items() if k not in NON_SURFACE for t in surface(v)]
    if isinstance(obj, list):
        return [t for v in obj for t in surface(v)]
    return []


def notes_body(slide: dict) -> str:
    notes = slide.get("notes") or ""
    text = "\n".join(notes) if isinstance(notes, list) else notes
    return "\n".join(line for line in text.splitlines() if not line.strip().startswith(QA_PREFIX))


def ids(slides: list) -> list:
    return [s.get("id") for s in slides]


def test_deck_settings():
    deck = load()["deck"]
    assert {k: deck.get(k) for k in DECK_SETTINGS} == DECK_SETTINGS
    assert "합성" not in deck["footer"] and "합성" not in deck["title"]


def test_ids_unique():
    found = ids(load()["slides"])
    assert None not in found
    assert len(found) == len(set(found))


def test_every_source_slide_has_a_home():
    assert set(COVERAGE) == set(range(1, 41))
    assert (set(COVERAGE.values()) | NEW_SLIDES) - set(ids(load()["slides"])) == set()


def test_appendix_is_optional():
    main, appendix = split(load()["slides"])
    assert [s["id"] for s in appendix if s.get("optional") is not True or not s["id"].startswith("ap-")] == []
    assert [s["id"] for s in main if s["id"].startswith("ap-")] == []


def test_synthetic_mentioned_only_on_poc():
    main, _ = split(load()["slides"])
    on_surface = [s["id"] for s in main if any("합성" in t for t in surface(s))]
    in_notes = {s["id"] for s in main if "합성" in notes_body(s)}
    assert set(on_surface) <= {"poc"}
    assert in_notes <= {"cover", "poc"}
    present = set(ids(main))
    if "poc" in present:
        assert on_surface == ["poc"]
    assert in_notes == {"cover", "poc"} & present


def test_no_run_ids_in_main():
    main, _ = split(load()["slides"])
    hits = {s["id"]: m for s in main for t in [*surface(s), notes_body(s)] for m in RUN_ID.findall(t)}
    assert hits == {}


def test_no_internal_approval_tone():
    main, _ = split(load()["slides"])
    assert [s["id"] for s in main if any("결재" in t for t in surface(s))] == []
    assert [s["id"] for s in main if "CBO·CRO께" in notes_body(s)] == []


def test_console_screens_placed():
    assert {f for files in CONSOLE.values() for f in files} == {p.name for p in (DECK / "assets").glob("console-*.png")}
    by_id = {s["id"]: s for s in load()["slides"]}
    missing = [
        (sid, f) for sid, files in CONSOLE.items() if sid in by_id
        for f in files if not any(t.endswith(f) for t in surface(by_id[sid]))
    ]
    assert missing == []


def _norm(text: str) -> str:
    return re.sub(r"[\s,]", "", text)


def _shape_texts(shapes):
    for shape in shapes:
        if hasattr(shape, "shapes"):
            yield from _shape_texts(shape.shapes)
        if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            yield shape.text_frame.text
        if getattr(shape, "has_table", False) and shape.has_table:
            yield from (c.text for r in shape.table.rows for c in r.cells)


def test_main_figures_come_from_sources():
    pptx = pytest.importorskip("pptx")
    source = [(DECK / "capstone.script.md").read_text(encoding="utf-8")]
    for slide in pptx.Presentation(str(DECK / "capstone-1215.pptx")).slides:
        source.extend(_shape_texts(slide.shapes))
    corpus = _norm("\n".join(source))
    main, _ = split(load()["slides"])
    unknown = sorted({f for s in main for t in surface(s) for f in FIGURE.findall(t) if _norm(f) not in corpus})
    assert unknown == []


def test_approval_expansion_counts_only_changed_opportunity_scenes():
    slides = {s["id"]: s for s in load()["slides"]}
    rows = slides["ap-scenes"]["blocks"][0]["rows"]
    changed = [r for r in rows if r[0].startswith("O") and "유지" not in r[3]]
    stats = slides["lender-value"]["blocks"][0]["items"]
    value = next(i["value"] for i in stats if i["label"] == "승인 확대")
    assert value.startswith(f"{len(changed)}개"), (value, [r[0] for r in changed])