"""The deterministic checks on a message (`app/mailbox/checks.py`, specs/033): each flag on the case that raises it and the near case that must not, and the risk they add up to.

The near cases are the point. A flag that fires on ordinary mail trains the team to ignore it, and one that never fires on a real attack is no check at all."""
from datetime import UTC, datetime

import pytest

from app.mailbox import checks
from app.ports.outbound.mail import Attachment, Link, MailMessage, SenderHistory

KNOWN = frozenset({"example.com", "payments.example.com", "acme-logistics.com"})
MAILBOX = "team@example.com"


def msg(sender="ann@customer.test", reply_to=None, auth=None, links=(), attachments=()) -> MailMessage:
    return MailMessage("m1", "t1", datetime(2026, 12, 7, tzinfo=UTC), sender, reply_to, "subject", "text", tuple(links), tuple(attachments), auth or {})


def flags(**kw) -> tuple[str, ...]:
    return checks.message_flags(msg(**kw), mailbox=MAILBOX, known_domains=KNOWN)


# -- authentication --------------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("auth", [{"dmarc": "fail"}, {"spf": "fail", "dkim": "fail"}, {"spf": "fail", "dkim": "fail", "dmarc": "pass"}])
def test_a_dmarc_failure_or_spf_and_dkim_both_failing_is_an_authentication_failure(auth):
    assert checks.AUTH_FAILED in flags(auth=auth)


@pytest.mark.parametrize("auth", [{}, {"spf": "fail"}, {"dkim": "fail"}, {"spf": "softfail", "dkim": "none"}, {"dmarc": "pass", "spf": "pass"}, {"dmarc": "none"}, {"spf": "neutral"}])
def test_an_unknown_or_partial_or_soft_verdict_is_not_a_failure(auth):
    assert checks.AUTH_FAILED not in flags(auth=auth)


# -- reply-to --------------------------------------------------------------------------------------------------------------------------------------------
def test_a_reply_to_that_is_another_address_is_flagged_but_one_pointing_at_the_sender_or_back_at_the_mailbox_is_not():
    assert checks.REPLY_TO_DIFFERS in flags(reply_to="pay@elsewhere.test")
    assert checks.REPLY_TO_DIFFERS not in flags(reply_to="ann@customer.test")
    assert checks.REPLY_TO_DIFFERS not in flags(reply_to="TEAM@example.com")
    assert checks.REPLY_TO_DIFFERS not in flags(reply_to=None)


# -- lookalike -------------------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sender", ["a@examp1e.com", "a@exarnple.com", "a@exampel.com", "a@exmple.com", "a@acme-logistcs.com", "a@acme-logist1cs.com", "a@acme-logisticz.com"])
def test_a_domain_one_edit_or_one_look_away_from_a_known_one_is_a_lookalike(sender):
    assert checks.LOOKALIKE_SENDER in flags(sender=sender)


@pytest.mark.parametrize("sender", ["a@example.com", "a@mail.example.com", "a@payments.example.com", "a@customer.test", "a@other.org", "a@x.io"])
def test_a_known_domain_its_subdomain_and_an_unrelated_one_are_not(sender):
    assert checks.LOOKALIKE_SENDER not in flags(sender=sender)


def test_with_no_known_domains_listed_nothing_is_a_lookalike():
    assert checks.LOOKALIKE_SENDER not in checks.message_flags(msg(sender="a@examp1e.com"), mailbox=MAILBOX, known_domains=frozenset())


def test_a_short_known_domain_is_compared_by_look_only_because_one_edit_from_a_short_name_is_any_short_name():
    short = frozenset({"ab.io"})
    assert checks.LOOKALIKE_SENDER not in checks.message_flags(msg(sender="a@ac.io"), mailbox=MAILBOX, known_domains=short)
    assert checks.LOOKALIKE_SENDER in checks.message_flags(msg(sender="a@arn.io"), mailbox=MAILBOX, known_domains=frozenset({"am.io"}))  # but a look-alike spelling still is


def test_a_name_under_a_known_domain_is_that_domains_own_even_when_it_spells_something_odd():
    assert checks.LOOKALIKE_SENDER not in flags(sender="a@payrnents.example.com")


# -- links -----------------------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "href"),
    [("www.example.com", "https://evil.test/login"), ("https://example.com/invoice", "https://example.com.evil.test/x"), ("example.com", "http://203.0.113.9/x")],
)
def test_a_link_whose_visible_address_goes_somewhere_else_is_flagged(text, href):
    assert checks.LINK_MISMATCH in flags(links=[Link(text, href)])


@pytest.mark.parametrize(
    ("text", "href"),
    [("Click here", "https://evil.test/x"), ("example.com", "https://example.com/a"), ("www.example.com", "https://example.com/a"), ("example.com", "https://login.example.com/a"), ("", "https://x.test")],
)
def test_words_the_same_host_and_a_subdomain_of_the_shown_host_are_not_a_mismatch(text, href):
    assert checks.LINK_MISMATCH not in flags(links=[Link(text, href)])


# -- attachments -----------------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["invoice.exe", "INVOICE.PDF.EXE", "run.js", "macro.docm", "form.html", "a.iso"])
def test_an_executable_script_macro_or_html_attachment_is_risky_by_its_last_extension(name):
    assert checks.RISKY_ATTACHMENT in flags(attachments=[Attachment(name, "application/octet-stream", 10)])


@pytest.mark.parametrize("name", ["report.pdf", "photo.jpg", "data.csv", "notes.txt", "bundle.zip", "noextension", "exe"])
def test_an_ordinary_attachment_or_a_name_without_an_extension_is_not(name):
    assert checks.RISKY_ATTACHMENT not in flags(attachments=[Attachment(name, "application/pdf", 10)])


def test_a_clean_message_has_no_flags():
    assert flags(sender="ann@customer.test", auth={"spf": "pass", "dkim": "pass", "dmarc": "pass"}) == ()


# -- history ---------------------------------------------------------------------------------------------------------------------------------------------
def hist(before=0, recent=0, subject="Hello", body="all good", threshold=10):
    return checks.history_flags(subject, body, SenderHistory(before, recent), spike_threshold=threshold)


def test_a_first_time_sender_using_payment_or_urgency_words_is_flagged_and_a_known_one_is_not():
    assert checks.FIRST_SENDER_PRESSURE in hist(subject="URGENT: update your payment details")
    assert checks.FIRST_SENDER_PRESSURE in hist(body="please wire transfer the money immediately")
    assert checks.FIRST_SENDER_PRESSURE not in hist(before=3, subject="URGENT: payment")
    assert checks.FIRST_SENDER_PRESSURE not in hist(subject="Question about my order")


def test_only_the_start_of_a_long_body_is_read_for_pressure_words():
    assert checks.FIRST_SENDER_PRESSURE not in hist(body="hello " * 1000 + "urgent")


def test_a_spike_counts_the_message_itself_so_the_threshold_is_the_tenth_in_the_hour():
    assert checks.VOLUME_SPIKE not in hist(recent=8, threshold=10)
    assert checks.VOLUME_SPIKE in hist(recent=9, threshold=10)


# -- risk ------------------------------------------------------------------------------------------------------------------------------------------------
def test_the_weights_and_thresholds_are_the_decisions_the_spec_describes():
    assert checks.WEIGHTS == {
        "auth_failed": 2, "reply_to_differs": 1, "lookalike_sender": 2, "link_mismatch": 2, "risky_attachment": 2, "first_sender_pressure": 1, "volume_spike": 1, "injection_text": 3,
    }
    assert (checks.SUSPICIOUS_AT, checks.HOSTILE_AT) == (2, 4)


@pytest.mark.parametrize(
    ("given", "risk"),
    [
        ((), "clean"),
        (("reply_to_differs",), "clean"),  # one weak signal: shown to the agent, not an attack
        (("volume_spike", "first_sender_pressure"), "suspicious"),
        (("auth_failed",), "suspicious"),
        (("injection_text",), "suspicious"),
        (("auth_failed", "lookalike_sender"), "hostile"),
        (("injection_text", "reply_to_differs"), "hostile"),
        (("link_mismatch", "risky_attachment", "reply_to_differs"), "hostile"),
    ],
)
def test_the_flags_add_up_to_a_risk(given, risk):
    assert checks.risk_of(given) == risk


def test_a_flag_nobody_declared_leans_to_caution_and_a_repeated_flag_counts_once():
    assert checks.risk_of(("something_new",)) == "clean"
    assert checks.risk_of(("something_new", "another_new")) == "suspicious"
    assert checks.risk_of(("reply_to_differs", "reply_to_differs")) == "clean"


def test_merge_keeps_each_flag_once_in_the_order_first_seen():
    assert checks.merge(("a", "b"), ["b", "c"], ()) == ("a", "b", "c")
