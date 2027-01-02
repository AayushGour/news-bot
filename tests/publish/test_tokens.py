"""The refreshed Instagram token is the one that is used, until the operator configures another."""

import json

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


def test_an_empty_store_or_environment_changes_nothing(tmp_path):
    store = TokenStore(tmp_path / "ig_token.json")
    store.adopt("env")
    assert store.load() == {} and store.current_token("env") == "env"
    store.save("t")
    store.adopt("")
    assert store.current_token("") == "t"
