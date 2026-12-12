# Keeping a Termux server stack alive 24/7 on a rooted Android 9 phone + remote access

> Scope: rooted Android 9 (Magisk), Infinix X650C (Transsion/XOS), arm64, 4 GB RAM. Researched Dec 2026.
> Note on Android 9: the phantom-process killer is an **Android 12+** feature, so the single biggest Termux-killing mechanism on newer phones does **not** apply to this Android 9 device. The dominant threats here are instead the Transsion/XOS aggressive killer (already partly removed by the user), Doze/battery optimization, and the low-memory killer under 4 GB RAM.

## 1. Preventing Android from killing long-running Termux processes

### Takeaway
On Android 9 the phantom-process killer is absent, so the practical kill vectors are (a) the OEM "aggressive killer" (Transsion PowerMaster/phonemaster — user already removed phonemaster/powercenter), (b) Doze/battery-optimization suspending the CPU and network while screen-off, and (c) the kernel low-memory killer under 4 GB RAM. The standard non-root stack is `termux-wake-lock` + battery-optimization exemption + autostart + `termux-services` (runit) for auto-restart; root adds the option to protect the process from the LMK via `oom_score_adj`.

### Cited Findings
- `termux-wake-lock` requests a **partial CPU wake lock** so the CPU stays awake and networking is not deferred while the screen is off; install with `pkg install termux-api` and the Termux:API companion app, acquire with `termux-wake-lock`, release with `termux-wake-unlock`. A persistent Termux notification confirms it is active. — [Big Iron](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer); [cloudspress](https://www.cloudspress.com/keep-termux-docker-workloads-running-and-protect-their-data-on-android/)
- The wake lock is **tied to the Termux app process**: "if Android kills the app process, the lock can be released along with it." It is released when Termux closes and does **not** persist across an app kill or reboot, so it must be re-run on every start (put it in the boot script). — [cloudspress](https://www.cloudspress.com/keep-termux-docker-workloads-running-and-protect-their-data-on-android/); [Big Iron](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer)
- The wake lock drains battery noticeably in standby and "does not stop every kind of app termination" — specifically it does **not** stop the low-memory killer. — [cloudspress](https://www.cloudspress.com/keep-termux-docker-workloads-running-and-protect-their-data-on-android/)
- Battery-optimization exemption: set Settings > Apps > Termux > Battery to **Unrestricted** (wording varies by vendor). Via ADB you can whitelist Doze directly: `adb shell dumpsys deviceidle whitelist +com.termux` (check with `adb shell dumpsys deviceidle whitelist`). The Doze whitelist still does **not** stop the low-memory killer. — [cloudspress](https://www.cloudspress.com/keep-termux-docker-workloads-running-and-protect-their-data-on-android/); [Big Iron](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer)
- OEM-specific autostart: MIUI-style = enable **Autostart** for both Termux and Termux:Boot; OnePlus/Oppo = turn off "Advanced/Deep Optimization" per app; Samsung = remove Termux/Termux:Boot/Termux:API from the "sleeping apps" list. dontkillmyapp.com is the canonical source for per-OEM steps. — [Big Iron](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer); [dontkillmyapp.com](https://dontkillmyapp.com/)
- Transsion (Infinix/Tecno/itel, XOS) phones are documented as aggressive background-app killers; real-world reports confirm scheduled/background tasks are unreliable on Infinix XOS where they work fine on Samsung/Pixel/Xiaomi/etc. — [dontkillmyapp.com](https://dontkillmyapp.com/); [Stack Overflow: Infinix Zero 40 XOS background alarm](https://stackoverflow.com/questions/79989753/android-background-alarm-issue-on-infinix-zero-40-android-15-xos)
- `termux-services` (runit supervisor) auto-restarts a service whenever it exits: `pkg install termux-services openssh`, then `sv-enable sshd`, `sv up sshd`, `sv status sshd`. Custom jobs go in `$PREFIX/var/service/<name>/run` (executable), then `sv-enable <name>`. Caveat: the runit supervisor (`runsvdir`) is itself a child of the Termux app, so it can also be killed — the wake lock / exemptions still matter. — [Big Iron](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer)
- Termux:Boot start script `~/.termux/boot/start-services.sh` must re-acquire the wake lock and start runsvdir because boot scripts run headless and don't source the profile:
  ```
  #!/data/data/com.termux/files/usr/bin/sh
  termux-wake-lock
  sh $PREFIX/etc/profile.d/start-services.sh
  ```
  `chmod +x` it; install Termux:Boot and open it once so it registers. — [Big Iron](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer); [old-phone-to-server](https://github.com/MultiX0/old-phone-to-server)
- Root / LMK protection: with root you can tweak oom_adj values to prevent apps from being killed, or "lock" the target app in memory. — [Android StackExchange: prevent task killer with root](https://android.stackexchange.com/questions/183401/is-there-a-way-with-root-to-prevent-android-task-killer-from-killing-certain)
- How the LMK ranks victims (Linux/Android general): `oom_score_adj` ranges from **-1000 (never kill)** to **+1000 (kill first)**; setting a critical process to a very low value tells the killer never to select it. — [Intramweb OOM guide](https://www.intramweb.com/server-performance/linux-oom-killer-analysis/)
- (Android 12+ context, not applicable to Android 9 but worth recording so it isn't re-researched) The phantom-process killer kills app-forked child processes once >32 run or on excessive CPU, and is disabled with `adb shell "settings put global settings_enable_monitor_phantom_procs false"` (or `su -c` the same) on 12L/13+; `device_config put activity_manager max_phantom_processes 2147483647` on 12. Google Play services can overwrite `device_config` ~3-4 min after boot. — [agnostic-apollo Android-Docs: phantom processes](https://raw.githubusercontent.com/agnostic-apollo/Android-Docs/master/en/docs/apps/processes/phantom-cached-and-empty-processes.md)

### Inferences
- Because the phantom-process killer is Android 12+, the user does **not** need `settings_enable_monitor_phantom_procs` / `max_phantom_processes` on this Android 9 device. The reliability recipe here reduces to: wake-lock in the boot script + battery-optimization/Doze exemption + XOS autostart enabled + runit supervision, plus (root bonus) LMK protection.
- With root + 4 GB RAM, the highest-value root-specific hardening is pinning the critical PIDs (Termux main process, the Python/sqlite app, sshd, tailscaled/cloudflared) to a low `oom_score_adj` so the kernel LMK skips them. Concretely: `su -c "echo -1000 > /proc/<pid>/oom_score_adj"` per PID (or `-900` to leave headroom), ideally re-applied from a root-run boot hook or a small watcher since adj resets when the process is re-forked. This is the direct Android analogue of the Linux OOM-protection technique in the cited sources; the Android StackExchange source confirms root oom_adj tweaking works but does not give the exact Android 9 `/proc` path, so treat the exact node as something to verify on-device.
- Having already `pm uninstall`'d phonemaster/powercenter removes the worst Transsion killer; remaining XOS exposure is the generic Doze + "clean background apps" behavior, covered by the battery-exemption + autostart steps above.
- Magisk-based alternative to manual oom pinning: a boot `service.sh`/`post-fs-data` script (or an app like "Brevent"/an AFWall-style tool) can set the adj values at boot without a Termux dependency — cleaner than relying on the Termux boot script for root actions.

### Gaps
- No source gives the **exact `/proc/<pid>/oom_score_adj` behavior or path specifically on Android 9 / this Transsion kernel**, nor whether Transsion's kernel honors it; must be tested on-device.
- No source confirms whether cgroup `memory.oom.group` / freezer controls are exposed on this specific Infinix kernel.
- The precise XOS 9 menu labels for autostart ("Auto-launch", "Permit background activity") on the X650C were not found in a primary source; dontkillmyapp.com's Transsion-specific page returned 404, so the generic dontkillmyapp guidance is the best available.

## 2. Battery health for a 24/7 plugged-in phone

### Takeaway
The right tool now that the phone is rooted is **ACC (Advanced Charging Controller)** — a Magisk module that caps charge via the kernel's `/sys/class/power_supply` nodes. For a forever-plugged mini-server, hold the battery around **40-60%** rather than 100% to minimize swelling/aging, and use ACC's temperature thresholds to throttle charging under constant load.

### Cited Findings
- ACC is a configurable root tool that limits charging at a chosen percentage, can shut down on low battery, and acts on battery temperature. Available as a Magisk module and as a front-end app (AccA) on F-Droid. — [F-Droid AccA](https://f-droid.org/packages/mattecarra.accapp/); [VR-25/acc](https://github.com/VR-25/acc)
- Charge limits are set with `pause_capacity`/`resume_capacity` (defaults 75/70). Examples: `acc 75 70` (pause 75%, resume 70%), `acc 80` (pause 80%, resume 5 points lower), `acc 50 45`. — [VR-25/acc](https://github.com/VR-25/acc)
- ACC's **recommended forever-plugged / night profile is 40-60%**, e.g. `acc 50 45` or ~3900 mV; it explicitly recommends keeping the battery at 40-60% for long-term plugged use and avoiding idle mode above 60% too often. A concrete "forever-plugged" profile given: `acc -s pc=60 mcc=500 mcv=3900` plus `allow_idle_above_pcap=false`. — [VR-25/acc](https://github.com/VR-25/acc)
- Voltage/current caps: `acc -s v 3900` (voltage), `acc -s c 500` (current). — [VR-25/acc](https://github.com/VR-25/acc)
- ACC works with any root (KernelSU, Magisk, SuperSU); Busybox needed only without KernelSU/Magisk. Non-KernelSU/Magisk installs must run `/data/adb/vr25/acc/service.sh` at boot (the Magisk module handles this automatically). — [VR-25/acc](https://github.com/VR-25/acc)
- Underlying mechanism = sysfs: base path `/sys/class/power_supply/battery`; example control nodes include `battery/charging_enabled 1 0`, `charge_full_design`, `temp_cool`/`temp_cold`, `store_mode`, `batt_slate_mode`. The full node list is device-specific (`install/ctrl-files.sh` in the repo auto-detects). — [VR-25/acc](https://github.com/VR-25/acc)
- Temperature control: defaults `cooldown_temp` 45, `max_temp` 50, `resume_temp` 40, `shutdown_temp` 55 (°C); set with `acc -s ct=45 mt=50 rt=40 st=55`. Cooldown cycle tuned with `cooldown_charge`/`cooldown_pause` (e.g. 50/10). — [VR-25/acc](https://github.com/VR-25/acc)
- Manual/timed control: `acc -d 70%` (pause until 70%), `acc -e 75%` (charge to 75%), `acc -d 6h`, `acc -e 30m`, `acc -f 95` (one-off full charge). Install from source `sh build.sh && sh install.sh`, online `curl -sSL https://raw.githubusercontent.com/VR-25/acc/dev/install-online.sh | /system/bin/sh -s dev`; upgrade `acc --upgrade`. — [VR-25/acc](https://github.com/VR-25/acc)
- General battery-health rule echoed by community: keep charge between ~20-80% and charge slowly to maintain health. — [XDA ACC thread](https://xdaforums.com/apps/magisk/module-magic-charging-switch-cs-v2017-9-t3668427/post81561739)

### Inferences
- For a device that is *always* plugged in and doing light-to-moderate work, the ACC 40-60% "forever" profile is the single most important swelling/longevity mitigation: lithium cells age fastest held at high state-of-charge and elevated temperature, and this profile addresses both (low SoC + current/voltage cap reducing heat). The sources confirm the profile and thresholds but (see gaps) ACC's own docs don't explicitly discuss swelling.
- The X650C must be checked for whether its kernel exposes a working `charging_enabled`-type node; ACC's installer auto-detects, but some budget Transsion kernels lack a usable charge-control node, in which case ACC can only pause via less reliable methods. Verify after install with `acc -t` (test) / checking that charging actually stops at the pause capacity.
- Pair ACC temperature thresholds with physical cooling (remove case, keep off hot surfaces) since constant CPU load from the stack plus charging both generate heat; `max_temp`/`cooldown_temp` give an automatic throttle so the phone pauses charging when hot.

### Gaps
- ACC's documentation **does not mention battery swelling specifically** and gives no swelling-risk guidance beyond the low-SoC recommendation.
- No source confirms the **X650C's specific power_supply control nodes work** with ACC — must be verified on-device (ACC auto-detects but budget Transsion kernels are hit-or-miss).
- No primary source on direct **kernel sysfs charge-limit without ACC** for this exact device (the generic node names above are the lead to test manually, e.g. `echo 0 > /sys/class/power_supply/battery/charging_enabled`).

## 3. Remote access to localhost-bound services (LAN, USB/adb, Tailscale, Cloudflare)

### Takeaway
The binding address of the service is the deciding factor. Services on `127.0.0.1` are reachable only by processes **on the phone itself** — so a proxy that also runs on the phone (**Cloudflare Tunnel** or **`tailscale serve`**) can expose them without changing the bind, whereas direct access by LAN IP or by tailnet IP requires the service to listen on `0.0.0.0`. Binding `0.0.0.0` is the convenient path but widens exposure to the whole LAN (and whole tailnet) — keep `127.0.0.1` + an on-device proxy when you want tailnet-only reach.

### Cited Findings
- **(a) Same-LAN via wifi IP:** find the phone's wlan0 IP with `ip a`, connect to `<PHONE_IP>:<port>`. This requires the service to bind `0.0.0.0` (or the wlan0 IP), not `127.0.0.1`. — [old-phone-to-server](https://github.com/MultiX0/old-phone-to-server)
- **(c) Tailscale — access from anywhere:** the vejeta guide uses the **official Tailscale Android app** (Play Store), not `tailscaled` in Termux; exit-node mode is toggled in the app + approved in the admin console. Termux SSH is then reached over the tailnet at the phone's tailnet IP (100.x.x.x) on port 8022. — [vejeta.com](https://vejeta.com/en/blog/tailscale-access-without-root-privileges-android-as-a-network-gateway-with-termu/); [taufiq.hashnode.dev](https://taufiq.hashnode.dev/turn-android-device-into-remote-linux-server-in-30-minutes)
- **Tailscale + 127.0.0.1:** `tailscale serve` "turns a service that listens on 127.0.0.1 into an HTTPS URL that only your tailnet can reach"; a DB bound to `127.0.0.1:5432` can be exposed to the tailnet as raw TCP. It shares a local service securely within the tailnet; `tailscale funnel` instead exposes it to the public internet. — [SSD Nodes tailscale serve cheat sheet](https://www.ssdnodes.com/learn/tailscale-serve-command-cheat-sheet); [Tailscale serve docs](https://tailscale.com/docs/reference/tailscale-cli/serve)
- **Binding security warning:** "A stray bind flag or default (0.0.0.0 instead of 127.0.0.1) silently widens exposure to the whole tailnet with no signal" — the safe pattern is loopback bind + `tailscale serve`, not a direct `0.0.0.0` bind. — [tailscale-serve-patterns](https://www.claudepluginhub.com/skills/technicalpickles-tailscale-plugins-tailscale/tailscale-serve-patterns)
- There is a known **Tailscale Serve security bulletin (Oct 26, 2026)**: Serve, "when enabled with..." a certain config, could proxy to local backends in a way that unintentionally shared private services — review current advisory before relying on Serve defaults. — [Tailscale Security Bulletins](http://tailscale.com/security-bulletins)
- **(d) Cloudflare Tunnel on arm64:** quick (temporary URL) tunnel —
  ```
  wget https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm
  chmod +x cloudflared-linux-arm
  ./cloudflared-linux-arm tunnel --url http://localhost:8090
  ```
  URL changes each restart; a permanent named tunnel needs a Cloudflare-hosted domain. — [old-phone-to-server](https://github.com/MultiX0/old-phone-to-server); [Cloudflare tunnel downloads](https://developers.cloudflare.com/tunnel/downloads/)
- Port forwarding (alternative to tunnels): router rule from external port → phone LAN IP:port; public IP via `curl ifconfig.me`; unreliable without a static IP. — [old-phone-to-server](https://github.com/MultiX0/old-phone-to-server)

### Inferences
- **cloudflared runs on the phone**, so its ingress target `http://localhost:8090` reaches a `127.0.0.1`-bound service fine — you do **not** need to bind `0.0.0.0` for Cloudflare Tunnel, and the tunnel gives an outbound-only connection (no inbound port opened), which is the safest exposure model for a phone behind CGNAT/mobile NAT.
- Likewise `tailscale serve` runs on the phone and proxies `127.0.0.1` services, so the recommended secure setup is: keep the app and sqlite-backed service bound to `127.0.0.1`, and expose it via either `tailscale serve` (private, tailnet-only) or `cloudflared` (public HTTPS). Avoid binding `0.0.0.0` unless you specifically want unauthenticated LAN access.
- For this Telegram-automation stack specifically, if the bot only needs **outbound** access to Telegram's API and only the admin needs to reach it, no inbound exposure is required at all — SSH over Tailscale (below) is enough; a Cloudflare/Serve public URL is only needed if an HTTP endpoint (e.g. a webhook or dashboard) must be reachable externally.
- Running `tailscaled` inside Termux (userspace-networking mode) is possible with root, but the simplest, most reliable path on Android is the official Tailscale app for the mesh + `tailscale serve` for localhost proxying; the app survives OEM killing better than a Termux-hosted daemon.
- **(b) adb reverse/forward over USB:** this works but is the opposite direction from what's wanted here — `adb forward`/`adb reverse` bridge ports between a **tethered computer** and the phone over USB, so it only helps while a computer is physically attached. It does not provide access "from anywhere" with the laptop off, so it's a debugging/local-admin convenience, not the remote-access answer. (No dedicated source fetched; this is the standard adb behavior and matches the assignment's framing.)

### Gaps
- No primary source fetched on running **`tailscaled` natively in Termux on arm64 with root** (userspace vs kernel TUN); the app-based path is the sourced one. Worth a follow-up if a Termux-native daemon is preferred.
- The exact current wording/fix of the **Oct 2026 Tailscale Serve security bulletin** was not read in full — check it directly before exposing anything via Serve.
- Did not fetch a primary source confirming `adb reverse` specifics; treated as well-known adb behavior.

## 4. SSH into the phone (Termux sshd, port 8022, key-based auth)

### Takeaway
Termux's OpenSSH `sshd` listens on **port 8022** and runs as the Termux Linux user (`u0_aXXX`, found via `whoami`), with config at `$PREFIX/etc/ssh/sshd_config`. Set up key-based auth by putting your public key in `~/.ssh/authorized_keys` and then disabling password auth; supervise sshd with `termux-services` so it restarts.

### Cited Findings
- Install and run: `pkg install openssh`; start with `sshd` (or supervised via `sv-enable sshd` / `sv up sshd`). It listens on **port 8022** by default, configured at `$PREFIX/etc/ssh/sshd_config`. — [Big Iron](https://www.bigiron.cc/guides/termux-services-that-survive-the-phantom-process-killer); [vejeta.com](https://vejeta.com/en/blog/tailscale-access-without-root-privileges-android-as-a-network-gateway-with-termu/)
- Connect from a client: `ssh -p 8022 <user>@<PHONE_IP>` where the Termux user is the Android app UID name like `u0_aXXX` (get it with `whoami`). Password login works after `passwd`. — [vejeta.com](https://vejeta.com/en/blog/tailscale-access-without-root-privileges-android-as-a-network-gateway-with-termu/); [old-phone-to-server](https://github.com/MultiX0/old-phone-to-server)
- Public-key auth is the recommended method: generate a key pair on the client (`ssh-keygen`), copy the **public** key into Termux's `~/.ssh/authorized_keys`; password auth can then be disabled in `sshd_config` (`PasswordAuthentication no`) and sshd restarted. — [Termux Wiki: Remote Access](https://wiki.termux.dev/wiki/Remote_Access) (summarized; page itself was bot-blocked at fetch time); [samgalope.dev SSH on Termux](https://www.samgalope.dev/2024/09/07/how-to-set-up-ssh-on-termux/); [rishabhrpg/sshd-in-termux](https://github.com/rishabhrpg/sshd-in-termux)

### Inferences
- Concrete key-auth sequence for this setup: on laptop `ssh-keygen -t ed25519`; copy the public key to the phone either via `ssh-copy-id -p 8022 u0_aXXX@<ip>` or by appending it to `~/.ssh/authorized_keys` in Termux (`chmod 700 ~/.ssh; chmod 600 ~/.ssh/authorized_keys`); then edit `$PREFIX/etc/ssh/sshd_config` to set `PasswordAuthentication no` and restart (`sv restart sshd` or re-run `sshd`). Termux `sshd` has no root login and uses the single app user, so this is inherently a single-account setup.
- Because sshd binds all interfaces by default, over Tailscale you reach it at the phone's 100.x.x.x on 8022 with no extra config (the sourced Tailscale guide does exactly this). Combined with key-only auth, SSH-over-Tailscale is the clean headless-admin channel with the laptop off.
- Security floor (this task touches external I/O + remote admin): key-only auth + no password + reaching sshd only over the tailnet (not a forwarded public port) keeps the admin surface private; do not `tailscale funnel`/port-forward 8022 to the public internet.

### Gaps
- The authoritative **Termux Wiki Remote Access** page was blocked by Anubis bot-protection at fetch time, so the exact `authorized_keys` permissions and `sshd_config` directives above are assembled from secondary guides + standard OpenSSH behavior rather than quoted verbatim from the wiki. The steps are standard and corroborated across sources but worth confirming against the live wiki.

## 5. Filesystem / storage for the app + sqlite DB

### Takeaway
Keep the app and its sqlite database in **Termux's private internal storage** (`$HOME` = `/data/data/com.termux/files/home`), which is on internal flash with normal Linux filesystem semantics — not on `/sdcard` (FUSE-emulated, weaker I/O and locking semantics, bad for sqlite). Avoid `$PREFIX/tmp` (wiped on restart). Use `termux-setup-storage` only for moving files in/out, not for the live DB.

### Cited Findings
- Termux's private home is `/data/data/com.termux/files/home` (`$HOME`); it survives process death but is removed if Termux is uninstalled or its app data is cleared. — [cloudspress](https://www.cloudspress.com/keep-termux-docker-workloads-running-and-protect-their-data-on-android/)
- `$PREFIX/tmp` is erased on every app restart — do not store the DB or important state there. — [cloudspress](https://www.cloudspress.com/keep-termux-docker-workloads-running-and-protect-their-data-on-android/)
- Shared storage (`/sdcard`) is reached by running `termux-setup-storage`; the sourced guide uses it for file access, and notes it is "still on the same phone and is not a backup." — [old-phone-to-server](https://github.com/MultiX0/old-phone-to-server); [cloudspress](https://www.cloudspress.com/keep-termux-docker-workloads-running-and-protect-their-data-on-android/)
- A proot-distro Linux rootfs lives under `$PREFIX/var/lib/proot-distro/` (wiped by `proot-distro reset`); PocketBase in the sourced guide was run directly from Termux `~`. — [cloudspress](https://www.cloudspress.com/keep-termux-docker-workloads-running-and-protect-their-data-on-android/); [old-phone-to-server](https://github.com/MultiX0/old-phone-to-server)

### Inferences
- The strongly recommended location for the Telegram-automation app code + its sqlite DB is directly under `$HOME` (e.g. `~/telegram-automation/`), i.e. internal flash via the real ext4/f2fs filesystem. `/sdcard` is a FUSE/emulated layer that does not support the POSIX file locking and fsync semantics sqlite relies on, so putting a live sqlite DB there risks "database is locked"/corruption and slower I/O — keep the DB off `/sdcard`. (The sources confirm `$HOME` is the durable internal location and `/sdcard` is for file exchange; the sqlite-on-FUSE caveat is a well-established sqlite/Android property rather than a fact from the fetched pages.)
- Running the stack natively in Termux (not inside a proot-distro) avoids the extra proot translation layer and keeps the DB on the native filesystem — better I/O and simpler backups than a proot rootfs. If a full glibc distro is needed, the proot rootfs under `$PREFIX/var/lib/proot-distro/` is still internal flash but carries proot overhead.
- Backups: since `$HOME` is destroyed on uninstall/clear-data, schedule a copy of the sqlite file (use `sqlite3 .backup` or VACUUM INTO for a consistent snapshot while the service runs) to `/sdcard` and/or off-device (e.g. over the tailnet) — internal-only storage is not a backup.

### Gaps
- No fetched source gives a **direct benchmark** comparing Termux private-dir vs `/sdcard` I/O; the performance/locking recommendation is based on established sqlite-on-Android/FUSE behavior, not a cited measurement in these pages.
- No source on the **X650C's internal filesystem type** (ext4 vs f2fs) or free-space headroom; verify on-device (`df -h $HOME`) since a 24/7 DB + logs grow over time.
