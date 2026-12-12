#!/usr/bin/env python3
"""Central gateway: a mobile-first server monitoring dashboard. Stdlib only.

Shows, for the phone running the telegram-automation stack:
  - per-core CPU usage bars (sampled from /proc/stat deltas between requests),
  - memory and swap meters,
  - one card per supervised service (status, uptime, RSS mem, CPU%), with
    Open (host-relative link) and Logs buttons,
  - a per-service log viewer tailing supervisor's captured stderr/stdout.

Links are built from the request's Host header, so they always point at the
same host you opened the page with — localhost on the phone, the LAN IP on
WiFi, the Tailscale host over Tailscale. No external assets, no frameworks.
"""

import http.server
import socketserver
import xmlrpc.client
import html
import socket
import os
import hmac
import json
import secrets
import shutil
import signal
import subprocess
import time
from urllib.parse import urlparse, parse_qs

SUPERVISOR_RPC = "http://127.0.0.1:9001/RPC2"
PORT = 8900
SUPERVISOR_PORT = 9001
HZ = os.sysconf("SC_CLK_TCK") or 100
PAGESZ = os.sysconf("SC_PAGE_SIZE") or 4096
LINKS = {
    "dashboard": (8770, "pipeline dashboard"),
    "searxng": (8080, "search (searxng)"),
    "openserp": (7000, "search fallback"),
    "app": (None, "telegram worker"),
    "gateway": (PORT, "this page"),
}
REPO = os.environ.get("NEWS_BOT_REPO") or os.path.join(
    os.path.expanduser("~"), "news-bot"
)
CACHE = os.path.join(os.path.expanduser("~"), ".cache")
STATUS_FILE = os.path.join(CACHE, "update-status.json")
APPLY_COPY = os.path.join(CACHE, "apply-update.run.sh")
APPLY_LOG = os.path.join(CACHE, "apply-update.log")
CSRF_TTL = 600  # seconds a rendered form stays valid
FETCH_EVERY = 30  # seconds between read-only `git fetch`es (page polls every 5s)
# Must match the in-progress state strings apply-update.sh writes to the status
# file (see its status() calls). Renaming a state there without updating this
# tuple silently breaks the "an update is already running" (409) guard.
BUSY_STATES = ("starting", "fetching", "syncing", "restarting", "health-checking")
BUSY_MAX_AGE = 600  # a stale busy status (crashed apply) stops blocking after this
MAX_POST = 4096
#: manual/dashboard kill switch. Also settable by hand: `touch ~/.update-kill`.
KILL_FILE = os.path.join(os.path.expanduser("~"), ".update-kill")
_CSRF: dict[str, float] = {}
_FETCH_AT = [0.0]
#: previous /proc/stat per-cpu jiffie snapshot, for between-request CPU deltas
_CPU_PREV: dict[str, tuple[int, int]] = {}


def charge_flag():
    """Flag file the root charge-watch.sh reads: present = charge to 100%."""
    return os.path.join(os.path.expanduser("~"), ".charge-full")


def toggle_charge_flag():
    f = charge_flag()
    if os.path.exists(f):
        os.remove(f)
    else:
        open(f, "w").close()


def update_ref():
    return os.environ.get("UPDATE_REF") or "main"


def update_token():
    """Shared secret for POST /update (env, sourced by svc). Empty = disabled."""
    return os.environ.get("UPDATE_TOKEN") or ""


def token_ok(supplied):
    want = update_token()
    return bool(want) and hmac.compare_digest(supplied.encode(), want.encode())


def csrf_issue():
    now = time.time()
    for k in [k for k, exp in _CSRF.items() if exp < now]:
        del _CSRF[k]
    t = secrets.token_urlsafe(24)
    _CSRF[t] = now + CSRF_TTL
    return t


def csrf_consume(t):
    """Single-use: valid once, before expiry."""
    exp = _CSRF.pop(t, 0)
    return exp >= time.time()


def read_post(h):
    """Parse a POST body, clamping Content-Length to [0, MAX_POST]. A negative or
    non-integer length must never reach rfile.read() — a negative reads unbounded
    on this single-threaded server (a no-auth memory/DoS lever). Module-level so
    the handler stand-in in the tests exercises this same path."""
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    n = max(0, min(n, MAX_POST))
    return parse_qs(h.rfile.read(n).decode(errors="replace"))


def kill_active():
    """Fail-CLOSED: the switch is off only if the flag is provably absent; any
    error other than "no such file" (e.g. unreadable dir) counts as armed."""
    try:
        os.stat(KILL_FILE)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def set_kill(on):
    if on:
        open(KILL_FILE, "w").close()
    elif kill_active():
        os.remove(KILL_FILE)


def stop_running_apply():
    """Best-effort SIGTERM of a busy apply (its PID is in the status file); the
    script's trap rolls back and marks it aborted. Only a *busy* status is
    trusted, so a stale pid from a finished run is never signalled."""
    if not apply_busy():
        return
    try:
        pid = int(read_update_status().get("pid"))
        if pid > 1:
            os.kill(pid, signal.SIGTERM)
    except (TypeError, ValueError, OSError):
        pass


def git(*args):
    try:
        r = subprocess.run(
            ["git", "-C", REPO, *args], capture_output=True, text=True, timeout=20
        )
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def incoming_commits():
    """(current_sha, [oneline commits in HEAD..origin/<ref>] or None if unknown)."""
    if time.time() - _FETCH_AT[0] > FETCH_EVERY:
        _FETCH_AT[0] = time.time()
        git("fetch", "origin")
    cur = git("rev-parse", "--short", "HEAD") or "?"
    out = git("log", "HEAD..origin/" + update_ref(), "--oneline")
    return cur, (None if out is None else out.splitlines())


def read_update_status():
    try:
        with open(STATUS_FILE) as f:
            return json.load(f)
    except Exception:
        return {"state": "idle", "step": "", "detail": "", "ts": 0}


def apply_busy():
    st = read_update_status()
    return (
        st.get("state") in BUSY_STATES and time.time() - st.get("ts", 0) < BUSY_MAX_AGE
    )


def write_status(state, detail=""):
    os.makedirs(CACHE, exist_ok=True)
    with open(STATUS_FILE, "w") as f:
        json.dump(
            {"state": state, "step": "", "detail": detail, "ts": int(time.time())}, f
        )


def spawn_apply():
    """Copy the script aside (a pull may overwrite the original mid-run) and run
    the copy fully detached — it restarts this very process."""
    write_status("starting")
    shutil.copyfile(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "apply-update.sh"),
        APPLY_COPY,
    )
    os.chmod(APPLY_COPY, 0o700)
    log = open(APPLY_LOG, "ab")
    subprocess.Popen(
        ["bash", APPLY_COPY],
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=log,
        start_new_session=True,
        env={**os.environ, "UPDATE_REF": update_ref(), "REPO": REPO},
    )


def rpc():
    return xmlrpc.client.ServerProxy(SUPERVISOR_RPC)


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "localhost"


def cpu_per_core():
    """[(label, pct)] per core, computed as the busy fraction since the last
    read. First call (no baseline) reports 0 for every core."""
    out = []
    try:
        for line in open("/proc/stat"):
            if not line.startswith("cpu") or line.startswith("cpu "):
                continue
            parts = line.split()
            name = parts[0]
            vals = list(map(int, parts[1:]))
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)  # idle + iowait
            total = sum(vals)
            pi, pt = _CPU_PREV.get(name, (0, 0))
            dt, di = total - pt, idle - pi
            pct = (100 * (dt - di) / dt) if dt > 0 and pt else 0.0
            _CPU_PREV[name] = (idle, total)
            out.append((name.replace("cpu", "c"), max(0.0, min(100.0, pct))))
    except Exception:
        pass
    return out


def meminfo():
    mi = {}
    try:
        for line in open("/proc/meminfo"):
            k, v, *_ = line.replace(":", "").split()
            mi[k] = int(v)  # kB
    except Exception:
        pass

    def gb(k):
        return mi.get(k, 0) / 1048576

    total = gb("MemTotal")
    avail = gb("MemAvailable") or gb("MemFree")
    sw_t = gb("SwapTotal")
    sw_f = gb("SwapFree")
    return {
        "mem_used": total - avail,
        "mem_total": total,
        "swap_used": sw_t - sw_f,
        "swap_total": sw_t,
    }


def loadavg():
    try:
        return open("/proc/loadavg").read().split()[:3]
    except Exception:
        return ["?", "?", "?"]


def procs():
    try:
        return rpc().supervisor.getAllProcessInfo()
    except Exception as e:
        return [
            {
                "name": "supervisor",
                "group": "",
                "statename": "UNREACHABLE",
                "description": str(e),
                "pid": 0,
                "start": 0,
                "now": 0,
            }
        ]


def proc_metrics(pid, uptime_s):
    if not pid:
        return None, None
    try:
        rss = int(open(f"/proc/{pid}/statm").read().split()[1]) * PAGESZ / 1048576
        stat = open(f"/proc/{pid}/stat").read()
        rest = stat[stat.rfind(")") + 2 :].split()
        cpu_s = (int(rest[11]) + int(rest[12])) / HZ
        pct = 100 * cpu_s / uptime_s if uptime_s > 0 else 0.0
        return rss, pct
    except Exception:
        return None, None


def fmt_uptime(s):
    s = int(s)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h{s % 3600 // 60:02d}m"
    return f"{s // 86400}d{s % 86400 // 3600:02d}h"


def bar_color(pct):
    return "var(--ok)" if pct < 50 else ("var(--warn)" if pct < 80 else "var(--bad)")


HEAD = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{title}</title>
<style>
:root{{--bg:#0f172a;--surface:#161e33;--surface2:#1e2740;--fg:#f1f5f9;--muted:#94a3b8;
 --border:rgba(255,255,255,.09);--accent:#6366f1;--amber:#d97706;
 --ok:#22c55e;--warn:#f59e0b;--bad:#ef4444;--track:rgba(255,255,255,.08);
 --s1:8px;--s2:12px;--s3:16px;--s4:24px;--r:14px}}
@media(prefers-color-scheme:light){{:root:not([data-theme=dark]){{--bg:#f1f5f9;--surface:#fff;
 --surface2:#f8fafc;--fg:#0f172a;--muted:#64748b;--border:rgba(15,23,42,.1);
 --track:rgba(15,23,42,.08)}}}}
*{{box-sizing:border-box;-webkit-tap-highlight-color:transparent}}
body{{margin:0;background:var(--bg);color:var(--fg);
 font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,system-ui,sans-serif;
 padding:max(var(--s3),env(safe-area-inset-top)) var(--s3) calc(var(--s4)+env(safe-area-inset-bottom))}}
.wrap{{max-width:680px;margin:0 auto}}
.top{{display:flex;align-items:baseline;justify-content:space-between;gap:var(--s2);margin-bottom:2px}}
h1{{font-size:19px;margin:0;letter-spacing:-.02em;font-weight:700}}
.sub{{color:var(--muted);font-size:12px;margin:0 0 var(--s3)}}
.live{{display:inline-flex;align-items:center;gap:6px;color:var(--muted);font-size:11px}}
.live i{{width:7px;height:7px;border-radius:50%;background:var(--ok);display:inline-block;
 animation:pulse 2s infinite}}
@keyframes pulse{{0%,100%{{opacity:1}}50%{{opacity:.3}}}}
@media(prefers-reduced-motion:reduce){{.live i{{animation:none}}}}
.row2{{display:flex;gap:var(--s2);margin-bottom:var(--s2);align-items:stretch}}
.row2>.panel{{flex:1 1 0;min-width:0;margin-bottom:0}}
.panel{{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);
 padding:var(--s3);margin-bottom:var(--s2)}}
.ptitle{{font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);
 margin:0 0 var(--s2);font-weight:600}}
.meters{{display:flex;flex-direction:column;gap:var(--s3)}}
.meter .mlabel{{display:flex;flex-direction:column;gap:2px;font-size:13px;margin-bottom:6px}}
.meter .mlabel b{{font-weight:600}} .meter .mv{{color:var(--muted);font-size:11.5px}}
.track{{height:9px;background:var(--track);border-radius:6px;overflow:hidden}}
.fill{{height:100%;border-radius:6px;transition:width .4s ease}}
.die{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:4px;padding:6px;
 background:var(--bg);border:1px solid var(--border);border-radius:9px}}
.ctile{{position:relative;overflow:hidden;min-width:0;height:40px;border-radius:6px;
 border:1px solid var(--border);background:var(--surface2);
 display:flex;flex-direction:column;align-items:center;justify-content:center;gap:0;
 font-variant-numeric:tabular-nums}}
.ctile .cfillv{{position:absolute;left:0;right:0;bottom:0;opacity:.30;transition:height .4s ease}}
.ctile .ci{{position:relative;z-index:1;font-size:8px;font-weight:600;color:var(--muted);
 line-height:1.1}}
.ctile .cp{{position:relative;z-index:1;font-size:11px;font-weight:700;color:var(--fg);
 line-height:1.2;white-space:nowrap}}
.grid{{display:flex;flex-direction:column;gap:var(--s1)}}
.card{{display:flex;align-items:center;gap:var(--s2);background:var(--surface);
 border:1px solid var(--border);border-radius:12px;padding:10px var(--s2)}}
.dot{{flex:0 0 auto;width:9px;height:9px;border-radius:50%;align-self:flex-start;margin-top:5px}}
.dot.up{{animation:pulse 2.5s infinite}}
.meta{{flex:1 1 auto;min-width:0}}
.nrow{{display:flex;align-items:baseline;gap:7px;flex-wrap:wrap}}
.name{{font-weight:650;font-size:15px}}
.label{{color:var(--muted);font-size:12px}}
.stats{{color:var(--muted);font-size:11.5px;margin-top:2px;display:flex;gap:9px;flex-wrap:wrap;
 font-variant-numeric:tabular-nums}}
.stats b{{color:var(--fg);font-weight:600}}
.actions{{flex:0 0 auto;display:flex;flex-direction:row;gap:6px}}
.btn{{display:inline-flex;align-items:center;justify-content:center;gap:3px;text-decoration:none;
 font-weight:600;font-size:13px;padding:7px 11px;border-radius:8px;min-height:36px;white-space:nowrap;
 transition:filter .15s,background .15s}}
.open{{background:var(--accent);color:#fff}}.open .port{{opacity:.7;font-weight:500;font-size:10px}}
.logs{{background:var(--surface2);color:var(--fg);border:1px solid var(--border);font-weight:500}}
.btn:hover{{filter:brightness(1.08)}}.btn:active{{filter:brightness(.9)}}
.foot{{margin-top:var(--s3);color:var(--muted);font-size:12px;text-align:center}}
.foot a{{color:var(--accent);text-decoration:none}}
pre{{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);padding:var(--s2);
 overflow:auto;font:12px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;
 white-space:pre-wrap;word-break:break-word;max-height:68vh}}
.tabs{{display:flex;gap:var(--s1);margin:0 0 var(--s2)}}
.tab{{padding:8px 14px;border-radius:9px;border:1px solid var(--border);text-decoration:none;
 color:var(--fg);font-size:13px;min-height:40px;display:inline-flex;align-items:center}}
.tab.on{{background:var(--accent);color:#fff;border-color:var(--accent)}}
.cap{{display:flex;align-items:center;justify-content:space-between;gap:var(--s2)}}
.cap form{{margin:0}}.cap button{{border:0;font:inherit;cursor:pointer}}
.warn{{color:var(--warn)}}.bad{{color:var(--bad)}}.ok{{color:var(--ok)}}
.panel input{{width:100%;padding:10px;margin:var(--s1) 0;border-radius:8px;border:1px solid var(--border);
 background:var(--surface2);color:var(--fg);font:inherit}}
.back{{color:var(--accent);text-decoration:none;font-size:13px}}
</style></head><body><div class="wrap">"""

REFRESH = "<script>setTimeout(()=>location.reload(),5000)</script>"


def meter(label, used, total, unit="GB"):
    pct = (100 * used / total) if total else 0
    return (
        f'<div class="meter"><div class="mlabel"><b>{label}</b>'
        f'<span class="mv">{used:.1f} / {total:.1f} {unit} · {pct:.0f}%</span></div>'
        f'<div class="track"><div class="fill" style="width:{pct:.0f}%;'
        f'background:{bar_color(pct)}"></div></div></div>'
    )


def render_index(host):
    host = html.escape(host)  # from the Host header: escape once, used in links below
    cores = cpu_per_core()
    mi = meminfo()
    la = loadavg()
    # system panel: mem + swap meters
    meters = meter("Memory", mi["mem_used"], mi["mem_total"])
    if mi["swap_total"]:
        meters += meter("Swap", mi["swap_used"], mi["swap_total"])
    # cpu cores: a 4x2 grid of core tiles — a stylised CPU die. Each tile fills
    # from the bottom by load, tinted green idle / amber active / red busy.
    core_tiles = []
    for n, p in cores:
        core_tiles.append(
            f'<div class="ctile"><div class="cfillv" style="height:{p:.0f}%;'
            f'background:{bar_color(p)}"></div>'
            f'<div class="ci">{html.escape(n)}</div><div class="cp">{p:.0f}%</div></div>'
        )
    core_cells = "".join(core_tiles) or '<div class="label">no per-core data</div>'
    # services
    cards = []
    for p in procs():
        name = p.get("name", "?")
        state = p.get("statename", "?")
        grp = p.get("group", "")
        full = f"{grp}:{name}" if grp else name
        up = state == "RUNNING"
        uptime = (p.get("now", 0) - p.get("start", 0)) if up else 0
        rss, cpu = proc_metrics(p.get("pid", 0), uptime) if up else (None, None)
        port, label = LINKS.get(name, (None, ""))
        dot = (
            "var(--ok)"
            if up
            else ("var(--warn)" if state in ("STARTING", "BACKOFF") else "var(--bad)")
        )
        chips = [html.escape(state)]
        if up:
            chips = [f"up <b>{fmt_uptime(uptime)}</b>"]
            if rss is not None:
                chips.append(f"mem <b>{rss:.0f}MB</b>")
            if cpu is not None:
                chips.append(f"cpu <b>{cpu:.0f}%</b>")
        stats = "".join(f"<span>{c}</span>" for c in chips)
        openb = (
            (
                f'<a class="btn open" href="http://{host}:{port}/" target="_blank" '
                f'rel="noopener">Open<span class="port">:{port}</span></a>'
            )
            if port
            else ""
        )
        logsb = f'<a class="btn logs" href="/logs?svc={html.escape(full)}">Logs</a>'
        cls = "dot up" if up else "dot"
        cards.append(f'''<div class="card"><span class="{cls}" style="background:{dot}"></span>
          <div class="meta"><div class="nrow"><span class="name">{html.escape(name)}</span>
            <span class="label">{html.escape(label)}</span></div>
            <div class="stats">{stats}</div></div>
          <div class="actions">{openb}{logsb}</div></div>''')
    return (
        HEAD.format(title="Phone Server Gateway")
        + '<div class="top"><h1>Phone Gateway</h1>'
        + '<span class="live"><i></i>live · 5s</span></div>'
        + f'<p class="sub">telegram-automation · {host}</p>'
        + '<div class="row2">'
        + f'<div class="panel"><p class="ptitle">System</p><div class="meters">{meters}</div>'
        + '<p class="ptitle" style="margin:var(--s3) 0 0;text-transform:none;letter-spacing:0">'
        + f'load <b style="color:var(--fg)">{" ".join(la)}</b></p></div>'
        + f'<div class="panel"><p class="ptitle">CPU · {len(cores)} cores</p>'
        + f'<div class="die">{core_cells}</div></div>'
        + "</div>"
        + '<div class="panel cap"><div><p class="ptitle" style="margin:0">Battery</p>'
        + f"<b>{'FULL CHARGE' if os.path.exists(charge_flag()) else 'CAPPED @80%'}</b></div>"
        + f'<form method="post" action="/charge"><input type="hidden" name="csrf" value="{csrf_issue()}">'
        + '<button class="btn logs" type="submit">'
        + f"{'Cap at 80%' if os.path.exists(charge_flag()) else 'Allow 100%'}</button></form></div>"
        + '<div class="panel cap"><div><p class="ptitle" style="margin:0">Code</p>'
        + '<b>Updates</b></div><a class="btn logs" href="/?tab=updates">Open</a></div>'
        + f'<div class="panel"><p class="ptitle">Services</p><div class="grid">{"".join(cards)}</div></div>'
        + '<p class="foot">supervisor control · '
        + f'<a href="http://{host}:{SUPERVISOR_PORT}/" target="_blank" rel="noopener">:{SUPERVISOR_PORT}</a></p>'
        + "</div>"
        + REFRESH
        + "</body></html>"
    )


def render_updates(confirm=False):
    cur, inc = incoming_commits()
    st = read_update_status()
    state = st.get("state", "idle")
    cls = (
        "ok"
        if state == "success"
        else ("bad" if state in ("rolled-back", "failed", "aborted") else "warn")
    )
    pid = (
        f" · pid {st['pid']}"
        if apply_busy() and str(st.get("pid", "")).isdigit()
        else ""
    )
    status = (
        f'<div class="panel"><p class="ptitle">Status</p><b class="{cls}">{html.escape(state)}</b> '
        f'<span class="label">{html.escape(st.get("detail", ""))}{pid}</span></div>'
    )
    if inc is None:
        listing = '<p class="label">could not reach origin (no network or no git checkout)</p>'
    elif not inc:
        listing = "<p>up to date</p>"
    else:
        listing = "<pre>" + html.escape("\n".join(inc)) + "</pre>"
    if kill_active():
        # re-enabling is the privileged direction: token + CSRF (see do_update_kill)
        action = (
            '<form method="post" action="/update-kill"><p class="bad"><b>&#9940; UPDATES DISABLED '
            '(kill switch)</b></p><input type="hidden" name="action" value="disarm">'
            f'<input type="hidden" name="csrf" value="{csrf_issue()}">'
            '<input type="password" name="token" placeholder="update token" autocomplete="off" required>'
            '<button class="btn logs" type="submit">Re-enable updates</button></form>'
        )
    elif not update_token():
        action = '<p class="label">updates disabled: UPDATE_TOKEN is not set</p>'
    elif apply_busy():
        action = '<p class="label">update in progress</p>'
    elif confirm:
        action = (
            '<form method="post" action="/update"><p class="warn">Pull and restart the whole stack?</p>'
            f'<input type="hidden" name="csrf" value="{csrf_issue()}">'
            '<input type="hidden" name="confirm" value="yes">'
            '<input type="password" name="token" placeholder="update token" autocomplete="off" required>'
            '<button class="btn open" type="submit">Confirm pull &amp; apply</button> '
            '<a class="btn logs" href="/?tab=updates">Cancel</a></form>'
        )
    else:
        action = '<a class="btn open" href="/?tab=updates&amp;confirm=1">Pull &amp; apply</a>'
    if not kill_active():
        # arming is always safe (it only disables): CSRF only, no token
        action += (
            '<form method="post" action="/update-kill" style="margin-top:var(--s2)">'
            '<input type="hidden" name="action" value="arm">'
            f'<input type="hidden" name="csrf" value="{csrf_issue()}">'
            '<button class="btn logs" type="submit">&#9940; Kill switch: disable updates</button></form>'
        )
    return (
        HEAD.format(title="Phone Updates")
        + '<a class="back" href="/">&larr; dashboard</a>'
        + '<div class="top" style="margin-top:10px"><h1>Updates</h1>'
        + '<span class="live"><i></i>live · 5s</span></div>'
        + f'<p class="sub">at {html.escape(cur)} · tracking origin/{html.escape(update_ref())}</p>'
        + status
        + f'<div class="panel"><p class="ptitle">Incoming commits</p>{listing}{action}</div>'
        + ("" if confirm else REFRESH)
        + "</div></body></html>"
    )


def read_log(full, which, nbytes=16000):
    try:
        fn = (
            rpc().supervisor.readProcessStderrLog
            if which == "err"
            else rpc().supervisor.readProcessStdoutLog
        )
        return fn(full, -nbytes, 0) or "(log empty)"
    except Exception as e:
        return f"(could not read log: {e})"


def render_logs(full, which):
    which = "out" if which == "out" else "err"
    txt = read_log(full, which)

    def tab(w, lbl):
        return (
            f'<a class="tab{" on" if w == which else ""}" '
            f'href="/logs?svc={html.escape(full)}&s={w}">{lbl}</a>'
        )

    return (
        HEAD.format(title=f"logs · {html.escape(full)}")
        + '<a class="back" href="/">&larr; dashboard</a>'
        + f'<div class="top" style="margin-top:10px"><h1>{html.escape(full)}</h1>'
        + '<span class="live"><i></i>5s</span></div>'
        + '<p class="sub">last 16KB of supervisor-captured output</p>'
        + f'<div class="tabs">{tab("err", "stderr")}{tab("out", "stdout")}</div>'
        + f'<pre id="log">{html.escape(txt)}</pre>'
        + '<script>const p=document.getElementById("log");p.scrollTop=p.scrollHeight;'
        + "setTimeout(()=>location.reload(),5000)</script></body></html>"
    )


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip(
            "[]"
        ) or lan_ip()
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if q.get("tab") == ["updates"]:
            body = render_updates(confirm=q.get("confirm") == ["1"])
        elif u.path == "/logs" and q.get("svc"):
            body = render_logs(q["svc"][0], (q.get("s") or ["err"])[0])
        else:
            body = render_index(host)
        out = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def reply(self, code, text=""):
        out = text.encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_update_kill(self):
        """Arm/disarm the kill switch. Asymmetric on purpose: ARMING only ever
        disables the updater, so CSRF alone suffices (anyone on the tailnet can
        hit stop). DISARMING re-enables remote code execution, so it needs the
        UPDATE_TOKEN too. Both checks always run (uniform 403)."""
        f = read_post(self)

        def field(k):
            return (f.get(k) or [""])[0]

        csrf = csrf_consume(field("csrf"))
        arm = field("action") == "arm"
        # anything but an explicit "arm" is treated as the privileged disarm
        ok = csrf and (arm or token_ok(field("token")))
        if not ok:
            time.sleep(1)
            return self.reply(403, "forbidden")
        if arm:
            set_kill(True)
            stop_running_apply()
        else:
            set_kill(False)
        self.send_response(303)
        self.send_header("Location", "/?tab=updates")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_update(self):
        if kill_active():  # first, before any auth work or spawn
            return self.reply(403, "updates disabled (kill switch)")
        f = read_post(self)

        def field(k):
            return (f.get(k) or [""])[0]

        # every check runs, so a failure does not reveal which one failed
        ok = [
            token_ok(field("token")),
            csrf_consume(field("csrf")),
            field("confirm") == "yes",
        ]
        if not all(ok):
            time.sleep(1)  # single-threaded server: throttles token guessing
            return self.reply(403, "forbidden")
        if apply_busy():
            return self.reply(409, "update already running")
        spawn_apply()
        self.send_response(303)
        self.send_header("Location", "/?tab=updates")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/update":
            return self.do_update()
        if path == "/update-kill":
            return self.do_update_kill()
        if path == "/charge":
            # CSRF only (not the full token+confirm of /update): the battery
            # toggle is a low-impact local policy flip, but it IS a mutating
            # network route, so it must not be blind-POSTable cross-site
            # (coding-standards.md: every mutating route needs D348 auth; this
            # is the deliberate minimum for /charge).
            f = read_post(self)
            if not csrf_consume((f.get("csrf") or [""])[0]):
                time.sleep(1)
                return self.reply(403, "forbidden")
            toggle_charge_flag()
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("0.0.0.0", PORT), H) as srv:
        print(f"gateway on :{PORT}", flush=True)
        srv.serve_forever()
