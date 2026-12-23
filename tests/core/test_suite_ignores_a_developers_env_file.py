"""The hermetic suite does not read a `.env` (pattern 184): CI has none, so a test that passes there must pass on a developer's machine.

Each test writes its own `.env` in a temporary directory and works from there, so none of them needs the developer's real file to
exist, and each fails if `tests/hermetic_env.py` stops doing its part.
"""
import os

import dotenv.main
import pytest

from app.core.config import Settings
from tests.hermetic_env import use_a_checkouts_defaults

LEAK = "SYSTEM_RUN_DOMAINS=leaked-from-a-dotenv\n"


@pytest.fixture
def a_directory_with_an_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(LEAK, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SYSTEM_RUN_DOMAINS", raising=False)
    return env_file


def test_a_settings_built_where_an_env_file_sits_does_not_read_it(a_directory_with_an_env_file):
    assert Settings().system_run_domains == ""


def test_a_test_that_names_a_file_still_gets_it(a_directory_with_an_env_file):
    assert Settings(_env_file=a_directory_with_an_env_file).system_run_domains == "leaked-from-a-dotenv"


def test_a_search_for_a_dotenv_finds_nothing_even_from_a_directory_that_has_one(a_directory_with_an_env_file):
    # crawl4ai and config.py call load_dotenv() on import; this is the function they ask where the file is
    assert dotenv.main.find_dotenv(usecwd=True) == ""


def test_loading_a_dotenv_by_search_changes_nothing_in_the_environment(a_directory_with_an_env_file):
    dotenv.main.load_dotenv()

    assert "SYSTEM_RUN_DOMAINS" not in os.environ


def test_the_object_the_app_imported_takes_the_values_of_a_checkout_without_the_file(a_directory_with_an_env_file):
    class Imported(Settings):  # its own model_config, so the real class is left as the suite set it
        pass

    live = Imported(_env_file=a_directory_with_an_env_file)
    assert live.system_run_domains == "leaked-from-a-dotenv"

    use_a_checkouts_defaults(Imported, live)

    assert live.system_run_domains == ""
