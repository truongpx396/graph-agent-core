"""The Paperclip adapter is a separate program (specs/027): the boundary in both directions.

It is TypeScript that Paperclip loads into its own server, and it reaches this runtime over HTTP through the front door only. Held here, not by
convention: its code reads nothing outside its own directory and needs nothing installed, and the Python app does not reach into it. (Its TESTS
replay the recorded exchanges in tests/contract/recordings, which is the one declared coupling.)
"""
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "integrations" / "paperclip"
SOURCES = sorted((ADAPTER / "src").rglob("*.ts"))
IMPORT = re.compile(r'^(import(?:\s+type)?)\b[^;]*?\bfrom\s+"([^"]+)"|\bimport\(\s*"([^"]+)"\s*\)', re.MULTILINE)


def test_the_adapter_has_code_for_this_test_to_be_about():
    assert len(SOURCES) >= 5 and (ADAPTER / "package-lock.json").exists()


def test_the_adapter_imports_only_itself_node_and_paperclips_types():
    for path in SOURCES:
        for keyword, named, dynamic in IMPORT.findall(path.read_text(encoding="utf-8")):
            module = named or dynamic
            if module.startswith(("./", "node:")):
                continue
            assert module == "@paperclipai/adapter-utils" and keyword == "import type", (
                f"{path.relative_to(REPO)} imports {module!r}: only its own files, Node's modules and (as types) Paperclip's"
            )


def test_the_adapter_needs_nothing_installed_to_run():
    """Paperclip loads it from a built directory; a runtime dependency would be code in Paperclip's server that nobody here reviewed."""
    manifest = json.loads((ADAPTER / "package.json").read_text(encoding="utf-8"))
    assert not {"dependencies", "peerDependencies", "optionalDependencies", "bundledDependencies"} & set(manifest)


def test_the_adapters_runtime_code_names_no_path_of_this_repository():
    for path in SOURCES:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.lstrip().startswith(("//", "*", "/*")):
                assert "../" not in line and "tests/contract" not in line, f"{path.relative_to(REPO)}: {line.strip()!r}"


def test_the_python_app_and_packages_do_not_reach_into_the_adapter():
    offenders = [
        path.relative_to(REPO).as_posix()
        for root in (REPO / "app", REPO / "packages")
        for path in root.rglob("*")
        if path.suffix in {".py", ".sql", ".toml"} and "integrations/paperclip" in path.read_text(errors="ignore", encoding="utf-8")
    ]
    assert not offenders, f"{offenders}: the app knows a platform only as a registration at the front door"


def test_the_app_image_does_not_carry_the_adapter():
    assert "integrations/" in (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines()


def test_no_private_key_material_is_committed_for_the_adapter():
    pem = re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----")
    for path in ADAPTER.rglob("*"):
        if path.is_file() and not {"node_modules", "dist"} & set(path.relative_to(ADAPTER).parts):
            assert not pem.search(path.read_text(errors="ignore", encoding="utf-8")), f"{path.relative_to(REPO)} contains a private key"
