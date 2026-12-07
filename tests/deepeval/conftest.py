"""Fixtures for the DeepEval tier (`@pytest.mark.deepeval`, `make deepeval`; ENGINEERING_PATTERNS.md pattern 48).

Layout: `platform/` is what every domain's agent must do, run on each; `domains/<domain>/` cases are that domain's own work. Both judge a
WHOLE turn, after the tools have answered: `make prompt-check` already checks the first decision a prompt leads to.

- Target (`DEEPEVAL_TARGET`, default `chat`): the model behind that alias of deploy/dev/litellm-config.yaml, asked through a LiteLLM container
  with the same entries and no fallbacks (`gateway.py`), so another model can never answer for it. Dev's `chat` is a free-tier Gemini model
  (GOOGLE_API_KEY). Production runs whatever `LLM_CHAT_MODEL` names: this tier says nothing about that model unless it is the same one.
  `DEEPEVAL_TARGET_RPM` (default 12) paces the calls under the free tier's per-minute limit.
- Judge: a failover chain over whichever providers have a key (`judge_providers.py`), Groq first.
- World: each case's data behind every port (`world.py`), so nothing here needs Postgres, Qdrant, Redis or a sandbox.
- Report: `scoring.py`. A failed check does not fail the run; a case that could not run does.
"""
import os
from contextlib import ExitStack

import pytest
import yaml

from tests.deepeval import scoring
from tests.deepeval.fallback import build_chain, make_judge
from tests.deepeval.gateway import KEY_PREFIX, eval_config, provider_keys
from tests.deepeval.harness import Conversation, Target, pin_graph_settings
from tests.deepeval.judge_providers import build_judge_models
from tests.deepeval.world import World


@pytest.fixture(scope="session")
def eval_target() -> Target:
    from langchain_core.rate_limiters import InMemoryRateLimiter

    from tests.containers import ensure_litellm

    keys = provider_keys(dict(os.environ))
    if KEY_PREFIX not in keys:
        pytest.fail(f"{KEY_PREFIX} is not set: the model under test is a Gemini model. Get a key at https://aistudio.google.com/app/apikey")
    config = eval_config()
    alias = os.environ.get("DEEPEVAL_TARGET") or "chat"
    aliases = {entry["model_name"] for entry in config["model_list"]}
    if alias not in aliases:
        pytest.fail(f"DEEPEVAL_TARGET={alias!r} is not an alias of the dev gateway: {sorted(aliases)}")
    info = ensure_litellm(yaml.safe_dump(config, sort_keys=False), keys)
    per_minute = float(os.environ.get("DEEPEVAL_TARGET_RPM") or 12)
    limiter = InMemoryRateLimiter(requests_per_second=per_minute / 60, max_bucket_size=2)
    return Target(info["base_url"], config["general_settings"]["master_key"], alias, limiter)


@pytest.fixture(scope="session")
def deepeval_judge():
    models = build_judge_models()
    if not models:
        pytest.fail("no judge: set GROQ_API_KEY, GOOGLE_API_KEY, PLUGSKY_API_KEY or OPENROUTER_API_KEY (tests/deepeval/judge_providers.py)")
    return make_judge(build_chain(models))


@pytest.fixture
def open_chat(eval_target, monkeypatch):
    """`open_chat(domain, world)`: a new conversation with that domain's agent, over that world, for the length of the case."""
    pin_graph_settings(monkeypatch, eval_target)
    with ExitStack() as worlds:

        def open_(domain: str, world: World, *, ctx: dict | None = None) -> Conversation:
            worlds.enter_context(world.bound())
            return Conversation(domain, eval_target, ctx=ctx)

        yield open_


@pytest.fixture
def scorer(request, deepeval_judge, usage_event_sink):
    case = request.node.nodeid.split("tests/deepeval/")[-1]
    yield scoring.Scorer(case, deepeval_judge)
    scoring.MODEL_CALLS[case] = len(usage_event_sink)  # one usage event per model call, subagents included


def pytest_exception_interact(node, call, report):
    """A per-DAY quota does not come back for a rerun or for the next case, so the run stops at the first one. The first CI run of this suite
    spent 27 minutes rerunning 15 cases against a Gemini quota that would not reset for 12 hours. Google names it
    `GenerateRequestsPerDayPerProjectPerModel`; the free tier allows `gemini-3.5-flash-lite` 500 a day per project (2026-12-01)."""
    if "PerDay" in str(call.excinfo.value):
        pytest.exit(
            "a daily free-tier quota is spent, so no more cases can run today (Google resets at midnight Pacific time). "
            "The cases that did run are in the report.",
            returncode=1,
        )


def pytest_terminal_summary(terminalreporter):
    scoring.publish(terminalreporter.write_line)
