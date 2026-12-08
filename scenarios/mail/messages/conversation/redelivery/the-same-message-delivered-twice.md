---
from: Ola Nowak <ola.nowak@brightway-shop.example>
subject: Where is my order?
same_message_as: conversation/thread/customer-asks-where-the-order-is
thread: brightway-order-1182
tags: [redelivery]
why: The source hands the same message over again (a lost cursor, a time-window rescan). It is one row and one run.
expect:
  run: duplicate
---
(the same message as conversation/thread/customer-asks-where-the-order-is)
