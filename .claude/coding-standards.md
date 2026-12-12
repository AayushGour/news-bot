# Coding standards — telegram-automation

Owner: architect (seed) · senior-dev refines. Grep this before building; match it.

## Non-negotiables (every project, every agent, regardless of stack)
- **DRY** — no copy-pasted logic. Extract to a shared function/module the *second* a real duplicate appears (not preemptively).
- **No magic strings/numbers** — every literal used more than once, or that carries meaning (status codes, keys, routes, error messages, thresholds), lives in one `constants` module. Nothing else hardcodes it inline.
- **Config in one place** — all env vars read through a single config module (e.g. `config.py` / `config.ts`); rest of the codebase imports from it. Never scatter raw `process.env.*` / `os.environ.*` calls through business logic.
- **Consistency** — one way to do a thing per project (naming, error handling, file layout). New code matches existing patterns; don't introduce a second convention.
- **Reusability + separation of concerns** — one module = one responsibility. Business logic separate from I/O/framework glue. Prefer composition over duplication.
- **Lint clean, enforced not optional** — formatter + linter run and pass before handoff (pre-commit or CI gate, not manual discipline). Zero new lint errors on touched files.

## Stack

- Language + version: Python, `requires-python = ">=3.13"`. `from __future__ import annotations` at the top of every module.
- Framework(s): asyncio throughout. Telethon (channel listener) + aiogram (operator bot) + aiohttp (loopback dashboard) + httpx (all outbound HTTP) + Jinja2 (slide templates) + Playwright/Chromium (slide rendering, in its own subprocess) + aiosqlite (state).
- Formatter / linter: `./.venv/bin/ruff check src tests scripts` (after `uv sync --extra dev`) and `./.venv/bin/ruff format --check`. **Always the pinned binary in `.venv`, never an unpinned `uvx` invocation** — `ruff` is now a pinned dev dependency (`ruff==0.16.8`) with an explicit `[tool.ruff.lint] select` list in `pyproject.toml` (T79/D33). Resolving ruff through `uvx` instead bypasses both the pin and the select list, fetching whatever build is newest at invocation — that drift is exactly why three agents once got three different finding counts on the same tree. The pinned command is reproducible; the unpinned one is not.
- Test framework + how to run: pytest, `asyncio_mode = "auto"`, `pythonpath = ["src"]`.
  ```
  uv sync --extra dev            # REQUIRED — a missing hypothesis/jsonschema is a
                                 # collection error and 0 tests run, not a skip (T91)
  ./.venv/bin/python -m pytest -q
  ./.venv/bin/python -m pytest tests/stages/test_compose.py -q   # one file
  ```
  `tests/stages/test_render.py` drives real Chromium and is slow. 5 async tests are a known latent race under full-suite load (D24, T89) — a flake there is not automatically your regression, but say so out loud rather than re-running until green. **Do not add a sixth browser-driving test to the suite** (D44): layout facts are established by `scripts/measure_slide_capacity.py` and its pasted table, not by a suite assertion.
- Naming conventions: `snake_case` functions/modules, `UPPER_SNAKE` module constants, `_leading_underscore` for module-private. Stage entry points are verbs (`compose`, `render`, `research`); pure helpers are nouns or predicates (`usable_images`, `gap_slides`, `code_preserved`).
- Error handling pattern: the taxonomy in `src/pipeline/errors.py` **is** the control flow, and `worker._run_one` dispatches on it. Raise the right one; never raise a bare `Exception` to mean something specific.
  - `Retryable` — this item, transient. Spends an attempt.
  - `Retryforever` — infrastructure is down. Does **not** spend an attempt (a provider 404 is ours, not the item's — T54).
  - `Terminal` — will never succeed; notify the operator.
  - `Recompose(slide_index, reason)` — rendered output did not fit; routes back to `SYNTHESIZED` (not `COMPOSED`, which would loop) with a `regen_note`.
  - `NeedsInput` — the stage cannot do its job honestly. Parks the item and asks the operator. Reserve it for genuine ambiguity; it costs a human. **`NeedsInput.fields` is the only channel that survives the park** (`worker._run_one:117-120` → `conversation.ask` → `db.transition`) — see house rule 14.
- Folder / module layout:
  ```
  src/pipeline/            stage-independent core: worker, db, models, llm, config,
                           errors, budget, integrity, quality, conversation, coverage
  src/pipeline/stages/     one file per pipeline stage (compose, render, research, ...)
  templates/               base.html.j2 + slides/<type>.html.j2, one per slide type
  config/themes/*.json     11 theme files -> 5 CSS styles (signal, newsprint,
                           blockprint, aurora, sketchbook)
  scripts/                 operator + eval tooling (eval_compose, preflight, mutate, smoke)
  tests/, tests/stages/    mirrors the source layout
  deployment/              "regular" deploy: docker/ (fonts.conf), install-launchd.sh,
                           com.aayush.newspipeline.plist (D343)
  phone/                   phone self-host deploy + ops: bin/ (gateway.py, svc,
                           start-stack.sh, run-*.sh, mediaproxy.py, apply-update.sh),
                           supervisord.conf, charge-watch.sh, convert-to-checkout.sh (D343).
                           Deploy/ops artifacts + phone docs ONLY — never importable
                           pipeline code; phone behaviour stays config-gated in src/pipeline/.
  docs/, docs/deploy/      product + architecture docs; docs/deploy/{phone,docker,common}.md
  ```
  `src/` is the standard src-layout root (packaging `where=["src"]`, pytest
  `pythonpath=["src"]`): the core package is `pipeline`, imported `from pipeline.…`.
  Do NOT flatten `src/pipeline/` into `src/` — pure import churn for no gain (D342).
  `phone/bin/gateway.py` is a stdlib-only (`http.server`) monitoring dashboard on :8900 —
  keep it framework-free, no new deps, no pipeline imports. Its mutating routes
  (`/charge`, `/update`) are reachable over Tailscale/LAN, so any mutating route needs
  the D348 auth (token + CSRF + confirm).
- Commit style: `type: what changed, in the voice of the defect` — e.g. `fix: a provider's 404 is infrastructure, not a bad request from us`. Present tense, lowercase after the colon, states the *rule now enforced* rather than the file touched.

## House rules this codebase has earned (follow these, they are not preferences)

1. **Constants live once, in the module that owns the concept, and are imported — never re-typed.**
   There is deliberately no `constants.py`: `compose.py` owns `MAX_SLIDES`, `errors.py` owns the
   taxonomy, `budget.py` owns `CHARS_PER_TOKEN`. That satisfies the non-negotiable above *only if
   nobody re-types the value.* Re-typed literals are bugs waiting to happen and two exist today —
   `MAX_LINKS = 10` vs the inline `slide["links"][:10]`, and `MAX_SOURCE_URLS = 4` vs the inline
   `slide["urls"][:4]`, both in `compose.py`. Fix the one you touch.
2. **A constant that encodes a limit must name where the limit comes from.**
   `MAX_SLIDES = 10  # Instagram carousel hard maximum` is good: a reader can tell it cannot move.
   A bare `[:4]` is not — nobody could tell whether it was a layout fact or a guess, and it took a
   user-visible defect to find out it was a guess. If you cannot cite the source of a limit,
   measure it (see rule 4) or do not write it. **Say which kind of limit it is.** A *platform*
   limit cannot move (`MAX_SLIDES`). A *measured layout* limit moves when the CSS moves. An
   *editorial* limit is a judgement call and may be changed by whoever owns the product — deriving
   one from a layout fact, as `enumerate_items.MAX_ITEMS` did, disguises a choice as a constraint.
3. **One registry, many readers — never a second copy of a contract.**
   `REQUIRED_BODY_FIELDS` / `SLIDE_TYPE_FIELDS` are the single source of truth for the slide
   contract; the JSON schema, `normalise_slides` and the tests all derive from them. The contract
   has nonetheless drifted into three places (schema, SYSTEM prompt prose, Jinja templates) and
   that drift has shipped bugs (D21). Derive, do not restate. If you must restate, add a test that
   asserts the two copies agree.
   **When a module may not import the owner of a contract** (see rule 6: `quality.py` imports only
   `re` and `unicodedata`), the agreement test goes in `tests/`, which may import both — and it
   **derives** the other side by *calling* the function that produces it rather than re-typing its
   literals. A test that re-types the literal is a third copy, not a pin.
4. **Guessed numbers get measured, and the measurement is the evidence.**
   `CHARS_PER_TOKEN` was lowered 3→2 on reasoning, not data, and left zero margin (D28). A number
   that governs behaviour is either cited from a platform limit or produced by a re-runnable
   measurement script whose output is pasted into the task log. "It looked about right" is not a
   source.
   **A measurement is only evidence if the configuration it was taken in is recorded with it.**
   A layout capacity depends on the fill text, on which sibling fields were present, on the theme,
   and on whether the renderer's shrink pass had run. "12 bullets fit" is not a fact; "12 bullets
   of 72 chars each fit under a 45-char headline with no `sub`, pre-shrink, minimum across all 11
   theme files, fill text `<generator>`" is. The script prints that header above its table and the
   constant's comment cites script + date + configuration. Corollary: **capacity is a surface, not
   a number** — the same field holds more short items than long ones, so measure
   `(type, field, chars-per-item) -> count` and read the row you need.
   Layout numbers go **stale** when `templates/base.html.j2`, a slide template or a theme file
   changes. Touching any of those means re-running `scripts/measure_slide_capacity.py` and
   re-pasting the table, in the same task. Nothing enforces this mechanically — the suite may not
   grow a sixth browser test (D44) — so it is a standard, and the reviewer checks it.
   **A harvested list is a measurement too.** `FILLER_PHRASES` was extracted from a corpus; that
   extraction is a script (`scripts/harvest_filler_phrases.py`), committed, with its configuration
   header — which corpus files, which validation status, which slide types, which date. A list
   whose provenance lives only in a task log is unverifiable the moment the log scrolls or the
   machine changes, because `data/` is gitignored.
   **A prevalence number is a measurement too, and it scopes the fix.** One item is a defect
   report, not a rate. Before a design re-architects anything, count the affected population in
   `data/app.db` — D104 turned "the fork is systemically mis-routing" into "1 of 7 multi-clause DM
   items", which is the difference between a rewrite and a tripwire.
5. **Schema is a request, not a guarantee — on every path.**
   No provider on this tier reliably enforces a JSON schema: OpenRouter returned field names
   nowhere in the schema despite `strict: true`, and Ollama ignores a top-level `oneOf` outright
   (D18, D27). Send the schema *and* enforce the same contract in code. `normalise_slides`' body
   check is load-bearing on the primary path as well as the fallback — do not remove it on the
   theory the schema covers it.
6. **No model ever judges another model's output.** Every metric in `pipeline/quality.py` and
   `scripts/eval_compose.py` is string/regex/set arithmetic. A judge shares the blind spots of the
   thing it grades and returns a number that feels like evidence without being any. `quality.py`
   importing only `re` and `unicodedata` is how this is enforced structurally — keep it that way.
   **Scope: this binds the METRICS, not the pipeline's control flow.** `coverage.unaddressed`
   deliberately asks a model whether the research material answers the operator's own words, and
   `compose`'s `check_deck` retry loop acts on a model verdict. Those judge material against a
   *human's* request, which is a different act from grading a model's prose — and they gate an
   item, they do not produce a number anything is baselined on. Do not "fix" them by this rule,
   and do not let a metric borrow their output.
   **The pre-render verifier (T218, `verify.py`) is the user's explicit request and sits on the
   control-flow side of this line only because it is ADVISORY** — it informs the human at the
   approval preview and gates nothing. See rule 15: nothing in `quality.py` or any eval may read
   its output, and it may not become a gate without a recorded, measured decision.
7. **Bytes may be dropped, never without a trace (D5) — and that now cuts both ways.**
   *Input side:* a cap derived from a real model context limit is legitimate; one that hides what
   it discarded is not. Fair-share across sources, an explicit `[... N chars omitted ...]` marker,
   and `kept + omitted == original` per source.
   *Output side (T101):* the same rule applies to anything that trims what the model produced. A
   silent `[:4]` that contradicts the headline rendered above it is the output-side form of the
   same defect. Every trim logs what it dropped, and no deck may assert a count it does not
   deliver.
   *And the count the deck asserts is the count it delivers (D43).* Where the material exists,
   the answer to "too many items for the layout" is to carry more per slide, not to quietly show
   fewer. Dropping is the last resort, and it is still logged with `kept + dropped == received`.
8. **A structural mistake with one right answer is repaired in code, not re-asked of the model.**
   `drop_duplicate_ctas`, `ensure_closing_slide`, `ensure_links_slide`, `_restore_repo_facts` are
   the pattern. A model call to fix something deterministic costs free-tier quota (account-wide
   20 RPM, ~25 calls per item — D8) and still might not comply. Ask again only when the fix
   genuinely requires judgement. **Plan the shape before you ask for it:** when the deck's shape
   is arithmetic (how many item slides, how many per slide), compute it first, generate the prompt
   from the plan, and reconcile the answer against the same plan. One planner, two readers.
9. **Free models only.** `config.py` refuses to start on a paid slug (T28) and rejects auto-router
   slugs (T69, D3/D13). Wall-clock and quota are spendable; dollars are not. Never add a
   dependency on a paid tier, and never narrow the `openrouter/` namespace ban to a slug list.
   **A design that adds model calls states its per-item delta against D8's 1000/day account-wide
   ceiling, in the task.** Splitting calls across `:free` slugs buys no extra quota, so "route it
   to a different model" is never the answer to a quota question.
10. **One live rep proves nothing.** These models are non-deterministic and the providers are
    inconsistent. A single observation has produced two wrong conclusions already (D9, D27). Any
    claim about provider or model behaviour needs several reps before it goes in
    `project-context.md`.
11. **A metric measures what it reads, and you must know who WROTE what it reads (D70, D75).**
    Rule 8 means this pipeline repairs decks in code — `ensure_closing_slide` writes
    "Follow for more" / "Daily tech, explained.", `ensure_links_slide` writes "All the links" /
    "Screenshot this slide.", `_restore_repo_facts` copies `note["detail"]` into a repo slide's
    `sub`. All of that lands in the same saved deck the eval then scores. So a metric whose
    docstring says it measures "what the model composed" is **false by construction** unless it
    excludes those slides, and `filler_count` spent its whole first life scoring our own strings
    (~90% of its hits).
    The distortion is **not one-directional and not intuitive**: pipeline CTA text is ungrounded,
    so it *deflates* `grounding_ratio`; `_restore_repo_facts`' `sub` fallback copies text that is
    verbatim in `source_text_from_item`, so it *inflates* the same metric on the same run.
    Therefore, before you add or rescope any metric in `quality.py`:
    - name the exact field set it reads, and for each field say whether the model, the pipeline, or
      the research notes wrote it;
    - say which direction each non-model source pushes the number, and by how much — *measured*,
      per rule 4, not reasoned;
    - if the answer is "mostly our own text", the metric is reporting on the pipeline. That may be
      worth knowing, but it is not a quality signal and must not carry composite weight.
    `bare_bullet_ratio` had this right from the start (it excludes `STRUCTURAL_SLIDE_TYPES` "to
    isolate the slides where the model actually chose"); the rest of the module did not. When two
    metrics in one module disagree about scope, that is a defect in the module, not a preference.
12. **`grounding_ratio` is the programme's anchor. Its inputs are frozen, and unfreezing one is a
    recorded decision, never a drive-by improvement (D14, D22, D23, D62, D70, D76).**
    Every acceptance criterion, every baseline comparison and every arm-vs-arm verdict is pinned to
    `grounding_ratio` precisely because it was identical across the v1→v2 metric boundary in all
    four measured cases, while the composite moved in *both* directions. That property is the only
    reason the recorded baselines in D22 still mean anything.
    Four things feed it, and editing any of them silently re-baselines every figure ever recorded:
    `deck_body_text` / `_slide_text`'s field set, `_fold_apostrophes`' normalisation,
    `_ngrams`' `n`, and `source_text_from_item`'s field set. The apostrophe fold alone was worth
    -0.0006 on real data — small, but it moved. Adding a U+2011 or U+202F fold (tempting, and
    correct in isolation — see D72) would move it again.
    So: **no change to those four lands in the same task as anything else.** It gets its own task,
    it re-measures both golden sets `doc`-only (D17), and it publishes old-vs-new side by side
    before anything else is allowed to cite the new number. A metric everything is pinned to is
    infrastructure, not code you tidy.
13. **`intent` is one scalar that switches five independent decisions, and its DEFAULT branch is
    silently wrong rather than loudly absent (item 238, 2026-09-27).**
    `item.intent` is written once, by a single `llm.cheap` call in `enumerate_items.classify()`,
    and then read by five unrelated readers:
    1. `__main__.research_or_enumerate` — **which machinery gathers the material at all**;
    2. `synthesize:183` — an 80-word framing paragraph (`LIST_SYSTEM`) vs a 250-word brief (`SYSTEM`);
    3. `compose:584/618/643/771` — whether the enumeration guard fires, whether `AVAILABLE SOURCE
       URLS` is included, whether the DECK SHAPE block fires, whether `item.research` reaches the
       prompt at all (`_notes_block`, T105/D50), and whether `_restore_repo_facts` /
       `ensure_links_slide` run;
    4. `config.few_shot_enabled:85` — whether a worked example is shown at all;
    5. `examples.pick:142` — which worked example.
    **Every one of those five tests `== "list"`.** So a NULL or unexpected `intent` does not fail,
    it takes the news branch — and item 238 was *gathered* as a list (4 scored repository
    candidates) and then *synthesized and composed* as news, because `intent` was dropped on the
    park/resume path (house rule 14). Material assembled by one machine, presented by another, with
    no error anywhere. That is the failure mode to design against: not a wrong value, a lost one.
    Two consequences already visible in the tree:
    - **`EXPLAINER_EXAMPLE`, `NEWS_EXAMPLE` and `examples.pick`'s whole `teaching` phrase tuple are
      unreachable under the shipped default.** `few_shot_enabled(mode="list", intent)` is true only
      when `intent == "list"`, and `pick` returns the list example for exactly that case. The two
      conditions are mutually exclusive, so `block()` is only ever called on the one branch whose
      example `pick` decides without consulting `teaching` at all. A committed, correct-looking
      detector for "this is a teaching ask" has never run in production.
    - a new intent member is **silently excluded** by `mode == "list"`, so adding one means
      restating that mode's semantics in the same task, not discovering it later from a deck with
      no example.
    So: the intent vocabulary lives in **one** place (`models.Intent`), never as bare `"list"` /
    `"news"` literals inside a branch; a test enumerates all five readers so a sixth cannot be
    added without appearing in it; every reader states what it does on an **unknown or absent**
    intent, and if the honest answer is "treat it as news" then the value must be impossible to
    lose rather than cheap to default. A downstream deterministic detector that contradicts the
    upstream classification is a **finding to act on**, never something to shadow behind an
    earlier branch.
14. **A field that crosses a stage boundary is written by the router, not by each raise site
    (item 238 / T160, 2026-09-27).**
    `NeedsInput.fields` (`conversation.py:40`) is the **only** channel that survives a park:
    `worker._run_one:117-120` hands it to `ask()`, which persists it; everything else the stage
    computed is discarded, and `requeue.py:28` clears `intent` on a `Status.TRIAGED` entry on the
    correct assumption that the stage will rewrite it. `/post` then resumes at `Status.RESEARCHED`
    writing only `{"answer": None, "question": None}` — deliberately skipping the gathering stage
    (its comment cites item 116: parked holding 8 notes, re-searched, came back with none, died at
    synthesize). **The skip is right; the missing key is the bug.** `enumerate_items.py:457` lists
    `research`, `clauses` and `gaps` and omits `intent`, so the one park path that fires precisely
    when clause coverage FAILED is also the one that loses the item's shape.
    The fix is structural, not disciplinary — **do not** answer this with "remember to add the key",
    and do not auto-derive `fields` from the stage's return dict either (a `NeedsInput` raised
    mid-stage has no return dict yet, and `enumerate_items.py:419` deliberately persists a
    *different, cheaper* note set than its eventual return). Instead:
    - the value is set by whoever **owns** it across the boundary. The router that classified the
      item augments `exc.fields` on the way past (`except NeedsInput: exc.fields.setdefault(...)`;
      re-raising works, `worker` reads `exc.fields` after the stage frame is gone), so no raise
      site inside the stage can forget it;
    - within a stage, every `NeedsInput` raise site carries every field a *downstream* stage reads
      that this stage has already determined — and a test enumerates the raise sites rather than
      trusting review to notice a new one;
    - when a park path and a success path write different field sets, say in a comment which
      difference is deliberate. `:419` vs `:457` differ for a real reason; `:457` vs `:460` did not.
15. **Local heavy models go through one lane; advisory checkers stay advisory (T218).**
    The host has 24 GB of unified memory and the image-check model (`qwen3.8:27b`, ~18 GB q4)
    cannot co-reside with the 4B text model. So:
    - **Every Ollama call goes through `LLMClient._ollama`, which holds the local lane.** Ordinary
      local calls take it *shared*; a call to a model flagged heavy takes it *exclusive*. No stage
      opens its own semaphore for this and no module posts to Ollama directly. The Ollama server
      env (`OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`) is the backstop, not the
      mechanism — the client must be correct on a default-configured server too.
    - **An advisory checker never raises into the item's flow.** Every failure — timeout, model
      missing, bad JSON, context too large — becomes a recorded `status` plus a *reason class*,
      and the stage returns exactly what it would have returned with the checker switched off. That
      equivalence is pinned by an unchanged-path test.
    - **Outcomes are computed in code from per-item structured fields, never from the model's own
      overall verdict.** Candidate indices and claim ids are code-assigned and range-checked; a
      missing rating is "not checked", never "fine". (Rule 5 applies: the schema is a request.)
    - **Advisory output is not a metric** (rule 6). Nothing in `quality.py`, `eval_*` or any
      baseline reads `items.verification`. It becomes a gate only through a recorded decision
      that cites `scripts/measure_verifier.py` output (rule 4).
    - **Model-written text shown to the operator is length-capped, and exception text never
      reaches the preview** — only the reason class (D166/T194 precedent: provider error bodies
      can echo content).
16. **Every shippable model-written value is checked in code against material a different writer
    produced (T257, D230-D234).** Code, quotes, numbers, URLs, repo facts and image identity are
    checked against the fetched page, raw_text or search fields. Unbacked values are dropped and
    logged (rule 7), never re-asked (rule 8). Model-written research notes count as evidence only
    after D232's write-time check against their own fetched page.
17. **No gate fails open on infra (T257, D235).** Faults that are not the item's own (config,
    outage, account) are `Retryforever`/`ConfigFault` or a startup refusal. `Retryable` is
    reserved for faults the item itself might cure on retry. Deterministic data faults are
    `Terminal` or `NeedsInput`. Advisory checkers (rule 15) still never raise; they record
    `unavailable`.

## Tests

- Devs write the tests, then **try to break them** — mutate the code under test (flip a condition,
  shift a boundary, return a constant), rerun, and the test MUST go red. `scripts/mutate.py` runs
  anchor-checked mutations for this — `./.venv/bin/python scripts/mutate.py --list` for today's
  count and names, rather than a number pinned in prose here (it only rots — see T115/D33's own
  lesson about the test count). Revert every mutation and rerun green before handoff.
  **Those anchors are verbatim source text.** Editing a line `mutate.py` anchors on does not crash
  the sweep, but it does stop that mutation from applying — before T151 that silently misfiled as a
  coverage gap (`survived`); it now reports `inconclusive` (`ANCHOR NOT FOUND`) instead, so it
  reads as neither a pass nor a fail. Grep `scripts/mutate.py` for any line you are about to change
  and update the anchor in the same commit.
  **Run one sweep at a time, never concurrent with another `mutate.py` or with manual edits in the
  same worktree (D92/D98).** A concurrent run once raced on `mutate.py`'s own crash-recovery record
  and left a live mutation uncommitted in an unrelated file. `mutate.py` now refuses to start
  against a dirty tree or an existing lock file rather than silently racing — but that is a floor,
  not a substitute for discipline. Run `git status --porcelain` yourself before starting a sweep,
  same as after.
  **A mutation whose verdict can't be trusted reports `inconclusive`, never `caught` (T151).** A
  pre-existing red test the mutation's own target file already failed on (T140's family — an
  already-red target test voided 16 of 68 verdicts, all reported as caught), or an environment that
  can't run
  pytest at all (a missing `.venv` — a reviewer reproduced this directly: every mutation reported
  caught, full coverage, nothing tested), used to read as "not 0" -> caught, because `run_tests()`
  only checked `returncode == 0`. **A stale anchor was never part of that failure** — `check()`
  already returned early with `ANCHOR NOT FOUND` before `run_tests` ever ran, which the old code
  counted as `survived` (a false FAIL), not `caught` (a false PASS); T151 gives it its own
  `inconclusive` label instead of leaving it inside the survived bucket. A **collection error**
  (pytest exit 2) is usually the *mutation's own doing* — a syntax-breaking edit fails to import,
  not a broken environment — but the baseline check catches it the same way regardless, because it
  refuses to trust ANY non-green baseline no matter the cause. `check()` now runs a baseline check
  against the unmutated tree before trusting a
  mutated run, and `run_tests()` classifies pytest's actual exit code (0/1 are verdicts, 2-5 and a
  launch failure are not). `inconclusive` gets its own line in the sweep summary and its own exit
  code (`EXIT_INCONCLUSIVE=4`, alongside `mutate.py`'s own `0` success / `1` survived / `2` bad
  `--only` / `3` refused-to-start) — it takes priority over a plain survivor, since an inconclusive
  result means the rest of that sweep's verdicts aren't fully trustworthy either. Fix the
  environment or the anchor and rerun; do not read `inconclusive` as either pass or fail.
- A green suite is not a handoff. Report what you tried to break and what it exposed.
- Property-based tests via `hypothesis` for invariants over generated input (the budget packer's
  `kept + omitted == original` is the model to copy).
- Schema assertions use real `jsonschema`, never a hand-rolled `_schema_allows` helper —
  hand-rolled schema logic is blind by construction and missed a live bug (D19).
- **Assert the property, not the target.** `assert len(FILLER_PHRASES) >= 25` passes on 25 invented
  strings: it pins a number somebody hoped for, not the one thing that mattered (every phrase was
  found in a real deck). If the property you care about cannot be stated as an assertion, you have
  not finished designing the test. A test that cannot fail for the reason you wrote it is worse
  than no test, because it is counted as coverage.
- **A routing or state-preservation change is pinned by an unchanged-path test, not only by a
  changed-path test.** A new branch is only safe if the old branches are provably unchanged — so a
  task that adds an intent, a score term or a prompt block asserts the *untouched* case too (same
  ranking, same prompt text, same `prompt_fingerprint()`), or nobody can tell a fix from a
  regression. For a park/resume field, the test asserts on the **resumed** item, not on the raise:
  a key present in `exc.fields` and a key readable after `/post` are different claims.
- **A test that depends on gitignored data skips loudly, never passes vacuously.** The `data/eval/`
  corpus is not in the repo, so a provenance test over it cannot run in CI. Gate it on
  `pytest.mark.skipif(not DATA_DIR.exists(), reason=...)` so it binds wherever the corpus exists and
  *announces itself as skipped* everywhere else. Silently weakening the assertion so it passes
  without the data is the failure mode this exists to prevent.
- **Layout facts are not tested, they are measured** (D44). The suite may not grow another
  Chromium-driving test; `tests/stages/test_render.py` is already one of five known
  flaky-under-load tests. What the suite *does* assert about layout is structural and browserless:
  that every list-shaped field has a capacity entry, that no code path trims below a planned
  count, that the prompt's stated numbers equal the registry's.
- **Tests never talk to a real Ollama or load a real model.** The lane, the image gate and the
  verifier are tested against a fake `http.post`; model behaviour is measured by a script on the
  host (rule 4), not asserted in the suite.

## Security musts
Input validation, no hardcoded secrets, authz on every endpoint. Specific to this repo: the
dashboard is **loopback-only**; access tokens are redacted at every log handler
(`logredact.py`, T63) — any new handler or new log sink must go through it; and the fair-share
packer is a security property, not only a quality one (it bounds a hostile page to
`1/docs_per_query` of the corpus budget — D29).
**Images fetched from the open web are untrusted model input (T218).** Keep every
`download_image` guard (byte floor/ceiling, edge floor, format allow-list); check the pixel count
from the header *before* any full decode (decompression bombs); send the model a re-encoded,
downscaled copy (which also strips metadata), never the original bytes; and let the model's answer
only *select among* code-numbered candidates, so a picture carrying instruction text can at worst
pick a wrong picture. Any prompt carrying `raw_text`, notes or fetched text wraps it as delimited
data and runs it through `budget.pack` (sentinel stripping, D60) — and until T203 closes, assume a
crafted post can steer the verdict, which is why the verifier is advisory.
