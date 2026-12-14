# Phone deploy

Everything to run the pipeline 24/7 on a rooted Android phone (Termux +
supervisord instead of Docker, OpenRouter free tier, on-phone SmolVLM vision
fallback, Selenium render backend). The pipeline code is unchanged — this is
all ops/deploy artifacts; phone behaviour is config-gated inside
`src/pipeline/`.

## Guides

- **Self-host guide** (`docs/self-host-guide.md` in the separate `news-bot-phone` repo (local: `../news-bot-phone`)) — the deploy runbook: install
  the stack, the models, storage, the battery cap, the dashboard.
- **Host setup** (`docs/host-setup.md` in the separate `news-bot-phone` repo (local: `../news-bot-phone`)) — preparing
  the phone itself: unlock, root (Magisk), boot persistence, debloat, perf limits
  (and the SELinux ceiling on governor/swappiness).

## What's here

| Path | What it is |
|---|---|
| `bin/svc` | env + `.env` loader + `cd` wrapper every supervised process runs under |
| `bin/start-stack.sh` | launches `supervisord` (invoked by the Magisk boot script) |
| `bin/gateway.py` | the `:8900` monitoring dashboard (stdlib `http.server`): per-core CPU, memory/swap, per-service cards + logs, and the battery toggle |
| `bin/mediaproxy.py` | small proxy in front of the S3/SeaweedFS store |
| `bin/run-searxng.sh`, `bin/run-vision.sh` | launchers for SearXNG and the SmolVLM `llama-server` |
| `supervisord.conf` | the `stack:` process group (10 programs) |
| `charge-watch.sh` | root battery-cap watcher (80/75 band, `$HOME/.charge-full` 100% override) |

## Where these live on the phone

These artifacts are deployed outside the repo working tree, so a `git pull`
alone does not update them — a sync step copies them into place:

- `bin/*` → `~/bin/` (Termux user)
- `supervisord.conf` → `~/supervisor/`
- `charge-watch.sh` + the Magisk boot script → `/data/adb/…` (root-owned)

The wireless-update flow (a dashboard "Pull & apply" button) automates the
user-owned sync and surfaces root-owned drift for a manual root sync — see
`docs/self-host-guide.md` in the separate `news-bot-phone` repo (local: `../news-bot-phone`).

## Public media URLs (T411b)

`bin/mediaproxy.py` is the only publicly reachable endpoint (via the cloudflared
quick tunnel). With `MEDIA_URL_SECRET` set in `~/news-bot/.env` it serves only
`GET`/`HEAD` of `/m/<exp>/<sig>/items/<id>/item<id>_slide_NN.(png|jpg)`, a
6 h HMAC-signed path; everything else is a bare 404. With it unset it still
serves the legacy unsigned path (rollout fallback). `bin/media_sign.py` is a
symlink to `src/pipeline/publish/media_sign.py` (the shared sign/verify code),
copied next to the proxy by `apply-update.sh`. The proxy reads the secret from
the same `.env` through `bin/svc`. Generate one with `openssl rand -hex 32`.
