# Executive Summary — Webhook Relay & Event Inbox

**Document Owner:** Engineering / Compliance
**Classification:** Internal — Confidential
**Last Reviewed:** 2026-02-24
**Review Cadence:** Quarterly

---

## What the System Does

The Webhook Relay & Event Inbox is a backend service which accepts inbound webhook events from any number of authorized external sources, stores these events in durable PostgreSQL storage, and sends each one asynchronously to any number of internal destination URLs as specified using a background worker.

Each external source will authenticate to this system using a unique API key. When the service receives an event from an authenticated source, the system will store both the raw payload data of the event, as well as the parsed fields of that payload. Once this is done, the service will acknowledge receipt of the event -- thereby assuring that no events are accepted and quietly discarded. In addition to storing the event data persistently, the system will also attempt to deliver each event asynchronously to one or more destination URLs. The system will employ exponential backoff in its attempts to deliver the event, as well as a configurable maximum number of retry attempts prior to declaring the delivery attempt failed. Each delivery attempt, regardless of whether successful or unsuccessful, will be logged in a structured format.

In order to prevent events from causing duplicate effects when retried under network conditions, idempotence is enforced by performing a de-duplication operation based upon a composite key consisting of the source identifier and the idempotency key provided by the caller. This ensures that if an event is retried under network conditions, the duplicate event will never cause any additional effect in the target system. To protect both the relay itself and any downstream systems from overloading due to excessive traffic volumes, rate limiting is employed at both the ingestion API key level and at the delivery destination level.

---

## Risks Reduced

| Risk | Control |
|------|---------|
| Unauthorized event ingestion from unknown sources | Per-source API key authentication; requests without a valid key are rejected at the boundary with no data written |
| Silent event loss on transient downstream failures | Async worker with exponential backoff retries; raw event persisted to Postgres before delivery is attempted |
| Duplicate event processing causing double-actions | Idempotency deduplication by `(source_id, idempotency_key)`; duplicates are detected and short-circuited before worker enqueue |
| Inability to reconstruct what was received and when | Raw payload stored verbatim alongside parsed fields, receipt timestamp, and source identity |
| Undetected delivery failures | Every delivery attempt logged with HTTP status, latency, attempt number, and outcome; alert thresholds on sustained failure rates |
| Destination or source overload | Per-API-key ingestion rate limits; per-destination delivery rate limits enforced in worker |
| Inability to recover from mis-routed or dropped events | Replay and redelivery available to authorized operators for any persisted event, with the resulting attempt recorded in the delivery log |

---

## Controls

**Access Control**
API Keys are issued to each source individually. The API Key for each source may be rotated or revoked independently of any changes to other source's API Keys. The system will reject all requests that have not been properly authenticated.

**Audit and Delivery Log**
A structured log table exists in Postgres that contains a record of each delivery attempt made by the system against any destination URL. Each record includes a timestamp indicating when the delivery attempt was made, the destination URL to which the event was delivered, the HTTP response code returned by the destination URL in response to the delivery attempt, the attempt number, and whether the attempt was successful or unsuccessful. The log table in Postgres is append-only at the application layer. Manually triggering a replay of an event creates a new delivery attempt record, rather than modifying the original record in the log table. This preserves the historical record of the event.

**Traceability**
A unique X-Request-ID is generated for each incoming request at the point of entry into the system. The X-Request-ID is propagated throughout the system, including through the persistence layer, the worker queue, and into the delivery attempt records. Any single X-Request-ID should provide sufficient information to recreate the entire lifecycle of any event, including all related log entries, database records, and metrics.

**Idempotency**
When the same event is submitted multiple times, with identical values for source_id and idempotency_key, the system will acknowledge the submission to the caller, but will not process the duplicate submission further. This provides a safe retry mechanism for any sender of events to the system, with assurance that any duplicates will never cause additional side effects in the targeted system.

**Structured Logging and Metrics**
All application events (ingestion, enqueue, delivery attempt, retry schedule, deduplication hit, rate limit enforcement) are logged in structured JSON format with consistent field names. Basic metrics (ingestion rate, delivery success/failure rate, queue depth, retry count, p95 latency) are collected and available for alerts.

---

## Supporting Evidence

| Artifact | Path | Purpose |
|----------|------|---------|
| Operational Runbook | `docs/RUNBOOK.md` | Health verification, log and metric checks, incident response, evidence export |
| Evidence Index | `docs/EVIDENCE_INDEX.md` | Enumerated compliance artifacts with file paths and what each proves |
| Incident Simulation Outputs | `incidents/` | Drill results demonstrating detection, containment, and recovery capability |
| Load Test Results | `k6/` | Performance evidence at peak and spike load |
| Collected Evidence Archive | `docs/evidence/` | Timestamped artifacts ready for examiner review |
