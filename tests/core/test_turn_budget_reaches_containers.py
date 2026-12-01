"""Compose sets MAX_TOKENS_PER_TURN whether or not `.env` does, so a default raised only in Settings would never reach a container."""
import pytest

from app.core.config import Settings
from tests.compose_project import REPO, load


@pytest.mark.parametrize("environment", ["dev", "prod"])
def test_the_containers_default_turn_budget_is_settings_own(environment):
    services = load(REPO / "deploy" / environment / "app.yml")["services"]
    passed = {s["environment"]["MAX_TOKENS_PER_TURN"] for s in services.values() if "MAX_TOKENS_PER_TURN" in (s.get("environment") or {})}

    assert passed == {f"${{MAX_TOKENS_PER_TURN:-{Settings.model_fields['max_tokens_per_turn'].default}}}"}
