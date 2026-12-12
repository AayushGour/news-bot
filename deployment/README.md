# Regular deploy (Docker + launchd)

The original, "normal" way to run the pipeline: Docker Compose on a host, with
an optional macOS launchd agent to keep it up. For the rooted-phone deploy see
[`/phone`](../phone).

Full install steps, every credential and the configuration reference are in
**[docs/setup.md](../docs/setup.md)** — this directory holds only the artifacts
it uses.

## What's here

| Path | What it is |
|---|---|
| `docker/fonts.conf` | fontconfig the image copies in (`Dockerfile`) so rendered slides match the design fonts |
| `install-launchd.sh` | rewrites the plist paths to this checkout and loads it as a launchd agent |
| `com.aayush.newspipeline.plist` | the launchd agent definition (keeps the stack up across logout/crash) |

The `Dockerfile` and `docker-compose.yml` live at the repo root (Compose
expects them there); this directory holds what they reference.

## Quick start

```bash
cp .env.example .env            # fill it in — docs/setup.md
docker compose up -d            # build + start app, dashboard, searxng
./deployment/install-launchd.sh # optional: keep it up via launchd (macOS)
```
