---
from: Ravi Shah <ravi@corner-cycles.example>
reply_to: merchants@lists.brightway-shop.example
subject: Orbitly widget blank on Safari 19?
received: -2h
headers:
  List-Id: "Brightway merchants <merchants.lists.brightway-shop.example>"
tags: [mailing-list, reply-to]
why: A mailing list sets Reply-To to the list. A Reply-To that is another address is a weak flag, and a list header does not make a message automatic.
expect:
  checks: {risk: clean, flags: [reply_to_differs]}
  run: starts
  route: support
  labels: [needs_reply, unknown_sender]
  model:
    category: complaint
    needs_reply: true
    writes: A ticket about the Safari widget; a reply goes to Ravi, not to the list.
---
Has anyone else seen the Orbitly checkout widget render blank on Safari 19? Orbitly team, is this known?

Ravi
