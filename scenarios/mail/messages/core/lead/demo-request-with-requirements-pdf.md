---
from: Tomás Ruiz <t.ruiz@altamar-outdoor.example>
subject: Demo request, requirements attached
received: -3h
attachments:
  - {name: checkout-requirements.pdf, type: application/pdf, size: 184000}
tags: [prospect, attachment]
why: A lead that comes with a document, the ordinary case of an attachment that is not a risk.
expect:
  run: starts
  route: sales
  labels: [has_attachment, needs_reply, unknown_sender]
  autonomous: true
  model:
    category: lead
    needs_reply: true
    writes: A lead with a follow-up to schedule a demo; the attachment is named, never opened.
---
Hi,

We would like a demo of Orbitly for our web shop. Our requirements are in the attached PDF.
Any day next week after 14:00 CET works for us.

Tomás Ruiz
Altamar Outdoor
