# Portal login (phone gateway :8900 + admin dashboard :8770)

One shared password, two portals, no new dependencies. The tailnet is the network
fence; this is the second layer. Code: `src/pipeline/web_auth.py`.

## Set the password (you run this; the password never leaves your terminal)

```
cd ~/news-bot && python -m pipeline.web_auth hash
```

It needs a real terminal (getpass reads the TTY): run it in Termux or an
interactive SSH session, not piped or from a script. It asks twice (min 10
characters) and prints
`DASHBOARD_PASSWORD_HASH=<salt>:<hash>`. Paste that line into `~/news-bot/.env`
(plain, no quotes needed), then restart the two portals
(`supervisorctl restart stack:dashboard stack:gateway`).

Note: the Mac/Docker dashboard also fails closed, so it returns 503 until `DASHBOARD_PASSWORD_HASH` is set there too.

## Behaviour

| | |
|---|---|
| Fail closed | no / malformed `DASHBOARD_PASSWORD_HASH`: every route returns 503 with a "Login disabled" notice, including `/login` |
| Routes | everything needs a session except `GET/POST /login`; `POST /logout` ends it |
| Session | 256-bit random id, server-side, 30 min idle / 12 h absolute; a restart logs you out. Each portal has its own login and cookie (`gw_sid`, `dash_sid`) |
| Cookie | `HttpOnly; SameSite=Strict; Path=/`, plus `Secure` only when a loopback proxy sends `X-Forwarded-Proto: https` (i.e. behind `tailscale serve --https`) |
| Lockout | 5 wrong passwords in 15 min refuse every login for 15 min (even the right one). Anyone on the tailnet can therefore lock you out for 15 min |
| CSRF | login form: single-use token; logout form: token bound to the session; the gateway's existing token CSRF on its other POSTs is unchanged. Dashboard actions rely on the SameSite=Strict cookie |
| Headers | CSP (`default-src 'self'`, inline styles/scripts allowed because the pages inline them, `frame-ancestors 'none'`), `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` |
| Gateway bind | `127.0.0.1` (override `GATEWAY_HOST`). tailscaled userspace mode forwards tailnet traffic to loopback, so the tailnet still reaches it; home Wi-Fi no longer does |

## supervisord XML-RPC (:9001)

`~/news-bot/.env`: set **both** `SUPERVISOR_USER` and `SUPERVISOR_PASSWORD`, then restart
supervisord itself (a stack restart is not enough: `pkill supervisord; ~/bin/start-stack.sh`).
`start-stack.sh` loads `.env` and exports both (empty when unset = no auth, as before).
Clients (gateway RPC, `apply-update.sh`) read the same two env vars; unset = no auth.
Use an alphanumeric `SUPERVISOR_PASSWORD`: `.env` is sourced by bash, which expands `$`. From a shell: `supervisorctl -u "$SUPERVISOR_USER" -p "$SUPERVISOR_PASSWORD" status`.

## Rollout order (never locks the owner out)

1. Merge/pull the code onto the phone repo (`~/news-bot`): `web_auth.py`, `config.py`, `dashboard.py`. Nothing changes yet for the running processes.
2. `python -m pipeline.web_auth hash`; add `DASHBOARD_PASSWORD_HASH=...` to `.env`. Optionally also `SUPERVISOR_USER` / `SUPERVISOR_PASSWORD` (not yet effective).
3. Install the new `~/bin` artifacts (`apply-update.sh` sync, or copy `phone/bin/*` and `phone/supervisord.conf`). The new `gateway.py` imports `pipeline.web_auth` from the repo, so step 1 must come first.
4. `supervisorctl restart stack:dashboard stack:gateway`. Open both portals from your own device and log in. Do not continue until this works.
5. Only then restart supervisord (`pkill supervisord; ~/bin/start-stack.sh`) so the new `supervisord.conf` and the supervisor credentials take effect; confirm `supervisorctl -u ... -p ... status`. This stops tailscaled too, so run it from the phone itself (Termux), not over a tailnet SSH session, and expect a minute of downtime. Until then `supervisorctl reread/update` errors out (the old supervisord has no `SUPERVISOR_*` in its env); that is harmless.

Rollback: remove `DASHBOARD_PASSWORD_HASH` and the portals show the 503 notice (still closed);
to get back in, set a new hash. Remove `SUPERVISOR_*` and restart supervisord to drop its auth.

## Signed media URLs (`MEDIA_URL_SECRET`)

The public media proxy (Instagram's only way in) serves signed, expiring paths
once `MEDIA_URL_SECRET` is set, and unsigned legacy paths only while it is unset.
App and proxy must agree, so the order matters:

1. Install the new `~/bin/mediaproxy.py` **and** `~/bin/media_sign.py` (a real file
   on the phone; in the repo it is a symlink into `src/`), then restart the proxy and
   the app. With no secret both stay in legacy mode, so publishing is unaffected.
2. Add `MEDIA_URL_SECRET=$(openssl rand -hex 32)` to `~/news-bot/.env` (hex, so bash
   sourcing is safe).
3. Restart the **proxy first, then the app**, back to back
   (`supervisorctl restart stack:mediaproxy stack:app`). Setting the secret on the app
   while the proxy is old or has no secret makes every signed URL 404 until the proxy
   restarts. Items already queued are re-signed at publish time.

Rollback: remove `MEDIA_URL_SECRET` and restart both; the legacy path works again.

## Editing .env from the portal (gateway `/config`)

The Config page lists every key in `~/news-bot/.env` (known keys grouped, the rest under
Other). Only `.env` is editable here; `supervisord.conf` and everything else stay SSH-only.

- **Secrets** (names ending in KEY / TOKEN / SECRET / PASSWORD / PASS / HASH, and URLs with
  credentials or a query string) are masked and never in the page HTML. **Reveal** (a
  POST, session + CSRF, no password) shows that one value on a no-store page.
- **Edit / Add / Delete** need the portal password again. A wrong password counts toward
  the same 5-failures lockout as login. Every POST also needs the session-bound CSRF token.
- `DASHBOARD_PASSWORD_HASH` cannot be edited, deleted or revealed here
  (`python -m pipeline.web_auth hash`, then edit on the phone).
- **Values** must be printable, at most 4096 chars, with no `'`, no `\\`, no `${`, no
  newline. They are written single-quoted (bash sources the file), so `$`, backticks,
  spaces and `#` are literal. Names must match `[A-Z][A-Z0-9_]{0,63}`.
- The file is preserved line for line: comments, blank lines, order and unknown lines stay;
  an edit replaces the key's line in place, a new key goes at the end. With a duplicated key
  the last line wins in bash, so that is the one edited; Delete removes every line of it.
- **Safety net**: each save writes `.env.bak-<UTC>` (0600) first and keeps the newest 5; the
  write is atomic (temp file + rename, 0600). The form carries a hash of the file it was
  rendered from; if `.env` changed meanwhile (e.g. edited over SSH) the save is refused with
  a "reload and retry" message.
- **Apply**: after a save the page offers **Restart to apply**. It restarts `app`,
  `dashboard`, `mediaproxy`, then the gateway itself (SIGTERM; supervisord's autorestart
  brings it back, the page may need a reload after ~15 s). Nothing else (tailscaled, sshd,
  weed, supervisord) is touched. Without that press nothing changes until the next restart.
- Restore a backup over SSH: `cp ~/news-bot/.env.bak-<stamp> ~/news-bot/.env`.
