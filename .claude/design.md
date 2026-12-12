# Design — Mission control (web dashboard)  ·  rev 2 (admin-dashboard redesign)

Owner: ux-designer. Task T322. Scope: `scripts/dashboard.py` (+ two small static asset files, see "Architecture").
Single operator, loopback, no login. Not in scope: Telegram bot copy, slide renderer ("doodle" is the *deck* theme from
bddbc91; the dashboard was never doodle-styled).

User direction (their words): "make the entire UI look similar to a nice dashboard". Decisions from the user:
Telegram `/post` equivalent = "Not now" (not built); Approve placement not objected to -> approve from the item page behind
a confirm, list rows get "Review" (kept easy to reverse, see UX-3).

Evidence: audit of a private copy (`app-ux.db`, port 8771; never 8770; no mutating clicks), Playwright at 1440/390.
Screenshots (scratchpad `.../scratchpad/shots/`): `ux-index-1440.png` `ux-attn-1440.png` `ux-attn-390.png`
`ux-item567-1440.png` `ux-item567-390.png` `ux-item546-failed-1440.png` `ux-item560-needsinput-1440.png` `ux-queue-1440.png`.
Contrast figures are computed from real token values (WCAG luminance). Not seen live: published-warning and revision states
(no such rows in the copy) - specified from code. Redesigned look is a spec, not yet rendered; the tester verifies it visually.

## Findings (functional, still all valid; ranked)
H1 decision buried below source/thumbs/chat on item page; H2 no review flow through 247 waiting (landing is "all", prev/next
walks every id, approve gives no feedback); H3 approve one click from a 32px thumb row beside reject/drop, requeue dot clears
work in one click; H4 contrast failures (white-on-green 2.95, row actions at opacity .5 = 1.66, faint labels ~2.5, amber text
2.5, operator bubble 2.98); H5 failed/needs_input items have no path forward (tiny mono error, hollow timeline, no Retry);
M6 phone: page is 460px wide at 390 (header clips `find`/`logs`); M7 meta-refresh wipes drafts; M8 jargon/markdown noise
(`**`, `awaiting_approval`, `dm`, "1 entries"); M9 bare-text 409/400 pages; M10 25k-line unfiltered log; L11 a11y baseline
(skip link, h1, labels, state by colour only, <32px icon buttons). New with the redesign: **there is no overview** - the
operator cannot see health at a glance (how many waiting/failed, is publishing flowing, what failed lately).

## Architecture (decisions)
- **Keep server-side rendering, aiohttp, no framework, no CDN, no web fonts** (system stack).
- **Static assets are split out, but NOT served as routes:** `scripts/dashboard_static/dashboard.css` and
  `scripts/dashboard_static/dashboard.js` are read once at import (`Path(__file__).parent / "dashboard_static"`, so
  `importlib` loading from tests keeps working) and inlined into every page as `<style>`/`<script>`. Why: the CSS grows from 190
  to ~600 lines and an inline Python string is unmaintainable; inlining adds zero routes and no cache/offline issues. A
  missing file must fail loudly at startup. Per-package blocks in the CSS are fenced `/* ==== UX-n ==== */` so parallel
  branches merge cleanly.
- **Icons:** a small inline SVG sprite constant `ICONS` in dashboard.py (own simple 24x24 stroke paths, `<symbol id="i-...">`,
  emitted once in `page()`; used as `<svg class=ico aria-hidden=true><use href="#i-queue"/></svg>`). Needed: overview, inbox,
  play(running), check(published), alert(stopped), list(all), order, file-text(logs), search, menu, x, chevrons, plus, refresh,
  external. No icon-only controls without an `aria-label`.
- **Charts:** server-rendered inline SVG built by pure functions (`sparkline(values)`, `bars(values)`, `stacked_bar(parts)`)
  from existing DB aggregates; `role=img` + `aria-label` summarising the numbers + an adjacent visible number (charts are
  never the only carrier of a value); series colours >= 3:1 against the card (measured below).
- **New read-only routes** (GET, no params that mutate): `GET /overview` (alias of the new `/`). `GET /` renders Overview when
  the query string has none of `lane|q|all|thin`, otherwise it delegates to `index()` unchanged (so old links and tests that call
  `dash.index(FakeRequest(db, query={"lane": "attn"}))` keep working). `GET /items` is the same list handler as `index()`
  (alias, used by the new nav "All items"). No new mutating route; `POST /new`, `/item/{id}/{verb}`, `/queue/..` unchanged.
- **Overview aggregation lives in one function** `async def overview_stats(db, now) -> OverviewStats` (dataclass) so it is unit
  testable with a seeded temp DB; the handler only renders.

### `page()` new signature (explicit)
Existing callers pass `(title, body, counts, active="", query="", refresh=False)` positionally. Keep those six positional
parameters exactly, add keyword-only extras:
`page(title, body, counts, active="", query="", refresh=False, *, heading=None, subtitle=None, actions="", notice=None, extra_head="")`
- `title` -> `<title>` ("#567 - Ready to review - Mission control"); `heading` (default = title) -> the one `<h1>` in the top
  bar; `subtitle`/`actions` fill the top-bar page header; `notice` is a *code* looked up in `NOTICES`, never echoed.
- `active` values: `""` = All items (current behaviour for the list), lane keys `attn|work|good|bad`, `queue`, plus new
  `home` and `logs` (logs currently passes nothing and wrongly lights "all"). `counts` still drives sidebar badges.
- All existing callers keep working untouched; UX-1 updates them to pass `heading`/`active`.

### Test-compat contract (strings and structure tests rely on; do NOT change)
tests/test_dashboard_*.py assert on: card heading text `waiting on your answer` (CSS may uppercase it; source text stays),
`revisions · N` heading and the `...</details></div>` close of the revision card, `action='/item/{i}/revise_yes'`/`revise_no`,
`href='/item/{i}'>answer</a>` (attribute order: put `class` BEFORE `href`, nothing between `'>` and `answer`), the class name
`tl-node now`, `esc()` of `<script>` in chat/revision/notes (`&lt;script&gt;`), `rcopy.*` strings, `Item {i} has moved on`
(HTTPConflict text), `rcopy.REVISION_WAITING_SUMMARY`, and the module-level `error_text()`. `<h1>Item N</h1>` stays the item h1
text start. Tests that scrape the raw status word in badges must be updated in UX-1/UX-3 (badge keeps `data-status` and a `title`
with the raw status; visible text becomes the label). Every package lists the tests it touches.

## Visual direction
App-shell admin dashboard: calm neutral canvas, white (light) / deep-slate (dark) cards with soft elevation, indigo brand
accent for navigation and links, semantic green/amber/red/blue reserved for state. Dense but airy: 8px grid, 12-16px radii on
cards, 8px on controls, tabular numerals on every number, uppercase micro-labels only for section kickers. Motion: 120-160ms
opacity/transform on hover/press, 200ms slide for the mobile drawer; all disabled under `prefers-reduced-motion`.

### Layout (desktop >= 1024px)
```
+-----------+----------------------------------------------------------------------+
| (logo)    |  Overview                         [ search or #id        ] [* live ] |  top bar: h1, search, refresh state
| Mission   |  Last 24h · all times UTC                          [+ New post]       |
| control   +----------------------------------------------------------------------+
|           |  +-----------+ +-----------+ +-----------+ +-----------+ +----------+ |
| Overview  |  |Waiting on | |Failed     | |In progress| |Published  | |Publishing| |  KPI cards
| Review 247|  |you   247  | |  26  +5   | |   3       | |24h 9 7d 33| |Clear 3/20| |
| Running  3|  |oldest 4d  | |new in 24h | |next: #574 | |~~~spark~~~| |last 14m  | |
| Published |  +-----------+ +-----------+ +-----------+ +-----------+ +----------+ |
| Stopped 26|  +--------------------------------------+ +-------------------------+ |
| All items |  | Published per day (14d) bars + legend | | Status mix (stacked bar)| |
| Run order |  | Failures per day, Intake per day      | | Why items stopped (7d)  | |
| Logs      |  +--------------------------------------+ +-------------------------+ |
|           |  +--------------------------------------+ +-------------------------+ |
| [collapse]|  | Waiting longest (5): thumb #id title  | | Recent activity (12)     | |
| v time    |  |   age  [Review >]    [See all 247]    | | #561 triaged -> failed   | |
+-----------+  +--------------------------------------+ +-------------------------+ |
```
Sidebar 232px (collapsible to 64px icon rail via a button; state kept in `localStorage`, default expanded; rail items keep
`aria-label`+tooltip). Content max-width 1280px, 24px gutters.

Tablet 641-1023: sidebar hidden, replaced by the top bar with a menu button opening a left drawer. Phone <= 640: same top bar
(brand, search button, menu button); drawer is full-height 280px with a scrim, `Esc`/scrim/close button dismiss, focus trapped
inside while open and returned to the menu button on close; KPI cards 2 per row; tables become stacked cards; item decision
bar is fixed to the bottom. Without JS: the nav renders as a normal wrapped block above content and search is always visible
(progressive enhancement: `html.js` class is added by the script before paint, CSS collapses only under `.js`).

### Items table (`/items`, lanes)
```
 Waiting on you · 247                       [ All | Waiting | Running | Published | Stopped ]   sort: Oldest | Newest
+-----+-----+--------------------------------------------+------------------+-------+--------+-----------+
|     | #   | Title (2-line clamp)                       | Status           | Slides| Age    |           |   sticky thead, 40px
+-----+-----+--------------------------------------------+------------------+-------+--------+-----------+
| img | 567 | OpenAI says it will pay the full power bill| (o) Ready to rev.|   7   | 10h    | [Review >]|   row 64px, hover tint
| img | 560 | Fresh robots just walked themselves out... | (o) Needs answer |   -   | 33h    | [Answer >]|
| .. failed rows: error one-liner (plain reason) under title, red pill, [Retry...] link to item
+-----+-----+--------------------------------------------+------------------+-------+--------+-----------+
 Showing 25 of 247  [Show all]                                     (empty: illustration-free text + CTA)
```
Real `<table>` with `<th scope=col>`, sortable via links `?sort=age|new` (GET, server-side `ORDER BY`), status as a pill (dot +
label), the lane filter as a segmented control of links (each with count), `aria-current` on the active one. <=640px: each row
becomes a card (grid), th visually hidden but kept for AT.

### Item page (awaiting approval, >=1024)
```
< Waiting list                                              #566 <   > #568      Next waiting >
(h1) Item 567 · [Ready to review] [Channel post] [news] [10h ago]
+--[sticky decision bar]-----------------------------------------------------------------------+
| ! already published once (if any)   [ Approve & publish ] [ Ask for changes ] [ Reject ]  Drop v|
+----------------------------------------------------------------------------------------------+
+ Deck · 7 slides ---------------------------------+ Caption ------------------------+
|  [ current slide, ~480px wide, 4:5 ]  < 3 / 7 >    | textarea (editable)   [Save]    |
|  [ 1 ][ 2 ][ 3 ][ 4 ][ 5 ][ 6 ][ 7 ]  thumb strip | Source (3 lines) [Show all]     |
+----------------------------------------------------+ Details: theme · intent · IDs   |
+ Request changes: [textarea] [Send]   Regenerate: [note] [Regenerate]                  |
+ Conversation (bubbles)   + Revisions · N (details)  + Stage history   + Technical details +
```
Gallery = card grid of slide thumbs (auto-fill minmax(120px)) + large viewer; click opens `<dialog>` full-size.
Failed item: top card "Failed at <stage>" (flow C). needs_input: question card first, answer box autofocused.

## Design system

### Tokens (CSS custom properties; the existing names `--bg --raise --sink --line --ink --dim --faint --attn --work --good
--bad` are KEPT and re-valued so nothing hardcodes a second convention; new tokens added)
Spacing `--s1:4 --s2:8 --s3:12 --s4:16 --s5:24 --s6:32 --s7:48` (px). Radius `--r-s:8px` controls, `--r:12px` cards,
`--r-l:16px` dialogs, `99px` pills. Elevation: `--sh1:0 1px 2px rgb(16 24 40/.06)` (cards), `--sh2:0 8px 24px rgb(16 24 40/.12)`
(drawer, dialog, sticky bar); in dark mode shadows are replaced by 1px `--line` borders plus a faint top highlight.
Type (system stack `--sans`, `--mono`): `--fs-xs:12px` (floor for any text), `--fs-sm:13px`, `--fs-md:14px` (tables, controls),
`--fs-base:15px/1.55` (body), `--fs-lg:17px` card titles, `--fs-xl:22px` page h1, `--fs-kpi:30px/1.1` KPI numbers (weight
650, `font-variant-numeric:tabular-nums`). Letter-spacing -.01em on >=17px; .08em on uppercase kickers (12px, 600).
Layout: sidebar 232/64px, top bar 56px, table row 64px (thead 40px), control height 36px (44px at <=640px), icon 18px.
Z-index: bar 20, drawer 40, dialog 50, toast 60.

Colour roles - every text pair >= 4.5:1, UI boundaries >= 3:1 (computed).
| Token | Light | Dark | Notes (measured) |
|---|---|---|---|
| `--bg` canvas | #f4f6f8 | #0d1014 | |
| `--raise` card | #ffffff | #141920 | |
| `--sink` input/inset | #eceff3 | #0a0d11 | |
| `--side` sidebar | #ffffff | #0a0d11 | |
| `--line` hairline (decorative) | #dfe4ea | #1f2630 | decoration only, never a control edge |
| `--edge` control border | #78828e | #6b7788 | 3.6 on bg / 3.9 on card (light); 4.2 on bg (dark) |
| `--ink` | #11151b | #e8ecf2 | >=15:1 |
| `--dim` | #4b5563 | #9aa5b5 | 6.55 on sink / 7.08 on card (dark); sidebar 7.56 / 7.81 |
| `--faint` (text) | #5f6875 | #8793a3 | 5.64 white, 5.21 bg, 4.89 sink (light); 5.66-6.24 (dark). Old #6b7480 failed on bg/sink (4.37/4.11): do not use |
| `--brand` | #4338ca | #a5b4fc | links, active nav; 7.9 on white, 8.85 on dark card; white-on-brand 7.9 |
| `--brand-tint` | brand @9% on card | brand @14% on card | active nav bg; text on it 6.82 / 6.72 |
| `--good` (fill) | #1f7a4d | #5cc08e | primary button: white text 5.32 (light); dark text #0a0d11 on it 8.7 (dark) |
| `--bad` text | #b3342b | #ef8a82 | 6.1 / 7.25; **hover fill of danger button uses `--bad` with `--on-bad`: white in light (6.1), #0a0d11 in dark (8.0)**, never white on the dark red |
| `--attn` text | #9a5b00 | #f0a84a | 5.43 / 8.75; `--attn-dot` #e0932f for dots/borders only |
| `--work` | #2a6db0 | #7db4ec | 5.37 / 8.08; operator bubble bg white text 5.37 (light); dark: bg #2a6db0 white text 5.37 |
| `--focus` | #4338ca | #a5b4fc | 2px ring + 2px offset, >=3:1 against every surface |
Status pill = tinted bg (12-16% of its colour on the card) + darker text: good #166534 6.06, bad #9f2a22 6.18, attn #7a4500
6.85, work #1e4f8a 7.0, neutral #4b5563 6.51 (light); dark pills #7fd6a6 7.55, #f4a09a 6.67, #f6bd72 7.71, #9cc6f2 7.31, #aab4c2
6.64. Every pill also has a dot + text label. Chart series: published `--good`, failed `--bad`, intake `--work` - each >= 5:1 light
and >= 7:1 dark against the card; series are also distinguished by label/pattern in the legend (never colour alone).
Light/dark follow `prefers-color-scheme`; no toggle (an optional manual toggle can come later via `data-theme`, the existing
`:root[data-theme]` hook is preserved).

### Components (each: default / hover / focus-visible / active / disabled / busy / error where relevant)
- **App shell**: `<aside class=side>` (brand, `<nav aria-label="Main">` links with icon + label + count badge, collapse button,
  footer: "All times UTC · read-only data"), `<div class=top>` (menu button <=1023, `<h1>`, subtitle, search form, live/paused
  indicator, page `actions` slot), `<main id=main tabindex=-1>`. Active link: brand-tint bg, brand text, `aria-current=page`,
  3px left rail.
- **Card** `.card` (radius 12, `--sh1`, 1px `--line`, padding 16/20) with optional header row: `h2` (17px) + right-aligned action
  link. One card component for every panel; the old `.card>h2` caps kicker becomes `.kicker`.
- **KPI card** `.kpi`: label (13px dim) with icon, value (30px), delta/sub line (13px, text e.g. "+5 in 24h", never colour-only),
  optional sparkline right-aligned (SVG 96x28, `aria-hidden`; the number carries the meaning), whole card is a link to the
  filtered list when it has one (focus ring, hover lift 1px + `--sh2`).
- **Button** `.btn` primary(green)/secondary(outline `--edge`)/danger(outline red, fills on hover)/quiet(text), sizes 36/44.
  `[aria-disabled=true]`: 55% opacity + dashed border (still >= 3:1 boundary) - but disabled is never used for a main action
  that is merely unavailable; show a reason text instead. Busy: label -> "Working...", `pointer-events:none`.
- **Pill** `.pill[data-status]` (dot + label; `title` = raw status).
- **Table** `.tbl`: sticky thead (`position:sticky; top:var(--top-h)`), zebra none, row hover `--sink`, 1px bottom lines, `th scope=col`,
  numeric columns right-aligned tabular. Focus-within row outline for keyboard.
- **Segmented control** `.seg` (lane filter / sort): links with `aria-current`.
- **Empty state** `.empty`: icon (32px, dim), one-sentence title, one-sentence hint, primary CTA. Every list/table/chart card has one.
- **Notice/toast** `role=status` (success) / `role=alert` (error), top of content, auto-dismiss 6s only for success (JS), always
  dismissible, from `NOTICES` code map.
- **Slide gallery + viewer**, **decision bar**, **timeline** (done/now/todo/failed-here/off with icon + text + `aria-label`),
  **form field** (visible label, hint, error with `aria-describedby`, value preserved), **chat bubble**, **error page**,
  **disclosure** (`<details>` styled; chevron rotates): as in rev 1 spec, restyled with the tokens above.
- **Skeleton/loading**: pages are server-rendered, so no spinners; busy buttons and the "Rewriting..." banner cover waits. Charts
  with < 2 data points show "Not enough data yet" instead of an empty plot.

### Microcopy rules
Plain words, verb-first, sentence case. Status label map (single dict `STATUS_LABEL`; raw status stays in `data-status`/`title`):
awaiting_approval "Ready to review", needs_input "Needs your answer", revision_confirm "Confirm change", revision_requested
"Rewriting", ingested/extracted/triaged/researched/synthesized/composed/rendered "Working: <stage>", approved "Approved",
publishing "Publishing", published "Published", failed "Failed", rejected "Rejected", dropped "Dropped". Sources: dm "DM",
channel "Channel post". Nav labels: Overview, Review (= waiting on you), Running, Published, Stopped, All items, Run order, Logs.
Counts pluralised ("1 item", "247 items"). Publishing button reads "Approve & publish" and its confirm states what goes out and
whether it is a repeat. Errors: what happened, what was NOT changed, what to do next. Raw `last_error`/logs appear verbatim only
under "Technical details". Times relative with absolute UTC in `title`; the page states "all times UTC" once in the shell.

### Refresh policy (shell-level)
`<meta refresh>` removed. `dashboard.js` polls: every `REFRESH_S` (20s) it reloads only when the tab is visible AND no
`input/textarea` has a value or focus AND no `<dialog>`/drawer is open; the top-bar indicator shows "Live · updated 12s ago"
(live) or "Paused while you type" (paused). `<noscript>` meta refresh keeps old behaviour. Pages that have nothing in flight
don't poll. Overview polls (it has running items/KPIs).

## Flows (unchanged logic from rev 1, restated briefly, states included)
A **Review the pile**: Overview KPI/"Waiting longest" or sidebar Review -> table -> Review -> decision bar (approve with confirm / ask
for changes / reject / drop menu) -> toast "Approved #N - publishing" -> "Next waiting". Empty: "You're all caught up." 409:
styled "Nothing was changed - #N already moved on (now: X)" with Back / Next waiting.
B **Answer a stuck item** (needs_input): question card top, answer autofocus, toast "Sent - resuming at <stage>". (`/post`-style
"send what I have" is explicitly *not built* - user said "Not now".)
C **Understand and retry a failure**: "Failed at <stage>" card: plain reason (`explain_error`), primary "Retry from <stage>" (existing
requeue), "Other stages", "Technical details"; timeline shows "failed here".
D **New post**: compact form on Overview and Items ("+ New post" in top bar focuses it / opens it); Cmd/Ctrl+Enter; `TooThin`
shown inline with the text preserved.
E **Run order**: table with position, big move buttons, backing-off chip with the retry time. Empty: "Nothing queued - the pipeline
is idle." F **Logs**: filter by text/item/level, newest first, 500 lines default, "show all".
G **Overview**: read-only health snapshot; every KPI/list links to the filtered view; error state (a query raising) renders the
card as "Couldn't load this - reload", never a 500 page (each card's data fetched in try/except around the *read*, logged).

## KPI -> data source (read `src/pipeline/db.py`; all read-only, `db.conn.execute_fetchall`, timestamps are UTC ISO strings so
lexical `>=` comparison is correct - same as `published_since`)
| Card / visual | Value | Exact source |
|---|---|---|
| Waiting on you | count | `status_counts()` summed over LANES `attn` statuses (awaiting_approval, needs_input, revision_confirm) |
|  | oldest age | `SELECT MIN(status_updated_at) FROM items WHERE status IN (<attn statuses>)` -> `ago()` |
| Failed | current | `status_counts()["failed"]` |
|  | new in 24h | `SELECT COUNT(*) FROM events WHERE to_status='failed' AND at>=?` (`events(at,to_status)`; ~4.6k rows, fine unindexed) |
| In progress | count | `status_counts()` summed over `RUNNING` |
|  | next up | first of `db.queue_order(sorted(RUNNING))` (already used by `/queue`) |
| Published 24h / 7d | counts | `db.published_since(24)` / `db.published_since(168)` (`items.published_at`) |
|  | sparkline / bars (14d) | `SELECT substr(published_at,1,10) d, COUNT(*) FROM items WHERE published_at>=? GROUP BY d`; zero-fill the 14 UTC days in Python |
| Failures per day (14d) | bars | `SELECT substr(at,1,10) d, COUNT(*) FROM events WHERE to_status='failed' AND at>=? GROUP BY d` |
| Intake per day (14d) | bars | `SELECT substr(created_at,1,10) d, COUNT(*) FROM items WHERE created_at>=? GROUP BY d` |
| Publishing health | last published | `db.last_published_at()` -> `ago()` |
|  | last-hour pace | `db.published_since(1)` vs cap `3600 // IG_MIN_PUBLISH_GAP_S` (module constant in `pipeline.config`, = 20 per hour; import it, do not hardcode) |
|  | held state | `SELECT COUNT(*), MIN(next_attempt_at) FROM items WHERE status IN ('approved','publishing') AND next_attempt_at>?now` -> "Clear" if 0 else "Held: N waiting, retries at <time>"; first row's `last_error` truncated to 120 chars in `title`/details (escaped). Label is "Held", not "throttled": the DB cannot distinguish a throttle deferral from other retries; do not claim an IG quota number - there is none stored |
| Status mix | stacked bar | `status_counts()` grouped by lane (the same `LANES`) with legend text + counts |
| Why items stopped (7d) | top 5 reasons | `SELECT detail, COUNT(*) FROM events WHERE to_status='failed' AND at>=? GROUP BY detail ORDER BY 2 DESC LIMIT 5`, first line truncated to 90 chars, run through `explain_error` (UX-5; before that, raw escaped). Dropped: `db.dropped_reasons_since(168)` (existing, `items.triage_reason`) as a second list |
| Waiting longest | 5 rows | `SELECT id, raw_text, status, status_updated_at, rendered_paths FROM items WHERE status IN (<attn>) ORDER BY status_updated_at ASC LIMIT 5` |
| Recent activity | 12 rows | `SELECT item_id, from_status, to_status, at, detail FROM events ORDER BY id DESC LIMIT 12` |
Not available without new backend (so NOT shown): IG API quota remaining, time-of-day engagement, per-model cost. No new tables/columns.
"Today" is avoided in labels: windows are rolling ("last 24h", "last 7 days"), dates in charts are UTC days, stated in the card footer.

## Heuristic self-check (Nielsen)
1 status visibility: live/paused indicator, toasts, KPI health, busy buttons, "Rewriting" banner. 2 real-world language: label map,
plain reasons, "Held" not internals. 3 control: confirms, Esc/scrim closes, drafts never wiped, easy-to-reverse list Approve
(UX-3 note). 4 consistency: one card/pill/button/table/empty component, one token set. 5 error prevention: Approve apart from
Reject/Drop, confirm lists what is published/cleared, double-submit guard, already-published banner. 6 recognition: nav always
visible with counts, stage names/slide numbers shown. 7 efficiency: Overview -> Review -> Next waiting; `/`-to-search shortcut
(`/` focuses search when not typing), Cmd/Ctrl+Enter submit; `#id` jump; sort/filter links. 8 minimalism: details folded, one
primary action per row, charts limited to 3. 9 recovery: styled error pages, Retry-from-stage, raw detail one click away.
10 help: hints under forms, shell footer, docs path.

## Accessibility acceptance criteria (WCAG 2.2 AA; tester verifies at 1440 / 768 / 390, light and dark via emulated colour scheme;
devs can self-check the structural ones by reading the rendered HTML string and the CSS, no browser needed)
Perceivable (P)
- P1 Every text/background pair in the token table meets 4.5:1 and control edges/focus ring 3:1 (tester: axe contrast + spot checks:
  primary and danger buttons incl. dark hover, pills, KPI sub-lines, sidebar, table headers, operator bubble, chart legends).
- P2 No `opacity` < 1 used to de-emphasise text or primary actions (grep CSS: only on disabled controls and decorative elements).
- P3 State is never colour-only: pills/timeline/charts/age-stale all carry text or icon; each chart has `role=img` with an
  `aria-label` listing its numbers, plus a visible number elsewhere on the card.
- P4 Slide images `alt="slide N of M"`; decorative thumbs `alt=""`; icons `aria-hidden=true`; viewer image alt updates with slide.
- P5 Reflow: no horizontal page scroll at 320-1440px and at 200% zoom (tables become cards <=640px; the timeline and `<pre>`
  scroll inside their own container).
Operable (O)
- O1 All flows keyboard-only; visible `:focus-visible` ring on every link/button/input/summary/KPI card/table row link.
- O2 First Tab stop = "Skip to content" (visible on focus) -> `main#main`; focus order = visual order; drawer and `<dialog>` trap
  focus while open, `Esc` closes and returns focus to the trigger; no trap otherwise.
- O3 Sticky top bar, thead and decision bar never obscure the focused element (`scroll-margin-top`/`scroll-padding-top`, 2.4.11).
- O4 Targets >= 36px desktop, >= 44px at <=640px (AA floor 24px), including run-order buttons and the sidebar collapse button.
- O5 Approve, Drop, Requeue need an explicit confirm; Enter in a text field never triggers them; double submit blocked.
- O6 Auto-refresh never fires while a field has text/focus or an overlay is open; a visible "Paused while you type" state; noscript
  fallback. No motion when `prefers-reduced-motion`; no auto-playing animation > 5s.
Understandable (U)
- U1 Every field has a visible `<label>`; errors are text next to the field linked with `aria-describedby`; typed text survives.
- U2 Every 4xx the dashboard raises renders the styled error page (404 `/item/999999`, 409 approve on non-awaiting, 400 empty caption)
  with the original status code, what was not changed, and a link out.
- U3 Notices use `role=status`/`role=alert`; `?notice=` renders only mapped strings (`?notice=<b>x` renders nothing).
- U4 `<html lang=en>`, unique `<title>` per page, one `<h1>` per page (top bar), headings in order, consistent nav order on every page.
Robust (R)
- R1 Landmarks: `aside`+`nav aria-label=Main`, `header`/top bar, `main#main`; `aria-current=page` on the active nav link/segment;
  `aria-expanded` on drawer/search toggles; `<th scope=col>`; tables have a caption (visually hidden) or `aria-label`.
- R2 Valid HTML: unique ids, no nested forms (`form{display:contents}` wrappers preserved), icons via `<use>` resolve (sprite emitted once).
- R3 axe: 0 serious/critical violations on `/`, `/items`, `/queue`, `/logs`, item pages in 3 statuses, both themes.
- R4 No external requests (network log shows only 127.0.0.1); no new JS library; inline scripts <= ~150 lines total, vanilla.
Functional AC (all packages): no new mutating route; every POST keeps its guard (status check, confirm token, `HTTPConflict` when stale);
actions still go through `pipeline` functions; `esc()` on every interpolated value; the test-compat contract above holds; existing
tests green except the listed updates; new pure helpers (`overview_stats`, `sparkline`, `stacked_bar`, `plain_title`,
`explain_error`) have unit tests including empty-DB and hostile-text cases; ruff clean.

## Build packages
Dev environment note: devs have no browser (Python Playwright is not in the venv). Dev self-check = unit tests on rendered HTML
strings/pure functions + reading CSS; every visual/390px/contrast/keyboard AC is **verified by the tester with Playwright MCP**.
Order: UX-1 first (everything depends on it). Then UX-2, UX-3, UX-4, UX-7 can run in parallel (they touch different functions;
each adds CSS only inside its own fenced block). UX-5 after UX-4; UX-6 after UX-5 (same `detail()`/`action()`/`timeline_control()`).
All are size M unless stated; UX-1 is the largest.

**UX-1 - Foundation: tokens, static assets, app shell, components** (M+)  after: none
- Goal: the design system and shell every page uses; fixes H4/M6/M7/L11 globally.
- Touches: new `scripts/dashboard_static/dashboard.css` + `dashboard.js` (tokens, shell, all shared components, per-package fenced blocks,
  drawer/search toggle/sidebar collapse, refresh policy, busy/double-submit, confirm-on-submit helper reading `data-confirm`,
  `/` focuses search); `dashboard.py`: delete the inline `CSS`, add asset loader, `ICONS` sprite, `STATUS_LABEL`/`SOURCE_LABEL`/`NOTICES`
  constants, `plain_title()`, `page()` (new keyword-only signature above; shell markup; skip link; notice slot), `status_badge()` (pill),
  `thumb()`, `action()` (accepts `confirm=` -> `data-confirm`, `busy`), `ago()` unchanged; update the four existing `page(...)` call sites
  (index/queue/detail/logs) to pass `active`/`heading` (logs gets `active="logs"`).
- AC: P1, P2, P5 (shell), O1, O2 (skip link + drawer), O4, O6 (refresh), U4, R1, R2 (shell); sidebar nav present on every page with counts and
  `aria-current`; no `<meta refresh>` when JS runs (noscript fallback present); phone header has no overflow (reason: nav in drawer, search toggle);
  asset files missing -> startup error; light+dark tokens match the table; pills show labels with `data-status`.
- Tests to update: any asserting raw status text in HTML, and the `meta refresh` presence if tested; contract strings must still hold.

**UX-2 - Overview page** (M)  after: UX-1
- Goal: at-a-glance health (new capability).
- Touches: new `overview_stats()`, `sparkline()`, `bars()`, `stacked_bar()` (pure), `home()` handler for `GET /` (delegates to `index()` when
  `lane|q|all|thin` present) and `GET /overview`; `build()` routes; Overview cards per the KPI table; `/new` form on Overview.
- AC: every KPI traces to the KPI->data table (reviewer checks queries); empty DB renders all cards with zeros/empty states and no 500;
  hostile text in `raw_text`/`detail` is escaped; P3/P4 charts have `role=img` + `aria-label`; KPI cards link to their filtered lists; one card
  failing its read renders the "couldn't load" card; old `/?lane=` and `dash.index(...)` behaviour unchanged.

**UX-3 - Items table (board)** (M)  after: UX-1
- Goal: F2 (list side), H3, M8.
- Touches: `index()` only (+ `GET /items` alias route): table markup, segmented lane filter, `?sort=age|new`, pluralised crumb, empty states, "Review"
  /"Answer" primary action (`class` before `href`, text exactly `answer` for revision_confirm), Drop as quiet secondary, **Approve/Reject removed from
  rows** (decision on the item page), failed rows show a one-line plain reason, new-post form preserving text on `TooThin`.
- AC: O4, R1 (table semantics), U1; no approve/reject POST forms in the list; `href='/item/{i}'>answer</a>` still present; search/`#id` jump
  unchanged; stacked-card layout <=640px (tester, visual).
- Reversal path (easy to undo): row actions are produced by one function `row_actions(item, *, allow_approve=False)`; flipping the default
  to True restores Approve/Reject in rows (it then also gets UX-6's confirm). Tests that scraped list approve forms updated, flagged in PR.

**UX-4 - Item page layout, decision bar, slide gallery** (M)  after: UX-1
- Goal: H1.
- Touches: `detail()` (page header, card order, two-column layout, sticky decision bar, "Next waiting"/"waiting list" crumb using the same
  prev/next SQL pattern restricted to attn statuses, source clamp + Show all, folded Technical details with human titles "Research (3 sources)"),
  new `slide_gallery(item)` (grid + `<dialog>` viewer, no-JS fallback = plain links as today), `regen_form()`/`caption_form()`/`chat_html()` markup
  only (copy and form actions unchanged), `published_warning()` into the bar.
- AC: Approve/Ask for changes/Reject visible without scrolling at 1440x900 and 390x844 (tester); viewer slides >= 400px wide, arrows/Esc, focus
  return (O2); O3; P4; contract strings (`waiting on your answer`, `revisions · N`, `tl-node now`, `Item {id}`) intact; non-awaiting statuses
  render without the bar and without errors.

**UX-5 - Failure and stuck-item recovery** (M)  after: UX-4
- Goal: H5.
- Touches: `detail()` header card, `error_text()` (keep signature/behaviour; tests call it) + new `explain_error()` (ordered (regex, sentence) constants;
  unknown -> generic sentence, raw text always in Technical details), `timeline_control()` (failed-here/off states from `db.events_for`, labels,
  `aria-label`; keep `tl-node` classes), new `retry_card()` posting to existing `/item/{id}/requeue`, needs_input question card promoted + autofocus.
  Also used by Overview "Why items stopped" (UX-2 falls back to raw until this lands).
- AC: failed item shows stage + plain reason + Retry + verbatim `last_error` under Technical details; needs_input shows the question first;
  `revision_requested` keeps `rcopy.REVISION_WAITING_SUMMARY`; empty/None `last_error` handled; failed-here marker has text (P3).

**UX-6 - Action safety, feedback, error pages** (M)  after: UX-5
- Goal: H2 feedback, H3 confirms, M9.
- Touches: `action()`/`timeline_control()` confirm texts, `act()`/`say()`/`move()` final redirects (append whitelisted `notice=<code>` to the Referer path,
  fall back to Referer/`/`), `build()` middleware rendering the styled error page for `HTTPClientError` (status codes and `text` preserved; 5xx untouched), notice slot use.
- AC: O5, U2, U3; approve toast "Approved #N - publishing"; every verb shows a notice; arbitrary `?notice=` renders nothing; HTTP codes asserted by existing
  tests unchanged (409/400/404, `Item {i} has moved on`); no new mutating route; security note in PR (reviewer security pass: user input/redirects).

**UX-7 - Run order and logs** (S)  after: UX-1 (parallel with UX-2/3/4)
- Goal: M10, L11 (queue), F12.
- Touches: `queue()` (table, >=36/44px move buttons, `aria-label`s "Move #574 down", backing-off chip with `next_attempt_at`, empty state), `logs()`
  (GET `q`, `level`, `n` default 500, count line "Showing 500 of N lines", level prefix styling), shared line-filter helper reused by `item_log()`.
- AC: O4; labelled filter input; filter returns only matching lines, newest first, capped at 500 by default; `move()` untouched; empty states.

## Docs to change
`docs/usage.md` "## The dashboard": new route table (`/` Overview, `/overview`, `/items`, `/queue`, `/item/<id>`, `/logs`), the app shell and nav labels
(the old "needs attention · working · good · bad" wording becomes Review/Running/Published/Stopped), what each Overview card means and its source
window (rolling 24h/7d, UTC days; "Publishing health" is "Held", not an IG quota), the decision bar, gallery, Retry card, confirm prompts and toasts,
Approve now lives on the item page, log filters, the refresh pause ("Paused while you type"), and the two static files in `scripts/dashboard_static/`.
Architect/PM: note the new assets dir and the `/` behaviour change in project records.

## Decisions and open items
1. `/` becomes the Overview; the list is `/items` and `/?lane=...` still works (delegation, no redirect, so tests/bookmarks are safe).
2. CSS/JS split into two static files inlined at import (no static route). Reversible: concatenate back into constants.
3. Publishing "throttle state" is shown as "Held" derived from `next_attempt_at`; no IG quota number exists in the data and none is invented.
4. Approve moved to the item page behind a confirm (user did not object); reversal flag in UX-3.
5. `/post` equivalent: not built ("Not now").
6. Attn order stays newest-first on the list with an explicit Oldest sort control; Overview shows "Waiting longest".
7. Dark theme and the new shell/charts are specified, not yet rendered; the tester verifies visually (and may adjust tints within the contrast floor).


## T384 slide images and backgrounds

Owner: ux-designer. Task T384d. Feeds T384e (senior-dev). Source: `.claude/design/T384-element-slides.md` §3 + user answers (doodle gets images; bg = dark + light + photo). All CSS goes in `templates/base.html.j2`; class names are per-element (`.hero`, `.tone-*`, `.has-bg`), none keyed to a slide type. Contrast numbers computed with WCAG 2.x relative luminance (script: scratchpad `c.py`, `s.py`, `a.py`, `d.py`). NOT yet rendered (local file/http serving was blocked in this session) - the contact-sheet in section 5 is the first visual check; see risks.

### 1. Tones (`.slide.tone-dark`, `.slide.tone-light`)

Markup contract: the slide gets `tone-dark|light` when `bg.tone` is in BG_TONES, and the template does NOT emit the inline palette `background:` for it (inline would beat the class). Doodle never gets a tone class.

One value set for all 11 non-doodle themes (a tone is a neutral surface; the theme still supplies type, ornament, accent hue). Accent is derived from the theme's own accent, so each theme keeps its colour identity. Needs one new root var (the alias avoids a self-reference cycle):

```css
:root{ /* add next to --accent */ --accent-in:{{ theme.accent }}; --accent2-in:{{ theme.accent2 }}; --on-accent:#FFFDF7 /* keep today's literal */; }

.slide.tone-dark{
  --bg:#101218; --fg:#F5F7FA; --muted:#A9B1BF; --card:#1B1F28; --rule:#5B6475;
  --accent: color-mix(in srgb,var(--accent-in)  50%,#fff);
  --accent2:color-mix(in srgb,var(--accent2-in) 50%,#fff);
  --on-accent:#101218;
  background:var(--bg);               /* beats .style-aurora's gradient (0,2,0 vs 0,1,0) */
}
.slide.tone-light{
  --bg:#F6F4EE; --fg:#14161B; --muted:#4A515E; --card:#FFFFFF; --rule:#8A8F99;
  --accent: color-mix(in srgb,var(--accent-in)  50%,#000);
  --accent2:color-mix(in srgb,var(--accent2-in) 50%,#000);
  --on-accent:#FFFFFF;
  background:var(--bg);
}
/* the few hardcoded colours that a tone would otherwise break */
.slide[class*="tone-"]::before{content:none}                    /* sketchbook paper texture is a white glow */
.style-sketchbook .kicker,.style-sketchbook .fmark{color:var(--on-accent)}   /* was #FFFDF7 */
.style-newsprint .codeblock .lang{color:var(--on-accent)}                    /* was #fff */
.style-aurora ol.flow .n,.style-aurora .mdbody ol>li::before{color:var(--on-accent)}  /* was #1A1033 */
.tone-dark.style-newsprint .codeblock,.tone-light.style-newsprint .codeblock{background:var(--card)} /* was #E4E6EA */
```
Default `--on-accent` per theme must equal the literal it replaces (`#FFFDF7`/`#fff`/`#1A1033`) so non-tone renders stay pixel-identical: set it as `--on-accent` on `.style-sketchbook`, `.style-newsprint`, `.style-aurora` respectively, `#FFFDF7` otherwise. (Smallest alternative: only add the 4 tone-scoped overrides `.tone-dark.style-sketchbook .kicker{color:#101218}` etc. - same result, no `--on-accent` var; dev's call.)

Contrast (WCAG ratio; AA needs 4.5 text, 3 large/non-text):

| Pair | tone-dark | tone-light |
|---|---|---|
| fg / bg | 17.4 | 16.5 |
| muted / bg | 8.7 | 7.3 |
| fg / card | 15.4 | 18.1 |
| muted / card | 7.6 | 8.0 |
| rule / bg (non-text, table and divider lines) | 3.14 | 2.95 (decorative dividers; table rows also separated by spacing) |
| on-accent / accent fill, worst over 11 themes x 2 accents | 5.0 | 5.4 |

Accent text / bg (50% mix), per theme, accent1 / accent2:

| theme | dark | light |
|---|---|---|
| aurora | 14.1 / 14.5 | 5.6 / 5.3 |
| blockprint | 5.0 / 5.0 | 18.5 / 18.5 |
| carbon | 12.9 / 13.5 | 6.0 / 5.8 |
| ember | 11.6 / 13.1 | 7.3 / 6.3 |
| manuscript | 8.0 / 8.4 | 13.1 / 11.8 |
| newsprint | 6.2 / 7.4 | 16.5 / 12.0 |
| orchid | 11.9 / 11.5 | 7.4 / 7.4 |
| riso | 5.3 / 5.3 | 18.2 / 18.2 |
| signal | 10.8 / 9.6 | 8.4 / 9.9 |
| sketchbook | 11.6 / 8.2 | 7.5 / 12.5 |
| tidal | 15.1 / 14.1 | 4.9 / 5.7 |

Minimum 4.9 everywhere, so accent text passes AA at any size. Black-on-white themes (blockprint, riso) go grey-accent on dark (5.0) - acceptable, their accent equals ink anyway.

### 2. Hero image on non-photo slides

Draw `.photo.hero` as the FIRST child of `.body` (above the headline, so a thumb-stopping image leads) on any slide whose `image_mode == 'hero'` and `type != 'photo'`. Photo slides unchanged (no `.hero`). Inset stays last child.

```css
.hero{flex:0 1 420px;min-height:160px;max-height:420px}   /* wins over .photo's 660 */
.hero img{max-height:100%;min-height:0;max-width:100%}      /* still contain, never cover */
```
Why it is safe with the overflow guard: `.hero` is the only `.body` child with `flex-shrink` slack (min 160px), so when text is long the image gives up height first; layout only reaches `data-shrink=1` and then `Recompose` once the hero is at 160px and text still overflows. Add `.slide[data-shrink="1"] .hero{flex-basis:300px}` (mirrors the existing `.photo` 480 step). Budget at 1350 canvas (body ~1030px after padding/kicker/footer): 420 hero + 36 gap + h2 (2 lines, 150) + 36 + 3 bullets (~270) = ~910, fits; hook/h1 slides (3 lines 300) fit via shrink to ~300. Per-theme frames come for free from existing `.style-X .photo` rules (blockprint border, sketchbook sketchy border, aurora hairline). Hero + inset on one slide is allowed by the model but the inset is hidden when a hero exists (`{% if s.image_mode == 'inset' %}` already excludes it - modes are exclusive; no extra rule).
Empty/error: missing file never reaches the template (render.with_image_uris drops it), so there is no broken-image state.

### 3. Backdrop photo + tone + content image

Rules (all already follow from `--bg`, which the existing `.has-bg::after` scrim mixes in, so a tone makes the scrim dark or light automatically):
- `.has-bg` set when a backdrop exists (`bg.image`, else `image` with `image_mode=='background'`); `bg.tone` and a content image (`hero`/`inset`) may co-exist: backdrop = layer 0, scrim = 1, content = 2. Content image keeps its `.photo/.inset` card (opaque `--card`), so it never competes with the backdrop for contrast.
- Existing scrim is kept as is. Its weakest point is the top edge, combined alpha 0.69 (radial 0.42 over linear 0.46). Worst case = white photo under tone-dark / black photo under tone-light.
- One addition, tone-scoped only (so old `has-bg` goldens stay identical):

```css
.has-bg.tone-dark,.has-bg.tone-light{
  --muted:color-mix(in srgb,var(--fg) 88%,var(--bg));   /* muted tokens are too faint over a photo */
  --accent:var(--fg); --accent2:var(--fg);              /* accent text cannot be guaranteed over arbitrary pixels */
}
.has-bg.tone-light h1,.has-bg.tone-light h2{text-shadow:0 4px 30px rgba(255,255,255,.5)}  /* base shadow is black */
```
Worst-case contrast over the weakest scrim point (alpha 0.69, extreme photo):

| | fg | muted (token) | muted (88% fg fix) |
|---|---|---|---|
| tone-dark over pure white photo | 6.2 | 3.1 FAIL | 4.9 |
| tone-light over pure black photo | 7.6 | 3.4 FAIL | 5.5 |

Accent text over a photo reached only 3.3 (dark) / 4.4 (light) at best, hence accent = fg there (fills such as bullets and bars then render in fg; non-text 3:1 is met). Cost: monochrome look on tone + photo slides; stated trade for "AA over any photo".
A `bg.image` with NO tone is today's behaviour (theme palette scrim); its muted tokens can dip below 4.5 on extreme photos (pre-existing; `.sub` already uses fg). Optional hardening: drop the `.tone-*` qualifier from the muted line - changes the existing background golden, so T384a baseline must be re-blessed; default is not to.

### 4. Doodle (paper / hand-drawn): images, no tones

Doodle ignores `bg.tone` (template never emits the class). It renders: content/hero/photo images in a taped, slightly rotated sketchy frame; `bg.image` / `image_mode=background` as a faded paper backdrop. Remove the `style != 'doodle'` guards (photo.html.j2, base `bg` and `inset` conditions). No new assets.

```css
/* frame: reuses the sketchbook idea (uneven radii) with doodle ink */
.style-doodle .photo,.style-doodle .inset{
  position:relative;overflow:visible;background:#fff;padding:16px;
  border:4px solid var(--fg);
  border-radius:255px 15px 225px 15px/15px 225px 15px 255px;
  box-shadow:6px 7px 0 rgba(17,17,17,.12);
  transform:rotate(-1.2deg);
}
.style-doodle .photo img,.style-doodle .inset img{border-radius:6px}
/* two pieces of tape; decorative, aria-irrelevant (no text) */
.style-doodle .photo::before,.style-doodle .photo::after,
.style-doodle .inset::before,.style-doodle .inset::after{
  content:"";position:absolute;width:150px;height:42px;top:-22px;
  background:rgba(250,226,140,.78);box-shadow:0 1px 2px rgba(17,17,17,.15);
}
.style-doodle .photo::before,.style-doodle .inset::before{left:-30px;transform:rotate(-32deg)}
.style-doodle .photo::after,.style-doodle .inset::after{right:-30px;transform:rotate(30deg)}
.style-doodle .inset{transform:rotate(1deg)}            /* alternate tilt so a stack of two does not look stamped */
.style-doodle .hero{flex-basis:380px;max-height:380px}  /* doodle headlines are 112px, leave more room */
.style-doodle[data-shrink="1"] .hero{flex-basis:280px}

/* backdrop: paper-tinted, faded, no blur needed */
.style-doodle .bg img{filter:grayscale(.35) sepia(.25) contrast(.9) brightness(1.05);opacity:.22;transform:none}
.style-doodle.has-bg::after{background:rgba(255,252,244,.72)}   /* replaces the theme-bg gradient scrim */
.style-doodle.has-bg h1,.style-doodle.has-bg h2{text-shadow:none}
.style-doodle.has-bg .sub{opacity:1}
```
Contrast over the doodle backdrop (photo 22% over white, 72% paper scrim; extremes): ink #111 16.1-18.6, muted #2E2E2E 11.6-13.4. Doodle accent red #E0453A is 3.5-4.1 here (4.13 on plain white today): it is only used at large sizes (>=32px marker/stat text), so 3:1 large-text AA holds; do not use it for small text. Rotation 1.2deg and tape overhang (-30px) stay inside the 84px side padding; the tape sits on the white margin, never over text because the hero is a flex child above the headline (gap 40px >= tape overhang 22px).
Remove `TEXT_ONLY_THEMES` and the doodle copy warning as per the design doc section 3; no theme exclusion remains.

### 5. Contact-sheet checklist (dev T384e self-check, tester T384j sign-off, ux-designer visual sign-off)

Render each combination from one fixture deck (point with bullets, hook/h1, stat, compare table, chart, code), 1080x1350, look at every one:

| # | Combination | Themes |
|---|---|---|
| A | No tone, no image (regression) | all 12, pixel-identical to T384a golden |
| B | tone-dark, no image | 11 (not doodle) |
| C | tone-light, no image | 11 |
| D | hero image (point + hook + chart + code slide) | 12 (doodle frame) |
| E | inset image | 12 |
| F | bg photo only (no tone) | 12 (doodle = faded paper) |
| G | bg photo + tone-dark; bg photo + tone-light | 11 each |
| H | bg photo + tone + hero image together | aurora, blockprint, sketchbook, newsprint, signal, + doodle (no tone) |
| I | extreme photos: all-white and all-black photo under G | 3 themes (carbon, riso, aurora) |
| J | long text + hero (forces shrink): headline 3 lines + 4 bullets | 12; confirm hero shrinks first, no Recompose for a normal-length slide |
| K | `bg:{tone:"dark"}` on a doodle deck | doodle: identical to A |

Pass criteria (testable):
1. Every text/bg pair measured in the screenshot (headline, bullets, sub, kicker, footer, table cells, stat label) >= 4.5:1 (>= 3:1 for >= 24px regular or >= 18.66px bold); spot-check with sampled pixels on B, C, G, I.
2. No hardcoded-colour breakage: sketchbook kicker/fmark, newsprint codeblock + `.lang`, aurora flow numbers readable on B and C.
3. No texture or gradient bleeding through a tone: sketchbook no white glow, aurora no mesh gradient (B, C).
4. Hero: image fully visible (contain, no crop), headline and all bullets visible, footer not overlapped; content never clipped by `.body` overflow.
5. G/H: backdrop recognisably a photograph (not solid), headline text not on top of a content image.
6. Doodle D/E/F: frame rotated <= 1.5deg, tape not overlapping text, image inside the 84px side padding; F backdrop pale and readable.
7. Keyboard/AT: images carry `alt=""` (decorative; the headline is the content) - unchanged contract; nothing is conveyed only by tone colour.
8. A-row output byte-identical to T384a golden for slides without tone/new image fields.

### Open risks
- Not visually prototyped (browser could not open local files/serve scratch HTML here); every value above is computed, not eyeballed. Expect to tune tape size, hero basis (420/380) and the 50% accent mix on first contact sheet; the contrast table is the guard rail when tuning.
- Accent = fg on tone + photo slides drops colour identity there; alternative (raise scrim floor to ~0.85) would darken the photo more. Decision for the user if the monochrome look is disliked.
- `color-mix` already used in the template (Chromium renderer), so no new browser dependency.
- Rule colour is 2.95 on tone-light (just under 3:1); decorative only. Darken `--rule` to `#7A808C` (3.6) if a table must keep visible separators.
- Pre-existing: muted tokens on theme-palette + background photo may drop under 4.5 on extreme photos (carbon/signal/ember); left untouched to keep goldens.
- Hero inside `.style-blockprint .frame`/aurora `.frame`: flex-shrink path unmeasured there (frame has its own padding 56-64px, ~120px less height); the J row must be checked on these two first.

## T388 chat templates

Single operator, private DM. Look only (never content). The model fills validated knobs; server validates, repairs, renders. Copy is plain, no emoji except the existing ✕.

### Knob cuts (recommended)
- Cut `decoration` (underline|bar|corner): each base lays out headings differently, so it is the likeliest to collide with layout; little look gained over `card` + `pattern`.
- Cut `rule` colour: derive it from fg at low alpha (as the 6 bases already tint it).
- `heading_weight`: keep only regular|bold (black reads the same on most fonts).
- Keep the rest. Final set: base, bg, fg, muted, accent, accent2, card colour, palette, font, heading_font, radius, card, heading_case, heading_weight, pattern, kickers.

### States
```
IDLE -> /newtemplate [text]  -> COLLECT   (screenshots <=4, text kept as description)
COLLECT -> "Draft it" button -> DRAFTING  (model call)
DRAFTING -> ok -> REVIEW (album + buttons) | fail -> COLLECT (inputs kept)
REVIEW -> Save -> IDLE | Revise -> REVISE | Discard -> IDLE
REVISE (Pending slot waits for text; extra photos allowed) -> text -> DRAFTING
any state -> 30 min idle -> IDLE (message below)  | restart -> IDLE, silent
```
`/newtemplate` while a draft is open: "A draft is already open. Finish it or tap Discard." (buttons of the current step re-sent). Edit on a card enters COLLECT with the base template as starting point; Save overwrites.

### Copy: draft flow
- /newtemplate, no text: "Send up to 4 screenshots of the look you want and say what to copy (colours, fonts, background). Then tap Draft it." Button: `Draft it` `Cancel`.
- /newtemplate with text: same message, first line "Got your description."
- Photo(s) added (one ack per album, edited in place, not one per photo): "N screenshot(s) added (max 4). Add more, or tap Draft it." Buttons: `Draft it` `Cancel`.
- Draft it with nothing at all: "Send a screenshot or describe the look first."
- 5th photo: "That's 4 screenshots, the most I'll use. Extra ones ignored."
- Bad image (not decodable / too big): "I couldn't read that image. Send it as a photo, not a file."
- Working: "Drafting the template..." (replaced by the result; typing action while the model runs).
- Preview album caption (first image only): "Preview: <name> (5 sample slides)".
- Summary message (below album), two lines max:
  `<name> · based on <base>`
  `<font>/<heading_font> · bg #1A1033 · accent #FFB27D · <card> cards · <pattern>`
  If repaired: "I adjusted the text colour for readability." (one short line, only when contrast fixed anything).
  Buttons: `Save` `Revise` `Discard`.
- Revise tapped: "What should change? Describe it, add screenshots, or type name: newname." (waits in Pending slot; item reply displaces it with the existing displaced message.)
- Saved: "Saved <name>. It's in the rotation. /templates to manage it."
- Discard: "Draft discarded."
- Expired: "The template draft timed out. /newtemplate to start again."
- Name override invalid: "Names are 2-24 characters: a-z, 0-9, dash. Kept <name>." Collision: silent numeric suffix, shown in the summary line.
- Errors: model failed: "I couldn't draft that. Try again, or describe the look in words." (`Draft it` `Cancel` kept). Invalid output repaired: no message beyond the summary (unknown values fall back to base, summary shows the base). Unusable after repair: same as model failed. Render failed: "I drafted it but couldn't render the preview. Revise it or discard." (`Revise` `Discard`).

### /templates list
Header: "Templates (tap one to manage):". One button per row, 2 per line max, label ≤30 chars:
`aurora` · `aurora (edited)` · `sunset (mine)` · `riso (hidden)`. Order: custom, edited, built-in, hidden last. Footer button row: `New template`. Empty custom set needs no special state (built-ins always exist). Callback `tpl:<verb>:<name>`, verbs: `open prev edit hide show reset del delc back new`; names ≤24 chars keep all under 64 bytes.

Card (edits the list message in place):
```
sunset (mine)
Custom · serif/sans · accent #FFB27D · outline cards
[Preview] [Edit]
[Hide]    [Delete]
[Back]
```
Built-in: no Delete. Edited built-in adds `Reset`. Hidden shows `Unhide` instead of `Hide`. Buttons verb-first, ≤12 chars. Preview sends the 5-slide album and re-shows the card.

### Confirmations (second tap, same message edited)
- Delete: "Delete sunset for good? Posts already made keep their look." `Yes, delete` `Keep it`
- Reset: "Reset aurora to the original look? Your edits are lost." `Yes, reset` `Keep it`
- Hide (no confirm, reversible): toast "Hidden. It won't be picked." Unhide: "Back in rotation."
- Hiding the last visible template: toast "Keep at least one template visible."
- Unknown/removed name on tap: toast "That template is gone." and redraw the list.
- Stale confirm after 30 s is harmless: the second tap just acts; Keep it returns to the card.

### Readability and accessibility (server rules, testable)
- fg/bg contrast ≥4.5; muted/bg ≥4.5 (fall back to fg at 70% if lower); accent text on bg ≥3.0 for large headings, else accent is only used on shapes. Check every palette entry against fg, not just bg.
- Pattern is decorative and must stay subtle: max 8% opacity over bg, never behind text-dense cards (cards sit above the pattern). `grain` uses the same cap.
- Card outline/shadow must not be the only separator: `flat` keeps spacing and the existing divider. Nothing is encoded by colour alone.
- Font knobs only pick a family stack; sizes, line-height, and the existing minimum font floors in base.html.j2 are untouched. Heading `upper` case is allowed but long headings still wrap; no letter-spacing knob.
- Kickers: ≤24 chars, plain text, escaped; empty value falls back to base label.
- Bot UI: every button has a text label (no icon-only), toast text mirrors the result, callback taps always answered. Preview album has the summary line as the text equivalent of the look.

### Acceptance criteria
1. Album of 3 screenshots gives one ack, no model call until Draft it.
2. A 5th screenshot is refused with the copy above; first four kept.
3. Reply-to-item photo or "12:" photo during a draft still goes to item intake.
4. Model returns bad hex / unknown enum: draft still previews with repaired values; summary shows effective values.
5. fg #777 on bg #888 input: saved template has contrast ≥4.5.
6. Delete and Reset need the second tap; Keep it changes nothing; Reset only on an edited built-in; Delete only on custom.
7. All callback_data ≤64 bytes for a 24-char name.
8. Idle 30 min: next tap on a draft button shows the expired message and nothing is saved.


---

# Design — Phone Gateway multi-page app (`phone/bin/gateway.py`)  ·  T-TBD (PM to assign)

Owner: ux-designer. Scope: `phone/bin/gateway.py` ONLY (stdlib `http.server`, :8900, Tailscale/LAN, viewed on a phone).
Separate surface from the Mission-control doc above. Hard constraints: no frameworks/build/CDN, inline CSS, minimal vanilla JS,
cheap to render on a weak phone. Evidence: skeleton rendered via Playwright at 390 and 1000 px (light scheme; 0 console errors
after adding a `data:` favicon); contrast numbers computed from the real token values. Not yet built: this is a spec.

## 1. Problem (current)
One page, ad-hoc `?tab=updates`, a "Battery" and a "Code" panel wedged between metrics and services, 36px buttons, whole-page
`location.reload()` every 5s on every page (wipes a half-typed update token on /?tab=updates; the confirm view opts out, nothing
else does), `{{ }}`-escaped CSS because HEAD goes through `str.format`.

## 2. IA + navigation
| Page | Path | Job | Refresh |
|---|---|---|---|
| Dashboard | `/` | Is everything healthy right now? | 5s |
| Updates | `/updates` | What is deployed, what is incoming, apply / kill | 5s only while apply is busy |
| Settings | `/settings` | Flip operational switches | none |
| Config | `/config` | Read-only view of resolved pipeline config | none |
| (drill-down) Logs | `/logs?svc=` | Tail one service; child of Dashboard, nav keeps "Dashboard" active | 5s |

Pattern: **fixed bottom tab bar on phones** (thumb reach, 4 items = ideal for bottom nav, always visible, no hamburger),
**top bar >=720px** (same markup, CSS-only switch). Active = `aria-current="page"` + accent colour + 3px indicator (not colour
alone: indicator + icon fill-stroke + label). Each item = icon + visible text label (no icon-only). Skip-link first.
Same `<nav>` on every page including /logs. Back-compat: `/?tab=updates[&confirm=1]` -> 303 to `/updates[?confirm=1]`.
Moved actions: Battery toggle -> Settings. "Code -> Updates Open" panel -> deleted (nav replaces it). Kill switch lives in
BOTH Updates (contextual, next to Pull) and Settings (operational home): one handler `/update-kill`, one renderer
function `kill_control(next_path)` used by both; POST redirects back to a validated `next` (allow-list `/updates`,`/settings`).
Nav badge: red dot on Updates when `kill_active()` or last status is rolled-back/failed (cheap: one stat + one JSON read, both
already done per request) - optional, cut if it costs a render.

## 3. Per-page content map (reuse existing data sources; no new collectors)
### Dashboard `/`  (render_index minus Battery/Code panels)
1. Header "Dashboard", sub = host, live pill (`live . 5s`; add `.off` class when `document.hidden`).
2. `row2`: System panel (`meter()` Memory, Swap, load) + CPU die (`cpu_per_core()`, 4-col grid; keep `.ctile`/`.cfillv` CSS as is).
3. Services panel: one `.card` per `procs()` entry: dot (+ text state for non-RUNNING, not colour alone), name, label, stats
   `up/mem/cpu`, actions Open (`LINKS`) + Logs. Buttons now `min-height:44px`; on <=380px actions wrap under the stats.
4. Footer: supervisor link. Empty state: supervisor unreachable -> panel "Supervisor not reachable" + retry link (today: silent
   empty grid). Error state for `cpu_per_core()` empty already exists ("no per-core data").
```
+----------------------------+
| Dashboard        o live 5s |
| host.ts.net                |
| [System    ][CPU die     ] |
| [mem/swap  ][ 4x2 tiles  ] |
| SERVICES                   |
| o app   up 3d mem 210MB    |
|         [Open :8770][Logs] |
| ...x9                      |
|----------------------------|
| Dash  Upd  Set  Cfg  <-nav |
+----------------------------+
```
### Updates `/updates`  (render_updates, de-tabbed)
1. Status panel FIRST (what is it doing now): state word + detail + `pid` when busy (existing logic) + a 5-step stepper
   `fetching > syncing > restarting > health-checking > done` (text list with the current step `aria-current="step"`; terminal
   states success = ok, rolled-back/failed/aborted = bad with text). idle = "No update running".
2. Version panel: `at <sha> . tracking origin/<ref>`.
3. Incoming panel: commit list (`<pre>`) | "up to date" | "could not reach origin" (error state, keep).
4. Action panel (mutually exclusive, existing precedence kept): kill active -> disabled banner + Re-enable (token+CSRF) ; no
   UPDATE_TOKEN -> "updates disabled: UPDATE_TOKEN is not set" ; busy -> "update in progress" ; confirm -> token + confirm form
   (two-step, Cancel returns to `/updates`) ; else `Pull & apply` primary button -> `/updates?confirm=1`. Disable Pull when
   incoming is empty/unknown with reason text (error prevention).
5. Kill switch: `kill_control()` (arm = CSRF only; disarm = token+CSRF, asymmetry unchanged).
Refresh: render `refresh=apply_busy()` only; never when `confirm` or when an input is focused (JS guard in skeleton).

### Settings `/settings`
One panel of `.setrow`s (label + one-line consequence + control). Each mutating control is its own `<form method=post>` with a
fresh single-use `csrf` hidden field (existing `csrf_issue()`); NOTHING weaker than today.
| Setting | State shown (text pill, not colour only) | Control | Auth |
|---|---|---|---|
| Battery charge cap | `CAPPED @80%` / `FULL CHARGE` | `<button role="switch" aria-checked>` labelled "Allow 100%" / "Cap at 80%" -> POST /charge | CSRF (as today) |
| Update kill switch | `OFF` (updates allowed) / `ARMED` (disabled) | Arm (CSRF) / Re-enable (token+CSRF, inline password field in same row) | as today |
| Slide theme | current `THEME` (read-only text) | none in v1 | see section 6 |
Success feedback: POST 303s back to the page; the new state IS the confirmation (visible status), plus `role="status"` line
"Saved: charge cap -> FULL CHARGE" via `?msg=` allow-listed codes (never echo free text). 403 page: plain "forbidden" today;
improve: "Session expired - go back and retry" link (still uniform 403 body semantics; no info leak).

### Config `/config`  (read-only)
Grouped `<dl class="kv">` panels: **LLM** (LLM_PROVIDER, per-role overrides, FALLBACK_TO_LOCAL, VISION_OPTIONAL,
LOCAL_VISION_URL host only) · **Model rotation** (OPENROUTER_MODELS_CHEAP / GOOD / VISION as ordered `<ol>`, rotation order
is meaning) · **Pipeline** (TRIAGE_THRESHOLD, RESEARCH_CONCURRENCY, VERIFY, REVISE_ENABLED, FEW_SHOT_EXAMPLES, DRY_RUN) ·
**Retention** (RETENTION_ENABLED, RETENTION_DRY_RUN, AWAITING_APPROVAL_MAX_DAYS, TERMINAL_MEDIA_GRACE_DAYS,
FAILED_MEDIA_GRACE_DAYS, CLEANUP_INTERVAL_S) · **Publishing/Media** (THEME, HANDLE, R2_BUCKET, R2_PUBLIC_BASE; secrets masked).
Rules (security-binding, tester must check):
- **Allow-list, never deny-list.** The page renders only keys in a hard-coded `CONFIG_KEYS` tuple. A key not listed can
  never appear. Secret keys that ARE worth showing as set/unset (OPENROUTER_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_API_HASH,
  R2_ACCESS_KEY, R2_SECRET_KEY, IG_ACCESS_TOKEN, REDDIT_CLIENT_SECRET, UPDATE_TOKEN) render as `.masked` "&bull;&bull;&bull;&bull; set" /
  "not set" - **no prefix/suffix/length leak**. URLs (S3_ENDPOINT, OLLAMA_HOST, LOCAL_VISION_URL) render scheme+host only
  (strip userinfo/query).
- Source of truth: parse `<NEWS_BOT_REPO>/.env` with a tiny `KEY=VALUE` reader (gateway cannot import `pipeline`; stdlib-only,
  and the gateway process does not source `.env`). Missing key -> "(default)" - the gateway does NOT duplicate pipeline defaults
  (DRY). Missing/unreadable .env -> error panel "Config file not found at <path>" (path only).
- Page header banner: "Read-only. Edit `.env` on the phone, then restart." Ship no form, no POST route. GET only.
- `Cache-Control: no-store` on this page.
Empty/error: no .env, empty rotation list ("(default rotation)").

## 4. Visual direction
Keep the existing indigo-on-slate system (it is already coherent: `--bg/--surface/--surface2/--accent`, 8px grid, 14px radius);
extend, do not replace. Aesthetic = "instrument panel": dense, tabular numerals, uppercase micro-labels, status as pills, and
the CPU die as the one signature motif. No gradients/images/webfonts (system stack only). Additions to tokens: `--accent-strong`
(filled-button bg), `--accent-text`, and text-safe status colours `--ok-t/--warn-t/--bad-t` (the raw `--ok/--warn/--bad` stay for
fills/dots). `--tap:44px`, `--nav-h:60px`.
Contrast fixes found while computing (these are real bugs in today's CSS):
| Pair | Today | Fix |
|---|---|---|
| white on `#6366f1` (.open button) | 4.47 (fail) | bg `#4f46e5` = 6.29 |
| dark `--bad #ef4444` text on surface | 4.40 (fail) | `--bad-t #f87171` = 5.99 |
| light `--muted #64748b` on `--bg #f1f5f9` | 4.34 (fail) | `#566377` = 5.56 (6.09 on white) |
| light ok/warn text (`#22c55e`,`#f59e0b` on white) | ~2.3 / ~2.1 (fail) | `#15803d` 5.02 / `#b45309` 5.02 |
dark muted on surface 6.46, fg on surface 15.1, accent-text `#a5b4fc` 8.31 - pass.
Light/dark follows `prefers-color-scheme`; the existing `[data-theme=dark]` override hook is kept (no toggle UI in v1).

## 5. Shared chrome skeleton (drop-in; verified rendering)
Implementation rules for senior-dev:
1. Replace `HEAD`/`REFRESH` with this module (or inline it). CSS is a PLAIN string - the `{{ }}` escaping is gone. It is a
   constant: built once at import, zero per-request formatting cost (~7 KB per page).
2. Every route builds through `page()`. `body` is trusted pre-escaped HTML; every dynamic value still goes through `html.escape`
   (unchanged rule). `title`/`heading` are escaped inside `page()`.
3. Existing component CSS you still need and which was NOT repeated below to keep this short: `.meter/.mlabel/.track/.fill`,
   `.die/.ctile/.cfillv/.ci/.cp`, `.grid/.card/.dot/.meta/.nrow/.name/.label/.stats/.actions`, `.tabs/.tab` (logs). Copy them
   verbatim from current gateway.py (single `{`/`}`), change `.btn`-using markup: `open` -> `btn primary`, `logs` -> `btn`.
4. Routing: `GET /`, `/updates`, `/settings`, `/config`, `/logs`; `/?tab=updates` -> 303 `/updates`; unknown path -> real 404
   (today everything falls through to the dashboard). POST routes unchanged (`/update`, `/update-kill`, `/charge`); change only
   the 303 `Location` (to `/updates`, `/settings`, or validated `next`).
5. Do NOT add a JS framework/router; navigation = plain links (full loads are cheaper than SPA on this phone).

```python
"""Shared chrome for phone/bin/gateway.py (skeleton). CSS is a PLAIN string (not
str.format), so braces are single - no more {{ }} escaping. Pages are built with
page(); nothing else emits <html>."""
import html

NAV = (  # (path, label, svg path d) -- 24x24 stroke icons, no assets
    ("/", "Dashboard", "M3 12l9-8 9 8M5 10v10h5v-6h4v6h5V10"),
    ("/updates", "Updates", "M12 3v12m0 0l-4-4m4 4l4-4M4 20h16"),
    ("/settings", "Settings", "M4 7h10M18 7h2M4 17h2M10 17h10M14 4v6M6 14v6"),
    ("/config", "Config", "M7 4h10a1 1 0 011 1v14a1 1 0 01-1 1H7a1 1 0 01-1-1V5a1 1 0 011-1zM9 9h6M9 13h6"),
)

CSS = """
:root{--bg:#0f172a;--surface:#161e33;--surface2:#1e2740;--fg:#f1f5f9;--muted:#94a3b8;
 --border:rgba(255,255,255,.09);--accent:#6366f1;--accent-strong:#4f46e5;--accent-text:#a5b4fc;
 --ok:#22c55e;--warn:#f59e0b;--bad:#ef4444;--track:rgba(255,255,255,.08);
 --ok-t:#22c55e;--warn-t:#f59e0b;--bad-t:#f87171;
 --s1:8px;--s2:12px;--s3:16px;--s4:24px;--r:14px;--nav-h:60px;--tap:44px}
@media(prefers-color-scheme:light){:root:not([data-theme=dark]){--bg:#f1f5f9;--surface:#fff;
 --surface2:#f8fafc;--fg:#0f172a;--muted:#566377;--border:rgba(15,23,42,.12);
 --track:rgba(15,23,42,.08);--accent-text:#4f46e5;--ok-t:#15803d;--warn-t:#b45309;--bad-t:#b91c1c}}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:var(--bg);color:var(--fg);
 font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,system-ui,sans-serif;
 padding:max(var(--s3),env(safe-area-inset-top)) var(--s3)
  calc(var(--nav-h) + var(--s4) + env(safe-area-inset-bottom))}
.wrap{max-width:680px;margin:0 auto}
.skip{position:absolute;left:-999px;top:0;background:var(--accent-strong);color:#fff;padding:var(--s2);z-index:20}
.skip:focus{left:var(--s2);top:var(--s2)}
:focus-visible{outline:3px solid var(--accent-text);outline-offset:2px;border-radius:6px}
/* nav: fixed bottom tab bar on phones, top bar >=720px. Pure CSS, no JS. */
.nav{position:fixed;left:0;right:0;bottom:0;z-index:10;display:flex;background:var(--surface);
 border-top:1px solid var(--border);padding-bottom:env(safe-area-inset-bottom)}
.nav a{flex:1;min-height:var(--nav-h);display:flex;flex-direction:column;align-items:center;
 justify-content:center;gap:2px;color:var(--muted);text-decoration:none;font-size:11px;font-weight:600}
.nav svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.nav a[aria-current=page]{color:var(--accent-text);box-shadow:inset 0 3px 0 var(--accent)}
.nav .dotbad{position:absolute;margin:-18px -22px 0 0;width:9px;height:9px;border-radius:50%;background:var(--bad)}
@media(min-width:720px){
 body{padding-bottom:var(--s4);padding-top:calc(var(--nav-h) + var(--s3))}
 .nav{top:0;bottom:auto;border-top:0;border-bottom:1px solid var(--border);padding:0 max(var(--s3),calc(50% - 340px))}
 .nav a{flex:0 0 auto;flex-direction:row;gap:var(--s1);padding:0 var(--s3);font-size:14px;min-height:var(--nav-h)}
 .nav a[aria-current=page]{box-shadow:inset 0 -3px 0 var(--accent)}}
/* page header */
.top{display:flex;align-items:baseline;justify-content:space-between;gap:var(--s2);margin-bottom:2px}
h1{font-size:19px;margin:0;letter-spacing:-.02em;font-weight:700}
.sub{color:var(--muted);font-size:12px;margin:0 0 var(--s3)}
.live{display:inline-flex;align-items:center;gap:6px;color:var(--muted);font-size:11px}
.live i{width:7px;height:7px;border-radius:50%;background:var(--ok);display:inline-block;animation:pulse 2s infinite}
.live.off i{background:var(--muted);animation:none}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.3}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
/* surfaces (unchanged names so existing render code keeps working) */
.panel{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);padding:var(--s3);margin-bottom:var(--s2)}
.ptitle{font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);margin:0 0 var(--s2);font-weight:600}
.row2{display:flex;gap:var(--s2);margin-bottom:var(--s2);align-items:stretch}
.row2>.panel{flex:1 1 0;min-width:0;margin-bottom:0}
@media(max-width:380px){.row2{flex-direction:column}}
/* controls: all >=44px */
.btn{display:inline-flex;align-items:center;justify-content:center;gap:4px;text-decoration:none;font:inherit;
 font-weight:600;font-size:14px;padding:0 var(--s3);border-radius:10px;min-height:var(--tap);min-width:var(--tap);
 border:1px solid var(--border);background:var(--surface2);color:var(--fg);cursor:pointer;white-space:nowrap}
.btn.primary{background:var(--accent-strong);border-color:var(--accent-strong);color:#fff}
.btn.danger{background:transparent;border-color:var(--bad-t);color:var(--bad-t)}
.btn:active{filter:brightness(.9)}.btn[disabled]{opacity:.5;cursor:not-allowed}
.ok{color:var(--ok-t)}.warn{color:var(--warn-t)}.bad{color:var(--bad-t)}
/* settings row: label+state left, one control right; the switch is a real <button role=switch> */
.setrow{display:flex;align-items:center;justify-content:space-between;gap:var(--s3);padding:var(--s2) 0;
 border-top:1px solid var(--border)}.setrow:first-of-type{border-top:0}
.setrow form{margin:0}.setrow h3{margin:0;font-size:15px}.setrow p{margin:2px 0 0;color:var(--muted);font-size:12px}
.state{display:inline-block;font-size:11px;font-weight:700;letter-spacing:.04em;padding:2px 8px;border-radius:999px;
 border:1px solid currentColor}
/* key/value list for /config (dl, read-only) */
.kv{display:grid;grid-template-columns:minmax(0,40%) minmax(0,1fr);gap:6px var(--s2);margin:0}
.kv dt{color:var(--muted);font-size:12px}.kv dd{margin:0;font:12.5px ui-monospace,Menlo,monospace;word-break:break-all}
.masked{color:var(--muted);letter-spacing:.1em}
input{width:100%;min-height:var(--tap);padding:0 var(--s2);margin:var(--s1) 0;border-radius:10px;
 border:1px solid var(--border);background:var(--surface2);color:var(--fg);font:inherit}
pre{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);padding:var(--s2);overflow:auto;
 font:12px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;word-break:break-word;max-height:68vh}
"""

# Tiny, opt-in auto-refresh: only when a page asks, never while typing, paused when tab hidden.
REFRESH_JS = """<script>(function(ms){var t=setInterval(function(){
if(document.hidden)return;var a=document.activeElement;
if(a&&/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName))return;location.reload()},ms)})(5000)</script>"""


def nav(active):
    items = "".join(
        f'<a href="{p}"' + (' aria-current="page"' if p == active else "") + ">"
        f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="{d}"/></svg>{l}</a>'
        for p, l, d in NAV
    )
    return f'<nav class="nav" aria-label="Main">{items}</nav>'


def page(title, active, body, *, heading=None, sub="", refresh=False):
    """The ONLY place a full document is emitted. `body` is trusted, pre-escaped HTML."""
    h = html.escape(heading or title)
    live = '<span class="live"><i></i>live &middot; 5s</span>' if refresh else ""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
        '<meta name="color-scheme" content="dark light"><link rel="icon" href="data:,">'
        f"<title>{html.escape(title)} &middot; Phone Gateway</title><style>{CSS}</style></head><body>"
        '<a class="skip" href="#main">Skip to content</a>'
        f'{nav(active)}<main id="main" class="wrap">'
        f'<div class="top"><h1>{h}</h1>{live}</div><p class="sub">{sub}</p>{body}</main>'
        + (REFRESH_JS if refresh else "")
        + "</body></html>"
    )
```

## 6. Decisions needed (product / security) - see handoff
1. **THEME selector: recommend DEFER.** Theme is the pipeline's `THEME` env (`.env`), read by the worker at start (also
   `rotate` and custom themes in `themes.json`). A gateway toggle would have to write `.env` or a new state file the pipeline
   reads = pipeline change + a second config writer, and "which theme" is a slide-design choice the Telegram bot already owns
   (`theme_store`). v1: show current value read-only in Settings + Config. Needs architect/PM call if the user insists.
2. **Config editing: deferred** (v1 read-only, GET only, no route). Future edit = separate task: token+CSRF like /update,
   allow-listed keys with per-key validation, write `.env` atomically, require restart confirm, never edit secrets.
3. **Config source (.env parse vs import pipeline.config)**: spec'd as an allow-listed `.env` reader; confirm OK. Reviewer to
   run the security checklist: this route reads a secrets file (hard trigger), mask logic must be tested.
4. **Kill switch in two places** (Updates + Settings): spec'd as one shared renderer/handler; confirm that is wanted.
5. Settings POSTs get a `next` redirect param: allow-listed to 2 paths (no open redirect).
6. Auto-refresh scope reduced (Updates only while busy; Settings/Config never; paused when tab hidden or input focused).

## 7. Acceptance criteria (tester-checkable; Playwright at 390x760 and 1024x768, dark + light via `emulateMedia`)
Navigation
- N1 Every page (incl. /logs) renders `<nav aria-label="Main">` with exactly 4 links in order Dashboard, Updates, Settings, Config;
  the current page's link has `aria-current="page"`; /logs?svc=x marks Dashboard.
- N2 <720px nav is fixed to the viewport bottom, honours safe-area inset, and does not cover the last content (body bottom
  padding >= nav height); >=720px it is a top bar. Same DOM in both.
- N3 `/?tab=updates` -> 303 `/updates`; `/nope` -> 404; no old route breaks (`/logs`, POST routes).
- N4 First Tab stop is the "Skip to content" link; it jumps to `#main`. Whole nav reachable and operable by keyboard alone.
Accessibility (WCAG 2.2 AA)
- A1 Text contrast >=4.5:1 and UI-component/focus contrast >=3:1 in BOTH schemes, incl. every row of the section 4 table.
- A2 Every interactive element (nav link, .btn, input, switch) has a >=44x44 CSS px hit box; no two targets overlap.
- A3 `:focus-visible` ring (3px, >=3:1) on all controls; no keyboard traps; logical tab order = visual order.
- A4 State never colour-only: service dot has text state when not RUNNING; kill/charge states are text pills; active nav has
  indicator + weight/colour; status uses words (success/rolled-back/...).
- A5 Switch controls expose `role="switch"` + `aria-checked`, or are buttons whose label states the action; every input has a
  visible label or `aria-label`; token field `autocomplete="off"` `type=password`.
- A6 Feedback messages in `role="status"`; reduced-motion disables pulse/transition; 200% zoom/320px width: no horizontal scroll.
- A7 Auto-refresh does not reload while an input is focused or the tab is hidden; typing a token on /updates?confirm=1 for >5s
  loses nothing.
Pages
- D1 Dashboard shows System meters, load, N-core die, one card per `procs()` item with state/uptime/RSS/CPU and Open/Logs; no
  Battery/Code panels. Supervisor down -> explicit error panel, nav still works.
- U1 Updates shows sha + ref, incoming list or "up to date"/"could not reach origin", live status with pid only when busy; the
  apply stepper reflects status file state; Pull is two-step; token + CSRF required (wrong token -> 403, no state change).
- U2 Kill armed: Pull absent, "UPDATES DISABLED" banner, Re-enable needs token; arming needs CSRF only; POST /update while armed
  -> 403. All pre-existing kill-switch tests stay green.
- S1 Settings charge control flips `~/.charge-full`; displayed pill matches file after redirect; POST without valid CSRF -> 403,
  no flip; CSRF single-use (replay -> 403).
- S2 `next` param other than the allow-list falls back to `/settings` (no open redirect).
- C1 /config is GET-only (POST -> 404/405), has no form/input; secrets (every key in the secret list) never appear in the
  response body: seed .env with sentinel secret values and grep the HTML for them = 0 hits (also no prefix/suffix/length);
  keys outside `CONFIG_KEYS` never appear; URL userinfo stripped; missing .env -> error panel, HTTP 200, no traceback.
- C2 Rotation lists render in configured order; `vision_optional`, triage threshold, retention windows present.
Performance
- P1 Each page <= ~20 KB HTML uncompressed (dashboard with 9 cards); no external request (network panel: only same-origin);
  no JS except the <=10-line refresh snippet; `/updates` and `/config` do not call `git fetch` more than once per `FETCH_EVERY`.

## 8. Nielsen check (condensed)
Status visibility (live pill, apply stepper, state pills) · real-world language (no env-var names as page titles; "Config" shows
raw keys only because the operator edits .env by those names) · control/freedom (Cancel on confirm, Arm is one tap, kill aborts
a running apply) · consistency (one chrome, one button set, one kill renderer) · error prevention (two-step apply, Pull disabled
with reason when nothing incoming, read-only config) · recognition (persistent labelled nav) · minimalism (Battery/Code panels
removed from landing) · error recovery (403 -> retry link; origin unreachable; .env missing; supervisor down) · help (one-line
consequence under each setting).
