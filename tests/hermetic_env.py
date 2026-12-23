"""The suite sees what a checkout without a `.env` sees (pattern 184).

A developer's `.env` reached the hermetic tests by three doors, and eleven tests that assert "the defaults share nothing" failed on a
machine that had set `SYSTEM_RUN_DOMAINS` and an approver role for the finance close, and passed in CI, which has no such file:

1. `app/core/config.py` and `crawl4ai` call `load_dotenv()` on import. `find_dotenv()` walks up from the CALLING FILE, and the venv
   lives inside the project, so crawl4ai's own directory leads to the project's `.env`. It fills `os.environ`.
2. Every `Settings()` a test builds reads `.env` from the working directory (`env_file=".env"`).
3. The module-level `settings` was built at import, with those values.

`refuse_to_find_a_dotenv()` runs from `tests/__init__.py`, before anything imports the app; `use_a_checkouts_defaults()` runs from
`tests/conftest.py`, once `Settings` exists. A test that wants a file passes `_env_file=` itself, and an explicit `load_dotenv(path)` still works.
Not covered: constants computed from `settings` at import (`AUTO_APPROVE_TOOLS`, `CONNECTORS_ADMINS`) and a child process a test starts,
which loads the file itself.
"""
import dotenv.main
from pydantic_settings import BaseSettings


def refuse_to_find_a_dotenv() -> None:
    dotenv.main.find_dotenv = lambda *_args, **_kwargs: ""


def use_a_checkouts_defaults(settings_class: type[BaseSettings], live: BaseSettings) -> None:
    """`settings_class` reads no env file from here on, and `live` (the object the app imported) takes the values such a read gives."""
    settings_class.model_config["env_file"] = None
    fresh = settings_class()
    for name in settings_class.model_fields:
        setattr(live, name, getattr(fresh, name))
