"""The dev gateway's backup keys: one deployment per key, tried in `order` (deploy/dev/litellm-config.yaml, "BACKUP KEYS").

That the pinned image walks them is `make gateway-check`'s job (Docker). What is held here is the two things an edit can break without
anything complaining: the timeouts outgrowing a turn, and a YAML alias that makes two deployments one.
"""
from itertools import combinations
from pathlib import Path

import yaml

from app.core.config import Settings

DEV = yaml.safe_load((Path(__file__).resolve().parents[2] / "deploy/dev/litellm-config.yaml").read_text(encoding="utf-8"))


def test_a_silent_chat_call_has_tried_every_key_with_half_the_turn_left():
    """The keys' timeouts add up. Half the turn must be left: a routed call that went unanswered is repeated on `chat` after
    ROUTED_LLM_READ_TIMEOUT_SECONDS."""
    timeouts = [entry["litellm_params"]["timeout"] for entry in DEV["model_list"] if entry["model_name"] == "chat"]

    assert sum(timeouts) <= Settings.model_fields["request_timeout_seconds"].default / 2, timeouts


def test_no_fallback_alias_exists():
    """The local fallback answered under the name `chat`, and holds 32,000 tokens of a history that may reach 250,000."""
    assert "fallbacks" not in DEV["litellm_settings"] and "router_settings" not in DEV


def test_the_only_deployment_that_is_not_google_in_a_tier_is_one_groq_layer_after_every_google_key():
    """The decision of 2026-12-17: `chat` and `chat-medium` end on Groq, `chat-strong` does not, and nothing else (the local model above all) answers under a tier's name.
    Last in `order`, or a Groq answer would come while a Google key is still untried."""
    for tier in ("chat", "chat-medium", "chat-strong"):
        entries = [e for e in DEV["model_list"] if e["model_name"] == tier]
        other = [e for e in entries if not e["litellm_params"]["model"].startswith("gemini/")]
        google_orders = [e["litellm_params"]["order"] for e in entries if e["litellm_params"]["model"].startswith("gemini/")]

        assert len(other) == (0 if tier == "chat-strong" else 1), tier
        for entry in other:
            assert entry["litellm_params"]["model"].startswith("groq/") and entry["litellm_params"]["api_key"] == "os.environ/GROQ_API_KEY", tier
            assert entry["litellm_params"]["order"] > max(google_orders), tier


def test_the_opt_in_aliases_are_one_model_each_and_chat_backup_is_groqs():
    """`chat-backup` is a hosted model since 2026-12-17 and `chat-local` the Ollama one: the probes ask the local alias for Ollama's options, and an alias with two models is
    not one model's measurement (`toolcall_probe.alias_settings` refuses it)."""
    for alias, provider in (("chat-backup", "groq/"), ("chat-local", "ollama_chat/")):
        models = {e["litellm_params"]["model"] for e in DEV["model_list"] if e["model_name"] == alias}

        assert len(models) == 1 and next(iter(models)).startswith(provider), alias


def test_no_two_deployments_share_one_object_because_litellm_writes_each_ones_id_into_it():
    """`model_info: *price` instead of `{<<: *price}` gives two deployments one `id` (litellm 1.94.1, `Router.set_model_list`), so a key that
    is refused takes the others out with it."""
    for first, second in combinations(DEV["model_list"], 2):
        for section in ("litellm_params", "model_info"):
            assert first[section] is not second[section], f"{first['model_name']} and {second['model_name']} share {section}"
