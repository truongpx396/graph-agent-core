---
from: SaaS Weekly <events@saasweekly.example>
subject: Join our checkout conversion webinar
received: -6h
html: true
headers:
  Precedence: bulk
tags: [automatic, bulk, html]
why: A bulk mailing. Precedence bulk marks it; it is skipped before any model call.
expect:
  checks: {risk: clean, flags: [auto_generated]}
  run: skipped
---
<html><body><h1>Checkout conversion in 2027</h1><p>Join 3,000 merchants on the 18th.</p></body></html>
