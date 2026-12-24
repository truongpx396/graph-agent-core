"""The evidence record of a hold, read from the stores and written as a page, a CSV or lines (docs/TOOL_PATTERNS.md 196).

`rules/hold_evidence.py` decides what the record says; this reads the facts it is made of (the hold and who released it, the invoice's vendor, the email, the vendor's contacts, the calls people
recorded) and writes it. Reading changes nothing. The record states stored facts and the callback rule's verdict on them: no model wrote any of it, and a field the stores do not hold says so.
Text in it comes from places other people write (an email's sender, a note typed by a person), so the page escapes every value and the CSV writes every text cell so a spreadsheet cannot run it.
"""
import csv
import html
import io
from datetime import UTC, datetime
from typing import Literal

from app.domains.finance import callbacks
from app.domains.finance.export import safe_cell
from app.domains.finance.ports import (
    PendingAction,
    action_store,
    callback_store,
    ledger_store,
)
from app.domains.finance.references import resolve_invoice
from app.domains.finance.rules.hold_evidence import (
    NOT_STORED,
    EvidenceFacts,
    EvidenceRecord,
    build_record,
    evidence_text,
)
from app.ports.outbound import mail

Format = Literal["html", "csv", "text"]
CSV_HEADER = ("hold", "invoice", "vendor", "when", "event", "by", "detail")


async def records_for(tenant: str, invoice_id: str) -> list[EvidenceRecord]:
    """One record per hold ever recorded on the invoice, open or released, oldest first. No hold: an empty list."""
    invoice, _why = resolve_invoice(await ledger_store.get().invoices(tenant), invoice_id)  # named by its id or its number
    holds = await action_store.get().holds_on(tenant, invoice.id if invoice else invoice_id)
    if not holds:
        return []
    return [build_record(await _facts(tenant, hold, invoice.vendor if invoice else "", invoice.number if invoice else "")) for hold in holds]


async def open_records(tenant: str) -> list[EvidenceRecord]:
    """One record per hold still open, oldest first: what the team's overview lists. The invoices are read once for all of them."""
    holds = await action_store.get().open_actions(tenant)
    if not holds:
        return []
    by_id = {i.id: i for i in await ledger_store.get().invoices(tenant)}
    return [build_record(await _facts(tenant, h, by_id[h.invoice_id].vendor if h.invoice_id in by_id else "", by_id[h.invoice_id].number if h.invoice_id in by_id else "")) for h in holds]


async def _facts(tenant: str, hold: PendingAction, vendor: str, number: str) -> EvidenceFacts:
    mail_id = callbacks.mail_of(hold)
    item = await mail.mail_store.get().item(tenant, mail_id) if mail_id else None
    store = callback_store.get()
    return EvidenceFacts(
        hold_id=hold.id,
        invoice_id=hold.invoice_id,
        invoice_number=number,
        vendor=vendor,
        amount=hold.amount,
        currency=hold.currency,
        reason=hold.reason,
        proposed_by=hold.proposed_by,
        proposed_at=hold.created_at,
        released_by=hold.released_by,
        released_at=hold.released_at,
        release_reason=hold.release_reason,
        mail_id=mail_id,
        mail_received=item.received_at if item is not None else None,
        mail_sender=item.sender if item is not None else "",
        mail_risk=item.risk if item is not None else None,
        mail_flags=item.flags if item is not None else (),
        contacts=tuple(await store.contacts(tenant, vendor)) if mail_id and vendor else (),
        callbacks=tuple(await store.callbacks(tenant, mail_id)) if mail_id else (),
        min_age=callbacks.min_age(),
        window=callbacks.change_window(),
    )


def _stamp(at: datetime | None) -> str:
    return at.isoformat(timespec="seconds") if at is not None else ""


def evidence_csv(records: list[EvidenceRecord]) -> str:
    """One row per event of every record, then one `verdict` row each: `hold` and `invoice` repeat so several holds sort and filter in one sheet."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    for record in records:
        f = record.facts
        head = [str(f.hold_id), safe_cell(f.invoice_number or f.invoice_id), safe_cell(f.vendor)]
        for event in record.events:
            writer.writerow([*head, _stamp(event.when), event.kind, safe_cell(event.by), safe_cell(event.detail)])
        writer.writerow([*head, _stamp(f.released_at), "verdict", "", safe_cell(record.verdict)])
    return out.getvalue()


_STYLE = (
    "body{font:14px/1.45 system-ui,sans-serif;margin:2rem auto;max-width:60rem;color:#111}h1{font-size:1.3rem}h2{font-size:1.1rem;margin:2rem 0 .3rem}"
    "table{border-collapse:collapse;width:100%;margin:.5rem 0}td,th{border:1px solid #bbb;padding:.3rem .5rem;text-align:left;vertical-align:top}th{background:#f1f1f1}"
    ".verdict{font-weight:600;padding:.5rem .7rem;border-left:4px solid #444;background:#f6f6f6}section{break-inside:avoid}.note{color:#555;font-size:.85rem}"
    "@media print{body{margin:0}}"
)


def evidence_html(records: list[EvidenceRecord], generated_at: datetime) -> str:
    """A self-contained page a person prints or saves as a PDF: no script, no external file, every value escaped."""
    sections = []
    for record in records:
        f = record.facts
        rows = "".join(
            f"<tr><td>{html.escape(_stamp(e.when) or NOT_STORED)}</td><td>{html.escape(e.kind)}</td><td>{html.escape(e.by)}</td><td>{html.escape(e.detail)}</td></tr>" for e in record.events
        )
        numbers = (
            f"<p>Numbers a callback could go to (on file before the email): {html.escape('; '.join(record.numbers_on_file) or 'none')}</p>"
            if f.mail_id is not None
            else ""
        )
        sections.append(
            f"<section><h2>Hold #{f.hold_id}: invoice {html.escape(f.invoice_number or f.invoice_id)}, {html.escape(f.vendor or NOT_STORED)}, {html.escape(str(f.amount))} {html.escape(f.currency)}"
            f" ({html.escape(f.reason.replace('_', ' '))})</h2><p class=verdict>{html.escape(record.verdict)}</p>{numbers}"
            f"<table><tr><th>When (UTC)</th><th>Event</th><th>By</th><th>Detail</th></tr>{rows}</table></section>"
        )
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8><title>Hold evidence</title>"
        f"<style>{_STYLE}</style></head><body><h1>Hold evidence</h1>"
        f"<p class=note>Prepared {generated_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC from the firm's stored records. Every line is a stored fact or the callback rule's reading of one; no model wrote any of it.</p>"
        + "".join(sections)
        + "</body></html>"
    )


async def hold_evidence(tenant: str, invoice_id: str, form: Format, generated_at: datetime) -> str | None:
    """The records for the invoice in one form, or None when no hold was ever recorded on it."""
    records = await records_for(tenant, invoice_id)
    if not records:
        return None
    if form == "csv":
        return evidence_csv(records)
    if form == "html":
        return evidence_html(records, generated_at)
    return "\n\n".join(evidence_text(r) for r in records)
