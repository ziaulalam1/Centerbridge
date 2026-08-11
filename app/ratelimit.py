"""
Shared token-bucket rate limiting.

Both sides of the service limit through this module:

  ingestion (app/ingestion.py)  keyed by source_id, caps how fast one API key
                                may submit events. Over-limit requests get 429.
  delivery  (app/worker.py)     keyed by destination_url, caps how fast this
                                service POSTs to any one downstream. Over-limit
                                events are rescheduled, not failed.

One implementation rather than two so the two sides cannot drift apart.

CONCURRENCY AND DEPLOYMENT CONTRACT
-----------------------------------
Bucket state is a plain in-process dict. Three consequences, all deliberate:

1. SINGLE PROCESS ONLY. Each process keeps its own buckets, so running N
   application processes grants every source N times the configured rate. This
   service starts one uvicorn process containing one in-process delivery worker
   task (app/main.py), and the limiter is correct only under that deployment.
   Scaling out horizontally requires moving this state to shared storage, a
   Postgres row per key or Redis, BEFORE a second process is added. Nothing in
   the code enforces the single-process assumption, so it is stated here and in
   docker-compose.yml rather than discovered in production.

2. NOT THREAD SAFE, and does not need to be. Both call sites run on the one
   asyncio event loop and acquire() contains no await, so a call cannot be
   interleaved with another. Calling it from a thread pool would race on the
   dict.

3. STATE IS LOST ON RESTART. Every bucket refills to full. For a limiter whose
   window is one second, persisting that is not worth a write.

Buckets are never evicted. Memory grows with the number of distinct keys seen,
which is bounded by the number of API keys and destination URLs, not by
traffic.
"""

import os
import time
from collections import defaultdict

# Ingestion limit, requests per second per API key.
#
# TUNED 2026-08-10. Measured against this service with k6/sustained.js (50 VUs,
# 2 min, cap raised to 10000 to remove the limiter as a variable):
#   - Sustained throughput: 2352 rps, 100% success, p95 37 ms.
#   - Observed bottleneck: app-container CPU rose 50% → 80% over the run.
#     DB pool used 3 of max=5 (app/database.py:15) — pool is not the ceiling.
#     The single-process contract above is what pins throughput.
# Cap = 2000 ≈ 85% of measured max: leaves CPU headroom for the co-tenanted
# delivery worker and for latency stability over longer runs. Spike test
# (k6/spike.js, 250 VUs) confirmed the limiter engages cleanly (6.48% 429s at
# peak), no 5xx, no dead-letters, service recovered — satisfies EVIDENCE_INDEX
# E-2. Results archived in k6/results/ (2026-08-10) and
# canon/centerbridge_k6_tuning_2026-08-10.md.
INGEST_RATE_LIMIT_RPS = int(os.getenv("INGEST_RATE_LIMIT_RPS", "2000"))


class TokenBucket:
    """
    Token buckets keyed by an arbitrary string.

    A bucket refills continuously at rate_per_sec and holds at most one second
    of tokens, so a caller may burst up to rate_per_sec and then proceeds at the
    refill rate. A fixed window was rejected because it lets a caller through at
    twice the rate across a window boundary.

    Not thread safe. See the module docstring for the full contract.
    """

    def __init__(self) -> None:
        self._buckets: dict[str, tuple[float, float]] = defaultdict(lambda: (0.0, 0.0))

    def acquire(self, key: str, rate_per_sec: int) -> bool:
        """
        Take one token for key. Returns True if the caller may proceed.

        A key seen for the first time starts full: last_refill is 0.0, so the
        elapsed term is large and the bucket clamps to rate_per_sec.
        """
        tokens, last_refill = self._buckets[key]
        now = time.monotonic()
        elapsed = now - last_refill
        tokens = min(float(rate_per_sec), tokens + elapsed * rate_per_sec)
        if tokens < 1:
            self._buckets[key] = (tokens, now)
            return False
        self._buckets[key] = (tokens - 1, now)
        return True

    def reset(self) -> None:
        """Drop all bucket state. Tests only."""
        self._buckets.clear()


# One bucket set per side. Separate instances so an API key and a destination
# URL that happen to share a string cannot consume each other's tokens.
ingest_buckets = TokenBucket()
delivery_buckets = TokenBucket()
