"""Chat-managed slide templates (T388a): the record file, knob schema and repair.

The operator says "template"; in code it is a theme. Records live in one small
JSON file (``config.themes_state_path``), re-read on every call so the bot and
the worker always agree and sync callers need no cache. ``config/themes`` is
never written. Model/operator text reaches CSS only as a validated hex or as a
server-side constant picked by enum: ``validate_knobs`` repairs and never
raises, and it runs again on load so a hand-edited file cannot inject CSS.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
from datetime import UTC, datetime

from .config import ROOT, themes_state_path

log = logging.getLogger("pipeline.theme_store")

BUILTIN_DIR = ROOT / "config" / "themes"
STATE_VERSION = 1
NAME_MAX = 24
NAME_RE = re.compile(rf"^[a-z][a-z0-9-]{{1,{NAME_MAX - 1}}}\Z")
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}\Z")
RESERVED_NAMES = frozenset({"random", "rotate", "default"})
MIN_CONTRAST = 4.5
DARK_TEXT, LIGHT_TEXT = "#111111", "#F5F5F5"
MUTED_FG_WEIGHT = 0.7
RULE_FG_WEIGHT = 0.22
PALETTE_MAX = 6
KICKER_MAX = 24
DESCRIPTION_MAX = 200
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

COLOR_KNOBS = ("bg", "fg", "muted", "accent", "accent2", "card")
KICKER_KEYS = ("hook", "point", "facts", "kpi", "chart", "code", "flow", "compare",
               "matrix", "lists", "quote", "photo", "takeaway", "sources")
#: Fonts actually installed in the render image (no network). ``hand`` needs the
#: bundled doodle @font-face, so the template keys off the knob value.
FONT_STACKS = {
    "sans": "-apple-system, BlinkMacSystemFont, 'Helvetica Neue', Inter, Arial, sans-serif",
    "serif": "Georgia, 'Iowan Old Style', Gelasio, 'Times New Roman', serif",
    "mono": "ui-monospace, 'SF Mono', Menlo, 'JetBrains Mono', Consolas, monospace",
    "hand": "'Doodle Hand', 'Patrick Hand', cursive",
}
#: knob -> allowed enum values. The CSS class is ``k-<knob>-<value>`` (``font`` has none).
ENUM_KNOBS = {
    "font": tuple(FONT_STACKS),
    "heading_font": tuple(FONT_STACKS),
    "radius": ("none", "small", "medium", "large"),
    "card_style": ("flat", "outline", "shadow", "filled"),
    "heading_case": ("as-is", "upper", "lower"),
    "heading_weight": ("regular", "bold"),
    "pattern": ("none", "dots", "grid", "lines", "grain"),
}
#: Knob name -> CSS class prefix. The enum value is appended only from ENUM_KNOBS.
CLASS_PREFIX = {
    "radius": "k-radius-", "card_style": "k-card-", "heading_case": "k-case-",
    "heading_weight": "k-weight-", "pattern": "k-pattern-",
}
#: The design calls the card look ``card``; it collides with the ``card`` colour,
#: so the stored key is ``card_style`` and ``card`` stays the colour.
ALL_KNOBS = (*COLOR_KNOBS, "palette", *ENUM_KNOBS, "kickers")

_lock = asyncio.Lock()


class ThemeStoreError(ValueError):
    """A refused operation; the message is operator-safe."""


# ---- colour helpers (the one WCAG copy) ---------------------------------

def _rgb(color: str) -> tuple[int, int, int] | None:
    if not isinstance(color, str) or not HEX_RE.match(color):
        return None
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _luminance(rgb: tuple[int, int, int]) -> float:
    def lin(c: int) -> float:
        v = c / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float | None:
    """WCAG contrast ratio of two ``#RRGGBB`` colours; None if either is not hex."""
    ra, rb = _rgb(a), _rgb(b)
    if ra is None or rb is None:
        return None
    hi, lo = sorted((_luminance(ra), _luminance(rb)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def mix(fg: str, bg: str, weight: float) -> str:
    """``fg`` at ``weight`` over ``bg`` as hex. Both must be hex."""
    f, b = _rgb(fg), _rgb(bg)
    return "#{:02X}{:02X}{:02X}".format(
        *(round(x * weight + y * (1 - weight)) for x, y in zip(f, b, strict=True)))


def _low(a: str, b: str) -> bool:
    ratio = contrast(a, b)
    return ratio is not None and ratio < MIN_CONTRAST


# ---- knob validation -----------------------------------------------------

def validate_knobs(raw, base_theme: dict) -> tuple[dict, list[str]]:
    """``(knobs, notes)`` from untrusted input. Bad fields are dropped (the base's
    value applies) with a note; unreadable contrast is repaired. Never raises."""
    knobs: dict = {}
    notes: list[str] = []
    if not isinstance(raw, dict):
        return knobs, ["knobs were not an object"] if raw not in (None, {}) else []
    for key in COLOR_KNOBS:
        if key in raw:
            if isinstance(raw[key], str) and HEX_RE.match(raw[key]):
                knobs[key] = raw[key].upper()
            else:
                notes.append(f"ignored invalid colour {key}")
    if "palette" in raw:
        pal = raw["palette"]
        if isinstance(pal, list):
            good = [c.upper() for c in pal if isinstance(c, str) and HEX_RE.match(c)]
            if len(good) != len(pal) or len(good) > PALETTE_MAX:
                notes.append("trimmed the palette")
            knobs["palette"] = good[:PALETTE_MAX]
        else:
            notes.append("ignored invalid palette")
    for key, allowed in ENUM_KNOBS.items():
        if key in raw:
            if isinstance(raw[key], str) and raw[key] in allowed:
                knobs[key] = raw[key]
            else:
                notes.append(f"ignored invalid {key}")
    if "kickers" in raw:
        kick = raw["kickers"]
        if isinstance(kick, dict):
            good = {k: v.strip() for k, v in kick.items()
                    if k in KICKER_KEYS and isinstance(v, str)
                    and 1 <= len(v.strip()) <= KICKER_MAX and v.isprintable()}
            if len(good) != len(kick):
                notes.append("ignored invalid kickers")
            if good:
                knobs["kickers"] = good
        else:
            notes.append("ignored invalid kickers")
    _repair_contrast(knobs, base_theme, notes)
    return knobs, notes


def _repair_contrast(knobs: dict, base: dict, notes: list[str]) -> None:
    def eff(key: str):
        return knobs.get(key, base.get(key))
    bg, fg = eff("bg"), eff("fg")
    repaired = False
    if _low(fg, bg):
        fg = max((DARK_TEXT, LIGHT_TEXT), key=lambda c: contrast(c, bg))
        if _low(fg, bg):  # mid-tone bg: pure black/white always clears the floor
            fg = max(("#000000", "#FFFFFF"), key=lambda c: contrast(c, bg))
        knobs["fg"] = fg
        repaired = True
    if _low(eff("muted"), bg):
        soft = mix(fg, bg, MUTED_FG_WEIGHT)
        knobs["muted"] = fg if _low(soft, bg) else soft
        repaired = True
    if "palette" in knobs:
        kept = [c for c in knobs["palette"] if not _low(c, fg)]
        if len(kept) != len(knobs["palette"]):
            knobs["palette"], repaired = kept, True
    if repaired:
        notes.append("adjusted for readability")


def apply_knobs(base_theme: dict, knobs: dict, name: str | None = None) -> dict:
    """A theme dict: ``base_theme`` overlaid with (re-validated) ``knobs``.

    ``knob_classes`` is built only from the enum maps; it is empty for no knobs,
    so an unedited built-in renders exactly as before."""
    knobs, _ = validate_knobs(knobs, base_theme)
    theme = copy.deepcopy(base_theme)
    if name:
        theme["name"] = name
    for key in (*COLOR_KNOBS, "palette"):
        if key in knobs:
            theme[key] = knobs[key]
    if "bg" in knobs or "fg" in knobs:
        theme["rule"] = mix(theme["fg"], theme["bg"], RULE_FG_WEIGHT)
    theme["font_key"] = knobs.get("font", "")
    theme["head_font_key"] = knobs.get("heading_font", "")
    if "font" in knobs:
        theme["font"] = FONT_STACKS[knobs["font"]]
    if "heading_font" in knobs:
        theme["head_font"] = FONT_STACKS[knobs["heading_font"]]
    if "kickers" in knobs:
        theme["kickers"] = {**theme.get("kickers", {}), **knobs["kickers"]}
    theme["knob_classes"] = " ".join(
        f"{CLASS_PREFIX[k]}{knobs[k]}" for k in CLASS_PREFIX if k in knobs)
    return theme


# ---- records -------------------------------------------------------------

def builtin_names() -> list[str]:
    return sorted(p.stem for p in BUILTIN_DIR.glob("*.json")) if BUILTIN_DIR.is_dir() else []


def builtin_theme(base: str) -> dict:
    try:
        return json.loads((BUILTIN_DIR / f"{base}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def check_name(name, *, custom: bool = True) -> str:
    """The slug rule. ``custom`` also refuses reserved and built-in names."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ThemeStoreError("Template names are 2-24 chars: a-z, 0-9, dash, starting with a letter.")
    if custom and (name in RESERVED_NAMES or name in builtin_names()):
        raise ThemeStoreError("That name is taken.")
    return name


def _clean_record(name, rec, builtins: list[str]) -> dict | None:
    """A validated record, or None if it is not trustworthy (load-time guard)."""
    if not isinstance(name, str) or not NAME_RE.match(name) or name in RESERVED_NAMES:
        return None
    if not isinstance(rec, dict) or rec.get("base") not in builtins:
        return None
    if name in builtins and rec["base"] != name:
        return None
    knobs, _ = validate_knobs(rec.get("knobs"), builtin_theme(rec["base"]))
    desc = rec.get("description")
    upd = rec.get("updated_at")
    return {"base": rec["base"], "knobs": knobs, "hidden": rec.get("hidden") is True,
            "description": desc[:DESCRIPTION_MAX] if isinstance(desc, str) else "",
            "updated_at": upd if isinstance(upd, str) else ""}


def list_records() -> dict[str, dict]:
    """name -> record. A missing, corrupt or hostile file reads as empty."""
    try:
        data = json.loads(themes_state_path().read_text(encoding="utf-8"))
        themes = data["themes"]
        if not isinstance(themes, dict):
            raise TypeError
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("themes file unreadable (%s); using built-ins only", type(exc).__name__)
        return {}
    builtins = builtin_names()
    cleaned = ((n, _clean_record(n, r, builtins)) for n, r in themes.items())
    return {n: r for n, r in cleaned if r is not None}


def get(name: str) -> dict | None:
    return list_records().get(name)


def hidden_names() -> frozenset[str]:
    return frozenset(n for n, r in list_records().items() if r["hidden"])


def custom_names() -> list[str]:
    """Custom (non-built-in) record names, sorted, hidden ones included."""
    builtins = builtin_names()
    return sorted(n for n in list_records() if n not in builtins)


def visible_names() -> list[str]:
    """Built-ins plus customs, minus hidden: what rotation and pickers see."""
    hidden = hidden_names()
    return sorted(n for n in {*builtin_names(), *list_records()} if n not in hidden)


def _write(records: dict[str, dict]) -> None:
    path = themes_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"version": STATE_VERSION, "themes": records}, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)


def _now() -> str:
    return datetime.now(UTC).strftime(TS_FORMAT)


def _commit(records: dict[str, dict], name: str, rec: dict) -> None:
    """Store ``rec``; an empty, visible override is no record at all."""
    if rec["base"] == name and not rec["knobs"] and not rec["hidden"]:
        records.pop(name, None)
    else:
        records[name] = rec
    _write(records)


async def save(name: str, base: str, knobs: dict, description: str = "") -> tuple[dict, list[str]]:
    """Create/replace a custom template, or edit a built-in (``name == base``).
    Returns ``(record, notes)``; keeps an existing hidden flag."""
    builtins = builtin_names()
    check_name(name, custom=name not in builtins)
    if base not in builtins or (name in builtins and base != name):
        raise ThemeStoreError("Unknown base template.")
    clean, notes = validate_knobs(knobs, builtin_theme(base))
    async with _lock:
        records = list_records()
        rec = {"base": base, "knobs": clean, "hidden": records.get(name, {}).get("hidden", False),
               "description": (description or "")[:DESCRIPTION_MAX], "updated_at": _now()}
        _commit(records, name, rec)
    return rec, notes


async def hide(name: str) -> None:
    builtins = builtin_names()
    async with _lock:
        records = list_records()
        if name not in builtins and name not in records:
            raise ThemeStoreError("No such template.")
        if name not in visible_names():
            return
        if len(visible_names()) <= 1:
            raise ThemeStoreError("Keep at least one template visible.")
        rec = records.get(name) or {"base": name, "knobs": {}, "description": "", "updated_at": ""}
        _commit(records, name, {**rec, "hidden": True, "updated_at": _now()})


async def show(name: str) -> None:
    async with _lock:
        records = list_records()
        if name not in records:
            return
        _commit(records, name, {**records[name], "hidden": False, "updated_at": _now()})


async def reset(name: str) -> None:
    """Drop an edited built-in's knobs (a hidden one stays hidden)."""
    if name not in builtin_names():
        raise ThemeStoreError("Only built-in templates can be reset.")
    async with _lock:
        records = list_records()
        if name in records:
            _commit(records, name, {**records[name], "knobs": {}, "updated_at": _now()})


async def delete(name: str) -> None:
    if name in builtin_names():
        raise ThemeStoreError("Built-in templates can't be deleted.")
    async with _lock:
        records = list_records()
        if name not in records:
            raise ThemeStoreError("No such template.")
        if name in visible_names() and len(visible_names()) <= 1:
            raise ThemeStoreError("Keep at least one template visible.")
        del records[name]
        _write(records)
