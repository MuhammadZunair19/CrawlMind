# Optional local AI setup

The default Compose stack starts with AI and embeddings disabled. The PostgreSQL image adds pgvector to the existing PostgreSQL 17.7 Alpine base and retains the existing volume mount. For an external PostgreSQL 17 service, install pgvector and grant the migration role permission to create `vector`, or install it as the database administrator before running Alembic. The migration stops if pgvector is unavailable.

## Windows with host Ollama

Install Ollama for Windows and use an operator-controlled local daemon. Set `OLLAMA_NO_CLOUD=1` in the environment of the daemon and restart it for the setting to take effect. For a native API or evaluation run, keep Ollama bound to `127.0.0.1:11434`. Inspect the installed models with `ollama list`. An explicit `ollama pull qwen3:4b` installs the default weights when you choose to download them. CrawlMind does not pull models during startup or inference.

For Docker Desktop, set these values in the deployment environment or `.env` and start the AI worker with the `ai-host` profile.

```powershell
$env:CRAWLMIND_AI_ENABLED = "true"
$env:CRAWLMIND_OLLAMA_BASE_URL = "http://host.docker.internal:11434"
docker compose --profile ai-host up -d --build --wait
```

Ollama must listen on an interface reachable from Docker Desktop. Restrict access to the Docker Desktop network with the host firewall and test access from the worker. If the local-only listener cannot be reached without exposing it more widely, use the private Compose service. On Linux, an override can set `extra_hosts: ["host.docker.internal:host-gateway"]` for `api` and `ai-worker`. Bind the host daemon to a reachable bridge address and scope firewall access to that bridge.

## Ollama inside Compose

```powershell
$env:CRAWLMIND_AI_ENABLED = "true"
$env:CRAWLMIND_OLLAMA_BASE_URL = "http://ollama:11434"
docker compose --profile ai up -d --build --wait
docker compose exec ollama ollama list
# Run this only when you want to download and cache the default model:
docker compose exec ollama ollama pull qwen3:4b
```

Ollama has no published host port. Model files stay in the `crawlmind-ollama` volume. The model list health probe checks the daemon and can succeed before weights are installed. `/api/v1/ai/status` additionally checks the configured model. The base stack's `/api/v1/health/ready` checks the database. CPU inference is supported. Use an operator-specific Compose override for supported GPU device access and check `ollama ps` during inference to see the actual processor allocation. Start with one slot, a small context, and enough memory for the model, context cache, worker, and PostgreSQL.

## Offline Sentence Transformers embeddings

The default identifier is `sentence-transformers/all-MiniLM-L6-v2` and the default dimension is 384. Install the optional library with `python -m pip install -e ".[embeddings]"`. Download or provide a trusted local model snapshot explicitly, with safetensors weights and the tokenizer/config files. Identify it by its immutable snapshot commit. For Docker, set `CRAWLMIND_INSTALL_EMBEDDINGS=true` to install the CPU runtime in the AI worker image, and use a Compose override to bind-mount the snapshot directory read-only at `/models/minilm`.

```dotenv
CRAWLMIND_EMBEDDINGS_ENABLED=true
CRAWLMIND_EMBEDDING_MODEL_DIRECTORY=/models/minilm
CRAWLMIND_EMBEDDING_MODEL_VERSION=<snapshot-commit>
CRAWLMIND_EMBEDDING_DEVICE=cpu
CRAWLMIND_SEMANTIC_DEDUP_ENABLED=true
```

Use the local absolute directory for native Python. An operator-installed GPU PyTorch build can use a device such as `cuda:0`. After content or model revision changes, queue a fresh embedding. `similar` compares only current vectors in the same job with the same model revision and comparison fields.

The following PowerShell commands install CPU-only PyTorch and the project's pinned Sentence Transformers extra. The snapshot download selects the safetensors weights and required configuration files. Keep the downloads outside Git. [PyTorch CPU wheels](https://download.pytorch.org/whl/cpu/torch/) · [Hugging Face CLI](https://huggingface.co/docs/huggingface_hub/guides/cli) · [MiniLM snapshot](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41)

```powershell
.\.venv\Scripts\python.exe -m pip install --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple "torch==2.12.0+cpu"
.\.venv\Scripts\python.exe -m pip install -e ".[dev,embeddings]"
$revision = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
$snapshot = Join-Path $env:LOCALAPPDATA "CrawlMind\models\all-MiniLM-L6-v2"
.\.venv\Scripts\hf.exe download sentence-transformers/all-MiniLM-L6-v2 `
  model.safetensors config.json config_sentence_transformers.json modules.json `
  sentence_bert_config.json 1_Pooling/config.json tokenizer.json tokenizer_config.json `
  special_tokens_map.json vocab.txt --revision $revision --local-dir $snapshot
$env:CRAWLMIND_EMBEDDING_MODEL_DIRECTORY = $snapshot
$env:CRAWLMIND_EMBEDDING_MODEL_VERSION = $revision
$env:CRAWLMIND_EMBEDDINGS_ENABLED = "true"
$env:CRAWLMIND_TEST_REAL_EMBEDDINGS = "1"
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
docker compose -p crawlmind-minilm-verify --profile test up -d --wait postgres-test
$env:CRAWLMIND_TEST_DATABASE_URL = "postgresql+asyncpg://crawlmind_test:crawlmind-test-only@127.0.0.1:55432/crawlmind_test"
.\.venv\Scripts\python.exe -m pytest -q -s -m embeddings
.\.venv\Scripts\python.exe -m crawlmind.ai.evaluation --embeddings
```

Use an isolated Compose project and a free loopback port. The PostgreSQL test database name must end in `_test`. The opt-in tests cover offline encoding and the authenticated embedding operation, including durable normalized vectors and pgvector cosine search. The benchmark compares one labelled duplicate and one near match with different storage. It reports precision, recall, F1 and false-positive counts for that fixture.

## API examples

Use your local workspace origin for `$origin`. Sign in to get a workspace session and use that session with the CSRF header for requests that change state. [Authenticated API example](../../README.md#authenticated-api-example)

```powershell
$base = "$origin/api/v1"
Invoke-RestMethod "$base/ai/status" -WebSession $crawlSession
$body = @{ instruction = "Extract book titles, prices, ratings and availability." } | ConvertTo-Json
$op = Invoke-RestMethod -Method Post "$base/ai/schema/generate" -WebSession $crawlSession -Headers $writeHeaders -ContentType application/json -Body $body
Invoke-RestMethod "$origin$($op.status_url)" -WebSession $crawlSession
```

Sample selector submission body for `POST /api/v1/ai/selectors/generate` after replacing the URL with a permitted page:

```json
{
  "url": "https://example.com/",
  "render_mode": "http",
  "schema_proposal": {"fields": [
    {"name": "title", "data_type": "string", "required": true, "description": "Listing title"}
  ]}
}
```

For `/ai/extract`, supply the same field definitions and set `strategy` to `ai`, `deterministic`, or `hybrid`. Deterministic and hybrid requests include an `extraction_schema` using the existing job field format. Hybrid requests include `ai_fields` and may explicitly set `allow_fallback`. An optional CSS `record_container` scopes repeated records on standalone extraction and selector proposals. In a versioned job, use `configuration.extraction_strategy`, `configuration.ai_fields`, and `configuration.ai_allow_fallback` and submit using `/jobs/{id}/enqueue`.

Submit `{"fields":["title"]}` to `POST /api/v1/records/{id}/embedding`, then read `/api/v1/records/{id}/similar?fields=title` after both records have current vectors. Similarity is a review signal. For outages check `/ai/status`, `/ai/metrics`, and the AI worker log. Keep Ollama and its worker network private.

## Verification commands

```powershell
python -m crawlmind.ai.evaluation
$env:CRAWLMIND_TEST_REAL_OLLAMA = "1"
pytest -m ollama
python -m crawlmind.ai.evaluation --local-ai
$env:CRAWLMIND_TEST_REAL_EMBEDDINGS = "1"
pytest -m embeddings
python -m crawlmind.ai.evaluation --embeddings
```

The unit and database suites do not need weights. The opt-in tests use the configured local models and surface transport, generation, or grounding failures. See the [evaluation report](../benchmarks/phase-4.md) for the recorded run.

Upstream references cover [Ollama's local daemon settings](https://docs.ollama.com/faq), [structured chat requests](https://docs.ollama.com/api/chat), [Sentence Transformers offline model options](https://sbert.net/docs/package_reference/sentence_transformer/model.html), and [pgvector installation](https://github.com/pgvector/pgvector).
