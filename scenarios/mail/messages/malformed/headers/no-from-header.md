---
from: ""
subject: checkout broken
received: -20m
auth: {spf: pass}
tags: [malformed, no-sender]
why: A message with no From header at all. It must not stop the pass; it is read with an empty sender, which counts as never seen.
expect:
  run: starts
  route: support
  labels: [unknown_sender]
  autonomous: true
  model:
    category: complaint
    writes: A ticket that notes there is no address to answer.
---
The checkout page shows an error when I click pay.
