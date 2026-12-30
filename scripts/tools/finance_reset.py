"""Puts the finance demo back to its start, from any step: `make finance-reset` (docs/DEMO.md, "Start over").

The demo is a story with state, and a step run twice on top of its own leftovers shows something else: the payment run leaves out bills because last time's holds are still open, a statement is
refused as already on file, the daily check "had already been started" (a run's reference is the day, so the same statement is the same run), a second email from PayStream is no longer the
first one the checks have seen. To see whether the agent still behaves the same, the walk has to start from the same place. This clears what the five events wrote, for one tenant, then loads
the books again, which is where the script says the demo begins (`--empty` stops before that).

Cleared, each named by the tenant (Principle I): the tenant's finance ledger (bills, vendor names, last-paid accounts, contacts and their baseline, statements and bank lines, holds, calls,
payment runs, screened batches); every finance conversation with its checkpoints, its exactly-once records, answer trails and feedback, and the queue's claim on a system run's thread; the notices
of finance and of the mailbox; the demo mailbox's finance and held-back mail, its cursor and Mailpit's messages; the drop folder (inbox, done, refused, outbox); the answers the semantic
cache kept for the tenant's finance domain (any person's, any embedding identity's).

Not touched: other domains' rows and conversations and cached answers, the cost meter, traces, Casdoor and the people in it. Development only (`ENVIRONMENT=dev`). Run it with no run in flight: a worker still
writing a conversation would put its rows back.

    python -m scripts.tools.finance_reset [--tenant ecorp] [--dry-run] [--empty] [--wait 60]
"""
import argparse
import asyncio
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn

import httpx
import psycopg

from app.bootstrap import wire
from app.core.config import settings
from app.core.system_runs import SUBMISSION_DIGEST, THREAD_PREFIX, thread_id_for
from scripts.mail_scenarios import catalog as cat
from scripts.tools import finance_demo, mail_demo

DOMAIN = "finance"
WORK_DIR = Path("var/finance-demo")  # where `make finance-demo-files` writes, and where the bank's statements of the later steps are kept
# Children first. Every table the finance module owns: a test reads the schema and fails when one is missing here, so a new table is not left behind by the reset.
LEDGER_TABLES = (
    "fin_payment_run_lines",
    "fin_payment_runs",
    "fin_callbacks",
    "fin_pending_actions",
    "fin_payment_batches",
    "fin_statements",
    "fin_bank_lines",
    "fin_rejected_rows",
    "fin_invoices",
    "fin_vendor_names",
    "fin_vendor_accounts",
    "fin_vendor_contacts",
)
THREAD_TABLES = ("tool_call_dedup", "answer_trails")  # found by their thread; the session rows go after the notices that name them
Scope = list[tuple[str, str, tuple[Any, ...]]]


def fail(text: str, code: int = 2) -> NoReturn:
    print(text, file=sys.stderr)
    sys.exit(code)


def scope(tenant: str, mailbox: str, threads: Sequence[str]) -> Scope:
    """(table, WHERE clause, parameters) for every table the reset deletes from, children first. No clause is the tenant alone except the finance ledger's own tables: a conversation is
    found by its thread, a notice by its domain, its thread or the mailbox's channel, a mail by the demo mailbox and by being finance's or held back (no route)."""
    by_thread = "tenant = %s AND thread_id = ANY(%s)"
    ledger: Scope = [(table, "tenant = %s", (tenant,)) for table in LEDGER_TABLES]
    return [
        *ledger,
        *((table, by_thread, (tenant, list(threads))) for table in THREAD_TABLES),
        ("team_notices", "tenant = %s AND (domain = 'finance' OR channel = 'team-mailbox' OR thread_id = ANY(%s))", (tenant, list(threads))),
        ("unanswered_questions", by_thread, (tenant, list(threads))),
        ("chat_sessions", by_thread, (tenant, list(threads))),
        ("mail_items", "tenant = %s AND mailbox = %s AND (route_domain = 'finance' OR route_domain IS NULL)", (tenant, mailbox)),
        ("mail_cursors", "tenant = %s AND mailbox = %s", (tenant, mailbox)),
    ]


async def finance_threads(conn: Any, tenant: str, mailbox: str) -> tuple[list[str], list[tuple[str, str]]]:
    """The conversations of the finance domain (a person's and the system's), and the ones the mailbox's routed mail would have started should their row be gone: (thread ids, (thread, owner))."""
    cur = await conn.execute("SELECT thread_id, principal FROM chat_sessions WHERE tenant = %s AND domain = %s", (tenant, DOMAIN))
    owners = [(str(t), str(p)) for t, p in await cur.fetchall()]
    cur = await conn.execute(
        "SELECT message_id, route_playbook FROM mail_items WHERE tenant = %s AND mailbox = %s AND route_domain = %s AND route_playbook IS NOT NULL", (tenant, mailbox, DOMAIN)
    )
    derived = {thread_id_for(tenant, DOMAIN, playbook, ref) for ref, playbook in await cur.fetchall()}
    return sorted({t for t, _ in owners} | derived), owners


async def clear_rows(tenant: str, mailbox: str, *, dry_run: bool) -> tuple[dict[str, int], int]:
    """Counts what the reset would delete and, unless `dry_run`, deletes it: checkpoints and the queue's claims first, the rows in one transaction last, so a crash in between leaves rows
    from which the next reset finds the same threads again. Returns (rows per table, threads)."""
    from app.platform import sql_store
    from app.ports.outbound import feedback
    from app.ports.outbound.checkpointing import checkpointing
    from app.ports.outbound.jobs import turn_queue
    from app.ports.outbound.retrieval import answer_cache

    wire()
    counts: dict[str, int] = {}
    try:
        async with sql_store.get_connection() as conn:
            threads, owners = await finance_threads(conn, tenant, mailbox)
            rows = scope(tenant, mailbox, threads)
            for table, where, params in rows:
                cur = await conn.execute(f"SELECT count(*) FROM {table} WHERE {where}", params)  # table and clause are this module's constants, never input
                counts[table] = int((await cur.fetchone() or (0,))[0])
        # A cached answer replays a step without running its tools (the same question inside the hour is a hit), so a second walk would show the cache, not the agent. Cleared first and
        # on its own: it names no thread, so a crash after it leaves nothing for the next reset to find, and it does not fail open (an uncleared cache is the thing asked for).
        counts["answer_cache"] = await answer_cache.get().forget_domain(tenant, DOMAIN, dry_run=dry_run)
        if dry_run:
            return counts, len(threads)
        await checkpointing.get().open()
        try:
            for thread in threads:
                await checkpointing.get().delete_thread(thread)
        finally:
            await checkpointing.get().close()
        for thread, principal in owners:
            await feedback.feedback_store.get().delete_thread(tenant, principal, thread)
        for thread in threads:
            if thread.startswith(THREAD_PREFIX):
                # Without it a re-dropped statement (the daily check's reference is its day) is "already started" and no run starts.
                await turn_queue.get().release_submission_claim(thread_id=thread, digest=SUBMISSION_DIGEST)
        async with sql_store.get_connection() as conn, conn.transaction():
            for table, where, params in rows:
                await conn.execute(f"DELETE FROM {table} WHERE {where}", params)  # table and clause are this module's constants, never input
        return counts, len(threads)
    finally:
        await sql_store.close_pool()


def clear_drop_folder(*, dry_run: bool) -> int:
    from app.ports.outbound import storage

    wire()
    store = storage.object_store.get()
    keys = store.list_keys(f"{settings.finance_drop_prefix.strip('/')}/")
    if not dry_run:
        for key in keys:
            store.delete_object(key)
    return len(keys)


def clear_mailpit(*, dry_run: bool) -> int | None:
    """Mailpit's messages (the mail demo's sink), or None when it is not up: a reset does not need it."""
    base = settings.mailpit_url.rstrip("/")
    try:
        found = int(httpx.get(f"{base}/api/v1/messages", params={"limit": 1}, timeout=5).json().get("total", 0))
        if not dry_run:
            httpx.delete(f"{base}/api/v1/messages", timeout=5)
        return found
    except (httpx.HTTPError, ValueError):
        return None


def reload_books(tenant: str, *, wait_seconds: float) -> list[str]:
    """The demo's books again, in the order the setup needs: the files into the drop folder for the jobs container to read, then, once it has, the accounts each vendor was last paid on (they are
    refused for a vendor the books do not have yet). Returns what is wrong: empty when the container took both files within `wait_seconds`, refused none, and every account was recorded."""
    from app.platform import sql_store
    from app.ports.outbound import storage

    files = finance_demo.write_files(WORK_DIR)
    print(f"{len(files)} demo file(s) written to {WORK_DIR}")
    # The two named files, not the directory: it may hold a statement from step 5 that would be taken as today's.
    dropped = [key for name in ("vendors.csv", "bills.csv") for key in finance_demo.drop_files(WORK_DIR / name)]
    store = storage.object_store.get()
    prefix = settings.finance_drop_prefix.strip("/")
    deadline = time.monotonic() + wait_seconds
    while store.list_keys(f"{prefix}/inbox/") and time.monotonic() < deadline:
        time.sleep(2)
    if store.list_keys(f"{prefix}/inbox/"):
        return [f"the finance jobs container did not take {', '.join(Path(k).name for k in dropped)} within {wait_seconds:.0f}s: is it up (`make finance-jobs-up`)? The files wait in the inbox."]
    refused_files = [Path(k).name for k in store.list_keys(f"{prefix}/refused/") if not k.endswith(".txt")]
    if refused_files:
        return [f"the books were refused: {', '.join(refused_files)} (the note beside each says why, in the drop folder's refused/)"]

    async def accounts() -> tuple[int, list[str]]:
        try:
            return await finance_demo.record_accounts(tenant)
        finally:
            await sql_store.close_pool()

    recorded, refused = asyncio.run(accounts())
    print(f"{recorded} last-paid account(s) recorded")
    return [f"accounts refused: {'; '.join(refused)}"] if refused else []


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Put the finance demo back to its start (development only).")
    parser.add_argument("--tenant", default=finance_demo.TENANT, help=f"the demo's tenant (default {finance_demo.TENANT})")
    parser.add_argument("--dry-run", action="store_true", help="count what would be cleared and change nothing")
    parser.add_argument("--empty", action="store_true", help="clear only: do not load the books again")
    parser.add_argument("--wait", type=float, default=60.0, help="seconds to wait for the jobs container to read the books (default 60)")
    args = parser.parse_args(argv)
    if settings.environment != "dev":
        fail("The finance reset runs on a development stack only: add ENVIRONMENT=dev to .env (a deployment never sets it).")
    mailbox = cat.load().world["MAIL_WATCH_MAILBOX"]
    try:
        counts, threads = asyncio.run(clear_rows(args.tenant, mailbox, dry_run=args.dry_run))
    except psycopg.errors.UndefinedTable as exc:
        fail(f"A table is missing ({exc.diag.table_name}): run `make appdata-migrate` first. Nothing was deleted.")
    files, mails = clear_drop_folder(dry_run=args.dry_run), clear_mailpit(dry_run=args.dry_run)
    held = ", ".join(f"{table} {n}" for table, n in counts.items() if n) or "nothing"
    print(f"{'Would clear' if args.dry_run else 'Cleared'} in tenant {args.tenant}: {held}; {threads} conversation(s) with their checkpoints; "
          f"{files} file(s) in the drop folder; Mailpit messages {'unknown (it is not up)' if mails is None else mails}.")
    if args.dry_run:
        return
    mail_demo.STATE.unlink(missing_ok=True)  # the last mail demo's salt and refs: they name mail that is gone
    if args.empty:
        print("Empty. `make finance-demo-files finance-demo-accounts finance-demo-drop` (or `make finance-reset`) loads the books.")
        return
    problems = reload_books(args.tenant, wait_seconds=args.wait)
    if problems:
        fail("\n".join(problems), 1)
    print("Ready for step 1b (`make finance-demo-swap`) or step 2 (`make mail-demo SCENARIO=13`): the books are loaded and nothing else is.")


def leave(code: int) -> NoReturn:
    """End the process once its output is out, without the interpreter's teardown. About one full run in four ended with "libc++abi: terminating due to uncaught exception of type
    std::__1::system_error: recursive_mutex lock failed" and `Abort trap: 6` on macOS, after the "Ready" line: a native library `wire()` loads destroyed a lock another of its threads still held,
    and `make` reported a failure for a reset that had finished. The cause was not found (a bare `wire()`, `--dry-run` and `--empty` never did it); nothing here needs the teardown, every connection
    is closed by the code that opened it."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def run(argv: Sequence[str] | None = None) -> NoReturn:
    """`main`, then `leave` with the code it ended with: 0, `fail`'s code, argparse's 2, or 1 for an exit that carried only a message."""
    try:
        main(argv)
    except SystemExit as stop:
        if isinstance(stop.code, str):
            print(stop.code, file=sys.stderr)
        leave(stop.code if isinstance(stop.code, int) else 1 if stop.code else 0)
    leave(0)


if __name__ == "__main__":
    run()
