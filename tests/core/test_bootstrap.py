"""The composition root (`app/bootstrap.py`): every port has exactly one production adapter, and each matches its Protocol.

`tests/conftest.py` has already called `wire()` by the time these run, and some autouse fixtures bind fakes over a slot, so the production
adapters are read from `bootstrap.adapters()` rather than from the slots."""
import importlib
import importlib.util
import pkgutil

import app.domains
import app.ports.outbound
from app import bootstrap
from app.ports.slot import PortNotBoundError, Slot, all_slots
from tests.fakes.conformance import mismatches


def _import_every_port_module() -> None:
    """The platform's ports, and each business module's own (`app/domains/<module>/ports.py`), for a module that has one: a domain
    made only of shared and connected-app tools (`assistant`) keeps no records, so it has no port."""
    for module in pkgutil.iter_modules(app.ports.outbound.__path__):
        importlib.import_module(f"app.ports.outbound.{module.name}")
    for module in pkgutil.iter_modules(app.domains.__path__):
        name = f"app.domains.{module.name}.ports"
        if module.ispkg and module.name != "shared" and importlib.util.find_spec(name) is not None:
            importlib.import_module(name)


def test_every_port_has_a_production_adapter_and_no_adapter_is_for_a_port_that_does_not_exist():
    """Adding a port without its entry in `bootstrap.adapters()` (or the reverse) is a failure here, not a PortNotBoundError in production."""
    _import_every_port_module()

    assert set(all_slots()) == set(bootstrap.adapters())


def test_each_production_adapter_conforms_to_its_protocol():
    _import_every_port_module()

    problems = {
        slot.name: found for slot, adapter in bootstrap.adapters().items() if (found := mismatches(slot.port, adapter))
    }
    assert not problems, problems


def test_the_checker_can_fail():
    """A conformance check that cannot fail proves nothing: a method with the wrong parameters, or a sync one, or a missing one."""

    class Port:
        async def get(self, tenant: str) -> int: ...
        async def put(self, tenant: str, value: int) -> None: ...

    class Wrong:
        async def get(self, tenant_id: str) -> int:
            return 0

        def put(self, tenant: str, value: int) -> None:
            return None

    class Missing:
        pass

    assert [m.split(":")[0] for m in mismatches(Port, Wrong())] == ["get", "put"]
    assert sorted(m.split(":")[0] for m in mismatches(Port, Missing())) == ["get", "put"]


def test_wire_leaves_nothing_unbound():
    _import_every_port_module()
    bootstrap.wire()

    bootstrap.verify_wired()


def test_wire_does_not_replace_an_adapter_that_was_chosen():
    _import_every_port_module()
    slot = next(iter(bootstrap.adapters()))
    chosen = object()
    with slot.overriding(chosen):  # type: ignore[arg-type] - any object stands in for the adapter
        bootstrap.wire()
        assert slot.get() is chosen


def test_verify_wired_names_what_is_missing():
    _import_every_port_module()
    slot: Slot = next(iter(bootstrap.adapters()))
    original = slot.get()
    slot._adapter = None  # the one place a test reaches inside: an unbound slot is the state under test
    try:
        try:
            bootstrap.verify_wired()
        except PortNotBoundError as exc:
            assert slot.name in str(exc)
        else:
            raise AssertionError("verify_wired accepted an unbound port")
    finally:
        slot._adapter = original


async def test_close_adapters_ends_the_mcp_connections_and_the_qdrant_and_ml_service_clients_a_process_opened(monkeypatch):
    """The API and the workers call this where they stop, instead of importing the adapters themselves."""
    closed = []

    async def close_all():
        closed.append("mcp")

    async def close_qdrant():
        closed.append("qdrant")

    async def close_ml():
        closed.append("ml-service")

    monkeypatch.setattr(bootstrap, "close_all_connections", close_all)
    monkeypatch.setattr(bootstrap, "close_qdrant_client", close_qdrant)
    monkeypatch.setattr(bootstrap, "close_ml_client", close_ml)

    await bootstrap.close_adapters()

    assert sorted(closed) == ["mcp", "ml-service", "qdrant"]
