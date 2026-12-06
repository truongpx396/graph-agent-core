"""`scripts/jobs/expire_system_runs.py` (specs/032): the operator's entry to the sweep that cancels unanswered team runs.

The sweep is `tests/agent/runtime/test_system_run_expiry.py`; this is what the job adds: a dry run needs no checkpointer, a real run opens and always closes it, and what the
operator is told."""
import pytest

from app.agent.runtime import system_run_expiry
from app.agent.runtime.system_run_expiry import ExpiryResult
from app.ports.outbound.checkpointing import checkpointing
from scripts.jobs import expire_system_runs
from tests.fakes.sessions import InMemoryCheckpointing


@pytest.fixture
def saver():
    fake = InMemoryCheckpointing()
    with checkpointing.overriding(fake):
        yield fake


@pytest.fixture
def sweep(monkeypatch):
    calls: list[bool] = []

    async def fake_sweep(*, dry_run=False, **_):
        calls.append(dry_run)
        return ExpiryResult(cancelled=2, cleared=1, failed=0, dry_run=dry_run)

    monkeypatch.setattr(expire_system_runs, "cancel_unanswered", fake_sweep)
    return calls


async def test_a_real_run_opens_the_checkpointer_and_closes_it(saver, sweep):
    result = await expire_system_runs.run_sweep()

    assert (result.cancelled, sweep) == (2, [False]) and saver.opened and saver.closed


async def test_the_checkpointer_is_closed_even_when_the_sweep_fails(saver, monkeypatch):
    async def broken(**_):
        raise ConnectionError("down")

    monkeypatch.setattr(expire_system_runs, "cancel_unanswered", broken)

    with pytest.raises(ConnectionError):
        await expire_system_runs.run_sweep()

    assert saver.closed


async def test_a_dry_run_never_opens_the_checkpointer(saver, sweep):
    result = await expire_system_runs.run_sweep(dry_run=True)

    assert (result.dry_run, sweep) == (True, [True]) and not saver.opened


def test_the_operator_is_told_what_happened_in_words():
    assert expire_system_runs.describe(ExpiryResult(cancelled=0, cleared=0, failed=0)) == "Nothing to cancel."
    said = expire_system_runs.describe(ExpiryResult(cancelled=3, cleared=1, failed=2))
    assert "Cancelled 3" in said and "1 had nothing paused" in said and "2 could not be cancelled" in said
    assert expire_system_runs.describe(ExpiryResult(cancelled=4, cleared=0, failed=0, dry_run=True)) == "Would cancel 4 unanswered team run(s)."
    assert "ceiling" in expire_system_runs.describe(ExpiryResult(cancelled=system_run_expiry.SWEEP_BATCH_SIZE, cleared=0, failed=0))
