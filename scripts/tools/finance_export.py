"""What the payment run reads from the payment-control assistant: `make finance-export ARGS="holds --tenant ecorp"`.

`holds` writes the open holds as CSV (the invoices the payment run must skip). It changes nothing: the assistant records a hold, a person carries it out. Needs Postgres (`make up`)
and `make appdata-migrate` on an existing volume. (A `journal` file of recorded matches and a `done` step lived here and were dropped: the books record a match when it is made there.)
"""
import argparse
import asyncio
import sys

from app.bootstrap import wire
from app.domains.finance.usecases import holds_export


async def run(command: str, tenant: str) -> tuple[str, str]:
    """`(stdout, stderr)`: the file, and what was left out of it (nothing, for the holds)."""
    if command == "holds":
        return await holds_export(tenant), ""
    raise SystemExit(f"unknown command {command!r}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["holds"])
    parser.add_argument("--tenant", required=True)
    args = parser.parse_args()
    wire()
    out, err = asyncio.run(run(args.command, args.tenant))
    sys.stdout.write(out)
    sys.stderr.write(err)


if __name__ == "__main__":
    main()
