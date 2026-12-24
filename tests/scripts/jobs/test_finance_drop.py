"""The finance drop folder (scripts/jobs/finance_drop.py): a file put under `inbox/<kind>/` is read, stored, told to the team and moved, and a run starts only when one helps.

Held here: a statement that foots goes in and starts a bank check whose reference names the day and the file; one that does not foot is refused whole, stored nowhere, and the team's notice carries
no account or amount from it; a file dropped twice adds and tells nothing the second time; bills, vendors and batches take their own paths; a failure that is not the file's leaves it in place and is
refused only on the third try; and every file ends in `done/` or `refused/` with a note beside it."""
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from app.core import metrics
from app.core.config import settings
from app.core.system_runs import valid_ref
from app.domains.finance import usecases
from app.domains.finance.action_tools import TEAM_CHANNEL
from app.domains.finance.ports import (
    action_store,
    callback_store,
    ledger_store,
    payment_run_store,
    payment_screen_store,
)
from app.mailbox.watch import SignInRefusedError
from app.ports.outbound import storage
from app.ports.outbound.mail import mail_store
from app.ports.outbound.notify import team_channel
from scripts.jobs import finance_drop as drop
from scripts.jobs.finance_batch_screen import CHANNEL
from scripts.tools.finance_load import load
from tests.conftest import metric_value
from tests.fakes.actions import InMemoryActionStore
from tests.fakes.callbacks import InMemoryCallbackStore
from tests.fakes.documents import InMemoryObjectStore
from tests.fakes.ledger import InMemoryLedgerStore
from tests.fakes.mail import InMemoryMailStore
from tests.fakes.payment_runs import InMemoryPaymentRunStore
from tests.fakes.payment_screen import InMemoryPaymentScreenStore
from tests.fakes.team_channel import RecordingTeamChannel

REPO = Path(__file__).resolve().parents[3]
MT940 = (REPO / "scenarios" / "statements" / "german-mt940.sta").read_bytes()
BILLS = (REPO / "scenarios" / "ledger" / "bills-us.csv").read_bytes()
VENDORS = (REPO / "scenarios" / "ledger" / "vendors-list.csv").read_bytes()
NOW = datetime(2026, 12, 14, 9, 30, 5, tzinfo=UTC)
ACME = "DE89 3704 0044 0532 0130 00"
HEADER = "payee,iban,amount,currency,reference\n"
CLEAN = HEADER + f"Acme Corp,{ACME},900.00,USD,INV-0110\n"
UNSAFE = CLEAN + "SECRET PAYEE LLC,GB82 WEST 1234 5698 7654 32,10.00,USD,INV-0110\n"


class Starter:
    def __init__(self, answer: object = "started") -> None:
        self.calls: list[dict] = []
        self.answer = answer

    async def start(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
async def world(monkeypatch):
    monkeypatch.setattr(settings, "finance_drop_prefix", "finance-drop")
    monkeypatch.setattr(settings, "finance_drop_format", "us")
    monkeypatch.setattr(settings, "finance_drop_currency", "USD")
    files, channel = InMemoryObjectStore(), RecordingTeamChannel()
    with (
        ledger_store.overriding(InMemoryLedgerStore()),
        payment_screen_store.overriding(InMemoryPaymentScreenStore()),
        callback_store.overriding(InMemoryCallbackStore()),
        payment_run_store.overriding(InMemoryPaymentRunStore()),
        action_store.overriding(InMemoryActionStore()),
        team_channel.overriding(channel),
        storage.object_store.overriding(files),
    ):
        yield files, channel


def put(files: InMemoryObjectStore, kind: str, name: str, raw: bytes) -> str:
    key = f"finance-drop/inbox/{kind}/{name}"
    files.upload_bytes(key, raw)
    return key


async def run(starter: Starter | None = None, attempts: dict[str, int] | None = None) -> tuple[int, Starter]:
    starter = starter or Starter()
    return await drop.process_inbox("ecorp", attempts=attempts if attempts is not None else {}, now=NOW, starter=starter), starter


def where(files: InMemoryObjectStore, folder: str) -> list[str]:
    return sorted(k for k in files.objects if k.startswith(f"finance-drop/{folder}/") and not k.endswith(".txt"))


async def test_a_statement_that_foots_goes_in_is_told_and_starts_a_check_named_after_the_day_and_the_file(world):
    files, channel = world
    key = put(files, "statements", "german.sta", MT940)

    moved, starter = await run()

    assert moved == 1 and key not in files.objects
    [done] = where(files, "done")
    assert done == "finance-drop/done/statements/20261214T093005-german.sta" and files.objects[done] == MT940, "the file is kept as it came"
    assert b"add up" in files.objects[done + ".txt"]
    assert len(await ledger_store.get().bank_lines("ecorp", date(2030, 1, 1))) > 0
    [notice] = channel.posted
    assert notice["severity"] == "info" and notice["domain"] == "finance" and "add up" in notice["message"] and "german.sta" in notice["message"]
    [call] = starter.calls
    assert call["playbook"] == "daily-bank-check" and call["domain"] == "finance" and call["autonomous"] is False
    assert valid_ref(call["ref"]) and call["ref"].startswith("check-2026-") and len(call["ref"].rsplit("-", 1)[1]) == 8


async def test_a_statement_that_does_not_foot_is_refused_whole_and_the_team_is_told_nothing_from_inside_it(world):
    files, channel = world
    tampered = MT940.replace(b"D480,00", b"D470,00")
    assert tampered != MT940
    put(files, "statements", "tampered.sta", tampered)

    moved, starter = await run()

    assert moved == 1 and where(files, "done") == [] and starter.calls == []
    [refused] = where(files, "refused")
    assert b"10.00" in files.objects[refused + ".txt"], "the reason, with how far off it is, is beside the file for the person"
    assert await ledger_store.get().bank_lines("ecorp", date(2030, 1, 1)) == [], "nothing was stored"
    [notice] = channel.posted
    assert notice["severity"] == "critical" and "refused" in notice["message"]
    assert "10.00" not in notice["message"] and "DE" not in notice["message"].replace("Statement", ""), "no amount or account from the file goes to the channel"


async def test_the_same_statement_dropped_again_adds_tells_and_starts_nothing(world):
    files, channel = world
    put(files, "statements", "german.sta", MT940)
    await run()
    channel.posted.clear()
    put(files, "statements", "german.sta", MT940)

    moved, starter = await run()

    assert moved == 1 and channel.posted == [] and starter.calls == []
    assert len(where(files, "done")) == 1, "both drops share a stamp here, so one entry; the second says nothing was added"
    assert b"nothing was added" in files.objects[where(files, "done")[0] + ".txt"]


async def test_a_csv_statement_without_a_currency_setting_is_refused_with_the_setting_named(world, monkeypatch):
    files, channel = world
    monkeypatch.setattr(settings, "finance_drop_currency", "")
    put(files, "statements", "bank.csv", b"Date,Description,Amount\n2026-11-02,x,1.00\n")

    await run()

    [refused] = where(files, "refused")
    assert b"FINANCE_DROP_CURRENCY" in files.objects[refused + ".txt"]
    assert channel.posted[0]["severity"] == "critical"


async def test_bills_and_the_vendor_list_go_in_and_are_told_as_counts(world):
    files, channel = world
    put(files, "bills", "bills-us.csv", BILLS)
    put(files, "vendors", "vendors.csv", VENDORS)

    moved, starter = await run()

    assert moved == 2 and starter.calls == [] and where(files, "refused") == []
    assert len(await ledger_store.get().invoices("ecorp")) == 5
    assert "Acme" in " ".join(await ledger_store.get().vendor_names("ecorp"))
    messages = sorted(n["message"] for n in channel.posted)
    assert messages[0].startswith("Bill file bills-us.csv: 4 invoice(s) and 1 credit note(s) read, 5 new") and messages[1].startswith("Vendor list vendors.csv: 2 vendor(s), 2 phone or email added.")


async def test_rows_that_are_not_bills_and_a_bill_with_no_number_are_told_by_count_and_listed_beside_the_file(world):
    files, channel = world
    put(files, "bills", "bills-us.csv", BILLS)

    await run()

    [notice] = channel.posted
    assert "3 row(s) left out because they are not live bills" in notice["message"]
    assert "1 bill(s) have no number, so a bank's memo cannot name them and only their amount can place them" in notice["message"]
    assert not any(word in notice["message"] for word in ("Acme", "Globex", "Umbrella", "1,250", "12,400")), "counts only: no vendor and no amount reach the team channel"
    [done] = where(files, "done")
    note = files.objects[done + ".txt"].decode()
    assert "left out row 9: status 'Voided': not a live bill" in note and "left out row 13: a total line" in note and "1 bill(s) have no number" in note


async def test_the_demos_own_bill_export_is_read_as_a_german_client_writes_it_and_says_what_it_left_out(world, monkeypatch):
    """Demo step 1 (docs/DEMO.md): a title above the header, `dd.mm.yyyy`, `1.240,00`, a voided bill and a total among the bills, one bill with no number, and PayStream's first bill twice (`INV-5001`, `5001`)."""
    from scripts.tools import finance_demo as demo

    monkeypatch.setattr(settings, "finance_drop_format", "de")
    monkeypatch.setattr(settings, "finance_drop_currency", "EUR")
    files, channel = world
    put(files, "bills", "bills.csv", demo.bills_csv().encode())

    moved, _ = await run()

    assert moved == 1 and where(files, "refused") == []
    [notice] = channel.posted
    assert notice["message"] == (
        "Bill file bills.csv: 6 invoice(s) and 0 credit note(s) read, 6 new, 0 already on file, 0 changed; 2 row(s) left out because they are not live bills (a void bill, a payment, a total line); "
        "1 bill(s) have no number, so a bank's memo cannot name them and only their amount can place them."
    )
    assert sorted(i.id for i in await ledger_store.get().invoices("ecorp")) == ["B-3302", "B-4410", "B-5001", "B-5002", "B-5003", "B-7710"], "the voided bill and the total line are not in the books"


async def test_a_batch_that_is_not_safe_starts_the_screening_run_and_the_notice_names_no_payee(world):
    files, channel = world
    await load("ecorp")
    await usecases.import_vendor_accounts("ecorp", [("acme", ACME, date(2026, 10, 15))])
    put(files, "batches", "unsafe.csv", UNSAFE.encode())

    moved, starter = await run()

    assert moved == 1 and where(files, "done") == ["finance-drop/done/batches/20261214T093005-unsafe.csv"], "a batch that is not safe is still read: the verdict is the answer, not a refusal"
    [call] = starter.calls
    assert call["playbook"] == "payment-batch-screen" and call["ref"].startswith("batch-") and valid_ref(call["ref"])
    [notice] = channel.posted
    assert notice["severity"] == "critical" and "SECRET" not in notice["message"] and "GB82" not in notice["message"]


async def test_a_safe_batch_is_told_and_starts_no_run_and_the_same_file_again_is_not_told_twice(world):
    files, channel = world
    await load("ecorp")
    await usecases.import_vendor_accounts("ecorp", [("acme", ACME, date(2026, 10, 15))])
    put(files, "batches", "clean.csv", CLEAN.encode())
    _, starter = await run()
    put(files, "batches", "clean.csv", CLEAN.encode())

    _, again = await run()

    assert starter.calls == [] and again.calls == []
    assert [n["severity"] for n in channel.posted] == ["info"], "told once: the second drop is the same batch"


async def test_an_unreadable_payment_file_is_refused_and_the_notice_says_to_look_beside_the_file(world):
    files, channel = world
    put(files, "batches", "junk.csv", b"hello\n")

    await run()

    [refused] = where(files, "refused")
    assert files.objects[refused + ".txt"] and "refused" in channel.posted[0]["message"] and channel.posted[0]["severity"] == "critical"


async def test_a_file_outside_the_four_folders_or_too_big_is_refused_with_what_to_do(world):
    files, _ = world
    files.upload_bytes("finance-drop/inbox/other/x.csv", b"x")
    put(files, "bills", "big.csv", b"x" * (drop.MAX_BYTES + 1))

    moved, _ = await run()

    assert moved == 2 and where(files, "done") == [] and len(where(files, "refused")) == 2
    notes = " ".join(v.decode() for k, v in files.objects.items() if k.endswith(".txt"))
    assert "statements, bills, vendors, batches" in notes and "takes up to" in notes


async def test_a_failure_that_is_not_the_files_leaves_it_in_place_and_it_is_refused_on_the_third_try(world, monkeypatch):
    files, channel = world

    async def database_down(*_args, **_kwargs):
        raise ConnectionError("the database is down")

    monkeypatch.setattr(usecases, "import_statement_file", database_down)
    key = put(files, "statements", "german.sta", MT940)
    attempts: dict[str, int] = {}

    for expected in (1, 2):
        moved, _ = await run(attempts=attempts)
        assert moved == 0 and key in files.objects and attempts[key] == expected and channel.posted == []
    moved, _ = await run(attempts=attempts)

    assert moved == 1 and key not in files.objects and key not in attempts
    [refused] = where(files, "refused")
    assert b"3 tries" in files.objects[refused + ".txt"] and b"ConnectionError" in files.objects[refused + ".txt"]


async def test_a_refused_sign_in_still_moves_and_tells_but_starts_nothing_and_the_team_is_told_the_check_was_not_started(world):
    """The statement's notice says a check was started. With no service account in the container the sign-in is refused, and the only trace was a log line: the team read "started" and nothing ran."""
    files, channel = world
    put(files, "statements", "german.sta", MT940)

    moved, starter = await run(Starter(SignInRefusedError("credentials")))

    assert moved == 1 and len(starter.calls) == 1 and where(files, "refused") == []
    [found, not_started] = channel.posted
    assert "A bank check was started" in str(found["message"])
    assert not_started["severity"] == "critical" and "daily bank check run was NOT started" in str(not_started["message"])
    assert "MAIL_WATCH_USERNAME" in str(not_started["message"]) and "ask in chat for today's worklist" in str(not_started["message"])


async def test_a_run_the_front_door_did_not_take_is_also_told_and_the_file_is_still_moved(world):
    files, channel = world
    put(files, "statements", "german.sta", MT940)

    moved, _ = await run(Starter(ConnectionError("front door down")))

    assert moved == 1 and where(files, "refused") == []
    assert "NOT started" in str(channel.posted[-1]["message"]) and "ConnectionError" in str(channel.posted[-1]["message"])
    assert "front door down" not in str(channel.posted[-1]["message"]), "the class of the error, never its text"


async def test_an_empty_inbox_does_nothing_and_signs_in_nowhere(world):
    moved, starter = await run()

    assert moved == 0 and starter.calls == []


async def test_every_file_is_counted_by_kind_and_outcome(world):
    files, _ = world
    done = metric_value(metrics.agent_finance_drop_files_total, kind="vendors", outcome="done")
    refused = metric_value(metrics.agent_finance_drop_files_total, kind="batches", outcome="refused")
    put(files, "vendors", "vendors.csv", VENDORS)
    put(files, "batches", "junk.csv", b"hello\n")

    await run()

    assert metric_value(metrics.agent_finance_drop_files_total, kind="vendors", outcome="done") == done + 1
    assert metric_value(metrics.agent_finance_drop_files_total, kind="batches", outcome="refused") == refused + 1


@pytest.mark.parametrize(
    ("key", "found"),
    [
        ("finance-drop/inbox/statements/nov.sta", ("statements", "nov.sta")),
        ("finance-drop/inbox/bills/2026/nov.csv", ("bills", "2026/nov.csv")),
        ("finance-drop/inbox/other/x.csv", None),
        ("finance-drop/inbox/statements/", None),
        ("finance-drop/inbox/statements", None),
    ],
)
def test_a_key_is_a_file_in_one_of_the_four_folders_or_it_is_nothing(key, found):
    assert drop.locate(key, "finance-drop") == found


async def test_a_file_the_store_will_not_let_go_of_is_moved_once_and_then_left_alone_by_this_process(world):
    files, channel = world
    files.delete_object = lambda key: None  # the adapter's delete is best effort and never raises: a store that keeps the key looks exactly like this
    key = put(files, "vendors", "vendors.csv", VENDORS)
    attempts: dict[str, int] = {}

    first, _ = await run(attempts=attempts)
    second, _ = await run(attempts=attempts)

    assert first == 1 and second == 0 and key in files.objects and attempts[key] == drop.STUCK
    assert len(where(files, "done")) == 1 and len(channel.posted) == 1, "one copy in done/ and one notice, not one per tick"


async def test_a_run_that_cannot_start_because_the_front_door_is_down_does_not_undo_a_file_that_went_in(world):
    files, channel = world
    key = put(files, "statements", "german.sta", MT940)
    attempts: dict[str, int] = {}

    moved, starter = await run(Starter(ConnectionError("the front door is not answering")), attempts=attempts)

    assert moved == 1 and key not in files.objects and attempts == {} and len(starter.calls) == 1
    assert len(where(files, "done")) == 1 and where(files, "refused") == [], "the data is in, so the file is done, not refused"
    assert len(await ledger_store.get().bank_lines("ecorp", date(2030, 1, 1))) > 0
    assert len(channel.posted) == 2, "the statement's own notice, then the one that says the check was not started"


async def test_a_vendor_list_that_changes_a_phone_is_told_critical_by_count_and_names_the_vendor_only_beside_the_file(world):
    files, channel = world
    put(files, "vendors", "first.csv", VENDORS)
    await run()
    channel.posted.clear()
    changed = VENDORS.replace(b"555-0100", b"555-9999")
    put(files, "vendors", "second.csv", changed)

    await run()

    [notice] = channel.posted
    assert notice["severity"] == "critical" and "1 vendor(s) now have a different phone or email" in notice["message"]
    assert "Acme" not in notice["message"] and "555" not in notice["message"], "the count goes to the channel, the vendor beside the file"
    [done] = [k for k in where(files, "done") if k.endswith("second.csv")]
    assert b"changed: Acme Corp, Inc. (phone)" in files.objects[done + ".txt"]



async def test_a_statement_with_a_payment_to_a_vendor_that_no_run_asked_for_is_told_critical_by_count_with_the_line_named_only_beside_the_file(world):
    """The money-out line is 480.00 EUR to GLOBEX GMBH: with that vendor in the books and no payment run, it left the bank outside the control."""
    files, channel = world
    await usecases.import_vendor_file("ecorp", "v.csv", b"Vendor,Company\nGlobex,Globex GmbH\n")
    put(files, "statements", "german.sta", MT940)

    _, starter = await run()

    [notice] = channel.posted
    assert notice["severity"] == "critical" and "1 payment(s) left the bank that no approved payment run asked for" in notice["message"]
    assert "GLOBEX" not in notice["message"] and "480" not in notice["message"], "the count goes to the channel; the line is named beside the file"
    [done] = [k for k in where(files, "done") if k.endswith("german.sta")]
    assert b"outside any run: 20261130-0002" in files.objects[done + ".txt"] and b"GLOBEX GMBH" in files.objects[done + ".txt"]
    assert len(starter.calls) == 1, "the bank check still starts: it is where the person is told what to do"


async def test_a_statement_whose_money_out_is_to_people_who_are_not_vendors_is_told_as_before(world):
    files, channel = world

    put(files, "statements", "german.sta", MT940)
    await run()

    assert [n["severity"] for n in channel.posted] == ["info"] and "left the bank" not in channel.posted[0]["message"]


async def test_a_vendor_list_that_moves_a_phone_while_a_bank_change_hold_is_open_says_so_by_count_and_names_the_vendor_only_beside_the_file(world):
    files, channel = world
    mailbox = InMemoryMailStore()
    mailbox.seed("ecorp", "VB-1", category="vendor_bank_change", sender="billing@acme.example", received_at=NOW - timedelta(days=1))
    put(files, "bills", "bills-us.csv", BILLS)
    put(files, "vendors", "first.csv", VENDORS)
    await run()
    with mail_store.overriding(mailbox):
        held = await usecases.hold_payment("ecorp", "controller", "1001", "bank_details_changed", "call-hold", "VB-1")  # Acme's open bill
    assert held.status == "recorded"
    channel.posted.clear()
    put(files, "vendors", "second.csv", VENDORS.replace(b"555-0100", b"555-9999"))

    await run()

    [notice] = channel.posted
    assert notice["severity"] == "critical" and "1 of them have a hold for changed bank details still open" in str(notice["message"])
    assert "Acme" not in str(notice["message"]) and "555" not in str(notice["message"]), "the count goes to the channel, the vendor beside the file"
    [done] = [k for k in where(files, "done") if k.endswith("second.csv")]
    assert b"held for changed bank details, contact moved after the request: Acme Corp, Inc." in files.objects[done + ".txt"]


def test_the_hold_tool_and_the_drop_job_tell_the_same_channel():
    assert TEAM_CHANNEL == CHANNEL
