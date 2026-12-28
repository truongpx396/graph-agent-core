"""The schema scripts as a driver runs them: in order, after the advisory lock, without psql's `\\connect`."""
import pytest

from connected_apps import migrate


class FakeConnection:
    def __init__(self):
        self.statements: list[tuple[str, tuple]] = []

    async def execute(self, sql, params=()):
        self.statements.append((sql, tuple(params)))


def test_the_package_ships_its_schema():
    assert migrate.scripts() == ["001-connections.sql"]
    assert "CREATE TABLE IF NOT EXISTS ca_connections" in migrate.read("001-connections.sql")


def test_the_connect_line_is_removed_and_nothing_else():
    original = migrate.read("001-connections.sql")
    runnable = migrate.executable("001-connections.sql")

    assert "\\connect appdata" in original and "\\connect" not in runnable
    assert runnable.count("CREATE ") == original.count("CREATE ")


def test_any_other_psql_meta_command_is_refused_by_line(monkeypatch):
    monkeypatch.setattr(migrate, "read", lambda name: "\\connect appdata\nSELECT 1;\n\\i other.sql\n")

    with pytest.raises(ValueError, match="line 3"):
        migrate.executable("x.sql")


async def test_apply_takes_the_lock_first_then_runs_every_script_in_order():
    conn = FakeConnection()

    applied = await migrate.apply(conn)

    assert applied == migrate.scripts()
    lock, *scripts = conn.statements
    assert lock == ("SELECT pg_advisory_xact_lock(%s, %s)", migrate.LOCK_KEYS)
    assert [sql for sql, _ in scripts] == [migrate.executable(name) for name in applied]
