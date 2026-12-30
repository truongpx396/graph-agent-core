"""What a call's row says while the agent works: which app, what the call is about, and what came back. "Search files" five times over tells a person nothing.

One table, by Tool ID, and not two more functions on each `ToolDefinition`: these are words for a row nobody approves, and a tool with no entry still names its
app and, for a write, what became of it. `about` is given the model's raw arguments, not yet validated. It picks what is short by nature (a search, a title,
a name), never the text of a message or a file, and never an id: nobody can tell two files apart by one, so a tool that is given only an id says what it
opened in `found` instead. `found` reads the runner's own text (`providers/`), over REST or MCP; one that stops matching says nothing, never something wrong
(`tests/test_steps.py` runs them over what the runners return).
"""
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from connected_apps.catalog.fields import people, period, text
from connected_apps.catalog.types import AppDefinition, ToolDefinition

Raw = Mapping[str, object]


@dataclass(frozen=True)
class Step:
    about: Callable[[Raw], str] | None = None
    found: Callable[[str], str | None] | None = None


def _quoted(value: str) -> str:
    return f'"{value}"' if value else ""


def _q(name: str) -> Callable[[Raw], str]:
    return lambda args: _quoted(text(args, name))


def _t(name: str) -> Callable[[Raw], str]:
    return lambda args: text(args, name)


def _several(*parts: str) -> str:
    return ", ".join(part for part in parts if part)


def _number(count: int, one: str, *, more: bool = False) -> str:
    return f"No {one}s" if not count else f"{count}{'+' if more else ''} {one}{'' if count == 1 and not more else 's'}"


def _more(result: str) -> bool:
    """The runners end a list that is not all of it with a line of their own that says so. A line of someone's text is indented or starts with `- `."""
    return re.search(r"(?m)^(?:More \w+ match|More match|There are more|There are older)", result) is not None


def _counted(pattern: str, one: str) -> Callable[[str], str | None]:
    """The number `pattern` finds in the line a list starts with."""
    compiled = re.compile(pattern, re.MULTILINE)

    def found(result: str) -> str | None:
        match = compiled.search(result)
        return _number(int(match[1]), one, more=_more(result)) if match else None

    return found


def _lines(result: str) -> int:
    return len(re.findall(r"(?m)^- ", result))


def _of(name: str, count: str) -> str:
    """`"Tasks", no rows`"""
    return f"{name}, {count[0].lower()}{count[1:]}"


def _listed(starts: str, one: str, name: Callable[[str], str] = str) -> Callable[[str], str | None]:
    """How many there are, for a list whose first line gives no number. `starts` is that line, and its group, if it has one, whose list it is."""
    first = re.compile(starts)

    def found(result: str) -> str | None:
        match = first.match(result)
        if not match:
            return None
        count = _number(_lines(result), one, more=_more(result))
        return _of(name(match[1]), count) if match.groups() else count

    return found


def _named(pattern: str) -> Callable[[str], str | None]:
    """What a call that was given only an id opened. Only the lines before the first empty one are read: what follows is the text of the email or the file."""
    compiled = re.compile(pattern, re.MULTILINE)

    def found(result: str) -> str | None:
        match = compiled.search(result.split("\n\n", 1)[0])
        return _quoted(match[1].strip()) if match else None

    return found


def _cells(result: str) -> str | None:
    match = re.match(r"Spreadsheet: (.+)", result)
    if not match:
        return None
    read = re.search(r"(?m)^Cells ", result)  # not there when the range was too large to read
    return _of(_quoted(match[1]), _number(len(re.findall(r"(?m)^\d+: ", result)), "row") if read else "too much to read at once")


def _file(result: str) -> str | None:
    match = re.match(r"Name: (.+)", result)
    if not match:
        return None
    # A picture or a PDF: the call worked and read nothing, so its name alone would look like it was read.
    unread = result.partition("\n\n")[2].startswith(("Its text cannot be read here", "(no text, or a kind of file"))
    return _of(_quoted(match[1]), "no text to read") if unread else _quoted(match[1])


def _events(result: str) -> str | None:
    """The calendar's answers start with what time it is, so "none" is on the second line."""
    return "No events" if re.search(r"(?m)^No events, ", result) else _counted(r"^(\d+) event\(s\)", "event")(result)


def _free_times(result: str) -> str | None:
    if re.search(r"(?m)^Free for at least ", result):
        return _number(_lines(result), "free time", more=_more(result))
    return _said(result.split("\n")[-1])


def _period(args: Raw) -> str:
    return period(args) if args.get("start") and args.get("end") else ""


def _files(args: Raw) -> str:
    where = "in one folder" if args.get("folder_id") else ""
    return _several(_quoted(text(args, "query")) or "changed last", text(args, "kind"), where)


def _free(args: Raw) -> str:
    minutes = text(args, "duration_minutes")
    return _several(f"{minutes} minutes" if minutes else "", _period(args))


def _rows_for(args: Raw) -> str:
    given = args.get("rows")
    return _several(_quoted(text(args, "title")), _number(len(given), "row") if isinstance(given, list) and given else "")


def _where(args: Raw) -> str:
    column = text(args, "filter_property")
    return f"{column} is {text(args, 'filter_equals')}" if column else ""


def _mail(args: Raw) -> str:
    return _several(_quoted(text(args, "subject")), f"to {people(args, 'to')}" if args.get("to") else "")


def _share(args: Raw) -> str:
    return _several(_quoted(text(args, "name")), f"with {text(args, 'email')}" if args.get("email") else "")


def _pictures(args: Raw) -> str:
    given = args.get("pictures")
    return _number(len(given), "picture") if isinstance(given, list) and given else ""


def _video(args: Raw) -> str:
    given = args.get("video")
    return _quoted(text(given, "name")) if isinstance(given, Mapping) else ""


_FILES = _counted(r"\A(\d+) file\(s\)", "file")
_CONVERSATIONS = _counted(r"\A(\d+) found:", "conversation")
_EMAILS = re.compile(r"\A(\d+) (email|conversation)\(s\)")


def _emails(result: str) -> str | None:
    """Gmail over MCP counts conversations, and over REST emails."""
    match = _EMAILS.match(result)
    return _number(int(match[1]), match[2], more=_more(result)) if match else None


STEPS: dict[str, Step] = {
    "GMAIL_SEARCH_MESSAGES": Step(_q("query"), _emails),
    "GMAIL_GET_MESSAGE": Step(found=_named(r"^Subject: (.+)")),
    "GMAIL_CREATE_DRAFT": Step(_mail),
    "GMAIL_SEND_EMAIL": Step(_mail),
    "GMAIL_REPLY_TO_THREAD": Step(_mail),
    "GMAIL_ADD_LABEL": Step(lambda args: _several(_quoted(text(args, "subject")), text(args, "label"))),
    "GCAL_LIST_EVENTS": Step(lambda args: _several(_quoted(text(args, "query")), _period(args)), _events),
    "GCAL_FIND_FREE_TIME": Step(_free, _free_times),
    "GCAL_CREATE_EVENT": Step(_q("title")),
    "GCAL_UPDATE_EVENT": Step(_q("current_title")),
    "GCAL_CANCEL_EVENT": Step(_q("title")),
    "GDRIVE_SEARCH_FILES": Step(_files, _FILES),
    "GDRIVE_GET_FILE_TEXT": Step(found=_file),
    "GDRIVE_CREATE_FOLDER": Step(_q("name")),
    "GDRIVE_CREATE_TEXT_FILE": Step(_q("name")),
    "GDRIVE_SHARE_FILE": Step(_share),
    "GSHEETS_GET_VALUES": Step(_t("range"), _cells),
    "GSHEETS_CREATE_SPREADSHEET": Step(_q("title")),
    "GSHEETS_APPEND_ROWS": Step(_rows_for),
    "GSHEETS_UPDATE_RANGE": Step(lambda args: _several(_quoted(text(args, "title")), text(args, "range"))),
    "GDOCS_GET_TEXT": Step(found=_named(r"\ATitle: (.+)")),
    "GDOCS_CREATE_DOCUMENT": Step(_q("title")),
    "GDOCS_APPEND_TEXT": Step(_q("title")),
    "NOTION_SEARCH": Step(lambda args: _several(_quoted(text(args, "query")) or "changed last", text(args, "kind")), _counted(r"\A(\d+) found:", "result")),
    "NOTION_GET_PAGE": Step(found=_named(r"\ATitle: (.+)")),
    "NOTION_QUERY_DATABASE": Step(_where, _listed(r"Database: (.+)", "row", _quoted)),
    "NOTION_CREATE_PAGE": Step(_q("title")),
    "NOTION_APPEND_TO_PAGE": Step(_q("title")),
    "SLACK_SEARCH_MESSAGES": Step(_q("query"), _counted(r"\A(\d+) match, the newest \d+ ", "message")),
    "SLACK_LIST_CHANNELS": Step(lambda args: _several(_quoted(text(args, "name")), text(args, "kind")), _CONVERSATIONS),
    "SLACK_SEND_MESSAGE": Step(_t("channel_name")),
    "SLACKBOT_LIST_CHANNELS": Step(_q("name"), _CONVERSATIONS),
    "SLACKBOT_READ_CHANNEL": Step(found=_listed(r"(.+), newest first \(times are UTC", "message")),
    "SLACKBOT_POST_MESSAGE": Step(_t("channel_name")),
    "TELEGRAM_GET_CHAT": Step(_t("chat_id"), _named(r"\Aid -?\d+ \| (.+) \| a ")),
    "TELEGRAM_SEND_MESSAGE": Step(_t("chat_name")),
    "FB_LIST_PAGE_POSTS": Step(found=_listed(r"Posts on the Page", "post")),
    "FB_PUBLISH_PAGE_PHOTOS": Step(_pictures),
    "FB_PUBLISH_PAGE_VIDEO": Step(_video),
    "FB_REPLY_TO_COMMENT": Step(_q("comment")),
}
_NOTHING = Step()


def about(entry: AppDefinition, tool: ToolDefinition, args: Raw) -> str:
    """The app, and what this call of its tool is about."""
    step = STEPS.get(tool.tool_id, _NOTHING)
    return " · ".join(part for part in (entry.name, step.about(args) if step.about else "") if part)


# An id, and the link after a sentence that already names what was made: neither means anything on a row.
_ID = re.compile(r" \((?:message )?id [^()\s]+\)")
_LINK_AFTER = re.compile(r"(?<=\.) https?://\S+$")
# What such a sentence goes on to tell the model: which id to use next, or which tool, by its identifier.
_FOR_THE_MODEL = re.compile(r"\. (?:Look it up|Search|List the events|Find it) again\b.*$|(?:: read it with|, or a folder made with) [a-z]+_\w+")


def _said(line: str) -> str:
    return _FOR_THE_MODEL.sub("", _LINK_AFTER.sub("", _ID.sub("", line))).rstrip(".:")


def found(tool: ToolDefinition, result: str) -> str | None:
    """What came back, in one line, or None. A write's text starts with the sentence that says what became of it, "Nothing was done: ..." included. A read that
    found nothing, or could not look, answers in one sentence of its own."""
    first, *rest = result.strip().split("\n")
    if tool.tier != "read_only":
        return _said(first) or None
    step = STEPS.get(tool.tool_id, _NOTHING)
    if step.found and (words := step.found(result.strip())):
        return words
    return _said(first) or None if not rest or first.startswith("No ") else None
