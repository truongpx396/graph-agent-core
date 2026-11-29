"""The runtime still sends what was recorded (specs/025 C5). The OpenAPI document holds the SHAPE of each event; these hold the SEQUENCES a client is built
against. A deliberate change is re-recorded with `make contract-record`, and the diff of `recordings/` is the change a client will see."""
import inspect
import json
import os
from pathlib import Path
from typing import Any

import pytest

from tests.contract.runtime import Normaliser, Runtime
from tests.contract.scenarios import SCENARIOS
from tests.openapi_conformance import event_schema, load, validator

RECORDINGS = Path(__file__).parent / "recordings"


async def _record(name: str, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    scenario = SCENARIOS[name]
    async with Runtime(monkeypatch) as runtime:
        extra = (monkeypatch,) if len(inspect.signature(scenario).parameters) == 2 else ()
        steps = await scenario(runtime, *extra)
    return {"scenario": name, "about": (scenario.__doc__ or "").strip().splitlines()[0], "steps": Normaliser(steps)(steps)}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_the_turn_is_still_what_was_recorded(name, monkeypatch):
    actual = await _record(name, monkeypatch)
    path = RECORDINGS / f"{name}.json"
    if os.environ.get("CONTRACT_RECORD"):
        path.write_text(json.dumps(actual, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    recorded = json.loads(path.read_text(encoding="utf-8"))

    assert actual == recorded, f"{name}: what a client receives changed. If that is intended, run `make contract-record` and review the diff."


def test_there_is_one_recording_for_each_scenario():
    assert sorted(path.stem for path in RECORDINGS.glob("*.json")) == sorted(SCENARIOS)


def _route(document: dict[str, Any], path: str) -> str:
    """The document's path template for a concrete path."""
    bare = path.split("?")[0].split("/")
    return next(
        template for template in document["paths"]
        if len(template.split("/")) == len(bare) and all(t == b or t.startswith("{") for t, b in zip(template.split("/"), bare, strict=True))
        and (template in path.split("?")[0] or "{" in template)
    )


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_every_recorded_event_and_body_matches_the_committed_document(name):
    """The recordings are what an adapter is written against, normalised values included, so they must be valid in their own right."""
    document = load("openapi.json")
    for step in json.loads((RECORDINGS / f"{name}.json").read_text(encoding="utf-8"))["steps"]:
        method, path = step["request"]["method"].lower(), step["request"]["path"]
        route = _route(document, path)
        assert step["status"] == 200, (name, path)
        if "frames" in step:
            check = validator(document, event_schema(document, route, method))
            for frame in step["frames"]:
                check.validate(frame["data"])
        else:
            schema = document["paths"][route][method]["responses"]["200"]["content"]["application/json"]["schema"]
            validator(document, schema).validate(step["json"])
