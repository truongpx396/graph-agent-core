"""scripts/tools/demo_users.py — `make demo-users`: every person of Casdoor's init file in one table. Hermetic: it reads a file the test writes."""
import json

from scripts.tools import demo_users


def _file(tmp_path, users, roles):
    (tmp_path / "init_data.json").write_text(json.dumps({"users": users, "roles": roles}), encoding="utf-8")
    return str(tmp_path)


def _user(owner, name, password="pw"):
    return {"owner": owner, "name": name, "password": password}


def test_everyone_the_two_writers_made_is_listed_with_the_role_they_hold(tmp_path, capsys):
    directory = _file(
        tmp_path,
        [_user("ecorp", "ethan", "e-pass"), _user("ops-team", "oncall", "o-pass"), _user("ecorp", "lead", "l-pass"), _user("ecorp", "mail-watcher", "secret-watcher")],
        [
            {"owner": "ecorp", "name": "team-approver", "users": ["ecorp/lead"]},
            {"owner": "ecorp", "name": "system-runner", "users": ["ecorp/mail-watcher"]},
        ],
    )

    assert demo_users.main(["--init-data-dir", directory]) == 0

    lines = capsys.readouterr().out.splitlines()
    line = {name: next(line for line in lines if name in line.split()) for name in ("ethan", "lead", "oncall")}
    assert line["ethan"].split() == ["ecorp", "ethan", "-", "e-pass"]  # the bootstrap's user, no role
    assert line["lead"].split() == ["ecorp", "lead", "team-approver", "l-pass"]  # the demo's approver, with the role the token will carry
    assert line["oncall"].split() == ["ops-team", "oncall", "-", "o-pass"]


def test_the_service_account_is_listed_but_its_password_is_not(tmp_path, capsys):
    directory = _file(tmp_path, [_user("ecorp", "mail-watcher", "secret-watcher")], [{"owner": "ecorp", "name": "system-runner", "users": ["ecorp/mail-watcher"]}])

    demo_users.main(["--init-data-dir", directory])

    out = capsys.readouterr().out
    assert "mail-watcher" in out and "never signs in" in out
    assert "secret-watcher" not in out


def test_the_built_in_administrator_is_never_listed(tmp_path, capsys):
    directory = _file(tmp_path, [_user("built-in", "admin", "admin-pass"), _user("ecorp", "ethan")], [])

    demo_users.main(["--init-data-dir", directory])

    assert "admin-pass" not in capsys.readouterr().out


def test_ecorp_comes_first_and_the_service_account_last(tmp_path):
    document = {
        "users": [_user("ops-team", "oncall"), _user("ecorp", "mail-watcher"), _user("ecorp", "ethan"), _user("ecorp", "lead")],
        "roles": [{"owner": "ecorp", "name": "system-runner", "users": ["ecorp/mail-watcher"]}],
    }

    assert [(org, user) for org, user, _, _ in demo_users.rows(document)] == [("ecorp", "ethan"), ("ecorp", "lead"), ("ecorp", "mail-watcher"), ("ops-team", "oncall")]


def test_no_file_says_what_to_run_and_fails(tmp_path, capsys):
    assert demo_users.main(["--init-data-dir", str(tmp_path)]) == 1

    assert "make up-all" in capsys.readouterr().err


def test_the_output_ends_by_naming_the_command_that_sets_the_jobs_login_and_still_never_prints_the_password(tmp_path, capsys):
    """The jobs container read a dropped statement, told the team "a bank check was started" and could not sign in to start it: nothing in the setup said it needed the service account's login."""
    directory = _file(
        tmp_path,
        [_user("maildemo", "mail-watcher", "other-secret"), _user("ecorp", "mail-watcher", "secret-watcher"), _user("ecorp", "lead", "l-pass")],
        [{"owner": "ecorp", "name": "system-runner", "users": ["ecorp/mail-watcher", "maildemo/mail-watcher"]}],
    )

    demo_users.main(["--init-data-dir", directory])

    out = capsys.readouterr().out
    assert "make finance-jobs-login" in out and "MAIL_WATCH_USERNAME" in out and "MAIL_WATCH_PASSWORD" in out
    assert "python -c" not in out, "nothing for the person to paste: the command writes the lines itself"
    assert "secret-watcher" not in out and "other-secret" not in out


def test_no_service_account_means_no_env_lines(tmp_path, capsys):
    directory = _file(tmp_path, [_user("ecorp", "ethan")], [])

    demo_users.main(["--init-data-dir", directory])

    assert "MAIL_WATCH" not in capsys.readouterr().out
