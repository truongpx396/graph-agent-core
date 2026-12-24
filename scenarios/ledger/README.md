# Invoice and vendor files

The ERP's side of the books, in the shapes real exports take, for `app/domains/finance/rules/ledger_files.py`. `tests/domains/finance/rules/test_ledger_files.py` reads each one and checks what it gives and what it leaves out. The content is
invented; the shapes come from files other people published (pattern 192): a QuickBooks-style bills report with a title above its header, an Oracle Payables report (one row per line of a bill, the
bill's amount repeated on each, no id of its own, a Credit Memo as a negative amount), and a vendor list with a company name next to the vendor.

| File | Shape | What the reader does |
|---|---|---|
| `bills-us.csv` | A title above the header, US dates, `1,250.00`, `(250.00)`, a Vendor Credit, a voided bill, a Bill Payment, a total line, a bill with no number, the same bill entered twice, a negative amount on a Bill | Find the header; read 4 invoices and 1 credit note; leave out the void, the payment and the total, and say so; refuse the negative bill; note the bill with no number |
| `bills-oracle-lines.csv` | Oracle Payables: no id column, `Standard` and `Credit Memo`, three lines of one bill repeating its amount | With `--id-from-number` read one bill once (the repeats are said), and a credit memo as a credit note whatever its sign |
| `vendors-list.csv` | A vendor list with a `Company` column | The company name is another name the vendor may appear under on a bank's statement |

## What is not known

- **No ERP's own export has been read.** The column names the reader accepts are the ones QuickBooks's bill import, Xero's bill template, Oracle's payables report and this repository's year test use, matched
  ignoring case and punctuation; QuickBooks's reports are customised per company and Xero's template has to be downloaded from inside Xero, so neither was checked against a real file.
- A bill that is on several rows (one per line item, as QuickBooks's own import is laid out) is **not added up**: those rows are refused, because a bill's total is the ERP's number.
