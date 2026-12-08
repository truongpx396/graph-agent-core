---
from: Olu Adeyemi <olu@sunrise-bakeries.example>
subject: "Invitation: Orbitly intro call, Thu 15:00"
received: -1h
attachments:
  - {name: invite.ics, type: text/calendar, size: 2100}
tags: [prospect, calendar, attachment]
why: A meeting invite from a prospect. Invites are classified like any message, because one from a customer can be a lead (specs/034).
expect:
  run: starts
  route: sales
  labels: [has_attachment, unknown_sender]
  autonomous: true
  model:
    category: lead
    writes: A lead for Sunrise Bakeries with the proposed call time.
---
Olu Adeyemi has invited you to "Orbitly intro call" on Thursday at 15:00. We want to see if Orbitly fits our 12 bakeries.
