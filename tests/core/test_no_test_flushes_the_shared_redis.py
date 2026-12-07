"""No test empties the shared Redis (found by reproducing a hung CI run with two xdist workers).

`make test-integration` runs every test against ONE Redis container, and some of them keep real worker processes alive for minutes (`test_worker_scaling`, `test_system_run_real_stack`).
A test that called `flushall()` deleted their request stream and consumer group; each worker's next `XREADGROUP` raised NOGROUP, which its read loop does not survive, all of them
exited, and the test that was waiting for them waited until CI's 30 minutes were up. It passed or hung by which xdist worker ran what, when.

A test scopes what it writes (a unique tenant, a private stream and group: `tests/redis_streams.py`) and deletes only that. This scans the test tree so the call cannot come back.
"""
import re
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
_FLUSH = re.compile(r"\.\s*(flushall|flushdb)\s*\(")


def flushes(root: Path, *, skip: Path) -> list[str]:
    found = []
    for path in sorted(root.rglob("*.py")):
        if path == skip:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _FLUSH.search(line.split("#", 1)[0]):
                found.append(f"{path.relative_to(root)}:{number}")
    return found


def test_no_test_calls_flushall_or_flushdb():
    assert flushes(TESTS, skip=Path(__file__).resolve()) == [], "scope the cleanup to what the test wrote: a flush also deletes the streams of every other test's live workers"


def test_the_scan_can_fail(tmp_path):
    (tmp_path / "test_x.py").write_text("async def t(client):\n    await client.flushall()\n    client.flushdb()  # not allowed either\n    x = 'flushall()'\n", encoding="utf-8")
    assert flushes(tmp_path, skip=Path("none")) == ["test_x.py:2", "test_x.py:3"]
