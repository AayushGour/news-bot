# Slide themes - how-to (verified by tester, T278, T388)

Themes live in `config/themes/*.json`. `THEME` in `.env` selects one.

## The `doodle` theme
White page, centred handwriting (Shantell Sans headlines, Patrick Hand body), one red wobbly underline under a word of the hook headline. Text only: no kicker, cards, footer or images (photos, insets, backgrounds and repo logos are never drawn).

### Pin it
Set `THEME=doodle` in `.env` (or leave `THEME` empty and let the composer pick). Verified: rendering a real awaiting_approval deck (items 512, 511, from a DB backup copy) through `pipeline.stages.render.render` with `theme="doodle"` produced all slides, no overflow/recompose.

### Random rotation
`THEME=random` and `THEME=rotate` include `doodle` among the themes (`available_themes` lists it). The pick is deterministic per item id.

### No two posts in a row share a theme
An automatic pick (`random`, `rotate` or the composer's choice) avoids the theme
of the last published post, recorded in `items.rendered_theme`. If an item
still lands on that theme by the time it publishes, it is re-rendered with
another theme first and you get one Telegram note. A pinned or named `THEME`
is never swapped. Parts of one video series keep one shared theme, even when published
back to back.

### Photo decks skip it
If a deck contains a `photo` slide, random/rotate never choose `doodle` (it would turn the photo slide into a headline about an absent image). An explicit `THEME=doodle` pin is still honoured, and then the photo slide renders as a plain headline, no image.

### Fonts and licences
Fonts are bundled in `config/fonts/doodle/` and loaded from local `file://` (no network): `ShantellSans-Variable.ttf` and `PatrickHand-Regular.ttf`, both SIL Open Font License 1.1 (`OFL-ShantellSans.txt`, `OFL-PatrickHand.txt` in the same folder). Fonts are only loaded for doodle decks. If the fonts folder is missing, the render still completes with fallback fonts (verified: 2 slides, no overflows).

## Managing templates from chat

The chat calls these looks **templates**; the config and code call them themes.
You can make, preview, edit and hide them from the bot, with no files to touch.

| Command | Does |
|---|---|
| `/newtemplate` | starts a new template. Send up to 4 screenshots and/or describe the look, then tap **Draft it** |
| `/templates` | lists every template. Tap one to preview it, edit it, hide or show it, reset it, or delete it |

### Making one
1. Send `/newtemplate`. The bot asks for screenshots and/or a description of what to copy (colours, fonts, background). Your description can go in the same message.
2. Send the screenshots as photos (a PNG/JPEG sent as a file also works). Anything the bot cannot read as an image is refused with "I couldn't read that image. Send it as a photo, not a file." A fifth screenshot is ignored.
3. Tap **Draft it**. The bot sends a preview of 5 sample slides and a short summary: name, the base it is built on, fonts, colours, card style and pattern.
4. Tap **Save** (it joins the rotation), **Revise** (say what should change, or send more screenshots, and it drafts again) or **Discard**. To pick the name, write `name: sunset` in your words (2-24 characters: a-z, 0-9, dash).

A draft expires after 30 minutes without a tap or message. Nothing is saved, and the next tap says "The template draft timed out. /newtemplate to start again." While a draft is open, `/newtemplate` says "A draft is already open. Finish it or tap Discard." and shows the buttons of the current step.

### Managing templates
Tap a template in `/templates` to open its card. It shows whether it is Built-in, Edited or Custom, its look, and these buttons:

- **Preview**: sends the 5 sample slides.
- **Edit**: describe the change (or send screenshots). It goes through the same Draft it / Save / Revise / Discard steps, and Save overwrites the template.
- **Hide** / **Unhide**: takes it out of rotation, or puts it back. The last visible template cannot be hidden.
- **Delete**: custom templates only, after a second tap to confirm. Posts already made keep their look.
- **Reset**: edited built-ins only, after a second tap. Back to the original look.

Built-in templates are never deleted.

### What the model can change
The model only fills in a fixed set of settings. It cannot write CSS or code.

- **Base**: one of the 12 built-in looks (`aurora`, `blockprint`, `carbon`, `doodle`, `ember`, `manuscript`, `newsprint`, `orchid`, `riso`, `signal`, `sketchbook`, `tidal`).
- **Colours**: background, text, muted text, accent, second accent, card colour, and up to 6 palette colours, as hex. If the text colour is too close to the background to read, the bot fixes it and says "I adjusted the text colour for readability."
- **Fonts**: `sans`, `serif`, `mono` or `hand` for the body, and separately for headings.
- **Corners**: `none`, `small`, `medium` or `large`.
- **Card style**: `flat`, `outline`, `shadow` or `filled`.
- **Heading case and weight**: `as-is`, `upper` or `lower`; `regular` or `bold`.
- **Background pattern**: `none`, `dots`, `grid`, `lines` or `grain`. Kept subtle, behind the text.
- **Section labels**: short labels (up to 24 characters) shown above the slide kinds such as hook, point and facts.

### Hidden templates
A hidden template is never picked: not by `random` or `rotate`, and not from the composer's list. A post pinned to a hidden or deleted template rotates over the visible ones instead. Hidden templates still show in `/templates`, where you can show them again.

### Where they are stored
Chat-made templates and edits to built-ins are saved in one file, `themes.json`, next to the database. Set `THEMES_STATE_PATH` in `.env` to put it somewhere else. The file is read on each use, and it is copied with each hourly database backup, with the same retention. The built-in looks are the files in `config/themes/` and are never written to it.

### Who sees your screenshots
Screenshots go to the vision model (`MODEL_VISION` / `OPENROUTER_MODEL_VISION`) to read the look. The screenshots are deleted once the draft is made, and on Save, Discard, cancel or expiry. They are never kept. A draft from words alone goes to the good model (`MODEL_GOOD`).
