"""Who may change a tenant's knowledge base (docs/ACCESS_PATTERNS.md 169): the caller's verified roles must include one the operator named; with none named, nobody."""
import pytest

from app.core.config import Settings
from app.core.knowledge_access import may_edit_knowledge

EDITOR = {"tenant": "acme", "principal": "ada", "claims": {"roles": ["kb-editor"]}}
CUSTOMER = {"tenant": "acme", "principal": "cust-1", "claims": {"roles": []}}
NO_CLAIMS = {"tenant": "acme", "principal": "ada", "claims": {}}


def identity(roles: str) -> Settings:
    return Settings(auth_mode="identity", knowledge_editor_roles=roles)


def test_a_person_holding_a_named_role_may_edit():
    assert may_edit_knowledge(EDITOR, identity("kb-editor"))


def test_any_one_of_several_named_roles_is_enough():
    assert may_edit_knowledge(EDITOR, identity("docs-admin, kb-editor ,"))


def test_with_no_role_named_nobody_may_edit_not_even_a_person_who_holds_one():
    assert not may_edit_knowledge(EDITOR, identity(""))
    assert not may_edit_knowledge(EDITOR, identity(" , "))


@pytest.mark.parametrize("ctx", [CUSTOMER, NO_CLAIMS], ids=["a person with no role", "a token that carries no roles claim"])
def test_a_person_with_no_role_may_not_edit(ctx):
    assert not may_edit_knowledge(ctx, identity("kb-editor"))


def test_another_role_is_not_an_editor_role():
    """A team role (an approver of the support domain, the mail runner) answers pauses and reads the team's mail; it does not carry the right to rewrite the documents."""
    approver = {"tenant": "acme", "principal": "maya", "claims": {"roles": ["support-approver", "mail-runner"]}}

    assert not may_edit_knowledge(approver, identity("kb-editor"))


def test_roles_are_compared_character_for_character():
    assert not may_edit_knowledge(EDITOR, identity("KB-Editor"))
    assert not may_edit_knowledge(EDITOR, identity("kb-edit"))


def test_header_mode_has_no_verified_identity_so_it_is_not_gated():
    """The caller names their own tenant and no role ever arrives: there is nothing to gate on, and the whole API is open there (a development and test mode)."""
    assert may_edit_knowledge(CUSTOMER, Settings(auth_mode="headers", knowledge_editor_roles=""))
    assert may_edit_knowledge(NO_CLAIMS, Settings(auth_mode="headers", knowledge_editor_roles="kb-editor"))


def test_the_default_setting_names_nobody():
    assert Settings().knowledge_editor_roles == ""
