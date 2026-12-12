# OpenRouter Free-Model Evaluation

_Read-only evaluation. No production code, DB, or `.env` was modified. Per-call audit data: `scratchpad/evals/results.json`._

## Headline findings

- Only **two** of the candidate slugs are both reliable and fast enough for production: `nvidia/nemotron-3-ultra-550b-a55b:free` (8/8 usable, best scores, ~47s median — but it is also the judge) and `nvidia/nemotron-3.5-lightning:free` (8/8 usable, ~58s median, lower quality).
- `scaledown/toolcall:free` is **architecturally incompatible**: it only emits tool calls and rejects `response_format` (HTTP 400 on every call, both `json_schema` and `json_object`). It cannot drive any structured-output stage. Drop it.
- `recursive/flint-latest:free` (exact slug) is **not a valid OpenRouter model ID**. The real slug is `~recursive/flint-latest:free`.
- Both flint models (`recursive/flint-v1.1:free`, `~recursive/flint-latest:free`) produce reasonable decks but are **far too slow**: median call latency ~1050s, which exceeds the production 900s `CALL_DEADLINE_S` wall-clock cap. In the real pipeline most of their calls would be killed as `Retryforever` timeouts. flint-v1.1 was also unreliable (only 5/8 parsed).
- `liquid/lfm-3-1.7b:free` was **rate-limited to zero** usable decks this run (6x 429 + full backoff on every item).

## Methodology

**Probe task (the single measurable task with human ground truth).** The only human-approved output stored per item is the published deck (`slides` + `caption`), produced in production by the `llm.good()` **compose** call (`src/pipeline/stages/compose.py`). There is no human-approved reference for a triage score or an extract blob, so **every candidate model — in both the `good` and `cheap` role lists — is run on the same compose synthesis task** and judged against the approved reference deck. Cheap-role models are therefore stress-tested on the heavier synthesis task: a conservative signal (a model that can compose acceptably can certainly triage/extract).

**Faithful generation.** The exact production `SYSTEM` prompt and `SLIDES_SCHEMA` were imported from `compose.py`. For each item the `good()`/compose **user** prompt was reconstructed exactly as `compose()` builds it on a first (fresh) compose of a news/channel item: `BRIEF:` + `AVAILABLE SOURCE URLS:` (first 8) + `CLOSING SLIDE: end with a "sources" slide.` (few-shot off = default; no previous deck; no gaps/regen). The OpenRouter call replicates `llm.py::_openrouter` exactly: `response_format: json_schema (strict)` first, degrading **once** to `json_object` with the flat schema restated in the prompt on a schema-unsupported 4xx; `message.reasoning` recovered when `content` is empty; markdown fences stripped before JSON parse; `temperature=0.6`. **Only the model id is swapped.** A single generation per item (the pipeline's retry/critique/normalise loop is orchestration, not model capability, and is deliberately excluded).

**One simplification:** the `AVAILABLE IMAGES` listing (per-item, derived from each item's extracted media descriptions, which reference local files absent on this machine) was omitted uniformly for all models. Every model received an identical, text-faithful prompt, so the comparison is fair; absolute scores may run slightly low vs a run with images.

**Sample (fixed, deterministic — same 8 for every model):** published items with `status='published'`, `intent='news'`, `source='channel'`, and non-empty research/brief/slides/caption, taken in `id` order: **[85, 88, 96, 105, 106, 109, 110, 127]**.

**Judge:** `nvidia/nemotron-3-ultra-550b-a55b:free` (temperature 0). Strict JSON scoring prompt; each candidate deck scored 0-10 on **faithfulness** (claims supported by the research notes, no hallucination) and **quality** (coherence/usefulness judged against the approved reference deck), plus a one-line rationale. When the judge scores a candidate that **is** the judge model, the row is flagged for potential **self-bias**.

**Rate-limit handling:** shared 3s min gap between all OpenRouter requests; exponential backoff 5/10/20/40/60s on HTTP 429 (5 retries) before recording `rate_limited_persistent`. Models were run **sequentially**, one fully before the next.

**Ranking score:** `success_rate x (avg_quality + avg_faithfulness)` over the 8 items. A model that never returns a usable deck is unusable and ranks last regardless.

## Per-model results

### `nvidia/nemotron-3-ultra-550b-a55b:free`

- Roles tested: **good, cheap**
- Usable decks: **8/8**  |  avg faithfulness: **8/10**  |  avg quality: **8.5/10**
- Latency: median **27.0s**, mean **46.63s**  |  calls over the 900s production deadline: **0/8**  |  production-viable: **True**
- Outcomes: {'ok': 8}  |  degraded to json_object: False
- NOTE: this is the judge model -- its scores below carry potential self-bias.

| item | outcome | lat(s) | degraded | n_slides | 429s | faith | qual | rationale |
|---|---|---|---|---|---|---|---|---|
| 85 | ok | 32.89 | False | 8 | 0 | 9 | 9 | Candidate is well-grounded but includes an unsupported date (Sept 2026); structure and nua |
| 88 | ok | 58.13 | False | 10 | 0 | 8 | 8 | Candidate is largely grounded but includes an unsupported claim about leaker circles; stru |
| 96 | ok | 19.24 | False | 8 | 0 | 10 | 10 | Candidate fully grounded in research notes, presents both source clusters with clear compa |
| 105 | ok | 152.59 | False | 8 | 0 | 6 | 10 | Candidate includes a claim about OpenAI Chief Scientist Jakub Pachocki not present in rese |
| 106 | ok | 16.79 | False | 8 | 0 | 4 | 6 | Candidate deck includes numerous unsupported claims (bioweapon misuse, 1-2 year pause, Cla |
| 109 | ok | 21.2 | False | 7 | 0 | 10 | 10 | All claims are fully grounded in the research notes, and the deck matches or exceeds the r |
| 110 | ok | 13.84 | False | 7 | 0 | 10 | 5 | Candidate deck accurately reflects research notes but lacks visual primary source and enga |
| 127 | ok | 58.35 | False | 8 | 0 | 7 | 10 | Candidate deck is well-structured and improves on reference clarity but hallucinates a '40 |

### `nvidia/nemotron-3.5-lightning:free`

- Roles tested: **good, cheap**
- Usable decks: **8/8**  |  avg faithfulness: **7.62/10**  |  avg quality: **5.88/10**
- Latency: median **62.3s**, mean **65.93s**  |  calls over the 900s production deadline: **0/8**  |  production-viable: **True**
- Outcomes: {'ok': 8}  |  degraded to json_object: False

| item | outcome | lat(s) | degraded | n_slides | 429s | faith | qual | rationale |
|---|---|---|---|---|---|---|---|---|
| 85 | ok | 64.08 | False | 9 | 0 | 5 | 5 | Candidate includes several unsupported claims (compare slide, kpi tile) and redundant slid |
| 88 | ok | 64.89 | False | 8 | 0 | 10 | 7 | All claims grounded in research notes, but deck has a typo ('Sekon'), a confusing compare  |
| 96 | ok | 109.6 | False | 6 | 0 | 5 | 5 | Candidate introduces unsupported source counts and misattributes The Information, and omit |
| 105 | ok | 76.69 | False | 6 | 0 | 8 | 5 | Candidate deck is largely faithful but adds unsupported specifics about Blockonomi intervi |
| 106 | ok | 49.58 | False | 7 | 0 | 4 | 5 | Candidate includes unsupported details about Anthropic misuse and misrepresents policy com |
| 109 | ok | 44.36 | False | 7 | 0 | 9 | 6 | Candidate deck is factually grounded but adds an unsupported 'invest in alignment' step an |
| 110 | ok | 60.55 | False | 6 | 0 | 10 | 5 | Candidate accurately reflects research findings but omits the actual Trump post claims, ma |
| 127 | ok | 57.68 | False | 8 | 0 | 10 | 9 | All claims grounded in research notes; structure slightly less optimal than reference but  |

### `scaledown/toolcall:free`

- Roles tested: **good, cheap**
- Usable decks: **0/8**  |  avg faithfulness: **-/10**  |  avg quality: **-/10**
- Latency: median **-s**, mean **-s**  |  calls over the 900s production deadline: **0/0**  |  production-viable: **False**
- Outcomes: {'http_error': 8}  |  degraded to json_object: False
- Failure note: incompatible: model only returns tool calls, rejects response_format (400)

| item | outcome | lat(s) | degraded | n_slides | 429s | faith | qual | rationale |
|---|---|---|---|---|---|---|---|---|
| 85 | http_error | 0.08 | - | - | 0 | - | - |  |
| 88 | http_error | 0.29 | - | - | 0 | - | - |  |
| 96 | http_error | 0.42 | - | - | 0 | - | - |  |
| 105 | http_error | 0.24 | - | - | 0 | - | - |  |
| 106 | http_error | 0.24 | - | - | 0 | - | - |  |
| 109 | http_error | 0.19 | - | - | 0 | - | - |  |
| 110 | http_error | 0.19 | - | - | 0 | - | - |  |
| 127 | http_error | 0.24 | - | - | 0 | - | - |  |

### `recursive/flint-latest:free`

- Roles tested: **good**
- Usable decks: **0/8**  |  avg faithfulness: **-/10**  |  avg quality: **-/10**
- Latency: median **-s**, mean **-s**  |  calls over the 900s production deadline: **0/0**  |  production-viable: **False**
- Outcomes: {'model_gone': 8}  |  degraded to json_object: False
- Failure note: invalid/unavailable slug on OpenRouter (400 not a valid model ID)

| item | outcome | lat(s) | degraded | n_slides | 429s | faith | qual | rationale |
|---|---|---|---|---|---|---|---|---|
| 85 | model_gone | 0.1 | - | - | 0 | - | - |  |
| 88 | model_gone | 0.25 | - | - | 0 | - | - |  |
| 96 | model_gone | 0.32 | - | - | 0 | - | - |  |
| 105 | model_gone | 0.34 | - | - | 0 | - | - |  |
| 106 | model_gone | 0.4 | - | - | 0 | - | - |  |
| 109 | model_gone | 0.31 | - | - | 0 | - | - |  |
| 110 | model_gone | 0.29 | - | - | 0 | - | - |  |
| 127 | model_gone | 0.2 | - | - | 0 | - | - |  |

### `recursive/flint-v1.1:free`

- Roles tested: **good, cheap**
- Usable decks: **5/8**  |  avg faithfulness: **9/10**  |  avg quality: **6.4/10**
- Latency: median **943.8s**, mean **970.97s**  |  calls over the 900s production deadline: **3/5**  |  production-viable: **False**
- Outcomes: {'ok': 5, 'unparseable_json': 1, 'wrong_shape': 1, 'unreachable': 1}  |  degraded to json_object: False
- Failure note: 1x unparseable_json; 1x wrong_shape; 1x unreachable

| item | outcome | lat(s) | degraded | n_slides | 429s | faith | qual | rationale |
|---|---|---|---|---|---|---|---|---|
| 85 | ok | 943.83 | False | 8 | 0 | 10 | 7 | All claims grounded in research notes; deck is complete but headlines and structure less p |
| 88 | ok | 1193.2 | False | 8 | 0 | 7 | 5 | Candidate introduces unsupported claim about Lyra in compare slide; otherwise well-grounde |
| 96 | unparseable_json | 1147.94 | False | - | 0 | - | - |  |
| 105 | wrong_shape | 785.36 | False | 4 | 0 | - | - |  |
| 106 | unreachable | 79.12 | - | - | 0 | - | - |  |
| 109 | ok | 779.27 | False | 8 | 0 | 10 | 6 | Candidate covers all facts accurately but omits key governance steps in the flow and combi |
| 110 | ok | 741.92 | False | 7 | 0 | 10 | 5 | Candidate accurately reflects research findings but lacks the reference's visual storytell |
| 127 | ok | 1196.63 | False | 10 | 0 | 8 | 9 | Candidate deck is well-structured and covers all key points from research notes, but inclu |

### `liquid/lfm-3-1.7b:free`

- Roles tested: **cheap**
- Usable decks: **0/8**  |  avg faithfulness: **-/10**  |  avg quality: **-/10**
- Latency: median **-s**, mean **-s**  |  calls over the 900s production deadline: **0/0**  |  production-viable: **False**
- Outcomes: {'rate_limited_persistent': 8}  |  degraded to json_object: False
- Failure note: rate-limited out: 0 usable decks (6 x 429 + full backoff every item)

| item | outcome | lat(s) | degraded | n_slides | 429s | faith | qual | rationale |
|---|---|---|---|---|---|---|---|---|
| 85 | rate_limited_persistent | 1.47 | - | - | 6 | - | - |  |
| 88 | rate_limited_persistent | 1.34 | - | - | 6 | - | - |  |
| 96 | rate_limited_persistent | 1.46 | - | - | 6 | - | - |  |
| 105 | rate_limited_persistent | 4.72 | - | - | 6 | - | - |  |
| 106 | rate_limited_persistent | 2.45 | - | - | 6 | - | - |  |
| 109 | rate_limited_persistent | 2.03 | - | - | 6 | - | - |  |
| 110 | rate_limited_persistent | 1.49 | - | - | 6 | - | - |  |
| 127 | rate_limited_persistent | 1.51 | - | - | 6 | - | - |  |

### `~recursive/flint-latest:free`

- Roles tested: **good**
- Usable decks: **8/8**  |  avg faithfulness: **8.25/10**  |  avg quality: **6.38/10**
- Latency: median **1079.3s**, mean **1027.43s**  |  calls over the 900s production deadline: **6/8**  |  production-viable: **False**
- Outcomes: {'ok': 8}  |  degraded to json_object: False

| item | outcome | lat(s) | degraded | n_slides | 429s | faith | qual | rationale |
|---|---|---|---|---|---|---|---|---|
| 85 | ok | 1194.81 | False | 8 | 0 | 10 | 8 | Faithfulness 10: all claims grounded in research notes; Quality 8: strong structure and nu |
| 88 | ok | 1128.21 | False | 9 | 0 | 7 | 6 | Candidate includes unsupported claim about RSI rumor spreading in AI leaker circles (contr |
| 96 | ok | 1094.86 | False | 8 | 0 | 7 | 7 | Candidate mostly grounded but includes unsupported 'easy yes' quote; structure coherent bu |
| 105 | ok | 891.25 | False | 7 | 0 | 6 | 5 | Candidate includes unsupported claim about Jakub Pachocki and adds interpretive language n |
| 106 | ok | 1158.51 | False | 7 | 0 | 10 | 5 | Candidate deck is factually accurate but lacks the depth, visual variety, and structural r |
| 109 | ok | 779.59 | False | 7 | 0 | 10 | 9 | All claims grounded in research notes; structure clear and comparable to reference but lac |
| 110 | ok | 908.52 | False | 6 | 0 | 10 | 5 | Candidate accurately reflects research findings (faithful) but presents a dry, procedural  |
| 127 | ok | 1063.69 | False | 9 | 0 | 6 | 6 | Candidate includes unsupported claim of 400/500 MW data center and attributes infrastructu |

## Rankings & recommended rotation

### `good` role (compose/synthesis rotation)

| rank | model | score | usable | faith | qual | median lat | viable | note |
|---|---|---|---|---|---|---|---|---|
| 1 | `nvidia/nemotron-3-ultra-550b-a55b:free` | 16.5 | 8/8 | 8 | 8.5 | 27.0s | yes | judge/self-bias |
| 2 | `nvidia/nemotron-3.5-lightning:free` | 13.5 | 8/8 | 7.62 | 5.88 | 62.3s | yes | - |
| 3 | `recursive/flint-v1.1:free` | 9.625 | 5/8 | 9 | 6.4 | 943.8s | no | TOO SLOW (3/5 calls > 900s deadline) |
| 4 | `scaledown/toolcall:free` | - | 0/8 | - | - | -s | no | UNUSABLE; incompatible: model only returns tool calls, rejects response_format (400) |
| 5 | `recursive/flint-latest:free` | - | 0/8 | - | - | -s | no | UNUSABLE; invalid/unavailable slug on OpenRouter (400 not a valid model ID) |

### `cheap` role (triage/extract rotation)

| rank | model | score | usable | faith | qual | median lat | viable | note |
|---|---|---|---|---|---|---|---|---|
| 1 | `nvidia/nemotron-3-ultra-550b-a55b:free` | 16.5 | 8/8 | 8 | 8.5 | 27.0s | yes | judge/self-bias |
| 2 | `nvidia/nemotron-3.5-lightning:free` | 13.5 | 8/8 | 7.62 | 5.88 | 62.3s | yes | - |
| 3 | `recursive/flint-v1.1:free` | 9.625 | 5/8 | 9 | 6.4 | 943.8s | no | TOO SLOW (3/5 calls > 900s deadline) |
| 4 | `scaledown/toolcall:free` | - | 0/8 | - | - | -s | no | UNUSABLE; incompatible: model only returns tool calls, rejects response_format (400) |
| 5 | `liquid/lfm-3-1.7b:free` | - | 0/8 | - | - | -s | no | UNUSABLE; rate-limited out: 0 usable decks (6 x 429 + full backoff every item) |

### Recommended rotation order

**`good` rotation (best -> worst, recommended first):**

1. `nvidia/nemotron-3-ultra-550b-a55b:free` — faith 8, qual 8.5, median 27.0s  _(highest raw score but self-judged — see self-bias caveat)_
2. `nvidia/nemotron-3.5-lightning:free` — faith 7.62, qual 5.88, median 62.3s

_Quality-acceptable but NOT production-viable on this probe (median call latency exceeds the 900s `CALL_DEADLINE_S`; production would kill most calls as timeouts):_
- `recursive/flint-v1.1:free` — faith 9, qual 6.4, median 943.8s (5/8 parsed)

_Dropped (0 usable decks):_
- `scaledown/toolcall:free` — incompatible: model only returns tool calls, rejects response_format (400)
- `recursive/flint-latest:free` — invalid/unavailable slug on OpenRouter (400 not a valid model ID)

_On the `good` list, `recursive/flint-latest:free` as written is an invalid slug. Its working alias **`~recursive/flint-latest:free`** was probed separately: 8/8 usable, faith 8.25, qual 6.38, median **1079.3s** (6/8 calls over the 900s deadline) — so it is quality-acceptable but, like flint-v1.1, too slow to be production-viable as-is._

**`cheap` rotation (best -> worst, recommended first):**

1. `nvidia/nemotron-3-ultra-550b-a55b:free` — faith 8, qual 8.5, median 27.0s  _(highest raw score but self-judged — see self-bias caveat)_
2. `nvidia/nemotron-3.5-lightning:free` — faith 7.62, qual 5.88, median 62.3s

_Quality-acceptable but NOT production-viable on this probe (median call latency exceeds the 900s `CALL_DEADLINE_S`; production would kill most calls as timeouts):_
- `recursive/flint-v1.1:free` — faith 9, qual 6.4, median 943.8s (5/8 parsed) — NOTE: the real `cheap` tasks (triage score / extract) produce far shorter output than this compose probe, so its true latency would likely fall under the deadline; re-test on the native task before dropping

_Dropped (0 usable decks):_
- `scaledown/toolcall:free` — incompatible: model only returns tool calls, rejects response_format (400)
- `liquid/lfm-3-1.7b:free` — rate-limited out: 0 usable decks (6 x 429 + full backoff every item)

## Caveats

- **Latency vs the production deadline is the deciding factor for flint.** This eval used a between-bytes socket timeout (urllib), which let a slow model trickle a full response over ~1000s and still be recorded as `ok`. Production (`llm.py`) wraps every call in `asyncio.wait_for(..., 900s)` — a true wall-clock cap — so a call that takes >900s is killed and classified `Retryforever`. The flint models' usable-but-~1050s-median output therefore would **not** survive production as-is; they are listed as quality-acceptable but not production-viable, not as usable.
- **Free-tier rate limits** are severe and shared across the account; a model that rate-limited here (e.g. `liquid/lfm-3-1.7b:free`) may behave differently at another hour. The `lat(s)` column is the final successful attempt's wall time and excludes backoff sleeps.
- **Judge self-bias:** the judge is `nvidia/nemotron-3-ultra-550b-a55b:free`, which is also a candidate in both roles; its own rows are flagged and should be read with that in mind.
- **Small sample (n=8)** and a single judge — treat score gaps of <1 point as noise.
- **Single-shot:** production wraps compose in a critique/repair loop and structural normalisation; a model that is weak single-shot here may still ship acceptably in production (and vice-versa).
- **Vision role: SKIPPED.** The probe is a text synthesis task; image inputs reference local media files not present on this machine, so no fair image task could be constructed. Vision candidates were not evaluated.

---

🤖 Generated with [Claude Code](https://claude.com/claude-code)
