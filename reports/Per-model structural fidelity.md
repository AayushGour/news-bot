# Per-model structural fidelity vs approved decks

**Date:** 2026-12-11 · run on the phone (OpenRouter free tier) · tightened compose prompt active
**Method:** force each model for the `good`+`cheap` roles (vision left on default), regenerate 5 approved items (1354, 1352, 1351, 1350, 1349) via `compose()`, compare the regenerated deck's shape to the stored approved deck.
**Metrics:** slide-count parity (within ±1), type-sequence match (same type at same position / approved length), caption length vs the new 150–280 char target band, wall time, failures.

> Caveat: the run hit peak free-tier saturation. The two **gemma** models were 429-rate-limited to zero usable decks, so their text quality is **untested here**, not judged bad. `muse-ember-1.1` is not a usable text model (unreachable / image model). Only the two nemotron models produced decks.

## Ranked summary (usable models)

| Model | Usable | Mean time | Count-parity | Type-match | Mean caption | Cap in 150–280 band |
|---|---|---|---|---|---|---|
| `nvidia/nemotron-3.5-lightning:free` | 5/5 | **275.1s** (slow) | **100%** | **70%** | **262 ch** | **60%** |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | 5/5 | **49.9s** (fast) | 80% | 31% | 364 ch | 20% |
| `google/gemma-4-31b-it:free` | 0/5 | — | — | — | — | — (429 rate-limited) |
| `google/gemma-4-26b-a4b-it:free` | 0/5 | — | — | — | — | — (429 rate-limited) |
| `meta/muse-ember-1.1:free` | 0/5 | — | — | — | — | — (unreachable / not text) |

## The core tradeoff: speed vs structural fidelity

- **`nemotron-3-ultra`** — fast (~50s) and 100% reliable, but **does not respect the tightened structure**: captions still bloat (mean 364 ch, only 20% land in the 150–280 band; one hit 462 ch), and type-sequence match is low (31%). Slide count is close (80% parity). It writes good decks, just not *these* decks — it reshapes freely.
- **`nemotron-3.5-lightning`** — **much better structural fidelity**: 100% slide-count parity, 70% type-match, captions mostly tight (mean 262 ch, 60% in band). But **~5× slower** (mean 275s; item 1352 took **536s**, close to the 900s call deadline) — a latency risk under load.

The prompt tightening (caption 150–280 target, "7–9 slides, don't pad") **worked on lightning, was ignored by ultra.** A larger model exercises more editorial freedom; the smaller one follows the template.

### Per-item detail

**`nemotron-3-ultra`** (fast, loose)
| item | slides (regen v appr) | type-match | caption (regen v appr) | time |
|---|---|---|---|---|
| 1354 | 10 v 9 | 56% | 240 v 152 | 60.0s |
| 1352 | 10 v 8 | 25% | 439 v 164 | 32.9s |
| 1351 | 8 v 9 | 33% | 335 v 285 | 47.3s |
| 1350 | 10 v 10 | 30% | 462 v 187 | 45.8s |
| 1349 | 9 v 8 | 12% | 345 v 222 | 63.4s |

**`nemotron-3.5-lightning`** (slow, tight)
| item | slides (regen v appr) | type-match | caption (regen v appr) | time |
|---|---|---|---|---|
| 1354 | 10 v 9 | 67% | 316 v 152 | 175.4s |
| 1352 | 8 v 8 | **100%** | 229 v 164 | 536.0s |
| 1351 | 8 v 9 | 44% | 297 v 285 | 170.0s |
| 1350 | 10 v 10 | **90%** | 249 v 187 | 157.4s |
| 1349 | 8 v 8 | 50% | 219 v 222 | 336.5s |

## Recommendations

1. **Keep the current rotation head = `nemotron-3-ultra`** for throughput (50s vs 275s matters when a queue backs up). Lightning stays as the fallback.
2. **Caption bloat is a prompt-only control and ultra ignores it.** If tighter captions matter, enforce them in code (truncate/validate caption to ~280 ch post-generation) rather than trusting the prompt — a one-line guard beats a larger prompt.
3. **Type-sequence match is not a strong quality signal** — a different-but-valid editorial structure is expected from regeneration, not a defect. Slide-count parity + caption length + "deck is usable" are the signals that matter.
4. **Re-test the gemma text models off-peak** — they were rate-limited out here, so their text fidelity is unknown. They are needed anyway as the **vision** rotation.
5. The earlier eval (`reports/OpenRouter free model evals.md`) still holds: only these two nemotron models are production-viable on the free tier today.
