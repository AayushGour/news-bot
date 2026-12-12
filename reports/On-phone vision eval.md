# On-phone vision model eval

**Date:** 2026-12-11 · run on the phone (Infinix X650C, Helio P22, 4 GB RAM, ~1.8 GB free)
**Goal:** pick a small open vision+text model to run locally on the phone as the
**last-resort vision fallback** (fires only when every free OpenRouter vision
model is down — see [deploy-phone](../docs/deploy-phone.md) §6).
**Method:** `llama-server` (native build) per model, thread-capped `-t 4`, ctx
4096, over 4 real pipeline source images, running the actual extract vision
prompt (transcribe / describe / rate). Measured load time, latency per image,
peak RSS, output. One model at a time so RAM never holds two.

## Results

| Model | Files | Usable | Load | Latency/img | Peak RSS | Output |
|---|---|---|---|---|---|---|
| SmolVLM-256M | 167+99 MB | 4/4 | 3.2s | **55–161s** | **568 MB** | thin — logos OK, fails on text-heavy images |
| **SmolVLM-500M** | 417+104 MB | 4/4 | 6.1s | 61–264s | 1118 MB | **accurate + detailed; the viable pick** |
| InternVL3-1B | 644+317 MB | 2/4 | 8.1s | **518–600s+** | 1244 MB | best prose, but **times out** on complex images |
| Qwen2-VL-2B | 986+710 MB | — | — | — | — | **not run — ~1.7 GB OOMs the phone** |

## Per-image output (quality is what matters for a transcriber)

**SmolVLM-256M** — reads simple signage, but collapses on dense text:
- news screenshot → `"Tech news & tricks."` (useless, 161s)
- `"A building with the word paloalto on it."` · `"a logo for Fortinet"`

**SmolVLM-500M** — accurate, and actually transcribes dense text:
- news screenshot → 2196-char transcription of the Nvidia story (detailed, some repetition), 264s
- `"A building with a sign that says paloalto networks."` · `"A computer server room with a Fortinet logo."` (~60s each)

**InternVL3-1B** — richest descriptions (`"three orange squares arranged in a diamond"`), but 2 of 4 images hit the 600 s timeout; the two that finished took ~520 s each. Too slow to be usable on this CPU.

## Recommendation

**Use `SmolVLM-500M-Instruct` (Q8_0) as the on-phone vision fallback.**

- Only model with both acceptable quality **and** viability on this hardware.
- 256M is too weak (misses text-heavy images — the common case for news screenshots).
- InternVL3-1B is higher quality but times out; Qwen2-VL-2B (and anything ≥2 B) OOMs the 1.8 GB free RAM.
- ~60–260 s/image and ~1.1 GB RSS is fine for a **last-resort** fallback that fires
  only when all free OpenRouter vision is down and loads on demand — it is **not**
  suitable as the primary vision path.

### Wiring it (already downloaded on the phone)

```bash
# serve it, thread-capped so it can't starve the 9-service stack
llama-server -m ~/models/SmolVLM-500M-Instruct-Q8_0.gguf \
  --mmproj ~/models/mmproj-SmolVLM-500M-Instruct-f16.gguf \
  --host 127.0.0.1 --port 8099 -t 2 -c 4096 --no-webui
```
```bash
# .env — make it the tail of the vision rotation, before degrade
LOCAL_VISION_URL=http://127.0.0.1:8099/v1/chat/completions
OPENROUTER_MODELS_VISION=nvidia/nemotron-3.5-super-vl:free,google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free,local:smolvlm
```
Chain becomes: free OpenRouter vision (rotation) → on-phone SmolVLM-500M → degrade & ship text-first.

> Caution: loading SmolVLM-500M needs ~1.1 GB; on this phone with the full stack
> running, free RAM dips low during a call. Keep `-t 2`, a small context, and let
> `llama-server` unload between calls. Qwen2-VL-2B's load was aborted mid-eval
> because it drove free RAM to ~50 MB — a hard OOM risk to the stack.
