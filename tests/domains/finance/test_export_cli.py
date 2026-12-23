"""`make finance-export` (scripts/tools/finance_export.py): the holds file the payment run reads. Building it changes nothing."""


from app.domains.finance import usecases
from scripts.tools.finance_export import run


async def test_holds_come_out_as_a_file_with_only_the_open_ones(ledger, actions, mailbox):
    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-1")

    out, err = await run("holds", "ecorp")

    assert out.splitlines()[0].startswith("invoice_id,") and out.splitlines()[1].startswith("ERP-115,") and err == ""

