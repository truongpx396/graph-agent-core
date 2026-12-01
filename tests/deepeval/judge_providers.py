"""Who grades, and in what order. Every judge is an OpenAI-compatible endpoint, so a provider is a base URL, a key and a model list.

The chain itself (what counts as transient, the hand-over, the cooldown, the log line) is `tests/deepeval/fallback.py`. A provider is in the chain
when its key is set; at least one must be. In try-order:

1. Groq (`GROQ_API_KEY`): `openai/gpt-oss-120b` first. It grades because it is a different model family from the Gemini under test, and it
   spends none of Google's quota, which the target needs. Free tier: its own tokens-per-day limit per model.
2. Google (`GOOGLE_API_KEY`): `gemini-3.1-flash-lite`, never the model under test (`gemini-3.5-flash-lite`, the dev `chat` alias): a model
   grading its own answer is no check.
3. Plugsky (`PLUGSKY_API_KEY`): `plugsky-micro`, then `plugsky-lite`. Kept on the owner's say. Its free tier refused every request on
   2026-12-01 ("135 of 120 requests this minute for this free_global" after a handful of ours), so do not count on it; the chain moves past it.
4. OpenRouter (`OPENROUTER_API_KEY`): two large `:free` models. Account-wide limits of 20 a minute and 50 a day. `:free` ids churn, and a
   retired one returns 404, which is not transient and fails loudly: re-pick from openrouter.ai/models?variant=free.

Each model list can be overridden (comma-separated; `none` switches that provider off even with its key set). Keep the model under test out of
them. A longer chain is not more capacity where the limit is per account.

Why OpenAI-compatible for Google too: deepeval's `GeminiModel` sends a schema Google's API rejects for some metrics (`additionalProperties`,
raised client-side by google-genai), which is why this suite once needed a second judge fixture. `LocalModel` asks for JSON in the prompt.

No deepeval, openai or SDK import at module level: the default suite collects this directory without deepeval installed.
"""
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from tests.deepeval.fallback import model_list


@dataclass(frozen=True)
class JudgeProvider:
    name: str
    api_key_env: str
    base_url: str
    models_env: str
    default_models: tuple[str, ...]


GROQ = JudgeProvider(
    "groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1", "DEEPEVAL_GROQ_MODELS", ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b")
)
GOOGLE = JudgeProvider(
    "google", "GOOGLE_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai/", "DEEPEVAL_GOOGLE_MODELS", ("gemini-3.1-flash-lite",)
)
# `DEEPEVAL_BACKUP_MODEL` is the original name, kept so an existing `.env` works.
PLUGSKY = JudgeProvider("plugsky", "PLUGSKY_API_KEY", "https://api.plugsky.com/v1", "DEEPEVAL_BACKUP_MODEL", ("plugsky-micro", "plugsky-lite"))
OPENROUTER = JudgeProvider(
    "openrouter",
    "OPENROUTER_API_KEY",
    "https://openrouter.ai/api/v1",
    "DEEPEVAL_OPENROUTER_MODEL",
    ("nvidia/nemotron-3-ultra-550b-a55b:free", "google/gemma-4-31b-it:free"),
)
JUDGE_PROVIDERS = (GROQ, GOOGLE, PLUGSKY, OPENROUTER)


def judge_chain_spec(environ: Mapping[str, str] | None = None) -> list[tuple[JudgeProvider, str]]:
    """The enabled `(provider, model)` links in try-order. A blank key (how CI passes an unset secret) is not set."""
    env = os.environ if environ is None else environ
    return [
        (provider, model)
        for provider in JUDGE_PROVIDERS
        if (env.get(provider.api_key_env) or "").strip()
        for model in model_list(env.get(provider.models_env), provider.default_models)
    ]


def build_judge_models(environ: Mapping[str, str] | None = None) -> list[Any]:
    """A deepeval `LocalModel` per link, at temperature 0: a grader must not vary between identical calls."""
    spec = judge_chain_spec(environ)
    if not spec:
        return []
    from deepeval.models import LocalModel

    env = os.environ if environ is None else environ
    return [
        LocalModel(model=model, api_key=env[provider.api_key_env].strip(), base_url=provider.base_url, temperature=0)
        for provider, model in spec
    ]
