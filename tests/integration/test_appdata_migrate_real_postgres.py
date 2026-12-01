"""`deploy/shared/appdata-migrate.sh` brings an old database up to date, in the production Postgres image (ENGINEERING_PATTERNS.md 125).

Its own throwaway container: it takes the newer tables and column away first, which the shared test database could not survive. Self-skips without Docker."""
import time

import pytest

from tests.compose_project import REPO, services
from tests.containers import _require_docker

pytestmark = pytest.mark.integration


def test_an_old_database_gets_what_it_lacks_and_a_second_run_changes_nothing():
    _require_docker("Postgres for the schema script")
    from testcontainers.core.container import DockerContainer

    image = services(REPO / "deploy" / "prod" / "docker-compose.yml")["appdata-migrate"]["image"]
    container = (
        DockerContainer(image)
        .with_env("POSTGRES_USER", "langfuse")
        .with_env("POSTGRES_PASSWORD", "drill")
        .with_env("POSTGRES_DB", "postgres")
        .with_volume_mapping(str(REPO / "postgres-init"), "/docker-entrypoint-initdb.d", mode="ro")
        .with_volume_mapping(str(REPO / "deploy" / "shared" / "appdata-migrate.sh"), "/appdata-migrate.sh", mode="ro")
    )
    container.start()
    try:
        def run(*command: str) -> tuple[int, str]:
            # Over TCP with a password, as the service connects.
            environment = {"PGHOST": "127.0.0.1", "PGUSER": "langfuse", "PGPASSWORD": "drill", "SCHEMA_DIR": "/docker-entrypoint-initdb.d"}
            code, output = container.get_wrapped_container().exec_run(list(command), environment=environment)
            return code, output.decode()

        def sql(statement: str) -> str:
            code, output = run("psql", "-X", "-d", "appdata", "-v", "ON_ERROR_STOP=1", "-Atc", statement)
            assert code == 0, output
            return output.strip()

        present = (
            "SELECT count(*) FILTER (WHERE column_name = 'approval_waiting'), to_regclass('chat_feedback') IS NOT NULL, to_regclass('budget_policies') IS NOT NULL, "
            "to_regclass('usage_events_conversation_idx') IS NOT NULL FROM information_schema.columns WHERE table_name = 'chat_sessions'"
        )
        for _ in range(90):  # the init scripts run first, on a server that does not listen on TCP yet
            if run("pg_isready")[0] == 0:
                break
            time.sleep(1)
        sql("ALTER TABLE chat_sessions DROP COLUMN approval_waiting; DROP TABLE chat_feedback, budget_policies; DROP INDEX usage_events_conversation_idx")
        sql("INSERT INTO chat_sessions (thread_id, tenant, principal, title) VALUES ('t1', 'ecorp', 'alice', 'kept')")
        assert sql(present) == "0|f|f|f"

        for attempt in ("first", "second"):
            code, output = run("sh", "/appdata-migrate.sh")
            assert code == 0, f"{attempt} run: {output}"
            assert sql(present) == "1|t|t|t"
        assert sql("SELECT title, approval_waiting IS NULL FROM chat_sessions") == "kept|t", "an old row is unmarked, so it is looked at once"
    finally:
        container.stop()
