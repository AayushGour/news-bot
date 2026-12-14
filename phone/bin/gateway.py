#!/usr/bin/env python3
"""Central gateway: a mobile-first, four-page server console. Stdlib only.

Pages: / (dashboard), /updates, /settings, /config (.env editor: every key, secrets
masked until revealed, writes need the portal password again), plus /logs?svc= as a
child of the dashboard.
The dashboard shows, for the phone running the telegram-automation stack:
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
import re
import socketserver
import xmlrpc.client
import html
import socket
import os
import hmac
import json
import shutil
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import quote, urlparse, parse_qs

REPO = os.environ.get("NEWS_BOT_REPO") or os.path.join(
    os.path.expanduser("~"), "news-bot"
)
# The shared login module lives in the repo (pipeline/web_auth.py, stdlib only, and
# pipeline/__init__ is empty). This file is installed to ~/bin, so look in the repo
# first, then next to a checkout (tests, running from the tree).
for _src in (
    os.path.join(REPO, "src"),
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"),
):
    if os.path.isfile(os.path.join(_src, "pipeline", "web_auth.py")):
        sys.path.insert(0, _src)
        break
from pipeline import env_file, web_auth  # noqa: E402

SUPERVISOR_PORT = 9001
SUPERVISOR_HOST = f"127.0.0.1:{SUPERVISOR_PORT}"
PORT = 8900
#: Loopback by default. In tailscaled userspace mode tailnet connections to
#: <phone-100.x>:8900 are forwarded to 127.0.0.1:8900, so the tailnet still reaches
#: it while the home Wi-Fi no longer does. Override with GATEWAY_HOST.
BIND_HOST = os.environ.get("GATEWAY_HOST") or "127.0.0.1"
HZ = os.sysconf("SC_CLK_TCK") or 100
PAGESZ = os.sysconf("SC_PAGE_SIZE") or 4096
LINKS = {
    "dashboard": (8770, "pipeline dashboard"),
    "searxng": (8080, "search (searxng)"),
    "openserp": (7000, "search fallback"),
    "app": (None, "telegram worker"),
    "gateway": (PORT, "this page"),
}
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
#: /config/* bodies carry a value of up to env_file.VALUE_MAX chars (x12 percent-encoded);
#: anything bigger is refused (413) rather than truncated into a wrong value.
ENV_POST_MAX = 65536
#: manual/dashboard kill switch. Also settable by hand: `touch ~/.update-kill`.
KILL_FILE = os.path.join(os.path.expanduser("~"), ".update-kill")
#: Single-use form tokens (login + every mutating form). Shared implementation.
CSRF = web_auth.CsrfStore(ttl=CSRF_TTL)
_CSRF = CSRF.tokens
#: Password login. Fail closed: no/malformed DASHBOARD_PASSWORD_HASH = notice only.
AUTH = web_auth.Auth(os.environ.get(web_auth.HASH_ENV, ""), cookie_name="gw_sid")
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
    return CSRF.issue()


def csrf_consume(t):
    """Single-use: valid once, before expiry."""
    return CSRF.consume(t)


def read_post(h, limit=MAX_POST):
    """Parse a POST body, clamping Content-Length to [0, limit]. A negative or
    non-integer length must never reach rfile.read() — a negative reads unbounded
    on this single-threaded server (a no-auth memory/DoS lever). Module-level so
    the handler stand-in in the tests exercises this same path."""
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    n = max(0, min(n, limit))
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


def supervisor_rpc_url():
    """supervisord's XML-RPC URL; carries basic-auth credentials when SUPERVISOR_USER
    and SUPERVISOR_PASSWORD are both set (unset = no auth, as before)."""
    user = os.environ.get("SUPERVISOR_USER") or ""
    pw = os.environ.get("SUPERVISOR_PASSWORD") or ""
    auth = f"{quote(user, safe='')}:{quote(pw, safe='')}@" if user and pw else ""
    return f"http://{auth}{SUPERVISOR_HOST}/RPC2"


def rpc():
    return xmlrpc.client.ServerProxy(supervisor_rpc_url())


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
                "description": type(e).__name__,  # never str(e): a 401 text carries user:password@host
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


# ---------------------------------------------------------------- chrome / CSS
NAV = (  # (path, label, svg path d) -- 24x24 stroke icons, no assets
    ("/", "Dashboard", "M3 12l9-8 9 8M5 10v10h5v-6h4v6h5V10"),
    ("/updates", "Updates", "M12 3v12m0 0l-4-4m4 4l4-4M4 20h16"),
    ("/settings", "Settings", "M4 7h10M18 7h2M4 17h2M10 17h10M14 4v6M6 14v6"),
    (
        "/config",
        "Config",
        "M7 4h10a1 1 0 011 1v14a1 1 0 01-1 1H7a1 1 0 01-1-1V5a1 1 0 011-1zM9 9h6M9 13h6",
    ),
)

# Plain string (never str.format), so braces are single.
CSS = """
:root{--bg:#0f172a;--surface:#161e33;--surface2:#1e2740;--fg:#f1f5f9;--muted:#94a3b8;
 --border:rgba(255,255,255,.09);--accent:#6366f1;--accent-strong:#4f46e5;--accent-text:#a5b4fc;
 --ok:#22c55e;--warn:#f59e0b;--bad:#ef4444;--track:rgba(255,255,255,.08);
 --ok-t:#22c55e;--warn-t:#f59e0b;--bad-t:#f87171;
 --s1:8px;--s2:12px;--s3:16px;--s4:24px;--r:14px;--nav-h:60px;--tap:44px}
@media(prefers-color-scheme:light){:root:not([data-theme=dark]){--bg:#f1f5f9;--surface:#fff;
 --surface2:#f8fafc;--fg:#0f172a;--muted:#566377;--border:rgba(15,23,42,.12);
 --track:rgba(15,23,42,.08);--accent-text:#4f46e5;--ok-t:#15803d;--warn-t:#b45309;--bad-t:#b91c1c}}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:var(--bg);color:var(--fg);
 font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,system-ui,sans-serif;
 padding:max(var(--s3),env(safe-area-inset-top)) var(--s3)
  calc(var(--nav-h) + var(--s4) + env(safe-area-inset-bottom))}
.wrap{max-width:680px;margin:0 auto}
.skip{position:absolute;left:-999px;top:0;background:var(--accent-strong);color:#fff;padding:var(--s2);z-index:20}
.skip:focus{left:var(--s2);top:var(--s2)}
:focus-visible{outline:3px solid var(--accent-text);outline-offset:2px;border-radius:6px}
.nav{position:fixed;left:0;right:0;bottom:0;z-index:10;display:flex;background:var(--surface);
 border-top:1px solid var(--border);padding-bottom:env(safe-area-inset-bottom)}
.nav a{flex:1;min-height:var(--nav-h);display:flex;flex-direction:column;align-items:center;
 justify-content:center;gap:2px;color:var(--muted);text-decoration:none;font-size:11px;font-weight:600}
.nav svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.nav a[aria-current=page]{color:var(--accent-text);box-shadow:inset 0 3px 0 var(--accent)}
@media(min-width:720px){
 body{padding-bottom:var(--s4);padding-top:calc(var(--nav-h) + var(--s3))}
 .nav{top:0;bottom:auto;border-top:0;border-bottom:1px solid var(--border);padding:0 max(var(--s3),calc(50% - 340px))}
 .nav a{flex:0 0 auto;flex-direction:row;gap:var(--s1);padding:0 var(--s3);font-size:14px;min-height:var(--nav-h)}
 .nav a[aria-current=page]{box-shadow:inset 0 -3px 0 var(--accent)}}
.top{display:flex;align-items:baseline;justify-content:space-between;gap:var(--s2);margin-bottom:2px}
h1{font-size:19px;margin:0;letter-spacing:-.02em;font-weight:700}
.sub{color:var(--muted);font-size:12px;margin:0 0 var(--s3)}
.live{display:inline-flex;align-items:center;gap:6px;color:var(--muted);font-size:11px}
.live i{width:7px;height:7px;border-radius:50%;background:var(--ok);display:inline-block;animation:pulse 2s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.3}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
.panel{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);padding:var(--s3);margin-bottom:var(--s2)}
.ptitle{font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);margin:0 0 var(--s2);font-weight:600}
.row2{display:flex;gap:var(--s2);margin-bottom:var(--s2);align-items:stretch}
.row2>.panel{flex:1 1 0;min-width:0;margin-bottom:0}
@media(max-width:380px){.row2{flex-direction:column}}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:4px;text-decoration:none;font:inherit;
 font-weight:600;font-size:14px;padding:0 var(--s3);border-radius:10px;min-height:var(--tap);min-width:var(--tap);
 border:1px solid var(--border);background:var(--surface2);color:var(--fg);cursor:pointer;white-space:nowrap}
.btn.primary{background:var(--accent-strong);border-color:var(--accent-strong);color:#fff}
.btn.danger{background:transparent;border-color:var(--bad-t);color:var(--bad-t)}
.btn .port{opacity:.75;font-weight:500;font-size:11px}
.btn:active{filter:brightness(.9)}.btn[disabled]{opacity:.5;cursor:not-allowed}
.ok{color:var(--ok-t)}.warn{color:var(--warn-t)}.bad{color:var(--bad-t)}
.label{color:var(--muted);font-size:12px}
.setrow{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:var(--s3);
 padding:var(--s2) 0;border-top:1px solid var(--border)}.setrow:first-of-type{border-top:0}
.setrow form{margin:0}.setrow h3{margin:0;font-size:15px}.setrow p{margin:2px 0 var(--s1);color:var(--muted);font-size:12px}
.state{display:inline-block;font-size:11px;font-weight:700;letter-spacing:.04em;padding:2px 8px;border-radius:999px;
 border:1px solid currentColor}
.kv{display:grid;grid-template-columns:minmax(0,40%) minmax(0,1fr);gap:6px var(--s2);margin:0}
.kv dt{color:var(--muted);font-size:12px}.kv dd{margin:0;font:12.5px ui-monospace,Menlo,monospace;word-break:break-all}
.kv ol{margin:0;padding-left:var(--s3)}
.masked{color:var(--muted);letter-spacing:.1em}
.envrow{padding:var(--s2) 0;border-top:1px solid var(--border);min-width:0}
.envrow:first-of-type{border-top:0}
.ek{font:600 12.5px ui-monospace,Menlo,monospace;overflow-wrap:anywhere}
.ev{margin:2px 0 var(--s1);font:12.5px ui-monospace,Menlo,monospace;overflow-wrap:anywhere}
.ev ol{margin:0;padding-left:var(--s3)}
.ea{display:flex;flex-wrap:wrap;gap:var(--s1);align-items:flex-start}.ea form{margin:0}
details.ed:not([open]){flex:0 0 auto}details.ed[open]{flex:1 1 100%}
details.ed summary{list-style:none}details.ed summary::-webkit-details-marker{display:none}
details.ed form{margin-top:var(--s1)}
.steps{margin:0 0 var(--s2);padding-left:var(--s3);font-size:13px;color:var(--muted)}
.steps [aria-current=step]{color:var(--fg);font-weight:700}
input{width:100%;min-height:var(--tap);padding:0 var(--s2);margin:var(--s1) 0;border-radius:10px;
 border:1px solid var(--border);background:var(--surface2);color:var(--fg);font:inherit;font-size:16px}
pre{background:var(--surface);border:1px solid var(--border);border-radius:var(--r);padding:var(--s2);overflow:auto;
 font:12px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;word-break:break-word;max-height:68vh}
.meters{display:flex;flex-direction:column;gap:var(--s3)}
.meter .mlabel{display:flex;flex-direction:column;gap:2px;font-size:13px;margin-bottom:6px}
.meter .mlabel b{font-weight:600}.meter .mv{color:var(--muted);font-size:11.5px}
.track{height:9px;background:var(--track);border-radius:6px;overflow:hidden}
.fill{height:100%;border-radius:6px;transition:width .4s ease}
.die{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:4px;padding:6px;
 background:var(--bg);border:1px solid var(--border);border-radius:9px}
.ctile{position:relative;overflow:hidden;min-width:0;height:40px;border-radius:6px;
 border:1px solid var(--border);background:var(--surface2);
 display:flex;flex-direction:column;align-items:center;justify-content:center;gap:0;
 font-variant-numeric:tabular-nums}
.ctile .cfillv{position:absolute;left:0;right:0;bottom:0;opacity:.30;transition:height .4s ease}
.ctile .ci{position:relative;z-index:1;font-size:8px;font-weight:600;color:var(--muted);line-height:1.1}
.ctile .cp{position:relative;z-index:1;font-size:11px;font-weight:700;color:var(--fg);
 line-height:1.2;white-space:nowrap}
.grid{display:flex;flex-direction:column;gap:var(--s1)}
.card{display:flex;align-items:center;flex-wrap:wrap;gap:var(--s2);background:var(--surface);
 border:1px solid var(--border);border-radius:12px;padding:10px var(--s2)}
.dot{flex:0 0 auto;width:9px;height:9px;border-radius:50%;align-self:flex-start;margin-top:5px}
.dot.up{animation:pulse 2.5s infinite}
.meta{flex:1 1 140px;min-width:0}
.nrow{display:flex;align-items:baseline;gap:7px;flex-wrap:wrap}
.name{font-weight:650;font-size:15px}
.stats{color:var(--muted);font-size:11.5px;margin-top:2px;display:flex;gap:9px;flex-wrap:wrap;
 font-variant-numeric:tabular-nums}
.stats b{color:var(--fg);font-weight:600}
.actions{flex:0 0 auto;display:flex;flex-direction:row;gap:6px}
.foot{margin-top:var(--s3);color:var(--muted);font-size:12px;text-align:center}
.foot a,.back{color:var(--accent-text);text-decoration:none;font-size:13px;display:inline-flex;align-items:center;min-height:44px;min-width:44px}
.tabs{display:flex;gap:var(--s1);margin:0 0 var(--s2)}
.tab{padding:0 14px;border-radius:9px;border:1px solid var(--border);text-decoration:none;
 color:var(--fg);font-size:13px;min-height:var(--tap);display:inline-flex;align-items:center}
.tab.on{background:var(--accent-strong);color:#fff;border-color:var(--accent-strong)}
"""

# Tiny auto-refresh: only when a page asks; skips while the tab is hidden or an
# input is focused (a half-typed update token must survive).
REFRESH_JS = """<script>(function(ms){setInterval(function(){
if(document.hidden)return;var a=document.activeElement;
if(a&&/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName))return;location.reload()},ms)})(5000)</script>"""

#: POST redirect targets a form may ask for via a hidden `next` field. Allow-list
#: only: anything else falls back to the handler's default (no open redirect).
NEXT_ALLOWED = ("/updates", "/settings")
#: apply-update.sh in-progress states, in order, for the Updates stepper
STEPS = ("fetching", "syncing", "restarting", "health-checking")
FAIL_STATES = ("rolled-back", "failed", "aborted")

# /config: known keys, grouped for display. EVERY key in .env is listed; those not
# named here go under "Other". kind: text/url = shown verbatim, list = ordered csv,
# secret = masked until revealed (the value is never in the HTML before that). Any key
# named like a credential, or a value with URL credentials, is masked too (is_secret).
CONFIG_KEYS = (
    (
        "LLM",
        (
            ("LLM_PROVIDER", "text"),
            ("LLM_PROVIDER_CHEAP", "text"),
            ("LLM_PROVIDER_GOOD", "text"),
            ("LLM_PROVIDER_VISION", "text"),
            ("FALLBACK_TO_LOCAL", "text"),
            ("VISION_OPTIONAL", "text"),
            ("LOCAL_VISION_URL", "url"),
            ("OLLAMA_HOST", "url"),
        ),
    ),
    (
        "Model rotation (tried in order)",
        (
            ("OPENROUTER_MODELS_CHEAP", "list"),
            ("OPENROUTER_MODELS_GOOD", "list"),
            ("OPENROUTER_MODELS_VISION", "list"),
        ),
    ),
    (
        "Pipeline",
        (
            ("TRIAGE_THRESHOLD", "text"),
            ("RESEARCH_CONCURRENCY", "text"),
            ("VERIFY", "text"),
            ("REVISE_ENABLED", "text"),
            ("FEW_SHOT_EXAMPLES", "text"),
            ("DRY_RUN", "text"),
        ),
    ),
    (
        "Retention",
        (
            ("RETENTION_ENABLED", "text"),
            ("RETENTION_DRY_RUN", "text"),
            ("AWAITING_APPROVAL_MAX_DAYS", "text"),
            ("TERMINAL_MEDIA_GRACE_DAYS", "text"),
            ("FAILED_MEDIA_GRACE_DAYS", "text"),
            ("CLEANUP_INTERVAL_S", "text"),
        ),
    ),
    (
        "Publishing / media",
        (
            ("THEME", "text"),
            ("HANDLE", "text"),
            ("S3_ENDPOINT", "url"),
            ("R2_BUCKET", "text"),
            ("R2_PUBLIC_BASE", "url"),
        ),
    ),
    (
        "Secrets (masked)",
        (
            ("OPENROUTER_API_KEY", "secret"),
            ("TELEGRAM_BOT_TOKEN", "secret"),
            ("TELEGRAM_API_HASH", "secret"),
            ("R2_ACCESS_KEY", "secret"),
            ("R2_SECRET_KEY", "secret"),
            ("IG_ACCESS_TOKEN", "secret"),
            ("REDDIT_CLIENT_SECRET", "secret"),
            ("UPDATE_TOKEN", "secret"),
        ),
    ),
)
CONFIG_KIND = {k: kind for _, keys in CONFIG_KEYS for k, kind in keys}
CONFIG_TEXT_MAX = 200
SECRET_NAME = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASS|HASH|CREDENTIAL|PRIVATE|AUTH|DSN|WEBHOOK|COOKIE|SESSION)(_|$)",
    re.I,
)
#: URL userinfo or query string: may carry credentials, so the value is masked
URL_SECRET = re.compile(r"://[^/\s?]*@|://\S*\?")
#: never editable, deletable or revealable here (it guards this very login)
PROTECTED_KEYS = frozenset(
    {web_auth.HASH_ENV, "SUPERVISOR_USER", "SUPERVISOR_PASSWORD"}
)
STACK_GROUP = "stack"
#: programs that read app config from .env; gateway is restarted last, by itself
RESTART_PROGRAMS = ("app", "dashboard", "mediaproxy")
CONFIG_PATH = "/config"
CFG_SAVE, CFG_DELETE, CFG_REVEAL, CFG_RESTART = (
    f"{CONFIG_PATH}/{a}" for a in ("save", "delete", "reveal", "restart")
)
BACKUP_NAME_RE = re.compile(r"\.env\.bak-[0-9TZ-]+")
MSG_NOT_FOUND = "Config file not found at {}"
MSG_RESTARTING = "Restarting app, dashboard and mediaproxy, then this gateway. Reload in about 15 seconds and log in again."


def nav(active):
    items = "".join(
        f'<a href="{p}"' + (' aria-current="page"' if p == active else "") + ">"
        f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="{d}"/></svg>{lbl}</a>'
        for p, lbl, d in NAV
    )
    return f'<nav class="nav" aria-label="Main">{items}</nav>'


#: Session id of the request being served (set by H.authed). The server is
#: single-threaded, so one slot is safe; None = no logout form (e.g. tests).
_SID = [None]


def logout_form():
    sid = _SID[0]
    if not sid:
        return ""
    return (
        f'<form class="foot" method="post" action="{web_auth.LOGOUT_PATH}">'
        f'<input type="hidden" name="csrf" value="{AUTH.session_csrf(sid)}">'
        '<button class="btn" type="submit">Log out</button></form>'
    )


def page(title, active, body, *, heading=None, sub="", refresh=False):
    """The ONLY place a full document is emitted. `body` and `sub` are trusted,
    pre-escaped HTML; `title`/`heading` are escaped here."""
    h = html.escape(heading or title)
    live = '<span class="live"><i></i>live &middot; 5s</span>' if refresh else ""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
        '<meta name="color-scheme" content="dark light"><link rel="icon" href="data:,">'
        f"<title>{html.escape(title)} &middot; Phone Gateway</title><style>{CSS}</style></head><body>"
        '<a class="skip" href="#main">Skip to content</a>'
        f'{nav(active)}<main id="main" class="wrap">'
        f'<div class="top"><h1>{h}</h1>{live}</div><p class="sub">{sub}</p>{body}{logout_form()}</main>'
        + (REFRESH_JS if refresh else "")
        + "</body></html>"
    )


def meter(label, used, total, unit="GB"):
    pct = (100 * used / total) if total else 0
    return (
        f'<div class="meter"><div class="mlabel"><b>{label}</b>'
        f'<span class="mv">{used:.1f} / {total:.1f} {unit} · {pct:.0f}%</span></div>'
        f'<div class="track"><div class="fill" style="width:{pct:.0f}%;'
        f'background:{bar_color(pct)}"></div></div></div>'
    )


def service_card(p, host):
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
    # state is always text, never colour alone
    chips = [
        f'<b class="{"warn" if dot == "var(--warn)" else "bad"}">{html.escape(state)}</b>'
    ]
    if up:
        chips = [f"up <b>{fmt_uptime(uptime)}</b>"]
        if rss is not None:
            chips.append(f"mem <b>{rss:.0f}MB</b>")
        if cpu is not None:
            chips.append(f"cpu <b>{cpu:.0f}%</b>")
    stats = "".join(f"<span>{c}</span>" for c in chips)
    openb = (
        (
            f'<a class="btn primary" href="http://{host}:{port}/" target="_blank" '
            f'rel="noopener">Open<span class="port">:{port}</span></a>'
        )
        if port
        else ""
    )
    logsb = f'<a class="btn" href="/logs?svc={html.escape(full)}">Logs</a>'
    return f'''<div class="card"><span class="{"dot up" if up else "dot"}" style="background:{dot}"></span>
      <div class="meta"><div class="nrow"><span class="name">{html.escape(name)}</span>
        <span class="label">{html.escape(label)}</span></div>
        <div class="stats">{stats}</div></div>
      <div class="actions">{openb}{logsb}</div></div>'''


def render_index(host):
    host = html.escape(host)  # from the Host header: escape once, used in links below
    cores = cpu_per_core()
    mi = meminfo()
    la = loadavg()
    meters = meter("Memory", mi["mem_used"], mi["mem_total"])
    if mi["swap_total"]:
        meters += meter("Swap", mi["swap_used"], mi["swap_total"])
    # cpu cores: a stylised CPU die. Each tile fills from the bottom by load.
    core_tiles = [
        f'<div class="ctile"><div class="cfillv" style="height:{p:.0f}%;'
        f'background:{bar_color(p)}"></div>'
        f'<div class="ci">{html.escape(n)}</div><div class="cp">{p:.0f}%</div></div>'
        for n, p in cores
    ]
    core_cells = "".join(core_tiles) or '<div class="label">no per-core data</div>'
    plist = procs()
    if any(p.get("statename") == "UNREACHABLE" for p in plist):
        services = (
            '<p class="bad"><b>Supervisor not reachable.</b></p>'
            '<p class="label">Service status is unavailable until supervisord '
            'answers. This page retries every 5s.</p><a class="btn" href="/">Retry now</a>'
        )
    else:
        services = (
            f'<div class="grid">{"".join(service_card(p, host) for p in plist)}</div>'
        )
    body = (
        '<div class="row2">'
        f'<div class="panel"><p class="ptitle">System</p><div class="meters">{meters}</div>'
        '<p class="ptitle" style="margin:var(--s3) 0 0;text-transform:none;letter-spacing:0">'
        f'load <b style="color:var(--fg)">{" ".join(map(html.escape, la))}</b></p></div>'
        f'<div class="panel"><p class="ptitle">CPU · {len(cores)} cores</p>'
        f'<div class="die">{core_cells}</div></div></div>'
        f'<div class="panel"><p class="ptitle">Services</p>{services}</div>'
        '<p class="foot">supervisor control · '
        f'<a href="http://{host}:{SUPERVISOR_PORT}/" target="_blank" rel="noopener">:{SUPERVISOR_PORT}</a></p>'
    )
    return page(
        "Dashboard",
        "/",
        body,
        sub=f"telegram-automation · {host}",
        refresh=True,
    )


def kill_control(next_path):
    """The kill-switch form for the CURRENT state, shared by Updates + Settings.
    Both post to /update-kill; `next` (allow-listed) picks where to land."""
    nxt = f'<input type="hidden" name="next" value="{html.escape(next_path)}">'
    csrf = f'<input type="hidden" name="csrf" value="{csrf_issue()}">'
    if kill_active():
        # re-enabling is the privileged direction: token + CSRF (see do_update_kill)
        return (
            '<form method="post" action="/update-kill"><input type="hidden" name="action" value="disarm">'
            f"{csrf}{nxt}"
            '<input type="password" name="token" placeholder="update token" aria-label="update token" '
            'autocomplete="off" required>'
            '<button class="btn" type="submit">Re-enable updates</button></form>'
        )
    # arming is always safe (it only disables): CSRF only, no token
    return (
        '<form method="post" action="/update-kill"><input type="hidden" name="action" value="arm">'
        f"{csrf}{nxt}"
        '<button class="btn danger" type="submit">&#9940; Kill switch: disable updates</button></form>'
    )


def stepper(state):
    if state == "idle":
        return '<p class="label">No update running</p>'
    idx = (
        STEPS.index(state)
        if state in STEPS
        else (len(STEPS) if state == "success" else -1)
    )
    items = []
    for i, s in enumerate(STEPS + ("done",)):
        cur = ' aria-current="step"' if i == idx else ""
        mark = " (done)" if i < idx else (" (now)" if i == idx else "")
        items.append(f"<li{cur}>{s}{mark}</li>")
    return f'<ol class="steps">{"".join(items)}</ol>'


def render_updates(confirm=False):
    cur, inc = incoming_commits()
    st = read_update_status()
    state = st.get("state", "idle")
    busy = apply_busy()
    cls = "ok" if state == "success" else ("bad" if state in FAIL_STATES else "warn")
    pid = f" · pid {st['pid']}" if busy and str(st.get("pid", "")).isdigit() else ""
    status = (
        f'<div class="panel"><p class="ptitle">Apply status</p>{stepper(state)}'
        f'<b class="{cls}">{html.escape(state)}</b> '
        f'<span class="label">{html.escape(str(st.get("detail", "")))}{pid}</span></div>'
    )
    version = (
        f'<div class="panel"><p class="ptitle">Deployed</p><b>{html.escape(cur)}</b> '
        f'<span class="label">tracking origin/{html.escape(update_ref())}</span></div>'
    )
    if inc is None:
        listing = '<p class="label">could not reach origin (no network or no git checkout)</p>'
    elif not inc:
        listing = "<p>up to date</p>"
    else:
        listing = "<pre>" + html.escape("\n".join(inc)) + "</pre>"
    if kill_active():
        action = (
            '<p class="bad"><b>&#9940; UPDATES DISABLED (kill switch)</b></p>'
            + kill_control("/updates")
        )
    elif not update_token():
        action = '<p class="label">updates disabled: UPDATE_TOKEN is not set</p>'
    elif busy:
        action = '<p class="label">update in progress</p>'
    elif confirm:
        action = (
            '<form method="post" action="/update"><p class="warn">Pull and restart the whole stack?</p>'
            f'<input type="hidden" name="csrf" value="{csrf_issue()}">'
            '<input type="hidden" name="confirm" value="yes">'
            '<input type="hidden" name="next" value="/updates">'
            '<input type="password" name="token" placeholder="update token" aria-label="update token" '
            'autocomplete="off" required>'
            '<button class="btn primary" type="submit">Confirm pull &amp; apply</button> '
            '<a class="btn" href="/updates">Cancel</a></form>'
        )
    elif not inc:
        action = (
            '<button class="btn primary" type="button" disabled>Pull &amp; apply</button>'
            '<p class="label">Nothing to pull: '
            + ("already up to date." if inc is not None else "origin is unreachable.")
            + "</p>"
        )
    else:
        action = '<a class="btn primary" href="/updates?confirm=1">Pull &amp; apply</a>'
    if not kill_active():
        action += (
            '<div style="margin-top:var(--s2)">' + kill_control("/updates") + "</div>"
        )
    body = (
        status
        + version
        + f'<div class="panel"><p class="ptitle">Incoming commits</p>{listing}</div>'
        + f'<div class="panel"><p class="ptitle">Actions</p>{action}</div>'
    )
    return page(
        "Updates",
        "/updates",
        body,
        sub="Pull the latest code and restart the stack",
        refresh=busy and not confirm,
    )


def setrow(title, hint, pill, control):
    return (
        f'<div class="setrow"><div><h3>{title}</h3><p>{hint}</p>{pill}</div>'
        f"<div>{control}</div></div>"
    )


def pill(text, cls):
    return f'<span class="state {cls}">{text}</span>'


def render_settings():
    full = os.path.exists(charge_flag())
    charge = setrow(
        "Battery charge cap",
        "Capped keeps the battery near 80% to slow wear; full allows 100%.",
        pill("FULL CHARGE", "warn") if full else pill("CAPPED @80%", "ok"),
        '<form method="post" action="/charge">'
        f'<input type="hidden" name="csrf" value="{csrf_issue()}">'
        '<input type="hidden" name="next" value="/settings">'
        f'<button class="btn" type="submit">{"Cap at 80%" if full else "Allow 100%"}</button></form>',
    )
    armed = kill_active()
    kill = setrow(
        "Update kill switch",
        "Armed blocks every update and aborts a running one. Re-enabling needs the update token.",
        pill("ARMED", "bad") if armed else pill("OFF", "ok"),
        kill_control("/settings"),
    )
    theme = (read_env(("THEME",)) or {}).get("THEME") or "(default)"
    theme_row = setrow(
        "Slide theme",
        "Set in .env on the phone (THEME); read-only here.",
        pill(html.escape(theme[:CONFIG_TEXT_MAX]), "label"),
        "",
    )
    body = f'<div class="panel">{charge}{kill}{theme_row}</div>'
    return page("Settings", "/settings", body, sub="Operational switches")


def env_path():
    return os.path.join(REPO, ".env")


def parse_env(path, wanted):
    """{key: value} for `wanted` keys only, None if unreadable. Deliberately not
    pipeline.config: stdlib only, and no defaults duplicated."""
    try:
        return env_file.parse(env_file.read(path), wanted)
    except (OSError, env_file.EnvError):
        return None


def read_env(wanted):
    return parse_env(env_path(), wanted)


def is_secret(key, value=""):
    return (
        CONFIG_KIND.get(key) == "secret"
        or bool(SECRET_NAME.search(key))
        or bool(URL_SECRET.search(value or ""))
    )


def session_csrf():
    return AUTH.session_csrf(_SID[0]) if _SID[0] else ""


def value_html(kind, raw):
    if not raw:
        return (
            '<span class="label">(default rotation)</span>'
            if kind == "list"
            else '<span class="label">(default)</span>'
        )
    if kind == "list":
        items = [s.strip() for s in raw.split(",") if s.strip()]
        return (
            "<ol>"
            + "".join(f"<li>{html.escape(s[:CONFIG_TEXT_MAX])}</li>" for s in items)
            + "</ol>"
        )
    return html.escape(raw[:CONFIG_TEXT_MAX])


def _hidden(**kv):
    return "".join(
        f'<input type="hidden" name="{n}" value="{html.escape(v)}">'
        for n, v in kv.items()
    )


def _pw_field(i):
    return (
        f'<input type="password" name="password" id="pw{i}" placeholder="Portal password" '
        'aria-label="Portal password" autocomplete="current-password" required>'
    )


def env_row(i, key, kind, text, present, h, reveal):
    """One key: name, value (masked if secret), Reveal + inline Edit forms."""
    value = text.get(key, "")
    secret = is_secret(key, value)
    protected = key in PROTECTED_KEYS
    shown = key == reveal and secret and not protected
    if not value:  # unset or empty
        val = '<span class="label">not set</span>' if secret else value_html(kind, "")
    elif protected:
        val = '<span class="masked">&bull;&bull;&bull;&bull; set</span> <span class="label">change over SSH (the password hash: python -m pipeline.web_auth hash)</span>'
    elif secret and not shown:
        val = '<span class="masked">&bull;&bull;&bull;&bull; set</span>'
    elif secret:
        val = html.escape(value)
    else:
        val = value_html(kind, value)
    out = f'<div class="envrow"><div class="ek">{html.escape(key)}</div><div class="ev">{val}</div>'
    if protected:
        return out + "</div>"
    csrf = session_csrf()
    acts = ""
    if secret and value and not shown:
        acts += (
            f'<form method="post" action="{CFG_REVEAL}">{_hidden(csrf=csrf, key=key)}'
            '<button class="btn" type="submit">Reveal</button></form>'
        )
    prefill = "" if secret else value
    delete = (
        f'<button class="btn danger" type="submit" formaction="{CFG_DELETE}">Delete</button>'
        if present
        else ""
    )
    acts += (
        '<details class="ed"><summary class="btn">Edit</summary>'
        f'<form method="post" action="{CFG_SAVE}">{_hidden(csrf=csrf, key=key, h=h)}'
        f'<input name="value" value="{html.escape(prefill)}" aria-label="New value for {html.escape(key)}" '
        f'placeholder="new value" maxlength="{env_file.VALUE_MAX}" autocomplete="off" autocapitalize="none" spellcheck="false">'
        f'{_pw_field(i)}<div class="ea"><button class="btn primary" type="submit">Save</button>{delete}</div>'
        "</form></details>"
    )
    return out + f'<div class="ea">{acts}</div></div>'


def add_form(h):
    return (
        '<div class="panel"><p class="ptitle">Add setting</p>'
        f'<form method="post" action="{CFG_SAVE}">{_hidden(csrf=session_csrf(), h=h)}'
        '<input name="key" placeholder="NAME" aria-label="Setting name" required maxlength="64" '
        'pattern="[A-Z][A-Z0-9_]*" autocapitalize="characters" autocomplete="off" spellcheck="false">'
        '<input name="value" placeholder="value" aria-label="Value" '
        f'maxlength="{env_file.VALUE_MAX}" autocomplete="off" autocapitalize="none" spellcheck="false">'
        f'{_pw_field("add")}<button class="btn primary" type="submit">Add</button></form></div>'
    )


def render_config(*, reveal=None, flash=None, error=None):
    """The .env editor. `flash` = backup file name after a write; `error` = safe text."""
    try:
        raw = env_file.read(env_path())
    except OSError:
        raw = None
        err_panel = MSG_NOT_FOUND.format(env_path())
    except env_file.EnvError as e:
        raw = None
        err_panel = str(e)
    if raw is None:
        body = f'<div class="panel bad">{html.escape(err_panel)}</div>'
    else:
        text = env_file.parse(raw)
        h = env_file.digest(raw)
        banner = ""
        if error:
            banner = f'<div class="panel bad" role="alert">{html.escape(error)}</div>'
        elif flash:
            banner = (
                '<div class="panel" role="status"><p class="ok">Saved. Backup: '
                f"<code>{html.escape(flash)}</code>. Restart to apply.</p>"
                f'<form method="post" action="{CFG_RESTART}">{_hidden(csrf=session_csrf())}'
                '<button class="btn primary" type="submit">Restart to apply</button></form></div>'
            )
        groups, i = [banner], 0
        for title, keys in CONFIG_KEYS:
            rows = ""
            for k, kind in keys:
                i += 1
                rows += env_row(i, k, kind, text, k in text, h, reveal)
            groups.append(
                f'<div class="panel"><p class="ptitle">{html.escape(title)}</p>{rows}</div>'
            )
        extra = [k for k in text if k not in CONFIG_KIND]
        if extra:
            rows = ""
            for k in extra:
                i += 1
                rows += env_row(i, k, "text", text, True, h, reveal)
            groups.append(f'<div class="panel"><p class="ptitle">Other</p>{rows}</div>')
        groups.append(add_form(h))
        body = "".join(groups)
    return page(
        "Config",
        CONFIG_PATH,
        body,
        sub="Edits <code>.env</code> (password required to save). Restart to apply.",
    )


def restart_services():
    """Restart the app-config consumers via supervisor, then (only if supervisor
    answered) this gateway: SIGTERM, and supervisord's autorestart brings it back.
    Never tailscaled/sshd/weed/supervisord."""
    ok = False
    for name in RESTART_PROGRAMS:
        full = f"{STACK_GROUP}:{name}"
        for call, args in (
            ("stopProcess", (full, True)),
            ("startProcess", (full, False)),
        ):
            try:
                getattr(rpc().supervisor, call)(*args)
                ok = True
            except Exception:  # e.g. NOT_RUNNING on stop: carry on to start
                pass
    if ok:
        time.sleep(1)
        os.kill(os.getpid(), signal.SIGTERM)


def start_restart():
    threading.Thread(target=restart_services, daemon=True).start()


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
            f'href="/logs?svc={html.escape(full)}&amp;s={w}">{lbl}</a>'
        )

    body = (
        '<a class="back" href="/">&larr; dashboard</a>'
        f'<div class="tabs" style="margin-top:var(--s2)">{tab("err", "stderr")}{tab("out", "stdout")}</div>'
        f'<pre id="log">{html.escape(txt)}</pre>'
        '<script>const p=document.getElementById("log");p.scrollTop=p.scrollHeight</script>'
    )
    return page(
        f"logs · {full}",
        "/",
        body,
        heading=full,
        sub="last 16KB of supervisor-captured output",
        refresh=True,
    )


def bare_page(title, body):
    """A page with no nav (nothing to link to before login)."""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
        '<meta name="color-scheme" content="dark light"><link rel="icon" href="data:,">'
        f"<title>{html.escape(title)} &middot; Phone Gateway</title><style>{CSS}</style></head>"
        f'<body><main id="main" class="wrap"><div class="top"><h1>{html.escape(title)}</h1></div>'
        f"{body}</main></body></html>"
    )


def render_login(msg=""):
    err = f'<p class="warn" role="alert">{html.escape(msg)}</p>' if msg else ""
    return bare_page(
        "Log in",
        f'<form method="post" action="{web_auth.LOGIN_PATH}">{err}'
        f'<input type="hidden" name="csrf" value="{csrf_issue()}">'
        '<label for="pw">Password</label>'
        '<input id="pw" type="password" name="password" autocomplete="current-password" '
        'autofocus required>'
        '<button class="btn primary" type="submit">Log in</button></form>',
    )


def render_disabled():
    return bare_page("Login disabled", f'<p class="warn">{html.escape(web_auth.MSG_DISABLED)}</p>')


def redirect(h, loc, cookie=None):
    h.send_response(303)
    h.send_header("Location", loc)
    if cookie:
        h.send_header("Set-Cookie", cookie)
    h.send_header("Content-Length", "0")
    h.end_headers()


def safe_next(supplied, default):
    return supplied if supplied in NEXT_ALLOWED else default


class H(http.server.BaseHTTPRequestHandler):
    def end_headers(self):
        for k, v in web_auth.SECURITY_HEADERS.items():
            self.send_header(k, v)
        super().end_headers()

    def secure_cookie(self):
        peer = (getattr(self, "client_address", None) or ("",))[0]
        return web_auth.is_https(self.headers, peer)

    def authed(self):
        """True for a live session. Otherwise answers (503 notice while login is
        unconfigured, else 303 to /login) and returns False: never serve unauthenticated."""
        if not AUTH.enabled:
            self.send_page(503, render_disabled())
            return False
        sid = AUTH.session_id(self.headers.get("Cookie"))
        if sid is None:
            redirect(self, web_auth.LOGIN_PATH)
            return False
        _SID[0] = sid
        return True

    def do_login(self):
        f = read_post(self)
        if not csrf_consume((f.get("csrf") or [""])[0]):
            time.sleep(web_auth.FAIL_DELAY_S)
            return self.reply(403, "forbidden")
        state, sid = AUTH.login((f.get("password") or [""])[0])
        if state == web_auth.LOGIN_OK:
            return redirect(self, "/", AUTH.set_cookie(sid, H.secure_cookie(self)))
        time.sleep(web_auth.FAIL_DELAY_S)
        if state == web_auth.LOGIN_LOCKED:
            return self.send_page(429, render_login(web_auth.MSG_LOCKED))
        self.send_page(401, render_login(web_auth.MSG_BAD_PASSWORD))

    def do_logout(self, sid):
        f = read_post(self)
        if not AUTH.session_csrf_ok(sid, (f.get("csrf") or [""])[0]):
            return self.reply(403, "forbidden")
        AUTH.logout(sid)
        redirect(self, web_auth.LOGIN_PATH, AUTH.clear_cookie(H.secure_cookie(self)))

    def send_page(self, code, body):
        out = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip(
            "[]"
        ) or lan_ip()
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == web_auth.LOGIN_PATH:
            if not AUTH.enabled:
                return self.send_page(503, render_disabled())
            if AUTH.session_id(self.headers.get("Cookie")):
                return redirect(self, "/")
            return self.send_page(200, render_login())
        if not H.authed(self):
            return
        if u.path == "/" and q.get("tab") == ["updates"]:  # pre-multipage bookmark
            return redirect(
                self, "/updates" + ("?confirm=1" if q.get("confirm") == ["1"] else "")
            )
        if u.path == "/":
            return self.send_page(200, render_index(host))
        if u.path == "/updates":
            return self.send_page(
                200, render_updates(confirm=q.get("confirm") == ["1"])
            )
        if u.path == "/settings":
            return self.send_page(200, render_settings())
        if u.path == CONFIG_PATH:
            bak = (q.get("bak") or [""])[0]
            return self.send_page(
                200,
                render_config(flash=bak if BACKUP_NAME_RE.fullmatch(bak) else None),
            )
        if u.path == "/logs":
            if not q.get("svc"):
                return redirect(self, "/")
            return self.send_page(
                200, render_logs(q["svc"][0], (q.get("s") or ["err"])[0])
            )
        self.send_page(
            404, page("Not found", "", '<p>No such page. <a href="/">Dashboard</a></p>')
        )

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
        redirect(self, safe_next(field("next"), "/updates"))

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
        redirect(self, safe_next(field("next"), "/updates"))

    def do_charge(self):
        # CSRF only (not the full token+confirm of /update): the battery
        # toggle is a low-impact local policy flip, but it IS a mutating
        # network route, so it must not be blind-POSTable cross-site.
        f = read_post(self)
        if not csrf_consume((f.get("csrf") or [""])[0]):
            time.sleep(1)
            return self.reply(403, "forbidden")
        toggle_charge_flag()
        redirect(self, safe_next((f.get("next") or [""])[0], "/settings"))

    def do_config(self, path):
        """POST /config/{save,delete,reveal,restart}. Every one: live session + the
        session-bound CSRF token. save/delete also re-ask the portal password (failures
        count toward the login lockout). reveal needs no password: the session already
        proves the owner and it shows one value, once, on a no-store page."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > ENV_POST_MAX:
            return self.reply(413, "too large")
        f = read_post(self, ENV_POST_MAX)

        def field(k):
            return (f.get(k) or [""])[0]

        if not AUTH.session_csrf_ok(_SID[0], field("csrf")):
            return self.reply(403, "forbidden")
        if path == CFG_RESTART:
            start_restart()
            return self.send_page(
                200, page("Restarting", CONFIG_PATH, f"<p>{MSG_RESTARTING}</p>")
            )
        key = field("key")
        if key in PROTECTED_KEYS:
            return self.send_page(403, render_config(error=env_file.MSG_PROTECTED))
        if path == CFG_REVEAL:
            return self.send_page(200, render_config(reveal=key))
        state = AUTH.check_password(field("password"))
        if state != web_auth.LOGIN_OK:
            time.sleep(web_auth.FAIL_DELAY_S)
            locked = state == web_auth.LOGIN_LOCKED
            return self.send_page(
                429 if locked else 401,
                render_config(
                    error=web_auth.MSG_LOCKED if locked else web_auth.MSG_BAD_PASSWORD
                ),
            )
        if path == CFG_DELETE:
            edit = lambda t: env_file.delete_key(t, key)  # noqa: E731
        else:
            edit = lambda t: env_file.set_key(t, key, field("value"))  # noqa: E731
        try:
            bak = env_file.apply(env_path(), field("h"), edit)
        except env_file.EnvChanged as e:
            return self.send_page(409, render_config(error=str(e)))
        except env_file.EnvError as e:
            return self.send_page(400, render_config(error=str(e)))
        except OSError:
            return self.send_page(500, render_config(error="Could not write .env."))
        redirect(self, f"{CONFIG_PATH}?bak={quote(bak)}")

    def do_POST(self):
        path = urlparse(self.path).path
        if path == web_auth.LOGIN_PATH:
            if not AUTH.enabled:
                return self.send_page(503, render_disabled())
            return H.do_login(self)
        if not H.authed(self):
            return
        if path == web_auth.LOGOUT_PATH:
            return H.do_logout(self, _SID[0])
        if path == "/update":
            return H.do_update(self)
        if path == "/update-kill":
            return H.do_update_kill(self)
        if path == "/charge":
            return H.do_charge(self)
        if path in (CFG_SAVE, CFG_DELETE, CFG_REVEAL, CFG_RESTART):
            return H.do_config(self, path)
        self.reply(404, "not found")

    def log_message(self, *a):
        pass


def make_server(host=None, port=PORT):
    socketserver.TCPServer.allow_reuse_address = True
    return socketserver.TCPServer((host or BIND_HOST, port), H)


if __name__ == "__main__":
    with make_server() as srv:
        print(f"gateway on {BIND_HOST}:{PORT}", flush=True)
        srv.serve_forever()
