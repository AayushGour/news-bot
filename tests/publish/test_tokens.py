"""The refreshed Instagram token is the one that is used, until the operator configures another."""

import json

import pytest

from pipeline.publish.tokens import TokenStore


def test_the_refreshed_token_survives_a_restart(tmp_path):
    store = TokenStore(tmp_path / "ig_token.json")
    store.save("env-token")
    store.adopt("env-token")
    store.save("refreshed", 5184000)
    store.adopt("env-token")  # a restart, same environment
    assert store.current_token("env-token") == "refreshed"


def test_a_store_written_before_fingerprints_keeps_its_token(tmp_path):
    path = tmp_path / "ig_token.json"
    path.write_text(json.dumps({"token": "refreshed", "refreshed_at": "2026-12-25T18:24:43+00:00", "expires_in": 1}))
    store = TokenStore(path)
    store.adopt("old-env")
    assert store.current_token("old-env") == "refreshed"
    assert store.load()["refreshed_at"] == "2026-12-25T18:24:43+00:00"  # its age is not reset


def test_a_newly_configured_token_wins_and_restarts_the_clock(tmp_path):
    store = TokenStore(tmp_path / "ig_token.json")
    store.save("refreshed")
    store.adopt("old-env")
    store.adopt("brand-new-env")
    assert store.current_token("brand-new-env") == "brand-new-env"
    assert store.age_days() < 1
    assert "brand-new-env" not in json.dumps({k: v for k, v in store.load().items() if k != "token"})


def test_a_store_that_only_copied_an_older_environment_gives_way(tmp_path):
    """The first check used to store the environment's token as a baseline, with no expiry."""
    path = tmp_path / "ig_token.json"
    path.write_text(json.dumps({"token": "env-1", "refreshed_at": "2026-12-01T00:00:00+00:00", "expires_in": None}))
    store = TokenStore(path)
    store.adopt("env-1")
    assert store.load()["refreshed_at"].startswith("2026-12-01")  # the same token: its age stands
    path.write_text(json.dumps({"token": "env-1", "refreshed_at": "2026-12-01T00:00:00+00:00", "expires_in": None}))
    store.adopt("env-2")
    assert store.current_token("env-2") == "env-2"


def test_a_token_replaced_after_a_fresh_install_is_used(tmp_path):
    store = TokenStore(tmp_path / "ig_token.json")
    store.adopt("env-1")  # first start, nothing stored
    assert store.current_token("env-1") == "env-1" and store.age_days() is None
    store.save("env-1")  # the baseline
    store.save("refreshed", 5184000)
    store.adopt("env-2")  # the operator's new token, after the old one died
    assert store.current_token("env-2") == "env-2"
    store.adopt("env-2")
    assert store.current_token("env-2") == "env-2"


def test_no_environment_token_keeps_the_stored_one(tmp_path):
    store = TokenStore(tmp_path / "ig_token.json")
    store.save("t")
    store.adopt("")
    assert store.current_token("") == "t"


@pytest.mark.parametrize("text", ["[]", "null", '"x"', "", "{half"])
def test_a_damaged_store_falls_back_to_the_environment(tmp_path, text):
    path = tmp_path / "ig_token.json"
    path.write_text(text)
    store = TokenStore(path)
    store.adopt("env")
    assert store.current_token("env") == "env"


def test_the_token_file_is_private(tmp_path):
    store = TokenStore(tmp_path / "ig_token.json")
    store.save("t")
    assert store.path.stat().st_mode & 0o777 == 0o600 and [p.name for p in tmp_path.iterdir()] == ["ig_token.json"]
