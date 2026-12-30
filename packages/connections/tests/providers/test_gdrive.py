"""The five Google Drive tools: a file made once however often a call is delivered, only in the folder the card named, and shared only when this app made it."""
import json
import re

import httpx
import pytest
from pydantic import ValidationError

from connected_apps.providers import OutcomeUnknownError, oauth
from connected_apps.providers.google.files import DOCUMENT, FOLDER, SPREADSHEET

from .google import KEY, FakeGoogle, body, query, run

FILES = "/drive/v3/files"
UPLOAD = f"/upload{FILES}"
MADE = {"id": "f1", "name": "Notes", "webViewLink": "https://drive.google.com/f1"}


@pytest.fixture
def google():
    fake = FakeGoogle()
    fake.on("GET", FILES, {"files": []})
    fake.on("POST", FILES, MADE)
    fake.on("POST", UPLOAD, MADE)
    fake.on("GET", f"{FILES}/folder1", {"id": "folder1", "name": "Contracts", "mimeType": FOLDER, "isAppAuthorized": True})
    return fake


def parts(request: httpx.Request) -> tuple[dict, str, str]:
    """An upload's metadata, and its content's type and text."""
    edge = re.fullmatch(r"multipart/related; boundary=(\w+)", request.headers["content-type"])[1]
    _, first, second, end = request.content.decode().split(f"--{edge}")
    head, _, content = second.strip("\r\n").partition("\r\n\r\n")
    assert end.strip() == "--" and first.strip().startswith("Content-Type: application/json; charset=UTF-8")
    return json.loads(first.partition("\r\n\r\n")[2]), head, content


@pytest.mark.parametrize(("kind", "family"), [("picture", "image/"), ("video", "video/")])
async def test_pictures_and_videos_are_searched_by_family(google, kind, family):
    """Seen live: asked for a folder's images with no such kind to pick, the model made kinds up and was refused twice."""
    google.on("GET", FILES, {"files": []})
    await run(google, "GDRIVE_SEARCH_FILES", query=None, kind=kind, folder_id="folder1", max_results=None)
    assert query(google.requests[0])["q"] == [f"trashed = false and mimeType contains '{family}' and 'folder1' in parents"]


async def test_a_search_escapes_the_words_and_looks_in_the_name_and_the_text(google):
    google.on("GET", FILES, {"nextPageToken": "more", "files": [
        {"id": "f1", "name": "Budget 2027", "mimeType": SPREADSHEET, "modifiedTime": "2026-12-20T08:00:00.000Z", "owners": [{"emailAddress": "lan@example.com"}]}]})

    text = await run(google, "GDRIVE_SEARCH_FILES", query="Lan's \\ plan", kind="spreadsheet", folder_id="folder1", max_results=5)

    asked = query(google.requests[0])
    assert asked["q"][0] == (r"trashed = false and (name contains 'Lan\'s \\ plan' or fullText contains 'Lan\'s \\ plan')"
                          f" and mimeType = '{SPREADSHEET}' and 'folder1' in parents")
    assert "orderBy" not in asked and asked["pageSize"] == ["5"] and asked["includeItemsFromAllDrives"] == ["true"]
    assert "- id f1 | Budget 2027 | Google Sheet | changed 2026-12-20 | owner lan@example.com" in text and "More files match" in text


async def test_with_no_words_the_files_changed_last_come_first(google):
    assert await run(google, "GDRIVE_SEARCH_FILES") == "No file matches."
    assert query(google.requests[0])["orderBy"] == ["modifiedTime desc"]


@pytest.mark.parametrize(("mime", "path", "asked"), [
    (DOCUMENT, "/export", {"mimeType": ["text/plain"]}), (SPREADSHEET, "/export", {"mimeType": ["text/csv"]}),
    ("text/markdown", "", {"alt": ["media"], "supportsAllDrives": ["true"]}), ("application/json", "", {"alt": ["media"], "supportsAllDrives": ["true"]})])
async def test_a_google_file_is_exported_and_a_text_file_downloaded(google, mime, path, asked):
    def answer(request):
        if "fields" in query(request):
            return {"id": "f1", "name": "Plan", "mimeType": mime}
        return httpx.Response(200, content=b"\xef\xbb\xbfFirst line")

    google.on("GET", f"{FILES}/f1", answer)
    google.on("GET", f"{FILES}/f1/export", answer)

    text = await run(google, "GDRIVE_GET_FILE_TEXT", file_id="f1")

    assert google.requests[-1].url.path == f"{FILES}/f1{path}" and query(google.requests[-1]) == asked
    assert text.startswith("Name: Plan\n") and text.endswith("\n\nFirst line") and ("first sheet only" in text) == (mime == SPREADSHEET)


async def test_a_huge_file_is_not_read_to_its_end(google):
    read = []

    async def endless():
        while True:
            read.append(1)
            yield b"x" * 100_000

    google.on("GET", f"{FILES}/f1", lambda r: {"id": "f1", "name": "Log", "mimeType": "text/plain"} if "fields" in query(r) else httpx.Response(200, content=endless()))

    text = await run(google, "GDRIVE_GET_FILE_TEXT", file_id="f1")

    assert "only its beginning" in text and len(read) == 11


async def test_a_file_whose_text_cannot_be_read_says_so_and_is_not_downloaded(google):
    google.on("GET", f"{FILES}/f1", {"id": "f1", "name": "Scan.pdf", "mimeType": "application/pdf"})

    assert "Type: PDF" in (text := await run(google, "GDRIVE_GET_FILE_TEXT", file_id="f1")) and "cannot be read here" in text
    assert len(google.requests) == 1


async def test_a_refused_download_is_a_refusal_with_its_status(google):
    google.on("GET", f"{FILES}/f1", lambda r: {"mimeType": DOCUMENT})
    google.on("GET", f"{FILES}/f1/export", 403)

    with pytest.raises(oauth.ProviderError) as caught:
        await run(google, "GDRIVE_GET_FILE_TEXT", file_id="f1")
    assert caught.value.status == 403 and caught.value.failure == "refused"


async def test_a_folder_is_made_with_the_calls_key_inside_the_folder_the_card_named(google):
    text = await run(google, "GDRIVE_CREATE_FOLDER", name="2027", parent_id="folder1", parent_name="contracts")

    assert f"value='{KEY}'" in query(google.requests[1])["q"][0]
    assert body(google.requests[2]) == {"name": "2027", "mimeType": FOLDER, "appProperties": {"ca_call": str(KEY)}, "parents": ["folder1"]}
    assert text == "Made the folder 'Notes' (id f1). https://drive.google.com/f1"


async def test_a_text_file_is_uploaded_with_its_metadata_in_one_request(google):
    await run(google, "GDRIVE_CREATE_TEXT_FILE", name="Ghi chú.md", content="# Việc\n--x--")

    metadata, kind, content = parts(google.requests[-1])
    assert query(google.requests[-1])["uploadType"] == ["multipart"]
    assert metadata == {"name": "Ghi chú.md", "mimeType": "text/markdown", "appProperties": {"ca_call": str(KEY)}}
    assert kind == "Content-Type: text/markdown; charset=UTF-8" and content == "# Việc\n--x--"


@pytest.mark.parametrize(("tool", "args"), [
    ("GDRIVE_CREATE_FOLDER", {"name": "Notes"}), ("GDRIVE_CREATE_TEXT_FILE", {"name": "Notes", "content": "x"}),
    ("GSHEETS_CREATE_SPREADSHEET", {"title": "Notes"}), ("GDOCS_CREATE_DOCUMENT", {"title": "Notes", "content": "x"})])
async def test_a_call_delivered_twice_makes_one_file(google, tool, args):
    google.on("GET", FILES, {"files": [MADE]})

    assert "(id f1)" in await run(google, tool, **args)
    assert [r.method for r in google.requests] == ["GET"]


async def test_a_lost_answer_to_an_upload_is_an_unknown_outcome(google):
    google.on("POST", UPLOAD, 503)

    with pytest.raises(OutcomeUnknownError):
        await run(google, "GDRIVE_CREATE_TEXT_FILE", name="a.txt", content="x")


@pytest.mark.parametrize("found", [{"name": "Salaries", "mimeType": FOLDER}, {"name": "Contracts", "mimeType": "text/plain"}])
async def test_nothing_is_made_in_a_folder_the_card_did_not_name(google, found):
    google.on("GET", f"{FILES}/folder1", found)

    assert (await run(google, "GDRIVE_CREATE_FOLDER", name="2027", parent_id="folder1", parent_name="Contracts")).startswith("Nothing was done")
    assert not google.sent("POST", "/files")


async def test_a_folder_google_keeps_from_this_app_is_explained(google):
    google.on("GET", f"{FILES}/folder1", {"name": "Contracts", "mimeType": FOLDER, "isAppAuthorized": False})
    google.on("POST", FILES, 403)

    text = await run(google, "GDRIVE_CREATE_FOLDER", name="2027", parent_id="folder1", parent_name="Contracts")

    assert text.startswith("Nothing was done") and "a folder it did not make" in text


async def test_half_a_folder_is_refused(google):
    with pytest.raises(ValidationError):
        await run(google, "GDRIVE_CREATE_FOLDER", name="2027", parent_id="folder1")


def shared(google, **changes):
    google.on("GET", f"{FILES}/f1", {"id": "f1", "name": "Notes", "isAppAuthorized": True} | changes)
    google.on("POST", f"{FILES}/f1/permissions", {"id": "p1"})
    google.on("PATCH", f"{FILES}/f1/permissions/p1", {"id": "p1"})


SHARE = {"file_id": "f1", "name": "Notes", "email": "bao@example.com", "role": "reader"}


@pytest.mark.parametrize(("notify", "sent"), [(None, "true"), (False, "false")])
async def test_a_file_is_shared_with_one_person_who_is_told_unless_the_call_says_not(google, notify, sent):
    shared(google)

    text = await run(google, "GDRIVE_SHARE_FILE", **SHARE, notify=notify)

    assert body(google.requests[-1]) == {"type": "user", "role": "reader", "emailAddress": "bao@example.com"}
    assert query(google.requests[-1])["sendNotificationEmail"] == [sent] and ("emailed" in text) == (sent == "true")


@pytest.mark.parametrize(("now", "sent"), [("reader", []), ("owner", []), ("writer", [{"role": "reader"}])])
async def test_someone_who_already_has_access_is_not_emailed_again(google, now, sent):
    shared(google, permissions=[{"id": "p1", "type": "user", "role": now, "emailAddress": "Bao@Example.com"}])

    await run(google, "GDRIVE_SHARE_FILE", **SHARE)

    assert [body(r) for r in google.requests if r.method != "GET"] == sent


@pytest.mark.parametrize("changes", [{"name": "Salaries"}, {"isAppAuthorized": False}])
async def test_another_file_or_one_this_app_did_not_make_is_not_shared(google, changes):
    shared(google, **changes)

    assert (await run(google, "GDRIVE_SHARE_FILE", **SHARE)).startswith("Nothing was done")
    assert not google.sent("POST", "/permissions")


@pytest.mark.parametrize("given", [
    "https://docs.google.com/document/d/1AbC_d-EfGhIj/edit?tab=t.0", "https://docs.google.com/spreadsheets/u/1/d/1AbC_d-EfGhIj/edit#gid=0",
    "https://drive.google.com/drive/folders/1AbC_d-EfGhIj?usp=sharing", "https://drive.google.com/open?id=1AbC_d-EfGhIj", " 1AbC_d-EfGhIj "])
async def test_a_file_is_named_by_its_id_or_its_link(google, given):
    google.on("GET", f"{FILES}/1AbC_d-EfGhIj", {"mimeType": "application/pdf"})

    assert "Type: PDF" in await run(google, "GDRIVE_GET_FILE_TEXT", file_id=given)


@pytest.mark.parametrize("given", ["https://example.com/x", "../about", "a b", ""])
async def test_what_is_neither_is_refused_before_google_is_called(google, given):
    with pytest.raises(ValidationError):
        await run(google, "GDRIVE_GET_FILE_TEXT", file_id=given)
