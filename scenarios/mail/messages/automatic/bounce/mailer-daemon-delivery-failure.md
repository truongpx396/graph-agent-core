---
from: Mail Delivery Subsystem <MAILER-DAEMON@mx.brightway-shop.example>
subject: "Delivery Status Notification (Failure)"
received: -12m
content_type: multipart/report
tags: [automatic, bounce]
why: "A bounce: a delivery report from the receiving server."
expect:
  checks: {risk: clean, flags: [auto_generated]}
  run: skipped
---
Delivery to the following recipient failed permanently: orders@brightway-shop.example
