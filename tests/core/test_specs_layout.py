"""Every spec folder is complete, and every spec number the repository cites leads somewhere.

By 2026-12-27 half of the features after 014 had a `spec.md` and little else, and grouping the small ones moved numbers that about a thousand
comments, tests and documents cite (`specs/016`). The index in `specs/README.md` is what keeps those citations true, so it is checked here.
"""
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SPECS = REPO / "specs"
PARTS = ("spec.md", "plan.md", "research.md", "data-model.md", "quickstart.md", "tasks.md", "checklists/requirements.md")
FOLDERS = sorted(p for p in SPECS.iterdir() if p.is_dir())
# The first holds a fixture path; the others are Spec Kit's own example text.
NOT_CITATIONS = ("tests/scripts/tools/test_ci_gate.py", ".claude/skills/", ".specify/")
CITATION = re.compile(r"(?<![\w/-])(?:\.\./)*specs/(\d{3})(-[a-z][a-z0-9-]*)?")
INDEX_ROW = re.compile(r"^\| (\d{3}) \|.*\]\(([^)]+)\)", re.MULTILINE)
LINK = re.compile(r"\]\(([^)\s]+)\)")


def _is_pointer(folder: Path) -> bool:
    """A package's own spec (billing, connections) leaves one README here, so its number stays taken."""
    return [p.name for p in folder.iterdir()] == ["README.md"]


def _index() -> dict[str, str]:
    return dict(INDEX_ROW.findall((SPECS / "README.md").read_text(encoding="utf-8")))


def _missing(folder: Path) -> list[str]:
    missing = [part for part in PARTS if not (folder / part).is_file()]
    return missing if any(folder.glob("contracts/*")) else [*missing, "contracts/"]


def _tracked_text() -> list[tuple[str, str]]:
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, text=True, encoding="utf-8", check=True).stdout.split("\0")
    out = []
    for name in listed:
        path = REPO / name
        if not name or name.startswith(NOT_CITATIONS) or name.startswith("packages/") or not path.is_file():
            continue  # a package cites its own specs/ folder
        try:
            out.append((name, path.read_text(encoding="utf-8")))
        except UnicodeDecodeError:
            continue
    return out


@pytest.mark.parametrize("folder", [f for f in FOLDERS if not _is_pointer(f)], ids=lambda f: f.name)
def test_a_spec_folder_has_every_part(folder: Path) -> None:
    assert _missing(folder) == []


def test_a_folder_without_its_plan_is_reported(tmp_path: Path) -> None:
    (tmp_path / "spec.md").write_text("x", encoding="utf-8")
    assert "plan.md" in _missing(tmp_path) and "contracts/" in _missing(tmp_path)


def test_the_index_lists_every_number_once_and_its_targets_exist() -> None:
    numbers = [number for number, _ in INDEX_ROW.findall((SPECS / "README.md").read_text(encoding="utf-8"))]
    assert numbers == [f"{n:03d}" for n in range(1, int(FOLDERS[-1].name[:3]) + 1)]
    assert [target for target in _index().values() if not (SPECS / target).is_file()] == []
    assert {f.name for f in FOLDERS} == {target.split("/")[0] for target in _index().values()}


def _dangling(texts: list[tuple[str, str]]) -> list[str]:
    known, folders, dangling = _index(), {f.name for f in FOLDERS}, set()
    for name, text in texts:
        for number, rest in CITATION.findall(text):
            if number not in known or (rest and number + rest.rstrip("-") not in folders):
                dangling.add(f"{name}: {number}{rest}")
    return sorted(dangling)


def test_every_cited_spec_is_a_folder_or_in_the_index() -> None:
    assert _dangling(_tracked_text()) == []


def test_a_citation_of_a_folder_that_moved_is_reported() -> None:
    at = "specs/"
    assert _dangling([("a.md", f"{at}016, {at}015-016 and {at}017-mcp-gateway/spec.md")]) == []
    assert _dangling([("a.md", f"{at}016-decide-api/spec.md and {at}999")]) == ["a.md: 016-decide-api", "a.md: 999"]


def test_every_relative_link_in_a_spec_resolves() -> None:
    broken = []
    for doc in SPECS.rglob("*.md"):
        for target in LINK.findall(doc.read_text(encoding="utf-8")):
            path = target.split("#")[0]
            if path and "://" not in path and not path.startswith("mailto:") and not (doc.parent / path).exists():
                broken.append(f"{doc.relative_to(REPO)}: {target}")
    assert broken == []
