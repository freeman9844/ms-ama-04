from pathlib import Path

import yaml

from blog.tools.check_site import check_site, main

EP1 = {"ref": "day-01", "days": "2026-10-29 – 2026-10-30", "title_en": "Day one", "title_ko": "첫날", "part": 1}
PART1 = {"id": 1, "title_en": "Start", "title_ko": "출발", "intro_en": "Intro.", "intro_ko": "소개."}

TAKEAWAY = {"en": "## Takeaway", "ko": "## 오늘의 교훈"}


def post(lang, ref, permalink=None, body="Some notes.", takeaway=True, date="2026-10-30", slug="first-day"):
    front = {
        "layout": "post",
        "title": f"{ref} {lang}",
        "date": f"{date} 09:00:00 +0900",
        "lang": lang,
        "ref": ref,
        "days": "2026-10-29 – 2026-10-30",
        "permalink": permalink if permalink is not None else f"/{lang}/{ref}/",
        "summary": "One line.",
    }
    text = "---\n" + yaml.safe_dump(front, allow_unicode=True, sort_keys=False) + "---\n\n" + body + "\n"
    if takeaway:
        text += f"\n{TAKEAWAY[lang]}\n\nLesson.\n"
    return lang, f"{date}-{slug}.md", text


def make_site(root, episodes, posts, parts=(PART1,)):
    root = Path(root)
    (root / "_data").mkdir(parents=True)
    (root / "_data" / "episodes.yml").write_text(
        yaml.safe_dump(episodes, allow_unicode=True), encoding="utf-8"
    )
    if parts is not None:
        (root / "_data" / "parts.yml").write_text(
            yaml.safe_dump(list(parts), allow_unicode=True), encoding="utf-8"
        )
    for lang, name, text in posts:
        folder = root / "_posts" / lang
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    return root


def test_valid_pair_passes(tmp_path):
    site = make_site(tmp_path, [EP1], [post("en", "day-01"), post("ko", "day-01")])
    assert check_site(site) == []


def test_empty_site_passes(tmp_path):
    assert check_site(make_site(tmp_path, [], [])) == []


def test_missing_ko_pair_is_reported(tmp_path):
    site = make_site(tmp_path, episodes=[EP1], posts=[post("en", "day-01")])
    assert any("day-01" in p and "ko" in p for p in check_site(site))


def test_permalink_must_match_lang_and_ref(tmp_path):
    site = make_site(tmp_path, episodes=[EP1],
                     posts=[post("en", "day-01", permalink="/day-01/"), post("ko", "day-01")])
    assert any("permalink" in p for p in check_site(site))


def test_liquid_outside_raw_is_reported(tmp_path):
    body_ok = "{% raw %}{{ name }}{% endraw %}"
    body_bad = "template {{ name }}"
    assert check_site(make_site(tmp_path / "a", [EP1], [post("en","day-01",body=body_ok), post("ko","day-01")])) == []
    assert any("liquid" in p for p in check_site(make_site(tmp_path / "b", [EP1], [post("en","day-01",body=body_bad), post("ko","day-01")])))


def test_takeaway_heading_required_once(tmp_path):
    site = make_site(tmp_path, [EP1], [post("en","day-01", takeaway=False), post("ko","day-01")])
    assert any("Takeaway" in p for p in check_site(site))
    twice = post("ko", "day-01", body="## 오늘의 교훈\n\nfirst")
    site2 = make_site(tmp_path / "b", [EP1], [post("en", "day-01"), twice])
    assert any("오늘의 교훈" in p for p in check_site(site2))


def test_missing_front_matter_key_and_bad_lang(tmp_path):
    lang, name, text = post("en", "day-01")
    text = text.replace("summary: One line.\n", "")
    site = make_site(tmp_path, [EP1], [(lang, name, text), post("ko", "day-01")])
    assert any("summary" in p for p in check_site(site))
    lang, name, text = post("ko", "day-01")
    site2 = make_site(tmp_path / "b", [EP1], [post("en", "day-01"), (lang, name, text.replace("lang: ko", "lang: jp"))])
    assert any("lang" in p for p in check_site(site2))


def test_episodes_and_posts_must_agree(tmp_path):
    no_posts = make_site(tmp_path / "a", [EP1], [])
    assert any("day-01" in p and "en" in p for p in check_site(no_posts))
    stray = make_site(tmp_path / "b", [], [post("en", "day-01"), post("ko", "day-01")])
    assert any("day-01" in p and "episodes.yml" in p for p in check_site(stray))


def test_pair_must_share_date_and_slug(tmp_path):
    site = make_site(tmp_path, [EP1], [post("en", "day-01"), post("ko", "day-01", slug="other")])
    assert any("day-01" in p and "file name" in p for p in check_site(site))


def test_episode_without_part_fails(tmp_path):
    ep = {k: v for k, v in EP1.items() if k != "part"}
    site = make_site(tmp_path, [ep], [post("en", "day-01"), post("ko", "day-01")])
    assert "day-01: missing part" in check_site(site)


def test_unknown_part_fails(tmp_path):
    site = make_site(tmp_path, [{**EP1, "part": 9}], [post("en", "day-01"), post("ko", "day-01")])
    assert "day-01: unknown part 9" in check_site(site)


def test_unknown_part_fails_with_empty_parts_file(tmp_path):
    site = make_site(tmp_path, [EP1], [post("en", "day-01"), post("ko", "day-01")], parts=[])
    assert "day-01: unknown part 1" in check_site(site)


def test_non_integer_part_fails(tmp_path):
    site = make_site(tmp_path, [{**EP1, "part": [1]}], [post("en", "day-01"), post("ko", "day-01")])
    assert "day-01: part must be an integer" in check_site(site)


def test_part_missing_text_fails(tmp_path):
    part = {k: v for k, v in PART1.items() if k != "intro_ko"}
    site = make_site(tmp_path, [EP1], [post("en", "day-01"), post("ko", "day-01")], parts=[part])
    assert "_data/parts.yml: part 1 missing intro_ko" in check_site(site)


def test_parts_must_be_contiguous(tmp_path):
    ep2 = {**EP1, "ref": "day-02", "part": 2}
    ep3 = {**EP1, "ref": "day-03", "part": 1}
    parts = [PART1, {**PART1, "id": 2}]
    posts = [post(lang, ref) for ref in ("day-01", "day-02", "day-03") for lang in ("en", "ko")]
    site = make_site(tmp_path, [EP1, ep2, ep3], posts, parts=parts)
    assert "part 1 is not contiguous in episodes.yml" in check_site(site)


def test_body_link_to_unknown_ref_fails(tmp_path):
    en = post("en", "day-01", body="See [x](../day-99/).")
    site = make_site(tmp_path, [EP1], [en, post("ko", "day-01")])
    assert "_posts/en/2026-10-30-first-day.md: link to unknown ref day-99" in check_site(site)


def test_body_link_to_known_ref_passes(tmp_path):
    en = post("en", "day-01", body="See [x](../day-01/).")
    site = make_site(tmp_path, [EP1], [en, post("ko", "day-01")])
    assert not any("link to unknown ref" in p for p in check_site(site))

def test_part_id_must_be_positive(tmp_path):
    site = make_site(tmp_path, [{**EP1, "part": 0}], [post("en", "day-01"), post("ko", "day-01")],
                     parts=[{**PART1, "id": 0}])
    assert "_data/parts.yml: entry 0 id must be 1 or greater" in check_site(site)


def test_parts_file_must_be_ascending(tmp_path):
    parts = [{**PART1, "id": 2}, PART1]
    site = make_site(tmp_path, [EP1], [post("en", "day-01"), post("ko", "day-01")], parts=parts)
    assert "_data/parts.yml: part 1 comes after part 2" in check_site(site)


def test_episode_parts_must_not_go_backwards(tmp_path):
    ep2 = {**EP1, "ref": "day-02", "part": 1}
    parts = [PART1, {**PART1, "id": 2}]
    posts = [post(lang, ref) for ref in ("day-01", "day-02") for lang in ("en", "ko")]
    site = make_site(tmp_path, [{**EP1, "part": 2}, ep2], posts, parts=parts)
    assert "part 1 comes after part 2 in episodes.yml" in check_site(site)


def test_non_canonical_episode_link_fails(tmp_path):
    body = "See [a](../day-01/#why), [b](../day-01), [c](/en/day-01/) and [d](https://example.com/day-01/)."
    site = make_site(tmp_path, [EP1], [post("en", "day-01", body=body), post("ko", "day-01")])
    problems = check_site(site)
    rel = "_posts/en/2026-10-30-first-day.md"
    for target in ("../day-01/#why", "../day-01", "/en/day-01/"):
        assert f"{rel}: episode link must be ../day-NN/ (got {target})" in problems
    assert not any("https://example.com" in p for p in problems)


def test_asset_and_lookalike_links_are_not_episode_links(tmp_path):
    body = "![d](../../assets/day-12/flow.png) and [n](../notes/today-12/)."
    site = make_site(tmp_path, [EP1], [post("en", "day-01", body=body), post("ko", "day-01")])
    assert check_site(site) == []


def test_titled_and_reference_links_are_checked(tmp_path):
    body = 'See [a](../day-98/ "t") and [b](/en/day-01/ "t").\n\n[c]: ../day-99/\n'
    site = make_site(tmp_path, [EP1], [post("en", "day-01", body=body), post("ko", "day-01")])
    problems = check_site(site)
    rel = "_posts/en/2026-10-30-first-day.md"
    assert f"{rel}: link to unknown ref day-98" in problems
    assert f"{rel}: link to unknown ref day-99" in problems
    assert f"{rel}: episode link must be ../day-NN/ (got /en/day-01/)" in problems



def test_missing_parts_file_fails(tmp_path):
    site = make_site(tmp_path, [EP1], [post("en", "day-01"), post("ko", "day-01")], parts=None)
    assert "_data/parts.yml: missing" in check_site(site)


def test_cli_exit_code(tmp_path):
    assert main([str(make_site(tmp_path / "a", [EP1], [post("en", "day-01"), post("ko", "day-01")]))]) == 0
    assert main([str(make_site(tmp_path / "b", [EP1], [post("en", "day-01")]))]) == 1
