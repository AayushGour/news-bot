"""phone/bin/mediaproxy.py maps a public media path onto the bucket exactly once."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _proxy():
    spec = importlib.util.spec_from_file_location("mediaproxy", ROOT / "phone/bin/mediaproxy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_publisher_url_with_bucket_is_not_prefixed_twice():
    # The shape media_host.upload builds from R2_PUBLIC_BASE=<origin>/slides.
    assert _proxy().upstream_path("/slides/items/1396/s_01.png") == "/slides/items/1396/s_01.png"


def test_bare_key_path_gets_the_bucket():
    assert _proxy().upstream_path("/items/1396/s_01.png") == "/slides/items/1396/s_01.png"


def test_a_key_that_merely_starts_with_the_bucket_name_is_still_prefixed():
    assert _proxy().upstream_path("/slidesx/a.png") == "/slides/slidesx/a.png"
