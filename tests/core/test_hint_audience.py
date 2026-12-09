"""A turn hint reaches a person exactly when they may read the conversation (specs/035, docs/RUNTIME_PATTERNS.md 168).

`app/core/hint_audience.py` splits `session_access.decide(READ)` in two so that nothing is checked per reader per event. The risk in splitting it is that the two halves drift
from the rule they came from, so the first test runs both over every combination and requires the same answer.
"""
import itertools

import pytest

from app.core import hint_audience as audience
from app.core.session_access import AccessRules, Action, decide

RULE_SETS = {
    "nothing shared": AccessRules(),
    "a domain shared as a whole": AccessRules(domains=frozenset({"inbox"}), reader_roles=frozenset({"reader"}), approver_roles=frozenset({"approver"})),
    "system runs only": AccessRules(flagged_domains=frozenset({"ops"}), reader_roles=frozenset({"reader"}), approver_roles=frozenset({"approver"})),
    "roles per domain": AccessRules(
        domains=frozenset({"inbox", "ops"}),
        domain_reader_roles={"inbox": frozenset({"inbox-reader"})},
        domain_approver_roles={"ops": frozenset({"ops-approver"})},
    ),
    "a domain with no role named": AccessRules(domains=frozenset({"inbox"})),
    "roles with no domain named": AccessRules(reader_roles=frozenset({"reader"})),
}
ROLE_SETS = [frozenset(), frozenset({"reader"}), frozenset({"approver"}), frozenset({"reader", "approver"}), frozenset({"inbox-reader"}), frozenset({"ops-approver"}), frozenset({"stranger"})]
DOMAINS = ["inbox", "ops", "support"]
CASES = list(itertools.product(RULE_SETS, DOMAINS, [True, False], ["alice", "bob"], ["t1", "t2"], ROLE_SETS))


@pytest.mark.parametrize("rules_name", list(RULE_SETS))
def test_a_hint_reaches_a_person_exactly_when_they_may_read_the_conversation(rules_name):
    rules = RULE_SETS[rules_name]
    for _, domain, shared, listener, listener_tenant, roles in (c for c in CASES if c[0] == rules_name):
        sent = set(audience.publish_channels(rules, tenant="t1", domain=domain, owner="alice", conversation_shared=shared))
        heard = set(
            audience.listen_channels(rules, tenant=listener_tenant, principal=listener, roles=roles, candidate_domains=audience.candidate_domains(rules))
        )
        may_read = decide(
            Action.READ,
            caller_tenant=listener_tenant,
            caller_principal=listener,
            caller_roles=roles,
            owner_tenant="t1",
            owner_principal="alice",
            domain=domain,
            rules=rules,
            conversation_shared=shared,
        ).allowed

        assert bool(sent & heard) is may_read, (rules_name, domain, shared, listener, listener_tenant, sorted(roles))


def test_the_exhaustive_check_covers_both_answers():
    # A matrix that only ever said yes (or only no) would pass the test above for the wrong reason.
    answers = {
        bool(
            set(audience.publish_channels(RULE_SETS[n], tenant="t1", domain=d, owner="alice", conversation_shared=s))
            & set(audience.listen_channels(RULE_SETS[n], tenant=lt, principal=p, roles=r, candidate_domains=audience.candidate_domains(RULE_SETS[n])))
        )
        for n, d, s, p, lt, r in CASES
    }

    assert answers == {True, False}


def test_a_system_run_in_a_flagged_domain_reaches_the_team_but_a_persons_own_conversation_there_does_not():
    rules = RULE_SETS["system runs only"]
    team = {"reader"}

    run = audience.publish_channels(rules, tenant="t", domain="ops", owner="service", conversation_shared=True)
    own = audience.publish_channels(rules, tenant="t", domain="ops", owner="alice", conversation_shared=False)
    heard = audience.listen_channels(rules, tenant="t", principal="bob", roles=frozenset(team), candidate_domains=audience.candidate_domains(rules))

    assert set(run) & set(heard)
    assert not set(own) & set(heard)


def test_an_id_that_holds_a_separator_cannot_name_another_persons_channel():
    assert audience.person_channel("a", "b:c") != audience.person_channel("a:b", "c")
    assert audience.person_channel("a", "b") != audience.domain_channel("a", "b")  # a person named like a domain is not that domain's team
    assert audience.person_channel("t1", "x") != audience.person_channel("t2", "x")


def test_no_tenant_person_or_domain_is_written_into_a_channel_name():
    names = [audience.person_channel("acme-corp", "alice@example.com"), audience.domain_channel("acme-corp", "inbox")]

    assert not any(word in name for name in names for word in ("acme", "alice", "example", "inbox"))


@pytest.mark.parametrize("missing", ["tenant", "domain", "owner"])
def test_a_hint_about_a_conversation_with_a_missing_id_goes_nowhere(missing):
    ids = {"tenant": "t", "domain": "ops", "owner": "alice", "conversation_shared": True}
    ids[missing] = ""

    assert audience.publish_channels(RULE_SETS["system runs only"], **ids) == []  # type: ignore[arg-type]  # the dict mixes str and bool by design


@pytest.mark.parametrize(("tenant", "principal"), [("", "bob"), ("t", "")])
def test_a_listener_with_a_missing_id_hears_nothing(tenant, principal):
    rules = RULE_SETS["system runs only"]

    assert audience.listen_channels(rules, tenant=tenant, principal=principal, roles=frozenset({"reader"}), candidate_domains=audience.candidate_domains(rules)) == []
