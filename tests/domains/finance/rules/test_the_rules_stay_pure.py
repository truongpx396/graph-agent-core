"""The finance rules are the part of the project that must be readable and runnable anywhere: a tool, a job, a script that scores a year and a test all
make the same decisions with them (pattern 191, 192). They moved out of `app/core/` into the module they belong to, and this is what kept true in the
move: nothing in `app/domains/finance/rules/` imports more than the standard library, its sibling rules and the hardened XML reader."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

RULES = Path(__file__).resolve().parents[4] / "app" / "domains" / "finance" / "rules"
ALLOWED_APP = ("app.domains.finance.rules", "app.core.xml_read")


def impure_imports(source: str) -> set[str]:
    """Every import in `source` that is neither the standard library nor one of the rules' own allowed neighbours."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)] if node.module == "app.core" else [node.module]
        elif isinstance(node, ast.ImportFrom) and node.level > 0:
            names = ["<relative import>"]
        for name in names:
            if name.split(".")[0] in sys.stdlib_module_names or name == "__future__":
                continue
            if any(name == ok or name.startswith(ok + ".") for ok in ALLOWED_APP):
                continue
            if name == "app.core":  # `from app.core import xml_read` is judged by its `app.core.xml_read` entry
                continue
            found.add(name)
    return found


def test_the_package_holds_the_eleven_rule_modules():
    assert sorted(p.stem for p in RULES.glob("*.py")) == [
        "__init__", "callback", "hold_evidence", "ledger_files", "nacha", "payment_files", "payment_run", "payment_screen", "reconciliation", "run_trace", "statement_files", "statements",
    ]


@pytest.mark.parametrize("path", sorted(RULES.glob("*.py")), ids=lambda p: p.name)
def test_a_rule_module_imports_only_the_standard_library_its_neighbours_and_the_xml_reader(path):
    assert impure_imports(path.read_text(encoding="utf-8")) == set(), f"{path.name} imports something the rules must not: move that code out, not the rule"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import json\nfrom decimal import Decimal\nfrom __future__ import annotations", set()),
        ("from app.domains.finance.rules.reconciliation import BankLine", set()),
        ("from app.core import xml_read", set()),
        ("from app.core.xml_read import parse", set()),
        ("from app.core import config", {"app.core.config"}),
        ("from app.domains.finance import ports", {"app.domains.finance"}),
        ("from app.ports.slot import Slot", {"app.ports.slot"}),
        ("import psycopg", {"psycopg"}),
        ("from . import reconciliation", {"<relative import>"}),
    ],
)
def test_the_purity_scanner_flags_exactly_what_the_rules_must_not_import(source, expected):
    assert impure_imports(source) == expected
