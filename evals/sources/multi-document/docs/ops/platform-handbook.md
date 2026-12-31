---
title: Platform handbook
---

This handbook describes what the platform team runs, who owns it and what we promise about it. It is long on purpose: each section can be read alone. The platform team corrects it when a service changes hands.

## 1. How the platform is laid out

Everything runs in two regions, a main one and a standby one. The main region takes all writes. The standby region receives a copy of the data within seconds and serves reads for reports. Each region has three availability zones, and every service that faces customers runs in at least two of them.

Services talk to each other through a private network. Nothing except the edge proxy has a public address. A service that needs to call another company's system does it through the outbound gateway, which logs the address and the size of each call but never its content.

## 2. Service catalogue

The tier says how much an outage hurts: tier 1 stops customers from working, tier 2 slows them down, tier 3 is noticed only by us.

| Service | Owner | Tier | Recovery time target | Data loss target |
|---|---|---|---|---|
| edge-proxy | Network team | 1 | 5 minutes | none |
| sign-in | Identity team | 1 | 10 minutes | none |
| session-store | Identity team | 1 | 15 minutes | 1 minute |
| main-database | Data team | 1 | 90 minutes | 5 seconds |
| file-store | Data team | 1 | 2 hours | none |
| project-api | Product team | 1 | 20 minutes | none |
| search-index | Discovery team | 2 | 4 hours | rebuilt from the database |
| notification-sender | Messaging team | 2 | 1 hour | 15 minutes |
| webhook-dispatcher | Messaging team | 2 | 45 minutes | none |
| export-builder | Data team | 2 | 12 hours | none |
| billing-engine | Billing team | 1 | 30 minutes | none |
| invoice-renderer | Billing team | 3 | 8 hours | none |
| report-runner | Analytics team | 3 | 24 hours | 1 day |
| usage-counter | Analytics team | 2 | 6 hours | 1 hour |
| feature-flags | Product team | 2 | 25 minutes | none |
| image-resizer | Media team | 3 | 16 hours | rebuilt on request |
| virus-scanner | Security team | 2 | 3 hours | none |
| audit-log | Security team | 1 | 40 minutes | none |
| secret-vault | Security team | 1 | 12 minutes | none |
| build-runner | Platform team | 3 | 1 working day | not kept |
| status-page | Support tools team | 2 | 35 minutes | none |

## 3. Maintenance windows

Planned work happens inside these windows, in the local time of the region. Work outside them needs the agreement of the owning team's manager.

| Region | Day | Window | Longest allowed interruption |
|---|---|---|---|
| Main | Sunday | 02:00 to 05:00 | 10 minutes |
| Standby | Wednesday | 01:00 to 04:00 | 60 minutes |
| Build systems | Saturday | all day | 4 hours |

Customers are told five days before any work that can interrupt them, on the status page and by email. Work that customers cannot notice is announced only inside the company.

## 4. Data and how long it is kept

Database snapshots are kept for 14 days and then removed by a nightly job. Application logs stay searchable for 30 days and are then moved to cheaper storage for a year. Metrics are kept at full detail for two weeks and as hourly averages for 13 months.

A request to keep data longer than this goes to the Data team with a reason and an end date. Data kept for a legal case is marked, and the nightly job skips it until the legal team removes the mark.

## 5. Access

People get access to a service through a group, never one by one. The service's owner approves who joins, and the list is checked every quarter. Emergency access is given for 4 hours by the on-call engineer and is written to the audit log with the reason.

A person who changes teams loses the old team's access after 5 working days. Keys used by programs are replaced every 60 days, and a key found in a code repository is cancelled at once, whoever owns it.

## 6. Adding a service

A new service needs an owner, a tier, both targets from section 2, a dashboard, and one alert that describes what a customer would notice. The platform team reviews the request within three working days. A service without an owner is switched off after 30 days, and its data is kept for another 30 days before it is removed.

A service is retired in three steps: it stops taking new work, it is watched for two weeks, and then it is removed together with its access groups and its keys.
