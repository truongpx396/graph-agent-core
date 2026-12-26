"""The package depends on nothing it does not declare: the PACKAGE's half of the boundary, which knows nothing of the repository around it.

The rule is not "don't import the agent app" (true of one host only) but that every module under `src/connected_apps` imports only the
standard library, itself and what its own `pyproject.toml` declares. So it cannot depend on any host, and a new import of an undeclared
library fails here until it is declared on purpose. The agent app's tests/connections/test_connections_core_boundary.py holds the other side.

It walks EVERY import node, nested ones included (billing's provider adapters once imported the app's settings inside a constructor, which a
top-level scan misses), and the scanner has tests of its own, because a guard that cannot fail proves nothing. Method copied from
packages/billing/tests/test_boundary.py.
"""
import ast
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1]
SRC = PACKAGE / "src"
CORE = SRC / "connected_apps"

# The import names each declared distribution provides. A dependency added to pyproject.toml without an entry here fails the first test.
IMPORT_NAMES = {
    "psycopg": {"psycopg", "psycopg_pool"},
    "pydantic": {"pydantic"},
    "pydantic-settings": {"pydantic_settings"},
    "httpx": {"httpx"},
    "cryptography": {"cryptography"},
    "opentelemetry-api": {"opentelemetry"},
}

# Never, whatever pyproject.toml says: the hosts and the other package.
FORBIDDEN = {"app", "scripts", "credit_billing"}


def _declared() -> list[str]:
    project = tomllib.loads((PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return [re.split(r"[\[<>=!~ ;]", requirement)[0].lower() for requirement in project["dependencies"]]


def _package_of(path: Path) -> str:
    return ".".join(path.relative_to(SRC).with_suffix("").parts[:-1])


def _imported(source: str, package: str) -> list[tuple[int, str]]:
    """(line, absolute dotted name) for everything any import statement names, wherever it is; a relative import is resolved first."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                base = package.split(".")
                base = base[: len(base) - (node.level - 1)]
                module = ".".join(base + ([module] if module else []))
            found.extend((node.lineno, f"{module}.{alias.name}" if alias.name != "*" else module) for alias in node.names)
    return found


ALLOWED = (set(sys.stdlib_module_names) | {"connected_apps"} | {name for dist in _declared() for name in IMPORT_NAMES.get(dist, ())}) - FORBIDDEN


def _undeclared(source: str, package: str) -> list[tuple[int, str]]:
    return [(line, name) for line, name in _imported(source, package) if name.split(".")[0] not in ALLOWED]


CORE_FILES = sorted(CORE.rglob("*.py"))


def test_every_declared_dependency_has_a_known_import_name():
    unknown = [dist for dist in _declared() if dist not in IMPORT_NAMES]

    assert unknown == [], f"add the import names of {unknown} to IMPORT_NAMES: this list is what the next test checks against"


def test_the_package_imports_only_the_standard_library_itself_and_what_it_declares():
    offenders = [
        f"{path.relative_to(SRC)}:{line}  {name}"
        for path in CORE_FILES
        for line, name in _undeclared(path.read_text(encoding="utf-8"), _package_of(path))
    ]

    assert offenders == [], "the package imports something it does not declare (a host, or a library):\n  " + "\n  ".join(offenders)


def test_the_scan_actually_covers_the_package():
    """Guards the guard: an empty or misspelt directory would pass vacuously."""
    covered = {path.relative_to(CORE).as_posix() for path in CORE_FILES}

    assert {"settings.py", "host.py", "vault.py", "store.py", "migrate.py", "metrics.py", "catalog/types.py", "catalog/registry.py",
            "catalog/checks.py"} <= covered


@pytest.mark.parametrize(
    "source",
    [
        "import app",
        "from app import core",
        "from app.core.config import settings",
        "from app.connections_integration import port",
        "import scripts.jobs",
        "import credit_billing",
        "import requests",
        "def f():\n    import yaml\n",
        "class C:\n    def m(self):\n        from sqlalchemy import text\n",
        "import connected_appsx",  # the prefix trap: not the package
    ],
)
def test_the_scanner_recognises_an_undeclared_import_wherever_it_hides(source):
    assert _undeclared(source, "connected_apps.catalog"), source


@pytest.mark.parametrize(
    "source",
    [
        "import os, json\nfrom collections.abc import Mapping",
        "from psycopg import AsyncConnection",
        "from cryptography.fernet import Fernet",
        "from opentelemetry import metrics",
        "from pydantic_settings import BaseSettings",
        "import httpx",
        "from . import types",
        "from .. import store",
        "from connected_apps import host",
    ],
)
def test_the_scanner_accepts_what_the_package_may_import(source):
    assert _undeclared(source, "connected_apps.catalog") == [], source


def test_importing_every_module_in_a_clean_interpreter_never_needs_a_host(tmp_path):
    """The runtime half: a clean interpreter whose import path is `src` and nothing else, where the agent app is asserted NOT importable,
    imports every module and reports any host module that got loaded."""
    modules = sorted(".".join(path.relative_to(SRC).with_suffix("").parts) for path in CORE_FILES if path.name != "__init__.py")
    code = (
        "import importlib, importlib.util, json, sys\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        "assert importlib.util.find_spec('app') is None, 'the application is importable here, so this test proves nothing'\n"
        f"for name in {modules!r}:\n"
        "    importlib.import_module(name)\n"
        "print(json.dumps(sorted(m for m in sys.modules if m.split('.')[0] in ('app', 'scripts', 'credit_billing'))))\n"
    )

    result = subprocess.run(
        [sys.executable, "-I", "-c", code], cwd=tmp_path, env={"PATH": os.environ.get("PATH", "")},
        capture_output=True, text=True, timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert json.loads(result.stdout.strip().splitlines()[-1]) == []
