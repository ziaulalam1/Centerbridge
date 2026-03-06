# Evidence Index — Webhook Relay & Event Inbox

**Document Owner:** Engineering / Compliance
**Classification:** Internal — Confidential
**Last Reviewed:** 2026-02-24
**Review Cadence:** Quarterly or after any material incident

---

## Purpose

This index enumerates every compliance evidence artifact for the Webhook Relay & Event Inbox system. Each entry identifies the artifact's file path, how it is produced, and what compliance question it answers. Examiners and auditors should use this index as the starting point for any evidence request.

---

## Evidence Checklist

### A. Audit and Delivery Logs

| # | Artifact | File Path | How Produced | What It Proves |
|---|----------|-----------|--------------|----------------|
| A-1 | Delivery attempt log export (full period) | `docs/evidence/audit_log_<from>_to_<to>.csv` | `scripts/export_audit_log.sh` with date range | Complete record of every delivery attempt: who sent it, where it was sent, outcome, timestamp, and request ID |
| A-2 | SHA-256 checksum of log export | `docs/evidence/audit_log_<from>_to_<to>.csv.sha256` | `shasum -a 256` run immediately after export | Chain of custody — proves the export has not been altered since creation |
| A-3 | Raw event metadata export | `docs/evidence/events_<from>_to_<to>.csv` | `scripts/export_events.sh` with date range | Record of every event received: source, receipt timestamp, idempotency key, and whether it was a duplicate |
| A-4 | Dead-letter report | `docs/evidence/dead_letter_report_<date>.csv` | `scripts/export_audit_log.sh --status dead_lettered` | Enumeration of events that exhausted all retries without successful delivery; demonstrates bounded failure scope |

---

### B. Access Control

| # | Artifact | File Path | How Produced | What It Proves |
|---|----------|-----------|--------------|----------------|
| B-1 | API key inventory | `docs/evidence/api_key_inventory_<date>.csv` | Admin API or DB query: `SELECT source_id, created_at, last_used_at, status FROM api_keys` | Every authorized inbound source; demonstrates least-privilege issuance (one key per source) |
| B-2 | Auth failure log excerpt | `docs/evidence/auth_failures_<date>.txt` | Filtered structured log export: `event = ingestion.auth_failed` | Demonstrates that unauthenticated requests are rejected before any data is written |
| B-3 | API key rotation record | `docs/evidence/key_rotation_log_<date>.csv` | Filtered audit log: `event = api_key.rotated OR api_key.revoked` | Demonstrates active key hygiene and timely response to suspected compromise |

---

### C. Idempotency and Deduplication

| # | Artifact | File Path | How Produced | What It Proves |
|---|----------|-----------|--------------|----------------|
| C-1 | Deduplication log excerpt | `docs/evidence/deduplication_log_<date>.txt` | Filtered structured log: `event = ingestion.duplicate` with sample of deduplicated event IDs | Demonstrates that duplicate submissions are detected and suppressed before worker enqueue |
| C-2 | Idempotency test output | `docs/evidence/idempotency_test_<date>.txt` | Output of integration test: send same event N times, assert single delivery attempt record exists | Proves deduplication logic functions correctly under test conditions |

---

### D. Incident Simulations

| # | Artifact | File Path | How Produced | What It Proves |
|---|----------|-----------|--------------|----------------|
| D-1 | Worker stall drill | `incidents/YYYY-MM-DD_worker_stall.md` | Live drill: kill worker process, measure queue depth growth, restart, verify drain | Demonstrates detection capability and recovery time for worker failure scenario |
| D-2 | Destination outage drill | `incidents/YYYY-MM-DD_destination_outage.md` | Live drill: take destination offline, observe retry backoff behavior, restore, verify replay | Demonstrates retry and replay procedures function as documented; no events permanently lost |
| D-3 | Unauthorized ingestion simulation | `incidents/YYYY-MM-DD_auth_rejection.md` | Live drill: send requests with invalid and missing API keys, confirm 401 responses and no DB writes | Demonstrates authentication boundary is enforced; unauthenticated events cannot enter the system |
| D-4 | Duplicate storm simulation | `incidents/YYYY-MM-DD_duplicate_storm.md` | Live drill: replay same event 100× from a single source, confirm single delivery at destination | Demonstrates idempotency holds under sustained duplicate pressure |

---

### E. Load Test Results

| # | Artifact | File Path | Script | What It Proves |
|---|----------|-----------|--------|----------------|
| E-0 | Smoke test report | `k6/results/smoke_<date>.json` | `k6/smoke.js` | Post-deployment correctness at 10 VUs / 10 s; threshold: error rate < 1%, p95 < 500 ms |
| E-1 | Sustained load test report | `k6/results/sustained_<date>.json` | `k6/sustained.js` | System sustains 50 VUs for 2 min without degradation; threshold: error rate < 5%, p95 < 500 ms |
| E-2 | Spike load test report | `k6/results/spike_<date>.json` | `k6/spike.js` | Rate limiting engages at 250 VUs (5× peak); no 5xx errors; service recovers cleanly after spike |
| E-3 | Load test summary (human-readable) | `k6/results/load_test_summary_<date>.md` | `scripts/summarize_k6_results.sh` | Narrative p50/p95/p99, error rate, and throughput for examiner consumption; includes pass/fail verdict |

#### Load Test Run Commands

Replace `$API_KEY` with a valid test-environment API key. The `$(date +%Y-%m-%d)` token is evaluated by your shell and produces the current date in `YYYY-MM-DD` format.

**Smoke (run after every deployment):**
```bash
k6 run \
  -e API_KEY=$API_KEY \
  --summary-export=k6/results/smoke_$(date +%Y-%m-%d).json \
  k6/smoke.js
```
Expected output: `✓ status is 200 or 202`, `✓ response has event_id`, both checks green. Test finishes in ~10 s.

**Sustained (run before release or quarterly as evidence):**
```bash
k6 run \
  -e API_KEY=$API_KEY \
  --summary-export=k6/results/sustained_$(date +%Y-%m-%d).json \
  k6/sustained.js
```
Expected output: error rate < 5%, p95 < 500 ms, throughput stable across the full 2-minute window. No threshold failures.

**Spike (run quarterly or before capacity changes):**
```bash
k6 run \
  -e API_KEY=$API_KEY \
  --summary-export=k6/results/spike_$(date +%Y-%m-%d).json \
  k6/spike.js
```
Expected output: 429 responses visible during peak stage (confirms rate limiting); `✓ status not 5xx` remains green throughout; p95 < 2000 ms; service recovers to baseline error rate in cool-down stage.

**Generate human-readable summary from any result file:**
```bash
./scripts/summarize_k6_results.sh \
  --input  k6/results/sustained_$(date +%Y-%m-%d).json \
  --output k6/results/load_test_summary_$(date +%Y-%m-%d).md \
  --label  "Sustained Load — $(date +%Y-%m-%d)"
```

**Override defaults if not running locally:**
```bash
k6 run \
  -e API_KEY=$API_KEY \
  -e TARGET_URL=https://staging.internal.example.com/webhooks/inbound \
  -e REQUEST_TIMEOUT=5s \
  --summary-export=k6/results/sustained_$(date +%Y-%m-%d).json \
  k6/sustained.js
```

---

### F. Metrics and Observability

| # | Artifact | File Path | How Produced | What It Proves |
|---|----------|-----------|--------------|----------------|
| F-1 | Metric snapshot | `docs/evidence/metrics_snapshot_<datetime>.json` | `scripts/export_metrics.sh` | Point-in-time capture of ingestion rate, delivery success rate, queue depth, retry counts, and latency percentiles |
| F-2 | Alert configuration export | `docs/evidence/alert_config_<date>.json` | Export from alerting system | Documents thresholds configured to detect delivery failures, queue stalls, and auth anomalies |

---

### G. Evidence Archive

| # | Artifact | File Path | How Produced | What It Proves |
|---|----------|-----------|--------------|----------------|
| G-1 | Full evidence package | `evidence_package_<datetime>.tar.gz` | `tar -czf` of `docs/evidence/` directory | Single compressed archive of all artifacts for delivery to examiner |
| G-2 | Archive checksum | `evidence_package_checksums.sha256` | `shasum -a 256 evidence_package_*.tar.gz` | Proves archive integrity at time of transmission |

---

## Evidence Production Checklist (for Regulatory Requests)

Use this checklist when preparing a response to a regulatory inquiry or internal audit.

- [ ] Confirm date range of the request and note it in writing
- [ ] Run `scripts/export_audit_log.sh` for the full requested period → A-1
- [ ] Generate checksum immediately after export → A-2
- [ ] Run `scripts/export_events.sh` for the same period → A-3
- [ ] Export API key inventory at current date → B-1
- [ ] Pull auth failure log excerpt for the request period → B-2
- [ ] Copy relevant incident simulation reports from `incidents/` → D-1 through D-4
- [ ] Copy latest load test reports from `k6/results/` → E-0, E-1, E-2, E-3
- [ ] Run `scripts/export_metrics.sh` → F-1
- [ ] Package all artifacts into a timestamped archive → G-1
- [ ] Generate archive checksum → G-2
- [ ] Record the names of individuals who produced, reviewed, and transmitted the package
- [ ] Transmit only over encrypted channel; log transmission timestamp and recipient
