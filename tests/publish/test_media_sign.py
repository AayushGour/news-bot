"""Signed expiring media paths (T411b)."""
import pytest

from pipeline.publish import media_sign as ms

S = "k" * 32
KEY = "items/12/item12_slide_03.png"
T0 = 1_800_000_000


def test_round_trip():
    assert ms.verify_path(S, ms.sign_path(S, KEY, now=T0), now=T0 + 10) == KEY


def test_expiry_boundary():
    path = ms.sign_path(S, KEY, now=T0)
    exp = T0 + ms.MEDIA_TTL_S
    assert ms.verify_path(S, path, now=exp) == KEY
    assert ms.verify_path(S, path, now=exp + 1) is None


def test_wrong_secret_rejected():
    assert ms.verify_path("other", ms.sign_path(S, KEY, now=T0), now=T0) is None


def test_empty_secret_never_verifies():
    assert ms.verify_path("", ms.sign_path("", KEY, now=T0), now=T0) is None


def test_tampered_sig_key_exp_rejected():
    _, _, exp, sig, rest = ms.sign_path(S, KEY, now=T0).split("/", 4)
    assert ms.verify_path(S, f"/m/{exp}/{sig}/{rest}", now=T0) == KEY
    flipped = ("0" if sig[0] != "0" else "1") + sig[1:]
    assert ms.verify_path(S, f"/m/{exp}/{flipped}/{rest}", now=T0) is None
    assert ms.verify_path(S, f"/m/{exp}/{sig}/items/13/item13_slide_03.png", now=T0) is None
    assert ms.verify_path(S, f"/m/{int(exp) + 1}/{sig}/{rest}", now=T0) is None
    assert ms.verify_path(S, f"/m/{exp}/{sig[:-1]}/{rest}", now=T0) is None


@pytest.mark.parametrize("tail", [
    "items/12/../12/item12_slide_03.png",
    "items/%2e%2e/12/item12_slide_03.png",
    "items/12/item12_slide_03.png/extra",
    "items/12/item13_slide_03.png",          # id mismatch
    "items/12/item12_slide_3.png",
    "items/12/item12_slide_03.gif",
    "other/12/item12_slide_03.png",
    "items/12/item12_slide_03.png?x=1",
    "items/12/item12_slide_03.png\n",
])
def test_regex_rejects_hostile_shapes(tail):
    sig = "a" * ms.SIG_LEN
    assert ms.verify_path(S, f"/m/1800000000/{sig}/{tail}", now=T0) is None
    assert ms.legacy_key(f"/slides/{tail}") is None


def test_other_prefix_rejected():
    sig = "a" * ms.SIG_LEN
    assert ms.verify_path(S, f"/x/1800000000/{sig}/{KEY}", now=T0) is None


def test_sign_refuses_an_unservable_key():
    with pytest.raises(ValueError):
        ms.sign_path(S, "items/12/s_01.png")


def test_legacy_key_accepts_bucket_prefixed_and_bare():
    assert ms.legacy_key(f"/slides/{KEY}") == KEY
    assert ms.legacy_key(f"/{KEY}") == KEY
    assert ms.legacy_key("/slides/?list-type=2") is None


def test_non_ascii_digits_rejected():
    arabic = "\u0661\u0662"  # Arabic-Indic 12; int() would normalise it
    sig = "a" * ms.SIG_LEN
    assert ms.verify_path(S, f"/m/18000000{arabic}/{sig}/{KEY}", now=T0) is None
    assert ms.verify_path(S, f"/m/1800000000/{sig}/items/{arabic}/item{arabic}_slide_03.png", now=T0) is None
    assert ms.legacy_key(f"/slides/items/{arabic}/item{arabic}_slide_03.png") is None


def test_legacy_regex_is_anchored_both_ends():
    assert ms.legacy_key(f"/x/y/{KEY}") is None          # extra leading segment
    assert ms.legacy_key(f"/slides/{KEY}/more") is None  # trailing junk
    assert ms.legacy_key(f"junk/slides/{KEY}") is None


def test_non_ascii_exp_with_a_valid_mac_is_still_rejected():
    exp = T0 + 100
    sig = ms._mac(S, exp, KEY)  # what int() would normalise the forged exp to
    arabic = str(exp).translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
    assert ms.verify_path(S, f"/m/{exp}/{sig}/{KEY}", now=T0) == KEY
    assert ms.verify_path(S, f"/m/{arabic}/{sig}/{KEY}", now=T0) is None
