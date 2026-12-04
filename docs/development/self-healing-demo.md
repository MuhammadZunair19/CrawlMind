# Reproduce selector recovery

The tests serve a local catalog with labelled versions A through H. `UrlSafetyPolicy.for_tests()` is injected only into the test context. The application has no public fixture switch. On Windows, start Docker Desktop for the disposable PostgreSQL and Valkey services.

```powershell
docker compose --profile test up -d --build --wait postgres-test valkey-test
$env:CRAWLMIND_TEST_DATABASE_URL = 'postgresql+asyncpg://crawlmind_test:crawlmind-test-only@127.0.0.1:55432/crawlmind_test'
$env:CRAWLMIND_TEST_BROKER_URL = 'redis://127.0.0.1:56379/15'
.\.venv\Scripts\python.exe -m pytest -v tests/postgres/test_phase5_postgres.py tests/unit/test_phase5_recovery.py
.\.venv\Scripts\python.exe -m pytest -v tests/integration/test_browser_rendering.py
docker compose --profile test stop postgres-test valkey-test
```

The lifecycle test runs A, switches to B, and observes a failed run. It reviews the two-record candidate, approves it, and runs verification under a new immutable version. The automatic-promotion test uses two distinct catalog pages. Its failure variant removes the required price before verification and checks that a third version restores the prior configuration. Additional cases cover stale approval, duplicate delivery, interruption, genuine missing data, dynamic rendering, malicious page content, and a local AI outage.

On an authenticated workspace with a permitted destination, configure the job with deterministic extraction and `configuration.record_container` plus stable `identity_fields` for repeated records. Enable review and execute a successful run before reproducing the site change. Initialize the session and write headers as in the [authenticated API example](../../README.md#authenticated-api-example).

```powershell
$api = "$origin/api/v1"
$policy = @{mode = 'suggest_only'; allow_ai = $false} | ConvertTo-Json
Invoke-RestMethod -Method Patch "$api/jobs/$jobId/recovery-policy" -WebSession $crawlSession -Headers $writeHeaders -ContentType application/json -Body $policy
$attempt = Invoke-RestMethod -Method Post "$api/runs/$failedRunId/recover" -WebSession $crawlSession -Headers $writeHeaders
$details = Invoke-RestMethod "$api/recovery-attempts/$($attempt.attempt_id)" -WebSession $crawlSession
$candidates = Invoke-RestMethod "$api/recovery-attempts/$($attempt.attempt_id)/candidates" -WebSession $crawlSession
# After checking the evidence, set $candidateId to the explicitly chosen candidate.
$approval = @{candidate_id = $candidateId} | ConvertTo-Json
Invoke-RestMethod -Method Post "$api/recovery-attempts/$($attempt.attempt_id)/approve" -WebSession $crawlSession -Headers $writeHeaders -ContentType application/json -Body $approval
Invoke-RestMethod "$api/recovery-attempts/$($attempt.attempt_id)/events" -WebSession $crawlSession
```

Poll the attempt until `awaiting_approval` before reviewing candidates. `verifying` reflects a version change and an independent run in progress. `recovered` means that run passed contextual validation. For guarded manual restore, post `{"expected_current_version":3}` to `/jobs/{job_id}/versions/1/restore`. The endpoint appends a new version and leaves observations intact.

The base stack runs deterministic recovery without Ollama. Use `docker compose up -d --build --wait`. For local advice, explicitly configure the policy and provider using the [local AI setup](local-ai-setup.md), then use the `ai-host` or `ai` profile. Run the benchmark against installed weights with `python -m crawlmind.recovery.evaluation --live-cases 2` and `CRAWLMIND_AI_ENABLED=true`.
