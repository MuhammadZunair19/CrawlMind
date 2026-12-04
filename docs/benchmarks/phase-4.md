# Phase 4 fixture benchmark

Run from the repository root with `python -m crawlmind.ai.evaluation`. The versioned [fixture dataset](../../tests/fixtures/phase4/catalog.json) contains six cases and seven records. It covers product and book listings, repeated containers, job listings, article metadata, optional and required gaps, ambiguous prices, and malicious page instructions. The same expected records and scoring rules apply to all extraction strategies. Add `--local-ai` with an installed Ollama model and `--embeddings` with a configured local snapshot to include those measurements.

## Measured on 2026-11-25

Windows 11, Python 3.12.2, Intel Core i5-12450H and approximately 16 GiB RAM. The deterministic branch ran on CPU. The host has a GTX 1650, which was idle for this benchmark. Ollama 0.23.2 reported an empty model list. The default configuration was `qwen3:4b`, temperature `0`, context `8192`, output `2048`, and two logical generation requests per operation. All four prompt definitions are version `1`. No model digest or inference timing was available.

| Measure | Deterministic | AI-only | Hybrid |
|---|---:|---|---|
| Field precision | 1.0000 | Pending local weights | Pending local weights |
| Field recall | 0.9375 | Pending local weights | Pending local weights |
| Field F1 | 0.9677 | Pending local weights | Pending local weights |
| Exact record match rate | 0.8571 | Pending local weights | Pending local weights |
| Required-field completeness | 0.9375 | Pending local weights | Pending local weights |
| Schema-valid record rate | 0.8571 | Pending local weights | Pending local weights |
| Negative fields left empty | 1.0000 | Pending local weights | Pending local weights |
| Mean wall time per case | 239.201 ms | Pending local weights | Pending local weights |
| Model inference latency and grounding rate | — | Pending local weights | Pending local weights |

The deterministic branch missed the book's optional availability value in an unlabeled paragraph. It correctly left the missing required price empty and marked that record invalid. Wall time includes request preparation, client and graph setup, and DOM work. The dataset is small and performance varies by host workload.

## Live Ollama rerun on 2026-11-28

`python -m crawlmind.ai.evaluation --local-ai` ran against Ollama `0.23.2` and installed `qwen3:4b` digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`. It used the same seven records, 8192-token context, 2048-token output budget, temperature 0, two-call limit, and a 300-second application timeout. The Windows host was the same i5-12450H machine. The CPU/GPU allocation was not captured during the Phase 4 run.

| Measure | Deterministic | AI-only | Hybrid |
|---|---:|---:|---:|
| Field precision | 100% | 100% | 100% |
| Field recall | 93.75% | 50.00% | 100% |
| F1 | 96.77% | 66.67% | 100% |
| Exact record match | 85.71% | 42.86% | 100% |
| Required-field completeness | 93.75% | 43.75% | 93.75% |
| Schema-valid record rate | 85.71% | 28.57% | 85.71% |
| Negative fields left empty | 100% | 100% | 100% |
| Grounding acceptance | — | 11/21 | 1/7 |
| Mean wall time per case | 458.0 ms | 13,748.681 ms | 5,360.554 ms |
| Mean measured inference time on cases with a call | — | 13,256.667 ms | 7,342.750 ms |

The AI-only product catalog hit `ai_call_limit`. Hybrid matched the labelled outputs including the null required price, whose record was correctly marked invalid. This run used supplied vectors for the model-free pgvector tests. The real MiniLM results are recorded below.

## Controlled demonstrations

Provider responses in these demonstrations are scripted test inputs. They exercise the actual validators and workflow. Use `pytest tests/unit/test_phase4_ai.py` to reproduce them.

| Scenario | Observed result |
|---|---|
| Plain-language book schema | `title` string, `price` number with money format, and optional integer `rating` passed validation. Duplicate field names were rejected. |
| Selector proposal | The fixture returned candidates including `.title` and `//h2`. Both matched one element and extracted `Local Handbook`. Invalid or unmatched candidates were discarded. |
| Hybrid extraction | The title came from CSS. Scripted inference proposed `availability=true` and the graph accepted it with exact `In stock` evidence and an element ID. |
| Missing price and prompt injection | Both fabricated candidates were rejected, the price remained null, and the required-field check failed. Webpage text remained in the user-message payload. |
| Ollama outage | Ordinary scraping succeeded. An allowed hybrid fallback retained deterministic required fields. AI-only extraction failed with `ai_unavailable`. |
| Similarity suggestions | PostgreSQL returned cosine similarity of approximately `0.995037` for the labelled same-storage fixture pair using supplied test vectors. The 256 GB negative fixture was excluded by the supplied vector geometry. No record was merged or deleted. Updating the matching record's content hash removed it from suggestions. |

The supplied-vector test checks storage and query behavior. The real-model benchmark below uses the same two iPhone 15 128 GB descriptions and a materially different 256 GB description.

## Phase 8 rerun on December 3, 2026

The deterministic run reproduced 96.77% field F1, 85.71% exact record match, 85.71% schema validity and 100% negative-field rejection on the same six cases and seven records. Mean wall time was 56.961 ms in the Docker WSL2 environment. Ollama returned an empty model list. Torch, Sentence Transformers and the pinned MiniLM snapshot were absent. The live results above remain the earlier measured sample. [Phase 8 results](phase-8.md)

## Real offline MiniLM on December 4, 2026

Ran `pytest -q -s -m embeddings --tb=short` and `python -m crawlmind.ai.evaluation --embeddings` on Windows 11 with an Intel Core i5-12450H, CPU PyTorch `2.12.0+cpu`, Sentence Transformers `5.5.1` and Transformers `5.25.1`. The run loaded the local `sentence-transformers/all-MiniLM-L6-v2` safetensors snapshot at revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` with Hugging Face and Transformers offline mode enabled.

Both opt-in tests passed in 51.56 seconds. The PostgreSQL integration test submitted embedding operations through the authenticated API, executed them through the operation service, verified three persisted 384-dimensional unit vectors, and compared the pgvector and API cosine results with independently calculated vector scores.

| Comparison | Raw title benchmark | Stored record title field |
|---|---:|---:|
| Same 128 GB iPhone with reordered description | 0.913546 | 0.960558 |
| 256 GB iPhone with otherwise matching description | 0.977687 | 0.988853 |

At the configured 0.90 threshold, the one positive and one negative pair yielded one true positive, one false positive, zero true negatives and zero false negatives. Precision was 50%, recall was 100%, and F1 was 66.67%. The false-positive rate was 1 out of 1 for this fixture. The raw-title benchmark took 26.343 seconds for a cold model load and three separate encodings.

The different-storage record outranked the duplicate in both comparisons. On these pairs, any cosine threshold that retains the true match also retains the false match. MiniLM similarity is an advisory signal. Exact record identity remains authoritative. [Offline setup](../development/local-ai-setup.md#offline-sentence-transformers-embeddings)
