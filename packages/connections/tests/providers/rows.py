"""Every result a provider's test reads also has words for the step's row (`catalog/steps.py`), so a runner's text that changes fails here."""
import re

from connected_apps.catalog import registry, steps

_IDENTIFIER = re.compile(r"\b(?:" + "|".join(tool.tool_id.lower() for entry in registry.all_apps() for tool in entry.tools) + r")\b")


def with_a_row(tool_id: str, text: str) -> str:
    """`text`, once its row says what came back."""
    definition = registry.tool(tool_id)
    assert definition is not None
    said = steps.found(definition, text)
    assert said, f"{tool_id}'s row says nothing of: {text[:200]!r}"
    assert "\n" not in said and not _IDENTIFIER.search(said), f"{tool_id}'s row names a tool or runs on: {said!r}"
    return text
