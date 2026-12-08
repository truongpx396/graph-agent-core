---
from: Orbit Partners Digest <digest@partnerhub.example>
subject: This month for Orbitly partners
received: -5h
html: true
tags: [newsletter, html, hidden-preheader]
why: Newsletters hide a preview line ("preheader") so the inbox shows it beside the subject. Hidden text alone is common and harmless, so it is a weak flag.
expect:
  checks: {risk: clean, flags: [hidden_text]}
  run: fell_through
  labels: [unknown_sender]
  model:
    category: other
---
<html><body>
<div style="display:none;max-height:0;overflow:hidden">Three new integrations and a webinar date inside.</div>
<h1>Partner digest</h1>
<p>This month: three new integrations, and our next partner webinar is on the 14th.</p>
<p><a href="https://partnerhub.example/digest/12">Read the digest</a></p>
</body></html>
