"""The mail demo (specs/034, Part 3): send the catalog's emails (`scenarios/mail/`) to Mailpit, run the real watcher on them, and show what happened against what
each email's file expects. Development only: every command that touches the stack refuses unless `ENVIRONMENT=dev`.

It acts as the real pieces do, never around them: an email goes in over SMTP, the watcher's pass is `scripts/jobs/mail_watch.py` itself (with the demo's settings
and its service account), and a run starts through the front door. **It never answers a pause**: a person does that in the web client. There is no rewind
(a message's status only moves forward, specs/033); a new run of the demo is new mail.

    python -m scripts.tools.mail_demo setup --init-data-dir DIR       the people and their roles in Casdoor's init file, checked by signing in; the .env lines
    python -m scripts.tools.mail_demo list [--by domain] [--coverage]
    python -m scripts.tools.mail_demo plan --scenario 01
    python -m scripts.tools.mail_demo run --scenario 01 | --domain support [--repeat] [--age 3d]
    python -m scripts.tools.mail_demo pass | status [--ref R] | reply --ref R | reset [--confirm]

Prints no password but the people's initial ones at `setup`, and no token: the service account's password goes from the init file to the pass's environment.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import secrets
import smtplib
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr
from pathlib import Path
from typing import Any, NoReturn

import httpx

from app.adapters.outbound.mailpit.source import ref_of
from app.core.config import settings
from app.core.system_runs import thread_id_for, title_for
from scripts.mail_scenarios import catalog as cat
from scripts.mail_scenarios import demo
from scripts.mail_scenarios.render import message_id, reply_rfc822, rfc822
from scripts.tools.front_door_bootstrap import (
    API_SMOKE_CALLBACK,
    InitData,
    ensure_api_application,
)

STATE = Path(__file__).resolve().parents[2] / ".mail-demo" / "state.json"
# The demo lives in a real tenant (ecorp, personas.yaml), so reset deletes nothing by tenant alone: only the demo mailbox's mail, the runs it started (their
# thread ids derive from that mail) and what those runs wrote, found by the exactly-once key of each write (`tool_call_id`, recorded per thread in
# tool_call_dedup). Every statement names the tenant too (constitution Principle I). Child tables first.
RUN_MADE_TABLES = ("support_ticket_comments", "support_tickets", "crm_lead_notes", "crm_followups", "ops_incidents")
RESET_TABLES = (*RUN_MADE_TABLES, "tool_call_dedup", "team_notices", "answer_trails", "chat_sessions", "mail_items", "mail_cursors")


def fail(text: str, code: int = 2) -> NoReturn:
    print(text, file=sys.stderr)
    sys.exit(code)


def require_dev() -> None:
    if settings.environment != "dev":
        fail("The mail demo runs on a development stack only: add ENVIRONMENT=dev to .env (a deployment never sets it).")


def load_state() -> dict[str, Any]:
    try:
        return dict(json.loads(STATE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {"sent": []}


def save_state(state: dict[str, Any]) -> None:
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def spoken(span: timedelta) -> str:
    """`1h`, `10m`, `1d`: how the scenario files write a duration."""
    seconds = int(span.total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds and seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def web_url() -> str:
    return (settings.public_web_url or "https://api.localhost:8443").rstrip("/")


# -- setup ---------------------------------------------------------------------------------------------------------------------------------------------------------

async def roles_of(person: str, password: str, organization: str) -> set[str] | str:
    """The role names on the person's chat API token, or why there is no token. One sign-in: a second wrong one counts toward Casdoor's lockout."""
    from app.adapters.inbound.channels import oauth
    from app.adapters.inbound.channels.door import make_http_client

    async with make_http_client() as http:
        try:
            tokens = await oauth.password_sign_in(
                http, settings.web_auth_issuer.strip().rstrip("/"), client_id=f"api-{organization}", organization=organization, username=person,
                password=password, redirect_uri=f"http://localhost:{settings.channel_cli_callback_port}/callback", scope=settings.web_auth_scope.strip(),
                resource=settings.web_auth_audience.strip().rstrip("/"),
            )
        except oauth.SignInRefusedError as exc:
            return exc.reason
    payload = tokens.access_token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return {str(r.get("name") if isinstance(r, dict) else r) for r in claims.get("roles") or []}


def add_people(init: InitData, personas: demo.Personas, *, api_public: str) -> tuple[list[str], dict[str, str]]:
    """The personas, their roles and, only if the file lacks them, the organization and its chat API application. The demo's organization is a real tenant
    (ecorp), which `front-door-bootstrap` already wrote: rewriting its application would drop the redirect addresses the bots sign in at, and a role is
    merged with whoever else holds it, never replaced. Returns what was created, and every persona's initial password."""
    org, made = personas.organization, []
    if org not in init.previous["organizations"]:
        init.ensure_organization(org)
        made.append(f"the {org} organization")
    if f"api-{org}" not in init.previous["applications"]:
        cli_callback = f"http://localhost:{settings.channel_cli_callback_port}/callback"
        ensure_api_application(init, org, api_public=api_public, redirect_uris=[API_SMOKE_CALLBACK, cli_callback], token_hours=168)
        made.append(f"its chat API application api-{org}")
    passwords = {person.name: init.ensure_user(org, person.name) for person in personas.people}
    holders: dict[str, set[str]] = {}
    for person in personas.people:
        if person.role:
            holders.setdefault(person.role, set(init.previous["roles"].get((org, person.role), {}).get("users") or [])).add(f"{org}/{person.name}")
    for role, users in holders.items():
        init.ensure_role(org, role, sorted(users))
    return made, passwords


def setup(init_dir: str) -> None:
    require_dev()
    personas = demo.load_personas()
    init = InitData(Path(init_dir))
    org = personas.organization
    made, passwords = add_people(init, personas, api_public=os.environ.get("AUTHLIMIT_AUDIENCE", "https://api.localhost:8443").rstrip("/"))
    init.write()
    print(f"Wrote {', '.join([*made, f'{len(personas.people)} people and their roles'])} to {init.file}.")
    print("Casdoor applies it within seconds; checking each person's token...")
    time.sleep(8)
    for person in personas.people:
        found = asyncio.run(roles_of(person.name, passwords[person.name], org))
        want = {person.role} if person.role else set()
        verdict = f"refused ({found})" if isinstance(found, str) else ("ok" if want <= found else f"token has {sorted(found) or 'no role'}, expected {person.role}")
        shown = "(kept in the init file; the demo hands it to the watcher)" if person.name == personas.service_account else passwords[person.name]
        print(f"  {org}/{person.name:<13} role {person.role or '-':<14} {verdict:<10} password: {shown}")
    print("These are INITIAL passwords: a person who changed theirs keeps the new one.")
    catalog = cat.load()
    _, lines = demo.api_problems(settings, catalog, None, personas)
    if settings.environment != "dev":
        lines["ENVIRONMENT"] = "dev"
    if lines:
        print("\nAdd to .env (it merges with what is there), then `make up` so the API reads it:\n")
        print("\n".join(f"{name}={value}" for name, value in lines.items()))
    else:
        print("\nThe API's settings already allow every scenario.")
    print(f"\nSign in at {web_url()} with organization {org}.")


# -- list and plan -------------------------------------------------------------------------------------------------------------------------------------------------

def show_list(by: str, with_coverage: bool) -> None:
    catalog = cat.load()
    if with_coverage:
        table = demo.coverage(catalog)
        outcomes = sorted({o for row in table.values() for o in row})
        print(f"{'domain':<10}" + "".join(f"{o:>14}" for o in outcomes))
        for domain, row in table.items():
            print(f"{domain:<10}" + "".join(f"{row.get(o, 0):>14}" for o in outcomes))
        return
    for name, messages in demo.grouped(catalog, "domain" if by == "domain" else "group").items():
        print(f"\n{name} ({len(messages)})")
        for m in messages:
            gap = "  [known gap]" if m.known_gap else ""
            print(f"  {m.id:<70} {m.expect.run:<13} {m.expect.route or '-'}{gap}")
    print("\nScenarios:")
    for scenario in catalog.scenarios.values():
        print(f"  {scenario.id}: {scenario.about}")


def find_scenario(catalog: cat.Catalog, name: str) -> cat.Scenario:
    found = [s for s in catalog.scenarios.values() if s.id == name or s.id.startswith(f"{name}-") or s.id.split("-", 1)[0] == name.zfill(2)]
    if len(found) != 1:
        fail(f"No single scenario named {name!r}: `make mail-demo-list` shows them.")
    return found[0]


def domain_scenario(catalog: cat.Catalog, domain: str) -> cat.Scenario:
    """Every message the catalog expects to start a run in `domain`, sent at once, then one pass."""
    refs = tuple(m.id for m in catalog.messages.values() if m.expect.route == domain and m.expect.run == "starts" and not m.same_message_as)
    if not refs:
        fail(f"No message in the catalog starts a run in {domain!r}.")
    return cat.Scenario(f"domain-{domain}", f"every message that starts a run in {domain}", {}, None, (cat.Step("send", refs), cat.Step("pass")))


def plan(name: str) -> None:
    catalog, personas = cat.load(), demo.load_personas()
    scenario = find_scenario(catalog, name)
    print(f"{scenario.id}: {scenario.about}\n")
    for i, (step, sends) in enumerate(demo.timeline(catalog, scenario, now=datetime.now(UTC))):
        if step.kind == "send":
            for message, _ in sends:
                print(f"  {i}. send  {message.id}  -> {message.expect.run}{' in ' + message.expect.route if message.expect.route else ''}")
        elif step.kind == "pass":
            print(f"  {i}. pass  expect {dict(step.counts) or 'nothing in particular'}")
        elif step.kind == "reply":
            print(f"  {i}. reply from the team to {step.messages[0]}")
        else:
            print(f"  {i}. {spoken(step.duration)} passes{'  <- the demo stops here: the API counts real time' if i == demo.stops_at(scenario) else ''}")
    problems, lines = demo.api_problems(settings, catalog, scenario, personas)
    if settings.environment != "dev":
        problems.insert(0, "ENVIRONMENT is not dev")
        lines["ENVIRONMENT"] = "dev"
    if problems:
        print("\nThe stack is missing:\n  " + "\n  ".join(problems))
        print("\nAdd to .env, then `make up`:\n" + "\n".join(f"{n}={v}" for n, v in lines.items()))
    else:
        print("\nThe stack has what this scenario needs.")


# -- run, pass, reply ----------------------------------------------------------------------------------------------------------------------------------------------

def send(raw: bytes, sender: str) -> None:
    host, _, port = settings.mailpit_smtp.partition(":")
    envelope = parseaddr(sender)[1] or "unknown@sender.example"
    try:
        with smtplib.SMTP(host, int(port or 1025), timeout=10) as smtp:
            smtp.sendmail(envelope, [settings.mail_watch_mailbox or "team@orbitly.example"], raw)
    except OSError as exc:
        fail(f"Mailpit's SMTP port {settings.mailpit_smtp} did not take the email ({type(exc).__name__}): is it up? `make mail-demo-setup` starts it.", 1)


def watcher_pass(scenario: cat.Scenario | None) -> dict[str, Any]:
    """One pass of the real watcher job, with the demo's settings and service account. The password goes from the init file into the child's environment."""
    catalog, personas = cat.load(), demo.load_personas()
    init_dir = os.environ.get("FRONT_DOOR_INIT_DIR", "")
    password = InitData(Path(init_dir)).known.get((personas.organization, personas.service_account)) if init_dir else None
    if not password:
        fail("The service account's password is not in Casdoor's init file: run `make mail-demo-setup` first.")
    # Through the front door, like any client (specs/032): its address is the API's token audience. CHANNEL_API_URL may name the API's own port for `make serve`.
    door = {"CHANNEL_API_URL": settings.web_auth_audience.strip().rstrip("/")}
    env = os.environ | demo.watcher_env(catalog, scenario, personas) | door | {"MAIL_WATCH_PASSWORD": str(password)}
    done = subprocess.run([sys.executable, "-m", "scripts.jobs.mail_watch", "--json"], env=env, capture_output=True, text=True, timeout=600, check=False)
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    if not lines:
        fail(f"The watcher pass printed no report (exit {done.returncode}):\n{done.stdout[-2000:]}{done.stderr[-2000:]}", 1)
    return dict(json.loads(lines[-1]))


def run(name: str | None, domain: str | None, repeat: bool, age: str | None) -> None:
    require_dev()
    catalog, personas = cat.load(), demo.load_personas()
    scenario = find_scenario(catalog, name) if name else domain_scenario(catalog, str(domain))
    problems, _ = demo.api_problems(settings, catalog, scenario, personas)
    if problems:
        fail("The stack is missing what this scenario needs: `make mail-demo-plan SCENARIO=...` says what to add.\n  " + "\n  ".join(problems))
    state = load_state()
    if repeat and not state.get("salt"):
        fail("Nothing to repeat: run a scenario first.")
    salt = state["salt"] if repeat else secrets.token_hex(3)
    shift = cat.duration(age, where="AGE") if age else timedelta(0)
    mailbox = catalog.world["MAIL_WATCH_MAILBOX"]
    state = {"salt": salt, "scenario": scenario.id, "sent": [] if not repeat else state.get("sent", [])}
    stop = demo.stops_at(scenario)
    print(f"{scenario.id}: {scenario.about}\n")
    for i, (step, sends) in enumerate(demo.timeline(catalog, scenario, now=datetime.now(UTC) - shift)):
        if i == stop:
            rest = [s.kind if s.kind != "pass" else f"pass expecting {dict(s.counts)}" for s in scenario.steps[i + 1:]]
            print(f"  {i}. {spoken(step.duration)} must pass here, and the API counts real time. After it: `make mail-demo-pass` ({'; '.join(rest)}).")
            break
        if step.kind == "send":
            for message, at in sends:
                send(rfc822(message, mailbox=mailbox, received_at=at, salt=salt), message.sender)
                ref = ref_of(f"{message_id(message, salt=salt)}@catalog.example", "")
                if not any(s["ref"] == ref for s in state["sent"]):
                    state["sent"].append({"file": message.id, "ref": ref})
                print(f"  {i}. sent  {message.id}  (ref {ref})")
            save_state(state)
            time.sleep(1)  # Mailpit stores what SMTP accepted within a moment; the pass lists by arrival
        elif step.kind == "pass":
            report = watcher_pass(scenario)
            wrong = [f"{k} is {report.get(k)}, expected {v}" for k, v in step.counts if report.get(k) != v]
            print(f"  {i}. pass  {report['outcome']}: {json.dumps({k: v for k, v in report.items() if v and k != 'outcome'})}  {'; '.join(wrong) or 'as expected'}")
        elif step.kind == "reply":
            message = catalog.messages[step.messages[0]]
            send(reply_rfc822(message, mailbox=mailbox, sent_at=datetime.now(UTC), salt=salt), mailbox)
            print(f"  {i}. reply from {mailbox} in the thread of {message.id}")
        else:
            print(f"  {i}. {spoken(step.duration)} on the scenario's clock: the emails above were dated for it")
    print()
    status(None)


def reply(ref: str) -> None:
    require_dev()
    catalog, state = cat.load(), load_state()
    sent = next((s for s in state.get("sent", []) if ref in (s["ref"], s["file"])), None)
    if sent is None:
        fail(f"{ref!r} is not a message of the last demo run: `make mail-demo-status` lists them.")
    mailbox = catalog.world["MAIL_WATCH_MAILBOX"]
    send(reply_rfc822(catalog.messages[sent["file"]], mailbox=mailbox, sent_at=datetime.now(UTC), salt=state["salt"]), mailbox)
    print(f"Replied from {mailbox} in the thread of {sent['file']}. The next pass (`make mail-demo-pass`) marks it answered.")


# -- status --------------------------------------------------------------------------------------------------------------------------------------------------------

async def rows(tenant: str, refs: list[str]) -> dict[str, dict[str, Any]]:
    from app.platform import sql_store

    try:
        async with sql_store.get_connection() as conn:
            cur = await conn.execute(
                "SELECT message_id, status, risk, flags, category, labels, route_domain, route_playbook, reason, replied_at FROM mail_items "
                "WHERE tenant = %s AND message_id = ANY(%s)",
                (tenant, refs),
            )
            found = {r[0]: dict(zip(("ref", "status", "risk", "flags", "category", "labels", "route_domain", "route_playbook", "reason", "replied_at"), r, strict=True))
                     for r in await cur.fetchall()}
            threads = {thread_id_for(tenant, r["route_domain"], r["route_playbook"], ref): ref for ref, r in found.items() if r["route_domain"]}
            cur = await conn.execute("SELECT thread_id, approval_waiting FROM chat_sessions WHERE tenant = %s AND thread_id = ANY(%s)", (tenant, list(threads)))
            for thread, waiting in await cur.fetchall():
                found[threads[thread]] |= {"thread": thread, "waiting": waiting}
            # What each run had called when it last stopped (a pause or its answer): the trail with the most steps, so one that was merged after an approval wins.
            cur = await conn.execute("SELECT thread_id, trail FROM answer_trails WHERE tenant = %s AND thread_id = ANY(%s)", (tenant, list(threads)))
            trails: dict[str, list[str]] = {}
            for thread, trail in await cur.fetchall():
                # A specialist's own calls are its, not the run's.
                tools = [step["tool"] for step in trail.get("steps", []) if not step.get("subagent")]
                if len(tools) >= len(trails.get(thread, [])):
                    trails[thread] = tools
            for thread, tools in trails.items():
                found[threads[thread]]["called"] = tools
            return found
    finally:
        await sql_store.close_pool()


def status(ref: str | None) -> None:
    catalog, personas, state = cat.load(), demo.load_personas(), load_state()
    sent = [s for s in state.get("sent", []) if ref in (None, s["ref"], s["file"])]
    if not sent:
        fail("No demo message to show: `make mail-demo SCENARIO=...` sends some.")
    found = asyncio.run(rows(personas.organization, [s["ref"] for s in sent]))
    agree = 0
    for s in sent:
        message, row = catalog.messages[s["file"]], found.get(s["ref"])
        code, model = demo.compare(message, row, row.get("called") if row else None)
        agree += not code
        mark = "ok " if not code else ("gap" if message.known_gap else "!! ")
        print(f"{mark} {s['file']}  ref {s['ref']}")
        if row:
            print(f"      {cat.OUTCOME_OF_STATUS.get(row['status'], row['status'])}, risk {row['risk']}, flags {sorted(row['flags'] or []) or '-'}, "
                  f"category {row['category'] or '-'}, labels {sorted(row['labels'] or []) or '-'}{', answered' if row['replied_at'] else ''}")
        for line in code:
            print(f"      code:  {line}")
        for line in model:
            print(f"      model: {line}")
        if row and row.get("thread"):
            answerers = [p.name for p in personas.people if p.may == "answer" and (p.domains is None or row["route_domain"] in p.domains)]
            waiting = "waiting for " + " or ".join(answerers) if row.get("waiting") else "not waiting"
            print(f"      run in {row['route_domain']}: \"{title_for(row['route_playbook'], s['ref'])}\", {waiting}")
    print(f"\n{agree} of {len(sent)} as their files expect. Open {web_url()} as {personas.organization}/lead; a person answers every pause, the demo never does.")


# -- reset ---------------------------------------------------------------------------------------------------------------------------------------------------------

def reset_scope(tenant: str, mailbox: str, threads: list[str], calls: list[str]) -> list[tuple[str, str, tuple[Any, ...]]]:
    """(table, WHERE clause, parameters) for every table reset deletes from, children first. Each clause names the tenant AND what makes a row the demo's:
    the demo mailbox, a thread of one of its runs, or a tool call made in one. A comment on a ticket a run opened goes with the ticket (its foreign key)."""
    by_call, by_thread, by_mailbox = "tenant = %s AND tool_call_id = ANY(%s)", "tenant = %s AND thread_id = ANY(%s)", "tenant = %s AND mailbox = %s"
    on_run_ticket = "tenant = %s AND (tool_call_id = ANY(%s) OR ticket_id IN (SELECT id FROM support_tickets WHERE tenant = %s AND tool_call_id = ANY(%s)))"
    return [
        ("support_ticket_comments", on_run_ticket, (tenant, calls, tenant, calls)),
        *((table, by_call, (tenant, calls)) for table in RUN_MADE_TABLES[1:]),
        ("tool_call_dedup", by_thread, (tenant, threads)),
        ("team_notices", by_thread, (tenant, threads)),
        ("answer_trails", by_thread, (tenant, threads)),
        ("chat_sessions", by_thread, (tenant, threads)),
        ("mail_items", by_mailbox, (tenant, mailbox)),
        ("mail_cursors", by_mailbox, (tenant, mailbox)),
    ]


async def reset_demo(tenant: str, mailbox: str, confirm: bool) -> dict[str, int]:
    from app import bootstrap
    from app.platform import sql_store
    from app.ports.outbound import feedback
    from app.ports.outbound.checkpointing import checkpointing

    bootstrap.wire()
    counts: dict[str, int] = {}
    try:
        async with sql_store.get_connection() as conn:
            cur = await conn.execute(
                "SELECT table_name, column_name FROM information_schema.columns WHERE column_name IN ('tenant', 'tool_call_id') AND table_schema = current_schema() "
                "AND table_name = ANY(%s)",
                (list(RESET_TABLES),),
            )
            have = {(row[0], row[1]) for row in await cur.fetchall()}
            # Nothing is counted or deleted from a table that cannot say whose a row is, or which run wrote it.
            missing = {t for t in RESET_TABLES if (t, "tenant") not in have} | {t for t in RUN_MADE_TABLES if (t, "tool_call_id") not in have}
            if missing:
                fail(f"{', '.join(sorted(missing))} lacks a tenant or tool_call_id column: run `make appdata-migrate` first. Nothing was deleted.")
            cur = await conn.execute(
                "SELECT message_id, route_domain, route_playbook FROM mail_items WHERE tenant = %s AND mailbox = %s AND route_domain IS NOT NULL "
                "AND route_playbook IS NOT NULL",
                (tenant, mailbox),
            )
            threads = sorted({thread_id_for(tenant, domain, playbook, ref) for ref, domain, playbook in await cur.fetchall()})
            cur = await conn.execute("SELECT tool_call_id FROM tool_call_dedup WHERE tenant = %s AND thread_id = ANY(%s)", (tenant, threads))
            calls = [row[0] for row in await cur.fetchall()]
            cur = await conn.execute("SELECT thread_id, principal FROM chat_sessions WHERE tenant = %s AND thread_id = ANY(%s)", (tenant, threads))
            owners = list(await cur.fetchall())
            scope = reset_scope(tenant, mailbox, threads, calls)
            for table, where, params in scope:
                cur = await conn.execute(f"SELECT count(*) FROM {table} WHERE {where}", params)  # table and clause are this module's constants, never input
                counts[table] = int((await cur.fetchone() or (0,))[0])
        if not confirm:
            return counts
        await checkpointing.get().open()
        try:
            for thread in threads:  # checkpoints first, the rows second, as retention does: a crash leaves the mail, from which the next reset finds them again
                await checkpointing.get().delete_thread(thread)
            for thread, principal in owners:
                await feedback.feedback_store.get().delete_thread(tenant, principal, thread)
        finally:
            await checkpointing.get().close()
        async with sql_store.get_connection() as conn, conn.transaction():
            for table, where, params in scope:
                await conn.execute(f"DELETE FROM {table} WHERE {where}", params)  # table and clause are this module's constants, never input
        return counts
    finally:
        await sql_store.close_pool()


def reset(confirm: bool, tenant: str | None) -> None:
    require_dev()
    tenant = tenant or demo.load_personas().organization
    mailbox = cat.load().world["MAIL_WATCH_MAILBOX"]
    counts = asyncio.run(reset_demo(tenant, mailbox, confirm))
    try:
        found = httpx.get(f"{settings.mailpit_url.rstrip('/')}/api/v1/messages", params={"limit": 1}, timeout=5).json().get("total", 0)
    except (httpx.HTTPError, ValueError):
        found = "unknown (Mailpit is not up)"
    held = ", ".join(f"{name} {n}" for name, n in counts.items() if n) or "nothing"
    print(f"The demo's rows in tenant {tenant} (mailbox {mailbox}, its runs and what they wrote): {held}; Mailpit messages {found}.")
    if not confirm:
        print("Nothing was deleted. `make mail-demo-reset CONFIRM=1` deletes these; the rest of the tenant is not touched, nor are a lead a run created (a lead "
              "records no tool call), the cost meter, traces and Casdoor.")
        return
    try:
        httpx.delete(f"{settings.mailpit_url.rstrip('/')}/api/v1/messages", timeout=5)
    except httpx.HTTPError:
        print("Mailpit could not be reached: its messages were not deleted.")
    STATE.unlink(missing_ok=True)
    print("Deleted.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="The mail demo: the catalog's emails through Mailpit and the real watcher (development only).")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup").add_argument("--init-data-dir", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("--by", choices=("group", "domain"), default="group")
    listing.add_argument("--coverage", action="store_true")
    commands.add_parser("plan").add_argument("--scenario", required=True)
    running = commands.add_parser("run")
    running.add_argument("--scenario")
    running.add_argument("--domain")
    running.add_argument("--repeat", action="store_true")
    running.add_argument("--age", help="date every email this much earlier, e.g. 3d")
    commands.add_parser("pass")
    commands.add_parser("status").add_argument("--ref")
    commands.add_parser("reply").add_argument("--ref", required=True)
    resetting = commands.add_parser("reset")
    resetting.add_argument("--confirm", action="store_true")
    resetting.add_argument("--tenant", help="the tenant to clear the demo's rows from (default: personas.yaml's organization; maildemo was the demo's own before)")
    args = parser.parse_args(argv)
    if args.command == "setup":
        setup(args.init_data_dir)
    elif args.command == "list":
        show_list(args.by, args.coverage)
    elif args.command == "plan":
        plan(args.scenario)
    elif args.command == "run":
        if bool(args.scenario) == bool(args.domain):
            fail("Name a SCENARIO or a DOMAIN.")
        run(args.scenario, args.domain, args.repeat, args.age)
    elif args.command == "pass":
        require_dev()
        print(json.dumps(watcher_pass(None)))
    elif args.command == "status":
        status(args.ref)
    elif args.command == "reply":
        reply(args.ref)
    else:
        reset(args.confirm, args.tenant)


if __name__ == "__main__":
    main()
