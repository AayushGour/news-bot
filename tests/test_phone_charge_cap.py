"""Charge-cap watcher decision table + gateway flag toggle (off-phone)."""
import importlib.util
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WATCH = ROOT / "phone/charge-watch.sh"


def decide(cap, flag):
    r = subprocess.run(["bash", "-c", f'. "{WATCH}"; decide {cap} {flag}'],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


@pytest.mark.parametrize("cap,flag,want", [
    (100, 0, "stop"), (80, 0, "stop"), (79, 0, "hold"), (76, 0, "hold"),
    (75, 0, "resume"), (0, 0, "resume"),
    (100, 1, "resume"), (80, 1, "resume"), (78, 1, "resume"), (10, 1, "resume"),
])
def test_decide(cap, flag, want):
    assert decide(cap, flag) == want


def run_once(tmp_path, cap, flag):
    capf = tmp_path / "cap"
    capf.write_text(f"{cap}\n")
    fl = tmp_path / "flag"
    if flag:
        fl.touch()
    log = tmp_path / "log"
    subprocess.run(["bash", str(WATCH)], check=True, env={
        "PATH": "/usr/bin:/bin", "DRYRUN": "1", "ONCE": "1", "CAP_NODE": str(capf),
        "FLAG": str(fl), "LOG": str(log), "CMD_NODE": str(tmp_path / "cmd")})
    return log.read_text()


def test_loop_dryrun_writes(tmp_path):
    assert "write '1 1'" in run_once(tmp_path, 85, False)
    assert "write '0 0'" in run_once(tmp_path, 85, True)


def test_no_capacity_node_exits_clean(tmp_path):
    log = tmp_path / "log"
    r = subprocess.run(["bash", str(WATCH)], env={
        "PATH": "/usr/bin:/bin", "CAP_NODE": str(tmp_path / "nope"), "LOG": str(log)})
    assert r.returncode == 0 and "no battery capacity node" in log.read_text()


def test_gateway_toggle(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    spec = importlib.util.spec_from_file_location("gateway", ROOT / "phone/bin/gateway.py")
    gw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gw)
    flag = tmp_path / ".charge-full"
    gw.toggle_charge_flag()
    assert flag.exists()
    gw.toggle_charge_flag()
    assert not flag.exists()
