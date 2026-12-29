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

## T419e decision models + rerankers

Question: can an encoder / decision model replace the chat LLM for the two gated cheap roles (triage, relevance) on the phone? Same `cases.json` (triage 10, relevance 8), same reference and scoring as T419d. Gate: triage >= 8/10 keep/drop agreement, relevance >= 6/8 accept/reject agreement. llama.cpp e43fe3b has `/v1/systemone` (verified at runtime), `--reranking` and `--embedding`. All models Q8_0, one server at a time under `phone.lock`, `stack:vision` parked and restarted by `run.sh`, `-t 4`, `-b 4096 -ub 4096` (default 512 batch returns HTTP 500 on items over 512 tokens), 1 warm-up call, then 2 timed calls per case (ms = mean of the second call, cases of the same role).

**Threshold honesty.** 18 cases is tiny. "Fixed" = chosen before running: triage keep = expected score >= 6 (LLM contract; 10 levels 0-9 is the API maximum), relevance accept = P(yes) >= 0.5 (rerankers: sigmoid 0.5 = logit 0 for the raw-logit model, 0.5 for the probability model; embedder: cosine 0.5, which has no meaning). "Tuned" = best threshold found on these same cases = overfit, shown for diagnosis only. The gate verdict uses Fixed. AUC is threshold-free separability. Prompt variants tried: triage 1 (v1), systemone relevance 2 (v1, v2 = shorter question + true/false descriptions). "Comb." = a second a-priori triage rule, keep = score >= 6 AND P(spam) < 0.5.

| model | role / route | MB file / peak RSS | triage fixed | triage comb. | triage tuned (overfit) | triage AUC | relevance fixed | relevance tuned (overfit) | rel AUC | ms per call (triage / rel) |
|---|---|---|---|---|---|---|---|---|---|---|
| Julia-1 (144M mmBERT-small) | systemone v1 | 160 / 383 | 4/10 | 6/10 | 7/10 @7.5 | 0.58 | 5/8 | 6/8 @0.19 | 0.69 | 14,400 / 4,600 |
| Julia-1 | systemone v2 (rel only) | 160 / 338 | - | - | - | - | 4/8 | 5/8 | 0.31 | - / 3,000 |
| Laya (421M ModernBERT-large) | systemone v1 | 428 / 1000 | 6/10 | 6/10 | 8/10 @4.8 | 0.83 | 4/8 | 6/8 @0.73 | 0.56 | 56,000 / 21,800 |
| Laya | systemone v2 (rel only) | 428 / 907 | - | - | - | - | **6/8** | 6/8 | 0.75 | - / 26,300 |
| multilingual-reranker-small v1.2 | /v1/rerank (raw logit) | 156 / 318 | n/a | n/a | n/a | n/a | **7/8** | 8/8 @-3.9 | **1.00** | - / **1,330** |
| Qwen3-Reranker-0.6B | /v1/rerank (probability) | 609 / 2032 | n/a | n/a | n/a | n/a | **7/8** | 8/8 @0.007 | **1.00** | - / 14,200 |
| granite-embedding-97M-multilingual-r2 | cosine(subject, page) | 109 / 234 | n/a | n/a | n/a | n/a | 4/8 | 8/8 @0.8177 | 1.00 (margin 0.0001) | - / 805 |

Swap was 0 MB for every run. Server load 5-10 s. Reference T419d LLMs: Qwen3.5-0.8B Q4_0 triage 8/10, rel 3/8, ~50 s, ~1.0 GB; Qwen3-1.7B Q4_0 rel 8/8, ~109 s, 2.3 GB; Qwen3-1.7B Q4_K_M triage 6/10, rel 8/8, ~4 min, 1.6 GB.

### Findings

- **Triage: no encoder route clears the gate.** Julia gives 4/10 fixed (6/10 with the spam question); it scores 7+ for ads and meme items it should drop (1380, 1253) and 5.3 for the Grok item it should keep. Laya is closer (AUC 0.83, 6/10 fixed, 8/10 only with a threshold tuned on the test set) but its scores sit in a 3.9-5.4 band, so any threshold is fragile, and it costs 56 s per item (up to 135-156 s on a 7 KB item), 1 GB RSS. That is no faster than Qwen3.5-0.8B (8/10 fixed, ~50 s). Decision models also ignore the long pipeline prompt; the 10 level descriptions are all they get.
- **Relevance via systemone is unreliable.** Julia AUC 0.69/0.31 across two wordings (below chance on v2); Laya v1 4/8, v2 6/8 fixed (AUC 0.75). Laya v2 meets 6/8 only after a second wording attempt, at 26 s per call and ~0.9 GB. Treat as not reliably passing.
- **Rerankers solve relevance.** Both separate all 8 cases perfectly (AUC 1.00). Fixed threshold gives 7/8; the single miss is `rel-1620-1620` (subject "business email compromise AitM phishing" vs a ThreatsDay roundup page), which both rerankers and the embedder also rank lowest of the positives. The multilingual-reranker-small score is a raw logit with a wide gap (worst positive -3.9, best negative -6.4, positives up to +5.3), so a threshold anywhere in -6..-4 gives 8/8, but that range is tuned-on-test and 8 cases only. 1.3 s per call and 318 MB RSS vs 109 s / 2.3 GB for the LLM that also got 8/8: roughly 80x faster, ~7x less memory.
- **Qwen3-Reranker-0.6B ties on accuracy and loses on cost**: 14 s, 2.0 GB RSS (compute buffers), so dominated by the small reranker.
- **Embedding cosine** separates by rank but the margin is 0.0001 (best-wrong 0.8176 vs worst-right 0.8177) and cosine 0.5 passes only 4/8. Not usable without calibration data.
- The reranker input here is query = SUBJECT line, document = PAGE EXCERPT (REQUEST text is not used). The LLM sees SUBJECT + REQUEST + page, so the comparison favors neither fully.

### Gate verdict

| role | gate | best a-priori result | verdict |
|---|---|---|---|
| triage | >= 8/10 | Julia 4-6/10, Laya 6/10 | FAIL for every decision model (Laya reaches 8/10 only with a test-tuned threshold) |
| relevance | >= 6/8 | multilingual-reranker-small 7/8, Qwen3-Reranker 7/8 (Laya v2 6/8, caveated) | PASS for the small reranker (and Qwen3-Reranker, at 10x the cost) |

### Recommendation

1. **Triage stays with Qwen3.5-0.8B Q4_0 (8/10, T419d) or no local triage.** Do not wire Julia or Laya for triage.
2. **Relevance: wire `multilingual-reranker-small-v1.2-Q8_0` (156 MB, ~1.3 s, ~320 MB) as the local relevance fallback.** Kept on the phone at `~/eval/models/multilingual-reranker-small-v1.2-Q8_0.gguf`. Julia, Laya, Qwen3-Reranker and granite GGUFs deleted. This removes the T419d conflict that one local model had to do both roles: the cheap rotation's relevance calls can go to the reranker and triage to the LLM (or to OpenRouter only).
3. **Wiring needed (not built):** `src/pipeline/llm.py` cheap role is a chat-completions rotation with `local:` slugs and JSON schema output, which `/v1/rerank` does not speak. Add a thin adapter for the relevance call only: when the slug is a rerank slug, parse SUBJECT and PAGE EXCERPT from the already-built prompt (or pass them as fields), POST `{"query": subject, "documents": [page]}` to a second llama-server started with `--reranking -c 4096 -b 4096 -ub 4096 -np 1`, and return `{"relevant": score >= T, "why": ""}` so callers see the same shape. T should be a config value (start at logit -5, midway of the observed gap; calibrate on more real pairs first, since 8 cases is not enough to fix it). Needs its own supervisord program (small, ~320 MB resident) or on-demand start, and the same park/memory guard as the vision server. Needs more labelled pairs (target 40+) before trusting the threshold, and a check on non-English pages (the model is multilingual, untested here).

### Reproduce

Harness changes (small): `runner.Server` takes optional `.extra` flags (non-chat models skip `--reasoning`); `run.sh` honours `RUNNER=<script>` (default `runner.py`); new `~/eval/decide.py` (modes `--kind systemone|rerank|embed`, `--variant v1|v2`, `--reps 2`) writes the same results JSON; `~/eval/analyze.py` produces fixed / tuned / AUC / ms.
```
RUNNER=decide.py bash ~/eval/run.sh ggml-org/Julia-1-GGUF Julia-1-Q8_0.gguf julia1-sys-v1 --kind systemone
RUNNER=decide.py bash ~/eval/run.sh ggml-org/Laya-GGUF Laya-Q8_0.gguf laya-sys-v1 --kind systemone
RUNNER=decide.py bash ~/eval/run.sh Q-P1NG/multilingual-reranker-small-GGUF multilingual-reranker-small-v1.2-Q8_0.gguf rerank-mlsmall --kind rerank
RUNNER=decide.py bash ~/eval/run.sh ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF qwen3-reranker-0.6b-q8_0.gguf rerank-qwen3-0.6b --kind rerank
RUNNER=decide.py bash ~/eval/run.sh xnohat/granite-embedding-97m-multilingual-r2-GGUF granite-embedding-97M-multilingual-r2-Q8_0.gguf embed-granite97m --kind embed
RUNNER=decide.py bash ~/eval/run.sh ggml-org/Laya-GGUF Laya-Q8_0.gguf laya-rel-v2 --kind systemone --variant v2 --roles relevance   # same for Julia
python3 ~/eval/analyze.py ~/eval/results/{julia1,laya,rerank,embed}*.json
```
Results: phone `~/eval/results/{julia1-sys-v1,laya-sys-v1,julia1-rel-v2,laya-rel-v2,rerank-mlsmall,rerank-qwen3-0.6b,embed-granite97m}.json`; chain scripts `~/eval/chainE.sh`, `chainE2.sh`. The `/v1/systemone` default 512-token batch fails long items with HTTP 500: always pass `-b/-ub` >= the longest input.
