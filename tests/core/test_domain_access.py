"""Which domains a person may open (docs/ACCESS_PATTERNS.md 172).

A customer-facing domain makes a tenant's people two kinds. The rule is one pure function of the audience, the verified roles and the settings, and its three open cases (no staff
role named, header mode, a registered platform's user) are each pinned, because each is open on purpose and another mechanism decides there."""
import re
from pathlib import Path

import pytest

from app.agent.graph import autonomy
from app.core import system_runs
from app.core.config import Settings
from app.core.domain_access import (
    PLATFORM_ID_SEPARATOR,
    is_enabled,
    is_platform_user,
    is_staff,
    may_open_domain,
)

STAFF = {"tenant": "acme", "principal": "maya", "claims": {"roles": ["staff"]}}
CUSTOMER = {"tenant": "acme", "principal": "cust-1", "claims": {"roles": ["customer"]}}
NO_ROLES = {"tenant": "acme", "principal": "cust-2", "claims": {}}
PLATFORM_USER = {"tenant": "paperclip~acme", "principal": "paperclip~u1", "claims": {}}


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, **{"auth_mode": "identity", "staff_roles": "staff", **overrides})


@pytest.mark.parametrize("ctx", [STAFF, CUSTOMER, NO_ROLES])
def test_a_customer_facing_domain_is_open_to_any_signed_in_person(ctx):
    assert may_open_domain("public", ctx, settings())


def test_a_staff_domain_needs_a_staff_role():
    s = settings()

    assert may_open_domain("staff", STAFF, s)
    assert not may_open_domain("staff", CUSTOMER, s)
    assert not may_open_domain("staff", NO_ROLES, s)


def test_with_no_staff_role_named_nothing_changes_for_a_deployment_without_customers():
    assert may_open_domain("staff", NO_ROLES, settings(staff_roles=""))


def test_header_mode_has_no_verified_identity_so_it_is_not_gated():
    assert may_open_domain("staff", NO_ROLES, settings(auth_mode="headers"))


def test_a_registered_platforms_user_is_limited_by_the_front_door_not_here():
    assert may_open_domain("staff", PLATFORM_USER, settings())


def test_a_role_must_match_character_for_character():
    assert not may_open_domain("staff", {**STAFF, "claims": {"roles": ["Staff"]}}, settings())
    assert not may_open_domain("staff", {**STAFF, "claims": {"roles": ["staff-assistant"]}}, settings())


def test_staff_is_the_same_question_for_the_routes_that_are_about_the_tenant():
    assert is_staff(STAFF, settings()) and not is_staff(CUSTOMER, settings())


def test_the_platform_separator_is_the_one_the_front_door_and_the_rest_of_the_app_use():
    go = (Path(__file__).resolve().parents[2] / "services/authlimit/internal/extjwt/registry.go").read_text(encoding="utf-8")

    assert re.search(r'PlatformSeparator = "(.)"', go).group(1) == PLATFORM_ID_SEPARATOR
    assert PLATFORM_ID_SEPARATOR == autonomy.PLATFORM_ID_SEPARATOR == system_runs._PLATFORM_ID_SEPARATOR
    assert is_platform_user(PLATFORM_USER) and not is_platform_user(STAFF)


@pytest.mark.parametrize(("enabled", "name", "shown"), [("", "ecorp", True), ("finance", "finance", True), ("finance", "ecorp", False), (" finance , ops ", "ops", True), (",", "ecorp", True)])
def test_a_domain_is_shown_when_nothing_is_enabled_by_name_or_when_it_is_named(enabled, name, shown):
    assert is_enabled(name, settings(enabled_domains=enabled)) is shown
