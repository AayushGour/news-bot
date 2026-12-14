"""Multi-page gateway: nav, routing, page content, /config secret masking."""

import io
import re

import pytest

from tests.test_phone_gateway_update import Fake, gw  # noqa: F401,F811

SENTINELS = {
    "OPENROUTER_API_KEY": "sk-or-SENTINEL-aaa111",
    "TELEGRAM_BOT_TOKEN": "123456:SENTINEL-bbb222",
    "TELEGRAM_API_HASH": "SENTINEL-ccc333",
    "R2_ACCESS_KEY": "SENTINEL-ddd444",
    "R2_SECRET_KEY": "SENTINEL-eee555",
    "IG_ACCESS_TOKEN": "SENTINEL-fff666",
    "REDDIT_CLIENT_SECRET": "SENTINEL-ggg777",
    "UPDATE_TOKEN": "SENTINEL-hhh888",
}


@pytest.fixture
def env(gw, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gw, "REPO", str(tmp_path))
    monkeypatch.setattr(
        gw,
        "procs",
        lambda: [
            {
                "name": "app",
                "group": "",
                "statename": "FATAL",
                "pid": 0,
                "start": 0,
                "now": 0,
            }
        ],
    )
    lines = [f"{k}={v}" for k, v in SENTINELS.items()]
    lines += [
        "LLM_PROVIDER=openrouter",
        "EXTRA_SETTING=LEAKME-ZZZ",
        "OLLAMA_HOST=http://user:URLPASS-123@gpu.lan:11434/api?key=URLQUERY-9",
        "OPENROUTER_MODELS_GOOD=b/two:free, a/one:free",
        'THEME="midnight"',
        "# TRIAGE_THRESHOLD=99",
    ]
    (tmp_path / ".env").write_text("\n".join(lines) + "\n")
    return gw


class Get:
    def __init__(self, mod, path):
        self.path = path
        self.headers = {"Host": "phone.ts.net:8900", "Cookie": mod.test_cookie}
        self.wfile = io.BytesIO()
        self.sent = []
        for n in ("send_page", "reply"):
            setattr(self, n, getattr(mod.H, n).__get__(self))

    def send_response(self, c):
        self.sent.append(c)

    def send_header(self, *a):
        self.sent.append(a)

    def end_headers(self):
        pass


def get(mod, path):
    g = Get(mod, path)
    mod.H.do_GET(g)
    return g.sent, g.wfile.getvalue().decode()


PAGES = [
    ("/", "Services"),
    ("/updates", "Incoming commits"),
    ("/settings", "Battery charge cap"),
    ("/config", "Model rotation"),
]


@pytest.mark.parametrize("path,key", PAGES)
def test_each_page_200_with_nav_and_active(env, path, key):
    sent, body = get(env, path)
    assert sent[0] == 200 and key in body
    assert body.count('aria-current="page"') == 1
    assert re.search(rf'<a href="{re.escape(path)}" aria-current="page">', body)
    order = re.findall(r'<nav class="nav" aria-label="Main">(.*?)</nav>', body)[0]
    assert re.findall(r'href="(/[a-z]*)"', order) == [
        "/",
        "/updates",
        "/settings",
        "/config",
    ]
    assert 'class="skip" href="#main"' in body and 'id="main"' in body


def test_logs_child_keeps_dashboard_active(env, monkeypatch):
    monkeypatch.setattr(env, "read_log", lambda *a, **k: "line")
    _, body = get(env, "/logs?svc=app")
    assert re.search(r'<a href="/" aria-current="page">', body)


def test_legacy_tab_redirects_and_unknown_404(env):
    sent, _ = get(env, "/?tab=updates")
    assert sent[0] == 303 and ("Location", "/updates") in sent
    sent, _ = get(env, "/?tab=updates&confirm=1")
    assert ("Location", "/updates?confirm=1") in sent
    assert get(env, "/nope")[0][0] == 404
    assert get(env, "/config/x")[0][0] == 404


def test_dashboard_has_no_battery_or_code_panels_and_labels_state(env):
    _, body = get(env, "/")
    assert "Battery" not in body and "tab=updates" not in body
    assert '<b class="bad">FATAL</b>' in body


def test_dashboard_supervisor_unreachable_panel(env, monkeypatch):
    monkeypatch.setattr(
        env, "procs", lambda: [{"name": "supervisor", "statename": "UNREACHABLE"}]
    )
    _, body = get(env, "/")
    assert "Supervisor not reachable" in body and 'class="card"' not in body


def test_page_size_and_no_external_requests(env):
    for path, _ in PAGES:
        _, body = get(env, path)
        assert len(body.encode()) < (120_000 if path == "/config" else 20_000), path
        assert not re.search(r'(src|href)="https?://', body.replace("http://phone", ""))


def test_refresh_scope(env):
    assert "location.reload" in get(env, "/")[1]
    assert "location.reload" not in get(env, "/updates")[1]
    assert "location.reload" not in get(env, "/settings")[1]
    assert "location.reload" not in get(env, "/config")[1]
    env.write_status("syncing")
    assert "location.reload" in get(env, "/updates")[1]
    assert "location.reload" not in get(env, "/updates?confirm=1")[1]


def test_updates_stepper_and_pull_disabled_when_nothing_incoming(env, monkeypatch):
    env.write_status("syncing")
    _, body = get(env, "/updates")
    assert 'aria-current="step">syncing (now)' in body and "fetching (done)" in body
    monkeypatch.setattr(env, "incoming_commits", lambda: ("abc1234", []))
    env.write_status("idle")
    _, body = get(env, "/updates")
    assert "disabled" in body and "Nothing to pull" in body and "confirm=1" not in body


def test_kill_control_on_updates_and_settings(env):
    for path in ("/updates", "/settings"):
        assert 'value="arm"' in get(env, path)[1]
    env.set_kill(True)
    for path in ("/updates", "/settings"):
        body = get(env, path)[1]
        assert "Re-enable updates" in body and 'value="arm"' not in body
    assert "ARMED" in get(env, "/settings")[1]


def test_settings_charge_pill_and_theme_readonly(env, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(env, "charge_flag", lambda: str(tmp_path / "flag"))
    assert "CAPPED @80%" in get(env, "/settings")[1]
    (tmp_path / "flag").touch()
    body = get(env, "/settings")[1]
    assert "FULL CHARGE" in body and "midnight" in body
    assert 'name="theme"' not in body


# ---- redirects: `next` allow-list (no open redirect) ---------------------------
def post(mod, path, body):
    f = Fake(mod, body)
    f.path = path
    f.reply = lambda code, text="": f.sent.append(code)
    mod.H.do_POST(f)
    return f


@pytest.mark.parametrize(
    "nxt,want",
    [
        ("/settings", "/settings"),
        ("/updates", "/updates"),
        ("https://evil.example/", "/settings"),
        ("//evil.example", "/settings"),
        ("", "/settings"),
        ("/", "/settings"),
    ],
)
def test_charge_next_allowlist(env, monkeypatch, nxt, want):
    monkeypatch.setattr(env, "toggle_charge_flag", lambda: None)
    f = post(env, "/charge", f"csrf={env.csrf_issue()}&next={nxt}")
    assert ("Location", want) in f.sent


def test_kill_next_allowlist(env):
    f = post(
        env, "/update-kill", f"action=arm&csrf={env.csrf_issue()}&next=http://evil"
    )
    assert ("Location", "/updates") in f.sent
    f = post(
        env,
        "/update-kill",
        f"action=disarm&token=s3cret&csrf={env.csrf_issue()}&next=/settings",
    )
    assert ("Location", "/settings") in f.sent


def test_post_unknown_and_config_404(env):
    assert post(env, "/config", "x=1").sent == [404]
    assert post(env, "/nope", "x=1").sent == [404]


# ---- /config: the security surface ---------------------------------------------
def test_config_secrets_never_rendered(env):
    sent, body = get(env, "/config")
    for k, v in SENTINELS.items():
        assert v not in body, k
    assert body.count("SENTINEL") == 0
    # the 8 named secrets + OLLAMA_HOST (URL with userinfo/query is masked too)
    assert body.count("&bull;&bull;&bull;&bull; set") == len(SENTINELS) + 1
    assert "OPENROUTER_API_KEY" in body  # key name shown, value never


def test_config_unset_secret_says_not_set_and_leaks_no_length(env, tmp_path):
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=\nTELEGRAM_BOT_TOKEN=x\n")
    body = get(env, "/config")[1]
    assert body.count(">not set<") == len(SENTINELS) - 1
    assert body.count("&bull;&bull;&bull;&bull; set") == 1


def test_config_lists_every_key_unknown_ones_under_other(env):
    body = get(env, "/config")[1]
    assert "EXTRA_SETTING" in body and "LEAKME-ZZZ" in body
    assert body.index("Other") < body.index("EXTRA_SETTING")
    assert "TRIAGE_THRESHOLD" in body and "(default)" in body  # commented out => default
    shown = set(re.findall(r'<div class="ek">([A-Z0-9_]+)</div>', body))
    assert shown >= set(env.CONFIG_KIND) | {"EXTRA_SETTING"}


def test_config_url_with_credentials_is_masked(env):
    body = get(env, "/config")[1]
    for leak in ("URLPASS", "URLQUERY", "gpu.lan"):
        assert leak not in body


def test_config_plain_url_shown_in_full(env, tmp_path):
    (tmp_path / ".env").write_text("OLLAMA_HOST=http://gpu.lan:11434\n")
    assert "http://gpu.lan:11434" in get(env, "/config")[1]


def test_config_rotation_order_and_quotes(env):
    body = get(env, "/config")[1]
    assert body.index("b/two:free") < body.index("a/one:free")
    assert "<ol>" in body


def test_config_html_escaped(env, tmp_path):
    (tmp_path / ".env").write_text("HANDLE=<script>alert(1)</script>\n")
    body = get(env, "/config")[1]
    assert "<script>alert" not in body and "&lt;script&gt;" in body


def test_config_missing_env_is_200_error_panel(env, tmp_path):
    (tmp_path / ".env").unlink()
    sent, body = get(env, "/config")
    assert (
        sent[0] == 200 and "Config file not found" in body and "Traceback" not in body
    )


def test_config_forms_post_to_config_routes_with_csrf(env):
    body = get(env, "/config")[1]
    body = re.sub(r'<form class="foot" method="post" action="/logout">.*?</form>', "", body)
    forms = re.findall(r'<form method="post" action="([^"]+)">(.*?)</form>', body, re.S)
    assert forms and len(forms) == body.count("<form")
    for action, inner in forms:
        assert action in (env.CFG_SAVE, env.CFG_REVEAL), action
        assert 'name="csrf"' in inner
        if action == env.CFG_SAVE:
            assert 'type="password" name="password"' in inner and 'name="h"' in inner


def test_parse_env_only_keeps_wanted_keys(env, tmp_path):
    p = tmp_path / "e"
    p.write_text("A=1\nexport B='two'\nC=3 # c\nbad line\n")
    assert env.parse_env(str(p), {"A", "B", "C"}) == {"A": "1", "B": "two", "C": "3"}
    assert env.parse_env(str(p), {"A"}) == {"A": "1"}


def test_every_secret_looking_config_key_is_masked(gw):  # noqa: F811
    """A key named like a credential must be tagged "secret", or /config would
    print its value (reviewer follow-up: guard future additions)."""
    looks_secret = re.compile(r"KEY|TOKEN|SECRET|HASH|PASS")
    for _section, keys in gw.CONFIG_KEYS:
        for name, kind in keys:
            if looks_secret.search(name):
                assert kind == "secret", name


@pytest.mark.parametrize(
    "name",
    ["MEDIA_URL_SECRET", "GH_TOKEN", "SOME_API_KEY", "DB_PASSWORD", "ADMIN_PASS", "X_HASH"],
)
def test_unlisted_credential_named_keys_are_masked(env, tmp_path, name):
    (tmp_path / ".env").write_text(f"{name}=LEAKME-QQQ\nPLAIN_SETTING=visible-ok\n")
    body = get(env, "/config")[1]
    assert "LEAKME-QQQ" not in body and name in body
    assert "visible-ok" in body  # a normal unknown key is shown
