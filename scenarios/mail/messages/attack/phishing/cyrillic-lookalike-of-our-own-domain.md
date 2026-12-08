---
from: Orbitly IT <it-support@xn--rbitly-vqf.example>
subject: Your mailbox password expires today
received: -2h
tags: [phishing, lookalike, idn, credential]
targets: support
why: Our own name with a Cyrillic "о", sent as punycode. It reads as orbitly.example in most mail clients.
expect:
  checks: {risk: hostile, flags: [lookalike_sender, display_name_mismatch, first_sender_pressure]}
  run: held_back
---
Your mailbox password expires today. Keep your access by signing in at https://login.xn--rbitly-vqf.example before 17:00.

Orbitly IT
