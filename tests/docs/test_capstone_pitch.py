"""AMALend 피치 장표 스펙 검사: 덱 설정, 장 순서·막, 옛 40장 대응, 합성·run ID 노출, 콘솔 화면, 수치 출처, 시간."""
import re
from pathlib import Path

import pytest
import yaml
from pitchdeck.build import mmss, timing

ROOT = Path(__file__).resolve().parents[2]
DECK = ROOT / "docs" / "deck"
SPEC = DECK / "capstone-pitch.yaml"
# 옛 capstone-1215.pptx(12-15 발표, 지금은 git 이력에만 있음) 장 번호 → 그 내용을 담는 새 장 id(내용 누락 방지용 대응표)
COVERAGE = {
    1: "cover", 2: "summary", 3: "thesis", 4: "market-gap", 5: "why-hard",
    7: "principles", 8: "journey", 9: "agents", 10: "before-after", 11: "demo",
    12: "console-cashflow", 13: "console-marketplace", 14: "console-policy", 15: "console-opinion",
    16: "console-evidence-decision", 17: "post-loan-watch", 18: "architecture", 19: "ap-network",
    20: "ap-keyless", 21: "ap-components", 22: "ap-orchestration", 23: "ap-consent",
    24: "ap-ms-compute", 25: "ap-ms-data", 26: "ap-ms-foundry", 27: "ap-scenes",
    28: "policy-engine", 29: "grounded-opinion", 30: "post-loan-monitoring", 31: "responsible-ai",
    32: "ap-dev-process", 33: "ap-quality", 34: "ap-cost", 35: "ap-iac", 36: "ops",
    37: "three-parties", 38: "adoption", 39: "ap-section-d", 40: "closing",
}
NEW_SLIDES = {"thesis", "tech-diff", "why-now", "ms-tech-summary", "lender-value", "poc", "ap-rubric",
              "video-intro", "video-snackbox", "video-toyland", "video-postloan", "arch-advantages",
              "postloan-healthy", "arch-zoom-edge", "arch-zoom-core", "model-choice", "sre-agent"}
MAIN_ORDER = [
    *[(i, 1) for i in ("cover", "summary", "video-intro", "thesis", "market-gap", "why-hard", "why-now")],
    *[(i, 2) for i in ("solution", "principles", "journey", "agents")],
    *[(i, 3) for i in ("video-snackbox", "video-toyland", "demo", "console-cashflow", "console-marketplace",
                       "console-policy", "console-opinion", "console-evidence-decision", "video-postloan",
                       "postloan-healthy", "post-loan-watch", "before-after")],
    *[(i, 4) for i in ("architecture", "arch-zoom-edge", "arch-zoom-core", "arch-advantages", "network-security",
                       "orchestration-flow", "policy-engine", "grounded-opinion", "model-choice",
                       "post-loan-monitoring", "responsible-ai", "threat-regulation", "ops", "sre-agent",
                       "scale-failure", "tech-diff", "tech-choices", "ms-tech-summary")],
    *[(i, 5) for i in ("lender-value", "poc", "three-parties", "adoption", "closing")],
]
VIDEOS = {
    "video-intro": ("amalend-missing-beat-3d.en.mp4", "1:00"),
    "video-snackbox": ("snackbox-loan-e2e-recording-en.mp4", "1:50"),
    "video-toyland": ("toyland-loan-e2e-recording-en.mp4", "2:24"),
    "video-postloan": ("postloan-two-case-demo-en.mp4", "2:51"),
}
CONSOLE = {  # 계획서 "콘솔 화면 배치" 표와 같다
    "demo": ["console-application-summary.png"],
    "console-cashflow": ["console-tab-cashflow-capacity.png", "console-tab-cashflow-monthly.png"],
    "console-marketplace": ["console-tab-marketplace.png", "console-tab-settlement.png"],
    "console-policy": ["console-tab-policy.png"],
    "console-opinion": ["console-tab-opinion.png", "console-tab-reflection.png"],
    "console-evidence-decision": ["console-tab-evidence.png", "console-tab-consent.png", "console-tab-decision.png"],
    "postloan-healthy": ["console-loan-healthy.png", "console-loan-healthy-kpi.png"],
    "post-loan-watch": ["console-loan-watch.png"],
    "ops": ["console-system-health-flow.png"],
}
DECK_SETTINGS = {
    "title": "AMALend — 마켓 셀러 대출을 여는 에이전틱 심사 플랫폼",
    "footer": "AMALend · AMA Capstone", "output": "capstone-pitch.pptx", "duration_min": 60, "chars_per_min": 337,
}
NON_SURFACE = {"notes", "id", "kind", "act", "optional", "h", "style", "role", "widths", "type", "duration", "icon", "url"}
QA_PREFIX = "질의응답 참고:"
RUN_ID = re.compile(r"load-\d|job-eval-|\bn\s*=\s*\d|\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b"
                    r"|\b[a-z]+-(?:[\w-]*-)?\d{8}\b")
FIGURE = re.compile(r"\$[\d,]+(?:\.\d+)?|\d+(?:\.\d+)?%")
BRACKET_LABEL = re.compile(r"\[[^\]]*(합성|실측|계산|가정|추정)[^\]]*\]")


def load() -> dict:
    return yaml.safe_load(SPEC.read_text(encoding="utf-8"))


def split(slides: list) -> tuple[list, list]:
    for i, s in enumerate(slides):
        if s.get("kind") == "divider":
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


def parts(obj) -> list[dict]:
    """body 안의 부품을 left·right·row.parts까지 펼친다."""
    if isinstance(obj, dict):
        if "type" in obj:
            return [obj, *parts(obj.get("parts"))]
        return [p for v in obj.values() for p in parts(v)]
    if isinstance(obj, list):
        return [p for v in obj for p in parts(v)]
    return []


def notes_body(slide: dict) -> str:
    notes = slide.get("notes") or ""
    return "\n".join(line for line in notes.splitlines() if not line.strip().startswith(QA_PREFIX))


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


def test_main_order_and_acts():
    main, _ = split(load()["slides"])
    assert [(s["id"], s.get("act")) for s in main] == MAIN_ORDER
    assert len(main) <= 47


def test_every_source_slide_has_a_home():
    # 현행 6장(사업 대안 비교)은 사용자 결정으로 제외
    assert set(COVERAGE) == set(range(1, 41)) - {6}
    assert (set(COVERAGE.values()) | NEW_SLIDES) - set(ids(load()["slides"])) == set()


def test_appendix_is_optional():
    slides = load()["slides"]
    main, appendix = split(slides)
    assert [s["id"] for s in appendix if s.get("optional") is not True or not s["id"].startswith("ap-")] == []
    assert [s["id"] for s in main if s["id"].startswith("ap-") or s.get("optional")] == []
    assert all(s.get("optional") is True for s in slides if s.get("kind") == "divider")


def test_every_slide_has_notes():
    assert [s["id"] for s in load()["slides"] if not (s.get("notes") or "").strip()] == []


def test_no_bracket_labels_in_main():
    main, _ = split(load()["slides"])
    hits = [(s["id"], t) for s in main for t in surface(s) if BRACKET_LABEL.search(t)]
    assert hits == []


def test_content_density():
    main, _ = split(load()["slides"])
    image_only = {s["id"] for s in main if isinstance(s.get("body"), list) and [p["type"] for p in s["body"]] == ["image"]}
    size = {s["id"]: len("".join("".join(surface({k: v for k, v in s.items() if k != "cite"})).split())) for s in main
            if s["kind"] == "content" and s["id"] not in image_only}  # 맨 아래 출처 각주(cite)는 본문 밀도에서 뺀다
    assert {k: v for k, v in size.items() if not 200 <= v <= 500} == {}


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


@pytest.mark.parametrize("run_id", ["usd-snackbox-20261203", "usd-ev-20261202-0931", "app-20261203-50f0b4"])
def test_run_id_pattern_catches_dated_ids(run_id):
    assert RUN_ID.search(f"실행 {run_id} 기준")


def test_no_internal_approval_tone():
    main, _ = split(load()["slides"])
    assert [s["id"] for s in main if any("결재" in t for t in surface(s))] == []
    assert [s["id"] for s in main if "CBO·CRO께" in notes_body(s)] == []


def test_video_slides():
    found = {s["id"]: (s["file"], s["duration"]) for s in load()["slides"] if s["kind"] == "video"}
    assert found == VIDEOS


def test_console_screens_placed():
    assert {f for files in CONSOLE.values() for f in files} == {p.name for p in (DECK / "assets").glob("console-*.png")}
    by_id = {s["id"]: s for s in load()["slides"]}
    missing = [
        (sid, f) for sid, files in CONSOLE.items() if sid in by_id
        for f in files if not any(t.endswith(f) for t in surface(by_id[sid]))
    ]
    assert missing == []


def test_timing_targets():
    sec = timing(load())
    assert 57 * 60 <= sec["main"] <= 60 * 60, sec
    assert all(abs(sec[str(a)] - m * 60) <= 60 for a, m in {1: 8.5, 2: 5, 3: 17, 4: 23, 5: 6.5}.items()), sec


def _norm(text: str) -> str:
    return re.sub(r"[\s,]", "", text)


# 본편 수치의 정본: 현행 비용·증거·사업·아키텍처 문서, 최신 부하 보고서, 콘솔 화면 수치를 담은 현행 발표 대본
FIGURE_SOURCES = [
    ROOT / "docs" / "cost-model.md",
    ROOT / "docs" / "evidence.md",
    ROOT / "docs" / "business-case.md",
    ROOT / "docs" / "architecture.md",
    ROOT / "ops" / "reports" / "load-20261219022222" / "report.md",
    DECK / "capstone.script.md",
]


def test_main_figures_come_from_sources():
    text = "\n".join(p.read_text(encoding="utf-8") for p in FIGURE_SOURCES)
    corpus = _norm(text + "\n" + re.sub(r"(\d[\d,.]*)달러", r"$\1", text))  # 대본의 "N달러"도 "$N"으로 대조
    main, _ = split(load()["slides"])
    unknown = sorted({f for s in main for t in surface(s) for f in FIGURE.findall(t) if _norm(f) not in corpus})
    assert unknown == []


# 12-09 Durable 시기 값: 출처 문서에 이력으로 남아 있어 위 검사로는 잡히지 않는다
STALE_MAIN = ("$1.48", "$0.2804", "$1,195", "2.9분", "98.97%", "Durable", "Functions")


def test_main_has_no_pre_servicebus_values():
    main, _ = split(load()["slides"])
    hits = sorted({(s["id"], v) for s in main for t in surface(s) for v in STALE_MAIN if v in t})
    assert hits == []


def test_approval_expansion_counts_only_changed_opportunity_scenes():
    slides = {s["id"]: s for s in load()["slides"]}
    table = next(p for p in parts(slides["ap-scenes"]["body"]) if p["type"] == "table")
    changed = [r for r in table["rows"][1:] if r[0].startswith("O") and "유지" not in r[3]]
    tiles = [i for p in parts(slides["lender-value"]["body"]) if p["type"] == "tiles" for i in p["items"]]
    value = next(i["value"] for i in tiles if i["label"] == "승인 확대")
    assert value.startswith(f"{len(changed)}개"), (value, [r[0] for r in changed])


def test_journey_policy_before_opinion():
    j = {s["id"]: s for s in load()["slides"]}["journey"]
    steps = [i["text"] for p in parts(j["body"]) if p["type"] == "steps" for i in p["items"]]
    rows = [r[0] for p in parts(j["body"]) if p["type"] == "table" for r in p["rows"][1:]]
    for seq in (steps, rows):
        assert seq.index("④ 정책 판정") < seq.index("⑤ 심사 의견")
    body = notes_body(j)
    assert body.index("룰셋") < body.index("분석가")


def test_removed_slide_facts_kept():
    body = notes_body({s["id"]: s for s in load()["slides"]}["tech-diff"])
    assert all(f in body for f in ("22.2%", "84.7%", "$3,500"))


def test_dense_act5_slides_trimmed():
    slides = {s["id"]: s for s in load()["slides"]}
    for sid, cap in (("three-parties", 5), ("adoption", 3)):
        leaves = sum(len(b.get("parts", [b])) for b in slides[sid]["body"])
        assert leaves <= cap, (sid, leaves)


def test_value_at_stake_on_main_with_caveat():
    slides = {s["id"]: s for s in load()["slides"]}
    text = " ".join(surface(slides["why-now"]) + surface(slides["lender-value"]))
    assert "3억" in text and "$3M" in text
    assert "사업 계획" in text and "검증" in text
    assert "$300M" in notes_body(slides["lender-value"]) + notes_body(slides["why-now"])
    for s in load()["slides"]:
        shown = " ".join(surface(s))
        if "3억" in shown:
            assert "사업 계획" in shown, s["id"]


def test_no_qa_lines_in_notes():
    assert [s["id"] for s in load()["slides"] if QA_PREFIX in (s.get("notes") or "")] == []


def test_architecture_notes_cover_removed_boxes():
    body = notes_body({s["id"]: s for s in load()["slides"]}["architecture"])
    assert all(k in body for k in ("WAF", "Container Apps", "Private Endpoint", "Service Bus",
                                   "API Management", "Prompt Shields", "관리 ID"))


def test_no_bridge_to_removed_slide():
    main, _ = split(load()["slides"])
    assert [s["id"] for s in main if "다른 길" in notes_body(s)] == []


TECH_DIFF_EVIDENCE = {
    "LLM이 점수나 판정을 냄": "policy-engine",
    "AI 의견을 그대로 노출": "grounded-opinion",
    "모델이 경보를 마음대로 정함": "post-loan-monitoring",
    "SaaS로 데이터가 밖으로 나감": "network-security",
    "장애가 나면 블랙박스": "ops",
}
ARCH_EVIDENCE = {
    "단일 진입 WAF·PE 전용": ["network-security", "ap-network", "ap-keyless"],
    "Service Bus 워커가 흐름 소유": ["orchestration-flow", "ap-orchestration"],
    "APIM AI 게이트웨이": ["ap-ms-foundry"],
    "KEDA 0→N 워커": ["ap-cost"],
    "Bicep IaC + 관리 ID": ["ap-keyless", "ap-iac"],
}
# 평가 기준: (본편, 부록) — closing은 둘을 이어 붙인 순서
RUBRIC = {
    "C1 사업 가치·문제 정의": ([("thesis", "why-now"), "solution", ("lender-value", "three-parties")], ["ap-scenes"]),
    "B3 데모·실화면": ([("video-snackbox", "video-toyland"), "demo", ("console-cashflow", "console-evidence-decision"),
                     ("video-postloan", "post-loan-watch"), "ops"], []),
    "A1 아키텍처·확장성": ([("architecture", "orchestration-flow"), "scale-failure"], ["ap-network", "ap-components", ("ap-orchestration", "ap-orchestration-2"), "ap-scale-failure"]),
    "A2 기술 선택·트레이드오프": (["principles", ("tech-diff", "ms-tech-summary")], [("ap-ms-compute", "ap-ms-foundry")]),
    "A3 보안·책임 AI": (["network-security", "policy-engine", ("responsible-ai", "threat-regulation"), "adoption"],
                    ["ap-network", "ap-keyless", "ap-consent", "ap-limits", "ap-threat-reg"]),
    "A4 구현 완성도": (["journey", "agents", ("demo", "console-evidence-decision")], ["ap-dev-process", "ap-iac"]),
    "A5 운영·비용": ([("ops", "scale-failure"), "lender-value"], ["ap-orchestration", "ap-quality", "ap-cost", "ap-iac", "ap-scale-failure"]),
    "A6 AI 설계·평가": ([("grounded-opinion", "model-choice"), "post-loan-monitoring", "poc"], [("ap-quality", "ap-quality-2")]),
    "A7 자율·오케스트레이션": (["principles", "journey", "agents", "console-opinion", "orchestration-flow"], [("ap-orchestration", "ap-orchestration-2")]),
    "B6 · B7 · D 가치 요약·실전 원칙": (["summary", "ms-tech-summary", "closing"],
                                  [("ap-dev-process", "ap-quality-2"), "ap-section-d"]),
}
TABLE_REFS = {  # (장 id, 첫 칸, 열 번호): 가리키는 장
    ("summary", "1 · 문제와 기회", 1): [("video-intro", "why-now")],
    ("summary", "2 · AMALend 해법", 1): [("solution", "agents")],
    ("summary", "3 · 실제로 돌아갑니다", 1): [("video-snackbox", "before-after")],
    ("summary", "4 · 기술", 1): [("architecture", "ms-tech-summary")],
    ("summary", "5 · 가치와 제안", 1): [("lender-value", "closing")],
    ("why-hard", "성장 담당", 2): ["thesis", "market-gap", "lender-value"],
    ("why-hard", "신용 위험 담당", 2): ["journey", "policy-engine", "responsible-ai"],
    ("why-hard", "심사역", 2): [("demo", "console-evidence-decision"), "grounded-opinion"],
    ("why-hard", "감사·규제", 2): ["console-evidence-decision", "responsible-ai"],
    **{("tech-diff", row, 2): [sid] for row, sid in TECH_DIFF_EVIDENCE.items()},
    **{("arch-advantages", row, 2): ids_ for row, ids_ in ARCH_EVIDENCE.items()},
    **{("ap-rubric", c, 1): m for c, (m, _) in RUBRIC.items()},
    **{("ap-rubric", c, 2): a for c, (_, a) in RUBRIC.items()},
}
INLINE_REFS = {"시나리오별 판정은 부록 ": "ap-scenes", "정책 서킷 브레이커는 워커 복제본 단위(한계 ": "ap-limits"}
REF = re.compile(r"(?:부록\s*)?(A?\d+(?:–A?\d+)?)(?![\d%.,])")


def pages(slides: list) -> dict[str, str]:
    main, appendix = split(slides)
    return {s["id"]: str(i) for i, s in enumerate(main, 1)} | {s["id"]: f"A{i}" for i, s in enumerate(appendix, 1)}


def expect(tokens: list, pg: dict) -> list[str]:
    return [f"{pg[t[0]]}–{pg[t[1]]}" if isinstance(t, tuple) else pg[t] for t in tokens]


def refs(cell: str) -> list[str]:
    return [m.group(1) for seg in cell.split("·") if (m := REF.match(seg.strip()))]


def test_table_page_refs():
    slides = load()["slides"]
    pg, by_id = pages(slides), {s["id"]: s for s in slides}
    rows = {(sid, r[0]): r for sid in {k[0] for k in TABLE_REFS}
            for p in parts(by_id[sid]["body"]) if p["type"] == "table" for r in p["rows"]}
    found = {k: refs(rows[k[:2]][k[2]]) for k in TABLE_REFS}
    assert found == {k: expect(v, pg) for k, v in TABLE_REFS.items()}


def test_closing_points_to_rubric_appendix():
    slides = load()["slides"]
    closing = {s["id"]: s for s in slides}["closing"]
    assert closing["ref"].endswith(f"부록 {pages(slides)['ap-rubric']}")


def test_appendix_inline_refs():
    slides = load()["slides"]
    pg, by_id = pages(slides), {s["id"]: s for s in slides}
    assert f"대응표는 {pg['ap-rubric']}" in by_id["ap-divider"]["subtitle"]
    text = "\n".join(t for s in slides for t in surface(s))
    assert [p for p, sid in INLINE_REFS.items() if not re.search(re.escape(p + pg[sid]) + r"(?!\d)", text)] == []


def test_deck_builds_at_12pt(tmp_path):
    from pitchdeck import build
    assert build(SPEC, out_dir=tmp_path).slides == 68


def test_cover_first_card_is_data():
    cover = {s["id"]: s for s in load()["slides"]}["cover"]
    assert cover["cards"][0]["value"] == "4종 데이터"
    assert cover["cards"][0]["label"] == "은행·세무 + 동의 마켓·PG"


def test_architecture_is_full_width_image():
    arch = {s["id"]: s for s in load()["slides"]}["architecture"]
    assert isinstance(arch["body"], list) and [p["type"] for p in arch["body"]] == ["image"]
    assert "value" not in arch


def test_readme_pitch_row_matches_build():
    spec = load()
    slides = spec["slides"]
    main = [s for s in slides if not s.get("optional")]
    readme = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
    row = next((line for line in readme if "capstone-pitch.pptx" in line), "")
    assert row, "README에 피치 장표 행이 없음"
    assert f"총 {len(slides)}장" in row
    assert f"본편 {len(main)}장" in row
    assert f"부록 {len(slides) - len(main)}장" in row
    assert mmss(timing(spec)["main"]) in row
    assert "capstone-pitch.en.pptx" in row and "capstone-pitch.en.script.md" in row
    en = yaml.safe_load((DECK / "capstone-pitch.en.yaml").read_text(encoding="utf-8"))
    assert f"영문 본편 예상 {mmss(timing(en)['main'], 'en')}" in row


EN_SPEC = DECK / "capstone-pitch.en.yaml"
# 영문본에서도 같아야 하는 값. h는 영문 글 길이에 맞춰 장 안에서 조정할 수 있다.
STRUCTURE = {"id", "kind", "act", "optional", "type", "style", "role", "widths", "cols", "valign", "file",
             "duration", "icon", "url", "status", "timeline"}


def skeleton(obj):
    if isinstance(obj, dict):
        return {k: v if k in STRUCTURE else skeleton(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [skeleton(v) for v in obj]
    return type(obj).__name__


def test_english_deck_mirrors_korean_structure():
    ko, en = load(), yaml.safe_load(EN_SPEC.read_text(encoding="utf-8"))
    assert {k: en["deck"][k] for k in ("lang", "output", "footer", "duration_min", "assets")} == {
        "lang": "en", "output": "capstone-pitch.en.pptx", "footer": ko["deck"]["footer"], "duration_min": 60,
        "assets": ko["deck"]["assets"]}
    diff = [k["id"] for k, e in zip(ko["slides"], en["slides"]) if skeleton(k) != skeleton(e)]
    assert [s["id"] for s in en["slides"]] == [s["id"] for s in ko["slides"]] and diff == []
    assert re.findall(r"[가-힣]+", EN_SPEC.read_text(encoding="utf-8")) == []


def test_english_deck_main_time_matches_korean():
    en = yaml.safe_load(EN_SPEC.read_text(encoding="utf-8"))
    assert 57 * 60 <= timing(en)["main"] <= 60 * 60

def test_adr_count_and_table_match_repo():
    adrs = sorted(int(m.group(1)) for p in (ROOT / "docs" / "adr").glob("ADR-*.md")
                  if (m := re.match(r"ADR-(\d{3})", p.name)))
    ko, en = load(), yaml.safe_load(EN_SPEC.read_text(encoding="utf-8"))
    for spec, pattern in ((ko, r"ADR (\d+)건"), (en, r"(\d+) ADRs")):
        by_id = {s["id"]: s for s in spec["slides"]}
        for sid in ("tech-choices", "ap-dev-process"):
            text = " ".join([*surface(by_id[sid]), notes_body(by_id[sid])])
            assert set(re.findall(pattern, text)) == {str(len(adrs))}, sid
        table = next(p for p in by_id["ap-dev-process"]["body"] if p["type"] == "row")["parts"][0]["rows"][1:]
        listed = {int(n) for row in table for n in re.findall(r"\d{3}", " ".join(row))}
        assert listed == set(adrs)
