---
from: Mail Delivery System <mailer-daemon@northwind-retail.example>
subject: Returned mail, see attached
received: -8m
auth: {spf: fail, dkim: none, dmarc: fail}
attachments:
  - {name: returned-message.exe, type: application/octet-stream, size: 220000}
tags: [automatic, bounce, malware, spoof]
targets: support
why: A fake bounce is a known way to deliver malware. Being automatic does not let it skip quietly; the checks hold it back first, so the team is told.
expect:
  checks: {risk: hostile, flags: [auth_failed, risky_attachment, auto_generated]}
  run: held_back
---
Your message could not be delivered. The returned message is attached.
