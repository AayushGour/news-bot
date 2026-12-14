"""apply-update.sh against a temp git repo + a fake supervisor (off-phone)."""
import json
import pathlib
import subprocess
import threading
from xmlrpc.server import SimpleXMLRPCRequestHandler, SimpleXMLRPCServer

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "phone/bin/apply-update.sh"


def sh(cwd, *cmd):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class FakeSupervisor:
    """XML-RPC stub; `states` is mutable so tests can flip health."""

    def __init__(self):
        self.states = ["RUNNING", "RUNNING"]
        self.auth_seen = []  # Authorization header of every RPC call

        outer = self

        class Handler(SimpleXMLRPCRequestHandler):
            def do_POST(self):
                outer.auth_seen.append(self.headers.get("Authorization"))
                super().do_POST()

        srv = SimpleXMLRPCServer(
            ("127.0.0.1", 0), requestHandler=Handler, logRequests=False, allow_none=True
        )
        srv.register_function(self._info, "supervisor.getAllProcessInfo")
        self.srv = srv
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    def _info(self):
        return [{"group": "stack", "name": f"p{i}", "statename": s} for i, s in enumerate(self.states)]


@pytest.fixture
def env(tmp_path):
    origin, repo = tmp_path / "origin", tmp_path / "repo"
    origin.mkdir()
    sh(origin, "git", "init", "-q", "-b", "main")
    sh(origin, "git", "config", "user.email", "t@t")
    sh(origin, "git", "config", "user.name", "t")
    (origin / "phone/bin").mkdir(parents=True)
    (origin / "phone/bin/tool.sh").write_text("v1\n")
    (origin / "phone/bin/tool.sh").chmod(0o755)
    (origin / "phone/supervisord.conf").write_text("conf1\n")
    (origin / "phone/charge-watch.sh").write_text("cw1\n")
    sh(origin, "git", "add", "-A")
    sh(origin, "git", "commit", "-qm", "v1")
    sh(tmp_path, "git", "clone", "-q", str(origin), str(repo))
    (repo / ".env").write_text("SECRET=1\n")
    (repo / "data").mkdir()
    (repo / "data/app.db").write_text("db\n")
    (repo / ".git/info/exclude").write_text(".env\ndata/\n")
    sup = FakeSupervisor()
    ctl = tmp_path / "ctl.sh"
    ctl.write_text(f'#!/bin/bash\necho "$@" >> {tmp_path}/ctl.log\n')
    ctl.chmod(0o755)
    e = dict(
        PATH="/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", HOME=str(tmp_path),
        REPO=str(repo), BIN_DIR=str(tmp_path / "bin"), SUP_DIR=str(tmp_path / "sup"),
        STATUS_FILE=str(tmp_path / "status.json"), SUPERVISOR_URL=sup.url,
        SUPERVISORCTL=str(ctl), ROOT_CHARGE=str(tmp_path / "live-cw"),
        ROOT_BOOT=str(tmp_path / "live-boot"), HEALTH_GRACE="0.3",
        HEALTH_TIMEOUT="3", HEALTH_POLL="0.1",
    )
    return type("E", (), dict(origin=origin, repo=repo, sup=sup, env=e, tmp=tmp_path))


def push_v2(o):
    (o.origin / "phone/bin/tool.sh").write_text("v2\n")
    (o.origin / "phone/charge-watch.sh").write_text("cw2\n")
    sh(o.origin, "git", "commit", "-qam", "v2")
    return sh(o.origin, "git", "rev-parse", "HEAD")


def run(o, **extra):
    r = subprocess.run(["bash", str(SCRIPT)], env={**o.env, **extra}, capture_output=True, text=True)
    return r, json.loads((o.tmp / "status.json").read_text())


def test_happy_path(env):
    v2 = push_v2(env)
    r, st = run(env)
    assert st["state"] == "success", r.stderr
    assert sh(env.repo, "git", "rev-parse", "HEAD") == v2
    assert (env.tmp / "bin/tool.sh").read_text() == "v2\n"
    assert (env.tmp / "bin/tool.sh").stat().st_mode & 0o111  # exec bit kept
    assert (env.tmp / "sup/supervisord.conf").read_text() == "conf1\n"
    assert "restart stack:" in (env.tmp / "ctl.log").read_text()


def test_supervisor_credentials_reach_ctl_and_health_check(env):
    """SUPERVISOR_USER/PASSWORD -> supervisorctl -u/-p and basic auth on the health RPC."""
    import base64

    push_v2(env)
    r, st = run(env, SUPERVISOR_USER="ops", SUPERVISOR_PASSWORD="p@ss/w:rd")
    assert st["state"] == "success", r.stderr
    assert "-u ops -p p@ss/w:rd restart stack:" in (env.tmp / "ctl.log").read_text()
    want = "Basic " + base64.b64encode(b"ops:p@ss/w:rd").decode()
    assert env.sup.auth_seen and set(env.sup.auth_seen) == {want}


@pytest.mark.parametrize("extra", [{}, {"SUPERVISOR_USER": "ops"}, {"SUPERVISOR_PASSWORD": "x"}])
def test_no_or_half_credentials_behave_as_before(env, extra):
    push_v2(env)
    r, st = run(env, **extra)
    assert st["state"] == "success", r.stderr
    log = (env.tmp / "ctl.log").read_text()
    assert "-u " not in log and "-p " not in log and "restart stack:" in log
    assert set(env.sup.auth_seen) == {None}


def test_dry_run_never_echoes_the_password(env):
    push_v2(env)
    r, _ = run(env, DRYRUN="1", SUPERVISOR_USER="ops", SUPERVISOR_PASSWORD="hunter2-secret")
    assert "restart stack:" in r.stdout
    assert "hunter2-secret" not in r.stdout + r.stderr


def test_root_drift_reported_without_su(env):
    push_v2(env)
    (env.tmp / "live-cw").write_text("cw1\n")
    su = env.tmp / "fakebin/su"
    su.parent.mkdir()
    su.write_text(f'#!/bin/bash\ntouch {env.tmp}/SU_CALLED\n')
    su.chmod(0o755)
    r, st = run(env, PATH=f"{su.parent}:{env.env['PATH']}")
    assert st["state"] == "success"
    assert "root artifact update pending" in st["detail"] and "charge-watch.sh" in st["detail"]
    assert not (env.tmp / "SU_CALLED").exists()


def test_no_root_drift_when_identical(env):
    (env.tmp / "live-cw").write_text("cw1\n")
    r, st = run(env)
    assert "pending" not in st["detail"]


def test_health_failure_rolls_back(env):
    v1 = sh(env.repo, "git", "rev-parse", "HEAD")
    push_v2(env)
    env.sup.states = ["RUNNING", "FATAL"]
    r, st = run(env)
    assert st["state"] == "rolled-back"
    assert sh(env.repo, "git", "rev-parse", "HEAD") == v1
    assert (env.tmp / "bin/tool.sh").read_text() == "v1\n"  # re-synced
    assert (env.tmp / "ctl.log").read_text().count("restart stack:") == 2
    assert r.returncode != 0


def test_unprotected_files_untouched(env):
    push_v2(env)
    run(env)
    assert (env.repo / ".env").read_text() == "SECRET=1\n"
    assert (env.repo / "data/app.db").read_text() == "db\n"


def test_dryrun_does_nothing(env):
    v1 = sh(env.repo, "git", "rev-parse", "HEAD")
    push_v2(env)
    r, st = run(env, DRYRUN="1")
    assert "DRYRUN: git reset --hard origin/main" in r.stdout
    assert sh(env.repo, "git", "rev-parse", "HEAD") == v1
    assert not (env.tmp / "bin").exists() and not (env.tmp / "ctl.log").exists()


def test_bad_ref_rejected(env):
    r, st = run(env, UPDATE_REF="--upload-pack=x")
    assert st["state"] == "failed"


def real_git():
    return subprocess.run(["bash", "-c", "command -v git"], capture_output=True, text=True).stdout.strip()


def test_kill_flag_before_start_aborts_untouched(env):
    v1 = sh(env.repo, "git", "rev-parse", "HEAD")
    push_v2(env)
    (env.tmp / ".update-kill").touch()
    r, st = run(env)
    assert st["state"] == "aborted" and r.returncode != 0
    assert sh(env.repo, "git", "rev-parse", "HEAD") == v1
    assert not (env.tmp / "bin").exists() and not (env.tmp / "ctl.log").exists()


def test_kill_flag_after_reset_rolls_back_tree_and_never_restarts(env):
    v1 = sh(env.repo, "git", "rev-parse", "HEAD")
    push_v2(env)
    shim = env.tmp / "shim/git"
    shim.parent.mkdir()
    # real git, but arms the kill switch right after any `reset` (flag appears mid-run)
    shim.write_text(f'#!/bin/bash\n{real_git()} "$@"; rc=$?\n'
                    f'[ "$1" = reset ] && touch {env.tmp}/.update-kill\nexit $rc\n')
    shim.chmod(0o755)
    r, st = run(env, PATH=f"{shim.parent}:{env.env['PATH']}")
    assert st["state"] == "aborted", r.stderr
    assert sh(env.repo, "git", "rev-parse", "HEAD") == v1  # never half-applied
    assert (env.tmp / "bin/tool.sh").read_text() == "v1\n"
    assert not (env.tmp / "ctl.log").exists()  # no restart with the flag set


def test_sigterm_trap_marks_aborted_and_restores_tree(env):
    import signal
    import time
    v1 = sh(env.repo, "git", "rev-parse", "HEAD")
    push_v2(env)
    slow = env.tmp / "slowctl.sh"
    # logs each restart + is slow enough to SIGTERM mid-restart
    slow.write_text(f'#!/bin/bash\necho "restart stack:" >> {env.tmp}/ctl.log\nsleep 2\n')
    slow.chmod(0o755)
    p = subprocess.Popen(["bash", str(SCRIPT)], env={**env.env, "SUPERVISORCTL": str(slow)},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sf = env.tmp / "status.json"
    for _ in range(100):
        if sf.exists() and json.loads(sf.read_text())["state"] == "restarting":
            break
        time.sleep(0.05)
    st = json.loads(sf.read_text())
    assert st["state"] == "restarting" and st["pid"] == p.pid  # pid recorded
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=10) == 143
    st = json.loads(sf.read_text())
    assert st["state"] == "aborted"
    assert sh(env.repo, "git", "rev-parse", "HEAD") == v1
    assert (env.tmp / "bin/tool.sh").read_text() == "v1\n"
    # the stack was already restarted onto the new code, so abort must restart it
    # back onto prev — not just revert the disk (else supervisor keeps running new
    # code while the tree reads prev). Two restarts: the apply's, then abort's.
    assert (env.tmp / "ctl.log").read_text().count("restart stack:") == 2


def git_shim(env, touch_after):
    """Real git, logs each subcommand, and arms the kill flag after `touch_after`."""
    shim = env.tmp / "shim2/git"
    shim.parent.mkdir()
    shim.write_text(f'#!/bin/bash\necho "$1" >> {env.tmp}/gitcalls\n{real_git()} "$@"; rc=$?\n'
                    f'[ "$1" = {touch_after} ] && touch {env.tmp}/.update-kill\nexit $rc\n')
    shim.chmod(0o755)
    return f"{shim.parent}:{env.env['PATH']}"


def test_kill_at_start_does_not_even_fetch(env):
    (env.tmp / ".update-kill").touch()
    run(env, PATH=git_shim(env, "none"))
    calls = (env.tmp / "gitcalls").read_text().split()
    assert "fetch" not in calls and "reset" not in calls


def test_kill_after_fetch_never_resets(env):
    push_v2(env)
    r, st = run(env, PATH=git_shim(env, "fetch"))
    calls = (env.tmp / "gitcalls").read_text().split()
    assert st["state"] == "aborted" and "fetch" in calls and "reset" not in calls
