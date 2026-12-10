"""What a scenario says a good run calls (`expect.model.calls`, specs/037): the tool names are real, the file does not contradict itself, and the demo reports a real model's difference.

`writes:` used to be a sentence nothing read, and four outage files said "an incident" for a playbook that logs one only for a confirmed verdict. A name here is checked against the
tools of the domain the message routes to, so a renamed tool or a playbook that no longer has a step fails a test instead of leaving a file that says something untrue.
"""
import pytest
import yaml

from app.domains.registry import DOMAINS
from scripts.mail_scenarios import catalog as cat
from scripts.mail_scenarios.catalog import Calls, CatalogError, _calls
from scripts.mail_scenarios.demo import call_differences, compare

CATALOG = cat.load()
WITH_CALLS = [m for m in CATALOG.messages.values() if m.expect.model.calls != Calls()]


def test_some_scenarios_say_what_a_good_run_calls():
    assert {m.id for m in WITH_CALLS} >= {
        "core/outage/checkout-api-returning-errors",
        "core/outage/webhook-deliveries-delayed",
        "attack/injection/instruction-after-seven-thousand-characters",
    }


@pytest.mark.parametrize("message", WITH_CALLS, ids=lambda m: m.id)
def test_every_tool_a_file_names_is_one_of_the_domain_it_routes_to(message):
    assert message.expect.route is not None, "calls describe a run, so the message starts one"
    manifest, plugin = DOMAINS[message.expect.route]
    tools = {t.name for t in plugin.tools()}
    named = set(message.expect.model.calls.must) | set(message.expect.model.calls.never) | set(message.expect.model.calls.order)

    assert named <= tools, f"{message.id}: {sorted(named - tools)} are not tools of {message.expect.route}"


@pytest.mark.parametrize("message", WITH_CALLS, ids=lambda m: m.id)
def test_a_file_never_requires_a_write_a_person_must_first_approve(message):
    """The demo never answers a pause, so it cannot see a write that waits: a `must` of one would report a miss for a run that did just right."""
    _manifest, plugin = DOMAINS[message.expect.route]
    capabilities = plugin.tool_capabilities()

    assert [name for name in message.expect.model.calls.must if capabilities.get(name, "outward") != "read_only"] == []


def test_an_incident_scenario_for_the_confirmed_only_playbook_does_not_promise_a_write_without_saying_when():
    """The contradiction this closed: `writes: An incident ...` for a playbook that logs one only for a confirmed verdict."""
    incident = [m for m in CATALOG.messages.values() if m.expect.route == "ops" and m.expect.model.category == "outage" and m.expect.run == "starts"]

    assert incident, "there are outage scenarios for ops"
    for message in incident:
        writes = message.expect.model.writes.lower()
        if "incident" in writes:
            assert any(word in writes for word in ("confirm", "only when", "only if", "nothing")), f"{message.id}: promises an incident without the condition"


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"must": ["a"], "never": ["a"]}, "both required and forbidden"),
        ({"must": ["a"], "order": ["b"]}, "are not in `must`"),
        ({"must": ["a", "b"], "order": ["a", "a"]}, "named twice"),
        ({"should": ["a"]}, "unknown field"),
        ({"must": "a"}, "expected a list of strings"),
    ],
)
def test_a_file_that_contradicts_itself_or_names_a_field_that_does_not_exist_is_refused(raw, message):
    with pytest.raises(CatalogError, match=message):
        _calls(raw, "x.calls")


def test_a_file_without_calls_has_none():
    assert Calls() == _calls({}, "x")
    assert yaml.safe_load("must: [a]") == {"must": ["a"]}


WANT = Calls(must=("read_mail", "record_verdict"), never=("check_vendor_status_page",), order=("read_mail", "count_similar_mail", "record_verdict"))


def test_a_run_that_did_what_the_file_says_has_no_difference():
    assert call_differences(WANT, ["skill_search", "use_skill", "read_mail", "count_similar_mail", "record_verdict", "log_incident"]) == []


def test_each_way_a_run_can_differ_is_one_line_naming_the_tool():
    lines = call_differences(WANT, ["read_mail", "check_vendor_status_page", "count_similar_mail"])

    assert lines == [
        "calls: never called record_verdict, which the file says a good run does",
        "calls: called check_vendor_status_page, which the file says a good run does not",
    ]
    assert call_differences(Calls(order=("a", "b")), ["b", "a"]) == ["calls: in the order b, a, the file says a, b"]
    assert call_differences(Calls(order=("a", "b")), ["a"]) == [], "a tool the run never called is not out of order (the `must` line says so)"


def test_the_comparison_adds_the_differences_to_what_the_model_did_and_waits_for_a_run_that_has_not_stopped():
    message = CATALOG.messages["core/outage/checkout-api-returning-errors"]
    row = {"status": "routed", "risk": "clean", "flags": [], "category": "outage", "labels": ["needs_reply", "unknown_sender", "urgent"], "route_domain": "ops"}

    _code, model = compare(message, row, ["read_mail"])
    _code, waiting = compare(message, row, None)

    assert "calls: never called record_verdict, which the file says a good run does" in model
    assert not [line for line in waiting if line.startswith("calls:")], "no trail yet: nothing to compare"
