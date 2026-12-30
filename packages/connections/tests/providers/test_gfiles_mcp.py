"""The Drive, Docs and Sheets tools over Google's MCP servers."""
import pytest

from connected_apps.providers import OutcomeUnknownError
from connected_apps.providers.google.files import DOCUMENT, FOLDER, SPREADSHEET

from .google import KEY, query
from .google_mcp import ASKS, Server, failed, run

MARK = [{"name": "ca_call", "value": str(KEY)}]
SHEET, DOC = "sheet-id-0001", "doc-id-000001"
TOP = {"parent_id": None, "parent_name": None}


@pytest.fixture
def server():
    return Server(
        search_files={}, get_file_metadata={"id": "f1", "title": "Plans", "mimeType": FOLDER}, read_file_content={"fileContent": "Hello"},
        create_file=lambda args: {"id": "new-1", "title": args["title"], "viewUrl": "https://drive.google.com/x"},
        read_doc={"content": {"title": "Notes", "tabs": [{"documentTab": {"body": {"content": [{"paragraph": {"elements": [{"textRun": {"content": "One\n"}}]}}]}}}]}},
        update_doc={"replies": [{}]}, get_values={"range": "Budget!A2:B2", "values": [["Rent", 5]]},
        get_spreadsheet={"content": {"properties": {"title": "Money"}, "sheets": [{"properties": {"title": "Budget"}}, {"properties": {"title": "Old one"}}]}})


async def test_a_search_escapes_the_words_and_leaves_the_files_own_words_out(server):
    server.answers["search_files"] = {"nextPageToken": "x", "files": [
        {"id": "f1", "title": "Bao's plan", "mimeType": DOCUMENT, "modifiedTime": "2026-12-01T10:00:00Z", "owner": "lan@example.com"}]}

    text = await run(server, "GDRIVE_SEARCH_FILES", query="Bao's", kind="document", folder_id="folder-id-01", max_results=None)

    [asked] = server.called("search_files")
    assert asked["query"] == (r"trashed = false and (title contains 'Bao\'s' or fullText contains 'Bao\'s')"
                              f" and mimeType = '{DOCUMENT}' and parentId = 'folder-id-01'")
    assert asked["excludeContentSnippets"] is True and asked["pageSize"] == 10 and "orderBy" not in asked
    assert "- id f1 | Bao's plan | Google Doc | changed 2026-12-01 | owner lan@example.com" in text and "More files match" in text


@pytest.mark.parametrize(("kind", "family"), [("picture", "image/"), ("video", "video/")])
async def test_pictures_and_videos_are_searched_by_family(server, kind, family):
    await run(server, "GDRIVE_SEARCH_FILES", query=None, kind=kind, folder_id=None, max_results=None)
    assert f"mimeType contains '{family}'" in server.called("search_files")[0]["query"]


async def test_with_no_words_the_files_changed_last_come_first(server):
    assert await run(server, "GDRIVE_SEARCH_FILES", query=None, kind=None, folder_id=None, max_results=3) == "No file matches."
    assert server.called("search_files")[0]["orderBy"] == "modifiedTime desc"


@pytest.mark.parametrize(("content", "end"), [({"fileContent": "Hello "}, "Hello"), ({}, "cannot be read here)")])
async def test_a_files_text_is_read(server, content, end):
    server.answers["read_file_content"] = content

    text = await run(server, "GDRIVE_GET_FILE_TEXT", file_id="file-id-0001")

    assert text.startswith("Name: Plans\nType: folder") and text.endswith(end)


@pytest.mark.parametrize(("tool", "args", "sent"), [
    ("GDRIVE_CREATE_FOLDER", {"name": "Trips", **TOP}, {"title": "Trips", "contentMimeType": FOLDER}),
    ("GDRIVE_CREATE_TEXT_FILE", {"name": "a.csv", "content": "x,y", **TOP}, {"title": "a.csv", "contentMimeType": "text/csv", "textContent": "x,y", "disableConversionToGoogleType": True}),
    ("GDOCS_CREATE_DOCUMENT", {"title": "Notes", "content": "Hi"}, {"title": "Notes", "contentMimeType": "text/plain", "textContent": "Hi"}),
    ("GDOCS_CREATE_DOCUMENT", {"title": "Notes", "content": None}, {"title": "Notes", "contentMimeType": DOCUMENT}),
    ("GSHEETS_CREATE_SPREADSHEET", {"title": "Money"}, {"title": "Money", "contentMimeType": SPREADSHEET}),
])
async def test_a_file_is_made_once_with_the_calls_key(server, tool, args, sent):
    text = await run(server, tool, **args)

    assert server.called("create_file") == [sent | {"addAppProperties": MARK}] and "(id new-1). https://drive.google.com/x" in text
    assert {str(request.url) for request in server.requests} == {"https://drivemcp.googleapis.com/mcp/v1"}
    assert server.called("search_files")[0]["query"] == f"appProperties has {{ key = 'ca_call' and value = '{KEY}' }}"

    server.answers["search_files"] = {"files": [{"id": "new-1", "title": "There"}]}
    assert "'There' (id new-1)" in await run(server, tool, **args) and len(server.called("create_file")) == 1


@pytest.mark.parametrize("there", [{"title": "Taxes", "mimeType": FOLDER}, {"title": "Plans", "mimeType": DOCUMENT}])
async def test_nothing_is_made_in_a_folder_the_card_did_not_name(server, there):
    server.answers["get_file_metadata"] = there

    assert (await run(server, "GDRIVE_CREATE_FOLDER", name="Trips", parent_id="folder-id-01", parent_name="Plans")).startswith("Nothing was done")
    assert server.called("create_file") == []


async def test_a_folder_google_keeps_from_this_app_is_explained(server):
    server.answers["create_file"] = failed("PERMISSION_DENIED")

    assert "did not let this app write in 'Plans'" in await run(server, "GDRIVE_CREATE_FOLDER", name="Trips", parent_id="folder-id-01", parent_name="Plans")


@pytest.mark.parametrize("document", [
    {"title": "Notes", "tabs": [{"documentTab": {"body": {"content": [{"paragraph": {"elements": [{"textRun": {"content": "One\n"}}]}}]}}}]},
    {"title": "Notes", "body": {"content": [{"paragraph": {"elements": [{"textRun": {"content": "One\n"}}]}}]}},
])
async def test_a_document_is_read_with_its_tabs_or_as_one_body(server, document):
    server.answers["read_doc"] = {"content": document}

    assert await run(server, "GDOCS_GET_TEXT", document_id=DOC) == "Title: Notes\n\nOne"


async def test_text_is_added_at_the_end_of_the_document_the_card_named(server):
    text = await run(server, "GDOCS_APPEND_TEXT", document_id=DOC, title="notes", text="Two")
    other = await run(server, "GDOCS_APPEND_TEXT", document_id=DOC, title="Diary", text="Two")

    assert server.called("update_doc") == [{"documentId": DOC, "requests": [{"insertText": {"text": "\nTwo", "endOfSegmentLocation": {}}}]}]
    assert text == "Added the text to the end of 'Notes'." and other.startswith("Nothing was done")


async def test_a_shared_document_google_asks_about_is_not_changed(server):
    server.answers["update_doc"] = ASKS

    text = await run(server, "GDOCS_APPEND_TEXT", document_id=DOC, title="Notes", text="Two")

    assert text.startswith("Nothing was done: Google wants the person to confirm") and "Google Docs themselves" in text


async def test_a_lost_answer_to_added_text_is_an_unknown_outcome(server):
    server.answers["update_doc"] = failed("INTERNAL")

    with pytest.raises(OutcomeUnknownError):
        await run(server, "GDOCS_APPEND_TEXT", document_id=DOC, title="Notes", text="Two")


@pytest.mark.parametrize(("given", "asked"), [(None, "'Budget'!A1:Z200"), ("Old one!A1:B2", "'Old one'!A1:B2")])
async def test_cells_are_read_with_their_row_numbers(server, given, asked):
    text = await run(server, "GSHEETS_GET_VALUES", spreadsheet_id=SHEET, range=given)

    assert server.called("get_values") == [{"spreadsheetId": SHEET, "range": asked}]
    assert "Spreadsheet: Money\nIts sheets: Budget, Old one" in text and text.endswith("2: Rent | 5")


async def test_a_guessed_sheet_name_is_answered_with_the_real_ones(server):
    text = await run(server, "GSHEETS_GET_VALUES", spreadsheet_id=SHEET, range="Sheet1!A1:C5")

    assert text.endswith("no sheet named 'Sheet1'. Its sheets: Budget, Old one.") and server.called("get_values") == []


async def test_no_cell_is_written_by_the_server_which_reads_a_text_as_if_it_was_typed(server):
    """Live, `008` was stored as the number 8 while the card said 008."""
    server.rest.on("GET", f"/v4/spreadsheets/{SHEET}", {"properties": {"title": "Money"}, "sheets": [{"properties": {"title": "Budget"}}]})
    server.rest.on("PUT", f"/v4/spreadsheets/{SHEET}/values/%27Budget%27%21B2", {"updatedRange": "Budget!B2"})

    text = await run(server, "GSHEETS_UPDATE_RANGE", spreadsheet_id=SHEET, title="Money", range="Budget!B2", rows=[["008"]])

    assert text == "Changed Budget!B2 in 'Money'." and server.requests == []
    assert query(server.rest.requests[-1]) == {"valueInputOption": ["RAW"]}
