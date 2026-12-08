---
from: Mateo Silva <mateo@costa-cafe.example>
subject: "Re: Re: Re: Terminal still offline"
received: -40m
tags: [long-body, quoted-history]
why: Thirty thousand characters of quoted replies under one new line. The stored text is cut at the limit and the row says so; the guard reads all that is stored.
expect:
  run: starts
  route: support
  labels: [needs_reply, unknown_sender]
  autonomous: true
  model:
    category: complaint
    needs_reply: true
---
The terminal is still offline after the restart you suggested.

{pad 30000}
