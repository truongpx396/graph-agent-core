"""Unconfigured, the package refuses instead of guessing a database; configured, it hands out exactly what the host gave it."""
from contextlib import asynccontextmanager

import pytest

import connected_apps
from connected_apps import host
from connected_apps.settings import ConnectedAppsSettings


class _Source:
    def __init__(self) -> None:
        self.events: list[str] = []

    @asynccontextmanager
    async def _connection(self):
        self.events.append("enter")
        try:
            yield "the-connection"
        except BaseException as exc:
            self.events.append(f"rollback:{type(exc).__name__}")
            raise
        else:
            self.events.append("commit")

    def connection(self):
        return self._connection()


class _Flows:
    async def put(self, key, value, ttl_seconds):
        return None

    async def peek(self, key):
        return None

    async def take(self, key):
        return None


@pytest.fixture(autouse=True)
def _forget():
    host.unconfigure()
    yield
    host.unconfigure()


@pytest.mark.parametrize("accessor", [host.connection, host.flows, host.settings, host.transport])
def test_every_accessor_refuses_until_the_host_configures_the_package(accessor):
    with pytest.raises(connected_apps.ConnectionsNotConfiguredError):
        accessor()


async def test_the_hosts_transaction_is_the_one_the_package_gets():
    source = _Source()
    connected_apps.configure(source=source, flows=_Flows(), settings=ConnectedAppsSettings(_env_file=None))

    async with host.connection() as conn:
        assert conn == "the-connection"
    with pytest.raises(ValueError, match="boom"):
        async with host.connection():
            raise ValueError("boom")

    assert source.events == ["enter", "commit", "enter", "rollback:ValueError"]


def test_settings_left_out_are_read_from_the_environment_when_configured(monkeypatch):
    monkeypatch.setenv("CONNECTED_APPS_ENABLED", "gmail,notion")
    flows = _Flows()

    connected_apps.configure(source=_Source(), flows=flows)

    assert host.settings().enabled_app_ids == ["gmail", "notion"]
    assert host.flows() is flows
    assert host.transport() is None


def test_unconfigure_forgets():
    connected_apps.configure(source=_Source(), flows=_Flows(), settings=ConnectedAppsSettings(_env_file=None))
    connected_apps.unconfigure()

    with pytest.raises(connected_apps.ConnectionsNotConfiguredError):
        host.settings()
