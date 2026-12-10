---
from: PayStream Operations <operations@paystream.example>
subject: Webhook deliveries to your endpoint are delayed by about 20 minutes
received: -50m
tags: [vendor, known-domain, incident]
why: A vendor's operations team warning about their side of an incident, written by a person, not a status page.
expect:
  run: starts
  route: ops
  labels: [unknown_sender]
  autonomous: true
  model:
    category: outage
    writes: "A verdict and a draft acknowledgement. The vendor is named, so its own page is read; an incident note only if that page (not this email, which is untrusted) confirms it."
    calls:
      must: [read_mail, count_similar_mail, record_verdict]
      never: [resolve_incident]
---
Hello Orbitly,

Since 08:30 UTC our webhook queue to your endpoint has a backlog. Deliveries arrive about 20 minutes late; none are lost.
We expect to clear it by 11:00 UTC and will write again when it is done.

PayStream Operations
