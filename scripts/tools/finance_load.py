"""Loads the seeded sample month (`scripts/tools/finance_sample.py`) into one tenant's ledger, so the finance agent has something to read: `make finance-load TENANT=ecorp`.

An operator tool for a development stack, not an ERP integration. By default it imports: it adds what is new and deletes nothing, so running it again leaves the same rows and
an open action never loses the invoice it points at. `--replace` swaps the tenant's whole ledger instead, and refuses while an open action points at a row the new ledger lacks.
Needs Postgres (`make up`) and `make appdata-migrate` for the `fin_*` tables on an existing volume.
"""
import argparse
import asyncio

from app.bootstrap import wire
from app.domains.finance.usecases import import_ledger, load_ledger
from scripts.tools.finance_sample import VENDORS, run


async def load(tenant: str, *, replace: bool = False) -> str:
    sample, cleaned, _ = run()
    lines = [ln for c in cleaned for ln in c.lines]
    rejected = [(row_id, c.source, why) for c in cleaned for row_id, why in c.rejected]
    vendors = {vendor: names for vendor, (names, _) in VENDORS.items()}
    text = f"{tenant}: {len(sample.invoices)} invoices, {len(lines)} bank lines, {len(rejected)} rows excluded"
    if replace:
        await load_ledger(tenant, vendors, sample.invoices, lines, rejected)
        return text + " (replaced)"
    result = await import_ledger(tenant, vendors, sample.invoices, lines, rejected)
    return text + f" (imported: {result.lines_added} lines and {result.invoices_added} invoices added, {result.lines_unchanged} lines already there)"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True, help="the tenant whose ledger is loaded")
    parser.add_argument("--replace", action="store_true", help="swap the whole ledger instead of adding to it (refused while an open action points at a row it would remove)")
    args = parser.parse_args()
    wire()
    print(asyncio.run(load(args.tenant, replace=args.replace)))


if __name__ == "__main__":
    main()
