"""Supply-chain guards: pinned CI actions, pinned base images, update/scan coverage."""

import re
from pathlib import Path

import yaml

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


def unpinned_actions(workflows_dir: Path) -> list[str]:
    bad = []
    workflows = [*workflows_dir.glob("*.yml"), *workflows_dir.glob("*.yaml")]
    for wf in sorted(workflows):
        for n, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
            m = _USES.match(line)
            if not m or m["ref"].startswith("./"):
                continue
            if not _SHA_REF.match(m["ref"]) or "# v" not in m["rest"]:
                bad.append(f"{wf.name}:{n}: {m['ref']}")
    return bad


def test_workflow_actions_pinned_to_sha():
    bad = unpinned_actions(ROOT / ".github" / "workflows")
    assert not bad, "actions must be pinned to a commit SHA with '# vX.Y.Z':\n" + "\n".join(bad)


def test_unpinned_actions_checks_yaml_extension_too(tmp_path):
    (tmp_path / "extra.yaml").write_text("steps:\n  - uses: some/action@v1\n", encoding="utf-8")
    assert unpinned_actions(tmp_path) == ["extra.yaml:2: some/action@v1"]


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


def _dependabot_dirs() -> dict[str, set[str]]:
    config = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    dirs: dict[str, set[str]] = {}
    for update in config["updates"]:
        listed = update.get("directories") or [update.get("directory")]
        dirs.setdefault(update["package-ecosystem"], set()).update(listed)
    return dirs


def test_dependabot_covers_all_manifests():
    dirs = _dependabot_dirs()
    docker = {"/" + df.parent.relative_to(ROOT).as_posix() for df in dockerfiles()}
    assert {"/", "/src/orchestrator"} <= dirs.get("pip", set())
    assert docker <= dirs.get("docker", set()), docker - dirs.get("docker", set())
    assert {"/"} <= dirs.get("github-actions", set())


def test_image_scan_matrix_covers_all_dockerfiles():
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "images.yml").read_text(encoding="utf-8"))
    matrix = set(workflow["jobs"]["scan"]["strategy"]["matrix"]["dockerfile"])
    assert matrix == {df.relative_to(ROOT).as_posix() for df in dockerfiles()}
