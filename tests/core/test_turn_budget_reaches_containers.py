"""Compose sets each token budget whether or not `.env` does, so a default raised only in Settings would never reach a container."""
import pytest

from app.core.config import Settings
from tests.compose_project import REPO, load


@pytest.mark.parametrize("name", ["MAX_TOKENS_PER_TURN", "CONTEXT_WINDOW_TOKENS", "HISTORY_TOKEN_CEILING", "HISTORY_TOKEN_FLOOR"])
@pytest.mark.parametrize("environment", ["dev", "prod"])
def test_the_containers_default_budgets_are_settings_own(environment, name):
    services = load(REPO / "deploy" / environment / "app.yml")["services"]
    passed = {s["environment"][name] for s in services.values() if name in (s.get("environment") or {})}

    assert passed == {f"${{{name}:-{Settings.model_fields[name.lower()].default}}}"}


def test_production_containers_default_cost_ceiling_is_settings_own():
    services = load(REPO / "deploy/prod/app.yml")["services"]
    passed = {s["environment"]["MAX_COST_USD_PER_TURN"] for s in services.values() if "MAX_COST_USD_PER_TURN" in (s.get("environment") or {})}

    assert [float(value.removeprefix("${MAX_COST_USD_PER_TURN:-").removesuffix("}")) for value in passed] == [Settings.model_fields["max_cost_usd_per_turn"].default]
