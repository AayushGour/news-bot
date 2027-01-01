# Component slides (T429)

Twelve slide types drawn from structured fields, plus `flow` with `repeat`. The renderer draws
them (T429) and the composer may choose them (T430, see "The composer's contract" below). They are
in `deck_shape.SLIDE_TYPES` but, on purpose, not in `elements.PRESETS`.

The shapes and caps live in one table, `pipeline.elements.COMPONENT_LIMITS`. An optional
field (`?`) that is absent draws nothing: no default, no placeholder. `headline` is on every
slide (<= `HEADLINE_MAX` = 45; `step` caps it at 28).

| type | fields (caps in characters; `?` optional) | kicker |
|---|---|---|
| `step` | `step_no`, `step_of` (2-8), `headline` 28, `instruction` 80, `path?` 1-3 chips of 14, `tip?` 50, `prev?` 40, `next?` 40, `cmd?` 60 | STEP BY STEP |
| `timeline` | `events` 3-5 of `{when 30, what 70}` | TIMELINE |
| `readout` | `tag?` 24; `reading {label 28, value? number, max? number, unit? 8, better? higher\|lower, word? 14, by? 24}`; `rows` 1-4 of `{k 16, v 40}`; `note? {label 20, text 90}` | THE SCORE |
| `mythbust` | `pairs` 2-3 of `{myth 50, fact 70}` | MYTH VS FACT |
| `changes` | `changes` 2-4 of `{item 28, before 40, after 40}` | WHAT CHANGED |
| `howto` | `needs?` 1-3 of 16; `steps` 3-5 of `{do 40, cmd? 48}`; `done?` 60 | HOW TO |
| `ifthen` | `rules` 2-4 of `{if 55, then 45}` | ARE YOU AFFECTED? |
| `stairs` | `stages` 3-5 of `{name 20, detail 36}` | HOW IT ESCALATES |
| `cycle` | `nodes` 3-8 of `{name, detail?}`, `center?` 8 (see below) | THE LOOP |
| `picks` | `picks` 3-5 of `{name 22, what 40, tag? 14}` | THE PICKS |
| `qa` | `pairs` 2-3 of `{q 60, a 110}` | YOU ASKED |
| `roadmap` | `lanes` 2-3 of `{key now\|next\|later, label 12, items 1-2 of 40}` | WHAT'S NEXT |

Kickers are in every `config/themes/*.json` (`""` in doodle, which draws none).

## step

Progress is always a straight line of circles at the top (`step_of` is clamped to 2-8, so an
absurd value cannot make the renderer draw that many). Four fixed slots (progress, done row,
NOW card, next row) have the same position and size on every slide of a sequence; a missing
`prev` / `next` leaves an empty slot. One text size serves the whole sequence, set by its
fullest step (headline + instruction + path + cmd + tip characters: <= 70 big, <= 140 mid,
else base; a sequence is the steps sharing one `step_of`; `components.assign_step_sizes`,
called by `build_html`). The text sits in the middle of the card and the tip at its foot.
Null or non-text optional fields count as absent.

## readout: the colour is the code's

`pipeline.components.score_tone(reading)`, in order: (1) a fixed word decides whatever `better`
says: Critical/Severe/Poor/Bad red, Fair/Average yellow, Excellent/Good green; (2) High/Medium/
Moderate/Low/Minor/Minimal are read with a known `better` ("None" only when lower is better,
otherwise it is no word); (3) any other word decides nothing and never overrides a number;
(4) the number needs a known `better` and a value; unit `%` always means out of 100 (any other
`max` is ignored); otherwise a `max` is needed; no maximum or a value outside 0..max is neutral;
(5) goodness = value/max (1 - value/max if lower is better): >= 0.75 green, >= 0.50 yellow,
else red. The panel always also shows a word chip (Good/Fair/Bad), an icon of a different shape
per verdict, and the source's own word as "Rated <word>" (with "Higher/Lower is better" only when a number or a level word decided, not a fixed word). With no verdict the chip says "No
verdict" if a word or value is shown, "Not rated" and "No rating given" if neither is. Ink on the
three fills is `#0B0D12` (contrast >= 4.5:1, tested). Any `tone` key on the slide is ignored.
The `score` template global is `score_view`. Odd values (null, wrong type, a 400-digit
integer) come out absent.

## cycle

3-4 nodes: boxes on a 2-column grid, step 1 top left, clockwise, arrows between, a dashed
"Back to 1" closing the loop; a box clips its text, so an over-full box trips the overflow
guard. 5-8 nodes: a regular polygon from `pipeline.components.loop_polygon(n)` (step 1 at the
top, clockwise, an arrow on every edge, the last edge dotted back to 1), names beside the
corners and a numbered key below. The names are HTML boxes laid over the SVG, each as wide as
the room it has: Chromium leaves SVG text out of `scrollWidth`, so SVG text could be cut at
the slide edge unseen; a clipped box is seen. Caps by count: 3-4 name 20 / detail 50; 5-6 name
12 / detail 36; 7-8 name 12 / detail 24 (`elements.cycle_caps`); `center` 8.

9 or more is not a cycle: use `{"type": "flow", "repeat": true}` (`elements.FLOW_REPEAT_LIMITS`:
9-12 steps, label up to 26). It draws LABELS ONLY, compact, plus "Then repeat from step 1";
a `detail` is not drawn (unreadable at that size), so whatever builds such a flow must split
the loop or move the details, not lose them silently. 12 labels fit in every theme, unshrunk and shrunk.

## Example

```python
from pathlib import Path
from pipeline.stages.render import build_html, load_theme, THEMES_DIR
slide = {"type": "readout", "headline": "Ember-2 on the sorting test",
         "reading": {"label": "Accuracy", "value": 41, "unit": "%", "better": "higher"},
         "rows": [{"k": "Tested on", "v": "2,000 sample items"}]}   # -> red, "Bad"
html = build_html([slide], Path("templates"), load_theme(THEMES_DIR / "signal.json"))
```

## Rendering notes

- Text from the model is escaped everywhere, including inside the cycle's SVG; no `|safe`.
- Checks, crosses, arrows and chevrons are inline SVG (`templates/icons.html.j2`), not font
  glyphs, so a host without the Mac's fonts shows no empty boxes. Text uses the theme's
  font stack and falls back to the host's sans-serif, so widths there can differ from the
  Mac's: the fit test below tells you whether text still fits on the host that runs it.
- Blockprint and aurora draw the slide inside a frame, so component content is scaled to
  88% there (CSS `zoom`, supported by Chromium; sketchbook 94%).
- `tests/golden/test_component_golden.py` renders every component at its fewest/most items and
  caps (loop names use wide words: Recommended, Improvements, Acknowledged, Communicate) and
  pixel-pins about 15 slides per theme.
- The golden test (`-m golden`) goes through the real `render()` in every theme, so an overflow
  after the shrink step raises `Recompose`; signal, blockprint and sketchbook are pixel-compared.

## The composer's contract (T430)

The model writes these slides; the code decides what ships. Everything reads the one table,
`elements.COMPONENT_LIMITS` (the prompt, the JSON schema, the validation, the trim).

**Prompt.** `compose.SYSTEM` carries one line per type: when to use it, then its fields and caps,
generated from the table (`compose._component_prompt`; the "when" words are `COMPONENT_WHEN`).
It says a plain slide is right when the source lacks the shape. About +1.7k characters.

**Validation** (`component_clean.clean_component`, called by `compose.normalise_slides`). It cleans
LOOSELY (every usable fact kept; `loose=True`); `draws(slide)` says whether the strict clean of the
result is the same slide.

- only declared fields survive; null, blank and unusable optional fields are dropped; a model's
  `tone` is ignored (the colour is `components.score_tone`'s).
- every text is a trimmed string. Up to `elements.TEXT_SLACK` (1.3) times its cap it is kept whole
  (the renderer shrinks and has an overflow guard); `TEXT_SLACK_BY_TYPE` lowers it where a type cannot
  take that (`cycle` 1.0, `howto` 1.1, `timeline` 1.2; measured by the golden fit test in every
  theme, which draws every type at its slack). Past it (`component_clean.overlong`) the deck goes
  back to the model once ("shorten"); only then is it cut at a word with "…". A `cmd` over its cap is
  dropped, never cut.
- a list is a list of objects. An old row style is read when nothing needs guessing: an array of plain
  texts in the declared field order (length between the required and total fields) and a single-key
  wrapper (`{"rule": {...}}`).
- `step_no` / `step_of` are whole numbers, `step_of` 2-8, `step_no <= step_of`. A step may carry two of
  `path`, `cmd`, `tip`, not three. Compose NEVER renumbers a procedure: a sequence with a step missing,
  or one the closing slides would push out, is a problem for the one rebuild, then ONE overview
  ("The steps, in short", "(partial)" when a step is missing). Only an operator removal or move
  renumbers (`repair_step_sequences`).
- `reading.value` / `max` accept `41`, `"41"`, `"41%"`; `better` comes from the measure's NAME
  (`components.measure_direction`: the last word a known measure, every other word a neutral noun
  from a short allow-list), whatever the model says.
- loops: 3-8 steps are a `cycle`, 9-12 a `flow` with `repeat`, more become consecutive plain `flow`s.
- over its maximum, a list is split over consecutive slides; if the split would not fit the deck, the
  deck goes back once.

**ONE order for every component** (`compose.settle_components`, used by compose, rebuild and edits):
clean loosely, ask the source (`integrity.back_components`), strip, and ONLY THEN, if the survivors
cannot be drawn as the type, `component_clean.plain_slide` from them. Nothing unchecked reaches a
plain slide. A procedure that lost a step is "(partial)".

**Facts** (`integrity.COMPONENT_CHECKS`; one table row per field, one function per kind of check):

- figures, dates (read to one form: ISO, d/m/y either way, "5th of March", "March '26"), pick names,
  score words and `by`, the readout's value+unit, `max`, `word` and direction (judged together, in the
  sentence of the value).
- a command is backed only if it EQUALS a whole inline code span, a whole line of a fenced block or a
  whole source line (joined by `&& ; |` only as the whole text; never ending in `\`). No prose
  matching.
- a myth only if the source itself says myth/misconception/debunked/"contrary to popular belief"
  in that sentence, in a heading above, or in a next sentence starting That/This/It.
- support (`SUPPORT_OVERLAP` 0.5 of the content words, word endings ignored): procedure actions
  (`step.instruction`, `howto.steps.do`, `ifthen.then`), and the claims easy to pad: `howto.done`,
  `changes.after`, `stairs.detail`, `cycle.detail`, `picks.what`, `qa.a`, `roadmap` items. A changes
  `before` needs the same, and one that only says "not there" ("Not supported", "No X", "N/A") needs
  the source to say it of that item in its sentence. Removing an invented action is not a "lost step".
- support is judged on content words: a claim of up to 2 needs all of them, 3 may lack one, from 4 on
  half may be missing (`integrity._supported`); "two-factor"/"2FA" is the one synonym table
  (`_ONE_THING`); a verb the source only denies ("do not restart") does not back "Restart".
- more support rows: `mythbust.fact`, `ifthen.if`, `cycle` node names, `timeline.what`, readout rows.
- a command hidden in an action's words (a backtick, flag, pipe, path or tool word) must be in the
  source as written from that token on, not as the front of a longer command
  (`_prose_command_fault`); a step whose own `cmd` is backed is supported.
- `changes`: the item's own words do not count; the rest must be said in a sentence naming the item
  (or the next one starting It/This/They) (`_paired_fault`).
- a percentage is coloured only when its source sentence states a LEVEL ("is/was/at/reached/scored/
  hit/has 41%", "fell TO 4%", "Accuracy: 41%"); "an 80% drop", "saves 60%", "12% faster" carry no
  verdict (`better` is dropped). Lane labels are date-checked and fall back to Now/Next/Later. A
  readout left with no value and no word is plain; a row that kept only its heading is not shown.
- a command in an action (`do`, `instruction`, `then`, `tip`, `done`, note text): a backtick, flag,
  pipe, path, or a known tool name with an argument after it (ordinary words like "make" only at the
  start or after run/type/enter) makes the text a command, and everything from there must be in the
  source as a whole code span or a run that ends where its command ends (not followed by another
  argument).
- `changes`/faults are decided once per item (all its unbacked facts together); a loop or procedure
  (`howto`, `cycle`, `stairs`, a drawn `flow` loop) that loses a part is "(partial)" plain text, never
  a shorter whole, and a stripped list re-counts its headline ("4 tools" over 3).
- a claim that turns a source sentence round ("not affected" for "affected") is unbacked
  (`ifthen.then`, `qa.a`).
- a howto that lost ANY step or command (also an unbacked `cmd`) is "(partial)".
- droppable (removed, logged): `cmd path needs max unit better word by`. Any other unbacked fact goes
  back to the model once and is then removed a whole list item at a time (for `changes`, when that
  would leave the list under its minimum only the unbacked side goes, and the slide is plain text
  from what is left).

**Not in a list post.** `compose.list_items` ignores components, and a list deck drops any the
model adds: one card per item stays the rule.

**Revision.** `text_edit` locks `step_no` / `step_of` (an edit cannot renumber), never adds a lone
`step`, and traces a component's facts like a first compose. Structural ops (remove, reorder)
renumber the sequences. `slide_trim.trim_slide` drops the last list item to its floor
(`MIN_ITEMS`, derived from the table), then cuts the longest nested text; a repeating flow keeps
9 steps; `cmd`, `path` and `key` are never cut.

**Direction of a score (T430).** `components.measure_direction` reads which way is better from the
measure's NAME (whole words: accuracy, recall, uptime... higher; loss, error, latency, cost, CVSS,
risk... lower; the last matching word, the head noun, wins). A matching name overrides the model's
`better`; no match uses `better` only when the source states it, else the reading is neutral.

**No room.** A component list the deck cannot hold (no room to split it, or a readout's rows over 4)
is a problem for the one rebuild. If it still does not fit it becomes an existing plain slide with
every item (`point` up to 4, `lists` up to 10), a howto an "(overview)" point without commands, and a
step sequence the closing slides would cut one "The steps, in short" point. Beyond 10 items, or a
non-step component pushed out by the closing slides, it is capped or cut and logged.
