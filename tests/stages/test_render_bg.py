"""T384e: ``bg`` read back from storage is untrusted; only a valid tone and a contained, existing file survive."""

from __future__ import annotations

from pathlib import Path

import pytest

from pipeline.stages.render import DEFAULT_THEME, build_html, with_image_uris

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def media(tmp_path):
    m = tmp_path / "media"
    (m / "1").mkdir(parents=True)
    (m / "1" / "bg.png").write_bytes(b"\x89PNG")
    return m


def _one(bg, media):
    return with_image_uris([{"type": "point", "headline": "H", "bg": bg}], media)[0]


def test_valid_tone_and_contained_image_survive(media):
    out = _one({"tone": "dark", "image": str(media / "1" / "bg.png")}, media)
    assert out["bg_tone"] == "dark" and out["bg_uri"].startswith("file://") and "bg" not in out


@pytest.mark.parametrize("tone", ["red", "", "DARK", 1, ["dark"], {"a": 1}])
def test_unknown_tone_is_dropped(tone, media):
    assert "bg_tone" not in _one({"tone": tone}, media)


def test_hostile_images_are_dropped(media, tmp_path, caplog):
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"\x89PNG")
    (media / "1" / "link.png").symlink_to(outside)
    (media / "1" / "adir").mkdir()
    for raw in ("../../secret.png", str(media / "1" / ".." / ".." / "secret.png"), str(outside),
                str(media / "1" / "link.png"), str(media / "1" / "gone.png"),
                str(media / "1" / "adir"), "1/bg.png", "", 5, ["x"], None,
                str(media / "1" / "bg.png") + "\x00.png"):
        out = _one({"tone": "light", "image": raw}, media)
        assert "bg_uri" not in out, raw
        assert out["bg_tone"] == "light"
    assert str(outside) not in caplog.text  # no path in the log


@pytest.mark.parametrize("bg", ["dark", ["dark"], 5, True, {}])
def test_non_dict_or_empty_bg_is_ignored(bg, media):
    out = _one(bg, media)
    assert "bg_tone" not in out and "bg_uri" not in out and "bg" not in out


def test_no_media_dir_fails_closed(media):
    out = with_image_uris([{"type": "point", "headline": "H",
                            "bg": {"image": str(media / "1" / "bg.png")}}])[0]
    assert "bg_uri" not in out


def test_stored_slide_cannot_smuggle_derived_keys(media):
    out = with_image_uris([{"type": "point", "headline": "H", "bg_uri": "file:///etc/passwd",
                            "bg_tone": "dark", "image_uri": "file:///etc/hosts"}], media)[0]
    assert not {"bg_uri", "bg_tone", "image_uri"} & out.keys()


def _html(slide, media, style=None):
    theme = dict(DEFAULT_THEME, style=style) if style else DEFAULT_THEME
    return build_html([slide], ROOT / "templates", theme, media).split("</style>", 1)[1]


def test_tone_class_replaces_palette_background(media):
    theme = dict(DEFAULT_THEME, palette=["#123456"])
    body = build_html([{"type": "point", "headline": "H", "bullets": ["b"], "bg": {"tone": "light"}}],
                      ROOT / "templates", theme, media).split("</style>", 1)[1]
    assert "tone-light" in body and "#123456" not in body
    plain = build_html([{"type": "point", "headline": "H", "bullets": ["b"]}],
                       ROOT / "templates", theme, media).split("</style>", 1)[1]
    assert "#123456" in plain and "tone-" not in plain


def test_bg_image_wins_over_legacy_background_and_content_image_coexists(media):
    other = media / "1" / "other.png"
    other.write_bytes(b"\x89PNG")
    body = _html({"type": "point", "headline": "H", "bullets": ["b"], "image": str(other),
                  "image_mode": "background", "bg": {"image": str(media / "1" / "bg.png")}}, media)
    assert "has-bg" in body and "bg.png" in body and "other.png" not in body
    body = _html({"type": "point", "headline": "H", "bullets": ["b"], "image": str(other),
                  "image_mode": "inset", "bg": {"image": str(media / "1" / "bg.png")}}, media)
    assert "has-bg" in body and 'class="inset"' in body and "bg.png" in body and "other.png" in body


def test_hero_is_drawn_on_a_non_photo_slide_before_the_headline(media):
    img = media / "1" / "bg.png"
    body = _html({"type": "point", "headline": "H", "bullets": ["b"], "image": str(img),
                  "image_mode": "hero"}, media)
    assert 'class="photo hero"' in body and body.index("photo hero") < body.index("<h2>")
