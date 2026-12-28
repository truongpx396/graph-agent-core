"""The app keeps a COPY of the connected apps package's schema, because docker-compose builds a new volume from postgres-init/ (as
tests/core/test_billing_package_copies.py holds for billing). The package's file is canonical; this fails the build when the copy drifts, and
when the copy is not applied to an existing database."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PACKAGE_SCRIPT = REPO / "packages" / "connections" / "src" / "connected_apps" / "sql" / "001-connections.sql"
APP_COPY = REPO / "postgres-init" / "50-connected-apps.sql"


def test_the_init_script_is_byte_equal_to_the_one_the_package_ships():
    assert APP_COPY.read_bytes() == PACKAGE_SCRIPT.read_bytes(), (
        "postgres-init/50-connected-apps.sql drifted from packages/connections/src/connected_apps/sql/001-connections.sql: edit the package's and copy it over"
    )


def test_the_package_ships_only_the_script_this_test_compares():
    assert sorted(path.name for path in PACKAGE_SCRIPT.parent.glob("*.sql")) == [PACKAGE_SCRIPT.name], (
        "a new package script needs its copy in postgres-init/ and a comparison here"
    )


def test_the_byte_comparison_would_notice_a_single_changed_byte(tmp_path):
    drifted = tmp_path / APP_COPY.name
    drifted.write_bytes(PACKAGE_SCRIPT.read_bytes() + b" ")

    assert drifted.read_bytes() != PACKAGE_SCRIPT.read_bytes()


def test_an_existing_database_gets_the_copy():
    assert "  50-connected-apps.sql" in (REPO / "deploy" / "shared" / "appdata-migrate.sh").read_text(encoding="utf-8")
