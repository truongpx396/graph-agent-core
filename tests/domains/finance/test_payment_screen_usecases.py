"""The payment-batch screen over the seeded month: what it reads through the ports, what it keeps, and what it never writes."""
from datetime import date
from decimal import Decimal

import pytest

from app.domains.finance import usecases
from app.domains.finance.rules.payment_files import BatchFileError
from app.domains.finance.rules.payment_screen import (
    BatchLine,
    Finding,
    Status,
    batch_digest,
    normalize_account,
)

ACME = "DE89 3704 0044 0532 0130 00"
ACME_NEW = "GB82 WEST 1234 5698 7654 32"
UMBRELLA = "NL91 ABNA 0417 1643 00"
INITECH = "FR14 2004 1010 0505 0001 3M02 606"
CSV = "payee,iban,amount,currency,reference\n"


def line(n, payee, account, amount, currency, reference) -> BatchLine:
    return BatchLine(n, payee, account, Decimal(amount), currency, reference)


async def known(screen_store, tenant="ecorp"):
    await usecases.import_vendor_accounts(tenant, [("acme", ACME, date(2026, 10, 15)), ("umbrella", UMBRELLA, date(2026, 10, 15)), ("initech", INITECH, date(2026, 10, 15))])


def findings(verdict, n):
    return {f for f, _ in verdict.lines[n].findings}


async def test_a_batch_is_screened_against_the_ledgers_invoices_holds_and_accounts(ledger, actions, mailbox, screen_store):
    await known(screen_store)
    await usecases.hold_payment("ecorp", "controller", "ERP-113", "bank_details_changed", "call-1", "VB-1")
    batch = [
        line(1, "Acme Corp", ACME, "900.00", "USD", "INV-0110"),  # open: clean
        line(2, "Vandelay Industries", ACME, "3210.00", "EUR", "INV-0105"),  # settled by the bank line
        line(3, "Acme Corp", ACME, "640.00", "USD", "INV-0113"),  # held: its vendor's bank details changed, per the email VB-1
        line(4, "Totally New LLC", ACME, "10.00", "USD", "INV-0110"),
        line(5, "Acme Corp", ACME_NEW, "900.00", "USD", "INV-0110"),  # the account is not the one last paid
    ]

    verdict = await usecases.screen_lines("ecorp", batch, [])

    assert verdict.lines[0].status is Status.CLEAN
    assert Finding.ALREADY_PAID in findings(verdict, 1)
    assert findings(verdict, 2) == {Finding.HELD} and "mail:VB-1" in verdict.lines[2].findings[0][1]
    assert Finding.UNKNOWN_PAYEE in findings(verdict, 3)
    assert Finding.ACCOUNT_CHANGED in findings(verdict, 4) and Finding.TWICE_IN_BATCH in findings(verdict, 4)
    assert not verdict.safe and verdict.digest == batch_digest(batch)


async def test_screening_writes_nothing(ledger, actions, mailbox, screen_store):
    await known(screen_store)
    before = (dict(screen_store.tenants["ecorp"].accounts), dict(screen_store.tenants["ecorp"].batches), list(actions.rows))

    await usecases.screen_lines("ecorp", [line(1, "Acme Corp", ACME_NEW, "900.00", "USD", "INV-0110")], [])

    assert (dict(screen_store.tenants["ecorp"].accounts), dict(screen_store.tenants["ecorp"].batches), list(actions.rows)) == before


async def test_another_tenants_batch_is_screened_against_its_own_books_and_finds_none_of_ours(ledger, actions, mailbox, screen_store):
    await known(screen_store)

    verdict = await usecases.screen_lines("someone-else", [line(1, "Acme Corp", ACME, "900.00", "USD", "INV-0110")], [])

    assert Finding.UNKNOWN_PAYEE in findings(verdict, 0) and not verdict.safe
    assert await screen_store.known_accounts("someone-else") == {}


async def test_a_submitted_batch_is_kept_once_under_its_digest_and_read_back_for_the_run(ledger, actions, mailbox, screen_store):
    raw = (CSV + f"Acme Corp,{ACME},900.00,USD,INV-0110\n").encode()

    first = await usecases.submit_batch("ecorp", "maya", "batch.csv", raw)
    again = await usecases.submit_batch("ecorp", "maya", "renamed.csv", raw)
    read = await usecases.screen_stored("ecorp", first.batch.id)

    assert (first.new, again.new) == (True, False) and first.batch.id == again.batch.id
    assert read is not None and read[0].lines == first.batch.lines and read[1].digest == first.verdict.digest
    assert await usecases.screen_stored("someone-else", first.batch.id) is None
    assert await usecases.screen_stored("ecorp", "0" * 12) is None


async def test_a_file_that_is_not_a_payment_batch_is_refused_and_nothing_is_kept(ledger, actions, mailbox, screen_store):
    with pytest.raises(BatchFileError):
        await usecases.submit_batch("ecorp", "maya", "x.csv", b"payee,amount\nAcme,5\n")

    assert screen_store.tenants["ecorp"].batches == {}


async def test_an_account_for_a_vendor_the_books_do_not_have_is_refused_not_created(ledger, screen_store):
    added, refused = await usecases.import_vendor_accounts("ecorp", [("acme", ACME, date(2026, 10, 1)), ("acmee", ACME, None), ("acme", "  ", None)])

    assert added == 1 and len(refused) == 2 and "acmee: not a vendor" in refused[0]
    assert list(await screen_store.known_accounts("ecorp")) == ["acme"]


async def test_last_paid_only_moves_forward_so_replaying_an_old_history_changes_nothing(ledger, screen_store):
    await usecases.import_vendor_accounts("ecorp", [("acme", ACME, date(2026, 10, 15))])
    await usecases.import_vendor_accounts("ecorp", [("acme", normalize_account(ACME), date(2026, 3, 1))])

    assert (await screen_store.known_accounts("ecorp"))["acme"][0].last_paid == date(2026, 10, 15)


async def test_a_new_account_a_person_verified_becomes_the_one_the_next_batch_may_use(ledger, actions, mailbox, screen_store):
    await known(screen_store)
    changed = [line(1, "Acme Corp", ACME_NEW, "900.00", "USD", "INV-0110")]
    assert Finding.ACCOUNT_CHANGED in findings(await usecases.screen_lines("ecorp", changed, []), 0)

    assert await usecases.verify_vendor_account("ecorp", "acme", ACME_NEW, "controller", date(2026, 11, 28)) is True

    assert (await usecases.screen_lines("ecorp", changed, [])).safe
    with pytest.raises(ValueError, match="not a vendor in the books"):
        await usecases.verify_vendor_account("ecorp", "nobody", ACME_NEW, "controller", date(2026, 11, 28))


async def test_only_a_safe_batch_teaches_the_screen_which_account_a_vendor_is_paid_on(ledger, actions, mailbox, screen_store):
    await known(screen_store)
    bad = (CSV + f"Acme Corp,{ACME_NEW},900.00,USD,INV-0110\n").encode()

    with pytest.raises(ValueError, match="not safe"):
        await usecases.record_paid("ecorp", "bad.csv", bad, date(2026, 12, 1))
    assert [a.account for a in (await screen_store.known_accounts("ecorp"))["acme"]] == [normalize_account(ACME)], "an account in a flagged batch is never learned"

    good = (CSV + f"Acme Corp,{ACME},900.00,USD,INV-0110\n").encode()
    assert await usecases.record_paid("ecorp", "good.csv", good, date(2026, 12, 1)) == 0  # nothing new: the account was known, its day moved
    assert (await screen_store.known_accounts("ecorp"))["acme"][0].last_paid == date(2026, 12, 1)
