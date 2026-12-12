# Multi-service stack + boot persistence + 24/7 uptime on rooted Android 9 (Termux / proot-distro Debian)

> Scope: run a docker-compose-analog multi-process stack (Python worker, Python dashboard on 127.0.0.1:8770, searxng, openserp, ollama, minio) on rooted Android 9 (arm64, 4GB RAM, no systemd). Research date: Dec 2026.
>
> **Architecture note that shapes every answer:** the single most important environmental fact for this target is that the **Android phantom-process killer is an Android 12+ subsystem** — Android 9 is *not* subject to it (see Q3). That removes the hardest 24/7-survival problem that plagues modern-phone self-hosting. On Android 9 the remaining threats are only Doze and vendor battery managers, both defeated by the battery-optimization exemption + `termux-wake-lock`.

## Q1 — Best "docker-compose.yml equivalent": declarative multi-service manager (pm2 vs supervisord vs systemd-in-proot vs runit/shell)

### Takeaway
For a single declarative file that lists N services each with its own cwd, command, env, restart policy, and logs, **supervisord is the closest docker-compose analog with the least overhead for this environment**: one `.conf` file with one `[program:x]` block per service, pure Python (already present for the worker/dashboard), runs fine without systemd. **pm2 (`ecosystem.config.js`) is an equally declarative and slightly richer alternative** (memory-limit restart, cron restart) but drags in the Node.js runtime and — critically — its `pm2 startup` boot mechanism does **not** work on Android (see Q2). **systemd does not run inside proot-distro at all.** runit/`termux-services` is the lightest supervisor but is *per-service directories*, not one declarative file, so it's best as the outer Termux-layer launcher, not the compose file itself.

### Cited Findings
- **supervisord is a multi-program manager configured by one file**; a `[program:x]` section takes `command`, `directory` (the cwd the child is switched to), `autostart`, `autorestart`, `startsecs`, `startretries`, `environment=`, `stdout_logfile`/`stderr_logfile`, and `user`; multiple programs can be bundled under a `[group:x]` and ordered with `priority` (lower starts first) — [Supervisor Configuration docs](https://supervisord.org/configuration.html).
- supervisord's `autorestart=unexpected` restarts a process only when it exits with a code not in `exitcodes`; it runs without systemd (it is itself the supervisor daemon) — [Supervisor Configuration docs](https://supervisord.org/configuration.html).
- **pm2's `ecosystem.config.js` is a declarative `apps: []` array**; each app supports `name`, `script`, `cwd`, `interpreter` (e.g. `/usr/bin/python3` to run a Python script), `args`, `env`/`env_production`, `autorestart`, `max_restarts`, `min_uptime`, `max_memory_restart`, `cron_restart`, and `out_file`/`error_file`; started with `pm2 start ecosystem.config.js` — [PM2 Ecosystem File docs](https://pm2.keymetrics.io/docs/usage/application-declaration/).
- **systemd cannot run inside Termux proot-distro / chroot**: `systemctl` fails with `System has not been booted with systemd as init system (PID 1). Can't operate. Failed to connect to bus: Host is down`; the article states there is "no real solution" short of Termux adding WSL-style support — [ivonblog: Termux proot systemctl issues](https://ivonblog.com/en-us/posts/termux-systemd-issues/).
- Recommended systemd replacements inside proot: **run the daemon binary directly** (read the unit's `ExecStart=` and run it, e.g. `/usr/sbin/sshd -D`), or switch to an init that *does* work in proot — **OpenRC** (Alpine: `apk add openrc`, `rc-service … start`, `rc-update add … `) or **runit** (Artix/Void) — [ivonblog: Termux proot systemctl issues](https://ivonblog.com/en-us/posts/termux-systemd-issues/).
- **proot-distro can build/run OCI images from a Dockerfile with no Docker daemon**, but this is image management, not a long-running multi-service orchestrator — [termux/proot-distro README](https://github.com/termux/proot-distro).
- **runit via `termux-services`** stores each service under `$PREFIX/var/service/sv/<name>/` with a `run` file (the command executed) and optional `down` file; controlled with `sv up/down/status <name>`, auto-start toggled with `sv-enable`/`sv-disable`; `runsv` restarts a service when it exits — [ivonblog: termux-services](https://ivonblog.com/en-us/posts/termux-services/).

### Inferences
- **Recommendation for this stack: run supervisord inside the proot Debian container as the "compose file."** All six target services live in one `supervisord.conf`; supervisord is launched once (from the Termux boot script that enters proot) and supervises everything. This gives the one-file, per-service-cwd/env/logs/restart model the user wants with the smallest footprint, and avoids the Node dependency.
- **Concrete `supervisord.conf` skeleton** (inside proot Debian, e.g. `/etc/supervisor/conf.d/stack.conf` or a standalone file run with `supervisord -c`):
  ```ini
  [supervisord]
  nodaemon=false
  logfile=/var/log/supervisor/supervisord.log
  pidfile=/run/supervisord.pid

  [program:worker]
  command=/opt/venv/bin/python -u worker.py
  directory=/srv/telegram/worker
  autostart=true
  autorestart=true
  startsecs=5
  startretries=5
  environment=PYTHONUNBUFFERED="1",TG_TOKEN="%(ENV_TG_TOKEN)s"
  stdout_logfile=/var/log/supervisor/worker.log
  stderr_logfile=/var/log/supervisor/worker.err
  priority=20

  [program:dashboard]
  command=/opt/venv/bin/python -u dashboard.py --host 127.0.0.1 --port 8770
  directory=/srv/telegram/dashboard
  autostart=true
  autorestart=true
  startsecs=5
  stdout_logfile=/var/log/supervisor/dashboard.log
  priority=20

  [program:searxng]
  command=/opt/searxng-venv/bin/python -m searx.webapp
  directory=/srv/searxng
  environment=SEARXNG_SETTINGS_PATH="/etc/searxng/settings.yml"
  autostart=true
  autorestart=true
  priority=10

  [program:openserp]
  command=/usr/local/bin/openserp serve --addr 127.0.0.1 --port 7000
  autostart=true
  autorestart=true
  priority=10

  [program:ollama]
  command=/usr/local/bin/ollama serve
  environment=OLLAMA_HOST="127.0.0.1:11434"
  autostart=true
  autorestart=true
  startsecs=10
  priority=5

  [program:minio]
  command=/usr/local/bin/minio server /srv/minio/data --address 127.0.0.1:9000 --console-address 127.0.0.1:9001
  autostart=true
  autorestart=true
  priority=5

  [group:stack]
  programs=worker,dashboard,searxng,openserp,ollama,minio
  ```
  Control with `supervisorctl status`, `supervisorctl restart stack:*`, `supervisorctl tail -f dashboard`.
- **Equivalent `ecosystem.config.js` skeleton** if pm2 is preferred (richer per-app memory/cron restart, nicer `pm2 logs`/`pm2 monit`), running `pm2 start ecosystem.config.js`:
  ```js
  module.exports = {
    apps: [
      { name: "worker",    script: "worker.py",    cwd: "/srv/telegram/worker",
        interpreter: "/opt/venv/bin/python", autorestart: true, max_restarts: 10,
        min_uptime: "10s", max_memory_restart: "400M", env: { PYTHONUNBUFFERED: "1" },
        out_file: "~/logs/worker.out", error_file: "~/logs/worker.err" },
      { name: "dashboard", script: "dashboard.py", cwd: "/srv/telegram/dashboard",
        interpreter: "/opt/venv/bin/python", args: "--host 127.0.0.1 --port 8770",
        autorestart: true, max_memory_restart: "300M" },
      { name: "ollama",    script: "ollama", args: "serve", interpreter: "none",
        autorestart: true, max_memory_restart: "2G", env: { OLLAMA_HOST: "127.0.0.1:11434" } },
      { name: "minio",     script: "minio",
        args: "server /srv/minio/data --address 127.0.0.1:9000 --console-address 127.0.0.1:9001",
        interpreter: "none", autorestart: true },
      { name: "searxng",   script: "-m", interpreter: "/opt/searxng-venv/bin/python",
        args: "searx.webapp", cwd: "/srv/searxng", autorestart: true },
      { name: "openserp",  script: "openserp", args: "serve --addr 127.0.0.1 --port 7000",
        interpreter: "none", autorestart: true }
    ]
  };
  ```
  (For non-Node binaries like ollama/minio/openserp, `interpreter: "none"` makes pm2 exec the binary directly.)
- **Overhead ranking (approximate, see Gap):** runsv (runit) ≈ a few hundred KB–~1MB per supervised service, no central daemon of note < supervisord (one Python daemon, tens of MB) < pm2 (a Node "God daemon" plus the Node runtime, typically the heaviest). On a 4GB phone also running ollama (which alone can consume GB-scale RAM for a model), minimizing the supervisor's own footprint favors supervisord or runit over pm2.
- **Two-layer design is the clean pattern:** use the lightweight native **`termux-services` (runit)** at the *Termux* layer to keep `sshd`, `termux-wake-lock`, and the proot-entry process alive, and use **supervisord *inside* proot Debian** as the declarative compose file for the six app services. This matches how the cited self-host guides split "outer keep-alive" from "inner app supervision."

### Gaps
- No source this session gave hard RSS numbers for supervisord vs pm2 vs runsv on arm64, so the footprint ranking is an informed inference, not a measured figure. Worth a quick `ps`/`top` check on-device before finalizing.
- Whether searxng/openserp/ollama/minio are run as Termux-native packages or inside proot Debian affects the exact `command`/paths in the skeleton; the skeletons assume proot Debian. (ollama and minio have arm64 Linux binaries; searxng is a Python app; openserp is a Go binary — all runnable either layer, but proot Debian is simpler for glibc binaries.)

## Q2 — Boot persistence: Termux:Boot, starting sshd + the stack, battery optimization, wake-lock; does `pm2 startup` work?

### Takeaway
**`pm2 startup` does NOT work on Android** — it only generates scripts for systemd/upstart/launchd/openrc/systemv/etc., none of which run on stock Android. Boot persistence instead comes from the **Termux:Boot** addon: a script in `~/.termux/boot/` (Termux shebang, `chmod +x`) that runs on `BOOT_COMPLETED`, takes a wake-lock, starts sshd, enters proot, and launches the supervisor. For pm2 specifically you replace `pm2 startup` with `pm2 resurrect` (after a one-time `pm2 save`) inside the boot script.

### Cited Findings
- **`pm2 startup` supports only these init systems**: systemd (Ubuntu 16+/CentOS 7+/Arch/Debian 7+), upstart, launchd (macOS), openrc, rcd/rcd-openbsd (FreeBSD/OpenBSD), smf (Solaris), systemv (CentOS 6) — it autodetects or you name one; the docs don't cover a system outside this list — [PM2 Startup Script docs](https://pm2.keymetrics.io/docs/usage/startup/). (Android has none of these, so `pm2 startup` cannot install a boot hook.)
- **pm2 reboot persistence without `startup`**: `pm2 save` stores the current process list; `pm2 resurrect` respawns that saved list. Normally `startup` calls `resurrect` at boot — on Android you call `pm2 resurrect` yourself from the Termux:Boot script — [PM2 Startup Script docs](https://pm2.keymetrics.io/docs/usage/startup/).
- **Termux:Boot setup**: install the addon **from F-Droid** (Play Store version may be outdated), **open the app once** to register the boot receiver (it has no UI), then `mkdir -p ~/.termux/boot`; each script needs the Termux shebang `#!/data/data/com.termux/files/usr/bin/bash` (not `#!/bin/bash`, which doesn't exist in Termux) and `chmod +x`; scripts run in alphabetical order (use `01-`, `02-` prefixes) and only on `BOOT_COMPLETED` — [termuxtools: Termux:Boot autorun](https://termuxtools.com/termux-boot-autorun-scripts/); [termux/termux-boot README](https://github.com/termux/termux-boot).
- Boot scripts run **headless and do not source your profile**, so to start runit-supervised services you must explicitly source `$PREFIX/etc/profile.d/start-services.sh` from the boot script — [bigiron: Termux services that survive the phantom process killer](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer).
- Example keep-alive boot script pattern (`~/.termux/boot/start-services.sh`):
  ```sh
  #!/data/data/com.termux/files/usr/bin/sh
  termux-wake-lock
  sh $PREFIX/etc/profile.d/start-services.sh
  ```
  — [bigiron guide](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer).
- Boot scripts should **wait for network** (ping-loop or `sleep`), use full paths or export PATH (commands can fail at boot otherwise), and be **idempotent** (check `pgrep -x sshd` before starting); test without rebooting via `bash ~/.termux/boot/01-foo.sh` — [termuxtools guide](https://termuxtools.com/termux-boot-autorun-scripts/).
- **sshd listens on port 8022 by default in Termux** — [termuxtools guide](https://termuxtools.com/termux-boot-autorun-scripts/); [bigiron guide](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer).
- **Start sshd via runit**: `pkg install openssh` auto-installs its runit service; `sv up sshd` + `sv-enable sshd` — [ivonblog: termux-services](https://ivonblog.com/en-us/posts/termux-services/).
- **`termux-wake-lock`**: `pkg install termux-api` then `termux-wake-lock` (release with `termux-wake-unlock`) prevents Doze from suspending; costs roughly 2–3× idle battery; the lock does **not** persist across an app kill or reboot (so re-acquire it in the boot script) — [bigiron guide](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer).
- **Battery-optimization exemption**: set Termux, Termux:Boot (and Termux:API) to "Unrestricted"/"Not optimized"; vendor skins need extra steps (Samsung "never sleeping apps", MIUI Autostart, EMUI App Launch, ColorOS app energy saver) — per-OEM paths in [termuxtools guide](https://termuxtools.com/termux-boot-autorun-scripts/) and [dontkillmyapp.com via bigiron guide](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer). On MIUI, Autostart must be enabled for Termux:Boot *separately* from Termux — [bigiron guide](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer).

### Inferences
- **Full boot script for this stack** (`~/.termux/boot/10-stack.sh`, Termux shebang, `chmod +x`):
  ```sh
  #!/data/data/com.termux/files/usr/bin/bash
  export PATH="$PATH:/data/data/com.termux/files/usr/bin"
  termux-wake-lock                                   # defeat Doze (persist via re-acquire each boot)
  # wait for network
  until ping -c1 8.8.8.8 >/dev/null 2>&1; do sleep 2; done
  pgrep -x sshd >/dev/null || sshd                   # Termux sshd on :8022  (or: sv up sshd)
  # enter proot and start the declarative supervisor for the 6 services:
  proot-distro login debian --shared-tmp -- \
      /usr/bin/supervisord -c /etc/supervisor/supervisord.conf
  ```
  If using pm2 instead of supervisord, the last line becomes a proot login that runs `pm2 resurrect` (after a one-time `pm2 save` done interactively).
- Because Termux:Boot scripts are headless, **anything that normally relies on an interactive Termux session (runit via `termux-services`, sourced profile) must be invoked explicitly** in the boot script — the single most common cause of "works when I open Termux, dies after reboot."
- On **Android 9 specifically**, the boot-persistence burden is lighter than on modern phones: no phantom-killer `adb` workaround is needed (Q3), so battery-exemption + wake-lock + Termux:Boot is sufficient for 24/7.

### Gaps
- The termuxtools page did not itself document `termux-wake-lock`; that detail comes from the bigiron guide. No single source gave an end-to-end "boot → proot → supervisord" script for a 6-service stack, so the combined script above is synthesized from the cited pieces and should be tested on-device.

## Q3 — "Access via localhost": phone's own localhost, reaching from the phone browser, reaching from the Mac, privileged ports on root

### Takeaway
On the phone, `127.0.0.1`/`localhost` is the phone itself, and Termux and proot-distro **share the same network namespace**, so a service bound to `127.0.0.1:8770` is reachable from the phone's own browser (`http://localhost:8770`) and from any process in either Termux or proot. But **`127.0.0.1`-bound services are NOT reachable from the Mac** — to reach them you either bind `0.0.0.0` and use the phone's LAN/Tailscale IP, or keep them on `127.0.0.1` and tunnel in via SSH port-forward, `adb reverse`, or a socat/Tailscale forwarder. On a rooted phone you *can* bind ports <1024, but the target services all use high ports so it's largely moot.

### Cited Findings
- **`adb reverse tcp:<port> tcp:<port>`** makes the phone's `localhost:<port>` forward to the *host* machine's `localhost:<port>` over USB (requires USB debugging) — the classic "device reaches host's localhost" direction — [StackOverflow: access localhost from Android](https://stackoverflow.com/questions/4779963/how-can-i-access-my-localhost-from-my-android-device); [Android dev: access local server from WebView](https://developer.android.com/develop/ui/views/layout/webapps/access-local-server). (The reverse direction — Mac reaching the phone — is done with `adb forward tcp:<hostport> tcp:<deviceport>`.)
- **Tailscale** runs on Android/Termux to put the phone on a private WireGuard mesh so other devices (Mac) reach it by its tailnet IP; community toolkits exist for Termux + Tailscale + persistent sessions — [github: tailscale-termux](https://github.com/devobil3/tailscale-termux); used for exactly this NAS/self-host-over-Tailscale pattern — [diyusthad: Android NAS with Termux/Samba/Tailscale](https://diyusthad.com/2026/08/how-to-turn-an-old-android-phone-into-a-nas-using-termux-samba-and-tailscale.html).
- **proot restricts ports below ~1000**; proot-distro's `--fix-low-ports` login flag redirects low ports (e.g. SSH 22 → 2022) so daemons can bind — [ivonblog: Termux proot systemctl issues](https://ivonblog.com/en-us/posts/termux-systemd-issues/).
- Binding to ports 80/443 (<1024) is a standard Linux privileged-port restriction; non-root options are `setcap CAP_NET_BIND_SERVICE` on the binary or the sysctl `net.ipv4.ip_unprivileged_port_start` — [SuperUser: bind port 80/443 as non-root](https://superuser.com/questions/710253/allow-non-root-process-to-bind-to-port-80-and-443).

### Inferences
- **Phone's own browser**: the dashboard on `127.0.0.1:8770` is reachable at `http://localhost:8770` directly from Chrome/Firefox on the phone — no extra config.
- **proot↔Termux localhost**: proot-distro does *not* create a separate network namespace, so `127.0.0.1` is shared. A service bound to `127.0.0.1:11434` (ollama) inside proot is reachable from a Python client in Termux at the same address, and vice versa. This is why binding everything to `127.0.0.1` "just works" across the proot boundary.
- **Reaching the stack from the Mac — three clean options, best first for this setup:**
  1. **Tailscale (recommended for 24/7 remote):** install Tailscale on phone and Mac; the phone gets a stable `100.x.y.z`. Services bound to `127.0.0.1` are still private, so either (a) bind the dashboard to `0.0.0.0:8770` (or the tailscale IP) so the Mac hits `http://100.x.y.z:8770`, or (b) keep `127.0.0.1` and run a tiny `socat TCP-LISTEN:8770,fork TCP:127.0.0.1:8770` on the tailscale interface. Tailscale also removes any need for LAN/NAT config.
  2. **SSH port-forward (no extra daemon):** since sshd is already up on `:8022`, from the Mac run `ssh -p 8022 -L 8770:127.0.0.1:8770 user@<phone>` and browse `http://localhost:8770` on the Mac. This tunnels to `127.0.0.1`-bound services *without* exposing them — the most secure option, works over LAN or Tailscale.
  3. **`adb forward` (USB/Wi-Fi debugging):** `adb forward tcp:8770 tcp:8770` then `http://localhost:8770` on the Mac. Good for dev; less suited to permanent headless operation.
  - **Plain LAN IP** also works if services bind `0.0.0.0` — Mac hits `http://<phone-LAN-IP>:8770` — but the phone's DHCP IP can change and it exposes services to the whole LAN; prefer SSH-forward or Tailscale.
- **Security**: keep the dashboard, minio, ollama, etc. on `127.0.0.1` and reach them via SSH-forward or Tailscale rather than binding `0.0.0.0`. ollama (11434) and minio (9000/9001) especially should never be exposed on `0.0.0.0` on a shared network without auth.
- **Privileged ports**: all six target services use high ports (8770, searxng 8080, openserp 7000, ollama 11434, minio 9000/9001), so no `<1024` binding is needed. If a future reverse-proxy on :80/:443 is wanted, being rooted lets you run (as root) `sysctl -w net.ipv4.ip_unprivileged_port_start=0` to let any process bind low ports, or `setcap cap_net_bind_service+ep` on the proxy binary — but inside proot you'd still pass `--fix-low-ports` or just use a high port + forward.

### Gaps
- I did not find a source that explicitly states proot-distro shares the host network namespace; the "127.0.0.1 is shared across Termux↔proot" claim is a well-established property of proot (no network isolation) but is presented here as inference, not a cited line.
- Exact behavior of `sysctl net.ipv4.ip_unprivileged_port_start` on a rooted Android 9 kernel (whether the kernel honors it) was not verified against a source this session.

## Q4 — Health checks / restart on crash (compose `healthcheck` equivalent)

### Takeaway
Neither supervisord nor pm2 performs a true application **liveness probe** like a compose `healthcheck` out of the box — both only react to the process *exiting*. For restart-on-crash they are both solid; for a real HTTP/TCP health probe you add a small external checker (cron/loop that curls the endpoint and restarts the service), or use supervisor's `superlance`/`httpok` event-listener. runit's `runsv` gives bare restart-on-exit only.

### Cited Findings
- **supervisord restart-on-crash**: once a process reaches `RUNNING`, an unexpected exit triggers restart (`autorestart`); a process that exits before `startsecs` counts as a failed start and is retried up to `startretries` times (with `BACKOFF` delays) before going `FATAL` and stopping. **Explicitly: "A hung process that still runs will not be restarted, since no liveness check is performed."** — [Supervisor Configuration docs](https://supervisord.org/configuration.html).
- **pm2 restart-on-crash**: `autorestart` (default true) restarts on crash/exit; `max_restarts` (default 16) caps *consecutive unstable* restarts, where "unstable" = up for less than `min_uptime` (default 1000ms); after the cap pm2 marks the app `errored` and stops; a stable run resets the counter. `max_memory_restart` restarts when RSS exceeds a limit; `cron_restart` restarts on a cron schedule (and will even start a stopped app) — [PM2 Ecosystem File docs](https://pm2.keymetrics.io/docs/usage/application-declaration/); [PM2 Startup docs](https://pm2.keymetrics.io/docs/usage/startup/).
- **runit `runsv` restarts a service when it exits** — the minimal restart-on-crash with no retry cap or health probe — [ivonblog: termux-services](https://ivonblog.com/en-us/posts/termux-services/).

### Inferences
- **Crash-loop guard vs. health check** — key distinction for the user: all three managers restart a *crashed* (exited) process, but none detects a process that is *alive but hung/unresponsive* (e.g. the dashboard accepting the socket but 500-ing, or ollama wedged). A compose-style `healthcheck` needs an explicit probe.
- **Recommended health-check pattern for this stack** (compose-`healthcheck` equivalent): a small watchdog run as its own supervised program or a cron entry, e.g.:
  ```sh
  # every 60s: HTTP-probe the dashboard; restart via supervisor if it fails twice
  curl -fsS --max-time 5 http://127.0.0.1:8770/health >/dev/null \
    || supervisorctl restart dashboard
  ```
  (pm2 equivalent: `... || pm2 restart dashboard`; runit: `... || sv restart dashboard`.) Give each service a cheap `/health` or `/ping` endpoint so the probe tests real liveness, not just the port.
- supervisord's **`httpok` event listener (from the `superlance` package)** is the closest native "HTTP healthcheck → restart" for supervisord — it periodically GETs a URL and restarts the program on failure — and is the better choice than a hand-rolled cron if staying in the supervisord world. (Flagged in Gaps: not sourced this session.)
- `max_memory_restart` (pm2) / a memory watchdog is worth setting on a 4GB phone running ollama + minio to stop one service's leak from OOM-killing the rest.

### Gaps
- I did not fetch a primary source for supervisor's `superlance`/`httpok` event listener this session; it is referenced from prior knowledge as the supervisord-native HTTP health check and should be confirmed against the superlance docs before relying on it.
- No source gave a built-in TCP/HTTP healthcheck field for the bare `[program:x]`/`apps[]` schemas — consistent with the finding that neither tool probes liveness natively; the external-watchdog pattern is the standard workaround.
