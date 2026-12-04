# Phase 8 verification benchmarks

Run these measurements only against the disposable, loopback browser fixture stack. The HTTPX driver uses a real authenticated session, requests the dashboard, paginated records and run status, and submits jobs and workflows against the controlled catalog. It limits both concurrency and total requests. The benchmark reports each HTTP status failure separately and includes a same-job overlap check.

```powershell
python tests/benchmarks/phase8.py --fixture-port 8838 --web-port 3038
python tests/benchmarks/phase7.py
python -m crawlmind.ai.evaluation --dataset tests/fixtures/phase4/catalog.json
python -m crawlmind.recovery.evaluation --dataset tests/fixtures/phase5/development.json
python -m crawlmind.recovery.evaluation --dataset tests/fixtures/phase5/held_out.json
```

## Recorded fixture results

Measurements were collected on December 3, 2026 on a Windows 11 i5-12450H host with 12 logical CPUs, about 16 GiB RAM and Docker Desktop WSL2. The driver used Python 3.12 and HTTPX 0.28.1. The fixture application used PostgreSQL 17.7 with pgvector, Valkey 9.2.0 and a one-concurrency Celery fixture worker. The ordinary fixture workload ran without AI. Percentiles are nearest-rank over 30 observations per level. The three timed submission samples are descriptive and too small for a useful tail estimate.

| Concurrent authenticated readers | Requests/s | Median (ms) | P95 (ms) | P99 (ms) | Errors |
|---:|---:|---:|---:|---:|---:|
| 1 | 57.29 | 16.78 | 25.07 | 26.66 | 0/30 |
| 2 | 87.78 | 21.73 | 31.26 | 33.72 | 0/30 |
| 4 | 69.98 | 52.21 | 91.07 | 95.60 | 0/30 |

The median job submission was 38.50 ms in the first sample. Median workflow submission was 28.58 ms, job queue wait was 26.91 ms, job execution was 108.34 ms and a three-node workflow ran in 1,005.54 ms. The first sample's repeated attempts to start the same active job returned three errors out of four. The backend enforces one active run per job. This short workload does not establish saturation or isolate its limiting resource.

A fresh run on revision `20261203_07` measured 34.05, 46.03 and 78.28 requests/s at 1, 2 and 4 concurrent readers. P95 was 47.67, 63.37 and 76.43 ms, respectively. All 90 reads succeeded. Job and workflow admission medians were 58.63 and 44.25 ms, and observed median queue wait was 33.74 ms. Four independent fixture jobs completed with no errors under two concurrent submitters. The single-job contention control produced three HTTP 409 responses out of four.

A separate `docker stats` interval during the final Chromium run observed 162.5 MiB and 10.25% CPU for the fixture API, which hosts the test Celery worker. The web container used 153.4 MiB and 23.41% CPU. PostgreSQL used 103.2 MiB and 2.25% CPU, and Valkey used 4.43 MiB and 0.26% CPU. These snapshots exclude the host Chromium process and give neither peaks nor saturation limits.

The optional `--scraper-comparison` sample fetched three pages and counted six catalog records per engine. Median HTTP extraction was 144.20 ms with 351.60 pages/min and 703.20 records/min. Median cold Chromium extraction was 1,794.67 ms with 30.90 pages/min and 61.80 records/min. The HTTP sample includes the configured rate limiter. Chromium starts a new browser for each page. These rates describe short serial samples rather than sustainable worker capacity.

The dedicated real workflow suite passed all six integration tests. The observed price baseline workflow took 4.355 s and the changed run took 5.566 s. Change detection took 150.970 ms after dispatch. Six fan-out outputs took 4.477 s with one eligible slot and 3.421 s with four slots. The notification retried from HTTP 503 to 204 with a stable delivery identity in 7.930 s. Worker interruption recovered in 25.346 s with a higher generation. Parallel slots share one test stack. They do not establish throughput at different numbers of independently deployed scraper workers.

The 32-node, 80-edge graph microbenchmark ran 250 iterations under WSL2 on Python 3.12.3. Its median was 1.505 ms and P95 was 2.952 ms. This measures graph validation and preparation, outside worker execution.

## Database query sample

An isolated transaction added 300 synthetic heartbeats to a restored fixture database with 15 historical attempts. The old monitor ran one worker query plus a query per worker, 302 statements for 301 workers. The old query plans reported 0.374 ms for the worker list and 0.036 ms for one attempt lookup. The revised projected query returned the worker IDs and aggregated attempt counts in one statement with 0.375 ms execution time and six shared buffer hits. Each number comes from one EXPLAIN ANALYZE run. Network round-trip and HTTP timings were outside this SQL-only probe. The dataset did not justify a new index. All synthetic inserts were rolled back. Approximate pgvector indexing remains unevaluated on representative real vectors.

## Deterministic extraction and recovery

| Benchmark | Observed |
|---|---|
| Extraction on six cases and seven records | Field precision 100%, recall 93.75%, F1 96.77%, exact record match 85.71%, mean case time 56.961 ms |
| Recovery development set | Exact record match 12.5% fixed and 75% recovered. All five recoverable cases matched, with one correct abstention. Candidate generation mean 20.896 ms. |
| Recovery held-out set | Exact record match 37.5% fixed and 87.5% recovered. Both recoverable cases matched. Candidate generation mean 8.596 ms. |

The fixture comparisons exclude AI unless explicitly enabled. The earlier run with installed Qwen recorded 100% hybrid field F1 and 66.67% AI-only field F1. Independent recovery rejected all three prior live suggestions. The Phase 8 workstation had an empty Ollama model list, so no new Ollama inference or recovery accuracy measurements were recorded.

The December 4 MiniLM follow-up passed both real offline CPU tests, including pgvector persistence and retrieval. On one true duplicate and one different-storage pair, at the default 0.90 threshold it measured 50% precision, 100% recall, 66.67% F1 and one false positive. The raw-title benchmark took 26.343 seconds, including cold model load. [Full MiniLM measurements](phase-4.md#real-offline-minilm-on-december-4-2026)

- [Phase 4 extraction](phase-4.md)
- [Phase 5 recovery](phase-5.md)
- [Phase 7 workflow integration measurements](phase-7.md)
