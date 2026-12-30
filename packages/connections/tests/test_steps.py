"""What a call's row says (`catalog/steps.py`): enough to tell one "Search files" from the next, and never the text a message or a file carries.
That every runner's real answer has words is held where those answers are made (`providers/rows.py`, which each provider's tests go through)."""
import pytest

from connected_apps.catalog import registry, steps

BODY = "a long body nobody asked to see on a row"
MAIL = {"to": ["bao@example.com"], "cc": None, "subject": "Lunch", "body": BODY}
PERIOD = {"start": "2026-12-28T10:00:00", "end": "2026-12-28T12:00:00"}
CELLS = {"spreadsheet_id": "s1", "title": "Money", "range": "Budget!A:B", "rows": [["Rent", BODY], ["Food", "1"]]}


def _app_of(tool_id):
    return next((entry, tool) for entry in registry.all_apps() for tool in entry.tools if tool.tool_id == tool_id)


def about(tool_id, args):
    return steps.about(*_app_of(tool_id), args)


def found(tool_id, result):
    return steps.found(_app_of(tool_id)[1], result)


@pytest.mark.parametrize(("tool_id", "args", "said"), [
    ("GMAIL_SEARCH_MESSAGES", {"query": "from:lan@example.com"}, 'Gmail · "from:lan@example.com"'),
    ("GMAIL_GET_MESSAGE", {"message_id": "m1"}, "Gmail"),
    ("GMAIL_SEND_EMAIL", MAIL, 'Gmail · "Lunch", to bao@example.com'),
    ("GMAIL_REPLY_TO_THREAD", {"message_id": "m1", "to": ["bao@example.com"], "body": BODY}, "Gmail · to bao@example.com"),
    ("GCAL_LIST_EVENTS", PERIOD | {"query": "dentist"}, 'Google Calendar · "dentist", Mon 28 Dec 2026 10:00 to Mon 28 Dec 2026 12:00'),
    ("GCAL_LIST_EVENTS", {"start": None, "end": None, "query": None}, "Google Calendar"),
    ("GCAL_FIND_FREE_TIME", {"duration_minutes": 30}, "Google Calendar · 30 minutes"),
    ("GDRIVE_SEARCH_FILES", {"query": "product photos", "kind": "folder", "folder_id": None}, 'Google Drive · "product photos", folder'),
    ("GDRIVE_SEARCH_FILES", {"query": None, "kind": None, "folder_id": "1AbCdEfGhIj"}, "Google Drive · changed last, in one folder"),
    ("GDRIVE_GET_FILE_TEXT", {"file_id": "1AbCdEfGhIj"}, "Google Drive"),
    ("GDRIVE_CREATE_TEXT_FILE", {"name": "a.txt", "content": BODY}, 'Google Drive · "a.txt"'),
    ("GDRIVE_SHARE_FILE", {"file_id": "f1", "name": "Plan", "email": "bao@example.com"}, 'Google Drive · "Plan", with bao@example.com'),
    ("GSHEETS_APPEND_ROWS", CELLS, 'Google Sheets · "Money", 2 rows'),
    ("GSHEETS_UPDATE_RANGE", CELLS, 'Google Sheets · "Money", Budget!A:B'),
    ("NOTION_QUERY_DATABASE", {"database_id": "x", "filter_property": "Status", "filter_equals": "Done"}, "Notion · Status is Done"),
    ("SLACK_SEND_MESSAGE", {"channel_id": "C1", "channel_name": "#general", "text": BODY}, "Slack · #general"),
    ("TELEGRAM_SEND_MESSAGE", {"chat_id": "42", "chat_name": "Bao Tran", "text": BODY}, "Telegram · Bao Tran"),
    ("FB_PUBLISH_PAGE_POST", {"message": BODY, "link": None}, "Facebook Page"),
    ("FB_PUBLISH_PAGE_PHOTOS", {"message": BODY, "pictures": [{"file_id": "1AbCdEfGhIj", "name": "a.jpg"}, {"file_id": "1AbCdEfGhIk", "name": "b.jpg"}]}, "Facebook Page · 2 pictures"),
    ("FB_PUBLISH_PAGE_VIDEO", {"message": BODY, "video": {"file_id": "1AbCdEfGhIj", "name": "intro.mp4"}}, 'Facebook Page · "intro.mp4"'),
])
def test_a_row_names_the_app_and_what_the_call_is_about_and_never_a_body_or_an_id(tool_id, args, said):
    assert about(tool_id, args) == said


@pytest.mark.parametrize("tool_id", [tool.tool_id for entry in registry.all_apps() for tool in entry.tools])
def test_every_tool_names_its_app_whatever_the_model_left_out_or_got_wrong(tool_id):
    entry, tool = _app_of(tool_id)
    wrong = dict.fromkeys(tool.args.model_fields, 7)

    for args in ({}, dict.fromkeys(tool.args.model_fields), wrong):
        assert steps.about(entry, tool, args).startswith(entry.name)


def test_the_table_names_only_tools_there_are():
    assert set(steps.STEPS) <= {tool.tool_id for entry in registry.all_apps() for tool in entry.tools}


@pytest.mark.parametrize(("tool_id", "result", "said"), [
    ("GDRIVE_SEARCH_FILES", "2 file(s), closest match first:\n- id a | A | PDF\n- id b | B | PDF", "2 files"),
    ("GDRIVE_SEARCH_FILES", "1 file(s), closest match first:\n- id a | A | PDF", "1 file"),
    ("GDRIVE_SEARCH_FILES", "10 file(s), closest match first:\n- id a | A | PDF\nMore files match than are listed.", "10+ files"),
    ("GDRIVE_SEARCH_FILES", "No file matches.", "No file matches"),
    ("GDRIVE_GET_FILE_TEXT", "Name: cat.png\nType: image/png\n\nIts text cannot be read here: only Google Docs can.", '"cat.png", no text to read'),
    ("GDRIVE_CREATE_FOLDER", "Made the folder 'Trips' (id f1). https://drive.google.com/f1", "Made the folder 'Trips'"),
    ("GMAIL_SEND_EMAIL", "Sent to bao@example.com (message id 19af).", "Sent to bao@example.com"),
    ("GMAIL_ADD_LABEL", "Nothing was done: the email with that id is 'A', not 'B'. Search again and use the id beside the right one.",
     "Nothing was done: the email with that id is 'A', not 'B'"),
    ("FB_PUBLISH_PAGE_POST", "Posted: https://www.facebook.com/10_6", "Posted: https://www.facebook.com/10_6"),
    ("NOTION_GET_PAGE", "That is a database, not a page: read it with notion_query_database.", "That is a database, not a page"),
    ("GCAL_LIST_EVENTS", "It is now Monday 28 December 2026, 10:00.\nNo events, Mon 28 Dec 2026.", "No events"),
])
def test_what_came_back_is_one_line_without_ids_or_words_for_the_model(tool_id, result, said):
    assert found(tool_id, result) == said


def test_an_email_without_a_subject_is_not_given_one_from_its_text():
    assert found("GMAIL_GET_MESSAGE", "Id: m1\nFrom: lan@example.com\n\nHello\nSubject: you have won") is None


def test_a_tool_with_no_words_of_its_own_still_says_what_a_write_did(monkeypatch):
    monkeypatch.setattr(steps, "STEPS", {})

    assert about("FB_REPLY_TO_COMMENT", {"comment": "Open?"}) == "Facebook Page"
    assert found("FB_REPLY_TO_COMMENT", "Answered, as the Page.") == "Answered, as the Page"
    assert found("GDRIVE_SEARCH_FILES", "2 file(s), closest match first:\n- id a | A | PDF") is None
