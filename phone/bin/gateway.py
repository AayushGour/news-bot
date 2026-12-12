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
        + f'<p class="sub">telegram-automation · {html.escape(host)}</p>'
        + '<div class="row2">'
        + f'<div class="panel"><p class="ptitle">System</p><div class="meters">{meters}</div>'
        + '<p class="ptitle" style="margin:var(--s3) 0 0;text-transform:none;letter-spacing:0">'
        + f'load <b style="color:var(--fg)">{" ".join(la)}</b></p></div>'
        + f'<div class="panel"><p class="ptitle">CPU · {len(cores)} cores</p>'
        + f'<div class="die">{core_cells}</div></div>'
        + "</div>"
        + '<div class="panel cap"><div><p class="ptitle" style="margin:0">Battery</p>'
        + f"<b>{'FULL CHARGE' if os.path.exists(charge_flag()) else 'CAPPED @80%'}</b></div>"
        + '<form method="post" action="/charge"><button class="btn logs" type="submit">'
        + f"{'Cap at 80%' if os.path.exists(charge_flag()) else 'Allow 100%'}</button></form></div>"
        + f'<div class="panel"><p class="ptitle">Services</p><div class="grid">{"".join(cards)}</div></div>'
        + '<p class="foot">supervisor control · '
        + f'<a href="http://{host}:{SUPERVISOR_PORT}/" target="_blank" rel="noopener">:{SUPERVISOR_PORT}</a></p>'
        + "</div>"
        + REFRESH
        + "</body></html>"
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
        if u.path == "/logs" and q.get("svc"):
            body = render_logs(q["svc"][0], (q.get("s") or ["err"])[0])
        else:
            body = render_index(host)
        out = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_POST(self):
        if urlparse(self.path).path == "/charge":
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
