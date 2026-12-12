# Running the whole pipeline on an Android phone

The project normally runs in Docker (see [setup](setup.md)). This guide covers
the **phone self-host**: the entire pipeline running 24/7 on a rooted Android
phone over Termux, so your laptop can be off. It is an advanced, unofficial
deployment — Docker is impossible on Android (kernel 4.9, no overlayfs), so the
`docker-compose.yml` is replaced by **supervisord** (one process manager, one
block per service) and a few small helper scripts.

Reference deployment: Infinix X650C (Helio P22, arm64, 4 GB RAM, Android 9),
rooted with Magisk.

## How it maps to the Docker setup

| Docker | On the phone |
|---|---|
| `docker-compose.yml` | `~/supervisor/supervisord.conf` (one `[program:x]` per service) |
| `docker compose up` | `~/bin/start-stack.sh` → `supervisord` |
| compose service `app` | `supervisorctl` program `stack:app` |
| Docker restart policy | supervisord `autorestart=true` + a Magisk boot script |
| MinIO + cloudflared | SeaweedFS (`weed`) + a path-prefix proxy + cloudflared |
| host Ollama | **none** — fully OpenRouter, with an optional tiny on-phone vision model |
| `localhost:8770` dashboard | same, plus a **gateway dashboard** on `:8900` |

## 1. Prerequisites

- A **rooted** phone with **Magisk** (root is needed for boot persistence and
  the battery cap; the stack itself runs as the normal Termux user).
- **Termux** (from F-Droid, not Play Store) with `termux-wake-lock` held.
- The repo and your working `.env` copied onto the phone (see [setup](setup.md)
  for every credential).

Termux ships Python 3.14 (natively, arm64 — no proot/Debian needed). Install
build deps and the pipeline as the **Termux user** (not root — `apt` refuses
root):

```bash
pkg install python git cmake make libjpeg-turbo libxml2 libxslt
pkg install python-lxml python-pillow        # prebuilt; the pip wheels won't build
ANDROID_API_LEVEL=28 pip install -r <(grep -v '^lxml\|^pillow' requirements.txt)
```

Gotchas, all solved in the reference deploy:
- No venv (`ensurepip` is broken in Termux) — pip installs into Termux Python directly.
- `pydantic-core` (maturin/Rust) needs `ANDROID_API_LEVEL=28`.
- Driving Termux as the app uid over `adb`/`su` needs `-g 3003 -g 3004` (inet +
  net_raw groups) or DNS fails for the dropped uid.

## 2. The services (supervisord = compose analog)

`~/supervisor/supervisord.conf` runs nine programs under the `stack:` group:

| Program | Port | What |
|---|---|---|
| `app` | — | the pipeline worker (`python -m pipeline`) |
| `dashboard` | 8770 | the preview/approval dashboard |
| `gateway` | 8900 | the monitoring dashboard (see §6) |
| `weed` | 9000 | SeaweedFS S3 (media store) |
| `mediaproxy` | 9100 | path-prefix proxy: prepends `/<bucket>` for the tunnel |
| `searxng` | 8080 | self-hosted search |
| `openserp` | 7000 | search fallback |
| `tailscaled` | — | remote access (userspace mode) |
| `sshd` | 8022 | remote shell |

supervisord uses an `inet_http_server` on `127.0.0.1:9001` (its unix socket uses
`os.link`, which Android lacks). Control it with:

```bash
supervisorctl -s http://127.0.0.1:9001 status
supervisorctl -s http://127.0.0.1:9001 restart stack:app
```

Start the whole stack: `bash ~/bin/start-stack.sh` (idempotent — `pgrep -x
supervisord` guards it). Each service is launched through `~/bin/svc`, a wrapper
that exports the environment and sources `.env` (Termux does not auto-load it).

## 3. Boot persistence (Magisk, not Termux:Boot)

Termux:Boot does **not** fire on Transsion/Infinix ROMs — the vendor blocks the
`BOOT_COMPLETED` broadcast. The working fix is a **Magisk late-start service
script** at `/data/adb/service.d/start-telegram-stack.sh` (root, vendor-
independent): it waits for `sys.boot_completed`, settles ~20 s, starts the
battery watcher, then drops to the Termux uid to launch `start-stack.sh`.
Verified: a cold reboot brings all nine services back up.

## 4. Remote access (Tailscale)

`tailscaled` runs in **userspace-networking mode** (TUN mode failed on WiFi with
unroutable IPv6). Services stay bound to `127.0.0.1`; expose the ones you need
over raw TCP (no HTTPS cert required):

```bash
tailscale serve --bg --tcp 8900 tcp://127.0.0.1:8900   # gateway
tailscale serve --bg --tcp 8770 tcp://127.0.0.1:8770   # dashboard
tailscale serve --bg --tcp 8022 tcp://127.0.0.1:8022   # ssh
```

Reach them at `<node>.<tailnet>.ts.net:<port>` from any device on your tailnet.
From a Mac without root, run `tailscaled` in userspace with a SOCKS5 proxy and
SSH through it:

```bash
tailscaled --tun=userspace-networking --socks5-server=localhost:1055 \
  --socket=~/.tailscale/sock --statedir=~/.tailscale &
tailscale --socket=~/.tailscale/sock up
ssh -o ProxyCommand='nc -X 5 -x localhost:1055 %h %p' -p 8022 u0_aNNN@<node-ip>
```

## 5. Media hosting (SeaweedFS + cloudflared)

Replicates the Mac's MinIO + Cloudflare-tunnel setup (no R2 account needed):

- `weed server -s3 -s3.port=9000` serves the `slides` bucket (anonymous read for
  public GET; needs `-grpc.localSocketDir=$PREFIX/tmp` since Android has no `/tmp`).
- `~/bin/mediaproxy.py` on `:9100` prepends `/<R2_BUCKET>` — cloudflared quick
  tunnels **ignore the path** in `--url`, so the bucket must be prepended by the
  proxy. Set `TUNNEL_TARGET=http://localhost:9100`.
- The app manages cloudflared (`MANAGE_TUNNEL=true`). Go binaries need
  `/system/etc/resolv.conf` = `8.8.8.8` and `SSL_CERT_FILE=$PREFIX/etc/tls/cert.pem`.
- The tunnel hostname rotates each app restart; the app re-publishes its live
  origin, so `R2_PUBLIC_BASE` only needs a non-empty placeholder.

## 6. LLM config for the phone (free tier, no local model)

The phone runs **fully on OpenRouter free models** — no Ollama. Set in `.env`:

```bash
LLM_PROVIDER=openrouter
OPENROUTER_API_KEY=...
OPENROUTER_MODELS_GOOD=nvidia/nemotron-3-ultra-550b-a55b:free,nvidia/nemotron-3.5-lightning:free
OPENROUTER_MODELS_CHEAP=nvidia/nemotron-3.5-lightning:free,nvidia/nemotron-3-ultra-550b-a55b:free
OPENROUTER_MODELS_VISION=nvidia/nemotron-3.5-super-vl:free,google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free
VERIFY=off              # the verifier is always-local; with no Ollama, disable it
VISION_OPTIONAL=true    # ship text-first when free vision is down (see below)
FALLBACK_TO_LOCAL=false # no Ollama on the phone to fall back to
```

Only two free models are production-viable today (nemotron-3-ultra =
fast/loose, nemotron-3.5-lightning = slow/tight); see
[reports/Per-model structural fidelity](../reports/Per-model%20structural%20fidelity.md).

**Vision on the free tier is unreliable** (Nvidia 503 safety outages + gemma
429s). Three layers keep posts shipping:
1. **Rotation** — a 429 or 5xx advances to the next vision model (gemma, etc.).
2. **Optional on-phone vision** — a tiny llama.cpp vision server as the last
   resort. Build `llama-server`, download a small GGUF + its `mmproj` (e.g.
   SmolVLM-500M, ~640 MB — small enough to not OOM the 4 GB phone), run it
   thread-capped (`-t 2`) on `127.0.0.1:8099`, then set
   `LOCAL_VISION_URL=http://127.0.0.1:8099/v1/chat/completions` and append
   `local:smolvlm` to `OPENROUTER_MODELS_VISION`.
3. **Degrade** — with `VISION_OPTIONAL=true`, a full vision outage skips the
   image and ships the post text-first instead of deferring forever.

## 7. Battery cap (avoid 24/7 at 100%)

ACC could not install (SELinux on `/data/adb`). This MediaTek exposes
`/proc/mtk_battery_cmd/current_cmd`: `echo "1 1"` stops charging, `echo "0 0"`
resumes. A root watcher (`phone/charge-watch.sh`, installed at
`/data/adb/charge-watch.sh`, launched from the Magisk boot script) polls
`/sys/class/power_supply/battery/capacity` every 60 s: stop at >= 80 %, resume
at <= 75 %. Touching `~/.charge-full` (Termux home) lifts the cap and charges to
100 %; remove it to re-cap. The gateway dashboard's **Battery** card shows the
mode (CAPPED @80% / FULL CHARGE) and a button that flips the flag. Log:
`/data/adb/charge-watch.log`. Test off-phone with `DRYRUN=1 ONCE=1`. (Nodes
vary by chipset — check your own.)

## 8. The gateway dashboard

`:8900` serves a mobile-first monitoring page (`~/bin/gateway.py`, stdlib only):
per-core CPU (a 4×2 die heatmap), memory + swap meters, one card per service
with status/uptime/RSS/CPU and **Open**/**Logs** buttons, and a per-service log
viewer that tails supervisor's captured output. Links are built from the request
`Host` header, so they resolve whether you open it on `localhost`, the LAN IP,
or the Tailscale host.

## Day-to-day

```bash
supervisorctl -s http://127.0.0.1:9001 status        # what's up
supervisorctl -s http://127.0.0.1:9001 restart stack:app
# or just open the gateway at :8900 (Open/Logs per service)
```
Approvals, regenerate, and everything else work exactly as in
[usage](usage.md) — the pipeline is identical, only the host changed.
