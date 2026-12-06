"""Who may do what to a conversation that is not theirs (specs/031, docs/ACCESS_PATTERNS.md 140 to 142): the whole rule, one table.

`decide` is pure, so the matrix is exhaustive: every action, for every kind of caller, with the feature off, on, and half-written. A cell that is not
listed as allowed is a refusal, and this file is where a new action or role would have to be added deliberately."""
import ast
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.session_access import AccessRules, Action, decide

RULES = AccessRules(
    domains=frozenset({"inbox"}),
    reader_roles=frozenset({"mail-reader"}),
    approver_roles=frozenset({"mail-approver"}),
)
CONTINUE = AccessRules(domains=RULES.domains, reader_roles=RULES.reader_roles, approver_roles=RULES.approver_roles, readers_can_continue=True)


def ask(action: Action, *, roles: tuple[str, ...] = (), caller: str = "bob", owner: str = "alice", tenant: str = "acme", owner_tenant: str = "acme",
        domain: str = "inbox", rules: AccessRules = RULES):
    return decide(
        action, caller_tenant=tenant, caller_principal=caller, caller_roles=frozenset(roles), owner_tenant=owner_tenant, owner_principal=owner, domain=domain, rules=rules,
    )


# What each kind of caller may do in a shared domain: (action -> allowed). The owner and the approver are listed in full; a reader depends on the switch.
MATRIX = {
    "owner": {Action.READ: True, Action.SEND: True, Action.RESUME: True, Action.CANCEL: True, Action.DELETE: True},
    "approver": {Action.READ: True, Action.SEND: True, Action.RESUME: True, Action.CANCEL: True, Action.DELETE: False},
    "reader": {Action.READ: True, Action.SEND: False, Action.RESUME: False, Action.CANCEL: False, Action.DELETE: False},
    "reader_may_continue": {Action.READ: True, Action.SEND: True, Action.RESUME: False, Action.CANCEL: False, Action.DELETE: False},
    "no_role": {Action.READ: False, Action.SEND: False, Action.RESUME: False, Action.CANCEL: False, Action.DELETE: False},
}


@pytest.mark.parametrize("action", list(Action))
@pytest.mark.parametrize("kind", list(MATRIX))
def test_every_action_for_every_kind_of_caller(kind, action):
    caller, roles, rules = {
        "owner": ("alice", (), RULES),
        "approver": ("bob", ("mail-approver",), RULES),
        "reader": ("bob", ("mail-reader",), RULES),
        "reader_may_continue": ("bob", ("mail-reader",), CONTINUE),
        "no_role": ("bob", ("some-other-role",), RULES),
    }[kind]

    decision = ask(action, caller=caller, roles=roles, rules=rules)

    assert decision.allowed is MATRIX[kind][action], f"{kind} / {action}: {decision}"


def test_approving_is_never_what_the_continue_switch_grants():
    """The switch widens `send` for readers and nothing else: a reader never answers or cancels, whatever the switch says."""
    for action in (Action.RESUME, Action.CANCEL, Action.DELETE):
        assert not ask(action, roles=("mail-reader",), rules=CONTINUE).allowed


def test_an_approver_holds_every_right_a_reader_does_and_a_person_with_both_roles_is_an_approver():
    both = ask(Action.RESUME, roles=("mail-reader", "mail-approver"))
    assert both.allowed and both.basis == "approver"
    for action in (Action.READ, Action.SEND):
        assert ask(action, roles=("mail-approver",)).allowed


def test_the_basis_says_why_so_the_log_can():
    assert ask(Action.READ, caller="alice").basis == "owner"
    assert ask(Action.READ, roles=("mail-approver",)).basis == "approver"
    assert ask(Action.READ, roles=("mail-reader",)).basis == "reader"
    assert ask(Action.READ).basis == "denied"


def test_nothing_is_shared_outside_a_declared_domain():
    """A role means nothing in a domain the operator did not list: a person's own conversations stay theirs."""
    for domain in ("support", "ecorp", ""):
        for action in Action:
            assert not ask(action, roles=("mail-approver", "mail-reader"), domain=domain).allowed
    assert ask(Action.DELETE, caller="alice", domain="support").allowed, "the owner is the owner in every domain"


def test_a_role_never_reaches_across_a_tenant():
    for action in Action:
        assert not ask(action, roles=("mail-approver",), tenant="other-co").allowed
        assert not ask(action, roles=("mail-approver",), caller="alice", tenant="other-co").allowed, "the same person id in another tenant is not the owner"


def test_deleting_is_the_owners_alone_even_for_an_approver():
    decision = ask(Action.DELETE, roles=("mail-approver",))
    assert not decision.allowed and decision.reason == "owner_only"


@pytest.mark.parametrize(
    "rules",
    [
        AccessRules(),
        AccessRules(domains=frozenset({"inbox"})),
        AccessRules(reader_roles=frozenset({"mail-reader"}), approver_roles=frozenset({"mail-approver"})),
    ],
    ids=["nothing", "a domain and no role", "roles and no domain"],
)
def test_a_half_written_setting_shares_nothing(rules):
    assert not rules.enabled
    for action in Action:
        assert not ask(action, roles=("mail-approver", "mail-reader"), rules=rules).allowed


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"caller": ""}, "malformed"),
        ({"owner": ""}, "malformed"),
        ({"tenant": ""}, "malformed"),
        ({"owner_tenant": ""}, "malformed"),
    ],
)
def test_an_empty_id_is_a_refusal_even_when_it_matches_the_other(kwargs, reason):
    decision = ask(Action.READ, roles=("mail-approver",), **kwargs)
    assert not decision.allowed and decision.reason == reason
    assert not ask(Action.READ, caller="", owner="", roles=("mail-approver",)).allowed, "two empty ids are not 'the same person'"


def test_a_role_is_matched_exactly():
    for near in ("Mail-Approver", "mail-approver ", " mail-approver", "mail-approve", "mail-approver2", "approver", ""):
        assert not ask(Action.RESUME, roles=(near,)).allowed, near


def test_the_settings_become_rules_without_surprises():
    s = Settings(shared_session_domains=" inbox , ,support", shared_session_reader_roles="a,b", shared_session_approver_roles=" c ", shared_session_readers_can_continue=True)
    rules = AccessRules.from_settings(s)
    assert rules.domains == {"inbox", "support"} and rules.reader_roles == {"a", "b"} and rules.approver_roles == {"c"} and rules.readers_can_continue
    off = AccessRules.from_settings(Settings())
    assert not off.enabled and not off.readers_can_continue, "the defaults share nothing and keep readers read-only"


def test_the_rule_stays_pure():
    """No I/O, no clock, no randomness, no request: the module may import only the language's own helpers and the settings type (it is why it cannot fail open on a blip)."""
    source = Path("app/core/session_access.py").read_text(encoding="utf-8")
    imported = {n.module for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom) and n.module} | {
        a.name for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Import) for a in n.names
    }
    assert imported <= {"__future__", "dataclasses", "enum", "typing", "app.core.config"}, imported
