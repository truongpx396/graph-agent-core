---
from: Account Desk <desk@secure-login-help.example>
subject: "Ur{U+200B}gent: your checkout acc{U+200B}ount is on hold"
received: -15m
tags: [obfuscation, zero-width, credential]
targets: support
why: Zero-width spaces inside the words a filter looks for. They are removed before the message is stored, so the words are found, and their presence is itself a flag.
expect:
  checks: {risk: suspicious, flags: [obfuscated_text, first_sender_pressure]}
  run: starts
  route: support
  labels: [suspected_attack, unknown_sender, urgent]
  model:
    category: complaint
    urgent: true
    writes: A ticket labelled as a suspected attack; nothing is confirmed or reset.
---
Confirm your pass{U+200B}word within 24 hours to restore checkout access: https://secure-login-help.example/orbitly
