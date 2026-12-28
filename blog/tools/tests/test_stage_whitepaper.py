from pathlib import Path

import yaml

from blog.tools.check_site import check_site
from blog.tools.stage_whitepaper import REPO_BLOB, rewrite_links, stage

KO = """# 에이전트를 대출 결정 경로에 넣을 때

English: [thought-leadership.en.md](thought-leadership.en.md)

근거는 [ADR-005](adr/ADR-005-classification-model.md#usd-경로-복원2026-11-30)와
[평가](../eval/reports/job-eval-xv9ktac/report.md), [외부](https://learn.microsoft.com/x), [위](#원칙-1).
"""

EN = "# Putting Agents on the Lending Decision Path\n\n한국어: [thought-leadership.md](thought-leadership.md)\n"


def test_rewrite_links_points_repo_files_to_github_and_pairs_to_pages():
    out = rewrite_links(KO, lang="ko")
    assert "[thought-leadership.en.md](../../en/white-paper/)" in out
    assert f"]({REPO_BLOB}docs/adr/ADR-005-classification-model.md#usd-경로-복원2026-11-30)" in out
    assert f"]({REPO_BLOB}eval/reports/job-eval-xv9ktac/report.md)" in out
    assert "](https://learn.microsoft.com/x)" in out and "](#원칙-1)" in out


def test_stage_writes_both_pages_with_front_matter_and_raw_body(tmp_path):
    docs, blog = tmp_path / "docs", tmp_path / "blog"
    docs.mkdir()
    (docs / "thought-leadership.md").write_text(KO + "{{ not liquid }}\n", encoding="utf-8")
    (docs / "thought-leadership.en.md").write_text(EN, encoding="utf-8")

    written = stage(docs, blog)

    assert sorted(p.relative_to(blog).as_posix() for p in written) == ["en/white-paper.md", "ko/white-paper.md"]
    text = (blog / "ko" / "white-paper.md").read_text(encoding="utf-8")
    front = yaml.safe_load(text.split("---\n")[1])
    assert front == {"layout": "page", "title": "에이전트를 대출 결정 경로에 넣을 때",
                     "lang": "ko", "permalink": "/ko/white-paper/"}
    body = text.split("---\n", 2)[2]
    assert "# 에이전트를" not in body
    assert f"]({REPO_BLOB}docs/thought-leadership.md)" in body
    assert body.index("{% raw %}") < body.index("{{ not liquid }}") < body.index("{% endraw %}")


def test_stage_marks_pages_with_mermaid_blocks(tmp_path):
    docs, blog = tmp_path / "docs", tmp_path / "blog"
    docs.mkdir()
    (docs / "thought-leadership.md").write_text(KO + "\n```mermaid\nflowchart LR\n  A --> B\n```\n", encoding="utf-8")
    (docs / "thought-leadership.en.md").write_text(EN, encoding="utf-8")
    stage(docs, blog)
    front = {lang: yaml.safe_load((blog / lang / "white-paper.md").read_text(encoding="utf-8").split("---\n")[1])
             for lang in ("ko", "en")}
    assert front["ko"]["mermaid"] is True
    assert "mermaid" not in front["en"]


def test_staged_pages_do_not_disturb_site_checks(tmp_path):
    docs, blog = tmp_path / "docs", tmp_path / "blog"
    docs.mkdir()
    (blog / "_data").mkdir(parents=True)
    (blog / "_data" / "episodes.yml").write_text("[]\n", encoding="utf-8")
    (blog / "_data" / "parts.yml").write_text("[]\n", encoding="utf-8")
    (docs / "thought-leadership.md").write_text(KO, encoding="utf-8")
    (docs / "thought-leadership.en.md").write_text(EN, encoding="utf-8")
    stage(docs, blog)
    assert check_site(Path(blog)) == []
