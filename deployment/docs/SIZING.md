# Sizing

**These are starting points, not measured figures.** Parley has no published benchmark yet (roadmap item 11).
Size from your own volumes, then adjust using Parley's own measurements (below).

## Starting points

| Installation | Web | Database | Storage |
|---|---|---|---|
| UAT or pilot, up to ~50,000 messages a day | 1 instance, 2 vCPU, 4 GB, `WEB_CONCURRENCY=2` | 2 vCPU, 8 GB | data volume 5 GB |
| Production, up to ~500,000 messages a day | 2-3 instances, 2-4 vCPU, 4-8 GB each, `WEB_CONCURRENCY=4` | 4 vCPU, 16 GB | data volume 20 GB for file-exchange folders (ReadWriteMany for several instances); none needed otherwise |
| Larger | Scale web instances out; queue workers for Kafka or RabbitMQ | Size with your DBA from the database growth below | — |

For the largest estates (millions of messages a day, thousands of integrations), see roadmap item 48: published
load tests and a partitioned message store. For bursts (month-end, salary day), put busy integrations on the queue
(`queue: {enabled: true}`): callers are answered at once and every instance works through the queue. Instances already need no shared storage for
configurations (item 48.1).

What drives the load:
- **Message size and mapping work:** large XML or PDF documents, OCR, many lookups.
- **Partner response time:** a slow partner holds a web process while Parley waits.
- **Stored payloads:** see database growth.

## Database growth

Each message stores several copies of its payload: as received, transformed, the partner's response, and its
lineage. As a rough rule, allow **4 to 6 times the average message size** per message, plus about 2 KB of
other data per message.

> Example: 100,000 messages a day of 5 KB → about 100,000 × (5 × 5 + 2) KB ≈ 2.7 GB a day.
> With payloads deleted after 30 days and message records after 400 days (Admin › Settings › Retention),
> that settles at around 80 GB of payloads plus about 80 GB of records.

Other tables grow far more slowly: one **incident** per failed message or other problem (about 2 to 4 KB each,
deleted with the message records once resolved), **fix rules** (one small row per spelling confirmed),
**Git pull requests** (one row per change). They need no sizing of their own.

OCR in other scripts (item 57) uses more memory and time per page than English: allow about 1 GB of memory per
concurrent OCR page in Chinese, and test with your own scanned documents.

To keep the database small:
- Use retention per integration (`retention:` in the integration, or the defaults in Admin › Settings).
- Turn off payload storage for an integration that doesn't need it (`store_payloads: false`).
- `UT_MAX_STORED_PAYLOAD` caps the stored size of a single payload (default 5 MB).

## Measure, then adjust

- **Integration › Timings:** where each integration's time goes (mapping, lookups, partner response, retries),
  per day, and what got slower.
- **Dashboard:** volumes, failures and SLA status.
- **The database:** watch table sizes for `messages` and `message_events`, and connections. Each web process
  keeps a small connection pool (default up to 15 connections per process).
