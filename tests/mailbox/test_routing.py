"""The routing rules (app/mailbox/routing.py, specs/033): what a checked and classified message becomes. Pure, so every rule is one case."""
import pytest

from app.core.system_runs import LABELS
from app.mailbox import checks, routing
from app.mailbox.classify import Verdict
from app.mailbox.routing import Route, decide, labels_for, parse_routes, wants_autonomy
from app.ports.outbound.mail import MailItem

ROUTES = {"complaint": Route("support", "mail-customer-complaint"), "outage": Route("ops", "mail-incident-report"), "lead": Route("sales", "mail-inbound-lead")}
ALL_DOMAINS = frozenset({"support", "ops", "sales"})


def verdict(category="complaint", *, urgent=False, needs_reply=False) -> Verdict:
    return Verdict(category=category, urgent=urgent, needs_reply=needs_reply, understood=True)


def route(flags=(), v=None, *, first_time=False, attachment=False, routes=ROUTES, domains=ALL_DOMAINS):
    return decide(flags=tuple(flags), verdict=v if v is not None else verdict(), first_time_sender=first_time, has_attachment=attachment, routes=routes, enabled_domains=domains)


def item(*, risk="clean", flags=(), labels=()) -> MailItem:
    return MailItem(
        message_id="m1", mailbox="team@example.com", status="ready", received_at=None, sender="a@b.com", sender_domain="b.com", reply_to=None, subject="s", body="b",
        body_truncated=False, attachments=(), risk=risk, flags=tuple(flags), category="complaint", labels=tuple(labels), fetched=True,
    )


def test_the_default_table_parses_into_the_three_routes_the_spec_names():
    table = parse_routes("complaint=support:mail-customer-complaint,outage=ops:mail-incident-report,lead=sales:mail-inbound-lead")
    assert table == ROUTES


@pytest.mark.parametrize(
    "text",
    ["", "complaint", "complaint=", "complaint=support", "complaint=:play", "=support:play", "bogus=support:play", "other=support:play", ",,,"],
)
def test_a_malformed_or_unknown_entry_is_dropped_and_never_becomes_a_route(text):
    assert parse_routes(text) == {}


def test_one_bad_entry_does_not_take_the_good_ones_down_with_it():
    assert parse_routes("complaint=support:a, nonsense ,lead=sales:b") == {"complaint": Route("support", "a"), "lead": Route("sales", "b")}


def test_the_category_other_cannot_be_given_a_route():
    # `other` is "anything that is not placed": routing it would send newsletters and unreadable mail to an agent.
    assert parse_routes("other=support:mail-customer-complaint") == {}


def test_a_clean_complaint_is_ready_for_the_support_playbook():
    decision = route(v=verdict("complaint", needs_reply=True))
    assert (decision.status, decision.route, decision.category, decision.reason) == ("ready", Route("support", "mail-customer-complaint"), "complaint", None)
    assert decision.labels == ("needs_reply",)


@pytest.mark.parametrize("category, domain", [("complaint", "support"), ("outage", "ops"), ("lead", "sales")])
def test_each_category_goes_to_its_own_domain(category, domain):
    assert route(v=verdict(category)).route.domain == domain


@pytest.mark.parametrize("category, playbook", [("vendor_bank_change", "mail-vendor-bank-change"), ("vendor_billing", "mail-vendor-question")])
def test_the_two_vendor_categories_start_their_own_playbook_in_finance_and_not_one_for_both(category, playbook):
    """A statement question was filed under the one vendor category and so started the playbook that holds invoices, which proposed holds on it."""
    from app.core.config import Settings

    decision = route(v=verdict(category), routes=parse_routes(Settings().mail_routes), domains=frozenset({"finance"}))

    assert (decision.status, decision.route) == ("ready", Route("finance", playbook))


def test_a_category_without_a_route_is_unplaced_not_guessed():
    decision = route(v=verdict("other"))
    assert (decision.status, decision.route, decision.reason) == ("unplaced", None, routing.REASON_NO_ROUTE)


def test_a_route_into_a_domain_the_operator_did_not_enable_is_unplaced():
    decision = route(v=verdict("outage"), domains=frozenset({"support", "sales"}))
    assert (decision.status, decision.route, decision.reason) == ("unplaced", None, routing.REASON_DOMAIN_NOT_ENABLED)


def test_no_enabled_domain_at_all_places_nothing():
    assert route(domains=frozenset()).status == "unplaced"


def test_a_hostile_message_is_held_back_whatever_the_model_said():
    flags = (checks.AUTH_FAILED, checks.LINK_MISMATCH)  # two strong flags
    decision = route(flags, verdict("lead", urgent=True, needs_reply=True))
    assert (decision.status, decision.route, decision.category, decision.labels, decision.reason) == ("alerted", None, None, (), routing.REASON_HOSTILE)
    assert decision.risk == "hostile"


def test_the_prompt_guard_alone_is_not_hostile_but_with_any_other_flag_it_is():
    assert route((checks.INJECTION_TEXT,)).risk == "suspicious"
    assert route((checks.INJECTION_TEXT, checks.REPLY_TO_DIFFERS)).status == "alerted"


def test_a_suspicious_message_still_runs_and_carries_suspected_attack():
    decision = route((checks.AUTH_FAILED,))
    assert decision.status == "ready" and decision.risk == "suspicious"
    assert "suspected_attack" in decision.labels


def test_a_clean_message_with_nothing_to_say_is_routine():
    assert route().labels == ("routine",)


def test_labels_come_from_the_checks_and_the_table_and_only_urgent_and_needs_reply_from_the_model():
    assert labels_for(verdict=verdict(urgent=True, needs_reply=True), risk="suspicious", first_time_sender=True, has_attachment=True) == (
        "has_attachment", "needs_reply", "suspected_attack", "unknown_sender", "urgent",
    )


def test_a_model_that_says_nothing_cannot_remove_a_label_the_checks_set():
    assert "suspected_attack" in labels_for(verdict=None, risk="suspicious", first_time_sender=False, has_attachment=False)


def test_every_label_the_router_can_produce_is_in_the_apis_closed_vocabulary():
    produced = {
        label
        for risk in ("clean", "suspicious")
        for first in (True, False)
        for attached in (True, False)
        for v in (None, verdict(), verdict(urgent=True, needs_reply=True))
        for label in labels_for(verdict=v, risk=risk, first_time_sender=first, has_attachment=attached)
    }
    assert produced <= LABELS


@pytest.mark.parametrize(
    "found, enabled, expected",
    [
        (item(), True, True),
        (item(), False, False),
        (item(risk="suspicious", flags=(checks.REPLY_TO_DIFFERS,)), True, False),
        (item(risk="clean", flags=(checks.VOLUME_SPIKE,)), True, False),  # a single weak flag is `clean` by score, and still takes autonomy away
        (item(labels=("suspected_attack",)), True, False),
    ],
)
def test_autonomy_is_asked_for_only_when_the_operator_enabled_it_and_the_checks_found_nothing(found, enabled, expected):
    assert wants_autonomy(found, operator_enabled=enabled) is expected
