"""The LiteLLM gateway the model under test is asked through: the dev stack's model list, and nothing that lets another model answer.

Why a gateway and not the provider's API: it is how the app reaches the model, and `gemini/` there carries Gemini's thought signatures from one
tool call to the next (deploy/dev/litellm-config.yaml). Why not the running dev stack: behind its Google keys `chat` has a Groq deployment (the
last layer), which answers when Google refuses, still named `chat`, and would be scored as Gemini's.
"""
from pathlib import Path
from typing import Any

import yaml

DEV_CONFIG = Path(__file__).resolve().parents[2] / "deploy" / "dev" / "litellm-config.yaml"
# Copied, not filtered out: a setting added to the dev config must not reach the eval gateway until someone decides it may.
_KEPT_SETTINGS = ("drop_params", "num_retries", "request_timeout")
# Every key a dev model entry reads from the environment starts with this.
KEY_PREFIX = "GOOGLE_API_KEY"


def _is_google_or_keyless(entry: dict[str, Any]) -> bool:
    """A deployment that reads a key which is not a Google one is another provider's model (the Groq last layer, `chat-backup`): it is left out, because it would
    answer under a tier's name once the Google keys fail. The eval container is handed Google keys only (`provider_keys`), so it could not answer anyway; this makes
    that the config's property and not an accident of what the environment holds."""
    key = entry["litellm_params"].get("api_key")
    return not isinstance(key, str) or key.removeprefix("os.environ/").startswith(KEY_PREFIX)


def eval_config(source: Path = DEV_CONFIG) -> dict[str, Any]:
    """The dev model list without `fallbacks`, callbacks, budgets or spend logs, and without any deployment that is not Gemini's (or a local, keyless one)."""
    dev = yaml.safe_load(source.read_text(encoding="utf-8"))
    return {
        "model_list": [entry for entry in dev["model_list"] if _is_google_or_keyless(entry)],
        "litellm_settings": {k: v for k, v in dev["litellm_settings"].items() if k in _KEPT_SETTINGS},
        "general_settings": {"master_key": dev["general_settings"]["master_key"]},
    }


def provider_keys(environ: dict[str, str]) -> dict[str, str]:
    """The Google keys to hand the gateway: the first, and any backups set."""
    return {name: value for name, value in environ.items() if name.startswith(KEY_PREFIX) and value.strip()}
