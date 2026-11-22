# T384 — Element-based slides (step 1: element registry + presets + image/bg on any slide)

User ask: "think of mcp apps … elements defined, templates available, and if needed we
should be able to render anything on any slide, including images, bg, etc".
User decisions: model picks per slide, operator edits in Telegram revision; media from
the post itself, operator-sent photos, web image search; step 1 = element layer +
presets + image/bg on any slide (free-form block layouts later).
Standing rule: keep it light. Extend, never a parallel system.

## 0. What already exists (verified — do not rebuild)

| Need | Already there |
|---|---|
| Image on any slide | `image` (int index → stored path) + `image_mode` hero/inset/background are `_COMMON_FIELDS` on every schema arm (compose.py L159). normalise_slides resolves the index and refuses a placement more prominent than the vision rating (L1401-1415). |
| Model picks images cheaply | `AVAILABLE IMAGES` listing `[i] rating=… — description` (compose.py L664-669). Regen maps stored paths back to indices (`_previous_slide_json`). |
| Post media | `extracted.image_descriptions` (vision-rated). Channel videos already become one frame (`intake/channel.py video_frame`). DM photos/image files saved (T370). |
| Web image search | `search.image_search` (SearXNG images) → `safe_download.download_public_image`; used by research `_find_background` (hook bg) and revision `replace_image` (op with a query). |
| Revision image ops | `remove_image`, `replace_image` (registry `revision/model.py ACTION_SPECS`, executors `revision/fetch.py`, `revision/structural.py`). Text edits never see/return `image`/`image_mode`/`logo` and reattach them (`text_edit._UNSENT_FIELDS`). |
| Element CSS | `base.html.j2` is already styled per element class (`.stat .tile .photo .inset ol.flow .vs .mdbody .ctrack …`) with theme overrides `.style-<theme> .<element>` — not per type. |

Gaps this task closes:
1. No named element registry; slide types are hand-written templates and a hand-written `SLIDE_TYPE_FIELDS`.
2. **Bug:** `image_mode:"hero"` on a non-photo slide is accepted by normalise but never rendered (base.html.j2 only draws `inset` and `background`; no template mentions `hero`).
3. Background is only "this slide's one image, blurred". No tone (dark/light), and a slide cannot carry a background photo *and* a content image.
4. Operator cannot send a photo for a slide (a photo DM today becomes a new item).
5. Revision has no background command.
6. `_regen_budgets` does not count the AVAILABLE IMAGES listing (it rides inside the 3600-char scaffold margin) — more images (operator photos) could break the ~5-token headroom.

## 1. Elements (minimal set)

New leaf module `src/pipeline/elements.py` (imports nothing from the pipeline, like `deck_shape.py`; compose re-exports). It is the one registry of element names and the fields each owns.

Block elements (inside the slide body; field names are today's, unchanged):

| Element | Fields | Limits (unchanged, stay where they are) | CSS class |
|---|---|---|---|
| `headline` | headline | per preset, prompt prose | `h1` (hook) / `h2` |
| `sub` | sub | per preset | `.sub` |
| `bullets` | bullets | `MAX_BODY_ITEMS[(type,"bullets")]` | `ul` |
| `stat` | stat{value,label} | value ≤12, label ≤45 | `.stat` |
| `table` | left_title, right_title, rows | facts 5 / compare 6 rows | facts table / `.vs` |
| `steps` | steps[{label,detail}] | 3-4 | `ol.flow` |
| `tiles` | tiles[{value,label,delta}] | 2-4 | `.kpis .tile` |
| `chart` | series, unit | 2-5 | `.ctrack .cbar` |
| `quote` | quote, attribution | ≤180 / ≤40 | quote block |
| `markdown` | body | BODY_MAX_CHARS/LINES | `.mdbody` |
| `caption` | caption | ≤80-90 | `.sub.small` |
| `repo_card` | owner,name,url,stars,language,logo (+sub,bullets) | MAX_BODY_ITEMS repo | repo card |
| `links` / `urls` | links / urls | 7 / 10 | link lists |

Slide-level elements (any preset, drawn by `base.html.j2`, not by preset templates):

| Element | Stored fields | Who sets it |
|---|---|---|
| `image` | `image` (path), `image_mode` ∈ hero / inset / background (legacy backdrop) | model (index → path), revision |
| `bg` | `bg: {"tone"?: "dark"\|"light", "image"?: path}` | **revision only** (operator) |

`elements.py` holds: `ELEMENTS` (name → field tuple), `PRESETS` (slide type → element names, in render order), `IMAGE_MODES` (moved from compose), `BG_TONES = ("dark", "light")`, `BG_KEY = "bg"`, `BG_TONE_KEY`, `BG_IMAGE_KEY`. compose derives `SLIDE_TYPE_FIELDS[type]` from `PRESETS` + `ELEMENTS` and a test asserts the derived tuples equal today's exactly (order included) — so SYSTEM, SLIDES_SCHEMA and SLIDES_SCHEMA_FLAT stay byte-identical.

Character limits stay in the SYSTEM prose and MAX_BODY_ITEMS — moving them would change the pinned prompt.

## 2. Templates: elements as macros, types as presets

- `templates/elements.html.j2`: one Jinja macro per block element, markup moved **verbatim** out of today's `templates/slides/<type>.html.j2`.
- `templates/slides/<type>.html.j2` stay (same file names, so every stored `type` still resolves) but become presets: a few macro calls in order. The type → template include in base is unchanged.
- Future free-form `blocks:[{el:…}]` (step 2) is just a loop over the same macros — nothing in step 1 blocks it.

CSS rule: elements are styled by element class; themes override `.style-<theme> .<element>`. No new type-keyed CSS. Tones are CSS custom-property overrides on the slide, so every element follows automatically:

```
.slide.tone-dark  { --bg:…; --fg:…; --muted:…; --card:…; --rule:…; background:var(--bg) }
.slide.tone-light { …same five tokens… }
```
(values from ux-designer, T384d; a theme may add `.style-<theme>.tone-<x>` only if its own decoration needs it.) When a tone is set the palette's inline `style="background:…"` is not emitted (it would win over the class).

## 3. Slide shape and backward compatibility

```json
{ "type": "point", "headline": "...", "bullets": ["..."],
  "image": "/…/media/12/rev_ab12.jpg", "image_mode": "inset",
  "bg": { "tone": "dark", "image": "/…/media/12/op_cd34.jpg" } }
```
- `type` IS the preset name. No rename, no migration.
- Render resolution (base.html.j2):
  - backdrop photo = `bg.image` if set, else `image` when `image_mode == "background"` (today's behaviour, unchanged);
  - content image = `image` when mode is `inset` (unchanged) or `hero` (**new**: drawn as `.photo` on non-photo slides; photo slides unchanged);
  - tone class = `tone-<bg.tone>` when tone ∈ BG_TONES.
- Old stored JSON has no `bg` → identical HTML for everything except the hero bug fix (old decks that asked for hero on a non-photo slide will now show it on their next re-render; the overflow guard still protects layout).
- `render.with_image_uris` validates `bg` from storage like it does `image`: tone not in BG_TONES → dropped; `bg.image` must resolve inside `media_dir` (reuse `fetch.contained`) and exist, else dropped with a warning. File URIs via `Path.as_uri()` only; autoescape stays on.
- doodle gets images (user 2026-11-20: "add image capability in doodle"): content/hero images in a doodle-styled frame, bg photo as a faded paper-tinted backdrop (ux-designer spec, T384d). `TEXT_ONLY_THEMES` (render.py) and `WARN_TEXT_ONLY_THEME` (revision) are removed, so doodle is no longer excluded from auto picks for decks with photos. Tones are ignored on doodle (paper look).

Who may write `bg`: never the model. normalise_slides drops any `bg` in model output; `bg` joins `text_edit._UNSENT_FIELDS` (so edits keep it), `compose._PREVIOUS_DECK_DROPPED_FIELDS` (paths never reach a prompt), and the claim/number exclusions (`enumerate_claims`, `_NON_PROSE_KEYS`). A full recompose (start over) drops `bg` — consistent with "throw the deck away".

## 4. How the model chooses images — prompt budget

- **Compose prompt: zero growth.** The model contract is unchanged: it already picks media by index from AVAILABLE IMAGES and already may put `image` + `image_mode` on any slide. `bg` is not offered to the model. SYSTEM, both schemas and the first-compose fingerprint (tests/revision/test_text_edit.py) must be byte-identical.
- **Revision planner prompt: zero growth.** The two new ops are RULES-only (`Source.RULES`): parsed deterministically from explicit phrasings, never offered to the planner (same as remove_slide/reorder/set_theme).
- **Regen budget made honest:** one function builds the AVAILABLE IMAGES listing; compose uses it and `_regen_budgets` counts its real length in `fixed`. With no images the numbers are unchanged (t301 ac6 still ~5 tokens under); with images the notes/deck pool shrinks instead of overflowing. Listing format unchanged (fingerprint safe). A cap `MAX_PROMPT_IMAGES` (constant, e.g. 8) bounds the list.

## 5. Revision commands (reuse the existing revision path)

Two new ops in `revision/model.py ACTION_SPECS` (Source.RULES, Kind.STRUCTURAL so they run after IMAGE-kind `replace_image` in the same plan), executors in `revision/structural.py`, copy lines in `revision/copy.py`:

| Op | Args | Effect |
|---|---|---|
| `set_background` | slide, bg ∈ {photo, dark, light, none} (new `Arg.BG`, closed enum) | photo → sets `bg.image`; dark/light → sets `bg.tone`; none → removes `bg` (and a legacy `image_mode:"background"` image). key_args (slide, bg) so "dark photo background" yields two non-conflicting actions. |
| `place_image` | slide | puts the request's attached operator photo on the slide as the content image (mode default = replace_image's: hook → background, else inset). Dropped (`NO_IMAGE`) when the request has no attachment. |

`set_background(photo)` source order: the request's attachment → the slide's own image (moved to the backdrop) → first unused pool image rated background/hero → `NOT_FOUND` with copy "send the photo as a reply to the preview, or ask for 'a photo of X as the background on slide N'".

Example phrasings → actions (parse_rules, existing slide-ref + negation machinery, `CONSUMED_BY_RULES`):
- "dark background on slide 3" → set_background(3, dark)
- "dark photo background on slide 1" → set_background(1, photo) + set_background(1, dark)
- "remove the background on slide 2" / "plain background" → set_background(2, none)
- "background photo of Jensen Huang on slide 1" → planner's existing `replace_image(1, "Jensen Huang")` + rules' set_background(1, photo); IMAGE runs before STRUCTURAL, so the found photo becomes the backdrop. No new search code.
- Photo reply with caption "slide 3" → place_image(3); caption "bg slide 3" / "background 3" → set_background(3, photo).

### Operator photo reply (approval/bot.py)
New handler in `on_message`, after the /status check and before pending/answer/DM intake (today a photo would become a NEW item):
1. Operator message carrying a photo or image file AND addressed to an item: `reply_to_message.message_id == item.approval_msg_id` (the preview message with the buttons), or a `<id>:` caption prefix; item status in `REGEN_FROM`. Otherwise fall through unchanged (normal DM intake).
2. Caption required (it names the slide). No caption → one hint message, nothing saved.
3. Download with the existing `dm_downloader`; verify with safe_download's decoder (format jpeg/png/webp, `MAX_IMAGE_BYTES` 8 MB, `MAX_IMAGE_PIXELS`, `MIN_IMAGE_SHORT_EDGE`, aspect cap); save `x`-mode under `media/<item_id>/op_<random hex><suffix>`.
4. `request_revision(..., note=caption, attachment=<path>)` — the attachment rides in the existing `items.revision_request` JSON (no DB migration).
5. When place_image / set_background APPLIES the attachment, the revise stage appends it to `extracted.image_descriptions` (`usable:"hero"`, `operator:true`, description "operator photo") so a later regen can keep it by index.

## 6. Web image search — where and how safe

Already plugged in at research (hook background) and revision `replace_image`; step 1 adds only the `set_background(photo)` hand-off above. Existing limits (safe_download): http/https only, ports 80/443, public addresses only with DNS pinning (no rebinding), ≤3 redirects each re-vetted, 10 s request / 25 s total, streamed 8 MB cap, `image/*` content-type, Pillow decode allow-list jpeg/png/webp, ≤40 MP, minimum edges, aspect ≤3, random file name, `x`-mode write inside media_dir. Reviewer checks `search.download_image` (research path) enforces the same policy as `download_public_image` — one download path, not two.
Attribution: the source host is stored on the image entry and shown in the Telegram preview (open question 1 for on-slide credit).

## 7. Security hard-triggers
- T384e: stored paths → file URIs in rendered HTML (path containment, tone allow-list).
- T384f: operator text → ops (parse bounds already in model.py); attachment path trust.
- T384h: operator-sent file → disk (decode, caps, containment, x-mode, operator_only).
- T384i: DM video → ffmpeg (size cap, timeout, operator only).

## 8. Team
Core roles only: senior-dev, junior-dev, ux-designer (tone tokens + hero placement), reviewer, tester. No specialist — no ongoing domain gap.

## 9. Task split (same-file tasks serialized via deps; [SEC] = security hard-trigger, mandatory security pass before done)

- [ ] T384a [tester] Golden render baseline on current main BEFORE any template change: fixture deck covering all 15 preset types + legacy code + image inset/background/hero-on-photo, rendered on all 12 themes; per-slide pixel compare test (opt-in slow marker). AC: green on main; a 1px CSS mutation turns it red; mutation reverted.  prio:P2  status:todo  deps:-  bounces:0
- [ ] T384b [senior-dev] Element registry: new leaf src/pipeline/elements.py (ELEMENTS, PRESETS, IMAGE_MODES moved, BG_TONES, BG keys); compose derives SLIDE_TYPE_FIELDS from it and re-exports. AC: derived tuples == today's (order incl., test); SYSTEM, SLIDES_SCHEMA, SLIDES_SCHEMA_FLAT byte-identical (test); first-compose fingerprint + t301 ac6 green.  prio:P2  status:todo  deps:-  bounces:0
- [ ] T384c [senior-dev] Element macros: templates/elements.html.j2 (one macro per block element, markup moved verbatim); slides/<type>.html.j2 become presets calling macros; no new type-keyed CSS. AC: T384a golden pixel-identical on all 12 themes; full suite green.  prio:P2  status:todo  deps:T384a,T384b  bounces:0
- [ ] T384d [ux-designer] Spec in .claude/design.md: tone-dark / tone-light token values (bg, fg, muted, card, rule) readable (WCAG AA text) on all 12 themes; hero image placement on non-photo slides; tone + photo-overlay combination; doodle ignores images and tones. AC: values + contact-sheet check list ready for T384e.  prio:P2  status:todo  deps:-  bounces:0
- [ ] T384e [senior-dev] [SEC] Slide-level image + bg rendering: base.html.j2 draws hero on any non-photo slide (bug fix), .tone-<x> class (palette inline bg suppressed), bg.image backdrop (wins over image_mode=background), image + bg.image together; render.with_image_uris validates bg (tone allow-list, path contained in media_dir and existing, else dropped + warning). AC: T384a golden unchanged for old fixtures; new tone x 12-theme fixtures signed off by ux-designer; bad/hostile bg values ignored (tests); security pass.  prio:P2  status:todo  deps:T384c,T384d  bounces:0
- [ ] T384f [senior-dev] [SEC] Revision ops set_background (slide, bg in photo|dark|light|none, new Arg.BG) + place_image (slide), RULES-only, Kind.STRUCTURAL: model.py specs + parse_rules phrasings, structural.py executors (photo source order: attachment > slide's own image > unused pool image > NOT_FOUND), copy.py lines (incl. doodle note); "bg" added to text_edit._UNSENT_FIELDS, compose._PREVIOUS_DECK_DROPPED_FIELDS, claim/number exclusions; normalise_slides strips bg from model output. AC: phrasings table in design §5 each produce the stated actions (tests); "background photo of X on slide 1" = replace_image then set_background in one plan; edits keep bg; planner prompt byte-identical; security pass.  prio:P2  status:todo  deps:T384b  bounces:0
- [ ] T384g [junior-dev] Regen budget honesty: one function builds the AVAILABLE IMAGES listing (format unchanged) with MAX_PROMPT_IMAGES cap; _regen_budgets counts its real length. AC: t301 ac6 and first-compose fingerprint unchanged with 0 images; new test with MAX_PROMPT_IMAGES long-description images fits num_ctx_good.  prio:P2  status:todo  deps:T384f  bounces:0
- [ ] T384h [senior-dev] [SEC] Operator photo reply: approval/bot.py handler before pending/answer/DM intake; photo or image file replying to an item's approval_msg_id (or "<id>:" caption prefix), item in REGEN_FROM, caption required (else one hint, nothing saved); download via dm_downloader, verify with safe_download decoder (jpeg/png/webp, 8 MB, pixel cap, min edge, aspect), x-mode save media/<id>/op_<hex>; request_revision(..., attachment=path) in revision_request JSON; on APPLIED append to extracted.image_descriptions (usable hero, operator true). Usage reference for the photo/bg commands in docs. AC: unaddressed photo still becomes a new item; oversized/non-image/bomb files refused with a message; security pass.  prio:P2  status:todo  deps:T384f  bounces:0
- [ ] T384i [junior-dev] [SEC] DM video -> one frame: bot_intake downloads a DM video (size cap constant, Bot API 20 MB) and reuses intake.channel.video_frame; clip deleted. AC: video DM yields a vision-rated frame; over-cap video skipped with a log; ffmpeg timeout honoured; security pass.  prio:P3  status:todo  deps:-  bounces:0
- [ ] T384j [tester] End-to-end validation vs design §5 (compose with images, each revision phrasing, operator photo reply, web bg, doodle copy, old deck re-render unchanged) + verified how-to in docs.  prio:P2  status:todo  deps:T384e,T384g,T384h,T384i  bounces:0

## 10. Open questions for the user
1. Web images: show a small on-slide credit ("Image: host") or only list the source in the Telegram preview? Default: preview only.
2. Photo reply target: reply to the preview message (the one with buttons) and name the slide in the caption ("slide 3" / "bg slide 1")? Replying to a specific album photo to mean that slide needs a small DB addition. Default: preview message + caption.
3. Doodle (text-only theme): when you add a photo to a doodle deck, keep doodle and tell you, or switch theme automatically? Default: keep + tell.
4. Background tones: dark and light enough, or also an accent-colour background? Default: dark + light.

**User answers (2026-11-20):** scope = lighter cut (T384i DM video deferred); web image credit = Telegram preview only; doodle = add image capability (not keep-and-tell); bg = dark + light + photo. Q2 not asked: default (reply to the preview + caption) stands.
