"""Google: one OAuth client, one way to know the account, and what runs the tools of each Google app."""
from connected_apps.providers.google import (
    calendar,
    calendar_mcp,
    docs,
    docs_mcp,
    drive,
    drive_mcp,
    gmail,
    gmail_mcp,
    sheets,
    sheets_mcp,
)
from connected_apps.providers.google.account import identify
from connected_apps.providers.types import Identify, ToolRunner

IDENTIFY: dict[str, Identify] = dict.fromkeys(("gmail", "googlecalendar", "googledrive", "googlesheets", "googledocs"), identify)
TOOL_RUNNERS: dict[str, ToolRunner] = {**gmail.RUNNERS, **calendar.RUNNERS, **drive.RUNNERS, **sheets.RUNNERS, **docs.RUNNERS}
# Over Google's MCP servers, by app, for the apps the deployment moved there. A tool that is not here runs over the REST API.
MCP_RUNNERS: dict[str, dict[str, ToolRunner]] = {
    "gmail": gmail_mcp.RUNNERS, "googlecalendar": calendar_mcp.RUNNERS, "googledrive": drive_mcp.RUNNERS, "googlesheets": sheets_mcp.RUNNERS,
    "googledocs": docs_mcp.RUNNERS,
}
