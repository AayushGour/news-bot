"""Render: slide JSON -> HTML -> PNG.

This stage holds the *actual* enforcement of slide length. The composer is told
character limits and does not reliably respect them — the PoC produced a
243-character field against a stated limit of 110. So the guard here measures
real layout and sends the item back for shorter copy when text will not fit.
It costs no tokens and cannot be argued with.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import uuid
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape

from ..components import assign_step_sizes, is_polygon, loop_polygon, score_view
from ..elements import BG_IMAGE_KEY, BG_KEY, BG_TONE_KEY, BG_TONES
from ..errors import Recompose, Retryable
from ..models import Item
from ..retention import contained
from ..rich_text import prepare_for_render
from .. import theme_store

log = logging.getLogger(__name__)

RENDER_TIMEOUT_S = 180  # for up to 10 slides; a longer deck gets its share more

THEMES_DIR = theme_store.BUILTIN_DIR
# Webfonts bundled for themes that need them (doodle). Served over file:// so a
# render never needs the network.
FONTS_DIR = THEMES_DIR.parent / "fonts"
SAMPLE_DECK = THEMES_DIR.parent / "sample_deck.json"
TEMPLATE_DIR = THEMES_DIR.parents[1] / "templates"
SAMPLE_SCRATCH_PREFIX = ".tpl-"
# The hook headline underlines one word; look only at the opening words so the
# mark lands on the subject, not on something near the end.
UNDERLINE_WINDOW = 3
# Theme settings that mean "pick for me". Only these are narrowed by exclusions;
# any other value is a name, i.e. a pin, and is honoured as written.
AUTO_THEME_SETTINGS = ("random", "rotate", "")

DEFAULT_THEME = {
    "bg": "#0B0D12", "fg": "#F2F5FA", "muted": "#8A94A6",
    "accent": "#4F8CFF", "accent2": "#8B5CF6", "card": "#141824",
    "rule": "#232838", "handle": "@yourhandle",
    "font": "-apple-system, BlinkMacSystemFont, 'Helvetica Neue', Arial, sans-serif",
    "kickers": {
        "hook": "AI NEWS", "point": "THE DETAIL", "facts": "THE NUMBERS",
        "takeaway": "WHY IT MATTERS", "sources": "SOURCES", "notes": "THE DETAIL",
        "matrix": "HOW THEY STACK UP", "lists": "AT A GLANCE",
    },
    "style": "signal",
}


def available_themes(themes_dir: Path | None = None) -> list[str]:
    """Theme names, sorted, so rotation is stable across restarts.

    The default directory is store-aware (T388): built-ins plus chat-made
    templates, minus hidden ones. An explicit ``themes_dir`` is just its files.
    """
    if themes_dir is None:
        return theme_store.visible_names()
    directory = Path(themes_dir)
    if not directory.is_dir():
        return []
    return sorted(p.stem for p in directory.glob("*.json"))


def _pick_name(name: str, names: list[str], item_id: int, avoid: frozenset[str]) -> str | None:
    """The theme name a setting resolves to, among ``names`` (``None`` if none).

    ``rotate`` cycles by item id rather than at random: a given item always
    renders the same way, so a regenerate does not silently change the look
    while the operator is comparing two previews.

    ``avoid`` is a preference (the last published theme, T358) that is dropped
    if honouring it would leave nothing to pick from. A named theme is a pin.
    """
    if name in AUTO_THEME_SETTINGS:
        names = [n for n in names if n not in avoid] or names
    if not names:
        return None
    if name == "random":
        # Deterministic per item so a re-render is not a moving target, but
        # spread across the set rather than cycling in file order.
        return names[(item_id * 2654435761) % len(names)]
    if name in AUTO_THEME_SETTINGS:
        return names[item_id % len(names)]
    return name if name in names else None


def resolve_theme_path(name: str, themes_dir: Path | None = None,
                       item_id: int = 0, avoid: frozenset[str] = frozenset()) -> Path | None:
    """Map a theme setting to a file (built-in files only; see ``resolve_theme``)."""
    directory = Path(themes_dir or THEMES_DIR)
    if name not in AUTO_THEME_SETTINGS:
        candidate = directory / f"{name}.json"
        return candidate if candidate.exists() else None
    picked = _pick_name(name, available_themes(directory), item_id, avoid)
    return directory / f"{picked}.json" if picked else None


def theme_by_name(name: str) -> dict | None:
    """A theme dict for a built-in or chat-made template; ``None`` if unknown.

    A store record (custom template or edited built-in) is its base overlaid
    with its knobs; otherwise the built-in file as it is.
    """
    record = theme_store.get(name)
    if record:
        base = load_theme(theme_store.BUILTIN_DIR / f"{record['base']}.json")
        return theme_store.apply_knobs(base, record["knobs"], name)
    if not theme_store.NAME_RE.match(name):
        return None
    path = THEMES_DIR / f"{name}.json"
    return load_theme(path) if path.is_file() else None


def resolve_theme(name: str, item_id: int = 0, avoid: frozenset[str] = frozenset()) -> dict | None:
    """The theme dict a setting resolves to, hidden templates excluded.

    A pin naming a hidden or deleted template is not in ``available_themes``:
    warn once and rotate over the visible ones. ``None`` only when there are no
    templates at all (the caller then uses ``config/theme.json``).
    """
    names = available_themes()
    picked = _pick_name(name, names, item_id, avoid)
    if picked is None and names and name not in AUTO_THEME_SETTINGS:
        log.warning("theme %r is not an available theme; rotating instead", name)
        picked = _pick_name("rotate", names, item_id, avoid)
    if picked is None:
        return None
    theme = theme_by_name(picked)
    return {**theme, "name": picked} if theme else None


def load_theme(path: Path | str | None) -> dict:
    """Theme tokens, falling back to defaults so a missing file cannot block a post."""
    if not path:
        return dict(DEFAULT_THEME)
    try:
        theme = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("theme %s unreadable (%s); using defaults", path, exc)
        return dict(DEFAULT_THEME)
    merged = dict(DEFAULT_THEME)
    merged.update(theme)
    merged["kickers"] = {**DEFAULT_THEME["kickers"], **theme.get("kickers", {})}
    return merged


DERIVED_URI_KEYS = ("image_uri", "logo_uri", "bg_uri", "bg_tone")


def _valid_bg(raw, media_dir: Path | None) -> tuple[str | None, str | None]:
    """``(tone, image_uri)`` from a stored ``bg``; anything unusable is dropped.

    ``bg`` is operator-set and comes back out of storage, so it is untrusted
    here: the tone must be in ``BG_TONES`` and the image must be a real file
    inside ``media_dir`` (``retention.contained`` refuses relative paths,
    symlinks and escapes). No ``media_dir`` means no image: fail closed.
    """
    if raw is None:
        return None, None
    if not isinstance(raw, dict):
        log.warning("slide bg is not an object; dropping it")
        return None, None
    tone = raw.get(BG_TONE_KEY)
    if tone is not None and tone not in BG_TONES:
        log.warning("slide bg tone not allowed; dropping it")
        tone = None
    uri = None
    path = raw.get(BG_IMAGE_KEY)
    if path is not None:
        try:
            safe = contained(path, media_dir) if media_dir and isinstance(path, str) else None
        except ValueError:  # e.g. a NUL byte in the path
            safe = None
        if safe is not None and safe.is_file():
            uri = safe.as_uri()
        else:
            log.warning("slide bg image is outside the media dir or missing; dropping it")
    return tone, uri


def with_image_uris(slides: list[dict], media_dir: Path | None = None) -> list[dict]:
    """Turn image paths into file:// URIs Chromium will actually load.

    The page is served from a file:// URL, and a bare absolute path in src is
    not a valid URL there. A missing file drops the image rather than
    rendering a broken-image icon into a published slide. ``bg`` is validated
    into ``bg_tone`` / ``bg_uri`` (see ``_valid_bg``); the template never sees
    the raw dict.
    """
    out = []
    for slide in slides:
        entry = dict(slide)
        # Computed here only: a stored slide may not smuggle in its own URI.
        for key in DERIVED_URI_KEYS:
            entry.pop(key, None)
        logo = entry.pop("logo", None)
        if logo and Path(logo).exists():
            entry["logo_uri"] = Path(logo).resolve().as_uri()

        path = entry.pop("image", None)
        if path:
            resolved = Path(path)
            if resolved.exists():
                entry["image_uri"] = resolved.resolve().as_uri()
            else:
                log.warning("image missing, dropping from slide: %s", path)
                entry.pop("image_mode", None)

        tone, uri = _valid_bg(entry.pop(BG_KEY, None), media_dir)
        if tone:
            entry["bg_tone"] = tone
        if uri:
            entry["bg_uri"] = uri
        out.append(entry)
    return out


def doodle_underline(headline: str) -> Markup:
    """Wrap the longest of the first few words in ``<span class="ul">``.

    The doodle theme draws one red hand-drawn stroke under a single word of the
    hook, as the reference does; the longest early word is the most likely
    subject ("Bullsh*t", not "The"). Everything is escaped. Runs of spaces are
    preserved and never count as words.
    """
    tokens = re.split(r"( +)", str(headline or ""))
    word_idx = [i for i, tok in enumerate(tokens) if tok and not tok.isspace()]
    if not word_idx:
        return Markup(escape(str(headline or "")))
    window = word_idx[:UNDERLINE_WINDOW]
    pick = max(window, key=lambda i: (len(tokens[i]), -i))
    return Markup("").join(
        Markup('<span class="ul">{}</span>').format(tok) if i == pick else escape(tok)
        for i, tok in enumerate(tokens)
    )


def build_html(slides: list[dict], template_dir: Path, theme: dict, media_dir: Path | None = None) -> str:
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html", "j2"]),
    )
    env.filters["doodle_underline"] = doodle_underline
    # Jinja has no trigonometry, and the score colour is never the model's call (T429).
    env.globals.update(loop_polygon=loop_polygon, is_polygon=is_polygon, score=score_view)
    return env.get_template("base.html.j2").render(
        slides=assign_step_sizes(with_image_uris(prepare_for_render(slides), media_dir)), theme=theme,
        fonts_uri=FONTS_DIR.resolve().as_uri(),
    )


def wanted_theme(item: Item, configured: str | None) -> str:
    """The theme NAME (or rotate/random) this item renders with.

    Precedence, highest first (D256):
      1. ``item.theme_pin`` -- the operator asked for this theme on this item.
         An unknown name (theme file removed since) is ignored, not honoured.
      2. the configured ``THEME`` setting: a name, ``rotate`` or ``random``.
      3. ``item.theme`` -- the composer's pick for the story. It is only a
         suggestion: ``items.theme`` stores it and is NOT the theme that was
         rendered whenever 1 or 2 applies (T283: documented, not rewritten).

    The composer picks the same theme almost every time (6 of 8 decks came out
    identical), so an explicit setting overrides it; an empty setting defers
    to the model. Items with no pin behave exactly as before.
    """
    pin = (getattr(item, "theme_pin", None) or "").strip()
    if pin:
        if pin in available_themes():
            return pin
        log.warning("item %s: theme_pin %r is not an available theme; ignoring", item.id, pin)
    return (configured or "").strip() or item.theme or ""


def item_media_dir(item_id: int, settings) -> Path:
    """Where an item's rendered slides live."""
    return Path(settings.media_dir).resolve() / str(item_id)


def is_auto_theme(item: Item, settings) -> bool:
    """True when the theme is picked by rotate/random/empty -- not pinned or named."""
    return wanted_theme(item, getattr(settings, "theme", "")) in AUTO_THEME_SETTINGS


async def render(item: Item, settings, db=None, out_dir: Path | None = None) -> dict:
    """Render the deck. ``db`` lets an automatic pick avoid the last published theme.

    ``out_dir`` overrides where files are written (default ``media/<id>``); the
    publish-time theme guard renders into a scratch dir so a failed attempt never
    overwrites the deck on disk.
    """
    slides = item.slides or []
    if not slides:
        raise Retryable("nothing to render: item has no slides")

    wanted = wanted_theme(item, getattr(settings, "theme", ""))
    avoid = frozenset()
    if db is not None and wanted in AUTO_THEME_SETTINGS:
        last = await db.last_published_theme(exclude_id=item.id)
        avoid = frozenset({last}) if last else avoid
        # Parts of one video look alike (user 2026-12-28), even back to back.
        sibling = await db.series_theme(item)
        if sibling and (sibling[1] or sibling[0] != last) and sibling[0] in available_themes():
            wanted = sibling[0]
    # The series' id seeds the pick, so parts rendered at the same moment agree.
    seed = item.series["parent"] if item.series else item.id
    chosen = resolve_theme(wanted, item_id=seed, avoid=avoid)
    theme = chosen or load_theme(getattr(settings, "theme_path", None))
    # One handle, set once, wins over whatever each theme file carries.
    if getattr(settings, "handle", ""):
        theme["handle"] = settings.handle
    if item.intent == "video":  # it teaches a subject; "AI NEWS" would be wrong
        theme["kickers"] = {**theme["kickers"], "hook": "EXPLAINED"}
    log.info("item %s rendering with theme %r", item.id, theme.get("name", "default"))
    html = build_html(slides, Path(settings.template_dir), theme, Path(settings.media_dir))

    # as_uri() below requires an absolute path; a relative media_dir would
    # otherwise fail inside the subprocess with an opaque ValueError.
    out_dir = Path(out_dir).resolve() if out_dir else item_media_dir(item.id, settings)
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "slides.html"
    html_path.write_text(html, encoding="utf-8")

    result = await _run_worker(html_path, out_dir, len(slides), prefix=f"item{item.id}")

    overflows = result.get("overflows") or []
    if overflows:
        first = overflows[0]
        slide = slides[first]
        raise Recompose(
            first,
            f"the {slide.get('type', 'slide')} content is too long for the layout "
            f"even after shrinking",
        )

    paths = result.get("paths") or []
    if len(paths) != len(slides):
        raise Retryable(f"expected {len(slides)} images, renderer produced {len(paths)}")
    return {"rendered_paths": paths, "rendered_theme": chosen["name"] if chosen else None}


async def render_sample(theme: dict, out_dir: Path) -> list[Path]:
    """Render the fixed sample deck in ``theme`` into ``out_dir`` (made if absent).

    Used to preview a template. Overflow is ignored: the copy is fixed and short.
    The caller owns ``out_dir`` and deletes it (``sample_scratch_dir`` names one).
    """
    slides = json.loads(SAMPLE_DECK.read_text(encoding="utf-8"))
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "slides.html"
    html_path.write_text(build_html(slides, TEMPLATE_DIR, theme), encoding="utf-8")
    result = await _run_worker(html_path, out_dir, len(slides), prefix="sample")
    return [Path(p) for p in result.get("paths") or []]


def sample_scratch_dir(media_dir: Path) -> Path:
    """A fresh, unique scratch path under ``media_dir`` (not created)."""
    return Path(media_dir) / f"{SAMPLE_SCRATCH_PREFIX}{uuid.uuid4().hex}"


async def _run_worker(html_path: Path, out_dir: Path, count: int, prefix: str) -> dict:
    """Drive the renderer in a separate process and parse its JSON result."""
    # The child does not inherit an editable install or pytest's pythonpath, so
    # point it at the source root explicitly.
    src_root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(src_root), env["PYTHONPATH"]] if env.get("PYTHONPATH") else [str(src_root)]
    )

    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pipeline.render_worker",
        str(html_path), str(out_dir), str(count), prefix,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    timeout = RENDER_TIMEOUT_S * max(1, count / 10)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise Retryable(f"renderer timed out after {timeout:.0f}s")

    if process.returncode != 0:
        # The worker reports structured failures on stdout; stderr alone is
        # often empty, which makes the error message useless.
        out = (stdout or b"").decode(errors="replace")[-400:]
        err = (stderr or b"").decode(errors="replace")[-400:]
        raise Retryable(
            f"renderer exited {process.returncode}: {out or err or '(no output)'}"
        )

    try:
        result = json.loads((stdout or b"").decode())
    except json.JSONDecodeError:
        raise Retryable(f"renderer produced no parseable result: {stdout[:200]!r}")

    if "error" in result:
        raise Retryable(f"renderer failed: {result['error']}")
    return result
