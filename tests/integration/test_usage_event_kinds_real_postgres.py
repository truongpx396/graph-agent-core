"""53-usage-event-kinds.sql against a REAL Postgres: a database made before it refuses a `mail_classify` row, and one made after takes it.

The migration replaces a CHECK, which locks the table, so it runs in a schema of its own instead of the one the other tests write to."""
import uuid

import psycopg
import pytest
from psycopg import errors as pg_errors

from tests.containers import ensure_postgres
from tests.integration.schema_reapply import script_sql

pytestmark = pytest.mark.integration
INSERT = "INSERT INTO usage_events (event_id, tenant, principal, thread_id, kind, model_alias) VALUES (%s, 'acme', 'alice', 't1', %s, 'chat')"


@pytest.fixture
def conn():
    with psycopg.connect(ensure_postgres()["appdata_database_url"], autocommit=True) as conn:
        schema = f"kinds_{uuid.uuid4().hex[:10]}"
        conn.execute(f"CREATE SCHEMA {schema}")
        conn.execute(f"SET search_path = {schema}")
        conn.execute(script_sql("19-usage-events.sql"))
        yield conn
        conn.execute(f"DROP SCHEMA {schema} CASCADE")


def test_an_existing_table_takes_the_new_kinds_once_migrated_and_still_refuses_a_nonsense_one(conn):
    conn.execute(INSERT, ("old", "chat"))
    with pytest.raises(pg_errors.CheckViolation):
        conn.execute(INSERT, ("refused", "mail_classify"))

    conn.execute(script_sql("53-usage-event-kinds.sql"))
    before = conn.execute("SELECT oid FROM pg_constraint WHERE conrelid = 'usage_events'::regclass AND conname = 'usage_events_kind_check'").fetchone()
    conn.execute(script_sql("53-usage-event-kinds.sql"))  # every `up` and release applies it again
    after = conn.execute("SELECT oid FROM pg_constraint WHERE conrelid = 'usage_events'::regclass AND conname = 'usage_events_kind_check'").fetchone()

    assert before == after, "the second run replaces nothing"
    conn.execute(INSERT, ("mail", "mail_classify"))
    conn.execute(INSERT, ("memory", "memory_suggestions"))
    with pytest.raises(pg_errors.CheckViolation):
        conn.execute(INSERT, ("nonsense", "banana"))
