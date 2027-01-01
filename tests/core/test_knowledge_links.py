"""Links between knowledge pages and the search in them (`app/core/knowledge_links.py`, specs/039, RETRIEVAL_AND_MODEL_PATTERNS.md 227)."""
import pytest

from app.core.knowledge_links import Titles, looked_for, mentions


def _line(fact_id, statement, section=None):
    return {"fact_id": fact_id, "statement": statement, "section": section}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("See Office hours first.", [("p1", "Office hours")]),
        ("The OFFICE HOURS changed.", [("p1", "OFFICE HOURS")]),
        ("Back-office hoursheet", []),  # inside another word
        ("Business travel is paid, other travel is not.", [("p2", "Business travel"), ("p3", "travel")]),
        ("Giờ làm việc: xem Nghỉ phép.", [("p4", "Nghỉ phép")]),
        ("C++ (basics) is taught on Monday.", [("p5", "C++ (basics)")]),
        ("Ask HR.", []),  # too short to be told from a word
    ],
)
def test_a_title_is_found_as_whole_words_and_the_longer_one_counts(text, expected):
    titles = Titles({"p1": "Office hours", "p2": "Business travel", "p3": "Travel", "p4": "Nghỉ phép", "p5": "C++ (basics)", "p6": "HR"})
    assert titles.found_in(text) == expected


def test_a_page_is_linked_where_it_is_first_named_and_not_again():
    lines = [_line("a", "Ask about travel."), _line("b", "Travel and parking are paid."), _line("c", "Nothing.")]
    assert mentions(lines, {"t": "Travel", "p": "Parking"}) == {"a": [("t", "travel")], "b": [("p", "parking")], "c": []}
    assert mentions(lines, {}) == {"a": [], "b": [], "c": []}


PAGES = [
    ("p1", "Business travel", [_line("a", "A night costs 220 dollars at most.", "Hotels"), _line("b", "Breakfast is paid.", "Hotels"), _line("c", "Trains are second class.", "Trains")]),
    ("p2", "Nghỉ phép", [_line("d", "Nhân viên được 12 ngày nghỉ."), _line("e", "Breakfast is not paid on holiday."), _line("f", "A paid breakfast needs a receipt.")]),
]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("breakfast paid", {"p2": ["e", "f"], "p1": ["b"]}),  # the page with most of it first
        ("travel HOTELS night", {"p1": ["a"]}),
        ("business travel", {}),  # a title is found in the list of pages
        ("nhan vien", {"p2": ["d"]}),
        ("lars", {}),  # the end of "dollars"
        ("doll", {"p1": ["a"]}),
        (" ?! ", {}),
    ],
)
def test_words_are_looked_for_in_the_lines(query, expected):
    assert {hit.page_id: [line["fact_id"] for line in hit.lines] for hit in looked_for(query, PAGES)} == expected
    assert [hit.page_id for hit in looked_for(query, PAGES)] == list(expected)
