"""블로그 글의 앞머리·영한 짝·episodes.yml·parts.yml·교훈 제목·본문 링크·Liquid 노출을 검사한다.

사용: python -m blog.tools.check_site blog
문제가 있으면 한 줄에 하나씩 출력하고 종료 코드 1을 돌려준다.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

LANGS = ("en", "ko")
REQUIRED_KEYS = ("layout", "title", "date", "lang", "ref", "days", "permalink", "summary")
EPISODE_KEYS = ("ref", "days", "title_en", "title_ko")
PART_KEYS = ("title_en", "title_ko", "intro_en", "intro_ko")
TAKEAWAY = {"en": "## Takeaway", "ko": "## 오늘의 교훈"}

_FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_REF = re.compile(r"day-\d{2}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \+0900")
_FILE = re.compile(r"(\d{4}-\d{2}-\d{2})-.+\.(?:md|markdown)")
_RAW = re.compile(r"\{%-?\s*raw\s*-?%\}.*?\{%-?\s*endraw\s*-?%\}", re.DOTALL)
_LIQUID = re.compile(r"\{\{|\{%")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_CANONICAL_LINK = re.compile(r"\.\./(day-\d+)/")
_INLINE_LINK = re.compile(r"\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)")
_REFERENCE_LINK = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(<[^>]*>|\S+)", re.MULTILINE)
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:", re.IGNORECASE)
# A link points at an episode when its last path segment is day-NN.
_EPISODE_TARGET = re.compile(r"(?:^|/)day-\d+/?(?:[#?].*)?\Z")


def _episode_link_targets(body: str) -> list[str]:
    found = _INLINE_LINK.findall(body) + _REFERENCE_LINK.findall(body)
    targets = (t[1:-1] if t.startswith("<") else t for t in found)
    return list(dict.fromkeys(
        t for t in targets
        if not _SCHEME.match(t) and _EPISODE_TARGET.search(t)
    ))


def _split_front_matter(text: str) -> tuple[dict | None, str]:
    m = _FRONT.match(text)
    if not m:
        return None, text
    data = yaml.safe_load(m.group(1))
    return (data if isinstance(data, dict) else None), text[m.end():]


def _count_heading(body: str, heading: str) -> int:
    count, fence = 0, None
    for line in body.splitlines():
        fm = _FENCE.match(line)
        if fm:
            if fence is None:
                fence = fm.group(1)
            elif fm.group(1) == fence:
                fence = None
            continue
        if fence is None and line.rstrip() == heading:
            count += 1
    return count


def _check_post(path: Path, rel: str, problems: list[str], known_refs: set[str]) -> dict | None:
    text = path.read_text(encoding="utf-8-sig")
    try:
        front, body = _split_front_matter(text)
    except yaml.YAMLError as exc:
        problems.append(f"{rel}: front matter is not valid YAML ({exc.__class__.__name__})")
        return None
    if front is None:
        problems.append(f"{rel}: missing front matter")
        return None

    missing = [k for k in REQUIRED_KEYS if front.get(k) in (None, "")]
    for key in missing:
        problems.append(f"{rel}: missing front matter key '{key}'")

    lang, ref = front.get("lang"), front.get("ref")
    if front.get("layout") not in (None, "post"):
        problems.append(f"{rel}: layout must be 'post'")
    if lang is not None and lang not in LANGS:
        problems.append(f"{rel}: lang must be one of {', '.join(LANGS)} (got {lang!r})")
        lang = None
    if lang is not None and path.parent.name != lang:
        problems.append(f"{rel}: lang '{lang}' does not match folder '_posts/{path.parent.name}'")
    if ref is not None and not _REF.fullmatch(str(ref)):
        problems.append(f"{rel}: ref must look like day-NN (got {ref!r})")
    if front.get("date") is not None and not _DATE.fullmatch(str(front["date"])):
        problems.append(f"{rel}: date must be 'YYYY-MM-DD HH:MM:SS +0900'")
    file_m = _FILE.fullmatch(path.name)
    if not file_m:
        problems.append(f"{rel}: file name must be YYYY-MM-DD-<slug>.md")
    elif front.get("date") is not None and not str(front["date"]).startswith(file_m.group(1)):
        problems.append(f"{rel}: date does not match file name date {file_m.group(1)}")
    if lang and ref is not None:
        expected = f"/{lang}/{ref}/"
        if front.get("permalink") != expected:
            problems.append(f"{rel}: permalink must be '{expected}' (got {front.get('permalink')!r})")

    if lang:
        n = _count_heading(body, TAKEAWAY[lang])
        if n != 1:
            problems.append(f"{rel}: heading '{TAKEAWAY[lang]}' must appear exactly once (found {n})")

    stripped = _RAW.sub("", body)
    for target in _episode_link_targets(body):
        m = _CANONICAL_LINK.fullmatch(target)
        if not m:
            problems.append(f"{rel}: episode link must be ../day-NN/ (got {target})")
        elif m.group(1) not in known_refs:
            problems.append(f"{rel}: link to unknown ref {m.group(1)}")
    for line in stripped.splitlines():
        if _LIQUID.search(line):
            problems.append(f"{rel}: liquid tag outside {{% raw %}} block: {line.strip()[:60]}")
            break

    if not lang or ref is None:
        return None
    return {"lang": lang, "ref": str(ref), "name": path.name, "rel": rel}


def _load_parts(root: Path, problems: list[str]) -> dict[int, dict] | None:
    path = root / "_data" / "parts.yml"
    if not path.is_file():
        problems.append("_data/parts.yml: missing")
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except yaml.YAMLError as exc:
        problems.append(f"_data/parts.yml: not valid YAML ({exc.__class__.__name__})")
        return None
    if data is None:
        data = []
    if not isinstance(data, list):
        problems.append("_data/parts.yml: must be a list")
        return None
    parts: dict[int, dict] = {}
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            problems.append(f"_data/parts.yml: entry {i} must be a mapping")
            continue
        pid = item.get("id")
        if not isinstance(pid, int) or isinstance(pid, bool):
            problems.append(f"_data/parts.yml: entry {i} id must be an integer")
            continue
        if pid < 1:
            problems.append(f"_data/parts.yml: entry {i} id must be 1 or greater")
            continue
        if parts and pid < max(parts):
            problems.append(f"_data/parts.yml: part {pid} comes after part {max(parts)}")
        if pid in parts:
            problems.append(f"_data/parts.yml: duplicate part {pid}")
            continue
        for key in PART_KEYS:
            if not isinstance(item.get(key), str) or not item[key].strip():
                problems.append(f"_data/parts.yml: part {pid} missing {key}")
        parts[pid] = item
    return parts


def _load_episodes(root: Path, problems: list[str], parts: dict[int, dict] | None) -> list[str]:
    path = root / "_data" / "episodes.yml"
    if not path.is_file():
        problems.append("_data/episodes.yml: file not found")
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except yaml.YAMLError as exc:
        problems.append(f"_data/episodes.yml: not valid YAML ({exc.__class__.__name__})")
        return []
    if data is None:
        data = []
    if not isinstance(data, list):
        problems.append("_data/episodes.yml: must be a list")
        return []
    refs: list[str] = []
    part_order: list = []
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            problems.append(f"_data/episodes.yml: entry {i} must be a mapping")
            continue
        for key in EPISODE_KEYS:
            if item.get(key) in (None, ""):
                problems.append(f"_data/episodes.yml: entry {i} missing '{key}'")
        if item.get("ref") is not None:
            ref = str(item["ref"])
            if ref in refs:
                problems.append(f"_data/episodes.yml: duplicate ref {ref}")
            refs.append(ref)
            label = ref
        else:
            label = f"entry {i}"
        part = item.get("part")
        if part in (None, ""):
            problems.append(f"{label}: missing part")
        elif not isinstance(part, int) or isinstance(part, bool):
            problems.append(f"{label}: part must be an integer")
        else:
            part_order.append(part)
            # parts is None only when parts.yml itself failed, which is already reported
            if parts is not None and part not in parts:
                problems.append(f"{label}: unknown part {part}")

    previous, finished = None, set()
    for part in part_order:
        if part != previous:
            if part in finished:
                msg = f"part {part} is not contiguous in episodes.yml"
                if msg not in problems:
                    problems.append(msg)
            elif previous is not None and part < previous:
                problems.append(f"part {part} comes after part {previous} in episodes.yml")
            finished.add(previous)
            previous = part
    return refs


def check_site(root: Path) -> list[str]:
    root = Path(root)
    problems: list[str] = []
    parts = _load_parts(root, problems)
    episode_refs = _load_episodes(root, problems, parts)
    known_refs = set(episode_refs)

    posts: dict[str, dict[str, dict]] = {}
    posts_dir = root / "_posts"
    files = sorted(p for p in posts_dir.rglob("*") if p.is_file() and p.suffix in (".md", ".markdown")) \
        if posts_dir.is_dir() else []
    for path in files:
        rel = path.relative_to(root).as_posix()
        info = _check_post(path, rel, problems, known_refs)
        if info is None:
            continue
        by_lang = posts.setdefault(info["ref"], {})
        if info["lang"] in by_lang:
            problems.append(f"{rel}: duplicate {info['lang']} post for {info['ref']} "
                            f"(also {by_lang[info['lang']]['rel']})")
            continue
        by_lang[info["lang"]] = info

    for ref in sorted(set(episode_refs) | set(posts)):
        by_lang = posts.get(ref, {})
        for lang in LANGS:
            if lang not in by_lang:
                problems.append(f"{ref}: missing {lang} post")
        if ref not in episode_refs:
            problems.append(f"{ref}: post ref not listed in _data/episodes.yml")
        names = {info["name"] for info in by_lang.values()}
        if len(names) > 1:
            problems.append(f"{ref}: en and ko posts must share the same file name (date and slug)")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="블로그 글 구조 검사")
    parser.add_argument("root", nargs="?", default="blog", help="검사할 폴더 (기본: blog)")
    args = parser.parse_args(argv)

    root = Path(args.root)
    if not root.is_dir():
        print(f"검사할 폴더가 없습니다: {root}", file=sys.stderr)
        return 2
    problems = check_site(root)
    for problem in problems:
        print(problem)
    if problems:
        print(f"구조 문제 {len(problems)}건", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
