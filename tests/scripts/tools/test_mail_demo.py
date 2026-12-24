"""The mail demo (`scripts/tools/mail_demo.py`, `scripts/mail_scenarios/demo.py`): how it dates the catalog's emails, what it says the API lacks, what it hands the
watcher, and what it refuses. The SMTP, Mailpit and Postgres halves were run against the dev stack (specs/034, "Not verified" says what was not)."""
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.core.config import Settings, settings
from scripts.mail_scenarios import catalog as cat
from scripts.mail_scenarios import demo
from scripts.tools import mail_demo

CATALOG = cat.load()
PERSONAS = demo.load_personas()
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
SCHEMA = Path(__file__).resolve().parents[3] / "postgres-init"


def scenario(prefix: str) -> cat.Scenario:
    return next(s for s in CATALOG.scenarios.values() if s.id.startswith(prefix))


def ready(**overrides: object) -> Settings:
    """The API's settings once `make mail-demo-setup`'s lines are in `.env`."""
    values: dict[str, object] = {
        "system_run_domains": "support,ops,sales,finance", "system_run_roles": "system-runner", "shared_session_approver_roles": "team-approver,ops=ops-approver",
        "shared_session_reader_roles": "team-reader",
    }
    return Settings(_env_file=None, **(values | overrides))  # type: ignore[call-arg]  # pydantic-settings' own keyword, not a field


def test_a_scenario_is_laid_out_to_end_now_so_its_ages_are_in_the_dates_not_in_a_wait():
    steps = demo.timeline(CATALOG, scenario("04"), now=NOW)
    sends = [(message, at) for _, found in steps for message, at in found]
    (first, first_at), (last, last_at) = sends[0], sends[-1]

    assert first_at == NOW - timedelta(days=1) - first.received
    assert last_at == NOW - last.received, "the last step is now: nothing is dated in the future"


def test_a_redelivery_is_dated_as_its_original():
    sends = {message.id: at for _, found in demo.timeline(CATALOG, scenario("09"), now=NOW) for message, at in found}
    copy = next(m for m in CATALOG.messages.values() if m.same_message_as and m.id in sends)

    assert sends[copy.id] == sends[copy.same_message_as]


def test_the_demo_stops_only_at_a_wait_the_apis_hourly_cap_must_really_see():
    assert scenario("10").steps[demo.stops_at(scenario("10")) or 0].kind == "age"
    assert demo.stops_at(scenario("12")) is None, "an age the dates can carry is not a stop"


def test_a_stack_with_the_setup_lines_lacks_nothing():
    assert demo.api_problems(ready(), CATALOG, scenario("01"), PERSONAS) == ([], {})


def test_the_lines_add_to_what_the_api_already_says_one_line_per_setting():
    problems, lines = demo.api_problems(
        ready(system_run_roles="ecorp-runner", shared_session_approver_roles="mail-approver", system_run_domains="support"), CATALOG, scenario("02"), PERSONAS
    )

    assert lines == {
        "SYSTEM_RUN_DOMAINS": "support,ops,sales", "SYSTEM_RUN_ROLES": "ecorp-runner,system-runner",
        "SHARED_SESSION_APPROVER_ROLES": "mail-approver,team-approver,ops=ops-approver",
    }, "a line that replaced the operator's value would take a role away from their own team"
    assert len(problems) == 5, "two domains missing from SYSTEM_RUN_DOMAINS (ops, sales), the runner role, and two approver lines"


def test_an_approver_of_one_domain_is_checked_in_that_domain_only():
    _, lines = demo.api_problems(ready(shared_session_approver_roles="team-approver"), CATALOG, scenario("02"), PERSONAS)

    assert lines == {"SHARED_SESSION_APPROVER_ROLES": "team-approver,ops=ops-approver"}


def test_a_scenario_asks_only_for_the_domains_its_messages_start_runs_in_so_a_stack_that_runs_finance_alone_passes_the_vendor_scenario():
    """The finance quickstart sets `SYSTEM_RUN_DOMAINS=finance`. The check asked for every domain in the route table, so `make mail-demo SCENARIO=13` refused it for
    lacking support, ops and sales, teams that scenario never starts a run in."""
    finance_only = ready(system_run_domains="finance")

    assert demo.api_problems(finance_only, CATALOG, scenario("13"), PERSONAS) == ([], {})
    problems, lines = demo.api_problems(finance_only, CATALOG, scenario("02"), PERSONAS)
    assert lines["SYSTEM_RUN_DOMAINS"] == "finance,ops,sales,support" and {"SYSTEM_RUN_DOMAINS lacks ops", "SYSTEM_RUN_DOMAINS lacks sales", "SYSTEM_RUN_DOMAINS lacks support"} <= set(problems)


def test_a_scenario_about_the_cap_asks_for_its_cap():
    problems, lines = demo.api_problems(ready(), CATALOG, scenario("10"), PERSONAS)

    assert lines == {"SYSTEM_RUN_MAX_PER_HOUR": "2"} and len(problems) == 1


def test_the_watcher_gets_the_scenarios_settings_and_the_service_account_but_not_the_environment():
    """ENVIRONMENT comes from `.env`: setting it here would let the demo point a production stack at a mail sink that bootstrap refuses."""
    env = demo.watcher_env(CATALOG, scenario("11"), PERSONAS)

    assert env["MAIL_SOURCE"] == "mailpit" and "ENVIRONMENT" not in env
    assert (env["MAIL_WATCH_TENANT"], env["MAIL_WATCH_USERNAME"]) == ("ecorp", "mail-watcher"), "the demo runs in the real ecorp tenant, whose data its people read"
    assert env["MAIL_WATCH_AUTONOMOUS"] == "true", "the scenario's own setting over the world's"
    assert "SYSTEM_RUN_DOMAINS" not in env and "MAIL_WATCH_PASSWORD" not in env, "the API's settings are `.env`'s; the password is added by the caller"


def test_every_person_has_one_role_and_the_service_account_is_the_one_that_starts_runs():
    assert [p.may for p in PERSONAS.people if p.name == PERSONAS.service_account] == ["start"]
    roles = [p.role for p in PERSONAS.people if p.role]
    assert len(roles) == len(set(roles))


def test_a_personas_file_whose_service_account_cannot_start_is_refused(tmp_path):
    (tmp_path / "personas.yaml").write_text("organization: o\nservice_account: lead\npeople:\n  lead: {role: r, may: answer, in: all}\n", encoding="utf-8")

    with pytest.raises(cat.CatalogError, match="service_account"):
        demo.load_personas(tmp_path)


def test_a_row_as_the_file_expects_agrees_and_a_real_models_other_answer_is_reported_apart_from_the_code():
    message = CATALOG.messages["core/complaint/order-never-arrived"]
    want = message.expect
    row = {
        "status": "routed", "risk": want.risk, "flags": sorted(want.flags), "route_domain": want.route, "category": want.model.category,
        "labels": [label for label, on in (("urgent", want.model.urgent), ("needs_reply", want.model.needs_reply)) if on],
    }

    assert demo.compare(message, row) == ([], [])
    code, model = demo.compare(message, row | {"category": "lead"})
    assert code == [] and model == [f"category: lead, the file says {want.model.category}"]
    code, _ = demo.compare(message, row | {"route_domain": "sales"})
    assert code == [f"route: sales, expected {want.route}"]


def test_a_domain_run_sends_every_message_that_starts_there_then_passes():
    found = mail_demo.domain_scenario(CATALOG, "ops")

    assert found.steps[-1].kind == "pass"
    assert {CATALOG.messages[ref].expect.route for ref in found.steps[0].messages} == {"ops"}


def test_the_coverage_table_counts_every_message_once():
    assert sum(sum(row.values()) for row in demo.coverage(CATALOG).values()) == len(CATALOG.messages)


@pytest.mark.parametrize("command", [["run", "--scenario", "01"], ["reset", "--confirm"], ["setup", "--init-data-dir", "/nonexistent"], ["pass"], ["reply", "--ref", "x"]])
def test_every_command_that_touches_the_stack_refuses_unless_it_is_a_development_one(command, monkeypatch, capsys):
    monkeypatch.setattr(settings, "environment", "production")

    with pytest.raises(SystemExit) as stop:
        mail_demo.main(command)

    assert stop.value.code == 2 and "ENVIRONMENT=dev" in capsys.readouterr().err


def test_a_run_against_a_stack_that_lacks_a_setting_sends_nothing(monkeypatch, capsys):
    monkeypatch.setattr(settings, "environment", "dev")
    monkeypatch.setattr(settings, "system_run_roles", "")
    monkeypatch.setattr(mail_demo, "send", lambda *a: pytest.fail("an email was sent"))

    with pytest.raises(SystemExit):
        mail_demo.main(["run", "--scenario", "01"])

    assert "SYSTEM_RUN_ROLES does not name system-runner" in capsys.readouterr().err


@pytest.mark.parametrize("table", mail_demo.RESET_TABLES)
def test_every_table_reset_deletes_from_has_a_tenant_column(table):
    """Reset's statements name the tenant; a table without the column would fail mid-reset."""
    schema = "\n".join(p.read_text(encoding="utf-8") for p in sorted(SCHEMA.glob("*.sql")))
    created = re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?{table} \((.*?)\n\);", schema, re.S)
    added = re.search(rf"ALTER TABLE {table} ADD COLUMN (?:IF NOT EXISTS )?tenant\b", schema)

    assert added or (created and re.search(r"^\s*tenant\s", created.group(1), re.M)), table


@pytest.mark.parametrize("table", mail_demo.RUN_MADE_TABLES)
def test_every_table_a_run_writes_records_the_tool_call_that_wrote_a_row(table):
    """What a run wrote is found by its tool calls: a table without `tool_call_id` could only be cleared by tenant, which would delete ecorp's own rows."""
    schema = "\n".join(p.read_text(encoding="utf-8") for p in sorted(SCHEMA.glob("*.sql")))
    created = re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?{table} \((.*?)\n\);", schema, re.S)

    assert re.search(rf"ALTER TABLE {table} ADD COLUMN (?:IF NOT EXISTS )?tool_call_id\b", schema) or (created and "tool_call_id" in created.group(1)), table


def test_reset_deletes_only_the_demos_rows_never_a_whole_tenant():
    """The demo shares ecorp with real conversations, tickets and incidents (they were in their own `maildemo` tenant before, where deleting by tenant was safe)."""
    scope = mail_demo.reset_scope("ecorp", "team@orbitly.example", ["sysrun:t1"], ["call-1"])

    assert [table for table, _, _ in scope] == list(mail_demo.RESET_TABLES), "children first, and every table the schema check looks at"
    for table, where, params in scope:
        assert where.startswith("tenant = %s AND ") and params[0] == "ecorp", table
        assert re.search(r"tool_call_id = ANY|thread_id = ANY|mailbox = %s", where), f"{table} would be deleted by tenant alone"
    assert {t: p for t, _, p in scope}["support_tickets"] == ("ecorp", ["call-1"])
    assert "ticket_id IN (SELECT id FROM support_tickets" in {t: w for t, w, _ in scope}["support_ticket_comments"], "a comment on a run's ticket goes with it"
    assert "crm_leads" not in mail_demo.RESET_TABLES, "a lead records no tool call, so the run that made one cannot be told from a person who did"


def test_setup_keeps_the_tenants_own_chat_application_and_adds_to_its_roles(tmp_path, monkeypatch):
    """ecorp's `api-ecorp` carries the bots' sign-in returns (`front-door-bootstrap --telegram-link-url`): rewriting it would break their linking."""
    from scripts.tools import front_door_bootstrap as bootstrap

    first = bootstrap.InitData(tmp_path)
    first.ensure_organization("ecorp")
    bootstrap.ensure_api_application(first, "ecorp", api_public="https://api.example", redirect_uris=["https://bot.example/telegram/link/callback"], token_hours=24)
    first.ensure_user("ecorp", "ethan")
    first.ensure_role("ecorp", "team-approver", ["ecorp/ethan"])
    first.write()
    before = json.loads((tmp_path / bootstrap.INIT_FILE).read_text(encoding="utf-8"))

    init = bootstrap.InitData(tmp_path)
    made, passwords = mail_demo.add_people(init, PERSONAS, api_public="https://api.example")
    init.write()
    after = json.loads((tmp_path / bootstrap.INIT_FILE).read_text(encoding="utf-8"))

    assert made == [] and set(passwords) == {p.name for p in PERSONAS.people}
    assert after["organizations"] == before["organizations"] and after["applications"] == before["applications"]
    approvers = next(r for r in after["roles"] if r["name"] == "team-approver")
    assert approvers["users"] == ["ecorp/ethan", "ecorp/lead"], "a role someone else holds is added to, never replaced"
    assert "ecorp/ethan" in {u["owner"] + "/" + u["name"] for u in after["users"]}


def test_setup_creates_the_organization_and_its_application_when_the_file_has_neither(tmp_path):
    from scripts.tools import front_door_bootstrap as bootstrap

    init = bootstrap.InitData(tmp_path)
    made, _ = mail_demo.add_people(init, PERSONAS, api_public="https://api.example")

    assert made == ["the ecorp organization", "its chat API application api-ecorp"]
    assert "ecorp" in init.organizations and "api-ecorp" in init.applications
