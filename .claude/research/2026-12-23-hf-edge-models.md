# Which models on Hugging Face that can run on edge hardware (Infinix HOT 8 phone, MediaTek Helio P22 8x Cortex-A53 @2.0GHz, 3.7GB RAM shared with a running pipeline, Android 9 / Termux, CPU-only llama.cpp, ~1.0-1.5GB model budget) are on par with the OpenRouter free models nvidia/nemotron-3.5-lightning and nvidia/nemotron-3-ultra-550b-a55b for news-pipeline tasks: triage, relevance, note-taking/entity extraction, synthesis, and post composition?
**Date:** 2026-12-23   **Mode:** deep   **Budget:** depth 1, breadth 4   **Agents used:** 5

Extends `.claude/research/2026-12-19-edge-models-vs-openrouter.md`. That report's conclusions are not repeated here. This pass is grounded in the pulled HF API data (`scratchpad/hf/digest.md` + raw JSON) plus SearXNG snippets of HF cards. **No model card or file tree was opened in full**, so the file sizes marked "needs fetch" are not verified.

## Answer
The HF data does not change the headline. **Nothing on HF at ≤1.5GB is on par with Nemotron across the pipeline.** No task-tuned generative triage/news model ≤2B exists on HF. NVIDIA still has no Nemotron ≤2B. What HF does add:
- three concrete, newer encoder/extractor picks that run on the **existing llama.cpp runtime**;
- three untested generative bases to try alongside Qwen3.5-2B.

### Ranked shortlist (≤6)
| # | HF repo id → file | Size | dl / likes / created | Task | Why | Run on Termux | Expected fit vs gate |
|---|---|---|---|---|---|---|---|
| 1 | `ibm-granite/granite-embedding-97m-multilingual-r2` → GGUF `xnohat/granite-embedding-97m-multilingual-r2-GGUF` (`granite-embedding-97M-multilingual-r2-BF16.gguf` 206MB; Q4_K_M 105.5MB; the Q8_0 filename and size need a fetch, ~100-110MB) | ~0.1GB | not in digest / 2026 | Relevance gate (cosine) + triage features (embed → logistic head trained on our OpenRouter keep/drop logs) | 97M params, 200+ languages, Apache-2.0. Card reports MTEB Multilingual Retrieval 60.3. It **supersedes multilingual-e5-small** from the prior report (e5-small is still the fallback: `cstr/multilingual-e5-small-GGUF` → `multilingual-e5-small-q8_0.gguf`, now confirmed to exist). | `llama-server --embedding` (pooling is baked into the GGUF). Unverified: whether the Termux llama.cpp build supports its ModernBERT-style architecture and GPT-OSS tokenizer. ONNX alternative: `onnx-community/granite-embedding-97m-multilingual-r2-ONNX`. | Triage ≥8/10: plausible **only with a head trained on our labels**. Relevance: good on topical match, weak on near-misses, so pair it with #2. |
| 2 | `Horizon-Labs/multilingual-reranker-small` → GGUF `Q-P1NG/multilingual-reranker-small-GGUF` (filename needs fetch). Stronger alternative: `ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF` (~0.64GB, needs fetch) | ~0.15GB / ~0.64GB | Horizon: 99,954 dl, 2026-10-01. ggml-org Qwen3: 142,766 dl | Relevance, borderline cosine band only | A cross-encoder targets the "accepts mismatched page" failure directly. Horizon-small (~141M, trained on MIRACL) is the lightest multilingual cross-encoder on HF. The Qwen3-Reranker GGUF is the one llama.cpp officially supports (MTEB-R ~65.8, recalled, not re-fetched). | `llama-server --reranking` → `/rerank`. Qwen3: supported. Horizon: arch support in llama.cpp unverified. | Most likely path to relevance ≥6/8. Unmeasured, and there is no A53 latency data for any reranker. |
| 3 | `numind/NuExtract-1.5-tiny` → GGUF `QuantFactory/NuExtract-1.5-tiny-GGUF` or `tensorblock/NuExtract-1.5-tiny-GGUF` (filename needs fetch) | ~415MB (Q4_K_M) | not in digest / 2024 | Note-taking / entity extraction | A Qwen2.5-0.5B fine-tune, MIT. It fills a JSON template (people/orgs/places/event/date/claim). It is the **only structured extractor that runs on the llama.cpp already on the phone**, with no new dependency. | `llama-server`, Q4_0 preferred on A53 (requantize if no Q4_0 exists). Short JSON output keeps decode bearable at ~5 tok/s. | No gate exists for this task. The vendor claims NuExtract 1.5 beats GPT-4o on extraction, but there is no number for the tiny model. Expect it to be clearly weaker than Lightning on messy or long posts. |
| 4 | `openbmb/MiniCPM5-1B-GGUF` (filename and size need fetch; Q4_0 est. ~0.7GB) | est. ~0.7GB | 39,362 / 244 / 2026-05-24 | Generative triage + relevance (untested) | The newest-generation 1B on HF, built for on-device use, and the only untested generative model with budget headroom. | llama.cpp GGUF, Q4_0, thinking off. | Unknown. Every tested 1B failed the gate, so the prior expectation is a fail, but it costs only one harness run. |
| 5 | `openbmb/MiniCPM5-2B-GGUF` and `empero-ai/Qwen3.8-2B-Distill-GGUF` (sizes need fetch; Q4_0 est. ~1.2GB each) | est. ~1.2GB | 762,994 / 405 / 2026-09-05; 747,150 / 189 / 2026-08-15 | Generative triage + relevance | These are direct rivals to the already-queued `unsloth/Qwen3.5-2B-GGUF` Q4_0 (1.21GB). The Qwen3.8 distill is the only "distilled from a larger model" 2B on HF (teacher and recipe unread). | llama.cpp GGUF, Q4_0, thinking off. | Same speed/RAM risk as Qwen3.5-2B (~2 tok/s, RSS near 2.3GB, like Qwen3-1.7B Q4_0). Run them only if Qwen3.5-2B shows the 2B class can pass on quality. |
| 6 | `EmergentMethods/gliner_medium_news-v2.1` (news-domain NER) or `urchade/gliner_multi-v2.1` (multilingual) or `fastino/gliner2-base-v1` (205M, NER + classification + structure) | ~0.1-0.3GB (needs fetch) | 9,800 / 85 / 2024-04-17; 24,703 / 175 / 2024-04-09 | Entity extraction only | Single-pass zero-shot span NER. The news fine-tune is the closest domain match. | **Not llama.cpp.** Needs onnxruntime, `gliner` Python, or Knowledgator/GLiNER.cpp (onnxruntime-backed). None of these is verified on Termux / Android 9 aarch64. | Use only if NuExtract-tiny's entities are poor. Adds a runtime dependency. |

Demoted (not shortlisted):
- **Off-the-shelf spam classifiers.** None targets news-channel ads.
  - `tanaos/tanaos-spam-detection-v1` (ONNX: `onnx-community/tanaos-spam-detection-v1-ONNX`) is English and trained on synthetic data; its safetensors file is 541MB.
  - `alt-gnome/spam-detector-v0.2` is Russian Telegram *group* spam, MIT.
  - `mrm8488/bert-tiny-finetuned-sms-spam-detection` is 4.4M params, SMS only.
  - Use them only as a weak feature or distillation teacher. Avoid `corall88/russian_spam_detector`, whose cc-by-nc-nd licence forbids derivatives.
- Over budget: `newsbang/adjudex-4b-v7` (Qwen3.5-4B news classifier).
- English-only: hs-rerank-1 (supports only 8 languages, with contested benchmarks); MiniLM cross-encoders.
- Slower than a reranker and weaker at page-vs-subject matching: zero-shot NLI (mDeBERTa xnli and similar).
- Superseded by Granite/Horizon: bge-reranker-v2-m3.

### Per-task verdict
| Task | Verdict | Best HF route |
|---|---|---|
| **Triage** | **Realistic only with a head trained on our own logs.** No HF classifier detects "ad in a news channel" off the shelf, and no HF ≤2B generative tune exists for it. | #1 Granite-97M embeddings plus a logistic head on the OpenRouter keep/drop labels. Qwen3.5-0.8B (8/10 zero-shot) stays as the generative option. A public spam model is usable as an extra feature only. |
| **Relevance** | **Partly realistic.** | #1 cosine gate, then #2 cross-encoder on the borderline band. Qwen3-1.7B (8/8) remains the only proven generative pass, and it is too slow to keep resident. |
| **Notes / entities** | **Partial, now runnable on the existing stack.** | #3 NuExtract-1.5-tiny via llama.cpp. #6 GLiNER only if onnxruntime works on Termux. Free-text notes will still trail Lightning. |
| **Synthesis** | **Not realistic.** Nothing on HF changes this. | Stay on OpenRouter. The local LLM is a degraded-mode fallback only. |
| **Composition** | **Not realistic.** | Same as synthesis. |

## Evidence
- **Generative scan** (digest sections gguf_05b/1b/15b/2b, lines 178-452; gguf_trending 454-557 and tg_trending 778-881 read by the orchestrator):
  - The ≤2B slice is Qwen2.5/Qwen3 derivatives, abliterations, coders, TTS, and a few domain tunes (invoice extraction `heartandkarma/invoice-receipt-bank-statement-0.5b-GGUF`, Rust, Thai, EU-AI-Act). **None** is for news, triage or classification.
  - The trending lists are dominated by 27B-95B models. The only sub-2B newcomers are LFM3-1.7B drafter variants (DFlash2/DSpark, which are speculative-decoding drafters, not standalone candidates) and `limbo0x01/OSM-Qwen3-1.7B-CTF`.
  - NVIDIA: the smallest new models are `NVIDIA-Nemotron-3.5-Bolt-E2B-2GB` (over budget) and `Nemotron-Labs-Dory2.0-4B`. There is still no ≤2B Nemotron.
- **Classifier scan** (cls_spam 90-133, cls_news 46-89, cls_ad 2-45, telegram 734-777): the training data is SMS, email, Russian chat spam, synthetic, or AG-news/IPTC topic labels. Language and license are the deciding filters.
- **Encoder scan** (embed_trend 134-177, rerank 690-733, zsc 882-924) plus card snippets:
  - Granite-97M R2: 97.4M params, 384-dim, 32K context, MTEB Multilingual Retrieval 60.3 (its 311M sibling scores 65.2). The GGUF repo names Q8_0 as the default.
  - Horizon-small: ~141M params (per modelpulse).
  - hs-rerank-1: 114M params, 8 languages.
- **Extractor scan** (gliner 558-580) plus snippets: NuExtract-1.5-tiny is a "fine-tuning of Qwen/Qwen2.5-0.5B ... 415 MB GGUF, mit". GLiNER2 is "a single 205M parameter model ... CPU-based inference".
- **Runtime:** llama.cpp serves embeddings (`--embedding`) and rerankers (`--reranking`) natively. A generic classification head has no llama.cpp path, apart from the unverified "decision models" item under Conflicts.

## Sources
- HF API data: `/private/tmp/claude-501/-Users-aayushgour-Desktop-projects-telegram-automation/1d3a587f-bf42-438a-b775-a21ee61b9977/scratchpad/hf/digest.md` (and the raw `*.json` files beside it)
- https://huggingface.co/ibm-granite/granite-embedding-97m-multilingual-r2
- https://huggingface.co/xnohat/granite-embedding-97m-multilingual-r2-GGUF
- https://huggingface.co/onnx-community/granite-embedding-97m-multilingual-r2-ONNX
- https://arxiv.org/html/2605.13521
- https://huggingface.co/cstr/multilingual-e5-small-GGUF
- https://huggingface.co/TwinSunsLLC/multilingual-e5-small-gguf
- https://huggingface.co/Horizon-Labs/multilingual-reranker-small
- https://huggingface.co/Q-P1NG/multilingual-reranker-small-GGUF
- https://huggingface.co/ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF
- https://huggingface.co/hindsight-ai/hs-rerank-1
- https://huggingface.co/tensorblock/NuExtract-1.5-tiny-GGUF
- https://huggingface.co/numind/NuExtract-1.5-smol
- https://numind.ai/blog
- https://huggingface.co/fastino/gliner2-large-v1
- https://github.com/Knowledgator/GLiNER.cpp
- https://pypi.org/project/gliner-cpp/
- https://huggingface.co/3ntr0py-t4m3r/GLiNER2.5-Decide-GGUF
- https://ai.satyajit.si/articles/llamacpp-decision-models
- https://huggingface.co/openbmb/MiniCPM5-1B-GGUF
- https://huggingface.co/openbmb/MiniCPM5-2B-GGUF
- https://github.com/OpenBMB/MiniCPM
- https://huggingface.co/empero-ai/Qwen3.8-2B-Distill-GGUF
- https://huggingface.co/prism-ml/Ternary-Bonsai-2-2B-gguf
- https://huggingface.co/tanaos/tanaos-spam-detection-v1
- https://huggingface.co/onnx-community/tanaos-spam-detection-v1-ONNX
- https://huggingface.co/alt-gnome/spam-detector-v0.2

## Confidence
**Medium on existence, repo ids and downloads (HF API data). Low on file sizes not marked verified, on benchmark numbers, and on A53 latency.**
- No child could open model cards or file trees. All four worked from the digest plus SearXNG snippets, so every "needs fetch" size is an estimate.
- No A53 or other ARM latency was found for any encoder, reranker or extractor.
- Card scores are vendor-reported, and the Qwen3-Reranker numbers are recalled.
- No model was evaluated on our posts.
- deepwiki was not used, and agentmemory failed to connect. Neither affected the answer.

## Conflicts
- **Can llama.cpp serve a classification head?** The classifier researcher says no generic path exists. The extractor researcher found the llama.cpp "decision models" port (PR #29818, 2026-10-02) and the `3ntr0py-t4m3r/GLiNER2.5-Decide-GGUF` repo, whose card implies support. A third-party article says GLiNER2.5-Decide has no converter and is unsupported. Neither primary source was read. **Unresolved.** If it is real, a fine-tuned classifier could run on llama.cpp with no onnxruntime. Settle it by fetching the two URLs below.
- **Granite-97M vs e5-small.** The prior report chose e5-small. This pass prefers Granite-97M on card retrieval scores (newer, comparable size). The unknown is whether the Termux llama.cpp build loads Granite R2's architecture; e5-small (XLM-R/BERT) certainly loads. Keep e5-small as the fallback.
- **hs-rerank-1.** Its vendor claims it tops small rerankers, but an HF discussion contests the benchmark scope. It is demoted anyway for supporting only 8 languages.
- **Generative 2B class.** Ranks #4 and #5 are judged purely on newness and lineage, with no benchmarks. The prior report's speed researcher expects any 2B model to fail on speed and RAM regardless of quality. That stays unresolved until measured.

## Open threads
- **Prerequisite for triage:** export labelled keep/drop and accept/reject pairs from the OpenRouter logs. Check volume, class balance and the channels' language mix. Language decides between Granite/e5 (multilingual) and the alt-gnome model (Russian).
- On-phone timing: `llama-embedding` with Granite-97M Q8_0, and `llama-server --reranking` with Horizon-small and Qwen3-Reranker Q8_0, on 512-token pairs.
- Does onnxruntime or GLiNER.cpp install on Termux / Android 9 aarch64?
- Check whether Granite Embedding Multilingual R2 has a 47M variant.
- `prism-ml/Ternary-Bonsai-2-2B-gguf`: ternary Qwen3.5-2B, ~0.5GB, 2.79M dl. It may need a llama.cpp fork. Low priority, but it is the only 2B that fits RAM comfortably.
- `turintech/Qwen3.5-2B-Artemis-GGUF` (1.31M dl): purpose unknown, possibly just a re-quant.
- Unknown-size "mini" models in trending: `Aleph-Alpha/Bienenelfe-Mini`, `Akahsizrr/voltron-1.4-mini-GGUF`.
- `NuExtract-1.5-smol` (1.7B, multilingual): a fallback if tiny is too weak. Borderline on RAM.

### HF URLs still needed (for the caller to fetch)
Generative sizes (is a Q4_0 present and ≤1.5GB?):
- https://huggingface.co/api/models/openbmb/MiniCPM5-1B-GGUF/tree/main
- https://huggingface.co/api/models/openbmb/MiniCPM5-2B-GGUF/tree/main
- https://huggingface.co/api/models/empero-ai/Qwen3.8-2B-Distill-GGUF/tree/main
- https://huggingface.co/api/models/ibm-granite/granite-4.0-1b-GGUF/tree/main (dense 1B; only h-1b was tested)
- https://huggingface.co/api/models/prism-ml/Ternary-Bonsai-2-2B-gguf/tree/main
- https://huggingface.co/empero-ai/Qwen3.8-2B-Distill/raw/main/README.md

Encoders / rerankers:
- https://huggingface.co/api/models/xnohat/granite-embedding-97m-multilingual-r2-GGUF/tree/main
- https://huggingface.co/ibm-granite/granite-embedding-97m-multilingual-r2/raw/main/README.md
- https://huggingface.co/api/models/Q-P1NG/multilingual-reranker-small-GGUF/tree/main
- https://huggingface.co/Horizon-Labs/multilingual-reranker-small/raw/main/README.md
- https://huggingface.co/api/models/ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF/tree/main

Extraction:
- https://huggingface.co/api/models/QuantFactory/NuExtract-1.5-tiny-GGUF/tree/main
- https://huggingface.co/numind/NuExtract-1.5-tiny/raw/main/README.md
- https://huggingface.co/api/models/EmergentMethods/gliner_medium_news-v2.1/tree/main
- https://huggingface.co/api/models/fastino/gliner2-base-v1/tree/main

Decision-models conflict:
- https://huggingface.co/blog/ggml-org/decision-models-in-llamacpp
- https://huggingface.co/3ntr0py-t4m3r/GLiNER2.5-Decide-GGUF/raw/main/README.md

Classifiers (only if a classifier is used as a feature or teacher):
- https://huggingface.co/tanaos/tanaos-spam-detection-v1/raw/main/config.json
- https://huggingface.co/alt-gnome/spam-detector-v0.2/raw/main/README.md
- https://huggingface.co/api/models/onnx-community/tanaos-spam-detection-v1-ONNX/tree/main

## Sub-questions
1. **Small generative GGUF fine-tunes/distills, 2025-11..2026-12.** Child: researcher. Relevance: "the only untested generative candidates worth one eval run each alongside Qwen3.5-2B Q4_0. No task-tuned triage model exists in the data."
2. **Spam/ad/news text-classifiers.** Child: researcher. Relevance: "triage reachable with a small classifier only after training on our keep/drop labels; public spam models are a baseline/teacher at best."
3. **Rerankers/embedders/NLI.** Child: researcher. Relevance: "supplies the encoder path for Relevance: Granite-97M gate plus a borderline cross-encoder, which also feeds triage features, within budget."
4. **Entity/notes extractors.** Child: researcher. Relevance: "NuExtract-1.5-tiny is the one extraction option on the existing llama.cpp runtime; GLiNER is a fallback needing onnxruntime."

## Agents used
| agent | authored / reused / stock | sub-question | level |
|---|---|---|---|
| deep-researcher | stock | root orchestrator (also read gguf_trending + tg_trending) | 0 |
| researcher | stock | small generative GGUF fine-tunes/distills | 1 |
| researcher | stock | spam/ad/news classifiers | 1 |
| researcher | stock | rerankers / embedders / zero-shot NLI | 1 |
| researcher | stock | entity / notes extractors | 1 |

## Orchestrator verification (2026-12-23, HF API fetched directly)

Exact file sizes (HF tree API): MiniCPM5-1B Q4_K_M 688MB / Q8_0 1154MB; MiniCPM5-2B Q4_K_M 1561MB (over budget); Qwen3.8-2B-Distill Q4_K_M 1312MB (third-party empero-ai distill of Qwen3.5-2B, always emits `<think>` = slow on phone, provenance unverified); granite-4.0-1b Q4_0 975MB; Ternary-Bonsai-2-2B PQ2_0 517MB; granite-embedding-97M-multilingual-r2 Q8_0 115MB; multilingual-reranker-small-v1.2 Q8_0 164MB; qwen3-reranker-0.6b-q8_0 639MB; NuExtract-1.5-tiny Q4_0 429MB; multilingual-e5-small-q8_0 132MB.

**Decision models — conflict resolved: real.** HF blog "New in llama.cpp: Decision Models" (ggml-org, 2026-10-02, PR #29818): `/v1/systemone` endpoint scores caller-given options in one forward pass, no generation. Question types: `choice` (options + probabilities), `score` (2-10 levels → expected level), `noul` (yes/no probability). Models: **Julia-1 144M (mmBERT-small, 50+ languages, Apache-2.0) — `ggml-org/Julia-1-GGUF` `Julia-1-Q8_0.gguf` 168MB**; Laya 421M (ModernBERT-large, English) `ggml-org/Laya-GGUF` `Laya-Q8_0.gguf` 449MB; Kev-4B and larger (over budget). Tip from blog: describe each option; pick per-model confidence cutoff.
Phone llama.cpp e43fe3b (2026-12-11) source contains server-decision.cpp/systemone → endpoint available without rebuild (unverified at runtime).

**Revised top pick:** Julia-1 Q8_0 via `/v1/systemone` — triage = `score` (0-10 levels with described criteria) + `noul` "is this an ad/spam/promo?"; relevance = `noul` "does this page report the same news event as the subject?". Zero-shot, no training set needed, encoder-sized (expected sub-second to few-second on A53, unmeasured). Run it through the existing ~/eval harness gate before anything else; fall back to Laya (English only) or the embedder+trained-head route if it fails.
