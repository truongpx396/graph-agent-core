"""How a person is told about the finance domain's tools (`ToolDisplay`, specs/025). The five reads and `list_pending_actions` have no approval card; `hold_payment` and
`release_hold` do, and say that they only record: nothing is paid, posted or sent by any of them. A release says what it allows, because that is the one that lets money go."""
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from app.agent.tools.display import about, arg, matched, site
from app.domains.finance.references import resolve_day
from app.domains.shared.display import page_fetch
from app.ports.outbound.domains import Effect, ToolDisplay


def _day(args: Mapping[str, Any]) -> str:
    """The day a run is asked for as the tool will read it (a day with no year gets one from code, not from the model), or what was written when it is not a day: the card shows what will happen."""
    raw = arg(args, "due_by")
    try:
        return str(resolve_day(raw, datetime.now(UTC).date()))
    except ValueError:
        return raw


_QUEUE = "Pending actions (the books and the payment run read them)"
_TEAM = "The finance team"


def _period(args: Mapping[str, Any]) -> str | None:
    if args.get("start") and args.get("end"):
        return f"{args['start']} to {args['end']}"
    return "the month so far" if "start" in args else None  # the call was made and named no days; an empty `args` is a call not yet read


TOOL_DISPLAY: dict[str, ToolDisplay] = {
    "reconciliation_summary": ToolDisplay("Summarise a period's reconciliation", subject=_period),
    "list_exceptions": ToolDisplay("List the lines a person should look at", subject=_period),
    "find_duplicate_payments": ToolDisplay("Look for payments made twice", subject=_period),
    "vendor_position": ToolDisplay("Check one vendor's invoices", subject=about("vendor")),
    "trace_payments": ToolDisplay("Trace the money out to the payment runs", subject=_period),
    "screen_payment_batch": ToolDisplay("Screen a payment batch before it goes to the bank", subject=about("batch_id")),
    "list_pending_actions": ToolDisplay("List the holds waiting for the payment run"),
    "get_hold_evidence": ToolDisplay("Show the evidence record of a hold", subject=about("invoice_id")),
    "read_vendor_page": ToolDisplay("Read a vendor's public page", describe=page_fetch, subject=site("url")),
    "hold_payment": ToolDisplay(
        "Hold an invoice's payment",
        describe=lambda args: Effect(
            f"Marks invoice {arg(args, 'invoice_id')} as not to be paid yet ({arg(args, 'reason')}). It only blocks: nothing is paid, posted or sent.",
            target=_QUEUE,
            visible_to=_TEAM,
            fields=(("Invoice", arg(args, "invoice_id")), ("Reason", arg(args, "reason")), *((("Vendor's email (reference)", str(args["mail_id"])),) if args.get("mail_id") else ())),
        ),
        summarize=matched(r"^Recorded pending action #(\d+)", "Hold recorded as pending action #{}"),
        subject=about("invoice_id"),
        claims=(
            r"\b(?:put|placed)\s+(?:a\s+)?hold\s+on\s+(?:the\s+|that\s+|this\s+)?(?:payment|invoice)\b",
            # "held" is a claim only as the agent's own verb: the run's own result says "a held invoice is never in it", and quoting it is not a report of a hold (found live, step 3 of docs/DEMO.md)
            r"\b(?:I|we)(?:\s+have|'ve)?\s+(?:(?:now|also|already|just)\s+)?(?:held|blocked)\s+(?:(?:the|that|this|those|these|all)\s+)?(?:payment|invoice)s?\b",
            r"\b(?:payment|invoice)\s+(?:was\s+|has been\s+)?(?:held|blocked)\b",
            r"\bhold\s+(?:was\s+|has been\s+)?(?:placed|recorded)\b",
        ),
    ),
    "record_callback": ToolDisplay(
        "Record a callback to a vendor",
        describe=lambda args: Effect(
            f"Records that {arg(args, 'phone')} was phoned about the email {arg(args, 'mail_id')} and that the vendor {'confirmed' if arg(args, 'outcome') == 'confirmed' else 'did not confirm'} the change. "
            "It only counts if that number was on file before the email. Nothing is paid, lifted or sent by this call.",
            target="Callbacks (a hold for changed bank details is lifted only after a confirmed one)",
            visible_to=_TEAM,
            fields=(("Email", arg(args, "mail_id")), ("Number called", arg(args, "phone")), ("Vendor said", arg(args, "outcome")), ("Note", arg(args, "note"))),
        ),
        summarize=matched(r"^(?:Already recorded|Recorded) callback #(\d+)", "Callback #{} recorded"),
        subject=about("mail_id"),
        claims=(
            r"\b(?:recorded|logged|noted)\s+(?:the\s+|that\s+|your\s+)?(?:callback|call)\b",
            r"\bcallback\s+(?:was\s+|has been\s+)?(?:recorded|logged)\b",
        ),
    ),
    "prepare_payment_run": ToolDisplay(
        "Prepare a payment run's bank file",
        describe=lambda args: Effect(
            "Writes a bank file for "
            + (f"invoices {', '.join(str(i) for i in args['invoice_ids'])}" if args.get("invoice_ids") else f"every open bill due on or before {_day(args)}")
            + ", with only the payments the screen finds clean. Nothing is paid: a person uploads the file and the client's signatory approves it in the bank.",
            target="The drop folder's outbox, and the record of the run",
            visible_to=_TEAM,
            fields=(("Invoices", ", ".join(str(i) for i in args["invoice_ids"]) if args.get("invoice_ids") else "every open bill due by the day"), ("Due by", _day(args))),
        ),
        summarize=matched(r"^(?:Already prepared|Prepared) payment run (\w+): (\d+) payment", "Payment run {} prepared"),
        subject=lambda args: ", ".join(str(i) for i in args["invoice_ids"][:3]) if args.get("invoice_ids") else (f"due by {_day(args)}" if args.get("due_by") else None),
        claims=(
            r"\b(?:prepared|written|created)\s+(?:the\s+|a\s+)?(?:payment run|bank file)\b",
            r"\b(?:payment run|bank file)\s+(?:was\s+|has been\s+)?(?:prepared|written|created)\b",
        ),
    ),
    "release_hold": ToolDisplay(
        "Lift an invoice's payment hold",
        describe=lambda args: Effect(
            f"Lifts the hold on invoice {arg(args, 'invoice_id')}, so the next payment run may pay it. Reason given: {arg(args, 'why')}. Nothing is paid by this call.",
            target=_QUEUE,
            visible_to=_TEAM,
            fields=(("Invoice", arg(args, "invoice_id")), ("Why", arg(args, "why"))),
        ),
        summarize=matched(r"^Released the hold on invoice (\S+)", "Hold on {} released"),
        subject=about("invoice_id"),
        claims=(
            r"\b(?:released|lifted|removed)\s+(?:the\s+|that\s+|this\s+)?hold\b",
            r"\bhold\s+(?:was\s+|has been\s+)?(?:released|lifted|removed)\b",
        ),
    ),
}
