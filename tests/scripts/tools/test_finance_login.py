"""scripts/tools/finance_login.py — `make finance-jobs-login`: the service account's login into `.env`. Hermetic: an init file and an env file the test writes."""
import json
import os
import stat

import pytest

from scripts.tools import finance_login

PASSWORD = "wA7_secret-Pass9"


def _init(tmp_path, users=None, roles=None):
    users = users if users is not None else [{"owner": "ecorp", "name": "mail-watcher", "password": PASSWORD}, {"owner": "ecorp", "name": "lead", "password": "lead-pass"}]
    roles = roles if roles is not None else [{"owner": "ecorp", "name": "system-runner", "users": ["ecorp/mail-watcher"]}]
    (tmp_path / "init_data.json").write_text(json.dumps({"users": users, "roles": roles}), encoding="utf-8")
    return str(tmp_path)


def _run(tmp_path, env_text, *extra, tenant=None):
    env = tmp_path / ".env"
    if env_text is not None:
        env.write_bytes(env_text.encode())
    argv = ["--init-data-dir", _init(tmp_path) if not (tmp_path / "init_data.json").exists() else str(tmp_path), "--env-file", str(env), *extra]
    if tenant:
        argv += ["--tenant", tenant]
    return finance_login.main(argv), env


def test_a_last_line_with_no_newline_gets_the_login_on_lines_of_their_own(tmp_path):
    """The `>>` one-liner glued the text onto `FINANCE_DROP_FORMAT=de`, so the drop read the bills in the wrong number format and nothing said so."""
    code, env = _run(tmp_path, "GOOGLE_API_KEY=abc\nFINANCE_DROP_FORMAT=de")

    assert code == 0
    assert env.read_text(encoding="utf-8").splitlines() == ["GOOGLE_API_KEY=abc", "FINANCE_DROP_FORMAT=de", "MAIL_WATCH_USERNAME=mail-watcher", f"MAIL_WATCH_PASSWORD={PASSWORD}"]


def test_a_line_the_one_liner_already_damaged_is_split_and_its_value_kept(tmp_path, capsys):
    damaged = f"GOOGLE_API_KEY=abc\nFINANCE_DROP_FORMAT=deMAIL_WATCH_USERNAME=mail-watcher\nMAIL_WATCH_PASSWORD={PASSWORD}"

    code, env = _run(tmp_path, damaged)

    assert code == 0
    assert env.read_text(encoding="utf-8").splitlines() == ["GOOGLE_API_KEY=abc", "FINANCE_DROP_FORMAT=de", "MAIL_WATCH_USERNAME=mail-watcher", f"MAIL_WATCH_PASSWORD={PASSWORD}"]
    assert "FINANCE_DROP_FORMAT's line; split it" in capsys.readouterr().out


def test_empty_lines_are_filled_in_their_place_and_nothing_else_moves(tmp_path):
    before = "A=1\nMAIL_WATCH_USERNAME=\nB=2\nMAIL_WATCH_PASSWORD=\nC=3\n"

    code, env = _run(tmp_path, before)

    assert code == 0
    assert env.read_text(encoding="utf-8") == f"A=1\nMAIL_WATCH_USERNAME=mail-watcher\nB=2\nMAIL_WATCH_PASSWORD={PASSWORD}\nC=3\n"


def test_a_commented_example_is_not_an_assignment_so_the_line_is_added_and_the_comment_kept(tmp_path):
    """`.env.example` carries `# MAIL_WATCH_USERNAME=`; a copy of it must not be mistaken for the setting nor have its comment text split."""
    before = "# MAIL_WATCH_USERNAME=\n# MAIL_WATCH_PASSWORD=\nA=1\n"

    code, env = _run(tmp_path, before)

    assert code == 0
    assert env.read_text(encoding="utf-8").splitlines() == ["# MAIL_WATCH_USERNAME=", "# MAIL_WATCH_PASSWORD=", "A=1", "MAIL_WATCH_USERNAME=mail-watcher", f"MAIL_WATCH_PASSWORD={PASSWORD}"]


def test_running_it_again_changes_nothing(tmp_path, capsys):
    _run(tmp_path, "A=1\n")
    written = (tmp_path / ".env").read_bytes()
    mtime = (tmp_path / ".env").stat().st_mtime_ns
    capsys.readouterr()

    code, env = _run(tmp_path, None)

    assert code == 0 and env.read_bytes() == written and env.stat().st_mtime_ns == mtime, "an up-to-date file is not rewritten"
    assert "already has the login" in capsys.readouterr().out


def test_no_value_of_the_file_is_ever_printed_the_password_and_the_neighbours_secrets_included(tmp_path, capsys):
    _run(tmp_path, "GOOGLE_API_KEY=sk-neighbour-secret\nFINANCE_DROP_FORMAT=de")

    out = capsys.readouterr()

    assert PASSWORD not in out.out + out.err
    assert "sk-neighbour-secret" not in out.out + out.err


def test_the_files_mode_is_kept(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\n", encoding="utf-8")
    env.chmod(0o600)

    _run(tmp_path, None)

    assert stat.S_IMODE(os.stat(env).st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".env.")] == [], "no temporary file is left beside it"


def test_dry_run_says_what_would_change_and_writes_nothing(tmp_path, capsys):
    code, env = _run(tmp_path, "A=1", "--dry-run")

    assert code == 0 and env.read_text(encoding="utf-8") == "A=1"
    out = capsys.readouterr().out
    assert "MAIL_WATCH_USERNAME added" in out and "nothing written" in out


def test_only_the_tenants_own_service_account_is_taken(tmp_path):
    """The old mail demo's organization has an account of the same name with its own password; the finance demo's tenant is ecorp."""
    _init(
        tmp_path,
        users=[{"owner": "maildemo", "name": "mail-watcher", "password": "other-pass"}, {"owner": "ecorp", "name": "mail-watcher", "password": PASSWORD}],
        roles=[{"owner": "ecorp", "name": "system-runner", "users": ["ecorp/mail-watcher", "maildemo/mail-watcher"]}],
    )

    _, env = _run(tmp_path, "A=1\n")
    assert f"MAIL_WATCH_PASSWORD={PASSWORD}" in env.read_text(encoding="utf-8") and "other-pass" not in env.read_text(encoding="utf-8")

    _, env = _run(tmp_path, "A=1\n", tenant="maildemo")
    assert "MAIL_WATCH_PASSWORD=other-pass" in env.read_text(encoding="utf-8")


def test_a_person_with_no_service_role_is_never_the_login(tmp_path, capsys):
    _init(tmp_path, users=[{"owner": "ecorp", "name": "lead", "password": "lead-pass"}], roles=[])

    code, env = _run(tmp_path, "A=1\n")

    assert code == 1 and env.read_text(encoding="utf-8") == "A=1\n"
    assert "mail-demo-setup" in capsys.readouterr().err


def test_windows_line_endings_are_kept(tmp_path):
    _, env = _run(tmp_path, "A=1\r\nMAIL_WATCH_USERNAME=\r\n")

    assert env.read_bytes() == f"A=1\r\nMAIL_WATCH_USERNAME=mail-watcher\r\nMAIL_WATCH_PASSWORD={PASSWORD}\r\n".encode()


def test_a_password_the_file_would_read_differently_is_refused_not_written(tmp_path, capsys):
    _init(tmp_path, users=[{"owner": "ecorp", "name": "mail-watcher", "password": "has space # and $dollar"}])

    code, env = _run(tmp_path, "A=1\n")

    assert code == 1 and env.read_text(encoding="utf-8") == "A=1\n"
    assert "has space" not in capsys.readouterr().err


@pytest.mark.parametrize("missing", ["init", "env"])
def test_a_missing_file_says_what_to_run_and_fails(tmp_path, capsys, missing):
    if missing == "env":
        _init(tmp_path)
    argv = ["--init-data-dir", str(tmp_path), "--env-file", str(tmp_path / ".env")]

    assert finance_login.main(argv) == 1

    assert ("make up-all" if missing == "init" else "cp .env.example .env") in capsys.readouterr().err
