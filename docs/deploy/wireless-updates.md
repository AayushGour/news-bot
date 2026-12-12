# Wireless updates (phone)

Update the phone's code with no cable. The phone pulls from GitHub over its own
network (Tailscale or Wi-Fi — your laptop can be off) and re-applies, triggered
from a button on the `:8900` dashboard. Health-gated, with automatic rollback.

Design + rationale: `.claude/project-context.md` D345–D350. Built in
`phone/bin/apply-update.sh` + `phone/bin/gateway.py`.

## One-time setup (all require your sign-off; not done automatically)

1. **Make `~/news-bot` a git checkout** of the repo (it is currently a plain
   copy). Clone-beside, data-safe (D346): stop `stack:app`, back up with
   `sqlite3 data/app.db ".backup ..."` and copy `.env`, clone into
   `~/news-bot-new`, copy `.env` + `data/` in (the SmolVLM GGUFs live at
   `~/models/`, outside the tree), health-check, then swap directory names.
   `.env` and `data/` are gitignored, so a checkout never touches them.
2. **Provision a read-only deploy key** (SSH) for this repo in GitHub, at
   `~/.ssh/` mode 600 (D349). A fine-grained PAT with Contents:read also works.
3. **Set `UPDATE_TOKEN`** (a long random secret) in the phone's `.env`. Without
   it the dashboard shows the incoming-commit list but the apply button is
   disabled and `POST /update` always returns 403.
4. Optionally set `UPDATE_REF` (default `main`). It may contain only letters,
   digits, `.`, `_`, `/`, `-`, and must not start with `-`.
5. One-time bootstrap: copy the new `phone/bin/gateway.py` + `apply-update.sh`
   into `~/bin/` by hand once — the first update cannot self-bootstrap.
6. Expose `:8900` over `tailscale serve` (https) or bind it to the tailnet —
   the token travels over the request, so it must not cross a bare LAN in the
   clear (see Security below).

## Using it

1. Open the dashboard → the **Updates** tab (or the "Code / Updates" panel).
   It shows the current short SHA, the tracked ref, and the list of incoming
   commits (`git fetch` + `git log HEAD..origin/<ref>`), refreshed every 5s.
   This view is read-only and needs no token.
2. Click **Pull & apply**, then confirm on the second step by entering the
   token. The POST needs all three: the token, a single-use CSRF value, and the
   confirm step — any miss is a 403, and nothing runs. A second apply while one
   is running returns 409.
3. The gateway spawns a detached copy of `apply-update.sh` and returns at once
   (it has to — the apply restarts the gateway itself). The tab polls a status
   file and shows: fetching → syncing → restarting → health-checking →
   **success** (new SHA) or **rolled-back** (reason).

## What apply does

`git fetch` + `git reset --hard origin/<ref>` → copy `phone/bin/*` to `~/bin/`
and `supervisord.conf` to `~/supervisor/` (**`.env` and `data/` are never
touched**) → `supervisorctl restart stack:` → wait until every `stack:*`
program stays RUNNING for the grace window (≥ `startsecs` + margin). If any goes
FATAL/BACKOFF/EXITED, it resets to the previous SHA, re-syncs, restarts, and
reports **rolled-back**. `DRYRUN=1` logs the steps and changes nothing.

Root-owned artifacts (`/data/adb/charge-watch.sh`, the Magisk boot script) are
**not** touched by the network-facing gateway. If they differ from the repo, the
status says "root artifact update pending (…)" and you run
`phone/bin/sync-root-artifacts.sh` as root yourself.

## Security

- **Auth** (D348): Tailscale perimeter + a per-request `UPDATE_TOKEN`
  (constant-time compared) + a single-use CSRF token + a two-step confirm. The
  battery toggle (`POST /charge`) carries CSRF too — no mutating route is
  blind-POSTable.
- **Plaintext caveat** (D348 / SO-B): `:8900` binds `0.0.0.0`, so the token is
  safe only behind `tailscale serve` https or a tailnet-only bind. Do not expose
  the apply route on a bare LAN.
- **Code-exec trust** (SO-D): whoever can push to the tracked branch gets code
  execution on the phone — inherent to any auto-deploy. The read-only deploy
  key, the ref whitelist, and the health-gate/rollback are the mitigations.
