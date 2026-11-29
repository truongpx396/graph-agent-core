"""An existing database gets the schema the app reads (ENGINEERING_PATTERNS.md 125).

postgres-init/ runs on a new volume only. `chat_sessions.approval_waiting` was added there and documented as "apply it by hand"; nobody did, and every
existing database answered GET /chat/approvals with a 500. `deploy/shared/appdata-migrate.sh` applies the re-runnable scripts on every `up` and every
release; these hold what would let that rot: a script left off its list, or an app container that does not wait. That the scripts can be run twice is
tests/integration/test_appdata_migrate_real_postgres.py's.
"""
import re

import pytest

from app.adapters.inbound.api import health
from tests.compose_project import REPO, services

SCRIPT = REPO / "deploy" / "shared" / "appdata-migrate.sh"
LISTED = re.findall(r"^\s+(\d\d-[a-z0-9-]+\.sql)(?: \\)?$", SCRIPT.read_text(encoding="utf-8"), re.MULTILINE)
BILLING = {path.name for path in (REPO / "packages" / "billing" / "src" / "credit_billing" / "sql").glob("*.sql")}  # `make billing-migrate`'s
FIRST_COVERED = 26  # what came before has had its upgrade by hand (README, "Database migrations")
BY_HAND: dict[str, str] = {}  # a newer script that cannot be applied unattended, and why


def test_every_newer_app_script_is_applied_to_an_existing_database():
    newer = {path.name for path in (REPO / "postgres-init").glob("*.sql") if int(path.name[:2]) >= FIRST_COVERED} - BILLING
    assert "27-chat-sessions-approval-waiting.sql" in LISTED, "the list is read from the script"
    assert newer - set(LISTED) - set(BY_HAND) == set(), "add it to deploy/shared/appdata-migrate.sh, or to BY_HAND with the reason"


def test_every_script_a_readiness_column_comes_from_is_applied():
    assert {script for _, _, script in health.APPDATA_COLUMNS} <= set(LISTED)


@pytest.mark.parametrize("env", ["dev", "prod"])
def test_every_app_container_that_reads_the_database_waits_for_the_schema(env):
    app = services(REPO / "deploy" / env / "app.yml")
    readers = {name for name, service in app.items() if "APPDATA_DATABASE_URL" in (service.get("environment") or {})}
    assert {"api", "agent-worker", "mcp-gateway"} <= readers
    waiting = {name for name, service in app.items() if (service.get("depends_on") or {}).get("appdata-migrate") == {"condition": "service_completed_successfully"}}
    assert readers <= waiting, f"{env}: start before the schema is there: {sorted(readers - waiting)}"
