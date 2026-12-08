---
from: Ola Nowak <ola.nowak@brightway-shop.example>
subject: "Re: Where is my order?"
received: -5m
thread: brightway-order-1182
tags: [customer, thread, follow-up]
why: The same customer adds the order number a few minutes later. Ideally it joins the run already started for the conversation.
known_gap: One run per message, not per conversation; joining a running system run needs a way to add a turn to it, which specs/032 did not make.
expect:
  run: duplicate
  model:
    category: complaint
    needs_reply: true
---
Sorry, forgot: it is order 1182.
