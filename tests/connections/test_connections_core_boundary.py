"""The agent app's half of the connected apps boundary (specs/038 research.md R2; modeled on tests/billing/test_billing_core_boundary.py).

`packages/connections/` (`connected_apps`) is a package the app uses and that must not know the app exists. Two files hold the line, one per
side: `packages/connections/tests/test_boundary.py` is the package's (it imports only what its own pyproject declares), and this one is the
app's. Enforced here:

1. no file in the package imports `app` (a belt to the package's braces, failing first in this repository's run);
2. nothing under `app/` or `scripts/` imports `connected_apps` except `app/connections_integration/` (the seam, whose import wires the package
   to the app's pool) and `app/core/config.py` for the settings module alone;
3. no module that defines or serves a tool (`app/domains/`, `app/agent/tools/`) imports `connected_apps` or `app.connections_integration`: a
   tool reaches connected apps through the port, so the constitution's rule for self-contained packages holds;
4. no host file outside the seam holds SQL naming a package table (an import scan cannot see `FROM ca_connections`).

Each rule has a test of the scanner, because a guard that cannot fail proves nothing.
"""
import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "packages" / "connections" / "src"
CORE = SRC / "connected_apps"
SEAM = REPO / "app" / "connections_integration"
SETTINGS_ONLY = {REPO / "app" / "core" / "config.py": "connected_apps.settings"}
TOOL_ROOTS = (REPO / "app" / "domains", REPO / "app" / "agent" / "tools")
# SQL that uses a package table. A bare table name is allowed: the readiness check lists the tables it looks for (app/adapters/inbound/api/health.py).
PACKAGE_TABLE = re.compile(r"\b(FROM|INTO|UPDATE|JOIN|TABLE)\s+ca_connection(s|_events)\b", re.IGNORECASE)


def _package_of(path: Path) -> str:
    try:
        relative = path.relative_to(SRC)
    except ValueError:
        relative = path.relative_to(REPO)
    return ".".join(relative.with_suffix("").parts[:-1])


def _imported(source: str, package: str) -> list[tuple[int, str]]:
    """(line, absolute dotted name) for every thing any import statement names, wherever it is."""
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


def _is(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")  # the dot matters: `connected_appsx` is not the package


def _host_files(*roots: Path) -> list[Path]:
    return sorted(path for root in roots for path in root.rglob("*.py"))


def _package_imports(path: Path) -> list[tuple[int, str]]:
    return [(line, name) for line, name in _imported(path.read_text(encoding="utf-8"), _package_of(path)) if _is(name, "connected_apps")]


# --- 1: the package never reaches the host --------------------------------------------------------------------------

def test_the_package_imports_nothing_from_the_host():
    offenders = [
        f"{path.relative_to(REPO)}:{line}  {name}"
        for path in _host_files(CORE)
        for line, name in _imported(path.read_text(encoding="utf-8"), _package_of(path))
        if _is(name, "app") or _is(name, "scripts")
    ]

    assert offenders == [], "the connected apps package reaches back into the agent app:\n  " + "\n  ".join(offenders)


def test_the_scan_actually_covers_the_package_and_the_seam():
    assert {"store.py", "vault.py", "host.py", "settings.py", "catalog/types.py"} <= {p.relative_to(CORE).as_posix() for p in _host_files(CORE)}
    assert (SEAM / "__init__.py").exists()


# --- 2: only the seam imports the package ---------------------------------------------------------------------------

def _outside_the_seam(path: Path) -> list[str]:
    allowed = SETTINGS_ONLY.get(path)
    return [
        f"{path.relative_to(REPO)}:{line}  {name}"
        for line, name in _package_imports(path)
        if not (allowed and (name == allowed or name.startswith(allowed + ".")))
    ]


def test_nothing_outside_the_seam_imports_the_package():
    offenders = [o for path in _host_files(REPO / "app", REPO / "scripts") if SEAM not in path.parents for o in _outside_the_seam(path)]

    assert offenders == [], "reach connected apps through app/connections_integration:\n  " + "\n  ".join(offenders)


def test_config_imports_the_settings_and_nothing_else_of_the_package():
    assert [name for _, name in _package_imports(REPO / "app" / "core" / "config.py")] == ["connected_apps.settings.ConnectedAppsSettings"]


@pytest.mark.parametrize(
    "source",
    ["import connected_apps", "from connected_apps import store", "from connected_apps.vault import Vault", "def f():\n    import connected_apps.host\n"],
)
def test_the_scanner_sees_every_way_to_import_the_package(source):
    assert [name for _, name in _imported(source, "app.agent") if _is(name, "connected_apps")], source


def test_the_scanner_ignores_a_name_that_only_starts_like_the_package():
    assert [name for _, name in _imported("import connected_appsx", "app") if _is(name, "connected_apps")] == []


# --- 3: no tool module imports the package or the seam --------------------------------------------------------------

def _tool_module_offences(source: str, package: str) -> list[str]:
    return [name for _, name in _imported(source, package) if _is(name, "connected_apps") or _is(name, "app.connections_integration")]


def test_no_module_that_defines_a_tool_imports_the_package_or_the_seam():
    offenders = [
        f"{path.relative_to(REPO)}  {name}"
        for path in _host_files(*TOOL_ROOTS)
        for name in _tool_module_offences(path.read_text(encoding="utf-8"), _package_of(path))
    ]

    assert offenders == [], "a tool reaches connected apps through app/ports/outbound/connected_apps.py:\n  " + "\n  ".join(offenders)


@pytest.mark.parametrize("source", ["import app.connections_integration", "from app.connections_integration import RedisFlowStore", "from connected_apps import catalog"])
def test_the_tool_module_scan_recognises_the_seam_and_the_package(source):
    assert _tool_module_offences(source, "app.domains.assistant")


# --- 4: no SQL on the package's tables outside the package ----------------------------------------------------------

def _string_constants(source: str) -> list[str]:
    return [node.value for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Constant) and isinstance(node.value, str)]


def test_no_host_module_queries_the_packages_tables():
    offenders = [
        path.relative_to(REPO).as_posix()
        for path in _host_files(REPO / "app", REPO / "scripts")
        if any(PACKAGE_TABLE.search(text) for text in _string_constants(path.read_text(encoding="utf-8")))
    ]

    assert offenders == [], "only the package's store runs SQL on ca_connections and ca_connection_events:\n  " + "\n  ".join(offenders)


@pytest.mark.parametrize("text", ["SELECT * FROM ca_connections WHERE tenant = %s", "insert into ca_connection_events (tenant) values (%s)"])
def test_the_sql_scan_recognises_the_tables(text):
    assert PACKAGE_TABLE.search(text)


def test_the_sql_scan_lets_a_bare_table_name_through():
    assert not PACKAGE_TABLE.search("ca_connections")
