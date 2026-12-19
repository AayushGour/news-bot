# On-phone text model eval (T419d, 2026-12-19)

Question: can any text model run on the phone (Infinix HOT 8, Helio P22 8x A53, 3.7 GB RAM, Android 9, llama.cpp e43fe3b CPU) as a last-resort fallback for the OpenRouter cheap/good roles?

**Verdict: no.** No model passed the pass-1 gate (triage >= 8/10 AND relevance >= 6/8). Passes 2-3 (note, synthesize, compose) were not run. No `local:` text tail is wired; on OpenRouter quota exhaustion the T419a circuit breaker defers items until the 00:00 UTC reset instead.

## Method

- Harness `~/eval` on phone (run.sh / runner.py / score.py / summarize.py, 28 cases from real pipeline items with OpenRouter outputs as reference).
- Strictly one model at a time via `flock ~/eval/phone.lock`; production `stack:vision` parked during each run and restarted after. Production pipeline kept running (adds some contention).
- llama-server `-np 1 --cache-ram 0 -t 4`, reasoning off, ctx 4096 (3072 where file+KV exceeded the 1700 MB guard).
- Metrics: triage keep/drop agreement with OpenRouter + mean |score error|; relevance accept/reject agreement.

## Results (pass 1)

| model | quant | file MB | triage | relevance | s/call | prompt t/s | gen t/s | peak RSS MB |
|---|---|---|---|---|---|---|---|---|
| Qwen3.5-0.8B | Q4_0 | 483 | **8/10** | 3/8 (rejects all) | 50-61 | 23.8 | 5.4 | 999 |
| Qwen3-1.7B | Q4_K_M | 1056 | 6/10 | **8/8** | 235-239 | 4.6 | 1.7 | 1636 |
| Qwen3-1.7B | Q4_0 | 1007 | 3/4 (subset) | **8/8** | 72-109 | 11.7 | 2.0-2.5 | 2291 |
| LFM3-1.7B | Q4_K_M (ctx 3072) | 1048 | 7/10 | 4/8 | 203-207 | 5.0 | 2.6 | 1254 |
| Qwen2.5-1.5B | Q4_K_M | 940 | 6/10 | 3/8 | 185 | 5.3 | 2.5 | 1199 |
| Qwen3-0.6B (smoke) | Q4_K_M | 378 | 6/10 | 4/8 | 86-91 | 13.0 | 2.6 | 1381 |
| Llama-3.2-1B | Q4_K_M | 770 | 5/10 | 6/8 | - | - | - | - |
| LFM2.5-1.2B | Q4_K_M | 697 | 4/10 | 5/8 | 131-135 | 7.2 | 3.6 | 860 |
| Gemma3-1B | Q4_K_M | 768 | 4/10 | 4/8 | 123-126 | 8.2 | 3.8 | 1277 |
| granite-4.0-h-1B | Q4_K_M (ctx 3072) | 859 | 4/10 | 4/8 | 179-187 | 5.1 | 3.1 | 1216 |
| SmolLM2-1.7B | Q4_K_M (ctx 3072) | 1006 | 3/10 | 3/8 | 252-267 | 4.4 | 1.8 | 1692 |

Skipped: LFM2-2.6B / LFM2.5-2.6B (1.56/1.67 GB files, over memory budget). Qwen3-0.6B smoke pass 2/3: note 2/4, synthesize 0/3, compose timed out at 900 s.

## Findings

- Common failure: small models keep ads/spam at triage and accept mismatched pages at relevance (or, Qwen3.5-0.8B, reject every page).
- Triage and relevance share the `cheap` rotation list, so one local model must do both. Best triage model (Qwen3.5-0.8B) fails relevance; best relevance model (Qwen3-1.7B) fails triage.
- Q4_0 is ~2.4x faster prefill than Q4_K_M on these A53 cores (aarch64 repacked kernels) at the cost of higher RSS.
- Generation 1.7-5.4 tok/s rules out note/synthesize/compose (good role) entirely: compose ~1300 tokens = 5-13 min per call.
- A resident second llama-server costs 1-2.3 GB on a 3.7 GB phone that was already hanging under memory pressure (T419); not acceptable for a fallback that fails quality.

## Revisit when

- A per-stage local model (triage-only) is wanted: Qwen3.5-0.8B Q4_0 (8/10, ~50 s, ~1 GB). Needs splitting triage from relevance in rotation config and starting the server on demand.
- Hardware changes, or a ~1B model clears both gates. Rerun: `bash ~/eval/run.sh <hf-repo> <gguf> <name> --roles triage,relevance`. Raw results: phone `~/eval/results/*.json`.
