"""docs/의 사고 리더십 백서(국문·영문)를 블로그 페이지로 복사한다.

사용: python -m blog.tools.stage_whitepaper [docs] [blog]
원본은 docs/에 하나만 두고, Pages 빌드 직전에 blog/<lang>/white-paper.md를 만든다(커밋하지 않는다).
저장소 안 상대 링크는 GitHub 파일 주소로, 국문·영문 짝 링크는 서로의 페이지로 바꾼다.
"""
from __future__ import annotations

import argparse
import posixpath
import re
import sys
from pathlib import Path

REPO_BLOB = "https://github.com/freeman9844/ms-ama-04/blob/main/"
SOURCES = {"ko": "thought-leadership.md", "en": "thought-leadership.en.md"}
PAIR = {name: f"../../{lang}/white-paper/" for lang, name in SOURCES.items()}

_LINK = re.compile(r"\]\(([^)\s]+)\)")
_TITLE = re.compile(r"\A#\s+(.+?)\s*\n")


def rewrite_links(text: str, lang: str) -> str:
    def fix(m: re.Match) -> str:
        target = m.group(1)
        if re.match(r"[a-z]+:|#", target):
            return m.group(0)
        path, _, anchor = target.partition("#")
        if path in PAIR:
            return f"]({PAIR[path]}{'#' + anchor if anchor else ''})"
        return f"]({REPO_BLOB}{posixpath.normpath('docs/' + path)}{'#' + anchor if anchor else ''})"

    return _LINK.sub(fix, text)


def _page(source: Path, lang: str) -> str:
    text = source.read_text(encoding="utf-8-sig")
    m = _TITLE.match(text)
    if not m:
        raise ValueError(f"{source}: 첫 줄에 '# 제목'이 없습니다")
    title, body = m.group(1), text[m.end():]
    origin = "원본" if lang == "ko" else "Source"
    mermaid = "mermaid: true\n" if "```mermaid" in body else ""
    front = (f'---\nlayout: page\ntitle: "{title}"\nlang: {lang}\npermalink: /{lang}/white-paper/\n{mermaid}---\n')
    note = f"{origin}: [docs/{SOURCES[lang]}]({REPO_BLOB}docs/{SOURCES[lang]})\n\n"
    return front + "{% raw %}\n" + note + rewrite_links(body, lang).strip() + "\n{% endraw %}\n"


def stage(docs: Path, blog: Path) -> list[Path]:
    written = []
    for lang, name in SOURCES.items():
        out = Path(blog) / lang / "white-paper.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_page(Path(docs) / name, lang), encoding="utf-8", newline="\n")
        written.append(out)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="백서를 블로그 페이지로 복사")
    parser.add_argument("docs", nargs="?", default="docs")
    parser.add_argument("blog", nargs="?", default="blog")
    args = parser.parse_args(argv)
    for path in stage(Path(args.docs), Path(args.blog)):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
