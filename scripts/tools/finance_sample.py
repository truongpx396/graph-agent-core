"""A seeded month of bank lines and ERP invoices with the planted problems and the one correct answer for every line, and how the matcher scores on it.

`python -m scripts.tools.finance_sample` prints the data-quality report, what the matcher decided and its precision and recall per outcome. The answers are known
because this module made the data: they are what the matcher is tested against (`tests/scripts/tools/test_finance_sample.py`), not a claim about real banks.
Synthetic and small by design; the README of the finance domain says what that does and does not show.
"""
import random
from collections import Counter
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal

from app.domains.finance.rules.reconciliation import (
    CURRENCY_EXPONENT,
    SOURCE_FORMATS,
    BankLine,
    CleanResult,
    Decision,
    Invoice,
    InvoiceKind,
    Outcome,
    VendorDirectory,
    clean_bank_rows,
    find_duplicate_invoices,
    reconcile,
)

SEED = 2026
# vendor id -> (names it appears under, canonical first; currency)
VENDORS: Mapping[str, tuple[tuple[str, ...], str]] = {
    "acme": (("Acme Corp", "ACME CORPORATION LTD", "ACME CORP US"), "USD"),
    "globex": (("Globex GmbH", "GLOBEX GERMANY"), "EUR"),
    "initech": (("Initech Inc",), "USD"),
    "umbrella": (("Umbrella Logistics",), "USD"),
    "vandelay": (("Vandelay Industries", "VANDELAY IND"), "EUR"),
    "stark": (("Stark Components", "STARK COMP JP"), "JPY"),
}
Truth = dict[str, tuple[Outcome, tuple[str, ...]]]


class Sample:
    def __init__(self) -> None:
        self.invoices: list[Invoice] = []
        self.rows: dict[str, list[dict[str, str]]] = {"bank_a": [], "bank_b": []}
        self.truth: Truth = {}
        self._n = 0

    def invoice(self, n: int, vendor: str, amount: str, number: str | None = None, kind: InvoiceKind = InvoiceKind.INVOICE) -> Invoice:
        inv = Invoice(f"ERP-{n}", vendor, number or f"INV-{n:04d}", Decimal(amount), VENDORS[vendor][1], kind)
        self.invoices.append(inv)
        return inv

    def pay(
        self, bank: str, day: date, amount: str, inv: Invoice | None, memo: str, payer: str, outcome: Outcome, *invoices: Invoice, currency: str | None = None
    ) -> None:
        """Adds one bank row as the bank would write it, and what the matcher should answer for it."""
        self._n += 1
        line_id = f"{bank[-1].upper()}{self._n:04d}"
        currency = currency or (inv.currency if inv else "USD")
        value = Decimal(amount)
        text = f"{value:,.{CURRENCY_EXPONENT[currency]}f}"
        if bank == "bank_b":
            text, shown = text.translate(str.maketrans(",.", ".,")), day.strftime(SOURCE_FORMATS[bank].date)
        else:
            shown = day.strftime(SOURCE_FORMATS[bank].date)
        self.rows[bank].append({"id": line_id, "date": shown, "amount": text, "currency": currency, "memo": memo, "counterparty": payer})
        self.truth[line_id] = (outcome, tuple(i.id for i in invoices))  # only what the matcher should name; `inv` is just the payer's currency


def build() -> Sample:
    rng = random.Random(SEED)
    s = Sample()
    vendor_ids = list(VENDORS)
    taken: set[tuple[str, str]] = set()
    for n in range(1, 91):  # the bulk: clean enough for exact rules, written differently by every payer
        vendor = vendor_ids[n % len(vendor_ids)]
        names, currency = VENDORS[vendor]
        base = 25_000 * n + rng.randrange(1, 900) * 1000 if currency == "JPY" else 100 * n + rng.randrange(0, 99) / 100 + n * 3
        amount = f"{base:.0f}" if currency == "JPY" else f"{base:.2f}"
        assert (vendor, amount) not in taken
        taken.add((vendor, amount))
        inv = s.invoice(n, vendor, amount)
        if n % 9 == 0:
            continue  # still open: nobody paid it
        memo = (f"INV-{n:04d}", f"PMT {vendor.upper()} INV {n}", f"{n}", f"Payment for invoice #{n}")[n % 4]
        payer = (names[0].upper(), names[-1], names[0])[n % 3]
        s.pay(("bank_a", "bank_b")[n % 2], date(2026, 11, 1) + timedelta(days=n % 20 + 10), amount, inv, memo, payer, Outcome.MATCHED, inv)

    d = date(2026, 11, 20)
    i = s.invoice(101, "acme", "1873.40")  # the bank cut the memo short: the vendor and the amount are all there is
    s.pay("bank_a", d, "1873.40", i, "PMT ACME INV 00", "ACME CORP", Outcome.MATCHED, i)
    i = s.invoice(102, "initech", "2000.00")  # paid 2% short, the size of an early-payment discount: the invoice stays open and the reason says so
    s.pay("bank_a", d, "1960.00", i, "INV-0102", "INITECH INC", Outcome.PARTIAL, i)
    s.invoice(116, "globex", "120.00", number="CN-0116", kind=InvoiceKind.CREDIT_NOTE)  # a credit note the payer took off the next payment
    i = s.invoice(103, "globex", "4500.00")
    s.pay("bank_b", d, "4380.00", i, "INV-0103", "GLOBEX GERMANY", Outcome.PARTIAL, i)
    i = s.invoice(104, "umbrella", "5000.00")  # paid in two parts
    s.pay("bank_a", d, "3000.00", i, "INV-0104", "UMBRELLA LOGISTICS", Outcome.PARTIAL, i)
    s.pay("bank_a", d + timedelta(days=5), "2000.00", i, "INV 104", "UMBRELLA LOGISTICS", Outcome.MATCHED, i)
    i = s.invoice(105, "vandelay", "3210.00")  # paid twice, the second time with only the number
    s.pay("bank_b", d + timedelta(days=1), "3210.00", i, "INV-0105", "VANDELAY IND", Outcome.MATCHED, i)
    s.pay("bank_b", d + timedelta(days=3), "3210.00", i, "105", "VANDELAY IND", Outcome.DUPLICATE, i)
    i = s.invoice(117, "umbrella", "2650.00")  # paid, then paid again by a payer who wrote no invoice number the second time
    s.pay("bank_a", d, "2650.00", i, "INV-0117", "UMBRELLA LOGISTICS", Outcome.MATCHED, i)
    s.pay("bank_a", d + timedelta(days=3), "2650.00", i, "PMT UMBRELLA", "UMBRELLA LOGISTICS", Outcome.DUPLICATE, i)
    first = s.invoice(201, "acme", "1500.00", number="INV-2026-0114")  # two invoices of one year and one amount: the year is not the number
    second = s.invoice(202, "acme", "1500.00", number="INV-2026-0115")
    s.pay("bank_a", d + timedelta(days=2), "1500.00", first, "INV-2026-0114", "ACME CORP", Outcome.MATCHED, first)
    s.pay("bank_b", d + timedelta(days=4), "1500.00", second, "PMT ACME INV 2026-0115", "ACME CORP", Outcome.MATCHED, second)
    a = s.invoice(106, "stark", "8400000")  # one transfer for two invoices, the memo names both and the open amounts add up
    b = s.invoice(107, "stark", "9100000")
    s.pay("bank_b", d, "17500000", None, "INV-0106 INV-0107", "STARK COMP JP", Outcome.MATCHED, a, b, currency="JPY")
    s.invoice(301, "globex", "1000.00")  # one transfer for two invoices, 100.00 short: which invoice the shortfall belongs to is not the rules' to say
    s.invoice(302, "globex", "2000.00")
    s.pay("bank_b", d, "2900.00", None, "INV-0301 INV-0302", "GLOBEX GERMANY", Outcome.UNMATCHED, currency="EUR")
    s.invoice(303, "initech", "500.00")  # a transfer with no invoice number that equals two open invoices together: named, never settled
    s.invoice(304, "initech", "800.00")
    s.pay("bank_a", d, "1300.00", None, "PMT INITECH", "INITECH INC", Outcome.UNMATCHED)
    a = s.invoice(305, "acme", "400.00")  # one transfer for two invoices, and the same transfer sent again two days later
    b = s.invoice(306, "acme", "600.00")
    s.pay("bank_a", d + timedelta(days=1), "1000.00", None, "INV-0305 AND INV-0306", "ACME CORP", Outcome.MATCHED, a, b)
    s.pay("bank_a", d + timedelta(days=3), "1000.00", None, "INV-0305 AND INV-0306", "ACME CORP", Outcome.DUPLICATE, a, b)
    s.invoice(108, "initech", "750.00")  # two open invoices of one amount, and a memo with no number
    s.invoice(109, "initech", "750.00")
    s.pay("bank_a", d, "750.00", None, "PMT INITECH", "INITECH INC", Outcome.UNMATCHED)
    s.pay("bank_a", d, "310.15", None, "refund?", "RANDOM TRADING LLC", Outcome.UNMATCHED)  # nobody we know
    i = s.invoice(110, "acme", "900.00")  # overpaid
    s.pay("bank_a", d, "990.00", i, "INV-0110", "ACME CORP", Outcome.UNMATCHED)
    i = s.invoice(111, "globex", "2345.60")  # the payer's name is misspelt: matched, but a person should look
    s.pay("bank_b", d, "2345.60", i, "INV-0111", "GLOBEX GERMNY", Outcome.MATCHED, i)
    i = s.invoice(112, "stark", "12345000")  # a yen invoice (no decimals) in a comma-decimal export
    s.pay("bank_b", d, "12345000", i, "INV-0112", "STARK COMPONENTS", Outcome.MATCHED, i)
    s.invoice(113, "acme", "640.00")  # the memo names Acme's invoice but another vendor sent the money
    s.pay("bank_a", d, "640.00", None, "INV-0113", "INITECH INC", Outcome.UNMATCHED)
    s.invoice(114, "umbrella", "1180.00")  # the same bill entered twice, written two ways
    s.invoice(115, "umbrella", "1180.00", number="114")
    s.rows["bank_b"].append({"id": "B-BAD1", "date": d.strftime("%d/%m/%Y"), "amount": "", "currency": "EUR", "memo": "INV-0103", "counterparty": "GLOBEX GERMANY"})
    s.rows["bank_b"].append({"id": "B-BAD2", "date": "31/02/2026", "amount": "10,00", "currency": "EUR", "memo": "", "counterparty": "GLOBEX GERMANY"})
    return s


def directory() -> VendorDirectory:
    return VendorDirectory({vendor: names for vendor, (names, _) in VENDORS.items()})


def run(sample: Sample | None = None) -> tuple[Sample, list[CleanResult], list[Decision]]:
    sample = sample or build()
    cleaned = [clean_bank_rows(bank, rows) for bank, rows in sample.rows.items()]
    lines: list[BankLine] = [ln for c in cleaned for ln in c.lines]
    return sample, cleaned, reconcile(lines, sample.invoices, directory())


def score(decisions: list[Decision], truth: Truth) -> dict[str, dict[str, float | int]]:
    """Precision and recall per outcome. A prediction counts only when the invoice it names is also the right one."""
    report: dict[str, dict[str, float | int]] = {}
    for outcome in Outcome:
        predicted = [d for d in decisions if d.outcome == outcome]
        wanted = [line for line, (o, _) in truth.items() if o == outcome]
        hits = sum(1 for d in predicted if truth.get(d.line_id) == (outcome, d.invoice_ids))
        report[outcome.value] = {
            "lines": len(wanted),
            "precision": hits / len(predicted) if predicted else 1.0,
            "recall": hits / len(wanted) if wanted else 1.0,
        }
    return report


def main() -> None:
    sample, cleaned, decisions = run()
    print("Data quality")
    for c in cleaned:
        print("  " + c.summary())
    print(f"  ERP: {len(find_duplicate_invoices(sample.invoices))} invoice entered twice")
    counts = Counter(d.outcome for d in decisions)
    review = sum(d.needs_review for d in decisions)
    print(f"\n{len(decisions)} lines: " + ", ".join(f"{counts[o]} {o.value}" for o in Outcome) + f"; {review} for a person to look at")
    print("\nPer outcome (the answers are known: the data was made here)")
    for outcome, r in score(decisions, sample.truth).items():
        print(f"  {outcome:<11} lines={r['lines']:<3} precision={r['precision']:.2f} recall={r['recall']:.2f}")
    print("\nWhat a person is asked to look at")
    for d in decisions:
        if d.outcome is not Outcome.MATCHED or d.needs_review:
            print(f"  {d.line_id} {d.outcome.value:<10} {d.reason}")


if __name__ == "__main__":
    main()
