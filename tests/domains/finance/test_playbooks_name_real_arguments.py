"""A playbook tells the model how to call a tool; an argument the tool no longer has is an instruction it cannot follow.

`list_pending_actions` lost its `kind` in pattern 188 while two playbooks still said "with kind `hold_payment`" (found afterwards, by reading them)."""
import re
from pathlib import Path

import pytest

from app.domains.finance.domain import FINANCE_DOMAIN_PLUGIN

SKILLS = sorted((Path(__file__).parents[3] / "app/domains/finance/skills").glob("*/SKILL.md"))
TOOLS = {t.name: t for t in FINANCE_DOMAIN_PLUGIN.tools()}
WITH_ARGUMENT = re.compile(r"`(\w+)`\s+with\s+(?:the\s+)?(?:argument\s+|kind\s+|reason\s+)?(kind|reason|period|vendor|start|end)\b")


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.parent.name)
def test_a_playbook_never_passes_a_tool_an_argument_it_does_not_take(skill):
    for tool, argument in WITH_ARGUMENT.findall(skill.read_text(encoding="utf-8")):
        if tool in TOOLS:
            assert argument in TOOLS[tool].args, f"{skill.parent.name} calls {tool} with `{argument}`, which {tool} does not take"
