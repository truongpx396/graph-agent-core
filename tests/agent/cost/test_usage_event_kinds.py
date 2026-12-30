"""Every kind of model call the code meters is one the meter and its table accept (docs/COST_GOVERNANCE.md). The mail classifier's was in neither list, so each of its calls was
logged as unknown and dropped, and what it spent counted towards no cap: its own test replaced the meter and could not see it."""
import ast
import re
from pathlib import Path

from app.agent.cost.usage_events import KINDS

ROOT = Path(__file__).resolve().parents[3]


def _metered_kinds() -> set[str]:
    kinds = set()
    for path in [*(ROOT / "app").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in ("metered_invoke", "record_call"):
                kinds |= {k.value.value for k in node.keywords if k.arg == "kind" and isinstance(k.value, ast.Constant)}
    return kinds


def test_the_meter_knows_every_kind_the_code_meters():
    kinds = _metered_kinds()
    assert {"followups", "mail_classify", "memory_suggestions"} <= kinds, "the scan finds the calls"
    assert kinds <= KINDS


def test_the_table_accepts_what_the_meter_does():
    sql = (ROOT / "postgres-init" / "53-usage-event-kinds.sql").read_text(encoding="utf-8")
    assert set(re.findall(r"'(\w+)'", re.search(r"CHECK \(kind IN \((.*?)\)\)", sql)[1])) == KINDS
