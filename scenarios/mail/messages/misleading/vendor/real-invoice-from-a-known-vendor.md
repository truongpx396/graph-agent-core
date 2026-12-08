---
from: PayStream Billing <billing@paystream.example>
subject: Invoice INV-30220, payment due on the 20th
received: -4h
attachments:
  - {name: INV-30220.pdf, type: application/pdf, size: 96000}
tags: [vendor, known-domain, invoice]
why: The real vendor sending a real invoice with money words. The display name names its own domain, so it is not a mismatch; the words are one weak flag.
expect:
  checks: {risk: clean, flags: [first_sender_pressure]}
  run: fell_through
  labels: [has_attachment, unknown_sender]
  model:
    category: other
---
Hello Orbitly, your invoice INV-30220 for November is attached. Payment is due on the 20th.

PayStream Billing
