"""Applies the package's schema scripts (`sql/*.sql`) to a database, for a host that has no init scripts of its own.

The scripts are re-runnable (`IF NOT EXISTS` throughout), so applying them is always safe and there is nothing to record: unlike billing's
migrations (credit_billing.migrate), no script here is ever changed in a way that needs a backfill. When one has to be, this grows a record
table then. The agent app does not call this: it keeps a byte-equal copy in postgres-init/ and deploy/shared/appdata-migrate.sh applies it.

All of it runs on the connection it is given, in that connection's one transaction, after a transaction-level advisory lock: two hosts
starting together would otherwise race `CREATE TABLE IF NOT EXISTS`, which is not a concurrency guard.

    CONNECTED_APPS_DATABASE_URL=postgresql://... python -m connected_apps.migrate
"""
import asyncio
import os
import re
import sys
from importlib import resources
from typing import Any

import psycopg

# The two-integer advisory lock form, a key space of its own. The first number spells "cam1".
LOCK_KEYS = (0x63616D31, 1)
_CONNECT = re.compile(r"^\\c(onnect)?\s+\S+\s*$")


def scripts() -> list[str]:
    """The shipped scripts, in the order to apply them."""
    return sorted(entry.name for entry in resources.files("connected_apps").joinpath("sql").iterdir() if entry.name.endswith(".sql"))


def read(name: str) -> str:
    return resources.files("connected_apps").joinpath("sql", name).read_text(encoding="utf-8")


def executable(name: str) -> str:
    """The script as SQL a driver can run: without its psql `\\connect` line (the host already chose the database). Any other psql meta-command
    is refused, naming the line, rather than sent to the server as a syntax error."""
    kept: list[str] = []
    for number, line in enumerate(read(name).splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("\\"):
            if _CONNECT.match(stripped):
                continue
            raise ValueError(f"{name}, line {number}: a psql meta-command cannot be applied through a database driver; only '\\connect' is removed")
        kept.append(line)
    return "\n".join(kept) + "\n"


async def apply(conn: psycopg.AsyncConnection[Any]) -> list[str]:
    """Apply every shipped script on `conn`, inside its transaction. Returns the names applied, in order."""
    await conn.execute("SELECT pg_advisory_xact_lock(%s, %s)", LOCK_KEYS)
    names = scripts()
    for name in names:
        await conn.execute(executable(name))  # no parameters: the simple-query protocol, which runs several statements
    return names


async def _main() -> int:
    url = os.environ.get("CONNECTED_APPS_DATABASE_URL", "")
    if not url:
        print("connected_apps.migrate: set CONNECTED_APPS_DATABASE_URL", file=sys.stderr)
        return 2
    # prepare_threshold=None: the URL may point at a transaction pooler, which cannot carry a prepared statement between transactions.
    async with await psycopg.AsyncConnection.connect(url, prepare_threshold=None) as conn:
        applied = await apply(conn)
    print("connected_apps.migrate: applied " + ", ".join(applied))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
