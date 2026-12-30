"""The pure half of the unanswered questions (RETRIEVAL_AND_MODEL_PATTERNS.md 222): whose are kept, who may read them, what of a question is kept, which wordings meet."""
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import Settings
from app.core.unanswered import (
    QUESTION_MAX_CHARS,
    cleaned,
    kept_domains,
    merged,
    question_key,
    readable_domains,
)
from app.ports.outbound.unanswered import Asked

EDITOR = {"tenant": "acme", "principal": "kim", "claims": {"roles": ["kb-editor"]}}
COLLEAGUE = {"tenant": "acme", "principal": "lee", "claims": {"roles": ["team-reader"]}}
NOON = datetime(2026, 12, 30, 12, tzinfo=UTC)
ALL = ["support", "sales", "assistant"]


def _settings(domains="support, sales", editors="kb-editor", mode="identity"):
    return Settings(auth_mode=mode, unanswered_question_domains=domains, knowledge_editor_roles=editors)


def test_nothing_is_kept_until_the_operator_names_a_domain():
    assert Settings().unanswered_question_domains == ""
    assert kept_domains(_settings(domains="")) == frozenset()
    assert readable_domains(EDITOR, ALL, _settings(domains="")) == []


def test_nothing_is_kept_where_no_editor_is_named_to_read_it():
    assert kept_domains(_settings(editors="")) == frozenset()


def test_an_editor_reads_the_named_domains_they_may_open_and_nobody_else_reads_any():
    assert readable_domains(EDITOR, ALL, _settings()) == ["sales", "support"]
    assert readable_domains(EDITOR, ["support"], _settings()) == ["support"], "a domain closed to them is closed here too"
    assert readable_domains(COLLEAGUE, ALL, _settings()) == []
    assert readable_domains({"tenant": "acme", "principal": "x", "claims": {}}, ALL, _settings()) == []


def test_header_mode_has_no_roles_to_ask_for():
    assert readable_domains(COLLEAGUE, ALL, _settings(editors="", mode="headers")) == ["sales", "support"]


def test_a_question_is_kept_without_its_addresses_credentials_and_long_numbers():
    kept = cleaned("My mail is ana.b+x@shop.example.com,\n call +84 912 345 678 or card 4111 1111 1111 1111. password=hunter2  Where is order 55213?")

    assert kept == "My mail is [email], call [number] or card [number]. [REDACTED] Where is order 55213?"


def test_a_long_question_is_cut():
    assert len(cleaned("refund " * 200)) <= QUESTION_MAX_CHARS and cleaned("refund " * 200).endswith("…")


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("What is your refund policy?", "whats the REFUND POLICY"),
        ("Do refunds include shipping fees?", "does a refund include the shipping fee"),
        ("Chính sách hoàn tiền là gì?", "chinh sach hoan tien la gi"),
        ("Đổi trả hàng", "doi tra hang"),
    ],
)
def test_wordings_that_differ_in_case_order_accents_or_a_plural_have_one_key(one, other):
    assert question_key(one) == question_key(other) != ""


def test_a_question_that_names_nothing_has_no_key():
    assert question_key("And why is that?") == ""


def _asked(question, times=1, people=("kim",), domain="support", ago=0, **more):
    return Asked(
        **{"domain": domain, "key": question_key(question), "question": question, "searched_for": None, "reason": "nothing_found", "times": times, "people": frozenset(people), "last_asked": NOON - timedelta(hours=ago), **more}
    )


def test_near_wordings_are_one_line_counted_together_and_sorted_by_how_often():
    questions = merged([
        _asked("Can I export invoices to Excel?", times=3),
        _asked("refund window for the pro plan", times=2, people=("lee", "ana"), ago=1, searched_for="pro refund"),
        _asked("refund window pro", times=2, people=("kim", "ana"), ago=2),
    ])  # fmt: skip

    assert [(q.question, q.times, q.people) for q in questions] == [("refund window for the pro plan", 4, 3), ("Can I export invoices to Excel?", 3, 1)]
    assert questions[0].also_asked == ["refund window pro"] and questions[0].searched_for == "pro refund"
    assert questions[0].last_asked == NOON - timedelta(hours=1)
    assert questions[0].keys == ["plan pro refund window", "pro refund window"], "settling the line settles every wording"


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("refund window for the pro plan", "refund window for the basic plan"),
        ("refund policy", "refund policy in Germany"),
        ("limits of the business support plan 2", "limits of the business support plan 3"),
    ],
)
def test_questions_that_differ_in_what_they_are_about_stay_apart(one, other):
    assert len(merged([_asked(one), _asked(other)])) == 2


def test_the_same_words_in_two_domains_are_two_lines():
    assert {q.domain for q in merged([_asked("refund policy"), _asked("refund policy", domain="sales")])} == {"support", "sales"}
