"""How a person is told about Ecorp's own tools (`ToolDisplay`, specs/025)."""
from collections.abc import Mapping
from typing import Any

from app.agent.tools.display import arg, matched, quoted
from app.ports.outbound.domains import Effect, ToolDisplay


def _who(args: Mapping[str, Any]) -> str | None:
    """The filters of an employee lookup."""
    parts = (str(args.get("department") or ""), quoted("name_contains")(args) or "")
    return ", ".join(part for part in parts if part) or None


TOOL_DISPLAY: dict[str, ToolDisplay] = {
    "add_note": ToolDisplay(
        "Add a note to the knowledge base",
        describe=lambda args: Effect(
            f'Adds the note "{arg(args, "title")}": {arg(args, "content")}',
            target=f"{arg(args, 'topic')} knowledge base",
            visible_to="Everyone in your organisation",
        ),
        summarize=matched(r"^Note '.*' added to the (\S+) knowledge base", "Added to the {} knowledge base"),
        subject=quoted("title"),
    ),
    "remember": ToolDisplay(
        "Remember a fact about you",
        describe=lambda args: Effect(f'Saves to your memory: "{arg(args, "content")}"', target="Your memory", visible_to="Only you"),
    ),
    "query_employees": ToolDisplay("Look up employees", subject=_who),
}
