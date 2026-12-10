"""Supply-chain guards: pinned CI actions, pinned base images, update/scan coverage."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SKIP_DIRS = {".venv", ".worktrees", "node_modules", ".git", ".superpowers"}
_USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(?P<ref>\S+)(?P<rest>.*)$")
_SHA_REF = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
_FROM = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(?P<image>\S+)", re.IGNORECASE)
_DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


def dockerfiles() -> list[Path]:
    found = []
    for path in ROOT.rglob("Dockerfile*"):
        rel = path.relative_to(ROOT)
        is_dockerfile = path.name == "Dockerfile" or path.name.startswith("Dockerfile.")
        if is_dockerfile and path.is_file() and not _SKIP_DIRS.intersection(rel.parts):
            found.append(path)
    return sorted(found)


def test_workflow_actions_pinned_to_sha():
    bad = []
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for n, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
            m = _USES.match(line)
            if not m or m["ref"].startswith("./"):
                continue
            if not _SHA_REF.match(m["ref"]) or "# v" not in m["rest"]:
                bad.append(f"{wf.name}:{n}: {m['ref']}")
    assert not bad, "actions must be pinned to a commit SHA with '# vX.Y.Z':\n" + "\n".join(bad)


def test_dockerfile_base_images_pinned_to_digest():
    files = dockerfiles()
    assert files, "no Dockerfiles found"
    bad = []
    for df in files:
        for n, line in enumerate(df.read_text(encoding="utf-8").splitlines(), 1):
            m = _FROM.match(line)
            if m and not _DIGEST.search(m["image"]):
                bad.append(f"{df.relative_to(ROOT).as_posix()}:{n}: {m['image']}")
    assert not bad, "base images must be pinned by digest:\n" + "\n".join(bad)
