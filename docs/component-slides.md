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
| `cycle` | `nodes` 3-8 of `{name, detail?}`, `center?` 12 (see below) | THE LOOP |
| `picks` | `picks` 3-5 of `{name 22, what 40, tag? 14}` | THE PICKS |
| `qa` | `pairs` 2-3 of `{q 60, a 110}` | YOU ASKED |
| `roadmap` | `lanes` 2-3 of `{key now\|next\|later, label, items 1-2 of 40}` | WHAT'S NEXT |

Kickers are in every `config/themes/*.json` (`""` in doodle, which draws none).

## step

Progress is always a straight line of circles at the top. Four fixed slots (progress, done
row, NOW card, next row) have the same position and size on every slide of a sequence;
a missing `prev` / `next` leaves an empty slot. The card's text size follows how much text
it holds (headline + instruction + path + cmd + tip characters: <= 70 big, <= 140 mid,
else base), so a short step is larger type in the same card.

## readout: the colour is the code's

`pipeline.components.score_tone(reading)`, in order: (1) `better` missing/unknown: neutral;
(2) a known `word` (Critical/Severe/High = high; Medium/Moderate = middle; Low/Minor/None/
Minimal = low) decides, read with `better`; (3) no value: neutral ("No rating given");
(4) unit `%` implies max 100 when no `max` is given; no maximum, or a value outside 0..max:
neutral; (5) goodness = value/max (1 - value/max if lower is better): >= 0.75 good (green),
>= 0.50 fair (yellow), else bad (red). The panel always also shows a word chip
(Good/Fair/Bad/Not rated) and an icon of a different shape per verdict, and the source's
own word as "Rated <word>". Ink on the three fills is `#0B0D12` (contrast >= 4.5:1, tested).
Any `tone` key on the slide is ignored. The `score` template global is `score_view`.

## cycle

3-4 nodes: boxes on a 2-column grid, step 1 top left, clockwise, arrows between, a dashed
"Back to 1" closing the loop. 5-8 nodes: a regular polygon from
`pipeline.components.loop_polygon(n)` (step 1 at the top, clockwise, an arrow on every
edge, the last edge dotted back to 1), names beside the corners and a numbered key below.
Caps by count: 3-4 name 22 / detail 60; 5-6 name 12 / detail 36; 7-8 name 12 / detail 24
(`elements.cycle_caps`). 9 or more is not a cycle: use `{"type": "flow", "repeat": true}`,
which adds "Then repeat from step 1" and draws the steps compact. Fits without shrinking:
9 steps with details up to 36 characters; 12 label-only steps.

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
- `tests/golden/test_component_golden.py` (`-m golden`) renders every component at its
  fewest/most items and caps in every theme through the real `render()` (an overflow after
  the shrink step raises `Recompose`) and pixel-compares signal, blockprint and sketchbook.
