"""The connected apps package's in-memory store, flow store and test catalog (packages/connections/tests/memory.py), for the host's route tests.

Loaded by path: the package's `tests` folder and this repository's `tests` package share a name, so it cannot be imported as `tests.memory`."""
import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parents[2] / "packages" / "connections" / "tests" / "memory.py"
_spec = importlib.util.spec_from_file_location("connected_apps_test_memory", _PATH)
assert _spec and _spec.loader
_memory = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_memory)

configure = _memory.configure
MAIL, BOT, TEAMONLY = _memory.MAIL, _memory.BOT, _memory.TEAMONLY
connect = _memory.connect
Search = _memory.Search
