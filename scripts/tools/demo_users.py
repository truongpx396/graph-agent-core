"""Every demo sign-in in one table (`make demo-users`).

The people live in Casdoor's init file, in two writers' hands: `front-door-bootstrap` makes `ethan` and `oncall`, `mail-demo-setup` the approvers (`lead`, `reader`,
`outsider`, the service account). A person who wanted to sign in had to run both and read two outputs. This reads the one file and lists everyone with the role each holds.
The file is the user's own (mode 0600, under their home); the service account's password stays out of the table, as it does in the demo's own output: the watcher is
handed it, nobody signs in as it. The finance jobs container is the exception that needs the login in `.env` (it starts the bank check after a statement and the mail runs), so the
output ends by naming `make finance-jobs-login`, which copies it there (scripts/tools/finance_login.py); this tool still never prints it.
"""
import argparse
import json
import sys
from pathlib import Path
from typing import Any

SERVICE_ROLE = "system-runner"  # a Casdoor user in this role starts runs and never signs in (constitution 5.0.0)
SIGN_IN_URL = "https://api.localhost:8443"


def roles_by_user(document: dict[str, Any]) -> dict[str, list[str]]:
    held: dict[str, list[str]] = {}
    for role in document.get("roles") or []:
        for user in role.get("users") or []:
            held.setdefault(user, []).append(role["name"])
    return held


def rows(document: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """(organization, user, roles, password) for each person, the built-in administrator left out; the service account's password is blank."""
    held = roles_by_user(document)
    people = []
    for user in document.get("users") or []:
        if user.get("owner") == "built-in":
            continue
        key = f"{user['owner']}/{user['name']}"
        roles = sorted(held.get(key, []))
        password = "" if SERVICE_ROLE in roles else str(user.get("password") or "")
        people.append((user["owner"], user["name"], ", ".join(roles) or "-", password))
    return sorted(people, key=lambda row: (row[0] != "ecorp", row[0], not row[3], row[1]))


def render(people: list[tuple[str, str, str, str]]) -> str:
    header = ("organization", "user", "role", "password")
    table = [header, *[(o, u, r, p or "(service account: never signs in)") for o, u, r, p in people]]
    widths = [max(len(row[i]) for row in table) for i in range(3)]
    lines = ["  ".join(cell.ljust(width) for cell, width in zip(row[:3], widths, strict=True)) + "  " + row[3] for row in table]
    return "\n".join(lines)


def jobs_login(people: list[tuple[str, str, str, str]]) -> str:
    """What to run so the finance jobs container can sign in as the service account, or "" when there is none. Without the login the container read a dropped statement, told the team
    "a bank check was started", and could not start it (found walking docs/DEMO.md). The password is never printed here, and no longer read by hand: that command is `make finance-jobs-login`."""
    if not any(not password for _org, _user, _roles, password in people):
        return ""
    return (
        "\nThe finance jobs container signs in as the service account to start the bank check after a statement and the mail runs; without it a statement is read and told but no check starts.\n"
        "Run `make finance-jobs-login`: it puts MAIL_WATCH_USERNAME and MAIL_WATCH_PASSWORD into .env from your own file (the password is not shown) and starts the container with them."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="List every demo user of the front door: organization, user, role, initial password.")
    parser.add_argument("--init-data-dir", required=True, help="the directory of Casdoor's init_data.json (make passes FRONT_DOOR_INIT_DIR)")
    args = parser.parse_args(argv)
    file = Path(args.init_data_dir) / "init_data.json"
    if not file.is_file():
        print(f"No {file}: run `make up-all` first (it writes the file before Casdoor starts).", file=sys.stderr)
        return 1
    people = rows(json.loads(file.read_text(encoding="utf-8")))
    print(f"Sign in at {SIGN_IN_URL}: type the organization, then the user and password Casdoor asks for.\n")
    print(render(people))
    print("\nThese are INITIAL passwords: a person who changed theirs keeps the new one. A person with an `*-approver` role answers the team's runs; one with no role works in their own chats.")
    if login := jobs_login(people):
        print(login)
    return 0


if __name__ == "__main__":
    sys.exit(main())
