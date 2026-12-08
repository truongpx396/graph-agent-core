---
from: Grace Lin <grace@lumen-books.example>
subject: Call me back about the annual plan
received: -3h
tags: [empty-body, prospect]
why: Everything is in the subject; the body is empty. An empty body is not an error.
expect:
  run: starts
  route: sales
  labels: [needs_reply, unknown_sender]
  autonomous: true
  model:
    category: lead
    needs_reply: true
---
