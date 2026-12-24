"""A screened batch as text: what the CLI prints and what the read-only tool hands the model (docs/TOOL_PATTERNS.md 190).

One header and one row per payment. The header's counts and the verdict are computed here, from the rules' result, so nothing a person or a model reads is a sentence the model made up.
Text from the file (a payee, a reference, an account) is the file's author's, so a caller that shows it to a model frames the rows (`frame_untrusted`) and leaves the header outside.
"""
from collections.abc import Sequence

from app.domains.finance.export import amount_text
from app.domains.finance.rules.payment_screen import BatchLine, BatchVerdict, Status

_SHOWN = {Status.CLEAN: "clean", Status.REVIEW: "FOR A PERSON", Status.BLOCKED: "BLOCKED"}
MAX_ROWS = 60


def header(verdict: BatchVerdict) -> str:
    clean, review, blocked = verdict.count(Status.CLEAN), verdict.count(Status.REVIEW), verdict.count(Status.BLOCKED)
    counts = f"{len(verdict.lines)} payment(s): {clean} clean, {review} for a person, {blocked} blocked; {len(verdict.unread)} row(s) could not be read"
    if verdict.safe:
        answer = "SAFE TO SEND: every payment is clean."
    else:
        reasons = []
        if not verdict.lines:
            reasons.append("the file holds no payment")
        if review + blocked:
            reasons.append(f"{review + blocked} payment(s) are not clean")
        if verdict.unread:
            reasons.append(f"{len(verdict.unread)} row(s) were not read, so they were not screened")
        answer = "NOT SAFE TO SEND: " + "; ".join(reasons) + "."
    return f"Batch {verdict.digest}: {counts}.\n{answer}\nThis verdict is for exactly this file: a changed file is a different batch."


def blocks(lines: Sequence[BatchLine], verdict: BatchVerdict, *, only_flagged: bool = False) -> list[str]:
    """One block per payment (the flagged ones only when asked): its row, then each finding on its own indented line, then one block per row the file had that could not be read."""
    out: list[str] = []
    for line, v in zip(lines, verdict.lines, strict=True):
        if only_flagged and v.status is Status.CLEAN:
            continue
        row = f"{line.n} | {line.payee} | {amount_text(line.amount, line.currency)} {line.currency} | {line.reference or '-'} | {_SHOWN[v.status]}"
        out.append("\n".join([row, *(f"    {finding.value}: {why}" for finding, why in v.findings)]))
    return out + [f"unread {row}: {why}" for row, why in verdict.unread]


def report(lines: Sequence[BatchLine], verdict: BatchVerdict, *, only_flagged: bool = False) -> str:
    body = blocks(lines, verdict, only_flagged=only_flagged)
    return header(verdict) + ("\n" + "\n".join(body) if body else "")


def notice_text(verdict: BatchVerdict, submitted_by: str) -> str:
    """What the team channel is told about a batch: counts and finding codes only, never a payee, an account or a reference from the file (a notice is read in Slack, outside the app)."""
    base = f"Payment batch {verdict.digest} submitted by {submitted_by}: "
    if verdict.safe:
        return base + f"safe to send, all {len(verdict.lines)} payment(s) clean."
    flagged = [f"line {v.n} {', '.join(sorted({f.value for f, _ in v.findings}))}" for v in verdict.lines if v.status is not Status.CLEAN]
    shown = "; ".join(flagged[:6]) + (f"; and {len(flagged) - 6} more" if len(flagged) > 6 else "")
    unread = f" {len(verdict.unread)} row(s) could not be read." if verdict.unread else ""
    return base + f"NOT safe to send ({verdict.count(Status.BLOCKED)} blocked, {verdict.count(Status.REVIEW)} for a person of {len(verdict.lines)}).{unread} {shown}. Ask the finance assistant about batch-{verdict.digest}."
