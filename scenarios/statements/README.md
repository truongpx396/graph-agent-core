# Statement files

Bank statements in the layouts banks really send, for the readers in `app/domains/finance/rules/statement_files.py`. `tests/domains/finance/rules/test_statement_fixtures.py` reads each one, checks that it foots (opening plus its lines equals closing, to the cent) and says what it should place.

**The content is invented.** Every name, account, amount and reference was made up for the test; no file is a real customer's or a real bank's export. The IBANs are the standard documentation and test numbers, valid by check digit and held by nobody. What follows a real bank is the *layout*: its tags, its line breaks, its habits, taken from what the banks publish and from what their customers' tooling documents.

| File | Layout it imitates | What it makes the reader do |
|---|---|---|
| `ing-nl-mt940.sta` | A Dutch bank's MT940: `:86:` as `/EREF/…//CNTP/<iban>/<bic>/<name>/<city>//REMI/USTD//…`, several statements in one file with `:940:` header lines between them | Split the statements, read the counterparty from `/CNTP/` and the memo from `/REMI/` |
| `abn-amro-mt940.sta` | Another Dutch bank's MT940: `/TRTP/SEPA OVERBOEKING/IBAN/…/BIC/…/NAME/…/REMI/USTD//…/EREF/…`, lines cut at 65 characters, mid-word | Join the file's lines without adding a space the bank did not write |
| `german-mt940.sta` | A German bank's MT940 `:86:` with `?NN` subfields and `SVWZ+` purposes; an invoice number cut across two file lines | Concatenate the subfields with no separator, take the purpose, keep `INV-2026-0107` whole |
| `iso-camt053-eur.xml` | ISO 20022 camt.053 with a batch booking (one booking, several payments) and a bank fee | Read the batch as one line whose memo carries every reference; its counterparty is named only when every payment in it names the same one |
| `us-bank-with-summary.csv` | A US bank's CSV that opens with a summary block before its header row | Find the header under the preamble; take the running balance as the proof |
| `us-bank-newest-first.csv` | A US bank's CSV with the newest line first | Check the running balance from the newest end, and take opening and closing from it |
| `wise-eur.csv` | An e-money account's CSV: payer and payee in separate columns, a card merchant, a running balance | Pick the counterparty by the direction of the money |
| `monzo-gbp.csv` | A UK neobank's CSV: no balance column, `Money Out` and `Money In` repeating `Amount`, a card payment in euros kept in pounds | Take the account's own `Amount`; a person gives the opening and the closing |
| `revolut-eur.csv` | A neobank's CSV: `Started Date` and `Completed Date` with a time of day, a `State` column, a PENDING and a REVERTED row | Keep the day of the completion; leave out and say what has not completed |
| `sparkasse-camt-eur.csv` | A German savings bank's CSV: Windows-1252, `;`, two-digit years, `Begünstigter/Zahlungspflichtiger`, no balance | Decode it, read `15.04.26`, name the counterparty |
| `chase-card-usd.csv` | A US bank's credit-card CSV: a `Card` column, two-digit years, `Post Date` next to `Transaction Date` | Keep the statement by the post date; a purchase is money out |

## Other people's files

On 2026-12-12 the readers were also run, by hand, on 53 sample files other people wrote (22 MT940 and camt.053 files, below, and 31 bank CSVs, pattern 191): the python `mt-940` project's test fixtures (statements from Dutch, German, Swiss, Polish, Hungarian and US banks, partly anonymised or edited by their authors) and four ERP projects' camt.053 test files. They are not in this repository (they carry their own licences). The result, the six reader gaps it found and what the 14 statements that do not foot turned out to be are in `docs/TOOL_PATTERNS.md` pattern 191. To repeat it, fetch a few into a folder of your own and run `make finance-statement ARGS="--check file.sta"` (a file with several accounts needs `--account IBAN=label` for each).

## What is not known

- **No customer's file has been read.** A bank's CSV is the format most likely to differ from what is written here. The CSV fixtures follow 31 CSV files other people committed to public repositories (24 read with every row, 12 foot on their own running balance, 7 are refused for a reason in the file; pattern 191), and the US column names (`Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #` and `Date,Description,Amount,Running Bal.`) matched in all 11 US checking exports among them. No bank publishes its column list, so they are confirmed by those files and not by a bank's documentation; a bank can rename a column, and the reader then says which column it could not find rather than guessing.
- A bank's MT940 differs from its neighbour's in small things the published guides do not all list (how a reference is cut, which tags a free-text `:86:` leaves out). The footing check, not these files, is what proves a real file read right: one that is read wrong does not foot, and nothing is stored.
- These files are small on purpose. The year-long test (`make finance-year`) is the one that runs 24 of them together, and it too is made up (`scripts/tools/finance_year_data.py`).

A new layout goes here as a file plus a test in `test_statement_fixtures.py` that says what it should place; replace a line's content, never a bank's name, if a real export is ever added, and read it first: a real statement carries real account numbers and names.
