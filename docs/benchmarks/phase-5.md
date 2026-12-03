# Phase 5 recovery benchmark

Measured on 2026-11-28 on Windows 11 with Python 3.12.2 and an Intel Core i5-12450H. Deterministic DOM analysis used CPU. Live queries used installed `qwen3:4b` on Ollama `0.23.2`, digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`. `ollama ps` reported 15% CPU and 85% GPU with an 8192-token context. The advisory prompt was `selector_recovery` version 2.

```powershell
python -m crawlmind.recovery.evaluation --dataset tests/fixtures/phase5/development.json
python -m crawlmind.recovery.evaluation --dataset tests/fixtures/phase5/held_out.json
$env:CRAWLMIND_AI_ENABLED = 'true'
$env:CRAWLMIND_AI_TIMEOUT_SECONDS = '300'
python -m crawlmind.recovery.evaluation --dataset tests/fixtures/phase5/held_out.json --live-cases 2
```

The development set has eight labelled cases covering unchanged HTML, class renaming, DOM/metadata changes, ambiguity, genuine missing prices, dynamic DOM snapshots, repeated containers, and malicious text. The held-out set has six cases covering ID/tag changes, changed values, removed products, empty inventory, invalid price substitutes, and relocated prices with labels. Both sets have exact expected values. The live browser fixture independently checks that dynamic content is captured before inspection.

| Measure | Development | Held out |
|---|---:|---:|
| Structural detection precision and recall | 6/6, 6/6 | 2/2, 2/2 |
| Eligible cases returning at least one valid plan | 6/6 | 2/2 |
| Correct deterministic extraction on recoverable cases | 5/5 | 2/2 |
| Correct abstention on ambiguous cases | 1/1 | No ambiguous cases |
| Fixed-selector field precision / recall | 100% / 13.64% | 100% / 39.13% |
| Deterministic recovery field precision / recall | 100% / 81.82% | 100% / 91.30% |
| Fixed-selector exact record match | 12.50% | 37.50% |
| Deterministic recovery exact record match | 75.00% | 87.50% |
| Regression on correctly handled fixed-selector cases | 0 | 0 |
| Deterministic latency mean / median / P95 | 9.964 / 7.650 / 18.591 ms | 3.494 / 3.494 / 3.521 ms |

Detection precision uses flagged cases and recall uses labelled eligible structural cases. Candidate generation rate includes the ambiguous case because it produced executable plans. Recovery success counts only labelled recoverable cases whose records match ground truth. Missing and ambiguous fields are accounted for as abstentions rather than recoveries. Field recall counts all labelled non-null values, including values lost when an entire record could not safely be emitted. Fixed-selector evaluation uses the same scoped extraction and validation without changing selectors. Timing measures local classification and candidate work on detected cases, excluding transport and queueing.

The two held-out cases eligible for repair also received one real Qwen call each. Advisory inference returned one usable-schema suggestion per case, and **zero candidates passed** independent scoped validation. Model-only recovered 0/2. Combining the available results recovered 2/2 through deterministic evidence. Average advisory wall time was 6,221.23 ms per call, with no added verified recovery on this sample. This sampled comparison explicitly calls the model even where the runtime policy would stay deterministic.

The ambiguous development case `D_ambiguous` was also run alone, where deterministic ranking required review. Qwen returned one proposal in 16,476.36 ms. The proposal failed independent validation and the case remained unresolved. This counts as a correct abstention. To include this case in a live development run, use `--dataset tests/fixtures/phase5/development.json --live-cases 3`.

All fixture cases use one URL and therefore fall below the automatic-promotion gate. Promotion precision and false promotion rate have zero denominators in this benchmark. Separate PostgreSQL integration scenarios verify explicit opt-in, successful promotion across two pages, and guarding and rolling back a failed verification run. These small samples support reproducibility rather than generalizing precision to arbitrary sites.

## Phase 8 rerun on December 3, 2026

Under Docker WSL2, the fixed and recovered exact record match rates reproduced at 12.50% and 75.00% on development, and 37.50% and 87.50% on the held-out set. The rerun matched five of five and two of two labelled recoverable cases respectively. Mean deterministic candidate work took 20.896 ms for development and 8.596 ms for held out. The local Ollama model list was empty, so no new model-assisted trial was recorded. The earlier result remains zero independently validated suggestions out of three. [Phase 8 results](phase-8.md)
