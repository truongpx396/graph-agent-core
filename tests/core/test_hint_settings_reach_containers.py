"""A container does not read `.env`, so a setting reaches it only through a line in the compose file (RUNTIME_PATTERNS.md 168).

Turn hints shipped with their settings in `Settings` and `.env.example` and no lines in `deploy/*/app.yml`: `HINTS_ENABLED=true` in `.env` changed host processes only, and the
API in a container kept answering `GET /chat/events` with a 404 (the route's answer while hints are off)."""
import pytest

from app.core.config import Settings
from tests.compose_project import REPO, load

NAMES = ["HINTS_ENABLED", "HINTS_MAX_PER_PERSON", "HINTS_MAX_AGE_SECONDS", "HINTS_KEEPALIVE_SECONDS", "HINTS_QUEUE_SIZE"]
# The API serves the route and the worker publishes: both read the flag, and a worker told "off" never publishes whatever the API says.
SERVICES = ["api", "agent-worker"]


def _compose_default(default: object) -> str:
    return str(default).lower() if isinstance(default, bool) else str(default)


@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("environment", ["dev", "prod"])
def test_the_hint_settings_reach_the_containers_with_settings_own_defaults(environment, service, name):
    services = load(REPO / "deploy" / environment / "app.yml")["services"]
    passed = (services[service].get("environment") or {}).get(name)

    assert passed == f"${{{name}:-{_compose_default(Settings.model_fields[name.lower()].default)}}}"
