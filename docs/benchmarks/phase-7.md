# Phase 7 workflow benchmarks

## Environment and reproduction

Remeasured December 3, 2026 (Asia/Karachi) on Windows 11 and an Intel Core i5-12450H with 12 logical CPUs. The validation benchmark ran on Python 3.12.2. The integration fixtures used PostgreSQL 17.7 with pgvector 0.8.2 and Valkey 9.2 on Docker Engine 29.10.1. One local Celery worker consumed each fixture queue. Each catalog run fetched one controlled HTTP page containing two products. The six workflow integration tests passed in 103.23 s.

```powershell
.venv/Scripts/python.exe tests/benchmarks/phase7.py
docker compose --profile test up -d --wait postgres-test valkey-test
$env:CRAWLMIND_TEST_DATABASE_URL = "postgresql+asyncpg://crawlmind_test:crawlmind-test-only@127.0.0.1:55432/crawlmind_test"
$env:CRAWLMIND_TEST_BROKER_URL = "redis://127.0.0.1:56379/15"
.venv/Scripts/pytest.exe -q -s tests/postgres/test_phase7_workflows.py
```

## Observations

| Exercise | Measured result |
| --- | --- |
| Graph validation, 32 nodes and 80 edges | 250 repetitions. Median 1.341 ms, p95 2.220 ms. |
| HTTP submission of the six-node CSV fixture | 198.89 ms. |
| CSV run after controlled lease expiry | 5.507 s from entering the worker and dispatcher polling loop to successful terminal response. |
| Due schedule dispatch | 170 ms for concurrent dispatch calls from the controlled due time, producing one occurrence. |
| Price-monitoring baseline and changed run | 3.908 s and 2.668 s respectively in the seven-node graph. |
| Change-detection node | 102.286 ms between its persisted start and finish timestamps, comparing two records against the prior baseline. |
| Equivalent eight-node fan-out with one ready-node slot | 4.819 s end to end for six JSON exports, or 1.245 artifacts per second. |
| Equivalent eight-node fan-out with four ready-node slots | 2.781 s end to end, or 2.157 artifacts per second. Both runs exported the same records in all artifacts. |
| Webhook dispatch with a controlled 503 and retry | 7.030 s from submission to persisted delivery. The receiver saw two attempts with the same delivery identity. |
| Recovery after killing a leased Celery process | 23.205 s, including the 15-second lease, retry backoff and successful workflow completion. |
| Stale-write handling | The old generation could not persist a result. The retried six-node run produced one child scrape and one CSV artifact. |

The fixture timings include application and test harness overhead. The due-schedule time measures dispatch once a schedule is due, apart from the production Beat interval. The fan-out used one Celery process with four worker threads and one or four ready-node slots. It measured one equivalent workload per setting. The graph validation benchmark excludes network and database I/O, and the 32-node graph was validated in memory. The figures describe this test environment and two-record dataset. MiniLM inference and live-provider latency require separate measurements.
