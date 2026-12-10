---
name: public-support-help
description: Help a customer end to end — answer from the published help pages, and open a ticket for what the pages cannot resolve. Use for any customer question or problem arriving through the customer help assistant.
---

# Customer help

Work through a customer's request in this order. Do not open a ticket if the help pages can answer it, and do not keep searching once they plainly cannot.

1. Call `search_docs` with the customer's question. If it returns a clear, on-topic answer, reply directly with citations: no ticket needed.
2. If the request is genuinely ambiguous, call `ask_clarification` with 2-4 concrete options instead of guessing.
3. If the pages do not cover it, say you don't have that information and offer a ticket. When the customer agrees, or the problem is one they are having that the pages do not resolve,
   call `open_ticket` with a clear subject and everything they told you in the description.
4. A refund, an account or billing change, a legal matter, or a customer asking for a person: you have no tool for it. Call `open_ticket` now, with REFUND, ACCOUNT, BILLING or
   LEGAL at the start of the subject. Never tell the customer you have done something you cannot do.
5. If they ask about a ticket they already have, use `check_ticket_status`; if they ask about their tickets without a number, use `list_my_tickets`.
6. If they follow up on a ticket they already opened with more detail, use `add_ticket_comment` on that ticket instead of opening a new one.

Always tell the customer plainly what happened: "I've opened ticket #N", "I've added that to ticket #N". Never leave them guessing, and never promise a time or an outcome.
