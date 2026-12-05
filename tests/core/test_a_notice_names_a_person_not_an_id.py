"""A notice that leaves the app (a Slack channel) names the person who caused it by name, not by user id (docs/CHANNEL_PATTERNS.md 138).

The name is text somebody typed into a profile and the front door vouched for as theirs; here it is made safe to print (one line, no invisible characters, bounded), worded
into the notice next to a short id, and a deployment that says where its web client is gets a link back. The id alone is still what a notice says when there is no name.
"""
import pytest

from app.core.config import Settings
from app.core.security import DISPLAY_NAME_MAX_CHARS, clean_display_name
from app.domains.shared import notice

UUID = "2b34e858-4714-49ce-8cd7-2eb71581332d"


# --- clean_display_name: the same rule as the front door's (services/authlimit/internal/person) ----------------------------------------------


@pytest.mark.parametrize("name", ["Priya", "Priya Natarajan", "Nguyễn Văn A", "田中 太郎", "O'Brien-Smith Jr.", "alice@example.com"])
def test_an_ordinary_name_is_kept_as_it_is(name):
    assert clean_display_name(name) == name


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Priya\nApproved by the CEO", "Priya Approved by the CEO"),  # a newline must not start a second line of a notice
        ("a\r\nb", "a b"),
        ("a\tb", "a b"),
        ("  padded  ", "padded"),
        ("a   b", "a b"),
        ("a b", "a b"),
        ("a b", "a b"),
        ("\n\n", ""),
        ("", ""),
    ],
)
def test_a_name_is_one_line(raw, clean):
    assert clean_display_name(raw) == clean


@pytest.mark.parametrize(
    ("raw", "clean"),
    [("Pri\u202eya", "Priya"), ("Pri\u200bya", "Priya"), ("Pri\u200dya", "Priya"), ("Pri\x00ya", "Priya"), ("Pri\x1bya", "Priya"), ("\u2066Priya\u2069", "Priya")],
)
def test_what_could_make_a_name_read_as_something_else_is_dropped(raw, clean):
    assert clean_display_name(raw) == clean


def test_a_long_name_is_cut_not_refused():
    assert clean_display_name("é" * 500) == "é" * DISPLAY_NAME_MAX_CHARS
    assert not clean_display_name("a" * (DISPLAY_NAME_MAX_CHARS - 1) + " b").endswith(" ")


@pytest.mark.parametrize("raw", [None, 123, 1.5, True, ["Priya"], {"name": "Priya"}, b"Priya"])
def test_a_name_that_is_not_text_is_no_name(raw):
    assert clean_display_name(raw) == ""


def test_slacks_control_characters_are_left_for_the_slack_adapter_to_escape():
    # The cleaner makes a name one safe LINE; whether `<!channel>` means anything is Slack's reading of the message, handled where the message is sent.
    assert clean_display_name("Priya <!channel>") == "Priya <!channel>"


# --- person_label ------------------------------------------------------------------------------------------------------------------------


def _ctx(principal=UUID, **claims):
    return {"tenant": "ecorp", "principal": principal, "claims": claims}


def test_a_person_with_a_name_is_the_name_and_the_start_of_the_id():
    assert notice.person_label(_ctx(name="Priya Natarajan")) == "Priya Natarajan (2b34e858)"


def test_two_people_with_one_name_stay_apart_by_their_ids():
    other = "9f1c0aa2-0000-4000-8000-000000000001"
    assert notice.person_label(_ctx(name="Priya")) != notice.person_label(_ctx(principal=other, name="Priya"))


def test_an_id_that_is_not_a_uuid_is_shown_whole():
    assert notice.person_label(_ctx(principal="user-1", name="Priya")) == "Priya (user-1)"


@pytest.mark.parametrize("claims", [{}, {"name": ""}, {"name": "\u200b\n"}, {"name": 42}, {"name": None}])
def test_without_a_usable_name_the_notice_says_the_id_as_it_always_did(claims):
    assert notice.person_label(_ctx(**claims)) == UUID


def test_a_ctx_with_no_claims_at_all_is_still_named_by_its_id():
    assert notice.person_label({"tenant": "ecorp", "principal": "alice"}) == "alice"  # the shape most older tests build


def test_a_name_that_is_the_id_is_not_said_twice():
    assert notice.person_label(_ctx(principal="alice", name="alice")) == "alice"


def test_a_name_is_cleaned_again_here_whatever_the_front_door_did():
    assert notice.person_label(_ctx(name="Priya\nApproved by the CEO")) == "Priya Approved by the CEO (2b34e858)"


# --- the link ----------------------------------------------------------------------------------------------------------------------------


def test_no_web_address_is_no_link(monkeypatch):
    monkeypatch.setattr(notice, "PUBLIC_WEB_URL", "")
    assert notice.open_link() == ""


def test_a_web_address_is_a_last_line(monkeypatch):
    monkeypatch.setattr(notice, "PUBLIC_WEB_URL", "https://app.example.com")
    assert notice.open_link() == "\nOpen the assistant: https://app.example.com"


# --- PUBLIC_WEB_URL ----------------------------------------------------------------------------------------------------------------------


def _settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_the_web_address_is_off_by_default():
    assert _settings().public_web_url == ""


@pytest.mark.parametrize(
    ("given", "kept"),
    [("https://app.example.com", "https://app.example.com"), ("https://app.example.com/", "https://app.example.com"), (" http://localhost:8085 ", "http://localhost:8085"), ("https://example.com/agent/", "https://example.com/agent")],
)
def test_a_web_address_is_kept_without_its_trailing_slash(given, kept):
    assert _settings(public_web_url=given).public_web_url == kept


@pytest.mark.parametrize(
    "bad",
    ["app.example.com", "ftp://app.example.com", "javascript:alert(1)", "https://", "https://user:pw@app.example.com", "https://app.example.com?x=1", "https://app.example.com/#top"],
)
def test_a_web_address_that_is_not_plain_http_is_refused_by_name_and_not_by_value(bad):
    with pytest.raises(ValueError, match="PUBLIC_WEB_URL") as raised:
        _settings(public_web_url=bad)
    assert "pw@" not in str(raised.value), "the message names the variable; a credential in the value is never printed back"
