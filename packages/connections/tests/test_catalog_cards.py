"""What a person reads before approving a real app's write. A card with rows shows no sentence, so an argument missing from the rows is one they
approve without seeing. Built from raw arguments: the model's, not yet validated."""
import pytest

from connected_apps import catalog
from connected_apps.http import arguments

WRITES = {tool.tool_id: tool for entry in catalog.all_apps() for tool in entry.tools if tool.tier != "read_only"}
MAIL = {"to": ["bao@example.com", "lan@example.com"], "cc": ["cc@example.com"], "subject": "Lunch", "body": "At noon?"}
EVENT = {"start": "2026-12-28T10:00:00", "end": "2026-12-28T10:30:00", "attendees": ["bao@example.com", "lan@example.com"], "description": "Bring notes",
         "location": "Room 2", "add_video_link": True}
SEEN = ["bao@example.com", "lan@example.com", "Mon 28 Dec 2026 10:00", "10:30", "Bring notes", "Room 2", "Google Meet"]
INSIDE = {"parent_id": "p1", "parent_name": "Contracts"}
POST = {"channel_id": "C0GENERAL1", "channel_name": "#general", "text": "Hello", "thread_ts": "1798340400.000100"}
CELLS = {"spreadsheet_id": "s1", "title": "Money", "range": "Budget!A:B", "rows": [["Rent", "1200"], ["=NOW()", "x"]]}
# Per tool: its arguments, all of them set, and what must be readable. An id is left out only where a title or subject beside it is checked against it.
CARDS = {
    "GMAIL_CREATE_DRAFT": (MAIL | {"reply_to_message_id": "m1"}, ["bao@example.com", "lan@example.com", "cc@example.com", "Lunch", "At noon?"]),
    "GMAIL_SEND_EMAIL": (MAIL, ["bao@example.com", "lan@example.com", "cc@example.com", "Lunch", "At noon?"]),
    "GMAIL_REPLY_TO_THREAD": ({k: v for k, v in MAIL.items() if k != "subject"} | {"message_id": "m1"}, ["bao@example.com", "lan@example.com", "cc@example.com", "At noon?"]),
    "GMAIL_ADD_LABEL": ({"message_id": "m1", "subject": "Invoice 7", "label": "To pay"}, ["Invoice 7", "To pay"]),
    "GCAL_CREATE_EVENT": (EVENT | {"title": "Call"}, ["Call", *SEEN]),
    "GCAL_UPDATE_EVENT": (EVENT | {"event_id": "e1", "current_title": "Call", "title": "Kick-off"}, ["Call", "Kick-off", *SEEN]),
    "GCAL_CANCEL_EVENT": ({"event_id": "e1", "title": "Call", "notify_attendees": False}, ["Call", "no"]),
    "GDRIVE_CREATE_FOLDER": (INSIDE | {"name": "2027"}, ["2027", "Contracts"]),
    "GDRIVE_CREATE_TEXT_FILE": (INSIDE | {"name": "a.txt", "content": "Hello"}, ["a.txt", "Contracts", "Hello"]),
    "GDRIVE_SHARE_FILE": (
        {"file_id": "f1", "name": "Plan", "email": "bao@example.com", "role": "writer", "notify": False}, ["Plan", "bao@example.com", "change it", "no"]),
    "GSHEETS_CREATE_SPREADSHEET": ({"title": "Money"}, ["Money"]),
    "GSHEETS_APPEND_ROWS": (CELLS, ["Money", "Budget!A:B", "2 rows", "Rent | 1200", "=NOW() | x"]),
    "GSHEETS_UPDATE_RANGE": (CELLS, ["Money", "Budget!A:B", "2 rows", "Rent | 1200", "=NOW() | x"]),
    "GDOCS_CREATE_DOCUMENT": ({"title": "Plan", "content": "Hello"}, ["Plan", "Hello"]),
    "NOTION_CREATE_PAGE": ({"parent_id": "x", "parent_title": "Plans", "title": "Notes", "content": "Hello"}, ["Plans", "Notes", "Hello"]),
    "NOTION_APPEND_TO_PAGE": ({"page_id": "x", "title": "Plan", "content": "Hello"}, ["Plan", "Hello"]),
    "SLACK_SEND_MESSAGE": (POST, ["#general", "Hello", "Sun 27 Dec 2026 03:00:00"]),
    "SLACKBOT_POST_MESSAGE": (POST, ["#general", "Hello", "Sun 27 Dec 2026 03:00:00"]),
    "TELEGRAM_SEND_MESSAGE": ({"chat_id": "42", "chat_name": "Bao Tran (@bao)", "text": "Hello", "silent": True}, ["Bao Tran (@bao)", "Hello", "none"]),
    "FB_PUBLISH_PAGE_POST": ({"message": "Open on Sunday", "link": "https://example.com/hours"}, ["Open on Sunday", "https://example.com/hours"]),
    "FB_PUBLISH_PAGE_PHOTOS": ({"message": "Open on Sunday", "pictures": [{"file_id": "d1abc", "name": "dn1.jpeg"}, {"file_id": "https://drive.google.com/file/d/d2abcdefghij/view?usp=drive_link", "name": "dn2.jpeg"}]},
                               ["Open on Sunday", "dn1.jpeg", "https://drive.google.com/open?id=d1abc", "dn2.jpeg", "https://drive.google.com/open?id=d2abcdefghij"]),
    "FB_PUBLISH_PAGE_VIDEO": ({"message": "Open on Sunday", "video": {"file_id": "v1abc", "name": "intro.mp4"}}, ["Open on Sunday", "intro.mp4", "https://drive.google.com/open?id=v1abc"]),
    "FB_REPLY_TO_COMMENT": ({"comment_id": "10_20", "comment": "Are you open on Sunday?", "message": "Yes"}, ["Are you open on Sunday?", "10_20", "Yes"]),
    "GDOCS_APPEND_TEXT": ({"document_id": "d1", "title": "Plan", "text": "Hello"}, ["Plan", "Hello"]),
}


def test_every_write_has_a_card_here():
    assert set(CARDS) == set(WRITES)


@pytest.mark.parametrize("tool_id", sorted(CARDS))
def test_the_rows_say_everything_the_call_carries(tool_id):
    tool, (args, seen) = WRITES[tool_id], CARDS[tool_id]
    assert set(args) == set(tool.args.model_fields), "set every argument, so none can be left off the card unnoticed"
    assert tool.rows is not None

    rows = tool.rows(args)

    shown = "\n".join(value for _, value in rows)
    assert [one for one in seen if one not in shown] == []
    assert len(rows) <= 5  # a card keeps 6, and the host's first is the account


@pytest.mark.parametrize("tool_id", sorted(CARDS))
def test_the_sentence_names_the_account_for_a_channel_with_no_card(tool_id):
    args, _ = CARDS[tool_id]
    assert "ana@example.com" in WRITES[tool_id].describe(args, "ana@example.com")


@pytest.mark.parametrize("tool_id", sorted(CARDS))
@pytest.mark.parametrize("args", [{}, {"to": "bao@example.com", "start": 5, "end": None, "attendees": "x", "title": None, "rows": ["x", 5], "pictures": ["x", 5, {"name": 5}], "video": 5, "thread_ts": "9" * 400}])
def test_a_card_is_drawn_for_arguments_that_make_no_sense(tool_id, args):
    WRITES[tool_id].rows(args)
    WRITES[tool_id].describe(args, "ana@example.com")


def test_none_of_ten_pictures_is_cut_off_the_card():
    """The host keeps 800 characters of a row (app/agent/graph/tool_display.py), and one row of ten pictures is longer."""
    ten = [{"file_id": f"1{at}" + "a" * 42, "name": f"{at} " + "n" * 298} for at in range(10)]
    rows = WRITES["FB_PUBLISH_PAGE_PHOTOS"].rows({"message": "Ten", "pictures": ten})

    assert max(len(value) for _, value in rows) <= 800 and len(rows) <= 5
    assert [one["file_id"] for one in ten if one["file_id"] not in "".join(value for _, value in rows)] == []


def test_taking_every_guest_off_is_on_the_card():
    rows = dict(WRITES["GCAL_UPDATE_EVENT"].rows({"event_id": "e1", "current_title": "Call", "attendees": []}))
    assert rows["Guests"] == "nobody"


@pytest.mark.parametrize("tool", [tool for entry in catalog.all_apps() for tool in entry.tools], ids=lambda tool: tool.tool_id)
def test_no_schema_has_a_string_format_a_model_provider_may_refuse(tool):
    """Gemini takes `date-time` and `enum` only, and refuses the whole request for any other."""
    def formats(node):
        if isinstance(node, dict):
            if isinstance(node.get("format"), str):
                yield node["format"]
            for value in node.values():
                yield from formats(value)
        elif isinstance(node, list):
            for value in node:
                yield from formats(value)

    assert set(formats(tool.args.model_json_schema())) <= {"date-time"}


@pytest.mark.parametrize("tool", [tool for entry in catalog.all_apps() for tool in entry.tools], ids=lambda tool: tool.tool_id)
def test_what_a_call_may_leave_out_is_required_and_nullable_and_the_page_says_it_is_optional(tool):
    schema = tool.args.model_json_schema()
    nullable = {name for name, prop in schema["properties"].items() if any(o.get("type") == "null" for o in prop.get("anyOf", ()))}

    assert set(schema.get("required", ())) == set(schema["properties"])
    assert {argument.name for argument in arguments(tool.args) if not argument.required} == nullable


@pytest.mark.parametrize(("written", "sent"), [
    (r"Hi,\n\nDoes noon work?\n\nBest,", "Hi,\n\nDoes noon work?\n\nBest,"),
    (r"Hi Bao.\nAt noon?", "Hi Bao.\nAt noon?"),
    ("Hi,\nthe folder is C:\\new", "Hi,\nthe folder is C:\\new"),  # it has a real break, so what looks like another is text
    (r"The files are in C:\new\notes", r"The files are in C:\new\notes"),
    (r'print("Done.\n")', r'print("Done.\n")'),
])
def test_line_breaks_a_model_wrote_out_are_breaks_on_the_card_and_in_the_mail_alike(written, sent):
    tool = WRITES["GMAIL_CREATE_DRAFT"]
    given = MAIL | {"body": written, "reply_to_message_id": None}

    assert dict(tool.rows(given))["Message"] == sent
    assert tool.args.model_validate(given).body == sent


def test_every_long_text_a_person_approves_is_held_to_that_rule():
    long_texts = {"body", "content", "text", "description"}
    found = {(tool.tool_id, name) for tool in WRITES.values() for name in tool.args.model_fields.keys() & long_texts}

    assert len(found) >= 10
    for tool_id, name in found:
        tool, written = WRITES[tool_id], r"One.\n\nTwo."
        given = next(args for key, (args, _) in CARDS.items() if key == tool_id) | {name: written}
        given |= dict.fromkeys(given.keys() & {"page_id", "parent_id"}, "1429989fe8ac4effbc8f57f56486db54")  # Notion checks the shape of an id
        assert getattr(tool.args.model_validate(given), name) == "One.\n\nTwo.", (tool_id, name)
        assert "One.\n\nTwo." in dict(tool.rows(given)).values(), (tool_id, name)
