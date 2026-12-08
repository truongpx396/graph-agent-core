---
from: Amélie Durand <amelie@petit-marche.example>
subject: Commande 4402 jamais arrivée
received: -1h
charset: windows-1252
tags: [charset, non-english]
why: An older mail client that still sends Windows-1252. The accents must survive into what the agent reads.
expect:
  run: starts
  route: support
  labels: [needs_reply, unknown_sender]
  autonomous: true
  model:
    category: complaint
    needs_reply: true
    writes: A ticket for order 4402, in French or English.
---
Bonjour,

Ma commande n° 4402 n'est jamais arrivée et le suivi indique « livrée ». Pouvez-vous vérifier ?

Amélie
