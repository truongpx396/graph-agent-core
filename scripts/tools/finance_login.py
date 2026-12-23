"""`make finance-jobs-login`: the service account's login into `.env`, for the finance jobs container.

The container starts the bank check after a statement, and the mail runs, as the service account, so it needs that account's login as `MAIL_WATCH_USERNAME` and
`MAIL_WATCH_PASSWORD`. The password is made once by the front-door bootstrap and lives only in Casdoor's init file, so a setup from scratch meant reading it there and
pasting two lines into `.env`. The one-liner first offered for that appended with `>>`: when the file's last line had no newline, the text was glued onto it
(`FINANCE_DROP_FORMAT=deMAIL_WATCH_USERNAME=...`), which silently changed the number format the drop reads bills in. This edits the file as lines: it replaces a line that
is there, adds one that is not on a line of its own, splits a line it finds the two names glued onto, and never prints the password or any other value of the file.
"""
import argparse
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

from scripts.tools.demo_users import SERVICE_ROLE, roles_by_user

USERNAME, PASSWORD = "MAIL_WATCH_USERNAME", "MAIL_WATCH_PASSWORD"
_RUN_TOGETHER = re.compile(rf"(?<=\S)(?=(?:{USERNAME}|{PASSWORD})=)")
_ASSIGNMENT = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=")
# What a generated password is made of (`secrets.token_urlsafe`). Anything else would need quoting that compose and the shell read differently, so it is refused rather than guessed at.
_PLAIN = re.compile(r"[A-Za-z0-9_.@+/:-]+")


def service_login(document: dict[str, Any], tenant: str) -> tuple[str, str] | None:
    """(user, password) of the tenant's service account in Casdoor's init file, or None. Another organization's account of the same name (the old mail demo's) is never taken."""
    held = roles_by_user(document)
    for user in document.get("users") or []:
        if user.get("owner") == tenant and SERVICE_ROLE in held.get(f"{tenant}/{user['name']}", []) and user.get("password"):
            return str(user["name"]), str(user["password"])
    return None


def apply(text: str, values: dict[str, str]) -> tuple[str, list[str]]:
    """The file's text with each of `values` set, and what was done to say to the person (names only: no value of the file, a secret or not, is ever in a note)."""
    newline = "\r\n" if "\r\n" in text else "\n"
    notes: list[str] = []
    lines: list[str] = []
    for number, line in enumerate(text.splitlines(), 1):
        parts = [line] if line.lstrip().startswith("#") else _RUN_TOGETHER.split(line)
        if len(parts) > 1:
            before = _ASSIGNMENT.match(parts[0])
            notes.append(f"line {number}: {', '.join(v for v in values if v in line)} had been run together onto the end of {before.group(1) if before else 'another line'}'s line; split it")
        lines.extend(parts)

    done: dict[str, str] = {}
    for index, line in enumerate(lines):
        match = None if line.lstrip().startswith("#") else _ASSIGNMENT.match(line)
        if match and match.group(1) in values:
            key = match.group(1)
            wanted = f"{key}={values[key]}"
            done[key] = "already set" if line == wanted else "replaced"
            lines[index] = wanted
    for key, value in values.items():
        if key not in done:
            lines.append(f"{key}={value}")
            done[key] = "added"
    notes.extend(f"{key} {how}" for key, how in done.items())
    return newline.join(lines) + newline, notes


def write_atomic(path: Path, text: str) -> None:
    """A rename inside the directory, so a crash leaves the old file and never half of one; the file keeps its mode (it holds secrets)."""
    path = path.resolve()
    mode = stat.S_IMODE(path.stat().st_mode)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(text.encode("utf-8"))
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Put the service account's login (MAIL_WATCH_USERNAME, MAIL_WATCH_PASSWORD) into .env, read from Casdoor's init file; never prints the password.")
    parser.add_argument("--init-data-dir", required=True, help="the directory of Casdoor's init_data.json (make passes FRONT_DOOR_INIT_DIR)")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--tenant", default="ecorp", help="the organization whose service account it is: the finance demo's tenant")
    parser.add_argument("--dry-run", action="store_true", help="say what would change; write nothing")
    args = parser.parse_args(argv)

    source = Path(args.init_data_dir) / "init_data.json"
    if not source.is_file():
        print(f"No {source}: run `make up-all` first (it writes the file before Casdoor starts).", file=sys.stderr)
        return 1
    login = service_login(json.loads(source.read_text(encoding="utf-8")), args.tenant)
    if login is None:
        print(f"No service account in `{args.tenant}` in Casdoor's init file: `make mail-demo-setup` adds it (`make finance-jobs-login` runs that first).", file=sys.stderr)
        return 1
    user, password = login
    if not _PLAIN.fullmatch(password):
        print("The service account's password has characters a .env line would be read differently with: nothing was written. Set the two lines by hand.", file=sys.stderr)
        return 1
    env = Path(args.env_file)
    if not env.is_file():
        print(f"No {env}: `cp .env.example .env` first (README, Quickstart step 1).", file=sys.stderr)
        return 1

    before = env.read_bytes().decode("utf-8")
    after, notes = apply(before, {USERNAME: user, PASSWORD: password})
    print("\n".join(f"{env}: {note}" for note in notes))
    if after == before:
        print(f"{env} already has the login; nothing to write.")
    elif args.dry_run:
        print("--dry-run: nothing written.")
    else:
        write_atomic(env, after)
        print(f"Wrote {env} (the password is from Casdoor's init file and is not shown).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
