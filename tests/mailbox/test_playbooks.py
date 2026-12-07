"""The default route table (`MAIL_ROUTES`) and the playbooks it names agree (specs/033): a route into a skill the domain does not have would start a run the API refuses (422) for
every message of that kind, and a playbook that names a tool its domain lacks cannot be followed."""
from app.agent.tools.skill_catalog import load_skills
from app.core.config import Settings
from app.core.system_runs import valid_playbook
from app.domains.registry import DOMAINS
from app.domains.shared.mail_tools import MAIL_TOOLS
from app.mailbox.routing import parse_routes


def _tools_of(domain: str) -> set[str]:
    manifest, plugin = DOMAINS[domain]
    return set(manifest.allowed_tools) or {tool.name for tool in plugin.tools()}


def test_every_default_route_names_a_skill_its_domain_owns_and_a_name_the_api_accepts():
    skills = load_skills()
    routes = parse_routes(Settings().mail_routes)
    assert set(routes) == {"complaint", "outage", "lead"}
    for category, route in routes.items():
        assert route.domain in DOMAINS, category
        assert valid_playbook(route.playbook), route
        assert route.playbook in skills, route
        assert skills[route.playbook].domains == (route.domain,), f"{route.playbook} must belong to {route.domain} alone"


def test_every_domain_a_default_route_goes_to_has_both_mail_tools():
    for route in parse_routes(Settings().mail_routes).values():
        assert set(MAIL_TOOLS) <= _tools_of(route.domain), route.domain


def test_each_playbook_starts_by_reading_the_item():
    skills = load_skills()
    for route in parse_routes(Settings().mail_routes).values():
        body = skills[route.playbook].body
        assert body.index("`read_mail`") < min(body.find(f"`{name}`") for name in ("create_ticket", "log_incident", "log_lead_interaction") if f"`{name}`" in body)
