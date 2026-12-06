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
        domain: str = "inbox", rules: AccessRules = RULES, conversation_shared: bool = False):
    return decide(
        action, caller_tenant=tenant, caller_principal=caller, caller_roles=frozenset(roles), owner_tenant=owner_tenant, owner_principal=owner, domain=domain, rules=rules,
        conversation_shared=conversation_shared,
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
    assert imported <= {"__future__", "collections.abc", "dataclasses", "enum", "typing", "app.core.config"}, imported


# --- roles for one domain (each team answers for its own) -----------------------------------------------------------------------------------------------

TEAMS = AccessRules(
    domains=frozenset({"inbox", "ops"}),
    domain_reader_roles={"inbox": frozenset({"mail-reader"})},
    domain_approver_roles={"inbox": frozenset({"mail-approver"}), "ops": frozenset({"oncall"})},
)


def test_a_role_named_for_one_domain_counts_only_there():
    assert ask(Action.RESUME, roles=("mail-approver",), domain="inbox", rules=TEAMS).allowed
    assert not ask(Action.READ, roles=("mail-approver",), domain="ops", rules=TEAMS).allowed, "the mail team's approver opens nothing in the on-call team's domain"
    assert ask(Action.RESUME, roles=("oncall",), domain="ops", rules=TEAMS).allowed
    assert not ask(Action.READ, roles=("oncall",), domain="inbox", rules=TEAMS).allowed


def test_a_reader_of_one_domain_is_not_a_reader_of_another():
    assert ask(Action.READ, roles=("mail-reader",), domain="inbox", rules=TEAMS).basis == "reader"
    assert not ask(Action.READ, roles=("mail-reader",), domain="ops", rules=TEAMS).allowed


def test_a_bare_role_still_counts_in_every_shared_domain_and_adds_to_a_domains_own():
    both = AccessRules(domains=frozenset({"inbox", "ops"}), approver_roles=frozenset({"admin"}), domain_approver_roles={"ops": frozenset({"oncall"})})
    assert ask(Action.RESUME, roles=("admin",), domain="inbox", rules=both).allowed and ask(Action.RESUME, roles=("admin",), domain="ops", rules=both).allowed
    assert ask(Action.RESUME, roles=("oncall",), domain="ops", rules=both).allowed and not ask(Action.READ, roles=("oncall",), domain="inbox", rules=both).allowed


def test_a_domain_that_is_listed_but_has_no_role_is_not_shared():
    """`ops` is listed and a role is named for `inbox` only: nothing opens `ops`, and it does not count as shared (so a turn there marks nobody else's row)."""
    only_inbox = AccessRules(domains=frozenset({"inbox", "ops"}), domain_approver_roles={"inbox": frozenset({"mail-approver"})})
    assert only_inbox.shares("inbox") and not only_inbox.shares("ops")
    assert not ask(Action.READ, roles=("mail-approver",), domain="ops", rules=only_inbox).allowed


def test_a_role_for_a_domain_that_is_not_listed_shares_nothing():
    """The per-domain entry names who; `SHARED_SESSION_DOMAINS` still says what. Both are needed, as before."""
    unlisted = AccessRules(domains=frozenset({"inbox"}), domain_approver_roles={"ops": frozenset({"oncall"})})
    assert not unlisted.shares("ops") and not ask(Action.READ, roles=("oncall",), domain="ops", rules=unlisted).allowed


@pytest.mark.parametrize(
    ("raw", "everywhere", "per_domain"),
    [
        ("a,b", {"a", "b"}, {}),
        ("inbox=a|b,ops=c", set(), {"inbox": {"a", "b"}, "ops": {"c"}}),
        (" admin , inbox = a | b ", {"admin"}, {"inbox": {"a", "b"}}),
        ("inbox=a,inbox=b", set(), {"inbox": {"a", "b"}}),
        ("inbox=,=a,=,inbox=|", set(), {}),
        ("", set(), {}),
    ],
    ids=["bare", "per domain", "spaces", "a domain twice", "half-written entries grant nothing", "empty"],
)
def test_the_per_domain_setting_is_read_without_surprises(raw, everywhere, per_domain):
    rules = AccessRules.from_settings(Settings(shared_session_domains="inbox,ops", shared_session_approver_roles=raw))
    assert rules.approver_roles == everywhere
    assert {domain: set(named) for domain, named in rules.domain_approver_roles.items()} == per_domain


# --- a domain shared only for system runs (specs/032) --------------------------------------------------------------------------------------------------

FLAGGED = AccessRules(flagged_domains=frozenset({"support"}), reader_roles=frozenset({"mail-reader"}), approver_roles=frozenset({"mail-approver"}))


@pytest.mark.parametrize(
    ("roles", "action", "allowed"),
    [
        (("mail-approver",), Action.READ, True),
        (("mail-approver",), Action.SEND, True),
        (("mail-approver",), Action.RESUME, True),
        (("mail-approver",), Action.CANCEL, True),
        (("mail-approver",), Action.DELETE, False),
        (("mail-reader",), Action.READ, True),
        (("mail-reader",), Action.SEND, False),
        (("mail-reader",), Action.RESUME, False),
        ((), Action.READ, False),
        (("other",), Action.READ, False),
    ],
)
def test_a_conversation_created_as_the_teams_is_opened_by_role_in_a_domain_shared_only_for_runs(roles, action, allowed):
    assert ask(action, roles=roles, rules=FLAGGED, domain="support", conversation_shared=True).allowed is allowed


@pytest.mark.parametrize("action", list(Action))
def test_a_persons_own_conversation_in_the_same_domain_stays_private_whatever_role_the_caller_has(action):
    """`support` is a domain system runs start in, and its people still chat privately there: the flag, set at creation, is what opens a conversation, not the domain."""
    decision = ask(action, roles=("mail-approver",), rules=FLAGGED, domain="support", conversation_shared=False)

    assert not decision.allowed and decision.reason == "not_shared"


@pytest.mark.parametrize("domain", ["sales", "ecorp"])
def test_the_flag_alone_opens_nothing_in_a_domain_the_operator_did_not_name_for_runs(domain):
    """A forged or stale flag on a row in some other domain is worth nothing: the domain has to be named too."""
    assert not ask(Action.READ, roles=("mail-approver",), rules=FLAGGED, domain=domain, conversation_shared=True).allowed


def test_a_role_named_for_another_domain_does_not_open_a_flagged_conversation_here():
    per_domain = AccessRules(flagged_domains=frozenset({"support", "ops"}), domain_approver_roles={"ops": frozenset({"oncall"})})

    assert ask(Action.READ, roles=("oncall",), rules=per_domain, domain="ops", conversation_shared=True).allowed
    assert not ask(Action.READ, roles=("oncall",), rules=per_domain, domain="support", conversation_shared=True).allowed


def test_the_owner_of_a_team_conversation_is_still_its_owner_and_a_tenant_still_fences_it():
    assert ask(Action.DELETE, caller="svc-mail", owner="svc-mail", rules=FLAGGED, domain="support", conversation_shared=True).allowed
    assert not ask(Action.READ, roles=("mail-approver",), tenant="evil-co", rules=FLAGGED, domain="support", conversation_shared=True).allowed


def test_a_domain_shared_as_a_whole_still_opens_every_conversation_in_it():
    assert ask(Action.READ, roles=("mail-reader",), rules=RULES, domain="inbox", conversation_shared=False).allowed


def test_the_rules_say_which_kind_of_sharing_a_domain_has():
    both = AccessRules(
        domains=frozenset({"inbox"}), flagged_domains=frozenset({"support"}), reader_roles=frozenset({"r"}),
    )

    assert (both.shares("inbox"), both.may_share("inbox")) == (True, True)
    assert (both.shares("support"), both.may_share("support")) == (False, True), "the domain is not shared as a whole, only for the team's own conversations"
    assert (both.shares("sales"), both.may_share("sales")) == (False, False)
    assert both.opens("support", conversation_shared=True) and not both.opens("support", conversation_shared=False)


def test_roles_with_no_domain_of_either_kind_share_nothing():
    assert not AccessRules(reader_roles=frozenset({"r"}), approver_roles=frozenset({"a"})).enabled
    assert not AccessRules(flagged_domains=frozenset({"support"})).enabled, "a domain with no role named is not shared either"
    assert AccessRules(flagged_domains=frozenset({"support"}), reader_roles=frozenset({"r"})).enabled


def test_the_operators_system_run_domains_become_the_flagged_ones():
    rules = AccessRules.from_settings(Settings(_env_file=None, system_run_domains="support, ops", shared_session_approver_roles="lead"))

    assert rules.flagged_domains == {"support", "ops"} and rules.domains == frozenset()
