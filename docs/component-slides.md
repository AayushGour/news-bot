# Component slides (T429)

Twelve slide types drawn from structured fields, plus `flow` with `repeat`. They are
**renderable now but not yet choosable by the composer** (not in `elements.PRESETS`, not in
`deck_shape.SLIDE_TYPES`): wiring them into compose, integrity, trim and the prompt is T430.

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
