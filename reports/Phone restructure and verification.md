# Repo restructure + wireless updates — what shipped, findings, decisions

**Date:** 2026-12-12 · branch `phone-selfhost` (NOT merged to `main` — that's gated on your sign-off).
Autonomous session: restructure the repo to current git standards, build the wireless-update feature, then verify the whole stack (functional / whitebox / blackbox / load / flow / review / security / refactor).

## What was done (task outline)

| # | Task | Owner | Result |
|---|---|---|---|
| T396 | Repo restructure + git standards + docs | orchestrator | done |
| T397 | Battery charge-cap (80/75 + 100% toggle) | senior-dev | done |
| T398 | Wireless dashboard update (pull & apply, rollback) | senior-dev | done (1 review bounce, fixed) |
| T399 | Full-stack verification (review + security + tests + load) | reviewer + tester | done |

### Restructure (commit `f8191e9`)
- `deploy/` → top-level **`/deployment`** (Docker + launchd) and **`/phone`** (the self-host artifacts), history-preserving `git mv`.
- **`src/pipeline/` kept exactly** — it already *is* the "/src core" (standard src-layout); flattening it would rewrite every import and all ~5200 tests for zero gain (decision D342).
- All path references fixed (Dockerfile, launchd, docs, README); no Python import touches `deploy/`, so the app is unaffected.

### Git standards (commits `8acc552`, `391852e`) — researched against 2026 best practice
- `.gitattributes` (LF normalize, `*.sh` pinned LF for Termux/Docker, binary markers, linguist, export-ignore), `.editorconfig`, `SECURITY.md`, `.github/` dependabot + PR template + **CI** (ruff + pytest + chromium).
- Kept Conventional Commits + trunk-based `main`. Skipped CODE_OF_CONDUCT / CODEOWNERS / hand-written CHANGELOG (solo repo).
- **LICENSE deliberately not added** — it's your legal choice (MIT vs proprietary). This is the one standard gap left for you.

### Docs (commit `390ce2f`)
- `docs/` index + per-mode READMEs (`/phone`, `/deployment`); `docs/setup.md` stays the one config reference (not fragmented). Phone unlock/root/perf writeup promoted into shipped docs (`docs/deploy/phone-host-setup.md`). New `docs/deploy/wireless-updates.md`.

### Features
- **Charge-cap** (`ba5c6ae`): `phone/charge-watch.sh` holds 80% (resume 75), `$HOME/.charge-full` flag overrides to 100%, dashboard toggle. ACC couldn't be used (SELinux blocks /data/adb).
- **Wireless update** (`7f1024e` + fixes): dashboard "Pull & apply" → detached `apply-update.sh` → fetch/reset → sync user artifacts → supervisor health-gate → auto-rollback. Token + CSRF + confirm auth.

## Verification (T399)

- **Functional / whitebox:** full suite **green, 0 failed** (5247 passed before the review fixes; re-run after the fixes confirms green). `ruff check` clean on the project tree.
- **Implementation-flow:** post-restructure, all 70 `pipeline` submodules import; no runtime code references old `deploy/` paths; `scripts/smoke.py` runs (only flags local services not running — an env gap, not a break).
- **Blackbox:** the updater (temp git origin + fake supervisor) — happy path, rollback-on-health-failure, `.env`/`data/` untouched, root-drift reported without `su`; the charge-cap decision table across capacities with/without the flag. Both verified from outside the unit tests.
- **Security pass (mandatory, hard trigger):** independent reviewer. Core design passed (prev-SHA-before-mutation, ref whitelist, constant-time token, health-gate/rollback, list-form subprocess). Found 2 blockers — **fixed**.
- **Load test:** see Findings.

## Findings

1. **[fixed] `/charge` had no auth** (reviewer B1): the battery toggle was blind-POSTable cross-site (CSRF). Added single-use CSRF to `/charge`. Mutation-verified.
2. **[fixed] Host-header XSS** (reviewer B2): the `Host` header was reflected unescaped into dashboard HTML. Escaped once at the source.
3. **[fixed] Unauthenticated DoS** (tester): a negative/non-integer `Content-Length` reached `rfile.read(-5)` → unbounded read on the single-threaded gateway. Clamped to `[0, MAX_POST]`. Mutation-verified; the tester's strict-xfail now passes and its marker is removed.
4. **Load test = honest null:** the CPU governor patch (performance + swappiness=15, applied live by the other session) did **not** change deck-compose latency (35.7s → 37.4s, within noise) — because compose is **network-bound** on the remote OpenRouter model, not CPU-bound. Any governor win lives in the local stages (Selenium render, SmolVLM vision), which this harness doesn't measure. Thermal: 73.9°C in a 50s 8-core burst, no throttle floor, fast recovery, no OOM. **Recommendation:** for a forever-plugged phone, performance-governor runs hotter for a win that doesn't touch the dominant per-item cost — a balanced governor may be the better default. (Non-persistent anyway; reverts on reboot.)
5. **[open] Magisk boot script not in the repo** (reviewer M1): `phone/service.d/start-telegram-stack.sh` is referenced by the sync/drift logic but existed only on the phone. A clearly-marked **template** is now committed; the live content was requested from the setup session to commit verbatim. Until reconciled, root-sync for the boot script is advisory (do not overwrite the working live script with the template).

## Decisions needing YOUR sign-off (nothing done without these)

- **Merge** `phone-selfhost` → `main` (after a config-gating audit) — the restructure is designed for the phone to track `main`.
- **One-time `~/news-bot` → git checkout** on the live phone (touches `.env` + the 735-item `app.db`; clone-beside, data-safe).
- **Deploy-key** provisioning in GitHub (read-only).
- **`:8900` exposure** (SO-B): require `tailscale serve` https / tailnet-only bind for the token, or accept bare-LAN with documentation.
- **`/charge` auth level** (SO-A): CSRF-only is implemented (documented in code); upgrade to full token+confirm if you want.
- **`UPDATE_TOKEN` scope** (SO-C): in `.env` (all services' env) vs a gateway-only secret file. "Keep it simple" argues for `.env`.
- **Code-exec trust** (SO-D): acknowledge that branch-write = code-exec on the phone (inherent to auto-deploy).
- **LICENSE**: choose one.
- **Governor persistence** (other session): baking governor/swappiness into a boot sepolicy.rule.

## Gated / not touched
No live-phone writes, no merge to `main`, no deploy-key, no governor persistence — all await your return. Everything above is committed on `phone-selfhost` and pushed; CI runs on each push.

---

## On-phone updater test + kill switch + vision bump (2026-12-12, live)

### Kill switch (user-requested brake)
`~/.update-kill` flag. Dashboard: **arm = CSRF only** (anyone on the tailnet can hit stop — denial is always safe), **disarm = UPDATE_TOKEN + CSRF** (re-enabling restores code-exec). A kill **beats a fully valid token** (POST /update 403s before auth). Arming a running apply SIGTERMs it; `apply-update.sh` checks the flag before fetch/reset/restart and on SIGTERM, aborting with rollback so the tree is never half-applied. `touch ~/.update-kill` over SSH is a manual kill too. Independent security re-review found one real bug (abort reverted the disk but not the running stack) — **fixed** (abort now restarts onto prev when the stack was already launched on new code) + re-reviewed PASS.

### On-phone updater test (real sample commits from GitHub, live stack untouched)
Throwaway checkout + a stubbed supervisorctl (live stack never restarted); a `phone-update-test` branch provided real sample commits.

| test | result |
|---|---|
| **A — good apply** | rc=0; pulled the real sample commit; artifacts synced (8 files); health read the live-healthy supervisor → **success**; 1 restart; root-drift correctly flagged |
| **B — rollback** (health forced to fail) | reset back to base, re-synced, **rolled-back** status, 2 restarts |
| **C — kill pre-armed** | rc=3, no fetch, tree untouched, **aborted** |

Then the security-fixed + kill-switch `gateway.py` was deployed to the live `:8900` dashboard: index + Updates tab render (200), and the kill switch was live-exercised (arm via CSRF → `UPDATES DISABLED` → cleaned up). The updater stays **inert on the live phone** (no `UPDATE_TOKEN`, `~/news-bot` not yet a git checkout) until the gated cutover.

**What's validated vs. still gated:** the pull → sync → health-gate → rollback → kill flow is now proven on real hardware with real commits (stubbed restart) + exhaustively unit-tested (fakes). The one thing NOT live-tested is a real `supervisorctl restart` of the production stack — that happens only at the real cutover (convert `~/news-bot` to a checkout + set the token), which stays for you to watch.

### Vision model: 2 → 4 cores
SmolVLM's llama-server was `-t 2`. On-phone before/after (same image, app paused): **`-t 2` did not finish in 400s (timed out ×2); `-t 4` = 45.8s.** Deployed live + committed. `-t 4` = the four big A53 cores; `-t 8` would drag on the little cluster. Diagnosis of the earlier "busy": real OCR traffic (free vision tier fails → items fall to the slow local model), a single-slot server, 2 threads — not a stuck process. No hidden CPU hog (searxng ~7% + a cloudflared tunnel are the only steady consumers; llama idle between OCRs).
