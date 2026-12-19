# Which small language models that can run on edge hardware (Infinix HOT 8, Helio P22 8x A53, 3.7GB shared RAM, Termux, CPU llama.cpp, ~1.0-1.5GB budget) are on par with OpenRouter nvidia/nemotron-3.5-lightning and nvidia/nemotron-3-ultra-550b-a55b for news-pipeline tasks (triage, relevance, notes/entities, synthesis, composition)?
**Date:** 2026-12-19   **Mode:** deep   **Budget:** depth 1, breadth 4   **Agents used:** 5

## Answer
**No sub-1.5GB generative model is on par with the reference models across the whole pipeline. One untested generative candidate is left: Qwen3.5-2B Q4_0.** The realistic route to edge parity on the two classification tasks (triage, relevance) is **non-generative**: a small multilingual encoder with a trained head or threshold, used where 1B LLMs keep failing. Notes, synthesis and composition should stay on OpenRouter. Keep the existing local text fallback for degraded mode only.

### Ranked shortlist (try in this order in the existing harness)
| # | Model / approach | HF repo, file | Size | Why | Expected fit vs gate |
|---|---|---|---|---|---|
| 1 | **multilingual-e5-small embeddings + logistic-regression head (triage) and cosine threshold (relevance)** | `intfloat/multilingual-e5-small`. The exact GGUF filename is unverified: convert with llama.cpp `convert_hf_to_gguf.py` → `multilingual-e5-small-Q8_0.gguf`, then serve with `llama-server --embedding` | ~120-130MB (int8/Q8) | 118M params, 100+ languages, an estimated 5-20x cheaper than 1B prefill+decode. A head trained on our own OpenRouter keep/drop logs targets the exact failure mode (keeping ads/spam). | Triage: plausibly ≥8/10 once trained on a few hundred to a few thousand logged labels (generic high-80s/low-90s % on spam/ad tasks; not measured on our data). Relevance: good on topical match, but weak on near-misses (same entity, different event). |
| 2 | **bge-reranker-v2-m3 cross-encoder (relevance, borderline band only)** | `yeahbeen/bge-reranker-v2-m3-Q4_K_M-GGUF` (exists, found by search; filename inside is unverified). A Q8_0 conversion exists (felladrin `gguf-Q8_0-bge-reranker-v2-m3`). Serve with `llama-server --reranking` and `/rerank`. | ~400MB Q4_K_M / ~600MB Q8 | Multilingual XLM-R-large cross-encoder. It fixes the "accepts mismatched page" failure that embeddings and 1B LLMs share. | Relevance: the most likely encoder to reach ≥6/8. It is slow (est. 5-15 s per 512-token pair on A53), so call it only on cosine-borderline pages. |
| 3 | **Qwen3.5-2B Q4_0** (the only untested generative model in budget) | `unsloth/Qwen3.5-2B-GGUF`, file `Qwen3.5-2B-Q4_0.gguf` | 1.21GB (Q4_K_M 1.28GB, but use Q4_0: see Evidence) | Same family as the 0.8B (triage 8/10). It is larger, so it may fix the 0.8B's "always false" relevance. It is non-thinking by default, and llama.cpp support is already proven via the 0.8B. Aggregators list MMLU-Pro 55.3 (non-thinking). | Unknown. Expect roughly 2 tok/s generation (bandwidth-bound) and RSS near 2.3GB, like Qwen3-1.7B Q4_0, which breaks the shared-RAM budget. Worth one eval run; likely fails on speed/RAM even if it passes on quality. |
| 4 | **Qwen3.5-0.8B Q4_0 (triage) + Qwen3-1.7B Q4_K_M (relevance), split by task** | already on phone | ~0.5GB + ~1.1GB (not co-resident) | Each already passes one half of the gate: 0.8B triage 8/10, 1.7B relevance 8/8. | Passes the gate only if the two models are swapped per stage, never loaded together. The 1.7B runs at 1.7 tok/s generation, so it is usable only with short JSON output and a cached system prompt. |
| 5 | **GLiNER multi v2.1** (entity extraction only) | `urchade/gliner_multi-v2.1` (ONNX; GGUF/llama.cpp is not supported) | ~290M params | Zero-shot multilingual NER in a single pass. It covers the entity part of note-taking, not the summarisation. | No gate exists for this task. It depends on onnxruntime installing on Termux/Android 9, which is unverified. |

Rejected for budget: Gemma 4 E2B (Q4_0 ~2.6GB in memory), NVIDIA Nemotron-3.5-Bolt-E2B (repo named "-2GB"), Nemotron 3 Nano 4B (Q4_K_M 2.64GB, ~3.9GB RAM), Qwen3.5-4B. NVIDIA publishes **no** Nemotron at ≤2B.

### Per-task verdict: is edge parity realistic?
| Task | Verdict | Basis |
|---|---|---|
| **Triage** (keep/drop, 0-10, reject ads/spam) | **Realistic, but via a trained encoder head, not a zero-shot LLM.** Qwen3.5-0.8B already scores 8/10 zero-shot, yet ads/spam leak through. | It is a narrow binary task, and labels already exist in the OpenRouter logs. |
| **Relevance** (page matches subject, JSON) | **Partly realistic.** Embedding cosine plus a bge-reranker on the borderline band could reach ≥6/8. Of the generative models, only Qwen3-1.7B (8/8) reaches it, and it is too slow and big to keep resident. | Cross-encoders are built for this pairwise judgement. 1B LLMs keep defaulting to accept or reject. |
| **Notes / entity extraction** | **Partial.** GLiNER handles the entities. The free-text notes would come out noticeably worse than Lightning's. | No local eval exists for this task. |
| **Synthesis** | **Not realistic.** | It is generative and reasoning-heavy. The reference models have MMLU-Pro 82-87 and GPQA 75-87; sub-2B models are far lower, and decoding runs at 1.7-5.4 tok/s. |
| **Composition** | **Not realistic.** | Same reasons. Long outputs at about 0.2-0.6 s per token make this minutes per post, at clearly lower quality. |

## Evidence
- **Reference bar.** Nemotron 3.5 Lightning is a 30B MoE with 3B active, hybrid Mamba-2. NVIDIA reports MMLU-Pro 81.94 and GPQA-Diamond 75.44, and its AA Intelligence Index is 5.5-6.0. Nemotron 3 Ultra (550B/55B) reports MMLU-Pro 86.8, GPQA 87.0 and SWE-bench Verified 70.7, with an AA Index of 12. Sub-2B scores on the same basis could not be retrieved. Qwen3.5-2B's non-thinking MMLU-Pro of 55.3 (aggregator) is the only like-for-like point, a gap of about 27 points to Lightning.
- **Phone measurements** (given, 2026-12-19): Q4_0 vs Q4_K_M on Qwen3-1.7B gave prefill 11.7 vs 4.6 tok/s (about 2.5x). Q4_0 is the right quant on the in-order A53.
- **Bandwidth ceiling (estimate):** 1GB of weights on LPDDR3 at about 3-4 GB/s gives roughly 3 tok/s generation at most. The measured 2.3 tok/s is near that limit, so only smaller weights raise generation speed. No software technique gets a 1.7-2B model to fast decode.
- **Speed levers that do apply:** a fixed, byte-identical system-prompt prefix with `cache_prompt` / `--cache-reuse` (an uncached 300-token prompt costs 25-60 s at 5-12 tok/s prefill); short grammar-constrained JSON; thinking off; `-t 4`, with a sweep of 3/4/6 worth trying. Speculative decoding, MNN-LLM and ExecuTorch target ARMv8.2+ dotprod/i8mm, so expect nothing from them on A53. llama.cpp removed the prepacked Q4_0_4_4 types in favour of runtime repacking (issue #10757). Whether repacking activates on NEON-only A53 is unverified.
- **Encoder cost (estimates, none measured on A53):** e5-small takes 0.3-1 s per 256 tokens, EmbeddingGemma-300M 1-3 s, Qwen3-Embedding-0.6B 3-8 s, bge-reranker-v2-m3 5-15 s per 512-token pair, and MiniLM-L6 0.2-0.6 s (English only).

## Sources
- https://openrouter.ai/nvidia/nemotron-3.5-lightning
- https://pricepertoken.com/pricing-page/model/nvidia-nemotron-3.5-lightning
- https://www.layer3labs.io/guides/nemotron-3-5-lightning-for-data-analysis
- https://qudata.ai/en/llm/nemotron35-lightning-30b-a3b
- https://www.digitalapplied.com/blog/nvidia-nemotron-3-5-lightning-30b-a3b-efficiency-tier-2026
- https://artificialanalysis.ai/models/nemotron-3-ultra-550b-a55b
- https://tokenstead.ai/models/nemotron-3-ultra
- https://huggingface.co/nvidia/NVIDIA-Nemotron-3-Nano-4B-GGUF
- https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Bolt-E2B-2GB
- https://huggingface.co/unsloth/Qwen3.5-2B-GGUF
- https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/blob/1c466474d208da1a7c4b8cb87ebcdac78f160e34/Qwen3.5-2B-Q4_0.gguf
- https://awesomeagents.ai/models/qwen-3-5-2b/
- https://unsloth.ai/docs/models/qwen3.5
- https://huggingface.co/unsloth/gemma-4-E2B-it-GGUF
- https://50gramx.com/inferences/gemma-4/e2b/unsloth-q4_0-ollama
- https://huggingface.co/LiquidAI/LFM3-1.7B
- https://huggingface.co/yeahbeen/bge-reranker-v2-m3-Q4_K_M-GGUF
- https://lemonade-server.ai/docs/api/llamacpp/
- https://sbert.net/docs/sentence_transformer/usage/efficiency.html
- https://github.com/ggml-org/llama.cpp/issues/10757
- https://huggingface.co/Arm/qwen3-5-0-8b-q4-k-m-llamacpp-vivo-x300
- Model cards cited from researcher memory, not re-fetched: intfloat/multilingual-e5-small, google/embeddinggemma-300m, Qwen/Qwen3-Embedding-0.6B, BAAI/bge-reranker-v2-m3, urchade/gliner_multi-v2.1, knowledgator/gliclass-*.

## Confidence
**Medium on the direction, low on the numbers.**
- The search backend was the local SearXNG (`mcp__web-search__web_search`). The native WebSearch tool the caller asked for was not available to this agent or its children.
- Most pages came back as snippets only, with no full fetch.
- Firm: the Qwen3.5-2B GGUF sizes, the reference model scores (vendor-reported, from several aggregators), the absence of any ≤2B Nemotron, and the over-budget Gemma 4 E2B / Bolt-E2B / Nano 4B.
- Weak: every A53 latency figure for the encoders (extrapolated); the encoder accuracy (generic, not measured on our task); the e5-small GGUF filename (not verified; convert locally); and whether repacking or onnxruntime work on this phone.

## Conflicts
- **AA Intelligence Index for Lightning:** OpenRouter shows 6.0 and pricepertoken shows 5.5. The difference is likely an index revision or snapshot timing. Both put it at a low absolute level, which supports the view that the gap matters less on narrow classification than on benchmarks.
- **Benchmark gap vs task gap:** the Nemotron researcher reads the reference models' MMLU-Pro/GPQA lead as ruling out parity. The encoder researcher argues narrow binary tasks don't need that capability. These are not contradictory: parity is out of reach for reasoning and generation (synthesis, composition), but plausible for classification with task-trained heads. This report keeps both claims, scoped per task.
- **Qwen3.5-2B:** the model researcher ranks it the top generative candidate. The speed researcher argues no 1.7-2B model fits the speed and RAM budget. Unresolved until it is measured on the phone, so it is ranked #3 rather than #1.

## Open threads
- Build a labelled triage and relevance set from the logged OpenRouter keep/drop and accept/reject decisions. This is the prerequisite for shortlist #1 and #2.
- Run a 10-minute on-phone llama-bench sweep: -t 3/4/6/8, Q4_0 vs IQ4_NL vs Q8_0, repack on/off, cache-reuse, plus embed/rerank latency for e5-small, EmbeddingGemma and bge-reranker.
- Check whether mmap without mlock lowers effective RSS for Qwen3-1.7B Q4_0, since page cache is reclaimable.
- Check whether Bolt-E2B or Gemma 4 E2B QAT has a sub-1.5GB quant (not checked).
- Get the orcarouter LFM3-1.7B vs Lightning table for a direct small-vs-reference gap.

## Sub-questions
1. **Newest 2026 sub-2B instruct models + GGUF.** Child: researcher. Relevance: it identifies Qwen3.5-2B Q4_0 (1.21GB) as the only untested in-budget candidate; Gemma 4 E2B and Bolt-E2B are over budget.
2. **Nemotron reference benchmarks + small NVIDIA distills.** Child: researcher. Relevance: it quantifies the parity bar (MMLU-Pro 82-87, GPQA 75-87) and finds no ≤2B Nemotron (the smallest is Nano 4B at 2.64GB).
3. **Non-generative alternatives for triage/relevance.** Child: researcher. Relevance: a trained encoder head plus a cross-encoder is the plausible path to gate parity on the two classification tasks, within budget.
4. **Edge speed techniques on A53.** Child: researcher. Relevance: no technique makes 1.7-2B models fit; the levers are Q4_0, prompt caching and short JSON. That favours sub-1B models and encoders.

## Agents used
| agent | authored / reused / stock | sub-question | level |
|---|---|---|---|
| deep-researcher | stock | root orchestrator | 0 |
| researcher | stock | 2026 sub-2B instruct models + GGUF | 1 |
| researcher | stock | Nemotron reference benchmarks + NVIDIA small variants | 1 |
| researcher | stock | non-generative classifiers / rerankers / embeddings | 1 |
| researcher | stock | Cortex-A53 speed techniques | 1 |
