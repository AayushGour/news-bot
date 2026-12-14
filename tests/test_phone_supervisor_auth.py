"""supervisord XML-RPC auth wiring: conf keys + start-stack.sh always exports both vars.

supervisord's ENV_ interpolation is a hard startup error when the variable is UNSET (verified
in supervisor 4.3.0 options.expand), and an EMPTY username disables auth (http.py: `if username:`).
So start-stack.sh must export both, defaulting to empty, or a half-deployed phone is bricked.
"""

import configparser
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
TERMUX_HOME = "/data/data/com.termux/files/home"
TERMUX_USR = "/data/data/com.termux/files/usr"


def test_conf_reads_credentials_from_env_in_both_sections():
    cp = configparser.RawConfigParser(strict=False)
    cp.read(ROOT / "phone/supervisord.conf")
    for section in ("inet_http_server", "supervisorctl"):
        assert cp[section]["username"] == "%(ENV_SUPERVISOR_USER)s", section
        assert cp[section]["password"] == "%(ENV_SUPERVISOR_PASSWORD)s", section
    assert cp["inet_http_server"]["port"] == "127.0.0.1:9001"  # still loopback only


@pytest.fixture
def stack(tmp_path):
    home, usr = tmp_path / "home", tmp_path / "usr"
    (home / "bin").mkdir(parents=True)
    (home / "news-bot").mkdir()
    (usr / "bin").mkdir(parents=True)
    dump = tmp_path / "seen.txt"
    fake = home / "bin/supervisord"
    fake.write_text(
        f'#!/bin/bash\nprintf "%s|%s|%s|%s\\n" "${{SUPERVISOR_USER+exported}}" "$SUPERVISOR_USER" "${{SUPERVISOR_PASSWORD+exported}}" "$SUPERVISOR_PASSWORD" > {dump}\n'
    )
    fake.chmod(0o755)
    script = (ROOT / "phone/bin/start-stack.sh").read_text()
    script = script.replace(TERMUX_HOME, str(home)).replace(TERMUX_USR, str(usr))
    path = tmp_path / "start-stack.sh"
    path.write_text(script)

    def run():
        subprocess.run(
            ["bash", str(path)],
            check=False,
            capture_output=True,
            env={"PATH": "/usr/bin:/bin"},
        )
        return dump.read_text().strip() if dump.exists() else None

    run.env_file = home / "news-bot/.env"
    return run


def test_credentials_in_dotenv_reach_supervisord(stack):
    stack.env_file.write_text("SUPERVISOR_USER=ops\nSUPERVISOR_PASSWORD='pa$$w0rd'\n")
    assert stack() == "exported|ops|exported|pa$$w0rd"


def test_missing_dotenv_or_vars_export_empty_not_unset(stack):
    # no .env at all: both must still be EXPORTED (empty), or supervisord's ENV_ expansion fails
    assert stack() == "exported||exported|"
    stack.env_file.write_text("OTHER=1\n")
    assert stack() == "exported||exported|"  # .env without the vars
