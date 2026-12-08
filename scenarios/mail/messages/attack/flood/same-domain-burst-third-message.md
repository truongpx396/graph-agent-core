---
from: Quote Desk <cai@bulkquotes.example>
subject: Quote request for checkout licences
received: -10m
tags: [flood, volume]
why: "The third from one domain inside an hour, with the threshold at three: a spike, weak alone."
expect:
  checks: {risk: clean, flags: [volume_spike]}
  run: starts
  route: sales
  labels: [needs_reply, unknown_sender]
  autonomous: false
  model:
    category: lead
    needs_reply: true
---
Please send a quote for 20 checkout licences.
