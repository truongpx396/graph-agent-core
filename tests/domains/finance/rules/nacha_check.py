"""A NACHA file read back by its column positions, with every control figure recomputed, written apart from the writer (`app/domains/finance/rules/nacha.py`) so the two do not share a mistake.

The positions are the format's (the NACHA Operating Rules' file layout): 94 characters a record; type 1 the file header, 5 the batch header, 6 an entry, 7 an addenda, 8 the batch control, 9 the file control
(and the filler records after it). `problems(text)` returns what is wrong, empty when the file is well formed; `read(text)` gives the entries for a test to look at.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Entry:
    transaction_code: str
    routing: str  # eight digits and the check digit
    account: str
    cents: int
    identification: str
    name: str
    trace: str
    addenda: list[str]


def _aba_ok(routing: str) -> bool:
    d = [int(c) for c in routing]
    return len(d) == 9 and (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + d[2] + d[5] + d[8]) % 10 == 0


def read(text: str) -> list[Entry]:
    entries: list[Entry] = []
    for rec in text.splitlines():
        if rec[0] == "6":
            entries.append(Entry(rec[1:3], rec[3:12], rec[12:29].rstrip(), int(rec[29:39]), rec[39:54], rec[54:76].rstrip(), rec[79:94], []))
        elif rec[0] == "7":
            entries[-1].addenda.append(rec[3:83].rstrip())
    return entries


def problems(text: str) -> list[str]:
    found: list[str] = []
    if not text.endswith("\n"):
        found.append("the file does not end with a record separator")
    records = text.splitlines()
    for n, rec in enumerate(records, start=1):
        if len(rec) != 94:
            found.append(f"record {n} is {len(rec)} characters, not 94")
        if not all(" " <= c <= "~" for c in rec):
            found.append(f"record {n} has a character outside printable ASCII")
    if found:
        return found
    if len(records) % 10:
        found.append(f"{len(records)} records is not a whole number of blocks of ten")
    kinds = "".join(r[0] for r in records)
    first_nine = kinds.index("9")
    if not (kinds[0] == "1" and kinds[1] == "5" and kinds[first_nine - 1] == "8" and set(kinds[first_nine:]) == {"9"}):
        found.append(f"the record types run {kinds!r}: a header, a batch, its control, the file control and filler")
        return found
    header, batch_header, batch_control, file_control = records[0], records[1], records[first_nine - 1], records[first_nine]
    body = records[2 : first_nine - 1]
    if header[1:3] != "01" or header[34:37] != "094" or header[37:39] != "10" or header[39] != "1":
        found.append("the file header's priority code, record size, blocking factor or format code is wrong")
    if header[3] != " " or not _aba_ok(header[4:13]):
        found.append("the immediate destination is not a blank and a routing number whose check digit holds")
    if batch_header[1:4] != "220" or batch_header[50:53] != "CCD" or batch_header[78] != "1":
        found.append("the batch header is not a corporate credit batch (220, CCD, originator status 1)")
    entries = 0  # entry and addenda records, as the controls count them
    seq = 0  # entries only, as a trace number counts them
    credit = 0
    hashed = 0
    i = 0
    while i < len(body):
        rec = body[i]
        if rec[0] != "6":
            found.append(f"an addenda record stands where an entry was expected: {rec[:12]!r}")
            break
        entries += 1
        seq += 1
        cents = int(rec[29:39])
        credit += cents
        hashed += int(rec[3:11])
        if rec[1:3] not in ("22", "32"):
            found.append(f"entry {seq}: transaction code {rec[1:3]} is not a credit")
        if not _aba_ok(rec[3:12]):
            found.append(f"entry {seq}: the receiving routing number's check digit does not hold")
        if rec[78] != "1":
            found.append(f"entry {seq}: it has an addenda and says it does not")
        if rec[79:87] != batch_header[79:87]:
            found.append(f"entry {seq}: the trace number does not begin with the batch's originating DFI")
        if int(rec[87:94]) != seq:
            found.append(f"entry {seq}: the trace number's sequence is {rec[87:94]}")
        i += 1
        added = 0
        while i < len(body) and body[i][0] == "7":
            add = body[i]
            added += 1
            if add[1:3] != "05" or int(add[83:87]) != added or add[87:94] != rec[87:94]:
                found.append(f"entry {seq}: its addenda is not type 05, numbered {added} and tied to the entry's trace sequence")
            i += 1
        entries += added
    if batch_control[1:4] != "220" or int(batch_control[4:10]) != entries:
        found.append(f"the batch control counts {batch_control[4:10]} entries and addenda, the file has {entries}")
    if int(batch_control[10:20]) != hashed % 10**10:
        found.append(f"the batch's entry hash is {batch_control[10:20]}, the receiving routing numbers add up to {hashed % 10**10:010d}")
    if int(batch_control[20:32]) != 0 or int(batch_control[32:44]) != credit:
        found.append(f"the batch's debit and credit totals are {batch_control[20:32]} and {batch_control[32:44]}, the entries credit {credit}")
    if batch_control[44:54] != batch_header[40:50] or batch_control[79:87] != batch_header[79:87] or batch_control[87:94] != batch_header[87:94]:
        found.append("the batch control does not repeat the batch header's company, originating DFI and batch number")
    if int(file_control[1:7]) != 1 or int(file_control[7:13]) != len(records) // 10:
        found.append(f"the file control says {file_control[1:7]} batch(es) and {file_control[7:13]} block(s) for {len(records)} records")
    if int(file_control[13:21]) != entries or int(file_control[21:31]) != hashed % 10**10 or int(file_control[31:43]) != 0 or int(file_control[43:55]) != credit:
        found.append("the file control's counts, hash or totals do not repeat the batch's")
    return found
