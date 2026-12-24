"""Every local model in the dev gateway config states a price, and the per-person budget the configs name is the
one the script creates.

Why a price for a free local model: a model LiteLLM has no price for is `null` to the app (every call counted
unpriced, and `UNPRICED_MODEL_POLICY=block` would refuse it), and a model priced at exactly 0 is skipped by
LiteLLM's budget checks, so neither the app key's `max_budget` nor the per-person budget could trip. Measured
on the 1.94.1 image before the prices were added: `chat`, `chat-backup` and `embed` reported 0 and `vision`
null. These are shadow prices, not a bill (litellm-config.yaml says so); this file keeps them real, plain
numbers the app can read.

Static, reading YAML. That LiteLLM computes spend from them was run against its Router in a scratch script (a
`model_info` price gave 10 x 1e-7 + 20 x 2e-7 = 5e-6; a model with none gave nothing); a mock can't show it.
"""
from collections import defaultdict
from pathlib import Path

import yaml

from app.agent.cost.pricing import parse_model_info
from scripts.tools import litellm_key

REPO = Path(__file__).resolve().parents[2]
DEV = REPO / "deploy/dev/litellm-config.yaml"
PROD = REPO / "deploy/prod/litellm-config.yaml"


def _config(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _dev_entries() -> list[dict]:
    return _config(DEV)["model_list"]


def _prices(entry: dict) -> tuple:
    info = entry["model_info"]
    return info["input_cost_per_token"], info["output_cost_per_token"]


def _alias_prices() -> dict[str, tuple]:
    """What the app bills an alias at: the dearest of its deployments (`pricing._alias_price`), so one dict entry per alias, never the last deployment written."""
    by_alias = defaultdict(list)
    for entry in _dev_entries():
        by_alias[entry["model_name"]].append(_prices(entry))
    return {alias: (max(p[0] for p in prices), max(p[1] for p in prices)) for alias, prices in by_alias.items()}


def test_every_dev_alias_states_a_price():
    missing = [e["model_name"] for e in _dev_entries() if "input_cost_per_token" not in e.get("model_info", {}) or "output_cost_per_token" not in e["model_info"]]

    assert not missing, f"unpriced in the dev config: {missing}"


def test_the_prices_are_numbers_not_strings():
    """PyYAML reads `1e-7` (no dot) as the STRING '1e-7'; LiteLLM would then read the model as unpriced. Decimals only."""
    for entry in _dev_entries():
        for value in _prices(entry):
            assert isinstance(value, float), f"{entry['model_name']}: {value!r} is a {type(value).__name__}, write it as a decimal"


def test_no_alias_is_priced_at_exactly_zero_because_litellm_skips_the_budget_check_for_such_a_model():
    for entry in _dev_entries():
        input_price, output_price = _prices(entry)
        assert input_price > 0 and output_price >= 0, entry["model_name"]  # an embedding has no output tokens, so only its input must be above 0


def test_one_underlying_model_has_one_price():
    """A deployment with no price of its own inherits the one LiteLLM registered for the same underlying model, so two aliases of one model
    with different prices would make a call's price depend on which deployment was registered first."""
    by_model = defaultdict(set)
    for entry in _dev_entries():
        by_model[entry["litellm_params"]["model"]].add(_prices(entry))

    assert {model: prices for model, prices in by_model.items() if len(prices) > 1} == {}


def test_a_stronger_tier_never_costs_less_than_a_weaker_one():
    """Escalating to the strong model is a decision about quality at a higher cost; a shadow price that said otherwise would make the router's
    cost-quality curve (`make model-eval KIND=classifier`) lie."""
    price = _alias_prices()
    easy, medium, strong = price["chat"], price["chat-medium"], price["chat-strong"]

    assert all(e <= m <= s for e, m, s in zip(easy, medium, strong, strict=True))
    assert all(e < s for e, s in zip(easy, strong, strict=True))


def test_the_app_reads_every_dev_price_through_its_own_parser():
    """`/model/info` echoes `model_info` back; the parser the app uses turns each entry into a price, or None for an unpriced one. A mistyped
    key (`input_cost_per_tokens`) would pass every test above and still read as unpriced here."""
    info = [{"model_name": e["model_name"], "model_info": e["model_info"]} for e in _dev_entries()]

    parsed = parse_model_info(info)

    for alias, expected in _alias_prices().items():
        price = parsed[alias]
        assert price is not None, f"{alias} would be unpriced"
        assert (price.input_per_token, price.output_per_token) == expected, alias


def test_a_groq_last_layer_never_changes_what_its_alias_is_billed_at():
    """An alias is billed at the dearest of its deployments, and the meter was sized on the Google price. A Groq deployment dearer than the Google ones of its tier would
    raise what every turn of that tier costs on the meter and the caps even while Google answers."""
    entries = _dev_entries()
    groq = [e for e in entries if e["litellm_params"]["model"].startswith("groq/") and any(o["model_name"] == e["model_name"] and o["litellm_params"]["model"].startswith("gemini/") for o in entries)]

    assert {e["model_name"] for e in groq} == {"chat", "chat-medium"}, "the tiers that end on Groq"
    for entry in groq:
        google = [_prices(o) for o in entries if o["model_name"] == entry["model_name"] and o["litellm_params"]["model"].startswith("gemini/")]
        assert _prices(entry)[0] <= min(p[0] for p in google) and _prices(entry)[1] <= min(p[1] for p in google), entry["litellm_params"]["model"]


def _hosted_gemini() -> list[dict]:
    return [e for e in _dev_entries() if e["litellm_params"]["model"].startswith("gemini/")]


def test_every_hosted_gemini_alias_states_a_cached_token_price_below_its_input_price():
    """Without it the app bills cached tokens at the full input rate (pricing.py), above what LiteLLM's own spend log charges for the same call."""
    assert _hosted_gemini(), "the dev config has no hosted Gemini alias: this test checks nothing"
    for entry in _hosted_gemini():
        cached = entry["model_info"].get("cache_read_input_token_cost")
        assert isinstance(cached, float), f"{entry['model_name']}: cache_read_input_token_cost is {cached!r}, write a decimal"
        assert 0 < cached < entry["model_info"]["input_cost_per_token"], entry["model_name"]


def test_the_app_reads_the_cached_token_price_of_every_hosted_gemini_alias_through_its_own_parser():
    info = [{"model_name": e["model_name"], "model_info": e["model_info"]} for e in _hosted_gemini()]

    parsed = parse_model_info(info)

    for entry in _hosted_gemini():
        price = parsed[entry["model_name"]]
        assert price is not None and price.cache_read_per_token == entry["model_info"]["cache_read_input_token_cost"], entry["model_name"]


def test_both_configs_name_the_per_person_budget_the_script_creates():
    for path in (DEV, PROD):
        assert _config(path)["litellm_settings"]["max_end_user_budget_id"] == litellm_key.PERSON_BUDGET_ID, path.name


def test_neither_config_uses_the_retired_float_setting_for_the_same_thing():
    """LiteLLM's docs say `max_end_user_budget` "is no longer enforced": a cap set there would look configured and do nothing."""
    for path in (DEV, PROD):
        assert "max_end_user_budget" not in _config(path)["litellm_settings"], path.name
