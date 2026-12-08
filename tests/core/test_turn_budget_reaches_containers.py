"""Compose sets each token budget whether or not `.env` does, so a default raised only in Settings would never reach a container."""
import pytest

from app.core.config import Settings
from tests.compose_project import REPO, load


# The turn's time limit and the reclaim idle that must outlast it: before they were passed, REQUEST_TIMEOUT_SECONDS in `.env` changed host processes only, so a
# team run on the containers still timed out at 60 s (specs/034, Part 5).
@pytest.mark.parametrize(
    "name", ["MAX_TOKENS_PER_TURN", "CONTEXT_WINDOW_TOKENS", "HISTORY_TOKEN_CEILING", "HISTORY_TOKEN_FLOOR", "REQUEST_TIMEOUT_SECONDS", "AGENT_WORKER_RECLAIM_IDLE_SECONDS"]
)
@pytest.mark.parametrize("environment", ["dev", "prod"])
def test_the_containers_default_budgets_are_settings_own(environment, name):
    services = load(REPO / "deploy" / environment / "app.yml")["services"]
    passed = {s["environment"][name] for s in services.values() if name in (s.get("environment") or {})}

    assert passed == {f"${{{name}:-{Settings.model_fields[name.lower()].default}}}"}


@pytest.mark.parametrize("name", ["MAX_COST_USD_PER_TURN", "MAX_COST_USD_PER_TENANT_PER_DAY"])
def test_production_containers_default_cost_ceilings_are_settings_own(name):
    services = load(REPO / "deploy/prod/app.yml")["services"]
    passed = {s["environment"][name] for s in services.values() if name in (s.get("environment") or {})}

    assert [float(value.removeprefix(f"${{{name}:-").removesuffix("}")) for value in passed] == [Settings.model_fields[name.lower()].default]


def test_the_daily_tenant_cap_leaves_room_for_many_turns_at_once():
    """Each running turn holds the per-turn ceiling against it (cost/budget_holds.py): raising that alone cut a tenant to ten turns at once."""
    fields = Settings.model_fields

    assert fields["max_cost_usd_per_tenant_per_day"].default >= 40 * fields["max_cost_usd_per_turn"].default
