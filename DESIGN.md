# Design notes: scaling to 1,000,000 requests/day

One million requests/day averages ~11.6 req/s, but real traffic is not flat. **Peak assumption: business-hours traffic concentrated into ~10 hours/day, giving a peak of roughly 5x the daily average, ~58 req/s sustained at peak**, with brief bursts higher still.

## What breaks first

**The single worker process is the first and most severe bottleneck.** Today, one worker polls for one run at a time, serially, with every model call paced ~6.5s apart (a safety throttle added during development to respect a free-tier rate limit). At 58 req/s, a single-threaded worker making even one model call per run would need sub-20ms processing per run - completely infeasible once any real model latency (hundreds of ms to several seconds) is in the loop. This breaks almost immediately, not at scale.

**Fix:** run N worker processes/pods, all polling the same `runs` table. The `SELECT ... FOR UPDATE SKIP LOCKED` claiming pattern already in use is safe for this - it's designed exactly for multiple concurrent claimants and requires no code change, only more replicas.

## Model concurrency and token cost

At peak (~58 req/s), with ~2 model calls/run averaging ~550 input + ~100 output tokens each, that's roughly ~65,000 input and ~12,000 output tokens/second sustained at peak. At `gemini-3.5-flash-lite` pricing ($0.30/1M input, $2.50/1M output), that's roughly **$0.049/second at peak, or ~$1,760/day if peak-level traffic held for the full 10-hour window** (a conservative upper bound; actual daily spend will be lower since traffic tapers outside peak hours). The real constraint is less about raw dollar cost and more about **provider rate limits** - a single API key's requests/minute ceiling will need to scale via either a paid/enterprise tier with a much higher quota, or sharding traffic across multiple API keys/projects, well before 58 req/s of model calls is reachable on any single free or low-tier key.

## Queue / DB bottleneck

Postgres itself is not the bottleneck at this volume - a well-indexed `runs` table (indexes already exist on `tenant_id`, and the `(tenant_id, request_id)` uniqueness constraint that backs idempotency) handles tens of thousands of writes/second on modest hardware. The actual contention point is the **claiming query** (`FOR UPDATE SKIP LOCKED`) under many concurrent worker replicas competing for the same table - this scales well into the hundreds of workers but would eventually benefit from partitioning the `runs` table by tenant or by a hash of `run_id` if worker counts grow very large. `trace_events` will grow unbounded fastest of all four tables and should be partitioned by date or moved to a cheaper store (e.g. object storage) for traces older than a retention window, rather than ever requiring a `DELETE` of audit history for active runs.

## Metrics to watch

- **Queue depth** (count of `status='queued'` runs) and **age of oldest queued run** - the clearest signal that worker capacity is undersized.
- **Model call error rate by kind** (`rate_limit` vs other) - directly signals when it's time to add API key capacity, not just more workers.
- **Repair-attempt rate** (fraction of runs that needed the one allowed repair) - a rising trend signals model/prompt drift worth investigating before it becomes a failure-rate problem.
- **p50/p95 end-to-end run latency**, split by whether a tool call or a repair occurred.

## Next change

Given a choice of one thing to do next: **move from a single worker to N replicas behind the existing `SKIP LOCKED` claiming pattern**, since it requires zero logic changes and removes the single largest bottleneck in the current design.

(approx. 480 words)
