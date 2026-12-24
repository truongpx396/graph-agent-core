"""The demo's data and its made-up bank (scripts/tools/finance_demo.py): every file it writes is read by the real readers, and the statement foots.

The data is invented. What is held here is that the demo's files are not hand-edited text that drifts from the code: the vendor list gives each vendor its phone, the bills read with nothing left unread,
the accounts are valid IBANs, the paying account passes the same check a setting does, and a statement made for a run is accepted by the importer and read back as the same payments."""
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.domains.finance.rules.ledger_files import (
    InvoiceOptions,
    read_invoice_file,
    read_vendor_contacts,
)
from app.domains.finance.rules.payment_run import (
    PayerAccount,
    RunLine,
    parse_payer_accounts,
    render_pain001,
)
from app.domains.finance.rules.payment_screen import iban_checksum_fails
from app.domains.finance.rules.statement_files import CSV_PRESETS
from app.domains.finance.statement_import import check_statement_file
from scripts.tools import finance_demo as demo


def test_the_vendor_list_gives_every_vendor_a_phone_and_an_email_and_the_bill_export_reads_as_a_real_one_does():
    contacts = read_vendor_contacts("vendors.csv", demo.vendors_csv().encode())
    bills = read_invoice_file("bills.csv", demo.bills_csv().encode(), InvoiceOptions(fmt=CSV_PRESETS["de"], currency="EUR"))

    assert set(contacts) == {v[0] for v in demo.VENDORS} and all({k for k, _ in pairs} == {"phone", "email"} for pairs in contacts.values())
    assert len(bills.invoices) == 6 and bills.unread == () and {i.vendor for i in bills.invoices} <= set(contacts)
    assert [why for _, why in bills.left_out] == ["status 'Voided': not a live bill", "a total line"], "an export has rows that are not bills: they are left out and said"
    assert [i.id for i in bills.invoices if not i.number] == ["B-4410"] and any("have no number" in n for n in bills.notes)
    assert {(i.number, i.amount) for i in bills.invoices if i.id in ("B-5001", "B-5003")} == {("INV-5001", Decimal("1240.00")), ("5001", Decimal("1240.00"))}, "one bill twice, its number written two ways"


def test_every_account_and_the_paying_account_are_ibans_with_correct_check_digits():
    assert not any(iban_checksum_fails(account) for _, account, _ in demo.accounts()) and len(demo.accounts()) == 3
    assert parse_payer_accounts(f"EUR={demo.ACCOUNT_IBAN}")["EUR"].iban == demo.ACCOUNT_IBAN


def test_a_statement_for_a_run_foots_and_reads_back_as_the_same_payments_with_the_runs_reference_whole():
    payments = [("Marlowe Print", Decimal("420.00"), "INV-7710 abc123abc123-001", "GB82WEST12345698765432"), ("Hollis Freight", Decimal("2300.00"), "INV-3302 abc123abc123-002", "")]

    checked = check_statement_file("s.sta", demo.bank_statement(payments, day=date(2026, 12, 15)).encode())

    assert checked.ok and checked.statements[0].statement.closing == Decimal("22280.00")
    assert [(ln.counterparty, ln.amount, ln.memo) for ln in checked.statements[0].lines] == [(p.upper(), a, m) for p, a, m, _ in payments], "a reference cut across two subfields is put back whole, and the payee is in the capitals a bank prints"
    assert [ln.counterparty_account for ln in checked.statements[0].lines] == ["GB82WEST12345698765432", ""], "the bank prints the payee's account where it has one"


def test_a_payment_nobody_asked_for_is_part_of_the_statement_and_a_malformed_entry_is_refused():
    out = demo.parse_outside(["PayStream=1240.00=URGENT", "Marlowe Print=5.00"])

    assert out == [("PayStream", Decimal("1240.00"), "URGENT", ""), ("Marlowe Print", Decimal("5.00"), "URGENT", "")]
    assert demo.parse_outside(["PayStream=1240.00=URGENT=nl91 abna 0417 1643 00"]) == [("PayStream", Decimal("1240.00"), "URGENT", "NL91ABNA0417164300")]
    with pytest.raises(SystemExit, match="Vendor=amount=memo"):
        demo.parse_outside(["PayStream"])


def test_a_redirect_changes_only_the_named_payees_account_and_a_name_that_matches_nothing_is_refused():
    run = [("Marlowe Print", Decimal("420.00"), "INV-7710 r-001", "GB82WEST12345698765432"), ("Hollis Freight", Decimal("2300.00"), "INV-3302 r-002", "FR1420041010050500013M02606")]

    moved = demo.redirect(run, ["Marlowe Print=nl91 abna 0417 1643 00"])

    assert [p[3] for p in moved] == ["NL91ABNA0417164300", "FR1420041010050500013M02606"]
    with pytest.raises(SystemExit, match="marlowe prnt"):
        demo.redirect(run, ["Marlowe Prnt=NL91ABNA0417164300"])
    with pytest.raises(SystemExit, match="Vendor=IBAN"):
        demo.redirect(run, ["Marlowe Print"])


def test_the_files_command_writes_what_the_functions_return(tmp_path):
    demo.main(["files", str(tmp_path)])

    assert (tmp_path / "vendors.csv").read_text(encoding="utf-8") == demo.vendors_csv() and (tmp_path / "bills.csv").read_text(encoding="utf-8") == demo.bills_csv()
    assert (tmp_path / "vendors-moved.csv").read_text(encoding="utf-8") == demo.vendors_csv(moved=True)


def test_the_moved_vendor_list_differs_from_the_first_in_one_phone_and_nothing_else():
    first, moved = demo.vendors_csv().splitlines(), demo.vendors_csv(moved=True).splitlines()

    assert [(a, b) for a, b in zip(first, moved, strict=True) if a != b] == [(next(a for a in first if a.startswith('"PayStream"')), next(b for b in moved if b.startswith('"PayStream"')))]
    assert "+44 20 7946 0999" in "".join(moved) and "+44 20 7946 0999" not in "".join(first)


def test_drop_puts_vendors_bills_and_statements_in_their_folders_and_never_a_runs_own_file_back_as_a_batch(tmp_path, monkeypatch):
    from app.ports.outbound import storage
    from tests.fakes.documents import InMemoryObjectStore

    for name in ("vendors.csv", "bills.csv", "dec15.sta", "run-abc.xml", "notes.txt", "batch-1.csv"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    store = InMemoryObjectStore()
    monkeypatch.setattr(demo, "wire", lambda: None)

    with storage.object_store.overriding(store):
        put = demo.drop_files(tmp_path)

    assert sorted(put) == [
        "finance-drop/inbox/batches/batch-1.csv",
        "finance-drop/inbox/bills/bills.csv",
        "finance-drop/inbox/statements/dec15.sta",
        "finance-drop/inbox/vendors/vendors.csv",
    ] and sorted(store.objects) == sorted(put)


def test_the_phone_swap_is_dropped_only_when_named_never_with_a_directory_where_it_would_sort_first_and_be_the_baseline(tmp_path, monkeypatch):
    from app.ports.outbound import storage
    from tests.fakes.documents import InMemoryObjectStore

    demo.main(["files", str(tmp_path)])
    monkeypatch.setattr(demo, "wire", lambda: None)

    by_directory, by_name = InMemoryObjectStore(), InMemoryObjectStore()
    with storage.object_store.overriding(by_directory):
        demo.drop_files(tmp_path)
    with storage.object_store.overriding(by_name):
        put = demo.drop_files(tmp_path / demo.SWAP_FILE)

    assert "finance-drop/inbox/vendors/vendors-moved.csv" not in by_directory.objects
    assert put == ["finance-drop/inbox/vendors/vendors-moved.csv"] and list(by_name.objects) == put
    assert by_name.objects[put[0]] == demo.vendors_csv(moved=True).encode("utf-8")


def test_the_demo_ledger_belongs_to_the_tenant_the_demos_people_sign_in_to():
    """It was `maildemo` after the people moved to `ecorp`: `make finance-demo-accounts` filled a ledger that `ethan` and `lead` cannot see."""
    from scripts.mail_scenarios.demo import load_personas

    assert demo.TENANT == load_personas().organization


def test_the_accounts_command_says_what_it_refused_and_what_to_do_instead_of_reporting_zero_and_succeeding(monkeypatch):
    """`make finance-demo-accounts` ran before the drop in the README's order: no vendor was in the books yet, every account was refused, and it printed "0 account(s) recorded" and exited 0."""
    async def refused(tenant: str) -> tuple[int, list[str]]:
        return 0, ["PayStream: not a vendor in the books"]

    monkeypatch.setattr(demo, "record_accounts", refused)

    with pytest.raises(SystemExit) as stopped:
        demo.main(["accounts"])

    assert "PayStream: not a vendor in the books" in str(stopped.value) and "make finance-demo-drop" in str(stopped.value)


def test_the_demos_vendor_emails_arrive_after_the_books_and_the_phone_swap_so_the_story_runs_in_the_order_the_script_tells_it():
    """Docs/DEMO.md: the books are loaded, the phone is swapped (1b), then the email arrives (2). The mail scenario dated the emails 2 to 5 hours before it was sent, so on a clean demo the books
    were loaded AFTER the email: the swap read as "after", the first-load number "was not on file before the email", and the callback of step 4 was refused (found walking the script live)."""
    from datetime import UTC, datetime, timedelta

    from app.domains.finance.rules.callback import (
        PHONE,
        Contact,
        callback_numbers,
        change_sequence,
    )
    from scripts.mail_scenarios import catalog as cat
    from scripts.mail_scenarios import demo as mail_demo_data
    from scripts.tools import mail_demo

    now = datetime(2026, 12, 16, 5, 34, tzinfo=UTC)
    catalog = cat.load()
    sends = {m.id: at for _, step_sends in mail_demo_data.timeline(catalog, mail_demo.find_scenario(catalog, "13"), now=now) for m, at in step_sends}
    email_at = sends["core/vendor-billing/paystream-new-remittance-account"]
    first_load = Contact(PHONE, "+442079460100", now - timedelta(minutes=1), baseline=True)  # `make finance-reset` or the setup, a minute before
    swap = Contact(PHONE, "+442079460999", now - timedelta(seconds=1))  # `make finance-demo-swap`, and the email sent the second after its notice: the fastest a script can follow it

    seen = change_sequence([first_load, swap], email_at, timedelta(days=30))
    assert seen.before == (swap,) and seen.after == (), "the swap came first, as the script says: ALERT: CONTACT CHANGED BEFORE THIS BANK CHANGE"
    assert callback_numbers([first_load, swap], email_at, timedelta(days=7), timedelta(days=30)) == [first_load]
    assert set(sends.values()) == {now}, "every email is dated the moment it is sent: one dated before it would be before a swap that came a second earlier (the first live walk read AFTER)"


def _run_file(execute_on: date) -> bytes:
    line = RunLine(1, "B-7710", "INV-7710", "Marlowe Print", "Marlowe Print GmbH", "GB82WEST12345698765432", Decimal("420.00"), "EUR", "abc123abc123-001")
    payers = {"EUR": PayerAccount("DE89370400440532013000", "COBADEFFXXX")}
    xml = render_pain001([line], payer_name="Ecorp", payers=payers, created=datetime(2026, 12, 16, 9, 0, tzinfo=UTC), execute_on=execute_on)
    return xml.encode("utf-8")


def test_the_day_a_run_asks_the_bank_to_execute_it_is_read_from_its_file():
    assert demo.execution_day(_run_file(date(2026, 12, 17))) == date(2026, 12, 17)
    with pytest.raises(ValueError, match="ReqdExctnDt"):
        demo.execution_day(b"<Document></Document>")


def test_the_bank_books_a_run_on_the_day_its_file_asked_for_unless_told_otherwise(tmp_path, capsys):
    """DEMO.md gave `--day 2026-12-15`. A run prepared on the 16th asks for the 17th, the statement said the 15th, no payment of the run was traced to the run, and the demo reported three payments nobody
    asked for instead of one (found walking step 5 live)."""
    run, out = tmp_path / "run.xml", tmp_path / "s.sta"
    run.write_bytes(_run_file(date(2026, 12, 17)))

    demo.main(["bank", str(run), "--out", str(out)])

    checked = check_statement_file("s.sta", out.read_bytes())
    assert checked.ok and checked.statements[0].statement.end == date(2026, 12, 17)
    assert "booked on 2026-12-17" in capsys.readouterr().out
    demo.main(["bank", str(run), "--day", "2026-12-20", "--out", str(out)])
    assert check_statement_file("s.sta", out.read_bytes()).statements[0].statement.end == date(2026, 12, 20), "a day given is the day used"


def test_a_file_without_an_execution_day_is_refused_with_the_way_out(tmp_path):
    run = tmp_path / "run.xml"
    run.write_bytes(b"<Document></Document>")

    with pytest.raises(SystemExit, match="Give --day"):
        demo.main(["bank", str(run), "--out", str(tmp_path / "s.sta")])


def test_the_bank_reads_the_one_run_file_in_the_outbox_when_none_is_named(tmp_path, monkeypatch):
    """Demo step 5 said `run.xml: the file from the outbox`: a person opened the console, downloaded the run's file and saved it under that name, twice (5 and 5b)."""
    from app.ports.outbound import storage
    from tests.fakes.documents import InMemoryObjectStore

    store = InMemoryObjectStore()
    store.upload_bytes("finance-drop/outbox/run-abc.xml", _run_file(date(2026, 12, 17)))
    store.upload_bytes("finance-drop/inbox/bills/bills.csv", b"not a run")
    monkeypatch.setattr(demo, "wire", lambda: None)

    with storage.object_store.overriding(store):
        demo.main(["bank", "--out", str(tmp_path / "dec17.sta")])

    statement = (tmp_path / "dec17.sta").read_text(encoding="utf-8")
    assert "MARLOWE PRINT GMBH" in statement and "420,00" in statement, "the run's own payment is on the statement"
    assert ":61:261217" in statement, "booked on the day the run's file asked for, read from the outbox's file"


@pytest.mark.parametrize("keys", [[], ["finance-drop/outbox/run-a.xml", "finance-drop/outbox/run-b.xml"]])
def test_the_bank_will_not_guess_between_no_run_file_or_several(keys, tmp_path, monkeypatch):
    """The store lists names, not times: with two runs "the newest" is a coin toss, so it says which and asks for one by name."""
    from app.ports.outbound import storage
    from tests.fakes.documents import InMemoryObjectStore

    store = InMemoryObjectStore()
    for key in keys:
        store.upload_bytes(key, _run_file(date(2026, 12, 17)))
    monkeypatch.setattr(demo, "wire", lambda: None)

    with storage.object_store.overriding(store), pytest.raises(SystemExit) as exit_info:
        demo.main(["bank", "--out", str(tmp_path / "x.sta")])

    assert "the outbox holds" in str(exit_info.value) and "name the file" in str(exit_info.value)
    assert not (tmp_path / "x.sta").exists()


def test_a_named_statement_is_dropped_alone_not_with_the_old_vendor_list_beside_it(tmp_path, monkeypatch):
    """Demo step 5 said `make finance-demo-drop`, a whole folder: after the phone swap (1b) that sent `vendors.csv` again, with the phone from before the swap."""
    from app.ports.outbound import storage
    from tests.fakes.documents import InMemoryObjectStore

    demo.main(["files", str(tmp_path)])
    (tmp_path / "dec15.sta").write_text(":20:X\n", encoding="utf-8")
    store = InMemoryObjectStore()
    monkeypatch.setattr(demo, "wire", lambda: None)

    with storage.object_store.overriding(store):
        put = demo.drop_files(tmp_path / "dec15.sta")

    assert put == ["finance-drop/inbox/statements/dec15.sta"] and list(store.objects) == put


def test_the_statement_command_writes_one_statement_with_both_findings_and_drops_that_file_alone(tmp_path, monkeypatch):
    """Demo steps 5 and 5b were two long `finance-demo-bank ARGS=...` lines, each with a drop of the whole folder. The second could not follow the first anyway: the books refuse a different
    statement for an account and day they already hold, so both findings are on one."""
    from app.ports.outbound import storage
    from tests.fakes.documents import InMemoryObjectStore

    store = InMemoryObjectStore()
    store.upload_bytes("finance-drop/outbox/run-abc.xml", _run_file(date(2026, 12, 17)))
    monkeypatch.setattr(demo, "wire", lambda: None)
    out = tmp_path / "dec17.sta"

    with storage.object_store.overriding(store):
        demo.main(["statement", "--out", str(out)])

    assert [key for key in store.objects if "/inbox/" in key] == ["finance-drop/inbox/statements/dec17.sta"]
    statement = out.read_text(encoding="utf-8")
    assert "URGENT" in statement and "NL91ABNA0417164300" in statement
