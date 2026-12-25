"""규정 해설 원문(`manuals/<rules_version>.md`)의 로더와 파서. 해설은 판정에 쓰지 않는다."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from policy.rules import UsdRuleSet

MANUALS_DIR = Path(__file__).parent / "manuals"
SECTIONS: tuple[tuple[str, str], ...] = (
    ("purpose", "Purpose"), ("verify", "What to verify"), ("false_signals", "Common false signals"))

_CODE_RE = re.compile(r"[RS]\d{3}")
_CODE_TOKEN_RE = re.compile(rf"\b{_CODE_RE.pattern}\b")


class ManualError(ValueError):
    """해설 원문의 형식이 틀렸다."""


@dataclass(frozen=True)
class ManualPassage:
    rules_version: str
    code: str
    section: str
    title: str
    content: str

    @property
    def id(self) -> str:
        return f"{self.rules_version}-{self.code}-{self.section}"

    @property
    def path(self) -> str:
        return f"manual.{self.code}.{self.section}"

    @property
    def heading(self) -> str:
        return dict(SECTIONS)[self.section]


def parse_manual(version: str, raw: bytes) -> tuple[ManualPassage, ...]:
    """`## <code> — <title>` 절을 파일 순서대로 하위 절 단위 단락으로 나눈다. 첫 `## ` 전의 내용은 버린다."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ManualError(f"{version}: manual is not valid UTF-8") from error
    passages: list[ManualPassage] = []
    seen: set[str] = set()
    for block in re.split(r"(?m)^## ", text)[1:]:
        head, _, body = block.partition("\n")
        code, separator, title = head.strip().partition(" \u2014 ")
        title = title.strip()
        if not separator or not title or not _CODE_RE.fullmatch(code):
            raise ManualError(f"{version}: invalid section heading: {head.strip()!r}")
        if code in seen:
            raise ManualError(f"{version}: duplicate code {code}")
        seen.add(code)
        lead, *parts = re.split(r"(?m)^### ", body)
        subsections = [part.partition("\n") for part in parts]
        if lead.strip() or [label.strip() for label, _, _ in subsections] != [label for _, label in SECTIONS]:
            raise ManualError(f"{version}: {code} must have exactly the subsections {[s for _, s in SECTIONS]}")
        for (section, _), (_, _, content) in zip(SECTIONS, subsections):
            # 형식이 틀린 제목이 앞 본문에 섞여 색인되지 않게 한다.
            if re.search(r"(?m)^#", content):
                raise ManualError(f"{version}: {code} {section} has an unexpected heading")
            content = content.strip()
            if not content:
                raise ManualError(f"{version}: {code} {section} is empty")
            # 임계값은 판정 근거가 제공하므로, 해설이 YAML과 어긋나지 않게 코드 이름 밖의 숫자를 막는다.
            if any(re.search(r"\d", _CODE_TOKEN_RE.sub("", text)) for text in (title, content)):
                raise ManualError(f"{version}: {code} {section} contains digits")
            passages.append(ManualPassage(version, code, section, title, content))
    return tuple(passages)


def rule_codes(rules: UsdRuleSet) -> tuple[str, ...]:
    return tuple(rule.code for rule in (*rules.knockouts, *rules.refers, *rules.substitutions))


def manual_published(manuals_dir: Path = MANUALS_DIR) -> dict[str, dict]:
    """게시 기록(`published.json`): 버전 → 개정 번호와 원문 바이트의 sha256."""
    return json.loads((manuals_dir / "published.json").read_text(encoding="utf-8"))


def read_manual(version: str, manuals_dir: Path = MANUALS_DIR) -> bytes:
    return (manuals_dir / f"{version}.md").read_bytes()


def manual_blob_name(version: str, revision: int) -> str:
    return f"manual-{version}-r{revision}.md"


def manual_manifest_name(version: str, revision: int) -> str:
    return f"manual-{version}-r{revision}.manifest.json"


def passage_sha256(title: str, content: str) -> str:
    return hashlib.sha256(f"{title}\n{content}".encode()).hexdigest()


def manual_manifest(version: str, manuals_dir: Path = MANUALS_DIR) -> bytes:
    """WORM에 남겨 콘솔이 검색 결과를 대조하는 단락별 해시. 같은 원문이면 같은 바이트다."""
    record = manual_published(manuals_dir)[version]
    passages = parse_manual(version, read_manual(version, manuals_dir))
    return json.dumps({"version": version, "revision": record["revision"], "sha256": record["sha256"],
                       "passages": {p.id: passage_sha256(p.title, p.content) for p in passages}},
                      sort_keys=True, separators=(",", ":")).encode("utf-8")
