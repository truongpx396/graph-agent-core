# The sources behind the brief

What [BRIEF.md](BRIEF.md) states, with where each claim comes from. The brief is one page; this is the page a skeptical reader opens.

**Two claims were taken from a search summary and not read at the source** (the page returned an error to an automated reader): the wording of BILL's help page on confirming a bank change, and the Business Insurance article on the appeals court. Treat both as unverified until opened.

## The pains, and the evidence

The customer, Northbridge Bookkeeping, is fictional, and so are its two incidents (the near-miss and the duplicate payment). The outside figures are real and linked.

| Pain | What happens | Evidence |
|---|---|---|
| **Wrong account** | A client nearly paid a "vendor's new bank account" email from a hijacked mailbox. The usual attack first changes the vendor's phone, so the callback reaches the attacker | Business email fraud is the second-largest reported cybercrime loss in the US: about $3.05B in 2025 across roughly 25,000 complaints ([FBI IC3, as reported](https://securityweek.com/fbi-cybercrime-losses-neared-21-billion-in-2025)); 74% of organisations reported it ([AFP 2026](https://www.financialprofessionals.org/publications-data-tools/reports/survey-research-economic-data/Details/payments-fraud)). U.S. Bank says the failures behind these losses are almost always procedural, and names a missing out-of-band check of a vendor's bank change as a root cause ([U.S. Bank](https://www.usbank.com/corporate-and-commercial-banking/insights/risk/mitigation/BEC-recognize-a-scam.html)) |
| **Paid twice** | A duplicate payment found at year end: the same bill entered twice, its number written two ways (`INV-5001`, `5001`) | Northbridge's own finding (invented for this exercise); no outside figure is claimed |
| **No proof** | When money is lost the firm is asked what it did. Some policies pay only if the firm phoned a number it already had and kept a record, so each policy's wording decides. Today nobody could show it | An appeals court refused an accounting firm's claim for $99,000 of client money wired on fake emails ([Business Insurance](https://www.businessinsurance.com/Chubb-not-liable-for-accounting-firm-fake-email-loss/)); courts have split on similar losses, so cover turns on the wording, and practitioner commentary says the firm's own written controls are what is examined ([commentary](https://www.myinsurect.com/post/ai-fraud-and-professional-liability-why-service-firms-that-handle-client-money-face-unique-exposure)) |

## What each tool already does, and the gap

Each row links the page it comes from. "I found none that" in the brief means a search, not a proof.

| | What they do | The gap |
|---|---|---|
| **QuickBooks, Xero** (and their AI) | Match the easy bank lines; Xero's AI does it in beta ([reported](https://gravity.fast/blog/xero-ai-agent/)). They close the month | Each sees one company's books. Neither checks a payment before money leaves or traces it afterwards |
| **QuickBooks approvals** | Bill approval and payment-release workflows, and roles, only on QuickBooks Online Advanced or Bill Pay Elite; on a downgrade "bills that need to be approved can be paid without approval" ([Intuit](https://quickbooks.intuit.com/learn-support/en-us/help-article/manage-workflows/set-use-bill-approval-payment-release-workflows/L1IOLL9hv_US_en_US)) | A client on a lower plan has no approval step to hang a callback on, and the approval is not a call to a number held before the change |
| **Ramp, BILL** | Ramp flags changed bank details in payments made *through it* ([Ramp](https://support.ramp.com/bill-pay-fraud)). BILL emails the vendor to confirm a manual bank change and makes a one-cent test deposit; its help page says payments can be scheduled before the vendor confirms ([BILL](https://help.bill.com/direct/s/article/360040327752)) | A flag, a vendor email or a test deposit is not a recorded callback to a number the firm already had. A firm that pays from a bank portal has none of it |
| **VendorAlert, Xero's Assurance dashboard** | Tell someone a supplier's bank account was edited: VendorAlert is a read-only Xero app that alerts the people you choose ([listing](https://apps.xero.com/sg/function/payments/app/vendoralert)); Xero says advisors see contacts whose bank details were edited in Assurance or the History and Notes report ([Xero ideas](https://productideas.xero.com/forums/939198-for-small-businesses/suggestions/45196966-bank-account-changes-report-showing-contact-s-name)). Xero's own change alert goes only to the person who made the edit ([Xero ideas](https://productideas.xero.com/forums/939198-for-small-businesses/suggestions/44961181-contact-email-notification-notify-all-users-or)) | Detection only: no hold on the vendor's invoices, no approval step, no record of who phoned which number or who lifted it |
| **Trustpair, Eftsure** | Verify payee accounts; quote-only pricing ([Eftsure](https://eftsure.com/pricing)), Trustpair's own page says tailored to each enterprise ([Capterra](https://www.capterra.com/p/187396/Trustpair/)) | Priced and set up per company, not something a 15-person firm can price for forty clients |

## The data behind the demo

The demo's content is invented (Northbridge, its vendors, bills and bank). The layouts are real, and the problems in it are put there on purpose. The readers were also run, by hand, on real files other people published; those files are not in the repository because they carry their own licences. What each run found is in [TOOL_PATTERNS.md](TOOL_PATTERNS.md) 191 and 192.

| What | Run on | What it showed |
|---|---|---|
| MT940 and camt.053 statements | 22 sample files from open-source projects' tests (ABN AMRO, ING, Rabobank, Triodos, PostFinance, Citi and others; some anonymised or edited by their authors) | 21 read (one, in Deutsche Marks, is refused as an unknown currency). 65 of their 79 statements foot, and each of the 14 that do not was traced to the file itself. Six gaps in the reader were found and fixed |
| Bank CSV exports | 31 files committed to public repositories (Chase, Bank of America, Capital One, Monzo, Wise, Revolut, a Sparkasse, ING Belgium: 803 lines) | 24 read with every row, 7 refused with their reasons. The US column names matched across files. Which files are genuine exports is not known |
| Bills | Five Oracle payables reports from a London borough's library-system plugin; a bills file laid out like QuickBooks's import (208 bills, its author's benchmark data, not an export); a purchase-bill file with lakh digit grouping (40 bills) | A credit memo is a negative amount; a number repeating across different amounts is refused, not guessed |
| Payments | 4,719 lines from five UK public bodies' "spend over £500" files (Manchester City Council, the Department for Education, Ryedale District Council) | Credits as negative amounts, a transaction number that repeats (refused, correctly), and one council's two files in two date formats |

**Not known:** no customer's own file has been read, and no ERP's own export. The QuickBooks and Xero column names come from their documented import layouts, not from a real export.
