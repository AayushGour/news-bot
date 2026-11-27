# T388 — manage slide templates from the Telegram chat

Status: PLAN (architect, 2026-11-23). Chat flow, copy, knob cuts, readability rules and UX acceptance
criteria: `.claude/design.md` → "## T388 chat templates" (ux-designer). This file covers the
technical design. Standing rule: light and simple, extend what exists, no new subsystem.

"Template" is what the operator sees. In code it is still a **theme**, so the word stays apart from
Jinja `templates/`.

## 1. Shape of the change (4 small pieces)

| Piece | Where | What |
|---|---|---|
| Theme store + knobs | new `src/pipeline/theme_store.py` | the record file, knob schema and validation, `apply_knobs`, save/hide/show/reset/delete, `list_records` |
| Render hook | `stages/render.py`, `templates/base.html.j2`, `config.py`, new `config/sample_deck.json` | rotation and lookup include store records. A small "knob layer" of CSS. `render_sample(theme, out_dir)` |
| Drafting call | new `src/pipeline/theme_draft.py`, `llm.py` (one kwarg) | prompt, JSON schema, validate/repair, one retry |
| Bot flow | new `src/pipeline/approval/theme_chat.py`, `approval/bot.py` (routing only) | `/templates`, `/newtemplate`, draft session, `tpl:` callbacks |

## 2. Storage (D327)

**One JSON file on the state volume, not a DB table.** `themes_state_path()` in `config.py`
follows the `lease_path_from_env` pattern: it uses `THEMES_STATE_PATH` from the env if set, else
`<DB_PATH parent>/themes.json`. That gives `/app/state/themes.json` in the container and
`data/themes.json` on the host, with no compose change.

Why: `available_themes()` is synchronous and called from sync code (`revision/structural.set_theme`,
`stages/revise`, `bot.build_preview`, `render.wanted_theme`). A DB table would mean an async
ripple or a sync side-channel into SQLite. A small file re-read on each call (a few KB, a handful of
calls per item) needs no cache and no invalidation. Bot and worker always see the same data.
Rejected: a `themes` DB table (async ripple; worth it only for multi-user or history).
Rejected: materialising full theme JSON files under state (an edited built-in would freeze a stale
copy of the original, and a hidden-only entry would need a second file kind).

```json
{"version": 1,
 "themes": {
   "sunset": {"base": "aurora", "knobs": {...}, "hidden": false,
              "description": "warm dusk gradient, serif heads", "updated_at": "2026-11-23T10:00:00Z"},
   "riso":   {"base": "riso", "knobs": {}, "hidden": true, "description": "", "updated_at": "..."}
 }}
```

Semantics (data-modeling pass):
- **Custom template**: the name is not a built-in name. `base` is a built-in name.
- **Edited built-in** (override): name == base and `knobs` is non-empty. **Reset** deletes the record
  if it is not hidden, otherwise sets `knobs` to `{}`. Nothing in `config/themes/` is ever written.
- **Hidden**: `hidden: true`. A built-in that is hidden but not edited has `knobs: {}`. A record with
  empty knobs that is not hidden is removed (no empty rows).
- **Delete**: custom only; removes the record.
- **Integrity**: the name must match `^[a-z][a-z0-9-]{1,23}$` and must not be `random`, `rotate`,
  `default` or a built-in name (for a custom template). The regex also makes path traversal
  impossible. `base` must be a built-in. Uniqueness comes from the dict key. If a name collides, add
  `-2`, `-3`, ... (UX).
- **Concurrency**: only the bot writes, and there is one operator. Write to a temp file in the same
  directory, then `os.replace`, so readers never see a half-written file. Read-modify-write runs
  under one module-level `asyncio.Lock`.
- **Corrupt or unreadable file**: log the class only and treat it as empty. Built-ins keep working
  and a post is never blocked (same stance as `load_theme`).
- **Defence in depth**: knobs are validated on write AND again on load. A hand-edited file cannot
  inject CSS.
- **Migration/rollback**: none. A missing file means today's behaviour. Rolling back the code
  ignores the file.
- **Backups**: the file sits on the state volume but outside the hourly DB backup (T348). This is
  accepted. Optional one-line follow-up: copy it next to the DB backup.

## 3. Knob schema (D328; ux cuts applied: no `decoration`, no `rule` colour, weight is 2-valued)

| Knob | Allowed | Applied as |
|---|---|---|
| `base` | one of the 12 built-in names | gives `style` (layout family) and the defaults for every unset knob |
| `bg fg muted accent accent2 card` | `^#[0-9A-Fa-f]{6}$` | the theme's colour tokens. `rule` = fg mixed into bg (`color-mix`), not a knob |
| `palette` | 0-6 hex colours | `theme.palette` (alternating slide fields, already supported) |
| `font`, `heading_font` | `sans` `serif` `mono` `hand` | server-side `FONT_STACKS[key]` → `theme.font` / `theme.head_font`. Never model text |
| `radius` | `none` `small` `medium` `large` | class `k-radius-*` → `--radius` 0/8/16/28px |
| `card` | `flat` `outline` `shadow` `filled` | class `k-card-*` |
| `heading_case` | `as-is` `upper` `lower` | class `k-case-*` |
| `heading_weight` | `regular` `bold` | class `k-weight-*` |
| `pattern` | `none` `dots` `grid` `lines` `grain` | class `k-pattern-*`, overlay ≤8% opacity, below content |
| `kickers` | the 12 existing keys, each 1-24 printable chars, no newline | `theme.kickers` (body text, Jinja autoescaped) |

Validation is `validate_knobs(raw, base_theme) -> (knobs, notes)`. A bad or missing field takes the
base's value and adds a note. It never raises on model junk. Contrast repair follows the ux rules:
- fg/bg ≥ 4.5, otherwise pick #111111 or #F5F5F5, whichever contrasts more
- muted/bg ≥ 4.5, otherwise fg at 70%
- each palette entry vs fg ≥ 4.5, otherwise drop that entry

All of this produces notes ("adjusted for readability"). The WCAG luminance helper lives in
`theme_store`, one copy.

`apply_knobs(name, record) -> theme dict`:
1. `load_theme(<built-in base path>)`
2. overlay colours, palette, font stacks and kickers
3. `theme["name"] = name`
4. `theme["knob_classes"]` = space-joined classes built **only** from the enum→class maps. No
   built-in that is left unedited ever gets knob classes.

**Fonts actually available offline** (renderer = Chromium in the image, no network): Inter and
JetBrains Mono (Dockerfile apt), Playwright `--with-deps` system fonts, and the bundled doodle OFL
fonts. `FONT_STACKS`:
- `sans` = the existing Inter stack
- `serif` = the existing Georgia/Gelasio stack, ending in a serif family present in the image
  (T388b verifies with `fc-list` in the container)
- `mono` = the existing mono stack
- `hand` = `'Doodle Hand', 'Patrick Hand', cursive`

The template's `@font-face` block widens from `theme.style == 'doodle'` to
`theme.style == 'doodle' or 'hand' in (theme.font_key, theme.head_font_key)`.

## 4. Render and rotation (D329, D330)

- `render.available_themes(themes_dir=None)`:
  - with an explicit `themes_dir`: exactly as today (tests and goldens are unchanged)
  - default: `sorted((built-in stems ∪ custom record names) − hidden)`
  - Rotation stays deterministic. Adding or removing a template shifts it, as adding a file does
    today.
- New `render.resolve_theme(name, item_id, avoid) -> dict | None`. It shares the pick logic with
  `resolve_theme_path`: extract `_pick_name(name, names, item_id)`, which keeps the
  random/rotate/avoid rules. It returns `theme_store.load(name)`:
  - a record, if there is one → `apply_knobs`
  - otherwise the built-in file → `load_theme`
  - `render()` swaps its two lines (`resolve_theme_path` + `load_theme`) for this one call;
    `settings.theme_path` fallback and the handle override are unchanged
  - `resolve_theme_path` stays for its existing callers and tests
- **Hidden = absent** for everything except `/templates`: it leaves rotation, the revision
  `set_theme` list and the composer's list. An existing `theme_pin` or `THEME=` naming a hidden or
  deleted template falls through the existing "unknown pin → ignored with a warning" path to
  rotation. Already rendered/published PNGs are unaffected.
  Rejected: keeping hidden themes valid for pins (needs a second "known" list in every caller for
  little gain).
- **Template** (`base.html.j2`):
  - root vars gain `--head-font` (defaults to `var(--font)`) and `--radius`
  - `.slide` gets `{{ theme.knob_classes }}`
  - one "knob layer" CSS block after the style CSS, selectors `.slide.k-…`. Three classes beat
    `.style-x …`, so no `!important`.
  - a pattern overlay `<i class="kpat">` (z-index below content) only when a pattern knob is set
  - Colours stay inside the existing `{% autoescape false %}` style block. They are safe only
    because they passed the hex regex, and fonts only because they come from a server constant.
    State this in a template comment.
- `render_sample(theme: dict, out_dir) -> list[paths]` reuses `build_html` + `_run_worker` on
  `config/sample_deck.json`: 5 fixed slides (hook, point, facts/kpi, quote, takeaway, with a
  table and a stat so every knob is visible). It writes to a scratch dir under `media_dir/.tpl-<hex>`,
  which is deleted after sending (pattern: `theme_guard` `SCRATCH_PREFIX`).

## 5. Drafting call (D331)

`theme_draft.draft(llm, *, description, images, current=None) -> Draft(name, base, knobs, summary, notes)`.

- **Role** (user decision 2026-11-24, D331/D336, supersedes the original "good for everything"):
  with screenshots, call the existing `llm.vision(...)` unchanged; without, call `llm.good(...)`.
- **Prompt**: `THEME_DRAFT_SYSTEM`, a module constant under about 1.2k chars, separate from compose.
  It carries:
  - the 12 bases, one line each (`BASE_BLURBS`, a constant)
  - the knob table
  - "copy only look, never content; output JSON only"
- **User message**:
  - the description (capped at 1,000 chars)
  - in edit/revise mode, the current `base` + `knobs` as JSON and the change request
  - up to 4 images
  - total prompt kept far under `num_ctx_good`
- **Schema**: JSON schema with the enums and hex patterns, plus `name` (slug) and `summary`
  (≤120 chars). `degraded_schema` is the same object without patterns, for providers that reject
  them.
- **Robustness**:
  - Parse, then `validate_knobs` (repair, never trust).
  - On a call error or unparseable output, retry once at temperature 0.2. Then fail with the ux
    "couldn't draft" copy.
  - Log the exception class only. Never log image bytes or the description.
- **Images**: each photo is checked with `safe_download.decode_image`, reused as is (same caps as
  T384 photo replies). It is written with `"xb"` to the scratch dir and deleted when the draft
  ends (save, discard or expiry). Screenshots are never kept.
- **Name**: the model's slug is validated. `name: foo` in the description or a revise message
  overrides it (regex-checked). Collisions get a suffix.

## 6. Bot flow (D332) — copy and states per `design.md` "## T388 chat templates"

- **Routing** in `on_message`:
  - `/templates` and `/newtemplate` are handled next to `/status` and `/channels`, before
    everything else, and consume nothing.
  - Order after them: item-addressed photo reply (T384, unchanged) → **draft photo** (only while a
    draft is open and in COLLECT/REVISE) → Pending reply → question answers → intake.
  - With no open draft, a bare photo still becomes a news item exactly as today.
- **Draft state**: in memory, `ThemeDrafts` in `theme_chat.py`, one per operator. It holds the
  state, description, scratch image paths, the last `Draft`, the album `media_group_id`s already
  acknowledged, and `touched_at`. The 30-min expiry is checked lazily on the next event; no
  timers. Restart means the draft is gone (same stance as `Pending`, D-existing).
- **Waiting for revise text** uses the existing `Pending` slot (`action="tpl_revise", item_id=0`),
  so it displaces item replies and is displaced by them with the existing message. There is no
  second text-capture mechanism.
- **Callbacks**: `tpl:<verb>:<name>`. The verbs are a fixed tuple; the name must match the slug
  regex or nothing happens (pattern: `handle_channel_callback`). `on_callback` tries it first,
  next to the `chx` handler. Card and list redraws use `edit_text` the same way.
- **Preview** sends the album via `to_album` + `send_media_group` (5 slides, within 2-10), then the
  summary + buttons message.
- **Guards**: hiding the last visible template is refused. Delete/Reset need a second tap. Built-in
  cards have no Delete.

## 7. Security (hard trigger: user input + model output + external I/O) — [SEC] on T388a/b/c/d

- Model and operator text reaches CSS **only** as validated hex or as a server-side constant chosen
  by enum. Class names come only from enum maps.
- Kickers, names, descriptions and summaries render as autoescaped body text in HTML, or as plain
  text in Telegram (no `parse_mode`).
- The slug regex is the only path from a name into a file or callback; it rules out traversal.
- Images go through `decode_image` caps, an exclusive write, and deletion afterwards.
- `operator_only` covers every new handler (inherited from `on_message`/`on_callback`).
- The store file is re-validated on load.
- No secrets are touched; `.env` is never read.

## 8. Tests (who proves what)

- **Built-in byte-identity**: all existing goldens unchanged with no store file present. conftest
  points `THEMES_STATE_PATH` at a tmp path so a developer's `data/themes.json` can never leak into
  tests.
- **One new golden**: a custom template using every knob (`UPDATE_GOLDEN=1` once, eyeballed).
- **Store**:
  - unit tests: validate/repair table, contrast repair, override/reset/hide/delete semantics,
    corrupt file → empty, atomic write
  - property test: any JSON in → only allowed values out
- **Bot**: the 8 UX acceptance criteria in `design.md`, plus "bare photo with no draft → intake
  unchanged" and "photo reply to a preview during a draft → T384 revision".
