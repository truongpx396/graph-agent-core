"""The three Google Docs tools: every tab and table is read, and text goes to the end of the document the card named."""
import pytest

from connected_apps.providers import OutcomeUnknownError
from connected_apps.providers.google.files import DOCUMENT

from .google import FakeGoogle, body, query, run
from .test_gdrive import FILES, MADE, UPLOAD, parts

DOC = "/v1/documents/d1"


def says(*runs: str, **more) -> dict:
    return {"paragraph": {"elements": [{"textRun": {"content": words} | more} for words in runs]}}


def tab(title: str, *content: dict, children: tuple = ()) -> dict:
    return {"tabProperties": {"title": title}, "documentTab": {"body": {"content": [{"sectionBreak": {}}, *content]}}, "childTabs": list(children)}


@pytest.fixture
def google():
    fake = FakeGoogle()
    fake.on("GET", DOC, {"title": "Plan"})
    fake.on("POST", f"{DOC}:batchUpdate", {"documentId": "d1"})
    return fake


async def test_the_text_of_a_document_with_its_tables_and_without_what_is_only_suggested(google):
    table = {"table": {"tableRows": [{"tableCells": [{"content": [says("Rent\n")]}, {"content": [says("1200\n")]}]}]}}
    google.on("GET", DOC, {"title": "Plan", "tabs": [tab("Tab 1", says("Hello ", "world\n"), says("Not yet\n", suggestedInsertionIds=["s"]), table)]})

    assert await run(google, "GDOCS_GET_TEXT", document_id="d1") == "Title: Plan\n\nHello world\nRent | 1200"
    assert query(google.requests[0]) == {"includeTabsContent": ["true"]}


async def test_every_tab_is_read_with_its_name(google):
    google.on("GET", DOC, {"title": "Plan", "tabs": [tab("Goals", says("Grow\n"), children=(tab("Q1", says("Hire\n")),)), tab("Risks")]})

    assert (await run(google, "GDOCS_GET_TEXT", document_id="d1")).endswith("[Tab: Goals]\nGrow\n\n[Tab: Q1]\nHire\n\n[Tab: Risks]\n")


async def test_a_document_is_made_with_its_text_in_one_request():
    google = FakeGoogle()
    google.on("GET", FILES, {"files": []})
    google.on("POST", UPLOAD, MADE)
    google.on("POST", FILES, MADE)

    assert "Made the document" in await run(google, "GDOCS_CREATE_DOCUMENT", title="Plan", content="Hello")
    metadata, kind, content = parts(google.requests[-1])
    assert metadata["mimeType"] == DOCUMENT and kind == "Content-Type: text/plain; charset=UTF-8" and content == "Hello"

    await run(google, "GDOCS_CREATE_DOCUMENT", title="Plan")
    assert google.requests[-1].url.path == FILES and body(google.requests[-1])["mimeType"] == DOCUMENT


async def test_text_is_added_as_a_paragraph_of_its_own_at_the_end(google):
    assert await run(google, "GDOCS_APPEND_TEXT", document_id="d1", title="plan", text="Next") == "Added the text to the end of 'Plan'."
    assert body(google.requests[-1]) == {"requests": [{"insertText": {"text": "\nNext", "endOfSegmentLocation": {}}}]}


async def test_another_document_is_left_alone(google):
    assert (await run(google, "GDOCS_APPEND_TEXT", document_id="d1", title="Diary", text="Next")).startswith("Nothing was done")
    assert len(google.requests) == 1


async def test_a_lost_answer_is_an_unknown_outcome(google):
    google.on("POST", f"{DOC}:batchUpdate", 502)

    with pytest.raises(OutcomeUnknownError):
        await run(google, "GDOCS_APPEND_TEXT", document_id="d1", title="Plan", text="Next")
