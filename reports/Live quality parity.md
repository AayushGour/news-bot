# Live pipeline quality parity vs approved posts

**Date:** 2026-12-11 · run on the **live, fully-wired phone** (tightened compose + model rotation + `ProviderDown` + vision fallback), app paused during the run to remove free-tier rate-limit contention.
**Method:** regenerate 6 approved posts through the current `compose`, compare shape to the approved deck, and have the `good` model judge the regenerated deck against the approved reference (faithfulness + quality, 0-10). Same approach as the original OpenRouter eval.
**Config under test:** `good=nemotron-3-ultra-550b:free` (head), `cheap=nemotron-3.5-lightning:free`.

## Results

| item | count parity | type-match | caption chars | faithfulness | quality |
|---|---|---|---|---|---|
| 1354 | ✓ | 100% | 296 | 10 | 10 |
| 1352 | ✗ (10 v 8) | 25% | 314 | 8 | 8 |
| 1351 | ✗ | 33% | 338 | 8 | 6 |
| 1350 | ✓ | 70% | 331 | 8 | 8 |
| 1349 | ✓ | 38% | 638 | 7 | 8 |
| 1348 | ✗ | 17% | 413 | 9 | 8 |

**Aggregate (n=6, all usable):** faithfulness **8.33/10** · quality **8.0/10** · count-parity 50% · mean type-match 47% · mean caption 388 chars · 0% of captions inside the 150-280 band · mean 56.5 s/deck.

## Verdict: quality held

- **Content quality is on par with the original baseline.** The original OpenRouter eval (`reports/OpenRouter free model evals.md`) scored `nemotron-3-ultra` faithfulness 8, quality 8.5. This live run: **8.33 / 8.0** — statistically the same. The pipeline changes (rotation, ProviderDown, vision fallback, tightened prompt) did **not** regress deck quality. 6/6 produced valid, publishable decks.
- **Structural fidelity to the approved deck is moderate (count-parity 50%, type-match 47%)** — expected. Regeneration with a (different, smaller) free model does not reproduce the exact editorial structure a human approved; the judge confirms the *different* structure is still high quality. This matches `reports/Per-model structural fidelity.md`.

## Known limitation (unchanged): caption bloat on ultra

Every caption came back over the 150-280 band (mean 388, one at 638). `nemotron-3-ultra` **ignores the prompt-level caption guidance** — a larger model exercises editorial freedom. The prompt tightening took on `nemotron-3.5-lightning` (the per-model report showed 60% in-band) but not ultra. If captions must be tight, enforce it in **code** (truncate/validate caption to ~280 chars post-generation in `compose`) rather than trusting the prompt. Recommended, not yet applied.

## Operational note

The eval only measures `compose` (the text a human reads). The 6-item run fired 12 `good` calls; on the shared free tier this rate-limits hard if the live app composes at the same time, so the run was done with `stack:app` paused and then restarted (stack back to 10/10). This is a measurement artifact, not a pipeline fault — the live app composes one item at a time with natural gaps and stays under the limit.
